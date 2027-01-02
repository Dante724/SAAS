"""How well the work went, from what is recorded: finished on time, fixed the first time, how long
repairs take and what held the late ones up. One set of rules for Home, its Team tab, each person's own
page and Watchdog's scorecard.

**Done**: a job was done when its work was: the start of its last unbroken stay in a ready or closed
status (status history), or its closing time when the history doesn't say. A customer who collects late
doesn't make the job late.

**On time**: of the finished jobs that had a due time, the ones done by it, on their branch's clock.

**Came back**: after the job closed, and within COMEBACK_DAYS, a job was started as carrying on from it,
the job itself was reopened a day or more later, or the same item came in for the same thing: at least
one of the same services, or the same problem word for word. A service on more than a third of the shop's
jobs (a check-up, a booking-in fee) says nothing about what was wrong, so alone it doesn't count: the
catalog has no mark for such services. The same item in for something else isn't a failed repair, and nothing is guessed from
similar words. Splitting an item off into its own job isn't
coming back. A job with no item and no such link can't be followed, so it isn't counted. It counts for
the person who did the first job: when a reopened job was given to somebody else, the one before them.

**Held up**: each late job once, under where it spent the most time between coming in and being done.
The shop names its own statuses, so a waiting status, and any other one it named itself, is its own
reason under the shop's name. The other stages are one reason each, and time the history can't place is
"Other"."""
import re
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median, quantiles
from typing import Optional

from sqlalchemy import case, func, select

from backend.models import AuditLog, Order, OrderItem, OrderLine, OrderStatus, OrderStatusLog, TimeEntry
from backend.services.dates import utc_to_wall
from backend.services.home import at_places
from backend.services.revenue import chunks
from backend.services.sales_mix import is_discount, is_service

COMEBACK_DAYS = 30
REOPENED_AFTER = timedelta(days=1)     # reopened sooner is a slip of the finger, not a come-back
USUAL_DAYS = 182                       # the usual repair time is read from this long before the period
USUAL_MIN_DAYS, USUAL_MIN_JOBS = 20, 30
DONE_GROUPS = ("ready", "closed")
ON_MOST = 1 / 3                        # a service on a bigger share of the jobs says nothing about one...
ON_MOST_MIN_JOBS = 20                  # ...told from this many jobs; with fewer every service counts


async def status_groups(db, org_id: str) -> dict:
    """{key: (group, name)} of the shop's work-order statuses, the ones it has since removed
    too (they are only switched off), so old history still says where the time went."""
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
_PLACEHOLDER = re.compile(r"booked appointment|from \w+ chat")      # written by Tekly, not by anybody


def _same(text: Optional[str]) -> Optional[str]:
    """A typed service or problem, ready to compare: case, spacing and punctuation don't matter."""
    words = " ".join(re.findall(r"\w+", (text or "").casefold()))
    return None if not words or _PLACEHOLDER.fullmatch(words) else words


async def _work_done(db, org_id: str, ids: set) -> dict:
    """{(job id, item id): what was done to the item there and what was wrong with it}. A line or a
    problem that names no item is the whole job's: its services are every item's, its problem the
    job's own item's."""
    out: dict = defaultdict(set)
    for part in chunks(sorted(ids)):
        items: dict = defaultdict(set)
        for oid, item, mine, its, whole in (await db.execute(
                select(Order.id, Order.device_id, OrderItem.asset_id, OrderItem.complaint, Order.complaint)
                .outerjoin(OrderItem, OrderItem.order_id == Order.id)
                .where(Order.org_id == org_id, Order.id.in_(part)))).all():
            items[oid] |= {item, mine} - {None}
            for thing, text in ((mine, its), (item, whole)):
                if thing and _same(text):
                    out[(oid, thing)].add(("problem", _same(text)))
        for oid, item, ref, name in (await db.execute(
                select(OrderLine.order_id, OrderItem.asset_id, OrderLine.ref_id, OrderLine.description)
                .outerjoin(OrderItem, OrderItem.id == OrderLine.order_item_id)
                .where(OrderLine.org_id == org_id, OrderLine.order_id.in_(part), is_service, ~is_discount))).all():
            for thing in ({item} if item else items[oid]):
                out[(oid, thing)] |= {("service", x) for x in (ref, _same(name)) if x}
    return out


async def _on_most_jobs(db, org_id: str, until: datetime) -> set:
    """The services (as in _work_done) on more than ON_MOST of the jobs taken in over the half
    year before `until`."""
    here = [OrderLine.org_id == org_id, Order.org_id == org_id, Order.is_estimate == False,  # noqa: E712
            Order.archived == False, Order.created_at > until - timedelta(days=USUAL_DAYS),  # noqa: E712
            Order.created_at <= until, is_service, ~is_discount]
    jobs = func.count(func.distinct(OrderLine.order_id))
    total = (await db.execute(select(jobs).join(Order, Order.id == OrderLine.order_id).where(*here))).scalar() or 0
    if total < ON_MOST_MIN_JOBS:
        return set()
    n: dict = defaultdict(int)
    # written in a few ways, one service is a few rows: the rare ones can't make up a third
    for ref, name, count in (await db.execute(select(OrderLine.ref_id, OrderLine.description, jobs).join(
            Order, Order.id == OrderLine.order_id).where(*here).group_by(OrderLine.ref_id, OrderLine.description)
            .having(jobs >= total * 0.02))).all():
        for x in {ref, _same(name)} - {None}:
            n[("service", x)] += count
    return {x for x, count in n.items() if count > total * ON_MOST}


