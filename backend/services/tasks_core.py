"""Tasks: the one place a task is created, changed, completed, deleted, restored or commented on.

The staff screens (routers/tasks.py), the public API (routers/v2_tasks.py) and the task webhooks
all go through these functions, so every caller gets the same checks, the same feed lines, the same
alerts, the same commission and the same webhook events, each exactly once.

`actor` is the person doing it: the signed-in employee, or for an API key the employee who made the
key (a key acts as its creator, services/apikeys.KeyActor). The checks are theirs: assigning work to
someone else needs can_assign_staff, changing a task needs to be its creator, an assignee or a
manager, and what they may see follows services/task_visibility.

Webhooks (services/webhooks.emit_event, written to the outbox in the same transaction):
  task.created         a task was made (screen, API, Tekly Go part request, automation)
  task.assigned        people were put on a task (`assigned_ids` lists the newcomers)
  task.status_changed  the status moved (`previous_status` says from what)
  task.completed       the task was marked done
  task.overdue         sent by the overdue sweep (services/task_alerts), once per overdue spell
"""
import logging
from datetime import datetime, timezone
from typing import Optional, Union

from fastapi import HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    TASK_CLOSED,
    TASK_STATUSES,
    Client,
    Employee,
    Order,
    Task,
    normalise_task_priority,
)
import uuid as _uuid

from backend.services.auth import has_perm
from backend.services.dates import now_utc, parse_date, parse_dt, range_edge, shop_tzname, wall_to_utc
from backend.services import task_recurrence as recur
from backend.services.task_doc import coerce_doc, doc_to_text
from backend.services.task_visibility import visibility_conds

log = logging.getLogger("tekly.tasks")

STATUSES = list(TASK_STATUSES)   # todo|in_progress|done|cancelled


# ── shapes ───────────────────────────────────────────────────────────────────
class TaskIn(BaseModel):
    title: str
    description: Optional[str] = None
    description_doc: Optional[dict] = None   # canonical rich text (ProseMirror JSON); shadow -> description
    assigned_to_id: Optional[str] = None
    assignee_ids: Optional[list[str]] = None   # 144ex: multiple technicians
    priority: Union[int, str] = 0              # 0-3, or the legacy normal/high/urgent
    due_at: Optional[str] = None
    order_id: Optional[str] = None
    client_id: Optional[str] = None
    lead_id: Optional[str] = None
    location_id: Optional[str] = None
    parent_task_id: Optional[str] = None
    require_checklist_done: Optional[bool] = None   # per-task gate override (null = inherit org default)
    recurrence: Optional[dict] = None   # {freq, interval} — makes this a repeating series (needs a due date)

    @field_validator("priority", mode="before")
    @classmethod
    def _priority(cls, v):
        return normalise_task_priority(v)


