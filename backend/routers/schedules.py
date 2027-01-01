"""Build 73 — Work Schedules & timesheets.

Planned shifts / absences (WorkSchedule) that the scheduler shades and payroll
compares actual worked time (TimeEntry) against. Orderry keeps the *plan* and the
*fact* separate; payroll runs off the fact, but variance against the plan is what
managers review.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.services.dates import parse_date
from backend.models import Employee, TimeEntry, WorkSchedule
from backend.services.auth import get_current_employee, require_perm
from backend.services.money import q2

router = APIRouter(prefix="/api/schedules", tags=["schedules"])

KINDS = ["shift", "day_off", "vacation", "sick"]


def _hhmm(mins: Optional[int]) -> Optional[str]:
    if mins is None:
        return None
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _ser(w: WorkSchedule) -> dict:
    return {"id": w.id, "employee_id": w.employee_id, "location_id": w.location_id,
            "day": w.day.isoformat(), "kind": w.kind,
            "start_min": w.start_min, "end_min": w.end_min,
            "start": _hhmm(w.start_min), "end": _hhmm(w.end_min),
            "planned_hours": q2(max(0, (w.end_min - w.start_min)) / 60) if w.kind == "shift" else 0,
            "note": w.note}


@router.get("")
async def list_schedules(
    date_from: str, date_to: str, employee_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Planned entries in a date range (inclusive), optionally for one employee."""
    try:
        df, dt = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError:
        raise HTTPException(400, "date_from / date_to must be YYYY-MM-DD")
    q = select(WorkSchedule).where(
        WorkSchedule.org_id == current.org_id,
        WorkSchedule.day >= df, WorkSchedule.day <= dt)
    if employee_id:
        q = q.where(WorkSchedule.employee_id == employee_id)
    rows = (await db.execute(q.order_by(WorkSchedule.day, WorkSchedule.start_min))).scalars().all()
    return {"items": [_ser(w) for w in rows]}


class ScheduleIn(BaseModel):
    employee_id: str
    day: str                 # YYYY-MM-DD
    kind: str = "shift"      # shift|day_off|vacation|sick
    start: Optional[str] = None   # "09:00" (shift only)
    end: Optional[str] = None     # "17:00"
    location_id: Optional[str] = None
    note: Optional[str] = None


def _to_min(hhmm: Optional[str], default: int) -> int:
    if not hhmm:
        return default
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return default


@router.post("", status_code=201)
async def create_schedule(
    data: ScheduleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_staff")),
):
    if data.kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {KINDS}")
    start_min = _to_min(data.start, 540)
    end_min = _to_min(data.end, 1020)
    if data.kind == "shift" and end_min <= start_min:
        raise HTTPException(400, "Shift end must be after start")
    w = WorkSchedule(
        org_id=current.org_id, employee_id=data.employee_id, location_id=data.location_id,
        day=parse_date(data.day, "day"), kind=data.kind,
        start_min=start_min, end_min=end_min, note=data.note)
    db.add(w)
    await db.commit()
    await db.refresh(w)
    return _ser(w)


@router.delete("/{schedule_id}")
async def delete_schedule(
    schedule_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_staff")),
):
    w = (await db.execute(select(WorkSchedule).where(
        WorkSchedule.id == schedule_id, WorkSchedule.org_id == current.org_id))).scalar_one_or_none()
    if w:
        await db.delete(w)
        await db.commit()
    return {"ok": True}


@router.get("/compare")
async def timesheet_compare(
    employee_id: str, date_from: str, date_to: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Planned hours (schedule) vs actual hours (completed TimeEntry) for an
    employee over a range — the variance managers review before accruing payroll."""
    try:
        df, dt = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError:
        raise HTTPException(400, "date_from / date_to must be YYYY-MM-DD")
    from backend.services.payroll_views import payroll_scope_ids
    from backend.services.timesheet_rules import emp_tz, window
    scope = await payroll_scope_ids(db, current)      # same people as the timesheet itself
    if scope is not None and employee_id != current.id and employee_id not in scope:
        raise HTTPException(403, "Not allowed")
    sched = (await db.execute(select(WorkSchedule).where(
        WorkSchedule.org_id == current.org_id, WorkSchedule.employee_id == employee_id,
        WorkSchedule.day >= df, WorkSchedule.day <= dt))).scalars().all()
    planned_hours = sum(max(0, (w.end_min - w.start_min)) / 60 for w in sched if w.kind == "shift")
    absences = [{"day": w.day.isoformat(), "kind": w.kind} for w in sched if w.kind != "shift"]

    # The shop's days and no voided time, as on the timesheet.
    start, end = window(df.isoformat(), dt.isoformat(), await emp_tz(db, current.org_id, employee_id))
    entries = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.employee_id == employee_id,
        TimeEntry.ended_at.isnot(None), TimeEntry.state != "void",
        TimeEntry.started_at >= start, TimeEntry.started_at < end))).scalars().all()
    actual_hours = 0.0
    for e in entries:           # duration_sec, not end - start: jobs run side by side share the time
        actual_hours += (e.duration_sec or 0) / 3600
    return {
        "employee_id": employee_id, "date_from": df.isoformat(), "date_to": dt.isoformat(),
        "planned_hours": q2(planned_hours), "actual_hours": q2(actual_hours),
        "variance_hours": q2(actual_hours - planned_hours),
        "absences": absences,
    }


# ── P2-20: print-ready rota and per-person, per-day timesheet (services/rota_export) ──────────
@router.get("/rota")
async def rota(
    date_from: str, date_to: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Everyone's planned shifts and absences, one row per person, for the printed rota. Same rule
    as the planned-shift list (anyone in the shop). At most 62 days."""
    from backend.services import rota_export
    return await rota_export.rota(db, current, date_from, date_to)


@router.get("/timesheet-days")
async def timesheet_days(
    date_from: str, date_to: str, format: str = Query("json", pattern="^(json|csv)$"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Worked time per person per day (print view, or format=csv to download). Your own days always;
    anyone else's with payroll rights, inside the role's payroll scope. A CSV with anyone else's days
    also needs can_export_payroll and is logged as an export. No pay or cost figures."""
    from backend.services import rota_export
    data = await rota_export.timesheet_days(db, current, date_from, date_to)
    if format == "csv":
        others = {x["employee_id"] for x in data["rows"] + data["totals"]} - {current.id}
        if others:
            # Other people's time as a file is a payroll export: its own right (as the labour
            # reports), an activity row and the owner's alert. Your own time needs neither.
            from backend.services.auth import assert_perm
            await assert_perm(db, current, "can_export_payroll")
        body = rota_export.timesheet_csv(data)
        if others:
            from backend.services.whole_export import logged_export
            await logged_export(db, current, action="timesheet.export", entity_type="timesheet",
                                what=f"timesheet {data['date_from']} to {data['date_to']}",
                                counts={"timesheet days": len(data["rows"])})
        name = f"timesheet-{data['date_from']}-to-{data['date_to']}.csv"
        return Response(body, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return data
