"""Inter-branch transfers with transit statuses (Orderry Mar-2026 model).

State machine and stock semantics:
  draft       editable, no stock effect
  ready       source qty_available -= qty: the units come off the shelf and are counted once
              (not also held as reserved); logged as transfer_out
  in_transit  no stock change; goods now ride ON the transfer (virtual in-transit)
  received    arrived at destination, still held for verification (no change)
  completed   destination qty_available += what arrived (goods land)
  canceled    before shipping: the units go back on the source shelf;
              after shipping: caller names the warehouse that takes goods back.
A transfer made "ready" before the count-once fix held its units as reserved too and logged
nothing until it shipped; those still release the hold the old way (legacy_ready below).
Every hop writes StockMovements and a feed event. Mutations require
can_manage_inventory."""
import re
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import (
    Employee,
    Location,
    Part,
    SerializedItem,
    StockMovement,
    StockTransfer,
    StockTransferLine,
    StorageBin,
)
from backend.core import paging as _paging
from backend.services import bin_picks, scoping, stock_places
from backend.services import warehouses as _whs
from backend.services.auth import get_current_employee, require_perm
from backend.services import serial_log, stock_locks, stock_rows
from backend.services.batching import names_by_id, rows_by
from backend.services.stock_layers import by_bin_and_cost as _by_bin_and_cost, land as _land_layers
from backend.services.numbering import next_number
from backend.services.money import add_to_column, claim_status, q2
from backend.services.dates import now_utc
from backend.services.wording import humanize
from backend.services.owned import require_location, require_owned_ids
from backend.services.money import Qty  # NUMERIC input bounds (N3)


def _count_products(n: int) -> str:
    return f"{n} product{'' if n == 1 else 's'}"


def _readable(body: str) -> str:
    """History written before the count had its own word ("1 line(s)", "2 lines") reads like today's."""
    return re.sub(r"\((\d+) line(?:\(s\)|s)?( not as sent)?\)",
                  lambda m: f"({_count_products(int(m[1]))}{m[2] or ''})", body or "")


router = APIRouter(prefix="/api/transfers", tags=["transfers"])

ORDERED = ["draft", "ready", "in_transit", "received", "completed"]


# ── Who does what ───────────────────────────────────────────────────────────────────────────────
# A transfer belongs to both its ends: either one sees it, and plans it (a branch that runs out drafts
# what it needs). Only the sending end packs and ships it; only the receiving end takes it in.

def _ends(places, t) -> tuple[bool, bool]:
    """(works at the sending end, works at the receiving end)"""
    return places.holds(t.from_location_id, t.from_warehouse_id), places.holds(t.to_location_id, t.to_warehouse_id)


async def _mine(db, current, tid: str, *, lock: bool = False) -> StockTransfer:
    """One transfer with an end this person works at, or 404 / 403."""
    q = select(StockTransfer).where(StockTransfer.id == tid, StockTransfer.org_id == current.org_id)
    t = (await db.execute(q.with_for_update().execution_options(populate_existing=True) if lock else q)
         ).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Transfer not found")
    if not any(_ends(await stock_places.places_for(db, current), t)):
        raise scoping.forbid(scoping.OUT_OF_SCOPE_LOCATION)
    return t


async def _may(db, current, location_id: str, warehouse_id: Optional[str]) -> Optional[HTTPException]:
    """None when this person may do transfers at this end, else why not."""
    w = await _whs.of_document(db, current.org_id, warehouse_id) if warehouse_id else \
        await _whs.resolve(db, current.org_id, location_id=location_id)
    try:
        await _whs.guard_person(db, current, "transfer", w)
    except HTTPException as e:
        return e
    return None


async def _name_of(db, location_id: str) -> str:
    return (await db.execute(select(Location.name).where(Location.id == location_id))).scalar() or "the other location"


async def _guard_source(db, current, t, *, packing: bool) -> None:
    if packing:       # what is packed already may always go on, or back
        _whs.permits(await _whs.resolve(db, current.org_id, warehouse_id=t.from_warehouse_id,
                                        location_id=t.from_location_id), "transfer")
    if await _may(db, current, t.from_location_id, t.from_warehouse_id):
        raise scoping.forbid(f"This transfer leaves {await _name_of(db, t.from_location_id)}. Only someone who can do "
                             f"transfers there can send it.")


async def _guard_destination(db, current, t) -> None:
    if await _may(db, current, t.to_location_id, t.to_warehouse_id):
        raise scoping.forbid(f"This transfer goes to {await _name_of(db, t.to_location_id)}. Only someone who can do "
                             f"transfers there can receive it.")


async def _guard_plan(db, current, *ends) -> None:
    """Planning moves nothing: one end is enough. The sending warehouse has to allow transfers at all."""
    (from_loc, from_wh), (to_loc, to_wh) = ends
    _whs.permits(await _whs.resolve(db, current.org_id, warehouse_id=from_wh, location_id=from_loc), "transfer")
    no = await _may(db, current, from_loc, from_wh)
    if no and await _may(db, current, to_loc, to_wh):
        raise no


async def _rights(db, current, t) -> dict:
    """What this person can do with the transfer as it stands, for the screen to show those buttons only."""
    from backend.services.auth import has_perm
    manage = await has_perm(db, current, "can_manage_inventory")
    send = manage and not await _may(db, current, t.from_location_id, t.from_warehouse_id)
    receive = manage and not await _may(db, current, t.to_location_id, t.to_warehouse_id)
    return {"edit": send or receive, "send": send, "receive": receive}


async def _lines(db, tid):
    return (await db.execute(select(StockTransferLine).where(
        StockTransferLine.transfer_id == tid))).scalars().all()


# ── QA F2: serialized units travel with the box ─────────────────────────────────────────────────
# A serialized line names its units (serial_ids). Ready: they leave the shelf ("in_transit", drawn
# from their own bins). Completed: the ones that arrived are in stock at the destination, a missing
# one is written off. Canceled: they go back in stock where the goods go back.