class TaskPatch(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    description_doc: Optional[dict] = None   # sending it (even null) sets/clears the rich doc
    status: Optional[str] = None
    priority: Optional[Union[int, str]] = None   # 0-3, or the legacy normal/high/urgent
    assigned_to_id: Optional[str] = None
    assignee_ids: Optional[list[str]] = None   # 144ex: full technician set (replaces existing)
    due_at: Optional[str] = None
    client_id: Optional[str] = None
    order_id: Optional[str] = None
    location_id: Optional[str] = None   # move the task to a location (empty string unlinks); scoped by role
    require_checklist_done: Optional[bool] = None   # per-task gate override (null = inherit org default)
    recurrence: Optional[dict] = None       # set/replace the repeat rule; null clears it (stops repeating)
    recurrence_scope: Optional[str] = None  # this | this_and_following (default) — which occurrences a rule change touches

    @field_validator("priority", mode="before")
    @classmethod
    def _priority(cls, v):
        return None if v is None else normalise_task_priority(v)


def ser(t: Task, names: dict | None = None) -> dict:
    names = names or {}
    overdue = bool(t.due_at and not t.completed_at and t.status not in TASK_CLOSED
                   and t.due_at < now_utc())
    return {
        "id": t.id, "title": t.title, "description": t.description,
        "description_doc": t.description_doc,
        "recurrence": t.recurrence_rule,
        "recurrence_series_id": t.recurrence_series_id,
        "status": t.status,
        "priority": normalise_task_priority(t.priority),
        "assigned_to_id": t.assigned_to_id, "assignee_name": names.get(t.assigned_to_id),
        "assignee_ids": list(t.assignee_ids or []),
        "assignee_names": [names.get(i) for i in (t.assignee_ids or []) if names.get(i)],
        "created_by_id": t.created_by_id, "author_name": names.get(t.created_by_id),
        "order_id": t.order_id, "client_id": t.client_id, "lead_id": t.lead_id,
        "location_id": t.location_id, "parent_task_id": t.parent_task_id,
        "due_at": t.due_at.isoformat() if t.due_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "completed_on_time": t.completed_on_time,
        "overdue": overdue,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "archived_at": t.archived_at.isoformat() if t.archived_at else None,
        "source": t.source or "manual", "source_ref": t.source_ref,
    }


async def names(db: AsyncSession, org_id: str) -> dict:
    return {e.id: e.name for e in (await db.execute(select(Employee).where(
        Employee.org_id == org_id))).scalars().all()}


async def checklist_counts(db: AsyncSession, task_ids) -> dict:
    """task id → {"done": n, "total": m} for the tasks that have checklist items, in one grouped
    query. Tasks with no items are absent (the serializer shows null, not 0/0, so the UI can tell
    "no checklist" from "nothing ticked yet")."""
    from backend.models import TaskChecklistItem
    ids = [i for i in task_ids if i]
    if not ids:
        return {}
    rows = (await db.execute(
        select(TaskChecklistItem.task_id,
               func.count().label("total"),
               func.sum(case((TaskChecklistItem.done.is_(True), 1), else_=0)).label("done"))
        .where(TaskChecklistItem.task_id.in_(ids))
        .group_by(TaskChecklistItem.task_id))).all()
    return {tid: {"done": int(done or 0), "total": int(total)} for tid, total, done in rows}


async def items(db: AsyncSession, current: Employee, rows) -> list[dict]:
    """List items for `rows` with names, job numbers and client names batch-loaded (a few queries
    whatever the row count). The one shape GET /api/tasks, GET /api/tasks/{id} and My day return.
    A job the viewer can't open shows neither its number nor its client (see linked_orders)."""
    who = await names(db, current.org_id)
    jobs = await linked_orders(db, current, [t.order_id for t in rows])
    clients = await client_names(db, current.org_id, rows, jobs)
    counts = await checklist_counts(db, [t.id for t in rows])
    return [{**ser(t, who), "order_number": (jobs.get(t.order_id) or (None,))[0],
             "client_name": clients.get(t.id), "checklist": counts.get(t.id)} for t in rows]


async def shown(db: AsyncSession, current: Employee, t: Task) -> dict:
    """The shape a write answers with: the task, its people's names and its job number."""
    return {**ser(t, await names(db, current.org_id)),
            "order_number": await order_number(db, current, t.order_id),
            "checklist": (await checklist_counts(db, [t.id])).get(t.id)}


def shown_client(t: Task, jobs: dict):
    """The client id a task row names: its own, else its job's. None when the task is linked to a
    job the viewer can't open — a task on a hidden job names nobody (its client usually IS the
    job's client: Go's part request copies it)."""
    if t.order_id and t.order_id not in jobs:
        return None
    return t.client_id or (jobs.get(t.order_id) or (None, None))[1]


async def client_names(db: AsyncSession, org_id: str, rows, jobs: dict) -> dict:
    """task id → client name: the task's own client, else the linked job's client (`jobs` is
    linked_orders' answer, so only for jobs the viewer can open)."""
    cids = {c for c in (shown_client(t, jobs) for t in rows) if c}
    found = dict((await db.execute(select(Client.id, Client.name).where(
        Client.id.in_(cids), Client.org_id == org_id))).all()) if cids else {}
    return {t.id: found.get(shown_client(t, jobs)) for t in rows}


async def visible_jobs(db: AsyncSession, current: Employee, q):
    """`q` (a select over Order) narrowed to this shop's jobs the caller may open: the record
    scope GET /api/orders/{id} enforces (scoping.can_view_order / scope_orders)."""
    from backend.services import scoping
    return scoping.scope_orders(q.where(Order.org_id == current.org_id),
                                await scoping.role_for(db, current), current)


async def linked_orders(db: AsyncSession, current: Employee, order_ids) -> dict:
    """J4 — order id → (job number, client id) for linked jobs the caller may open: this shop's
    jobs only (a bad link never shows another shop's job), within the caller's record scope (a
    task a manager linked to someone else's job doesn't show a scoped technician that job)."""
    ids = {i for i in order_ids if i}
    if not ids:
        return {}
    q = await visible_jobs(db, current, select(Order.id, Order.order_number, Order.client_id)
                           .where(Order.id.in_(ids)))
    return {i: (n, c) for i, n, c in (await db.execute(q)).all()}


async def order_number(db: AsyncSession, current: Employee, order_id) -> Optional[str]:
    return ((await linked_orders(db, current, [order_id])).get(order_id) or (None,))[0]


async def check_location(db: AsyncSession, current: Employee, location_id: Optional[str]) -> None:
    """A task may be tied only to a location the caller's role includes (reuses scoping.may_use_location).
    No location is always fine (shop-wide). This is the write-side of the location visibility filter."""
    if not location_id:
        return
    from backend.services import scoping
    role = await scoping.role_for(db, current)
    if not scoping.may_use_location(role, location_id):
        raise HTTPException(403, "Your role doesn't include this location. Pick one of your locations.")


async def check_order_link(db: AsyncSession, current: Employee, order_id: str) -> None:
    """A job id sent by the caller (the job picker): 404 unless it is one of this shop's jobs the
    caller may open. Out of scope reads exactly like unknown, so the answer never confirms that
    someone else's job exists. Server-side automation links jobs itself and doesn't come here."""
    from backend.services.owned import problem
    found = (await db.execute(await visible_jobs(db, current, select(Order.id).where(
        Order.id == order_id)))).scalar_one_or_none()
    if found is None:
        raise problem(404, "That work order doesn't exist any more. Pick another.",
                      f"No work order with id {order_id!r} in this shop")


# ── due dates ────────────────────────────────────────────────────────────────
async def shop_tz(db: AsyncSession, org_id: str) -> str:
    """The clock a task's day is counted on: the shop's zone, the same rule the reports use for a
    date-only day (dates.shop_tzname with no branch filter; UTC for a new shop with no country, and when
    unset or unknown)."""
    return await shop_tzname(db, org_id)


async def parse_due(db: AsyncSession, current: Employee, value) -> Optional[datetime]:
    """due_at from a request, as the naive UTC instant tasks store (docs/ADR-tz-timestamps.md).

    - a date alone (YYYY-MM-DD): the end of that shop day (23:59:59 shop time, dates.range_edge,
      as the reports read a "To" date);
    - a datetime with an offset ("…Z", "+05:30"): that instant;
    - a datetime without an offset: **shop wall time** (what a datetime-local field, and every Go
      build before the shop-clock fix, sends), converted with that day's offset.
    Empty clears it; anything else is a 400."""
    if not value:
        return None
    v = str(value).strip()
    tz = await shop_tz(db, current.org_id)
    if len(v) == 10:
        parse_date(v, "due_at")   # a clean 400 for a malformed date
        return range_edge(v, tz, end=True)
    dt = parse_dt(v, "due_at")
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return wall_to_utc(dt, tz)


def set_due(t: Task, new_due: Optional[datetime]) -> bool:
    """Change the due time. The overdue alert re-arms only when the task is no longer overdue:
    the due time is cleared, or moves later AND into the future (OVD-4). Moving it to a time that
    has already passed keeps the earlier alert, so nobody is pinged again for the same lateness.
    Returns True when the caller must also forget who was told (task_alerts.rearm)."""
    rearm = new_due is None or (new_due > now_utc() and (t.due_at is None or new_due > t.due_at))
    if rearm:
        t.overdue_alerted_at = None
    t.due_at = new_due
    return rearm


# ── pushes collected during a request ────────────────────────────────────────
def pushes(db: AsyncSession) -> list:
    """Pushes collected during this request (push.notify(deferred=…)); sent by send_pushes only
    after the request's final commit, so a push never commits half a request and the blocking
    web-push call never runs inside it."""
    return db.info.setdefault("task_pushes", [])


async def send_pushes(db: AsyncSession) -> None:
    found = db.info.pop("task_pushes", [])
    if found:
        from backend.services.push import dispatch_deferred
        await dispatch_deferred(db, found)


# ── who may do what ──────────────────────────────────────────────────────────
def involves(t: Task, emp_id: str) -> bool:
    return emp_id in (t.assigned_to_id, t.created_by_id) or emp_id in (t.assignee_ids or [])


async def check_assign(db: AsyncSession, current: Employee, people: list) -> None:
    """Giving work to someone else needs can_assign_staff; anyone may take a task themselves."""
    if any(p and p != current.id for p in people) and not await has_perm(db, current, "can_assign_staff"):
        raise HTTPException(403, "Your role can't assign tasks to other people. Assign it to yourself.")


def is_self_claim(t: Task, data, current: Employee) -> bool:
    """Anyone may pick up an unassigned task (the shop's pool): a PATCH that only makes the caller
    its assignee, optionally with a status, needs no other right. Everything else still goes
    through check_may_change."""
    from backend.services.notification_rules import task_people
    if task_people(t) or t.archived_at is not None:
        return False
    sent = data.model_dump(exclude_unset=True)
    if not sent or set(sent) - {"assigned_to_id", "assignee_ids", "status"}:
        return False
    if "assigned_to_id" in sent and sent["assigned_to_id"] != current.id:
        return False
    if "assignee_ids" in sent and set(sent["assignee_ids"] or []) != {current.id}:
        return False
    return "assigned_to_id" in sent or "assignee_ids" in sent


async def check_may_change(db: AsyncSession, current: Employee, t: Task) -> None:
    """Edit, complete or delete: the creator, an assignee, or someone who assigns work."""
    if not involves(t, current.id) and not await has_perm(db, current, "can_assign_staff"):
        raise HTTPException(403, "Only the person who made this task, its assignees or a manager can change it.")


# ── completion gate (checklist) ────────────────────────────────────────────────────────────────
async def _org_checklist_gate_default(db: AsyncSession, org_id: str) -> bool:
    from backend.models import Organisation
    val = (await db.execute(select(Organisation.require_checklist_done_default)
                            .where(Organisation.id == org_id))).scalar_one_or_none()
    return bool(val)


async def checklist_blocks_done(db: AsyncSession, t: Task) -> bool:
    """True when moving this task to Done must be refused: the gate is on (per-task override, else the
    org default) and at least one checklist item is still unticked."""
    from backend.models import TaskChecklistItem
    gate = t.require_checklist_done
    if gate is None:
        gate = await _org_checklist_gate_default(db, t.org_id)
    if not gate:
        return False
    unticked = (await db.execute(select(func.count()).select_from(TaskChecklistItem).where(
        TaskChecklistItem.task_id == t.id, TaskChecklistItem.done.is_(False)))).scalar_one()
    return unticked > 0


# ── recurrence: spawn the next occurrence ────────────────────────────────────────────────────────
async def spawn_next_occurrence(db: AsyncSession, current: Employee, t: Task, *,
                                from_due: Optional[datetime], rule: dict) -> Task:
    """Create the series' next occurrence: a fresh todo whose due date is anchored to `from_due`
    (the scheduled date, never completed_at, so the series doesn't drift). It carries the title,
    rich description, priority, assignees, links and the rule, and copies the checklist reset to
    unticked. The caller commits. The caller must first hand off the rule (clear it on `t`) so a
    repeated completion spawns nothing."""
    from backend.models import TaskChecklistItem
    nd = recur.next_due(from_due, rule)
    n = Task(org_id=t.org_id, title=t.title, description=t.description,
             description_doc=t.description_doc, assigned_to_id=t.assigned_to_id,
             assignee_ids=list(t.assignee_ids or []), created_by_id=t.created_by_id,
             order_id=t.order_id, client_id=t.client_id, lead_id=t.lead_id,
             location_id=t.location_id, parent_task_id=t.parent_task_id,
             priority=t.priority, require_checklist_done=t.require_checklist_done,
             recurrence_rule=rule, recurrence_series_id=t.recurrence_series_id,
             due_at=nd, status="todo", source=t.source)
    db.add(n)
    await db.flush()
    src = (await db.execute(select(TaskChecklistItem).where(
        TaskChecklistItem.task_id == t.id, TaskChecklistItem.org_id == t.org_id)
        .order_by(TaskChecklistItem.sort_order, TaskChecklistItem.created_at,
                  TaskChecklistItem.id))).scalars().all()
    for it in src:
        db.add(TaskChecklistItem(org_id=t.org_id, task_id=n.id, text=it.text, sort_order=it.sort_order))
    await feed(db, current, n, "Repeating task created")
    await notify(db, current, n, "assigned", recipients=list(n.assignee_ids or []))
    await emit_created(db, n)
    return n


# ── Tasks upgrade: the three new, sensitive abilities (all OPT_IN → off until granted) ─────────
# Tasks themselves stay open to the creator/assignee/manager rule above; these gate the new
# repeating-task setup, deleting someone else's comment, and flipping a note to customer-visible.
async def may_edit_recurrence(db: AsyncSession, current: Employee) -> bool:
    return await has_perm(db, current, "can_edit_task_recurrence")


async def may_delete_others_comments(db: AsyncSession, current: Employee) -> bool:
    return await has_perm(db, current, "can_delete_others_comments")


async def may_make_customer_visible(db: AsyncSession, current: Employee) -> bool:
    return await has_perm(db, current, "can_make_task_comment_customer_visible")


async def load(db: AsyncSession, current: Employee, task_id: str) -> Task:
    """This shop's task, if the caller may see it (task_visibility); 404 otherwise, never 403,
    so a hidden task's existence isn't revealed."""
    t = (await db.execute(select(Task).where(
        Task.id == task_id, Task.org_id == current.org_id,
        *await visibility_conds(db, current)))).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Task not found")
    return t


# ── side effects ─────────────────────────────────────────────────────────────
async def feed(db: AsyncSession, current: Employee, t: Task, body: str,
               kind: str = "system", visibility: str = "private"):
    from backend.models import EventFeedItem
    i = EventFeedItem(org_id=current.org_id, entity_type="task", entity_id=t.id,
                      item_type=kind, body=body, visibility=visibility,
                      author_id=current.id, author_name=current.name)
    db.add(i)
    return i


async def notify(db: AsyncSession, current: Employee, t: Task, event: str,
                 recipients=None) -> None:
    """Internal notifications for tasks: staff bell + push, plus any email/SMS task rules.
    Orderry's rule: you are never notified about something you did yourself. A failure is
    logged and never fails the request."""
    try:
        from backend.services import notification_rules as nr
        await nr.notify_task(db, org_id=current.org_id, task=t, event=event,
                             actor_id=current.id, recipients=recipients, deferred=pushes(db))
    except Exception:  # noqa: BLE001
        log.warning("task notification failed (task=%s event=%s)", t.id, event, exc_info=True)


async def unpay(db: AsyncSession, current: Employee, t: Task, reason: str) -> None:
    """Reverse every person's still-open task_closed commission for this task (reopen, cancel,
    delete). Failures are logged; the status change still succeeds."""
    try:
        from backend.services.payroll import CommissionEngine
        await CommissionEngine(db, current.org_id).reverse_for_task(t, reason)
    except Exception:  # noqa: BLE001
        log.exception("task commission reversal failed (task=%s)", t.id)


async def pay(db: AsyncSession, current: Employee, t: Task) -> None:
    """Commission for closing a task — build 70's on_time/overdue term conditions
    already model exactly this, so a task_closed rule just reuses them."""
    try:
        from backend.services.payroll import CommissionEngine
        await CommissionEngine(db, current.org_id).accrue_for_task(t)
    except Exception:  # noqa: BLE001 — logged; completing the task still succeeds
        log.exception("task commission accrual failed (task=%s)", t.id)


# ── the operations ───────────────────────────────────────────────────────────
async def prepare_create(db: AsyncSession, current: Employee, data: TaskIn) -> tuple[list, Optional[str]]:
    """The assignee list (primary first, no duplicates) and primary owner for a new task, after
    checking the caller may assign them and may open the linked job."""
    ids = list(dict.fromkeys(data.assignee_ids or []))   # de-dupe, keep order
    primary = data.assigned_to_id or (ids[0] if ids else None)
    if primary and primary not in ids:
        ids = [primary] + ids
    await check_assign(db, current, ids)
    if data.order_id:
        await check_order_link(db, current, data.order_id)
    await check_location(db, current, data.location_id)
    return ids, primary


async def create(db: AsyncSession, current: Employee, data: TaskIn, ids: list, primary,
                 source: str = "manual") -> Task:
    """Insert the task, write its feed line, alert its people, queue its webhooks and commit."""
    # Rich description is canonical when sent: validate first (422 before any write), then derive the
    # plain-text shadow from it. A legacy plain description is kept untouched (no doc, no backfill).
    doc = coerce_doc(data.description_doc)
    description = doc_to_text(doc) if doc is not None else data.description
    due_at = await parse_due(db, current, data.due_at)
    # A repeating task is a sensitive, OPT-IN setup (can_edit_task_recurrence) and needs a due date
    # to repeat from (the schedule anchor).
    rule, series_id = None, None
    if data.recurrence is not None:
        if not await may_edit_recurrence(db, current):
            raise HTTPException(403, "Your role can't set up repeating tasks.")
        rule = recur.validate_rule(data.recurrence)
        if due_at is None:
            raise HTTPException(422, {"field": "recurrence",
                                      "reason": "A repeating task needs a due date to repeat from."})
        series_id = _uuid.uuid4().hex
    t = Task(
        org_id=current.org_id, title=data.title, description=description, description_doc=doc,
        assigned_to_id=primary, assignee_ids=ids, created_by_id=current.id,
        order_id=data.order_id or None, client_id=data.client_id, lead_id=data.lead_id,
        location_id=data.location_id or current.location_id,
        parent_task_id=data.parent_task_id, priority=data.priority,
        require_checklist_done=data.require_checklist_done,
        recurrence_rule=rule, recurrence_series_id=series_id,
        due_at=due_at, status="todo", source=source)
    db.add(t)
    await db.flush()
    await feed(db, current, t, f"Task created: {t.title}")
    await notify(db, current, t, "assigned", recipients=ids)
    await emit_created(db, t)
    await db.commit()
    await send_pushes(db)
    await db.refresh(t)
    return t


async def update(db: AsyncSession, current: Employee, t: Task, data: TaskPatch) -> Task:
    """PATCH semantics of the task screen: every field optional, an empty link unlinks."""
    if not is_self_claim(t, data, current):
        await check_may_change(db, current, t)
    if t.archived_at is not None:
        raise HTTPException(409, "This task was deleted. Restore it before changing it.")
    if data.status is not None and data.status not in STATUSES:
        raise HTTPException(422, f"status must be one of {STATUSES}")
    # Validate the rich description up front so a bad doc is a clean 422 with no partial write.
    doc_sent = "description_doc" in data.model_fields_set
    new_doc = coerce_doc(data.description_doc) if doc_sent else None
    rcd_sent = "require_checklist_done" in data.model_fields_set
    new_people = list(data.assignee_ids or []) + ([data.assigned_to_id] if data.assigned_to_id else [])
    if new_people:
        await check_assign(db, current, [p for p in new_people if p not in (t.assignee_ids or []) and p != t.assigned_to_id])
    prev_assignee, prev_status = t.assigned_to_id, t.status
    from backend.services.notification_rules import task_people
    prev_people = task_people(t)
    if data.order_id and data.order_id != t.order_id:
        await check_order_link(db, current, data.order_id)
    if data.location_id and data.location_id != t.location_id:
        await check_location(db, current, data.location_id)

    for f in ("title", "description", "priority", "assigned_to_id", "client_id", "order_id", "location_id"):
        v = getattr(data, f)
        if v is not None:
            # an empty link means "unlink" (the job picker's Change → clear)
            setattr(t, f, (v or None) if f in ("assigned_to_id", "client_id", "order_id", "location_id") else v)
    # Rich description wins over any plain `description` sent alongside it: set the canonical doc and
    # regenerate the shadow. Sending description_doc=null clears the rich doc (plain description kept).
    if doc_sent:
        t.description_doc = new_doc
        if new_doc is not None:
            t.description = doc_to_text(new_doc)
    # The per-task completion-gate override (null = inherit the org default). Applied before the
    # gate is checked below, so flipping the override off in the same PATCH that finishes the task
    # lets it close.
    if rcd_sent:
        t.require_checklist_done = data.require_checklist_done
    if data.assignee_ids is not None:
        ids = list(dict.fromkeys(data.assignee_ids))
        # keep the primary owner inside the set (and default it if it fell out)
        if t.assigned_to_id and t.assigned_to_id not in ids:
            t.assigned_to_id = ids[0] if ids else None
        t.assignee_ids = ids
        await feed(db, current, t, "Assignees updated")
    elif data.assigned_to_id is not None:
        # Single-owner edit (the work order's task list): the new owner REPLACES the old one in
        # the list too. Every id in assignee_ids sees the task, gets its overdue alerts and shares
        # its commission, so leaving the old owner there would keep paying and pinging them.
        # Clearing the owner promotes the next assignee, as the assignee_ids branch above does.
        cur = [p for p in (t.assignee_ids or []) if p != prev_assignee]
        if data.assigned_to_id:
            t.assignee_ids = [data.assigned_to_id] + [p for p in cur if p != data.assigned_to_id]
        else:
            t.assignee_ids = cur
            t.assigned_to_id = cur[0] if cur else None
    if data.due_at is not None and set_due(t, await parse_due(db, current, data.due_at)):
        from backend.services.task_alerts import rearm
        await rearm(db, current.org_id, [t.id])
    # Recurrence: set / change / clear the repeat rule. A sensitive, OPT-IN change
    # (can_edit_task_recurrence). "this and following" (default) changes the series from here on;
    # past (completed) occurrences keep their own rows. Clearing it (null) stops the series.
    if "recurrence" in data.model_fields_set:
        if not await may_edit_recurrence(db, current):
            raise HTTPException(403, "Your role can't change repeating tasks.")
        scope = data.recurrence_scope or "this_and_following"
        before = t.recurrence_rule
        if data.recurrence is None:
            t.recurrence_rule = None
        else:
            new_rule = recur.validate_rule(data.recurrence)
            if t.due_at is None:
                raise HTTPException(422, {"field": "recurrence",
                                          "reason": "A repeating task needs a due date to repeat from."})
            t.recurrence_rule = new_rule
            if not t.recurrence_series_id:
                t.recurrence_series_id = _uuid.uuid4().hex
        from backend.services import audit
        action = "task.recurrence.deleted" if data.recurrence is None else (
            "task.recurrence.updated" if before else "task.recurrence.created")
        await audit.record(db, org_id=t.org_id, actor_id=current.id, action=action,
                           entity_type="task", entity_id=t.id,
                           diff={"scope": scope, "rule": [before, t.recurrence_rule]})
    completed = False
    if data.status is not None:
        # Completion gate: when the task (or the org default) requires a finished checklist, Done is
        # refused while any item is unticked. A rejected move leaves no trace — no feed line, no
        # audit — so the request rolls back cleanly.
        if data.status == "done" and prev_status != "done" and await checklist_blocks_done(db, t):
            raise HTTPException(422, "Finish the checklist before marking this task done.")
        t.status = data.status
        if data.status == "done" and (prev_status != "done" or not t.completed_at):
            t.completed_at = now_utc()
            # on-time analysis: no due date means it can't be late
            t.completed_on_time = (t.due_at is None) or (t.completed_at <= t.due_at)
            completed = True
            await feed(db, current, t, "Task completed"
                       + ("" if t.completed_on_time else " (late)"))
            await notify(db, current, t, "completed")
            await pay(db, current, t)
        elif data.status == "cancelled" and prev_status != "cancelled":
            t.completed_at, t.completed_on_time = now_utc(), None
            await feed(db, current, t, "Task cancelled")
        elif data.status not in TASK_CLOSED:
            t.completed_at = None
            t.completed_on_time = None
        if prev_status == "done" and data.status != "done":
            # reopened or cancelled: take back what closing it paid, per person (closing it again
            # pays the people assigned then, under <key>@n, so each nets exactly one payout)
            await unpay(db, current, t, "reopened" if data.status != "cancelled" else "cancelled")

    # A repeating task spawns its successor the moment it is completed. Clearing the rule on this
    # (now completed) row first is the idempotency guard: reopening and completing again finds no
    # rule and spawns nothing. A completion blocked by the checklist gate raised above, so nothing
    # is spawned for a task that didn't actually close.
    if completed and t.recurrence_rule is not None:
        rule_for_spawn, anchor = t.recurrence_rule, t.due_at
        t.recurrence_rule = None
        await spawn_next_occurrence(db, current, t, from_due=anchor, rule=rule_for_spawn)

    if data.assigned_to_id is not None and data.assigned_to_id != prev_assignee:
        await feed(db, current, t, "Assignee changed")
    # Alerts: people who were just added hear "assigned" (once, never again on later edits);
    # other edits are a "changed", which the bell collapses while one is still unread.
    added = task_people(t) - prev_people
    if added and t.overdue_alerted_at is not None:
        t.overdue_alerted_at = None   # the overdue sweep alerts the newcomers (only them) next tick
    if added:
        await notify(db, current, t, "assigned", recipients=added)
    elif data.status is None or data.status == prev_status:
        await notify(db, current, t, "changed")

    await emit_changes(db, t, added=added, prev_status=prev_status, completed=completed)
    await db.commit()
    await send_pushes(db)
    await db.refresh(t)
    return t


async def complete(db: AsyncSession, current: Employee, t: Task) -> Task:
    """Mark the task done (the same path as PATCH status=done)."""
    return await update(db, current, t, TaskPatch(status="done"))


async def delete(db: AsyncSession, current: Employee, t: Task,
                 recurrence_scope: str = "this_and_following") -> None:
    """Soft delete: the task leaves every list but keeps its feed, timer time and payroll links.

    For a repeating task, `recurrence_scope` says what happens to the series:
      this_and_following (default)  the whole series stops here (just remove this occurrence).
      this                          keep the series: spawn the next occurrence first, then remove
                                    this one (skip this occurrence). Needs can_edit_task_recurrence."""
    await check_may_change(db, current, t)
    if t.archived_at is None:
        if t.recurrence_rule is not None and recurrence_scope == "this":
            if not await may_edit_recurrence(db, current):
                raise HTTPException(403, "Your role can't change repeating tasks.")
            rule, anchor = t.recurrence_rule, t.due_at
            t.recurrence_rule = None
            await spawn_next_occurrence(db, current, t, from_due=anchor, rule=rule)
        t.archived_at = now_utc()
        await feed(db, current, t, "Task deleted")
        if t.status == "done":
            await unpay(db, current, t, "deleted")
        await db.commit()


async def restore(db: AsyncSession, current: Employee, t: Task) -> Task:
    await check_may_change(db, current, t)
    if t.archived_at is not None:
        if t.source_ref and t.status not in TASK_CLOSED:
            from backend.services.auto_tasks import open_task_for
            if await open_task_for(db, t.org_id, t.source_ref) is not None:
                raise HTTPException(409, "An open copy of this automatic task already exists.")
        t.archived_at = None
        await feed(db, current, t, "Task restored")
        if t.status == "done":
            await pay(db, current, t)   # deleting it took the payout back; restoring pays again
        await db.commit()
        await db.refresh(t)
    return t


async def apply_template(db: AsyncSession, current: Employee, t: Task, tpl) -> Task:
    """Apply a personal template to a task: the title and description are REPLACED by the
    template's (the rich doc wins; the plain shadow is regenerated). The caller has already
    confirmed the template is the caller's own and that they may change this task."""
    t.title = tpl.title
    doc = tpl.description_doc
    t.description_doc = doc
    t.description = doc_to_text(doc) if doc is not None else None
    await feed(db, current, t, "Template applied")
    from backend.services import audit
    await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.template.applied",
                       entity_type="task", entity_id=t.id, diff={"template": tpl.id})
    await db.commit()
    await db.refresh(t)
    return t


