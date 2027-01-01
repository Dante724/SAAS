"""Builds 87/88 — supplier returns and write-off documents.

Both were previously fire-and-forget stock movements, which meant a mistake could
never be corrected — you had to post a compensating adjustment and the history lied.
Orderry models each as a **document**:

  * **Return to supplier** — the mirror of a posting. Stock leaves; the money is
    credited back to the supplier's balance or refunded to a cashbox. A return whose
    payment has already been made can't be deleted until that payment is removed.
  * **Write-off** — deleting the document **restores the stock**. Lines carry comments
    that are internal by default but can be made visible to the client.
"""
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import paging as _paging
from backend.db.database import get_db
from backend.models import (
    Employee,
    Part,
    PurchaseReturn,
    PurchaseReturnLine,
    SerializedItem,
    StockLevel,
    StockMovement,
    Supplier,
    WriteOff,
    WriteOffLine,
    StorageBin,
)
from backend.services import bin_picks, scoping
from backend.services import serial_log
from backend.services import warehouses as wh
from backend.services import stock_layers, stock_places, stock_rows
from backend.services.owned import problem
from backend.services import stock_posting
from backend.services.auth import get_current_employee, require_perm
from backend.services.batching import names_by_id, rows_by
from backend.services.money import claim_status, q2
from backend.services.dates import now_utc, shop_today
from backend.services.money import Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/stock-docs", tags=["inventory"])


class DocLine(BaseModel):
    part_id: str
    qty: Qty = 1
    unit_cost: Optional[float] = None

    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        # a negative qty passed _take_stock's "have < qty" check and ADDED stock
        if v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("unit_cost")
    @classmethod
    def _cost_non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("Cost can't be negative")
        return v
    serialized_item_id: Optional[str] = None
    bin_id: Optional[str] = None
    bins: Optional[list[bin_picks.BinPick]] = Field(None, max_length=200)   # the bins chosen, one quantity each
    comment: Optional[str] = None
    comment_public: bool = False


def _picks(ln: DocLine, unit) -> Optional[list]:
    """The bins chosen on a line. A serial unit comes out of its own bin, whatever the line says."""
    return None if unit is not None else bin_picks.merged(ln.bins, ln.bin_id, ln.qty)


async def _my_docs(db: AsyncSession, current, model) -> list:
    """The documents of places this person works with, as conditions (none for an unrestricted role).
    One whose warehouse was deleted since is still found by where it stood."""
    from backend.models import Warehouse
    places = await stock_places.places_for(db, current)
    if places.all:
        return []
    return [or_(model.warehouse_id.is_(None), model.warehouse_id.in_(select(Warehouse.id).where(
        Warehouse.org_id == current.org_id, *places.stock(Warehouse.location_id, Warehouse.id))))]


