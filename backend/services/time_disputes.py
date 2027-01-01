"""A dispute's way from the person to whoever can put it right, and back: the managers who may see
that person's time get a bell that opens the day in question, and the person hears it is settled."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Employee, TimeEntry
from backend.services import push
from backend.services.auth import has_perm
from backend.services.dates import utc_to_wall
from backend.services.payroll_views import in_scope, payroll_scope_ids
from backend.services.timesheet_rules import emp_tz

KIND = "timesheet.dispute"


async def _day(db: AsyncSession, e: TimeEntry):
    return utc_to_wall(e.started_at, await emp_tz(db, e.org_id, e.employee_id)).date()


def _said(day) -> str:
    return f"{day:%b} {day.day}"


async def tell_managers(db: AsyncSession, e: TimeEntry, by: Employee) -> int:
    """How many were told. Never the person whose hours they are, nor whoever sent it. The caller commits."""
    day = await _day(db, e)
    person = await db.get(Employee, e.employee_id)
    staff = (await db.execute(select(Employee).where(
        Employee.org_id == e.org_id, Employee.active == True))).scalars().all()  # noqa: E712
    told = 0
    for m in staff:
        if m.id in (by.id, e.employee_id) or not await has_perm(db, m, "can_manage_payroll"):
            continue
        if not in_scope(await payroll_scope_ids(db, m), e.employee_id):
            continue
        if await push.notify(db, org_id=e.org_id, employee_id=m.id, kind=KIND,
                             title=f"{person.name if person else 'Someone'} disputes their hours on {_said(day)}"[:160],
                             body=(e.dispute_note or "No note was added.")[:500],
                             deep_link=f"/timesheets?employee={e.employee_id}&on={day.isoformat()}", commit=False):
            told += 1
    return told


async def tell_settled(db: AsyncSession, e: TimeEntry, by: Employee) -> None:
    """The caller commits."""
    if by.id == e.employee_id:
        return
    mins = round((e.duration_sec or 0) / 60)
    if e.state == "void":
        now = "voided the entry"
    elif e.ended_at is None:                       # still running: its hours aren't known yet
        now = "settled it"
    else:
        now = f"settled it. The entry is {mins // 60}h {mins % 60}m"
    await push.notify(db, org_id=e.org_id, employee_id=e.employee_id, kind=KIND,
                      title=f"Your dispute for {_said(await _day(db, e))} is settled",
                      body=f"{by.name} {now}.",
                      deep_link="/my-work", commit=False)