async def comment(db: AsyncSession, current: Employee, t: Task, body: str,
                  visibility: str = "private") -> None:
    if visibility not in ("private", "client"):
        raise HTTPException(422, "A note is either private or customer-visible.")
    # Making a note customer-visible is a sensitive, OPT-IN right (off until granted).
    if visibility == "client" and not await may_make_customer_visible(db, current):
        raise HTTPException(403, "Your role can't make a note customer-visible.")
    i = await feed(db, current, t, body, kind="comment", visibility=visibility)
    await notify(db, current, t, "changed")
    await db.commit()
    await send_pushes(db)
    await db.refresh(i)
    return i


# ── editing / removing a comment ─────────────────────────────────────────────────────────────
async def _feed_comment(db: AsyncSession, t: Task, item_id: str):
    """A comment on this task (org- and task-scoped). 404 when it isn't there; 422 when the row is
    a system line or other non-comment (those are the record of what happened and can't be touched)."""
    from backend.models import EventFeedItem
    i = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.id == item_id, EventFeedItem.org_id == t.org_id,
        EventFeedItem.entity_type == "task", EventFeedItem.entity_id == t.id))).scalar_one_or_none()
    if i is None:
        raise HTTPException(404, "Comment not found")
    if i.item_type != "comment":
        raise HTTPException(422, "Only comments can be edited or removed.")
    return i


