"""Whole-shop exports (PR E, isolation M4): /api/bulk/{entity} and /api/compliance/gdpr/export-org.

They need "Export all shop data" (can_export_whole_shop), one "confirm it's you" prompt
(services/stepup, owner call E1), keep to the exporter's branches and contacts, write an activity
row, and tell the owner: a bell always (also when the owner exports, owner call E2), plus an email
when someone else did it. No screen calls these routes today.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import Depends
from sqlalchemy import exists, or_, select

from backend.models import Client, Device, Employee, Order
from backend.services import scoping
from backend.services.auth import require_perm
from backend.services.stepup import require_step_up

log = logging.getLogger(__name__)
RIGHT = "can_export_whole_shop"


def gate():
    """[the right, the step-up], as route dependencies (the right first: a role without it gets the
    plain "your role doesn't allow" answer, not a password prompt)."""
    return [Depends(require_perm(RIGHT)), Depends(require_step_up())]


def client_filter(scope: scoping.AccessScope, org_id: str) -> list:
    """Contact scope, and for a branch-limited role the clients with a job at one of its branches
    (clients have no branch of their own)."""
    conds = list(scoping.client_conds(scope))
    if scope.locations is not None:
        conds.append(exists().where(Order.client_id == Client.id, Order.org_id == org_id,
                                    Order.location_id.in_(sorted(scope.locations))))
    return conds


def employee_filter(scope: scoping.AccessScope) -> list:
    return scoping.location_conds(Employee.location_id, scope)


def device_filter(scope: scoping.AccessScope, org_id: str) -> list:
    if scope.full:
        return []
    clients = select(Client.id).where(Client.org_id == org_id, *client_filter(scope, org_id))
    conds = [Device.client_id.in_(clients)]
    if scope.locations is not None:
        conds.append(Device.location_id.in_(sorted(scope.locations)))
    return [or_(*conds)]


async def after_export(db, current, *, what: str, counts: dict, entity_type: str,
                       entity_id: Optional[str] = None, action: str = "export.whole_shop") -> None:
    """Activity row + the owner's bell (in the caller's transaction; the caller commits), then
    `notify_owner_by_email` after the commit. Also used by the client and product list exports
    (F15, F17) with their own `action`."""
    from backend.models import Organisation
    from backend.services import push
    from backend.services.audit import record
    await record(db, org_id=current.org_id, actor_id=current.id, action=action,
                 entity_type=entity_type, entity_id=entity_id, diff={"what": what, "counts": counts})
    owner_id = (await db.execute(select(Organisation.owner_id).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    if owner_id:
        await push.notify(db, org_id=current.org_id, employee_id=owner_id, kind="security.export",
                          title=f"{current.name} exported {_counted(counts)}",
                          body=_sentence(current, counts), commit=False, respect_prefs=False)


def _counted(counts: dict) -> str:
    return ", ".join(f"{n:,} {k}" for k, n in counts.items()) or "shop data"


def _sentence(current, counts: dict) -> str:
    return (f"{current.name} exported {_counted(counts)}. If this wasn't expected, open Settings → Staff "
            "and sign them out.")


async def notify_owner_by_email(db, current, counts: dict) -> None:
    """Best effort, after the commit: the owner's inbox, unless the owner did it (bell only)."""
    from backend.models import Organisation
    try:
        owner = (await db.execute(select(Employee).join(Organisation, Organisation.owner_id == Employee.id)
                                  .where(Organisation.id == current.org_id))).scalar_one_or_none()
        if owner is None or owner.id == current.id or not owner.email:
            return
        from backend.services.notifications import send_direct_email
        await send_direct_email(owner.email, "Teckli: shop data was exported", _sentence(current, counts))
    except Exception:  # noqa: BLE001 — the export happened and is logged; the email is a courtesy
        log.warning("whole-shop export email to the owner failed", exc_info=True)


async def logged_export(db, current, *, action: str, what: str, counts: dict, entity_type: str) -> None:
    """A list export (products, the selected clients): the activity row and the owner's bell,
    committed, then the owner's email. Call it once the rows are built, before sending the file."""
    await after_export(db, current, what=what, counts=counts, entity_type=entity_type, action=action)
    await db.commit()
    await notify_owner_by_email(db, current, counts)
