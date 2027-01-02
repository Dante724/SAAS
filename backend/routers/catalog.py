"""
Catalog — the Services & Labors directory, plus a unified search that the
work-order line editor uses to pick either a service or a product (part).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.db.database import get_db
from backend.models import Employee, Part, Service
from backend.services.auth import get_current_employee, has_perm, require_perm
from backend.core import paging as _paging
from backend.core.likes import contains as _contains
from backend.services.redact import can_see_costs, can_see_prices, hide_prices
from backend.services.money import check_money, org_price_decimals, round_price
from backend.services.stock_rows import is_tracked
from backend.services.commission_input import (
    check_commission_amount, check_commission_basis, check_commission_calc_type)

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


MAX_CODE_DATA = 512


@router.get("/code.svg")
async def render_code_svg(
    data: str, type: str = "code128", height: int = 48,
    current: Employee = Depends(get_current_employee),
):
    """Build 144ef — the single app-wide barcode/QR image source. Renders any
    value as a real Code128, EAN-13, UPC-A or QR SVG (reusing the same generator the label/print
    engine uses), so Products, Services, Work orders, etc. all show identical codes."""
    from backend.services.codes import BARCODE_TYPES, barcode_svg
    data = (data or "").strip()
    if not data:
        raise HTTPException(400, "data is required")
    if len(data) > MAX_CODE_DATA:      # a QR holds ~2.9 KB at best; refuse before the encoder churns
        raise HTTPException(422, f"Codes hold at most {MAX_CODE_DATA} characters")
    if type not in BARCODE_TYPES:
        raise HTTPException(400, f"type must be one of {'|'.join(BARCODE_TYPES)}")
    try:                     # opa: EAN-13 / UPC-A are validated (check digit, length)
        svg = barcode_svg(data, type, height=max(16, min(height, 160)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return Response(content=svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "private, max-age=86400"})   # signed-in only: no shared caches


class ServiceIn(BaseModel):
    name: str
    description: str = ""                # 144ee
    category: Optional[str] = None
    category_id: Optional[str] = None
    is_labor: bool = False              # 144ee: Labor vs Service
    unit: str = "pc"                    # 144ee: unit of measurement
    price: float = 0.0
    cost_price: float = 0.0
    duration_min: int = 60             # 144ee: surfaced (drives appointment slot length)
    flat_rate: bool = False            # 144ax G3: bill booked hours × rate
    warranty_days: int = 0
    barcode: Optional[str] = None
    bookable: bool = True              # 144ee: show on public appointment page
    allowed_employee_ids: list = []   # 144ek: who can perform (empty = all)
    required_resource_types: list = []# 144ek: resource types this service needs

    # QA 2026-10-31 B: negative / absurd numbers used to be stored (or silently clamped).
    @field_validator("price")
    @classmethod
    def _price(cls, v):
        if v is not None and v < 0:
            raise ValueError("A service price can't be negative. Use a discount on the job instead.")
        return check_money(v)

    @field_validator("cost_price")
    @classmethod
    def _cost(cls, v):
        return check_money(v)

    @field_validator("duration_min")
    @classmethod
    def _duration(cls, v):
        if v is not None and not 0 <= v <= 7 * 24 * 60:
            raise ValueError("Duration must be between 0 and 10080 minutes")
        return v

    @field_validator("warranty_days")
    @classmethod
    def _warranty(cls, v):
        if v is not None and not 0 <= v <= 36500:
            raise ValueError("Warranty days must be between 0 and 36500")
        return v


def _ser(s: Service, cat_names: Optional[dict] = None) -> dict:
    from backend.services.margin import unit_margin_pct
    margin = unit_margin_pct(s.price, None, s.cost_price)   # a service has no average cost
    cat_name = (cat_names or {}).get(s.category_id) if s.category_id else None
    return {
        "id": s.id, "name": s.name, "description": getattr(s, "description", "") or "",
        "category": cat_name or s.category,     # the picked category wins over old free text
        "category_id": s.category_id,
        "category_name": cat_name,
        "is_labor": getattr(s, "is_labor", False), "unit": getattr(s, "unit", "pc") or "pc",
        "price": s.price, "cost_price": s.cost_price,
        "duration_min": getattr(s, "duration_min", 60),
        "flat_rate": getattr(s, "flat_rate", False),
        "warranty_days": s.warranty_days, "barcode": s.barcode,
        "bookable": getattr(s, "bookable", True),
        "allowed_employee_ids": getattr(s, "allowed_employee_ids", None) or [],
        "required_resource_types": getattr(s, "required_resource_types", None) or [],
        "margin_pct": margin, "active": s.active,
    }


async def _own_employee_ids(db, org_id, ids) -> list:
    """Every id must be one of this org's employees (a service can't name another shop's
    staff as the people allowed to perform it). Returns them de-duplicated, in order."""
    want = [str(i) for i in (ids or []) if i]
    if not want:
        return []
    own = set((await db.execute(select(Employee.id).where(
        Employee.org_id == org_id, Employee.id.in_(want)))).scalars().all())
    bad = [i for i in want if i not in own]
    if bad:
        raise HTTPException(400, "Unknown employee in allowed_employee_ids")
    return list(dict.fromkeys(want))


def _clean_resource_types(kinds) -> list:
    """Free-form resource kinds (bay, room, "Lift"…): trimmed, de-duplicated, capped."""
    out = [str(k).strip()[:40] for k in (kinds or []) if str(k or "").strip()]
    return list(dict.fromkeys(out))[:20]


async def _service_cat_names(db, org_id) -> dict:
    from backend.models import Category
    rows = (await db.execute(select(Category).where(
        Category.org_id == org_id, Category.entity_type == "service"))).scalars().all()
    return {c.id: c.name for c in rows}


async def _set_service_category(db, org_id, s: Service, category_id: Optional[str]) -> None:
    """Put a service in one of this shop's service categories; its text category follows."""
    from backend.models import Category
    from backend.services.owned import get_owned_or_404
    if (category_id or None) == s.category_id:
        return
    if category_id:
        cat = await get_owned_or_404(db, Category, category_id, org_id, "category",
                                     extra=(Category.entity_type == "service",))
        s.category_id, s.category = cat.id, cat.name[:100]
    else:
        s.category_id = s.category = None


