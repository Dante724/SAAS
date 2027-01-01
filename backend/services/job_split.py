"""What goes with an item's lines when the item becomes a job of its own (order_items.split_item).

After it each job owns exactly the units, returns and costs of its own lines, as if there had been two
jobs from the start. The records themselves change jobs, keeping their dates; one that covers units of
both jobs becomes two that add up to it. Nothing moves on a shelf, so on hand, holds and every total by
date stay as they were.

A job's records name the product, not the line, so when a product is on both jobs:

- the units taken for a line are the ones taken since it was added, before the next line of that
  product; what that doesn't settle is shared by count, newest first. Units still with the customer
  are placed first, returned ones on what the lines then lack: a unit taken after a return replaces it;
- goods the customer brought back stay with the old job as far as its lines can account for them. Only
  what is left goes along, never more than the lines that leave took. A unit with a serial number is
  known, so its return follows the line it was used on, within the same limits. Counted and never
  counted units (services/job_returns) are shared separately, by the same rule. So neither job can get
  back more than its lines have out, and together they can get back what the one job could;
- stock held for the job and goods on order go first to what the old job still waits for, then to what
  the new one does.

A job with no movements of its own (from before they were logged, or split off before they went along)
has nothing to hand over: both jobs fall back to their lines, as job_returns does.
"""
from collections import Counter
from datetime import datetime
from math import copysign

from sqlalchemy import and_, func, inspect, or_, select

from backend.models import (
    ClientReturn,
    ClientReturnLine,
    POLine,
    PurchaseOrder,
    SerialEvent,
    SerializedItem,
    StockMovement,
    StockReservation,
)
from backend.services import job_returns, stock_rows
from backend.services.dates import now_utc
from backend.services.stock_consume import taken_qty, untracked_out, untracked_qty

_EPS = 1e-9


def _linked_po_lines(order, part_ids):
    """Purchase order lines for this job (the same link as services/part_states)."""
    return (select(POLine, PurchaseOrder.status).join(PurchaseOrder, POLine.po_id == PurchaseOrder.id).where(
        PurchaseOrder.org_id == order.org_id, POLine.part_id.in_(part_ids),
        func.coalesce(POLine.reserved_order_id, PurchaseOrder.source_order_id) == order.id)
        .order_by(POLine.id).execution_options(populate_existing=True))


def _holds(order, part_ids):
    return (select(StockReservation).where(
        StockReservation.org_id == order.org_id, StockReservation.order_id == order.id,
        StockReservation.part_id.in_(part_ids), StockReservation.released == False)  # noqa: E712
        .order_by(StockReservation.created_at, StockReservation.id).execution_options(populate_existing=True))


async def lock(db, order, part_ids) -> None:
    """With the job locked: the products in id order, then what a delivery (inventory.receive_po) locks
    before it writes to the job's lines, then stock rows before holds. Read the lines after this."""
    await stock_rows.tracked_ids(db, part_ids)
    await db.execute(_linked_po_lines(order, part_ids).with_for_update(of=POLine))
    held = (await db.execute(_holds(order, part_ids))).scalars().all()
    for pid, lid in sorted({(h.part_id, h.location_id) for h in held}):
        await stock_rows.rows(db, pid, lid, lock=True)
    await db.execute(_holds(order, part_ids).with_for_update())


def _copy(row, **changes):
    """A new row like `row`: same dates, people and places."""
    cols = {c.key: getattr(row, c.key) for c in inspect(type(row)).column_attrs if c.key != "id"}
    return type(row)(**{**cols, **changes})


def _hand_over(db, row, qty: float, **owner) -> None:
    """`qty` units of the row change owner: the row itself, or a second one for its share."""
    have = float(row.qty or 0)
    if qty >= abs(have) - _EPS:
        for k, v in owner.items():
            setattr(row, k, v)
        return
    part = round(copysign(qty, have), 4)
    db.add(_copy(row, qty=part, **owner))
    row.qty = round(have - part, 4)


