"""Home's tabs: one answer per tab, and the running figures of its chart. On every plan, like Home
itself: the reports these open have their own plan and rights. services/home_tabs has the rules."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee
from backend.routers.reports import _home_cached, _home_key
from backend.services import audit
from backend.services import home_series as trend
from backend.services import home_tabs as tabs
from backend.services.auth import get_current_employee, is_shop_owner, require_perm
from backend.services.dates import wall_now_for

router = APIRouter(prefix="/api/home", tags=["home"])


class Asked:
    """The days asked for: one of the named periods, or custom with `from` and `to` (shop days)."""
    def __init__(self, period: str = Query("month", pattern=f"^({'|'.join(trend.PERIODS)})$"),
                 date_from: Optional[str] = Query(None, alias="from", max_length=10),
                 date_to: Optional[str] = Query(None, alias="to", max_length=10)):
        self.key, self.date_from, self.date_to = period, date_from, date_to

    def on(self, tz: str) -> trend.Period:
        return trend.make_period(self.key, tz, self.date_from, self.date_to)


async def _tab(db, name: str, r: tabs.Reader, scope, p: trend.Period, build, *extra) -> dict:
    """A tab's answer: the same for everyone with the same reach and rights, kept for a few seconds."""
    async def work(): return {**p.head(), "covers": r.covers, **await build()}
    key = _home_key(db, f"home-{name}", r.org_id, r.places, scope, p.key, p.start, p.end, *r.key(), *extra)
    return await _home_cached(db, r.org_id, key, work, keep=lambda out: not tabs.failed(out))


def _extras(asked: str, known: set) -> set:
    """The blocks that are off until switched on, worked out only when asked for."""
    more = {x for x in asked.split(",") if x}
    if more - known:
        raise HTTPException(422, f"extras can be {', '.join(sorted(known))}")
    return more


@router.get("/overview")
async def overview(asked: Asked = Depends(), location_id: Optional[str] = None,
                   db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    """Home's first paint: the sentence, the jobs, what to collect, the accounts and the rings."""
    r, scope = await tabs.reader_for(db, current, location_id)
    r.does_jobs = await tabs.works_on_jobs(db, r)
    p = asked.on(r.tz)
    return await _tab(db, "overview", r, scope, p, lambda: tabs.overview(db, r, p))


@router.get("/series")
async def series(measure: str = Query("jobs_finished", pattern=f"^({'|'.join(trend.MEASURES)})$"),
                 asked: Asked = Depends(), location_id: Optional[str] = None,
                 db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    """One measure per hour, day or week, the period before, and where the month is heading."""
    r, scope = await tabs.reader_for(db, current, location_id)
    if (measure == "sales" and not r.sales) or (measure == "profit" and not r.profit):
        raise HTTPException(403, tabs.MONEY_REFUSED)
    p = asked.on(r.tz)

    async def build():
        out = await trend.series(db, r.org_id, measure, p, r.places, r.job_conds, dropped=r.dropped)
        if measure == "sales":
            out["target"] = await trend.get_target(db, r.org_id) if r.whole_shop else None
        if measure == "jobs_finished":
            out["list_to"] = tabs.finished_link(p)
        if measure == "profit":
            out.update(list_to=tabs.profit_link(p), **await tabs.shop_costs(db, r, p))
        return out
    return await _tab(db, "series", r, scope, p, build, measure)


@router.get("/business")
async def business(asked: Asked = Depends(), extras: str = Query("", max_length=60), location_id: Optional[str] = None,
                   db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    """Profit, what sales were made of, what is owed and by how late, and the estimates. `extras`:
    top_services, jobs."""
    r, scope = await tabs.reader_for(db, current, location_id)
    if not r.sales:
        raise HTTPException(403, tabs.MONEY_REFUSED)
    more = _extras(extras, {"top_services", "jobs"})
    p = asked.on(r.tz)
    return await _tab(db, "business", r, scope, p, lambda: tabs.business(db, r, p, more), sorted(more))


@router.get("/team")
async def team(asked: Asked = Depends(), extras: str = Query("", max_length=60), location_id: Optional[str] = None,
               db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    """Each person's jobs, how long repairs take and what held the late ones up. `extras`: hours_weeks."""
    r, scope = await tabs.reader_for(db, current, location_id)
    if not r.team:
        raise HTTPException(403, tabs.TEAM_REFUSED)
    more = _extras(extras, {"hours_weeks"})
    p = asked.on(r.tz)
    return await _tab(db, "team", r, scope, p, lambda: tabs.team(db, r, p, more), r.me, sorted(more))


@router.get("/mine")
async def mine(asked: Asked = Depends(), db: AsyncSession = Depends(get_db),
               current: Employee = Depends(get_current_employee)):
    """The caller's own work, in every branch; always theirs, so no right is asked for."""
    org_id, me = current.org_id, current.id
    at = await wall_now_for(db, org_id)
    p = asked.on(at.shop_tz)
    return {**p.head(), "covers": "own", **await tabs.mine(db, org_id, me, p, at), "checked_at": tabs.checked_at()}


class TargetIn(BaseModel):
    amount: Optional[float] = Field(None, gt=0, le=1_000_000_000, allow_inf_nan=False)


@router.put("/target")
async def put_target(data: TargetIn, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(require_perm("can_manage_settings"))):
    """What the whole shop wants to sell in a month (net sales), or null for none. The owner's alone."""
    if not await is_shop_owner(db, current):
        raise HTTPException(403, "Only the shop owner can set the monthly target")
    org_id = current.org_id
    amount = None if data.amount is None else round(data.amount, 2)
    was = await trend.set_target(db, org_id, amount)
    await audit.record(db, org_id=org_id, actor_id=current.id, action="home.target.update",
                       entity_type="organisation", entity_id=org_id, diff={"monthly_sales": [was, amount]})
    await db.commit()
    from backend.routers.reports import bust_dash
    await bust_dash(org_id)
    return {"target": amount}
