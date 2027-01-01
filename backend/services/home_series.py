"""Home's periods and the running figures drawn over them: sales, profit and jobs finished per day, the
period before, where the month is heading and the shop's monthly target.

Every point is the difference between two running totals, and each running total is the figure the
matching report gives from the first day to that one, so the line ends on the tile's number."""
from bisect import bisect_right
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import accumulate
from statistics import median
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select

from backend.models import AutomationSetting, Order
from backend.services import revenue
from backend.services.dates import BadDateValue, day_start_utc, now_utc, today_in, utc_to_wall, wall_to_utc
from backend.services.home import at_places, last_moment
from backend.services.money import q2

PERIODS = ("today", "7d", "30d", "month", "custom")
MEASURES = ("sales", "profit", "jobs_finished")
MAX_DAYS = 366
DAILY_UP_TO = 62           # a longer range is drawn by the week
TARGET_KEY = "home_target"


def _month_before(d: date) -> date:
    """The same day of the month before (its last day when that month is shorter)."""
    last = d.replace(day=1) - timedelta(days=1)
    return last.replace(day=min(d.day, last.day))


@dataclass(frozen=True)
class Period:
    """Shop days `start` to `end`, and the ones before to compare with. `now` and `before` are the
    (from, to) instants; while the period is still running `before` stops at the same time of day, so a
    morning isn't compared with a whole day. `before_full` doesn't stop."""
    key: str
    start: date
    end: date
    prev_start: date
    prev_end: date
    prev_last: date          # where the drawn line of the period before ends (a month's last day)
    now: tuple
    before: tuple
    before_full: tuple
    tz: str
    today: date

    def head(self) -> dict:
        return {"period": self.key, "from": self.start.isoformat(), "to": self.end.isoformat(),
                "previous": {"from": self.prev_start.isoformat(), "to": self.prev_end.isoformat()}}


def _day(value: Optional[str]) -> date:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        raise BadDateValue(value) from None


