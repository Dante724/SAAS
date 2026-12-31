"""Phase 2 — universal scan resolve. A shop-floor scanner (USB keyboard-wedge or
the camera) sends one code; this figures out what it is and where to go: a work
order (barcode / number), a product (sku / barcode / internal code), or an asset
(serial / imei / vin / hin). Org-scoped; first match wins in a sensible order."""
import re
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Device, Employee, Order, Part
from backend.core.client_source import current_client, is_go
from backend.services import pilot
from backend.services.auth import get_current_employee

router = APIRouter(prefix="/api/scan", tags=["scan"])

_TRACK_RE = re.compile(r"/track/([A-Za-z0-9_-]{8,})")
_GO_JOB_RE = re.compile(r"^/go/job/([^/?#]+)")


def _job_link_id(code: str):
    """The job id in a Tekly Go job link (the pilot's QR labels) or a web "/orders?open=<id>" link."""
    if not re.match(r"^(https?://|/)", code, re.I):
        return None
    try:
        u = urlparse(code)
    except ValueError:      # "http://[": not a link after all
        return None
    m = _GO_JOB_RE.match(u.path)
    if m:
        return m.group(1)
    if u.path.rstrip("/") == "/orders":
        return (parse_qs(u.query).get("open") or [None])[0]
    return None


class ScanIn(BaseModel):
    code: str = Field(max_length=500)


@router.post("/resolve")
async def resolve(data: ScanIn, db: AsyncSession = Depends(get_db),
                  current: Employee = Depends(get_current_employee)):
    from backend.services import scan_codes
    scan = scan_codes.parse(data.code)
    code = scan.text.strip()           # ii144b: AIM prefix / control characters removed, GS1 read
    if not code:
        raise HTTPException(422, "code required")
    res, by = await _resolve(db, current, code, serial=scan.serial)
    if res.get("type") == "product":
        res["scan"] = scan.as_dict()   # ii144b: batch, expiry and serial from a GS1 label
    # every scan is a job lookup for the Go pilot report (the code itself isn't kept)
    await pilot.record_lookup(db, current, via="scan", by=by,
                              surface="go_scan" if is_go(current_client()) else "web_scan",
                              order_id=res["id"] if res.get("type") == "order" else None,
                              matched=res["matched"])
    return res


async def _open_order(db: AsyncSession, org: str, scope, asset_id: str):
    """The one open work order an item is in for, so scanning its sticker opens the job. None when it
    has no open job or several (its own page lists them), or the job is outside the person's role."""
    from backend.models import OrderItem, OrderStatus
    from backend.services import scoping
    statuses = (await db.execute(select(OrderStatus.key, OrderStatus.status_group, OrderStatus.is_terminal).where(
        OrderStatus.org_id == org, OrderStatus.is_estimate.isnot(True)))).all()
    closed = [k for k, group, terminal in statuses if group == "closed" or terminal]
    known = [k for k, *_ in statuses]
    live = (await db.execute(select(Order.id, Order.order_number).where(
        Order.org_id == org, Order.is_estimate.isnot(True), Order.archived.isnot(True),
        or_(Order.device_id == asset_id, Order.id.in_(select(OrderItem.order_id).where(
            OrderItem.org_id == org, OrderItem.asset_id == asset_id))),
        Order.status.notin_(closed), or_(Order.status.in_(known), Order.closed_at.is_(None)),
        *scoping.order_conds(scope)).limit(2))).all()
    return {"id": live[0].id, "label": live[0].order_number} if len(live) == 1 else None


async def _item(db: AsyncSession, org: str, code: str, serial: str | None):
    """The item a number belongs to: (item, None), or (None, item) when it was turned into a product.
    The register (db/asset_numbers.py) decides; the columns only find older items that share a number."""
    from backend.db import asset_numbers
    from backend.services import identifiers as _ids
    found = []
    for text in (code, serial):
        if not text or not _ids.number_key(text):      # "N/A", "000": nobody's number
            continue
        found += await asset_numbers.find(db, org, text)
        conds = [col == v for kind, col in (("serial", Device.serial), ("imei", Device.imei), ("vin", Device.vin),
                                            ("hin", Device.hin))
                 if not (kind == "imei" and any(c.isalpha() for c in text)) and (v := _ids.normalize(kind, text))]
        if conds:
            found += (await db.execute(select(Device).where(Device.org_id == org, or_(*conds))
                                       .order_by(Device.created_at, Device.id))).scalars().all()
    found.sort(key=lambda d: d.asset_status == asset_numbers.ARCHIVED)       # an item in use comes first
    return (next((d for d in found if d.converted_to_part_id is None), None),
            next((d for d in found if d.converted_to_part_id), None))


