"""API v2: tasks — list, get, create, update, complete.

Routes register on backend.routers.v2.router, so they share its auth, limits and OpenAPI.

Every write goes through services/tasks_core, the functions the task screen uses, so the checks,
feed lines, alerts, commission and webhooks (task.created, task.assigned, task.status_changed,
task.completed) are the app's, each exactly once.

A key acts as the person who made it (services/apikeys.KeyActor):
  * it reads the tasks that person may see (services/task_visibility: a manager sees every task,
    anyone else the tasks they are on, made, or that nobody is on); anything else is a 404;
  * it gives work to someone else only if that person's role may assign staff (403 otherwise);
  * it changes a task only if that person made it, is on it, or may assign staff.

Scopes: ``tasks:read`` / ``tasks:write`` (or the broad ``read`` / ``write``). Same bar as the rest of
v2: bounded paging, length limits with unknown fields refused, ids from another shop are 404,
Idempotency-Key on POST, every write audited with ``via_api_key``.
"""
from typing import Literal, Optional

from fastapi import Depends, HTTPException, Query
from pydantic import Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import TASK_STATUSES, Client, Employee, Lead, Location, Task
from backend.routers import v1, v2
from backend.routers.v1 import _ERRORS, _NOT_FOUND, _idem_h, _idempotent, _In, _must_exist, _page, _page_q, _size_q
from backend.routers.v2 import R, W, _audited, _paged, router
from backend.services import tasks_core as core
from backend.services.apikeys import ApiPrincipal
from backend.services.task_visibility import visibility_conds

v2.RESOURCE_PATHS = tuple(dict.fromkeys(v2.RESOURCE_PATHS + ("tasks",)))
v2._OPENAPI_DESCRIPTION += """
**Tasks.** List, read, create, update and complete tasks (scope resource `tasks`). A key acts as
the person who made it: it sees the tasks they may see, and may give work to someone else only if
their role may assign staff. Webhooks: `task.created`, `task.assigned`, `task.status_changed`,
`task.completed`, `task.overdue`.
"""

_ID = Field(None, min_length=1, max_length=64)
_Status = Literal["todo", "in_progress", "done", "cancelled"]
assert set(_Status.__args__) == set(TASK_STATUSES)

_TASK_EX = {"id": "3b1e…", "title": "Order iPhone 14 screen", "description": None, "status": "todo",
            "priority": 2, "assigned_to_id": "e7a0…", "assignee_ids": ["e7a0…"], "created_by_id": "c19f…",
            "order_id": "a83d5f2c-…", "client_id": None, "lead_id": None, "location_id": "1d2e…",
            "parent_task_id": None, "due_at": "2026-10-27T17:00:00Z", "completed_at": None,
            "completed_on_time": None, "source": "api", "created_at": "2026-10-26T09:00:00Z",
            "updated_at": "2026-10-26T09:00:00Z"}
_ONE = {**_ERRORS, **_NOT_FOUND}


def _ok(example: dict, errors: dict, status: int = 200) -> dict:
    return {status: {"description": "OK", "content": {"application/json": {"example": example}}}, **errors}


def _title(v: Optional[str]) -> Optional[str]:
    if v is not None and not v.strip():
        raise ValueError("title must not be blank")
    return v.strip() if v is not None else v


class TaskCreateIn(_In):
    title: str = Field(..., min_length=1, max_length=500)
    description: Optional[str] = Field(None, max_length=4000)
    description_html: Optional[str] = Field(None, max_length=32000)
    assigned_to_id: Optional[str] = _ID
    assignee_ids: Optional[list[str]] = Field(None, max_length=20)
    priority: int = Field(0, ge=0, le=3, description="0 normal, 1 high, 2 urgent, 3 critical.")
    due_at: Optional[str] = Field(None, max_length=40, description="`YYYY-MM-DD` (end of that shop day), or an "
                                  "ISO 8601 datetime. Without an offset it is taken as shop time.")
    order_id: Optional[str] = _ID
    client_id: Optional[str] = _ID
    lead_id: Optional[str] = _ID
    location_id: Optional[str] = _ID
    parent_task_id: Optional[str] = _ID

    _t = field_validator("title")(_title)


class TaskPatchIn(_In):
    title: Optional[str] = Field(None, min_length=1, max_length=500)
    description: Optional[str] = Field(None, max_length=4000)
    description_html: Optional[str] = Field(None, max_length=32000)
    status: Optional[_Status] = None
    priority: Optional[int] = Field(None, ge=0, le=3)
    assigned_to_id: Optional[str] = Field(None, max_length=64, description="An empty string takes the owner off.")
    assignee_ids: Optional[list[str]] = Field(None, max_length=20)
    due_at: Optional[str] = Field(None, max_length=40, description="An empty string clears it.")
    order_id: Optional[str] = Field(None, max_length=64, description="An empty string unlinks the job.")
    client_id: Optional[str] = Field(None, max_length=64, description="An empty string unlinks the contact.")

    _t = field_validator("title")(_title)


class _NoBody(_In):
    pass


def _actor(p: ApiPrincipal) -> Employee:
    """The employee the key acts as. require_scope already refused a key without one (401)."""
    return p.actor.creator


async def _live(db: AsyncSession, me: Employee, tid: str) -> Task:
    """A task the key's creator may see and that is not deleted (deleted tasks are 404 here, as
    the list leaves them out; restoring one is done in the app)."""
    t = await core.load(db, me, tid)
    if t.archived_at is not None:
        raise HTTPException(404, "Task not found")
    return t


