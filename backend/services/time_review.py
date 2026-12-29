"""Owner decision 6: time flagged for review blocks payroll approval for its period.

A time entry (job clock) or an attendance shift with needs_review=True holds up every payroll
approval whose period holds it, until a manager corrects or confirms it with the edit endpoint
(PATCH /timeclock/entries/{id}, PATCH /timeclock/shifts/{id}), which clears the flag and writes an
audit row. The refusal names each flagged item by person, shop day and why it was flagged.

Only the clock that pays the person counts (owner, on #255): staff paid from shop attendance
(Employee.hourly_basis == "attendance", how timesheet approval and attendance wages pick the
source) are held up only by flagged shifts; everyone else (labour, the default) only by flagged
time entries. A flag on the other clock stays visible but blocks nothing.

PR D (audit H5): time a person logged or changed for themself, and time logged through the API, is
a "Request" (TimeEntry.review_reason manual / self_edit / api): flagged when it is written, with the
reason the person gave, so it holds up its period like any other flag until a manager confirms it.
Normal clock punches are never Requests. Entries of 12 h or more are flagged too (owner call D2).

The period is the one the approval itself uses: a window of shop days on the person's clock, as
naive-UTC [start, end) bounds (timesheet approval and attendance wages use the person's zone; a
payroll accrual uses the shop's, as its ledger sums do). An item counts when it started inside it.
"""
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select

from backend.models import AuditLog, Employee, Shift, TimeEntry, TimeEntryAudit
from backend.services.dates import now_utc, utc_iso, utc_to_wall

AUTO_STOP_HOURS = 12        # = timeclock.AUTO_STOP_HOURS (a service doesn't import a router; a test keeps them equal)
SHIFT_CAP_HOURS = 16        # = timeclock.SHIFT_CAP_HOURS
MAX_ENTRY_HOURS = 24        # owner call D2: a hand-made entry longer than this is refused
REQUESTS = ("manual", "self_edit", "api")   # = models.TIME_REQUEST_REASONS


def assert_plausible_span(start: datetime, end: datetime) -> None:
    """Owner call D2, for every hand-made entry (the screen, an edit, the API): it can't end in the
    future (a minute's grace for clock skew) or be longer than a day. Naive UTC in."""
    if end > now_utc() + timedelta(minutes=1):
        raise HTTPException(400, "Time can't end in the future. Add it once the work is done.")
    if end - start > timedelta(hours=MAX_ENTRY_HOURS):
        raise HTTPException(400, f"An entry can't be longer than {MAX_ENTRY_HOURS} hours. Split it into days.")


def too_long(start: datetime, end: datetime) -> bool:
    """Owner call D2: 12 h or more is flagged for a manager to look at, whoever made it."""
    return end - start >= timedelta(hours=AUTO_STOP_HOURS)


def _quoted(text: Optional[str]) -> str:
    return f': "{text}"' if text else ""


def paid_from_attendance(hourly_basis: Optional[str]) -> bool:
    """The pay-source rule payroll already uses (timeclock approve paths, payroll.attendance-wages):
    Employee.hourly_basis "attendance" pays from shifts, anything else (null = labour) from entries."""
    return (hourly_basis or "labour") == "attendance"


