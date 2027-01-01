"""Work-order time clock.

Primary unit is time tracked against a work order (order_id). Non-job time is an
entry with order_id = null. Starting another job follows the shop's setting (or the
person's own): pause the previous job (default), run several at once with the time split
evenly between them, or ask each time. Stopped entries roll up onto the order
(scheduled vs tracked vs billed) and, once a timesheet is approved, post hourly
wages into the payroll ledger so the existing payroll run picks them up.
"""
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, union, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import TIME_REQUEST_REASONS, Employee, Order, TimeEntry, TimeEntryAudit
from backend.services.dates import (
    day_end_utc,
    day_start_utc,
    now_utc,
    shop_timezone,
    shop_tzname,
    today_in,
    utc_iso,
    utc_to_wall,
)
from backend.services.labour import AUTO_STOP_HOURS, PAUSED_FOR, load_live, seconds_left, shared_entries, shared_seconds
from backend.services.labour import entry_seconds as _elapsed_sec
from backend.services.money import Rate  # NUMERIC input bounds (N3)
from backend.services.timesheet_rules import OT_DAILY_THRESHOLD_H  # noqa: F401 — re-exported
from backend.services.timesheet_rules import can_manage as _can_manage
from backend.services.timesheet_rules import emp_tz as _emp_tz
from backend.services.timesheet_rules import shop_day as _shop_day
from backend.services.timesheet_rules import udt as _udt
from backend.services.timesheet_rules import window as _window


def _audit(db, e, action, actor_id, *, field=None, old=None, new=None):
    """144ay — append an immutable audit row for a time-entry change (ADR 144ax Option B)."""
    db.add(TimeEntryAudit(org_id=e.org_id, time_entry_id=e.id, action=action, field=field,
                          old_value=None if old is None else str(old),
                          new_value=None if new is None else str(new), actor_id=actor_id))
from backend.services.auth import (
    assert_not_self,
    get_current_employee,
    has_perm,
    is_shop_owner,
    record_scope,
    require_perm,
)
from backend.core import paging as _paging
from backend.services.money import d2, q2, q4

log = logging.getLogger("tekly.timeclock")

router = APIRouter(prefix="/api/timeclock", tags=["timeclock"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}

CATEGORIES = ("job", "task", "break", "admin", "other")


async def _clock_enabled(db: AsyncSession, org_id: str, which: str) -> bool:
    """Org master switch for a clock. which = 'wo' | 'attendance'. Defaults on."""
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    if not org:
        return True
    val = org.clock_wo_enabled if which == "wo" else org.clock_attendance_enabled
    return True if val is None else bool(val)


# ══ Build 144: workplace attendance shift (clock in/out of the workplace) ══════
# Separate from per-order timers: this is "I'm at work now" attendance, used to
# track daily hours against the employee's expected weekly_hours.

def _shift_elapsed(s) -> int:
    end = s.ended_at or now_utc()
    return max(int((end - s.started_at).total_seconds()), 0)


def _ser_shift(s, needs_review: bool = False) -> dict:
    return {"id": s.id, "location_id": s.location_id,
            "started_at": utc_iso(s.started_at),
            "ended_at": utc_iso(s.ended_at),
            "elapsed_sec": _shift_elapsed(s),
            "hours_worked": q2(s.hours_worked or 0), "open": s.ended_at is None,
            "needs_review": needs_review}


# LAB-07: a shift left open (a forgotten clock-out) is closed at most this long after it started,
# and flagged for a manager to correct, like a job timer left running (AUTO_STOP_HOURS).
SHIFT_CAP_HOURS = 16


async def _shifts_to_review(db, shift_ids) -> set:
    """Shifts closed by the cap and not corrected by a manager since."""
    from backend.models import AuditLog
    ids = [i for i in shift_ids if i]
    if not ids:
        return set()
    rows = (await db.execute(select(AuditLog.entity_id, AuditLog.action).where(
        AuditLog.entity_type == "shift", AuditLog.entity_id.in_(ids),
        AuditLog.action.in_(("shift.auto_capped", "shift.correct")))
        .order_by(AuditLog.created_at, AuditLog.id))).all()
    last: dict = {}
    for sid, action in rows:
        last[sid] = action
    return {sid for sid, action in last.items() if action == "shift.auto_capped"}


async def _open_shift(db, employee_id):
    from backend.models import Shift
    return (await db.execute(select(Shift).where(
        Shift.employee_id == employee_id, Shift.ended_at.is_(None))
        .order_by(Shift.started_at.desc()))).scalars().first()


@router.get("/shift/active")
async def active_shift(db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(get_current_employee)):
    s = await _open_shift(db, current.id)
    return {"shift": _ser_shift(s) if s else None}


@router.post("/shift/clock-in", status_code=201)
async def shift_clock_in(db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(get_current_employee)):
    from backend.models import Location, Shift
    if not await _clock_enabled(db, current.org_id, "attendance"):
        raise HTTPException(403, "Shop attendance clock is turned off for this company")
    # Lock the employee row for this transaction so a double tap serialises: the second
    # request waits here, then sees the first shift and gets 409 instead of a second open shift.
    # FOR NO KEY UPDATE: serialises clock-ins without blocking rows that only FK to employees.
    await db.execute(select(Employee.id).where(Employee.id == current.id)
                     .with_for_update(key_share=True))
    if await _open_shift(db, current.id):
        raise HTTPException(409, "You are already clocked in")
    loc_id = current.location_id
    if not loc_id:
        loc_id = (await db.execute(select(Location.id).where(
            Location.org_id == current.org_id, Location.active == True)  # noqa: E712
            .order_by(Location.id))).scalars().first()
    if not loc_id:
        raise HTTPException(400, "No location available to clock in to")
    s = Shift(employee_id=current.id, location_id=loc_id, started_at=now_utc())
    db.add(s)
    await db.commit()
    await db.refresh(s)
    return _ser_shift(s)


@router.post("/shift/clock-out")
async def shift_clock_out(db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(get_current_employee)):
    from backend.models import Shift
    from backend.services import audit
    await _lock_employee(db, current.id)          # a double tap closes the shift once
    s = await _open_shift(db, current.id)
    if not s:
        raise HTTPException(409, "You are not clocked in")
    # Close every open shift, not just the newest: one leaked open (e.g. by an older double
    # tap) would otherwise accrue hours forever. Only the newest is worked time; a leaked
    # duplicate closes at its own start with 0 hours, so payroll doesn't pay the time twice.
    capped = False
    for o in (await db.execute(select(Shift).where(
            Shift.employee_id == current.id, Shift.ended_at.is_(None)))).scalars().all():
        if o is s:
            end, cap = now_utc(), o.started_at + timedelta(hours=SHIFT_CAP_HOURS)
            if end > cap:
                # LAB-07: a forgotten clock-out. Pay at most the cap, and flag it for a manager,
                # who corrects it to the real hours (PATCH /shifts/{id}).
                capped = True
                await audit.record(db, org_id=current.org_id, actor_id=current.id, action="shift.auto_capped",
                                   entity_type="shift", entity_id=o.id,
                                   diff={"clocked_out_at": utc_iso(end), "capped_at": utc_iso(cap),
                                         "elapsed_hours": float(q2((end - o.started_at).total_seconds() / 3600)),
                                         "cap_hours": SHIFT_CAP_HOURS})
                end = cap
                o.needs_review = True          # decision 6: holds up payroll until a manager corrects it
            o.ended_at = end
            o.hours_worked = q2(_shift_elapsed(o) / 3600.0)
        else:
            o.ended_at = o.started_at
            o.hours_worked = 0
    # Going home stops the job clocks too, and nothing waits to be resumed tomorrow.
    running = await _all_running(db, current.org_id, current.id)
    warn = await _stop_and_bill(db, running)
    await db.execute(update(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
        TimeEntry.paused == True).values(paused=False))  # noqa: E712
    await db.commit()
    await db.refresh(s)
    return _with_warning({**_ser_shift(s, needs_review=capped), "stopped_timers": len(running)}, warn)


@router.get("/shift/history")
async def shift_history(db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(get_current_employee)):
    from backend.models import Shift
    rows = (await db.execute(select(Shift).where(Shift.employee_id == current.id)
            .order_by(Shift.started_at.desc()).limit(60))).scalars().all()
    total = q2(sum(s.hours_worked or 0 for s in rows if s.ended_at))
    review = await _shifts_to_review(db, [s.id for s in rows])
    return {"items": [_ser_shift(s, s.id in review) for s in rows], "total_hours": total}


# ── LAB-07: manager corrections to attendance shifts ──────────────────────────────────────────
async def _org_shift(db: AsyncSession, org_id: str, shift_id: str):
    """A shift of this shop (shifts have no org_id: they belong to the shop through the employee)."""
    from backend.models import Shift
    s = (await db.execute(select(Shift).join(Employee, Employee.id == Shift.employee_id).where(
        Shift.id == shift_id, Employee.org_id == org_id))).scalar_one_or_none()
    if not s:
        raise HTTPException(404, "Shift not found")
    return s


class ShiftFixIn(BaseModel):
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    reason: str = Field(min_length=1, max_length=500)


_NOTE_HOURS = re.compile(r"\(([\d.]+)h\)\s*$")


def _shift_pay(hours, rate) -> Decimal:
    """A shift's wage, rounded as payroll.post_attendance_wages rounds it (to the cent)."""
    from backend.services.payroll import _money
    return _money(d2(Decimal(str(hours or 0)) * Decimal(str(rate or 0))))


def _paid_rate(emp: Employee, hours, amount) -> Decimal:
    """The hourly rate `amount` was paid at for `hours`. The person's rate when it explains the
    amount (the amount was rounded to the cent, so amount / hours drifts by cents: 5.13 for 0.33 h
    at 15.55 gives 15.5454, and 8 h then pays 124.36 instead of 124.40); otherwise amount / hours,
    so a rate changed since is not applied to time already paid."""
    rate = Decimal(str(emp.hourly_cost_rate or (emp.wage_value if emp.wage_type == "hourly" else 0) or 0))
    if not hours or Decimal(str(hours)) <= 0 or _shift_pay(hours, rate) == Decimal(str(amount)):
        return rate
    return Decimal(str(amount)) / Decimal(str(hours))


async def _legacy_shift_rate(db: AsyncSession, org_id: str, s) -> Optional[Decimal]:
    """The rate a shift was paid at by an attendance window row from before per-shift wages (#209:
    one row per window, ref_id `<emp>:<from>:<to>`, no accrual key), or None when no such row paid
    it. Same test as payroll.post_attendance_wages: the shift started on a UTC day inside the window
    and had ended by the time the window was posted (its payroll.attendance_wages audit entry, else
    the row's created_at). Call with the shift's times as they were before any correction."""
    from backend.models import AuditLog
    from backend.models import EmployeeBalanceLedger as L
    if s.ended_at is None:
        return None
    rows = (await db.execute(select(L.ref_id, L.amount, L.created_at, L.note).where(
        L.org_id == org_id, L.employee_id == s.employee_id, L.entry_type == "hourly_wage",
        L.ref_type == "attendance", L.accrual_key.is_(None)))).all()
    if not rows:
        return None
    posted_at: dict = {}
    for when_, diff in (await db.execute(select(AuditLog.created_at, AuditLog.diff).where(
            AuditLog.org_id == org_id, AuditLog.action == "payroll.attendance_wages",
            AuditLog.entity_id == s.employee_id))).all():
        win = (diff or {}).get("window") if isinstance(diff, dict) else None
        if isinstance(win, list) and len(win) == 2:
            k = (str(win[0])[:10], str(win[1])[:10])
            posted_at[k] = min(when_, posted_at.get(k, when_))
    paid = []
    for ref, amount, created, note in rows:
        parts = (ref or "").split(":")
        try:
            a, b = date.fromisoformat(parts[-2]), date.fromisoformat(parts[-1])
        except (IndexError, ValueError):
            continue
        at = posted_at.get((parts[-2], parts[-1]), created)
        if a <= s.started_at.date() <= b and at is not None and s.ended_at <= at:
            m = _NOTE_HOURS.search(note or "")
            paid.append(((b - a).days, at, amount, float(m.group(1)) if m else None))
    if not paid:
        return None
    _span, _at, amount, hours = min(paid, key=lambda x: (x[0], x[1]))
    emp = (await db.execute(select(Employee).where(Employee.id == s.employee_id))).scalar_one()
    return _paid_rate(emp, hours, amount)


async def _reprice_paid_shift(db: AsyncSession, org_id: str, s, old_hours: float,
                              legacy_rate: Optional[Decimal] = None) -> Decimal:
    """A shift whose attendance wage was already posted is paid again for its corrected hours:
    the difference goes in as a new ledger row in the shift's group (`attendance:<shift>`, as
    payroll.post_attendance_wages keys it), never by editing the old row (the ledger is
    append-only), dated to today so a correction to a period already run reaches the next run.
    Same shape as the per-entry wages of timesheets (_sync_wages). The rate is the one the
    shift was paid at (_paid_rate). A shift not yet paid posts nothing: the next posting pays the
    new hours.

    A shift paid by a window row from before per-shift wages (`legacy_rate`, from
    _legacy_shift_rate) has no group yet. Its old share is taken off the window with a reversing
    row (`attendance-legacy:<shift>`, once) and its corrected wage starts the shift's group, so it
    is re-priced like any other shift from then on, and a later posting sees it as paid even when
    the correction moved its end past the time the window was posted (which used to pay it again).
    Call with the employee row locked. Returns the change posted."""
    from backend.models import EmployeeBalanceLedger as L
    from backend.services.payroll import CommissionEngine, _money
    key = L.normalize_key(f"attendance:{s.id}")
    net, n = (await db.execute(select(func.coalesce(func.sum(L.amount), 0), func.count(L.id)).where(
        L.org_id == org_id, L.accrual_key == key))).one()
    if not n and legacy_rate is None:
        return Decimal("0")
    tz = await _emp_tz(db, org_id, s.employee_id)
    today, day = today_in(tz), utc_to_wall(s.started_at, tz).date()
    hours = q2(s.hours_worked or 0)
    eng = CommissionEngine(db, org_id)
    if not n:
        old, new = _shift_pay(old_hours, legacy_rate), _shift_pay(s.hours_worked, legacy_rate)
        lkey = L.normalize_key(f"attendance-legacy:{s.id}")
        took = await eng._post(
            employee_id=s.employee_id, entry_type="hourly_wage", amount=-old, event=None, rule_id=None,
            ref_type="attendance", ref_id=f"{s.id}:{today}:{today}", idempotency_key=lkey, accrual_key=lkey,
            note=f"Shop attendance wages {day}: shift corrected, taken off its window ({q2(old_hours)}h)")
        paid = await eng._post(
            employee_id=s.employee_id, entry_type="hourly_wage", amount=new, event=None, rule_id=None,
            ref_type="attendance", ref_id=f"{s.id}:{today}:{today}", idempotency_key=key, accrual_key=key,
            note=f"Shop attendance wages {day}: shift corrected ({hours}h)")
        return (new if paid else Decimal("0")) - (old if took else Decimal("0"))
    net = _money(net)
    emp = (await db.execute(select(Employee).where(Employee.id == s.employee_id))).scalar_one()
    rate = _paid_rate(emp, old_hours, net)
    delta = _money(_shift_pay(s.hours_worked, rate) - net)
    if delta == 0:
        return Decimal("0")
    posted = await eng._post(
        employee_id=s.employee_id, entry_type="hourly_wage", amount=delta, event=None, rule_id=None,
        ref_type="attendance", ref_id=f"{s.id}:{today}:{today}", idempotency_key=f"{key}@{n}",
        accrual_key=key, note=f"Shop attendance wages {day}: shift corrected ({hours}h)")
    return delta if posted else Decimal("0")


@router.patch("/shifts/{shift_id}")
async def correct_shift(
    shift_id: str, data: ShiftFixIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """LAB-07: a manager corrects an attendance shift (a forgotten clock-out, a wrong start). Every
    change is written to the audit log with the reason, and a shift already paid has its wage
    re-priced with a reversing ledger row."""
    from backend.models import Shift
    from backend.services import audit
    s = await _org_shift(db, current.org_id, shift_id)
    await _assert_manage_emp(db, current, s.employee_id)
    await assert_not_self(db, current, s.employee_id, "correct your own shift")
    await _lock_employee(db, s.employee_id)
    await db.refresh(s)
    start = _udt(data.started_at, "started_at") if data.started_at else s.started_at
    end = _udt(data.ended_at, "ended_at") if data.ended_at else s.ended_at
    if end is None:
        raise HTTPException(400, "Give the time this shift ended")
    # Decision 6: a manager may confirm a flagged shift as it is (a reason, no new times), e.g. a
    # duplicate w4s01 closed at its own start with 0 hours; only changed times are re-validated.
    if (start, end) != (s.started_at, s.ended_at):
        if end <= start:
            raise HTTPException(400, "A shift must end after it starts")
        if end > now_utc() + timedelta(minutes=1):
            raise HTTPException(400, "A shift can't end in the future")
        if end - start > timedelta(hours=24):
            raise HTTPException(400, "A shift can't be longer than 24 hours")
        clash = (await db.execute(select(Shift.id).where(
            Shift.employee_id == s.employee_id, Shift.id != s.id, Shift.started_at < end,
            func.coalesce(Shift.ended_at, now_utc()) > start).limit(1))).first()
        if clash:
            raise HTTPException(409, "That overlaps another shift of this person")
    before = {"started_at": utc_iso(s.started_at), "ended_at": utc_iso(s.ended_at),
              "hours_worked": float(q2(s.hours_worked or 0)), "needs_review": bool(s.needs_review)}
    old_hours = float(s.hours_worked or 0)
    legacy_rate = await _legacy_shift_rate(db, current.org_id, s)    # read before the times move
    s.started_at, s.ended_at = start, end
    s.hours_worked = q2((end - start).total_seconds() / 3600.0)
    s.needs_review = False                 # decision 6: a manager's correction resolves the review
    await db.flush()
    wage_change = await _reprice_paid_shift(db, current.org_id, s, old_hours, legacy_rate)
    after = {"started_at": utc_iso(s.started_at), "ended_at": utc_iso(s.ended_at),
             "hours_worked": float(q2(s.hours_worked)), "needs_review": False}
    diff = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
    diff.update(reason=data.reason.strip(), wage_change=float(wage_change))
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="shift.correct",
                       entity_type="shift", entity_id=s.id, diff=diff)
    await db.commit()
    await db.refresh(s)
    return {"ok": True, "shift": _ser_shift(s, bool(s.needs_review)), "wage_change": float(wage_change)}


@router.get("/shifts/{shift_id}/audit")
async def shift_audit(
    shift_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """LAB-07: the trail of a shift: automatic caps and manager corrections, newest first."""
    from backend.models import AuditLog
    s = await _org_shift(db, current.org_id, shift_id)
    if not await _can_manage_emp(db, current, s.employee_id):
        raise HTTPException(403, "Not allowed")
    names = await _emp_map(db, current.org_id)
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == current.org_id, AuditLog.entity_type == "shift", AuditLog.entity_id == s.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id))).scalars().all()
    return {"items": [{"action": a.action, "diff": a.diff, "actor": names.get(a.actor_id, "—"),
                       "at": utc_iso(a.created_at)} for a in rows]}


