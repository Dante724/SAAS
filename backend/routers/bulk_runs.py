"""Phase 2 P2-01 / P2-03: the Activity log of bulk runs, the rows of one run, and undo.

Who sees a run: the person who ran it, and anyone who may manage settings (who already reads
the whole activity log). Anyone else gets 404, like another shop's run. Undo needs the same
rights as the run's action (no new rights) and is allowed once, for 24 hours. Each row is
restored only if it still has the value the run gave it and nothing else changed it since (the
activity log, so A→B→A counts); otherwise it is skipped and reported. A run that refunded money
can't be undone.
"""
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import BulkRun, BulkRunRow, Employee, Order, OrderStatus
from backend.services import bulk_runs as _br
from backend.services.auth import get_current_employee, has_perm
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/bulk-runs", tags=["bulk"])

VIEW_ALL = "can_manage_settings"   # the same right as reading the shop's activity log
MONEY_REFUNDED = "Money was refunded"
# A run is saved as "running" before its jobs change, so one that stopped midway (a crash, a
# timeout, a closed tab) still undoes the jobs it changed. Up to 500 jobs finish in well under a
# minute, so a run still "running" after this long has stopped.
STALE_AFTER = timedelta(minutes=10)
NOT_FINISHED_EMPTY = "This change didn't finish and changed nothing"
STILL_RUNNING = "Still running"


def _stopped(run, now) -> bool:
    return run.status == "running" and run.created_at is not None and now - run.created_at >= STALE_AFTER


async def _done_rows(db, run_ids) -> dict:
    """{run id: jobs it changed}, counted from its rows, for runs that never wrote their totals."""
    if not run_ids:
        return {}
    return dict((await db.execute(select(BulkRunRow.run_id, func.count()).where(
        BulkRunRow.run_id.in_(list(run_ids)), BulkRunRow.outcome == "done")
        .group_by(BulkRunRow.run_id))).all())


async def _visible(db, current, run_id: str) -> BulkRun:
    run = (await db.execute(select(BulkRun).where(
        BulkRun.id == run_id, BulkRun.org_id == current.org_id))).scalar_one_or_none()
    if run is None or (run.actor_id != current.id and not await has_perm(db, current, VIEW_ALL)):
        raise HTTPException(404, "Bulk change not found")
    return run


def _undo_block(run, now, done_rows: Optional[int] = None) -> Optional[str]:
    """Why this run can't be undone right now, or None. done_rows: the jobs a run that never
    finished changed (it never wrote its totals)."""
    if run.status == "running" and not done_rows:
        # Nothing changed yet. A run that stopped midway with changed jobs stays undoable.
        return NOT_FINISHED_EMPTY if _stopped(run, now) else STILL_RUNNING
    if (run.preview or {}).get("refund") or (run.preview or {}).get("refunded"):
        return MONEY_REFUNDED      # no undo for money: refunds stay given back
    if not run.undoable:
        return "This kind of change can't be undone"
    if run.undone_at:
        return "Already undone"
    if run.undo_until is None or now > run.undo_until:
        return "Undo is only possible for 24 hours after the change"
    return None


async def _rights_ok(db, current, action: str, cache: dict) -> bool:
    if action not in cache:
        from backend.routers.orders import _assert_bulk_perm
        try:
            await _assert_bulk_perm(db, current, action)
            cache[action] = True
        except HTTPException:
            cache[action] = False
    return cache[action]