def _day_text(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _hours(v) -> str:
    v = float(v or 0)
    return f"{v:g} h" if v == int(v) else f"{v:.1f} h"


async def flagged_time(db, org_id: str, employee_ids: Iterable[str], start: datetime, end: datetime,
                       tz: Optional[str], *, entries: bool = True, shifts: bool = True) -> list[dict]:
    """The flagged items of these people that started in [start, end) on the clock that pays each
    of them: not voided time entries for labour staff, shifts for attendance staff. Oldest first,
    each as {kind, id, employee_id, employee_name, date, reason, started_at, ended_at} (the times
    prefill the screen's Edit form). `entries` / `shifts` narrow it
    further to one clock (an approval of that clock only)."""
    emps = (await db.execute(select(Employee.id, Employee.name, Employee.hourly_basis).where(
        Employee.org_id == org_id, Employee.id.in_([i for i in employee_ids if i])))).all()
    names = {i: n for i, n, _ in emps}
    by_shift = [i for i, _, basis in emps if paid_from_attendance(basis)]
    by_entry = [i for i, _, _ in emps if i not in by_shift]
    out: list[tuple[datetime, dict]] = []
    if entries and by_entry:
        rows = (await db.execute(select(TimeEntry).where(
            TimeEntry.org_id == org_id, TimeEntry.employee_id.in_(by_entry), TimeEntry.needs_review == True,  # noqa: E712
            TimeEntry.state != "void", TimeEntry.started_at >= start, TimeEntry.started_at < end)
            .order_by(TimeEntry.started_at, TimeEntry.id))).scalars().all()
        self_edited = set()
        creators: dict = {}
        if rows:
            self_edited = {eid for eid, actor, emp in (await db.execute(
                select(TimeEntryAudit.time_entry_id, TimeEntryAudit.actor_id, TimeEntry.employee_id)
                .join(TimeEntry, TimeEntry.id == TimeEntryAudit.time_entry_id).where(
                    TimeEntryAudit.time_entry_id.in_([e.id for e in rows]), TimeEntryAudit.action == "edit",
                    TimeEntryAudit.field.in_(("started_at", "ended_at"))))).all() if actor == emp}
            ids = {e.created_by_id for e in rows if e.created_by_id} - set(names)
            if ids:
                creators = dict((await db.execute(select(Employee.id, Employee.name).where(
                    Employee.org_id == org_id, Employee.id.in_(ids)))).all())
        for e in rows:
            who = names.get(e.employee_id) or "Unknown"
            creator = (names.get(e.created_by_id) or creators.get(e.created_by_id)) if e.created_by_id else None
            rr = e.review_reason
            # shared time counts only its part, so a timer that ran 12 h is seen by its start and end
            long_ = (e.duration_sec or 0) >= AUTO_STOP_HOURS * 3600 or bool(
                e.shared and e.ended_at and too_long(e.started_at, e.ended_at))
            if rr == "manual":
                why = f"{creator or who} added this time by hand{_quoted(e.request_reason)}"
                if long_:
                    why += f" (longer than a {AUTO_STOP_HOURS} h shift)"
            elif rr == "self_edit" or e.id in self_edited:
                why = f"{who} changed their own hours{_quoted(e.request_reason)}"
            elif rr == "api":
                note = e.request_reason if e.request_reason != "Logged through the API" else None
                why = f"logged through the API{_quoted(note)}"
            elif rr == "too_long":
                why = f"longer than a {AUTO_STOP_HOURS} h shift"
            elif (e.duration_sec or 0) <= 0:
                why = "timer stopped with no time on it (a second timer left running)"
            elif long_:
                why = f"timer left running, stopped at the {AUTO_STOP_HOURS} h limit"
            else:
                why = "timer cut short where the next entry starts"
            out.append((e.started_at, {"kind": "time_entry", "id": e.id, "employee_id": e.employee_id,
                                       "employee_name": who, "date": utc_to_wall(e.started_at, tz).date(),
                                       "reason": why, "started_at": utc_iso(e.started_at),
                                       "ended_at": utc_iso(e.ended_at),
                                       # PR D: a Request (the person's own time, or the API's)
                                       "request": rr in REQUESTS, "request_reason": e.request_reason,
                                       "original_started_at": utc_iso(e.original_started_at),
                                       "original_ended_at": utc_iso(e.original_ended_at),
                                       "created_by_name": creator}))
    if shifts and by_shift:
        rows = (await db.execute(select(Shift).where(
            Shift.employee_id.in_(by_shift), Shift.needs_review == True,  # noqa: E712
            Shift.started_at >= start, Shift.started_at < end)
            .order_by(Shift.started_at, Shift.id))).scalars().all()
        capped: dict = {}
        if rows:
            for sid, diff in (await db.execute(select(AuditLog.entity_id, AuditLog.diff).where(
                    AuditLog.org_id == org_id, AuditLog.entity_type == "shift",
                    AuditLog.action == "shift.auto_capped",
                    AuditLog.entity_id.in_([s.id for s in rows])))).all():
                capped[sid] = diff if isinstance(diff, dict) else {}
        for s in rows:
            who = names.get(s.employee_id) or "Unknown"
            if s.id in capped or float(s.hours_worked or 0) >= SHIFT_CAP_HOURS:
                why = f"no clock-out: shift closed at the {SHIFT_CAP_HOURS} h limit"
                elapsed = capped.get(s.id, {}).get("elapsed_hours")
                if elapsed:
                    why += f" (clocked out after {_hours(elapsed)})"
            elif float(s.hours_worked or 0) <= 0:
                why = "a second open shift, closed with no time on it"
            else:
                why = "shift flagged for a manager to check"
            out.append((s.started_at, {"kind": "shift", "id": s.id, "employee_id": s.employee_id,
                                       "employee_name": who, "date": utc_to_wall(s.started_at, tz).date(),
                                       "reason": why, "started_at": utc_iso(s.started_at),
                                       "ended_at": utc_iso(s.ended_at)}))
    out.sort(key=lambda x: (x[0], x[1]["kind"], x[1]["id"]))
    return [f for _, f in out]


def blocked_message(flagged: list[dict]) -> str:
    n = len(flagged)
    head = f"Can't approve payroll for this period: {n} {'item needs' if n == 1 else 'items need'} a manager's review."
    lines = [f"{f['employee_name']}, {_day_text(f['date'])}{' (shift)' if f['kind'] == 'shift' else ''}: {f['reason']}."
             for f in flagged]
    return " ".join([head, *lines, "Correct or confirm each one with Edit, then approve again."])


def blocked_detail(flagged: list[dict]) -> dict:
    return {"message": blocked_message(flagged),
            "flagged": [{**f, "date": f["date"].isoformat()} for f in flagged]}


async def assert_nothing_flagged(db, org_id: str, employee_ids: Iterable[str], start: datetime, end: datetime,
                                 tz: Optional[str], **kw) -> None:
    """409 listing the flagged items when any of these people's time in [start, end) needs review."""
    flagged = await flagged_time(db, org_id, employee_ids, start, end, tz, **kw)
    if flagged:
        raise HTTPException(409, blocked_detail(flagged))