async def _page(db: AsyncSession, q, model, skip: int, limit: int) -> tuple[list, int]:
    """One page of documents, newest first, and how many there are in all."""
    total = (await db.execute(select(func.count()).select_from(q.with_only_columns(model.id).subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(*stock_rows.newest(model.created_at, model.number), model.id)
                             .offset(skip).limit(_paging.clamp(limit)))).scalars().all()
    return list(rows), total


def _holds(line, doc_id, model, like: str):
    """Documents with a product like this on a line."""
    return model.id.in_(select(doc_id).join(Part, Part.id == line.part_id).where(
        or_(Part.name.ilike(like), Part.sku.ilike(like))))


def _stands_at(model, like: str):
    from backend.models import Location, Warehouse
    return model.warehouse_id.in_(select(Warehouse.id).join(Location, Location.id == Warehouse.location_id).where(
        or_(Location.name.ilike(like), Warehouse.name.ilike(like))))


async def _may_note(db: AsyncSession, current, doc) -> None:
    """May this person correct what the document says? Its stock stays where it is, so a warehouse that was
    deleted since doesn't stand in the way."""
    w = await wh.of_document(db, current.org_id, doc.warehouse_id)
    if w is not None and w.deleted_at is None:
        await wh.guard_action(db, current, "writeoff", warehouse=w)


async def _goes_back_to(db: AsyncSession, current, doc, into: Optional[str]):
    """The warehouse an undo puts the stock in: the document's own. One deleted since can't take it, so the
    person is offered the location's default warehouse and answers with `into`."""
    from backend.models import Location
    w = await wh.of_document(db, current.org_id, doc.warehouse_id)
    if w is None or w.deleted_at is None:
        return await wh.guard_action(db, current, "writeoff", warehouse=w, warehouse_id=doc.warehouse_id)
    await wh.guard_person(db, current, "writeoff", w)
    main = await wh.default_for_location(db, current.org_id, w.location_id)
    if main is None:
        raise problem(409, f"“{w.name}” was deleted, so this stock has nowhere to go back to. Restore the warehouse "
                           f"in Settings › Warehouses first.", code="warehouse_deleted")
    if into != main.id:
        at = (await db.execute(select(Location.name).where(Location.id == main.location_id))).scalar()
        raise problem(409, f"“{w.name}” was deleted, so this stock can't go back there. It can go to "
                           f"“{main.name}” at {at} instead.", code="warehouse_deleted", into=main.id, into_name=main.name)
    return await wh.guard_action(db, current, "writeoff", warehouse=main)


async def _lock_for_doc(db: AsyncSession, part_ids, location_id: str) -> None:
    """Take the product locks (id order) and the location's stock-row locks (part_id, then id) BEFORE
    a document touches stock. A bulk adjust locks in the same order, so a write-off, supplier return or
    transfer running beside one on the same products can no longer take the row locks in the opposite
    order and deadlock (which Postgres breaks with a 500)."""
    pids = sorted({p for p in part_ids if p})
    if not pids:
        return
    await stock_posting.lock_parts(db, pids)
    await db.execute(select(StockLevel.id).where(
        StockLevel.part_id.in_(pids),
        StockLevel.location_id == location_id,
    ).order_by(StockLevel.part_id, StockLevel.id).with_for_update())


async def _stock_rows(db: AsyncSession, part_id: str, warehouse) -> list[StockLevel]:
    # Prefer warehouse-keyed rows; fall back to the location-level rows that postings, sales
    # and PO receipts actually write (they key StockLevel by location_id, warehouse_id NULL).
    # 144bg: without this, write-offs/transfers read an empty warehouse-only row set and 409.
    # ii144a: a product can sit in several rows (one per bin) — return them all.
    # Never another warehouse's stock at the same address: a bin's row carries no warehouse, its bin does.
    tagged = (await db.execute(select(StockLevel).where(
        StockLevel.part_id == part_id,
        StockLevel.warehouse_id == warehouse.id))).scalars().all()
    here = await stock_rows.rows(db, part_id, warehouse.location_id)
    ids = {r.bin_id for r in here if r.bin_id}
    bin_wh = dict((await db.execute(select(StorageBin.id, StorageBin.warehouse_id).where(
        StorageBin.id.in_(ids)))).all()) if ids else {}
    loose = [r for r in tagged if r.bin_id is None and (r.qty_available or 0) > 0] \
        or [r for r in here if r.bin_id is None and r.warehouse_id is None]
    rows = loose + [r for r in here if r.bin_id and bin_wh.get(r.bin_id) in (None, warehouse.id)]
    return stock_rows.in_order(rows)      # the query has no order: the same bin is drawn every time


async def _take_stock(db: AsyncSession, part_id: str, warehouse, qty: float, *,
                      doc: str, bin_id: Optional[str] = None, picks: Optional[list] = None,
                      spare: Optional[dict] = None, layer_cost: Optional[dict] = None,
                      batch_id: Optional[str] = None) -> list:
    """Take the stock off the shelf and its cost layers; returns [(bin, qty), …] actually drawn.
    `picks` are the bins a person chose (`bin_picks`): exactly those, or 409. `bin_id` is only where to
    start (a serial unit's own bin, the bin a corrected line used). When `layer_cost` (a dict) is
    passed, it is filled with {"units", "cost", "chunks"}: the units actually drawn from cost layers and
    what those specific units cost — so a return can credit what was paid, not the moving average
    (H-04), and an undo can put them back at it. `batch_id`: a serial unit's own layer."""
    if picks or spare:
        part = (await db.execute(select(Part).where(Part.id == part_id))).scalar_one()
        picks = await bin_picks.settle(db, warehouse.org_id, part, picks, warehouse.location_id, qty, spare=spare,
                                       rows=await _stock_rows(db, part_id, warehouse), warehouse_id=warehouse.id)
    if picks:
        drawn = await bin_picks.draw(db, warehouse.org_id, part, warehouse.location_id, picks,
                                     rows=await _stock_rows(db, part_id, warehouse), warehouse_id=warehouse.id)
        await _deplete_batches_fefo(db, part_id, warehouse, qty, layer_cost=layer_cost, batch_id=batch_id)
        return drawn
    if bin_id:
        await stock_rows.check_bin(db, warehouse.org_id, warehouse.location_id, bin_id)
    rows = await _stock_rows(db, part_id, warehouse)
    if bin_id and not any(r.bin_id == bin_id for r in rows):
        # bin rows are never warehouse-tagged: a named bin is always part of what can be drawn
        brow = await stock_rows.row_for(db, part_id, warehouse.location_id, bin_id)
        if brow is not None:
            rows.append(brow)
    try:      # guarded per-row decrements, the named bin first
        drawn = await stock_rows.draw(db, part_id, warehouse.location_id, qty, bin_id=bin_id, only=rows)
    except stock_rows.NotEnoughStock as e:
        name = (await db.execute(select(Part.name).where(Part.id == part_id))).scalar_one_or_none()
        raise HTTPException(
            409, f"Only {e.have:g} of “{name}” in this warehouse. Can't {doc} {qty:g}.")
    await _deplete_batches_fefo(db, part_id, warehouse, qty, layer_cost=layer_cost, batch_id=batch_id)
    return stock_rows.per_bin(drawn)


async def _deplete_batches_fefo(db: AsyncSession, part_id: str, warehouse, qty: float, *,
                                layer_cost: Optional[dict] = None, batch_id: Optional[str] = None) -> None:
    """First-Expired-First-Out batch depletion: the layers with the nearest expiry go first, so the
    expiration report doesn't keep flagging stock that has already left.

    Audit INV-02: through the one layer service (`stock_consume`) — the warehouse's layers plus the
    location's untagged ones (older data; they were never drained before), locked and read fresh
    (two documents at once each wrote qty_remaining from what they read). Units no layer covers
    (stock from before cost layers) need nothing more: the caller already took them off the shelf.
    `layer_cost`, when passed, is filled with the units drawn and their cost (H-04)."""
    from backend.services import stock_consume
    chunks: list = []
    units, cost = await stock_consume._consume_layers(db, warehouse.org_id, part_id, qty, warehouse.location_id,
                                                      fefo=True, warehouse_id=warehouse.id,
                                                      first_batch=batch_id, chunks=chunks)
    if layer_cost is not None:
        layer_cost["chunks"] = chunks
        layer_cost["units"] = units
        layer_cost["cost"] = cost


def _log_out(db, ln_part_id: str, w, drawn: list, chunks: list, *, movement_type: str, ref_type: str,
             doc_id: str, actor_id: str) -> None:
    """One movement per bin and cost: the record an undo reads to put the units back at the cost they
    left at: 0 when they were free, none when no layer covers them."""
    from datetime import timedelta
    rest = sum(q for _b, q in drawn) - sum(q for q, _c in chunks)
    stamp = now_utc()
    for i, (b, q, c) in enumerate(stock_layers.by_bin_and_cost(drawn, [*chunks, (max(rest, 0), None)])):
        db.add(StockMovement(
            part_id=ln_part_id, location_id=w.location_id, warehouse_id=w.id, bin_id=b,
            movement_type=movement_type, qty=-q, unit_cost=c, created_by_id=actor_id,
            ref_type=ref_type, ref_id=doc_id, created_at=stamp + timedelta(microseconds=i)))


async def _restore_batches(db: AsyncSession, part_id: str, warehouse, chunks: list, rest: float) -> None:
    """W3-C: units a document gives back go on the cost layers again, at the cost they left at: onto a
    layer there with that cost and room, else a layer of their own. `rest` (written before movements
    said the cost) goes on the newest layer with room, never above what a layer received."""
    from backend.services import stock_consume
    if chunks:
        await stock_layers.land(db, warehouse.org_id, part_id, warehouse.location_id, warehouse.id, chunks,
                                sum(q for q, _c in chunks), refill=True)
    if rest > 1e-9:
        await stock_consume.restore_layers(db, warehouse.org_id, part_id, warehouse.location_id, rest,
                                           warehouse_id=warehouse.id)


async def _blend_back(db: AsyncSession, part_id: str, qty: float, unit_cost: float) -> None:
    """Units coming back weigh into the moving average at the cost they were written off at, so stock
    bought in between doesn't reprice them."""
    from backend.services.money import q4
    part = (await db.execute(select(Part).where(Part.id == part_id)
                             .with_for_update(key_share=True).execution_options(populate_existing=True))).scalar_one()
    old = await stock_posting.known_cost(db, part)
    if abs(old - unit_cost) < 1e-4:
        return
    on_hand = max(float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
        StockLevel.part_id == part_id))).scalar() or 0), 0.0)
    part.avg_cost = q4((on_hand * old + qty * unit_cost) / (on_hand + qty))


