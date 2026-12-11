"""P2-20: the rota and the per-person, per-day timesheet, ready to print or download.

rota(...)            everyone's planned shifts and absences in a date range, one row per person.
                     The same rule as the planned-shift list: anyone in the shop may read it. Names
                     only: no pay, no contact details.
timesheet_days(...)  worked time per person per day: planned shift, first in, last out, hours worked,
                     charged to jobs, billable, overtime (past the daily threshold), entries and how
                     many are approved. The timesheet screen's rule: your own days always, anyone
                     else's only with payroll rights and inside your role's payroll scope. No pay or
                     cost figures, so the printout can go on the wall.

A day is counted on each person's clock (their branch's zone, else the shop's), the same as the
timesheet screen; void entries never count.
"""
import csv
import io
from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.spreadsheet import safe_cell
from backend.models import Employee, TimeEntry, WorkSchedule
from backend.services.money import q2

MAX_DAYS = 62
ABSENCE = {"day_off": "Day off", "vacation": "Vacation", "sick": "Sick"}


def parse_range(date_from: str, date_to: str) -> tuple[date, date]:
    try:
        df, dt = date.fromisoformat(str(date_from).strip()), date.fromisoformat(str(date_to).strip())
    except ValueError:
        raise HTTPException(422, "date_from and date_to must be dates (YYYY-MM-DD)")
    if dt < df:
        raise HTTPException(422, "date_to must be on or after date_from")
    if (dt - df).days + 1 > MAX_DAYS:
        raise HTTPException(422, f"Pick at most {MAX_DAYS} days")
    return df, dt


def _hhmm(mins: Optional[int]) -> Optional[str]:
    return None if mins is None else f"{mins // 60:02d}:{mins % 60:02d}"


def _plan(w: WorkSchedule) -> dict:
    shift = w.kind == "shift"
    return {"kind": w.kind, "start": _hhmm(w.start_min) if shift else None, "end": _hhmm(w.end_min) if shift else None,
            "note": w.note, "planned_hours": float(q2(max(0, w.end_min - w.start_min) / 60)) if shift else 0.0}


def plan_text(p: dict) -> str:
    return f"{p['start']}–{p['end']}" if p["kind"] == "shift" else ABSENCE.get(p["kind"], p["kind"].replace("_", " ").title())


async def _schedules(db: AsyncSession, org_id: str, df: date, dt: date, ids=None) -> list[WorkSchedule]:
    q = select(WorkSchedule).where(WorkSchedule.org_id == org_id, WorkSchedule.day >= df, WorkSchedule.day <= dt)
    if ids is not None:
        q = q.where(WorkSchedule.employee_id.in_(ids))
    return list((await db.execute(q.order_by(WorkSchedule.day, WorkSchedule.start_min))).scalars().all())


async def rota(db: AsyncSession, current: Employee, date_from: str, date_to: str) -> dict:
    df, dt = parse_range(date_from, date_to)
    plans = await _schedules(db, current.org_id, df, dt)
    planned_ids = {w.employee_id for w in plans}
    people = (await db.execute(select(Employee).where(Employee.org_id == current.org_id))).scalars().all()
    people = [e for e in people if e.active or e.id in planned_ids]
    rows = {e.id: {"employee_id": e.id, "name": e.name, "days": {}, "planned_hours": 0.0} for e in people}
    for w in plans:
        row = rows.get(w.employee_id)
        if row is None:
            continue
        p = _plan(w)
        row["days"].setdefault(w.day.isoformat(), []).append(p)
        row["planned_hours"] = float(q2(row["planned_hours"] + p["planned_hours"]))
    days = [(df + timedelta(days=i)).isoformat() for i in range((dt - df).days + 1)]
    return {"date_from": df.isoformat(), "date_to": dt.isoformat(), "days": days,
            "people": sorted(rows.values(), key=lambda r: ((r["name"] or "").lower(), r["employee_id"]))}


async def _visible_people(db: AsyncSession, current: Employee) -> Optional[set]:
    """Whose time the caller may read: None for everyone in the shop, else a set of ids."""
    from backend.services.timesheet_rules import can_manage
    if not await can_manage(db, current):
        return {current.id}
    from backend.services.payroll_views import payroll_scope_ids
    ids = await payroll_scope_ids(db, current)
    return None if ids is None else set(ids) | {current.id}