# ── Services directory CRUD ──────────────────────────

@router.get("/services")
async def list_services(
    search: Optional[str] = None,
    category: Optional[str] = None,
    category_id: Optional[str] = None,
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_labors")),
):
    limit = _paging.clamp(limit)
    q = select(Service).where(Service.org_id == current.org_id, Service.active == True)  # noqa: E712
    if search:
        q = q.where(_contains(Service.name, search))
    if category:
        from backend.models import Category
        q = q.where(or_(and_(Service.category_id.is_(None), Service.category == category),
                        Service.category_id.in_(select(Category.id).where(
                            Category.org_id == current.org_id, Category.name == category))))
    if category_id:       # with everything filed below it
        from backend.routers.catalog_products import category_and_below
        q = q.where(Service.category_id.in_(await category_and_below(db, current.org_id, category_id)))
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(Service.name, Service.id).offset(skip).limit(limit))).scalars().all()
    names = await _service_cat_names(db, current.org_id)
    items = [_ser(s, names) for s in rows]
    if not await can_see_prices(db, current, till=True):
        items = [hide_prices(i) for i in items]
    return {"total": total, "items": items, "skip": skip, "limit": limit}


@router.post("/services", status_code=201)
async def create_service(
    data: ServiceIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_labors")),
):
    """One Idempotency-Key per opened form: a double click or a retry gets the first service back."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "services.create", data.model_dump(),
                          lambda: _create_service(data, db, current))


async def _create_service(data: ServiceIn, db: AsyncSession, current: Employee) -> dict:
    if not data.name.strip():
        raise HTTPException(400, "Name is required")
    dp = await org_price_decimals(db, current.org_id)     # QA 2026-10-31 B: round at write time
    s = Service(
        org_id=current.org_id, name=data.name.strip(), description=(data.description or "")[:2000],
        category=data.category,
        is_labor=data.is_labor, unit=(data.unit or "pc")[:24],
        price=round_price(data.price, dp), cost_price=round_price(data.cost_price, dp) if await can_see_costs(db, current) else 0,
        duration_min=max(0, data.duration_min or 0), flat_rate=data.flat_rate,
        warranty_days=max(0, data.warranty_days or 0), barcode=(data.barcode or "").strip() or None,
        bookable=data.bookable,
        allowed_employee_ids=await _own_employee_ids(db, current.org_id, data.allowed_employee_ids),
        required_resource_types=_clean_resource_types(data.required_resource_types),
    )
    await _set_service_category(db, current.org_id, s, data.category_id)
    db.add(s)
    await db.commit()
    await db.refresh(s)
    return _ser(s, await _service_cat_names(db, current.org_id))


@router.put("/services/{service_id}")
async def update_service(
    service_id: str, data: ServiceIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_labors")),
):
    s = (await db.execute(select(Service).where(Service.id == service_id, Service.org_id == current.org_id))).scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Service not found")
    # A1: only write what the caller sent. A partial body (an older client, a quick toggle)
    # must never reset warranty, barcode, booking rules etc. to their defaults.
    sent = data.model_fields_set
    if not data.name.strip():
        raise HTTPException(400, "Name is required")
    s.name = data.name.strip()
    if "description" in sent:
        s.description = (data.description or "")[:2000]
    if "category_id" in sent:
        await _set_service_category(db, current.org_id, s, data.category_id)
    if "category" in sent and "category_id" not in sent and not s.category_id:
        s.category = data.category          # free text, only while no category is picked
    if "is_labor" in sent:
        s.is_labor = data.is_labor
    if "unit" in sent:
        s.unit = (data.unit or "pc")[:24]
    dp = await org_price_decimals(db, current.org_id)     # QA 2026-10-31 B: round at write time
    sees_prices = await can_see_prices(db, current, till=True)
    if "price" in sent and sees_prices:     # a form that showed no price can't wipe it
        s.price = round_price(data.price, dp)
    if "cost_price" in sent and await can_see_costs(db, current):
        s.cost_price = round_price(data.cost_price, dp)
    if "duration_min" in sent:
        s.duration_min = max(0, data.duration_min or 0)
    if "flat_rate" in sent:
        s.flat_rate = data.flat_rate
    if "warranty_days" in sent:
        s.warranty_days = max(0, data.warranty_days or 0)
    if "barcode" in sent:
        s.barcode = (data.barcode or "").strip() or None
    if "bookable" in sent:
        s.bookable = data.bookable
    if "allowed_employee_ids" in sent:
        s.allowed_employee_ids = await _own_employee_ids(db, current.org_id, data.allowed_employee_ids)
    if "required_resource_types" in sent:
        s.required_resource_types = _clean_resource_types(data.required_resource_types)
    await db.commit()
    out = _ser(s, await _service_cat_names(db, current.org_id))
    return out if sees_prices else hide_prices(out)


@router.delete("/services/{service_id}")
async def delete_service(
    service_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_labors")),
):
    s = (await db.execute(select(Service).where(Service.id == service_id, Service.org_id == current.org_id))).scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Service not found")
    # 144co: don't let a delete silently orphan a job kit, plan, appointment or suggestion that uses it.
    from backend.services.catalog_links import catalog_usage, usage_sentence
    used = await catalog_usage(db, current.org_id, "service", service_id)
    if used:
        raise HTTPException(409, f"This service is used in {usage_sentence(used)}. Remove it there first.")
    s.active = False
    await db.commit()
    return {"ok": True}


# ── Service exceptional commissions (Orderry parity) ──
# Per-employee (or all-staff) commission rules scoped to one service. Persisted as
# service-level CommissionRule rows; the payroll engine prefers them for that
# service's labor lines over category/generic rules.

class ServiceCommissionIn(BaseModel):
    employee_id: Optional[str] = None      # None = applies to all staff
    calc_type: str = "percent"             # percent|flat ("fixed" = flat, as on discounts)
    amount: float = 0                       # % (0-100) or flat money
    percent_basis: str = "total"           # total|margin

    # QA 2026-10-31 B: "fixed" was saved as percent, 150% accepted and an unknown basis
    # silently became "total". One shared check (also used by payroll rules).
    @field_validator("calc_type")
    @classmethod
    def _calc(cls, v):
        return check_commission_calc_type(v)

    @field_validator("percent_basis")
    @classmethod
    def _basis(cls, v):
        return check_commission_basis(v)

    @field_validator("amount")
    @classmethod
    def _amount(cls, v, info):
        return check_commission_amount(info.data.get("calc_type"), v)


def _ser_svc_comm(r) -> dict:
    return {"id": r.id, "employee_id": r.employee_id, "calc_type": r.calc_type,
            "amount": float(r.amount or 0), "percent_basis": r.percent_basis}


@router.get("/services/{service_id}/commissions")
async def list_service_commissions(
    service_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import CommissionRule
    from backend.services.owned import get_owned_or_404
    await get_owned_or_404(db, Service, service_id, current.org_id, "service")
    rows = (await db.execute(select(CommissionRule).where(
        CommissionRule.org_id == current.org_id, CommissionRule.rule_level == "service",
        CommissionRule.service_id == service_id, CommissionRule.active == True))).scalars().all()  # noqa: E712
    return {"items": [_ser_svc_comm(r) for r in rows]}


@router.post("/services/{service_id}/commissions", status_code=201)
async def add_service_commission(
    service_id: str, data: ServiceCommissionIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_config_exceptional_commissions")),
):
    from decimal import Decimal
    from backend.models import CommissionRule
    from backend.services.payroll_views import assert_not_self_commission
    s = (await db.execute(select(Service).where(
        Service.id == service_id, Service.org_id == current.org_id))).scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Service not found")
    # B-07: the 'special commissions' right lets a manager write service rules, but not one that
    # pays them (nor an all-staff rule, which pays them too) — only the owner may.
    await assert_not_self_commission(db, current, data.employee_id)
    r = CommissionRule(
        org_id=current.org_id, name=f"{s.name} commission", event="labor_performed",
        rule_level="service", service_id=service_id, employee_id=data.employee_id,
        calc_type=data.calc_type, percent_basis=data.percent_basis,
        amount=Decimal(str(data.amount or 0)), calc_timing="on_close")
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return _ser_svc_comm(r)


@router.delete("/services/{service_id}/commissions/{rule_id}")
async def delete_service_commission(
    service_id: str, rule_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_config_exceptional_commissions")),
):
    from backend.models import CommissionRule
    from backend.services.payroll_views import assert_not_self_commission
    r = (await db.execute(select(CommissionRule).where(
        CommissionRule.id == rule_id, CommissionRule.org_id == current.org_id,
        CommissionRule.service_id == service_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Commission rule not found")
    # B-07: removing a rule that pays you is the same self-deal as writing one.
    await assert_not_self_commission(db, current, r.employee_id)
    await db.delete(r)
    await db.commit()
    return {"ok": True}


# ── Unified search for the line editor ───────────────

@router.get("/search")
async def catalog_search(
    q: str = "",
    type: str = "all",   # all | service | product
    device_id: str = "",   # 144jt: when set, flag products that fit this device
    limit: int = 8,        # 144da: browse mode (job-kit picker) asks for more
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Return services and/or products matching the query, for the
    'Service, labor, or product' field in a work order."""
    out = []

    dev_brand = dev_model = None
    if device_id:
        from backend.models import Device
        dev = (await db.execute(select(Device).where(
            Device.id == device_id, Device.org_id == current.org_id))).scalar_one_or_none()
        if dev:
            dev_brand, dev_model = dev.brand, dev.model

    if type in ("all", "service"):
        sq = select(Service).where(Service.org_id == current.org_id, Service.active == True)  # noqa: E712
        if q:
            sq = sq.where(or_(_contains(Service.name, q), Service.barcode == q))
        services = (await db.execute(sq.order_by(Service.name).limit(max(1, min(limit, 200))))).scalars().all()
        cat_names = await _service_cat_names(db, current.org_id)
        for s in services:
            out.append({
                "kind": "service", "ref_id": s.id, "name": s.name,
                "category": cat_names.get(s.category_id) or s.category, "price": s.price, "cost_price": s.cost_price,
                "available": None,
            })

    if type in ("all", "product"):
        pq = select(Part).where(Part.org_id == current.org_id, Part.active == True).options(selectinload(Part.stock_levels))  # noqa: E712
        if q:
            from backend.services import product_codes
            pq = pq.where(or_(_contains(Part.name, q), _contains(Part.sku, q), Part.barcode == q,
                              _contains(Part.mpn, q), Part.id.in_(product_codes.barcode_part_ids(current.org_id, q))))
        parts = (await db.execute(pq.order_by(Part.name).limit(max(1, min(limit, 200))))).scalars().all()
        for p in parts:
            avail = sum(sl.qty_available for sl in p.stock_levels)
            item = {
                "kind": "product", "ref_id": p.id, "name": p.name,
                "category": p.category, "price": p.sell_price, "cost_price": p.cost_price,
                "repair_price": (p.repair_price or 0) or p.sell_price,  # 144bk: WO price
                # None: no quantity is kept for it (Track inventory off)
                "available": avail if is_tracked(p) else None, "track_inventory": is_tracked(p), "sku": p.sku, "mpn": p.mpn,
            }
            if dev_brand:
                from backend.services.compatibility import part_fits
                item["fits"] = part_fits(p.compatibility_json, dev_brand, dev_model)
            out.append(item)

    # Bundles ride the same picker: one pick explodes into components on the order.
    if type in ("all", "bundle"):
        from backend.models import Bundle, BundleComponent
        bq = select(Bundle).where(Bundle.org_id == current.org_id, Bundle.active == True)  # noqa: E712
        if q:
            bq = bq.where(_contains(Bundle.name, q))
        from backend.services.batching import names_by_id, rows_by
        bundles = (await db.execute(bq.order_by(Bundle.name).limit(5))).scalars().all()
        comps_by = await rows_by(db, BundleComponent, BundleComponent.bundle_id, [b.id for b in bundles])
        all_comps = [c for cs in comps_by.values() for c in cs]
        part_price = await names_by_id(db, Part.id, Part.sell_price,
                                       [c.ref_id for c in all_comps if c.ref_type == "product"],
                                       org_col=Part.org_id, org_id=current.org_id)
        svc_price = await names_by_id(db, Service.id, Service.price,
                                      [c.ref_id for c in all_comps if c.ref_type != "product"],
                                      org_col=Service.org_id, org_id=current.org_id)
        for b in bundles:
            comps = comps_by.get(b.id, [])
            price = b.price
            if b.price_mode == "sum":
                total = 0.0
                for c in comps:
                    prices = part_price if c.ref_type == "product" else svc_price
                    total += (prices.get(c.ref_id) or 0) * c.qty
                price = q2(total)
            out.append({"kind": "bundle", "ref_id": b.id, "name": b.name,
                        "category": "Job Kit", "price": price, "cost_price": 0,
                        "available": None, "components": len(comps)})

    if not await has_perm(db, current, "can_view_item_prices"):
        for it in out:          # the line takes the catalog price server-side (orders.add_line)
            for k in ("price", "repair_price"):
                it.pop(k, None)
    return {"items": out}