# Build 144dn — manager-only live roster: who is clocked in right now and where.
# Regular employees never see anyone else's clock; this is gated to managers.
@router.get("/roster")
async def roster(db: AsyncSession = Depends(get_db),
                 current: Employee = Depends(get_current_employee)):
    if not await _can_manage(db, current):
        raise HTTPException(403, "Not allowed")
    from backend.models import Shift, Location
    names = await _emp_map(db, current.org_id)
    locs = {l.id: l.name for l in (await db.execute(
        select(Location).where(Location.org_id == current.org_id))).scalars().all()}
    # open attendance shifts (scoped to this org via its locations)
    open_shifts = (await db.execute(select(Shift).where(
        Shift.ended_at.is_(None), Shift.location_id.in_(list(locs.keys()) or [""]))
        .order_by(Shift.started_at))).scalars().all()
    from backend.services.payroll_views import payroll_scope_ids
    scope = await payroll_scope_ids(db, current)    # the people whose time the role may see, as on /entries
    mine = (lambda eid: True) if scope is None else (lambda eid: eid in scope or eid == current.id)
    open_shifts = [s for s in open_shifts if mine(s.employee_id)]
    on_shift = [{
        "employee_id": s.employee_id, "employee_name": names.get(s.employee_id, "—"),
        "location_id": s.location_id, "location_name": locs.get(s.location_id, "—"),
        "started_at": utc_iso(s.started_at),
        "elapsed_sec": _shift_elapsed(s),
    } for s in open_shifts]
    # running job/task timers across the org
    running = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.state == "running",
        TimeEntry.ended_at.is_(None)).order_by(TimeEntry.started_at))).scalars().all()
    running = [e for e in running if mine(e.employee_id)]
    await load_live(db, running)
    order_nos = await _order_nos(db, current.org_id, [e.order_id for e in running])
    timers = []
    for e in running:
        timers.append({
            "employee_id": e.employee_id, "employee_name": names.get(e.employee_id, "—"),
            "order_number": order_nos.get(e.order_id),
            "category": e.category, "location_name": locs.get(e.location_id, "—"),
            "started_at": utc_iso(e.started_at),
            "elapsed_sec": _elapsed_sec(e),
        })
    return {"on_shift": on_shift, "timers": timers,
            "counts": {"on_shift": len(on_shift), "running_timers": len(timers)}}


OT_MULTIPLIER = 1.5
# How far along a status group is: the next step never goes back a stage. Waiting parts
# ("pending") is a detour within the work, the same stage as in progress.
STAGE = {"new": 0, "in_progress": 1, "pending": 1, "ready": 2, "closed": 3, "dropped": 3}
MY_WORK_CAP = 100             # job cards on My Work; `orders_total` counts the rest


# ── helpers ──────────────────────────────────────────────────────────────────
def _rates(emp: Employee) -> tuple[float, float]:
    """(cost_rate, billable_rate) per hour, snapshotted onto each entry at start."""
    cost = emp.hourly_cost_rate or (emp.wage_value if emp.wage_type == "hourly" else 0.0) or 0.0
    billable = emp.billable_rate or cost
    return float(cost), float(billable)


def _ser(e: TimeEntry, order_no: Optional[str] = None, emp_name: Optional[str] = None, task_title: Optional[str] = None,
         *, show_pay: bool = True, names: Optional[dict] = None) -> dict:
    sec = _elapsed_sec(e)
    out = {
        "id": e.id, "employee_id": e.employee_id, "employee_name": emp_name,
        "order_id": e.order_id, "order_line_id": getattr(e, "order_line_id", None), "task_id": e.task_id, "order_number": order_no, "task_title": task_title, "category": e.category,
        "started_at": utc_iso(e.started_at),
        "ended_at": utc_iso(e.ended_at),
        "duration_sec": sec, "duration_min": round(sec / 60, 1),
        "running": e.ended_at is None and e.state == "running",
        "left_sec": seconds_left(e) if e.ended_at is None and e.started_at else None,   # a clock on screen stops counting there
        "shared": bool(e.shared),        # ran beside another job: the duration is this job's share
        "billable": e.billable, "cost_rate": e.cost_rate, "billable_rate": e.billable_rate,
        "labor_cost": q2(sec / 3600 * (e.cost_rate or 0)),
        "labor_billable": q2(sec / 3600 * (e.billable_rate or 0)) if e.billable else 0.0,
        "note": e.note, "source": e.source, "state": e.state, "needs_review": e.needs_review,
        "disputed": getattr(e, "disputed", False), "dispute_note": getattr(e, "dispute_note", None),
        # PR D: a Request (time the person logged or changed themself, or the API's) waits for a
        # manager. "Added by" names whoever made it for someone else (owner call D1); the owner's
        # own time is self-approved (D4). original_* is the clock's punch before a hand edit.
        "review_reason": e.review_reason, "request_reason": e.request_reason,
        "request": bool(e.needs_review and e.review_reason in TIME_REQUEST_REASONS),
        "original_started_at": utc_iso(e.original_started_at), "original_ended_at": utc_iso(e.original_ended_at),
        "created_by_id": e.created_by_id,
        "created_by_name": (names or {}).get(e.created_by_id) if e.created_by_id and e.created_by_id != e.employee_id else None,
        "self_approved": bool(e.reviewed_by_id and e.reviewed_by_id == e.employee_id and not e.needs_review),
    }
    if not show_pay:                 # someone else's pay rate the caller may not see
        out["cost_rate"] = out["labor_cost"] = None
    return out


async def _emp_map(db: AsyncSession, org_id: str) -> dict:
    return {e.id: e.name for e in (await db.execute(
        select(Employee).where(Employee.org_id == org_id))).scalars().all()}


async def _order_no(db: AsyncSession, order_id: Optional[str]) -> Optional[str]:
    if not order_id:
        return None
    o = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    return o.order_number if o else None


async def _order_nos(db: AsyncSession, org_id: str, order_ids) -> dict:
    """{order_id: order_number} for a whole list in one query (lists used _order_no per row)."""
    from backend.services.batching import names_by_id
    return await names_by_id(db, Order.id, Order.order_number, order_ids,
                             org_col=Order.org_id, org_id=org_id)


async def _task_title(db: AsyncSession, task_id: Optional[str]) -> Optional[str]:
    if not task_id:
        return None
    from backend.models import Task
    t = (await db.execute(select(Task).where(Task.id == task_id))).scalar_one_or_none()
    return (t.title if t else None)


