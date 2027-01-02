import base64 as _base64
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, or_, select, true, update
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, load_only, selectinload

from backend.core import paging as _paging
from backend.db.database import get_db
from backend.models import Employee, Part, SerializedItem, StockLevel, StockMovement, _uuid as _new_id
from backend.services import bin_picks
from backend.services import product_codes, stock_bar, stock_layers, stock_locks, stock_places, stock_posting, stock_rows
from backend.services.currency import group_amount
from backend.services.serial_intake import SerialStr
from backend.services.auth import get_current_employee, has_perm, require_perm, require_perm_any
from backend.services.batching import names_by_id
from backend.services.numbering import next_number
from backend.services.valuation import cost_or_blank
from backend.services.redact import assert_sees_prices, can_see_costs, can_see_prices, drop_cost_fields, hide_prices
from backend.services.dates import now_utc
from backend.services.owned import get_owned_or_404, problem, require_location
from backend.services.money import Pct, Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/inventory", tags=["inventory"])

class PartIn(BaseModel):
    uom: str = "pcs"
    name: str
    sku: Optional[str] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    cost_price: float = 0.0
    sell_price: float = 0.0
    repair_price: float = 0.0
    barcode: Optional[str] = None
    code: Optional[str] = None           # internal code (ii144a: may be the shop's unique identifier)
    min_stock: int = 0
    min_order_qty: Qty = 0
    weight: Optional[float] = None       # kg — used for weight-basis freight allocation (144ar)
    dimensions: Optional[str] = None     # "LxWxH" cm
    track_inventory: Optional[bool] = None
    active: Optional[bool] = None        # false archives (refused while the product still has stock)
    write_off_remaining: Optional[bool] = None   # with active=false: write the stock off, then archive

    @field_validator("cost_price", "sell_price", "repair_price")
    @classmethod
    def _price_in_range(cls, v):
        # W3-D: a price past the column (99999999999) was a Postgres numeric-overflow 500
        from backend.services.money import check_money
        return check_money(v, allow_negative=True)

_ADJUST_TYPES = {"receive", "adjust", "writeoff"}


class StockAdjust(BaseModel):
    location_id: str
    qty: Qty
    movement_type: str = "receive"  # receive|writeoff|adjust (transfers go through /transfers)
    note: Optional[str] = None
    # What stock coming in cost (opening stock, a count-up). Omitted → the current average cost,
    # else the catalog cost — never 0 by accident, which made COGS 0 and margins nonsense.
    unit_cost: Optional[float] = Field(None, ge=0)
    # QA F2: a serialized product's stock only rises with one serial / IMEI per unit coming in
    serials: Optional[list[SerialStr]] = Field(None, max_length=500)
    bin_id: Optional[str] = None      # the bin it goes into, or comes out of
    bins: Optional[list[bin_picks.BinPick]] = Field(None, max_length=200)   # stock out of several bins


# A stock quantity above this is almost certainly a barcode/serial typed into the
# qty field (e.g. a 13-digit EAN), not a real count — reject it at the boundary so
# it never lands in qty_available and blows up the inventory reports.
import math as _math

MAX_STOCK_QTY = 1_000_000


def _guard_qty(*vals) -> None:
    for v in vals:
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise HTTPException(422, "Quantity must be a number")
        if not _math.isfinite(f) or abs(f) > MAX_STOCK_QTY:
            raise HTTPException(422, f"Quantity {v} is out of range (max {MAX_STOCK_QTY:,}). "
                                     "This looks like a barcode or serial, not a count.")

async def _reachable_rows(db, current, rows):
    """Audit SEC-04: the stock rows / movements / layers / holds at warehouses this person may
    reach (all of them for an unrestricted role)."""
    from backend.services import warehouses as _whs
    r = await _whs.reach(db, current)
    if r is None:
        return list(rows)
    return [x for x in rows if _whs.reachable(r, getattr(x, "location_id", None), getattr(x, "warehouse_id", None))]


async def _rows_here(db, current, rows):
    """The records of stock (movements, layers, holds) at the places this person works with: their role's
    locations and warehouses both count. The plain product figures above stay as wide as the warehouses."""
    places = await stock_places.places_for(db, current)
    return [x for x in rows if places.holds(x.location_id, getattr(x, "warehouse_id", None))]


_FULL_PHOTO = object()


def _ser_part(p: Part, stock: list[StockLevel], image=_FULL_PHOTO) -> dict:
    """`image`: the full photo by default; the list passes a thumbnail (PERF-03)."""
    total_qty = sum(s.qty_available for s in stock if s.part_id == p.id)
    total_res = sum(s.qty_reserved for s in stock if s.part_id == p.id)
    from backend.services.margin import unit_margin_pct
    margin = unit_margin_pct(p.sell_price, p.avg_cost, p.cost_price)
    return {
        "id": p.id, "sku": p.sku, "uom": p.uom, "name": p.name, "brand": p.brand,
        "category": p.category, "category_id": getattr(p, "category_id", None),
        "cost_price": p.cost_price, "avg_cost": p.avg_cost, "sell_price": p.sell_price, "repair_price": p.repair_price,
        "barcode": p.barcode, "mpn": p.mpn, "min_stock": p.min_stock, "margin_pct": margin,
        "weight": getattr(p, "weight", None), "dimensions": getattr(p, "dimensions", None),
        "image_data": getattr(p, "image_data", None) if image is _FULL_PHOTO else image,
        "min_order_qty": getattr(p, "min_order_qty", 0) or 0,
        "qty_available": total_qty, "qty_reserved": total_res,
        "low_stock": stock_rows.is_tracked(p) and total_qty <= p.min_stock,
        "track_inventory": getattr(p, "track_inventory", True),
        "created_at": p.created_at.isoformat(),
    }

