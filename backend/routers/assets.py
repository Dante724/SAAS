"""
Assets / Asset Warehouse.

Assets are client devices (or company-owned tools/equipment). Each carries a
mandatory IMEI/Serial — which can be auto-generated when no real number exists.
"""
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import asset_numbers as _numbers
from backend.db.database import get_db
from backend.models import Client, Device, Employee, Order
from backend.services import asset_catalog as _cat
from backend.services import asset_merge as _merge
from backend.services import identifiers as _ids
from backend.services import industry as _ind
from backend.services import locked_codes
from backend.services import media as _media
from backend.core import paging as _paging
from backend.services.auth import get_current_employee, has_perm, require_perm
from backend.services.dates import shop_today

router = APIRouter(prefix="/api/assets", tags=["assets"])

# Where a vehicle's plate lives in custom_data, depending on the template / form it was made with.
PLATE_KEYS = ("plate", "number_plate", "plate_registration", "registration")
ASSET_STATES = ("active", "written_off", "all")


def _like(term: str) -> str:
    """A contains-pattern with LIKE wildcards in the user's text taken literally."""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _compact(value: str) -> str:
    """How plates and identifiers are compared: no spaces or dashes, upper case."""
    return re.sub(r"[\s\-]+", "", value or "").upper()


def _plate_col(key: str):
    return func.upper(func.replace(func.replace(Device.custom_data[key].as_string(), " ", ""), "-", ""))


def _search_conds(org_id: str, search: str) -> list:
    """21 — one box finds an asset by brand / model / owner or any identifier: serial, IMEI,
    VIN, HIN or licence plate, typed with or without spaces or dashes. Several words match in
    any order across brand, model, type and the owner's name ("iphone 12 apple", "smith john").
    Owner lookups are pinned to the shop."""
    from backend.services import search_match as sm
    t = " ".join(search.split())
    pat, comp = _like(t), _compact(t)
    conds = [col.ilike(pat, escape="\\") for col in
             (Device.serial, Device.imei, Device.vin, Device.hin, Device.brand, Device.model, Device.asset_type)]

    def owner_has(word):
        return Device.client_id.in_(select(Client.id).where(
            Client.org_id == org_id, Client.name.icontains(word, autoescape=True)))

    words = sm.words_in_any((Device.brand, Device.model, Device.asset_type), t, extra=owner_has)
    if words is not None:
        conds.append(words)
    for col in (Device.serial, Device.imei, Device.vin, Device.hin):
        code = sm.code_match(col, t)
        if code is not None:
            conds.append(code)
    old = _numbers.matches(org_id, t)       # a number it used to have still finds it
    if old is not None:
        conds.append(old)
    if comp:
        cpat = _like(comp)
        conds += [_plate_col(k).like(cpat, escape="\\") for k in PLATE_KEYS]
    return conds


class AssetIn(BaseModel):
    owner_type: str = "client"          # client | company
    client_id: Optional[str] = None
    asset_type: Optional[str] = "Device"
    brand: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    imei: Optional[str] = None
    vin: Optional[str] = None
    hin: Optional[str] = None
    color: Optional[str] = None
    condition: Optional[str] = None
    location_id: Optional[str] = None
    asset_status: str = "in_use"        # in_use|in_stock|for_sale|sold|written_off
    purchase_price: float = 0.0
    sale_price: float = 0.0
    template_key: Optional[str] = None   # industry template; defaults to the org's active one
    asset_group_id: Optional[str] = None
    image_data: Optional[str] = None     # 144da: asset photo (data URL) at create time
    custom_data: Optional[dict] = None   # 144da: system extras (number_plate, year, engine…) + custom fields
    generate_number: bool = False        # no number of its own: the shop gives it one (`serial`, when already taken with Generate)


async def _hide_cost(db, current, *rows) -> None:
    """Without "See an asset cost" an asset's purchase price stays out of the response."""
    if not await has_perm(db, current, "can_see_asset_cost"):
        for r in rows:
            r.pop("purchase_price", None)


async def _next_serial(db, org_id: str, asset_type: str = "Device") -> str:
    """The number the next item without one of its own would get, from Settings › Inventory's pattern
    (default {T}-{C:6}, {T} = the first three letters of the type). Nothing is used up: the number
    itself is given when the item is saved (db/asset_numbers.py)."""
    from backend.models import AssetNumber, NumberSequence, Organisation
    from backend.services import numbering
    tpl = (await db.execute(select(Organisation.inv_asset_serial_template).where(
        Organisation.id == org_id))).scalar_one_or_none()
    tpl = (tpl or "").strip() or numbering.CODE_DEFAULTS["asset_serial"]
    tokens = {"T": numbering.code_word(asset_type, "AST")}
    nxt = (await db.execute(select(NumberSequence.next_value).where(
        NumberSequence.org_id == org_id, NumberSequence.doc_type == "asset_serial",
        NumberSequence.scope_key == "org"))).scalar_one_or_none() or 1
    cands = [_ids.normalize("serial", numbering.render(tpl, c, tokens=tokens)) for c in range(nxt, nxt + 50)]
    used = set((await db.execute(select(AssetNumber.key).where(
        AssetNumber.org_id == org_id, AssetNumber.key.in_([_ids.number_key(c) for c in cands])))).scalars())
    return next((c for c in cands if _ids.number_key(c) not in used), cands[-1])


