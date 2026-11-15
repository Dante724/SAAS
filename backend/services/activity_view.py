"""Reading the activity log: one function for the activity list, the SIEM export and the API.

- Location scope: a viewer whose role is limited to some locations sees those locations' rows,
  plus shop-wide rows (no location: people, roles, settings) only when they made them themselves
  (owner call 2, the switch below).
- Pay: without can_view_pay_in_activity_log the values under a row's pay_keys read
  {"hidden": true}; the row itself is still listed ("pay details hidden"), never dropped.
- Names: one query for every person on the page (actors and approvers), one for API keys, one for
  locations. Keyset paging on (created_at, id), newest first.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime

from sqlalchemy import and_, or_, select

# Owner call 2: does a location-limited viewer see shop-wide rows (role edits, settings) made by
# others? False = only their own.
SCOPED_VIEWERS_SEE_SHOP_WIDE = False

PAY_RIGHT = "can_view_pay_in_activity_log"
HIDDEN = {"hidden": True}


def redact_pay(values, pay_keys) -> object:
    """values with every pay key's value hidden ("*" = all of them)."""
    if not pay_keys or not isinstance(values, dict):
        return values
    if "*" in pay_keys:
        return {k: HIDDEN for k in values}
    return {k: (HIDDEN if k in pay_keys else v) for k, v in values.items()}


def _cursor(created_at, row_id) -> str:
    raw = json.dumps([created_at.isoformat() if created_at else None, row_id])
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str):
    try:
        ts, rid = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return datetime.fromisoformat(ts), str(rid)
    except Exception:  # noqa: BLE001
        from fastapi import HTTPException
        raise HTTPException(422, "That page link is no longer valid. Reload the list.")


async def viewer_locations(db, viewer) -> list | None:
    """The location ids a viewer is limited to, or None for the whole shop."""
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    if not getattr(viewer, "role_id", None) or await is_shop_owner(db, viewer):
        return None
    role = (await db.execute(select(Role).where(Role.id == viewer.role_id))).scalar_one_or_none()
    if role is None or (getattr(role, "location_scope", "all") or "all") != "selected":
        return None
    try:
        return [i for i in json.loads(role.location_ids or "[]") if i]
    except ValueError:
        return []


async def list_activity(db, viewer, *, entity_type=None, entity_id=None, action=None, actor_id=None,
                        source=None, location_id=None, since=None, until=None, q=None, cursor=None,
                        limit: int = 50) -> dict:
    from backend.models import ApiKey, AuditLog, Employee, Location, Organisation
    from backend.services import activity_text
    from backend.services.auth import has_perm

    org_id = viewer.org_id
    can_pay = await has_perm(db, viewer, PAY_RIGHT)
    qy = select(AuditLog).where(AuditLog.org_id == org_id)
    locs = await viewer_locations(db, viewer)
    if locs is not None:
        shop_wide = AuditLog.location_id.is_(None)
        if not SCOPED_VIEWERS_SEE_SHOP_WIDE:
            shop_wide = and_(shop_wide, AuditLog.actor_id == viewer.id)
        qy = qy.where(or_(AuditLog.location_id.in_(locs or [""]), shop_wide))
    if entity_type:     # the curated rows' name ("client") and the automatic rows' table ("clients")
        from backend.db.activity import table_for
        qy = qy.where(AuditLog.entity_type.in_({entity_type, table_for(entity_type) or entity_type}))
    for col, val in ((AuditLog.entity_id, entity_id),
                     (AuditLog.action, action), (AuditLog.actor_id, actor_id),
                     (AuditLog.source, source), (AuditLog.location_id, location_id)):
        if val:
            qy = qy.where(col == val)
    if since:
        qy = qy.where(AuditLog.created_at >= since)
    if until:
        qy = qy.where(AuditLog.created_at < until)
    if q:
        like = f"%{q.strip()[:60]}%"
        qy = qy.where(or_(AuditLog.subject.ilike(like), AuditLog.action.ilike(like)))
    if cursor:
        ts, rid = _decode_cursor(cursor)
        qy = qy.where(or_(AuditLog.created_at < ts, and_(AuditLog.created_at == ts, AuditLog.id < rid)))
    rows = (await db.execute(qy.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                             .limit(limit + 1))).scalars().all()
    more = len(rows) > limit
    rows = rows[:limit]

    people = {i for r in rows for i in (r.actor_id, r.approver_id) if i}
    names = {i: n for i, n in (await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == org_id, Employee.id.in_(sorted(people)))))} if people else {}
    key_ids = {r.api_key_id for r in rows if r.api_key_id}
    key_names = {i: n for i, n in (await db.execute(select(ApiKey.id, ApiKey.name).where(
        ApiKey.org_id == org_id, ApiKey.id.in_(sorted(key_ids)))))} if key_ids else {}
    loc_ids = {r.location_id for r in rows if r.location_id}
    loc_names = {i: n for i, n in (await db.execute(select(Location.id, Location.name).where(
        Location.org_id == org_id, Location.id.in_(sorted(loc_ids)))))} if loc_ids else {}
    currency = (await db.execute(select(Organisation.currency_code).where(
        Organisation.id == org_id))).scalar_one_or_none() if rows else None

    items = []
    for r in rows:
        pay_keys = r.pay_keys or []
        hidden = bool(pay_keys) and not can_pay
        items.append({
            "id": r.id, "action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id,
            "actor_id": r.actor_id,
            "actor": names.get(r.actor_id, "—") if r.actor_id else "system",
            "actor_type": r.actor_type, "api_key_id": r.api_key_id,
            "source": r.source, "source_detail": r.source_detail,
            "location_id": r.location_id, "location": loc_names.get(r.location_id),
            "subject": r.subject,
            "diff": redact_pay(r.diff, pay_keys) if hidden else r.diff,
            "before": redact_pay(r.before, pay_keys) if hidden else r.before,
            "after": redact_pay(r.after, pay_keys) if hidden else r.after,
            "reason": r.reason, "approver_id": r.approver_id,
            "approver": names.get(r.approver_id) if r.approver_id else None,
            "pay_hidden": hidden,
            "summary": activity_text.render(r, names, can_pay, currency, key_names, pay_hidden=hidden),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })
    nxt = _cursor(rows[-1].created_at, rows[-1].id) if more and rows else None
    return {"items": items, "next_cursor": nxt}
