"""Telling a shop, once, that its new jobs are about to need a customer."""
from sqlalchemy import select

from backend.models import Employee, Organisation, StaffNotification

KIND = "forms.customer_rule"


async def send_notices(db) -> int:
    from backend.services.auth import has_perm
    from backend.services.dates import now_utc
    from backend.services.push import notify
    today = now_utc().date()
    told = set((await db.execute(select(StaffNotification.org_id).where(StaffNotification.kind == KIND)
                                 .distinct().execution_options(skip_tenant_filter=True))).scalars())
    n = 0
    for org_id, day in (await db.execute(select(Organisation.id, Organisation.customer_rule_from).where(
            Organisation.customer_rule_from > today))).all():
        if org_id in told:
            continue
        for e in (await db.execute(select(Employee).where(Employee.org_id == org_id, Employee.active == True)  # noqa: E712
                                   .execution_options(skip_tenant_filter=True))).scalars().all():
            if not await has_perm(db, e, "can_manage_settings"):
                continue
            if await notify(db, org_id=org_id, employee_id=e.id, kind=KIND, commit=False, respect_prefs=False,
                            title=f"From {day.day} {day:%B}, new jobs need a customer",
                            body="To keep it optional for a job type, open Settings > Forms and set Customer to optional.",
                            deep_link="/settings?section=forms"):
                n += 1
        await db.commit()
    return n
