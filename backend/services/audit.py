"""B2 — audit trail. A single helper to record who did what to which entity,
with an optional field-level diff. Best-effort: a failure to write the audit row never breaks the
business action, and never hides the caller's own errors either (audit NTF-07).

Since the security fix wave (PR L) every change is also recorded automatically (db/activity.py).
An explicit record here is the curated, business-level description of a change: it ABSORBS the
automatic change of the same row made in the same transaction, so there is one row with the
explicit action and diff plus the automatic before/after. The who/where columns (source, IP, API
key, ...) are filled on every row (db/activity.fill_audit_context)."""
import logging
from typing import Optional

from backend.models import AuditLog

log = logging.getLogger("tekly.audit")


async def record(db, *, org_id: str, actor_id: Optional[str], action: str,
                 entity_type: str, entity_id: Optional[str] = None,
                 diff: Optional[dict] = None, reason: Optional[str] = None,
                 approver_id: Optional[str] = None, pay: bool = False) -> None:
    """Append an audit entry. Caller commits (we only add+flush) so the audit row shares the
    business transaction and is rolled back if that fails.

    The caller's pending rows are flushed first, outside any guard: their errors are the caller's
    and propagate (a constraint error swallowed here used to resurface later as a confusing
    PendingRollbackError). The audit row itself is written in a savepoint, so if only it fails
    (e.g. the tenant guard refuses it) it is rolled back alone, logged, and the caller carries on
    with a usable session; the automatic change it would have absorbed is then logged on its own.

    `reason` and `approver_id` (a manager's PIN approval) go to their own columns; `pay=True`
    marks the whole row as pay, hidden from viewers without can_view_pay_in_activity_log (rows
    whose action starts with payroll./wage/commission are pay anyway)."""
    from backend.db import activity
    await db.flush()
    session = db.sync_session
    # run_sync: the claim may look up the row's location (a query on the sync session)
    claimed = await db.run_sync(lambda s: activity.claim(s, entity_type, entity_id))
    if activity.policy.has_form_values(diff):      # a curated diff never carries an unlock code
        codes = activity.code_keys_from((await db.execute(activity.code_keys_q({org_id}))).all())
        diff = activity.policy.mask_codes(diff, codes.get(org_id, frozenset()))
    try:
        async with db.begin_nested():
            row = AuditLog(org_id=org_id, actor_id=actor_id, action=action,
                           entity_type=entity_type, entity_id=entity_id, diff=diff,
                           reason=(reason or None) and reason[:500], approver_id=approver_id)
            if claimed:
                row.before, row.after = claimed["before"], claimed["after"]
                row.location_id, row.subject = claimed["location_id"], claimed["subject"]
                row.pay_keys = claimed["pay_keys"]
            pay_keys = set(row.pay_keys or ())
            table = activity.table_for(entity_type)
            if table:      # a curated diff can carry pay too ({"wage_value": [old, new]})
                pay_keys |= set(activity.policy.pay_keys_for(table, set(diff or ())))
            if pay or "*" in pay_keys:
                pay_keys = {"*"}
            row.pay_keys = sorted(pay_keys) or None
            db.add(row)
    except Exception:  # noqa: BLE001 — auditing never breaks the business action
        activity.unclaim(session, claimed, entity_type, entity_id)
        log.exception("audit row not written (org=%s action=%s %s %s)", org_id, action, entity_type, entity_id)


def diff_fields(before: dict, after: dict, keys: list[str]) -> dict:
    """Return {key: [old, new]} for keys whose value changed."""
    out = {}
    for k in keys:
        b, a = before.get(k), after.get(k)
        if b != a:
            out[k] = [b, a]
    return out
