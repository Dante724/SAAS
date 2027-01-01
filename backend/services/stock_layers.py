"""Cost layers when goods go back: a document remembers the cost its units left at (one movement per
bin and cost), and an undo lands them at that cost. Shared by transfers, write-offs and returns."""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from backend.services import stock_rows
from backend.services.dates import now_utc


def by_bin_and_cost(drawn: list, chunks: list) -> list:
    """[(bin, qty, unit_cost)]: a draw's bins laid over the cost layers it consumed (both cover the
    same units), so each movement says which bin and which cost."""
    out, bins, layers = [], [list(x) for x in drawn], [list(x) for x in chunks]
    while bins and layers:
        q = min(bins[0][1], layers[0][0])
        if q > 1e-9:
            out.append((bins[0][0], q, layers[0][1]))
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
    {unit_cost: layer} so units can point at theirs. `refill`: first top back up a layer there at
    the same cost that has room (a cancel putting units back where they came from)."""
    from backend.models import StockItemBatch
    out: dict = {}
    left = qty
    existing = []
    if refill:
        existing = list((await db.execute(select(StockItemBatch).where(
            StockItemBatch.part_id == part_id, StockItemBatch.location_id == location_id)
            .order_by(StockItemBatch.received_at.desc(), StockItemBatch.id)
            .with_for_update().execution_options(populate_existing=True))).scalars().all())
    warehouse_id = warehouse_id or await stock_rows.warehouse_for(db, location_id)
    stamp = now_utc()
    for i, (q, c) in enumerate(chunks):
        q = min(q, left)
        if q <= 1e-9:
            break
        left -= q
        for b in existing:
            room = float(b.qty_received or 0) - float(b.qty_remaining or 0)
            if q > 1e-9 and room > 1e-9 and abs(float(b.unit_cost or 0) - c) < 0.005:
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


def still_out_by_cost(movements) -> list:
    """[(qty, unit_cost)] a document's movements took and haven't given back, in the order taken.
    Cost 0 is also what movements written before they carried a cost say: "not recorded"."""
    held: dict = {}
    for m in movements:
        c = float(m.unit_cost or 0)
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
