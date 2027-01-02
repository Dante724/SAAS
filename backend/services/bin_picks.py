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
from sqlalchemy import and_, func, or_, select

from backend.services import stock_rows
from backend.services.money import Qty

_EPS = 1e-9


class BinPick(BaseModel):
    bin_id: Optional[str] = None      # None = stock that is in no bin
    qty: Qty
    auto: bool = False                # filled in by the screen, not chosen by a person

    @field_validator("bin_id")
    @classmethod
    def _blank_is_none(cls, v):
        return v or None

    @field_validator("qty")
    @classmethod
    def _positive(cls, v):
        if v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v


class Prefilled(list):
    """Picks nobody touched: `settle` fits them to what the bins hold before they are drawn."""


class Single(list):
    """A line's one `bin_id` for its whole quantity, as older callers send it."""


def merged(bins, bin_id: Optional[str], qty: float) -> Optional[list]:
    """[(bin_id, qty), …] for a line: its `bins`, else its single `bin_id` for the whole quantity,
    else None (nobody chose)."""
    if bins:
        out: dict = {}
        for p in bins:
            out[p.bin_id] = out.get(p.bin_id, 0.0) + float(p.qty)
        return Prefilled(out.items()) if all(p.auto for p in bins) else list(out.items())
    return Single([(bin_id, float(qty))]) if bin_id else None


def is_chosen(picks) -> bool:
    return bool(picks) and not isinstance(picks, Prefilled)


def chosen_in(lines, part_id: str) -> dict:
    """{bin: qty} other lines of one document chose for this product, so a line nobody chose bins for
    takes them last (`settle`'s `spare`)."""
    out: dict = {}
    for ln in lines:
        if (getattr(ln, "part_id", None) or getattr(ln, "ref_id", None)) != part_id:
            continue
        picks = merged(ln.bins, getattr(ln, "bin_id", None), ln.qty)
        for b, q in picks if is_chosen(picks) else ():
            out[b] = out.get(b, 0.0) + q
    return out


def total(picks) -> float:
    return sum(q for _b, q in picks)


def check_total(picks, qty: float, name: str) -> None:
    if not isinstance(picks, Prefilled) and abs(total(picks) - float(qty)) > 1e-6:
        raise HTTPException(422, f"The bins chosen for “{name}” add up to {total(picks):g}, not {float(qty):g}")


async def settle(db, org_id: str, part, picks, location_id: str, qty: float, *, rows=None,
                 warehouse_id: Optional[str] = None, spare: Optional[dict] = None, exact: bool = True):
    """The picks to draw, with the product's rows at the location locked. None = draw as if nothing was
    named.

    Chosen picks come back as they are, once they are whole pieces and (`exact`) add up to the line.
    Prefilled ones are fitted to the stock there is now, leaving `spare` (what other lines chose) for
    last. With the shop's bins switched off a tab left open may still send some: they are ignored, and a
    lone `bin_id` only says where to start, as it did before the picker.
    `rows` and `warehouse_id` keep a stock document to its own warehouse."""
    from backend.models import StockLevel as L
    from backend.models import StorageBin
    from backend.services import stock_consume
    from backend.services import warehouses as _wh
    if not picks and not spare:
        return None
    if not await enabled(db, org_id):
        if not isinstance(picks, Single):
            return None
        picks, spare = Prefilled(picks), None
    if is_chosen(picks):
        stock_rows.check_whole(part, *(q for _b, q in picks))
        if exact:
            check_total(picks, qty, part.name)
        await stock_consume.lock_rows(db, part.id, location_id)
        return picks
    picks = picks or ()
    try:
        stock_rows.check_whole(part, *(q for _b, q in picks))
    except HTTPException:      # half a piece from a bin: nobody chose that, so the usual order
        picks = ()
    await stock_consume.lock_rows(db, part.id, location_id)
    q = (select(L.id, L.bin_id, L.warehouse_id, L.location_id, L.qty_available, StorageBin.warehouse_id.label("bin_wh"))
         .outerjoin(StorageBin, StorageBin.id == L.bin_id)
         .where(L.part_id == part.id, L.location_id == location_id, L.qty_available > 0,
                or_(L.bin_id.is_(None), StorageBin.active == True)))  # noqa: E712
    reach = await _wh.reach_to_move(db)
    if reach is not None:
        q = q.where(_wh.reach_clause(reach))
    loose = None if rows is None else {r.id for r in rows}
    held: dict = {}
    for r in stock_rows.in_order((await db.execute(q)).all()):
        ours = warehouse_id is None or r.bin_wh in (None, warehouse_id) if r.bin_id else loose is None or r.id in loose
        if ours:
            held[r.bin_id] = held.get(r.bin_id, 0.0) + float(r.qty_available)
    if total(held.items()) + _EPS < qty:
        return None
    out, left = Prefilled(), float(qty)
    got: dict = {}
    free = {b: max(n - (spare or {}).get(b, 0.0), 0.0) for b, n in held.items()}
    for room, wants in ((free, picks), (free, held.items()), (held, held.items())):
        for b, want in wants:
            take = min(want, room.get(b, 0.0) - got.get(b, 0.0), left)
            if take > _EPS:
                got[b] = got.get(b, 0.0) + take
                left -= take
    out.extend(got.items())
    return out