# ── Taxes (named, reusable rates) ────────────────────
from backend.models import Tax
from backend.services.money import q2
from backend.services.tax import job_stack, set_default_tax


class TaxIn(BaseModel):
    name: str
    rate: float = 0.0
    mode: str = "imposed"   # included|imposed
    is_default: bool = False
    code: Optional[str] = None
    name_for_document: Optional[str] = None
    location_scope: str = "all"
    location_ids: list[str] = []

    # QA 2026-10-31 B: a 150% / -7% rate or mode "sideways" used to be stored as sent.
    @field_validator("rate")
    @classmethod
    def _rate(cls, v):
        if v is None or not 0 <= v <= 100:
            raise ValueError("Tax rate must be between 0 and 100%")
        return v

    @field_validator("mode")
    @classmethod
    def _mode(cls, v):
        if v not in ("included", "imposed"):
            raise ValueError("Tax mode must be included or imposed")
        return v

    @field_validator("location_scope")
    @classmethod
    def _scope(cls, v):
        if v not in ("all", "selected"):
            raise ValueError("location_scope must be all or selected")
        return v

def _ser_tax(t: Tax, default_id: Optional[str]) -> dict:
    """is_default comes from the job tax stack (its first tax), never the stored flag."""
    import json as _j
    return {"id": t.id, "name": t.name, "rate": t.rate, "mode": t.mode,
            "code": t.code, "name_for_document": t.name_for_document,
            "location_scope": t.location_scope,
            "location_ids": _j.loads(t.location_ids or "[]"),
            "is_default": t.id == default_id, "active": t.active}

