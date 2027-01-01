"""How well the work went, from what is recorded: finished on time, fixed the first time, how long
repairs take and what held the late ones up. One set of rules for Home, its Team tab, each person's own
page and Watchdog's scorecard.

**Done**: a job was done when its work was: the start of its last unbroken stay in a ready or closed
status (status history), or its closing time when the history doesn't say. A customer who collects late
doesn't make the job late.

**On time**: of the finished jobs that had a due time, the ones done by it, on their branch's clock.

**Came back**: after the job closed, and within COMEBACK_DAYS, the same item came in on another job, a
job was started as carrying on from it, or the job itself was reopened a day or more later. Nothing is
guessed from what anybody typed. Splitting an item off into its own job isn't coming back. A job with no
item and no such link can't be followed, so it isn't counted.

**Held up**: each late job once, under where it spent the most time between coming in and being done.
The shop names its own statuses, so a waiting status is its own reason under the shop's name, the other
stages are one reason each, and time the history can't place is "Other"."""
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median, quantiles
from typing import Optional

from sqlalchemy import case, func, select

from backend.models import Order, OrderItem, OrderStatus, OrderStatusLog, TimeEntry
from backend.services.dates import utc_to_wall
from backend.services.home import at_places
from backend.services.revenue import chunks

COMEBACK_DAYS = 30
REOPENED_AFTER = timedelta(days=1)     # reopened sooner is a slip of the finger, not a come-back
USUAL_DAYS = 182                       # the usual repair time is read from this long before the period
USUAL_MIN_DAYS, USUAL_MIN_JOBS = 20, 30
DONE_GROUPS = ("ready", "closed")


async def status_groups(db, org_id: str) -> dict:
    """{key: (group, name)} of the shop's work-order statuses. One the shop has removed isn't in it:
    time spent there counts as "Other"."""
    return {k: (g, n) for k, g, n in (await db.execute(select(
        OrderStatus.key, OrderStatus.status_group, OrderStatus.name).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == "work_order"))).all()}


class Finished:
    """The jobs finished in a few windows (closed in them, dropped ones left out: Work orders closed),
    with their status history."""

    def __init__(self, groups: dict, rows: list, logs: dict, at):
        self.groups, self.rows, self.logs, self.at = groups, rows, logs, at

    def within(self, window) -> list:
        return [o for o in self.rows if window[0] <= o.closed_at <= window[1]]

    def group(self, key: Optional[str]) -> Optional[str]:
        return self.groups.get(key, (None, None))[0]

    def done_at(self, o) -> datetime:
        since = None
        for log in self.logs.get(o.id, ()):
            if self.group(log.to_status) in DONE_GROUPS:
                since = since or log.changed_at
            else:
                since = None
        return min(since or o.closed_at, o.closed_at)

    def late(self, o) -> bool:
        """`due_at` is a time on the branch's own clock."""
        return utc_to_wall(self.done_at(o), self.at.zone(o.location_id)) > o.due_at


async def finished_jobs(db, org_id: str, windows: list, conds: list, at, *, groups: Optional[dict] = None) -> Finished:
    """`at`: dates.wall_now_for's answer. `conds` on Order: the branches and jobs to read. `groups`:
    status_groups' answer when the caller has it."""
    groups = groups or await status_groups(db, org_id)
    dropped = sorted(k for k, (g, _) in groups.items() if g == "dropped")
    lo, hi = min(w[0] for w in windows), max(w[1] for w in windows)
    mine = [Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
            Order.status.notin_(dropped or [""]), Order.closed_at >= lo, Order.closed_at <= hi, *conds]
    rows = [o for o in (await db.execute(select(
        Order.id, Order.assigned_to_id, Order.created_at, Order.closed_at, Order.due_at, Order.location_id,
        Order.device_id, Order.type_id).where(*mine))).all() if any(a <= o.closed_at <= b for a, b in windows)]
    return Finished(groups, rows, await history(db, org_id, [o.id for o in rows]), at)


async def history(db, org_id: str, ids: list) -> dict:
    """{job id: its status changes, oldest first}."""
    logs = defaultdict(list)
    for part in chunks(ids):
        for log in (await db.execute(select(
                OrderStatusLog.order_id, OrderStatusLog.from_status, OrderStatusLog.to_status,
                OrderStatusLog.changed_at).where(OrderStatusLog.org_id == org_id, OrderStatusLog.order_id.in_(part))
                .order_by(OrderStatusLog.changed_at, OrderStatusLog.id))).all():
            logs[log.order_id].append(log)
    return logs


def pct(part: float, whole: float) -> Optional[float]:
    return round(part / whole * 100, 1) if whole else None


def on_time(jobs: Finished, windows: list, who: Optional[str] = None) -> dict:
    """{"value", "previous", "done", "counted"}; `who`: one person's jobs."""
    out = []
    for w in windows:
        due = [o for o in jobs.within(w) if o.due_at and (who is None or o.assigned_to_id == who)]
        out.append((sum(not jobs.late(o) for o in due), len(due)))
    return {"value": pct(*out[0]), "previous": pct(*out[1]), "done": out[0][0], "counted": out[0][1]}


