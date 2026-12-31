"""Tasks upgrade — personal task templates.

A small per-person library of reusable task boilerplate: a title and an optional rich description
(ProseMirror doc, validated like a task's). Personal this round — every query is scoped to the
signed-in employee, so nobody sees or touches someone else's. Applying a template to a task
(POST /api/tasks/{id}/apply-template) lives on the tasks router.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, TaskTemplate
from backend.services.auth import get_current_employee
from backend.services.task_doc import coerce_doc

router = APIRouter(prefix="/api/task-templates", tags=["tasks"])


def _ser(t: TaskTemplate) -> dict:
    return {"id": t.id, "title": t.title, "description_doc": t.description_doc,
            "created_at": t.created_at.isoformat() if t.created_at else None}


async def _own(db: AsyncSession, current: Employee, template_id: str) -> TaskTemplate:
    tpl = (await db.execute(select(TaskTemplate).where(
        TaskTemplate.id == template_id, TaskTemplate.org_id == current.org_id,
        TaskTemplate.owner_employee_id == current.id))).scalar_one_or_none()
    if tpl is None:
        raise HTTPException(404, "Template not found")
    return tpl


class TemplateIn(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    description_doc: Optional[dict] = None


class TemplatePatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description_doc: Optional[dict] = None


@router.get("")
async def list_templates(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(select(TaskTemplate).where(
        TaskTemplate.org_id == current.org_id, TaskTemplate.owner_employee_id == current.id)
        .order_by(TaskTemplate.title, TaskTemplate.created_at, TaskTemplate.id))).scalars().all()
    return {"items": [_ser(t) for t in rows]}


@router.post("", status_code=201)
async def create_template(
    data: TemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    doc = coerce_doc(data.description_doc)   # validate the rich doc up front (422 before any write)
    t = TaskTemplate(org_id=current.org_id, owner_employee_id=current.id,
                     title=data.title.strip(), description_doc=doc)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return _ser(t)


@router.patch("/{template_id}")
async def update_template(
    template_id: str, data: TemplatePatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    tpl = await _own(db, current, template_id)
    if data.title is not None:
        tpl.title = data.title.strip()
    if "description_doc" in data.model_fields_set:
        tpl.description_doc = coerce_doc(data.description_doc)
    await db.commit()
    await db.refresh(tpl)
    return _ser(tpl)


@router.delete("/{template_id}")
async def delete_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    tpl = await _own(db, current, template_id)
    await db.delete(tpl)
    await db.commit()
    return {"ok": True}