async def _give_stock(db: AsyncSession, part_id: str, warehouse, qty: float,
                      location_id: Optional[str], bin_id: Optional[str] = None) -> None:
    """Into the bin's row when a bin is named, else in no bin, in the warehouse itself."""
    loc = location_id or warehouse.location_id
    if bin_id:
        await stock_rows.check_bin(db, warehouse.org_id, loc, bin_id)
    await stock_rows.add(db, part_id, loc, qty, bin_id=bin_id,
                         warehouse_id=None if bin_id else await stock_rows.elsewhere(db, loc, warehouse.id))


async def _still_out(db: AsyncSession, ref_type: str, doc_id: str, part_id: str) -> dict:
    """{bin: qty} a document took of a product and hasn't given back, in the order drawn. Its
    movements are the record: one per bin, so a line drawn from several bins goes back to each."""
    held: dict = {}
    for b, q in (await db.execute(select(StockMovement.bin_id, StockMovement.qty).where(
            StockMovement.ref_type == ref_type, StockMovement.ref_id == doc_id,
            StockMovement.part_id == part_id).order_by(StockMovement.created_at))).all():
        held[b] = held.get(b, 0.0) - float(q or 0)
    return held


async def _put_back(db: AsyncSession, w, ln, qty: float, *, ref_type: str, doc_id: str, movement_type: str,
                    actor_id: str, unit: Optional[SerializedItem] = None) -> None:
    """Give a document line's stock back to the bins it came from (a deleted bin's goes to the default
    bin), onto the cost layers, with one movement per bin. A line that names a serial unit goes back to
    the unit's own bin, and the unit with it."""
    line_bin = getattr(ln, "bin_id", None)
    held = await _still_out(db, ref_type, doc_id, ln.part_id)
    if unit is not None:
        parts = [(unit.bin_id, qty)]
    elif line_bin and line_bin not in held:     # written before movements named their bin
        parts = [(line_bin, qty)]
    else:
        if line_bin:       # this line's own bin gives back first
            held[line_bin] = held.pop(line_bin)
        parts, rest = stock_rows.pick_back(held, qty)
        parts.append((None, rest))
    moves = (await db.execute(select(StockMovement).where(
        StockMovement.ref_type == ref_type, StockMovement.ref_id == doc_id,
        StockMovement.part_id == ln.part_id).order_by(StockMovement.created_at))).scalars().all()
    taken = stock_layers.still_out_by_cost(moves)
    if unit is not None:      # its own cost first
        taken.sort(key=lambda t: t[1] is not None and abs(t[1] - float(unit.unit_cost or 0)) < 0.005)
    chunks, rest = stock_layers.last_first(taken, qty)
    known = [(q, c) for q, c in chunks if c is not None]
    rest += sum(q for q, c in chunks if c is None)
    # what the product's units cost on average when these left: a return's own price is the supplier's credit
    was = ln.unit_cost if ln.avg_cost is None and ref_type == "write_off" else ln.avg_cost
    if was or (known and not any(c for _q, c in known)):      # 0 counts when they were free, not when unknown
        await _blend_back(db, ln.part_id, qty, float(was or 0))
    landed = await stock_rows.landing(db, w.org_id, w.location_id, parts, warehouse_id=w.id)
    for b, q in landed:
        await _give_stock(db, ln.part_id, w, q, w.location_id, bin_id=b)
    for b, q, c in stock_layers.by_bin_and_cost(landed, [*known, (rest, None)]):
        db.add(StockMovement(
            part_id=ln.part_id, location_id=w.location_id, warehouse_id=w.id, bin_id=b, unit_cost=c,
            movement_type=movement_type, qty=q, created_by_id=actor_id, ref_type=ref_type, ref_id=doc_id))
    if unit is not None:
        stock_rows.place_units([unit], landed)
    await _restore_batches(db, ln.part_id, w, known, rest)


async def _cost(db: AsyncSession, part_id: str, given: Optional[float]) -> Decimal:
    # The credit per unit is what the product actually cost (its moving-average, else its cost
    # price). An explicit unit_cost may lower that (a supplier who credits less than we paid), but
    # never inflate it — B-04: a made-up 99,999 "return" used to turn a 2-dollar part into drawer
    # cash. DocLine already rejects negative values.
    p = (await db.execute(select(Part).where(Part.id == part_id))).scalar_one_or_none()
    from backend.services.stock_posting import known_cost
    recorded = Decimal(str(await known_cost(db, p) if p else 0))
    if given is None:
        return recorded
    asked = Decimal(str(given))
    # Only cap when the product has a recorded cost to check against — an untracked-cost product
    # keeps the agreed credit the supplier gives. Where a cost IS known, the credit can't inflate
    # past it (B-04: a 2-dollar part was "returned" at 99,999 to mint drawer cash).
    if recorded > 0 and asked > recorded + Decimal("0.01"):
        raise HTTPException(422, f"A return can credit at most the recorded cost "
                                 f"({recorded:.2f}) per unit, not {asked:.2f}.")
    return asked


async def _assert_free(db: AsyncSession, part: Part, w, qty: float, *, doc: str) -> None:
    """H-10: a write-off or return to supplier may only take FREE stock — on-hand minus what is
    held for jobs. Taking reserved units out from under a job (the till already blocks this) left
    the job short and the shelf showing more reserved than it held. Release the hold first."""
    available, reserved = await stock_rows.totals(db, part.id, w.location_id)
    free = available - reserved
    # Only block the genuinely-reserved band (free < qty <= on-hand). An over-draw past on-hand
    # falls through to the normal not-enough-stock refusal downstream.
    if float(qty) > free + 1e-9 and float(qty) <= available + 1e-9:
        raise HTTPException(
            409, f"Can't {doc} {float(qty):g} of “{part.name}”. Only {max(free, 0):g} are free: "
                 f"the rest are reserved for a job. Release the hold first.")