# ── came back ──────────────────────────────────────────────────────────────────
async def came_back(db, org_id: str, jobs: list, logs: dict, group) -> tuple:
    """(ids of `jobs` that can be followed, {id: when it came back}). `jobs` are (id, closed_at,
    device_id) rows, `logs` their status history in order, `group(key)` a status's stage."""
    if not jobs:
        return set(), {}
    items = defaultdict(set)
    for j in jobs:
        if j.device_id:
            items[j.id].add(j.device_id)
    for part in chunks([j.id for j in jobs]):
        for oid, item in (await db.execute(select(OrderItem.order_id, OrderItem.asset_id).where(
                OrderItem.org_id == org_id, OrderItem.order_id.in_(part), OrderItem.asset_id.isnot(None)))).all():
            items[oid].add(item)
    first, last = min(j.closed_at for j in jobs), max(j.closed_at for j in jobs) + timedelta(days=COMEBACK_DAYS)
    by_item, linked = defaultdict(list), defaultdict(list)
    for r in (await db.execute(select(
            Order.id, Order.created_at, Order.device_id, Order.continued_from_order_id, Order.split_from_order_id,
            OrderItem.asset_id).outerjoin(OrderItem, OrderItem.order_id == Order.id).where(
            Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
            Order.created_at > first, Order.created_at <= last))).all():
        for item in {r.device_id, r.asset_id} - {None}:
            by_item[item].append(r)
        if r.continued_from_order_id:
            linked[r.continued_from_order_id].append(r)
    followed, back = set(), {}
    for j in jobs:
        end = j.closed_at + timedelta(days=COMEBACK_DAYS)
        again = [r.created_at for r in [*linked[j.id], *(r for i in items[j.id] for r in by_item[i])]
                 if r.id != j.id and r.split_from_order_id != j.id and j.closed_at < r.created_at <= end]
        closed = None
        for log in logs.get(j.id, ()):       # closed, then open again days later
            g = group(log.to_status)
            if g == "closed":
                closed = closed or log.changed_at
            elif closed is not None:
                if g not in (None, "dropped") and REOPENED_AFTER <= log.changed_at - closed <= timedelta(days=COMEBACK_DAYS):
                    again.append(log.changed_at)
                closed = None
        if items[j.id] or again:
            followed.add(j.id)
        if again:
            back[j.id] = min(again)
    return followed, back


async def comebacks(db, org_id: str, jobs: Finished) -> tuple:
    return await came_back(db, org_id, jobs.rows, jobs.logs, jobs.group)


def first_time(jobs: Finished, seen: tuple, windows: list, now: datetime, who: Optional[str] = None) -> dict:
    """{"value", "previous", "came_back", "finished", "watching"}: the share of followed jobs that did
    not come back. Jobs just finished haven't had the time to: `watching` says how many are still inside
    their days, and the period before is taken as it stood the same time after it ended, so the two
    have had equally long."""
    followed, back = seen
    out = []
    for w, until in zip(windows, (now, now - (windows[0][0] - windows[1][0]))):
        mine = [o for o in jobs.within(w) if o.id in followed and (who is None or o.assigned_to_id == who)]
        out.append((mine, sum(1 for o in mine if o.id in back and back[o.id] <= until)))
    (mine, n), (before, n_before) = out
    watching = sum(1 for o in mine if o.id not in back and o.closed_at > now - timedelta(days=COMEBACK_DAYS))
    return {"value": pct(len(mine) - n, len(mine)), "previous": pct(len(before) - n_before, len(before)),
            "came_back": n, "previous_came_back": n_before, "finished": len(mine), "watching": watching}


# ── what held the late ones up ─────────────────────────────────────────────────
STAGE_LABELS = {"new": "Waiting to start", "in_progress": "Being worked on", "ready": "Ready, then worked on again"}


def _reason(jobs: Finished, o) -> tuple:
    """(key, label) of where the job spent the most time before it was done."""
    spent: dict = defaultdict(float)
    done, logs = jobs.done_at(o), jobs.logs.get(o.id, [])
    start = max((i for i, log in enumerate(logs) if log.from_status is None), default=None)
    if start is not None:          # taken in, or made from an estimate: the job's own time starts there
        since, status, logs = logs[start].changed_at, logs[start].to_status, logs[start + 1:]
    else:
        since, status = o.created_at, logs[0].from_status if logs else None
    for log in logs:
        # a step nobody recorded lies in between: whose time this was can't be told
        known = status if log.from_status in (None, status) else None
        spent[known] += max(0.0, (min(log.changed_at, done) - since).total_seconds())
        since, status = min(log.changed_at, done), log.to_status
    spent[status] += max(0.0, (done - since).total_seconds())
    by_reason: dict = defaultdict(float)
    for key, secs in spent.items():
        group, name = jobs.groups.get(key, (None, None))
        by_reason[(f"status:{key}", name) if group == "pending"
                  else (group, STAGE_LABELS[group]) if group in STAGE_LABELS else ("other", "Other")] += secs
    return max(by_reason, key=by_reason.get) if any(by_reason.values()) else ("other", "Other")


