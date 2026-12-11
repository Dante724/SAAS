"""Marketing source (P3-06): see and correct where a customer came from.

The values are recorded automatically (services/marketing_source); this router is how staff
correct them. A correction needs the "Create tickets" right and is written to the activity log.
"""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee
from backend.services import marketing_source as mk
from backend.services.auth import assert_perm, get_current_employee, require_perm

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
    """Change the recorded source: a correction, needs "Create tickets" and is logged with before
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
