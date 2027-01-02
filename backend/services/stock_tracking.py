"""Turning a product's Track inventory on and off.

Off: the product has no quantity (screws, cleaning fluid). It is sold and used freely at its price and
cost, and nothing counts, holds, moves or reorders it. services/stock_rows says how the rest of the
app asks (`is_tracked`, `tracked`) and refuses to give such a product stock.

Off is refused while anything still counts on the quantity. An open purchase order doesn't: receiving
it marks the goods received and keeps the money side, without adding stock. On starts at 0.
"""
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from backend.models import (
    Order, OrderLine, Part, StockLevel, StockReservation, StockTransfer, StockTransferLine, Stocktake, StocktakeLine,
)
from backend.services import stock_locks
from backend.services.stock_rows import is_tracked

_EPS = 1e-9
_SERIALS = "Serial numbers and expiry dates need Track inventory. Turn it on first."


def check_new(track: Optional[bool], serialized, expiry) -> None:
    """A new product can't be off and still track units or dates."""
    if track is False and (serialized or expiry):
        raise HTTPException(409, _SERIALS)


def _changes(part: Part, track, serialized=None, expiry=None) -> bool:
    return bool((track is not None and bool(track) != is_tracked(part))
                or (serialized and not part.serialized) or (expiry and not part.expiry_tracking))


async def lock_changing(db, wanted, also=()) -> None:
    """Before a file is applied: lock every product whose switch it changes, in id order, whatever the
    order of its rows. `wanted` = [(part, track, serialized, expiry), ...] as given to `apply`; `also`
    = ids of more products to lock with them."""
    from backend.services.stock_posting import lock_parts
    ids = sorted({w[0].id for w in wanted if _changes(*w)} | set(also))
    for i in range(0, len(ids), 500):
        await lock_parts(db, ids[i:i + 500], alone=True)


async def lock_file(db, wanted) -> None:
    """Every product a file changes, locked in the one order before its first row: the rows come in the order
    of the file, and a sale of two of them takes them by id. `wanted` as in `lock_changing`; one changed
    switch and they all wait for whatever counts on them."""
    await stock_locks.hold_parts(db, [w[0].id for w in wanted], alone=any(_changes(*w) for w in wanted))


async def apply(db, part: Part, track: Optional[bool], *, serialized=None, expiry=None,
                fields: Optional[dict] = None) -> None:
    """Save the switch on `part` (None = not sent) and check that serial numbers and expiry dates
    aren't being turned on for a product with no quantity. `fields` are the other values the caller
    writes next: an empty cost price there gives way to the one kept here. The caller commits."""
    from backend.services.stock_posting import lock_parts
    if not _changes(part, track, serialized, expiry):
        return                  # saved as it was: nobody has to wait for that
    turning_on = (serialized and not part.serialized) or (expiry and not part.expiry_tracking)
    # Everything that counts on the product being tracked holds a share lock on it until it commits
    # (stock_rows.tracked, and any row pointing at it), so after this lock what is read here is final.
    await lock_parts(db, [part.id], alone=True)
    await db.refresh(part, ["track_inventory", "serialized", "expiry_tracking", "avg_cost", "cost_price", "low_stock_alerted"])
    if track is not None and bool(track) != is_tracked(part):
        if not track:
            why = await _off_blocker(db, part, part.expiry_tracking if expiry is None else expiry)
            if why:
                raise HTTPException(409, f"Track inventory can't be turned off for “{part.name}”: {why}.")
            # its own cost price is its cost from now on, not an average of deliveries
            part.cost_price = part.cost_price or part.avg_cost or 0
            part.avg_cost = 0
            if fields and not fields.get("cost_price"):
                fields.pop("cost_price", None)
            part.low_stock_alerted = False
        part.track_inventory = bool(track)
    if turning_on and not is_tracked(part):
        raise HTTPException(409, _SERIALS)


async def _off_blocker(db, part: Part, expiry) -> Optional[str]:
    """What still counts on the quantity, and what to do about it, or None."""
    if part.serialized:
        return "it is tracked by serial number, and that can't be turned off"
    if expiry:
        return "it tracks expiry dates. Turn that off first"
    on_hand, reserved = (await db.execute(select(
        func.coalesce(func.sum(StockLevel.qty_available), 0), func.coalesce(func.sum(StockLevel.qty_reserved), 0))
        .where(StockLevel.part_id == part.id))).one()
    if float(on_hand) > _EPS:
        return f"{float(on_hand):g} still in stock. Sell or write them off first"
    held = (await db.execute(select(StockReservation.id).where(
        StockReservation.part_id == part.id, StockReservation.released == False).limit(1))).scalar()  # noqa: E712
    if held or float(reserved) > _EPS:
        return "some are reserved. Release the reservation first"
    moving = (await db.execute(select(StockTransfer.transfer_number).join(
        StockTransferLine, StockTransferLine.transfer_id == StockTransfer.id).where(
        StockTransferLine.part_id == part.id, StockTransfer.status.not_in(("completed", "canceled")))
        .distinct().limit(3))).scalars().all()
    if moving:
        return f"on an open transfer ({', '.join(moving)}). Receive or cancel it first"
    if (await db.execute(select(StocktakeLine.id).join(Stocktake, Stocktake.id == StocktakeLine.stocktake_id).where(
            StocktakeLine.part_id == part.id, Stocktake.status != "posted").limit(1))).scalar():
        return "it is on an open stocktake. Post it first"
    from backend.services.po_links import _closed_keys
    jobs = (await db.execute(select(Order.order_number).join(OrderLine, OrderLine.order_id == Order.id).where(
        Order.org_id == part.org_id, OrderLine.ref_id == part.id, OrderLine.pending_stock > 0,
        or_(OrderLine.kind == "product", OrderLine.line_type == "part"), Order.is_estimate == False,  # noqa: E712
        Order.archived == False, Order.status.not_in(await _closed_keys(db, part.org_id)))  # noqa: E712
        .distinct().limit(3))).scalars().all()
    if jobs:
        return f"open work orders still wait for it ({', '.join(jobs)}). Receive the stock or remove the line first"
    return None