async def _all_running(db: AsyncSession, org_id: str, employee_id: str) -> list:
    """The person's running timers, oldest first."""
    return list((await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == org_id, TimeEntry.employee_id == employee_id,
        TimeEntry.state == "running", TimeEntry.ended_at.is_(None))
        .order_by(TimeEntry.started_at, TimeEntry.id))).scalars().all())


async def _stop_and_bill(db: AsyncSession, entries, *, pause: bool = False) -> Optional[str]:
    """Stop these running timers, tell the webhooks and bill the time where the shop does. Every
    way of stopping a timer here goes through this, so none leaves its time off the bill. Call with
    the employee row locked. Returns the first billing warning."""
    warn = None
    for e in entries:
        await _stop_clipped(db, e)
        e.paused = pause and bool(e.order_id or e.task_id)
        await _maybe_emit_stop(db, e)
        warn = await _apply_labour_billing(db, e) or warn
    return warn


JOB_SWITCH = ("pause", "several", "ask")
MAX_JOBS_RANGE = (2, 5)


async def _job_switch(db: AsyncSession, emp: Employee) -> tuple[str, int]:
    """(what starting another job does, the most jobs at once): the person's own choice, else the shop's."""
    from backend.models import Organisation
    row = (await db.execute(select(Organisation.clock_job_switch, Organisation.clock_max_jobs)
                            .where(Organisation.id == emp.org_id))).first()
    mode, most = (row[0], row[1]) if row else ("pause", 2)
    return emp.clock_job_switch or mode or "pause", int(most or 2)


def _target(e) -> tuple:
    return e.order_id, e.order_line_id, e.task_id


async def _clock_state(db: AsyncSession, current: Employee) -> dict:
    """What the clock shows: the running jobs (newest first), the paused ones, and what starting
    another does. `active` is the newest running one. `day_sec` is the person's time on that job
    today, so a resumed job carries on from where it was."""
    from backend.models import Task
    running = (await _all_running(db, current.org_id, current.id))[::-1]
    now = now_utc()
    paused, seen = [], {_target(e) for e in running}
    rows = (await db.execute(select(TimeEntry).outerjoin(Order, Order.id == TimeEntry.order_id)
            .outerjoin(Task, Task.id == TimeEntry.task_id).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
        TimeEntry.paused == True, TimeEntry.state.in_(("stopped", "approved")),  # noqa: E712
        TimeEntry.ended_at > now - PAUSED_FOR,
        or_(TimeEntry.order_id.is_(None), Order.closed_at.is_(None) & (Order.archived == False)),  # noqa: E712
        or_(TimeEntry.task_id.is_(None), Task.status != "done"))
        .order_by(TimeEntry.ended_at.desc(), TimeEntry.id))).scalars().all()
    for e in rows:
        if _target(e) not in seen:
            seen.add(_target(e))
            paused.append(e)
    shown, day = [*running, *paused], {}
    if shown:
        tz = await _emp_tz(db, current.org_id, current.id)
        ids = [e.id for e in shown]
        today = (await db.execute(select(TimeEntry).where(
            TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
            TimeEntry.state != "void",
            or_(TimeEntry.started_at >= day_start_utc(today_in(tz), tz), TimeEntry.id.in_(ids))))).scalars().all()
        await load_live(db, today)
        for e in today:
            day[_target(e)] = day.get(_target(e), 0) + _elapsed_sec(e)
    nos = await _order_nos(db, current.org_id, [e.order_id for e in shown])
    titles = {t: await _task_title(db, t) for t in {e.task_id for e in shown if e.task_id}}

    def out(e):
        return {**_ser(e, nos.get(e.order_id), current.name, titles.get(e.task_id)),
                "day_sec": day.get(_target(e), 0)}
    mode, most = await _job_switch(db, current)
    return {"active": out(running[0]) if running else None, "running": [out(e) for e in running],
            "paused": [out(e) for e in paused], "when_another": mode, "max_jobs": most}


def _stop(e: TimeEntry, when: Optional[datetime] = None, needs_review: bool = False) -> None:
    when = when or now_utc()
    # guard against a timer left running for days
    cap = e.started_at + timedelta(hours=AUTO_STOP_HOURS)
    if when > cap:
        when = cap
        needs_review = True
    e.ended_at = when
    e.duration_sec = max(0, int((when - e.started_at).total_seconds()))
    e.state = "stopped"
    if needs_review:
        e.needs_review = True


async def stop_clipped(db: AsyncSession, e: TimeEntry, *, lock: bool = True) -> None:
    """Stop a running timer now, or where the person's next entry begins if one was logged inside
    the time it ran (N-10: a manual entry for a time still ahead of the timer passes the overlap
    check, and both were then paid). A clipped timer is flagged for review.

    Public: every path that stops a timer should stop it here (the Stop buttons, a switch, and the
    job-close stop in orders._stop_job_timers). It takes the person's row lock first (`lock=False`
    when the caller already holds it), so a manual entry can't be written between the check and
    the stop. It doesn't emit the stop event or bill labour: callers do that (_maybe_emit_stop,
    _apply_labour_billing)."""
    if lock:
        await _lock_employee(db, e.employee_id)
    when = now_utc()
    q = select(func.min(TimeEntry.started_at)).where(
        TimeEntry.org_id == e.org_id, TimeEntry.employee_id == e.employee_id, TimeEntry.id != e.id,
        TimeEntry.state != "void", TimeEntry.started_at >= e.started_at, TimeEntry.started_at < when)
    if e.shared:                                   # the jobs it ran beside share the time instead
        q = q.where(TimeEntry.shared.is_not(True))
    nxt = (await db.execute(q)).scalar()
    if nxt is not None:
        _stop(e, when=nxt, needs_review=True)
    else:
        _stop(e, when=when)
    if e.shared:
        e.duration_sec = shared_seconds(e, await shared_entries(
            db, e.org_id, [e.employee_id], e.started_at, e.ended_at), when)


async def _stop_clipped(db: AsyncSession, e: TimeEntry) -> None:
    """stop_clipped for callers that already hold the employee lock."""
    await stop_clipped(db, e, lock=False)


async def _resplit(db: AsyncSession, e: TimeEntry, actor_id: str, lo: datetime, hi: datetime) -> Optional[str]:
    """After a shared entry was re-timed or voided: work out the even split again for it and the jobs
    that ran beside it, and bill their new time. `lo`..`hi` covers its old and new times. Refused
    when one of those jobs' hours are approved, since they are already in pay. Call with the employee
    row locked and the change flushed."""
    now, day = now_utc(), timedelta(hours=24)      # no entry is longer than 24 h
    near = await shared_entries(db, e.org_id, [e.employee_id], lo - day, hi + day)
    warn = None
    for o in near:
        if o.ended_at is None or not (o.started_at < hi and o.ended_at > lo):
            continue
        new = shared_seconds(o, near, now)
        if new == o.duration_sec:
            continue
        if o.id != e.id:
            if o.state == "approved":
                raise HTTPException(409, "Another job ran at the same time and its hours are approved. "
                                         "Reopen those hours first.")
            _audit(db, o, "edit", actor_id, field="duration_sec", old=o.duration_sec, new=new)
        o.duration_sec = new
        if o.id != e.id:
            warn = await _apply_labour_billing(db, o) or warn
    return warn


async def _resolve_order(db: AsyncSession, org_id: str, order_id: Optional[str]) -> Optional[Order]:
    """The job by id in this shop (404 otherwise), with no scope check: for routes whose path names
    the {order_id}, which the router's record_scope guard has already checked."""
    if not order_id:
        return None
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Work order not found")
    return o


def _on_line(line, employee_id: str) -> bool:
    """Is this person the line's technician or one of its co-technicians?"""
    if line is None:
        return False
    if line.technician_id == employee_id:
        return True
    return any((c.get("employee_id") if isinstance(c, dict) else c) == employee_id
               for c in (line.co_technicians or []))


async def _scoped_order(db: AsyncSession, current: Employee, order_id: Optional[str], *,
                        line=None) -> Optional[Order]:
    """A job named in the request BODY (PR E, isolation M2): timing it needs the job in the caller's
    access. A technician assigned to one of its lines may time that line even when the job is
    someone else's (My Work lists those lines; the line assignment is the grant)."""
    if not order_id:
        return None
    if line is not None and line.order_id == order_id and _on_line(line, current.id):
        return await _resolve_order(db, current.org_id, order_id)
    from backend.services.scoping import require_order
    return await require_order(db, current, order_id)


# ── timer control (acts on the calling employee) ─────────────────────────────
class StartIn(BaseModel):
    order_id: Optional[str] = None
    order_line_id: Optional[str] = None  # 144v: attribute to a specific labour/service line
    task_id: Optional[str] = None      # build 144x: time a standalone task
    category: str = "job"
    note: Optional[str] = None
    gps_lat: Optional[float] = None
    gps_lng: Optional[float] = None
    # the person's answer when the shop asks each time: pause the running job(s), or keep them going
    others: Optional[Literal["pause", "keep"]] = None


