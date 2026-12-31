"""Task templates — personal and shared presets that pre-fill the create-task form."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, TaskTemplate
from backend.services.auth import get_current_employee, has_perm
from backend.services.dates import now_utc
from backend.services.html_clean import clean_template_html

router = APIRouter(prefix="/api/task-templates", tags=["task-templates"])


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    title: str = Field("", max_length=500)
    description: Optional[str] = None
    description_html: Optional[str] = None
    priority: int = 0
    location_id: Optional[str] = None
    assignee_ids: Optional[list[str]] = None
    is_personal: bool = False


class TemplatePatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    title: Optional[str] = Field(None, max_length=500)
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


async def _mine(db: AsyncSession, current: Employee, template_id: str) -> TaskTemplate:
    """A template this person may use: a shared one, or their own."""
    t = (await db.execute(select(TaskTemplate).where(
        TaskTemplate.id == template_id, TaskTemplate.org_id == current.org_id,
        TaskTemplate.active == True,    # noqa: E712
        or_(TaskTemplate.owner_id.is_(None), TaskTemplate.owner_id == current.id)))).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Template not found")
    return t


async def _may_write(db: AsyncSession, current: Employee, *, personal: bool) -> None:
    """Anyone keeps their own templates; the shop's shared ones are for people who assign work."""
    if not personal and not await has_perm(db, current, "can_assign_staff"):
        raise HTTPException(403, "Your role can't change shared task templates. Keep it as a personal one.")


async def _check_location(db: AsyncSession, current: Employee, location_id: Optional[str]) -> None:
    if location_id:
        from backend.services.auth import check_location_access
        await check_location_access(db, current, location_id)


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
    await _may_write(db, current, personal=data.is_personal)
    await _check_location(db, current, data.location_id)
    t = TaskTemplate(
        org_id=current.org_id,
        owner_id=current.id if data.is_personal else None,
        name=data.name, title=data.title,
        description=data.description, description_html=clean_template_html(data.description_html) or None,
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
    t = await _mine(db, current, template_id)
    await _may_write(db, current, personal=t.owner_id is not None)
    if data.is_personal is not None:
        await _may_write(db, current, personal=data.is_personal)
    await _check_location(db, current, data.location_id)
    if data.description_html is not None:
        data.description_html = clean_template_html(data.description_html)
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
    t = await _mine(db, current, template_id)
    await _may_write(db, current, personal=t.owner_id is not None)
    t.active = False
    await db.commit()
    return {"ok": True}


@router.post("/{template_id}/apply", status_code=201)
async def apply_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    t = await _mine(db, current, template_id)
    from backend.services import tasks_core as core
    data = core.TaskIn(
        title=t.title, description=t.description, description_html=t.description_html,
        priority=t.priority, location_id=t.location_id,
        assignee_ids=list(t.assignee_ids or []),
    )
    ids, primary = await core.prepare_create(db, current, data)
    task = await core.create(db, current, data, ids, primary, source="template")
    return await core.shown(db, current, task)
