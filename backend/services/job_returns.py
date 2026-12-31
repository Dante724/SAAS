"""What a job still holds of a product, net of goods the customer brought back (QA wave 3, W3-C).

A goods return against a job (POST /api/returns with order_id) may only take back what the job
used, and only once. Every path that later hands the job's parts back to stock — removing the line,
lowering its qty, dropping or deleting the job — goes through orders._reverse_fulfillment, which
caps what it returns at `still_held` so a part the customer already returned isn't restocked again.

Two kinds of units, each with its own sum, never mixed:

- counted units left a shelf. Still out = the job's "use" movements minus its own "return" movements
  (ref_type "order"; jobs from before movements were logged fall back to their lines, qty −
  pending_stock) minus the counted units of its goods returns, restocked or not (a part scrapped on
  return isn't on the customer's job either). Undone while the product isn't tracked, they still get
  their "return" movement, and an "untracked" one takes them out of the count again
  (orders._reverse_fulfillment), so this sum holds whatever the switch did;
- uncounted units went on the job while the product wasn't tracked. The lines keep how many, and how
  many of those came back (stock_consume.note_untracked). They never go on a shelf.

A goods return takes counted units first and records how many weren't (ClientReturnLine.uncounted).
"""
from sqlalchemy import func, select

from backend.models import ClientReturn, ClientReturnLine, OrderLine, StockMovement
from backend.services import stock_consume


async def returned_qty(db, order_id: str, part_id: str) -> float:
    return float((await db.execute(
        select(func.coalesce(func.sum(ClientReturnLine.qty), 0))
        .join(ClientReturn, ClientReturn.id == ClientReturnLine.return_id)
        .where(ClientReturn.order_id == order_id, ClientReturnLine.part_id == part_id))).scalar() or 0)


async def uncounted_returned(db, order_id: str, part_id: str) -> float:
    return float((await db.execute(
        select(func.coalesce(func.sum(ClientReturnLine.uncounted), 0))
        .join(ClientReturn, ClientReturn.id == ClientReturnLine.return_id)
        .where(ClientReturn.order_id == order_id, ClientReturnLine.part_id == part_id))).scalar() or 0)


async def used_by_job(db, order_id: str, part_id: str) -> float:
    rows = (await db.execute(select(func.count(), func.coalesce(func.sum(StockMovement.qty), 0)).where(
        StockMovement.ref_type == "order", StockMovement.ref_id == order_id, StockMovement.part_id == part_id,
        StockMovement.movement_type.in_(("use", "return"))))).one()
    if rows[0]:
        return max(0.0, -float(rows[1] or 0))
    return max(0.0, sum(stock_consume.taken_qty(ln) for ln in await _lines(db, order_id, part_id)))


async def _lines(db, order_id: str, part_id: str) -> list:
    return list((await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id, OrderLine.kind == "product", OrderLine.ref_id == part_id)
        .order_by(OrderLine.id))).scalars().all())


async def uncounted_held(db, order_id: str, part_id: str) -> float:
    """Never-counted units on the job that are still with the customer."""
    return sum(stock_consume.untracked_out(ln) for ln in await _lines(db, order_id, part_id))


async def still_held(db, order_id: str, part_id: str) -> float:
    """Counted units the job took that are still with the customer."""
    back = await returned_qty(db, order_id, part_id) - await uncounted_returned(db, order_id, part_id)
    return max(0.0, await used_by_job(db, order_id, part_id) - back)


def _note_out(lines: list, out: float) -> None:
    """Note on the lines that `out` of the job's never-counted units are still with the customer."""
    back = sum(stock_consume.untracked_qty(ln) for ln in lines) - out
    for ln in lines:
        n = stock_consume.untracked_qty(ln)
        k = max(min(back, n), 0.0)
        stock_consume.set_untracked(ln, n, k)
        back -= k


async def note_uncounted_back(db, order_id: str, part_id: str, qty: float) -> None:
    """The customer brought back `qty` of the job's never-counted units."""
    lines = await _lines(db, order_id, part_id)
    _note_out(lines, sum(stock_consume.untracked_out(ln) for ln in lines) - qty)


async def take_off(db, order_id: str, line, qty: float, had: float) -> float:
    """`qty` units come off `line`, which had `had` that weren't pending. Returns how many of them go
    back on a shelf (orders._reverse_fulfillment).

    Units still with the customer go first, already returned ones last, over the whole job: what can
    still be returned drops by `qty`, never below 0, exactly as for a product that is always tracked.
    Of those still out, the line's own go first, uncounted before counted."""
    lines = await _lines(db, order_id, line.ref_id)
    loose = stock_consume.untracked_qty(line)
    if not any(stock_consume.untracked_qty(ln) for ln in lines):
        return qty                              # all counted: _reverse_fulfillment keeps the limit
    counted, out = await still_held(db, order_id, line.ref_id), sum(stock_consume.untracked_out(ln) for ln in lines)
    own_loose = min(qty, loose, out)
    own_counted = min(qty - own_loose, max(had - loose, 0.0), counted)
    rest = qty - own_loose - own_counted
    other_loose = min(rest, out - own_loose)
    other_counted = min(rest - other_loose, counted - own_counted)
    stock_consume.set_untracked(line, loose - own_loose - min(rest, loose - own_loose), 0)
    _note_out(lines, out - own_loose - other_loose)
    return own_counted + other_counted


async def returned_on_lines(db, order_id: str, part_id: str, lines: list) -> float:
    """Of the counted units on the job's lines, how many the customer already returned."""
    if await returned_qty(db, order_id, part_id) <= 1e-9:
        return 0.0
    taken = sum(stock_consume.taken_qty(ln) for ln in lines)
    return max(0.0, taken - await still_held(db, order_id, part_id))