def _share(uses: list, room: dict, leaving: list, staying: list) -> list:
    """How much of each use ([(when, units), …], oldest first) belongs to the lines that leave: a use is
    for the last line added before it that still lacks units; the rest is made up newest first.
    `room` ({line id: units it lacks}) is reduced."""
    newest = sorted(leaving + staying, key=lambda ln: (ln.created_at or datetime.min, ln.id), reverse=True)
    going, out, spare = {ln.id for ln in leaving}, [], []
    for when, n in uses:
        mine = 0.0
        for ln in newest:
            k = min(n, room[ln.id]) if (ln.created_at or datetime.min) <= when else 0.0
            room[ln.id] -= k
            n -= k
            mine += k if ln.id in going else 0.0
        out.append(mine)
        spare.append(n)
    for i in reversed(range(len(out))):
        for ln in leaving:
            k = min(spare[i], room[ln.id])
            room[ln.id] -= k
            spare[i] -= k
            out[i] += k
    return out


async def _uses(db, order_id: str, part_id: str, return_ids) -> tuple[list, list]:
    """The job's draws of the product, oldest first, less what the job itself put back:
    [[row, units still out, {customer's return movement: units}]]; and those return movements."""
    rows = (await db.execute(select(StockMovement).where(
        or_(and_(StockMovement.ref_type == "order", StockMovement.ref_id == order_id),
            and_(StockMovement.ref_type == "client_return", StockMovement.ref_id.in_(return_ids))),
        StockMovement.part_id == part_id, StockMovement.movement_type.in_(("use", "return")))
        .order_by(StockMovement.created_at, StockMovement.id))).scalars().all()
    uses: list = []
    for r in rows:
        q = float(r.qty or 0)
        if r.movement_type == "use":
            uses.append([r, -q, {}])
            continue
        # from the bin it went back to, else the last one drawn
        same = [u for u in uses if (u[0].location_id, u[0].bin_id) == (r.location_id, r.bin_id)]
        for u in same[::-1] + uses[::-1]:
            k = min(u[1], q)
            u[1] -= k
            q -= k
            if k > _EPS and r.ref_type == "client_return":
                u[2][r.id] = u[2].get(r.id, 0.0) + k
    return uses, [r for r in rows if r.ref_type == "client_return"]


async def _units(db, order, part_id: str, return_ids) -> tuple[list, list]:
    """The job's serial units, and each time one was used on the job and not taken off it again, oldest
    first: [(the use, the customer's return of it or None)]."""
    units = list((await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == order.org_id, SerializedItem.order_id == order.id, SerializedItem.part_id == part_id)
        .order_by(SerializedItem.created_at.desc(), SerializedItem.id))).scalars().all())
    events = (await db.execute(select(SerialEvent).join(SerializedItem, SerializedItem.id == SerialEvent.item_id).where(
        SerializedItem.part_id == part_id, SerialEvent.org_id == order.org_id, SerialEvent.kind.in_(("used", "returned")),
        or_(and_(SerialEvent.ref_type == "order", SerialEvent.ref_id == order.id),
            and_(SerialEvent.ref_type == "client_return", SerialEvent.ref_id.in_(return_ids))))
        .order_by(SerialEvent.created_at, SerialEvent.id))).scalars().all()
    on, done = {}, []
    for e in events:
        if e.kind == "used":
            on[e.item_id] = e
        elif (use := on.pop(e.item_id, None)) and e.ref_type == "client_return":
            done.append((use, e))
    done += [(on[u.id], None) for u in units if u.id in on]
    return units, sorted(done, key=lambda p: (p[0].created_at, p[0].id))


