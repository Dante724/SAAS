"""144ax — shared labour-actuals helpers.

One definition of "actual clocked time" so the inline WO booked-vs-actual widget and the
Labour-efficiency report can never drift apart. Actual = JOB time entries (not break/admin),
live-aware for a still-running timer, excluding voided entries.
"""

from datetime import timedelta

from sqlalchemy import func, or_, select

from backend.models import TimeEntry
from backend.services.dates import now_utc

PAUSED_FOR = timedelta(hours=24)      # a paused job is offered for a day
AUTO_STOP_HOURS = 12          # a timer left running longer than this is force-stopped + flagged


def entry_seconds(e, now=None) -> int:
    """Clocked seconds for one entry; counts a still-running timer up to now, or to
    the limit it will be stopped at. A running timer that
    shares its time with another needs load_live() first, which works out its share."""
    if e.ended_at:
        return int(e.duration_sec or 0)
    live = getattr(e, "_live_sec", None)
    if live is not None:
        return live
    if not e.started_at:
        return 0
    lo, hi = span(e, now or now_utc())
    return max(0, int((hi - lo).total_seconds()))


def seconds_left(e, now=None) -> int:
    """How much longer a running timer counts before the limit it will be stopped at."""
    lo, _ = span(e, now or now_utc())
    return max(0, int((lo + timedelta(hours=AUTO_STOP_HOURS) - (now or now_utc())).total_seconds()))


# ── several jobs at once ──
# A person's time on several jobs at once is split evenly, moment by moment: two jobs over one hour
# are 30 minutes each. The share is worked out from the entries' own start and end times, so the
# parts never add up to more than the real time, after an edit or a void too.

def span(e, now) -> tuple:
    """(start, end) of an entry; a running one ends now, or at the 12 h limit it will be stopped at."""
    return e.started_at, e.ended_at or max(e.started_at, min(now, e.started_at + timedelta(hours=AUTO_STOP_HOURS)))


def shared_seconds(e, others, now) -> int:
    """This entry's even share of its own time. `others`: the person's other shared entries."""
    lo, hi = span(e, now)
    spans = [s for s in (span(o, now) for o in others if o.id != e.id) if s[0] < hi and s[1] > lo]
    cuts = sorted({lo, hi, *(t for s in spans for t in s if lo < t < hi)})
    total = 0.0
    for a, b in zip(cuts, cuts[1:]):
        n = 1 + sum(1 for s in spans if s[0] <= a and s[1] >= b)
        total += (b - a).total_seconds() / n
    return max(0, int(total + 1e-6))      # the shares of one hour stay one hour despite float noise


async def shared_entries(db, org_id, employee_ids, lo, hi) -> list:
    """The people's shared entries (not voided) that touch [lo, hi]."""
    return list((await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == org_id, TimeEntry.employee_id.in_(list(employee_ids)),
        TimeEntry.shared == True, TimeEntry.state != "void", TimeEntry.started_at < hi,  # noqa: E712
        or_(TimeEntry.ended_at.is_(None), TimeEntry.ended_at > lo)))).scalars().all())


async def load_live(db, entries) -> None:
    """Work out the running shared entries' seconds up to now, for entry_seconds()."""
    now = now_utc()
    live = [e for e in entries if e.ended_at is None and e.shared and e.state != "void"]
    if not live:
        return
    others = await shared_entries(db, live[0].org_id, {e.employee_id for e in live},
                                  min(e.started_at for e in live), now)
    by_emp: dict = {}
    for o in others:
        by_emp.setdefault(o.employee_id, []).append(o)
    for e in live:
        e._live_sec = shared_seconds(e, by_emp.get(e.employee_id, []), now)


def is_job_actual(e) -> bool:
    return e.category == "job" and e.state != "void"


async def clock_people(db, order, entries, names: dict) -> list:
    """Who has worked on each line of a job, for its clock: one row per person and line (a null line
    is the whole job) with all their time on it, whether they are on it now or paused it, and how
    many jobs they are running at once, since those share each second. Two of their timers can be on
    the same row (a line removed while both ran), so `entry_ids` names every running one.
    `left_seconds`: how long they still count. Call after load_live()."""
    rows: dict = {}
    fresh = now_utc() - PAUSED_FOR
    resumable = order.closed_at is None and not order.archived
    for e in entries:
        if not is_job_actual(e):
            continue
        p = rows.setdefault((e.employee_id, e.order_line_id), {
            "employee_id": e.employee_id, "name": names.get(e.employee_id, "—"), "order_line_id": e.order_line_id,
            "total_seconds": 0, "running": False, "paused": False, "entry_ids": [], "left_seconds": None, "jobs": 1, "_shared": False})
        p["total_seconds"] += entry_seconds(e)
        if e.ended_at is None:
            p.update(running=True, left_seconds=max(p["left_seconds"] or 0, seconds_left(e)),
                     _shared=p["_shared"] or bool(e.shared))
            p["entry_ids"].append(e.id)
        elif resumable and e.paused and e.state in ("stopped", "approved") and e.ended_at > fresh:
            p["paused"] = True
    sharing = {k[0] for k, p in rows.items() if p["_shared"]}
    if sharing:
        many = dict((await db.execute(select(TimeEntry.employee_id, func.count()).where(
            TimeEntry.org_id == order.org_id, TimeEntry.employee_id.in_(sharing), TimeEntry.shared == True,  # noqa: E712
            TimeEntry.ended_at.is_(None), TimeEntry.state != "void").group_by(TimeEntry.employee_id))).all())
        for (emp, _), p in rows.items():
            if p["_shared"]:
                p["jobs"] = max(1, many.get(emp, 1))
    for p in rows.values():
        p["paused"] = p["paused"] and not p["running"]
        del p["_shared"]
    return list(rows.values())


async def line_actual_seconds(db, order_id) -> dict:
    """{order_line_id: seconds} of JOB clocked time per line for one order (live-aware)."""
    rows = (await db.execute(select(TimeEntry).where(
        TimeEntry.order_id == order_id))).scalars().all()
    await load_live(db, rows)
    out: dict = {}
    for e in rows:
        lid = getattr(e, "order_line_id", None)
        if not lid or not is_job_actual(e):
            continue
        out[lid] = out.get(lid, 0) + entry_seconds(e)
    return out