async def _before_reopening(db, org_id: str, reopened: dict) -> dict:
    """{job id: who it was assigned to when it was first closed}, for reopened jobs ({id: closed at})
    that were given to somebody else since, from the activity log."""
    out: dict = {}
    for part in chunks(sorted(reopened)):
        for oid, at, diff, before in (await db.execute(select(
                AuditLog.entity_id, AuditLog.created_at, AuditLog.diff, AuditLog.before).where(
                AuditLog.org_id == org_id, AuditLog.entity_type.in_(("orders", "order")), AuditLog.entity_id.in_(part),
                AuditLog.created_at > min(reopened[i] for i in part)).order_by(AuditLog.created_at))).all():
            if oid in out or at <= reopened[oid]:
                continue
            moved = (diff or {}).get("assigned_to_id")          # handed over on the job (orders._audit_assignment)
            if isinstance(moved, dict) and "from" in moved:
                out[oid] = moved["from"]
            elif "assigned_to_id" in (before or {}):            # or by anything else (db/activity)
                out[oid] = before["assigned_to_id"]
    return out


class Returns:
    """Which jobs can be `followed`, `when` the ones that came back did, and `whose` they were."""

    def __init__(self):
        self.followed, self.when, self.whose = set(), {}, {}

    def who(self, o) -> Optional[str]:
        return self.whose.get(o.id, o.assigned_to_id)


async def came_back(db, org_id: str, jobs: list, logs: dict, group) -> Returns:
    """`jobs` are (id, closed_at, device_id, assigned_to_id) rows, `logs` their status history in order,
    `group(key)` a status's stage."""
    out = Returns()
    if not jobs:
        return out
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

    def after(j, r): return r.id != j.id and j.closed_at < r.created_at <= j.closed_at + timedelta(days=COMEBACK_DAYS)
    again = {j.id: [r.created_at for r in linked[j.id] if after(j, r)] for j in jobs}
    met = [(j, r, item) for j in jobs for item in items[j.id] for r in by_item[item]
           if after(j, r) and r.split_from_order_id != j.id]
    work = await _work_done(db, org_id, {x.id for j, r, _ in met for x in (j, r)}) if met else {}
    alike = [(j, r, both) for j, r, item in met
             if (both := work.get((j.id, item), set()) & work.get((r.id, item), set()))]
    usual = await _on_most_jobs(db, org_id, last) if any(
        all(kind == "service" for kind, _ in both) for *_, both in alike) else set()
    for j, r, both in alike:
        if both - usual:
            again[j.id].append(r.created_at)

    reopened = {}
    for j in jobs:
        closed = None
        for log in logs.get(j.id, ()):       # closed, then open again days later
            g = group(log.to_status)
            if g == "closed":
                closed = closed or log.changed_at
            elif closed is not None:
                if g not in (None, "dropped") and REOPENED_AFTER <= log.changed_at - closed <= timedelta(days=COMEBACK_DAYS):
                    again[j.id].append(log.changed_at)
                    reopened.setdefault(j.id, closed)
                closed = None
        if items[j.id] or again[j.id]:
            out.followed.add(j.id)
        if again[j.id]:
            out.when[j.id] = min(again[j.id])
    if reopened:
        out.whose = await _before_reopening(db, org_id, reopened)
    return out


async def comebacks(db, org_id: str, jobs: Finished) -> Returns:
    return await came_back(db, org_id, jobs.rows, jobs.logs, jobs.group)


def ever_reopened(org_id: str, groups: dict):
    """Ids of jobs that left a closed status for an open one."""
    closed = sorted(k for k, (g, _) in groups.items() if g == "closed") or [""]
    ended = sorted(k for k, (g, _) in groups.items() if g in ("closed", "dropped")) or [""]
    return select(OrderStatusLog.order_id).where(
        OrderStatusLog.org_id == org_id, OrderStatusLog.from_status.in_(closed), OrderStatusLog.to_status.notin_(ended))


def first_time(jobs: Finished, seen: Returns, windows: list, now: datetime, who: Optional[str] = None) -> dict:
    """{"value", "previous", "came_back", "finished", "watching"}: the share of followed jobs that did
    not come back. Jobs just finished haven't had the time to: `watching` says how many are still inside
    their days, and the period before is taken as it stood the same time after it ended, so the two
    have had equally long."""
    back, out = seen.when, []
    for w, until in zip(windows, (now, now - (windows[0][0] - windows[1][0]))):
        mine = [o for o in jobs.within(w) if o.id in seen.followed and (who is None or seen.who(o) == who)]
        out.append((mine, sum(1 for o in mine if o.id in back and back[o.id] <= until)))
    (mine, n), (before, n_before) = out
    watching = sum(1 for o in mine if o.id not in back and o.closed_at > now - timedelta(days=COMEBACK_DAYS))
    return {"value": pct(len(mine) - n, len(mine)), "previous": pct(len(before) - n_before, len(before)),
            "came_back": n, "previous_came_back": n_before, "finished": len(mine), "watching": watching}


# ── what held the late ones up ─────────────────────────────────────────────────
STAGE_LABELS = {"new": "Waiting to start", "in_progress": "Being worked on", "ready": "Ready, then worked on again"}


def _named_by_shop(name: Optional[str]) -> bool:
    """Not one of the names a new shop's statuses come with."""
    from backend.routers.statuses import DEFAULT_STATUSES
    return name not in {s[1] for s in DEFAULT_STATUSES}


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
        by_reason[(f"status:{key}", name) if group == "pending" or (group in STAGE_LABELS and _named_by_shop(name))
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
