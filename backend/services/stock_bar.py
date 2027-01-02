"""The bar over Inventory › Stock: which figures it may show, for the whole shop and for one person.

Whoever may change shop settings switches figures off for the staff (automation_settings "stock_bar") and
keeps them all; each person puts up to three of theirs in the places they like, or hides the bar (prefs
"listview:stock-bar"). Both only ever hide: what a person may see is decided by their rights, and a figure
that isn't in their bar isn't counted or sent."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select

from backend.models import AutomationSetting, Organisation, UserPref

Figure = Literal["low", "open", "late", "worth", "idle", "held"]
FIGURES = ("low", "open", "late", "worth", "idle", "held")
DEFAULT = ("low", "open", "worth")        # what everybody sees who changed nothing
PREF_KEY = "listview:stock-bar"
SHOP_KEY = "stock_bar"


class StockBar(BaseModel):
    """One person's bar. A place left empty is null; `covered` hides the amounts until asked for."""
    model_config = ConfigDict(extra="forbid")
    show: Optional[bool] = None
    places: Optional[list[Optional[Figure]]] = None
    covered: Optional[bool] = None

    @field_validator("places")
    @classmethod
    def _three(cls, places):
        named = [p for p in places or [] if p]
        if places is not None and (len(places) != len(DEFAULT) or len(set(named)) != len(named)):
            raise ValueError("three places, each figure once")
        return places


def _shop_row(org_id: str):
    return select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == SHOP_KEY).order_by(AutomationSetting.id)


def _off(row: Optional[AutomationSetting]) -> list:
    off = (row.config or {}).get("off") if row else None
    return [f for f in FIGURES if f in (off or ())]


async def shop_off(db, org_id: str) -> list:
    """The figures the shop switched off for its staff."""
    return _off((await db.execute(_shop_row(org_id))).scalars().first())


async def set_shop(db, org_id: str, staff: dict) -> tuple[list, list]:
    """Switches figures on or off for the staff ({"worth": False}) and returns what was off before and
    after. Only those named change, one save after another (the shop's row is held until the caller
    commits), so two people saving together keep each other's switches."""
    await db.execute(select(Organisation.id).where(Organisation.id == org_id).with_for_update())
    row = (await db.execute(_shop_row(org_id).execution_options(populate_existing=True))).scalars().first()
    if row is None:
        row = AutomationSetting(org_id=org_id, key=SHOP_KEY, enabled=True, config={})
        db.add(row)
    was = _off(row)
    now = [f for f in FIGURES if not staff.get(f, f not in was)]
    row.config = {**(row.config or {}), "off": now}
    return was, now


async def bar_for(db, current, rights, *, decides: bool) -> dict:
    """This person's bar. `rights`: the figures their role may see; `decides`: they may change shop settings,
    so the shop's switches are theirs to read and don't hide anything from them. `shown`: the figures in
    a place now, the only ones worth counting."""
    value = (await db.execute(select(UserPref.value).where(
        UserPref.employee_id == current.id, UserPref.pref_key == PREF_KEY))).scalar_one_or_none() or {}
    off = await shop_off(db, current.org_id)
    allowed = [f for f in FIGURES if f in rights and (decides or f not in off)]
    places = [f if f in allowed else None for f in value.get("places") or DEFAULT]
    show = value.get("show") is not False
    return {"show": show, "places": places, "covered": bool(value.get("covered")), "allowed": allowed,
            "staff_off": off if decides else None, "shown": [f for f in places if f] if show else []}