async def edit_feed_item(db: AsyncSession, current: Employee, t: Task, item_id: str,
                         *, body: Optional[str] = None, visibility: Optional[str] = None):
    """Correct a comment's text (author only) and/or change who can see it. Turning a note
    customer-visible needs can_make_task_comment_customer_visible; turning it back does not."""
    i = await _feed_comment(db, t, item_id)
    if i.deleted_at is not None:
        raise HTTPException(409, "This comment was removed.")
    diff = {}
    if body is not None:
        if i.author_id != current.id:
            raise HTTPException(403, "Only the person who wrote a comment can edit it.")
        if body != i.body:
            diff["body"] = True
            i.body = body
            i.edited_at = now_utc()
    if visibility is not None:
        if visibility not in ("private", "client"):
            raise HTTPException(422, "A note is either private or customer-visible.")
        if visibility != i.visibility:
            if visibility == "client" and not await may_make_customer_visible(db, current):
                raise HTTPException(403, "Your role can't make a note customer-visible.")
            diff["visibility"] = [i.visibility, visibility]
            i.visibility = visibility
    if diff:
        from backend.services import audit
        await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.comment.edit",
                           entity_type="task", entity_id=t.id, diff={"item": item_id, **diff})
        await db.commit()
        await db.refresh(i)
    return i


