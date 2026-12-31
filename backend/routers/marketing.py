"""Marketing source (P3-06): see and correct where a customer came from.

The values are recorded automatically (services/marketing_source); this router is how staff
correct them. A correction needs the "Create work orders" right and is written to the activity log.
"""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee
from backend.services import marketing_source as mk
from backend.services.auth import assert_perm, get_current_employee, require_perm
from backend.services.role_limits import report_allowed

router = APIRouter(prefix="/api/marketing", tags=["marketing"])


class MarketingIn(BaseModel):
    source: Optional[str] = Field(None, max_length=100)
    campaign: Optional[str] = Field(None, max_length=120)
    medium: Optional[str] = Field(None, max_length=60)


class CorrectionIn(MarketingIn):
    reason: Optional[str] = Field(None, max_length=300)


async def _record(db, current: Employee, entity: str, record_id: str):
    """The record (this shop's, inside the caller's scope), else 404 / 403."""
    from backend.services import scoping
    if entity == "client":
        return await scoping.require_client(db, current, record_id)
    if entity == "order":
        return await scoping.require_order(db, current, record_id)
    if entity == "lead":
        from backend.services.scoping import require_lead
        return await require_lead(db, current, record_id)
    if entity == "sale":
        from backend.models import Sale
        from backend.services.owned import get_owned_or_404
        sale = await get_owned_or_404(db, Sale, record_id, current.org_id, "Sale")
        role = await scoping.role_for(db, current)
        if not scoping.may_use_location(role, sale.location_id):
            raise scoping.forbid("This sale is at a location you can't see")
        return sale
    raise mk.bad_entity(entity)


@router.get("/source/{entity}/{record_id}")
async def get_source(entity: str, record_id: str, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(get_current_employee)):
    return mk.read(await _record(db, current, entity, record_id))


@router.put("/source/{entity}/{record_id}")
async def correct_source(entity: str, record_id: str, data: CorrectionIn,
                         db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(get_current_employee)):
    """Change the recorded source: a correction, needs "Create work orders" and is logged with before
    and after. A client's FIRST source is simply recorded with the client-edit right, as on the
    client form (routers/clients._set_source), so a required Lead source never blocks a save."""
    target = await _record(db, current, entity, record_id)
    values = data.model_dump(exclude={"reason"})
    if entity == "client" and not mk.read(target)["source"]:
        await assert_perm(db, current, "can_create_clients")
        new = mk.clean(values)
        for k, c in zip(mk.KEYS, mk.columns(target)):
            setattr(target, c, new[k])
    else:
        await assert_perm(db, current, "can_create_tickets")     # mk.correct checks it too
        new = await mk.correct(db, current, target, entity, values, reason=data.reason)
    await db.commit()
    return new


# ── P3-07: capture settings ──────────────────────────────────────────────────
class TrackingNumber(BaseModel):
    number: str = Field(..., min_length=4, max_length=40)
    source: str = Field(..., min_length=1, max_length=100)
    campaign: Optional[str] = Field(None, max_length=120)


class SettingsIn(BaseModel):
    show_medium: Optional[bool] = None
    kiosk_sources: Optional[list[str]] = Field(None, max_length=mk.KIOSK_BUTTONS)
    reset_kiosk_sources: bool = False      # back to "the first four of the list"
    tracking_numbers: Optional[list[TrackingNumber]] = Field(None, max_length=mk.MAX_TRACKING_NUMBERS)


async def _settings_out(db, org_id: str) -> dict:
    s = await mk.settings(db, org_id)
    return {**s, "kiosk_buttons": await mk.kiosk_options(db, org_id)}


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    """What the screens need: whether to show medium, the kiosk buttons, the tracking numbers."""
    return await _settings_out(db, current.org_id)


@router.put("/settings")
async def put_settings(data: SettingsIn, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm("can_manage_settings"))):
    from sqlalchemy import select

    from backend.models import AutomationSetting
    row = (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == current.org_id, AutomationSetting.key == mk.SETTINGS_KEY))).scalar_one_or_none()
    if row is None:
        row = AutomationSetting(org_id=current.org_id, key=mk.SETTINGS_KEY, enabled=True, config={})
        db.add(row)
    cfg = dict(row.config or {})
    if data.show_medium is not None:
        cfg["show_medium"] = data.show_medium
    if data.reset_kiosk_sources:
        cfg.pop("kiosk_sources", None)
    elif data.kiosk_sources is not None:
        vals = [v.strip()[:100] for v in data.kiosk_sources if v and v.strip()]
        cfg["kiosk_sources"] = list(dict.fromkeys(vals))[:mk.KIOSK_BUTTONS]
    if data.tracking_numbers is not None:
        cfg["tracking_numbers"] = [{"number": n.number.strip(), "source": n.source.strip(),
                                    "campaign": (n.campaign or "").strip() or None} for n in data.tracking_numbers]
    row.config = cfg
    await db.commit()
    return await _settings_out(db, current.org_id)


