"""Cost layers when goods go back: a document remembers the cost its units left at (one movement per
bin and cost), and an undo lands them at that cost. Shared by transfers, write-offs and returns."""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from backend.services import stock_rows
from backend.services.after_commit import is_outermost
from backend.services.dates import now_utc


def by_bin_and_cost(drawn: list, chunks: list) -> list:
    """[(bin, qty, unit_cost)], each naming its warehouse (`Take`): a draw's bins laid over the cost layers it consumed (both cover the
    same units), so each movement says which bin and which cost."""
    out, bins, layers = [], [[*x, getattr(x, "warehouse_id", None)] for x in drawn], [list(x) for x in chunks]
    while bins and layers:
        q = min(bins[0][1], layers[0][0])
        if q > 1e-9:
            out.append(stock_rows.Take((bins[0][0], q, layers[0][1]), bins[0][2]))
        bins[0][1] -= q
        layers[0][0] -= q
        if bins[0][1] <= 1e-9:
            bins.pop(0)
        if layers and layers[0][0] <= 1e-9:
            layers.pop(0)
    return out


async def land(db, org_id: str, part_id: str, location_id: str, warehouse_id, chunks,
               qty: float, *, refill: bool) -> dict:
    """Put up to `qty` of `chunks` on layers at the location, oldest chunk first; returns
    {unit_cost: layer} so units can point at theirs. `refill`: first top back up a layer of that
    warehouse at the same cost that has room (a cancel putting units back where they came from)."""
    from sqlalchemy import or_

    from backend.models import StockItemBatch
    warehouse_id = warehouse_id or await stock_rows.warehouse_for(db, location_id)
    out: dict = {}
    left = qty
    existing = []
    if refill:
        existing = list((await db.execute(select(StockItemBatch).where(
            StockItemBatch.part_id == part_id, StockItemBatch.location_id == location_id,
            or_(StockItemBatch.warehouse_id == warehouse_id, StockItemBatch.warehouse_id.is_(None)))
            .order_by(StockItemBatch.received_at.desc(), StockItemBatch.id)
            .with_for_update().execution_options(populate_existing=True))).scalars().all())
    stamp = now_utc()
    for i, (q, c) in enumerate(chunks):
        q = min(q, left)
        if q <= 1e-9:
            break
        left -= q
        # the very cost first; then one that rounds to it (costs noted in whole cents before they had four decimals)
        for b in sorted(existing, key=lambda b: abs(float(b.unit_cost or 0) - c)):
            room = float(b.qty_received or 0) - float(b.qty_remaining or 0)
            if q > 1e-9 and room > 1e-9 and abs(float(b.unit_cost or 0) - c) < (0.005 if c else 1e-9):
                back = min(room, q)
                b.qty_remaining = Decimal(str(b.qty_remaining or 0)) + Decimal(str(back))
                q -= back
                out.setdefault(c, b)
        if q > 1e-9:
            b = StockItemBatch(org_id=org_id, part_id=part_id, location_id=location_id,
                               warehouse_id=warehouse_id, unit_cost=Decimal(str(c)),
                               qty_received=Decimal(str(q)), qty_remaining=Decimal(str(q)),
                               received_at=stamp + timedelta(microseconds=i))
            db.add(b)
            out[c] = b
    if out:
        await db.flush()
    return out


async def give_back(db, batch, qty: float) -> None:
    """Put `qty` units back at the cost they left `batch` at: on it, then (something else refilled it
    meanwhile) on that warehouse's other layers of the same cost with room, and the rest on a new one."""
    from sqlalchemy import or_

    from backend.models import StockItemBatch
    left = Decimal(str(round(float(qty), 6)))
    here = [] if left <= Decimal(str(batch.qty_received or 0)) - Decimal(str(batch.qty_remaining or 0)) else (
        await db.execute(select(StockItemBatch).where(
            StockItemBatch.part_id == batch.part_id, StockItemBatch.location_id == batch.location_id,
            StockItemBatch.id != batch.id, StockItemBatch.unit_cost == batch.unit_cost,
            or_(StockItemBatch.warehouse_id == batch.warehouse_id, StockItemBatch.warehouse_id.is_(None)))
            .order_by(StockItemBatch.received_at.desc(), StockItemBatch.id)
            .with_for_update().execution_options(populate_existing=True))).scalars().all()
    for b in (batch, *here):
        back = min(Decimal(str(b.qty_received or 0)) - Decimal(str(b.qty_remaining or 0)), left)
        if back > 0:
            b.qty_remaining = Decimal(str(b.qty_remaining or 0)) + back
            left -= back
    if left > 0:
        db.add(StockItemBatch(
            org_id=batch.org_id, part_id=batch.part_id, location_id=batch.location_id, warehouse_id=batch.warehouse_id,
            po_id=batch.po_id, unit_cost=batch.unit_cost, qty_received=left, qty_remaining=left,
            received_at=batch.received_at, expiry_date=batch.expiry_date, lot_number=batch.lot_number))
        await db.flush()