async def _move_units(db, old, new, part_id: str, leaving: list, staying: list) -> dict:
    """The units of one product. Returns what of the job's goods returns goes along, for _move_returns."""
    docs = (await db.execute(select(ClientReturnLine).join(
        ClientReturn, ClientReturn.id == ClientReturnLine.return_id).where(
        ClientReturn.order_id == old.id, ClientReturnLine.part_id == part_id)
        .order_by(ClientReturn.created_at.desc(), ClientReturnLine.id))).scalars().all()
    leave, stay = sum(map(taken_qty, leaving)), sum(map(taken_qty, staying))
    counted = {d.id: float(d.qty or 0) - float(d.uncounted or 0) for d in docs}
    # of the units on the lines, those the customer already brought back
    back = min(max(leave + stay - await job_returns.still_held(db, old.id, part_id), 0.0), sum(counted.values()))

    def lacks():
        return {ln.id: taken_qty(ln) for ln in leaving + staying}

    units, used = await _units(db, old, part_id, {d.return_id for d in docs})
    room, known = lacks(), []
    for some in ([p for p in used if p[1] is None], [p for p in used if p[1] is not None]):
        known += [p for p, k in zip(some, _share([(u.created_at, 1.0) for u, _r in some], room, leaving, staying))
                  if k > _EPS]
    came = [p for p in known if p[1] is not None]
    want = min(max(back - stay, float(len(came))), back, leave)
    came = came[:int(want + _EPS)]

    # never-counted units: the lines carry the note of how many came back
    noted = sum(untracked_qty(ln) - untracked_out(ln) for ln in leaving + staying)
    there = min(noted, sum(map(untracked_qty, staying)))
    job_returns.note_out(staying, sum(map(untracked_qty, staying)) - there)
    job_returns.note_out(leaving, sum(map(untracked_qty, leaving)) - (noted - there))

    take = {d.id: [0.0, 0.0] for d in docs}
    left, loose, shelved = want, noted - there, 0.0
    for first in (Counter(ret.ref_id for _u, ret in came), None):       # the known units' returns, then the newest
        for d in docs:
            if first is not None and not d.restock:      # names no unit
                continue
            k = min(left, counted[d.id] - take[d.id][0], *([first[d.return_id]] if first is not None else []))
            take[d.id][0] += k
            left -= k
            shelved += k if d.restock else 0.0
            if first is not None:
                first[d.return_id] -= k
    for d in docs:
        take[d.id][1] = min(loose, float(d.uncounted or 0))
        loose -= take[d.id][1]

    # the draws: those the returns that go came from, then units still out
    uses, backs = await _uses(db, old.id, part_id, {d.return_id for d in docs})
    going = [0.0] * len(uses)
    unsent = {m.id: float(m.qty or 0) for m in backs}
    for d in docs:
        left = take[d.id][0] if d.restock else 0.0
        for m in [m for m in reversed(backs) if m.ref_id == d.return_id]:      # as _move_returns picks them
            k = min(left, unsent[m.id])
            unsent[m.id] -= k
            left -= k
            for i, u in reversed(list(enumerate(uses))):
                n = min(k, u[2].get(m.id, 0.0))
                u[2][m.id] = u[2].get(m.id, 0.0) - n
                going[i] += n
                k -= n
    short = leave - sum(going)
    own = _share([(u[0].created_at, u[1]) for u in uses], lacks(), leaving, staying)
    for part in (own, [u[1] - k for u, k in zip(uses, own)]):       # the lines' own, then any
        for i in reversed(range(len(uses))):
            k = min(part[i], short)
            going[i] += k
            short -= k
    for u, k in zip(uses, going):
        if k > _EPS:
            _hand_over(db, u[0], k, ref_id=new.id)

    # serial units: a scrapped return leaves its unit on the job, a restocked one doesn't. After the ones
    # known to be on these lines, those used before units had a history.
    placed = {use.item_id for use, ret in used if ret is None}
    mine = {use.item_id: use for use, ret in known if ret is None}
    go = [u for u in units if u.id in mine] + [u for u in units if u.id not in placed]
    go = go[:int(leave - shelved + _EPS)]
    for u in go:
        u.order_id = new.id
    for use in [mine[u.id] for u in go if u.id in mine] + [use for use, _r in came]:
        use.ref_id = new.id
        use.label = (use.label or "").replace(old.order_number, new.order_number) or None
    return {"lines": {i: t for i, t in take.items() if sum(t) > _EPS}, "events": [ret for _u, ret in came]}