def make_period(key: str, tz: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> Period:
    """today, 7d, 30d, this month to date, or custom shop days (`date_to` after today ends today)."""
    today = end = today_in(tz)
    if key == "custom":
        start, end = _day(date_from), min(_day(date_to), today)
        if start > end:
            raise HTTPException(422, "The first day must come before the last, and not be in the future")
        if (end - start).days >= MAX_DAYS:
            raise HTTPException(422, "Pick a year or less")
    else:
        start = {"today": today, "7d": today - timedelta(days=6), "30d": today - timedelta(days=29),
                 "month": today.replace(day=1)}[key]
    if key == "month":
        prev_start, prev_end, prev_last = _month_before(start), _month_before(today), start - timedelta(days=1)
    else:
        prev_end = prev_last = start - timedelta(days=1)
        prev_start = prev_end - (end - start)
    began = day_start_utc(prev_start, tz)
    until = last_moment(prev_end, tz)
    # a month cut short (the 30th next to the end of February) has no more days to come: all of its last one
    if end == today and (key != "month" or prev_end.day == end.day):
        until = min(until, wall_to_utc(datetime.combine(prev_end, utc_to_wall(now_utc(), tz).time()), tz))
    return Period(key, start, end, prev_start, prev_end, prev_last,
                  (day_start_utc(start, tz), last_moment(end, tz)), (began, until),
                  (began, last_moment(prev_last, tz)), tz, today)


def _days(first: date, last: date, tz, step: int = 1) -> list:
    """[({"date"}, from, to)] of each day (or `step` days) from `first` to `last`."""
    out, day = [], first
    while day <= last:
        end = min(day + timedelta(days=step - 1), last)
        out.append(({"date": day.isoformat()}, day_start_utc(day, tz), last_moment(end, tz)))
        day = end + timedelta(days=1)
    return out


def _hours(day: date, tz, until: Optional[datetime] = None) -> list:
    """The hours of a shop day, by its clock (23 or 25 of them when the clocks change)."""
    out, at, end = [], day_start_utc(day, tz), last_moment(day, tz)
    while at <= (until or end):
        out.append(({"hour": utc_to_wall(at, tz).hour}, at, at + timedelta(hours=1) - timedelta(microseconds=1)))
        at += timedelta(hours=1)
    label, df, _ = out[-1]
    return [*out[:-1], (label, df, end)]


def buckets(p: Period) -> tuple:
    """(unit, the period's buckets up to now, the ones of the whole period before)."""
    if p.key == "today":
        return "hour", _hours(p.start, p.tz, now_utc()), _hours(p.prev_start, p.tz)
    week = (p.end - p.start).days >= DAILY_UP_TO
    step = 7 if week else 1
    return ("week" if week else "day"), _days(p.start, p.end, p.tz, step), _days(p.prev_start, p.prev_last, p.tz, step)


def finished_conds(org_id: str, dropped: set) -> list:
    """Finished jobs, as the Work orders closed report counts them; the caller adds the dates."""
    return [Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
            Order.status.notin_(sorted(dropped) or [""]), Order.closed_at.isnot(None)]


async def totals(db, org_id: str, measure: str, windows: list, places, job_conds: list, tz: str,
                 dropped: Optional[set] = None, nets: Optional[list] = None, apart: Optional[list] = None) -> list:
    """The measure's figure for each (from, to) window, by its report's own rule. `nets`:
    net sales' figures for the same windows when the caller has them. `apart`: a list given, for
    profit, each window's spending left out for want of an exchange rate."""
    if dropped is None:
        dropped = await revenue.dropped_keys(db, org_id)
    if measure == "jobs_finished":
        lo, hi = revenue._span(windows)
        at = sorted((await db.execute(select(Order.closed_at).where(
            *finished_conds(org_id, dropped), Order.closed_at >= lo, Order.closed_at <= hi,
            *at_places(Order.location_id, places), *job_conds))).scalars())
        return [bisect_right(at, dt) - bisect_right(at, df - timedelta(microseconds=1)) for df, dt in windows]
    if nets is None:
        nets = await revenue.net_sales_windows(db, org_id, windows, places, dropped=dropped)
    if measure == "sales":
        return [n["revenue"] for n in nets]
    where = None if places is None else [places] if isinstance(places, str) else list(places)
    spent = await revenue.spending_windows(db, org_id, windows, tz, where)
    if apart is not None:
        apart.extend(left_out for _, _, left_out in spent)
    return [q2(n["revenue"] - n["cogs"] - opex - fees) for n, (opex, fees, _) in zip(nets, spent)]


def _running(parts: list) -> list:
    """From the first bucket's start to each one's end."""
    return [(parts[0][1], dt) for _, _, dt in parts]


def _points(parts: list, running: list) -> list:
    return [{**label, "value": q2(x - (running[i - 1] if i else 0))} for i, ((label, _, _), x) in
            enumerate(zip(parts, running))]


def line_windows(p: Period) -> list:
    """The windows `series` reads for a line with no forecast, in its order."""
    _, now, before = buckets(p)
    return [*_running(now), *_running(before), p.before]


async def series(db, org_id: str, measure: str, p: Period, places, job_conds: list = (), *,
                 dropped: Optional[set] = None, nets: Optional[list] = None) -> dict:
    """points and previous_points (per hour, day or week), the totals, and the month's forecast. `nets`:
    net sales' figures for `line_windows` when the caller has them (profit)."""
    unit, now, before = buckets(p)
    earlier = []
    reason = ("not_this_month" if p.key != "month" else "not_for_profit" if measure == "profit"
              else "too_early" if p.end.day <= FULL_DAYS else None)
    if reason is None:          # the month before last too, to know how the shop's weeks go
        first = _month_before(p.prev_start)
        earlier = _days(first, p.prev_start - timedelta(days=1), p.tz)
    groups = [now, before, *([earlier] if earlier else [])]
    windows = [w for g in groups for w in _running(g)]
    apart: list = []
    got = await totals(db, org_id, measure, [*windows, p.before], places, job_conds, p.tz, dropped, nets, apart)
    runs, i = [], 0
    for g in groups:
        runs.append(got[i:i + len(g)])
        i += len(g)
    points, previous = _points(now, runs[0]), _points(before, runs[1])
    out = {"measure": measure, "unit": unit, "points": points, "previous_points": previous,
           "total": runs[0][-1], "previous_to_date": got[-1], "previous_total": runs[1][-1],
           "forecast": None, "forecast_reason": reason}
    if measure == "profit":
        out["unconverted"] = apart[len(now) - 1]
    if earlier:
        daily = {date.fromisoformat(x["date"]): float(x["value"])
                 for x in [*_points(earlier, runs[2]), *previous, *points]}
        out["forecast"], out["forecast_reason"] = forecast(daily, p.today)
        if out["forecast"] and measure == "jobs_finished":
            out["forecast"] = {"total": round(out["forecast"]["total"]), "points": [
                {**x, "total": round(x["total"])} for x in out["forecast"]["points"]]}
    return out


# ── where the month is heading ─────────────────────────────────────────────────
FULL_DAYS = 7              # whole days of the month needed first
PATTERN_DAYS = 56          # the shop's weeks are read from the last eight
SELLING_DAYS = 5           # a month with fewer days of sales than this says nothing
STARTED_BY = 10            # ...and one whose first sale came later than this wasn't a full month
HUGE = 3.0                 # a day counts for at most this many times an ordinary day


def forecast(daily: dict, today: date) -> tuple:
    """({"total", "points": [{"date", "total"}]}, None) or (None, why not). `daily`: {shop day: value}
    from the month before last up to today.

    What is still to come is an ordinary day of each weekday left: the average of that weekday over the
    last eight weeks, closed days included as the nothing they were, and no day counted for more than
    HUGE times the shop's middle selling day, so one huge job isn't expected every week. Today still
    brings what an ordinary one would, less what it has brought already. When refunds took so much that
    the month would end below nothing, or below what it had already made, no number is given."""
    if today.day <= FULL_DAYS:
        return None, "too_early"
    month = today.replace(day=1)
    one = month - timedelta(days=1)
    two = one.replace(day=1) - timedelta(days=1)
    for last in (one, two):
        sold = [d for d, v in daily.items() if v > 0 and (d.year, d.month) == (last.year, last.month)]
        if len(sold) < SELLING_DAYS or min(sold).day > STARTED_BY:
            return None, "not_enough_history"
    past = {today - timedelta(days=i): daily.get(today - timedelta(days=i), 0.0) for i in range(1, PATTERN_DAYS + 1)}
    selling = [v for v in past.values() if v > 0]
    if len(selling) < SELLING_DAYS:
        return None, "not_enough_history"
    most = HUGE * median(selling)
    usual = {}
    for weekday in range(7):
        same = [max(-most, min(v, most)) for d, v in past.items() if d.weekday() == weekday]
        usual[weekday] = max(0.0, sum(same) / len(same))
    made = [0.0, *accumulate(v for d, v in sorted(daily.items()) if d >= month)]
    total = made[-1]
    total += max(0.0, usual[today.weekday()] - daily.get(today, 0.0))
    points = [{"date": today.isoformat(), "total": q2(total)}]
    for n in range(today.day + 1, monthrange(today.year, today.month)[1] + 1):
        day = today.replace(day=n)
        total += usual[day.weekday()]
        points.append({"date": day.isoformat(), "total": q2(total)})
    if total < max(made):
        return None, "refunds"
    return {"total": points[-1]["total"], "points": points}, None


# ── the monthly target ─────────────────────────────────────────────────────────
async def _target_row(db, org_id: str) -> Optional[AutomationSetting]:
    return (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == TARGET_KEY))).scalars().first()