def still_out_by_cost(movements) -> list:
    """[(qty, unit_cost)] a document's movements took and haven't given back, in the order taken. Cost 0
    is goods that were free; None is units no cost was recorded for."""
    held: dict = {}
    for m in movements:
        c = None if m.unit_cost is None else float(m.unit_cost)
        held[c] = held.get(c, 0.0) - float(m.qty or 0)
    return [(q, c) for c, q in held.items() if q > 1e-9]


def last_first(chunks: list, qty: float) -> tuple[list, float]:
    """Choose which of `chunks` come back for `qty` units: the last taken first. Returns them and what
    no chunk explains."""
    out, left = [], float(qty)
    for q, c in reversed(chunks):
        take = min(q, left)
        if take > 1e-9:
            out.append((take, c))
            left -= take
    return out, max(left, 0.0)


# ── two warehouses at one address ──────────────────────────────────────────────────────────────
# A job, a sale or a transfer takes stock from the location as a whole: the shelf says which warehouse
# each unit left, while its cost comes off the location's oldest layer, which may be labelled with the
# other one. So at the commit the layers' labels follow the shelf: what one warehouse's layers hold too
# many of moves, at its own cost, to the warehouse whose layers hold too few. Units and worth don't
# change. A location with one warehouse (nearly all) has nothing to settle.
_INFO = "tekly_layers_follow"
_EPS = 1e-6


async def follow(db, part_id: str, location_id: str) -> bool:
    """Stock of the product moves here. Says whether the location has more than one warehouse."""
    if len(await stock_rows.product_warehouses(db, location_id)) < 2:
        return False
    sync = getattr(db, "sync_session", db)
    st = sync.info.setdefault(_INFO, {"db": db, "keys": set()})
    st["keys"].add((part_id, location_id))
    return True


async def relabel(db, part_id: str, location_id: str) -> None:
    from backend.models import StockItemBatch
    found = await stock_rows.rows(db, part_id, location_id, lock=True)
    at = await stock_rows.warehouse_of_rows(db, found, location_id)
    if at is None:
        return
    layers = (await db.execute(select(StockItemBatch).where(
        StockItemBatch.part_id == part_id, StockItemBatch.location_id == location_id,
        StockItemBatch.qty_remaining > 0).order_by(StockItemBatch.received_at, StockItemBatch.id)
        .with_for_update().execution_options(populate_existing=True))).scalars().all()
    here = await stock_rows.product_warehouses(db, location_id)
    main = await stock_rows.warehouse_for(db, location_id)

    def owner(b):
        return b.warehouse_id if b.warehouse_id in here else main
    gap: dict = {}           # warehouse -> units its layers are short of
    for r in found:
        gap[at(r)] = gap.get(at(r), 0.0) + float(r.qty_available or 0)
    for b in layers:
        gap[owner(b)] = gap.get(owner(b), 0.0) - float(b.qty_remaining)
    for b in layers:
        over = -gap[owner(b)]
        for to in sorted(w for w, n in gap.items() if n > _EPS):
            n = min(over, gap[to], float(b.qty_remaining))
            if n <= _EPS:
                continue
            gap[owner(b)] += n
            gap[to] -= n
            over -= n
            if float(b.qty_remaining) - n <= _EPS:
                b.warehouse_id = to
                break
            b.qty_remaining = b.qty_remaining - Decimal(str(round(n, 4)))
            db.add(StockItemBatch(
                org_id=b.org_id, part_id=part_id, location_id=location_id, warehouse_id=to, po_id=b.po_id,
                unit_cost=b.unit_cost, qty_received=Decimal(str(round(n, 4))), qty_remaining=Decimal(str(round(n, 4))),
                received_at=b.received_at, expiry_date=b.expiry_date, lot_number=b.lot_number))
    await db.flush()


@event.listens_for(Session, "before_commit")
def _on_commit(session) -> None:
    if not is_outermost(session):
        return                          # a SAVEPOINT release: the caller isn't done yet
    st = session.info.pop(_INFO, None)
    if st:
        from sqlalchemy.util import await_only
        await_only(_relabel_all(st["db"], sorted(st["keys"])))


async def _relabel_all(db, keys) -> None:
    await db.flush()
    for part_id, location_id in keys:
        await relabel(db, part_id, location_id)


@event.listens_for(Session, "after_soft_rollback")
def _on_rollback(session, rolled_back) -> None:
    if rolled_back.parent is None:
        session.info.pop(_INFO, None)