async def _box_units(db, org_id: str, ids, *, lock: bool = False) -> list:
    if not ids:
        return []
    q = select(SerializedItem).where(SerializedItem.org_id == org_id, SerializedItem.id.in_(list(ids)))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return list((await db.execute(q)).scalars().all())


async def _pick_units(db, org_id: str, part: Part, location_id: str, serials, qty: float) -> list:
    """The in-stock units at the source a new serialized line names (one per unit)."""
    from backend.services.serial_intake import matches as _sn_matches
    named = list(dict.fromkeys(x.strip() for x in (serials or []) if x and x.strip()))
    if not part.serialized:
        if named:
            raise HTTPException(422, f"“{part.name}” isn't tracked by serial number")
        return []
    if abs(qty - round(qty)) > 1e-9 or len(named) != int(round(qty)):
        raise HTTPException(422, f"Scan the IMEI / serial of each “{part.name}” in the box "
                                 f"({len(named)} of {qty:g} entered)")
    units = []
    for sn in named:
        u = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == org_id, SerializedItem.part_id == part.id,
            SerializedItem.status == "in_stock", SerializedItem.location_id == location_id,
            _sn_matches(SerializedItem.serial_number, sn)))).scalars().first()
        if u is None:
            raise HTTPException(409, f"{sn} isn't in stock at the source")
        units.append(u)
    return units


def _place(u, location_id, warehouse_id):
    """In stock at the location; its bin is set with its stock (`stock_rows.place_units`)."""
    u.location_id, u.warehouse_id, u.status = location_id, warehouse_id, "in_stock"


async def _packed_from(db, t) -> dict:
    """{part_id: {(bin, warehouse): qty}} a transfer took off the source's shelves, from its transfer_out
    movements (one written before they named a bin counts as unbinned). The warehouse is named for stock in
    no bin that wasn't in the source's default one."""
    out: dict = {}
    for pid, b, w, q in (await db.execute(select(
            StockMovement.part_id, StockMovement.bin_id, StockMovement.warehouse_id, StockMovement.qty).where(
            StockMovement.ref_type == "transfer", StockMovement.ref_id == t.id,
            StockMovement.movement_type == "transfer_out").order_by(StockMovement.created_at))).all():
        held = out.setdefault(pid, {})
        at = (b, None if b else await stock_rows.elsewhere(db, t.from_location_id, w))
        held[at] = held.get(at, 0.0) - float(q or 0)
    return out


async def _take_back(db, t, l, units, packed: dict, location_id: str, warehouse_id, *, loose_to_default: bool) -> list:
    """A canceled line's stock goes on the shelf at `location_id`: into the bins it was packed from
    when they are there, else the default bin. Returns [(bin, qty)]; the units go with it."""
    parts, rest = stock_rows.pick_back(packed.get(l.part_id, {}), float(l.qty or 0), first=[(u.bin_id, None) for u in units])
    if location_id == t.from_location_id:
        parts = stock_rows.at_places(parts)
    else:       # another location: it has its own warehouses
        parts = [(b, q) for (b, _w), q in parts]
    landed = await stock_rows.landing(db, t.org_id, location_id, [*parts, (None, rest)],
                                      loose_to_default=loose_to_default, warehouse_id=warehouse_id)
    for i, b in enumerate(landed):       # each says which warehouse it is in now, a bin's too
        row = await stock_rows.add(db, l.part_id, location_id, b[1], bin_id=b[0], warehouse_id=b.warehouse_id)
        landed[i] = stock_rows.Take(b, row.warehouse_id or await stock_rows.warehouse_for(db, location_id, b[0]))
    for u in units:
        _place(u, location_id, warehouse_id)
    stock_rows.place_units(units, landed)
    return landed


async def _serials_by_line(db, org_id: str, lines) -> dict:
    ids = {i for ln in lines for i in (ln.serial_ids or [])}
    sn = {u.id: u.serial_number for u in await _box_units(db, org_id, ids)}
    return {ln.id: [sn[i] for i in (ln.serial_ids or []) if i in sn] for ln in lines}


# ── council M3: the FIFO cost layers travel with the box ───────────────────────────────────────
# "ready" takes the units off the source's layers (each serialized unit's own layer first, the rest
# FIFO / FEFO) and writes one transfer_out movement per layer drawn, carrying that layer's unit
# cost. "completed" lands what arrived on new layers at the destination at those costs (oldest
# first; a shortfall is the loss already booked). A cancel puts them back where the goods go: onto
# the layers they came off when there's room, else on new layers. Those per-layer movements are
# the record (no schema change); they carry created_by_id, which the single per-line movement an
# older transfer wrote never did — such a transfer's layers were never drawn, so they're drawn
# from the source when it ships on.

async def _parts(db, org_id: str, lines) -> dict:
    ids = {l.part_id for l in lines}
    return {p.id: p for p in (await db.execute(select(Part).where(
        Part.org_id == org_id, Part.id.in_(ids)))).scalars()} if ids else {}


async def _lock_rows(db, lines, *location_ids) -> None:
    """The products and their stock at these places, in the one order (`stock_locks`), then layers."""
    await stock_locks.hold(db, [(l.part_id, loc) for l in lines for loc in location_ids or (None,)])


async def _take_layers(db, part: Part, location_id: str, qty: float, units) -> list:
    """Draw `qty` off the location's layers; [(qty, unit_cost)] per layer drawn, in order. Units no
    layer covers come last at the average cost, or at None when nobody ever said what the product costs
    (never 0: that is free goods). Each unit's cost is set to its layer's."""
    from backend.models import StockItemBatch
    from backend.services.stock_writeoff import consume_layers
    taken: list = []
    for u in units:
        mark = len(taken)
        await consume_layers(db, part=part, location_id=location_id, qty=1, batch_id=u.batch_id, taken=taken)
        if len(taken) > mark:
            u.batch_id = taken[mark]["batch_id"]
    rest = qty - len(units)
    if rest > 1e-9:
        await consume_layers(db, part=part, location_id=location_id, qty=rest, taken=taken)
    ids = list(dict.fromkeys(x["batch_id"] for x in taken))
    cost = {b.id: float(b.unit_cost or 0) for b in (await db.execute(
        select(StockItemBatch).where(StockItemBatch.id.in_(ids)))).scalars()} if ids else {}
    chunks: list = []
    for x in taken:
        c = cost.get(x["batch_id"], 0.0)
        if chunks and chunks[-1][1] == c:
            chunks[-1][0] += x["qty"]
        else:
            chunks.append([x["qty"], c])
    left = qty - sum(q for q, _ in chunks)
    if left > 1e-9:
        chunks.append([left, _known(part)])
    by_batch = {x["batch_id"]: cost.get(x["batch_id"], 0.0) for x in taken}
    for u in units:
        if u.batch_id in by_batch:
            u.unit_cost = Decimal(str(by_batch[u.batch_id]))
    return [(q, c) for q, c in chunks]


