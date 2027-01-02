"""Build 144ca — per-user UI preferences (list column layouts + saved views),
so a user's choices follow them across devices instead of living in one browser.
"""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, UserPref
from backend.services import stock_bar
from backend.services.auth import get_current_employee
from backend.services.dates import now_utc, shop_tzname, utc_to_wall, wall_to_utc

router = APIRouter(prefix="/api/prefs", tags=["prefs"])

_ALLOWED_PREFIX = ("listview:",)   # keep the store scoped to known UI prefs
_ALLOWED_EXACT = ("lang", "layout")   # 144ci: language · 144cn: drag-anywhere layout offsets


def _ok_key(key: str) -> bool:
    return (key in _ALLOWED_EXACT or any(key.startswith(p) for p in _ALLOWED_PREFIX)) and len(key) <= 120


class PrefIn(BaseModel):
    value: dict


MAX_SNOOZE_DAYS = 366
_BlockId = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_.:-]+$")]


class Snoozed(BaseModel):
    """A "needs you" line put away until a moment, with the count it had then."""
    model_config = ConfigDict(extra="forbid")
    until: datetime
    count: int = Field(0, ge=0)

    @field_validator("until")
    @classmethod
    def _utc(cls, at):
        """Kept in UTC (a time without a zone is UTC already), and a year ahead at most."""
        try:
            at = at.astimezone(timezone.utc) if at.tzinfo else at.replace(tzinfo=timezone.utc)
        except OverflowError:
            raise ValueError("not a real date") from None
        if at.replace(tzinfo=None) > now_utc() + timedelta(days=MAX_SNOOZE_DAYS):
            raise ValueError("pick a day within a year")
        return at


class Muted(BaseModel):
    """A kind of line this person never wants to see."""
    model_config = ConfigDict(extra="forbid")
    never: Literal[True]


class HomeLayout(BaseModel):
    """listview:home, how one person laid out Home. It names what is HIDDEN (and what was switched on
    of the blocks that start off), so a new block shows up for everybody, and it can only hide or
    reorder: what a person may see is decided by their rights."""
    model_config = ConfigDict(extra="forbid")
    v: Literal[1]
    hidden: list[_BlockId] = Field(default_factory=list, max_length=60)
    shown: list[_BlockId] = Field(default_factory=list, max_length=60)
    order: list[_BlockId] = Field(default_factory=list, max_length=60)
    tab: Optional[Literal["overview", "business", "team", "mine"]] = None
    period: Optional[Literal["today", "7d", "30d", "month"]] = None
    snooze: dict[_BlockId, Union[Snoozed, Muted]] = Field(default_factory=dict, max_length=60)

    @field_validator("hidden", "shown", "order")
    @classmethod
    def _once(cls, ids):
        if ids is not None and len(set(ids)) != len(ids):   # null: back to the default (HomeChange)
            raise ValueError("each block once")
        return ids


class HomeChange(HomeLayout):
    """What a person just changed on Home: only the fields sent, each null to go back to the default, and
    only the snoozed lines named, null to bring one back."""
    v: Literal[1] = 1
    hidden: Optional[list[_BlockId]] = Field(None, max_length=60)
    shown: Optional[list[_BlockId]] = Field(None, max_length=60)
    order: Optional[list[_BlockId]] = Field(None, max_length=60)
    snooze: dict[_BlockId, Union[Snoozed, Muted, None]] = Field(default_factory=dict, max_length=60)


HOME = "listview:home"
_SHAPES = {HOME: HomeLayout, stock_bar.PREF_KEY: stock_bar.StockBar}
MORNING = 6               # "until tomorrow" ends at this hour on the shop's clock


async def _with_tomorrow(db: AsyncSession, org_id: str, value: dict) -> dict:
    """The word "tomorrow" as the `until` of a snoozed line, worked out on the shop's clock."""
    lines = value.get("snooze")
    if not isinstance(lines, dict) or not any(isinstance(s, dict) and s.get("until") == "tomorrow" for s in lines.values()):
        return value
    tz = await shop_tzname(db, org_id)
    at = utc_to_wall(now_utc(), tz).replace(hour=MORNING, minute=0, second=0, microsecond=0) + timedelta(days=1)
    until = wall_to_utc(at, tz).isoformat()
    return {**value, "snooze": {k: {**s, "until": until} if isinstance(s, dict) and s.get("until") == "tomorrow" else s
                                for k, s in lines.items()}}


