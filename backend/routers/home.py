"""Home's slower figures, asked for after its first paint. On every plan, like Home itself: the
reports these open have their own plan and rights."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee
from backend.routers.reports import _home_cached, _home_key, _home_scope, _perm_set, _scope_limited
from backend.services import home
from backend.services.auth import get_current_employee
from backend.services.dates import day_start_utc, today_in

router = APIRouter(prefix="/api/home", tags=["home"])


@router.get("/period")
async def period(
    period: str = Query("today", pattern="^(today|7d|month)$"),
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Sales, money in, the average job, jobs in and finished and how long they took, for a period and
    the same length of time before it, plus the customers' rating. A figure the caller has no right
    to is null, never 0."""
    from backend.services.role_limits import allowed_report_keys
    places = await home.places_for(db, current, location_id)
    scope, job_conds = await _home_scope(db, current)
    may = await _perm_set(db, current, ("can_view_finance", "can_view_reports"))
    money = may["can_view_finance"] and not _scope_limited(scope)
    allowed = await allowed_report_keys(db, current) if may["can_view_reports"] else set()
    rated = may["can_view_reports"] and (allowed is None or "feedback" in allowed)
    oid = current.org_id

    async def build():
        out = await home.period_figures(db, oid, period, places, job_conds, money=money)
        out["rating"] = None
        if rated:
            tz = await home.clock(db, oid, places)
            today = today_in(tz)
            since = today - home.timedelta(days=home.RATING_DAYS - 1)
            got = await home.rating(db, oid, home.feedback_conds(scope, oid, places),
                                    day_start_utc(since, tz), home.last_moment(today, tz))
            out["rating"] = got and {**got, "from": since.isoformat(), "to": today.isoformat()}
        return out

    out = dict(await _home_cached(db, oid, _home_key(db, "homeperiod", oid, places, scope, period, money, rated), build))
    if not may["can_view_reports"]:
        out["sales"] = out["turnaround_hours"] = None
    return out