async def _check_people(db: AsyncSession, org_id: str, ids) -> None:
    for i in dict.fromkeys(x for x in (ids or []) if x):
        await _must_exist(db, Employee, org_id, i, "Employee")


@router.get("/tasks", summary="List tasks",
            description="Newest first. Filter by `status` (one, or a comma list: `todo,in_progress`), "
                        "`assigned_to_id` (primary owner or extra assignee), `order_id` and `client_id`. "
                        "Deleted tasks are left out. Only tasks the key's creator may see. "
                        "Scope: `tasks:read` (or `read`).",
            responses=_ok({"data": [_TASK_EX], "page": 1, "page_size": 25, "total": 1},
                          {**_ERRORS, 422: {"model": v1.ErrorOut, "description": "Invalid query parameter."}}))
async def list_tasks(status: Optional[str] = Query(None, min_length=1, max_length=60),
                     assigned_to_id: Optional[str] = Query(None, min_length=1, max_length=64),
                     order_id: Optional[str] = Query(None, min_length=1, max_length=64),
                     client_id: Optional[str] = Query(None, min_length=1, max_length=64),
                     page: int = _page_q(), page_size: int = _size_q(),
                     db: AsyncSession = Depends(get_db), p: ApiPrincipal = R("tasks")):
    from backend.services.task_visibility import assigned_sql
    conds = [Task.archived_at.is_(None), *await visibility_conds(db, _actor(p))]
    if status is not None:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        if not wanted or set(wanted) - set(TASK_STATUSES):
            raise HTTPException(422, f"status must be one or more of {', '.join(TASK_STATUSES)}")
        conds.append(Task.status.in_(wanted))
    if assigned_to_id is not None:
        conds.append(assigned_sql(assigned_to_id))
    if order_id is not None:
        conds.append(Task.order_id == order_id)
    if client_id is not None:
        conds.append(Task.client_id == client_id)
    rows, total, page, size = await _paged(db, Task, p.org_id, page, page_size, *conds)
    return _page([core.task_data(t) for t in rows], total, page, size)


@router.get("/tasks/{tid}", summary="Get a task", responses=_ok({"data": _TASK_EX}, _ONE))
async def get_task(tid: str, db: AsyncSession = Depends(get_db), p: ApiPrincipal = R("tasks")):
    return {"data": core.task_data(await _live(db, _actor(p), tid))}


@router.post("/tasks", status_code=201, summary="Create a task",
             description="Assigning it to someone other than the key's creator needs a role that may assign "
                         "staff. Scope: `tasks:write` (or `write`).",
             responses=_ok({"data": _TASK_EX}, _ONE, 201))
async def create_task(data: TaskCreateIn, db: AsyncSession = Depends(get_db), p: ApiPrincipal = W("tasks"),
                      idempotency_key: Optional[str] = _idem_h()):
    async def run():
        me = _actor(p)
        body = core.TaskIn(**data.model_dump(exclude_unset=True))
        ids, primary = await core.prepare_create(db, me, body)
        await _check_people(db, p.org_id, ids)
        await _must_exist(db, Client, p.org_id, data.client_id, "Contact")
        await _must_exist(db, Lead, p.org_id, data.lead_id, "Inquiry")
        await _must_exist(db, Location, p.org_id, data.location_id, "Location")
        if data.parent_task_id:
            await _live(db, me, data.parent_task_id)
        t = await core.create(db, me, body, ids, primary, source="api")
        await _audited(db, p, "task.create", "task", t.id, title=t.title)
        return {"data": core.task_data(t)}
    return await _idempotent(db, p, idempotency_key, "POST /v2/tasks", data, run)


@router.patch("/tasks/{tid}", summary="Update a task",
              description="Only the fields sent change. `status: done` completes it (as POST …/complete). "
                          "Scope: `tasks:write` (or `write`).",
              responses=_ok({"data": _TASK_EX}, _ONE))
async def update_task(tid: str, data: TaskPatchIn, db: AsyncSession = Depends(get_db),
                      p: ApiPrincipal = W("tasks")):
    me = _actor(p)
    t = await _live(db, me, tid)
    sent = data.model_dump(exclude_unset=True)
    await _check_people(db, p.org_id, (sent.get("assignee_ids") or []) + [sent.get("assigned_to_id")])
    await _must_exist(db, Client, p.org_id, sent.get("client_id") or None, "Contact")
    t = await core.update(db, me, t, core.TaskPatch(**sent))
    await _audited(db, p, "task.update", "task", t.id, fields=sorted(sent))
    return {"data": core.task_data(t)}


@router.post("/tasks/{tid}/complete", summary="Complete a task",
             description="Marks it done. Completing a task that is already done changes nothing. "
                         "Scope: `tasks:write` (or `write`).",
             responses=_ok({"data": {**_TASK_EX, "status": "done", "completed_at": "2026-10-27T15:12:00Z",
                                     "completed_on_time": True}}, _ONE))
async def complete_task(tid: str, db: AsyncSession = Depends(get_db), p: ApiPrincipal = W("tasks"),
                        idempotency_key: Optional[str] = _idem_h()):
    async def run():
        me = _actor(p)
        t = await _live(db, me, tid)
        if t.status != "done":
            t = await core.complete(db, me, t)
            await _audited(db, p, "task.complete", "task", t.id)
        return {"data": core.task_data(t)}
    return await _idempotent(db, p, idempotency_key, f"POST /v2/tasks/{tid}/complete", _NoBody(), run, status=200)