@router.post("/start", status_code=201)
async def start_timer(
    data: StartIn,
    switch: bool = Query(False, description="stop any running timer first"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    if data.category not in CATEGORIES:
        raise HTTPException(400, f"category must be one of {CATEGORIES}")
    if not await _clock_enabled(db, current.org_id, "wo"):
        raise HTTPException(403, "Work-order / job timer is turned off for this company")
    # 144v: a line timer validates the labour/service line and derives its order,
    # so multiple techs on one WO each attribute time to their own line.
    line = None
    if data.order_line_id:
        from backend.models import OrderLine
        line = (await db.execute(select(OrderLine).where(OrderLine.id == data.order_line_id))).scalar_one_or_none()
        if not line:
            raise HTTPException(404, "Order line not found")
    order = await _scoped_order(db, current, data.order_id, line=line)
    if line is not None:
        if order is None:
            order = await _scoped_order(db, current, line.order_id, line=line)
        if not order or line.order_id != order.id:
            raise HTTPException(400, "That line doesn't belong to this work order")

    # build 144x: a task timer resolves the task (and inherits its order/location for
    # context) so its hours flow through the same approve → payroll pipeline as jobs.
    task = None
    task_id = data.task_id
    if task_id:
        from backend.models import Task
        from backend.services.task_visibility import visibility_conds
        # tk02: a task you can't see is a 404 here too (its title would show on the time entry)
        task = (await db.execute(select(Task).where(
            Task.id == task_id, Task.org_id == current.org_id,
            *await visibility_conds(db, current)))).scalar_one_or_none()
        if not task:
            raise HTTPException(404, "Task not found")
        if order is None and task.order_id:
            # the task's visibility (visibility_conds above) is the grant: an assigned task on a job
            # outside the person's access keeps working
            order = await _resolve_order(db, current.org_id, task.order_id)

    # LAB-05: lock the employee row first, so a double tap serialises here: the second request
    # waits, then sees the first one's timer (409, or it switches) instead of adding a second one.
    await _lock_employee(db, current.id)
    # billable/paid labour = a job (order) or a task; break/admin/other are unpaid
    is_labour = bool(data.order_id) or bool(task_id) or data.category == "job"
    resolved_category = "job" if data.order_id else ("task" if task_id else data.category)
    target = ((order.id if order else data.order_id), data.order_line_id, task_id)
    running = await _all_running(db, current.org_id, current.id)
    keep, stopped, warn = [], [], None
    if running:
        mode, most = await _job_switch(db, current)
        together = is_labour and data.others != "pause" and (
            mode == "several" or (mode == "ask" and data.others == "keep"))
        if not switch and not together:
            raise HTTPException(409, "You already have a running timer. Stop it or use switch.")
        same = next((e for e in running if _target(e) == target and any(target)), None)
        if same:                         # a double tap: that job's timer already runs
            await load_live(db, [same])
            return _ser(same, await _order_no(db, same.order_id), current.name)
        if together:                     # only jobs and tasks run side by side, never a break
            keep = [e for e in running if e.category in ("job", "task")][-(most - 1):]
        stopped = [e for e in running if e not in keep]
        warn = await _stop_and_bill(db, stopped, pause=True)
        for e in keep:
            e.shared = True
    if any(target):                      # picked up again: no longer waiting to be resumed
        await db.execute(update(TimeEntry).where(
            TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
            TimeEntry.paused == True, TimeEntry.order_id.is_not_distinct_from(target[0]),  # noqa: E712
            TimeEntry.order_line_id.is_not_distinct_from(target[1]),
            TimeEntry.task_id.is_not_distinct_from(target[2])).values(paused=False))
    await _assert_free_now(db, current)
    cost, billable = _rates(current)
    names = [await _order_no(db, p.order_id) or await _task_title(db, p.task_id) for p in stopped if p.paused]
    e = TimeEntry(
        org_id=current.org_id, employee_id=current.id, order_id=(order.id if order else data.order_id),
        order_line_id=data.order_line_id,
        task_id=task_id,
        location_id=(order.location_id if order else (task.location_id if task else current.location_id)),
        category=resolved_category,
        started_at=now_utc(), billable=is_labour,
        cost_rate=cost, billable_rate=billable, note=data.note, source="timer", state="running",
        shared=bool(keep), gps_lat=data.gps_lat, gps_lng=data.gps_lng)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    return _with_warning({**_ser(e, await _order_no(db, e.order_id), current.name),
                          "paused_jobs": [n for n in names if n]}, warn)


@router.post("/stop")
async def stop_timer(
    pause: bool = Query(False, description="keep the job ready to resume"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _lock_employee(db, current.id)
    running = await _all_running(db, current.org_id, current.id)
    if not running:
        raise HTTPException(404, "No running timer")
    warn = await _stop_and_bill(db, running, pause=pause)   # every one, when several run
    last = running[-1]
    await db.commit()
    await db.refresh(last)
    return _with_warning(_ser(last, await _order_no(db, last.order_id), current.name), warn)


@router.post("/entries/{entry_id}/stop")
async def stop_entry(
    entry_id: str,
    pause: bool = Query(False, description="keep the job ready to resume"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144v: stop a specific running entry. Anyone can stop their own; stopping
    another technician's timer (e.g. from the WO 'Time & people' panel) requires
    manager rights — same gate as the roster."""
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == entry_id, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Time entry not found")
    if not await _can_manage_emp(db, current, e.employee_id):
        raise HTTPException(403, "Only a manager can stop another technician's timer")
    await _lock_employee(db, e.employee_id)
    await db.refresh(e)
    if e.ended_at is not None or e.state != "running":
        raise HTTPException(400, "That timer isn't running")
    warn = await _stop_and_bill(db, [e], pause=pause)
    await db.commit()
    await db.refresh(e)
    return _with_warning(_ser(e, await _order_no(db, e.order_id),
                              (await _emp_map(db, current.org_id)).get(e.employee_id)), warn)


class SwitchIn(BaseModel):
    order_id: str
    note: Optional[str] = None


@router.post("/switch", status_code=201)
async def switch_timer(
    data: SwitchIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Start this job's timer in place of the running one (older app versions call this)."""
    return await start_timer(StartIn(order_id=data.order_id, note=data.note), True, db, current)


@router.get("/active")
async def active_timer(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    return await _clock_state(db, current)


async def _maybe_emit_stop(db: AsyncSession, e: TimeEntry) -> None:
    try:
        from backend.services.webhooks import emit_event
        await emit_event(db, e.org_id, "time_entry.stopped", {
            "id": e.id, "employee_id": e.employee_id, "order_id": e.order_id,
            "duration_sec": e.duration_sec, "billable": e.billable})
    except Exception:
        pass


def labour_money(seconds, rate, *, ot_seconds=0) -> Decimal:
    """Money for `seconds` of work at an hourly `rate` (the last `ot_seconds` of them at the overtime
    multiplier), rounded once, to the cent, from the exact seconds. The one rule for billing tracked
    time and for paying it (LAB-08: billing rounded the hours to 0.01 h first, so the bill and the
    wage for the same time differed)."""
    r = Decimal(str(rate or 0))
    sec, ot = Decimal(int(seconds or 0)), Decimal(int(ot_seconds or 0))
    return d2(((sec - ot) * r + ot * r * Decimal(str(OT_MULTIPLIER))) / Decimal(3600))


def _with_warning(body: dict, warning: Optional[str]) -> dict:
    if warning:
        body["labour_billing_warning"] = warning
    return body


async def _apply_labour_billing(db: AsyncSession, e: TimeEntry, *, remove: bool = False) -> Optional[str]:
    """Optional (org `clock_labour_billing`): turn tracked job time on a work order
    into a priced labour line. Idempotent — the line is keyed to this time entry's
    id, so re-editing time updates the same line instead of stacking new ones.
    Never breaks the timer action: when the line can't follow the time, the reason is logged and
    returned (LAB-08: failures were swallowed), and the caller shows it."""
    if not e.order_id:
        return None
    from backend.services.wording import shop_labor_word
    labor = await shop_labor_word(db, e.org_id)          # "Labor" for a US shop, else "Labour"
    try:
        async with db.begin_nested():     # a refused invoice change undoes the line change too
            from backend.models import Order, OrderLine
            line = (await db.execute(select(OrderLine).where(
                OrderLine.order_id == e.order_id, OrderLine.line_type == "labour",
                OrderLine.ref_id == e.id))).scalar_one_or_none()

            if line:
                from backend.services.invoice_money import locking_invoice
                if await locking_invoice(db, line.id):
                    # billed on a sent or paid invoice: the line stays as it was invoiced
                    return f"This time is on a sent invoice, so its {labor.lower()} line was not changed"
            seconds = int(e.duration_sec or 0)
            hours = q4(seconds / 3600.0)
            enabled = await _clock_labour_billing_on(db, e.org_id)
            # remove the line when: caller asked, entry is void, billing is off, or no time
            if remove or e.state == "void" or not enabled or seconds <= 0 or not e.billable:
                if line:
                    from backend.services.invoice_money import release_line
                    await release_line(db, line.id)   # off any draft invoice that lists it
                    await db.delete(line)
                    order = (await db.execute(select(Order).where(Order.id == e.order_id))).scalar_one_or_none()
                    if order:
                        from backend.routers.orders import _recalc_order
                        await _recalc_order(db, order)
                return None

            rate = float(e.billable_rate or 0)
            total = labour_money(seconds, rate)
            desc = (e.note or f"{labor} (tracked time)")
            if line:
                line.qty = hours
                line.unit_price = rate
                line.total = total
                line.description = desc
            else:
                db.add(OrderLine(
                    order_id=e.order_id, line_type="labour", kind="service", ref_id=e.id,
                    description=desc, qty=hours, unit_price=rate,
                    cost_price=float(e.cost_rate or 0), technician_id=e.employee_id, total=total))
            order = (await db.execute(select(Order).where(Order.id == e.order_id))).scalar_one_or_none()
            if order:
                from backend.routers.orders import _recalc_order
                await _recalc_order(db, order)
    except Exception as exc:  # noqa: BLE001 — the time change itself must still save
        log.exception("labour billing failed for time entry %s", e.id)
        detail = getattr(exc, "detail", None)
        return f"The {labor.lower()} line could not be updated{': ' + str(detail) if detail else ''}"
    return None


async def _clock_labour_billing_on(db: AsyncSession, org_id: str) -> bool:
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    return bool(org and getattr(org, "clock_labour_billing", False))


async def _openable(db: AsyncSession, current: Employee, order_ids) -> set:
    """Which of these jobs the caller's role may open: time can sit on a job outside it (a line of
    theirs on a colleague's job), and a link there would only be refused."""
    from backend.services.scoping import order_conds, scope_for
    ids = {i for i in order_ids if i}
    conds = order_conds(await scope_for(db, current)) if ids else []
    if not conds:
        return ids
    return set((await db.execute(select(Order.id).where(
        Order.org_id == current.org_id, Order.id.in_(ids), *conds))).scalars().all())


# ── entries: list / manual create / edit / void / approve ────────────────────
@router.get("/entries")
async def list_entries(
    employee_id: Optional[str] = None,
    order_id: Optional[str] = None,
    state: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(_paging.PAGE_MAX),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    limit = _paging.clamp(limit)
    q = select(TimeEntry).where(TimeEntry.org_id == current.org_id)
    # non-managers can only see their own time
    manages = await _can_manage(db, current)
    if not manages:
        q = q.where(TimeEntry.employee_id == current.id)
    else:
        from backend.services.payroll_views import payroll_scope_ids
        scope = await payroll_scope_ids(db, current)
        if scope is not None:           # E3: only the people the role's payroll scope covers
            q = q.where(TimeEntry.employee_id.in_(scope | {current.id}))
        if employee_id:
            q = q.where(TimeEntry.employee_id == employee_id)
    if order_id:
        if manages:   # everyone's time on that job: the job must be in the caller's access (PR E)
            await _scoped_order(db, current, order_id)
        q = q.where(TimeEntry.order_id == order_id)
    if state:
        q = q.where(TimeEntry.state == state)
    if date_from:
        q = q.where(TimeEntry.started_at >= _udt(date_from, "date_from"))
    if date_to:
        q = q.where(TimeEntry.started_at < _udt(date_to, "date_to") + timedelta(days=1))
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(TimeEntry.started_at.desc(), TimeEntry.id.desc())
                             .offset(skip).limit(limit))).scalars().all()
    await load_live(db, rows)
    names = await _emp_map(db, current.org_id)
    oids = {e.order_id for e in rows if e.order_id}
    nos = dict((await db.execute(select(Order.id, Order.order_number).where(
        Order.org_id == current.org_id, Order.id.in_(oids)))).all()) if oids else {}
    ok = await _openable(db, current, oids)
    return {"items": [{**_ser(e, nos.get(e.order_id), names.get(e.employee_id), names=names),
                       "can_open": e.order_id in ok} for e in rows],
            "total": total, "skip": skip, "limit": limit}


async def _can_manage_emp(db: AsyncSession, current: Employee, employee_id: Optional[str]) -> bool:
    """May the caller manage this person's time (and see its cost)? Their own always; anyone
    else's only with payroll rights AND inside the role's payroll scope (E3)."""
    if employee_id == current.id:
        return True
    if not await _can_manage(db, current):
        return False
    from backend.services.payroll_views import in_scope, payroll_scope_ids
    return in_scope(await payroll_scope_ids(db, current), employee_id)


async def _assert_manage_emp(db: AsyncSession, current: Employee, employee_id: Optional[str]) -> None:
    if not await _can_manage_emp(db, current, employee_id):
        raise HTTPException(403, "This person's time and pay are outside what your role can manage")


async def _reviews_for(db: AsyncSession, current: Employee, employee_id: str) -> bool:
    """PR D: does what the caller writes on this person's time count as reviewed? Someone else's
    time with "Approve staff hours" (owner call D1); their own only for the shop owner, who has
    nobody to ask (D4). Scope is the caller's to check (_can_manage_emp)."""
    if employee_id == current.id:
        return await is_shop_owner(db, current)
    return await has_perm(db, current, "can_approve_time")


def _mark_reviewed(e: TimeEntry, reviewer: Employee) -> None:
    e.needs_review = False
    e.reviewed_by_id = reviewer.id
    e.reviewed_at = now_utc()


async def _day_in_closed_payroll(db: AsyncSession, e: TimeEntry, days) -> bool:
    """Is any of these shop days inside an accrued or paid payroll run of this person?"""
    from backend.models import PayrollRun
    for day in days:
        if (await db.execute(select(PayrollRun.id).where(
                PayrollRun.org_id == e.org_id, PayrollRun.employee_id == e.employee_id,
                PayrollRun.status.notin_(("draft", "void")),
                PayrollRun.period_start <= day, PayrollRun.period_end >= day).limit(1))).first():
            return True
    return False


async def _pay_visible(db: AsyncSession, current: Employee):
    """Predicate: may the caller see this employee's pay rate? Own always; others with
    can_view_payroll inside the payroll scope."""
    from backend.services.auth import has_perm
    from backend.services.payroll_views import in_scope, payroll_scope_ids
    see = await has_perm(db, current, "can_view_payroll")
    scope = await payroll_scope_ids(db, current)
    return lambda emp_id: emp_id == current.id or (see and in_scope(scope, emp_id))


async def _lock_employee(db: AsyncSession, employee_id: str) -> None:
    """Serialise changes to one person's time and wages: a second request waits here, then sees
    what the first one saved. FOR NO KEY UPDATE, as in shift_clock_in (rows that only reference the
    employee are not blocked). SQLite ignores it and serialises writes anyway."""
    await db.execute(select(Employee.id).where(Employee.id == employee_id)
                     .with_for_update(key_share=True))


async def _assert_no_overlap(db: AsyncSession, org_id: str, employee_id: str, start: datetime,
                             end: datetime, *, exclude_id: Optional[str] = None, shared: bool = False) -> None:
    """409 when [start, end) overlaps another of this person's entries (a running timer counts up
    to now). Every way of writing time goes through here (manual create, edit, the v1 API), after
    the employee lock, so two writes can't both pass the check: overlapping hours are paid twice.
    A `shared` entry may overlap the person's other shared ones, which split the time (_resplit)."""
    await _lock_employee(db, employee_id)
    q = select(TimeEntry).where(
        TimeEntry.org_id == org_id, TimeEntry.employee_id == employee_id,
        TimeEntry.state != "void", TimeEntry.started_at < end)
    if exclude_id:
        q = q.where(TimeEntry.id != exclude_id)
    if shared:
        q = q.where(TimeEntry.shared.is_not(True))
    for o in (await db.execute(q)).scalars().all():
        if start < (o.ended_at or now_utc()):
            raise HTTPException(409, "That overlaps an existing time entry")


async def _assert_free_now(db: AsyncSession, current: Employee) -> None:
    """N-10: a timer can't start inside time already logged (a manual entry that runs past now).
    Call with the employee row locked, after any running timer was stopped."""
    now = now_utc()
    hit = (await db.execute(select(TimeEntry.id).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
        TimeEntry.state != "void", TimeEntry.ended_at.isnot(None),
        TimeEntry.started_at <= now, TimeEntry.ended_at > now).limit(1))).first()
    if hit:
        raise HTTPException(409, "That overlaps an existing time entry")


class ManualIn(BaseModel):
    employee_id: Optional[str] = None
    order_id: Optional[str] = None
    category: str = "job"
    started_at: str
    ended_at: Optional[str] = None
    duration_min: Optional[float] = None
    billable: Optional[bool] = None
    note: Optional[str] = None
    # PR D: why the time is being added by hand. Required when it becomes a Request.
    reason: Optional[str] = Field(None, max_length=500)


@router.post("/entries", status_code=201)
async def create_manual(
    data: ManualIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    emp_id = data.employee_id or current.id
    if not await _can_manage_emp(db, current, emp_id):
        raise HTTPException(403, "You can only log your own time")
    if data.category not in CATEGORIES:
        raise HTTPException(400, f"category must be one of {CATEGORIES}")
    await _scoped_order(db, current, data.order_id)   # a manager logging for someone: the manager's access
    start = _udt(data.started_at, "started_at")
    if data.ended_at:
        end = _udt(data.ended_at, "ended_at")
    elif data.duration_min is not None:
        end = start + timedelta(minutes=data.duration_min)
    else:
        raise HTTPException(400, "Provide ended_at or duration_min")
    if end <= start:
        raise HTTPException(400, "End must be after start")
    from backend.services.time_review import assert_plausible_span, too_long
    assert_plausible_span(start, end)                       # owner call D2: refused
    reviewed = await _reviews_for(db, current, emp_id)
    reason = (data.reason or "").strip() or None
    if not reviewed and not reason:
        raise HTTPException(422, "Say why you're adding this time (for example: forgot to start the timer).")
    await _assert_no_overlap(db, current.org_id, emp_id, start, end)
    # 144cw — scope to the caller's org: a manager must not log time for a foreign-org
    # employee (would leak that employee's pay rates + pollute this org's payroll).
    emp = (await db.execute(select(Employee).where(
        Employee.id == emp_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    cost, billable_rate = _rates(emp)
    billable = data.billable if data.billable is not None else (data.category == "job")
    e = TimeEntry(
        org_id=current.org_id, employee_id=emp_id, order_id=data.order_id,
        location_id=emp.location_id, category=data.category if not data.order_id else "job",
        started_at=start, ended_at=end, duration_sec=int((end - start).total_seconds()),
        billable=billable, cost_rate=cost, billable_rate=billable_rate,
        note=data.note, source="manual", state="stopped",
        created_by_id=current.id, original_started_at=start, original_ended_at=end, request_reason=reason)
    # PR D: the person's own time (or time added by someone who can't approve it) is a Request;
    # 12 h or more is flagged whoever made it (owner calls D1, D2, D4).
    if not reviewed:
        e.needs_review, e.review_reason = True, "manual"
    elif too_long(start, end):
        e.needs_review, e.review_reason = True, "too_long"
    else:
        _mark_reviewed(e, current)
    db.add(e)
    await db.flush()
    _audit(db, e, "create", current.id, new=f"{start.isoformat()}→{end.isoformat()}")  # 144ay
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id,
                       action="time_entry.request" if e.review_reason == "manual" else "time_entry.add",
                       entity_type="time_entry", entity_id=e.id, reason=reason,
                       diff={"employee_id": emp_id, "started_at": start.isoformat(), "ended_at": end.isoformat(),
                             "minutes": round((end - start).total_seconds() / 60), "needs_review": e.needs_review})
    warn = await _apply_labour_billing(db, e)   # a manual order-linked entry bills too
    await db.commit()
    await db.refresh(e)
    return _with_warning(_ser(e, await _order_no(db, e.order_id), emp.name, names={current.id: current.name}), warn)


class EntryPatch(BaseModel):
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    billable: Optional[bool] = None
    category: Optional[str] = None
    note: Optional[str] = None
    # PR D: why the times changed (kept as the Request's reason on a self-edit)
    reason: Optional[str] = Field(None, max_length=500)


@router.patch("/entries/{eid}")
async def edit_entry(
    eid: str, data: EntryPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    if not await _can_manage_emp(db, current, e.employee_id):
        raise HTTPException(403, "Not allowed")
    # N-3: lock, then read the entry fresh, so an approval that just ran is seen (and an approval
    # waits for this edit) instead of the edit re-timing a paid entry.
    await _lock_employee(db, e.employee_id)
    await db.refresh(e)
    if e.state == "running":
        raise HTTPException(409, "Stop the timer before editing")
    if e.state == "void":
        raise HTTPException(409, "This entry was voided")
    new_start = _udt(data.started_at, "started_at") if data.started_at else None
    new_end = _udt(data.ended_at, "ended_at") if data.ended_at else None
    retime = (new_start is not None and new_start != e.started_at) or (new_end is not None and new_end != e.ended_at)
    own = e.employee_id == current.id
    reviewed = await _reviews_for(db, current, e.employee_id)
    reason = (data.reason or "").strip() or None
    if retime and not own and not reviewed:
        raise HTTPException(403, "Changing someone else's hours needs the \"Approve staff hours\" right.")
    if e.state == "approved":
        if not retime:
            raise HTTPException(409, "Entry is approved and locked; reopen it first")
        # PR D: changing approved hours takes them back out of payroll (the reopen wage reversal),
        # unless that day is in payroll already accrued or paid.
        tz = await _emp_tz(db, current.org_id, e.employee_id)
        days = {_shop_day(e, tz)}
        if new_start is not None:
            days.add(utc_to_wall(new_start, tz).date())
        if await _day_in_closed_payroll(db, e, days):
            raise HTTPException(409, "This day is in pay that's already confirmed. "
                                     "Add a bonus or penalty this month instead.")
        await _unapprove(db, e, current, tz, action="unapprove")
        e.needs_review = True               # a manager's edit below confirms it, the person's own can't
    # 144ay — record each field change to the append-only audit trail (old → new).
    before = (e.started_at, e.ended_at)
    times_changed = False
    if new_start is not None and new_start != e.started_at:
        _audit(db, e, "edit", current.id, field="started_at", old=e.started_at, new=new_start)
        e.started_at = new_start
        times_changed = True
    if new_end is not None and new_end != e.ended_at:
        _audit(db, e, "edit", current.id, field="ended_at", old=e.ended_at, new=new_end)
        e.ended_at = new_end
        times_changed = True
    if data.category and data.category in CATEGORIES and data.category != e.category:
        _audit(db, e, "edit", current.id, field="category", old=e.category, new=data.category)
        e.category = data.category
    if data.billable is not None and data.billable != e.billable:
        _audit(db, e, "edit", current.id, field="billable", old=e.billable, new=data.billable)
        e.billable = data.billable
    if data.note is not None and data.note != e.note:
        _audit(db, e, "edit", current.id, field="note", old=e.note, new=data.note)
        e.note = data.note
    if e.ended_at and e.ended_at <= e.started_at:
        raise HTTPException(400, "End must be after start")
    if times_changed and e.ended_at:
        from backend.services.time_review import assert_plausible_span
        assert_plausible_span(e.started_at, e.ended_at)          # owner call D2, as on create
        await _assert_no_overlap(db, current.org_id, e.employee_id, e.started_at, e.ended_at,
                                 exclude_id=e.id, shared=e.shared)
        if e.original_started_at is None:            # PR D: keep the clock's punch from before the first edit
            e.original_started_at, e.original_ended_at = before
        # LAB-04 / PR D: anyone may fix the hours of their own entry (a forgotten clock-out), but it
        # becomes a Request: whoever approves it looks at it first. Managers included; only the
        # owner's own time counts as reviewed (owner call D4).
        if not reviewed:
            e.needs_review, e.review_reason = True, "self_edit"
            e.request_reason = reason
    # Decision 6 / PR D: a reviewer's edit of someone else's entry (a correction, or saving it
    # unchanged to confirm it) resolves a flagged entry, so payroll can approve its period. Never
    # the person's own edit (the owner excepted).
    if e.needs_review and reviewed:
        _audit(db, e, "edit", current.id, field="needs_review", old=True, new=False)
        _mark_reviewed(e, current)
    split_warn = None
    if e.ended_at and not e.shared:
        e.duration_sec = int((e.ended_at - e.started_at).total_seconds())
    elif e.ended_at and times_changed:
        await db.flush()
        split_warn = await _resplit(db, e, current.id, min(before[0], e.started_at), max(before[1], e.ended_at))
    if times_changed or reason:
        from backend.services import audit
        await audit.record(db, org_id=current.org_id, actor_id=current.id,
                           action="time_entry.self_edit" if e.review_reason == "self_edit" and e.needs_review
                           else "time_entry.edit",
                           entity_type="time_entry", entity_id=e.id, reason=reason,
                           diff={"employee_id": e.employee_id, "started_at": e.started_at.isoformat(),
                                 "ended_at": e.ended_at.isoformat() if e.ended_at else None,
                                 "needs_review": e.needs_review})
    warn = await _apply_labour_billing(db, e) or split_warn   # reprice the labour line if time changed
    await db.commit()
    await db.refresh(e)
    return _with_warning(_ser(e, await _order_no(db, e.order_id), None), warn)


@router.delete("/entries/{eid}")
async def void_entry(
    eid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    if not await _can_manage_emp(db, current, e.employee_id):
        raise HTTPException(403, "Not allowed")
    await _lock_employee(db, e.employee_id)      # N-3: as edit_entry
    await db.refresh(e)
    if e.state == "approved":
        raise HTTPException(409, "Approved entry is locked; reopen it first")
    if e.state == "void":
        return {"ok": True}
    _audit(db, e, "void", current.id, field="state", old=e.state, new="void")
    e.state = "void"
    e.paused = False
    if e.disputed:                               # voiding it answers the dispute
        from backend.services.time_disputes import tell_settled
        await tell_settled(db, e, current)
        e.disputed = False
    warn = await _apply_labour_billing(db, e, remove=True)   # drop any labour line it created
    if e.shared:                                 # the jobs it ran beside get their time back
        await db.flush()
        warn = await _resplit(db, e, current.id, e.started_at, e.ended_at or now_utc()) or warn
    await db.commit()
    return _with_warning({"ok": True}, warn)


class ConfirmIn(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=200)
    reason: Optional[str] = Field(None, max_length=500)


@router.post("/entries/confirm")
async def confirm_entries(
    data: ConfirmIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_time")),
):
    """PR D, "Confirm all": accept flagged entries as recorded, so their period can be approved.
    Only other people's time inside the caller's payroll scope (the owner may confirm their own,
    owner call D4); each one gets an audit row and an activity line. Confirming isn't paying: the
    hours reach payroll when the period is approved."""
    from backend.services import audit
    from backend.services.payroll_views import in_scope, payroll_scope_ids
    ids = list(dict.fromkeys(data.ids))
    rows = {e.id: e for e in (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.id.in_(ids)))).scalars().all()}
    owner = await is_shop_owner(db, current)
    scope = await payroll_scope_ids(db, current)
    reason = (data.reason or "").strip() or "Confirmed as recorded"
    confirmed, skipped, own_only = 0, [], True
    for i in ids:
        e = rows.get(i)
        if e is None:
            skipped.append({"id": i, "why": "not found"})
            own_only = False
            continue
        if e.employee_id == current.id and not owner:
            skipped.append({"id": i, "why": "your own time: ask the owner or another manager"})
            continue
        own_only = False
        if not in_scope(scope, e.employee_id):
            skipped.append({"id": i, "why": "outside the people your role manages"})
            continue
        await _lock_employee(db, e.employee_id)
        await db.refresh(e)
        if not e.needs_review or e.state == "void":
            skipped.append({"id": i, "why": "nothing to confirm"})
            continue
        _audit(db, e, "confirm", current.id, field="needs_review", old=True, new=False)
        _mark_reviewed(e, current)
        await audit.record(db, org_id=current.org_id, actor_id=current.id, action="time_entry.confirm",
                           entity_type="time_entry", entity_id=e.id, reason=reason,
                           diff={"employee_id": e.employee_id, "started_at": e.started_at.isoformat(),
                                 "minutes": round((e.duration_sec or 0) / 60)})
        confirmed += 1
    if not confirmed and skipped and own_only:
        raise HTTPException(403, "You can't confirm your own time. Ask the owner or another manager.")
    await db.commit()
    return {"ok": True, "confirmed": confirmed, "skipped": skipped}


@router.post("/entries/{eid}/approve")
async def approve_entry(
    eid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_time")),
):
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    await _assert_manage_emp(db, current, e.employee_id)
    if e.state == "running":
        raise HTTPException(409, "Stop the timer before approving")
    if e.state == "void":
        raise HTTPException(409, "Cannot approve a voided entry")
    if e.state == "approved":
        return {"ok": True, "state": e.state, "wage_posted": 0.0}
    await assert_not_self(db, current, e.employee_id, "approve your own time")
    await _lock_employee(db, e.employee_id)
    await db.refresh(e)
    if e.state != "stopped":
        raise HTTPException(409, "This entry changed meanwhile; reload and try again")
    if e.needs_review:              # decision 6: a manager resolves it with Edit first
        from backend.services.time_review import blocked_detail, flagged_time
        tz = await _emp_tz(db, current.org_id, e.employee_id)
        flagged = [f for f in await flagged_time(db, current.org_id, [e.employee_id], e.started_at,
                                                 e.started_at + timedelta(seconds=1), tz, shifts=False)
                   if f["id"] == e.id]          # empty when this person is paid from attendance
        if flagged:
            raise HTTPException(409, blocked_detail(flagged))
    _audit(db, e, "approve", current.id, field="state", old=e.state, new="approved")
    e.state = "approved"
    e.approved_by_id = current.id
    await db.flush()
    # LAB-03: approving one entry pays it, the same way a timesheet approval does (it used to only
    # lock it, and the next timesheet approval then counted it as already paid).
    wage = Decimal("0")
    emp = (await db.execute(select(Employee).where(
        Employee.id == e.employee_id, Employee.org_id == current.org_id))).scalar_one()
    if emp.hourly_basis != "attendance":          # one clock pays: attendance staff are paid from shifts
        tz = await shop_timezone(db, emp)
        wage, _ = await _sync_day_wages(db, current.org_id, emp.id, _shop_day(e, tz), tz,
                                        fresh=frozenset({e.id}))
    await db.commit()
    return {"ok": True, "state": "approved", "wage_posted": float(wage)}


@router.get("/entries/{eid}/audit")
async def entry_audit(
    eid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144ay — the append-only edit history for one time entry (managers, or the owner)."""
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    if not await _can_manage_emp(db, current, e.employee_id):
        raise HTTPException(403, "Not allowed")
    names = await _emp_map(db, current.org_id)
    rows = (await db.execute(select(TimeEntryAudit).where(
        TimeEntryAudit.time_entry_id == eid).order_by(TimeEntryAudit.at.asc()))).scalars().all()
    from backend.services.wording import time_entry_audit_text
    # `text` is the plain line people read; the raw fields stay for older clients.
    return {"items": [{"action": a.action, "field": a.field, "old": a.old_value, "new": a.new_value,
                       "text": time_entry_audit_text(a.action, a.field, a.old_value, a.new_value),
                       "actor": names.get(a.actor_id, "—"), "at": utc_iso(a.at)} for a in rows]}


async def _unapprove(db: AsyncSession, e: TimeEntry, current: Employee, tz: Optional[str], *,
                     action: str = "reopen"):
    """Take an approved entry back to "stopped" and its wage back out of payroll: a reversing
    ledger row for a legacy-paid day (LAB-01, N-5), then the day(s) re-priced, so the rest of the
    day's overtime moves (N-11). Reopen and an edit of approved hours (PR D) share it. Call with
    the employee locked. Returns (own_legacy, others_legacy, posted, deltas) for reopen's answer."""
    own_legacy, others_legacy, moved = await _reverse_legacy_wage(db, e, tz)
    _audit(db, e, action, current.id, field="state", old="approved", new="stopped")
    e.state = "stopped"
    e.approved_by_id = None
    await db.flush()
    # re-price the day(s): the reopened entry's wage comes back, the others' overtime moves, and
    # legacy-paid entries whose shares were taken off their old row are paid per entry (N-5)
    deltas: dict = {}
    posted, _ = await _sync_wages(db, current.org_id, e.employee_id, {_shop_day(x, tz) for x in [e, *moved]},
                                  tz, fresh=frozenset(x.id for x in moved), deltas=deltas)
    return own_legacy, others_legacy, posted, deltas


@router.post("/entries/{eid}/reopen")
async def reopen_entry(
    eid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    await _assert_manage_emp(db, current, e.employee_id)
    await _lock_employee(db, e.employee_id)
    await db.refresh(e)
    if e.state != "approved":
        raise HTTPException(409, "Only approved entries can be reopened")
    # LAB-01: reopening takes the entry's wage back with a reversing ledger row (the ledger is
    # append-only), and re-prices the rest of that day, whose overtime may move. Approving the
    # corrected entry then pays it once.
    tz = await _emp_tz(db, current.org_id, e.employee_id)
    own_legacy, others_legacy, posted, deltas = await _unapprove(db, e, current, tz)
    await db.commit()
    # N-11: wage_reversed is this entry's wage taken back; day_repriced what the rest of the day
    # moved by (it used to be folded into wage_reversed).
    own = own_legacy - deltas.get(e.id, Decimal("0"))
    change = posted - own_legacy - others_legacy
    return {"ok": True, "state": "stopped", "wage_reversed": float(own), "day_repriced": float(change + own)}


class DisputeIn(BaseModel):
    note: Optional[str] = None


@router.post("/entries/{eid}/dispute")
async def dispute_entry(
    eid: str, data: DisputeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144az — a tech flags their own entry as disputed (hours look wrong). Audited."""
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    if not await _can_manage_emp(db, current, e.employee_id):
        raise HTTPException(403, "Not allowed")
    from backend.services.time_disputes import tell_managers
    again = bool(e.disputed) and e.dispute_note == data.note      # a repeated press tells nobody twice
    e.disputed = True
    e.dispute_note = data.note
    _audit(db, e, "dispute", current.id, field="disputed", old=False, new=(data.note or "disputed"))
    told = 0 if again else await tell_managers(db, e, current)
    await db.commit()
    return {"ok": True, "disputed": True, "told": told}


@router.post("/entries/{eid}/resolve-dispute")
async def resolve_dispute(
    eid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """144az — a manager clears a dispute (after correcting or confirming the entry). Audited."""
    e = (await db.execute(select(TimeEntry).where(
        TimeEntry.id == eid, TimeEntry.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Entry not found")
    await _assert_manage_emp(db, current, e.employee_id)
    if e.disputed:
        from backend.services.time_disputes import tell_settled
        await tell_settled(db, e, current)
    e.disputed = False
    _audit(db, e, "resolve_dispute", current.id, field="disputed", old=True, new=False)
    await db.commit()
    return {"ok": True, "disputed": False}


@router.get("/my-work")
async def my_work(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144az — the technician's own shop-floor view: live timer, today's + this week's clocked
    job hours, and the open service lines assigned to them with booked-vs-actual."""
    from backend.models import OrderLine
    from backend.services.labour import entry_seconds, is_job_actual
    tz = await shop_tzname(db, current.org_id)   # "today"/"this week" on the shop's clock
    today = today_in(tz)
    week_start = day_start_utc(today - timedelta(days=today.weekday()), tz)
    day_start = day_start_utc(today, tz)
    mine = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == current.id,
        TimeEntry.started_at >= week_start))).scalars().all()
    await load_live(db, mine)
    today_s = week_s = 0
    for e in mine:
        if not is_job_actual(e):
            continue
        s = entry_seconds(e)
        week_s += s
        if e.started_at >= day_start:
            today_s += s
    clock = await _clock_state(db, current)

    # open service/labour lines assigned to me, with booked + measured actual. Only the tech's
    # own lines on open jobs are read, and the follow-up queries join on that set instead of
    # binding an id per order: this used to put every open order in the shop into one IN list,
    # which failed with "too many SQL variables" at 33,208 orders.
    # The bay shows the tech's first MY_WORK_CAP jobs (urgent, then due soonest, then oldest);
    # `orders_total` still counts them all. Returning every card cost 4 s and 355 MB for a solo
    # owner with 33,500 imported open jobs, on the event loop every other shop shares.
    from sqlalchemy.orm import aliased
    service = func.lower(func.coalesce(func.nullif(OrderLine.kind, ""), OrderLine.line_type, "")) \
        .in_(("service", "labour", "labor"))
    # "Mine" = open jobs where a service line names me, plus open jobs assigned to me
    # (Order.assigned_to_id) with no line of mine yet: those get a card with no lines.
    is_open = (Order.org_id == current.org_id, Order.is_estimate == False,   # noqa: E712
               Order.archived == False, Order.closed_at.is_(None))         # noqa: E712
    by_line = select(OrderLine.order_id.label("order_id")).join(Order, Order.id == OrderLine.order_id).where(
        OrderLine.technician_id == current.id, service, *is_open)
    # On purpose the technician only, not the record scope's technician-or-manager
    # (scoping.own_order_cond): "My work" is the bench work they clock time against.
    by_assignee = select(Order.id.label("order_id")).where(Order.assigned_to_id == current.id, *is_open)
    all_mine = union(by_line, by_assignee).subquery()   # UNION: a job matched both ways counts once
    orders_total = (await db.execute(select(func.count()).select_from(all_mine))).scalar() or 0
    J = aliased(Order)
    urgency = (func.coalesce(J.priority, 0).desc(), J.due_at.is_(None), J.due_at, J.created_at, J.id)
    first = (select(J.id).where(J.id.in_(select(all_mine.c.order_id)))
             .order_by(*urgency).limit(MY_WORK_CAP).subquery())
    my_line_q = (select(OrderLine).join(Order, Order.id == OrderLine.order_id).where(
        OrderLine.technician_id == current.id, service, Order.id.in_(select(first.c.id)))
        .order_by(func.coalesce(Order.priority, 0).desc(), Order.due_at.is_(None), Order.due_at,
                  Order.created_at, Order.id, OrderLine.id))
    lines = (await db.execute(my_line_q)).scalars().all()
    my_line_ids = select(my_line_q.subquery().c.id)
    # the bay's jobs, most urgent first (the same order as `first`)
    open_orders = (await db.execute(select(J).where(J.id.in_(select(first.c.id)))
                                    .order_by(*urgency))).scalars().all()
    open_ids = {o.id: o.order_number for o in open_orders}
    # measured actual seconds per line (job time, any tech) via shared helper source
    line_secs: dict = {}
    timed = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.order_line_id.in_(my_line_ids)))).scalars().all()
    await load_live(db, timed)
    for e in timed:
        if is_job_actual(e):
            line_secs[e.order_line_id] = line_secs.get(e.order_line_id, 0) + entry_seconds(e)
    my_lines = [{
        "order_id": l.order_id, "order_number": open_ids.get(l.order_id),
        "line_id": l.id, "description": l.description,
        "booked_hours": getattr(l, "booked_hours", 0) or 0,
        "actual_hours": q2(line_secs.get(l.id, 0) / 3600),
        "running": any(e.order_line_id == l.id and e.ended_at is None
                       for e in mine),
    } for l in lines]

    # 144cr — group my lines into per-order BAY CARDS so a tech can advance status and
    # see checklist progress without opening the drawer. Status/next-status come from the
    # org's configurable work_order workflow; checklist progress from OrderChecklistItem.
    orders = []
    my_order_ids = [o.id for o in open_orders]
    if my_order_ids:
        from sqlalchemy import case
        from backend.models import OrderChecklistItem, OrderStatus, Client, Device
        from backend.routers.statuses import ensure_seeded, is_transition_allowed
        await ensure_seeded(db, current.org_id)
        wf = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.record_type == "work_order",
            OrderStatus.active == True).order_by(OrderStatus.sort_order))).scalars().all()  # noqa: E712
        by_key = {s.key: s for s in wf}
        order_by_id = {o.id: o for o in open_orders}
        mine_orders = select(first.c.id)
        # checklist progress per order (done/total)
        prog = {oid: (int(d or 0), int(t)) for oid, d, t in (await db.execute(
            select(OrderChecklistItem.order_id,
                   func.sum(case((OrderChecklistItem.done == True, 1), else_=0)), func.count())  # noqa: E712
            .where(OrderChecklistItem.order_id.in_(mine_orders))
            .group_by(OrderChecklistItem.order_id))).all()}
        from backend.services.batching import names_by_id
        mine = [order_by_id[oid] for oid in my_order_ids if oid in order_by_id]
        clients = await names_by_id(db, Client.id, Client.name, [o.client_id for o in mine],
                                    org_col=Client.org_id, org_id=current.org_id)
        # devices joined on the same subquery: an IN list of the tech's device ids still hit
        # "too many SQL variables" for a tech with 33k open jobs (imported, never closed)
        devices = {d.id: d for d in (await db.execute(select(Device).where(
            Device.org_id == current.org_id,
            Device.id.in_(select(Order.device_id).where(Order.id.in_(mine_orders)))))).scalars().all()}
        lines_by_order: dict = {}
        for ln in my_lines:
            lines_by_order.setdefault(ln["order_id"], []).append(ln)
        from backend.services.scoping import order_visible, scope_for
        access = await scope_for(db, current)
        next_by_status: dict = {}   # the next step depends only on the status: worked out once each
        for oid in my_order_ids:
            o = order_by_id.get(oid)
            if not o:
                continue
            cur = by_key.get(o.status)
            nxt = None
            if cur and not cur.is_terminal:
                if o.status not in next_by_status:
                    # B11: the next step is the next main-path status this role may move to. A
                    # "pending" status (Waiting parts…) is a detour, not the next step for every job.
                    # A status of an earlier stage (an in-progress status the shop added after
                    # Ready) is a step back, never the next step.
                    later = [s for s in wf if s.sort_order > cur.sort_order
                             and STAGE.get(s.status_group, 1) >= STAGE.get(cur.status_group, 1)]
                    ok = [s for s in later if await is_transition_allowed(
                        db, current.org_id, current.role_id, o.status, s.key)]
                    next_by_status[o.status] = \
                        next((s for s in ok if not s.is_terminal and s.status_group != "pending"), None) \
                        or next((s for s in ok if not s.is_terminal), None) or next(iter(ok), None)
                nxt = next_by_status[o.status]
            dv = devices.get(o.device_id)
            done, total = prog.get(oid, (0, 0))
            orders.append({
                "order_id": oid, "order_number": o.order_number,
                "status": o.status, "status_label": cur.name if cur else o.status,
                "status_color": cur.color if cur else None,
                "next_status": nxt.key if nxt else None,
                "next_label": nxt.name if nxt else None,
                "checklist_done": done, "checklist_total": total,
                "can_open": order_visible(access, o),
                "client": clients.get(o.client_id),
                "device": (" ".join(x for x in [dv.brand, dv.model] if x) or dv.serial) if dv else None,
                "lines": lines_by_order.get(oid, []),
            })

    return {"today_seconds": today_s, "week_seconds": week_s,
            **clock,
            "lines": my_lines, "orders": orders, "orders_total": orders_total}


# ── timesheet aggregation + approval (payroll bridge) ────────────────────────
def _overtime_split(entries: list[TimeEntry], tz: Optional[str] = None) -> tuple[float, float]:
    """Return (straight_hours, overtime_hours) by daily threshold, per shop day."""
    by_day: dict[date, float] = {}
    for e in entries:
        if e.state == "void" or not e.duration_sec:
            continue
        d = _shop_day(e, tz)
        by_day[d] = by_day.get(d, 0) + e.duration_sec / 3600
    straight = overtime = 0.0
    for _, hrs in by_day.items():
        ot = max(0.0, hrs - OT_DAILY_THRESHOLD_H)
        straight += hrs - ot
        overtime += ot
    return q4(straight), q4(overtime)


def _day_shares(entries: list[TimeEntry]) -> dict[str, Decimal]:
    """Each entry's pay within one day: entries in time order, each at its own snapshotted rate;
    seconds past the daily threshold at the overtime multiplier, rounded once per entry from the
    exact seconds (labour_money, the rule billing uses too). The shares add up to the day's pay."""
    secs_so_far = 0
    limit = int(OT_DAILY_THRESHOLD_H * 3600)
    out: dict[str, Decimal] = {}
    for e in sorted(entries, key=lambda x: (x.started_at, x.id)):
        if e.state == "void" or not e.duration_sec:
            continue
        sec = int(e.duration_sec)
        straight = max(0, min(sec, limit - secs_so_far))
        out[e.id] = labour_money(sec, e.cost_rate or 0, ot_seconds=sec - straight)
        secs_so_far += sec
    return out


def _wage_key(entry_id: str) -> str:
    from backend.models import EmployeeBalanceLedger
    return EmployeeBalanceLedger.normalize_key(f"hourly:{entry_id}")


async def _sync_day_wages(db: AsyncSession, org_id: str, employee_id: str, day: date, tz: Optional[str],
                          *, fresh: frozenset = frozenset(),
                          deltas: Optional[dict] = None) -> tuple[Decimal, int]:
    """_sync_wages for one shop day."""
    return await _sync_wages(db, org_id, employee_id, [day], tz, fresh=fresh, deltas=deltas)


async def _sync_wages(db: AsyncSession, org_id: str, employee_id: str, days, tz: Optional[str],
                      *, fresh: frozenset = frozenset(),
                      deltas: Optional[dict] = None) -> tuple[Decimal, int]:
    """Make the wage ledger for each of one person's shop `days` match what their approved
    entries earn.

    Wages are kept per time entry: every ledger row for an entry carries the accrual key
    `hourly:<entry>`, so the group's sum is what that entry has been paid. An approved entry should
    hold its share of its day (_day_shares, which places overtime); a reopened or voided one nothing
    (N-3: a voided entry that was paid is reversed here too). The difference is posted as a new row,
    never by changing old ones (the ledger is append-only), so a reopen reverses the wage and
    approving again pays it once. A first payment is dated to the day worked unless an accrued run
    already covers that day (N-4, the rule of payroll.open_wage_day: today then); a correction always
    to today, so a correction to a period already run reaches the next run. Entries approved before
    wages were kept per entry have no rows and are left alone unless they are being approved now
    (`fresh`). Call with the employee row locked. Returns (amount, rows) posted; `deltas`, when
    given, collects the amount posted per entry id.

    The window's entries, their wage groups and the person's accrued runs are each read once for
    all the days (they used to be read per day), then each day is priced in memory."""
    from backend.models import EmployeeBalanceLedger as L
    from backend.models import PayrollRun
    from backend.services.payroll import CommissionEngine, _money
    days = sorted(set(days))
    if not days:
        return Decimal("0"), 0
    by_day: dict[date, list[TimeEntry]] = {d: [] for d in days}
    for e in (await db.execute(select(TimeEntry).where(
            TimeEntry.org_id == org_id, TimeEntry.employee_id == employee_id,
            TimeEntry.started_at >= day_start_utc(days[0], tz),
            TimeEntry.started_at < day_end_utc(days[-1], tz)))).scalars().all():
        d = _shop_day(e, tz)
        if d in by_day:
            by_day[d].append(e)
    keys = {e.id: _wage_key(e.id) for es in by_day.values() for e in es}
    if not keys:
        return Decimal("0"), 0
    groups = {k: (_money(net), int(n)) for k, net, n in (await db.execute(
        select(L.accrual_key, func.sum(L.amount), func.count(L.id)).where(
            L.org_id == org_id, L.accrual_key.in_(list(keys.values())))
        .group_by(L.accrual_key))).all()}
    runs = None                      # accrued/paid runs over the window, read when a first payment needs them
    eng = CommissionEngine(db, org_id)
    today = today_in(tz)
    amount, rows = Decimal("0"), 0
    for day in days:
        entries = sorted(by_day[day], key=lambda x: (x.started_at, x.id))
        shares = _day_shares([e for e in entries if e.state == "approved"])
        for e in entries:
            key = keys[e.id]
            net, n = groups.get(key, (Decimal("0"), 0))
            if n == 0 and (e.id not in fresh or e.state == "void"):
                continue
            delta = _money(shares.get(e.id, Decimal("0")) - net)
            if delta == 0:
                continue
            on = today
            if n == 0:
                if runs is None:     # as payroll.open_wage_day, for the whole window at once
                    runs = (await db.execute(select(PayrollRun.period_start, PayrollRun.period_end).where(
                        PayrollRun.org_id == org_id, PayrollRun.employee_id == employee_id,
                        PayrollRun.status.notin_(("draft", "void")),
                        PayrollRun.period_start <= days[-1], PayrollRun.period_end >= days[0]))).all()
                on = today if any(a <= day <= b for a, b in runs) else day
            why = ("entry voided" if e.state == "void" else
                   "entry reopened" if e.state != "approved" else "day recalculated")
            note = (f"Hourly wages {day} ({q2((e.duration_sec or 0) / 3600)}h)" if n == 0 else
                    f"Hourly wages {day}: {why}")
            if await eng._post(employee_id=employee_id, entry_type="hourly_wage", amount=delta, event=None,
                               rule_id=None, ref_type="time_entry", ref_id=f"{e.id}:{on}:{on}",
                               idempotency_key=key if n == 0 else f"{key}@{n}", accrual_key=key, note=note):
                amount += delta
                rows += 1
                if deltas is not None:
                    deltas[e.id] = deltas.get(e.id, Decimal("0")) + delta
    return amount, rows


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


async def _legacy_paid(db: AsyncSession, org_id: str, entries: list[TimeEntry]) -> list[TimeEntry]:
    """The approved entries among `entries` whose pay sits in a legacy timesheet row: no per-entry
    wage group, and not approved on their own since their last reopen.

    Under the old code the two ways to approve left different traces: approve_entry wrote an
    "approve" row to the entry's audit trail (144ay) and paid nothing (LAB-03), while a timesheet
    approval wrote no per-entry audit row and paid the day (or window). So an "approve" audit row
    since the entry's last reopen means no timesheet row paid it."""
    from backend.models import EmployeeBalanceLedger as L
    cands = [e for e in entries if e.state == "approved"]
    if not cands:
        return []
    keyed = set((await db.execute(select(L.accrual_key).where(
        L.org_id == org_id, L.accrual_key.in_([_wage_key(e.id) for e in cands])))).scalars().all())
    trails: dict = {}
    for eid, action in (await db.execute(select(TimeEntryAudit.time_entry_id, TimeEntryAudit.action).where(
            TimeEntryAudit.org_id == org_id, TimeEntryAudit.time_entry_id.in_([e.id for e in cands]),
            TimeEntryAudit.action.in_(("approve", "reopen")))
            .order_by(TimeEntryAudit.at, TimeEntryAudit.id))).all():
        trails.setdefault(eid, []).append(action)
    out = []
    for e in cands:
        if _wage_key(e.id) in keyed:
            continue                 # paid per entry: _sync_day_wages handles it
        trail = trails.get(e.id, [])
        since = trail[len(trail) - trail[::-1].index("reopen"):] if "reopen" in trail else trail
        if "approve" not in since:
            out.append(e)
    return out


async def _legacy_row_for(db: AsyncSession, e: TimeEntry) -> Optional[tuple[str, Decimal]]:
    """(reversal accrual key, amount still standing) of the legacy timesheet row that paid entry `e`,
    or None. Two formats, both `ref_type='timesheet'` with no accrual key:
      - before 2026-10-19 (af1aaaff) one row per approved window, ref_id `<emp>:<from>:<to>`;
      - after it, one row per employee and UTC day, ref_id `<emp>:<day>:<day>`.
    A row covers the entry when its UTC start day falls inside the row's dates. What is still standing
    is the row less the reversals already posted against it (keyed per window, so several entries'
    reversals together never take more than the row paid). A one-day row wins over a window, then the
    narrowest window, then the oldest row with something left."""
    from backend.models import EmployeeBalanceLedger as L
    from backend.services.payroll import _money
    emp, uday = e.employee_id, e.started_at.date()
    windows: dict = {}
    for ref, amount, created in (await db.execute(select(L.ref_id, L.amount, L.created_at).where(
            L.org_id == e.org_id, L.employee_id == emp, L.entry_type == "hourly_wage",
            L.ref_type == "timesheet", L.accrual_key.is_(None), L.ref_id.like(f"{emp}:%")))).all():
        days = _ISO_DAY.findall(ref[len(emp) + 1:])
        if len(days) != 2:
            continue
        try:
            a, b = date.fromisoformat(days[0]), date.fromisoformat(days[1])
        except ValueError:
            continue
        if not a <= uday <= b:
            continue
        w = windows.setdefault((a, b), [Decimal("0"), created])
        w[0] += _money(amount)
        if created and (w[1] is None or created < w[1]):
            w[1] = created
    if not windows:
        return None
    keys = {ab: L.normalize_key(f"hourly-legacy:{emp}:{ab[0]}" if ab[0] == ab[1]
                                else f"hourly-legacy:{emp}:{ab[0]}:{ab[1]}") for ab in windows}
    taken = {k: _money(v) for k, v in (await db.execute(
        select(L.accrual_key, func.sum(L.amount)).where(
            L.org_id == e.org_id, L.accrual_key.in_(list(keys.values()))).group_by(L.accrual_key))).all()}
    order = sorted(windows, key=lambda ab: ((ab[1] - ab[0]).days, windows[ab][1] or datetime.min))
    for ab in order:
        standing = _money(windows[ab][0] + taken.get(keys[ab], Decimal("0")))
        if standing > 0:
            return keys[ab], standing
    return None


async def _reverse_legacy_wage(db: AsyncSession, e: TimeEntry,
                               tz: Optional[str]) -> tuple[Decimal, Decimal, list[TimeEntry]]:
    """Reopening an entry whose wage sits in a legacy timesheet row (see _legacy_row_for): take its
    share off that row with a new reversing row (append-only), so approving it again pays the
    corrected wage once, not on top (H3: window rows were not recognised, and re-approval paid
    twice). Never takes more than is still standing on that row.

    Removing an entry moves the day's overtime: the later legacy entries of that UTC day earn less
    (N-5). When the row still holds all of their old shares, those are taken off too and the entries
    are handed back to be paid per entry at their new shares (the caller syncs them as `fresh`), so
    from then on they are re-priced like any other entry. Returns (this entry's share reversed, the
    other entries' shares reversed, those entries)."""
    from backend.services.payroll import CommissionEngine
    zero = (Decimal("0"), Decimal("0"), [])
    if not await _legacy_paid(db, e.org_id, [e]):
        return zero
    found = await _legacy_row_for(db, e)
    if not found:
        return zero                  # never paid by a timesheet row: nothing to take back
    lkey, standing = found
    uday = e.started_at.date()
    lo = datetime.combine(uday, datetime.min.time())
    same_day = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == e.org_id, TimeEntry.employee_id == e.employee_id,
        TimeEntry.state == "approved", TimeEntry.started_at >= lo,
        TimeEntry.started_at < lo + timedelta(days=1)))).scalars().all()
    shares = _day_shares(same_day)
    own = min(shares.get(e.id, Decimal("0")), standing)
    if own <= 0:
        return zero
    siblings = [s for s in await _legacy_paid(db, e.org_id, [s for s in same_day if s.id != e.id])
                if shares.get(s.id, Decimal("0")) > 0]
    others = sum((shares[s.id] for s in siblings), Decimal("0"))
    if not siblings or own + others > standing:
        siblings, others = [], Decimal("0")     # the row can't hold them: reverse this entry only
    today = today_in(tz)
    posted = await CommissionEngine(db, e.org_id)._post(
        employee_id=e.employee_id, entry_type="hourly_wage", amount=-(own + others), event=None,
        rule_id=None, ref_type="timesheet", ref_id=f"{e.employee_id}:{today}:{today}",
        idempotency_key=f"hourly-legacy-reopen:{e.id}", accrual_key=lkey,
        note=f"Hourly wages {uday}: entry reopened" + (" (day re-priced)" if siblings else ""))
    return (own, others, siblings) if posted else zero