async def delete_feed_item(db: AsyncSession, current: Employee, t: Task, item_id: str) -> None:
    """Soft-delete a comment: a tombstone keeps the author and time but the API drops the text.
    The author may remove their own; removing someone else's needs can_delete_others_comments."""
    i = await _feed_comment(db, t, item_id)
    if i.author_id != current.id and not await may_delete_others_comments(db, current):
        raise HTTPException(403, "Your role can't remove other people's comments.")
    if i.deleted_at is None:
        i.deleted_at = now_utc()
        from backend.services import audit
        await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.comment.delete",
                           entity_type="task", entity_id=t.id, diff={"item": item_id})
        await db.commit()


# ── checklist items ────────────────────────────────────────────────────────────────────────────
def ser_checklist_item(i) -> dict:
    return {"id": i.id, "task_id": i.task_id, "text": i.text, "done": bool(i.done),
            "done_by_id": i.done_by_id,
            "done_at": i.done_at.isoformat() if i.done_at else None,
            "sort_order": i.sort_order,
            "created_at": i.created_at.isoformat() if i.created_at else None}


async def list_checklist(db: AsyncSession, t: Task) -> list:
    from backend.models import TaskChecklistItem
    return (await db.execute(select(TaskChecklistItem).where(
        TaskChecklistItem.task_id == t.id, TaskChecklistItem.org_id == t.org_id)
        .order_by(TaskChecklistItem.sort_order, TaskChecklistItem.created_at,
                  TaskChecklistItem.id))).scalars().all()


