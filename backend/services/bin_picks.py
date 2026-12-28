"""The bins a person chose for one document line (the bin picker on the till, jobs, write-offs,
supplier returns, transfers and stock adjustments).

A line may carry `bins`: [{bin_id, qty}, …], where bin_id null is the location's unbinned stock. Those
quantities come out of exactly those bins. A chosen bin that is short refuses the line and names the
bin (409), so stock never leaves a bin nobody picked. A line without `bins` is drawn in the fixed
order of `stock_rows.in_order`, as before.

Bins a screen filled in by itself (`auto` on each pick) are a suggestion: the line takes them while they
have the stock, and what they lack comes from the other bins in that same order (`settle`). So a bin
emptied by someone else meanwhile never stops a sale nobody chose a bin for.
"""
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select

from backend.services import stock_rows
from backend.services.money import Qty

_EPS = 1e-9


class BinPick(BaseModel):
    bin_id: Optional[str] = None      # None = stock that is in no bin
    qty: Qty
    auto: bool = False                # filled in by the screen, not chosen by a person

    @field_validator("qty")
    @classmethod
    def _positive(cls, v):
        if v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v


class Prefilled(list):
    """Picks nobody touched: `settle` fits them to what the bins hold before they are drawn."""


def merged(bins, bin_id: Optional[str], qty: float) -> Optional[list]:
    """[(bin_id, qty), …] for a line: its `bins`, else its single `bin_id` for the whole quantity,
    else None (nobody chose)."""
    if bins:
        out: dict = {}
        for p in bins:
            out[p.bin_id] = out.get(p.bin_id, 0.0) + float(p.qty)
        return Prefilled(out.items()) if all(p.auto for p in bins) else list(out.items())
    return [(bin_id, float(qty))] if bin_id else None


def total(picks) -> float:
    return sum(q for _b, q in picks)


def check_total(picks, qty: float, name: str) -> None:
    if not isinstance(picks, Prefilled) and abs(total(picks) - float(qty)) > 1e-6:
        raise HTTPException(422, f"The bins chosen for “{name}” add up to {total(picks):g}, not {float(qty):g}")


async def settle(db, picks, part_id: str, location_id: str, qty: float, *, rows=None):
    """The picks to draw. Chosen ones as they are; prefilled ones fitted to the stock there is now, or
    None (draw as if nothing was named) when the location can't cover the line. `rows` as in `draw`."""
    if not isinstance(picks, Prefilled):
        return picks
    from backend.models import StockLevel as L
    from backend.services import stock_consume
    from backend.services import warehouses as _wh
    await stock_consume.lock_rows(db, part_id, location_id)
    q = select(L.id, L.bin_id, L.warehouse_id, L.location_id, L.qty_available).where(
        L.part_id == part_id, L.location_id == location_id, L.qty_available > 0)
    reach = await _wh.reach(db)
    if reach is not None:
        q = q.where(_wh.reach_clause(reach))
    loose = None if rows is None else {r.id for r in rows}
    held: dict = {}
    for r in stock_rows.in_order((await db.execute(q)).all()):
        if r.bin_id or loose is None or r.id in loose:
            held[r.bin_id] = held.get(r.bin_id, 0.0) + float(r.qty_available)
    if sum(held.values()) + _EPS < qty:
        return None
    out, left = {}, float(qty)
    for b, want in [*picks, *held.items()]:
        take = min(want, held.get(b, 0.0) - out.get(b, 0.0), left)
        if take > _EPS:
            out[b] = out.get(b, 0.0) + take
            left -= take
    return list(out.items())


async def draw(db, org_id: str, part, location_id: str, picks, *, rows=None) -> list:
    """Take each pick out of its own bin; returns [(bin, qty), …]. `rows` limits the unbinned stock to
    a warehouse's rows (stock documents)."""
    drawn: list = []
    for bin_id, qty in picks:
        if bin_id:
            b = await stock_rows.check_bin(db, org_id, location_id, bin_id)
            row = await stock_rows.row_for(db, part.id, location_id, bin_id)
            only, where = [row] if row is not None else [], f"in bin {b.name}"
        else:
            found = rows if rows is not None else await stock_rows.rows(db, part.id, location_id)
            only, where = [r for r in found if r.bin_id is None], "outside a bin"
        try:
            drawn += await stock_rows.draw(db, part.id, location_id, qty, only=only)
        except stock_rows.NotEnoughStock as e:
            raise HTTPException(409, f"Only {e.have:g} of “{part.name}” {where}, not {qty:g}. "
                                     f"Choose another bin for the rest.")
    return stock_rows.per_bin(drawn)


async def bins_of(db, part_ids, location_id: Optional[str] = None) -> dict:
    """{part_id: [{bin_id, bin, location_id, available}, …]} with stock (at one location, or everywhere
    the person can reach), in the order a line with no choice is drawn, so a screen can prefill what
    the server would take."""
    from backend.models import StockLevel, StorageBin
    from backend.services import warehouses as _wh
    if not part_ids:
        return {}
    q = select(StockLevel).where(StockLevel.part_id.in_(list(part_ids)), StockLevel.qty_available > 0)
    if location_id:
        q = q.where(StockLevel.location_id == location_id)
    reach = await _wh.reach(db)
    if reach is not None:
        q = q.where(_wh.reach_clause(reach))
    found = (await db.execute(q)).scalars().all()
    ids = {r.bin_id for r in found if r.bin_id}
    names = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(ids)))).all()) if ids else {}
    out: dict = {}
    for r in stock_rows.in_order(found):
        row = out.setdefault(r.part_id, {}).setdefault((r.location_id, r.bin_id), {
            "bin_id": r.bin_id, "bin": names.get(r.bin_id), "location_id": r.location_id, "available": 0.0})
        row["available"] += float(r.qty_available or 0)
    return {pid: list(rows.values()) for pid, rows in out.items()}


async def enabled(db, org_id: str) -> bool:
    """The shop's "Shelf and bin locations" setting."""
    from backend.models import Organisation
    return bool((await db.execute(select(Organisation.inv_enable_bins).where(
        Organisation.id == org_id))).scalar_one_or_none())


async def taken_for_order(db, order_id: str) -> dict:
    """{part_id: [bin name, …]} a job's products came out of and haven't gone back to (its movements)."""
    from backend.models import StockMovement, StorageBin
    rows = (await db.execute(select(StockMovement.part_id, StorageBin.name, func.sum(StockMovement.qty))
                             .join(StorageBin, StorageBin.id == StockMovement.bin_id)
                             .where(StockMovement.ref_type == "order", StockMovement.ref_id == order_id,
                                    StockMovement.movement_type.in_(("use", "return")))
                             .group_by(StockMovement.part_id, StorageBin.name)
                             .order_by(StorageBin.name))).all()
    out: dict = {}
    for pid, name, q in rows:
        if float(q or 0) < -_EPS:
            out.setdefault(pid, []).append(name)
    return out