@router.get("/timesheet")
async def timesheet(
    employee_id: Optional[str] = None,
    date_from: str = Query(...),
    date_to: str = Query(...),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    emp_id = employee_id or current.id
    if not await _can_manage_emp(db, current, emp_id):
        raise HTTPException(403, "Not allowed")
    tz = await _emp_tz(db, current.org_id, emp_id)
    start, end = _window(date_from, date_to, tz)
    rows = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == emp_id,
        TimeEntry.state != "void", TimeEntry.started_at >= start,
        TimeEntry.started_at < end).order_by(TimeEntry.started_at))).scalars().all()
    await load_live(db, rows)
    total = sum(e.duration_sec for e in rows)
    job = sum(e.duration_sec for e in rows if e.order_id)
    billable = sum(e.duration_sec for e in rows if e.billable)
    cost = sum(e.duration_sec / 3600 * (e.cost_rate or 0) for e in rows)
    bill = sum(e.duration_sec / 3600 * (e.billable_rate or 0) for e in rows if e.billable)
    straight_h, ot_h = _overtime_split(rows, tz)
    approved = [e for e in rows if e.state == "approved"]
    nos = await _order_nos(db, current.org_id, [e.order_id for e in rows])
    names = await _emp_map(db, current.org_id) if any(e.created_by_id for e in rows) else {}
    ok = await _openable(db, current, [e.order_id for e in rows])
    return {
        "employee_id": emp_id, "date_from": date_from, "date_to": date_to,
        "total_sec": total, "total_hours": q2(total / 3600),
        "job_sec": job, "nonjob_sec": total - job,
        "billable_sec": billable, "nonbillable_sec": total - billable,
        "straight_hours": straight_h, "overtime_hours": ot_h,
        "labor_cost": q2(cost), "labor_billable": q2(bill),
        "approved_count": len(approved), "entry_count": len(rows),
        "utilization": round(billable / total, 3) if total else 0,
        "entries": [{**_ser(e, nos.get(e.order_id), None, names=names),
                     "can_open": e.order_id in ok} for e in rows],
    }