async def _return_credit(db: AsyncSession, part_id: str, given: Optional[float], qty: float,
                         layer_cost: dict) -> Decimal:
    """H-04 — a supplier return credits the ORIGINAL purchase price of the units returned: the
    actual cost drawn from their FIFO/FEFO cost layers (two lots bought at 100 and 200 credit 100
    and 200, not the 150 moving average). Units no layer covers (stock from before cost layers)
    fall back to the recorded cost. An explicit unit_cost may lower the credit (a supplier who
    gives back less), never inflate it past what was paid (B-04); an untracked-cost product keeps
    whatever credit was agreed."""
    from backend.services.stock_posting import known_cost
    p = (await db.execute(select(Part).where(Part.id == part_id))).scalar_one_or_none()
    recorded = Decimal(str(await known_cost(db, p) if p else 0))
    q = Decimal(str(qty))
    drawn_units = Decimal(str(layer_cost.get("units", 0)))
    drawn_cost = Decimal(str(layer_cost.get("cost", 0)))
    uncovered = max(q - drawn_units, Decimal("0"))
    actual_total = drawn_cost + uncovered * recorded
    per_unit = (actual_total / q) if q > 0 else recorded
    if given is None:
        return per_unit.quantize(Decimal("0.0001"))
    asked = Decimal(str(given))
    # Cap at what was actually paid for these units (B-04); an untracked product (no cost known)
    # keeps the agreed credit.
    if per_unit > 0 and asked > per_unit + Decimal("0.01"):
        raise HTTPException(422, f"A return can credit at most what was paid "
                                 f"({per_unit:.2f}) per unit, not {asked:.2f}.")
    return asked


# ══ Build 87: returns to supplier ════════════════════════════════════════════
class ReturnIn(BaseModel):
    supplier_id: Optional[str] = None
    warehouse_id: Optional[str] = None
    location_id: Optional[str] = None      # compatibility shim
    settlement: str = "balance"            # balance|cash
    account_id: Optional[str] = None
    note: Optional[str] = None
    lines: list[DocLine]


def _ser_return(r: PurchaseReturn, lines: list[PurchaseReturnLine], costs: bool = True) -> dict:
    # A return is valued at supplier cost, so its totals are cost — hidden from a role without the
    # purchase-price right (the middleware already drops unit_cost; "total" it can't judge in general).
    d = {"id": r.id, "number": r.number, "warehouse_id": r.warehouse_id,
         "supplier_id": r.supplier_id, "settlement": r.settlement,
         "account_id": r.account_id,
         "status": r.status, "paid": r.paid, "note": r.note,
         "created_at": r.created_at.isoformat() if r.created_at else None,
         "lines": [{"id": ln.id, "part_id": ln.part_id, "qty": ln.qty,
                    **({"unit_cost": float(ln.unit_cost or 0), "total": float(ln.total or 0)} if costs else {}),
                    "serialized_item_id": ln.serialized_item_id} for ln in lines]}
    if costs:
        d["total"] = float(r.total or 0)
    return d


