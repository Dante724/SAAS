"""What Home shares with the pages it opens: which branches a caller's numbers add up, and figures
for a period beside the same length of time before it (GET /api/home/period).

A number here is worked out by the same rule as the list or report it links to (services/revenue,
services/quick_filters), so the two are equal; test_home_numbers_match pins each pair.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import case, func, select

from backend.models import Feedback, Order, StockLevel
from backend.services import revenue as money_rules
from backend.services.dates import day_start_utc, now_utc, shop_tzname, today_in, utc_to_wall, wall_to_utc
from backend.services.money import q2

NO_LOCATIONS = "Your role has no locations. Ask the owner to give it at least one."
PERIODS = ("today", "7d", "month")
RATING_DAYS = 90


async def places_for(db, current, location_id: Optional[str]):
    """What part of the shop a figure adds up for this caller: one branch (the one picked, or a role's
    only one), None for the whole shop, or a list for a role with several branches and none picked
    (its own branches together, never another's). A branch outside the role is refused."""
    from fastapi import HTTPException

    from backend.services import scoping
    from backend.services.auth import check_location_access
    from backend.services.rights import actor_role
    if location_id:
        await check_location_access(db, current, location_id)
        return location_id
    role, _owner = await actor_role(db, current)
    allowed = scoping.allowed_locations(role)
    if allowed is None:
        return None
    if not allowed:
        raise HTTPException(403, NO_LOCATIONS)
    ids = sorted(set(allowed))
    return ids[0] if len(ids) == 1 else ids


def at_places(col, places, *, or_none: bool = False) -> list:
    """SQL condition keeping `col` to places_for's answer ([] for the whole shop). `or_none`: rows
    tied to no branch count too."""
    if places is None:
        return []
    cond = col == places if isinstance(places, str) else col.in_(places)
    return [cond | col.is_(None)] if or_none else [cond]


async def clock(db, org_id: str, places) -> str:
    """The zone a figure's days are counted in: the branch's for one branch, else the shop's. The
    reports use the same one."""
    return await shop_tzname(db, org_id, places if isinstance(places, str) else None)


def last_moment(day: date, tz) -> datetime:
    """The last instant of a shop day, where a report's date-only "To" ends (dates.report_edge)."""
    return day_start_utc(day + timedelta(days=1), tz) - timedelta(microseconds=1)


async def low_stock_for(db, current):
    """SELECT of the low or out-of-stock items over the stock this person reaches: Home's count and
    the Inventory list's "low" are both this."""
    from backend.services import scoping, warehouses
    conds = [] if (locs := (await scoping.scope_for(db, current)).locations) is None \
        else [StockLevel.location_id.in_(sorted(locs) or [""])]
    reach = warehouses.reach_clause(await warehouses.reach(db, current), StockLevel)
    return money_rules.low_stock_query(current.org_id, conds if reach is None else [*conds, reach])


async def rating(db, org_id: str, conds: list, df: Optional[datetime], dt: Optional[datetime]) -> Optional[dict]:
    """Customer ratings sent in the window (Reports › Feedback with the same dates): the average of the
    five-point ones, the NPS, and how many. None when nobody has rated."""
    when = [] if df is None else [Feedback.submitted_at >= df]
    if dt is not None:
        when.append(Feedback.submitted_at <= dt)
    five, nps = Feedback.system == "five_point", Feedback.system == "nps"

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    count, avg, n_nps, up, down = (await db.execute(select(
        func.count(), func.avg(case((five, Feedback.rating * 1.0))), n_if(nps),
        n_if(nps & (Feedback.rating >= 9)), n_if(nps & (Feedback.rating <= 6))).where(
        Feedback.org_id == org_id, Feedback.submitted_at.isnot(None), Feedback.rating.isnot(None),
        *when, *conds))).one()
    if not count:
        return None
    return {"average": None if avg is None else q2(avg),
            "nps": round((up - down) / n_nps * 100) if n_nps else None, "count": int(count)}


def feedback_conds(scope, org_id: str, places=None) -> list:
    """Ratings of the jobs this person may see (and of the branches asked for)."""
    from backend.services.scoping import order_conds
    mine = [*order_conds(scope), *at_places(Order.location_id, places)]
    return [Feedback.order_id.in_(select(Order.id).where(Order.org_id == org_id, *mine))] if mine else []


# ── a period and the one before it ─────────────────────────────────────────────
def _month_before(d: date) -> date:
    """The same day of the month before (its last day when that month is shorter)."""
    first = d.replace(day=1)
    last = first - timedelta(days=1)
    return last.replace(day=min(d.day, last.day))


def period_windows(period: str, tz) -> dict:
    """The shop days of `period` up to today, and the days before it to compare with: yesterday, the
    7 days before, or last month to the same day. Both stop at the same time of day, so a morning
    isn't compared with a whole day."""
    today = today_in(tz)
    start = {"today": today, "7d": today - timedelta(days=6), "month": today.replace(day=1)}[period]
    if period == "month":
        prev_start, prev_end = _month_before(start), _month_before(today)
    else:
        prev_end = start - timedelta(days=1)
        prev_start = prev_end - (today - start)
    clock_now = utc_to_wall(now_utc(), tz).time()
    return {"from": start, "to": today, "prev_from": prev_start, "prev_to": prev_end,
            "now": (day_start_utc(start, tz), last_moment(today, tz)),
            "before": (day_start_utc(prev_start, tz), wall_to_utc(datetime.combine(prev_end, clock_now), tz))}


async def period_figures(db, org_id: str, period: str, places, job_conds: list, *, money: bool) -> dict:
    """The figures of the period and of the one before, before any right hides them. `money` False
    (a role without finance, or limited to its own work) leaves the shop's money unread."""
    tz = await clock(db, org_id, places)
    w = period_windows(period, tz)
    windows = [w["now"], w["before"]]
    dropped = await money_rules.dropped_keys(db, org_id)
    mine = [*at_places(Order.location_id, places), *job_conds]

    def inside(col, win): return (col >= win[0]) & (col <= win[1])

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    live = Order.status.notin_(sorted(dropped) or [""])
    made, made_b, done, done_b = (await db.execute(select(
        *(n_if(inside(Order.created_at, x)) for x in windows),
        *(n_if(live & inside(Order.closed_at, x)) for x in windows)).where(
        Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
        (Order.created_at >= windows[1][0]) | (Order.closed_at >= windows[1][0]), *mine))).one()

    # how long the jobs earned in each window took, door to door (Business & analytics, same jobs)
    earned = (await money_rules.earned_jobs_query(
        db, org_id, windows[1][0], windows[0][1], places, cols=(Order.created_at, Order.closed_at),
        dropped=dropped, with_date=True)).where(*job_conds)
    hours: list = [[], []]
    for created, closed, at in (await db.execute(earned)).all():
        for i, (df, dt) in enumerate(windows):
            if created and closed and df <= at <= dt:
                hours[i].append((closed - created).total_seconds() / 3600.0)

    def mean(vals): return round(sum(vals) / len(vals), 1) if vals else None
    out = {"period": period, "from": w["from"].isoformat(), "to": w["to"].isoformat(),
           "previous": {"from": w["prev_from"].isoformat(), "to": w["prev_to"].isoformat()},
           "sales": None, "paid": None, "refunds": None, "average_job": None,
           "jobs_created": {"value": int(made), "previous": int(made_b)},
           "jobs_finished": {"value": int(done), "previous": int(done_b)},
           "turnaround_hours": {"value": mean(hours[0]), "previous": mean(hours[1]), "jobs": len(hours[0])}}
    if money:
        cash = await money_rules.cash_collected_windows(db, org_id, windows, places)
        jobs: list = [{}, {}]
        sales = await money_rules.net_sales_windows(db, org_id, windows, places, dropped=dropped, jobs=jobs)
        kept = [[f["revenue"] for f in j.values() if not f["dropped"]] for j in jobs]
        avg = [q2(sum(k) / len(k)) if k else None for k in kept]
        out.update(sales={"value": sales[0]["revenue"], "previous": sales[1]["revenue"]},
                   paid={"value": cash[0]["in"], "previous": cash[1]["in"]},
                   refunds={"value": cash[0]["refunds"], "previous": cash[1]["refunds"]},
                   average_job={"value": avg[0], "previous": avg[1], "jobs": len(kept[0])})
    return out
