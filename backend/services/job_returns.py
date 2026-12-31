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


async def note_uncounted_back(db, order_id: str, part_id: str, qty: float) -> None:
    """The customer brought back `qty` of the job's never-counted units."""
    for ln in await _lines(db, order_id, part_id):
        n = min(qty, stock_consume.untracked_out(ln))
        if n > 1e-9:
            stock_consume.note_untracked(ln, 0, back=n)
            qty -= n