def _known(part: Part) -> Optional[float]:
    return float(part.avg_cost or part.cost_price or 0) or None


async def _land(db, t, l, part: Part, location_id: str, warehouse_id, chunks: list, qty: float, *, refill: bool) -> dict:
    """Put the units on cost layers where they arrive. Units nobody knew the cost of when they left take the
    product's cost when it has one by now; going back where they came from they fill the newest layer with
    room. They never become a free layer, like an undone write-off's."""
    home = refill and location_id == t.from_location_id
    at = None if home else _known(part)
    known = [(q, at if c is None else c) for q, c in chunks if c is not None or at is not None]
    rest = min(qty, sum(q for q, _c in chunks)) - sum(q for q, _c in known)
    landed = await _land_layers(db, t.org_id, l.part_id, location_id, warehouse_id, known, qty, refill=refill)
    if home and rest > 1e-9:
        from backend.services import stock_consume
        await stock_consume.restore_layers(db, t.org_id, l.part_id, location_id, rest, warehouse_id=warehouse_id)
    return landed


async def _shipped(db, t, l, part: Part, *, current) -> list:
    """[(qty, unit_cost)] the line shipped, oldest first: its per-layer transfer_out movements. An
    older transfer has none (its layers were never drawn): draw them from the source now."""
    rows = (await db.execute(select(StockMovement).where(
        StockMovement.ref_type == "transfer", StockMovement.ref_id == t.id,
        StockMovement.part_id == l.part_id, StockMovement.movement_type == "transfer_out",
        StockMovement.created_by_id.is_not(None))
        .order_by(StockMovement.created_at, StockMovement.id))).scalars().all()
    if rows:       # a layer drawn from several bins has a movement for each: one chunk again
        out: list = []
        for m in rows:
            c = None if m.unit_cost is None else float(m.unit_cost)
            if out and out[-1][1] == c:
                out[-1][0] += -float(m.qty)
            else:
                out.append([-float(m.qty), c])
        return [(q, c) for q, c in out]
    units = await _box_units(db, current.org_id, l.serial_ids, lock=True)
    return await _take_layers(db, part, t.from_location_id, float(l.qty or 0), units)


def _unit_chunks(units) -> list:
    """[(qty, unit_cost)] for serialized units, one chunk per cost."""
    out: dict = {}
    for u in units:
        c = None if u.unit_cost is None else float(u.unit_cost)
        out[c] = out.get(c, 0) + 1
    return [(q, c) for c, q in out.items()]


def _point_units(units, landed: dict) -> None:
    for u in units:
        c = float(u.unit_cost or 0)
        if landed:       # the layer at its own cost
            u.batch_id = landed[min(landed, key=lambda k: abs(k - c))].id


def _ser(t, loc_names, line_data, by=None):
    return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status,
            "from_location": loc_names.get(t.from_location_id), "to_location": loc_names.get(t.to_location_id),
            "from_location_id": t.from_location_id, "to_location_id": t.to_location_id,
            "note": t.note, "created_at": t.created_at.isoformat() if t.created_at else None,
            "lines": line_data}