@router.get("/returns")
async def list_returns(
    supplier_id: Optional[str] = None,
    warehouse_id: Optional[str] = None,
    search: Optional[str] = Query(None, max_length=200),
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    q = select(PurchaseReturn).where(PurchaseReturn.org_id == current.org_id,
                                     PurchaseReturn.status != "deleted", *await _my_docs(db, current, PurchaseReturn))
    if supplier_id:
        q = q.where(PurchaseReturn.supplier_id == supplier_id)
    if warehouse_id:
        q = q.where(PurchaseReturn.warehouse_id == warehouse_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(PurchaseReturn.number.ilike(like), PurchaseReturn.note.ilike(like),
                        PurchaseReturn.supplier_id.in_(select(Supplier.id).where(Supplier.name.ilike(like))),
                        _stands_at(PurchaseReturn, like),
                        _holds(PurchaseReturnLine, PurchaseReturnLine.return_id, PurchaseReturn, like)))
    rows, total = await _page(db, q, PurchaseReturn, skip, limit)
    lines = await rows_by(db, PurchaseReturnLine, PurchaseReturnLine.return_id, [r.id for r in rows])
    from backend.services.redact import can_see_costs
    costs = await can_see_costs(db, current)
    first = await _first_names(db, current, lines)
    sups = await names_by_id(db, Supplier.id, Supplier.name, [r.supplier_id for r in rows],
                             org_col=Supplier.org_id, org_id=current.org_id)
    at = await _places(db, current, rows)
    return {"items": [{**_ser_return(r, lines.get(r.id, []), costs), **_summary(lines.get(r.id, []), first),
                       "supplier_name": sups.get(r.supplier_id), "location_name": at.get(r.warehouse_id)}
                      for r in rows], "total": total}


async def _places(db, current, docs) -> dict:
    """{warehouse id: the location it stands at}. Every location's own warehouse is called "Main stock"."""
    from backend.models import Location, Warehouse
    ids = {d.warehouse_id for d in docs if d.warehouse_id}
    return dict((await db.execute(select(Warehouse.id, func.coalesce(Location.name, Warehouse.name)).outerjoin(
        Location, Location.id == Warehouse.location_id).where(
        Warehouse.id.in_(ids), Warehouse.org_id == current.org_id))).all()) if ids else {}


def _summary(lines: list, names: dict) -> dict:
    """What a list row says about a document's lines: the first product, how many more, units in all."""
    if not lines:
        return {"part_name": None, "qty": 0}
    first = names.get(lines[0].part_id, "Item")
    return {"part_name": first if len(lines) == 1 else f"{first} +{len(lines) - 1} more",
            "qty": sum((ln.qty or 0) for ln in lines)}


async def _first_names(db, current, by_doc: dict) -> dict:
    return await names_by_id(db, Part.id, Part.name, [ls[0].part_id for ls in by_doc.values() if ls],
                             org_col=Part.org_id, org_id=current.org_id)


async def _one_doc(db, current, model, doc_id: str, gone: str, *, lock: bool = False):
    """One document, or 404; 403 when it belongs to a warehouse this person can't reach."""
    q = select(model).where(model.id == doc_id, model.org_id == current.org_id)
    doc = (await db.execute(q.with_for_update().execution_options(populate_existing=True) if lock else q)
           ).scalar_one_or_none()
    if doc is None or doc.status == "deleted":
        raise HTTPException(404, gone)
    if (await db.execute(select(model.id).where(model.id == doc.id, *await _my_docs(db, current, model)))).scalar() is None:
        raise scoping.forbid(scoping.OUT_OF_SCOPE_LOCATION)
    return doc


async def _with_names(db, current, d: dict, doc) -> dict:
    """The document as its drawer shows it: product, place, person and supplier by name."""
    from backend.models import Location, Warehouse
    names = await names_by_id(db, Part.id, Part.name, [ln["part_id"] for ln in d["lines"]],
                              org_col=Part.org_id, org_id=current.org_id)
    ids = {ln["serialized_item_id"] for ln in d["lines"] if ln["serialized_item_id"]}
    serials = dict((await db.execute(select(SerializedItem.id, SerializedItem.serial_number).where(
        SerializedItem.id.in_(ids), SerializedItem.org_id == current.org_id))).all()) if ids else {}
    for ln in d["lines"]:
        ln["part_name"] = names.get(ln["part_id"])
        ln["serial"] = serials.get(ln["serialized_item_id"])
    place = (await db.execute(select(Warehouse.name, Location.name).outerjoin(
        Location, Location.id == Warehouse.location_id).where(Warehouse.id == doc.warehouse_id))).first()
    d["warehouse_name"], d["location_name"] = place if place else (None, None)
    d["created_by"] = (await db.execute(select(Employee.name).where(
        Employee.id == doc.created_by_id, Employee.org_id == current.org_id))).scalar()
    return d


@router.get("/returns/{return_id}")
async def get_return(
    return_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    doc = await _one_doc(db, current, PurchaseReturn, return_id, "Return not found")
    lines = (await db.execute(select(PurchaseReturnLine).where(PurchaseReturnLine.return_id == doc.id))).scalars().all()
    from backend.services.redact import can_see_costs
    d = await _with_names(db, current, _ser_return(doc, lines, await can_see_costs(db, current)), doc)
    d["supplier_name"] = (await db.execute(select(Supplier.name).where(
        Supplier.id == doc.supplier_id, Supplier.org_id == current.org_id))).scalar()
    return d


class ReturnPatch(BaseModel):
    note: Optional[str] = Field(None, max_length=2000)


@router.patch("/returns/{return_id}")
async def edit_return(
    return_id: str, data: ReturnPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """The note can be corrected. Stock and money can't be edited in place: undo the return and enter it again."""
    doc = await _one_doc(db, current, PurchaseReturn, return_id, "Return not found", lock=True)
    await _may_note(db, current, doc)
    if "note" in data.model_fields_set:
        doc.note = (data.note or "").strip() or None
    await db.commit()
    return await get_return(return_id, db, current)


@router.post("/returns", status_code=201)
async def create_return(
    data: ReturnIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of moving the
    stock again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "stock_docs.return", data,
                          lambda: _create_return(data, db, current))


async def _create_return(data: ReturnIn, db: AsyncSession, current: Employee):
    if not data.lines:
        raise HTTPException(400, "A return needs at least one line")
    if data.settlement not in ("balance", "cash"):
        raise HTTPException(422, "settlement must be balance|cash")
    # B-04: a cash refund puts real money in the till, so it names a supplier and needs a finance
    # right — the stock-keeping right alone can't turn stock into drawer cash. (A balance return
    # only credits the supplier's AP, so it stays on the inventory right.)
    if data.settlement == "cash":
        if not data.supplier_id:
            raise HTTPException(422, "Choose the supplier the cash refund comes from")
        if not data.account_id:
            raise HTTPException(422, "Choose the account the refund goes into")
        from backend.services.auth import assert_perm
        await assert_perm(db, current, "can_create_incomes")
    w = await wh.guard_action(db, current, "writeoff",
                              warehouse_id=data.warehouse_id, location_id=data.location_id)
    if not w:
        raise HTTPException(422, "Pick a location")
    if data.supplier_id:
        sup = (await db.execute(select(Supplier).where(
            Supplier.id == data.supplier_id,
            Supplier.org_id == current.org_id))).scalar_one_or_none()
        if not sup:
            raise HTTPException(404, "Supplier not found")

    from backend.services.numbering import next_number
    try:
        number = await next_number(db, current.org_id, "purchase_return")
    except Exception:
        number = None

    doc = PurchaseReturn(
        org_id=current.org_id, number=number, warehouse_id=w.id,
        supplier_id=data.supplier_id, settlement=data.settlement,
        account_id=data.account_id, note=data.note, created_by_id=current.id)
    db.add(doc)
    await db.flush()
    await _lock_for_doc(db, (ln.part_id for ln in data.lines), w.location_id)

    total = Decimal("0")
    for at, ln in enumerate(data.lines):
        part = (await db.execute(select(Part).where(
            Part.id == ln.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not part:
            raise HTTPException(404, "Product not found")
        await stock_rows.require_tracked(db, part, doing="there is nothing to return")
        stock_rows.check_whole(part, ln.qty)
        unit = None
        if ln.serialized_item_id or part.serialized:
            # council M8: same rule as a write-off — a serialized product's line names its unit,
            # which must be in stock here. Before this the aggregate left and the IMEI stayed live.
            unit = (await db.execute(select(SerializedItem).where(
                SerializedItem.id == ln.serialized_item_id, SerializedItem.org_id == current.org_id,
                SerializedItem.part_id == ln.part_id).with_for_update())).scalar_one_or_none() \
                if ln.serialized_item_id else None
            if part.serialized and (unit is None or ln.qty != 1):
                raise HTTPException(422, f"Return “{part.name}” one unit per line, naming its IMEI / serial")
            if unit is not None and (unit.status != "in_stock" or unit.location_id != w.location_id):
                raise HTTPException(409, f"{unit.serial_number} isn't in stock here")
        await _assert_free(db, part, w, ln.qty, doc="return")   # H-10: don't take job-reserved units
        # H-04: draw first, capturing the cost of the units actually drawn from their layers, so the
        # credit is the original purchase price of those units, not the product's moving average.
        drawn_cost: dict = {}
        average = await stock_posting.known_cost(db, part)      # before the units leave
        drawn = await _take_stock(db, ln.part_id, w, ln.qty, doc="return",
                                  bin_id=unit.bin_id if unit else None, picks=_picks(ln, unit),
                                  spare=None if unit else bin_picks.chosen_in(data.lines[at + 1:], ln.part_id),
                                  layer_cost=drawn_cost, batch_id=unit.batch_id if unit else None)
        cost = await _return_credit(db, ln.part_id, ln.unit_cost, ln.qty, drawn_cost)
        if unit is not None:
            unit.status = "written_off"
            serial_log.record(db, unit, "returned", ref_type="purchase_return", ref_id=doc.id,
                              label="Returned to the supplier", actor_id=current.id)
        line_total = cost * Decimal(str(ln.qty))
        total += line_total
        db.add(PurchaseReturnLine(
            return_id=doc.id, part_id=ln.part_id, serialized_item_id=ln.serialized_item_id,
            avg_cost=average, qty=ln.qty, unit_cost=cost, total=line_total))
        _log_out(db, ln.part_id, w, drawn, drawn_cost["chunks"], movement_type="return_to_supplier",
                 ref_type="purchase_return", doc_id=doc.id, actor_id=current.id)

    doc.total = total
    # settlement: credit the supplier's balance, or take cash back from an account
    if data.settlement == "balance" and data.supplier_id:
        sup = (await db.execute(select(Supplier).where(
            Supplier.id == data.supplier_id))).scalar_one()
        # 144ax: single write-path — a return means we owe them less (−total). Column + ledger
        # move together through one helper so they can never drift.
        from backend.services.ledger import adjust_supplier_ap
        await adjust_supplier_ap(db, current.org_id, sup, -float(total), entry_type="purchase_return",
                                 note=f"Return {doc.number or ''}".strip(),
                                 ref_type="purchase_return", ref_id=doc.id, created_by_id=current.id)
    elif data.settlement == "cash" and data.account_id:
        # 144av: supplier refunds us in cash → money lands in the chosen cashbox. Previously the
        # account_id was accepted and silently dropped, so the refund never hit the books.
        from backend.routers.cash import post_transaction
        await post_transaction(db, current.org_id, data.account_id, "income", float(total),
                               comment=f"Cash refund for return {doc.number or ''}".strip(),
                               ref_type="purchase_return", ref_id=doc.id, employee_id=current.id)
        doc.paid = True
    await db.commit()
    await db.refresh(doc)
    lines = (await db.execute(select(PurchaseReturnLine).where(
        PurchaseReturnLine.return_id == doc.id))).scalars().all()
    from backend.services.redact import can_see_costs
    return _ser_return(doc, lines, await can_see_costs(db, current))


@router.delete("/returns/{return_id}")
async def delete_return(
    return_id: str,
    into: Optional[str] = None,      # its warehouse was deleted since: the one to use instead
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Deleting a return puts the stock back. If the supplier has already paid the
    refund out, the payment has to go first — otherwise the books would drift."""
    doc = await _one_doc(db, current, PurchaseReturn, return_id, "Return not found")
    if doc.paid:
        raise HTTPException(
            409, "This return has been paid. Delete the payment first, then the return.")
    w = await _goes_back_to(db, current, doc, into)
    # Claim the delete before giving stock back, so a second identical request does nothing.
    # `paid` re-checked in the same statement: a payment that lands in between must win.
    if not await claim_status(db, doc, doc.status, "deleted", where=(PurchaseReturn.paid.isnot(True),)):
        raise HTTPException(409, "This return just changed (deleted or paid). Refresh and try again.")

    lines = (await db.execute(select(PurchaseReturnLine).where(
        PurchaseReturnLine.return_id == doc.id))).scalars().all()
    # Lock in the same order the create paths and a bulk adjust use, BEFORE putting stock back —
    # otherwise undoing a return beside a bulk adjust on the same products can deadlock (500).
    await _lock_for_doc(db, (ln.part_id for ln in lines), w.location_id)
    for ln in lines:
        unit = None
        if ln.serialized_item_id:
            # INV-05: a unit that is back in stock some other way (a stocktake found it) isn't restored twice
            unit = (await db.execute(select(SerializedItem).where(
                SerializedItem.id == ln.serialized_item_id, SerializedItem.org_id == current.org_id,
                SerializedItem.part_id == ln.part_id).with_for_update())).scalar_one_or_none()
            if unit is None or unit.status != "written_off":
                continue
            unit.status = "in_stock"
        await _put_back(db, w, ln, ln.qty, ref_type="purchase_return", doc_id=doc.id,
                        movement_type="return_reverted", actor_id=current.id, unit=unit)
        if unit is not None:      # after the move: the passport line says which bin it is in
            serial_log.record(db, unit, "restored", ref_type="purchase_return", ref_id=doc.id,
                              label="Supplier return deleted", actor_id=current.id)
    # 144ax: only a BALANCE-settled return ever moved the AP balance on create, so only that
    # reverses it here. (Previously the column was bumped unconditionally — a cash-settled return,
    # which is paid from the cashbox, had its deletion wrongly inflate the AP balance with no
    # matching ledger row → drift.) Single write-path keeps column + ledger in lockstep.
    if doc.supplier_id and doc.settlement == "balance":
        sup = (await db.execute(select(Supplier).where(
            Supplier.id == doc.supplier_id))).scalar_one_or_none()
        if sup is not None:
            from backend.services.ledger import adjust_supplier_ap
            await adjust_supplier_ap(db, current.org_id, sup, float(doc.total or 0), entry_type="purchase_return",
                                     note=f"Return {doc.number or ''} deleted".strip(),
                                     ref_type="purchase_return", ref_id=doc.id, created_by_id=current.id)
    await db.commit()
    return {"ok": True, "stock_restored": True}


# ══ Build 88: write-off documents ════════════════════════════════════════════
class WriteOffIn(BaseModel):
    warehouse_id: Optional[str] = None
    location_id: Optional[str] = None
    reason: Optional[str] = None
    note: Optional[str] = None
    lines: list[DocLine]


def _ser_wo(d: WriteOff, lines: list[WriteOffLine]) -> dict:
    return {"id": d.id, "number": d.number, "warehouse_id": d.warehouse_id,
            "reason": d.reason, "status": d.status, "note": d.note,
            "total_cost": float(d.total_cost or 0),
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "reverted_at": d.reverted_at.isoformat() if d.reverted_at else None,
            "lines": [{"id": ln.id, "part_id": ln.part_id, "qty": ln.qty,
                       "unit_cost": float(ln.unit_cost or 0), "bin_id": ln.bin_id,
                       "comment": ln.comment, "comment_public": ln.comment_public,
                       "serialized_item_id": ln.serialized_item_id} for ln in lines]}


@router.get("/write-offs")
async def list_write_offs(
    warehouse_id: Optional[str] = None,
    search: Optional[str] = Query(None, max_length=200),
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    q = select(WriteOff).where(WriteOff.org_id == current.org_id, *await _my_docs(db, current, WriteOff))
    if warehouse_id:
        q = q.where(WriteOff.warehouse_id == warehouse_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(WriteOff.number.ilike(like), WriteOff.reason.ilike(like), WriteOff.note.ilike(like),
                        _stands_at(WriteOff, like),
                        _holds(WriteOffLine, WriteOffLine.write_off_id, WriteOff, like)))
    rows, total = await _page(db, q, WriteOff, skip, limit)
    by_doc = await rows_by(db, WriteOffLine, WriteOffLine.write_off_id, [d.id for d in rows])
    first = await _first_names(db, current, by_doc)     # a readable row (part_name, qty)
    at = await _places(db, current, rows)
    return {"items": [{**_ser_wo(d, by_doc.get(d.id, [])), **_summary(by_doc.get(d.id, []), first),
                       "location_name": at.get(d.warehouse_id)} for d in rows], "total": total}


@router.get("/write-offs/suggestions")
async def write_off_suggestions(
    warehouse_id: Optional[str] = None,
    within_days: int = 0,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Batches that are expired (or expiring within `within_days`) and still have stock —
    a ready-made write-off list. This is the actionable other half of the expiration
    report: instead of just telling you what's going off, it hands you the exact lines,
    earliest-expiry first, to clear in one write-off document.
    """
    from datetime import timedelta

    from backend.models import StockItemBatch, Warehouse

    cutoff = await shop_today(db, current.org_id) + timedelta(days=max(0, within_days))
    q = (select(StockItemBatch, Part)
         .join(Part, StockItemBatch.part_id == Part.id)
         .where(StockItemBatch.org_id == current.org_id,
                StockItemBatch.qty_remaining > 0,
                StockItemBatch.expiry_date.isnot(None),
                func.date(StockItemBatch.expiry_date) <= cutoff))
    if warehouse_id:
        q = q.where(StockItemBatch.warehouse_id == warehouse_id)
    places = await stock_places.places_for(db, current)
    q = q.where(*places.stock(StockItemBatch.location_id, StockItemBatch.warehouse_id))
    rows = (await db.execute(q.order_by(StockItemBatch.expiry_date))).all()

    wh_names = {w.id: w.name for w in (await db.execute(select(Warehouse).where(
        Warehouse.org_id == current.org_id))).scalars().all()}
    today = await shop_today(db, current.org_id)
    items = []
    for b, p in rows:
        exp = b.expiry_date.date() if hasattr(b.expiry_date, "date") else b.expiry_date
        days = (exp - today).days
        cost = float(b.unit_cost or p.avg_cost or p.cost_price or 0)
        qty_rem = float(b.qty_remaining or 0)
        items.append({
            "batch_id": b.id, "part_id": p.id, "part_name": p.name, "sku": p.sku,
            "warehouse_id": b.warehouse_id, "warehouse_name": wh_names.get(b.warehouse_id, "—"),
            "qty": qty_rem, "expiry_date": exp.isoformat(), "days_left": days,
            "expired": days < 0, "unit_cost": q2(cost),
            "value_at_risk": q2(qty_rem * cost),
        })
    return {"items": items,
            "total_value": q2(sum(i["value_at_risk"] for i in items))}


@router.get("/write-offs/{doc_id}")
async def get_write_off(
    doc_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    doc = await _one_doc(db, current, WriteOff, doc_id, "Write-off not found")
    lines = (await db.execute(select(WriteOffLine).where(WriteOffLine.write_off_id == doc.id))).scalars().all()
    return await _with_names(db, current, _ser_wo(doc, lines), doc)


class WriteOffPatch(BaseModel):
    reason: Optional[str] = Field(None, max_length=120)
    note: Optional[str] = Field(None, max_length=2000)


@router.patch("/write-offs/{doc_id}")
async def edit_write_off(
    doc_id: str, data: WriteOffPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Correct why it was written off. Quantities are corrected line by line, below."""
    doc = await _one_doc(db, current, WriteOff, doc_id, "Write-off not found", lock=True)
    await _may_note(db, current, doc)
    if doc.status == "reverted":
        raise HTTPException(409, "This write-off has been undone")
    for k in data.model_fields_set:
        setattr(doc, k, (getattr(data, k) or "").strip() or None)
    await db.commit()
    return await get_write_off(doc_id, db, current)


@router.post("/write-offs", status_code=201)
async def create_write_off(
    data: WriteOffIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of moving the
    stock again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "stock_docs.write_off", data,
                          lambda: _create_write_off(data, db, current))


async def _create_write_off(data: WriteOffIn, db: AsyncSession, current: Employee):
    if not data.lines:
        raise HTTPException(400, "A write-off needs at least one line")
    w = await wh.guard_action(db, current, "writeoff",
                              warehouse_id=data.warehouse_id, location_id=data.location_id)
    if not w:
        raise HTTPException(422, "Pick a location")

    from backend.services.numbering import next_number
    try:
        number = await next_number(db, current.org_id, "write_off")
    except Exception:
        number = None

    doc = WriteOff(org_id=current.org_id, number=number, warehouse_id=w.id,
                   reason=data.reason, note=data.note, created_by_id=current.id)
    db.add(doc)
    await db.flush()
    await _lock_for_doc(db, (ln.part_id for ln in data.lines), w.location_id)

    total = Decimal("0")
    for at, ln in enumerate(data.lines):
        part = (await db.execute(select(Part).where(
            Part.id == ln.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not part:
            raise HTTPException(404, "Product not found")
        await stock_rows.require_tracked(db, part, doing="there is nothing to write off")
        stock_rows.check_whole(part, ln.qty)
        unit = None
        if ln.serialized_item_id or part.serialized:
            # QA F2: a serialized product's line names its unit, which must be in stock here
            unit = (await db.execute(select(SerializedItem).where(
                SerializedItem.id == ln.serialized_item_id, SerializedItem.org_id == current.org_id,
                SerializedItem.part_id == ln.part_id).with_for_update())).scalar_one_or_none() \
                if ln.serialized_item_id else None
            if part.serialized and (unit is None or ln.qty != 1):
                raise HTTPException(422, f"Write off “{part.name}” one unit per line, naming its IMEI / serial")
            if unit is not None and (unit.status != "in_stock" or unit.location_id != w.location_id):
                raise HTTPException(409, f"{unit.serial_number} isn't in stock here")
        await _assert_free(db, part, w, ln.qty, doc="write off")   # H-10: don't take job-reserved units
        cost = await _cost(db, ln.part_id, ln.unit_cost)
        drawn_cost: dict = {}
        average = await stock_posting.known_cost(db, part)      # before the units leave
        drawn = await _take_stock(db, ln.part_id, w, ln.qty, doc="write off", layer_cost=drawn_cost,
                                  batch_id=unit.batch_id if unit else None,
                                  bin_id=unit.bin_id if unit else None, picks=_picks(ln, unit),
                                  spare=None if unit else bin_picks.chosen_in(data.lines[at + 1:], ln.part_id))
        if ln.serialized_item_id:
            if unit:
                unit.status = "written_off"
                serial_log.record(db, unit, "written_off", ref_type="write_off", ref_id=doc.id,
                                  label=data.reason or "Written off", actor_id=current.id)
        total += cost * Decimal(str(ln.qty))
        db.add(WriteOffLine(
            write_off_id=doc.id, part_id=ln.part_id, qty=ln.qty, unit_cost=cost,
            avg_cost=average,
            serialized_item_id=ln.serialized_item_id,
            bin_id=drawn[0][0],      # the bin actually drawn (the first of several: the movements list all)
            comment=ln.comment, comment_public=ln.comment_public))
        _log_out(db, ln.part_id, w, drawn, drawn_cost["chunks"], movement_type="writeoff",
                 ref_type="write_off", doc_id=doc.id, actor_id=current.id)

    doc.total_cost = total
    await db.commit()
    await db.refresh(doc)
    lines = (await db.execute(select(WriteOffLine).where(
        WriteOffLine.write_off_id == doc.id))).scalars().all()
    return _ser_wo(doc, lines)


class WriteOffLinePatch(BaseModel):
    qty: Optional[Qty] = None

    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        if v is not None and v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v
    comment: Optional[str] = None
    comment_public: Optional[bool] = None


@router.patch("/write-offs/{doc_id}/lines/{line_id}")
async def edit_write_off_line(
    doc_id: str, line_id: str, data: WriteOffLinePatch,
    into: Optional[str] = None,      # its warehouse was deleted since: where units given back go instead
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Correct a write-off after the fact. Changing the quantity settles the difference
    against stock, so the books stay true rather than needing a compensating entry.

    Audit INV-05: the document and the line are locked (FOR UPDATE) and re-read, so two edits can't
    both take the same delta and an edit can't land on a write-off a concurrent revert just undid
    (the revert's conditional status UPDATE waits for this lock). A line that names a serial unit,
    or any line of a serialized product, keeps its qty: each unit is its own line."""
    doc = await _one_doc(db, current, WriteOff, doc_id, "Write-off not found", lock=True)
    if doc.status == "reverted":
        raise HTTPException(409, "This write-off has been reverted")
    ln = (await db.execute(select(WriteOffLine).where(
        WriteOffLine.id == line_id, WriteOffLine.write_off_id == doc_id)
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if not ln:
        raise HTTPException(404, "Line not found")
    if data.qty is not None and data.qty != ln.qty:
        part = (await db.execute(select(Part).where(
            Part.id == ln.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if ln.serialized_item_id or (part is not None and part.serialized):
            raise HTTPException(422, "This line is one serialized unit, so its quantity can't change. "
                                     "Add or remove a line naming each IMEI / serial instead.")
        if part is not None:
            stock_rows.check_whole(part, data.qty)

    if data.qty is not None and data.qty != ln.qty:
        if data.qty <= 0:
            raise HTTPException(400, "Quantity must be above zero. To undo it, delete the document instead")
        delta = data.qty - ln.qty
        w = await _goes_back_to(db, current, doc, into) if delta < 0 else await wh.of_document(
            db, current.org_id, doc.warehouse_id)
        if delta > 0:
            if w is not None and w.deleted_at is not None:
                raise HTTPException(409, f"“{w.name}” was deleted, so there is nothing left in it to write off. "
                                         f"Write the rest off from another warehouse.")
            w = await wh.guard_action(db, current, "writeoff", warehouse=w, warehouse_id=doc.warehouse_id)
            if part is not None:
                await _assert_free(db, part, w, delta, doc="write off")     # H-10, as on the first save
            more: dict = {}
            drawn = await _take_stock(db, ln.part_id, w, delta, doc="write off", bin_id=ln.bin_id, layer_cost=more)
            _log_out(db, ln.part_id, w, drawn, more["chunks"], movement_type="writeoff_adjust",
                     ref_type="write_off", doc_id=doc.id, actor_id=current.id)
        else:     # council M5: the units go back on the cost layers too, as a revert does
            await _put_back(db, w, ln, -delta, ref_type="write_off", doc_id=doc.id,
                            movement_type="writeoff_adjust", actor_id=current.id)
        ln.qty = data.qty
    else:
        await _may_note(db, current, doc)
    if data.comment is not None:
        ln.comment = data.comment
    if data.comment_public is not None:
        ln.comment_public = data.comment_public

    lines = (await db.execute(select(WriteOffLine).where(
        WriteOffLine.write_off_id == doc.id))).scalars().all()
    doc.total_cost = sum((Decimal(str(x.unit_cost or 0)) * Decimal(str(x.qty))
                          for x in lines), Decimal("0"))
    await db.commit()
    return _ser_wo(doc, lines)


@router.delete("/write-offs/{doc_id}")
async def delete_write_off(
    doc_id: str,
    into: Optional[str] = None,      # its warehouse was deleted since: the one to use instead
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Deleting a write-off **restores the stock** — that's the whole point of making
    it a document. The document is kept as reverted rather than erased."""
    doc = await _one_doc(db, current, WriteOff, doc_id, "Write-off not found")
    if doc.status == "reverted":
        return {"ok": True, "already_reverted": True}
    w = await _goes_back_to(db, current, doc, into)
    if not await claim_status(db, doc, doc.status, "reverted", reverted_at=now_utc()):
        return {"ok": True, "already_reverted": True}   # a concurrent request got there first

    lines = (await db.execute(select(WriteOffLine).where(
        WriteOffLine.write_off_id == doc.id))).scalars().all()
    # Lock in the same order the create paths and a bulk adjust use, BEFORE putting stock back —
    # otherwise undoing a write-off beside a bulk adjust on the same products can deadlock (500).
    await _lock_for_doc(db, (ln.part_id for ln in lines), w.location_id)
    for ln in lines:
        unit = None
        if ln.serialized_item_id:
            # INV-05: only a unit still written off comes back. One a stocktake already found is on
            # the shelf (with its stock) — restoring it again counted the same phone twice.
            unit = (await db.execute(select(SerializedItem).where(
                SerializedItem.id == ln.serialized_item_id, SerializedItem.org_id == current.org_id,
                SerializedItem.part_id == ln.part_id).with_for_update())).scalar_one_or_none()
            if unit is None or unit.status != "written_off":
                continue
            unit.status = "in_stock"
        await _put_back(db, w, ln, ln.qty, ref_type="write_off", doc_id=doc.id,
                        movement_type="writeoff_reverted", actor_id=current.id, unit=unit)
        if unit is not None:
            serial_log.record(db, unit, "restored", ref_type="write_off", ref_id=doc.id,
                              label="Write-off reverted", actor_id=current.id)
    await db.commit()
    return {"ok": True, "stock_restored": True}


# Build 93's postings-as-documents endpoints were removed (audit 29 Oct 2026): the UI posts
# stock through /api/inventory/postings (services/stock_posting), and the second engine here
# had drifted from it. Old Posting rows stay in the database.


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