async def _move_returns(db, old, new, lines: dict, events: list) -> None:
    """`lines` = {return line id: (counted, never counted) units that go}. A return that goes whole
    changes jobs; else the units that go get a return of their own, of the same day."""
    rets = (await db.execute(select(ClientReturn).where(ClientReturn.id.in_(
        select(ClientReturnLine.return_id).where(ClientReturnLine.id.in_(lines)))))).scalars().all()
    for ret in rets:
        docs = (await db.execute(select(ClientReturnLine).where(ClientReturnLine.return_id == ret.id))).scalars().all()
        if all(sum(lines.get(d.id, (0.0,))) >= float(d.qty) - _EPS for d in docs):
            ret.order_id = new.id
            continue
        twin = _copy(ret, order_id=new.id)
        db.add(twin)
        await db.flush()
        for e in events:
            if e.ref_id == ret.id:
                e.ref_id = twin.id
        for d in docs:
            counted, loose = lines.get(d.id, (0.0, 0.0))
            if counted + loose <= _EPS:
                continue
            if counted + loose >= float(d.qty) - _EPS:
                d.return_id = twin.id
            else:
                kept = float(d.uncounted or 0) - loose
                _hand_over(db, d, counted + loose, return_id=twin.id, uncounted=loose or None)
                d.uncounted = kept if kept > _EPS else None
            if not d.restock:
                continue
            for kind in ("return", "untracked"):        # the second only when the product was off
                left = counted
                for m in (await db.execute(select(StockMovement).where(
                        StockMovement.ref_type == "client_return", StockMovement.ref_id == ret.id,
                        StockMovement.part_id == d.part_id, StockMovement.movement_type == kind)
                        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc()))).scalars().all():
                    k = min(left, abs(float(m.qty or 0)))
                    if k > _EPS:
                        _hand_over(db, m, k, ref_id=twin.id)
                        left -= k


async def _move_supply(db, old, new, part_id: str, leaving: list, staying: list) -> None:
    """Stock held for the job and goods on order for it."""
    holds = (await db.execute(_holds(old, [part_id]))).scalars().all()
    ordered = (await db.execute(_linked_po_lines(old, [part_id]))).all()
    if not staying:
        for h in holds:
            h.order_id = new.id
        for pl, _status in ordered:
            pl.reserved_order_id = new.id
        return

    def need(lines):        # an estimate has taken nothing yet
        return sum(float((ln.qty if old.is_estimate else ln.pending_stock) or 0) for ln in lines)

    first, then = need(staying), need(leaving)
    for h in holds:
        if h.expires_at and h.expires_at < now_utc():
            continue
        q = float(h.qty or 0)
        keep = min(q, first)
        k = min(q - keep, then)
        first, then = first - keep, then - k
        if k > _EPS:
            _hand_over(db, h, k, order_id=new.id)
    for pl, status in ordered:
        if status not in ("draft", "ordered", "partial"):
            continue
        coming = max(float(pl.qty_ordered or 0) - float(pl.qty_received or 0), 0.0)
        keep = min(coming, first)
        k = min(coming - keep, then)
        first, then = first - keep, then - k
        if k >= float(pl.qty_ordered or 0) - _EPS:
            pl.reserved_order_id = new.id
        elif k > _EPS:      # one line per job, as when a shop buys for several jobs at once
            db.add(_copy(pl, qty_ordered=round(k, 4), qty_received=0, reserved_order_id=new.id))
            pl.qty_ordered = round(float(pl.qty_ordered) - k, 4)


async def move_stock(db, old, new, leaving: list, staying: list) -> None:
    """`leaving` and `staying` are the job's product lines, read after `lock` and still on `old`."""
    lines, events = {}, []
    for pid in sorted({ln.ref_id for ln in leaving}):
        go, keep = [ln for ln in leaving if ln.ref_id == pid], [ln for ln in staying if ln.ref_id == pid]
        await _move_supply(db, old, new, pid, go, keep)
        if not old.is_estimate:
            moved = await _move_units(db, old, new, pid, go, keep)
            lines.update(moved["lines"])
            events += moved["events"]
    if lines:
        await _move_returns(db, old, new, lines, events)
    await db.flush()