async def _checklist_item(db: AsyncSession, t: Task, item_id: str):
    from backend.models import TaskChecklistItem
    i = (await db.execute(select(TaskChecklistItem).where(
        TaskChecklistItem.id == item_id, TaskChecklistItem.task_id == t.id,
        TaskChecklistItem.org_id == t.org_id))).scalar_one_or_none()
    if i is None:
        raise HTTPException(404, "Checklist item not found")
    return i


async def add_checklist_item(db: AsyncSession, current: Employee, t: Task, text: str):
    """Append an item to the end of the task's checklist. The caller has already passed
    check_may_change (same right as editing the task)."""
    from backend.models import TaskChecklistItem
    text = (text or "").strip()
    if not text:
        raise HTTPException(422, "A checklist item needs some text.")
    if len(text) > 500:
        raise HTTPException(422, "A checklist item can be at most 500 characters.")
    top = (await db.execute(select(func.max(TaskChecklistItem.sort_order)).where(
        TaskChecklistItem.task_id == t.id, TaskChecklistItem.org_id == t.org_id))).scalar_one()
    i = TaskChecklistItem(org_id=t.org_id, task_id=t.id, text=text,
                          sort_order=(top + 1) if top is not None else 0)
    db.add(i)
    await db.flush()
    from backend.services import audit
    await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.checklist.add",
                       entity_type="task", entity_id=t.id, diff={"text": text})
    await db.commit()
    await db.refresh(i)
    return i