def held_up(jobs: Finished, window) -> Optional[dict]:
    """None when no finished job had a due time."""
    due = [o for o in jobs.within(window) if o.due_at]
    if not due:
        return None
    n: dict = defaultdict(int)
    late = [o for o in due if jobs.late(o)]
    for o in late:
        n[_reason(jobs, o)] += 1
    rows = [{"key": k, "label": label, "jobs": c} for (k, label), c in n.items()]
    return {"late_jobs": len(late), "reasons": sorted(rows, key=lambda r: (r["key"] == "other", -r["jobs"], r["label"]))}


# ── how long a repair takes ────────────────────────────────────────────────────
def usual_range(days: dict) -> Optional[dict]:
    """The shop's normal range of days' typical repair times ({day: [days each job took]}), from its
    quartiles: 1.5 times their distance either side (at least half a day), so one odd job or a strange
    week hardly moves it. None until USUAL_MIN_DAYS days and USUAL_MIN_JOBS jobs."""
    if len(days) < USUAL_MIN_DAYS or sum(map(len, days.values())) < USUAL_MIN_JOBS:
        return None
    low, _, high = quantiles([median(v) for v in days.values()], n=4, method="inclusive")
    room = max(1.5 * (high - low), 0.5)
    return {"from": round(max(0.0, low - room), 1), "to": round(high + room, 1)}


async def repair_time(db, org_id: str, windows: list, conds: list, tz, dropped: set) -> Optional[dict]:
    """Days from taking a job in to closing it, by the day jobs were closed: the typical (middle) job of
    each day, the average of the period and of the one before, and the days outside the usual range."""
    start = windows[0][0] - timedelta(days=USUAL_DAYS)
    now, before, earlier, by_day = [], [], defaultdict(list), defaultdict(list)
    for created, closed in (await db.execute(select(Order.created_at, Order.closed_at).where(
            Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
            Order.status.notin_(sorted(dropped) or [""]), Order.closed_at >= min(start, windows[1][0]),
            Order.closed_at <= windows[0][1], *conds))).all():
        if created is None or closed < created:
            continue
        took, day = (closed - created).total_seconds() / 86400, utc_to_wall(closed, tz).date()
        if closed >= windows[0][0]:
            now.append(took)
            by_day[day].append(took)
        elif closed >= start:
            earlier[day].append(took)
        if windows[1][0] <= closed <= windows[1][1]:
            before.append(took)
    if not now:
        return None
    usual = usual_range(earlier)
    points = [{"date": d.isoformat(), "days": round(median(v), 1), "jobs": len(v)} for d, v in sorted(by_day.items())]
    return {"average_days": round(sum(now) / len(now), 1),
            "previous_days": round(sum(before) / len(before), 1) if before else None, "usual": usual,
            "history": {"days": len(earlier), "jobs": sum(map(len, earlier.values())),
                        "needed_days": USUAL_MIN_DAYS, "needed_jobs": USUAL_MIN_JOBS},
            "points": points,
            "unusual": [p for p in points if usual and not usual["from"] <= p["days"] <= usual["to"]]}


# ── hours ──────────────────────────────────────────────────────────────────────
async def hours(db, org_id: str, windows: list, places, ids: Optional[set]) -> list:
    """Per window {employee id: (billable seconds, clocked seconds)}, the same time as the Technician
    utilization report. `ids`: only these people (None = everyone)."""
    here = at_places(TimeEntry.location_id, places)
    if here:          # an entry with no branch of its own counts at its job's branch
        here = [here[0] | (TimeEntry.location_id.is_(None) & TimeEntry.order_id.in_(
            select(Order.id).where(Order.org_id == org_id, *at_places(Order.location_id, places))))]
    sec = func.coalesce(TimeEntry.duration_sec, 0)
    cols = []
    for df, dt in windows:
        inside = (TimeEntry.started_at >= df) & (TimeEntry.started_at <= dt)
        cols += [func.sum(case((inside & (TimeEntry.billable == True), sec), else_=0)),  # noqa: E712
                 func.sum(case((inside, sec), else_=0))]
    rows = (await db.execute(select(TimeEntry.employee_id, *cols).where(
        TimeEntry.org_id == org_id, TimeEntry.state != "void",
        TimeEntry.started_at >= min(w[0] for w in windows), TimeEntry.started_at <= max(w[1] for w in windows),
        *([] if ids is None else [TimeEntry.employee_id.in_(sorted(ids) or [""])]), *here)
        .group_by(TimeEntry.employee_id))).all()
    return [{r[0]: (int(r[1 + 2 * i] or 0), int(r[2 + 2 * i] or 0)) for r in rows} for i in range(len(windows))]


def hours_billed(per_window: list) -> dict:
    """{"value", "previous", "billed", "clocked"} over everyone in `hours`' answer."""
    (b, c), (pb, pc) = ((sum(x[0] for x in w.values()), sum(x[1] for x in w.values())) for w in per_window[:2])
    return {"value": pct(b, c), "previous": pct(pb, pc), "billed": round(b / 3600, 2), "clocked": round(c / 3600, 2)}