class TimesheetApproveIn(BaseModel):
    employee_id: str
    date_from: str
    date_to: str


@router.post("/timesheet/approve")
async def approve_timesheet(
    data: TimesheetApproveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_time")),
):
    """Approve (lock) every stopped entry in the window and pay each one into the payroll ledger
    (_sync_wages). Days are the shop's days. Nothing is paid twice: an entry already paid is
    no longer 'stopped', and each entry's wage has its own key."""
    emp = (await db.execute(select(Employee).where(
        Employee.id == data.employee_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await assert_not_self(db, current, data.employee_id, "approve your own timesheet")
    await _assert_manage_emp(db, current, data.employee_id)
    tz = await shop_timezone(db, emp)
    start, end = _window(data.date_from, data.date_to, tz)
    await _lock_employee(db, emp.id)
    # Decision 6: a flagged entry in the window holds up the whole window until a manager edits it.
    from backend.services.time_review import assert_nothing_flagged
    await assert_nothing_flagged(db, current.org_id, [emp.id], start, end, tz, shifts=False)
    rows = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == data.employee_id,
        TimeEntry.state == "stopped", TimeEntry.started_at >= start,
        TimeEntry.started_at < end))).scalars().all()
    if not rows:
        raise HTTPException(404, "No stopped entries to approve in that window")
    days = sorted({_shop_day(e, tz) for e in rows})
    already = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == data.employee_id,
        TimeEntry.state == "approved", TimeEntry.started_at >= day_start_utc(days[0], tz),
        TimeEntry.started_at < day_end_utc(days[-1], tz)))).scalars().all()
    s_before, o_before = _overtime_split(already, tz)
    s_after, o_after = _overtime_split(list(already) + list(rows), tz)
    for e in rows:
        e.state = "approved"
        e.approved_by_id = current.id
    from backend.services import audit
    if emp.hourly_basis == "attendance":
        # One clock pays. This employee's hours are paid from shop attendance, so approving
        # the labour timesheet locks it for job costing but posts no wage (else both pay).
        await audit.record(db, org_id=current.org_id, actor_id=current.id, action="payroll.timesheet_approve",
                           entity_type="employee", entity_id=data.employee_id,
                           diff={"window": [data.date_from, data.date_to], "entries": len(rows),
                                 "amount": 0, "paid_from": "attendance"})
        await db.commit()
        return {"ok": True, "approved": len(rows), "straight_hours": 0.0, "overtime_hours": 0.0,
                "wage_posted": 0.0, "ledger_posted": False, "paid_from": "attendance"}
    await db.flush()
    fresh = frozenset(e.id for e in rows)
    wage, posted = await _sync_wages(db, current.org_id, emp.id, days, tz, fresh=fresh)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="payroll.timesheet_approve",
                       entity_type="employee", entity_id=data.employee_id,
                       diff={"window": [data.date_from, data.date_to], "entries": len(rows),
                             "amount": float(wage), "paid_from": "labour"})
    await db.commit()
    return {"ok": True, "approved": len(rows), "straight_hours": q4(s_after - s_before),
            "overtime_hours": q4(o_after - o_before), "wage_posted": float(wage), "ledger_posted": posted > 0}