async def get_target(db, org_id: str) -> Optional[float]:
    """What the whole shop wants to sell in a month (net sales), or None."""
    row = await _target_row(db, org_id)
    amount = (row.config or {}).get("monthly_sales") if row else None
    return float(amount) if amount else None


async def set_target(db, org_id: str, amount: Optional[float]) -> Optional[float]:
    """Returns what it was. The caller commits."""
    row = await _target_row(db, org_id)
    if row is None:
        row = AutomationSetting(org_id=org_id, key=TARGET_KEY, enabled=True, config={})
        db.add(row)
    was = (row.config or {}).get("monthly_sales")
    row.config = {**(row.config or {}), "monthly_sales": amount}
    return was


def last_weeks(tz, n: int = 8) -> list:
    """[({"date"}, from, to)] of the last `n` weeks, Monday to Sunday as timesheets count them, this
    one up to today."""
    today = today_in(tz)
    return _days(today - timedelta(days=today.weekday() + 7 * (n - 1)), today, tz, 7)


async def weeks(db, org_id: str, places, job_conds: list, tz: str, n: int = 8) -> list:
    """Jobs taken in and finished in each of the last `n` weeks (`last_weeks`)."""
    parts = last_weeks(tz, n)
    lo, hi = parts[0][1], parts[-1][2]
    mine = [*at_places(Order.location_id, places), *job_conds]
    finished = await totals(db, org_id, "jobs_finished", [(a, b) for _, a, b in parts], places, job_conds, tz)
    made = sorted((await db.execute(select(Order.created_at).where(
        Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
        Order.created_at >= lo, Order.created_at <= hi, *mine))).scalars())
    return [{"from": label["date"], "finished": done,
             "created": bisect_right(made, b) - bisect_right(made, a - timedelta(microseconds=1))}
            for (label, a, b), done in zip(parts, finished)]