def _ser(d: Device, order_count: int = 0, owner_name: str = None, inline_image: bool = True) -> dict:
    return {
        "id": d.id, "owner_type": d.owner_type, "client_id": d.client_id,
        "owner_name": owner_name,
        "asset_type": d.asset_type or "Device",
        "brand": d.brand, "model": d.model,
        "serial": d.serial, "imei": d.imei, "vin": d.vin, "hin": d.hin,
        "template_key": getattr(d, "template_key", None),
        # noun this asset was created under (Vessel / Vehicle / Unit / Device…),
        # so history keeps its own wording even after the org switches template
        "asset_label": _ind.asset_label(getattr(d, "template_key", None)),
        "asset_group_id": getattr(d, "asset_group_id", None),
        "is_generated_serial": d.is_generated_serial,
        "color": d.color, "condition": d.condition,
        **({"image_data": getattr(d, "image_data", None)} if inline_image else {}),
        "watch_out": getattr(d, "watch_out", None),
        "location_id": d.location_id,
        "asset_status": getattr(d, "asset_status", "in_use"),
        "purchase_price": getattr(d, "purchase_price", 0.0),
        "sale_price": getattr(d, "sale_price", 0.0),
        "converted_to_part_id": getattr(d, "converted_to_part_id", None),
        "order_count": order_count,
        "custom_data": public_custom(getattr(d, "custom_data", None)),   # 144bv: custom-field columns
        "has_passcode": has_passcode(d),   # J3: the code itself only via /passcode
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


async def _may_look_up(db, current) -> None:
    """Items are looked up by people who book work in or may see the shop's items."""
    if not (await has_perm(db, current, "can_view_asset_info") or await has_perm(db, current, "can_create_tickets")):
        raise HTTPException(403, "Your role can't look up items. Ask the owner to widen it.")


async def _owners(db, current, client_ids) -> dict:
    """{id: {id, name, phone}} of the owners this person may see, with the phone only if they may see it."""
    from backend.services import scoping
    cids = {c for c in client_ids if c}
    if not cids:
        return {}
    phone = await has_perm(db, current, "can_view_client_info")
    return {c.id: {"id": c.id, "name": c.name, "phone": c.phone if phone else None} for c in (await db.execute(
        select(Client.id, Client.name, Client.phone).where(
            Client.org_id == current.org_id, Client.id.in_(cids),
            *scoping.client_conds(await scoping.scope_for(db, current))))).all()}


@router.get("/generate-serial")
async def generate_serial(
    asset_type: str = "Device",
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The serial a new asset would get (from the shop's pattern). Nothing is used up."""
    return {"serial": await _next_serial(db, current.org_id, asset_type)}


class GenerateIn(BaseModel):
    asset_type: Optional[str] = Field(None, max_length=100)


@router.post("/generate-serial")
async def take_serial(
    data: GenerateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The Generate button: a number to show straight away. Each call uses one up, so two people never
    see the same number; one that isn't saved on an item is skipped."""
    if not await has_perm(db, current, "can_manage_inventory"):
        await _may_look_up(db, current)
    serial = await _numbers.give_number(db, current.org_id, data.asset_type or "Device")
    await db.commit()
    return {"serial": serial}


@router.get("")
async def list_assets(
    owner_type: Optional[str] = None,
    asset_type: Optional[str] = None,
    search: Optional[str] = Query(None, max_length=200),
    state: Optional[str] = None,          # 19: active | written_off | all (none = all, as before)
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_asset_info")),
):
    # Build 144do (security): scope strictly to this org. Previously company-owned
    # assets from ALL orgs leaked into every org's list via `owner_type == "company"`.
    # Batch 2: one page at a time with the real total; owner names and order counts are
    # batched for the page (it used to load every client of the shop and count per row),
    # and the photo is a URL, not inline base64.
    from sqlalchemy.orm import defer
    limit = _paging.clamp(limit)
    if state and state not in ASSET_STATES:
        raise HTTPException(422, "state must be active, written_off or all")
    conds = [Device.org_id == current.org_id]
    if owner_type:
        conds.append(Device.owner_type == owner_type)
    if asset_type:
        conds.append(Device.asset_type == asset_type)
    if search and search.strip():
        conds.append(or_(*_search_conds(current.org_id, search)))
    # 19: counts for the Active / Written off tabs follow every filter except the tab itself.
    written_off = Device.asset_status == "written_off"
    n_all = (await db.execute(select(func.count(Device.id)).where(*conds))).scalar() or 0
    n_wo = (await db.execute(select(func.count(Device.id)).where(*conds, written_off))).scalar() or 0
    state_counts = {"active": n_all - n_wo, "written_off": n_wo, "all": n_all}
    if state not in (None, "", "all", "active", "written_off"):
        raise HTTPException(422, "state must be active, written_off or all")
    q = select(Device).where(*conds)
    if state == "active":
        q = q.where(or_(Device.asset_status.is_(None), Device.asset_status != "written_off"))
    elif state == "written_off":
        q = q.where(written_off)
    total = {"active": state_counts["active"], "written_off": n_wo}.get(state, n_all)
    devices = (await db.execute(q.options(defer(Device.image_data))
                                .order_by(desc(Device.created_at), desc(Device.id))
                                .offset(skip).limit(limit))).scalars().all()
    ids = [d.id for d in devices]
    cids = {d.client_id for d in devices if d.client_id and d.owner_type == "client"}
    client_map = dict((await db.execute(select(Client.id, Client.name).where(
        Client.org_id == current.org_id, Client.id.in_(cids)))).all()) if cids else {}
    counts = dict((await db.execute(select(Order.device_id, func.count(Order.id)).where(
        Order.org_id == current.org_id, Order.device_id.in_(ids)).group_by(Order.device_id))).all()) if ids else {}
    with_img = set((await db.execute(select(Device.id).where(
        Device.id.in_(ids), Device.image_data.is_not(None), Device.image_data != ""))).scalars().all()) if ids else set()

    out = []
    for d in devices:
        owner = client_map.get(d.client_id) if d.owner_type == "client" else "Company"
        row = _ser(d, counts.get(d.id, 0), owner, inline_image=False)
        row["image_url"] = f"/api/assets/{d.id}/image" if d.id in with_img else None
        out.append(row)
    await _hide_cost(db, current, *out)
    return {"total": total, "items": out, "skip": skip, "limit": limit, "counts": state_counts}


@router.post("", status_code=201)
async def create_asset(
    data: AssetIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    if data.owner_type == "client" and not data.client_id:
        raise HTTPException(400, "Pick the customer who owns this asset")
    # Re-review N5: a client's device booked in at the counter is any staff member's job; a company
    # asset is shop inventory, so it needs inventory rights, and either kind may only be placed at
    # a location the person's role can act on.
    from backend.services.auth import check_location_access
    if data.owner_type != "client" and not await has_perm(db, current, "can_manage_inventory"):
        raise HTTPException(403, "Adding a company-owned asset needs inventory rights. Set the owner to the "
                                 "customer, or ask a manager.")
    await check_location_access(db, current, data.location_id)
    if not await has_perm(db, current, "can_see_asset_cost"):
        data.purchase_price = 0.0
    from backend.routers.forms import check_entity_required
    await check_entity_required(db, current.org_id, "device", data)   # built-ins the device form requires
    # Stamp the industry template this asset was created under (defaults to the
    # org's active template). Historical assets without one render via a fallback.
    from backend.models import Organisation
    from backend.services import industry as _ind
    _org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    template_key = _ind.normalize_template_key(data.template_key or (_org.industry_template if _org else None))
    d = Device(
        org_id=current.org_id,
        client_id=data.client_id if data.owner_type == "client" else None,
        owner_type=data.owner_type, asset_type=data.asset_type or "Device",
        brand=data.brand, model=data.model, serial=data.serial, imei=data.imei,
        vin=data.vin, hin=data.hin,
        template_key=template_key, asset_group_id=data.asset_group_id,
        color=data.color, condition=data.condition,
        location_id=data.location_id,
        image_data=await _media.inline_photo(data.image_data),   # PERF-22: 10 MB, shrunk
        custom_data=data.custom_data or {},
        asset_status=data.asset_status or ("in_use" if data.owner_type == "client" else "in_stock"),
        purchase_price=data.purchase_price or 0.0, sale_price=data.sale_price or 0.0,
    )
    if data.generate_number:
        d.given_number = data.serial
    absorb_custom_passcode(d)
    _ids.tidy_device(d)
    d.brand, d.model = await _cat.canonical(db, current.org_id, template_key, d.brand, d.model)
    db.add(d)
    await db.flush()
    await _log_asset(db, current.org_id, d.id, "create",
                     to_zone=("Company" if d.owner_type == "company" else "Customer"),
                     note="Asset created", by=current.id)
    await db.commit()
    await db.refresh(d)
    res = _ser(d, 0)
    await _hide_cost(db, current, res)
    return res


@router.get("/suggest")
async def suggest_names(
    field: str = "brand", q: str = "", brand: Optional[str] = None,
    group: Optional[str] = None, template_key: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Brand / model picker options: the shop's own usage first, then its catalog, then the
    built-in US/CA list. ``group`` (the asset group, e.g. "Power Tool") and the shop's industry
    (``template_key``, defaulting to the org's) put the names that fit that group first."""
    if field not in ("brand", "model"):
        raise HTTPException(422, "field must be brand or model")
    if not template_key:
        from backend.models import Organisation
        template_key = (await db.execute(select(Organisation.industry_template).where(
            Organisation.id == current.org_id))).scalar_one_or_none()
    return {"items": await _cat.suggest(db, current.org_id, field, q, brand,
                                        group=group, template_key=template_key)}


class IdentifyIn(BaseModel):
    value: str = Field(max_length=200)
    kind: Optional[str] = None          # imei|vin|hin|serial — guessed when omitted
    client_id: Optional[str] = None     # the customer at the counter, to tell "theirs" from "someone else's"


@router.post("/identify")
async def identify(
    data: IdentifyIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Intake helper for a typed or scanned IMEI / VIN / HIN / serial: tidy it, say if it looks
    mistyped, and find it if this shop has seen it before (owner, last job, warranty) so staff
    reuse the device instead of creating a duplicate. Never blocks anything."""
    from backend.services import scoping
    await _may_look_up(db, current)
    kind = data.kind if data.kind in _ids.KINDS else _ids.guess_kind(data.value)
    norm = _ids.normalize(kind, data.value)
    if not norm:
        return {"kind": kind, "normalized": None, "problem": None, "matches": []}
    candidates = {k: _ids.normalize(k, data.value) for k in _ids.KINDS}
    cols = {"imei": Device.imei, "vin": Device.vin, "hin": Device.hin, "serial": Device.serial}
    conds = [cols[k] == v for k, v in candidates.items() if v]
    known = [d.id for d in await _numbers.find(db, current.org_id, data.value)]     # old numbers too
    if known:
        conds.append(Device.id.in_(known))
    # 21: a vehicle can be found by its plate too (kept in custom_data)
    plate = _compact(data.value)
    if plate:
        conds += [_plate_col(k) == plate for k in PLATE_KEYS]
    rows = (await db.execute(select(Device).where(
        Device.org_id == current.org_id, or_(*conds)).limit(5))).scalars().all()
    today = await shop_today(db, current.org_id)
    owners = await _owners(db, current, [d.client_id for d in rows])
    mine = scoping.order_conds(await scoping.scope_for(db, current))
    matches = []
    for d in rows:
        owner = owners.get(d.client_id)
        last = (await db.execute(select(Order).where(
            Order.org_id == current.org_id, Order.device_id == d.id, *mine)
            .order_by(desc(Order.created_at)).limit(1))).scalars().first()
        jobs = (await db.execute(select(func.count()).select_from(Order).where(
            Order.org_id == current.org_id, Order.device_id == d.id, *mine))).scalar() or 0
        last_out = None
        if last:
            wu = last.warranty_until
            last_out = {"id": last.id, "order_number": last.order_number, "status": last.status,
                        "created_at": last.created_at.isoformat() if last.created_at else None,
                        "warranty_until": wu.isoformat() if wu else None,
                        "under_warranty": bool(wu and wu >= today)}
        matched_on = next((k for k in _ids.KINDS if candidates.get(k) and getattr(d, k) == candidates[k]),
                          "old number" if d.id in known else "plate")
        matches.append({
            "id": d.id, "matched_on": matched_on,
            "brand": d.brand, "model": d.model, "serial": d.serial, "imei": d.imei,
            "vin": d.vin, "hin": d.hin, "color": d.color, "watch_out": d.watch_out,
            "client": owner, "owner_type": d.owner_type,
            "same_client": bool(data.client_id and d.client_id == data.client_id),
            "jobs": jobs, "last_order": last_out})
    return {"kind": kind, "normalized": norm, "problem": _ids.problem(kind, norm), "matches": matches}


def typed_passcode(passcode: Optional[str]) -> str:
    code = (passcode or "").strip()
    if len(code) > 64 or not locked_codes.fits(code):
        raise HTTPException(422, "This passcode is too long to keep. Use a shorter one.")
    return code


def store_passcode(d: Device, passcode: Optional[str]) -> None:
    """J3 — keep the device's unlock code encrypted at rest (TOKEN_ENCRYPTION_KEY). Blank clears it."""
    from backend.services import crypto
    code = typed_passcode(passcode)
    if code:
        locked_codes.set_aside(d)
    d.passcode_enc = crypto.encrypt(code) if code else None


def absorb_custom_passcode(d: Device, typed: bool = True) -> None:
    """The phone template's "Passcode" field used to land in custom_data as plain text. Move it
    into the encrypted store (J3) so it never sits in clear or rides along in API responses.
    `typed`: the code came with this request. One saved long ago never stops another change: when it
    is too long for the locked field it is kept among the item's earlier codes."""
    cd = dict(d.custom_data or {})
    if "passcode" not in cd:
        return
    code = cd.pop("passcode")
    code = str(code or "").strip()
    if code and not typed and not locked_codes.fits(code):
        locked_codes.keep_earlier(d, code)
    elif code:
        store_passcode(d, code)
    d.custom_data = cd


def public_custom(cd: Optional[dict]) -> dict:
    """custom_data as the API shows it: never a plaintext passcode (older rows may still hold one)."""
    return {k: v for k, v in (cd or {}).items() if k != "passcode"}


def has_passcode(d) -> bool:
    return bool(getattr(d, "passcode_enc", None) or getattr(d, "passcode_earlier_enc", None) or str((getattr(d, "custom_data", None) or {}).get("passcode") or "").strip())


class PasscodeIn(BaseModel):
    passcode: Optional[str] = None


async def _device_for_passcode(db, current, asset_id: str) -> Device:
    """The device, if this person may see its passcode: anyone whose role sees every job, or a
    restricted role (own jobs / some locations / hidden statuses) only through a job on this
    device that they can see. The org-wide asset list would otherwise hand out every code."""
    from backend.services import scoping
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    role = await scoping.role_for(db, current)
    unrestricted = role is None or (
        (role.order_scope or "all") == "all" and (role.location_scope or "all") == "all"
        and not scoping._ids(getattr(role, "hidden_status_keys", None)))
    if not unrestricted:
        jobs = (await db.execute(select(Order).where(
            Order.device_id == d.id, Order.org_id == current.org_id))).scalars().all()
        if not any([await scoping.can_view_order(db, current, o) for o in jobs]):
            raise HTTPException(403, "You can only see passcodes for devices on your jobs")
    return d


@router.get("/lookup")
async def lookup(
    q: str = Query("", max_length=200),
    client_id: Optional[str] = None,
    kind: Optional[str] = Query(None, pattern="^(serial|vin|hin|imei)$"),     # the box it's typed in, for typo hints
    limit: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The item box on the work order. Empty: the chosen client's items (or the shop's newest). Typing
    searches every item in the shop by number, name or owner, the client's own first. ``exact`` is set
    when the text is a number an item already has, so it is used and not added twice."""
    from sqlalchemy.orm import defer

    from backend.services import scoping
    await _may_look_up(db, current)
    scope = await scoping.scope_for(db, current)
    text = q.strip()
    conds = [Device.org_id == current.org_id, Device.converted_to_part_id.is_(None),
             or_(Device.asset_status.is_(None), Device.asset_status != "written_off")]
    exact = [d.id for d in await _numbers.find(db, current.org_id, text)] if text else []
    if text:
        conds.append(or_(*_search_conds(current.org_id, text)))
    elif client_id:
        conds.append(Device.client_id == client_id)
    if scope.own_contacts:      # their own customers' items; anyone else's only by its full number
        conds.append(or_(Device.id.in_(exact), Device.client_id.in_(
            select(Client.id).where(Client.org_id == current.org_id, *scoping.client_conds(scope)))))
    order = [desc(Device.created_at), desc(Device.id)]
    if client_id:
        order.insert(0, desc(func.coalesce(Device.client_id == client_id, False)))
    if exact:
        order.insert(0, desc(Device.id.in_(exact)))
    rows = (await db.execute(select(Device).where(*conds).options(defer(Device.image_data))
                             .order_by(*order).limit(limit + 1))).scalars().all()
    more, rows = len(rows) > limit, rows[:limit]
    dids = [d.id for d in rows]
    owners = await _owners(db, current, [d.client_id for d in rows])
    with_img = set((await db.execute(select(Device.id).where(
        Device.id.in_(dids), Device.image_data.is_not(None), Device.image_data != ""))).scalars()) if dids else set()
    jobs: dict = {}
    if dids:       # past jobs this role may open, newest first
        for o in (await db.execute(scoping.scope_orders(
                select(Order).where(Order.org_id == current.org_id, Order.device_id.in_(dids)),
                await scoping.role_for(db, current), current).order_by(desc(Order.created_at)).limit(500))).scalars():
            jobs.setdefault(o.device_id, []).append(o)
    today = await shop_today(db, current.org_id)

    def warranty(d):
        last = next(iter(jobs.get(d.id, [])), None)
        wu = last.warranty_until if last else None
        return wu.isoformat() if wu and wu >= today else None
    return {"more": more, "problem": _ids.problem(kind, _ids.normalize(kind, text)) if kind and text else None, "items": [{
        "id": d.id, "brand": d.brand, "model": d.model, "asset_type": d.asset_type,
        "serial": d.serial, "imei": d.imei, "vin": d.vin, "hin": d.hin, "color": d.color,
        "is_generated_serial": bool(d.is_generated_serial), "watch_out": d.watch_out if not d.client_id or d.client_id in owners else None,
        "image_url": f"/api/assets/{d.id}/image" if d.id in with_img else None,
        "owner_type": d.owner_type, "client": owners.get(d.client_id), "has_passcode": has_passcode(d),
        "owner_hidden": bool(d.client_id and d.client_id not in owners),
        "same_client": bool(client_id and d.client_id == client_id), "exact": d.id in exact,
        "jobs": len(jobs.get(d.id, [])), "warranty_until": warranty(d),
        "recent_jobs": [{"id": o.id, "order_number": o.order_number, "status": o.status,
                         "created_at": o.created_at.isoformat() if o.created_at else None}
                        for o in jobs.get(d.id, [])[:3]]} for d in rows]}


class MergeIn(BaseModel):
    target_id: str
    source_ids: list[str] = Field(max_length=20)


@router.get("/duplicates")
async def duplicate_assets(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Items that show the same number, from before each number could be on one item only."""
    return {"groups": await _merge.duplicates(db, current.org_id)}


async def _may_merge(db, current, rows) -> bool:
    """Every item must be at a location, and of a customer, this person may act on. Returns whether
    they may see the items' unlock codes (only a role without record limits)."""
    from backend.services import scoping
    from backend.services.auth import check_location_access
    scope = await scoping.scope_for(db, current)
    for r in rows:
        await check_location_access(db, current, r["location_id"])
    if scope.own_contacts:
        theirs = {r["client_id"] for r in rows if r["client_id"]}
        if theirs - set(await _owners(db, current, theirs)):
            raise scoping.forbid(scoping.OUT_OF_SCOPE_CLIENT)
    return scope.full


@router.post("/merge/preview")
async def merge_preview(
    data: MergeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    target, sources = await _merge.load(db, current.org_id, data.target_id, data.source_ids)
    await _may_merge(db, current, [target, *sources])
    return await _merge.preview(db, current.org_id, data.target_id, data.source_ids)


@router.post("/merge")
async def merge_assets(
    data: MergeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Join duplicate items: their jobs and history move to the one kept. Can be undone."""
    target, sources = await _merge.load(db, current.org_id, data.target_id, data.source_ids)
    codes = await _may_merge(db, current, [target, *sources])
    log_id = await _merge.merge(db, current.org_id, current.id, data.target_id, data.source_ids, passcode=codes)
    return {"ok": True, "target_id": data.target_id, "merge_log_id": log_id}


@router.post("/merge/{log_id}/undo")
async def undo_merge_assets(
    log_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    await _may_merge(db, current, await _merge.places(db, current.org_id, log_id))
    return {"ok": True, "restored": await _merge.undo(db, current.org_id, current.id, log_id)}


@router.get("/{asset_id}/sticker")
async def asset_sticker(
    asset_id: str,
    number: Optional[str] = Query(None, pattern="^(serial|vin|hin|imei)$"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """A small sticker (50 × 30 mm) with a QR code of one of the item's numbers. Scanning it opens the item."""
    from html import escape

    from backend.models import Organisation
    from backend.services.codes import qr_svg
    await _may_look_up(db, current)
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    kind = number or next((k for k in ("serial", "vin", "hin", "imei") if getattr(d, k)), "serial")
    if number is None:
        await _numbers.ensure_number(db, d)
        await db.commit()
        await db.refresh(d)
    value = getattr(d, kind)
    if not value:
        raise HTTPException(422, f"This item has no {'serial' if kind == 'serial' else kind.upper()} to print")
    shop = (await db.execute(select(Organisation.name).where(Organisation.id == current.org_id))).scalar_one_or_none()
    name = " ".join(x for x in (d.brand, d.model) if x) or d.asset_type or ""
    label = "Item number" if kind == "serial" and d.is_generated_serial else _numbers.LABELS[kind]
    css = ("@page{size:50mm 30mm;margin:0}html,body{margin:0;padding:0}*{box-sizing:border-box}"
           "body{width:50mm;height:30mm;overflow:hidden;font-family:Arial,sans-serif;color:#000;display:flex;"
           "align-items:center;gap:2mm;padding:2mm}.q{flex:0 0 21mm}.q svg{display:block;width:21mm;height:21mm}"
           ".t{min-width:0;flex:1}.s{font-size:6.5pt;line-height:1.2;max-height:2.4em;overflow:hidden}"
           ".l{font-size:6pt;margin-top:1.2mm}.n{font-weight:700;line-height:1.15;word-break:break-all}")
    size = 11 if len(value) <= 12 else 9 if len(value) <= 20 else 7
    return {"number": value, "html": (
        f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>"
        f"<div class='q'>{qr_svg(value)}</div><div class='t'><div class='s'>{escape(shop or '')}</div>"
        f"<div class='l'>{label}</div><div class='n' style='font-size:{size}pt'>{escape(value)}</div>"
        f"<div class='s'>{escape(name)}</div></div></body></html>")}


@router.get("/{asset_id}/passcode")
async def reveal_passcode(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_asset_info")),
):
    """J3 — show the device's unlock code to a technician who needs it. Every look is logged."""
    from backend.services import audit
    d = await _device_for_passcode(db, current, asset_id)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="asset.passcode_viewed",
                       entity_type="asset", entity_id=d.id)
    await db.commit()
    legacy = str((d.custom_data or {}).get("passcode") or "").strip() or None   # pre-J3 plaintext field
    out = {"passcode": locked_codes.code_of(d) if d.passcode_enc else legacy,
           "earlier": locked_codes.earlier(d)}      # other codes known for it, from older jobs
    if locked_codes.unreadable(d):
        out.update(passcode=None, unreadable=True)      # saved, but the server's key for it is missing
    return out


@router.put("/{asset_id}/passcode")
async def set_passcode(
    asset_id: str,
    data: PasscodeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    from backend.services import audit
    d = await _device_for_passcode(db, current, asset_id)
    store_passcode(d, data.passcode)
    if not d.passcode_enc:
        d.passcode_earlier_enc = None       # removing the passcode removes every code kept for the item
    d.custom_data = public_custom(d.custom_data)     # a set or a clear also drops any old plaintext copy
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="asset.passcode_set",
                       entity_type="asset", entity_id=d.id, diff={"cleared": not d.passcode_enc})
    await db.commit()
    return {"ok": True, "has_passcode": bool(d.passcode_enc)}


@router.get("/{asset_id}")
async def get_asset(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_asset_info")),
):
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    # full work-order history for this asset — SEC-05: the jobs this role may open, as the job list
    from backend.services import scoping
    orders = (await db.execute(scoping.scope_orders(
        select(Order).where(Order.device_id == asset_id, Order.org_id == current.org_id),
        await scoping.role_for(db, current), current)
        .order_by(desc(Order.created_at))
    )).scalars().all()
    owner = None
    client_balance = None
    if d.owner_type == "client" and d.client_id:
        c = (await db.execute(select(Client).where(Client.id == d.client_id))).scalar_one_or_none()
        owner = c.name if c else None
        if c is not None:
            # The owner's balance is contact info (hidden without can_view_client_info), and when the
            # owner is a supplier it is supplier money (price OR finance). Null it — AssetDrawer shows
            # "Not available" — rather than leak it to a role with neither right.
            from backend.models import Supplier
            from backend.services.auth import has_perm
            from backend.services.redact import can_see_supplier_money
            if not await has_perm(db, current, "can_view_client_info"):
                client_balance = None
            else:
                is_supplier = (await db.execute(select(Supplier.id).where(
                    Supplier.org_id == current.org_id, Supplier.client_id == c.id))).first() is not None
                if is_supplier and not await can_see_supplier_money(db, current):
                    client_balance = None
                else:
                    client_balance = float(c.balance or 0)
    elif d.owner_type == "company":
        owner = "Company"
    res = _ser(d, len(orders), owner)
    await _hide_cost(db, current, res)
    res["client_balance"] = client_balance      # build 126: show the owner's balance inline
    res["history"] = [{
        "id": o.id, "order_number": o.order_number, "status": o.status,
        "total": o.total, "created_at": o.created_at.isoformat() if o.created_at else None,
    } for o in orders]
    return res


class AssetUpdate(BaseModel):
    asset_type: Optional[str] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    imei: Optional[str] = None
    vin: Optional[str] = None
    hin: Optional[str] = None
    color: Optional[str] = None
    condition: Optional[str] = None
    client_id: Optional[str] = None
    owner_type: Optional[str] = None
    image_data: Optional[str] = None   # Build 144ai: asset photo (data URL)
    watch_out: Optional[str] = None    # Build 144ag: prominent per-asset warning


@router.get("/{asset_id}/image")
async def get_asset_image(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The asset photo as an image, so lists and the board can reference it by URL instead
    of inlining base64 on every row."""
    import base64
    import binascii

    from fastapi import Response

    from backend.routers.media import safe_media_response
    data = (await db.execute(select(Device.image_data).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not data or not data.startswith("data:") or "," not in data:
        raise HTTPException(404, "No photo")
    head, b64 = data[5:].split(",", 1)
    mime = head.split(";", 1)[0] or "application/octet-stream"
    try:
        raw = base64.b64decode(b64, validate=False) if ";base64" in head else b64.encode()
    except (binascii.Error, ValueError):
        raise HTTPException(404, "No photo")
    kw = safe_media_response(raw, mime, "asset")
    kw["headers"]["Cache-Control"] = "private, max-age=300"
    return Response(content=raw, **kw)


@router.put("/{asset_id}")
async def update_asset(
    asset_id: str,
    data: AssetUpdate,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Build 126 — edit an asset's identity fields. Gated by inventory-manage rights so
    only staff with access can change them. Client-owned assets are tenant-checked via the
    owning client; a re-owner (We ↔ Client) is allowed with a valid client."""
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    # tenancy: a client-owned asset must belong to a client in this org
    if d.client_id:
        owner = (await db.execute(select(Client).where(
            Client.id == d.client_id, Client.org_id == current.org_id))).scalar_one_or_none()
        if not owner:
            raise HTTPException(404, "Asset not found")
    payload = data.model_dump(exclude_unset=True)
    if payload.get("image_data"):
        payload["image_data"] = await _media.inline_photo(payload["image_data"])   # PERF-22
    if not await has_perm(db, current, "can_see_asset_cost"):
        payload.pop("purchase_price", None)          # a cost they never saw stays as it was
    if payload.get("owner_type") == "client" and not (payload.get("client_id") or d.client_id):
        raise HTTPException(400, "Pick the customer who owns this asset")
    if d.client_id and "client_id" in payload and not payload["client_id"] \
            and payload.get("owner_type", d.owner_type) != "company":
        raise HTTPException(400, "Pick the customer who owns this item, or set the owner to Company.")
    if "client_id" in payload and payload["client_id"]:
        c = (await db.execute(select(Client).where(
            Client.id == payload["client_id"], Client.org_id == current.org_id))).scalar_one_or_none()
        if not c:
            raise HTTPException(404, "Contact not found")
    if payload.get("owner_type") == "company":
        payload["client_id"] = None
    if "client_id" in payload or "owner_type" in payload:
        to = payload.pop("client_id", d.client_id)
        await change_owner(db, current, d, to if payload.pop("owner_type", "client" if to else d.owner_type) == "client" else None)
    for k, v in payload.items():
        setattr(d, k, v)
    absorb_custom_passcode(d, typed="custom_data" in payload)
    _ids.tidy_device(d)
    if "brand" in payload or "model" in payload:
        d.brand, d.model = await _cat.canonical(db, current.org_id, d.template_key, d.brand, d.model)
    await db.commit()
    await db.refresh(d)
    order_count = (await db.execute(select(func.count()).select_from(Order)
                   .where(Order.device_id == asset_id))).scalar() or 0
    owner_name = None
    if d.owner_type == "client" and d.client_id:
        oc = (await db.execute(select(Client).where(Client.id == d.client_id))).scalar_one_or_none()
        owner_name = oc.name if oc else None
    elif d.owner_type == "company":
        owner_name = "Company"
    res = _ser(d, order_count, owner_name)
    await _hide_cost(db, current, res)
    return res


@router.get("/{asset_id}/movements")
async def asset_movements(
    asset_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_asset_info")),
):
    """Full lifecycle log for the asset's History tab: creation, transfers, write-offs,
    ownership changes and zone moves — each with who, when and detail."""
    from backend.models import AssetMovement
    from backend.models import Employee as Emp
    if not (await db.execute(select(Device.id).where(
            Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(404, "Asset not found")
    rows = (await db.execute(
        select(AssetMovement).where(AssetMovement.asset_id == asset_id)
        .order_by(desc(AssetMovement.moved_at)))).scalars().all()
    who = {}
    ids = {r.created_by_id for r in rows if r.created_by_id}
    if ids:
        for e in (await db.execute(select(Emp).where(Emp.id.in_(ids)))).scalars().all():
            who[e.id] = e.name
    owners = await _owners(db, current, [z[7:] for r in rows for z in (r.from_zone, r.to_zone)
                                         if z and z.startswith("client:")])

    def place(z):       # owners are kept by id (_owner_ref); a person outside this role's access isn't named
        return owners.get(z[7:], {}).get("name", "Another customer") if z and z.startswith("client:") else z
    return {"items": [{
        "event_type": r.event_type or "zone",
        "from_zone": place(r.from_zone), "to_zone": place(r.to_zone),
        "status_key": r.status_key, "note": r.note,
        "by": who.get(r.created_by_id),
        "at": r.moved_at.isoformat() if r.moved_at else None,
    } for r in rows]}


async def _log_asset(db, org_id, asset_id, event_type, *, from_zone=None, to_zone=None,
                     note=None, by=None):
    from backend.models import AssetMovement
    db.add(AssetMovement(org_id=org_id, asset_id=asset_id, event_type=event_type,
                         from_zone=from_zone, to_zone=to_zone, note=note, created_by_id=by))


def _owner_ref(d) -> str:
    """An owner as the history keeps it: who, not their name, so erasing a person leaves no copy here.
    asset_movements() shows the name."""
    return f"client:{d.client_id}" if d.client_id else "Company" if d.owner_type == "company" else "No customer"


async def change_owner(db, current, d: Device, client_id: Optional[str], *, event: str = "owner",
                       note: Optional[str] = None) -> None:
    """Hand the item to another client (None = the company), with who had it before in its history."""
    if client_id == d.client_id and d.owner_type == ("client" if client_id else "company") and event == "owner":
        return
    from backend.services.auth import check_location_access
    await check_location_access(db, current, d.location_id)
    before = _owner_ref(d)
    if client_id and not (await db.execute(select(Client.id).where(
            Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(404, "Contact not found")
    d.client_id, d.owner_type = client_id or None, "client" if client_id else "company"
    await _log_asset(db, current.org_id, d.id, event, from_zone=before, to_zone=_owner_ref(d),
                     note=note, by=current.id)


class TransferIn(BaseModel):
    to_client_id: Optional[str] = None     # transfer to a client (or None → company)
    to_location_id: Optional[str] = None
    note: Optional[str] = None


@router.post("/{asset_id}/transfer", status_code=201)
async def transfer_asset(
    asset_id: str, data: TransferIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Move an asset between owners/locations, logging the transfer."""
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    # Audit SEC-06: a location-scoped role moves only assets at, and to, its own locations.
    from backend.services.auth import check_location_access
    await check_location_access(db, current, d.location_id)
    await check_location_access(db, current, data.to_location_id)
    await change_owner(db, current, d, data.to_client_id, event="transfer", note=data.note)
    if data.to_location_id:
        d.location_id = data.to_location_id
    await db.commit()
    return {"ok": True, "owner_type": d.owner_type}


class WriteOffIn(BaseModel):
    note: Optional[str] = None


@router.post("/{asset_id}/write-off", status_code=201)
async def write_off_asset(
    asset_id: str, data: WriteOffIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Mark an asset written off (damaged/lost/scrapped), logging the event."""
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    if d.asset_status == "written_off":
        raise HTTPException(409, "Already written off")
    prev = d.asset_status
    d.asset_status = "written_off"
    await _log_asset(db, current.org_id, asset_id, "writeoff",
                     from_zone=prev, to_zone="written_off", note=data.note, by=current.id)
    await db.commit()
    return {"ok": True}


class ConvertIn(BaseModel):
    sku: Optional[str] = None
    sale_price: float = 0.0
    location_id: Optional[str] = None


@router.post("/{asset_id}/convert-to-product", status_code=201)
async def convert_to_product(
    asset_id: str,
    data: ConvertIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_convert_asset_to_product")),
):
    """Orderry: turn a non-sellable company asset into a sellable product (stock)."""
    d = (await db.execute(select(Device).where(
        Device.id == asset_id, Device.org_id == current.org_id))).scalar_one_or_none()
    if not d:
        raise HTTPException(404, "Asset not found")
    if d.owner_type != "company":
        raise HTTPException(400, "Only company-owned assets can be converted to products")
    from backend.services import conversion, product_codes
    await product_codes.ensure_sku_free(db, current.org_id, data.sku)
    part, _conv = await conversion.asset_to_product(
        db, current, device_id=d.id, sku=data.sku, sell_price=data.sale_price, location_id=data.location_id)
    return {"ok": True, "part_id": part.id, "name": part.name}


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