async def timesheet_days(db: AsyncSession, current: Employee, date_from: str, date_to: str) -> dict:
    from backend.services.dates import utc_to_wall
    from backend.services.timesheet_rules import OT_DAILY_THRESHOLD_H
    from backend.services.timesheet_rules import emp_tz as _emp_tz
    from backend.services.timesheet_rules import shop_day as _shop_day
    from backend.services.timesheet_rules import window as _window
    df, dt = parse_range(date_from, date_to)
    ids = await _visible_people(db, current)
    q = select(Employee).where(Employee.org_id == current.org_id)
    if ids is not None:
        q = q.where(Employee.id.in_(ids))
    people = {e.id: e for e in (await db.execute(q)).scalars().all()}
    plans: dict = {}
    for w in await _schedules(db, current.org_id, df, dt, list(people)):
        plans.setdefault((w.employee_id, w.day), []).append(_plan(w))

    zones = {}
    for eid in people:
        zones[eid] = await _emp_tz(db, current.org_id, eid)
    days: dict = {}
    for eid in people:
        start, end = _window(df.isoformat(), dt.isoformat(), zones[eid])
        entries = (await db.execute(select(TimeEntry).where(
            TimeEntry.org_id == current.org_id, TimeEntry.employee_id == eid, TimeEntry.state != "void",
            TimeEntry.started_at >= start, TimeEntry.started_at < end).order_by(TimeEntry.started_at))).scalars().all()
        for e in entries:
            days.setdefault((eid, _shop_day(e, zones[eid])), []).append(e)

    rows = []
    for key in sorted(set(days) | set(plans), key=lambda k: ((people[k[0]].name or "").lower(), k[0], k[1])):
        eid, day = key
        tz, es, ps = zones[eid], days.get(key, []), plans.get(key, [])
        secs = sum(e.duration_sec or 0 for e in es)
        worked = secs / 3600
        ends = [e.ended_at for e in es if e.ended_at]
        rows.append({
            "employee_id": eid, "employee_name": people[eid].name, "date": day.isoformat(),
            "planned": ", ".join(plan_text(p) for p in ps) or None,
            "planned_hours": float(q2(sum(p["planned_hours"] for p in ps))),
            "first_in": utc_to_wall(es[0].started_at, tz).strftime("%H:%M") if es else None,
            "last_out": utc_to_wall(max(ends), tz).strftime("%H:%M") if ends and len(ends) == len(es) else None,
            "worked_hours": float(q2(worked)),
            "job_hours": float(q2(sum(e.duration_sec or 0 for e in es if e.order_id) / 3600)),
            "billable_hours": float(q2(sum(e.duration_sec or 0 for e in es if e.billable) / 3600)),
            "overtime_hours": float(q2(max(0.0, worked - OT_DAILY_THRESHOLD_H))),
            "entries": len(es), "approved": sum(1 for e in es if e.state == "approved"),
            "running": any(e.state == "running" for e in es),
        })
    totals: dict = {}
    for r in rows:
        t = totals.setdefault(r["employee_id"], {"employee_id": r["employee_id"], "employee_name": r["employee_name"],
                                                 "planned_hours": 0.0, "worked_hours": 0.0, "billable_hours": 0.0,
                                                 "overtime_hours": 0.0, "days_worked": 0})
        for k in ("planned_hours", "worked_hours", "billable_hours", "overtime_hours"):
            t[k] = float(q2(t[k] + r[k]))
        t["days_worked"] += 1 if r["entries"] else 0
    return {"date_from": df.isoformat(), "date_to": dt.isoformat(), "rows": rows, "totals": list(totals.values())}


CSV_HEADER = ["Employee", "Date", "Planned", "First in", "Last out", "Hours worked", "On jobs", "Billable",
              "Overtime", "Entries", "Approved"]


def timesheet_csv(data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_HEADER)
    for r in data["rows"]:
        w.writerow([safe_cell(r["employee_name"] or ""), r["date"], safe_cell(r["planned"] or ""),
                    r["first_in"] or "", r["last_out"] or "", r["worked_hours"], r["job_hours"],
                    r["billable_hours"], r["overtime_hours"], r["entries"], r["approved"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")