# ── P3-08: the Marketing report and campaign spend ───────────────────────────
REPORT_PERM = "can_view_cashflow"     # the same right as Reports > Job profitability
SPEND_PERM = "can_create_expenses"    # "Record expenses": adding or removing what was spent


@router.get("/report", dependencies=[Depends(report_allowed("marketing"))])   # rp01
async def marketing_report(
    date_from: Optional[str] = None, date_to: Optional[str] = None, location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db), current: Employee = Depends(require_perm(REPORT_PERM)),
):
    """Jobs, revenue and profit per source and campaign, with spend and cost per job. Profit only
    for people with "See profit" (and purchase prices); everyone else gets it greyed with the reason."""
    from backend.routers.reports import _allowed_for, _report_window, _require_some
    from backend.services import marketing_report as rep
    from backend.services.auth import check_location_access, has_perm
    from backend.services.dates import shop_tzname
    from backend.services.redact import can_see_costs
    tz = await shop_tzname(db, current.org_id, location_id)
    df, dt = _report_window(date_from, date_to, tz)
    allow = await _allowed_for(db, current)
    _require_some(allow)
    if location_id:
        await check_location_access(db, current, location_id)
    show = await has_perm(db, current, "can_see_profit") and await can_see_costs(db, current)
    return await rep.build(db, current.org_id, df, dt, tz=tz, location_id=location_id, allowed_locations=allow,
                           show_profit=show)


class SpendIn(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}(-\d{2})?$")      # 2026-11 or any day in it
    source: str = Field(..., min_length=1, max_length=100)
    campaign: Optional[str] = Field(None, max_length=120)
    amount: float = Field(..., ge=0, le=10_000_000)
    note: Optional[str] = Field(None, max_length=200)


def _ser_spend(s) -> dict:
    return {"id": s.id, "month": s.month.isoformat()[:7], "source": s.source, "campaign": s.campaign,
            "amount": float(s.amount or 0), "note": s.note}


@router.get("/spend")
async def list_spend(date_from: Optional[str] = None, date_to: Optional[str] = None,
                     db: AsyncSession = Depends(get_db), current: Employee = Depends(require_perm(REPORT_PERM))):
    from backend.routers.reports import _report_window
    from backend.services import marketing_report as rep
    from backend.services.dates import shop_tzname
    tz = await shop_tzname(db, current.org_id, None)
    df, dt = _report_window(date_from, date_to, tz)
    return {"items": [_ser_spend(s) for s in await rep.spend_in(db, current.org_id, df, dt, tz)]}


@router.post("/spend", status_code=201)
async def add_spend(data: SpendIn, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(require_perm(SPEND_PERM))):
    """What the shop spent on a source (and campaign) in a month."""
    from datetime import date as _date
    from decimal import Decimal

    from fastapi import HTTPException

    from backend.models import MarketingSpend
    try:
        y, m = int(data.month[:4]), int(data.month[5:7])
        month = _date(y, m, 1)
    except ValueError:
        raise HTTPException(422, "Use a month like 2026-11")
    # one of the shop's Lead sources, spelled the list's way: a typo would make its own report row
    from backend.routers.directories import DEFAULT_ITEMS
    sources = await mk.list_values(db, current.org_id, "lead_source") or DEFAULT_ITEMS["lead_source"]
    source = mk._match(data.source.strip(), sources)
    if not source:
        raise HTTPException(422, "Pick a source from your Lead sources list")
    row = MarketingSpend(org_id=current.org_id, month=month, source=source,
                         campaign=(data.campaign or "").strip() or None, amount=Decimal(str(round(data.amount, 2))),
                         note=(data.note or "").strip() or None, created_by_id=current.id)
    db.add(row)
    await db.commit()
    return _ser_spend(row)


@router.delete("/spend/{spend_id}")
async def delete_spend(spend_id: str, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm(SPEND_PERM))):
    from backend.models import MarketingSpend
    from backend.services.owned import get_owned_or_404
    row = await get_owned_or_404(db, MarketingSpend, spend_id, current.org_id, "Spend entry")
    await db.delete(row)
    await db.commit()
    return {"ok": True}
