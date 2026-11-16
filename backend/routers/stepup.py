"""POST /api/auth/step-up: "confirm it's you" (services/stepup.py)."""
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee
from backend.services import stepup
from backend.services.auth import get_current_employee

router = APIRouter(prefix="/api/auth", tags=["auth"])


class StepUpIn(BaseModel):
    password: Optional[str] = Field(None, max_length=200)
    code: Optional[str] = Field(None, max_length=40)       # the 2-step code, or a recovery code


@router.post("/step-up")
async def step_up(data: StepUpIn, request: Request, db: AsyncSession = Depends(get_db),
                  current: Employee = Depends(get_current_employee)):
    """The password (or the 2-step code when 2-step sign-in is on). Returns a token valid for 10
    minutes, sent back in the X-Step-Up header with the action that asked for it."""
    return await stepup.confirm(db, request, current, password=data.password, code=data.code)
