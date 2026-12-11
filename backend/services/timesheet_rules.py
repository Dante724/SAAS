"""Timesheet rules shared by the time clock screens and the rota/timesheet export (P2-20).

Who may manage other people's time, which calendar day an entry counts on, a date range as a UTC
window on a given clock, and the clock a person's days are counted on. They lived in
routers/timeclock.py; that router imports them from here under its old private names.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Employee, TimeEntry
from backend.services.dates import day_end_utc, day_start_utc, parse_dt, shop_timezone, shop_tzname, utc_to_wall

OT_DAILY_THRESHOLD_H = 8      # hours/day beyond which time is overtime


def udt(value, field: str):
    """Parse a user-supplied ISO datetime (400 on bad input) and normalize any
    timezone-aware value to naive UTC, so comparisons against naive
    now_utc()/stored values don't raise TypeError (500)."""
    dt = parse_dt(value, field)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


async def can_manage(db: AsyncSession, emp: Employee) -> bool:
    """The owner, and roles with payroll rights, can manage timesheets. Someone else with no role
    manages nobody's time (audit F12: no role used to mean "the owner")."""
    from backend.services.auth import is_shop_owner
    if not emp.role_id:
        return await is_shop_owner(db, emp)
    from backend.models import Role
    from backend.services.permissions import role_allows
    role = (await db.execute(select(Role).where(Role.id == emp.role_id))).scalar_one_or_none()
    return role is not None and role_allows(role, "can_manage_payroll")


def shop_day(e: TimeEntry, tz: str | None) -> date:
    """The day an entry counts on: the shop's calendar day it started on, not UTC's (RPT-01)."""
    return utc_to_wall(e.started_at, tz).date()


def window(date_from: str, date_to: str, tz: str | None) -> tuple[datetime, datetime]:
    """A timesheet window as naive UTC [start, end). A date-only value (what the screens send) is a
    whole day on the shop's clock, as in the reports (PR #200); a value with a time is taken as given."""
    start, end = udt(date_from, "date_from"), udt(date_to, "date_to")
    if len(date_from.strip()) == 10:
        start = day_start_utc(start.date(), tz)
    if len(date_to.strip()) == 10:
        end = day_end_utc(end.date(), tz)
    return start, end


async def emp_tz(db: AsyncSession, org_id: str, employee_id: str) -> str:
    """The clock this person's days are counted on: their branch's zone, else the shop's."""
    emp = (await db.execute(select(Employee).where(
        Employee.id == employee_id, Employee.org_id == org_id))).scalar_one_or_none()
    return await shop_timezone(db, emp) if emp else await shop_tzname(db, org_id)