async def _sync_default_flags(db: AsyncSession, org_id: str) -> None:
    """The stored is_default flag follows the job tax stack (its first tax is the default), so
    code that still reads the flag (shop_setup.ensure_default_on_stack, the backfill) agrees."""
    await db.flush()
    stack = await job_stack(db, org_id)
    first = stack[0] if stack else None
    for row in (await db.execute(select(Tax).where(Tax.org_id == org_id))).scalars().all():
        row.is_default = row.id == first


@router.get("/taxes")
async def list_taxes(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(
        select(Tax).where(Tax.org_id == current.org_id, Tax.active == True)  # noqa: E712
        .order_by(Tax.name)
    )).scalars().all()
    stack = await job_stack(db, current.org_id)
    return {"items": [_ser_tax(t, stack[0] if stack else None) for t in rows]}

@router.post("/taxes", status_code=201)
async def create_tax(
    data: TaxIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    if not data.name.strip():
        raise HTTPException(400, "Name is required")
    import json as _j2
    t = Tax(org_id=current.org_id, name=data.name, rate=data.rate, mode=data.mode,
            code=data.code, name_for_document=data.name_for_document,
            location_scope=data.location_scope,
            location_ids=_j2.dumps(data.location_ids) if data.location_ids else None,
            is_default=False)
    db.add(t)
    await db.flush()
    if data.is_default:      # the default is the first tax in the job tax stack
        await set_default_tax(db, current.org_id, t, True)
        await _sync_default_flags(db, current.org_id)
    await db.commit()
    await db.refresh(t)
    stack = await job_stack(db, current.org_id)
    return _ser_tax(t, stack[0] if stack else None)

@router.put("/taxes/{tax_id}")
async def update_tax(
    tax_id: str, data: TaxIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    t = (await db.execute(select(Tax).where(Tax.id == tax_id, Tax.org_id == current.org_id))).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Tax not found")
    # A1: write only what was sent, so a partial body can't reset the rate, code or locations.
    sent = data.model_fields_set
    if "is_default" in sent:
        await set_default_tax(db, current.org_id, t, data.is_default)
        await _sync_default_flags(db, current.org_id)
    import json as _j3
    t.name = data.name
    for k in ("rate", "mode", "code", "name_for_document", "location_scope"):
        if k in sent:
            setattr(t, k, getattr(data, k))
    if "location_ids" in sent:
        t.location_ids = _j3.dumps(data.location_ids) if data.location_ids else None
    from backend.services.shop_setup import ensure_default_on_stack
    await ensure_default_on_stack(db, current.org_id, t)
    await db.commit()
    stack = await job_stack(db, current.org_id)
    return _ser_tax(t, stack[0] if stack else None)

@router.delete("/taxes/{tax_id}")
async def delete_tax(
    tax_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    t = (await db.execute(select(Tax).where(Tax.id == tax_id, Tax.org_id == current.org_id))).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Tax not found")
    t.active = False
    await db.commit()
    return {"ok": True}
