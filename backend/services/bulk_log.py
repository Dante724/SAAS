"""F1: one readable activity-log entry per bulk action (the owner's "log every action" rule).

A bulk run over 40 jobs already leaves 40 row-level change rows (db/activity.py). This adds the
one line a person reads: "Anna archived 38 jobs in one go (2 skipped)", with the ids it changed and
what it skipped and why. It carries the request id of the run like every audit row
(db/activity.fill_audit_context), so the run's own rows are one indexed lookup away
(ix_audit_log_request_id). ``batch_id`` is the Phase 2 bulk-run record (bulk_runs.id), which keeps
the per-job undo values.

The caller commits. Bulk runs write it after the per-job loop, in its own transaction, so it is
written exactly once even when some jobs failed (F5)."""
from collections.abc import Iterable
from typing import Optional

from backend.services.audit import record

MAX_IDS = 500          # the bulk cap; also how many ids one summary row keeps
ACTION = "order.bulk"


async def record_bulk(db, *, org_id: str, actor_id: Optional[str], action: str, done: Iterable[str],
                      skipped: Iterable[dict] = (), value: Optional[str] = None,
                      label: Optional[str] = None, reason: Optional[str] = None,
                      batch_id: Optional[str] = None) -> None:
    """Add the summary row of one bulk run. ``action`` is the bulk action (archive, assign, …),
    ``done`` the ids it changed, ``skipped`` [{"id", "reason"}], ``label`` the readable value
    (the assignee's name, the status name)."""
    done, skipped = [str(i) for i in done], list(skipped)
    await record(db, org_id=org_id, actor_id=actor_id, action=ACTION, entity_type="order", entity_id=None,
                 reason=reason,
                 diff={"action": action, "count": len(done), "ids": done[:MAX_IDS],
                       "skipped_count": len(skipped), "skipped": skipped[:MAX_IDS],
                       "value": value, "label": label, "batch_id": batch_id})
