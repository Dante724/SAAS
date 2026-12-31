"""Task templates — personal and shared presets that pre-fill the create-task form."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, TaskTemplate
from backend.services.auth import get_current_employee
from backend.services.dates import now_utc

router = APIRouter(prefix="/staff/task-templates", tags=["task-templates"])


class TemplateIn(BaseModel):
    name: str
    title: str = ""
    description: Optional[str] = None
    description_html: Optional[str] = None
    priority: int = 0
    location_id: Optional[str] = None
    assignee_ids: Optional[list[str]] = None
    is_personal: bool = False


class TemplatePatch(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    description_html: Optional[str] = None
    priority: Optional[int] = None
    location_id: Optional[str] = None
    assignee_ids: Optional[list[str]] = None
    is_personal: Optional[bool] = None


def _ser(t: TaskTemplate) -> dict:
    return {
        "id": t.id, "name": t.name, "title": t.title,
        "description": t.description, "description_html": t.description_html,
        "priority": t.priority, "location_id": t.location_id,
        "assignee_ids": list(t.assignee_ids or []),
        "owner_id": t.owner_id, "active": t.active,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


@router.get("")
async def list_templates(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(
        select(TaskTemplate).where(
            TaskTemplate.org_id == current.org_id,
            TaskTemplate.active == True,
            or_(TaskTemplate.owner_id.is_(None), TaskTemplate.owner_id == current.id),
        ).order_by(TaskTemplate.name)
    )).scalars().all()
    return {"items": [_ser(r) for r in rows]}


@router.post("", status_code=201)
async def create_template(
    data: TemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = TaskTemplate(
        org_id=current.org_id,
        owner_id=current.id if data.is_personal else None,
        name=data.name, title=data.title,
        description=data.description, description_html=data.description_html,
        priority=data.priority, location_id=data.location_id,
        assignee_ids=data.assignee_ids or [],
        created_at=now_utc(),
    )
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return _ser(t)


@router.patch("/{template_id}")
async def update_template(
    template_id: str,
    data: TemplatePatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = (await db.execute(
        select(TaskTemplate).where(
            TaskTemplate.id == template_id,
            TaskTemplate.org_id == current.org_id,
        )
    )).scalar_one_or_none()
    if not t:
        raise HTTPException(404)
    for f in ("name", "title", "description", "description_html", "priority", "location_id", "assignee_ids"):
        v = getattr(data, f)
        if v is not None:
            setattr(t, f, v)
    if data.is_personal is not None:
        t.owner_id = current.id if data.is_personal else None
    await db.commit()
    await db.refresh(t)
    return _ser(t)


@router.delete("/{template_id}")
async def delete_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = (await db.execute(
        select(TaskTemplate).where(
            TaskTemplate.id == template_id,
            TaskTemplate.org_id == current.org_id,
        )
    )).scalar_one_or_none()
    if not t:
        raise HTTPException(404)
    t.active = False
    await db.commit()
    return {"ok": True}


@router.post("/{template_id}/apply", status_code=201)
async def apply_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = (await db.execute(
        select(TaskTemplate).where(
            TaskTemplate.id == template_id,
            TaskTemplate.org_id == current.org_id,
            TaskTemplate.active == True,
        )
    )).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Template not found or inactive")
    from backend.services import tasks_core as core
    data = core.TaskIn(
        title=t.title, description=t.description, description_html=t.description_html,
        priority=t.priority, location_id=t.location_id,
        assignee_ids=list(t.assignee_ids or []),
    )
    ids, primary = await core.prepare_create(db, current, data)
    task = await core.create(db, current, data, ids, primary, source="template")
    return await core.shown(db, current, task)
