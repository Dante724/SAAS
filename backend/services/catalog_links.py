"""Where a catalog item (part/service) is used: job kits, and for a service also membership plans,
upcoming appointments, and the checklists and custom fields that suggest it. Powers delete guards and
'where used' so deleting a product/service can't silently orphan one of them. (144co; 144df: the
legacy JSON JobKit was retired — bundles are the one job-kit engine now.)"""
from sqlalchemy import func, or_, select

from backend.models import (
    Appointment, Bundle, BundleComponent, ChecklistTemplate, ChecklistTemplateItem, CustomField,
    Membership, MembershipPlan, MembershipPlanItem, WorkOrderType,
)


async def bundles_using(db, org_id, ref_type, ref_id):
    rows = (await db.execute(
        select(Bundle).join(BundleComponent, BundleComponent.bundle_id == Bundle.id)
        .where(Bundle.org_id == org_id, Bundle.active == True,  # noqa: E712
               BundleComponent.ref_type == ref_type, BundleComponent.ref_id == ref_id)
    )).scalars().unique().all()
    return [{"id": b.id, "name": b.name, "where": "job kit"} for b in rows]


async def _service_usage(db, org_id, sid) -> list:
    from backend.services.booking_slots import BUSY_STATUSES
    from backend.services.dates import local_now, shop_tzname
    from backend.services.memberships import LIVE
    out = []

    async def add(where, q):
        out.extend({"id": i, "name": n, "where": where} for i, n in (await db.execute(q.distinct())).all())

    # plan items replaced after use are kept with sort_order < 0; a plan that is off still counts
    # while it has members
    await add("membership plan", select(MembershipPlan.id, MembershipPlan.name)
              .join(MembershipPlanItem, MembershipPlanItem.plan_id == MembershipPlan.id)
              .where(MembershipPlan.org_id == org_id, MembershipPlanItem.service_id == sid,
                     MembershipPlanItem.sort_order >= 0,
                     or_(MembershipPlan.active == True,  # noqa: E712
                         MembershipPlan.id.in_(select(Membership.plan_id).where(
                             Membership.org_id == org_id, Membership.status.in_(LIVE))))))
    await add("checklist", select(ChecklistTemplate.id, ChecklistTemplate.name)
              .join(ChecklistTemplateItem, ChecklistTemplateItem.template_id == ChecklistTemplate.id)
              .where(ChecklistTemplate.org_id == org_id, ChecklistTemplate.active == True,  # noqa: E712
                     ChecklistTemplateItem.upsell_ref_id == sid))
    await add("custom field", select(CustomField.id, CustomField.field_label)
              .outerjoin(WorkOrderType, WorkOrderType.id == CustomField.type_id)
              .where(CustomField.org_id == org_id, CustomField.upsell_ref_id == sid,
                     or_(CustomField.type_id.is_(None), WorkOrderType.active == True)))  # noqa: E712
    n = (await db.execute(select(func.count()).select_from(Appointment).where(
        Appointment.org_id == org_id, Appointment.service_id == sid, Appointment.status.in_(BUSY_STATUSES),
        Appointment.scheduled_for >= local_now(await shop_tzname(db, org_id))))).scalar() or 0
    if n:
        out.append({"id": None, "name": f"{n} upcoming", "where": "appointment", "count": n})
    return out


async def catalog_usage(db, org_id, ref_type, ref_id):
    """Everything live that uses this part/service, as {id, name, where}. Empty = safe to delete."""
    out = await bundles_using(db, org_id, ref_type, ref_id)
    if ref_type == "service":
        out += await _service_usage(db, org_id, ref_id)
    return out


def usage_sentence(used: list) -> str:
    """'2 job kits (A, B), 1 membership plan (Gold) and 3 upcoming appointments'."""
    groups: dict = {}
    for u in used:
        groups.setdefault(u["where"], []).append(u)
    bits = []
    for where, rows in groups.items():
        if where == "appointment":
            n = rows[0]["count"]
            bits.append(f"{n} upcoming appointment{'s' if n != 1 else ''}")
            continue
        names = ", ".join(u["name"] for u in rows[:5]) + (", …" if len(rows) > 5 else "")
        bits.append(f"{len(rows)} {where}{'s' if len(rows) != 1 else ''} ({names})")
    return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]