# ── work-order rollup + billing ──────────────────────────────────────────────
@router.get("/order/{order_id}")
async def order_time(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    o = await _resolve_order(db, current.org_id, order_id)
    rows = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.order_id == order_id,
        TimeEntry.state != "void").order_by(TimeEntry.started_at))).scalars().all()
    await load_live(db, rows)
    names = await _emp_map(db, current.org_id)
    sees = await _pay_visible(db, current)
    tracked = sum(_elapsed_sec(e) for e in rows)
    billable = sum(_elapsed_sec(e) for e in rows if e.billable)
    cost = sum(_elapsed_sec(e) / 3600 * (e.cost_rate or 0) for e in rows)
    all_visible = all(sees(e.employee_id) for e in rows)
    bill = sum(_elapsed_sec(e) / 3600 * (e.billable_rate or 0) for e in rows if e.billable)
    return {
        "order_id": order_id, "order_number": o.order_number,
        "scheduled_min": o.duration_min or 0,
        "tracked_sec": tracked, "tracked_min": round(tracked / 60, 1),
        "billable_sec": billable, "billable_min": round(billable / 60, 1),
        "billed_labour_total": o.labour_total or 0,
        # the total reveals pay rates, so it shows only when every entry's rate is visible
        "labor_cost": q2(cost) if all_visible else None, "labor_billable": q2(bill),
        "entries": [_ser(e, o.order_number, names.get(e.employee_id), show_pay=sees(e.employee_id)) for e in rows],
    }


