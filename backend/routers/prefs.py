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
from backend.services.auth import get_current_employee
from backend.services.dates import now_utc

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
        if len(set(ids)) != len(ids):
            raise ValueError("each block once")
        return ids


_SHAPES = {"listview:home": HomeLayout}


def _checked(key: str, value: dict) -> dict:
    """A preference with a known shape is checked against it (422), so nothing else is stored in it."""
    shape = _SHAPES.get(key)
    if shape is None:
        return value
    try:
        return shape.model_validate(value).model_dump(mode="json", exclude_none=True, exclude_unset=True)
    except ValidationError as e:
        raise HTTPException(422, f"Not a Home layout: {e.errors()[0]['msg']}") from None


async def home_snoozes(db: AsyncSession, employee_id: str) -> dict:
    """What this person put away in "needs you" and is still away now: {line: {until, count} | {never}}."""
    value = (await db.execute(select(UserPref.value).where(
        UserPref.employee_id == employee_id, UserPref.pref_key == "listview:home"))).scalar_one_or_none() or {}
    now, out = now_utc(), {}
    for key, s in (value.get("snooze") or {}).items():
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
    value = _checked(pref_key, data.value)
    row = (await db.execute(select(UserPref).where(
        UserPref.employee_id == current.id, UserPref.pref_key == pref_key))).scalar_one_or_none()
    if row:
        row.value = value
        row.updated_at = now_utc()
    else:
        db.add(UserPref(org_id=current.org_id, employee_id=current.id,
                        pref_key=pref_key, value=value, updated_at=now_utc()))
    await db.commit()
    return {"ok": True}
