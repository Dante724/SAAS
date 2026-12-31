"""Build 86 — Tasks, properly.

Until now a task was a title, an assignee and a due date. Orderry's tasks carry the
context the assignee actually needs — *what, when, where and for whom* — so a task
links to a work order, a client, a lead, a location and a parent task, and has an
event feed for comments and files. Completion records whether it landed **on time**,
which is what makes tasks payable (build 70's `term_condition` machinery).
"""
import logging
from datetime import datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.core.paging import LIMIT_CEIL, clamp
from backend.db.database import get_db
from backend.models import (
    TASK_CLOSED,
    Client,
    Employee,
    Order,
    Task,
    normalise_task_priority,
)
from backend.services import tasks_core as core
from backend.services.auth import get_current_employee
from backend.services.dates import (
    day_end_utc,
    day_start_utc,
    now_utc,
    today_in,
    utc_to_wall,
    wall_to_utc,
)
from backend.services.task_visibility import (
    assigned_sql,
    involves_sql,
    list_has,
    own_day_sql,
    sees_all,
    unassigned_sql,
    visibility_conds,
)
from backend.services.tasks_core import TaskIn, TaskPatch

router = APIRouter(prefix="/api/tasks", tags=["tasks"])
log = logging.getLogger("tekly.tasks")

STATUSES = core.STATUSES         # todo|in_progress|done|cancelled
END_OF_DAY = time(23, 59, 59)    # a date-only due date is the end of that shop day (range_edge)
MY_DAY_CAP = 100                 # rows per My day list; counts are always the true totals

# The task logic lives in services/tasks_core (shared with API v2 and the task webhooks). These
# names stay here for the screens below that are only the app's (My day, move to today).
_ser = core.ser
_names = core.names
_items = core.items
_shop_tz = core.shop_tz
_set_due = core.set_due
_pushes = core.pushes
_send_pushes = core.send_pushes
_feed = core.feed
_load = core.load