@router.get("")
async def list_transfers(
    search: Optional[str] = Query(None, max_length=200),
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(100),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    places = await stock_places.places_for(db, current)
    T = StockTransfer
    q = select(T).where(T.org_id == current.org_id)
    if not places.all:       # either end
        q = q.where(or_(and_(true(), *places.stock(T.from_location_id, T.from_warehouse_id)),
                        and_(true(), *places.stock(T.to_location_id, T.to_warehouse_id))))
    if search and search.strip():
        like = f"%{search.strip()}%"
        at = select(Location.id).where(Location.org_id == current.org_id, Location.name.ilike(like))
        q = q.where(or_(T.transfer_number.ilike(like), T.note.ilike(like),
                        T.from_location_id.in_(at), T.to_location_id.in_(at),
                        T.id.in_(select(StockTransferLine.transfer_id).join(Part, Part.id == StockTransferLine.part_id)
                                 .where(or_(Part.name.ilike(like), Part.sku.ilike(like))))))
    total = (await db.execute(select(func.count()).select_from(q.with_only_columns(T.id).subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(*stock_rows.newest(T.created_at, T.transfer_number), T.id)
                             .offset(skip).limit(_paging.clamp(limit)))).scalars().all()
    loc_names = {l.id: l.name for l in (await db.execute(
        select(Location).where(Location.org_id == current.org_id))).scalars().all()}
    lines_by = await rows_by(db, StockTransferLine, StockTransferLine.transfer_id, [t.id for t in rows])
    part_names = await names_by_id(db, Part.id, Part.name,
                                   [l.part_id for ls in lines_by.values() for l in ls],
                                   org_col=Part.org_id, org_id=current.org_id)
    out = []
    sns = await _serials_by_line(db, current.org_id, [l for ls in lines_by.values() for l in ls])
    for t in rows:
        ls = lines_by.get(t.id, [])
        out.append(_ser(t, loc_names,
                        [{"id": l.id, "line_id": l.id, "part_id": l.part_id, "part_name": part_names.get(l.part_id),
                          "qty": l.qty, "qty_received": l.qty_received, "serials": sns.get(l.id, [])} for l in ls]))
    return {"items": out, "total": total}


@router.get("/{tid}")
async def transfer_detail(
    tid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """One transfer with enriched lines + its lifecycle event feed."""
    from backend.models import EventFeedItem
    t = await _mine(db, current, tid)
    loc_names = {l.id: l.name for l in (await db.execute(
        select(Location).where(Location.org_id == current.org_id))).scalars().all()}
    ls = await _lines(db, tid)
    parts = {p.id: p for p in (await db.execute(select(Part).where(
        Part.org_id == current.org_id, Part.id.in_({l.part_id for l in ls})))).scalars().all()} if ls else {}
    line_data = []
    total_qty = total_val = 0.0
    sns = await _serials_by_line(db, current.org_id, ls)
    packed = await _packed_from(db, t)      # what really left, once it is packed
    n_lines = {}
    for l in ls:
        n_lines[l.part_id] = n_lines.get(l.part_id, 0) + 1

    bins_on = await bin_picks.enabled(db, current.org_id)

    def from_bins(l):
        if not bins_on:
            return []
        if l.bins or n_lines[l.part_id] > 1:      # two lines of one product share their movements
            return l.bins or []
        return [{"bin_id": b, "qty": q} for (b, _w), q in packed.get(l.part_id, {}).items() if q > 1e-9]
    bin_ids = {b["bin_id"] for l in ls for b in from_bins(l)} | {l.to_bin_id for l in ls}
    bin_names = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(bin_ids - {None}), StorageBin.org_id == current.org_id))).all()) if ls else {}
    for l in ls:
        p = parts.get(l.part_id)
        cost = (p.avg_cost or p.cost_price or 0) if p else 0
        total_qty += l.qty
        total_val += cost * l.qty
        line_data.append({
            "id": l.id, "line_id": l.id, "qty_received": l.qty_received,   # QA F2: what /receive takes
            "serials": sns.get(l.id, []),
            "part_id": l.part_id, "part_name": p.name if p else l.part_id,
            "sku": p.sku if p else None, "uom": p.uom if p else None,
            "bins": [{"bin_id": b["bin_id"], "qty": b["qty"], "bin": bin_names.get(b["bin_id"]),
                      **({"auto": True} if b.get("auto") else {})} for b in from_bins(l)],
            "to_bin_id": l.to_bin_id if bins_on else None, "to_bin": bin_names.get(l.to_bin_id) if bins_on else None,
            "qty": l.qty, "unit_cost": cost, "line_value": q2(cost * l.qty)})
    base = _ser(t, loc_names, line_data)

    events = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.entity_type == "transfer", EventFeedItem.entity_id == t.id)
        .order_by(EventFeedItem.created_at))).scalars().all()
    base["events"] = [{"body": _readable(e.body), "author": e.author_name,
                       "at": e.created_at.isoformat() if e.created_at else None} for e in events]
    base["stages"] = ORDERED
    base["stage_index"] = ORDERED.index(t.status) if t.status in ORDERED else (-1 if t.status == "canceled" else 0)
    base["line_count"] = len(line_data)
    base["total_qty"] = total_qty
    base["total_value"] = q2(total_val)
    base["may"] = await _rights(db, current, t)
    return base


class TransferLineIn(BaseModel):
    part_id: str
    qty: Qty = 1
    serials: Optional[list[str]] = Field(None, max_length=500)   # QA F2: a serialized product's units
    bins: Optional[list[bin_picks.BinPick]] = Field(None, max_length=200)   # the bins it is packed from
    to_bin_id: Optional[str] = None      # the bin it goes into; None = the transfer's


class TransferIn(BaseModel):
    from_location_id: str
    to_location_id: str
    to_bin_id: Optional[str] = None      # the bin every line lands in; None = the default bin
    note: Optional[str] = None
    lines: list[TransferLineIn] = []


@router.post("", status_code=201)
async def create_transfer(
    data: TransferIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first transfer back instead of a second one."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "transfers.create", data,
                          lambda: _create_transfer(data, db, current))


async def _check_ends(db, current, data: TransferIn) -> None:
    if data.from_location_id == data.to_location_id:
        raise HTTPException(400, "Source and destination must differ")
    if not data.lines:
        raise HTTPException(400, "A transfer needs at least one line")
    # Unknown ids used to fail on the foreign key (500), and another shop's were accepted.
    await require_location(db, current.org_id, data.from_location_id)
    await require_location(db, current.org_id, data.to_location_id)
    await require_owned_ids(db, Part, [li.part_id for li in data.lines], current.org_id, "product", status=404)
    await _guard_plan(db, current, (data.from_location_id, None), (data.to_location_id, None))


async def _create_transfer(data: TransferIn, db: AsyncSession, current: Employee):
    await _check_ends(db, current, data)
    t = StockTransfer(org_id=current.org_id, transfer_number=await next_number(db, current.org_id, "transfer"),
                      from_location_id=data.from_location_id, to_location_id=data.to_location_id,
                      note=data.note, created_by_id=current.id)
    db.add(t)
    await db.flush()
    await _write_lines(db, current, t, data)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "transfer", t.id,
                           f"Transfer {t.transfer_number} drafted ({_count_products(len(data.lines))})", by=current)
    await db.commit()
    return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