@router.get("/parts")
async def list_parts(
    search: Optional[str] = None, category: Optional[str] = None,
    category_id: Optional[str] = None,        # build 144ao: filter by the managed category tree
    location_id: Optional[str] = None,        # build 140: show stock for one branch
    device_id: Optional[str] = None,          # 144jt: flag/limit parts that fit this device
    compatible_only: bool = False,
    low_stock: bool = False, skip: int = 0, limit: int = Query(100, ge=1, le=500),
    q_: Optional[str] = Query(None, alias="q"),   # QA E6: `q` accepted as another name for `search`
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    search = search or q_
    q = select(Part).where(Part.org_id == current.org_id, Part.active == True)
    if search:
        # Build 144an — POS findability: match name, SKU, barcode, or internal code.
        q = q.where(product_codes.list_search(current.org_id, search))   # + extra barcodes (ii144a)
    if category_id:
        q = q.where(Part.category_id == category_id)
    if category:
        q = q.where(Part.category == category)
    # PERF-20: a stable order, so pages never repeat or skip a product, and a total over every
    # match, not the page. PERF-03: the photo is sent as a list thumbnail, never read whole here.
    total = None
    if not (low_stock or compatible_only):       # those two filter in Python, below
        total = (await db.execute(select(func.count()).select_from(
            q.with_only_columns(Part.id).order_by(None).subquery()))).scalar_one()
    if low_stock:
        q = q.where(stock_rows.TRACKED)
    result = await db.execute(q.options(defer(Part.image_data))
                              .order_by(Part.name, Part.id).offset(skip).limit(limit))
    parts = result.scalars().all()
    from backend.routers.catalog_products import _thumbnails
    thumbs = await _thumbnails(db, [p.id for p in parts])

    part_ids = [p.id for p in parts]
    _sq = select(StockLevel).where(StockLevel.part_id.in_(part_ids))
    if location_id:
        _sq = _sq.where(StockLevel.location_id == location_id)
    stock_result = await db.execute(_sq)
    stocks = await _reachable_rows(db, current, stock_result.scalars().all())   # SEC-04

    items = [_ser_part(p, stocks, image=thumbs.get(p.id)) for p in parts]
    if not await can_see_prices(db, current, till=True):
        items = [hide_prices(i) for i in items]
    if device_id:
        from backend.models import Device
        from backend.services.compatibility import part_fits
        dev = (await db.execute(select(Device).where(
            Device.id == device_id, Device.org_id == current.org_id))).scalar_one_or_none()
        by_id = {p.id: p for p in parts}
        for it in items:
            it["fits"] = part_fits(by_id[it["id"]].compatibility_json, dev.brand, dev.model) if dev else False
        if compatible_only:
            items = [i for i in items if i.get("fits")]
    if low_stock:
        items = [i for i in items if i["low_stock"]]
    return {"total": len(items) if total is None else total, "items": items}


@router.get("/scan")
async def scan_resolve(
    code: str,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 144an — resolve a scanned/typed code to a product for the POS. Matches, in
    order: exact SKU, barcode, internal code, MPN, then a serialized unit's serial number.
    Returns the product (with stock) and, for a serial hit, which unit was matched."""
    from backend.services import scan_codes
    raw = (code or "").strip()
    scan = scan_codes.parse(raw)       # ii144b: AIM prefix stripped, GS1 label read
    code = scan.text
    if not code:
        raise HTTPException(400, "No code provided")
    base = select(Part).where(Part.org_id == current.org_id, Part.active == True)  # noqa: E712
    part = (await db.execute(base.where(product_codes.matches_code(
        current.org_id, raw, include_mpn=True)))).scalars().first()    # MPNs are unique case-insensitively
    matched_serial = None
    matched_on = None
    if part:
        matched_on = ("sku" if (part.sku or "").lower() == code.lower() else "code" if part.code == code
                      else "mpn" if (part.mpn or "").lower() == code.lower() else "barcode")
    else:
        from backend.services.serial_intake import matches as _sn_matches
        si = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == current.org_id,
            or_(*[_sn_matches(SerializedItem.serial_number, t) for t in (scan.serial, scan.clean) if t])
        ))).scalars().first()      # the GS1 (21) serial, or the code exactly as scanned
        if si:
            part = (await db.execute(base.where(Part.id == si.part_id))).scalars().first()
            matched_serial = si.serial_number
            matched_on = "serial"
    if not part:
        raise HTTPException(404, "No product matches that code")
    _sq = select(StockLevel).where(StockLevel.part_id == part.id)
    if location_id:
        _sq = _sq.where(StockLevel.location_id == location_id)
    stocks = (await db.execute(_sq)).scalars().all()
    product = _ser_part(part, stocks)
    if not await can_see_prices(db, current, till=True):
        product = hide_prices(product)
    return {"matched_on": matched_on, "serial": matched_serial or scan.serial, "product": product,
            "scan": scan.as_dict()}

@router.post("/parts", status_code=201)
async def create_part(
    data: PartIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_products")),
):
    payload = product_codes.clean_codes(data.model_dump())   # " abc-1 " and "abc-1" are one SKU
    if not payload.get("name"):
        raise HTTPException(422, "Name is required")
    payload.pop("write_off_remaining", None)
    for k in ("active", "track_inventory"):     # left out: the default
        if payload.get(k) is None:
            payload.pop(k, None)
    if not await can_see_costs(db, current):
        drop_cost_fields(payload)
    part = Part(org_id=current.org_id, **payload)
    await product_codes.ensure_identity_free(db, current.org_id, name=part.name, sku=part.sku,
                                             barcode=part.barcode, code=part.code)
    await product_codes.fill_new_product(db, part)
    db.add(part)
    await db.commit()
    await db.refresh(part)
    from backend.services.scan_codes import gtin_warning
    _bw = gtin_warning(part.barcode)
    return {"id": part.id, "name": part.name, "sku": part.sku, **({"warnings": [_bw]} if _bw else {})}

@router.get("/parts/{part_id}")
async def get_part(
    part_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    result = await db.execute(select(Part).where(Part.id == part_id, Part.org_id == current.org_id))
    part = result.scalar_one_or_none()
    if not part:
        raise HTTPException(404, "Part not found")
    stock_result = await db.execute(select(StockLevel).where(StockLevel.part_id == part_id))
    stocks = await _reachable_rows(db, current, stock_result.scalars().all())   # SEC-04
    out = _ser_part(part, stocks)
    return out if await can_see_prices(db, current, till=True) else hide_prices(out)

@router.put("/parts/{part_id}")
async def update_part(
    part_id: str, data: PartIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_products")),
):
    result = await db.execute(select(Part).where(Part.id == part_id, Part.org_id == current.org_id))
    part = result.scalar_one_or_none()
    if not part:
        raise HTTPException(404, "Part not found")
    # exclude_unset so a client that omits a field (e.g. an older bundle without weight)
    # leaves it untouched instead of nulling it.
    payload = product_codes.clean_codes(data.model_dump(exclude_unset=True))
    if "name" in payload and not payload["name"]:
        raise HTTPException(422, "Name is required")
    write_off = bool(payload.pop("write_off_remaining", None))
    if payload.get("track_inventory", True) is None:
        payload.pop("track_inventory")
    if not await can_see_costs(db, current):
        drop_cost_fields(payload)
    if not await can_see_prices(db, current, till=True):     # a form that showed no price can't wipe it
        payload.pop("sell_price", None)
        payload.pop("repair_price", None)
    if "active" in payload:
        if payload["active"] is None:
            payload.pop("active")
        elif payload["active"] is False and part.active:
            from backend.services import stock_archive
            why = await product_codes.in_use_blocker(db, current.org_id, part)   # open job / estimate / PO
            if why:
                raise HTTPException(409, f"Can't archive “{part.name}”: it is {why}. Remove it there first.")
            if write_off:      # one step: what's left on the shelf is written off, then archived
                await stock_archive.write_off_remaining(db, current, part)
            why = await stock_archive.archive_blocker(db, current.org_id, part)
            if why:
                raise HTTPException(409, f"Can't archive “{part.name}”: {why}, "
                                         "or archive with write_off_remaining.")
    checks = set(payload)
    if payload.get("active") and not part.active:
        checks |= {"name", "sku", "barcode", "code"}     # coming back: its identity must be free again
    await product_codes.ensure_identity_free(
        db, current.org_id, exclude_part_id=part.id, fields=checks, **{
            k: payload.get(k, getattr(part, k)) for k in ("name", "sku", "barcode", "code")})
    from backend.services import stock_tracking
    await stock_tracking.apply(db, part, payload.pop("track_inventory", None), fields=payload)
    for k, v in payload.items():
        setattr(part, k, v)
    await db.commit()
    return {"ok": True}

@router.post("/parts/{part_id}/adjust")
async def adjust_stock(
    part_id: str, data: StockAdjust,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    return await _do_adjust(part_id, data, db, current)


async def _do_adjust(part_id: str, data: StockAdjust, db: AsyncSession, current: Employee,
                     *, commit: bool = True):
    """Core of one stock adjustment, shared by the /adjust route and bulk-adjust. With commit=False
    the caller owns the transaction: bulk-adjust applies every row and commits once, so a refused
    row rolls the whole batch back instead of leaving earlier rows saved (and a re-press can't
    double-count)."""
    _guard_qty(data.qty)
    # Receive and write-off are a positive count of units moving in the named direction (a negative
    # "receive" used to take stock out, and a negative write-off put it back in). A correction
    # ("adjust") can go either way: down goes out through the write-off path below.
    if not data.qty or (data.qty < 0 and data.movement_type != "adjust"):
        raise HTTPException(422, "Quantity must be greater than zero")
    if data.movement_type not in _ADJUST_TYPES:
        raise HTTPException(422, "movement_type must be one of: " + ", ".join(sorted(_ADJUST_TYPES)))
    result = await db.execute(select(Part).where(Part.id == part_id, Part.org_id == current.org_id))
    part = result.scalar_one_or_none()
    if not part:
        raise HTTPException(404, "Part not found")
    await stock_rows.require_tracked(db, part)
    stock_rows.check_whole(part, data.qty)
    # Build 89: the warehouse must permit this action, and this employee must be
    # allowed to perform it here (per-employee access beats the role-level scope).
    _action = "writeoff" if data.movement_type == "writeoff" else \
              "transfer" if data.movement_type == "transfer" else "post"
    await require_location(db, current.org_id, data.location_id)
    _bins = data.bins or [] if await bin_picks.enabled(db, current.org_id) else None
    _w = await bin_picks.guard(db, current, _action, data.location_id,       # a bin's own warehouse decides
                               [] if _bins is None else [data.bin_id, *(b.bin_id for b in _bins if not b.auto)],
                               auto=[b.bin_id for b in _bins or [] if b.auto])
    note = (data.note or "").strip()
    ref = _new_id() if note else None      # names this change, so its reason is found again
    if note:
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="stock.adjust",
                     entity_type="stock_movement", entity_id=ref, reason=note,
                     diff={"product": part.name, "type": data.movement_type, "qty": float(data.qty)})

    if data.movement_type in ("receive", "adjust") and data.qty > 0:
        # Stock coming in is a receipt like any other: quantity, movement, FIFO layer and moving
        # average through the one inflow path, at a real cost.
        from backend.services import serial_intake
        # Blocker B-01: a blank cost must never book stock in as free. Fall back to the product's last
        # known cost (with a warning), or refuse when there's nothing to fall back on. A real 0 entered
        # on purpose (free stock) still posts at 0. (unit_cost is validated >= 0 on the model.)
        if data.unit_cost is not None:
            cost = float(data.unit_cost)
        else:
            last = part.avg_cost or part.cost_price or 0
            if not last:
                raise HTTPException(422, f"Enter a cost for “{part.name}”: it has no earlier cost to "
                                         "fall back on. For free stock, enter 0 on purpose.")
            cost = float(last)
            # B5: the amount goes in a redactable field, never in the free-text message (which the
            # cost middleware can't scrub), so a role that can't see prices can't read it there.
            db.info.setdefault(serial_intake.WARNINGS_KEY, []).append(
                {"reason": "cost_defaulted", "product": part.name, "avg_cost": cost,
                 "message": f"No cost entered for “{part.name}”, so its last known cost was used."})
        serials = await serial_intake.validate_intake(db, current.org_id, part, data.qty, data.serials)
        into, loose = await bin_picks.put_in(db, current.org_id, data.bin_id), False
        if data.bins and await bin_picks.enabled(db, current.org_id):
            picks = bin_picks.merged(data.bins, None, data.qty)
            if len(picks) > 1:
                raise HTTPException(422, "Choose one bin for stock coming in")
            bin_picks.check_total(picks, data.qty, part.name)
            into = picks[0][0]
            loose = into is None      # "no bin" was named, so not the default one either
        await stock_posting.apply_receipt_line(
            db, org_id=current.org_id, part=part, location_id=data.location_id, qty=data.qty,
            unit_cost=float(cost), created_by_id=current.id, ref_type=data.movement_type, ref_id=ref,
            movement_type=data.movement_type, warehouse_id=_w.id if _w else None,
            cost_known=data.unit_cost is not None, serials=serials or None, bin_id=into, loose=loose)
        warnings = serial_intake.take_warnings(db)
        if commit:
            await db.commit()
        return {"ok": True, "qty_available": (await stock_rows.totals(db, part_id, data.location_id))[0],
                "warnings": warnings}
    if data.movement_type == "writeoff" or (data.movement_type in ("receive", "adjust") and data.qty < 0):
        # Out of stock the one way (services/stock_writeoff): refused beyond what is on hand, FIFO
        # layers consumed, outflow logged negative. A write-off is sent as a positive quantity.
        if data.movement_type == "writeoff" and data.qty < 0:
            raise HTTPException(422, "Send the quantity to write off as a positive number")
        from backend.services import stock_writeoff
        if part.serialized:     # QA F2: which units left, so the units match the count
            stock_rows.check_whole(part, data.qty)
            if len(data.serials or []) != int(abs(data.qty)):
                raise HTTPException(422, f"Scan the IMEI / serial of each “{part.name}” to write off "
                                         f"({len(data.serials or [])} of {abs(data.qty):g} entered)")
            out = await stock_writeoff.write_off_units(
                db, part=part, location_id=data.location_id, serials=data.serials, created_by_id=current.id,
                movement_type=data.movement_type, ref_type=data.movement_type, ref_id=ref,
                warehouse_id=_w.id if _w else None, label=data.note, respect_reservations=True)
        else:
            out = await stock_writeoff.write_off(
                db, part=part, location_id=data.location_id, qty=abs(data.qty), created_by_id=current.id,
                movement_type=data.movement_type, ref_type=data.movement_type, ref_id=ref,
                warehouse_id=_w.id if _w else None,
                picks=bin_picks.merged(data.bins, data.bin_id, abs(data.qty)), respect_reservations=True)
        if commit:
            await db.commit()
        return {"ok": True, "qty_available": out["qty_available"]}

    movement = StockMovement(
        part_id=part_id, location_id=data.location_id,
        movement_type=data.movement_type, qty=data.qty,
        created_by_id=current.id,
        warehouse_id=_w.id if _w else None,
    )
    db.add(movement)
    if commit:
        await db.commit()
    return {"ok": True, "qty_available": (await stock_rows.totals(db, part_id, data.location_id))[0]}


class ScanAdjust(BaseModel):
    code: str                         # scanned SKU / barcode / internal code
    location_id: str
    qty: Qty
    movement_type: str = "receive"    # receive|writeoff|adjust
    note: Optional[str] = None
    # B-01: what the scanned stock cost. Blank → the product's last/avg cost, else refused; a
    # deliberate 0 (free stock) is allowed. Scan-adjust refuses a blank cost just like every other
    # inflow path, so it must be able to carry one.
    unit_cost: Optional[float] = Field(None, ge=0)
    serials: Optional[list[SerialStr]] = Field(None, max_length=500)   # QA F2: serialized products


@router.post("/scan-adjust")
async def scan_adjust(
    data: ScanAdjust,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Phase 2 — hands-free stock posting: scan a part (sku/barcode/code) + qty and
    receive / write-off / count it, without looking up the part id. Resolves the
    part, then delegates to the same adjust logic (permission + warehouse guards)."""
    code = (data.code or "").strip()
    if not code:
        raise HTTPException(422, "code required")
    part = await product_codes.find_by_code(db, current.org_id, code, active_only=False)
    serials, qty = data.serials, data.qty
    if not part:      # QA F2: a phone's IMEI names the product and the unit (writing one off, say)
        from backend.services.serial_intake import matches as _sn_matches
        unit = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == current.org_id, _sn_matches(SerializedItem.serial_number, code))
            .order_by(SerializedItem.status != "in_stock"))).scalars().first()
        if unit:
            part = (await db.execute(select(Part).where(
                Part.id == unit.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
            serials, qty = [unit.serial_number], 1.0
    if not part:
        raise HTTPException(404, "No part matches that code")
    if not part.active and (data.movement_type == "receive" or qty > 0 and data.movement_type == "adjust"):
        raise HTTPException(409, f"{part.name} is archived. Restore it before adding stock.")
    out = await adjust_stock(part.id, StockAdjust(
        location_id=data.location_id, qty=qty, unit_cost=data.unit_cost,
        movement_type=data.movement_type, note=data.note, serials=serials), db, current)
    return {**out, "part_id": part.id, "part_name": part.name, "sku": part.sku}


class PostingLine(BaseModel):
    part_id: str
    qty: Qty
    # Left out → the product's last known cost, never a silent 0 (which made COGS 0 and stock value
    # drift from the batch ledger). A deliberate 0 (free stock) is still allowed — send it explicitly.
    purchase_price: Optional[float] = Field(None, ge=0)
    markup_pct: Optional[Pct] = None   # if set, new sell price = purchase * (1 + markup/100)
    serials: Optional[list[SerialStr]] = Field(None, max_length=500)  # serial-tracked: one serial / IMEI per unit
    bin_id: Optional[str] = None         # ii144a: put away straight into a bin at the posting's location
    lot: Optional[str] = Field(None, max_length=40)   # ii144b: batch / lot (GS1 (10) from the label)


class PostingIn(BaseModel):
    location_id: str
    note: Optional[str] = None           # invoice / reference
    supplier_id: Optional[str] = None    # Build 120: which supplier this stock came from
    lines: list[PostingLine] = Field(max_length=500)


async def _do_posting(db, org_id, created_by_id, location_id, supplier_id, lines, note=None):
    """Shared posting engine used by create_posting + bulk commit. `lines` is an iterable of
    objects/dicts with part_id, qty, purchase_price, markup_pct. Assumes parts already exist.
    Returns (lines_posted, total_cost). Does NOT commit — caller owns the transaction.
    The delivery is saved as a numbered document, so one typed in wrong can be undone (Orderry).
    Serial-tracked products need one serial per unit (`serials`), checked before anything moves."""
    from backend.services import serial_intake

    def _g(ln, k, d=None):
        return getattr(ln, k, None) if not isinstance(ln, dict) else ln.get(k, d)
    posted = 0
    total_cost = 0.0
    seen_serials: set = set()
    # B3: snapshot each product's fall-back cost once, before any line posts. Two lines for the same
    # product — one with a typed cost, one blank — used to diverge: the first line moved the average,
    # then the blank line read the NEW average, so it booked a cost the review never showed. Reading
    # the fall-back once (the value the review displayed) keeps the booked cost and the screen in step.
    fallback_cost: dict[str, float] = {}
    lines = list(lines)
    # Every product first, in id order (receive_po does the same): line by line, two postings
    # holding the same products in opposite order deadlocked on each other's first line.
    await stock_locks.hold_balances(db, supplier_id=supplier_id)
    await stock_locks.hold(db, [(_g(ln, "part_id"), location_id) for ln in lines])
    from backend.models import Posting, _uuid
    from backend.models import PostingLine as DocLine
    from backend.services import numbering
    sup = (await db.execute(select(Supplier).where(
        Supplier.id == supplier_id, Supplier.org_id == org_id))).scalar_one_or_none() if supplier_id else None
    doc = Posting(org_id=org_id, number=await numbering.next_number(db, org_id, "posting", location_id=location_id),
                  supplier_id=sup.id if sup else None, note=(note or "").strip() or None, created_by_id=created_by_id)
    db.add(doc)
    await db.flush()
    for ln in lines:
        qty = float(_g(ln, "qty") or 0)
        if qty <= 0:
            raise HTTPException(422, "Quantity must be positive")
        pid = _g(ln, "part_id")
        part = (await db.execute(select(Part).where(
            Part.id == pid, Part.org_id == org_id))).scalar_one_or_none()
        if not part:
            raise HTTPException(404, f"Part {pid} not found")
        await stock_rows.require_tracked(db, part, doing="no stock can be added")
        stock_rows.check_whole(part, qty)
        # Blocker B-01: a blank cost must never book stock as free. Fall back to the product's last
        # known cost (with a warning); refuse the line when there's nothing to fall back on. A real
        # 0 entered on purpose (free stock) still posts at 0. `cost_known` tells the inflow path the
        # cost is deliberate, so it weights the moving average even when that cost is 0.
        raw = _g(ln, "purchase_price")
        # Read the fall-back once per product, before any line of it has moved the average (B3).
        if part.id not in fallback_cost:
            fallback_cost[part.id] = float(part.avg_cost or part.cost_price or 0)
        if raw is None:
            last = fallback_cost[part.id]
            if not last:
                raise HTTPException(422, f"Enter a cost for “{part.name}”: it has no earlier cost to "
                                         "fall back on. For free stock, enter 0 on purpose.")
            cost = float(last)
            # B5: the cost goes in a redactable `avg_cost` field, never in the free-text message —
            # the message passes straight through to the client, so a role that can't see prices
            # would read the amount there. The field is stripped for that role by the cost middleware.
            db.info.setdefault(serial_intake.WARNINGS_KEY, []).append(
                {"reason": "cost_defaulted", "product": part.name, "avg_cost": cost,
                 "message": f"No cost entered for “{part.name}”, so its average cost was used."})
        else:
            cost = float(raw)
        serials = await serial_intake.validate_intake(db, org_id, part, qty, _g(ln, "serials"), seen_serials)
        from backend.services import inventory_alerts as _alerts
        before_oh = await _alerts.global_on_hand(db, part.id)
        markup = _g(ln, "markup_pct")
        line = DocLine(id=_uuid(), org_id=org_id, posting_id=doc.id, part_id=part.id, qty=qty, unit_cost=q2(cost),
                       markup_pct=markup if cost else None, total=q2(qty * cost))
        db.add(line)
        out: dict = {}
        await stock_posting.apply_receipt_line(
            db, org_id=org_id, part=part, location_id=location_id,
            qty=qty, unit_cost=cost, created_by_id=created_by_id,
            ref_type="posting", ref_id=doc.id, batch_id=line.id, out=out,
            serials=serials, create_batch=True, set_last_cost=True, bin_id=_g(ln, "bin_id"), lot=_g(ln, "lot"),
            supplier_id=supplier_id, cost_known=raw is not None,
            expiry_date=_g(ln, "expiry_date") if part.expiry_tracking else None)
        # 144bo: fresh stock arrived — reset low-stock dedupe + ping any job that was waiting.
        after_oh = await _alerts.global_on_hand(db, part.id)
        await _alerts.on_received(db, org_id, part, before_oh, after_oh)
        doc.warehouse_id = out["batch"].warehouse_id
        if markup is not None and cost:
            part.sell_price = q2(cost * (1 + float(markup) / 100.0))
        posted += 1
        total_cost += float(line.total)
    doc.total = total_cost = q2(total_cost)
    if sup and total_cost:
        # 144ax: single write-path keeps Supplier.balance + contact ledger in lockstep.
        from backend.services.ledger import adjust_supplier_ap
        await adjust_supplier_ap(db, org_id, sup, float(total_cost), entry_type="posting",
                                 note=f"Delivery {doc.number}", ref_type="posting", ref_id=doc.id,
                                 created_by_id=created_by_id)
    return posted, total_cost


@router.post("/postings", status_code=201)
async def create_posting(
    data: PostingIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of moving the
    stock again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "inventory.posting", data,
                          lambda: _create_posting(data, db, current))


async def _check_markup(db, current, lines) -> None:
    """A markup on a delivery sets the product's selling price, so it needs the rights the product
    form asks for."""
    if all(ln.markup_pct is None for ln in lines):
        return
    from backend.services.auth import assert_perm
    await assert_perm(db, current, "can_edit_products")
    await assert_sees_prices(db, current)


async def _create_posting(data: PostingIn, db: AsyncSession, current: Employee):
    """Bulk stock inflow (a 'posting'): receive several products at once, each with
    a purchase price and optional markup% that auto-sets the new sell price.
    Updates stock, moving-average cost, and records a movement per line."""
    if not data.location_id:
        raise HTTPException(422, "Warehouse is required")
    if not data.lines:
        raise HTTPException(422, "Add at least one product line")
    await require_location(db, current.org_id, data.location_id)
    await _guard_posting(db, current, data.location_id, [ln.bin_id for ln in data.lines])
    await _check_markup(db, current, data.lines)
    posted, total_cost = await _do_posting(
        db, current.org_id, current.id, data.location_id, data.supplier_id, data.lines, data.note)
    from backend.services import serial_intake
    warnings = serial_intake.take_warnings(db)
    await db.commit()
    return {"ok": True, "lines_posted": posted, "total_cost": total_cost, "warnings": warnings}


async def _guard_posting(db, current, location_id: str, bin_ids) -> None:
    """May this person add stock here: in the warehouses of the bins named, else in the default one."""
    named = {b or None for b in bin_ids} if await bin_picks.enabled(db, current.org_id) else {None}
    for b in sorted(named, key=lambda x: x or ""):
        await bin_picks.guard(db, current, "post", location_id, [b])


async def _posting(db, current, posting_id: str, *, lock: bool = False):
    from backend.models import Posting
    q = select(Posting).where(Posting.id == posting_id, Posting.org_id == current.org_id)
    doc = (await db.execute(q.with_for_update().execution_options(populate_existing=True) if lock else q)
           ).scalar_one_or_none()
    from backend.services import warehouses as _wh
    w = await _wh.of_document(db, current.org_id, doc.warehouse_id) if doc is not None else None
    if doc is None or not (await stock_places.places_for(db, current)).holds(w and w.location_id, doc.warehouse_id):
        raise HTTPException(404, "Delivery not found")
    return doc


@router.get("/postings/{posting_id}")
async def get_posting(
    posting_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """One delivery as it was typed in, and whether it can still be undone."""
    from backend.models import PostingLine as DocLine
    from backend.models import StockItemBatch, Warehouse
    doc = await _posting(db, current, posting_id)
    rows = (await db.execute(select(DocLine, Part.name, StockItemBatch.qty_received, StockItemBatch.qty_remaining)
                             .join(Part, Part.id == DocLine.part_id)
                             .outerjoin(StockItemBatch, StockItemBatch.id == DocLine.id)
                             .where(DocLine.posting_id == doc.id).order_by(Part.name))).all()
    used = [name for _l, name, got, left in rows if got is None or got != left]
    costs = await can_see_costs(db, current)

    async def name(model, i):
        return (await db.execute(select(model.name).where(model.id == i))).scalar() if i else None
    return {"id": doc.id, "number": doc.number, "status": doc.status, "note": doc.note,
            "at": doc.created_at.isoformat() if doc.created_at else None,
            "supplier": await name(Supplier, doc.supplier_id), "warehouse": await name(Warehouse, doc.warehouse_id),
            "created_by": await name(Employee, doc.created_by_id),
            "total": float(doc.total or 0) if costs else None,
            "used": used if doc.status == "posted" else [],
            "lines": [{"id": ln.id, "part_id": ln.part_id, "part_name": n, "qty": float(ln.qty),
                       "unit_cost": float(ln.unit_cost or 0) if costs else None} for ln, n, _g, _r in rows]}


@router.delete("/postings/{posting_id}")
async def undo_posting(
    posting_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Undo a delivery typed in wrong, while none of it has been used."""
    doc = await _posting(db, current, posting_id, lock=True)
    # claimed first, so two presses can't both take the stock out
    from backend.models import Posting
    claimed = await db.execute(update(Posting).where(Posting.id == doc.id, Posting.status == "posted")
                               .values(status="deleted"))
    if claimed.rowcount != 1:
        raise HTTPException(409, f"{doc.number} was already undone")
    from backend.services import audit
    from backend.services import warehouses as _wh
    w = await _wh.of_document(db, current.org_id, doc.warehouse_id)
    if w is not None and w.deleted_at is None:       # one deleted since holds nothing: the undo says what was used
        await _wh.guard_action(db, current, "post", warehouse=w)
    priced = await stock_posting.undo_posting(db, doc, actor_id=current.id)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="posting_undone",
                       entity_type="posting", entity_id=doc.id, diff={"number": doc.number})
    await db.commit()
    return {"ok": True, "number": doc.number, "check_prices": priced}


# ── 144bk: bulk-posting front doors (preview + commit) + bulk qty adjust ──────
class PreviewRow(BaseModel):
    code: Optional[str] = None       # sku / barcode / code typed or pasted
    mpn: Optional[str] = None        # opa: manufacturer part number column
    name: Optional[str] = None
    qty: Qty = 1
    purchase_price: Optional[float] = None
    markup_pct: Optional[Pct] = None
    product_type: Optional[str] = Field(None, max_length=60)   # 16a: supplier sheet "Type" (serialized / expiry …)
    serials: Optional[list[SerialStr]] = Field(None, max_length=500)  # serials already pasted for this row


class PostingPreviewIn(BaseModel):
    rows: list[PreviewRow] = Field(max_length=500)


@router.post("/postings/preview")
async def preview_posting(
    data: PostingPreviewIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Classify each pasted/typed row against the catalog so the user confirms before stock
    moves: `matched` (exact code/name hit), `unsure` (fuzzy candidates — pick one), or
    `new` (will be created on commit). Never writes anything. Each row also says whether it is
    serial-tracked and how many serials it still needs (`needs_serials`)."""
    import difflib

    from backend.services import serial_intake
    # ponytail: loads the org's full active catalog into memory for fuzzy matching; fine at SMB
    # scale, paginate / move matching to SQL if a tenant exceeds ~10k active SKUs.
    parts = (await db.execute(select(Part).where(
        Part.org_id == current.org_id, Part.active == True))).scalars().all()  # noqa: E712
    by_code = {}
    by_mpn = {}
    for p in parts:
        for key in (p.sku, p.barcode, p.code):
            if key:
                by_code[str(key).strip().lower()] = p
        if p.mpn:
            by_mpn[p.mpn.strip().lower()] = p
    names = {p.name.strip().lower(): p for p in parts if p.name}
    name_list = list(names.keys())
    # ii144b: every barcode by match key, so any form of a GTIN (or a GS1 label) finds its product
    from backend.models import ProductBarcode
    from backend.services import scan_codes
    by_id = {p.id: p for p in parts}
    by_key = {k: by_id[pid] for k, pid in (await db.execute(select(ProductBarcode.match_key, ProductBarcode.part_id)
              .where(ProductBarcode.org_id == current.org_id, ProductBarcode.active == True))).all()  # noqa: E712
              if pid in by_id}

    out = []
    for i, row in enumerate(data.rows):
        scan = scan_codes.parse(row.code) if row.code else None
        code = (scan.text if scan else "").strip()
        mpn = (row.mpn or "").strip()
        nm = (row.name or "").strip()
        status, part, cands = "new", None, []
        hit = by_mpn.get(mpn.lower()) if mpn else None
        if hit is None and scan:
            hit = next((by_key[k] for k in scan.keys if k in by_key), None)
        if hit is None and code:     # a supplier sheet's "code" is often the MPN too
            hit = by_code.get(code.lower()) or by_mpn.get(code.lower())
        if hit is None and nm:
            hit = names.get(nm.lower())
        if hit is not None:
            status, part = "matched", hit
        elif nm or code:
            # fuzzy by name → candidates for the user to pick
            q = (nm or code).lower()
            close = difflib.get_close_matches(q, name_list, n=4, cutoff=0.5)
            # also substring contains
            for n in name_list:
                if q and q in n and n not in close:
                    close.append(n)
            cands = [{"id": names[n].id, "name": names[n].name, "sku": names[n].sku,
                      "serialized": bool(names[n].serialized),
                      "track_inventory": stock_rows.is_tracked(names[n]),
                      "expiry_tracking": bool(names[n].expiry_tracking),
                      # B-01 follow-up: each candidate's own last cost, so a blank row shows the cost of
                      # the product actually chosen. has_last_cost is a yes/no (not an amount), so it
                      # survives cost redaction for a role that can't see prices; last_cost is redacted.
                      "last_cost": (float(names[n].avg_cost or names[n].cost_price) or None),
                      "has_last_cost": bool(names[n].avg_cost or names[n].cost_price)}
                     for n in close[:5]]
            status = "unsure" if cands else "new"
        # 16a: an existing product keeps its own type; the sheet's type only shapes new products.
        ptype = serial_intake.parse_product_type(row.product_type)
        serialized = bool(part.serialized) if part else ptype == "serialized"
        expiry = bool(part.expiry_tracking) if part else ptype == "expiry"
        row_serials = [x for x in (row.serials or []) if x and x.strip()]
        if serialized and scan and scan.serial and scan.serial not in row_serials:
            row_serials.append(scan.serial)      # a GS1 label carries the unit's serial (21)
        have = len(row_serials)
        need = max(0, int(_math.ceil(row.qty or 0)) - have) if serialized else 0
        whole = not serialized or abs((row.qty or 0) - round(row.qty or 0)) < 1e-9
        out.append({
            "index": i, "match_status": status,
            "product_type": "serialized" if serialized else "expiry" if expiry else "standard",
            "serialized": serialized, "expiry_tracking": expiry,
            "track_inventory": stock_rows.is_tracked(part),
            "serials": row_serials,
            "needs_serials": need,
            # ii144b: what a GS1 label says about this delivery (batch, expiry)
            "lot": scan.lot if scan else None,
            "expiry_date": scan.expiry.isoformat() if scan and scan.expiry else None,
            "qty_not_whole": not whole,          # a serial-tracked row needs a whole quantity
            "part_id": part.id if part else None,
            "part_name": part.name if part else None,
            "sku": (part.sku if part else None) or code or None,
            "candidates": cands,
            "code": code or None, "mpn": mpn or None, "name": nm or None,
            "qty": row.qty, "purchase_price": row.purchase_price, "markup_pct": row.markup_pct,
            # B-01 follow-up: the cost a blank line would fall back to (the matched product's last
            # known cost), so the review can show what will really be booked and warn, never a
            # silent 0. has_last_cost is a yes/no (not an amount), so the review can tell a role that
            # can't see prices that the last cost will be used, without the number; last_cost itself
            # is redacted for that role. Both are None/False when there's nothing to fall back on.
            "last_cost": (float(part.avg_cost or part.cost_price) or None) if part else None,
            "has_last_cost": bool(part.avg_cost or part.cost_price) if part else False,
        })
    return {"rows": out}


class CommitRow(BaseModel):
    part_id: Optional[str] = None        # existing part chosen/confirmed
    new_name: Optional[str] = Field(None, max_length=300)   # create a new part with this name
    new_sku: Optional[str] = Field(None, max_length=100)
    new_mpn: Optional[str] = Field(None, max_length=64)
    new_type: Optional[str] = None       # 16a: standard | serialized | expiry (new products only)
    qty: Qty = 1
    purchase_price: Optional[float] = Field(None, ge=0)   # B-01: a cost is never negative (blank → last cost)
    markup_pct: Optional[Pct] = None
    serials: Optional[list[SerialStr]] = Field(None, max_length=1000)  # one per unit for serial-tracked products
    expiry_date: Optional[date] = None   # dates this delivery's batch (expiry-tracked products)
    lot: Optional[str] = Field(None, max_length=40)   # ii144b: batch / lot, e.g. GS1 (10) from the label
    bin_id: Optional[str] = None         # ii144c: put this row away into a bin
    @field_validator("qty")
    @classmethod
    def _qty_cap(cls, v):
        if v > 100_000:
            raise ValueError("Quantity looks like a barcode or serial, not a count")
        return v


class PostingCommitIn(BaseModel):
    location_id: str
    supplier_id: Optional[str] = None
    note: Optional[str] = None
    bin_id: Optional[str] = None         # ii144c: the bin every row without its own goes into (a scanned bin)
    rows: list[CommitRow] = Field(max_length=500)
    generate_serials: bool = False       # fill missing serials from the shop's serial template


async def _check_posting_serials(db, current, rows: list, parts: dict, generate: bool) -> None:
    """Missing serials on a posting generated on request (the import centre's "generate serials").
    Fills each row's `serials` in place. The rules themselves (one per unit, none already in stock,
    none twice, whole units) are serial_intake.validate_intake's, applied to every line by
    _do_posting — so without `generate` there is nothing to do here, and the messages are the same
    ones the scan box and PO receiving give."""
    if not generate:
        return
    from backend.models import Organisation
    from backend.services import importer, serial_intake
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    ctx = importer.Ctx(db=db, current=current, org=org, options={}, perms={})
    ctx.data["serials_in_stock"] = set((await db.execute(select(SerializedItem.serial_number).where(
        SerializedItem.org_id == current.org_id,
        SerializedItem.status.in_(serial_intake.IN_STOCK)))).scalars())
    ctx.data["serial_n"] = (await db.execute(select(func.count()).select_from(SerializedItem).where(
        SerializedItem.org_id == current.org_id))).scalar() or 0
    seen: set = set()
    todo = []            # (line no, row, typed serials, how many to generate)
    for i, ln in enumerate(rows, start=1):
        sns = [s.strip() for s in (ln.get("serials") or []) if s and s.strip()]
        part = parts[ln["part_id"]]
        if not part.serialized:
            if sns:
                raise HTTPException(422, f"Line {i}: {part.name} isn't serialized. Remove the serial numbers")
            continue
        qty = float(ln["qty"] or 0)
        if not qty.is_integer():
            raise HTTPException(422, f"Line {i}: serialized stock must be a whole number of units")
        for sn in sns:
            if sn in seen:
                raise HTTPException(409, f"{sn} is entered twice. Each unit needs its own serial.")
            if sn in ctx.data["serials_in_stock"]:
                raise HTTPException(409, f"Serial {sn} is already in stock")
            seen.add(sn)
            ctx.seen[("serial", sn)] = i
        if len(sns) > qty:
            raise HTTPException(422, f"Line {i}: more serial numbers ({len(sns)}) than units ({int(qty)})")
        todo.append((i, ln, sns, int(qty) - len(sns)))
    # every typed serial is claimed first, so a generated one can never repeat a later line's
    for i, ln, sns, missing in todo:
        if missing > 0:
            sns = sns + importer.generate_serials(ctx, missing, importer.Row(row=i, rec={}))
        ln["serials"] = sns


@router.post("/postings/commit", status_code=201)
async def commit_posting(
    data: PostingCommitIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of moving the
    stock again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "inventory.posting_commit", data,
                          lambda: _commit_posting(data, db, current))


async def _commit_posting(data: PostingCommitIn, db: AsyncSession, current: Employee):
    """Commit a reviewed bulk posting: create any `new_name` rows as products, then post
    every row through the same WAC engine as a normal posting — one transaction."""
    if not data.location_id:
        raise HTTPException(422, "Warehouse is required")
    if not data.rows:
        raise HTTPException(422, "Add at least one row")
    await require_location(db, current.org_id, data.location_id)
    await _guard_posting(db, current, data.location_id, [r.bin_id or data.bin_id for r in data.rows])
    if any(not r.part_id for r in data.rows):
        # new products land in the catalog, so this needs the same right as creating one
        from backend.services.auth import assert_perm
        await assert_perm(db, current, "can_create_products")
    await _check_markup(db, current, [r for r in data.rows if r.part_id])
    created = 0
    lines = []
    for r in data.rows:
        pid = r.part_id
        if not pid:
            if not (r.new_name and r.new_name.strip()):
                raise HTTPException(422, "Each row needs an existing part or a new product name")
            cost = float(r.purchase_price or 0)
            sell = q2(cost * (1 + float(r.markup_pct) / 100.0)) if (r.markup_pct and cost) else 0.0
            from backend.routers.catalog_products import _checked_mpn
            from backend.services.serial_intake import parse_product_type
            ptype = parse_product_type(r.new_type)
            part = Part(org_id=current.org_id, name=r.new_name.strip(),
                        sku=(r.new_sku or "").strip() or None,
                        mpn=await _checked_mpn(db, current.org_id, r.new_mpn),   # one active product per MPN
                        cost_price=cost, sell_price=sell,
                        serialized=ptype == "serialized" or bool(r.serials), expiry_tracking=ptype == "expiry")
            db.add(part)
            await db.flush()
            pid = part.id
            created += 1
        lines.append({"part_id": pid, "qty": r.qty, "serials": r.serials, "expiry_date": r.expiry_date,
                      "lot": r.lot, "bin_id": r.bin_id or data.bin_id,
                      "purchase_price": r.purchase_price, "markup_pct": r.markup_pct})
    ids = {ln["part_id"] for ln in lines}
    parts = {p.id: p for p in (await db.execute(select(Part).where(
        Part.id.in_(ids), Part.org_id == current.org_id))).scalars()}
    if len(parts) != len(ids):
        raise HTTPException(404, "Product not found")
    if data.generate_serials:
        # fill the missing serials; serial_intake.validate_intake (in _do_posting) still checks every one
        await _check_posting_serials(db, current, lines, parts, True)
    posted, total_cost = await _do_posting(
        db, current.org_id, current.id, data.location_id, data.supplier_id, lines, data.note)
    from backend.routers.catalog_products import commit_mpn_safe
    await commit_mpn_safe(db)
    from backend.services import serial_intake
    return {"ok": True, "lines_posted": posted, "created_parts": created, "total_cost": total_cost,
            "warnings": serial_intake.take_warnings(db)}


class SerialCheckIn(BaseModel):
    serials: list[SerialStr] = Field(max_length=500)
    part_id: Optional[str] = None        # the product being received (scopes the check to this shop's part)


@router.post("/serials/check")
async def check_serials(
    data: SerialCheckIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """16b — live check behind the serial / IMEI scan box: duplicates in this delivery and
    units already in stock are blocked; a wrong IMEI check digit or a unit this shop sold
    before is a warning. Same rules the posting and PO receive enforce. Never writes."""
    from backend.services import serial_intake
    if data.part_id:
        owned = (await db.execute(select(Part.id).where(
            Part.id == data.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not owned:
            raise HTTPException(404, "Product not found")
    rows = await serial_intake.check(db, current.org_id, data.serials)
    return {"rows": rows, "summary": serial_intake.summary(rows)}


class ResolveRow(BaseModel):
    part_id: Optional[str] = None
    new_name: Optional[str] = Field(None, max_length=300)
    new_sku: Optional[str] = Field(None, max_length=100)
    new_mpn: Optional[str] = Field(None, max_length=64)
    new_barcode: Optional[str] = Field(None, max_length=100)
    product_type: Optional[str] = Field(None, max_length=60)
    cost: Optional[float] = Field(None, ge=0)


class ResolveIn(BaseModel):
    rows: list[ResolveRow] = Field(max_length=2000)


@router.post("/import/resolve-products")
async def resolve_import_products(
    data: ResolveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """13b — turn reviewed import rows (from `/postings/preview`) into product ids for a
    purchase order: confirmed matches are checked to be this shop's, and missing products are
    created (needs "Create new products"). The PO itself is then saved through the usual calls."""
    from backend.routers.catalog_products import _checked_mpn, commit_mpn_safe
    from backend.services.serial_intake import parse_product_type
    if not data.rows:
        raise HTTPException(422, "Nothing to import")
    ids = {r.part_id for r in data.rows if r.part_id}
    names = dict((await db.execute(select(Part.id, Part.name).where(
        Part.org_id == current.org_id, Part.id.in_(ids)))).all()) if ids else {}
    if ids - set(names):
        raise HTTPException(422, "One or more products don't belong to your company")
    if any(not r.part_id for r in data.rows):
        from backend.services.auth import assert_perm
        await assert_perm(db, current, "can_create_products")
    out, created = [], 0
    for r in data.rows:
        if r.part_id:
            out.append({"part_id": r.part_id, "created": False, "name": names[r.part_id]})
            continue
        name = (r.new_name or "").strip() or (r.new_sku or "").strip() or (r.new_mpn or "").strip()
        if not name:
            raise HTTPException(422, "Each row needs an existing product or a name for the new one")
        ptype = parse_product_type(r.product_type)
        sku = (r.new_sku or "").strip() or None
        if sku:
            # the same SKU twice (a retried import, or two rows) would make two products for one item
            dup = (await db.execute(select(Part.id, Part.name).where(
                Part.org_id == current.org_id, Part.active == True,  # noqa: E712
                func.lower(Part.sku) == sku.lower()).limit(1))).first()
            if dup:
                out.append({"part_id": dup[0], "created": False, "name": dup[1]})
                continue
        bc = (r.new_barcode or "").strip() or None
        if bc:      # ii144b: the same product number in any barcode form is the same product
            owner = await product_codes.barcode_owner(db, current.org_id, bc)
            if owner:
                out.append({"part_id": owner.id, "created": False, "name": owner.name})
                continue
        part = Part(org_id=current.org_id, name=name, sku=sku,
                    barcode=bc,
                    mpn=await _checked_mpn(db, current.org_id, r.new_mpn),
                    cost_price=float(r.cost or 0),
                    serialized=ptype == "serialized", expiry_tracking=ptype == "expiry")
        db.add(part)
        await db.flush()
        created += 1
        out.append({"part_id": part.id, "created": True, "name": part.name})
    await commit_mpn_safe(db)
    return {"rows": out, "created": created}


@router.post("/postings/extract")
async def extract_posting(
    file: Optional[UploadFile] = File(None),
    text: Optional[str] = Form(None),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """AI front door: turn an uploaded supplier invoice / packing-slip photo (or pasted text)
    into draft posting rows. The rows are returned only — the caller runs them through
    /postings/preview + /postings/commit, so nothing is written without human confirmation.
    Degrades to deterministic text parsing when no AI provider is configured."""
    from backend.services import ai as ai_service
    image_b64 = media = None
    if file is not None:
        raw = await file.read()
        if len(raw) > ai_service.MAX_IMAGE_BYTES:
            raise HTTPException(413, "That file is too big (max about 3.5 MB). Try a smaller photo or PDF.")
        media = file.content_type or "image/jpeg"
        if not (media.startswith("image/") or media == "application/pdf"):
            raise HTTPException(422, "Upload an image or PDF of the invoice / packing slip")
        image_b64 = _base64.b64encode(raw).decode()
    if image_b64 is None and not (text and text.strip()):
        raise HTTPException(422, "Provide a file or some pasted text")
    if text and len(text) > ai_service.MAX_TEXT_CHARS:
        raise HTTPException(413, "That's too much text at once. Paste a shorter part, or split it in two.")
    await ai_service.enforce_quota(current)
    return await ai_service.extract_posting_rows(text=text, image_b64=image_b64, media_type=media)


class BulkAdjustRow(BaseModel):
    part_id: str
    set_qty: Optional[Qty] = None      # set absolute on-hand at the location
    delta: Optional[Qty] = None        # or add/subtract this much (bounded like set_qty: a barcode
                                       # typed as an amount is refused with a hint, not a 500)
    note: Optional[str] = None


class BulkAdjustIn(BaseModel):
    location_id: str
    rows: list[BulkAdjustRow]


@router.post("/parts/bulk-adjust")
async def bulk_adjust(
    data: BulkAdjustIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """ShopMonkey-style bulk quantity adjustment across selected parts. Each row either
    sets an absolute on-hand (`set_qty`) or applies a `delta`; one `adjust` movement per product."""
    if not data.location_id:
        raise HTTPException(422, "Warehouse is required")
    if not data.rows:
        raise HTTPException(422, "No rows to adjust")
    from backend.services import warehouses as _wh
    from backend.services.idempotency import run_once
    await stock_places.require(db, current, data.location_id)

    async def _apply():
        # Lock the products, then their stock rows, in the one order (`stock_locks`), BEFORE reading any
        # quantity. Two bulk adjusts (or a bulk adjust beside a till sale, write-off, return or transfer)
        # that touch the same products in a different row order would otherwise take the row locks in
        # opposite orders and deadlock (Postgres aborts one with a 500); and two people setting the same
        # products to an absolute on-hand would each read the old count and overwrite instead of
        # serialising. Locking up front in a fixed order removes both. Only the rows this person can
        # reach are read and set, so the count shown and the count saved agree.
        part_ids = sorted({r.part_id for r in data.rows if r.part_id})
        await stock_locks.hold(db, [(p, data.location_id) for p in part_ids])
        reach = await _wh.reach_to_move(db)
        rc = _wh.reach_clause(reach)

        # Read the on-hand at this location AFTER locking, and keep a running count per product so a
        # "Set to" resolves against what it will actually be, not a stale read: the same product listed
        # twice (set 9, then set 9) ends at 9, not 13, and a set-then-delta on one product composes.
        parts: dict[str, Part] = {}
        skipped: list[str] = []
        running: dict[str, float] = {}
        start: dict[str, float] = {}
        for pid in part_ids:
            part = (await db.execute(select(Part).where(
                Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
            if not part:
                raise HTTPException(404, f"Part {pid} not found")
            if not stock_rows.is_tracked(part):      # no quantity to set: left out, and counted in the answer
                skipped.append(part.name)
                continue
            parts[pid] = part
            sum_q = select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
                StockLevel.part_id == pid, StockLevel.location_id == data.location_id)
            if rc is not None:
                sum_q = sum_q.where(rc)
            cur = float((await db.execute(sum_q)).scalar() or 0)
            running[pid] = start[pid] = cur

        # Resolve every row against the running count, in the order sent, collecting a per-product note.
        notes: dict[str, Optional[str]] = {}
        for r in data.rows:
            if r.set_qty is None and r.delta is None:
                raise HTTPException(422, "Each row needs set_qty or delta")
            if r.part_id not in parts:
                continue
            if r.delta is not None:
                running[r.part_id] = running[r.part_id] + float(r.delta)
            else:
                running[r.part_id] = float(r.set_qty)
            if r.note:
                notes[r.part_id] = r.note

        # All or nothing. Net each product to one change, collect anything that can't be saved, and
        # refuse the whole batch before a single write — so a refused row never leaves earlier rows
        # saved, and a re-press can't double-count (that path is also guarded by the Idempotency-Key).
        plan: list[tuple] = []           # (part, net_delta, note) per changed product
        need_cost: list[str] = []        # products counted up with no cost to fall back on
        for pid in parts:                # id order = lock order, so the writes keep it too
            # Round the net to 4 places so tiny float residue (0.1 + 0.2 − 0.3) nets to exactly nothing
            # instead of a 1e-17 "change" that the scale step then rejects with a 500.
            delta = round(running[pid] - start[pid], 4)
            if delta == 0:
                continue
            part = parts[pid]
            # A net past the single-movement limit (several huge rows summed, or a barcode typed as a
            # quantity) is refused clearly here, before it reaches the quantity field and 500s.
            if abs(delta) > MAX_STOCK_QTY:
                raise HTTPException(422, f"“{part.name}”: a change of {delta:,g} is out of range "
                                         f"(max {MAX_STOCK_QTY:,}). Check the amounts: a barcode or "
                                         "serial number typed as a quantity does this.")
            # A count up books stock in and must have a cost; a never-priced product can't be priced
            # here (no cost box), so refuse the batch and name it rather than booking it in at 0 (B6).
            if delta > 0 and not (part.avg_cost or part.cost_price):
                need_cost.append(part.name)
            plan.append((part, delta, notes.get(pid)))
        if need_cost:
            names = ", ".join(f"“{n}”" for n in need_cost)
            raise HTTPException(422, "These products have no cost yet, so a bulk count-up can't price them: "
                                     f"{names}. Receive or adjust each one on its own, where you can enter a "
                                     "unit cost, then run the bulk adjust again.")
        # Apply in ONE transaction (commit=False per product, one commit at the end). Any failure here
        # raises and the session rolls back, so nothing is saved — never a partial batch.
        for part, delta, note in plan:
            # A count down is a write-off of the difference (never below zero, logged negative); a
            # count up is an adjustment in. The single adjust path only takes positive quantities.
            await _do_adjust(part.id, StockAdjust(
                location_id=data.location_id, qty=abs(delta),
                movement_type="adjust" if delta > 0 else "writeoff",
                note=note or "Bulk adjust"), db, current, commit=False)
        await db.commit()
        return {"ok": True, "adjusted": len(plan), **({"skipped": len(skipped), "skipped_names": skipped[:20]}
                                                      if skipped else {})}

    # Idempotency-Key (when the client sends one): a lost reply that the person retries replays the
    # first answer instead of applying the batch twice. Without the header this just runs _apply once.
    return await run_once(db, current.org_id, request, "inventory.bulk_adjust", data.model_dump(), _apply)


@router.get("/stock-at")
async def stock_at_location(
    location_id: str,
    part_ids: str = Query(""),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """On-hand AT one location for the given products (comma-separated ids). The bulk-adjust screen
    reads this so it shows and sets the quantity at the chosen location — not the all-locations total,
    which made "Set to" send an unchanged product's grand total to one location and invent stock."""
    ids = [p for p in (part_ids or "").split(",") if p]
    if not location_id or not ids:
        return {"levels": {}}
    from backend.services import warehouses as _wh
    r = await _wh.reach(db, current)
    # A location this person can't use at all is a 403, not a silent empty list — the drawer leaves
    # such locations out, so a direct ask for one is a mistake it should hear about.
    await stock_places.require(db, current, location_id)
    rc = _wh.reach_clause(r)                                # only the rows this person can reach, so
    q = (select(StockLevel.part_id, func.coalesce(func.sum(StockLevel.qty_available), 0))   # the count
         .where(StockLevel.org_id == current.org_id,        # shown here matches the product stock view
                StockLevel.part_id.in_(ids),                # and what a "Set to" will actually change.
                StockLevel.location_id == location_id))
    if rc is not None:
        q = q.where(rc)
    rows = (await db.execute(q.group_by(StockLevel.part_id))).all()
    return {"levels": {pid: float(q) for pid, q in rows}}


@router.get("/to-order")
async def parts_to_order(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """144bm — job-driven procurement: what open jobs still wait for, less what is on the shelf and
    already on its way, by supplier. Only the units a job is short of count (a part already taken from
    stock for a job isn't needed twice), only open purchase orders, and only this person's places.
    Read-only: the screen turns a supplier's group into a PO via /inventory/po."""
    places = await stock_places.places_for(db, current)
    waiting, coming, drafts = await _reorder_context(db, current.org_id, places.sees)
    pids = list(waiting)
    parts = {p.id: p for p in (await db.execute(select(Part).where(
        Part.id.in_(pids), Part.org_id == current.org_id))).scalars().all()} if pids else {}
    on_hand = dict((await db.execute(
        select(StockLevel.part_id, func.coalesce(func.sum(StockLevel.qty_available), 0))
        .where(StockLevel.part_id.in_(pids), *places.conds(StockLevel.location_id, StockLevel.warehouse_id))
        .group_by(StockLevel.part_id))).all()) if pids else {}
    from backend.models import Order
    job_ids = {oid for w in waiting.values() for oid in w["jobs"]}
    since = {oid: entered or made for oid, entered, made in (await db.execute(select(
        Order.id, Order.status_entered_at, Order.created_at).where(Order.id.in_(job_ids)))).all()} if job_ids else {}
    sups = await names_by_id(db, Supplier.id, Supplier.name, [p.default_supplier_id for p in parts.values()],
                             org_col=Supplier.org_id, org_id=current.org_id)
    now = now_utc()
    items, short_jobs = [], set()
    for pid, w in waiting.items():
        p = parts.get(pid)
        if p is None or not stock_rows.is_tracked(p):
            continue
        have, due = float(on_hand.get(pid) or 0), float(coming.get(pid) or 0)
        short = round(w["qty"] - have - due, 3)
        if short <= 0:
            continue
        short_jobs |= set(w["jobs"])
        items.append({
            "part_id": pid, "name": p.name, "sku": p.sku,
            "needed": round(w["qty"], 3), "on_hand": have, "on_order": due,
            "shortfall": short, "unit_cost": float(p.avg_cost or p.cost_price or 0),
            "supplier_id": p.default_supplier_id, "supplier_name": sups.get(p.default_supplier_id) or "Unassigned",
            "jobs": sorted(str(j["order_number"]) for j in w["jobs"].values()),
            "open_drafts": drafts.get(pid, []),
            "stalled_days": max([(now - since[o]).days for o in w["jobs"] if since.get(o)] or [0]),
        })
    items.sort(key=lambda x: (-x["shortfall"], x["name"]))
    return {"items": items, "summary": {
        "parts": len(items), "jobs_waiting": len(short_jobs),
        "shortfall_units": round(sum(i["shortfall"] for i in items), 3)}}


async def _movement_documents(db, org_id: str, movements) -> dict:
    """{ref_id: number}: the job, sale or stock document behind each movement, as people know it."""
    from backend.models import Order, Posting, PurchaseReturn, Sale, StockTransfer, WriteOff
    kinds = {"order": (Order, Order.order_number), "sale": (Sale, Sale.sale_number),
             "po": (PurchaseOrder, PurchaseOrder.po_number), "posting": (Posting, Posting.number),
             "transfer": (StockTransfer, StockTransfer.transfer_number), "write_off": (WriteOff, WriteOff.number),
             "purchase_return": (PurchaseReturn, PurchaseReturn.number)}
    out: dict = {}
    for kind, (model, number) in kinds.items():
        ids = [m.ref_id for m in movements if m.ref_type == kind and m.ref_id]
        if ids:
            out.update(await names_by_id(db, model.id, number, ids, org_col=model.org_id, org_id=org_id))
    return out


@router.get("/parts/{part_id}/movements")
async def part_movements(
    part_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Full stock-movement history for the product's History tab — every posting, sale,
    transfer, write-off and adjustment with quantity, location and reference."""
    # stock_movements carries no org_id: prove the part is this org's before reading its history
    if not (await db.execute(select(Part.id).where(Part.id == part_id, Part.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(404, "Part not found")
    places = await stock_places.places_for(db, current)
    movements = (await db.execute(
        select(StockMovement)
        .where(StockMovement.part_id == part_id, *places.stock(StockMovement.location_id, StockMovement.warehouse_id))
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        .limit(200)
    )).scalars().all()
    # resolve location, bin and people names in one pass each
    from backend.models import Employee as _Emp
    from backend.models import Location, StorageBin
    loc_ids = {m.location_id for m in movements if getattr(m, "location_id", None)}
    bin_ids = {m.bin_id for m in movements if m.bin_id}
    emp_ids = {m.created_by_id for m in movements if m.created_by_id}
    locs = dict((await db.execute(select(Location.id, Location.name).where(
        Location.id.in_(loc_ids), Location.org_id == current.org_id))).all()) if loc_ids else {}
    bins = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(bin_ids), StorageBin.org_id == current.org_id))).all()) if bin_ids else {}
    emps = dict((await db.execute(select(_Emp.id, _Emp.name).where(
        _Emp.id.in_(emp_ids), _Emp.org_id == current.org_id))).all()) if emp_ids else {}
    from backend.models import AuditLog
    refs = {m.ref_id for m in movements if m.ref_id and m.ref_type in _ADJUST_TYPES}
    notes = dict((await db.execute(select(AuditLog.entity_id, AuditLog.reason).where(
        AuditLog.org_id == current.org_id, AuditLog.entity_type == "stock_movement",
        AuditLog.entity_id.in_(refs)))).all()) if refs else {}
    docs = await _movement_documents(db, current.org_id, movements)
    show_cost = await can_see_costs(db, current)
    return [{"note": notes.get(m.ref_id), "document": docs.get(m.ref_id), "type": m.movement_type, "qty": m.qty,
             "at": m.created_at.isoformat(), "ref_type": m.ref_type,
             "ref_id": getattr(m, "ref_id", None),
             "location": locs.get(getattr(m, "location_id", None)),
             "bin_id": m.bin_id, "bin": bins.get(m.bin_id),           # ii144c
             "created_by": emps.get(m.created_by_id),
             "unit_cost": float(m.unit_cost) if show_cost and m.unit_cost is not None else None} for m in movements]


@router.get("/parts/{part_id}/batches")
async def part_batches(
    part_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 130 — the product's Batches tab (Orderry-style): each cost/stock layer with
    the document + supplier it came from, price, received/remaining qty, amount and
    expiry. `in_stock` = qty still remaining; used by the All / In stock / Out of stock
    filter on the client."""
    from backend.models import Location, PurchaseOrder, StockItemBatch, Supplier, Warehouse
    await get_owned_or_404(db, Part, part_id, current.org_id, "product")   # W3-D: not an empty 200
    places = await stock_places.places_for(db, current)
    rows = (await db.execute(
        select(StockItemBatch).where(
            StockItemBatch.org_id == current.org_id, StockItemBatch.part_id == part_id,
            *places.stock(StockItemBatch.location_id, StockItemBatch.warehouse_id))
        .order_by(StockItemBatch.received_at.desc()).limit(300))).scalars().all()
    po_ids = {r.po_id for r in rows if r.po_id}
    loc_ids = {r.location_id for r in rows if r.location_id}
    wh_ids = {r.warehouse_id for r in rows if r.warehouse_id}
    pos, sup_names, locs, whs = {}, {}, {}, {}
    if po_ids:
        for p in (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)))).scalars().all():
            pos[p.id] = p
        sup_ids = {p.supplier_id for p in pos.values() if p.supplier_id}
        if sup_ids:
            for s in (await db.execute(select(Supplier).where(Supplier.id.in_(sup_ids)))).scalars().all():
                sup_names[s.id] = s.name
    if loc_ids:
        for loc in (await db.execute(select(Location).where(Location.id.in_(loc_ids)))).scalars().all():
            locs[loc.id] = loc.name
    if wh_ids:
        for w in (await db.execute(select(Warehouse).where(Warehouse.id.in_(wh_ids)))).scalars().all():
            whs[w.id] = w.name
    out = []
    for r in rows:
        po = pos.get(r.po_id)
        cost = float(r.unit_cost or 0)
        remaining = float(r.qty_remaining or 0)
        received = float(r.qty_received or 0)
        out.append({
            "id": r.id,
            "document": (po.po_number if po else None),
            "supplier": (sup_names.get(po.supplier_id) if po else None),
            "location": locs.get(r.location_id),
            "warehouse": whs.get(r.warehouse_id),
            "unit_cost": cost,
            "qty_received": received,
            "qty_remaining": remaining,
            "amount": q2(cost * remaining),
            "expiry_date": r.expiry_date.isoformat() if r.expiry_date else None,
            "lot": r.lot_number,
            "received_at": r.received_at.isoformat() if r.received_at else None,
            "in_stock": remaining > 0,
        })
    return {"items": out}


@router.get("/parts/{part_id}/stock")
async def part_stock(
    part_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Per-warehouse stock levels for the product's Stock tab. ii144c: one row per bin (and the
    location's unbinned stock), so the card shows what each bin holds."""
    part = (await db.execute(select(Part).where(
        Part.id == part_id, Part.org_id == current.org_id)
        .options(selectinload(Part.stock_levels)))).scalar_one_or_none()
    if not part:
        raise HTTPException(404, "Product not found")
    from backend.models import Location, StorageBin
    from backend.services.valuation import unit_cost as _valuation_cost
    unit_cost = _valuation_cost(part)   # the one valuation basis (services/valuation)
    levels = await _reachable_rows(db, current, part.stock_levels)   # SEC-04: only reachable warehouses
    loc_ids = {sl.location_id for sl in levels}
    bin_ids = {sl.bin_id for sl in levels if sl.bin_id}
    locs = dict((await db.execute(select(Location.id, Location.name).where(
        Location.id.in_(loc_ids), Location.org_id == current.org_id))).all()) if loc_ids else {}
    found = (await db.execute(select(StorageBin.id, StorageBin.name, StorageBin.warehouse_id).where(
        StorageBin.id.in_(bin_ids), StorageBin.org_id == current.org_id))).all() if bin_ids else []
    bins, bin_wh = {b.id: b.name for b in found}, {b.id: b.warehouse_id for b in found}
    rows = []
    turn = {sl.id: i for i, sl in enumerate(stock_rows.in_order(levels))}     # the order stock is taken in
    for sl in sorted(levels, key=lambda r: (locs.get(r.location_id) or "", r.bin_id is None,
                                                       bins.get(r.bin_id) or "")):
        avail = sl.qty_available or 0
        rows.append({"location": locs.get(sl.location_id) or "—", "location_id": sl.location_id,
                     "warehouse_id": sl.warehouse_id, "bin_id": sl.bin_id, "bin": bins.get(sl.bin_id),
                     "bin_warehouse_id": bin_wh.get(sl.bin_id), "whole": stock_rows.is_counted(part.uom),
                     "take_order": turn[sl.id], "available": avail, "reserved": sl.qty_reserved or 0,
                     "value": q2(avail * unit_cost)})   # 144jv: Amount column (Orderry parity)
    total = sum(r["available"] for r in rows)
    out = {"total_available": total, "serialized": bool(part.serialized),
           "track_inventory": stock_rows.is_tracked(part),
           "total_reserved": sum(r["reserved"] for r in rows),
           "total_value": q2(sum(r["value"] for r in rows)),
           "unit_cost": q2(unit_cost), "items": rows}
    if not await can_see_costs(db, current):
        out["total_value"] = out["unit_cost"] = None
        for r in rows:
            r["value"] = None
    return out


# ════════ Phase B.6 — Reservations & Purchase Orders ════════
from datetime import datetime, timedelta

from backend.models import (
    ApprovalRequest,
    Location,
    Organisation,
    POLine,
    PurchaseOrder,
    StockReservation,
    Supplier,
)
from backend.services.money import q2, q4  # noqa: E402  (mid-file import block, Phase-B section)

# Build 144al — default charge types a shop can add to a PO (customizable per org).
DEFAULT_PO_CHARGE_TYPES = ["Shipping", "In-transit"]


async def _release_expired(db: AsyncSession, org_id: str):
    """Release reservations whose hold period has elapsed (Orderry auto-release)."""
    now = now_utc()
    q = (select(StockReservation).where(
            StockReservation.org_id == org_id,
            StockReservation.released == False,  # noqa: E712
            StockReservation.expires_at != None,  # noqa: E711
            StockReservation.expires_at < now,
        ).order_by(StockReservation.part_id, StockReservation.location_id))
    rows = (await db.execute(q)).scalars().all()
    if not rows:
        return
    # Lock order: the stock rows (by product, location), then the holds, re-read locked — an
    # archive of the hold's job may have released it meanwhile, and releasing it twice took a
    # unit off another job's hold.
    await stock_locks.hold(db, [(r.part_id, r.location_id) for r in rows])
    # only the holds whose stock rows were just locked: one that expired in between waits for the
    # next sweep rather than being locked out of order
    rows = (await db.execute(q.where(StockReservation.id.in_([r.id for r in rows])).with_for_update()
                             .execution_options(populate_existing=True))).scalars().all()
    for r in rows:
        if r.released:
            continue
        await stock_rows.reserve(db, r.part_id, r.location_id, -r.qty, ref_type="reservation", ref_id=r.id)
        r.released = True
    await db.commit()


class ReserveIn(BaseModel):
    part_id: str
    location_id: str
    qty: float = Field(gt=0, le=MAX_STOCK_QTY)     # a hold is always positive: a negative one released other jobs' stock
    order_id: Optional[str] = None
    hold_days: int = 7


@router.post("/reserve", status_code=201)
async def reserve_stock(
    data: ReserveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reserve_stock")),
):
    """Reserve stock for an order. Reserved qty is excluded from available."""
    from backend.models import Location
    # council M7: holds past their date used to block until someone opened the reservations list
    await _release_expired(db, current.org_id)
    part = (await db.execute(select(Part).where(
        Part.id == data.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
    loc = (await db.execute(select(Location.id).where(
        Location.id == data.location_id, Location.org_id == current.org_id))).scalar_one_or_none()
    if not part or not loc:      # checked first: another shop's stock levels never show
        raise HTTPException(404, "Product not found")
    await stock_places.require(db, current, data.location_id)
    if data.order_id:
        from backend.models import Order
        if not (await db.execute(select(Order.id).where(
                Order.id == data.order_id, Order.org_id == current.org_id))).scalar_one_or_none():
            raise HTTPException(404, "Order not found")
    await stock_rows.require_tracked(db, part, doing="there is nothing to reserve")
    hold_days = max(1, min(int(data.hold_days or 7), 180))       # same clamp as the work-order hold
    # Lock the stock rows before counting (same order as stock_consume.lock_rows): two reserves of
    # the last unit used to both read "1 free" and both get it.
    await stock_rows.rows(db, data.part_id, data.location_id, lock=True)
    avail, held = await stock_rows.totals(db, data.part_id, data.location_id)
    free = avail - held
    if data.qty > free:
        raise HTTPException(409, f"Only {free:g} available to reserve")
    if avail <= 0:
        raise HTTPException(404, "No stock at this location")
    await stock_rows.reserve(db, data.part_id, data.location_id, data.qty,
                             ref_type="order" if data.order_id else None, ref_id=data.order_id)
    r = StockReservation(org_id=current.org_id, part_id=data.part_id, location_id=data.location_id,
                         order_id=data.order_id, qty=data.qty,
                         expires_at=now_utc() + timedelta(days=hold_days))
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return {"ok": True, "reservation_id": r.id, "reserved": data.qty, "expires_at": r.expires_at.isoformat()}


@router.post("/reservations/{res_id}/release")
async def release_reservation(
    res_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reserve_stock")),
):
    r = (await db.execute(select(StockReservation).where(
        StockReservation.id == res_id, StockReservation.org_id == current.org_id))).scalar_one_or_none()
    if not r or r.released:
        raise HTTPException(404, "Reservation not found or already released")
    await stock_places.require(db, current, r.location_id)
    # Lock order: the stock rows, then the hold, re-read locked — an archive of its job or the
    # expiry sweep may have released it meanwhile, and releasing it twice took a unit off
    # another job's hold.
    await stock_rows.rows(db, r.part_id, r.location_id, lock=True)
    r = (await db.execute(select(StockReservation).where(StockReservation.id == res_id)
                          .with_for_update().execution_options(populate_existing=True))).scalar_one()
    if r.released:
        raise HTTPException(404, "Reservation not found or already released")
    await stock_rows.reserve(db, r.part_id, r.location_id, -r.qty, ref_type="reservation", ref_id=r.id)
    r.released = True
    await db.commit()
    return {"ok": True}


@router.get("/reservations")
async def list_reservations(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _release_expired(db, current.org_id)
    rows = (await db.execute(select(StockReservation).where(
        StockReservation.org_id == current.org_id, StockReservation.released == False  # noqa: E712
    ))).scalars().all()
    rows = await _rows_here(db, current, rows)
    parts = await names_by_id(db, Part.id, Part.name, [r.part_id for r in rows],
                              org_col=Part.org_id, org_id=current.org_id)
    from backend.models import Order
    jobs = await names_by_id(db, Order.id, Order.order_number, [r.order_id for r in rows],
                             org_col=Order.org_id, org_id=current.org_id)
    locs = await names_by_id(db, Location.id, Location.name, [r.location_id for r in rows],
                             org_col=Location.org_id, org_id=current.org_id)
    return {"items": [{"id": r.id, "part_id": r.part_id, "part": parts.get(r.part_id), "qty": r.qty,
                       "order_id": r.order_id, "order_number": jobs.get(r.order_id),
                       "location_name": locs.get(r.location_id),
                       "expires_at": r.expires_at.isoformat() if r.expires_at else None}
                      for r in rows]}


# ── Purchase orders ──────────────────────────────────

class POLineIn(BaseModel):
    part_id: str
    qty_ordered: Qty
    # B-01: a blank cost stays blank (None), kept apart from a deliberate 0 (a free line). On receipt
    # a blank line takes the product's last known cost or is refused, never silently booked at 0.
    unit_cost: Optional[float] = Field(None, ge=0)

class POIn(BaseModel):
    supplier_id: str
    location_id: str
    on_credit: bool = False
    expected_at: Optional[str] = None
    draft: bool = False        # start in Draft (editable, not yet placed) vs Ordered
    lines: list[POLineIn] = []


def _po_charges(po: PurchaseOrder) -> list:
    from backend.services.po_charges import charge_rows
    return charge_rows(po.charges)


def _po_charges_total(po: PurchaseOrder) -> float:
    from backend.services.po_charges import charges_total
    return charges_total(po.charges)


def _po_charges_owed(po: PurchaseOrder, lines) -> float:
    """What of the PO's charges is in the supplier balance (bought on credit; the supplier bills
    them): capitalised, the freight already put into received units (it rode in the received
    cost); not capitalised, the whole charges once fully received (receive_po posts them then)."""
    if not po.on_credit:
        return 0.0
    if po.charges_to_cost:
        return q2(po.freight_capitalised or 0)
    fully = bool(lines) and all((pl.qty_received or 0) >= (pl.qty_ordered or 0) for pl in lines)
    return _po_charges_total(po) if fully else 0.0


async def _post_charges_owed(db, current, po: PurchaseOrder, lines, before: float) -> None:
    """A changed freight bill moves what we owe the supplier by the difference (one write-path,
    services/ledger.adjust_supplier_ap, so the contact ledger moves with it)."""
    delta = q2(_po_charges_owed(po, lines) - before)
    if abs(delta) < 0.005:
        return
    sup = (await db.execute(select(Supplier).where(
        Supplier.id == po.supplier_id, Supplier.org_id == current.org_id))).scalar_one_or_none()
    if sup:
        from backend.services.ledger import adjust_supplier_ap
        await adjust_supplier_ap(db, current.org_id, sup, delta, entry_type="posting",
                                 note=f"PO {po.po_number} charges revised", ref_type="po",
                                 ref_id=po.id, created_by_id=current.id)


def _cost_changed(a: Optional[float], b: Optional[float]) -> bool:
    """B6: compare two PO-line costs treating blank (NULL) as its own value — blank vs a set cost is
    a change; blank vs blank, and equal amounts, are not. Keeps a blank apart from 0."""
    if a is None or b is None:
        return (a is None) != (b is None)
    return abs(float(a) - float(b)) > 1e-9


def _po_retotal(po: PurchaseOrder, lines) -> None:
    """A PO's total is its line subtotal plus its charges; every path that changes either calls
    this (the nightly reconcile's ``po`` check re-derives the same sum)."""
    subtotal = sum((l.qty_ordered or 0) * (l.unit_cost or 0) for l in lines)
    po.total = q2(subtotal + _po_charges_total(po))


# ── 144ar — landed-cost allocation basis ────────────────────────────────────
# How a lump of charges (freight/customs) is spread across PO lines when capitalised
# into unit cost. "value" (cost-weighted, the default and what everyone expects for
# customs), "qty" (per unit — right for a flat per-piece handling fee), "weight" (per kg,
# using Part.weight — right for freight, which is priced by weight). None of
# Orderry/Jobber/ShopMonkey let you choose; real ERPs do.
_ALLOC_BASES = ("value", "qty", "weight")


def _line_alloc_base(pl, qty: float, basis: str, weights: dict, costs: Optional[dict] = None) -> float:
    """The weight this line carries when splitting charges, for a given quantity. By value, a line with
    no price counts at the product's known cost (`costs`), the price it is received at."""
    if basis == "qty":
        return qty
    if basis == "weight":
        return qty * float(weights.get(pl.part_id) or 0)
    cost = pl.unit_cost if pl.unit_cost is not None else (costs or {}).get(pl.part_id)
    return qty * float(cost or 0)  # value


def _freight_per_unit(po_lines, charges_total: float, basis: str, weights: dict,
                      qty_of=lambda pl: (pl.qty_ordered or 0), costs: Optional[dict] = None) -> dict:
    """Freight to add per received unit, keyed by po_line id, spread by `basis`.

    Falls back value → qty when the chosen basis yields nothing (e.g. weight basis but no
    product weights recorded), so a mis-set basis never silently drops freight."""
    def _bases(b):
        return {pl.id: _line_alloc_base(pl, qty_of(pl), b, weights, costs) for pl in po_lines}
    bases = _bases(basis)
    total = sum(bases.values())
    if total <= 0 and basis != "value":
        bases = _bases("value"); total = sum(bases.values())
    if total <= 0:
        bases = _bases("qty"); total = sum(bases.values())
    if total <= 0:
        return {pl.id: 0.0 for pl in po_lines}
    return {pl.id: charges_total * (bases[pl.id] / total) / (qty_of(pl) or 1) for pl in po_lines}


async def _po_known_costs(db, po_lines) -> dict:
    """{part_id: last known cost} for the lines with no price of their own."""
    ids = {pl.part_id for pl in po_lines if pl.unit_cost is None}
    if not ids:
        return {}
    return {p.id: cost_or_blank(p) for p in (await db.execute(select(Part).where(Part.id.in_(ids)))).scalars()}


async def _po_part_weights(db, po_lines) -> dict:
    """{part_id: weight_kg} for the parts on these lines (0 when unset)."""
    ids = list({pl.part_id for pl in po_lines})
    if not ids:
        return {}
    rows = (await db.execute(select(Part.id, Part.weight).where(Part.id.in_(ids)))).all()
    return {pid: (w or 0) for pid, w in rows}


async def _resolve_received_workflow(db, org_id: str, key: str = "po_received") -> Optional[str]:
    """The org's purchase-order workflow `key` ('Received' by default), if the pipeline has one —
    used to move the manual stage along with the receipt state (W3-D: ordered / partly received). Returns None (leave unchanged) when the
    org has renamed/removed that stage, so we never invent a key the pipeline doesn't define."""
    from backend.models import OrderStatus
    from backend.routers.statuses import ensure_seeded
    await ensure_seeded(db, org_id)
    return (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == "purchase_order",
        OrderStatus.active == True, OrderStatus.key == key))).scalars().first()  # noqa: E712


def _ser_po(po: PurchaseOrder, lines, part_names, supplier=None) -> dict:
    subtotal = q2(sum((l.qty_ordered or 0) * (l.unit_cost or 0) for l in lines))
    charges_total = _po_charges_total(po)
    d = {
        "id": po.id, "po_number": po.po_number, "status": po.status,
        # 144an — manual, configurable workflow stage (Orderry parity). Separate from the
        # auto receipt state (`status`). FE resolves name/colour from the purchase_order pipeline.
        "workflow_status": po.workflow_status,
        "supplier_id": po.supplier_id, "location_id": po.location_id,
        "on_credit": bool(po.on_credit),
        "supplier_invoice_no": po.supplier_invoice_no,
        "supplier_invoice_date": po.supplier_invoice_date.isoformat() if po.supplier_invoice_date else None,
        "notes": po.notes,
        "charges": _po_charges(po), "charges_to_cost": bool(po.charges_to_cost),
        "alloc_basis": po.alloc_basis or "value",           # 144ar
        "freight_capitalised": q2(po.freight_capitalised or 0),
        "shipment_freight": q2(po.shipment_freight or 0),
        "expected_at": po.expected_at.isoformat() if po.expected_at else None,
        "ordered_at": po.ordered_at.isoformat() if po.ordered_at else None,
        "received_at": po.received_at.isoformat() if po.received_at else None,
        "subtotal": subtotal, "charges_total": charges_total,
        "total": q2(subtotal + charges_total),
        "supplier_invoice_total": po.supplier_invoice_total,
        "supplier_invoice_file": ({"id": po.supplier_invoice_blob_id, "url": f"/api/media/{po.supplier_invoice_blob_id}",
                                   "name": po.supplier_invoice_name} if po.supplier_invoice_blob_id else None),
        "match": _po_match(po, lines),
        # a PO can be edited until it is fully received or cancelled
        "editable": po.status in ("draft", "ordered", "partial"),
        "lines": [{"id": l.id, "part_id": l.part_id, "part": part_names.get(l.part_id),
                   "qty_ordered": l.qty_ordered, "qty_received": l.qty_received,
                   "unit_cost": l.unit_cost} for l in lines],
    }
    if supplier is not None:
        d["supplier"] = {"id": supplier.id, "name": supplier.name,
                         "contact_name": supplier.contact_name, "phone": supplier.phone,
                         "email": supplier.email, "balance": supplier.balance}
    return d


# the people who work with purchase orders: everyone else has no list, no order and no count of them
_PO_READ = ("can_manage_inventory", "can_create_purchase_orders", "can_approve_purchase_orders")


@router.get("/po")
async def list_pos(
    location_id: Optional[str] = None,        # build 141: scope POs to a branch
    show: Optional[Literal["open", "late", "draft"]] = None,     # the strip's views
    search: Optional[str] = Query(None, max_length=200),
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(100),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm_any(*_PO_READ)),
):
    _pq = (select(PurchaseOrder).join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
           .where(Supplier.org_id == current.org_id,
                  *(await stock_places.places_for(db, current)).conds(PurchaseOrder.location_id)))
    if location_id:
        _pq = _pq.where(PurchaseOrder.location_id == location_id)
    from backend.services import inventory_summary
    if show:
        _pq = _pq.where(*await inventory_summary.po_conds(db, current.org_id, show))
    if search and search.strip():
        _pq = _pq.where(*inventory_summary.po_search(search))
    total = (await db.execute(select(func.count()).select_from(_pq.subquery()))).scalar() or 0
    pos = (await db.execute(_pq.order_by(*stock_rows.newest(PurchaseOrder.created_at, PurchaseOrder.po_number), PurchaseOrder.id)
                            .offset(skip).limit(_paging.clamp(limit)))).scalars().all()
    # One query for every page's lines and only the parts they name (was a query per PO plus
    # every part in the shop).
    lines_by_po: dict = {}
    if pos:
        for ln in (await db.execute(select(POLine).where(POLine.po_id.in_([p.id for p in pos])))).scalars().all():
            lines_by_po.setdefault(ln.po_id, []).append(ln)
    part_ids = {ln.part_id for lns in lines_by_po.values() for ln in lns if ln.part_id}
    part_names = {p.id: p.name for p in (await db.execute(select(Part).where(
        Part.org_id == current.org_id, Part.id.in_(part_ids)))).scalars().all()} if part_ids else {}
    from backend.services.dates import shop_today
    today = await shop_today(db, current.org_id)
    places_by_id = await names_by_id(db, Location.id, Location.name, [po.location_id for po in pos],
                                     org_col=Location.org_id, org_id=current.org_id)
    sups = await names_by_id(db, Supplier.id, Supplier.name, [po.supplier_id for po in pos],
                             org_col=Supplier.org_id, org_id=current.org_id)
    return {"items": [{**_ser_po(po, lines_by_po.get(po.id, []), part_names),
                       "supplier_name": sups.get(po.supplier_id), "location_name": places_by_id.get(po.location_id),
                       "late": bool(po.status in ("ordered", "partial") and po.expected_at
                                    and po.expected_at.date() < today)}
                      for po in pos], "total": total}


@router.get("/summary")
async def inventory_summary_strip(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The bar over Inventory: the figures this person has in it (by default running out, on its way,
    stock worth). Amounts only for people who may see what things cost; each figure equals the list it opens."""
    from backend.models import Organisation
    from backend.services.inventory_summary import summary
    may_order = any([await has_perm(db, current, p) for p in _PO_READ])
    holds = (await db.execute(select(Organisation.inv_enable_reservations).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    return await summary(db, current, purchasing=may_order, worth=await can_see_costs(db, current),
                         holds=holds is not False, decides=await has_perm(db, current, "can_manage_settings"))


class StockBarIn(BaseModel):
    staff: dict[stock_bar.Figure, bool]       # only the switches that changed


@router.put("/bar")
async def put_stock_bar(data: StockBarIn, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(require_perm("can_manage_settings"))):
    """The figures the staff don't get in the bar over Stock (whoever may change shop settings keeps them)."""
    from backend.services import audit
    was, off = await stock_bar.set_shop(db, current.org_id, data.staff)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="inventory.bar.update",
                       entity_type="organisation", entity_id=current.org_id, diff={"hidden_figures": [was, off]})
    await db.commit()
    return {"off": off}


@router.post("/po", status_code=201)
async def create_po(
    data: POIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_purchase_orders")),  # H-06: not just "manage inventory"
):
    """A retry with the same Idempotency-Key gets the first order back instead of a second one."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "inventory.po_create", data,
                          lambda: _create_po(data, db, current))


async def _create_po(data: POIn, db: AsyncSession, current: Employee):
    # Build 144aa (QA hardening): only accept line items for this org's own parts,
    # so a crafted request can't attach another tenant's part_id to a PO.
    req_ids = {l.part_id for l in data.lines}
    owned = set((await db.execute(select(Part.id).where(
        Part.id.in_(req_ids), Part.org_id == current.org_id))).scalars().all()) if req_ids else set()
    bad = req_ids - owned
    if bad:
        raise HTTPException(422, "One or more products don't belong to your company")
    sup = (await db.execute(select(Supplier).where(
        Supplier.id == data.supplier_id, Supplier.org_id == current.org_id))).scalar_one_or_none()
    if not sup:
        # A contact ticked "is supplier" has its own supplier record — name it instead of a bare 404.
        mirror = (await db.execute(select(Supplier).where(
            Supplier.org_id == current.org_id, Supplier.client_id == data.supplier_id))).scalars().first()
        if mirror:
            raise problem(404, f"Pick {mirror.name} from the supplier list.",
                          f"supplier_id {data.supplier_id!r} is a contact; its supplier id is {mirror.id!r} "
                          f"(GET /api/suppliers)", supplier_id=mirror.id)
        raise problem(404, "That supplier doesn't exist any more. Pick another.",
                      f"No supplier with id {data.supplier_id!r} (GET /api/suppliers lists them)")
    await require_location(db, current.org_id, data.location_id)
    await stock_places.require(db, current, data.location_id)
    expected_at = _moment(data.expected_at, "expected date")
    total = sum((l.qty_ordered or 0) * (l.unit_cost or 0) for l in data.lines)   # a blank line cost counts as 0 in the order total
    po = PurchaseOrder(supplier_id=data.supplier_id, location_id=data.location_id,
                       org_id=current.org_id, po_number=await next_number(db, current.org_id, "po"),
                       status="draft" if data.draft else "ordered", total=total, on_credit=data.on_credit,
                       # 144an — manual workflow stage starts at Draft or Ordered to mirror the receipt state.
                       workflow_status="po_draft" if data.draft else "po_ordered",
                       expected_at=expected_at,
                       ordered_at=None if data.draft else now_utc())
    db.add(po)
    await db.flush()
    await stock_rows.tracked_ids(db, req_ids, moves=False)
    lines = [POLine(po_id=po.id, part_id=l.part_id, qty_ordered=l.qty_ordered, unit_cost=l.unit_cost) for l in data.lines]
    db.add_all(lines)
    # H-37: ordering straight away places it, so the spend limit applies here too. Over the limit it
    # is kept as a draft and waits for approval, so nothing typed in is lost.
    needs_approval = not data.draft and await _over_my_limit(db, current, po, lines)
    if needs_approval:
        po.status, po.workflow_status, po.ordered_at = "draft", "po_draft", None
        await _ask_approval(db, current, po, lines)
    elif not data.draft:
        await _note_agreed(db, current, po, lines)
    await db.commit()
    await db.refresh(po)
    return {"ok": True, "po_id": po.id, "id": po.id, "po_number": po.po_number, "status": po.status,
            "needs_approval": needs_approval}


def _moment(value: Optional[str], label: str) -> Optional[datetime]:
    """A date sent as text, or a 400 that says which one is wrong (was a 500)."""
    from backend.services.dates import parse_dt
    return parse_dt(value, label).replace(tzinfo=None) if value else None


async def _lock_po(db, po: PurchaseOrder, *, parts: bool = False) -> list:
    """Lock the PO's lines, with `parts` the supplier's balance and the products, and last the PO itself:
    the one order every writer uses (several POs: one after the other, by id). Returns the lines read after the PO's lock, since every
    change to them is made under it: a line added while this waited is there too."""
    lines_of = select(POLine).where(POLine.po_id == po.id).order_by(POLine.id).execution_options(populate_existing=True)
    # letting go of row locks takes a savepoint; SQLite has neither (one writer at a time)
    retry = parts and db.get_bind().dialect.name == "postgresql"
    for _attempt in range(5):
        held = await db.begin_nested() if retry else None
        before = (await db.execute(lines_of.with_for_update())).scalars().all()
        locked = {pl.part_id for pl in before}
        if parts:      # goods or their cost change, and with them what is owed for them
            await stock_locks.hold_balances(db, supplier_id=po.supplier_id if po.on_credit else None)
            await stock_posting.lock_parts(db, sorted(locked))
        await db.refresh(po, with_for_update=True)
        lines = (await db.execute(lines_of)).scalars().all()
        if held is None or {pl.part_id for pl in lines} <= locked:
            if held is not None:
                await held.commit()
            return lines
        await held.rollback()      # a new line names another product: let go and lock them all in order
    raise HTTPException(409, "Someone else is changing this purchase order. Try again in a moment.")


async def _lock_pos(db, pos) -> dict:
    """Several POs at once, by id. {po id: its lines}"""
    return {p.id: await _lock_po(db, p) for p in sorted(pos, key=lambda p: p.id)}


async def _load_po_scoped(db, current, po_id):
    """Fetch a PO that belongs to this org (via its supplier), or None. 403 when it is received at a
    location outside this person's role."""
    po = (await db.execute(select(PurchaseOrder)
          .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
          .where(PurchaseOrder.id == po_id, Supplier.org_id == current.org_id))).scalar_one_or_none()
    if po is not None:
        await stock_places.require(db, current, po.location_id)
    return po


# ── PO state machine (Build 144aac) ──────────────────────────────────────────
# One place that says which status can follow which. "received"/"cancelled"/"grouped"
# are terminal. Receipt drives ordered/draft → partial → received automatically; the
# only manual transitions are send (→ordered) and cancel.
PO_TERMINAL = {"received", "cancelled", "canceled", "grouped"}
PO_TRANSITIONS = {
    "draft": {"ordered", "partial", "received", "cancelled"},
    "ordered": {"partial", "received", "cancelled"},
    "partial": {"received", "cancelled"},
}


def _guard_po_transition(current_status: str, target: str) -> None:
    cur = (current_status or "draft").lower()
    if cur in PO_TERMINAL:
        raise HTTPException(409, f"This purchase order is {cur} and can't change")
    if target != cur and target not in PO_TRANSITIONS.get(cur, set()):
        raise HTTPException(409, f"Can't move a {cur} purchase order to {target}")


def _po_match(po: PurchaseOrder, lines) -> dict:
    """Three-way match: ordered vs received vs supplier-invoiced. `status` is one of
    pending (nothing received), unbilled (received, no invoice total yet), matched, or
    variance (a qty short/over or a price gap beyond tolerance)."""
    ordered_qty = round(sum(l.qty_ordered or 0 for l in lines), 3)
    received_qty = round(sum(l.qty_received or 0 for l in lines), 3)
    expected_cost = q2(po.received_cost or 0)          # landed cost of what arrived
    invoiced = po.supplier_invoice_total
    qty_variance = round(received_qty - ordered_qty, 3)      # <0 short, >0 over
    price_variance = q2((invoiced or 0) - expected_cost) if invoiced is not None else None
    tol = max(1.0, expected_cost * 0.005)                    # ₹1 or 0.5% of expected
    if received_qty <= 0:
        status = "pending"
    elif invoiced is None:
        status = "unbilled"
    elif qty_variance != 0 or (price_variance is not None and abs(price_variance) > tol):
        status = "variance"
    else:
        status = "matched"
    return {"status": status, "ordered_qty": ordered_qty, "received_qty": received_qty,
            "qty_variance": qty_variance, "expected_cost": expected_cost,
            "invoiced_total": invoiced, "price_variance": price_variance}


@router.get("/po/{po_id}")
async def get_po(
    po_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm_any(*_PO_READ)),
):
    """Build 144al — full, editable PO detail: supplier block, our + supplier document
    numbers/dates, line items, and the optional charges breakdown."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    lines = (await db.execute(select(POLine).where(POLine.po_id == po.id))).scalars().all()
    supplier = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
    part_names = await names_by_id(db, Part.id, Part.name, [l.part_id for l in lines],
                                   org_col=Part.org_id, org_id=current.org_id)
    out = _ser_po(po, lines, part_names, supplier=supplier)
    # 16b: receiving asks for a serial per unit on serial-tracked lines
    serialized = set((await db.execute(select(Part.id).where(
        Part.org_id == current.org_id, Part.id.in_({l.part_id for l in lines}),
        Part.serialized == True))).scalars().all()) if lines else set()  # noqa: E712
    for ln in out["lines"]:
        ln["serialized"] = ln["part_id"] in serialized
    # H-37 — approval state for the drawer: the limit, whether this PO is over it and still to be
    # placed, whether it's parked for approval, and whether the viewer may approve/reject.
    thr = await _po_limit(db, current.org_id)
    over = bool(thr) and await _po_worth(db, po, lines) > thr
    placed = (po.status or "").lower() in ("ordered", "partial")      # asked again by a delivery that costs more
    pending = await _po_pending_request(db, current.org_id, po.id) if over or thr and placed else None
    from backend.services.redact import can_see_costs
    costs = await can_see_costs(db, current)
    asked = await _asked_freight(db, current.org_id, po.id, lines) if thr and placed and costs else None
    on_receipt = bool(placed and await _asked_by_delivery(db, pending))
    out["approval"] = {
        **({"limit": thr} if costs else {}),
        "over": over,
        "needs": over and (po.status or "").lower() == "draft",
        "delivery": on_receipt,
        "on_receipt": float(pending.amount or 0) if on_receipt and costs else None,
        **({"freight": asked["amount"]} if asked else {}),
        "pending": bool(pending),
        "requested_by": pending.requested_by_id if pending else None,
        "can_approve": await has_perm(db, current, "can_approve_purchase_orders"),
    }
    return out


@router.get("/po/{po_id}/receipts")
async def po_receipts(
    po_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm_any(*_PO_READ)),
):
    """Receipt timeline — every 'receive' stock movement booked against this PO, so a
    partial-delivery PO shows each drop (when, what, how many, at what unit cost, by whom)."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    rows = (await db.execute(select(StockMovement).where(
        StockMovement.ref_type == "po", StockMovement.ref_id == po_id)
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc()))).scalars().all()
    part_names = await names_by_id(db, Part.id, Part.name, [m.part_id for m in rows],
                                   org_col=Part.org_id, org_id=current.org_id)
    emp_names = {e.id: e.name for e in (await db.execute(
        select(Employee).where(Employee.org_id == current.org_id))).scalars().all()}
    return {"items": [{"id": m.id, "part": part_names.get(m.part_id, m.part_id), "qty": m.qty,
                       "unit_cost": m.unit_cost, "by": emp_names.get(m.created_by_id) if m.created_by_id else None,
                       "at": m.created_at.isoformat()} for m in rows]}


class POChargeIn(BaseModel):
    label: str
    amount: float = 0.0


class POEditLineIn(BaseModel):
    id: Optional[str] = None          # existing line to update; omit to add a new one
    part_id: str
    qty_ordered: Qty
    # B6: nullable with no default — a blank cost stays NULL (received at the average, never a silent
    # 0). Omitting the field entirely (a role that can't see prices editing only a quantity) is kept
    # apart from sending null: the handler leaves the stored cost untouched when it is not sent.
    unit_cost: Optional[float] = Field(None, ge=0)


class POEditIn(BaseModel):
    supplier_invoice_no: Optional[str] = None
    supplier_invoice_date: Optional[str] = None
    expected_at: Optional[str] = None
    notes: Optional[str] = None
    on_credit: Optional[bool] = None
    charges: Optional[list[POChargeIn]] = None
    charges_to_cost: Optional[bool] = None
    alloc_basis: Optional[str] = None          # 144ar — value | qty | weight
    lines: Optional[list[POEditLineIn]] = None


@router.patch("/po/{po_id}")
async def edit_po(
    po_id: str,
    data: POEditIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Build 144al — edit a purchase order's header, line items and charges while it is
    still open (draft/ordered/partial). Recomputes the total (lines + charges). Lines that
    already have received quantity are never deleted, so the receiving record stays intact."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    lines = await _lock_po(db, po)      # a receipt or a cancel can't land between these checks and the save
    if (po.status or "").lower() in PO_TERMINAL:
        raise HTTPException(409, "This purchase order is closed and can no longer be edited")

    sent = set(data.model_fields_set)
    was_worth = await _po_worth(db, po, lines)
    if not await can_see_costs(db, current):
        # Their form shows no charges: an empty list is "not shown", never "remove them".
        if data.charges:
            from backend.services.auth import permission_refused
            raise permission_refused("can_view_purchase_price")
        sent -= {"charges", "charges_to_cost", "alloc_basis"}
    if "supplier_invoice_no" in sent:
        po.supplier_invoice_no = (data.supplier_invoice_no or None)
    if "supplier_invoice_date" in sent:
        when = _moment(data.supplier_invoice_date, "invoice date")
        po.supplier_invoice_date = when.date() if when else None
    if "expected_at" in sent:
        _was = po.expected_at
        po.expected_at = _moment(data.expected_at, "expected date")
        if po.expected_at != _was:
            from backend.services.po_links import notify_po_change
            await notify_po_change(db, current.org_id, po,
                                   f"now expected {po.expected_at:%b %-d}" if po.expected_at else "expected date cleared",
                                   actor_id=current.id)
    if "notes" in sent:
        po.notes = data.notes or None
    if data.on_credit is not None:
        po.on_credit = data.on_credit
    if "charges_to_cost" in sent and data.charges_to_cost is not None:
        po.charges_to_cost = data.charges_to_cost
    if "alloc_basis" in sent and data.alloc_basis is not None:
        po.alloc_basis = data.alloc_basis if data.alloc_basis in _ALLOC_BASES else "value"
    if "charges" in sent:
        po.charges = [{"label": (c.label or "Charge").strip(), "amount": q2(float(c.amount or 0))}
                      for c in (data.charges or []) if (c.amount or 0) or (c.label or "").strip()]

    # ── line edits ──
    if data.lines is not None:
        existing = {l.id: l for l in lines}
        # validate every referenced part belongs to this org
        req_parts = {ln.part_id for ln in data.lines}
        owned = set((await db.execute(select(Part.id).where(
            Part.id.in_(req_parts), Part.org_id == current.org_id))).scalars().all()) if req_parts else set()
        if req_parts - owned:
            raise HTTPException(422, "One or more products don't belong to your company")
        keep_ids = set()
        for ln in data.lines:
            row = existing.get(ln.id) if ln.id else None
            # B6: a line that omits unit_cost (a role that can't see prices editing only a quantity)
            # keeps whatever cost is stored; sending null clears it to blank on purpose.
            cost_given = "unit_cost" in ln.model_fields_set
            if row:
                got = float(row.qty_received or 0)
                # B6 #3: the stored cost only follows the SAME product. If a no-prices role swaps the
                # product on a line and sends no cost, the line goes blank (received at the new
                # product's own average) — the old product's price must never ride onto the new one.
                kept = row.unit_cost if ln.part_id == row.part_id else None
                new_cost = ln.unit_cost if cost_given else kept
                if got > 0:
                    # council M4: a received line IS the receiving record (movements, cost layers,
                    # qty_received). Its product and price stay; its quantity can't drop below
                    # what has arrived. Add a new line for a different product or price.
                    if ln.part_id != row.part_id:
                        raise HTTPException(409, "Can't change the product on a line that has already been received")
                    if float(ln.qty_ordered or 0) < got - 1e-9:
                        raise HTTPException(409, f"{got:g} of this line has already been received. "
                                                 "The quantity can't go below that")
                    if _cost_changed(new_cost, row.unit_cost):
                        raise HTTPException(409, "Can't change the price on a line that has already been received")
                row.part_id = ln.part_id
                row.qty_ordered = ln.qty_ordered
                row.unit_cost = new_cost
                keep_ids.add(row.id)
            else:
                new = POLine(po_id=po.id, part_id=ln.part_id,
                             qty_ordered=ln.qty_ordered, unit_cost=ln.unit_cost if cost_given else None)
                db.add(new)
        # delete removed lines, but never one that already has received stock
        for lid, row in existing.items():
            if lid not in keep_ids:
                if (row.qty_received or 0) > 0:
                    raise HTTPException(409, "Can't remove a line that has already been received")
                await db.delete(row)
        await db.flush()

    # recompute total = line subtotal + charges
    lines = (await db.execute(select(POLine).where(POLine.po_id == po.id))).scalars().all()
    _po_retotal(po, lines)
    await _check_raised(db, current, po, lines, was_worth)
    await db.commit()

    supplier = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
    lines = (await db.execute(select(POLine).where(POLine.po_id == po.id))).scalars().all()
    part_names = await names_by_id(db, Part.id, Part.name, [l.part_id for l in lines],
                                   org_col=Part.org_id, org_id=current.org_id)
    return _ser_po(po, lines, part_names, supplier=supplier)


@router.get("/po-charge-types")
async def get_po_charge_types(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The customizable list of charge labels a buyer can add to a PO."""
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    types = (org.po_charge_types if org and org.po_charge_types else None) or DEFAULT_PO_CHARGE_TYPES
    return {"types": types}


class POChargeTypesIn(BaseModel):
    types: list[str] = []


@router.put("/po-charge-types")
async def set_po_charge_types(
    data: POChargeTypesIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Organisation not found")
    cleaned = []
    for t in data.types:
        t = (t or "").strip()
        if t and t not in cleaned:
            cleaned.append(t)
    org.po_charge_types = cleaned or DEFAULT_PO_CHARGE_TYPES
    await db.commit()
    return {"types": org.po_charge_types}


class GroupPOIn(BaseModel):
    po_ids: list[str]


@router.post("/po/group", status_code=201)
async def group_pos(
    data: GroupPOIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Build 132 — merge several open POs for the SAME supplier into one (Orderry group).
    Lines for the same product are summed; the source POs are marked 'grouped'."""
    ids = list(dict.fromkeys(data.po_ids))
    if len(ids) < 2:
        raise HTTPException(400, "Select at least two purchase orders to group")
    pos = (await db.execute(select(PurchaseOrder).join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
           .where(PurchaseOrder.id.in_(ids), Supplier.org_id == current.org_id))).scalars().all()
    if len(pos) != len(ids):
        raise HTTPException(404, "One or more purchase orders not found")
    for p in pos:
        await stock_places.require(db, current, p.location_id)
    if len({p.supplier_id for p in pos}) != 1:
        raise HTTPException(422, "All purchase orders must be from the same supplier")
    if len({p.location_id for p in pos}) != 1:
        raise HTTPException(422, "All purchase orders must be received at the same location")
    pos = sorted(pos, key=lambda p: (p.created_at, p.po_number or ""))
    src_lines = await _lock_pos(db, pos)
    if any((p.status or "").lower() not in ("draft", "ordered") for p in pos):
        raise HTTPException(409, "Only fully-open purchase orders can be grouped")
    drafts = [p.po_number for p in pos if (p.status or "").lower() == "draft"]
    if drafts and len(drafts) < len(pos):
        # one is already with the supplier, the other isn't: grouped, nobody could tell which goods are coming
        raise HTTPException(409, f"{', '.join(drafts)} {'is' if len(drafts) == 1 else 'are'} still a draft and the "
                                 "others are already ordered. Group drafts with drafts, or ordered ones with ordered ones.")
    modes = {bool(p.charges_to_cost) for p in pos if _po_charges(p)}
    if len(modes) > 1:
        raise HTTPException(409, "These purchase orders book their charges differently (one adds them to the "
                                 "product cost, one as an expense). Make them the same, then group.")
    # B6: key by product AND cost so a blank cost (NULL) stays apart from a typed 0 — lines are summed
    # only when both match, and only for the same job (the job each line was ordered for stays on it).
    merged: dict = {}
    for p in pos:
        for ln in src_lines[p.id]:
            job = ln.reserved_order_id or p.source_order_id
            k = (ln.part_id, None if ln.unit_cost is None else round(float(ln.unit_cost), 4), job)
            if k in merged:
                merged[k][0] += ln.qty_ordered
            else:
                merged[k] = [ln.qty_ordered, ln.unit_cost]
    dates = [p.expected_at for p in pos if p.expected_at]
    newpo = PurchaseOrder(supplier_id=pos[0].supplier_id, location_id=pos[0].location_id,
                          org_id=current.org_id, po_number=await next_number(db, current.org_id, "po"),
                          status="ordered", workflow_status="po_ordered", ordered_at=now_utc(),
                          on_credit=any(p.on_credit for p in pos), expected_at=min(dates) if dates else None,
                          notes="\n".join(p.notes for p in pos if p.notes) or None,
                          charges=[{**c, "label": f"{c.get('label') or 'Charge'} ({p.po_number})"}
                                   for p in pos for c in _po_charges(p)] or None,
                          charges_to_cost=modes.pop() if modes else pos[0].charges_to_cost,
                          alloc_basis=pos[0].alloc_basis)
    db.add(newpo)
    await db.flush()
    await stock_rows.tracked_ids(db, [pid for pid, _ck, _job in merged], moves=False)
    for (pid, _ck, job), (q, c) in merged.items():
        db.add(POLine(po_id=newpo.id, part_id=pid, qty_ordered=q, unit_cost=c, reserved_order_id=job))
    await db.flush()
    new_lines = (await db.execute(select(POLine).where(POLine.po_id == newpo.id))).scalars().all()
    _po_retotal(newpo, new_lines)
    needs_approval = bool(drafts) and await _over_my_limit(db, current, newpo, new_lines)
    if needs_approval:
        newpo.status, newpo.workflow_status, newpo.ordered_at = "draft", "po_draft", None
        await _ask_approval(db, current, newpo, new_lines)
    elif drafts:
        await _note_agreed(db, current, newpo, new_lines)
    else:      # each was placed already; together they stay agreed at what they come to now
        await _log_approval(db, current, newpo, await _po_worth(db, newpo, new_lines), action="po.group")
    for p in pos:
        p.status = "grouped"
        await _close_request(db, current, p)
    await db.commit()
    await db.refresh(newpo)
    return {"ok": True, "po_id": newpo.id, "po_number": newpo.po_number, "grouped": len(pos),
            "status": newpo.status, "needs_approval": needs_approval}


class MergePOIn(BaseModel):
    po_ids: list[str] = Field(min_length=2, max_length=20)


@router.post("/po/merge")
async def merge_draft_pos(
    data: MergePOIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_purchase_orders")),
):
    """P2-06: merge DRAFT purchase orders of one supplier (and one receiving location) into the
    oldest of them, in one transaction. Lines are moved, not copied, so a line earmarked for a job
    keeps its link; a draft raised from a job passes that link to its lines. Lines for the same
    product at the same cost and for the same job are added up (different costs stay separate
    lines: nothing is overwritten). The emptied drafts are marked "grouped". Logged (po.merge)."""
    from backend.services.audit import record as _audit
    ids = list(dict.fromkeys(data.po_ids))
    if len(ids) < 2:
        raise HTTPException(400, "Select at least two draft purchase orders to merge")
    pos = (await db.execute(select(PurchaseOrder).where(
        PurchaseOrder.id.in_(ids), PurchaseOrder.org_id == current.org_id)
        .order_by(PurchaseOrder.created_at, PurchaseOrder.po_number))).scalars().all()
    if len(pos) != len(ids):
        raise HTTPException(404, "One or more purchase orders not found")
    for p in pos:
        await stock_places.require(db, current, p.location_id)
    if len({p.supplier_id for p in pos}) != 1:
        raise HTTPException(422, "Only purchase orders from the same supplier can be merged")
    if len({p.location_id for p in pos}) != 1:
        raise HTTPException(422, "Only purchase orders received at the same location can be merged")
    po_lines = await _lock_pos(db, pos)
    not_draft = [p.po_number for p in pos if (p.status or "").lower() != "draft"]
    if not_draft:
        raise HTTPException(409, f"Only draft purchase orders can be merged ({', '.join(not_draft)} "
                                 "has already been placed)")
    target, sources = pos[0], pos[1:]
    # Charges (shipping, customs) move with their PO. Booked two ways (into landed cost vs as an
    # expense) they can't share one PO without changing how one of them is booked: refuse.
    from backend.services.po_charges import charge_rows
    modes = {bool(p.charges_to_cost) for p in pos if charge_rows(p.charges)}
    if len(modes) > 1:
        raise HTTPException(409, "These purchase orders book their charges differently (one adds them to the "
                                 "product cost, one as an expense). Make them the same, then merge.")
    if modes:
        target.charges_to_cost = modes.pop()
    target.on_credit = any(p.on_credit for p in pos)   # never lose that the supplier is still owed
    charges = list(charge_rows(target.charges))
    tlines = po_lines[target.id]
    for ln in tlines:
        if target.source_order_id and not ln.reserved_order_id:
            ln.reserved_order_id = target.source_order_id
    # B6: a blank cost (NULL) keys apart from a typed 0 so "2 @ 0" and "3 @ blank" never collapse
    # into "5 @ 0" (free). Equal costs still merge; blank + blank merge into one blank line.
    key = lambda ln: (ln.part_id, None if ln.unit_cost is None else round(float(ln.unit_cost), 4), ln.reserved_order_id)  # noqa: E731
    by_key = {key(ln): ln for ln in tlines}
    moved = 0
    for src in sources:
        for ln in po_lines[src.id]:
            if src.source_order_id and not ln.reserved_order_id:
                ln.reserved_order_id = src.source_order_id
            same = by_key.get(key(ln))
            if same is not None:
                same.qty_ordered = float(same.qty_ordered or 0) + float(ln.qty_ordered or 0)
                await db.delete(ln)
            else:
                ln.po_id = target.id
                by_key[key(ln)] = ln
            moved += 1
        for c in charge_rows(src.charges):
            charges.append({**c, "label": f"{c.get('label') or 'Charge'} ({src.po_number})"})
        src.charges = None
        src.status = "grouped"
        src.total = 0
        note = f"Merged into {target.po_number}"
        src.notes = f"{src.notes}\n{note}" if src.notes else note
        await _close_request(db, current, src)
    await db.flush()
    target.charges = charges or None
    final = (await db.execute(select(POLine).where(POLine.po_id == target.id))).scalars().all()
    _po_retotal(target, final)          # lines + every charge, the same sum the reconcile checks
    await _settle_request(db, current, target, final)
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.merge",
                 entity_type="purchase_order", entity_id=target.id,
                 diff={"into": target.po_number, "merged": [p.po_number for p in sources], "lines_moved": moved})
    await db.commit()
    return {"ok": True, "po_id": target.id, "po_number": target.po_number,
            "merged": [p.po_number for p in sources], "lines": len(final)}


class SendPOIn(BaseModel):
    channel: str = "email"          # email|sms|whatsapp


# ── H-37: PO spend-approval limit (Build 144ah; owner 29 Dec 2026 — optional, OFF by default) ──
# The limit is the owner's control: blank / 0 = no gate at all (the small-shop default, so no
# approval wording appears anywhere). When set, a PO whose total is at/over it can only be PLACED
# (sent to the supplier or marked ordered) by someone holding "Approve purchase orders"
# (can_approve_purchase_orders). A role without that right is never dead-ended: the over-limit PO
# is parked as a pending approval request a manager can approve (place it) or reject (send back).
# Receiving can't slip past either — a draft PO can't be received at all, and reaching "ordered"
# always runs this gate.

async def _po_limit(db, org_id) -> float:
    org = (await db.execute(select(Organisation.po_approval_threshold).where(
        Organisation.id == org_id))).scalar_one_or_none()
    return float(org or 0)


async def _po_pending_request(db, org_id, po_id):
    return (await db.execute(select(ApprovalRequest).where(
        ApprovalRequest.org_id == org_id, ApprovalRequest.ref_type == "purchase_order",
        ApprovalRequest.ref_id == po_id, ApprovalRequest.status == "pending"))).scalars().first()


async def _po_worth(db, po: PurchaseOrder, lines) -> float:
    """What the PO will cost, for the spend limit: a line without a price counts at the product's last
    known cost, which is what it is received at (its total counts such a line as 0)."""
    known = await _po_known_costs(db, lines)
    return float(q2(_po_charges_total(po) + sum(
        float(l.qty_ordered or 0) * float((known.get(l.part_id) if l.unit_cost is None else l.unit_cost) or 0) for l in lines)))


async def _close_request(db, current, po: PurchaseOrder, status: str = "closed") -> None:
    """Nobody has to decide on this PO any more (canceled, grouped, placed, or brought under the limit)."""
    req = await _po_pending_request(db, current.org_id, po.id)
    if req:
        req.status, req.decided_by_id, req.decided_at = status, current.id, now_utc()


async def _settle_request(db, current, po: PurchaseOrder, lines) -> None:
    """A waiting request follows the changed PO: closed once it is under the limit, else its new amount."""
    req = await _po_pending_request(db, current.org_id, po.id)
    if req:
        worth = await _po_worth(db, po, lines)
        if worth > await _po_limit(db, current.org_id):
            req.amount = worth
        else:
            await _close_request(db, current, po)


async def _check_raised(db, current, po: PurchaseOrder, lines, was_worth: float) -> None:
    """After an edit or new charges: raising a PO that is already with the supplier past the spend limit
    is a new commitment, so it takes someone who may approve it."""
    if (po.status or "").lower() == "draft":
        await _settle_request(db, current, po, lines)
    elif await _po_worth(db, po, lines) > was_worth + 0.005 and await _over_my_limit(db, current, po, lines):
        await db.rollback()
        raise HTTPException(403, "This change takes a placed purchase order over the approval limit. Ask "
                                 "someone with the \u201cApprove purchase orders\u201d permission to make it.")
    else:
        await _note_agreed(db, current, po, lines, more_than=was_worth + 0.005)


async def _note_agreed(db, current, po: PurchaseOrder, lines, *, more_than: float = 0.0) -> None:
    """Someone who may approve placed a PO over the limit, or raised a placed one: log what they agreed to,
    so receiving it later doesn't ask again (`_guard_delivery`)."""
    thr = await _po_limit(db, current.org_id)
    worth = await _po_worth(db, po, lines) if thr else 0
    if thr and worth > max(thr, more_than):
        await _log_approval(db, current, po, worth)


async def _log_approval(db, current, po: PurchaseOrder, worth: float, *, action: str = "po.approve", **more) -> None:
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action=action, entity_type="purchase_order",
                 entity_id=po.id, diff={"po_number": po.po_number, "total": worth, **more})


async def _over_my_limit(db, current, po: PurchaseOrder, lines) -> bool:
    """Is this PO over the shop's spend limit, for someone who can't approve it?"""
    thr = await _po_limit(db, current.org_id)
    if not thr or await _po_worth(db, po, lines) <= thr:
        return False
    return not await has_perm(db, current, "can_approve_purchase_orders")


async def _ask_approval(db, current, po: PurchaseOrder, lines) -> bool:
    """Park the PO as one pending approval request (the caller commits). False: it was already asked."""
    if await _po_pending_request(db, current.org_id, po.id):
        return False
    db.add(ApprovalRequest(org_id=current.org_id, kind="po", amount=await _po_worth(db, po, lines),
                           ref_type="purchase_order", ref_id=po.id, requested_by_id=current.id,
                           reason=f"Purchase order {po.po_number} is over the approval limit"))
    return True


async def _guard_po_placement(db, current, po: PurchaseOrder, lines) -> None:
    """Called before a PO is placed (send / mark ordered), and before a placed one is sent: it may have been
    placed over the limit when nobody asked. If it is over the limit, the caller lacks the approval right
    and no approval is on record, park it as a pending approval request and refuse — with a plain
    message, not a dead-end. The owner and anyone with can_approve_purchase_orders pass straight
    through (a roleless invitee is not a manager — launch B10)."""
    placed = (po.status or "draft").lower() != "draft"
    if placed:      # agreed to already, as long as somebody did
        agreed = await _approved_worth(db, current, po)
        if agreed and float(po.total or 0) <= agreed + 0.005:      # the prices typed on it; an open one may have moved since
            return
    if not await _over_my_limit(db, current, po, lines):
        if placed and await _po_worth(db, po, lines) > await _po_limit(db, current.org_id) > 0:
            await _close_request(db, current, po, "approved")      # sending it is agreeing to it
            await _note_agreed(db, current, po, lines)
        return
    thr = await _po_limit(db, current.org_id)
    worth = await _po_worth(db, po, lines)
    if await _ask_approval(db, current, po, lines):
        await db.commit()
    # The PO total and the limit are cost figures — keep both out of the refusal for a role that
    # can't see purchase prices (parity H-06 redaction); it still learns the PO is parked for approval.
    from backend.services.redact import can_see_costs
    tail = ("it's been sent for approval. A manager with the \u201cApprove purchase orders\u201d "
            "permission can approve it.")
    what, limit = f"Purchase order {po.po_number}", "approval limit"
    if await can_see_costs(db, current):
        # a line without a price counts at its last known cost, so the amount can be more than the total shown
        exact = abs(worth - float(po.total or 0)) < 0.005
        what += f" ({group_amount(worth)}{'' if exact else ' with the last known costs'})"
        limit = f"{group_amount(thr)} approval limit"
    refused = HTTPException(403, f"{what} is over the {limit}: {tail}")
    refused.idem_retry_safe = True      # only the request was saved: sending again with the same key may go on
    raise refused


async def _po_log(db, current, po: PurchaseOrder, *actions: str) -> list:
    """What the activity log noted each time one of these was done to the PO."""
    from backend.models import AuditLog
    return list((await db.execute(select(AuditLog.diff).where(
        AuditLog.org_id == current.org_id, AuditLog.entity_type == "purchase_order", AuditLog.entity_id == po.id,
        AuditLog.action.in_(actions)))).scalars().all())


async def _approved_worth(db, current, po: PurchaseOrder) -> float:
    """The most somebody who may approve has agreed to for this PO: the amount of an approved request, or
    what it came to when one of them placed or received it (the activity log). 0: nobody was asked."""
    asked = (await db.execute(select(func.max(ApprovalRequest.amount)).where(
        ApprovalRequest.org_id == current.org_id, ApprovalRequest.ref_type == "purchase_order",
        ApprovalRequest.ref_id == po.id, ApprovalRequest.status == "approved"))).scalar()
    return max([float(asked or 0), *(float((d or {}).get("total") or 0)
                                     for d in await _po_log(db, current, po, "po.approve", "po.group"))])


async def _asked_freight(db, org_id: str, po_id: str, lines) -> Optional[dict]:
    """The freight typed with a delivery that had to be approved first ({"amount", "to_cost"}), so nobody
    types it twice. Kept in the activity log beside the request; None once something was received or the
    request was declined."""
    from backend.models import AuditLog
    status = (await db.execute(select(ApprovalRequest.status).where(
        ApprovalRequest.org_id == org_id, ApprovalRequest.ref_type == "purchase_order", ApprovalRequest.ref_id == po_id)
        .order_by(ApprovalRequest.created_at.desc()).limit(1))).scalar()
    if status not in ("pending", "approved"):
        return None
    kept = (await db.execute(select(AuditLog.diff).where(
        AuditLog.org_id == org_id, AuditLog.entity_type == "purchase_order", AuditLog.entity_id == po_id,
        AuditLog.action == "po.delivery_asked").order_by(AuditLog.created_at.desc()).limit(1))).scalar() or {}
    here = sum(float(ln.qty_received or 0) for ln in lines)
    return kept if kept.get("amount") and abs(float(kept.get("received") or 0) - here) < 1e-6 else None


async def _asked_by_delivery(db, req) -> bool:
    """Was this request made, or last raised, while receiving? Else it was made to send the order."""
    from backend.models import AuditLog
    return req is not None and (await db.execute(select(AuditLog.id).where(
        AuditLog.org_id == req.org_id, AuditLog.entity_type == "purchase_order", AuditLog.entity_id == req.ref_id,
        AuditLog.action == "po.delivery_asked", AuditLog.created_at >= req.created_at).limit(1))).first() is not None


async def _guard_delivery(db, current, po: PurchaseOrder, lines, data) -> None:
    """Receiving can cost more than what was ordered: freight billed with the delivery, or a line without a
    price whose product got dearer (or was merged into a dearer one) since. What has arrived counts at what
    it cost, the rest at today's. Over the spend limit, and over what was approved or typed on the placed
    order, somebody who may approve has to agree; they can also receive it themselves, so goods that are
    here never get stuck."""
    thr = await _po_limit(db, current.org_id)
    if not thr:
        return
    known = await _po_known_costs(db, lines)
    flat = sum(float((d or {}).get("amount") or 0) for d in await _po_log(db, current, po, "po.delivery_freight"))
    worth = float(q2(
        float(po.received_cost or 0) + flat + max(float(data.shipment_freight or 0), 0)
        + max(_po_charges_total(po) - float(po.freight_capitalised or 0), 0)
        + sum(max(float(ln.qty_ordered or 0) - float(ln.qty_received or 0), 0)
              * float((known.get(ln.part_id) if ln.unit_cost is None else ln.unit_cost) or 0) for ln in lines)))
    # unit costs keep four decimals, so the sum may be off by a hair per unit
    slack = 0.005 + 0.0001 * sum(float(ln.qty_ordered or 0) for ln in lines)
    agreed = max(thr, float(po.total or 0), await _approved_worth(db, current, po))
    req = await _po_pending_request(db, current.org_id, po.id)
    if worth <= agreed + slack:
        if req:
            await _close_request(db, current, po)
        return
    if await has_perm(db, current, "can_approve_purchase_orders"):
        await _close_request(db, current, po, "approved")
        await _log_approval(db, current, po, worth, on="receipt")
        return
    if req:
        req.amount = worth
    else:
        db.add(ApprovalRequest(org_id=current.org_id, kind="po", amount=worth, ref_type="purchase_order", ref_id=po.id,
                               requested_by_id=current.id,
                               reason=f"Receiving purchase order {po.po_number} goes over the approval limit"))
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.delivery_asked",
                 entity_type="purchase_order", entity_id=po.id,
                 diff={"po_number": po.po_number, "amount": float(q2(max(float(data.shipment_freight or 0), 0))),
                       "to_cost": data.shipment_freight_to_cost, "received": sum(float(ln.qty_received or 0) for ln in lines)})
    await db.commit()
    from backend.services.redact import can_see_costs
    figures = (f" ({group_amount(worth)}, and the limit is {group_amount(thr)})"
               if await can_see_costs(db, current) else "")
    refused = HTTPException(403, f"With this delivery, purchase order {po.po_number} goes over the approval limit{figures}. "
                                 f"It's been sent for approval. Someone with the \u201cApprove purchase orders\u201d "
                                 f"permission can approve it, or receive the goods themselves.")
    refused.idem_retry_safe = True      # only the request was saved: receiving again with the same key may go on
    raise refused


@router.post("/po/{po_id}/approve")
async def approve_po_receipt(
    po_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_purchase_orders")),
):
    """Agree to what a placed purchase order costs: with a delivery (`_guard_delivery`), or before it is sent.
    Whoever asked can go on then. A draft is approved by placing it."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    await _lock_po(db, po)
    req = await _po_pending_request(db, current.org_id, po.id)
    if not req or (po.status or "").lower() not in ("ordered", "partial"):
        raise HTTPException(409, "This purchase order isn't waiting for approval")
    amount = float(req.amount or 0)
    await _close_request(db, current, po, "approved")
    await _log_approval(db, current, po, amount, on="receipt")
    await db.commit()
    return {"ok": True, "status": po.status}


@router.post("/po/{po_id}/send")
async def send_po(
    po_id: str,
    data: SendPOIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_purchase_orders")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of a second message."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, f"inventory.po_send.{po_id}", data,
                          lambda: _send_po(po_id, data, db, current))


async def _send_po(po_id: str, data: SendPOIn, db: AsyncSession, current: Employee):
    """Build 132 — send a PO to the supplier, through the shop's own provider, and say what happened:
    sent | not_set_up | failed. It can be sent again at any time while it is open. A draft that
    reaches the supplier is placed, so it becomes ordered; one that didn't go out stays a draft."""
    if data.channel not in ("email", "sms", "whatsapp"):
        raise HTTPException(422, "channel must be email|sms|whatsapp")
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    lines = await _lock_po(db, po)
    if (po.status or "").lower() in PO_TERMINAL:
        raise HTTPException(409, f"This purchase order is {po.status} and can't be sent")
    # H-37 — what goes to the supplier is a commitment, so it runs the spend-approval gate.
    await _guard_po_placement(db, current, po, lines)
    sup = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
    # H-16 — don't claim a PO was sent when there is nowhere to send it: refused, nothing logged.
    contact = (sup.email if data.channel == "email" else sup.phone) if sup else None
    if not (contact or "").strip():
        where = "email" if data.channel == "email" else "phone number"
        raise HTTPException(422, f"The supplier has no {where} on file. Add one before you send "
                                 f"this purchase order by {data.channel}.")
    # Checked on the locked PO, then let go: nobody waits for the mail server. From here a retry with the
    # same key never sends again.
    await db.commit()
    from backend.services.supplier_messages import send_po as _send
    out = await _send(db, po, sup, channel=data.channel, actor_id=current.id)
    sent = out["status"] == "sent"
    if sent:
        lines = await _lock_po(db, po)      # what happened to it while the message went out?
        status = (po.status or "draft").lower()
        if status in ("cancelled", "canceled", "grouped"):
            out["message"] += f" But someone else {'grouped' if status == 'grouped' else 'canceled'} this purchase " \
                              f"order meanwhile, so it stays that way. Tell the supplier."
        else:
            from backend.services.po_links import notify_po_change
            await notify_po_change(db, current.org_id, po, "sent to the supplier", actor_id=current.id)
            if status == "draft" and await _over_my_limit(db, current, po, lines):
                await _ask_approval(db, current, po, lines)
                out["message"] += " But someone else raised it over the approval limit meanwhile, so it stays a draft " \
                                  "and waits for approval."
            elif status == "draft":
                await _mark_ordered(db, current, po, lines)
    await db.commit()
    return {"ok": True, "channel": data.channel, "po_number": po.po_number, "status": out["status"],
            "message": out["message"], "logged": bool(sup.client_id), "delivered": sent, "to": contact,
            "po_status": po.status}


@router.post("/po/{po_id}/cancel")
async def cancel_po(
    po_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Cancel a PO. The state machine forbids cancelling one that's already received,
    cancelled or grouped — those are terminal (a received PO moved real stock)."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    await _lock_po(db, po)
    _guard_po_transition(po.status, "cancelled")
    po.status = "cancelled"
    po.workflow_status = "po_cancelled"   # keep the manual stage in step with a cancel
    await _close_request(db, current, po)
    from backend.services.po_links import notify_po_change
    await notify_po_change(db, current.org_id, po, "cancelled, so these parts aren't coming", actor_id=current.id)
    await db.commit()
    return {"ok": True, "status": po.status}


async def _mark_ordered(db, current, po: PurchaseOrder, lines) -> None:
    """Place a draft (the spend gate has passed). For a caller with the approval right this is also the
    "Approve" action on an over-limit PO: it resolves any parked request and records the approval."""
    thr = await _po_limit(db, current.org_id)
    worth = await _po_worth(db, po, lines)
    over = bool(thr) and worth > thr
    po.status = "ordered"
    po.ordered_at = po.ordered_at or now_utc()
    if (po.workflow_status or "po_draft") == "po_draft":
        po.workflow_status = await _resolve_received_workflow(db, current.org_id, "po_ordered") or po.workflow_status
    await _close_request(db, current, po, "approved" if over else "closed")
    if over:
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.approve",
                     entity_type="purchase_order", entity_id=po.id,
                     diff={"po_number": po.po_number, "total": worth})


class POStatusIn(BaseModel):
    status: str   # draft | ordered  (receipt statuses partial/received are receipt-driven only)


@router.post("/po/{po_id}/status")
async def set_po_status(
    po_id: str,
    data: POStatusIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Manual status trigger for the pre-receipt lifecycle — Draft ⇄ Ordered — mirroring
    ShopMonkey/ServiceTitan: a Draft is editable and not yet placed; marking it Ordered
    opens receiving. Receipt statuses (partial/received) are never set here — they are
    driven only by actually receiving stock in `receive_po`, so a PO can never read
    "received" without the goods (and their cost layers) having landed. Cancel has its own
    endpoint. Un-ordering back to Draft is allowed only while nothing has been received."""
    target = (data.status or "").lower().strip()
    if target not in ("draft", "ordered"):
        raise HTTPException(422, "Status can only be set to draft or ordered here")
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    lines = await _lock_po(db, po)
    cur = (po.status or "draft").lower()
    if cur in PO_TERMINAL:
        raise HTTPException(409, f"This purchase order is {cur} and can't change")
    if target == cur:
        return {"ok": True, "status": po.status}
    received_any = any((l.qty_received or 0) > 0 for l in lines)
    if target == "draft":
        if cur != "ordered" or received_any:
            raise HTTPException(409, "Only an ordered PO with nothing received can return to draft")
        po.status = "draft"
        po.ordered_at = None
        if po.workflow_status == "po_ordered":      # W3-D: the stage follows the receipt state
            po.workflow_status = await _resolve_received_workflow(db, current.org_id, "po_draft") or po.workflow_status
    else:  # ordered
        if cur != "draft":
            raise HTTPException(409, f"Can't move a {cur.replace('_', ' ')} purchase order to ordered")
        # H-37 — marking a PO ordered places it, so it runs the spend-approval gate, like Send: on the
        # locked PO, so what someone added a moment ago counts.
        await _guard_po_placement(db, current, po, lines)
        await _mark_ordered(db, current, po, lines)
    from backend.services.po_links import notify_po_change
    await notify_po_change(db, current.org_id, po, "marked ordered" if po.status == "ordered" else f"back to {po.status.replace('_', ' ')}",
                           actor_id=current.id)
    await db.commit()
    return {"ok": True, "status": po.status}


class PORejectIn(BaseModel):
    reason: Optional[str] = None


@router.post("/po/{po_id}/reject")
async def reject_po(
    po_id: str,
    data: PORejectIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_purchase_orders")),
):
    """H-37 — reject a purchase order that was parked for approval (over the spend limit). The PO
    stays a draft so it can be edited down and re-submitted; the parked request is closed and the
    decision recorded in the activity log. Approving is the other half: a holder of this right
    marks the PO ordered (set_po_status), which places it and resolves the request."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    await _lock_po(db, po)
    req = await _po_pending_request(db, current.org_id, po.id)
    if not req:
        raise HTTPException(409, "This purchase order isn't waiting for approval")
    req.status = "rejected"
    req.decided_by_id = current.id
    req.decided_at = now_utc()
    if (data.reason or "").strip():
        req.reason = data.reason.strip()
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.reject",
                 entity_type="purchase_order", entity_id=po.id,
                 diff={"po_number": po.po_number, "total": float(po.total or 0)},
                 reason=(data.reason or "").strip() or None)
    from backend.services.po_links import notify_po_change
    await notify_po_change(db, current.org_id, po, "sent back: approval was declined", actor_id=current.id)
    await db.commit()
    return {"ok": True, "status": po.status}


class POWorkflowIn(BaseModel):
    workflow_status: str   # an OrderStatus.key in the org's 'purchase_order' pipeline


@router.post("/po/{po_id}/workflow")
async def set_po_workflow(
    po_id: str,
    data: POWorkflowIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """144an — set the PO's manual, configurable WORKFLOW stage (Orderry parity). Any active
    status in the org's 'purchase_order' pipeline is valid; the stage is a human-driven label
    and never moves stock — the receipt state (`status`) is the only thing receiving touches,
    so a workflow label can never fake what was actually received."""
    from backend.models import OrderStatus
    from backend.routers.statuses import ensure_seeded
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    await ensure_seeded(db, current.org_id)
    valid = (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == current.org_id, OrderStatus.record_type == "purchase_order",
        OrderStatus.active == True, OrderStatus.key == data.workflow_status))).scalars().first()  # noqa: E712
    if not valid:
        raise HTTPException(422, "Unknown purchase-order status for this workspace")
    changed = po.workflow_status != data.workflow_status
    po.workflow_status = data.workflow_status
    if changed:
        label = (await db.execute(select(OrderStatus.name).where(
            OrderStatus.org_id == current.org_id, OrderStatus.record_type == "purchase_order",
            OrderStatus.key == data.workflow_status))).scalars().first() or data.workflow_status
        from backend.services.po_links import notify_po_change
        await notify_po_change(db, current.org_id, po, f"stage is now {label}", actor_id=current.id)
    await db.commit()
    return {"ok": True, "workflow_status": po.workflow_status}


class PORecostIn(BaseModel):
    charges: Optional[list[POChargeIn]] = None    # the (late) freight bill, if adding it now
    charges_to_cost: Optional[bool] = None
    alloc_basis: Optional[str] = None             # 144ar — value | qty | weight


@router.post("/po/{po_id}/recost")
async def recost_po(
    po_id: str,
    data: PORecostIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """144ap — landed-cost recost. Freight/customs bills usually arrive AFTER the goods. Add or
    edit the PO's charges here (even on a fully-received PO) and the freight attributable to
    units already received is applied as a real cost adjustment to on-hand stock (moving-average
    + remaining FIFO layers) — only the *delta* beyond what was already capitalised, so calling
    it twice is safe. None of Orderry/Jobber/ShopMonkey recost received stock; real ERPs do."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    if (po.status or "").lower() in ("cancelled", "canceled"):
        raise HTTPException(409, "This purchase order is cancelled")
    if data.charges and not await can_see_costs(db, current):
        from backend.services.auth import permission_refused
        raise permission_refused("can_view_purchase_price")
    po_lines = await _lock_po(db, po, parts=True)
    if (po.status or "").lower() in ("cancelled", "canceled", "grouped"):
        raise HTTPException(409, f"This purchase order is {po.status}")
    was_worth = await _po_worth(db, po, po_lines)
    owed_before = _po_charges_owed(po, po_lines)
    if data.charges is not None:
        po.charges = [{"label": (c.label or "Charge").strip(), "amount": q2(float(c.amount or 0))}
                      for c in (data.charges or []) if (c.amount or 0) or (c.label or "").strip()]
    if data.charges_to_cost is not None:
        po.charges_to_cost = data.charges_to_cost
    if data.alloc_basis is not None:
        po.alloc_basis = data.alloc_basis if data.alloc_basis in _ALLOC_BASES else "value"
    _po_retotal(po, po_lines)            # new charges change what the PO is worth (it went stale)
    await _check_raised(db, current, po, po_lines, was_worth)

    charges_total = _po_charges_total(po)
    # A capitalised bill that is lowered to nothing still has freight sitting in stock (and in what
    # we owe): it goes on to the recost below, which takes it back out (a negative delta).
    if not (po.charges_to_cost and (charges_total > 0 or abs(float(po.freight_capitalised or 0)) >= 0.005)):
        await _post_charges_owed(db, current, po, po_lines, owed_before)
        await db.commit()
        return {"ok": True, "applied": 0.0, "note": "No capitalised charges to recost"}

    # 144ar — spread by the PO's alloc_basis (value / qty / weight), matching how receive_po does it.
    basis = po.alloc_basis if po.alloc_basis in _ALLOC_BASES else "value"
    weights = await _po_part_weights(db, po_lines) if basis == "weight" else {}
    costs = await _po_known_costs(db, po_lines)
    per_unit_map = _freight_per_unit(po_lines, charges_total, basis, weights, costs=costs)

    # Freight that *should* now sit in the units already received, at current charges.
    target = 0.0
    per_part_target: dict[str, float] = {}
    per_part_recvd: dict[str, float] = {}
    for pl in po_lines:
        recvd = pl.qty_received or 0
        if recvd <= 0:
            continue
        tline = per_unit_map.get(pl.id, 0.0) * recvd
        target += tline
        per_part_target[pl.part_id] = per_part_target.get(pl.part_id, 0.0) + tline
        per_part_recvd[pl.part_id] = per_part_recvd.get(pl.part_id, 0.0) + recvd

    delta_total = q2(target - (po.freight_capitalised or 0))
    if abs(delta_total) < 0.005:
        await _post_charges_owed(db, current, po, po_lines, owed_before)
        await db.commit()
        return {"ok": True, "applied": 0.0, "note": "Already up to date"}

    # QA fix D: the freight belongs to this PO's units only. What lands on stock is the share of its
    # units still on hand; the share of units already sold / used is sunk COGS (`expensed`). Both
    # count as accounted for, so the same bill recosted again applies nothing.
    if not target:
        # The bill went to nothing: take the capitalised freight back out of the same units, spread
        # by the same basis (a unit charge stands in for the bill to get each part's share).
        ref = _freight_per_unit(po_lines, 1.0, basis, weights, costs=costs)
        per_part_target = {}
        for pl in po_lines:
            if (pl.qty_received or 0) > 0:
                per_part_target[pl.part_id] = per_part_target.get(pl.part_id, 0.0) + ref.get(pl.id, 0.0) * pl.qty_received
        target = sum(per_part_target.values())
    applied = expensed = 0.0
    scale = (delta_total / target) if target else 0
    for part_id, tpart in sorted(per_part_target.items()):      # products locked above
        part = (await db.execute(select(Part).where(
            Part.id == part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not part:
            continue
        res = await stock_posting.apply_cost_adjustment(
            db, org_id=current.org_id, part=part, add_cost_total=q4(tpart * scale),
            po_id=po_id, created_by_id=current.id, received_qty=per_part_recvd.get(part_id))
        applied += res["applied"]
        expensed += res["expensed"]
    po.freight_capitalised = q2((po.freight_capitalised or 0) + delta_total)
    await _post_charges_owed(db, current, po, po_lines, owed_before)
    if abs(expensed) >= 0.005:
        # The freight on units already sold or used can't go into stock any more — it's cost of goods
        # sold now. Record it as a (non-cash) business expense so it reaches profit instead of vanishing.
        from backend.models import Expense
        from backend.services.dates import shop_today
        db.add(Expense(org_id=current.org_id, location_id=po.location_id, category="Cost of goods sold",
                       recorded_by_id=current.id, amount=q2(expensed),
                       description=f"Freight on PO {po.po_number}: share of units already sold or used",
                       expense_date=await shop_today(db, current.org_id)))
    await db.commit()
    return {"ok": True, "applied": q2(applied), "expensed": q2(expensed), "delta_total": delta_total}


class POInvoiceIn(BaseModel):
    supplier_invoice_total: Optional[float] = None
    supplier_invoice_no: Optional[str] = None
    supplier_invoice_date: Optional[str] = None
    invoice_file: Optional[str] = None      # base64 / data URL of the supplier's PDF/image
    invoice_name: Optional[str] = None      # original filename


@router.post("/po/{po_id}/invoice")
async def set_po_invoice(
    po_id: str,
    data: POInvoiceIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Record the supplier's bill for three-way match. Allowed on a received PO too — the
    invoice usually lands after the goods — but never on a cancelled one."""
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    if (po.status or "").lower() in ("cancelled", "canceled", "grouped"):
        raise HTTPException(409, f"This purchase order is {po.status.replace('_', ' ')}")
    sent = data.model_fields_set
    if "supplier_invoice_total" in sent:
        po.supplier_invoice_total = data.supplier_invoice_total
    if "supplier_invoice_no" in sent:
        po.supplier_invoice_no = data.supplier_invoice_no or None
    if "supplier_invoice_date" in sent:
        when = _moment(data.supplier_invoice_date, "invoice date")
        po.supplier_invoice_date = when.date() if when else None
    if data.invoice_file:
        # store the supplier's PDF/image via the shared media service → keep a blob pointer
        from backend.services.media import store as _store
        blob = await _store(db, current.org_id, data.invoice_file, name=data.invoice_name or "supplier-invoice")
        po.supplier_invoice_blob_id = blob.id
        po.supplier_invoice_name = data.invoice_name or "supplier-invoice"
    await db.commit()
    lines = (await db.execute(select(POLine).where(POLine.po_id == po.id))).scalars().all()
    return {"ok": True, "match": _po_match(po, lines)}


class ReceiveLineIn(BaseModel):
    po_line_id: str
    qty: Qty
    bin_id: Optional[str] = None        # post-to-bin (Orderry: enter the matching bin per product)
    serials: Optional[list[SerialStr]] = Field(None, max_length=500)  # serialized intake: one serial per unit

class ReceiveIn(BaseModel):
    lines: list[ReceiveLineIn] = Field(default_factory=list, max_length=500)
    bin_id: Optional[str] = None  # default bin for all lines
    # 144ar — per-shipment freight: the freight/handling billed WITH this delivery. Spread across
    # only the units received in THIS call (by the PO's alloc_basis) and, when capitalised,
    # folded into their landed cost. Distinct from PO-level charges, which recost across the
    # whole order. Right for suppliers who invoice freight per drop.
    shipment_freight: Optional[float] = None
    shipment_freight_to_cost: bool = True   # False → treat as a flat expense (supplier balance only)


@router.post("/po/{po_id}/receive")
async def receive_po(
    po_id: str,
    data: ReceiveIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back instead of receiving the
    goods again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "inventory.po_receive", data,
                          lambda: _receive_po(po_id, data, db, current))


def _receivable(po: PurchaseOrder) -> None:
    status = (po.status or "").lower()
    if status in PO_TERMINAL:
        raise HTTPException(409, f"This purchase order is {status}, so there is nothing more to receive")
    if status == "draft":
        # A draft hasn't been placed yet — receiving must follow "mark as ordered", so stock
        # can never land against an order that was never actually sent to the supplier.
        raise HTTPException(409, "Mark this purchase order as ordered before receiving")


async def _receive_po(po_id: str, data: ReceiveIn, db: AsyncSession, current: Employee):
    """Receive goods from a PO → auto-post to stock + StockMovement(receive)."""
    # 144bc security: scope to the caller's org via the supplier (prevents cross-tenant
    # PO receipt / IDOR). PurchaseOrder has no org_id column — ownership is the supplier's.
    po = await _load_po_scoped(db, current, po_id)
    if not po:
        raise HTTPException(404, "PO not found")
    _receivable(po)
    if any(r.qty < 0 for r in data.lines):
        raise HTTPException(422, "A received quantity can't be negative")   # W3-D: was a silent 200
    by_id = {r.po_line_id: r for r in data.lines}
    # The jobs waiting for these goods first: what arrives is written on their lines, and work on a job
    # holds the job before its products.
    from backend.services.invoice_money import lock_order
    from backend.services.po_links import linked_order_ids
    for oid in sorted(await linked_order_ids(db, po)):
        await lock_order(db, oid)
    # Two concurrent "receive the remainder" calls both read the same qty_received and doubled stock and
    # supplier AP. The loser now waits and sees 0 left; a line added meanwhile is received too.
    po_lines = await _lock_po(db, po, parts=True)
    _receivable(po)      # canceled or sent back to draft meanwhile?
    known_costs = await _po_known_costs(db, po_lines)
    basis = po.alloc_basis if po.alloc_basis in _ALLOC_BASES else "value"
    weights = await _po_part_weights(db, po_lines) if basis == "weight" else {}
    # Build 144al — landed cost: when the PO opts in, spread its charges (shipping/transit/custom)
    # across each unit's cost so margins reflect the true acquisition price. 144ar: spread by the
    # PO's alloc_basis (value / qty / weight), not just value.
    po_charges_total = _po_charges_total(po)
    allocate_freight = bool(po.charges_to_cost) and po_charges_total > 0
    po_freight_pu = _freight_per_unit(po_lines, po_charges_total, basis, weights, costs=known_costs) if allocate_freight else {}

    # ── Pass 1: resolve how much of each line lands in THIS receive ─────────────────
    plan = []   # (pl, recv, part, rline)
    for pl in po_lines:
        rline = by_id.get(pl.id)
        left = (pl.qty_ordered or 0) - (pl.qty_received or 0)
        # No lines sent → receive the whole remainder; lines sent → only those lines move.
        # (An unlisted line used to receive its full remainder too.)
        recv = rline.qty if rline else (0 if data.lines else left)
        if recv <= 0:
            continue
        # B21: more than is still outstanding would post phantom stock and over-bill the
        # supplier balance. Extra units go on a new PO (or a stock posting) instead.
        if recv > left + 1e-9:
            name = (await db.execute(select(Part.name).where(Part.id == pl.part_id))).scalar_one_or_none() or "a line"
            raise HTTPException(409, f"Receiving {recv:g} of {name}, but only {max(left, 0):g} "
                                     f"{'is' if left == 1 else 'are'} still to come on this order")
        part = (await db.execute(select(Part).where(
            Part.id == pl.part_id, Part.org_id == current.org_id))).scalar_one_or_none()
        if not part:
            if pl.part_id:
                # A line pointing at a product this shop can't see (another shop's, from data
                # written before the tenant guards): refuse rather than silently skip it.
                raise HTTPException(404, "Referenced record not found")
            continue
        stock_rows.check_whole(part, recv)
        plan.append((pl, recv, part, rline))

    # 16b: serial-tracked lines need one valid, unique serial per unit — checked for the whole
    # delivery before anything moves, so a bad scan never leaves half a receipt behind.
    from backend.services import serial_intake
    seen_serials: set = set()
    checked_serials = {}
    for pl, recv, part, rline in plan:
        checked_serials[pl.id] = await serial_intake.validate_intake(
            db, current.org_id, part, recv, rline.serials if rline else None, seen_serials)

    if data.shipment_freight is None and not await can_see_costs(db, current):
        asked = await _asked_freight(db, current.org_id, po.id, po_lines)      # no box for it on their screen
        if asked:
            data.shipment_freight, data.shipment_freight_to_cost = asked["amount"], bool(asked.get("to_cost"))
    await _guard_delivery(db, current, po, po_lines, data)

    # ── 144ar per-shipment freight: spread this delivery's freight across only the units
    #    received now (by the same alloc_basis), folded into their landed cost when opted in. ──
    ship_total = q2(float(data.shipment_freight or 0))
    ship_capitalise = ship_total > 0 and data.shipment_freight_to_cost and bool(plan)
    ship_pu = (_freight_per_unit([pl for pl, _, _, _ in plan], ship_total, basis, weights,
                                 qty_of=lambda pl: next(r for p, r, _, _ in plan if p.id == pl.id), costs=known_costs)
               if ship_capitalise else {})

    # B6 #4: snapshot each product's known cost BEFORE any line is posted. A blank line falls back to
    # this, so its cost can't depend on the order lines are received in — posting an earlier line for
    # the same product shifts its moving average, which a later blank line would otherwise read.
    cost_snapshot = {}
    for pl, recv, part, rline in plan:
        if part.id not in cost_snapshot:
            cost_snapshot[part.id] = cost_or_blank(part)

    received_any = False
    received_cost_now = 0.0
    can_cost = await can_see_costs(db, current)   # a no-price role can't set a cost, so word it for them
    freight_added_now = 0.0   # 144ap — PO-level freight capitalised into units received in this call
    ship_freight_now = 0.0    # 144ar — per-shipment freight capitalised in this call
    for pl, recv, part, rline in plan:
        line_bin = (rline.bin_id if rline and rline.bin_id else data.bin_id)
        pl.qty_received = (pl.qty_received or 0) + recv
        # The PO line's price is what we pay — an explicit 0 (a free line) is 0, not the catalog cost.
        # Blocker B-01: a line with no price at all must never book at 0 — fall back to the product's
        # last known cost (with a warning), or refuse when there's nothing to fall back on.
        if pl.unit_cost is not None:
            unit_cost = pl.unit_cost
        else:
            last = cost_snapshot.get(part.id)
            if not last:
                if not can_cost:
                    # They have no cost box (and see "—"), so "enter 0 on purpose" is impossible for
                    # them — point them at someone who can price it, as Scan to stock does.
                    raise HTTPException(422, f"No price set for “{part.name}” yet, so it can't be received. "
                                             "Ask someone who can set prices to add one first.")
                raise HTTPException(422, f"Enter a cost for “{part.name}” on this purchase order: it "
                                         "has no earlier cost to fall back on. For a free line, enter 0 "
                                         "on purpose.")
            unit_cost = float(last)
            # B5: amount in a redactable field, not in the message (see the note on the adjust path).
            db.info.setdefault(serial_intake.WARNINGS_KEY, []).append(
                {"reason": "cost_defaulted", "product": part.name, "avg_cost": unit_cost,
                 "message": f"No cost on the purchase order line for “{part.name}”, so its last known "
                            "cost was used."})
        if allocate_freight:
            fpu = po_freight_pu.get(pl.id, 0.0)
            unit_cost = q4(unit_cost + fpu)
            freight_added_now += fpu * recv
        if ship_capitalise:
            spu = ship_pu.get(pl.id, 0.0)
            unit_cost = q4(unit_cost + spu)
            ship_freight_now += spu * recv
        received_cost_now += recv * unit_cost
        received_any = True
        if not stock_rows.is_tracked(part):      # received and paid for, but it has no quantity to add to
            continue
        # Single source of truth: global WAC + StockMovement + FIFO batch + serials.
        from backend.services import inventory_alerts as _alerts
        before_oh = await _alerts.global_on_hand(db, part.id)
        made: dict = {}
        await stock_posting.apply_receipt_line(
            db, org_id=current.org_id, part=part, location_id=po.location_id,
            qty=recv, unit_cost=unit_cost, created_by_id=current.id,
            ref_type="po", ref_id=po_id, bin_id=line_bin, supplier_id=po.supplier_id,
            serials=checked_serials.get(pl.id) or None, create_batch=True,
            cost_known=pl.unit_cost is not None, out=made)
        # 144bo: reset low-stock dedupe + notify any job that was waiting on this part.
        after_oh = await _alerts.global_on_hand(db, part.id)
        await _alerts.on_received(db, current.org_id, part, before_oh, after_oh)
        # ── Reserve-on-receive (P1-D): goods a work order was waiting on stay earmarked
        #    for it instead of landing as free stock. Orderry reserves incoming goods too;
        #    we go further by keeping the exact cost layer as well. ──
        from backend.services.po_links import apply_receipt_to_orders
        to_reserve = recv - await apply_receipt_to_orders(
            db, current.org_id, po, pl, recv, bin_id=made["batch"].bin_id)
        if pl.reserved_order_id and to_reserve > 0:
            from backend.models import StockReservation
            await stock_rows.reserve(db, pl.part_id, po.location_id, to_reserve,   # ii144a: on the location
                                     ref_type="po", ref_id=po.id)
            db.add(StockReservation(org_id=current.org_id, part_id=pl.part_id,
                                    location_id=po.location_id, order_id=pl.reserved_order_id,
                                    qty=to_reserve, released=False))
    if received_any:
        fully = all((pl.qty_received or 0) >= pl.qty_ordered for pl in po_lines)
        po.status = "received" if fully else "partial"
        from backend.services.po_links import notify_po_change, writes_off_automatically
        arrived = "all parts arrived" if fully else "some parts arrived"
        if not await writes_off_automatically(db, current.org_id):
            arrived += ", ready to write off on the job"
        await notify_po_change(db, current.org_id, po, arrived, actor_id=current.id)
        po.received_at = now_utc()
        po.received_cost = (po.received_cost or 0) + received_cost_now
        po.freight_capitalised = q2((po.freight_capitalised or 0) + freight_added_now)
        po.shipment_freight = q2((po.shipment_freight or 0) + ship_freight_now)
        # 144ar — auto-advance the manual workflow stage to Received on a full receipt, unless
        # the buyer has already parked it at a *later or terminal* stage (closed/cancelled). The
        # receipt state (`status`) is the source of truth; this just keeps the human label honest
        # without stomping a deliberate manual choice.
        if fully and (po.workflow_status or "") not in ("po_received", "po_closed", "po_cancelled"):
            po.workflow_status = await _resolve_received_workflow(db, current.org_id)
        elif not fully and (po.workflow_status or "po_draft") in ("po_draft", "po_ordered"):
            # W3-D: a part receipt says so (older pipelines without that stage show Ordered)
            po.workflow_status = (await _resolve_received_workflow(db, current.org_id, "po_partial")
                                  or await _resolve_received_workflow(db, current.org_id, "po_ordered")
                                  or po.workflow_status)
        # Buy-on-credit: increment the supplier's outstanding balance by what we received
        if po.on_credit and received_cost_now > 0:
            sup = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
            if sup:
                # 144ax: one write-path, one quantization — fixes the old drift where the column
                # took the raw float while the ledger took q2(received_cost_now).
                from backend.services.ledger import adjust_supplier_ap
                await adjust_supplier_ap(db, current.org_id, sup, received_cost_now, entry_type="posting",
                                         note=f"PO {po.po_number} received", ref_type="po",
                                         ref_id=po.id, created_by_id=current.id)
        # Build 144al — charges the supplier bills us for (shipping/transit/custom). When
        # NOT capitalised into item cost, they're still money we owe, so post them to the
        # supplier balance once the PO is fully received (freight already sits in unit cost
        # when charges_to_cost is on, so we skip it there to avoid double-counting).
        if fully and po.on_credit and po_charges_total > 0 and not po.charges_to_cost:
            sup = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
            if sup:
                from backend.services.ledger import adjust_supplier_ap
                await adjust_supplier_ap(db, current.org_id, sup, po_charges_total, entry_type="posting",
                                         note=f"PO {po.po_number} charges (shipping/transit)",
                                         ref_type="po", ref_id=po.id, created_by_id=current.id)
        if ship_total > 0 and not ship_capitalise:      # in no cost: the log is where the PO's spend finds it
            from backend.services.audit import record as _audit
            await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.delivery_freight",
                         entity_type="purchase_order", entity_id=po.id,
                         diff={"po_number": po.po_number, "amount": ship_total})
        # 144ar — per-shipment freight billed on credit but NOT capitalised is still money owed:
        # post it now. (When capitalised it's already inside received_cost_now above.)
        if po.on_credit and ship_total > 0 and not data.shipment_freight_to_cost:
            sup = (await db.execute(select(Supplier).where(Supplier.id == po.supplier_id))).scalar_one_or_none()
            if sup:
                from backend.services.ledger import adjust_supplier_ap
                await adjust_supplier_ap(db, current.org_id, sup, ship_total, entry_type="posting",
                                         note=f"PO {po.po_number} shipment freight",
                                         ref_type="po", ref_id=po.id, created_by_id=current.id)
    warnings = serial_intake.take_warnings(db)      # IMEI check digits that look wrong (QA wave 3)
    await db.commit()
    return {"ok": True, "status": po.status, "received_cost": received_cost_now,
            "workflow_status": po.workflow_status, "warnings": warnings}


@router.get("/parts/{part_id}/purchase-orders")
async def part_pos(
    part_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """POs this part is on (excluding closed) — shown in the product dialog."""
    from backend.services.owned import get_owned_or_404
    await get_owned_or_404(db, Part, part_id, current.org_id, "product")
    rows = (await db.execute(
        select(PurchaseOrder, POLine).join(POLine, POLine.po_id == PurchaseOrder.id)
        .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)   # POs are scoped via their supplier
        .where(POLine.part_id == part_id, Supplier.org_id == current.org_id,
               PurchaseOrder.status != "closed",
               *(await stock_places.places_for(db, current)).conds(PurchaseOrder.location_id))
    )).all()
    return {"items": [{"id": po.id, "po_number": po.po_number, "status": po.status,
                       "qty_ordered": pl.qty_ordered, "qty_received": pl.qty_received,
                       "expected_at": po.expected_at.isoformat() if po.expected_at else None}
                      for po, pl in rows]}


_PO_OPEN_SKIP = ("received", "cancelled", "canceled", "grouped")


async def _reorder_context(db, org_id: str, in_scope):
    """P3-10: what the reorder list needs beyond stock, for the places `in_scope(location_id)`
    accepts: the live jobs waiting for each part (their pending stock — added without a
    deduction), and what's still to come on open purchase orders (drafts included, so a part
    already on a draft isn't suggested twice)."""
    from backend.models import Order, OrderLine
    from backend.services.po_links import _closed_keys
    closed = await _closed_keys(db, org_id)
    waiting: dict = {}          # part_id -> {"qty": n, "jobs": {order_id: {...}}}
    rows = (await db.execute(
        select(OrderLine.ref_id, OrderLine.pending_stock, Order.id, Order.order_number,
               Order.location_id, Order.status, Order.created_at)
        .join(Order, OrderLine.order_id == Order.id)
        .where(Order.org_id == org_id, OrderLine.kind == "product", OrderLine.ref_id.is_not(None),
               OrderLine.pending_stock > 0, Order.is_estimate == False,  # noqa: E712
               Order.archived == False)                                    # noqa: E712
        .order_by(Order.created_at, Order.id))).all()
    for pid, pend, oid, num, loc, status, _ in rows:
        if (status or "") in closed or not in_scope(loc):
            continue
        w = waiting.setdefault(pid, {"qty": 0.0, "jobs": {}})
        w["qty"] += float(pend or 0)
        j = w["jobs"].setdefault(oid, {"id": oid, "order_number": num, "qty": 0.0})
        j["qty"] += float(pend or 0)
    on_order: dict = {}         # part_id -> outstanding qty
    drafts: dict = {}           # part_id -> [{"id", "po_number"}]
    po_rows = (await db.execute(
        select(PurchaseOrder.id, PurchaseOrder.po_number, PurchaseOrder.status, PurchaseOrder.location_id,
               POLine.part_id, POLine.qty_ordered, POLine.qty_received)
        .join(POLine, POLine.po_id == PurchaseOrder.id)
        .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
        .where(Supplier.org_id == org_id, PurchaseOrder.status.notin_(_PO_OPEN_SKIP))
        .order_by(PurchaseOrder.po_number))).all()
    for po_id, po_no, st, loc, pid, qo, qr in po_rows:
        if not in_scope(loc):
            continue
        out = float(qo or 0) - float(qr or 0)
        if out > 0:
            on_order[pid] = on_order.get(pid, 0.0) + out
        if (st or "").lower() == "draft":
            ds = drafts.setdefault(pid, [])
            if all(d["id"] != po_id for d in ds):
                ds.append({"id": po_id, "po_number": po_no})
    return waiting, on_order, drafts


def _held_here(org_id: str, places, location_id: Optional[str] = None):
    """{part, on hand, held for jobs} over the places a person works with, as a subquery."""
    L = StockLevel
    q = select(L.part_id, func.sum(L.qty_available).label("qty"), func.sum(L.qty_reserved).label("reserved")).where(
        L.org_id == org_id, *places.stock(L.location_id, L.warehouse_id))
    if location_id:
        q = q.where(L.location_id == location_id)
    return q.group_by(L.part_id).subquery()


def _slim_parts(org_id: str):
    """The shop's products that are counted, with only what buying needs (no photo, no description)."""
    return select(Part).where(Part.org_id == org_id, Part.active == True, stock_rows.TRACKED).options(  # noqa: E712
        load_only(Part.name, Part.sku, Part.min_stock, Part.uom, Part.default_supplier_id, Part.avg_cost,
                  Part.cost_price, Part.track_inventory))


@router.get("/reorder-list")
async def reorder_list(
    location_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Parts at or below min stock — the suggested reorder list.

    F19: buying is "Manage inventory" (as create-pos and the digest), and the stock counted is
    only what this person reaches (services/warehouses.reach); `?location_id=` narrows it to one
    branch they reach (403 otherwise).

    P3-10: it also counts what waiting jobs need (their pending stock) and nets off what's still
    to come on open purchase orders, so each row says what to buy and why: `reasons` holds "jobs"
    and/or "low", `waiting_jobs` names the jobs, `open_drafts` the drafts already holding the part.
    Unit cost only for people who may see the purchase price."""
    places = await stock_places.places_for(db, current)
    if location_id:
        await require_location(db, current.org_id, location_id)
        await stock_places.require(db, current, location_id)

    def in_scope(loc):
        return loc == location_id if location_id else places.sees(loc)

    waiting, on_order, drafts = await _reorder_context(db, current.org_id, in_scope)
    show_cost = await can_see_costs(db, current)
    sup_names = {s.id: s.name for s in (await db.execute(
        select(Supplier).where(Supplier.org_id == current.org_id))).scalars().all()}
    # only the products at or under their minimum, and the ones jobs wait for, leave the database
    held = _held_here(current.org_id, places, location_id)
    shelf = func.coalesce(held.c.qty, 0)
    parts = (await db.execute(_slim_parts(current.org_id).add_columns(shelf).outerjoin(held, held.c.part_id == Part.id)
                              .where(or_(shelf <= func.coalesce(Part.min_stock, 0), Part.id.in_(list(waiting))))
                              .order_by(Part.name, Part.id))).all()
    out = []
    for p, avail in parts:
        avail = float(avail)
        w = waiting.get(p.id)
        wq = q2(w["qty"]) if w else 0
        mn = p.min_stock or 0
        free = avail - wq                      # what's left on the shelf once the jobs get theirs
        if free > mn:
            continue
        if wq > 0 and mn == 0 and free >= 0:
            continue                           # no minimum, and the shelf already covers the jobs
        # "low" is the old reason (at or below the minimum); a part with no minimum that's only
        # short because jobs wait for it is just "jobs"
        reasons = (["jobs"] if wq > 0 else []) + (["low"] if wq == 0 or mn > 0 else [])
        gross = max(mn * 2 - free, 1)          # back to 2x min, after the jobs (as before when none wait)
        coming = q2(on_order.get(p.id, 0))
        buy = max(gross - coming, 0)
        if buy > 0:
            buy = stock_rows.order_qty(p, buy)
        row = {"id": p.id, "name": p.name, "sku": p.sku, "available": avail,
               "min_stock": p.min_stock, "suggested_qty": buy,
               "reasons": reasons,
               "waiting_qty": wq,
               "waiting_jobs": [{"id": j["id"], "order_number": j["order_number"], "qty": q2(j["qty"])}
                                for j in (w["jobs"].values() if w else [])],
               "on_order": coming, "open_drafts": drafts.get(p.id, []),
               "supplier_id": p.default_supplier_id,
               "supplier_name": sup_names.get(p.default_supplier_id) if p.default_supplier_id else None}
        if show_cost:
            cost = p.avg_cost or p.cost_price or 0
            row["unit_cost"] = q2(cost)
            row["est_cost"] = q2(buy * cost)
        out.append(row)
    # jobs first (a customer is waiting), then the rest as before
    out.sort(key=lambda i: 0 if i["waiting_qty"] > 0 else 1)
    return {"items": out}


class ReorderDraftItem(BaseModel):
    part_id: str
    qty: Qty
    supplier_id: Optional[str] = None     # for a part with no default supplier: the one the user picked


class ReorderDraftIn(BaseModel):
    location_id: str
    items: list[ReorderDraftItem] = Field(min_length=1, max_length=500)


@router.post("/reorder-list/draft-pos", status_code=201)
async def reorder_list_draft_pos(
    data: ReorderDraftIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """P3-10 "Make draft purchase order": the chosen reorder-list lines for ONE branch become
    DRAFT purchase orders, one per supplier. Never sent, emailed or submitted (owner decision D23):
    a person does that from the PO. A part already on an open draft at the branch is skipped and
    named (running it again adds nothing); a part with no supplier (none picked, no default) is
    listed back for the user to pick one. What a waiting job needs is earmarked for that job
    (POLine.reserved_order_id), so it goes to the job when it arrives.

    Needs "Manage inventory" (the list) and "Create purchase orders"; the branch must be one the
    person reaches. A double click, a second tab or a retry can't make a second draft: the same
    Idempotency-Key gets the first answer, and the "already on a draft" check runs under a lock per
    shop and branch (Postgres advisory lock; SQLite has one writer anyway)."""
    from backend.services.auth import has_perm, permission_refused
    from backend.services.idempotency import run_once
    if not await has_perm(db, current, "can_create_purchase_orders"):
        raise permission_refused("can_create_purchase_orders")
    loc_id = data.location_id
    await require_location(db, current.org_id, loc_id)
    await stock_places.require(db, current, loc_id)
    return await run_once(db, current.org_id, request, "inventory.reorder_drafts",
                          data.model_dump(mode="json"), lambda: _make_reorder_drafts(data, db, current))


async def _make_reorder_drafts(data: ReorderDraftIn, db, current) -> dict:
    from sqlalchemy import text as _text

    from backend.services.audit import record as _audit
    loc_id = data.location_id
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(_text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                         {"k": f"reorder-drafts:{current.org_id}:{loc_id}"})

    part_ids = {i.part_id for i in data.items}
    parts = {p.id: p for p in (await db.execute(select(Part).where(
        Part.id.in_(part_ids), Part.org_id == current.org_id).options(defer(Part.image_data)))).scalars().all()}
    if len(parts) != len(part_ids):
        raise HTTPException(404, "One or more products don't belong to your company")
    sups = {s.id: s for s in (await db.execute(select(Supplier).where(
        Supplier.org_id == current.org_id))).scalars().all()}
    for i in data.items:
        if i.supplier_id and i.supplier_id not in sups:
            raise HTTPException(404, "That supplier doesn't exist any more. Pick another.")

    waiting, on_order, drafts = await _reorder_context(db, current.org_id, lambda loc: loc == loc_id)
    # what open POs at the branch already hold for each job, so a job isn't covered twice: a line
    # earmarked for it, or a line on a PO raised from it (the same two links po_links follows)
    earmarked: dict = {}
    for rid, src, pid, qo, qr in (await db.execute(
            select(POLine.reserved_order_id, PurchaseOrder.source_order_id, POLine.part_id,
                   POLine.qty_ordered, POLine.qty_received)
            .join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
            .where(PurchaseOrder.org_id == current.org_id, PurchaseOrder.location_id == loc_id,
                   PurchaseOrder.status.notin_(_PO_OPEN_SKIP),
                   or_(POLine.reserved_order_id.is_not(None), PurchaseOrder.source_order_id.is_not(None))))).all():
        oid = rid or src
        earmarked[(oid, pid)] = earmarked.get((oid, pid), 0.0) + max(float(qo or 0) - float(qr or 0), 0)

    by_sup: dict = {}
    needs_supplier, already = [], []
    seen = set()
    for i in data.items:
        if i.part_id in seen or i.qty <= 0:
            continue
        seen.add(i.part_id)
        p = parts[i.part_id]
        if not stock_rows.is_tracked(p):        # switched off since the list was opened: never low
            continue
        stock_rows.check_whole(p, i.qty)        # no 0.5 of a product counted in whole items
        if drafts.get(p.id):
            already.append({"part_id": p.id, "name": p.name, "po_number": drafts[p.id][0]["po_number"],
                            "po_id": drafts[p.id][0]["id"]})
            continue
        sup_id = i.supplier_id or p.default_supplier_id
        if not sup_id or sup_id not in sups:
            needs_supplier.append({"part_id": p.id, "name": p.name})
            continue
        by_sup.setdefault(sup_id, []).append((p, float(i.qty)))

    created = []
    await stock_rows.tracked_ids(db, [p.id for items in by_sup.values() for p, _q in items], moves=False)
    for sup_id, items in by_sup.items():
        po = PurchaseOrder(supplier_id=sup_id, location_id=loc_id, org_id=current.org_id,
                           po_number=await next_number(db, current.org_id, "po"),
                           status="draft", workflow_status="po_draft", total=0, on_credit=True)
        db.add(po)
        await db.flush()
        total, nlines = 0.0, 0
        for p, qty in items:
            # B6: a product we price ourselves books at its known cost or, if never priced, BLANK —
            # never 0 — so a reorder-list draft can't be received free (the average is used on receipt).
            cost = cost_or_blank(p)
            left = qty
            for j in (waiting.get(p.id, {}).get("jobs") or {}).values():
                if left <= 0:
                    break
                need = j["qty"] - earmarked.get((j["id"], p.id), 0.0)
                take = min(need, left)
                if take > 0:
                    db.add(POLine(po_id=po.id, part_id=p.id, qty_ordered=take, unit_cost=cost,
                                  reserved_order_id=j["id"]))
                    left -= take
                    nlines += 1
            if left > 0:
                db.add(POLine(po_id=po.id, part_id=p.id, qty_ordered=left, unit_cost=cost))
                nlines += 1
            total += qty * (cost or 0)   # a blank (never-priced) line counts as 0 in the order total
        po.total = q2(total)
        created.append({"po_id": po.id, "po_number": po.po_number, "supplier_id": sup_id,
                        "supplier_name": sups[sup_id].name, "lines": len(items), "total": q2(total)})
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.create",
                     entity_type="purchase_order", entity_id=po.id,
                     diff={"po_number": po.po_number, "from": "reorder_list", "status": "draft"})
    await db.commit()
    if not await can_see_costs(db, current):
        for c in created:
            c.pop("total", None)
    return {"ok": True, "created": created, "po_count": len(created),
            "needs_supplier": needs_supplier, "already_on_draft": already}


@router.get("/purchasing/cockpit")
async def purchasing_cockpit(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """144aq — the Purchasing Cockpit: an action worklist, not a board. Surfaces only what needs
    the buyer right now, each row one click from a fix. Read-only aggregation over data we already
    hold, so it's cheap and always truthful. Beats a Kanban (which only shows *where* a PO sits)
    and beats Orderry/ShopMonkey's filterable list by being exception-driven."""
    from datetime import timedelta
    from backend.services.dates import shop_today
    today = await shop_today(db, current.org_id)     # an expected date is a day: due today isn't late
    soon = today + timedelta(days=7)
    OPEN = ("ordered", "partial")

    places = await stock_places.places_for(db, current)
    # an order that is finished, billed and costed needs nobody: it stays in the database
    arrived = select(POLine.po_id).where(POLine.qty_received > 0)
    pos = (await db.execute(select(PurchaseOrder)
           .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
           .where(Supplier.org_id == current.org_id,
                  or_(PurchaseOrder.status.in_(OPEN),
                      and_(PurchaseOrder.id.in_(arrived),
                           or_(PurchaseOrder.supplier_invoice_total.is_(None), PurchaseOrder.charges_to_cost == True))),  # noqa: E712
                  *places.conds(PurchaseOrder.location_id))
           .order_by(PurchaseOrder.created_at, PurchaseOrder.id))).scalars().all()
    sup_names = await names_by_id(db, Supplier.id, Supplier.name, [p.supplier_id for p in pos],
                                  org_col=Supplier.org_id, org_id=current.org_id)
    lines_by_po: dict[str, list] = {}
    for l in (await db.execute(select(POLine).where(POLine.po_id.in_([p.id for p in pos]))) ).scalars().all() if pos else []:
        lines_by_po.setdefault(l.po_id, []).append(l)
    # weights for any weight-basis POs (one query, reused across the loop)
    _wids = {l.part_id for ls in lines_by_po.values() for l in ls}
    all_weights = {pid: (w or 0) for pid, w in (await db.execute(
        select(Part.id, Part.weight).where(Part.id.in_(_wids)))).all()} if _wids else {}
    all_costs = await _po_known_costs(db, [l for ls in lines_by_po.values() for l in ls])

    overdue, arriving, awaiting_invoice, recost_needed = [], [], [], []
    for po in pos:
        st = (po.status or "").lower()
        lines = lines_by_po.get(po.id, [])
        outstanding = sum(max((l.qty_ordered or 0) - (l.qty_received or 0), 0) for l in lines)
        received_any = any((l.qty_received or 0) > 0 for l in lines)
        row = {"po_id": po.id, "po_number": po.po_number, "supplier": sup_names.get(po.supplier_id, "—"),
               "status": po.status, "workflow_status": po.workflow_status,
               "expected_at": po.expected_at.isoformat() if po.expected_at else None,
               "total": po.total, "outstanding": outstanding}
        due = po.expected_at.date() if po.expected_at else None
        if st in OPEN and outstanding > 0 and due and due < today:
            overdue.append({**row, "days_late": (today - due).days})
        elif st in OPEN and outstanding > 0 and due and due <= soon:
            arriving.append(row)
        if received_any and po.status != "cancelled" and (po.supplier_invoice_total is None):
            awaiting_invoice.append(row)
        # recost gap: charges capitalised but a freight delta hasn't hit received stock (144ar: honour alloc_basis)
        if po.charges_to_cost and received_any:
            ctot = _po_charges_total(po)
            if ctot > 0:
                b = po.alloc_basis if po.alloc_basis in _ALLOC_BASES else "value"
                pu = _freight_per_unit(lines, ctot, b, all_weights, costs=all_costs)
                target = sum(pu.get(l.id, 0.0) * (l.qty_received or 0) for l in lines)
                if q2(target - (po.freight_capitalised or 0)) >= 0.01:
                    recost_needed.append({**row, "freight_gap": q2(target - (po.freight_capitalised or 0))})

    # below minimum, and not already covered by an open PO
    on_order_parts = {l.part_id for po in pos if (po.status or "").lower() in OPEN for l in lines_by_po.get(po.id, [])
                      if (l.qty_ordered or 0) > (l.qty_received or 0)}
    held = _held_here(current.org_id, places)
    shelf = func.coalesce(held.c.qty, 0)
    parts = (await db.execute(_slim_parts(current.org_id).add_columns(shelf).outerjoin(held, held.c.part_id == Part.id)
                              .where(Part.min_stock > 0, shelf <= Part.min_stock).order_by(Part.name, Part.id))).all()
    below_min = []
    for p, avail in parts:
        avail = float(avail)
        if p.id not in on_order_parts:
            below_min.append({"id": p.id, "name": p.name, "sku": p.sku, "available": avail,
                              "min_stock": p.min_stock, "suggested_qty": max((p.min_stock or 0) * 2 - avail, 1)})

    from backend.services.redact import can_see_supplier_money
    balances = [{"id": s.id, "name": s.name, "client_id": s.client_id, "balance": float(s.balance or 0)}
                for s in (await db.execute(select(Supplier).where(
                    Supplier.org_id == current.org_id, Supplier.balance != 0))).scalars().all()] \
        if await can_see_supplier_money(db, current) else []
    balances.sort(key=lambda b: b["balance"], reverse=True)

    buckets = {
        "overdue": sorted(overdue, key=lambda r: -r["days_late"]),
        "arriving": sorted(arriving, key=lambda r: r["expected_at"] or ""),
        "recost_needed": recost_needed,
        "awaiting_invoice": awaiting_invoice,
        "below_min": below_min[:50],
        "supplier_balances": balances[:50],
    }
    return {"buckets": buckets, "counts": {k: len(v) for k, v in buckets.items()}}


async def _forecast_suggestions(db, org_id: str, places=None):
    """Velocity-based reorder suggestions as structured rows (with ids), so the
    forecast can turn into real POs. Mirrors the reorder_forecast report's math.
    `places` (services/stock_places; None = everywhere) limits the use, stock and incoming
    POs counted to the places one person works with (F19)."""
    places = places or stock_places.Places(None, None)
    WINDOW, COVER = 28, 14
    since = now_utc() - timedelta(days=WINDOW)
    vq = (select(StockMovement.part_id, func.sum(func.abs(StockMovement.qty)))
          .join(Part, StockMovement.part_id == Part.id)
          .where(Part.org_id == org_id, StockMovement.movement_type == "use",
                 StockMovement.created_at >= since,
                 *places.stock(StockMovement.location_id, StockMovement.warehouse_id)))
    vel = {pid: float(q or 0) for pid, q in (await db.execute(vq.group_by(StockMovement.part_id))).all()}
    due = func.coalesce(POLine.qty_ordered, 0) - func.coalesce(POLine.qty_received, 0)
    incoming = {pid: float(n) for pid, n in (await db.execute(
        select(POLine.part_id, func.sum(due)).join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
        .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
        .where(Supplier.org_id == org_id, PurchaseOrder.status.notin_(_PO_OPEN_SKIP), due > 0,
               *places.conds(PurchaseOrder.location_id)).group_by(POLine.part_id))).all()}
    sups = (await db.execute(select(Supplier.id, Supplier.name, Supplier.lead_days).where(
        Supplier.org_id == org_id))).all()
    sup_names, sup_lead = {s.id: s.name for s in sups}, {s.id: (s.lead_days or 0) for s in sups}
    # a product nobody used in the window can't run out by this math: only the used ones are read
    held = _held_here(org_id, places)
    used = vq.with_only_columns(StockMovement.part_id)
    parts = (await db.execute(_slim_parts(org_id).add_columns(func.coalesce(held.c.qty, 0), func.coalesce(held.c.reserved, 0))
                              .outerjoin(held, held.c.part_id == Part.id).where(Part.id.in_(used))
                              .order_by(Part.name, Part.id))).all()
    out = []
    for p, avail, res in parts:
        daily = vel.get(p.id, 0) / WINDOW
        if daily <= 0:
            continue
        free = float(avail) - float(res)
        lead = sup_lead.get(p.default_supplier_id, 0)
        suggest = daily * (lead + COVER) - free - incoming.get(p.id, 0)
        if suggest <= 0:
            continue
        suggest = stock_rows.order_qty(p, suggest)     # W3-D: whole items for a pcs product
        cost = p.avg_cost or p.cost_price or 0
        out.append({
            "part_id": p.id, "name": p.name, "sku": p.sku,
            "supplier_id": p.default_supplier_id,
            "supplier_name": sup_names.get(p.default_supplier_id) if p.default_supplier_id else None,
            "free": q2(free), "daily_use": q2(daily),
            "days_left": round(free / daily, 1) if daily else None,
            "lead_days": lead, "on_order": q2(incoming.get(p.id, 0)),
            "suggest_qty": suggest, "unit_cost": q2(cost),
            "est_cost": q2(suggest * cost),
        })
    out.sort(key=lambda r: (r["days_left"] if r["days_left"] is not None else 1e9))
    return out


@router.get("/reorder-forecast")
async def reorder_forecast(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Structured velocity reorder suggestions (with part/supplier ids) for the
    'create PO from forecast' flow.

    F19: "Manage inventory" only, counted over the places this person reaches, and the unit and
    estimated cost only for people who may see the purchase price (as the product export)."""
    items = await _forecast_suggestions(db, current.org_id, await stock_places.places_for(db, current))
    if not await can_see_costs(db, current):
        for i in items:
            i.pop("unit_cost", None)
            i.pop("est_cost", None)
    return {"items": items}


class ForecastPOItem(BaseModel):
    part_id: str
    qty: Qty


class ForecastPOIn(BaseModel):
    # Optional subset; when omitted, every current suggestion is ordered.
    items: Optional[list[ForecastPOItem]] = None
    location_id: Optional[str] = None


@router.post("/reorder-forecast/create-pos", status_code=201)
async def create_pos_from_forecast(
    data: ForecastPOIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """A retry with the same Idempotency-Key gets the first answer back, not a second set of drafts."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "inventory.forecast_pos", data,
                          lambda: _create_forecast_pos(data, db, current))


async def _create_forecast_pos(data: ForecastPOIn, db: AsyncSession, current: Employee):
    """One click: turn the reorder forecast into draft POs, grouped by each product's
    default supplier. Parts with no default supplier are skipped and reported back.
    POs are created as 'draft' so they're reviewed before sending."""
    from backend.models import Location
    if data.location_id:
        await require_location(db, current.org_id, data.location_id)
        await stock_places.require(db, current, data.location_id)
    sugg = {s["part_id"]: s for s in await _forecast_suggestions(
        db, current.org_id, await stock_places.places_for(db, current))}
    if data.items:
        chosen = [(i.part_id, i.qty) for i in data.items if i.part_id in sugg]
    else:
        chosen = [(s["part_id"], s["suggest_qty"]) for s in sugg.values()]
    loc_id = data.location_id
    if not loc_id:
        places = await stock_places.places_for(db, current)
        loc_id = (await db.execute(select(Location.id).where(
            Location.org_id == current.org_id, *places.conds(Location.id))
            .order_by(Location.created_at, Location.id))).scalars().first()
    if not loc_id:
        raise HTTPException(422, "No location to raise the purchase order against")
    # group by supplier
    by_sup: dict = {}
    skipped = []
    for pid, qty in chosen:
        if qty <= 0:
            continue
        s = sugg[pid]
        if not s["supplier_id"]:
            skipped.append(s["name"])
            continue
        by_sup.setdefault(s["supplier_id"], []).append((pid, qty, s["unit_cost"]))
    created = []
    await stock_rows.tracked_ids(db, [pid for lines in by_sup.values() for pid, _q, _c in lines], moves=False)
    for sup_id, lines in by_sup.items():
        total = sum(q * (c or 0) for _, q, c in lines)
        po = PurchaseOrder(supplier_id=sup_id, location_id=loc_id,
                           org_id=current.org_id, po_number=await next_number(db, current.org_id, "po"),
                           status="draft", workflow_status="po_draft", total=total, on_credit=True)
        db.add(po)
        await db.flush()
        for pid, q, c in lines:
            # B6: a product with no known cost (suggested 0) becomes a BLANK line, never a 0 one, so
            # an auto-reorder draft is not received as free — the average is used on receipt instead.
            db.add(POLine(po_id=po.id, part_id=pid, qty_ordered=q, unit_cost=cost_or_blank(c)))
        created.append({"po_id": po.id, "po_number": po.po_number,
                        "supplier_id": sup_id, "lines": len(lines), "total": q2(total)})
    await db.commit()
    return {"ok": True, "created": created, "po_count": len(created), "skipped_no_supplier": skipped}


@router.post("/reorder-digest")
async def reorder_digest(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Push a weekly 'what to reorder' digest to inventory managers' notification feed.
    Intended to be called on a schedule (e.g. weekly), like /automations/sweep. No-op
    when nothing is forecast to run out."""
    from backend.models import Organisation, Role
    from backend.services import push
    items = await _forecast_suggestions(db, current.org_id)
    if not items:
        return {"sent": 0, "items": 0}
    total = q2(sum(i["est_cost"] for i in items))
    top = ", ".join(f"{i['name']} ({i['days_left']}d)" for i in items[:3] if i["days_left"] is not None)
    title = f"{len(items)} product{'' if len(items) == 1 else 's'} to reorder (~{total})"
    body = f"Soonest to run out: {top}." if top else "Review the reorder forecast in Inventory."
    # recipients: owners (no role) + roles that aren't explicitly denied inventory
    from backend.services.permissions import role_allows as _ra
    roles = {r.id: r for r in (await db.execute(
        select(Role).where(Role.org_id == current.org_id))).scalars().all()}
    emps = (await db.execute(select(Employee).where(
        Employee.org_id == current.org_id, Employee.active == True))).scalars().all()  # noqa: E712
    owner_id = (await db.execute(select(Organisation.owner_id).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    sent = 0
    for e in emps:
        if not e.role_id and e.id != owner_id:
            continue          # no role isn't the owner (launch B10)
        if e.role_id and (e.role_id not in roles or not _ra(roles[e.role_id], "can_manage_inventory")):
            continue
        n = await push.notify(db, org_id=current.org_id, employee_id=e.id,
                              kind="inventory.reorder", title=title, body=body,
                              deep_link="/inventory", commit=False)
        if n:
            sent += 1
    await db.commit()
    return {"sent": sent, "items": len(items), "est_cost": total}


@router.get("/suppliers")
async def list_suppliers(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(select(Supplier).where(Supplier.org_id == current.org_id))).scalars().all()
    from backend.services.redact import can_see_supplier_money
    show_bal = await can_see_supplier_money(db, current)
    return {"items": [{"id": s.id, "name": s.name, "phone": s.phone, "email": s.email,
                       **({"balance": s.balance} if show_bal else {}), "currency": s.currency} for s in rows]}


@router.get("/movements")
async def list_movements(
    kind: str = "posting",   # posting (receive/adjust) | writeoff
    search: Optional[str] = Query(None, max_length=200),
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Global stock movement log, grouped for Orderry's Postings / Write-offs tabs.
    Postings = stock coming in (receive/adjust); Write-offs = stock going out manually."""
    from backend.models import Location
    types = ["writeoff"] if kind == "writeoff" else ["receive", "adjust", "posting_undone"]
    from backend.models import Posting
    places = await stock_places.places_for(db, current)
    q = (select(StockMovement).join(Part, StockMovement.part_id == Part.id)
         .where(Part.org_id == current.org_id, StockMovement.movement_type.in_(types),
                *places.stock(StockMovement.location_id, StockMovement.warehouse_id)))
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(Part.name.ilike(like), Part.sku.ilike(like),
                        StockMovement.location_id.in_(select(Location.id).where(
                            Location.org_id == current.org_id, Location.name.ilike(like))),
                        StockMovement.ref_id.in_(select(Posting.id).where(
                            Posting.org_id == current.org_id, Posting.number.ilike(like)))))
    total = (await db.execute(select(func.count()).select_from(q.with_only_columns(StockMovement.id).subquery()))).scalar()
    rows = (await db.execute(q.order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
                             .offset(skip).limit(_paging.clamp(limit)))).scalars().all()
    parts = await names_by_id(db, Part.id, Part.name, [m.part_id for m in rows],
                              org_col=Part.org_id, org_id=current.org_id)
    numbers = await names_by_id(db, Posting.id, Posting.number, [m.ref_id for m in rows if m.ref_type == "posting" and m.ref_id],
                                org_col=Posting.org_id, org_id=current.org_id)
    locs = {l.id: l.name for l in (await db.execute(
        select(Location).where(Location.org_id == current.org_id))).scalars().all()}
    return {"items": [{
        "id": m.id, "part_name": parts.get(m.part_id, "?"),
        "location": locs.get(m.location_id, "-"), "type": m.movement_type,
        "qty": m.qty, "unit_cost": float(m.unit_cost) if m.unit_cost is not None else None,
        "ref_type": m.ref_type, "at": m.created_at.isoformat() if m.created_at else None,
        "posting_id": m.ref_id if m.ref_id in numbers else None, "posting_number": numbers.get(m.ref_id),
    } for m in rows], "total": total}


def _device_conds(places, device) -> list:
    return [] if places.all else [or_(device.location_id.is_(None), and_(true(), *places.conds(device.location_id)))]


@router.get("/conversions")
async def list_conversions(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Assets converted into sellable products (Orderry's Conversions tab)."""
    from sqlalchemy import and_, or_

    from backend.models import Client, Device, Part
    # Same org scoping as the asset list (144do): the old `owner_type == "company"` arm listed
    # every shop's converted company assets.
    client_ids = select(Client.id).where(Client.org_id == current.org_id)
    # skip_tenant_filter: the read guard hides org-less (legacy) devices from every shop; this
    # narrow opt-out lists this shop's OWN clients' org-less devices too. The WHERE clause is the
    # ownership proof: this shop's devices, or org-less ones whose client is this shop's.
    rows = (await db.execute(select(Device).where(
        Device.converted_to_part_id.is_not(None),
        or_(Device.org_id == current.org_id,
            and_(Device.org_id.is_(None), Device.client_id.in_(client_ids))),
        *_device_conds(await stock_places.places_for(db, current), Device))
        .order_by(Device.id).execution_options(skip_tenant_filter=True))).scalars().all()
    # resolve the converted products so we can show their real sell price
    part_ids = [d.converted_to_part_id for d in rows if d.converted_to_part_id]
    parts = {}
    if part_ids:
        parts = {p.id: p for p in (await db.execute(
            select(Part).where(Part.id.in_(part_ids)))).scalars().all()}
    out = []
    for d in rows:
        p = parts.get(d.converted_to_part_id)
        out.append({"id": d.id, "name": getattr(d, "name", None) or f"{d.brand or ''} {d.model or ''}".strip() or "Device",
                    "asset_type": getattr(d, "asset_type", None), "status": d.asset_status,
                    "product_id": d.converted_to_part_id,
                    "product_name": p.name if p else None,
                    "product_sku": p.sku if p else None,
                    "sale_price": (p.sell_price if p else None) or getattr(d, "sale_price", 0) or 0})
    return {"items": out}


# ── Build 78: merge duplicate products ───────────────────────────────────────
class MergeIn(BaseModel):
    target_id: str            # the product that survives
    source_ids: list[str]     # merged into the target, then deactivated (max 9)


# P2-05: a field that differs between the target and a source is a conflict. The target's value
# is kept (never overwritten); a blank target field is filled from the first source that has one.
_MERGE_FIELDS = (("name", "Name"), ("sku", "SKU"), ("barcode", "Main barcode"), ("mpn", "MPN"),
                 ("brand", "Brand"), ("category", "Category"), ("code", "Code"),
                 ("sell_price", "Sell price"), ("repair_price", "Price on jobs"), ("cost_price", "Cost price"))
_MERGE_FILL = ("sku", "barcode", "brand", "category", "code", "image_data", "image_blob_id",
               "asset_brand", "asset_model", "template_key")
# closed POs: their lines are history and stay on the archived source (the preview and the merge share it)
_CLOSED_PO = ("received", "cancelled", "grouped")


async def _merge_load(db, current, data):
    """The target and sources (this shop's), checked; 400/404 as the merge always answered."""
    if not data.source_ids:
        raise HTTPException(400, "Pick at least one product to merge in")
    if len(data.source_ids) > 9:
        raise HTTPException(400, "You can merge at most 10 products at once")
    if data.target_id in data.source_ids:
        raise HTTPException(400, "The target can't also be a source")
    if len(set(data.source_ids)) != len(data.source_ids):
        raise HTTPException(400, "Each product can be picked once")
    target = (await db.execute(select(Part).where(
        Part.id == data.target_id, Part.org_id == current.org_id))).scalar_one_or_none()
    if not target:
        raise HTTPException(404, "Target product not found")
    found = {p.id: p for p in (await db.execute(select(Part).where(
        Part.id.in_(data.source_ids), Part.org_id == current.org_id))).scalars().all()}
    if len(found) != len(data.source_ids):
        raise HTTPException(404, "One or more source products not found")
    return target, [found[i] for i in data.source_ids]


def _merge_blocking(target, sources) -> list:
    """Why these products can't be merged at all (the merge refuses; the preview says why)."""
    out = []
    for s in sources:
        if bool(s.serialized) != bool(target.serialized):
            out.append(f"{s.name}: serialized products can only be merged with serialized products.")
        if (s.uom or "pcs") != (target.uom or "pcs"):
            out.append(f"{s.name}: counted in a different unit ({s.uom or 'pcs'}, the target uses "
                       f"{target.uom or 'pcs'}), so its stock can't be added up.")
        if stock_rows.is_tracked(s) != stock_rows.is_tracked(target):
            out.append(f"{s.name}: only one of the two has Track inventory on. Make them the same first.")
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


async def _merge_plan(db, current, target, sources) -> dict:
    """Everything a merge would move or keep, read only (the preview, and the merge's own log)."""
    from backend.models import (Bundle, BundleComponent, Location, Order, OrderLine, POLine, PriceType,
                                PriceTypeItem, ProductBarcode, PurchaseOrder, Sale, SaleLine,
                                StockItemBatch, StockReservation, Warehouse)
    sids = [s.id for s in sources]
    all_ids = [target.id, *sids]
    org = current.org_id

    async def count(stmt):
        return int((await db.execute(stmt)).scalar() or 0)

    # stock per place (location + warehouse)
    rows = (await db.execute(select(StockLevel.part_id, StockLevel.location_id, StockLevel.warehouse_id,
                                    StockLevel.qty_available).where(StockLevel.part_id.in_(all_ids)))).all()
    places: dict = {}
    for pid, loc, wh, qty in rows:
        p = places.setdefault((loc, wh), {"location_id": loc, "warehouse_id": wh,
                                          "target_qty": 0.0, "moving_qty": 0.0})
        p["target_qty" if pid == target.id else "moving_qty"] += float(qty or 0)
    loc_names = await names_by_id(db, Location.id, Location.name, {k[0] for k in places if k[0]})
    wh_names = await names_by_id(db, Warehouse.id, Warehouse.name, {k[1] for k in places if k[1]})
    stock = []
    for (loc, wh), p in sorted(places.items(), key=lambda kv: (loc_names.get(kv[0][0]) or "", wh_names.get(kv[0][1]) or "")):
        p["target_qty"], p["moving_qty"] = round(p["target_qty"], 4), round(p["moving_qty"], 4)
        p["after_qty"] = round(p["target_qty"] + p["moving_qty"], 4)
        p["place"] = " · ".join(x for x in (loc_names.get(loc), wh_names.get(wh)) if x) or "Stock"
        stock.append(p)
    total = round(sum(p["after_qty"] for p in stock), 4)

    open_pos = select(PurchaseOrder.id).where(PurchaseOrder.org_id == org, PurchaseOrder.status.not_in(_CLOSED_PO))
    closed_pos = select(PurchaseOrder.id).where(PurchaseOrder.org_id == org, PurchaseOrder.status.in_(_CLOSED_PO))
    org_orders = select(Order.id).where(Order.org_id == org)
    org_sales = select(Sale.id).where(Sale.org_id == org)
    org_bundles = select(Bundle.id).where(Bundle.org_id == org)

    # price lists: a source's price moves unless the target already has one in that list (a conflict)
    items = (await db.execute(select(PriceTypeItem).where(
        PriceTypeItem.org_id == org, PriceTypeItem.item_type == "product",
        PriceTypeItem.item_id.in_(all_ids)))).scalars().all()
    tgt_price = {i.price_type_id: i for i in items if i.item_id == target.id}
    pt_names = await names_by_id(db, PriceType.id, PriceType.name, {i.price_type_id for i in items})
    names = {s.id: s.name for s in sources}
    price_moves, price_clash = [], {}
    for i in items:
        if i.item_id == target.id:
            continue
        if i.price_type_id in tgt_price or any(m.price_type_id == i.price_type_id for m in price_moves):
            price_clash.setdefault(i.price_type_id, []).append({"id": i.item_id, "name": names.get(i.item_id),
                                                                "value": _num(i.price)})
        else:
            price_moves.append(i)

    conflicts = []
    for field, label in _MERGE_FIELDS:
        tv = getattr(target, field, None)
        diff = [{"id": s.id, "name": s.name, "value": _num(getattr(s, field, None))} for s in sources
                if getattr(s, field, None) not in (None, "", 0) and _num(getattr(s, field, None)) != _num(tv)]
        if diff and tv not in (None, "", 0):
            conflicts.append({"field": field, "label": label, "kept": _num(tv), "target": _num(tv), "sources": diff})
    for ptid, srcs in price_clash.items():
        kept = tgt_price.get(ptid)
        conflicts.append({"field": "price_list", "label": f"Price in {pt_names.get(ptid) or 'price list'}",
                          "kept": _num(kept.price) if kept else _num([m for m in price_moves if m.price_type_id == ptid][0].price),
                          "target": _num(kept.price) if kept else None, "sources": srcs})

    fills = []
    for field in ("sku", "barcode", "brand", "category", "code"):
        if not getattr(target, field, None):
            src = next((s for s in sources if getattr(s, field, None)), None)
            if src:
                fills.append({"field": field, "value": getattr(src, field), "from": src.name})

    barcodes = sorted({b for (b,) in (await db.execute(select(ProductBarcode.barcode).where(
        ProductBarcode.part_id.in_(sids)))).all() if b} | {s.barcode for s in sources if s.barcode})

    moves = {
        "stock_rows": sum(1 for pid, *_ in rows if pid != target.id),
        "job_lines": await count(select(func.count()).select_from(OrderLine).where(
            OrderLine.kind == "product", OrderLine.ref_id.in_(sids), OrderLine.order_id.in_(org_orders))),
        "sale_lines": await count(select(func.count()).select_from(SaleLine).where(
            SaleLine.kind == "product", SaleLine.ref_id.in_(sids), SaleLine.sale_id.in_(org_sales))),
        "po_lines": await count(select(func.count()).select_from(POLine).where(
            POLine.part_id.in_(sids), POLine.po_id.in_(open_pos))),
        "serials": await count(select(func.count()).select_from(SerializedItem).where(SerializedItem.part_id.in_(sids))),
        "batches": await count(select(func.count()).select_from(StockItemBatch).where(StockItemBatch.part_id.in_(sids))),
        "reservations": await count(select(func.count()).select_from(StockReservation).where(
            StockReservation.org_id == org, StockReservation.part_id.in_(sids))),
        "kit_components": await count(select(func.count()).select_from(BundleComponent).where(
            BundleComponent.ref_type == "product", BundleComponent.ref_id.in_(sids),
            BundleComponent.bundle_id.in_(org_bundles))),
        "prices": len(price_moves),
        "barcodes": len(barcodes),
    }
    # history that stays on the archived source (received or cancelled POs)
    kept = {"closed_po_lines": await count(select(func.count()).select_from(POLine).where(
        POLine.part_id.in_(sids), POLine.po_id.in_(closed_pos)))}
    blocking = _merge_blocking(target, sources)
    return {
        "target": {"id": target.id, "name": target.name, "sku": target.sku},
        "sources": [{"id": s.id, "name": s.name, "sku": s.sku} for s in sources],
        "stock": stock, "stock_total_before": total, "stock_total_after": total,
        "moves": moves, "kept_on_source": kept, "barcodes": barcodes,
        "conflicts": conflicts, "fills": fills, "blocking": blocking, "can_merge": not blocking,
        "_price_moves": [i.id for i in price_moves],
    }


@router.post("/parts/merge/preview")
async def merge_parts_preview(
    data: MergeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_merge_products")),
):
    """P2-05: what merging these products would do, changing nothing. The merge has no undo, so
    the screen shows this (stock per place, lines, serials, prices, barcodes, conflicts) and asks
    to confirm before calling /parts/merge."""
    target, sources = await _merge_load(db, current, data)
    plan = await _merge_plan(db, current, target, sources)
    plan.pop("_price_moves")
    return plan


@router.post("/parts/merge")
async def merge_parts(
    data: MergeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_merge_products")),
):
    """Merge duplicate products into one (Orderry: up to 10 at a time). One transaction, logged
    (product.merge); there is no undo, so the screen previews it first (/parts/merge/preview).

    Stock levels, movements, serialized units and batches are re-pointed at the
    target; empty fields on the target are filled from the sources (first non-empty
    wins) so nothing is silently lost. Sources are deactivated rather than deleted,
    keeping historical documents intact. A serialized product can only be merged
    with another serialized product — mixing the two would break unit identity.
    P2-05: nor can products counted in different units; job and sale lines, open PO lines and
    price-list prices (where the target has none in that list) follow the source too.
    """
    from backend.models import SerializedItem, StockItemBatch
    target, sources = await _merge_load(db, current, data)
    for s in sources:
        if s.serialized != target.serialized:
            raise HTTPException(
                400, "Serialized products can only be merged with serialized products")
    blocking = _merge_blocking(target, sources)
    if blocking:
        raise HTTPException(409, " ".join(blocking))

    # Audit INV-04: lock every product in the merge (id order, as receipts do) and their stock rows,
    # so a sale or receipt can't change them between the read below and the fold.
    from backend.models import BundleComponent, Order, OrderLine, PurchaseOrder
    from backend.services import stock_posting, valuation
    all_ids = [target.id] + [s.id for s in sources]
    # Re-review N4: the fold moves stock at every place these products are held, outside the stock
    # row service, so it checks warehouse reach itself: every row must be one this person can reach.
    places = await stock_places.places_for(db, current)
    if not places.all:
        from backend.services import warehouses as _whs
        for _loc, _wid in (await db.execute(select(StockLevel.location_id, StockLevel.warehouse_id).where(
                StockLevel.part_id.in_(all_ids)).distinct())).all():
            if not places.holds(_loc, _wid):
                raise await _whs.deny(db, _loc, _wid)
    await stock_posting.lock_parts(db, all_ids, alone=True)
    for p in [target, *sources]:
        await db.refresh(p)
    blocking = _merge_blocking(target, sources)      # one of them may have been changed meanwhile
    if blocking:
        raise HTTPException(409, " ".join(blocking))
    await db.execute(select(StockLevel.id).where(StockLevel.part_id.in_(all_ids))
                     .order_by(StockLevel.id).with_for_update())
    # P2-05: what moves, read under the locks (the log records it; the price-list moves come from it)
    plan = await _merge_plan(db, current, target, sources)

    # The merged product's average is the qty-weighted mean of everything on hand (the source's
    # units used to be revalued at the target's average).
    async def _on_hand(pid):
        return max(float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
                                           .where(StockLevel.part_id == pid))).scalar_one() or 0), 0.0)
    qty_sum, value = 0.0, 0.0
    for p in [target, *sources]:
        q = await _on_hand(p.id)
        qty_sum += q
        value += q * valuation.unit_cost(p)
    new_avg = round(value / qty_sum, 4) if qty_sum > 1e-9 else None

    moved = {"stock": 0, "movements": 0, "units": 0, "batches": 0, "reservations": 0,
             "po_lines": 0, "kit_components": 0, "job_lines": 0}
    for s in sources:
        # ii144a: archive the source first, so its SKU / barcodes are free before the target takes them
        s.active = False
        s.name = f"{s.name} (merged into {target.name})"
        await db.flush()
        # fill blanks on the target from the source (never overwrite real values)
        for field in ("sku", "barcode", "brand", "category", "code", "image_data", "image_blob_id",
                      "asset_brand", "asset_model", "template_key"):
            if not getattr(target, field, None) and getattr(s, field, None):
                setattr(target, field, getattr(s, field))
        if not target.cost_price and s.cost_price:
            target.cost_price = s.cost_price
        if not target.sell_price and s.sell_price:
            target.sell_price = s.sell_price

        # fold stock rows into the target's row with the same (location, bin)
        for sl in (await db.execute(select(StockLevel).where(
                StockLevel.part_id == s.id))).scalars().all():
            tgt_sl = await stock_rows.row_for(db, target.id, sl.location_id, sl.bin_id,
                                              warehouse_id=sl.warehouse_id)
            if tgt_sl:
                # both rows are locked: move exactly what the source row holds, atomically
                qa, qr = float(sl.qty_available or 0), float(sl.qty_reserved or 0)
                await _atomic_add(db, tgt_sl, "qty_available", qa, round_to=None)
                await _atomic_add(db, tgt_sl, "qty_reserved", qr, round_to=None)
                await _atomic_add(db, sl, "qty_available", -qa, round_to=None)
                await _atomic_add(db, sl, "qty_reserved", -qr, round_to=None)
            else:
                sl.part_id = target.id
                await db.flush()
            moved["stock"] += 1
            await stock_layers.follow(db, target.id, sl.location_id)
        # every barcode of the source now finds the target (old labels keep scanning): its main code
        # becomes the target's main when the target had none (the hook does that), else an extra
        await db.flush()
        from backend.models import ProductBarcode
        from sqlalchemy import update as _upd
        await db.execute(_upd(ProductBarcode).where(
            ProductBarcode.part_id == s.id, ProductBarcode.barcode != (target.barcode or ""))
            .values(part_id=target.id, active=True, is_main=False).execution_options(synchronize_session=False))

        for m in (await db.execute(select(StockMovement).where(
                StockMovement.part_id == s.id))).scalars().all():
            m.part_id = target.id
            moved["movements"] += 1
        for u in (await db.execute(select(SerializedItem).where(
                SerializedItem.part_id == s.id))).scalars().all():
            u.part_id = target.id
            moved["units"] += 1
        for b in (await db.execute(select(StockItemBatch).where(
                StockItemBatch.part_id == s.id))).scalars().all():
            b.part_id = target.id
            moved["batches"] += 1
        # its stock documents follow as their movements just did: undoing a write-off, or receiving a
        # transfer that is on its way, moves the surviving product's stock
        from backend.models import ClientReturnLine, PostingLine, PurchaseReturnLine, StockTransferLine, WriteOffLine
        for doc_line in (WriteOffLine, PurchaseReturnLine, PostingLine, StockTransferLine, ClientReturnLine):
            moved["document_lines"] = moved.get("document_lines", 0) + ((await db.execute(_upd(doc_line).where(
                doc_line.part_id == s.id).values(part_id=target.id)
                .execution_options(synchronize_session=False))).rowcount or 0)
        await _merge_open_counts(db, s.id, target.id)
        # INV-04: everything else that names the source follows it — holds (their qty_reserved moved
        # with the stock rows above), open PO lines, kit components and job lines (so removing a line
        # gives the unit back to the target, where its "use" movement now is).
        for r in (await db.execute(select(StockReservation).where(
                StockReservation.org_id == current.org_id, StockReservation.part_id == s.id))).scalars().all():
            r.part_id = target.id
            moved["reservations"] += 1
        open_pos = select(PurchaseOrder.id).where(PurchaseOrder.org_id == current.org_id,
                                                  PurchaseOrder.status.not_in(_CLOSED_PO))
        moved["po_lines"] += (await db.execute(_upd(POLine).where(
            POLine.part_id == s.id, POLine.po_id.in_(open_pos)).values(part_id=target.id)
            .execution_options(synchronize_session=False))).rowcount or 0
        from backend.models import Bundle
        org_bundles = select(Bundle.id).where(Bundle.org_id == current.org_id)
        moved["kit_components"] += (await db.execute(_upd(BundleComponent).where(
            BundleComponent.ref_type == "product", BundleComponent.ref_id == s.id,
            BundleComponent.bundle_id.in_(org_bundles)).values(ref_id=target.id)
            .execution_options(synchronize_session=False))).rowcount or 0
        org_orders = select(Order.id).where(Order.org_id == current.org_id)
        moved["job_lines"] += (await db.execute(_upd(OrderLine).where(
            OrderLine.kind == "product", OrderLine.ref_id == s.id, OrderLine.order_id.in_(org_orders))
            .values(ref_id=target.id).execution_options(synchronize_session=False))).rowcount or 0
        # P2-05: till sales follow too (a return gives the unit back to the target, like job lines)
        from backend.models import Sale, SaleLine
        org_sales = select(Sale.id).where(Sale.org_id == current.org_id)
        moved["sale_lines"] = moved.get("sale_lines", 0) + ((await db.execute(_upd(SaleLine).where(
            SaleLine.kind == "product", SaleLine.ref_id == s.id, SaleLine.sale_id.in_(org_sales))
            .values(ref_id=target.id).execution_options(synchronize_session=False))).rowcount or 0)
        # Q1: the merge itself is on the target's movement history (no qty: the stock moved with
        # the source's own movements, re-pointed above)
        db.add(StockMovement(part_id=target.id, location_id=(await _first_location(db, target.id, current.org_id)),
                             movement_type="merge", qty=0, ref_type="part_merge", ref_id=s.id,
                             created_by_id=current.id))

    # P2-05: price-list prices move where the target has none in that list; a clashing source price
    # stays on the archived source (the target's is kept, the preview showed it as a conflict)
    if plan["_price_moves"]:
        from backend.models import PriceTypeItem
        moved["prices"] = (await db.execute(_upd(PriceTypeItem).where(
            PriceTypeItem.org_id == current.org_id, PriceTypeItem.id.in_(plan["_price_moves"]))
            .values(item_id=target.id).execution_options(synchronize_session=False))).rowcount or 0

    if new_avg is not None:
        target.avg_cost = new_avg
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="product.merge",
                 entity_type="part", entity_id=target.id,
                 diff={"target": {"id": target.id, "name": target.name},
                       "sources": [{"id": x["id"], "name": x["name"], "sku": x["sku"]} for x in plan["sources"]],
                       "moved": moved, "stock_total": plan["stock_total_before"],
                       "conflicts": [{"field": c["field"], "kept": c["kept"]} for c in plan["conflicts"]]})
    await db.commit()
    return {"ok": True, "target_id": target.id, "merged": len(sources), "moved": moved}


async def _merge_open_counts(db, source_id: str, target_id: str) -> None:
    """Counts still going on follow a merge: one line per product and place, both products' units added
    up. When only one of the two was counted, the line is to be counted again."""
    from backend.models import Stocktake, StocktakeLine, StocktakeSerial
    lines = (await db.execute(select(StocktakeLine).join(Stocktake, Stocktake.id == StocktakeLine.stocktake_id).where(
        Stocktake.status != "posted", StocktakeLine.part_id.in_([source_id, target_id])))).scalars().all()
    kept = {(x.stocktake_id, x.bin_id, x.serialized_item_id): x for x in lines if x.part_id == target_id}
    for x in lines:
        if x.part_id != source_id:
            continue
        into = kept.get((x.stocktake_id, x.bin_id, x.serialized_item_id))
        if into is None:
            x.part_id = target_id
            kept[(x.stocktake_id, x.bin_id, x.serialized_item_id)] = x
            continue
        into.system_qty = (into.system_qty or 0) + (x.system_qty or 0)
        both = into.counted_qty is not None and x.counted_qty is not None
        into.counted_qty = into.counted_qty + x.counted_qty if both else None
        into.variance = into.counted_qty - into.system_qty if both else 0
        await db.execute(sa_update(StocktakeSerial).where(StocktakeSerial.line_id == x.id).values(line_id=into.id))
        await db.flush()
        await db.delete(x)
    await db.flush()


async def _first_location(db, part_id: str, org_id: str):
    """A location for a zero-qty audit movement: where the product has stock rows, else the shop's first."""
    from backend.models import Location
    loc = (await db.execute(select(StockLevel.location_id).where(StockLevel.part_id == part_id)
                            .order_by(StockLevel.qty_available.desc()).limit(1))).scalar_one_or_none()
    return loc or (await db.execute(select(Location.id).where(Location.org_id == org_id)
                                    .order_by(Location.created_at).limit(1))).scalar_one_or_none()


# ── Build 79: markup-based auto-pricing ──────────────────────────────────────
class MarkupIn(BaseModel):
    markup_pct: Pct          # sell = cost * (1 + markup/100)
    part_ids: Optional[list[str]] = None   # default: every active product
    basis: str = "avg_cost"    # avg_cost|cost_price
    allow_lower: bool = False  # W3-D: a price the markup would lower is kept unless this is set


@router.post("/parts/apply-markup")
async def apply_markup(
    data: MarkupIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Set sell prices from cost + markup (Orderry prices products by markup on
    posting). Uses the moving-average cost by default so pricing tracks what the
    stock actually cost, not the last quoted price. W3-D: a sell price is never lowered unless
    `allow_lower` is set; the answer lists each price changed (from → to) and each one kept."""
    await assert_sees_prices(db, current)
    if data.markup_pct < 0:
        raise HTTPException(400, "markup_pct can't be negative")
    if data.basis not in ("avg_cost", "cost_price"):
        raise HTTPException(400, "basis must be avg_cost|cost_price")
    q = select(Part).where(Part.org_id == current.org_id, Part.active == True)  # noqa: E712
    if data.part_ids:
        q = q.where(Part.id.in_(data.part_ids))
    parts = (await db.execute(q)).scalars().all()
    updated, kept = [], []
    for p in parts:
        base = (p.avg_cost or p.cost_price or 0) if data.basis == "avg_cost" else (p.cost_price or 0)
        if not base:
            continue                      # no cost basis → leave the price alone
        old = q2(p.sell_price or 0)
        new = q2(base * (1 + data.markup_pct / 100))
        if new == old:
            continue
        if new < old and not data.allow_lower:
            kept.append({"id": p.id, "name": p.name, "cost": base, "sell_price": old,
                         "markup_price": new, "reason": "The markup price is lower than the current price"})
            continue
        p.sell_price = new
        updated.append({"id": p.id, "name": p.name, "cost": base, "old_sell_price": old,
                        "sell_price": new})
    await db.commit()
    return {"ok": True, "updated": len(updated), "items": updated[:50],
            "kept": len(kept), "kept_items": kept[:50]}


# ── Build 96: bulk product actions ───────────────────────────────────────────
class BulkAction(BaseModel):
    part_ids: list[str]
    action: str          # set_category|set_min_stock|adjust_price_pct|set_active|set_supplier
    value: Optional[str] = None      # category id / supplier id
    number: Optional[float] = None   # min stock / percent / 0|1
    write_off_remaining: bool = False   # set_active=0: write off what's still in stock, then archive


@router.post("/parts/bulk")
async def bulk_update_parts(
    data: BulkAction,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Apply one change to many products at once — the "select 40 rows and retag them"
    operation that otherwise means 40 trips through the edit dialog.

    Price changes are expressed as a **percentage**, not an absolute, because that's the
    only thing that makes sense across a mixed selection: +5% means the same intent for a
    £2 cable and a £200 board, where "set price to 5" would be nonsense for both.
    """
    if not data.part_ids:
        raise HTTPException(400, "Select at least one product")
    if len(data.part_ids) > 1000:
        raise HTTPException(422, "Too many products in one batch (limit 1000)")

    parts = (await db.execute(select(Part).where(
        Part.id.in_(data.part_ids), Part.org_id == current.org_id))).scalars().all()
    if not parts:
        raise HTTPException(404, "No matching products")

    changed = 0
    blocked: list[dict] = []      # products the action was refused for, and why
    if data.action == "set_category":
        if data.value:
            from backend.models import Category
            await get_owned_or_404(db, Category, data.value, current.org_id, "category")
        for p in parts:
            p.category_id = data.value
            changed += 1
    elif data.action == "set_min_stock":
        if data.number is None or data.number < 0:
            raise HTTPException(422, "min stock must be zero or more")
        for p in parts:
            if not stock_rows.is_tracked(p):
                blocked.append({"id": p.id, "name": p.name, "reason": "isn't tracked in stock"})
                continue
            p.min_stock = data.number
            changed += 1
    elif data.action == "adjust_price_pct":
        await assert_sees_prices(db, current)
        if data.number is None:
            raise HTTPException(422, "Provide a percentage")
        factor = 1 + data.number / 100.0
        if factor < 0:
            raise HTTPException(422, "That would make prices negative")
        for p in parts:
            if p.sell_price:
                p.sell_price = q2(p.sell_price * factor)
                changed += 1
    elif data.action == "set_active":
        if data.number is None and data.value is not None:     # sent as text, "0" / "1" (QA wave 3)
            data.number = {"0": 0, "1": 1, "false": 0, "true": 1}.get(str(data.value).strip().lower())
        if data.number not in (0, 1):
            raise HTTPException(422, "set_active expects 0 or 1")
        from backend.services import stock_archive
        if not data.number and data.write_off_remaining:
            await stock_locks.hold_parts(db, [p.id for p in parts])      # `write_off_remaining` empties each one
        for p in parts:
            if not data.number and p.active:
                why = await product_codes.in_use_blocker(db, current.org_id, p)   # open job / PO: keep its stock
                if why:
                    blocked.append({"id": p.id, "name": p.name, "reason": why})
                    continue
                if data.write_off_remaining:
                    try:   # per product: a write-off refused halfway leaves nothing behind
                        async with db.begin_nested():
                            await stock_archive.write_off_remaining(db, current, p)
                    except HTTPException as e:
                        blocked.append({"id": p.id, "name": p.name, "reason": e.detail})
                        continue
                why = await stock_archive.archive_blocker(db, current.org_id, p)   # still stocked → not archived
                if why:
                    blocked.append({"id": p.id, "name": p.name, "reason": why})
                    continue
            elif data.number and not p.active:
                try:
                    await product_codes.ensure_identity_free(
                        db, current.org_id, exclude_part_id=p.id, name=p.name, sku=p.sku,
                        barcode=p.barcode, code=p.code)
                except HTTPException as e:
                    blocked.append({"id": p.id, "name": p.name, "reason": e.detail})
                    continue
            p.active = bool(data.number)
            changed += 1
    elif data.action == "set_supplier":
        # kept on custom_data so it works whether or not a supplier column exists
        for p in parts:
            if hasattr(p, "supplier_id"):
                p.supplier_id = data.value
                changed += 1
    else:
        raise HTTPException(422, f"Unknown action “{data.action}”")

    await db.commit()
    return {"ok": True, "changed": changed, "action": data.action, "blocked": blocked}


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