async def set_checklist_item(db: AsyncSession, current: Employee, t: Task, item_id: str,
                             *, done: Optional[bool] = None, text: Optional[str] = None):
    """Tick/untick or re-word an item. Ticking stamps who and when; unticking clears both."""
    i = await _checklist_item(db, t, item_id)
    diff = {}
    if text is not None:
        text = text.strip()
        if not text:
            raise HTTPException(422, "A checklist item needs some text.")
        if len(text) > 500:
            raise HTTPException(422, "A checklist item can be at most 500 characters.")
        diff["text"] = [i.text, text]
        i.text = text
    if done is not None and bool(done) != bool(i.done):
        diff["done"] = [bool(i.done), bool(done)]
        i.done = bool(done)
        if done:
            i.done_by_id, i.done_at = current.id, now_utc()
        else:
            i.done_by_id, i.done_at = None, None
    if diff:
        from backend.services import audit
        await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.checklist.edit",
                           entity_type="task", entity_id=t.id, diff={"item": item_id, **diff})
        await db.commit()
        await db.refresh(i)
    return i


async def delete_checklist_item(db: AsyncSession, current: Employee, t: Task, item_id: str) -> None:
    i = await _checklist_item(db, t, item_id)
    text = i.text
    await db.delete(i)
    from backend.services import audit
    await audit.record(db, org_id=t.org_id, actor_id=current.id, action="task.checklist.delete",
                       entity_type="task", entity_id=t.id, diff={"text": text})
    await db.commit()