@router.get("")
async def list_tasks(
    status: Optional[str] = None,
    assigned_to_id: Optional[str] = None,
    order_id: Optional[str] = None,
    client_id: Optional[str] = None,
    mine: bool = False,
    overdue: bool = False,
    repeating: bool = False,
    q: Optional[str] = Query(None, max_length=200),
    assignee: Optional[str] = None,
    priority: Optional[str] = None,
    archived: bool = False,
    limit: Optional[int] = Query(None, ge=1, le=LIMIT_CEIL),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Tasks sorted the way an assignee works: open before closed, then by due date (no date last).

    Filters (all optional, combinable; unknown parameters are ignored):
      status    one status or a comma list (todo,in_progress)
      q         title, description, linked job number or client name
      assignee  "me" (assigned to me or made by me, like `mine=true`) or an employee id
      priority  0-3 or normal/high/urgent; a comma list is fine
      overdue   due date passed and still open
      archived  true lists deleted (archived) tasks instead, for restore
      limit/offset  a page; `total` is always the full match count
    With no parameters the response keeps its old shape: every live task, plus `statuses`."""
    oc = aliased(Client)
    cond = [Task.org_id == current.org_id,
            Task.archived_at.is_not(None) if archived else Task.archived_at.is_(None),
            *await visibility_conds(db, current)]
    if status:
        cond.append(Task.status.in_([x.strip() for x in status.split(",") if x.strip()]))
    if assigned_to_id:
        cond.append(Task.assigned_to_id == assigned_to_id)
    if order_id:
        cond.append(Task.order_id == order_id)
    if client_id:
        cond.append(Task.client_id == client_id)
    if overdue:
        cond += [Task.completed_at.is_(None), Task.status.notin_(TASK_CLOSED), Task.due_at < now_utc()]
    if repeating:
        cond.append(Task.recurrence_rule.is_not(None))   # the live occurrence of an active series
    if mine or (assignee or "").strip().lower() == "me":
        cond.append(involves_sql(current.id))
    elif assignee and assignee.strip():
        cond.append(assigned_sql(assignee.strip()))
    if priority not in (None, ""):
        try:
            levels = sorted({normalise_task_priority(x.strip()) for x in priority.split(",") if x.strip()})
        except ValueError:
            raise HTTPException(422, "priority must be 0-3 or normal/high/urgent")
        cond.append(Task.priority.in_(levels))
    base = (select(Task)
            .outerjoin(Order, and_(Order.id == Task.order_id, Order.org_id == current.org_id))
            .outerjoin(Client, and_(Client.id == Task.client_id, Client.org_id == current.org_id))
            .outerjoin(oc, and_(oc.id == Order.client_id, oc.org_id == current.org_id))
            .where(*cond))
    term = (q or "").strip()
    if term:
        linked = [col.icontains(term, autoescape=True) for col in (Order.order_number, Client.name, oc.name)]
        from backend.services import scoping
        every_job = select(Order.id).where(Order.org_id == current.org_id)
        jobs = scoping.scope_orders(every_job, await scoping.role_for(db, current), current)
        if jobs is not every_job:
            # a record-scoped viewer: a task on a job they can't open isn't found by that job's
            # number or client (the row doesn't show them either, see _shown_client)
            linked = [and_(or_(Task.order_id.is_(None), Task.order_id.in_(jobs.correlate(None))), c)
                      for c in linked]
        base = base.where(or_(Task.title.icontains(term, autoescape=True),
                              Task.description.icontains(term, autoescape=True), *linked))
    total = (await db.execute(select(func.count()).select_from(
        base.with_only_columns(Task.id).subquery()))).scalar_one()
    ordered = base.order_by(
        case((Task.status.in_(TASK_CLOSED), 1), else_=0),
        case((Task.due_at.is_(None), 1), else_=0), Task.due_at, Task.created_at.desc(), Task.id)
    if limit is not None:
        ordered = ordered.limit(clamp(limit))
    if offset:
        ordered = ordered.offset(offset)
    rows = (await db.execute(ordered)).scalars().all()
    out = {"items": await _items(db, current, rows), "statuses": STATUSES, "total": total}
    if limit is not None:
        out.update(limit=clamp(limit), offset=offset)
    return out


@router.post("", status_code=201)
async def create_task(
    data: TaskIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    ids, primary = await core.prepare_create(db, current, data)
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "tasks.create")
    if claim.replay is not None:
        return claim.replay
    try:
        result = await _create_task(data, ids, primary, db, current)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


class PartRequestIn(BaseModel):
    order_id: str
    description: str = Field(min_length=1, max_length=200)
    qty: float = Field(default=1, gt=0, le=999)
    note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/part-request", status_code=201)
async def request_part(
    data: PartRequestIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Tekly Go: a technician says a job needs a part ordered. Becomes an urgent task on the job
    for the job's manager (or for the whole shop when the job has none), so the person who orders
    stock sees it. Anyone working on the job may ask, which is why this doesn't need
    can_assign_staff the way handing someone a normal task does."""
    from backend.routers.orders import _guard_order_access
    order = (await db.execute(select(Order).where(
        Order.id == data.order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "tasks.part_request")
    if claim.replay is not None:
        return claim.replay
    try:
        qty = f"{data.qty:g}"
        who = order.manager_id if order.manager_id and order.manager_id != current.id else None
        task = TaskIn(
            title=f"Order part: {data.description.strip()}{'' if qty == '1' else f' ×{qty}'} for {order.order_number}",
            description=(data.note or "").strip() or None, priority=1, order_id=order.id, client_id=order.client_id)
        result = await _create_task(task, [who] if who else [], who, db, current, source="go_part_request")
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def _create_task(data: TaskIn, ids: list, primary, db: AsyncSession, current: Employee,
                       source: str = "manual"):
    t = await core.create(db, current, data, ids, primary, source=source)
    return await core.shown(db, current, t)


# ── My day ───────────────────────────────────────────────────────────────────
MY_DAY_BUCKETS = ("catch_up", "today", "upcoming", "later", "done_today")


@router.get("/my-day")
async def my_day(
    assignee: str = Query("me", max_length=64),
    include_pool: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """One person's day on the shop's clock (dates.shop_tzname: the shop's zone, as the reports).

    assignee  "me" (default): tasks assigned to me (primary or extra assignee) plus unassigned
              tasks I made (my own to-dos). Your own id is the same as "me".
              "<employee_id>": that person's day, same rule. "all": every live task in the shop.
              Both need can_assign_staff (403 otherwise); an id that isn't an employee of this
              shop is a 404 (another shop's employee looks exactly like a missing one).
              "pool": the shop's unassigned tasks ("Up for grabs"), for anyone; staff see only
              what the visibility rules allow them. `counts` are true totals as for any day.
    Buckets (open = todo or in_progress, not deleted):
      catch_up    open, due before today's start           oldest due first, then priority
      today       open, due today                          by due time, then priority (high first)
      upcoming    open, due in the 7 days after today      by due time, then priority
      later       open, no due date or due after that      newest first
      done_today  status done, completed today             most recent first
    include_pool=true (with "me" or your own id): also the shop's unassigned tasks, whoever made
              them, so the screen can offer them to pick up (PATCH assigned_to_id=<me> claims
              one). Default false. Pool items are the ones with no assigned_to_id and no
              assignee_ids.
    Each list holds at most 100 items (the GET /api/tasks item shape); `counts` are true totals.
    With "all" the reply also carries exact team numbers, whatever the lists' cap:
      team  [{employee_id, overdue, today, done_today}] for every active employee; a task with
            several assignees counts for each of them (assigned_to_id or assignee_ids)
      pool  {overdue, today, upcoming, later}: open unassigned tasks per bucket
    Each is one grouped COUNT query, however many people the shop has.
    One query ranks and counts every bucket (window functions); names, job numbers and clients are
    then batch-loaded for all rows at once."""
    tz = await _shop_tz(db, current.org_id)
    today = today_in(tz)
    t0, t1 = day_start_utc(today, tz), day_end_utc(today, tz)
    t8 = day_end_utc(today + timedelta(days=7), tz)

    who = (assignee or "me").strip() or "me"
    cond = [Task.org_id == current.org_id, Task.archived_at.is_(None)]
    if who in ("me", current.id):
        cond.append(or_(own_day_sql(current.id), unassigned_sql()) if include_pool
                    else own_day_sql(current.id))
    elif who == "pool":
        # Up for grabs: the shop's unassigned tasks, for anyone who may see them.
        cond += [unassigned_sql(), *await visibility_conds(db, current)]
    elif not await sees_all(db, current):
        raise HTTPException(403, "Only a manager can see someone else's day.")
    elif who != "all":
        known = (await db.execute(select(Employee.id).where(
            Employee.id == who, Employee.org_id == current.org_id))).scalar_one_or_none()
        if not known:
            raise HTTPException(404, "Employee not found")
        cond.append(own_day_sql(who))

    is_open = Task.status.notin_(TASK_CLOSED)
    done_today = and_(Task.status == "done", Task.completed_at >= t0, Task.completed_at < t1)
    bucket = case(
        (and_(is_open, Task.due_at < t0), "catch_up"),
        (and_(is_open, Task.due_at < t1), "today"),
        (and_(is_open, Task.due_at < t8), "upcoming"),
        (is_open, "later"),
        else_="done_today")
    dated = bucket.in_(("catch_up", "today", "upcoming"))
    ranked = (select(
        Task.id.label("id"), bucket.label("bucket"),
        func.row_number().over(partition_by=bucket, order_by=(
            case((dated, Task.due_at)), case((dated, Task.priority), else_=0).desc(),
            case((bucket == "later", Task.created_at)).desc(),
            case((bucket == "done_today", Task.completed_at)).desc(), Task.id)).label("rn"),
        func.count().over(partition_by=bucket).label("total"))
        .where(*cond, or_(is_open, done_today)).subquery())
    found = (await db.execute(
        select(Task, ranked.c.bucket, ranked.c.total).join(ranked, ranked.c.id == Task.id)
        .where(Task.org_id == current.org_id, ranked.c.rn <= MY_DAY_CAP)
        .order_by(ranked.c.bucket, ranked.c.rn))).all()

    counts = dict.fromkeys(MY_DAY_BUCKETS, 0)
    for _t, key, total in found:
        counts[key] = int(total)
    items = await _items(db, current, [t for t, _k, _n in found])
    out = {"date": today.isoformat(), **{key: [] for key in MY_DAY_BUCKETS}}
    for (_t, key, _n), item in zip(found, items):
        out[key].append(item)
    out["counts"] = counts
    if who == "all":
        out["team"] = await _team_counts(db, current.org_id, t0, t1)
        out["pool"] = await _pool_counts(db, current.org_id, t0, t1, t8)
    return out


def _open_and_done_today(t0: datetime, t1: datetime):
    is_open = Task.status.notin_(TASK_CLOSED)
    return is_open, and_(Task.status == "done", Task.completed_at >= t0, Task.completed_at < t1)


async def _team_counts(db: AsyncSession, org_id: str, t0: datetime, t1: datetime) -> list[dict]:
    """Every active employee's overdue / due today / done today, in one grouped query: employees
    LEFT JOIN the tasks they are on (primary owner or in assignee_ids, so a shared task counts for
    each of them). Same shop-day edges and open/done rules as the My day buckets."""
    is_open, done_today = _open_and_done_today(t0, t1)
    on_task = or_(Task.assigned_to_id == Employee.id, list_has(Task.assignee_ids, Employee.id))
    n = lambda c: func.coalesce(func.sum(case((c, 1), else_=0)), 0)   # noqa: E731
    rows = (await db.execute(
        select(Employee.id,
               n(and_(is_open, Task.due_at < t0)),
               n(and_(is_open, Task.due_at >= t0, Task.due_at < t1)),
               n(done_today))
        .select_from(Employee)
        .outerjoin(Task, and_(Task.org_id == org_id, Task.archived_at.is_(None), on_task,
                              or_(is_open, done_today)))
        .where(Employee.org_id == org_id, Employee.active.is_(True))
        .group_by(Employee.id).order_by(Employee.id))).all()
    return [{"employee_id": eid, "overdue": int(a), "today": int(b), "done_today": int(c)}
            for eid, a, b, c in rows]


async def _pool_counts(db: AsyncSession, org_id: str, t0: datetime, t1: datetime, t8: datetime) -> dict:
    """The shop's open unassigned tasks per open bucket (one query)."""
    is_open, _ = _open_and_done_today(t0, t1)
    n = lambda c: func.coalesce(func.sum(case((c, 1), else_=0)), 0)   # noqa: E731
    row = (await db.execute(select(
        n(Task.due_at < t0),
        n(and_(Task.due_at >= t0, Task.due_at < t1)),
        n(and_(Task.due_at >= t1, Task.due_at < t8)),
        n(or_(Task.due_at.is_(None), Task.due_at >= t8)))
        .where(Task.org_id == org_id, Task.archived_at.is_(None), is_open, unassigned_sql()))).one()
    return dict(zip(("overdue", "today", "upcoming", "later"), (int(x) for x in row)))


class MoveIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


@router.post("/move-to-today")
async def move_to_today(
    data: MoveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Bring tasks into today (My day's "move all to today"). 1-500 ids (duplicates ignored),
    else 422.

    Each open task you may change (assigned to you or made by you; any task for a manager) gets
    today's date on the shop's clock. A task keeps its time of day when that time is still ahead
    today; otherwise (already past, no due date, or date-only) it gets the end of today, 23:59:59
    shop time, so a moved task is never overdue straight away. Its overdue alert re-arms only
    when the new due time is in the future. Everything else is left alone and listed in `skipped`: ids that are unknown, in another
    shop, hidden from you, not yours to change, done, cancelled or deleted (one list, so a hidden
    task looks exactly like a missing one). All in one transaction. One feed line per task; instead
    of one "Task updated" per task, each other person involved gets a single alert for the move.

    Response: {"moved": n, "skipped": [ids]}"""
    ids = list(dict.fromkeys(i for i in data.ids if i))
    cond = [Task.org_id == current.org_id, Task.id.in_(ids), Task.archived_at.is_(None),
            Task.status.notin_(TASK_CLOSED)]
    if not await sees_all(db, current):
        cond.append(involves_sql(current.id))
    rows = (await db.execute(select(Task).where(*cond).order_by(Task.id))).scalars().all()
    moved_ids = {t.id for t in rows}
    skipped = [i for i in ids if i not in moved_ids]
    if not rows:
        return {"moved": 0, "skipped": skipped}
    tz = await _shop_tz(db, current.org_id)
    today = today_in(tz)
    end_of_today = wall_to_utc(datetime.combine(today, END_OF_DAY), tz)
    now = now_utc()
    from backend.services.notification_rules import task_people
    from backend.services.task_alerts import rearm
    told: dict[str, list[Task]] = {}
    rearmed = []
    for t in rows:
        new_due = end_of_today
        if t.due_at:
            kept = wall_to_utc(datetime.combine(today, utc_to_wall(t.due_at, tz).time()), tz)
            if kept > now:      # its time of day is still ahead today: keep it
                new_due = kept
        if _set_due(t, new_due):
            rearmed.append(t.id)
        await _feed(db, current, t, "Due date moved to today")
        for person in task_people(t) | ({t.created_by_id} if t.created_by_id else set()):
            if person != current.id:
                told.setdefault(person, []).append(t)
    await rearm(db, current.org_id, rearmed)
    for person, tasks in told.items():
        await _notify_moved(db, current, person, tasks)
    await db.commit()
    await _send_pushes(db)
    return {"moved": len(rows), "skipped": skipped}


async def _notify_moved(db: AsyncSession, current: Employee, person: str, tasks: list) -> None:
    """One alert per person for a move-to-today batch: the usual "Task updated" when it is one
    task, else one summary that opens the first of them. Never the person who moved them."""
    try:
        if len(tasks) == 1:
            from backend.services import notification_rules as nr
            await nr.notify_task_bell(db, org_id=current.org_id, task=tasks[0], event="changed",
                                      actor_id=current.id, recipients={person}, deferred=_pushes(db))
            return
        from backend.models import Employee as _Emp
        from backend.services.push import notify as push_notify
        active = (await db.execute(select(_Emp.id).where(
            _Emp.id == person, _Emp.org_id == current.org_id, _Emp.active == True))).scalar_one_or_none()  # noqa: E712
        if active:
            await push_notify(db, org_id=current.org_id, employee_id=person, kind="task.changed",
                              title="Tasks moved to today",
                              body=f"{current.name} moved {len(tasks)} tasks to today",
                              deep_link=f"/tasks?task={tasks[0].id}", commit=False,
                              deferred=_pushes(db))
    except Exception:  # noqa: BLE001 — logged; the move still succeeds
        log.warning("move-to-today notification failed (employee=%s)", person, exc_info=True)


@router.get("/{task_id}")
async def get_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _load(db, current, task_id)
    # J4 — linked records are read within this shop and the caller's record scope only (_items),
    # as a second line of defence behind the checks that refuse such links when a task is saved.
    d = (await _items(db, current, [t]))[0]
    d["subtasks"] = [_ser(x) for x in (await db.execute(select(Task).where(
        Task.parent_task_id == t.id, Task.org_id == current.org_id,
        Task.archived_at.is_(None), *await visibility_conds(db, current)))).scalars().all()]
    return d


@router.patch("/{task_id}")
async def update_task(
    task_id: str, data: TaskPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await core.update(db, current, await _load(db, current, task_id), data)
    return await core.shown(db, current, t)


@router.delete("/{task_id}")
async def delete_task(
    task_id: str,
    recurrence_scope: str = Query("this_and_following"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Soft delete: the task leaves every list but keeps its feed, timer time and payroll
    links; POST /{id}/restore brings it back. For a repeating task, recurrence_scope=this keeps
    the series running (spawns the next occurrence first); this_and_following (default) ends it."""
    await core.delete(db, current, await _load(db, current, task_id),
                      recurrence_scope=recurrence_scope)
    return {"ok": True}


@router.post("/{task_id}/restore")
async def restore_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await core.restore(db, current, await _load(db, current, task_id))
    return await core.shown(db, current, t)


# ── event feed ───────────────────────────────────────────────────────────────
@router.get("/{task_id}/feed")
async def task_feed(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _load(db, current, task_id)
    from backend.models import EventFeedItem
    rows = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.org_id == current.org_id, EventFeedItem.entity_type == "task",
        EventFeedItem.entity_id == task_id)
        .order_by(EventFeedItem.created_at.desc()))).scalars().all()
    return {"items": [_ser_feed(f) for f in rows]}


def _ser_feed(f) -> dict:
    """A feed row for the task drawer. A removed comment is a tombstone: its text and any media
    are dropped (never sent again), but the author and time stay so the feed still reads sensibly;
    a corrected comment carries `edited` so the UI can show the "· edited" marker."""
    removed = f.deleted_at is not None
    return {
        "id": f.id, "kind": f.item_type,
        "body": None if removed else f.body,
        "author_id": f.author_id, "author_name": f.author_name,
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "visibility": f.visibility,
        "customer_visible": f.visibility == "client",
        "edited": bool(f.edited_at) and not removed,
        "edited_at": f.edited_at.isoformat() if (f.edited_at and not removed) else None,
        "deleted": removed,
        "deleted_at": f.deleted_at.isoformat() if removed else None,
    }


class CommentIn(BaseModel):
    body: str
    visibility: Optional[str] = None   # private (default, internal note) | client (customer can see)


@router.post("/{task_id}/comments", status_code=201)
async def add_comment(
    task_id: str, data: CommentIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    i = await core.comment(db, current, await _load(db, current, task_id), data.body,
                           visibility=data.visibility or "private")
    return _ser_feed(i)


class ApplyTemplateIn(BaseModel):
    template_id: str


@router.post("/{task_id}/apply-template")
async def apply_template(
    task_id: str, data: ApplyTemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Replace this task's title and description with a personal template's (the caller's own)."""
    from backend.models import TaskTemplate
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    tpl = (await db.execute(select(TaskTemplate).where(
        TaskTemplate.id == data.template_id, TaskTemplate.org_id == current.org_id,
        TaskTemplate.owner_employee_id == current.id))).scalar_one_or_none()
    if tpl is None:
        raise HTTPException(404, "Template not found")
    t = await core.apply_template(db, current, t, tpl)
    return await core.shown(db, current, t)


class FeedItemPatch(BaseModel):
    body: Optional[str] = None
    visibility: Optional[str] = None


@router.patch("/{task_id}/feed/{item_id}")
async def edit_feed_item(
    task_id: str, item_id: str, data: FeedItemPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Correct a comment's text (author only) or change who can see it. The customer-visible
    toggle is gated by can_make_task_comment_customer_visible."""
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    i = await core.edit_feed_item(db, current, t, item_id, body=data.body, visibility=data.visibility)
    return _ser_feed(i)


@router.delete("/{task_id}/feed/{item_id}")
async def delete_feed_item(
    task_id: str, item_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Remove a comment (soft-delete tombstone). Your own, or someone else's with
    can_delete_others_comments."""
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    await core.delete_feed_item(db, current, t, item_id)
    return {"ok": True}


# ── checklist items ────────────────────────────────────────────────────────────
class ChecklistItemIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ChecklistItemPatch(BaseModel):
    text: Optional[str] = Field(default=None, max_length=500)
    done: Optional[bool] = None


@router.get("/{task_id}/checklist")
async def list_checklist(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _load(db, current, task_id)
    return {"items": [core.ser_checklist_item(i) for i in await core.list_checklist(db, t)]}


@router.post("/{task_id}/checklist", status_code=201)
async def add_checklist_item(
    task_id: str, data: ChecklistItemIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    i = await core.add_checklist_item(db, current, t, data.text)
    return core.ser_checklist_item(i)


@router.patch("/{task_id}/checklist/{item_id}")
async def update_checklist_item(
    task_id: str, item_id: str, data: ChecklistItemPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    i = await core.set_checklist_item(db, current, t, item_id, done=data.done, text=data.text)
    return core.ser_checklist_item(i)


@router.delete("/{task_id}/checklist/{item_id}")
async def delete_checklist_item(
    task_id: str, item_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _load(db, current, task_id)
    await core.check_may_change(db, current, t)
    await core.delete_checklist_item(db, current, t, item_id)
    return {"ok": True}