class BillIn(BaseModel):
    rate: Optional[Rate] = None       # ignored: the rate is the one snapshotted on each time entry (WO-02)
    round_to_min: int = Field(0, ge=0, le=240)   # 0 = no rounding, e.g. 15 = round up to 15-min


@router.post("/order/{order_id}/bill")
async def bill_tracked(
    order_id: str, data: BillIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_add_services")),
):
    """Bill the job's tracked billable time that isn't on the job yet as one labour line.

    Gated like adding any line (WO-02): the job's line lock, the closed/locked-job guard and the
    custom-service right. The price is each entry's snapshotted billable rate, never one sent by the
    caller. Billed entries point at the new line (order_line_id), so a second call, a retry or a
    double tap bills nothing again. Time already on a line (attributed to one, or billed by the
    shop's automatic labour billing) is skipped. Running timers are left for later."""
    from backend.models import OrderLine
    from backend.routers.orders import (
        LineIn,
        _assert_line_rights,
        _audit_line,
        _auto_apply_tax,
        _calc_line,
        _guard_editable,
        _lock_for_lines,
        _log_amount_change,
        _order_perms,
        _recalc_order,
    )
    o = await _resolve_order(db, current.org_id, order_id)
    await _lock_for_lines(db, o)
    await _guard_editable(db, o, current)
    if await _clock_labour_billing_on(db, current.org_id):
        raise HTTPException(409, "This shop bills tracked time onto the job automatically")
    billable = (TimeEntry.org_id == current.org_id) & (TimeEntry.order_id == order_id) & \
               (TimeEntry.state != "void") & (TimeEntry.billable == True)  # noqa: E712
    auto_billed = select(OrderLine.ref_id).where(
        OrderLine.order_id == order_id, OrderLine.line_type == "labour", OrderLine.ref_id.isnot(None))
    rows = (await db.execute(select(TimeEntry).where(
        billable, TimeEntry.state.in_(("stopped", "approved")), TimeEntry.ended_at.isnot(None),
        TimeEntry.order_line_id.is_(None), TimeEntry.id.notin_(auto_billed))
        .execution_options(populate_existing=True))).scalars().all()
    rows = [e for e in rows if (e.duration_sec or 0) > 0]
    if not rows:
        if (await db.execute(select(TimeEntry.id).where(billable).limit(1))).first():
            raise HTTPException(409, "All tracked time on this job is already billed")
        raise HTTPException(404, "No billable tracked time on this order")
    total_sec = sum(e.duration_sec for e in rows)
    minutes = total_sec / 60
    if data.round_to_min:
        import math
        minutes = math.ceil(minutes / data.round_to_min) * data.round_to_min
    hours = q2(minutes / 60)
    if hours <= 0:
        # nothing is billed and the entries stay unbilled, so their time counts once there is more
        raise HTTPException(409, "Not enough tracked time to bill yet")
    # one line for every entry: the time-weighted average of their own billable and cost rates
    rate = q2(sum(e.duration_sec * float(e.billable_rate or 0) for e in rows) / total_sec)
    cost = q2(sum(e.duration_sec * float(e.cost_rate or 0) for e in rows) / total_sec)
    from backend.services.wording import shop_labor_word
    li = LineIn(line_type="labour", kind="service",
                description=f"{await shop_labor_word(db, current.org_id)} (tracked time)",
                qty=hours, unit_price=rate)
    await _assert_line_rights(db, current, li)          # a line from outside the catalog
    if (await _order_perms(db, current)).get("can_add_services") is False:
        raise HTTPException(403, "You don't have permission to add services")
    await _auto_apply_tax(db, current.org_id, li, o.location_id)
    prev_total = float(o.total or 0)
    line = OrderLine(order_id=order_id, line_type="labour", kind="service", description=li.description,
                     qty=hours, unit_price=rate, cost_price=cost, tax_id=li.tax_id, tax_rate=li.tax_rate,
                     tax_mode=li.tax_mode, total=_calc_line(li))
    db.add(line)
    await db.flush()
    for e in rows:
        e.order_line_id = line.id
    await _audit_line(db, current, order_id, line, "order.line_add")
    await _recalc_order(db, o)
    await _log_amount_change(db, current.org_id, o, prev_total)
    await db.commit()
    return {"ok": True, "line_id": line.id, "entries": len(rows), "hours": hours, "rate": rate,
            "amount": line.total, "labour_total": o.labour_total}