# ── webhooks ─────────────────────────────────────────────────────────────────
def _iso(v) -> Optional[str]:
    return v.replace(microsecond=0).isoformat() + "Z" if v else None


def task_data(t: Task) -> dict:
    """A task as webhooks (and API v2) show it. Times are UTC with a Z."""
    return {"id": t.id, "title": t.title, "description": t.description, "status": t.status,
            "priority": normalise_task_priority(t.priority),
            "assigned_to_id": t.assigned_to_id, "assignee_ids": list(t.assignee_ids or []),
            "created_by_id": t.created_by_id, "order_id": t.order_id, "client_id": t.client_id,
            "lead_id": t.lead_id, "location_id": t.location_id, "parent_task_id": t.parent_task_id,
            "due_at": _iso(t.due_at), "completed_at": _iso(t.completed_at),
            "completed_on_time": t.completed_on_time, "source": t.source or "manual",
            "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at)}


def webhook_data(t: Task) -> dict:
    """The task as webhooks send it: the API's task object without the free-text description.
    Endpoints on "*" get task events too, and a description can hold customer details; an
    integration that needs it reads the task with tasks:read."""
    data = task_data(t)
    data.pop("description", None)
    data.pop("description_doc", None)
    return data


async def _emit(db: AsyncSession, t: Task, event: str, **extra) -> None:
    from backend.services.webhooks import emit_event
    await emit_event(db, t.org_id, event, {**webhook_data(t), **extra})


async def emit_created(db: AsyncSession, t: Task) -> None:
    """task.created, and task.assigned when it was made with people on it. Caller commits."""
    await _emit(db, t, "task.created")
    people = list(t.assignee_ids or []) or ([t.assigned_to_id] if t.assigned_to_id else [])
    if people:
        await _emit(db, t, "task.assigned", assigned_ids=people)


async def emit_changes(db: AsyncSession, t: Task, *, added=(), prev_status: Optional[str] = None,
                       completed: bool = False) -> None:
    """The webhooks one change to a task causes. Caller commits."""
    if added:
        await _emit(db, t, "task.assigned", assigned_ids=sorted(added))
    if prev_status is not None and t.status != prev_status:
        await _emit(db, t, "task.status_changed", previous_status=prev_status)
    if completed:
        await _emit(db, t, "task.completed")


async def _overdue_already_sent(db: AsyncSession, t: Task) -> bool:
    """Was task.overdue already queued for this task at its current due time (this spell)?

    The sweep's claim is re-armed when someone joins a late task, so they get their own staff
    alert; the integration has already heard about this lateness and must not hear it twice.
    The outbox is the record: rows for this task queued since it fell due, with the same due_at.
    No code prunes webhook_deliveries; if a retention job is ever added, move this to a marker
    column on tasks (it needs a migration, which this change avoids)."""
    import json

    from backend.models import WebhookDelivery
    if t.due_at is None:
        return False
    rows = (await db.execute(select(WebhookDelivery.payload).where(
        WebhookDelivery.org_id == t.org_id, WebhookDelivery.event == "task.overdue",
        WebhookDelivery.created_at >= t.due_at, WebhookDelivery.payload.contains(t.id)))).scalars()
    due = _iso(t.due_at)
    for raw in rows:
        try:
            data = json.loads(raw).get("data") or {}
        except (ValueError, AttributeError):
            continue
        if data.get("id") == t.id and data.get("due_at") == due:
            return True
    return False


async def emit_overdue(db: AsyncSession, t: Task) -> None:
    """task.overdue, queued by the overdue sweep when it claims the task: once per overdue spell
    (one due time), however often the claim is re-armed for newcomers. Caller commits."""
    if await _overdue_already_sent(db, t):
        return
    await _emit(db, t, "task.overdue")