async def draw(db, org_id: str, part, location_id: str, picks, *, rows=None,
               warehouse_id: Optional[str] = None) -> list:
    """Take each pick out of its own bin; returns [(bin, qty), …]. `rows` limits the unbinned stock, and
    `warehouse_id` the bins, to a stock document's warehouse."""
    drawn: list = []
    for bin_id, qty in picks:
        if bin_id:
            b = await stock_rows.check_bin(db, org_id, location_id, bin_id)
            if warehouse_id and b.warehouse_id not in (None, warehouse_id):
                raise HTTPException(409, f"Bin {b.name} is in another warehouse. Choose a bin of this one.")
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


async def any_gone(db, org_id: str, location_id: str, picks) -> bool:
    """Is one of these bins deleted, or no longer at this location?"""
    from backend.models import StorageBin
    ids = {b for b, _q in picks if b}
    found = (await db.execute(select(func.count()).select_from(StorageBin).where(
        StorageBin.id.in_(ids), StorageBin.org_id == org_id, StorageBin.location_id == location_id,
        StorageBin.active == True))).scalar() if ids else 0  # noqa: E712
    return found < len(ids)


async def bins_of(db, part_ids, location_id: Optional[str] = None) -> dict:
    """{part_id: [{bin_id, bin, location_id, available, whole}, …]} with stock (at one location, or everywhere
    the person can reach), in the order a line with no choice is drawn, so a screen can prefill what
    the server would take."""
    from backend.models import Part, StockLevel, StorageBin
    from backend.services import warehouses as _wh
    if not part_ids:
        return {}
    q = select(StockLevel).where(StockLevel.part_id.in_(list(part_ids)), StockLevel.qty_available > 0)
    if location_id:
        q = q.where(StockLevel.location_id == location_id)
    reach = await _wh.reach_to_move(db)
    if reach is not None:
        q = q.where(_wh.reach_clause(reach))
    found = (await db.execute(q)).scalars().all()
    ids = {r.bin_id for r in found if r.bin_id}
    names = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(ids)))).all()) if ids else {}
    units = dict((await db.execute(select(Part.id, Part.uom).where(
        Part.id.in_({r.part_id for r in found})))).all()) if found else {}
    out: dict = {}
    for r in stock_rows.in_order(found):
        row = out.setdefault(r.part_id, {}).setdefault((r.location_id, r.bin_id), {
            "bin_id": r.bin_id, "bin": names.get(r.bin_id), "location_id": r.location_id, "available": 0.0,
            "whole": stock_rows.is_counted(units.get(r.part_id))})
        row["available"] += float(r.qty_available or 0)
    return {pid: list(rows.values()) for pid, rows in out.items()}


async def enabled(db, org_id: str) -> bool:
    """The shop's "Shelf and bin locations" setting."""
    from backend.models import Organisation
    return bool((await db.execute(select(Organisation.inv_enable_bins).where(
        Organisation.id == org_id))).scalar_one_or_none())


async def put_in(db, org_id: str, bin_id: Optional[str]) -> Optional[str]:
    """The bin named for stock coming in; ignored while the shop's bins are off."""
    return bin_id if bin_id and await enabled(db, org_id) else None


async def guard(db, current, action: str, location_id: str, bin_ids, *, auto=()):
    """May this person do `action` in the warehouses of these bins (none named: the location's default
    one)? Returns the warehouse the stock lands in or leaves first. `auto` are bins a screen filled in:
    one that is gone or elsewhere is passed over, as it is when the stock moves."""
    from backend.models import StorageBin
    from backend.services import warehouses as _wh
    first = None
    auto = {x for x in auto if x}
    if auto:
        bin_ids = [*bin_ids, *sorted((await db.execute(select(StorageBin.id).where(
            StorageBin.id.in_(auto), StorageBin.org_id == current.org_id, StorageBin.location_id == location_id,
            StorageBin.active == True))).scalars().all())]  # noqa: E712
    for b in dict.fromkeys(x for x in bin_ids if x) or [None]:
        at = None
        if b:
            await stock_rows.check_bin(db, current.org_id, location_id, b)
            at = await stock_rows.warehouse_for(db, location_id, b)
        w = await _wh.guard_action(db, current, action, warehouse_id=at, location_id=location_id)
        first = first or w
    return first


async def taken_for_order(db, order_id: str) -> dict:
    """{part_id: [bin name, …]} a job's products came out of and haven't gone back to (its movements),
    ending in "outside a bin" when some of it was in none."""
    from backend.models import ClientReturn, StockMovement, StorageBin
    back = select(ClientReturn.id).where(ClientReturn.order_id == order_id)
    rows = (await db.execute(select(StockMovement.part_id, StorageBin.name, func.sum(StockMovement.qty))
                             .outerjoin(StorageBin, StorageBin.id == StockMovement.bin_id)
                             .where(or_(and_(StockMovement.ref_type == "order", StockMovement.ref_id == order_id),
                                        and_(StockMovement.ref_type == "client_return",
                                             StockMovement.ref_id.in_(back))),
                                    StockMovement.movement_type.in_(("use", "return")))
                             .group_by(StockMovement.part_id, StorageBin.name)
                             .order_by(StorageBin.name))).all()
    out: dict = {}
    for pid, name, q in rows:
        if float(q or 0) < -_EPS:
            out.setdefault(pid, []).append(name)
    return {pid: sorted(n for n in names if n) + ["outside a bin"] * (None in names)
            for pid, names in out.items() if any(names)}