def _item(run, names: dict, now, rights: bool, done_rows: Optional[int] = None) -> dict:
    block = _undo_block(run, now, done_rows) or (None if rights else "You don't have the right to do this change")
    count = run.done_count
    title = _br.title(run)
    if run.status == "running":
        count = done_rows or 0
        title = _br.title(run, count) + (" (didn't finish)" if _stopped(run, now) else " (running)")
    return {
        "id": run.id, "kind": run.kind, "entity_type": run.entity_type, "action": run.action,
        "status": run.status,
        "title": title, "value": run.value, "label": run.label, "reason": run.reason,
        "count": count, "skipped_count": run.skipped_count, "total": run.total_count,
        "silent": run.silent, "actor_id": run.actor_id, "actor_name": names.get(run.actor_id),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "undoable": run.undoable,
        "undo_until": run.undo_until.isoformat() if run.undo_until else None,
        "can_undo": block is None, "undo_blocked_reason": block,
        "undone_at": run.undone_at.isoformat() if run.undone_at else None,
        "undone_by_name": names.get(run.undone_by_id), "undo_result": run.undo_result,
    }


async def _names(db, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict((await db.execute(select(Employee.id, Employee.name).where(Employee.id.in_(ids)))).all())


@router.get("")
async def list_runs(
    limit: int = Query(50, ge=1, le=100),
    before: Optional[str] = Query(None, max_length=40, description="created_at of the last run on the page"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The Activity log: one row per bulk run, newest first."""
    q = select(BulkRun).where(BulkRun.org_id == current.org_id)
    if not await has_perm(db, current, VIEW_ALL):
        q = q.where(BulkRun.actor_id == current.id)
    if before:
        from backend.services.dates import parse_dt
        cut = parse_dt(before)
        if cut is None:
            raise HTTPException(422, "That page link is no longer valid. Reload the list.")
        if cut.tzinfo is not None:   # the column is naive UTC
            from datetime import timezone
            cut = cut.astimezone(timezone.utc).replace(tzinfo=None)
        q = q.where(BulkRun.created_at < cut)
    runs = (await db.execute(q.order_by(BulkRun.created_at.desc(), BulkRun.id.desc()).limit(limit + 1))).scalars().all()
    more = len(runs) > limit
    runs = runs[:limit]
    page_end = runs[-1].created_at.isoformat() if more and runs else None
    now, cache = now_utc(), {}
    partial = await _done_rows(db, [r.id for r in runs if r.status == "running"])
    # A run that stopped before changing anything has nothing to show or undo: left out.
    runs = [r for r in runs if not (_stopped(r, now) and not partial.get(r.id))]
    names = await _names(db, [r.actor_id for r in runs] + [r.undone_by_id for r in runs])
    items = [_item(r, names, now, await _rights_ok(db, current, r.action, cache), partial.get(r.id)) for r in runs]
    return {"items": items, "next_before": page_end}


async def _value_labels(db, org_id: str, action: str, values: set) -> dict:
    """Stored values in words: status names, people, priorities, archived or not."""
    values = {v for v in values if v is not None}
    if action == "set_status":
        rows = (await db.execute(select(OrderStatus.key, OrderStatus.name).where(
            OrderStatus.org_id == org_id, OrderStatus.key.in_(values or {""})))).all()
        return {k: n for k, n in rows}
    if action == "assign":
        return await _names(db, values)
    if action == "set_priority":
        from backend.routers.orders import PRIORITY_NAMES
        return {v: PRIORITY_NAMES.get(int(v), v) for v in values if str(v).isdigit()}
    if action in ("archive", "restore"):
        return {"true": "Archived", "false": "Active"}
    return {}


@router.get("/{run_id}")
async def get_run(run_id: str, db: AsyncSession = Depends(get_db),
                  current: Employee = Depends(get_current_employee)):
    """One run with its rows ("show the 38 rows"): each job, its value before and after."""
    run = await _visible(db, current, run_id)
    rows = (await db.execute(select(BulkRunRow).where(BulkRunRow.run_id == run.id)
                             .order_by(BulkRunRow.outcome, BulkRunRow.entity_id))).scalars().all()
    from backend.models import Client
    from backend.services import scoping as _scoping
    orders = {}
    for o, cname in (await db.execute(
            select(Order, Client.name).outerjoin(Client, Client.id == Order.client_id).where(
                Order.org_id == current.org_id, Order.id.in_({r.entity_id for r in rows} or {""})))).all():
        if await _scoping.can_view_order(db, current, o):   # M3: nothing about jobs out of reach
            orders[o.id] = (o.order_number, cname)
    labels = await _value_labels(db, current.org_id, run.action,
                                 {r.old_value for r in rows} | {r.new_value for r in rows})
    if run.action == "assign":
        labels.setdefault(None, "Nobody")
    names = await _names(db, [run.actor_id, run.undone_by_id])
    out = _item(run, names, now_utc(), await _rights_ok(db, current, run.action, {}))
    out["rows"] = [{
        "entity_id": r.entity_id,
        "label": (orders.get(r.entity_id) or (None,))[0] or "Not available",
        "client_name": (orders.get(r.entity_id) or (None, None))[1],
        "old_value": r.old_value if r.entity_id in orders else None,
        "new_value": r.new_value if r.entity_id in orders else None,
        "old_label": labels.get(r.old_value, r.old_value) if r.entity_id in orders else None,
        "new_label": labels.get(r.new_value, r.new_value) if r.entity_id in orders else None,
        "outcome": r.outcome, "reason": r.reason,
        "undo_outcome": r.undo_outcome, "undo_reason": r.undo_reason,
    } for r in rows]
    return out


CHANGED_SINCE = "Changed since the bulk change, so it was left as it is"


@router.post("/{run_id}/undo")
async def undo_run(run_id: str, db: AsyncSession = Depends(get_db),
                   current: Employee = Depends(get_current_employee)):
    """P2-03: put back the value each job had before the run, where it still has the run's value.
    Status, assignee, priority and archive only; within 24 hours; once. No customer messages."""
    from backend.routers import orders as _o
    run = await _visible(db, current, run_id)
    done_rows = (await _done_rows(db, [run.id])).get(run.id) if run.status == "running" else None
    block = _undo_block(run, now_utc(), done_rows)
    if block:
        raise HTTPException(409, block)
    await _o._assert_bulk_perm(db, current, run.action)
    action, run_title = run.action, _br.title(run)
    run_created, run_request = run.created_at, run.request_id
    # Claim the undo: two clicks (or two people) can't both run it.
    res = await db.execute(update(BulkRun).where(
        BulkRun.id == run_id, BulkRun.org_id == current.org_id, BulkRun.undone_at.is_(None))
        .values(undone_at=now_utc(), undone_by_id=current.id).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        await db.rollback()
        raise HTTPException(409, "Already undone")
    await db.commit()
    rows = (await db.execute(select(BulkRunRow).where(
        BulkRunRow.run_id == run_id, BulkRunRow.outcome == "done"))).scalars().all()
    row_ids = {r.entity_id: r.id for r in rows}
    plan = [(r.entity_id, r.old_value, r.new_value) for r in rows]

    restored, skipped = [], []
    since = {"at": run_created, "request_id": run_request}
    try:
        # Undo is a bulk change too: its per-job webhook events are capped like the run's.
        with _br.budgeted():
            await _undo_rows(db, current, action, plan, restored, skipped, since)
    except BaseException:
        # Free the run for another try. Rows already put back no longer have the run's value, so
        # a retry skips them as changed: nothing is undone twice.
        await db.rollback()
        await db.execute(update(BulkRun).where(BulkRun.id == run_id).values(undone_at=None, undone_by_id=None))
        await db.commit()
        raise
    # Each row's outcome, the run's result and one summary line in the activity log.
    reasons = {s["id"]: s["reason"] for s in skipped}
    for oid, rid in row_ids.items():
        await db.execute(update(BulkRunRow).where(BulkRunRow.id == rid).values(
            undo_outcome="skipped" if oid in reasons else "restored",
            undo_reason=(reasons.get(oid) or None) and reasons[oid][:300]))
    n = len(restored)
    msg = f"Restored {n} work order{'' if n == 1 else 's'}"
    groups = _br.by_reason(skipped)
    if skipped:
        msg += f", skipped {len(skipped)} ({groups[0]['reason'].lower()})" if len(groups) == 1 \
            else f", skipped {len(skipped)}"
    if action == "archive" and n:
        msg += ". Payments refunded when they were archived stay refunded"
    result = {"restored": n, "skipped": skipped, "message": msg}
    await db.execute(update(BulkRun).where(BulkRun.id == run_id).values(undo_result=result))
    from backend.services.bulk_log import record_bulk
    await record_bulk(db, org_id=current.org_id, actor_id=current.id, action="undo", done=restored,
                      skipped=skipped, value=action, label=run_title, batch_id=run_id)
    await db.commit()
    return result


async def _changed_since(db, org_id: str, oid: str, action: str, since: dict) -> bool:
    """Did anything but the run itself change this job's field after the run started? Catches a
    job moved on and back again (A→B→A), which the value alone can't show. The activity log has a
    row for every change, stamped with the request that made it (the run's own rows carry the
    run's request id)."""
    from sqlalchemy import or_

    from backend.models import AuditLog
    field = _br.FIELDS.get(action)
    if not field or since.get("at") is None:
        return False
    q = select(AuditLog.before, AuditLog.after, AuditLog.diff).where(
        AuditLog.org_id == org_id, AuditLog.entity_type.in_(("order", "orders")),
        AuditLog.entity_id == oid, AuditLog.created_at >= since["at"])
    if since.get("request_id"):
        q = q.where(or_(AuditLog.request_id.is_(None), AuditLog.request_id != since["request_id"]))
    for before, after, diff in (await db.execute(q)).all():
        if any(field in (part or {}) for part in (before, after, diff) if isinstance(part, dict)):
            return True
    return False


async def _undo_rows(db, current, action: str, plan: list, restored: list, skipped: list,
                     since: Optional[dict] = None) -> None:
    """Put back each job's old value, one job at a time (F5), without customer messages. A job is
    left alone when it no longer has the run's value or was changed since the run (even back
    again), is out of reach, or the change is refused."""
    from backend.routers import orders as _o
    from backend.services import scoping as _scoping
    with _br.silenced(True):
        for oid, old, new in plan:
            async def one(oid=oid, old=old, new=new):
                o = (await db.execute(select(Order).where(
                    Order.id == oid, Order.org_id == current.org_id).with_for_update()
                    .execution_options(populate_existing=True))).scalar_one_or_none()
                if o is None or not await _scoping.can_view_order(db, current, o):
                    raise HTTPException(404, "Order not found")
                if _br.value_of(o, action) != new or (
                        since and await _changed_since(db, current.org_id, oid, action, since)):
                    raise HTTPException(409, CHANGED_SINCE)
                if action == "set_status":
                    if o.archived:
                        raise HTTPException(409, "Archived since the bulk change, so it was left as it is")
                    from sqlalchemy.orm import selectinload
                    o = (await db.execute(select(Order).where(Order.id == oid).options(
                        selectinload(Order.client), selectinload(Order.device), selectinload(Order.assigned_to),
                        selectinload(Order.manager), selectinload(Order.lines)))).scalar_one()
                    await _o._apply_status_change(db, current, o, old, note="Bulk change undone")
                elif action == "assign":
                    await _o._guard_editable(db, o, current)
                    if old:   # still someone a job may be assigned to (not deactivated or unlisted)
                        await _o._assert_listed(db, current.org_id, old, "display_in_assignees", "Assignee")
                    await _o._audit_assignment(db, current, o, "assigned_to_id", o.assigned_to_id, old)
                    o.assigned_to_id = old
                elif action == "set_priority":
                    await _o._guard_editable(db, o, current)
                    await _o._change_priority(db, current, o, int(old or 0))
                elif action == "archive":
                    await _o._restore_order(db, current, oid)
            if await _o._bulk_one(db, current, oid, skipped, one, own_commit=True):
                restored.append(oid)