async def _locked(db: AsyncSession, current: Employee, key: str) -> UserPref:
    """This person's row for `key`, made when missing and held until the commit, so two saves that arrive
    together follow each other instead of the second writing over the first."""
    from backend.models import _uuid
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    await db.execute(insert(UserPref).values(
        id=_uuid(), org_id=current.org_id, employee_id=current.id, pref_key=key, value={}, updated_at=now_utc())
        .on_conflict_do_nothing(index_elements=["employee_id", "pref_key"]))
    return (await db.execute(select(UserPref).where(
        UserPref.employee_id == current.id, UserPref.pref_key == key)
        .with_for_update().execution_options(populate_existing=True))).scalar_one()


def _checked(key: str, value: dict, shape=None) -> dict:
    """A preference with a known shape is checked against it (422), so nothing else is stored in it."""
    shape = shape or _SHAPES.get(key)
    if shape is None:
        return value
    try:
        return shape.model_validate(value).model_dump(
            mode="json", exclude_none=shape is not HomeChange, exclude_unset=True)
    except ValidationError as e:
        raise HTTPException(422, f"{'Not a Home layout' if key == HOME else 'Not a bar'}: {e.errors()[0]['msg']}") from None


async def home_snoozes(db: AsyncSession, employee_id: str) -> dict:
    """What this person put away in "needs you" and is still away now: {line: {until, count} | {never}}."""
    value = (await db.execute(select(UserPref.value).where(
        UserPref.employee_id == employee_id, UserPref.pref_key == HOME))).scalar_one_or_none() or {}
    return _still_away(value.get("snooze") or {})


def _still_away(lines: dict) -> dict:
    now, out = now_utc(), {}
    for key, s in lines.items():
        if s.get("never"):
            out[key] = {"never": True}
        elif s.get("until"):
            # written by Snoozed: always UTC
            until = datetime.fromisoformat(str(s["until"]).replace("Z", "+00:00")).replace(tzinfo=None)
            if until > now:
                out[key] = {"until": s["until"], "count": int(s.get("count") or 0)}
    return out


@router.get("/{pref_key}")
async def get_pref(pref_key: str, db: AsyncSession = Depends(get_db),
                   current: Employee = Depends(get_current_employee)):
    if not _ok_key(pref_key):
        return {"value": {}}
    row = (await db.execute(select(UserPref).where(
        UserPref.employee_id == current.id, UserPref.pref_key == pref_key))).scalar_one_or_none()
    return {"value": (row.value if row else {}) or {}}


@router.put("/{pref_key}")
async def put_pref(pref_key: str, data: PrefIn, db: AsyncSession = Depends(get_db),
                   current: Employee = Depends(get_current_employee)):
    if not _ok_key(pref_key):
        return {"ok": False, "reason": "unsupported key"}
    value = data.value
    if pref_key == HOME:
        value = await _with_tomorrow(db, current.org_id, value)
    value = _checked(pref_key, value)
    row = await _locked(db, current, pref_key)
    row.value, row.updated_at = value, now_utc()
    await db.commit()
    return {"ok": True}


@router.patch("/{pref_key}")
async def merge_pref(pref_key: str, data: dict, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(get_current_employee)):
    """Home's layout or the bar over Stock, one change at a time: another tab's or device's changes stay
    (HomeChange). Null goes back to the default."""
    if pref_key == stock_bar.PREF_KEY:
        try:
            change = stock_bar.StockBar.model_validate(data).model_dump(exclude_unset=True)
        except ValidationError as e:
            raise HTTPException(422, f"Not a bar: {e.errors()[0]['msg']}") from None
        row = await _locked(db, current, pref_key)
        row.value = {k: v for k, v in {**(row.value or {}), **change}.items() if v is not None}
        row.updated_at = now_utc()
        value = row.value
        await db.commit()
        return {"ok": True, "value": value}
    if pref_key != HOME:
        raise HTTPException(404, "Only Home's layout and the bar over Stock are changed this way")
    change = _checked(HOME, await _with_tomorrow(db, current.org_id, data), HomeChange)
    row = await _locked(db, current, HOME)
    value = {"v": 1, **(row.value or {})}
    # one line, with what is over dropped: the list is short and stays short
    lines = {**_still_away(value.get("snooze") or {}), **change.pop("snooze", {})}
    value = {**value, **change, "snooze": {k: s for k, s in lines.items() if s is not None}}
    value = _checked(HOME, {k: x for k, x in value.items() if x is not None})
    row.value, row.updated_at = value, now_utc()
    await db.commit()
    return {"ok": True, "value": value}