@router.put("/{tid}")
async def edit_draft(
    tid: str, data: TransferIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Correct a draft: its places, note and lines. Nothing has left the shelf yet, so nothing needs
    undoing; once it is ready, cancel it instead."""
    t = await _mine(db, current, tid, lock=True)
    if t.status != "draft":
        raise HTTPException(409, "Only a draft transfer can be changed. Cancel it and make another.")
    await _guard_plan(db, current, (t.from_location_id, t.from_warehouse_id), (t.to_location_id, t.to_warehouse_id))
    await _check_ends(db, current, data)
    t.from_location_id, t.to_location_id, t.note = data.from_location_id, data.to_location_id, data.note
    for ln in await _lines(db, tid):
        await db.delete(ln)
    await db.flush()
    await _write_lines(db, current, t, data)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "transfer", t.id,
                           f"Transfer {t.transfer_number} changed ({_count_products(len(data.lines))})", by=current)
    await db.commit()
    return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


async def _write_lines(db, current, t: StockTransfer, data: TransferIn) -> None:
    seen: set = set()
    bins_on = await bin_picks.enabled(db, current.org_id)
    await stock_locks.hold(db, [(li.part_id, data.from_location_id) for li in data.lines])     # bins are picked from what is there
    for li in data.lines:
        if li.qty <= 0:
            raise HTTPException(400, "Quantities must be positive")
        part = (await db.execute(select(Part).where(
            Part.id == li.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not part:
            raise HTTPException(404, "Product not found")
        await stock_rows.require_tracked(db, part, doing="there is nothing to transfer")
        stock_rows.check_whole(part, li.qty)
        units = await _pick_units(db, current.org_id, part, data.from_location_id, li.serials, li.qty)
        if seen & {u.id for u in units}:
            raise HTTPException(409, "The same unit is on two lines")
        seen |= {u.id for u in units}
        picks = None if units else bin_picks.merged(li.bins, None, li.qty)
        picks = await bin_picks.settle(db, current.org_id, part, picks, data.from_location_id, li.qty)
        prefilled = isinstance(picks, bin_picks.Prefilled)
        if picks:
            for b, _q in picks:
                if b:
                    await stock_rows.check_bin(db, current.org_id, data.from_location_id, b)
        to_bin = (li.to_bin_id or data.to_bin_id or None) if bins_on else None
        if to_bin:
            await stock_rows.check_bin(db, current.org_id, data.to_location_id, to_bin)
        db.add(StockTransferLine(transfer_id=t.id, part_id=li.part_id, qty=li.qty, to_bin_id=to_bin,
                                 bins=[{"bin_id": b, "qty": q, **({"auto": True} if prefilled else {})}
                                       for b, q in picks] if picks else None,
                                 serial_ids=[u.id for u in units] or None))


class PackBins(BaseModel):
    line_id: str
    bins: list[bin_picks.BinPick] = Field(max_length=200)


class StatusIn(BaseModel):
    status: str
    # "ready" only: the bins to pack these lines from instead, when the ones on the draft are short
    lines: Optional[list[PackBins]] = Field(None, max_length=500)
    return_location_id: Optional[str] = None  # for cancel after shipping


@router.patch("/{tid}/status")
async def change_status(
    tid: str, data: StatusIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    t = await _mine(db, current, tid)
    if t.status in ("completed", "canceled"):
        raise HTTPException(409, f"Transfer is {humanize(t.status)}. It can't change any more")
    new = data.status
    prev = t.status
    lines = await _lines(db, tid)
    if new != "canceled" and (new not in ORDERED or ORDERED.index(new) != ORDERED.index(prev) + 1):
        raise HTTPException(400, f"Invalid move {prev} -> {new}")
    if new == "canceled" and prev in ("in_transit", "received") and not data.return_location_id:
        # goods already left the source — caller names the receiving warehouse
        raise HTTPException(400, "Goods already shipped: pass return_location_id to choose the warehouse taking them back")
    if new == "canceled" and data.return_location_id:
        await require_location(db, current.org_id, data.return_location_id)
    if new in ("received", "completed"):
        await _guard_destination(db, current, t)
    elif new != "canceled" or prev == "ready":       # packing, shipping, or unpacking at the source
        await _guard_source(db, current, t, packing=new == "ready")
    elif prev == "draft":
        await _guard_plan(db, current, (t.from_location_id, t.from_warehouse_id), (t.to_location_id, t.to_warehouse_id))
    elif no := await _may(db, current, data.return_location_id, None):      # the goods land there
        raise no
    if new == "ready":
        # council M7: holds past their date used to block the box-up until someone opened the
        # reservations list. Released before the claim below, so nothing of this move is committed yet.
        from backend.routers.inventory import _release_expired
        await _release_expired(db, current.org_id)
    # A transfer made "ready" before the count-once fix held its units as reserved AND off the
    # shelf, and logged nothing until it shipped: those still release the hold the old way.
    # (Read before the claim below moves t.status on.)
    legacy_ready = prev == "ready" and not (await db.execute(select(StockMovement.id).where(
        StockMovement.ref_type == "transfer", StockMovement.ref_id == t.id,
        StockMovement.movement_type == "transfer_out").limit(1))).scalar_one_or_none()
    # Claim the move before touching stock: a second identical request (double click, retry)
    # read the same old status, and must not reserve, ship, credit or un-reserve a second time.
    if not await claim_status(db, t, prev, new):
        raise HTTPException(409, "Someone else just changed this transfer. Refresh and try again.")
    # INV-11: the lines as they are now, after the claim — a receive that committed in between set
    # the counts this move credits.
    lines = (await db.execute(select(StockTransferLine).where(StockTransferLine.transfer_id == tid)
                              .execution_options(populate_existing=True))).scalars().all()

    if new == "canceled":
        parts = await _parts(db, current.org_id, lines)
        packed = await _packed_from(db, t)
        if prev == "ready":
            # the units were set aside (taken off the shelf) at "ready": put them back
            await _lock_rows(db, lines, t.from_location_id)
            for l in lines:
                units = await _box_units(db, current.org_id, l.serial_ids, lock=True)
                landed_in = await _take_back(db, t, l, units, packed, t.from_location_id, t.from_warehouse_id,
                                             loose_to_default=False)
                if legacy_ready:
                    await stock_rows.reserve(db, l.part_id, t.from_location_id, -l.qty,
                                             ref_type="transfer", ref_id=t.id)
                else:
                    for b in landed_in:
                        q = b[1]
                        db.add(StockMovement(part_id=l.part_id, location_id=t.from_location_id, bin_id=b[0],
                                             warehouse_id=b.warehouse_id,
                                             movement_type="transfer_cancel", qty=q,
                                             ref_type="transfer", ref_id=t.id))
                for u in units:
                    serial_log.record(db, u, "restored", ref_type="transfer", ref_id=t.id,
                                      label=f"Transfer {t.transfer_number} canceled", actor_id=current.id)
                if not legacy_ready and l.part_id in parts:     # a legacy ready never drew its layers
                    chunks = await _shipped(db, t, l, parts[l.part_id], current=current)
                    landed = await _land(db, t, l, parts[l.part_id], t.from_location_id, t.from_warehouse_id, chunks,
                                         float(l.qty or 0), refill=True)
                    _point_units(units, landed)
        elif prev in ("in_transit", "received"):
            back = data.return_location_id
            await _lock_rows(db, lines, t.from_location_id, back)
            for l in lines:
                units = await _box_units(db, current.org_id, l.serial_ids, lock=True)
                landed_in = await _take_back(db, t, l, units, packed, back, None, loose_to_default=True)
                for u in units:
                    serial_log.record(db, u, "returned", ref_type="transfer", ref_id=t.id,
                                      label=f"Transfer {t.transfer_number} canceled", actor_id=current.id)
                if l.part_id in parts:
                    chunks = await _shipped(db, t, l, parts[l.part_id], current=current)
                    landed = await _land(db, t, l, parts[l.part_id], back, None, chunks, float(l.qty or 0), refill=True)
                    _point_units(units, landed)
                for b in landed_in:
                    db.add(StockMovement(part_id=l.part_id, location_id=back, bin_id=b[0], warehouse_id=b.warehouse_id,
                                         movement_type="receive", qty=b[1],
                                         ref_type="transfer_cancel", ref_id=t.id))
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "transfer", t.id,
                               f"Transfer {t.transfer_number} canceled", by=current)
        await db.commit()
        return {"ok": True, "status": t.status}

    if new == "ready":
        # Set the units aside at the source: they come off the shelf now (guarded decrement so two
        # transfers can't grab the same units) and are counted ONCE — not also held as reserved,
        # which used to count them twice (10 on hand, 3 boxed → only 4 left reservable). Units
        # other jobs have reserved can't be boxed.
        # Take the product locks first (id order), THEN the stock rows — the same order a bulk adjust,
        # write-off and supplier return use, so none of them can deadlock against this one.
        await _lock_rows(db, lines, t.from_location_id)
        parts = await _parts(db, current.org_id, lines)
        by_id = {l.id: l for l in lines}
        sent = set()      # lines whose bins came with this request
        for pack in (data.lines or []) if await bin_picks.enabled(db, current.org_id) else []:
            l = by_id.get(pack.line_id)
            if l is None:
                raise HTTPException(404, "That line isn't on this transfer")
            if l.serial_ids or not pack.bins:      # a named unit leaves its own bin
                continue
            picks = bin_picks.merged(pack.bins, None, l.qty)
            bin_picks.check_total(picks, l.qty, parts[l.part_id].name if l.part_id in parts else "this product")
            auto = {} if bin_picks.is_chosen(picks) else {"auto": True}
            l.bins = [{"bin_id": b, "qty": q, **auto} for b, q in picks]
            sent.add(l.id)
        # lines whose bins somebody chose are packed first, so the others can't use those bins up
        for l in sorted(lines, key=lambda x: not any(not p.get("auto") for p in x.bins or [])):
            avail, held = await stock_rows.totals(db, l.part_id, t.from_location_id)
            free = avail - max(held, 0)
            if free < l.qty:
                part = (await db.execute(select(Part).where(
                    Part.id == l.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
                raise HTTPException(409, f"Only {max(free, 0):g} of '{part.name if part else l.part_id}' free "
                                         f"at the source warehouse")
            units = await _box_units(db, current.org_id, l.serial_ids, lock=True)
            if any(u.status != "in_stock" or u.location_id != t.from_location_id for u in units):
                gone = next(u for u in units if u.status != "in_stock" or u.location_id != t.from_location_id)
                raise HTTPException(409, f"{gone.serial_number} isn't in stock at the source any more")
            drawn: list = []
            try:      # ii144a: guarded per-bin decrements (a unit from its own bin)
                for u in units:
                    drawn += await stock_rows.draw(db, l.part_id, t.from_location_id, 1, bin_id=u.bin_id)
                    u.status = "in_transit"
                    serial_log.record(db, u, "moved", ref_type="transfer", ref_id=t.id,
                                      label=f"Packed for transfer {t.transfer_number}", actor_id=current.id)
                picks = None if units else [(p["bin_id"], float(p["qty"])) for p in l.bins or []]
                if picks:
                    # Bins the screen filled in give way, and so does a choice saved
                    # earlier whose bin was deleted since. A bin named just now is taken from or refused.
                    if all(p.get("auto") for p in l.bins) or l.id not in sent and \
                            await bin_picks.any_gone(db, current.org_id, t.from_location_id, picks):
                        picks = bin_picks.Prefilled(picks)
                    picks = await bin_picks.settle(db, current.org_id, parts[l.part_id], picks,
                                                   t.from_location_id, float(l.qty), exact=False)
                if picks:
                    drawn += await bin_picks.draw(db, current.org_id, parts[l.part_id], t.from_location_id, picks)
                rest = l.qty - len(units) - bin_picks.total(picks or [])     # units scanned on later, too
                if rest > 1e-9:
                    drawn += await stock_rows.draw(db, l.part_id, t.from_location_id, rest)
                if l.bins and not units:      # what really left
                    l.bins = [{"bin_id": b, "qty": q} for b, q in stock_rows.per_bin(drawn)]
            except stock_rows.NotEnoughStock:
                raise HTTPException(409, "Stock changed while reserving. Try again")
            # council M3: one movement per layer drawn, at its cost (what "completed" lands), and per bin
            chunks = (await _take_layers(db, parts[l.part_id], t.from_location_id, float(l.qty), units)
                      if l.part_id in parts else [(float(l.qty), 0.0)])
            stamp = now_utc()
            for i, left in enumerate(_by_bin_and_cost(stock_rows.per_bin(drawn), chunks)):
                b, q, c = left
                db.add(StockMovement(part_id=l.part_id, location_id=t.from_location_id, bin_id=b,
                                     warehouse_id=left.warehouse_id,
                                     movement_type="transfer_out", qty=-q, unit_cost=c,
                                     ref_type="transfer", ref_id=t.id, created_by_id=current.id,
                                     created_at=stamp + timedelta(microseconds=i)))
    elif new == "in_transit":
        # leave the source: already off the shelf (and logged) since "ready"
        if legacy_ready:
            for l in lines:
                await stock_rows.reserve(db, l.part_id, t.from_location_id, -l.qty,
                                         ref_type="transfer", ref_id=t.id)
                db.add(StockMovement(part_id=l.part_id, location_id=t.from_location_id,
                                     movement_type="transfer_out", qty=-l.qty,
                                     ref_type="transfer", ref_id=t.id))
    elif new == "received":
        t.received_at = now_utc()   # arrived, held for verification
    elif new == "completed":
        # Build 93: credit the destination with what *actually arrived*, not what was
        # shipped. If nobody verified the lines, the shipped quantity stands — but a
        # confirmed shortage must not silently reappear as stock at the far end.
        await _lock_rows(db, lines, t.from_location_id, t.to_location_id)
        parts = await _parts(db, current.org_id, lines)
        for l in lines:
            qty_in = l.qty_received if l.qty_received is not None else l.qty
            to_bin = await stock_rows.landing_bin(db, current.org_id, t.to_location_id, l.to_bin_id,
                                                  warehouse_id=t.to_warehouse_id)
            row = await stock_rows.add(db, l.part_id, t.to_location_id, qty_in, bin_id=to_bin) if qty_in else None
            arrived_in = row.warehouse_id if row is not None and row.warehouse_id else \
                await stock_rows.warehouse_for(db, t.to_location_id, to_bin)
            # council M3: what arrived lands on layers at the destination, at the costs it shipped at
            landed = {}
            if l.part_id in parts:
                chunks = await _shipped(db, t, l, parts[l.part_id], current=current)
                if l.serial_ids:     # the units that arrived, each at its own cost, not the oldest ones
                    came = set(l.received_serial_ids if l.received_serial_ids is not None else l.serial_ids)
                    chunks = _unit_chunks([u for u in await _box_units(db, current.org_id, l.serial_ids, lock=True)
                                           if u.id in came])
                landed = await _land(db, t, l, parts[l.part_id], t.to_location_id, t.to_warehouse_id, chunks,
                                     float(qty_in or 0), refill=False)
            # QA F2: what shipped comes in, and the shortfall is booked as a loss where it was found.
            # The source already logged the whole shipment out, so a second loss there counted it twice
            # (movements no longer summed to the stock on the shelf).
            if l.qty:
                db.add(StockMovement(part_id=l.part_id, location_id=t.to_location_id,
                                     warehouse_id=arrived_in, bin_id=to_bin,
                                     movement_type="transfer_in", qty=l.qty,
                                     ref_type="transfer", ref_id=t.id))
            arrived = set(l.received_serial_ids if l.received_serial_ids is not None else (l.serial_ids or []))
            for u in await _box_units(db, current.org_id, l.serial_ids, lock=True):
                if u.id in arrived:
                    _place(u, t.to_location_id, t.to_warehouse_id)
                    u.bin_id = to_bin
                    _point_units([u], landed)
                    serial_log.record(db, u, "moved", ref_type="transfer", ref_id=t.id,
                                      label=f"Arrived on transfer {t.transfer_number}", actor_id=current.id)
                else:
                    u.status = "written_off"
                    serial_log.record(db, u, "written_off", ref_type="transfer", ref_id=t.id,
                                      label=f"Missing from transfer {t.transfer_number}", actor_id=current.id)
            missing = (l.qty or 0) - qty_in
            if missing > 0:
                db.add(StockMovement(part_id=l.part_id, location_id=t.to_location_id,
                                     warehouse_id=arrived_in, bin_id=to_bin,
                                     movement_type="transfer_shortage", qty=-missing,
                                     ref_type="transfer", ref_id=t.id))
        t.completed_at = now_utc()

    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "transfer", t.id,
                           f"Transfer {t.transfer_number}: {new.replace('_', ' ')}", by=current)
    await db.commit()
    return {"ok": True, "status": t.status}


# ── Build 93: verify what arrived, and scan lines in ─────────────────────────
class ReceiveLine(BaseModel):
    line_id: Optional[str] = None
    part_id: Optional[str] = None     # QA F2: or name the product, as the person holding the box knows it
    code: Optional[str] = None        # … by its barcode / SKU
    qty_received: Qty
    serials: Optional[list[str]] = None   # a serialized line: the IMEIs / serials that arrived
    to_bin_id: Optional[str] = None       # put it in this bin instead of the one planned; "" = the default bin


class ReceiveIn(BaseModel):
    lines: list[ReceiveLine]


@router.post("/{tid}/receive")
async def receive_lines(
    tid: str, data: ReceiveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Confirm, line by line, what actually turned up at the destination.

    This is the step that catches a box that left with ten and arrived with nine. Until
    it's done, completing the transfer assumes everything arrived; once it's done, the
    destination is credited with the verified count and the difference is booked as a
    loss on arrival rather than quietly vanishing.
    """
    # Audit INV-11: locked and read fresh — a complete (or cancel) that claimed the transfer first
    # is seen here, and one that comes after waits for this receive (its claim updates this row).
    t = await _mine(db, current, tid, lock=True)
    await _guard_destination(db, current, t)
    if t.status not in ("in_transit", "received"):
        raise HTTPException(409, f"Can't verify a transfer that is {humanize(t.status)}")

    discrepancies = 0
    bins_on = await bin_picks.enabled(db, current.org_id)
    for r in data.lines:
        ln = await _receive_line(db, current.org_id, tid, r)
        if r.qty_received < 0:
            raise HTTPException(422, "Received quantity can't be negative")
        part = (await db.execute(select(Part).where(Part.id == ln.part_id))).scalar_one_or_none()
        if part:
            stock_rows.check_whole(part, r.qty_received)
        if r.qty_received > (ln.qty or 0):
            raise HTTPException(
                409, f"Received {r.qty_received:g} but only {ln.qty:g} was shipped. "
                     f"check the line before confirming.")
        if r.to_bin_id is not None and bins_on:      # "" = back to the default bin
            if r.to_bin_id:
                await stock_rows.check_bin(db, current.org_id, t.to_location_id, r.to_bin_id)
            ln.to_bin_id = r.to_bin_id or None
        ln.qty_received = r.qty_received
        if ln.serial_ids:
            ln.received_serial_ids = await _arrived_units(db, current.org_id, ln, r)
        if r.qty_received != ln.qty:
            discrepancies += 1

    if t.status == "in_transit":
        t.status = "received"
        t.received_at = now_utc()
        from backend.routers.feed import log_system_event
        short = f" ({_count_products(discrepancies)} not as sent)" if discrepancies else ""
        await log_system_event(db, current.org_id, "transfer", t.id,
                               f"Transfer {t.transfer_number}: received{short}", by=current)
    await db.commit()
    return {"ok": True, "status": t.status, "discrepancies": discrepancies}


async def _receive_line(db, org_id: str, tid: str, r: ReceiveLine) -> StockTransferLine:
    """The transfer line a received row means: its line id, else the one line for the product."""
    q = (select(StockTransferLine).where(StockTransferLine.transfer_id == tid)
         .with_for_update().execution_options(populate_existing=True))
    if r.line_id:
        ln = (await db.execute(q.where(StockTransferLine.id == r.line_id))).scalar_one_or_none()
        if not ln:
            raise HTTPException(404, f"Line {r.line_id} not found on this transfer")
        return ln
    part_id = r.part_id
    if not part_id and r.code:
        from backend.services import product_codes
        part_id = (await db.execute(select(Part.id).where(
            Part.org_id == org_id, product_codes.matches_code(org_id, r.code.strip()))
            .order_by(Part.active.desc()))).scalars().first()
    if not part_id:
        raise HTTPException(422, "Say which line arrived: line_id, part_id or code")
    found = (await db.execute(q.where(StockTransferLine.part_id == part_id))).scalars().all()
    if not found:
        raise HTTPException(404, "That product isn't on this transfer")
    if len(found) > 1:
        raise HTTPException(409, "That product is on more than one line. Receive it on the line itself")
    return found[0]


async def _arrived_units(db, org_id: str, ln: StockTransferLine, r: ReceiveLine) -> list:
    """Which of a serialized line's units arrived: the serials named, or all of them when none is
    short. A short serialized line has to say which phones are missing."""
    from backend.services.serial_intake import normalize as _sn_norm
    units = await _box_units(db, org_id, ln.serial_ids)
    if not r.serials:
        if abs(r.qty_received - len(units)) > 1e-9:
            raise HTTPException(422, "Scan the IMEI / serial of each unit that arrived")
        return [u.id for u in units]
    key = lambda v: _sn_norm(v)[0] or v.strip()   # noqa: E731
    by_sn = {key(u.serial_number): u.id for u in units}
    got = list(dict.fromkeys(by_sn.get(key(x)) for x in r.serials if x and x.strip()))
    if None in got:
        raise HTTPException(409, "A serial that arrived isn't on this transfer")
    if len(got) != r.qty_received:
        raise HTTPException(422, f"{len(got)} serials for {r.qty_received:g} received")
    return got


class TransferScanIn(BaseModel):
    code: str                 # barcode or SKU
    qty: Qty = 1


@router.post("/{tid}/scan")
async def scan_transfer_line(
    tid: str, data: TransferScanIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Build lines by scanning items into the box. Repeat scans add up rather than
    replacing, which is what pointing a scanner at a shelf actually means."""
    t = await _mine(db, current, tid)
    await _guard_plan(db, current, (t.from_location_id, t.from_warehouse_id), (t.to_location_id, t.to_warehouse_id))
    if t.status != "draft":
        raise HTTPException(409, "Lines can only be added while the transfer is a draft")

    if data.qty <= 0:
        raise HTTPException(422, "Scan a quantity above zero. To remove a line, edit the transfer")
    code = data.code.strip()
    from backend.services import product_codes
    part = (await db.execute(select(Part).where(
        Part.org_id == current.org_id, product_codes.matches_code(current.org_id, code))
        .order_by(Part.active.desc()))).scalars().first()
    unit = None
    if not part:      # QA F2: a phone's IMEI says which unit goes in the box
        from backend.services.serial_intake import matches as _sn_matches
        unit = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == current.org_id, SerializedItem.status == "in_stock",
            SerializedItem.location_id == t.from_location_id,
            _sn_matches(SerializedItem.serial_number, code)))).scalars().first()
        if unit:
            part = (await db.execute(select(Part).where(
                Part.id == unit.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
    if not part:
        raise HTTPException(404, f"Nothing matches “{code}”")
    await stock_rows.require_tracked(db, part, doing="there is nothing to transfer")
    if part.serialized and not unit:
        raise HTTPException(422, f"Scan the IMEI / serial of the “{part.name}” going in the box")
    qty = 1 if unit else data.qty
    stock_rows.check_whole(part, qty)

    ln = (await db.execute(select(StockTransferLine).where(
        StockTransferLine.transfer_id == tid,
        StockTransferLine.part_id == part.id))).scalars().first()
    if ln:
        await add_to_column(db, ln, "qty", qty, round_to=None)   # two scanners on one box both count
        if unit:      # the row is locked by the increment: the unit list can't lose a concurrent scan
            await db.refresh(ln, attribute_names=["serial_ids"])
            if unit.id in (ln.serial_ids or []):
                raise HTTPException(409, f"{unit.serial_number} is already in the box")
            ln.serial_ids = [*(ln.serial_ids or []), unit.id]
    else:
        ln = StockTransferLine(transfer_id=tid, part_id=part.id, qty=qty,
                               serial_ids=[unit.id] if unit else None)
        db.add(ln)
    await db.commit()
    await db.refresh(ln)
    serials = (await _serials_by_line(db, current.org_id, [ln])).get(ln.id, [])
    return {"ok": True, "line_id": ln.id, "part_id": part.id, "part_name": part.name, "qty": ln.qty,
            "serials": serials}