async def _resolve(db: AsyncSession, current: Employee, code: str, serial: str | None = None):
    from backend.services import scoping
    from backend.services.auth import has_perm
    up = code.upper()
    org = current.org_id
    scope = await scoping.scope_for(db, current)

    def _order_hit(o, by):
        # someone else's job: say so, but not which
        if not scoping.order_visible(scope, o):
            return {"matched": False, "code": code, "message": scoping.OUT_OF_SCOPE_ORDER}, by
        return {"matched": True, "type": "order", "id": o.id, "route": "/orders",
                "label": o.order_number, "is_estimate": bool(o.is_estimate)}, by

    # a Tekly Go job link (the pilot's QR labels) or a web-app "/orders?open=<id>" link
    jid = _job_link_id(code)
    if jid:
        o = (await db.execute(select(Order).where(Order.org_id == org, Order.id == jid))).scalars().first()
        return _order_hit(o, "link") if o else ({"matched": False, "code": code}, "link")

    # 0) a customer ticket's tracking-link QR (".../track/<token>") — the public page QR
    m = _TRACK_RE.search(code)
    if m:
        o = (await db.execute(select(Order).where(
            Order.org_id == org, Order.public_token == m.group(1)))).scalars().first()
        if o:
            return _order_hit(o, "track")

    # 1) work order — its number as printed or typed in small letters, then its barcode (capitals)
    o = (await db.execute(select(Order).where(
        Order.org_id == org, or_(Order.order_number.in_({code, up}), Order.barcode.in_({code, up})))
        .order_by(Order.order_number.in_({code, up}).desc()))).scalars().first()
    if o:
        return _order_hit(o, "wo")

    # 2) ii144c: a bin label — screens that count, move or receive stock use it to set which bin the
    #    next scans mean; elsewhere it opens the bin. A typed bin name is tried after products.
    from backend.routers.bins import find_by_code
    from backend.services import bin_picks
    role = await scoping.role_for(db, current)
    bins_on = await bin_picks.enabled(db, org)      # setting off: a bin label means nothing here

    def _bin_hit(b):
        if not scoping.may_use_warehouse(role, b.location_id):
            return {"matched": False, "code": code, "message": "Your role doesn't include that bin's warehouse."}, "bin"
        return {"matched": True, "type": "bin", "id": b.id, "route": "/inventory?tab=bins", "label": b.name,
                "location_id": b.location_id, "warehouse_id": b.warehouse_id, "barcode": b.barcode}, "bin"
    b = await find_by_code(db, org, code, names=False) if bins_on else None
    if b:
        return _bin_hit(b)

    # 3) product/part — sku / barcode / internal code / maker's number (labels can print any of them).
    #    An item that is in for repair comes before a product with its number: a unit converted to a
    #    product gives the product its serial as SKU, and may come back later as a customer's item.
    from backend.services import product_codes
    p = (await db.execute(select(Part).where(
        Part.org_id == org, product_codes.matches_code(org, code, include_mpn=True))
        .order_by(Part.active.desc()))).scalars().first()   # ii144a: extra barcodes too
    d, converted = await _item(db, org, code, serial)
    job = await _open_order(db, org, scope, d.id) if d else None
    if p and not (d and (job or not p.active)):
        return {"matched": True, "type": "product", "id": p.id, "route": "/inventory", "label": p.name}, "part"

    b = await find_by_code(db, org, code) if bins_on and not d else None
    if b:
        return _bin_hit(b)

    # 3b) a serialized unit in stock (an IMEI / serial on the shelf) — the till already finds these
    from backend.models import SerializedItem
    from backend.services.serial_intake import matches as _sn_matches
    si = None if job else (await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == org, SerializedItem.status.notin_(("sold", "written_off", "converted_to_asset")),
        or_(*[_sn_matches(SerializedItem.serial_number, t) for t in {serial, code} if t])))).scalars().first()
    if si:
        p = (await db.execute(select(Part).where(Part.id == si.part_id, Part.org_id == org))).scalar_one_or_none()
        if p:
            return {"matched": True, "type": "product", "id": p.id, "route": "/inventory", "label": p.name,
                    "serial_id": si.id, "serial": si.serial_number, "serial_status": si.status}, "part"

    # 4) asset — any number it has, or had (an old sticker still opens the item)
    if d:
        if not (await has_perm(db, current, "can_view_asset_info") or await has_perm(db, current, "can_create_tickets")):
            return {"matched": False, "code": code, "message": "Your role can't look up items. Ask the owner to widen it."}, "asset"
        label = " ".join(x for x in [d.brand, d.model] if x) or (d.serial or d.imei or "Asset")
        return {"matched": True, "type": "asset", "id": d.id, "route": "/assets", "label": label,
                "open_order": job}, "asset"
    if converted:      # it's a product now
        p = (await db.execute(select(Part).where(Part.id == converted.converted_to_part_id, Part.org_id == org))).scalars().first()
        if p:
            return {"matched": True, "type": "product", "id": p.id, "route": "/inventory", "label": p.name}, "part"

    # 5) a unit that has left the shop (sold, written off): the product, saying so. Scanning a sold
    #    phone found nothing (QA wave 3); its history is what the desk wants for a warranty claim.
    gone = (await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == org, SerializedItem.status.in_(("sold", "written_off", "converted_to_asset")),
        or_(*[_sn_matches(SerializedItem.serial_number, t) for t in {serial, code} if t]))
        .order_by(SerializedItem.created_at.desc()))).scalars().first()
    if gone:
        p = (await db.execute(select(Part).where(Part.id == gone.part_id, Part.org_id == org))).scalar_one_or_none()
        if p:
            return {"matched": True, "type": "product", "id": p.id, "route": "/inventory", "label": p.name,
                    "serial_id": gone.id, "serial": gone.serial_number, "serial_status": gone.status}, "part"

    return {"matched": False, "code": code}, "none"


@router.post("/parse")
async def parse_scan(data: ScanIn, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(get_current_employee)):
    """ii144b — what a scanned code says, without acting on it: the code without scanner prefixes,
    its GTIN, and — for a GS1 label (GS1-128 / GS1 DataMatrix / GS1 QR) — batch, expiry and serial,
    plus the shop's product it belongs to. Intake screens use it to fill a line from one scan."""
    from backend.services import product_codes, scan_codes
    scan = scan_codes.parse(data.code)
    if not scan.text:
        raise HTTPException(422, "code required")
    p = (await db.execute(select(Part).where(
        Part.org_id == current.org_id, Part.active == True,  # noqa: E712
        product_codes.matches_code(current.org_id, data.code)))).scalars().first()
    return {**scan.as_dict(), "product": {"id": p.id, "name": p.name, "serialized": bool(p.serialized),
                                          "expiry_tracking": bool(p.expiry_tracking),
                                          "track_inventory": p.track_inventory is not False} if p else None}
