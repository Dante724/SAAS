"""Step-up: "confirm it's you" before a sensitive action (PR E: whole-shop exports, owner call E1).

One prompt: the password, or the 2-step code when 2-step sign-in is on. It gives a short token
(10 minutes) the app sends back in the X-Step-Up header. The token is bound to the person AND to
this sign-in (its session id), and it carries a `typ` claim, so it can never be used as a session
(services/auth.get_current_employee refuses any token with a `typ`).

Small surface on purpose: `require_step_up()` (a dependency) and POST /api/auth/step-up
(routers/stepup.py). PR B adds fresh 2FA for API-key rotation; the two may need reconciling.

Limits (owner decision 4): 5 tries per 15 minutes, counted BEFORE the password or code is checked
(so the lock holds even for a right answer); a wrong 2-step code also counts toward the shared
"mfa_fail" limit sign-in uses, and a code is accepted once (mfa_last_step replay guard).
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request

from backend.config import settings
from backend.services.auth import get_current_employee

TTL_SECONDS = 600
TYP = "step_up"
HEADER = "X-Step-Up"
TRIES, WINDOW = 5, 900
REQUIRED = "Confirm it's you to export. Enter your password (or your 2-step code) and try again."
WRONG_PASSWORD = "That password isn't right. Try again."
WRONG_CODE = "That 2-step code didn't work. Enter the current code from your app, or a recovery code."
CODE_NEEDED = "2-step sign-in is on for your account: enter the code from your app."


def issue(employee_id: str, sid: Optional[str]) -> str:
    now = int(time.time())
    return jwt.encode({"typ": TYP, "sub": employee_id, "sid": sid, "iat": now, "exp": now + TTL_SECONDS},
                      settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _claims(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        return None
    return claims if claims.get("typ") == TYP else None


def fresh_sign_in(request: Request) -> bool:
    auth_time = getattr(request.state, "auth_time", None)
    return auth_time is not None and time.time() - int(auth_time) <= TTL_SECONDS


def is_stepped_up(request: Request, current) -> bool:
    claims = _claims(request.headers.get(HEADER))
    if claims and claims.get("sub") == current.id and claims.get("sid") == getattr(request.state, "sid", None):
        return True
    # No password and no 2-step code to ask for (an account that signs in another way): a sign-in in
    # the last 10 minutes is the confirmation.
    return not current.password_hash and not current.mfa_enabled and fresh_sign_in(request)


def require_step_up():
    async def _dep(request: Request, current=Depends(get_current_employee)):
        if not is_stepped_up(request, current):
            from backend.services.owned import problem
            raise problem(403, REQUIRED, code="step_up_required")
        return current
    return _dep


async def confirm(db, request: Request, current, *, password: Optional[str], code: Optional[str]) -> dict:
    """Check the one prompt and return the step-up token."""
    from backend.services.ratelimit import aenforce
    await aenforce("step_up", current.id, TRIES, WINDOW)       # the lock, checked before anything else
    if current.mfa_enabled and current.mfa_secret:
        if not (code or "").strip():
            raise HTTPException(401, CODE_NEEDED)
        if not await _code_ok(db, current, code.strip()):
            await aenforce("mfa_fail", current.id, 5, 900)     # the counter sign-in uses
            raise HTTPException(401, WRONG_CODE)
    else:
        from backend.services.auth import verify_password
        if not password or not await asyncio.to_thread(verify_password, password, current.password_hash):
            raise HTTPException(401, WRONG_PASSWORD)
    from backend.services.audit import record
    await record(db, org_id=current.org_id, actor_id=current.id, action="auth.step_up",
                 entity_type="employee", entity_id=current.id,
                 diff={"via": "mfa" if current.mfa_enabled else "password"})
    await db.commit()
    return {"step_up_token": issue(current.id, getattr(request.state, "sid", None)),
            "expires_in": TTL_SECONDS}


async def _code_ok(db, current, code: str) -> bool:
    from sqlalchemy import or_, update

    from backend.models import Employee
    from backend.services.crypto import decrypt
    from backend.services.mfa import consume_recovery_code, verify_step
    step = verify_step(decrypt(current.mfa_secret), code)
    if step is not None and current.mfa_last_step is not None and step <= current.mfa_last_step:
        step = None                                            # each code works once
    if step is not None:
        res = await db.execute(update(Employee).where(
            Employee.id == current.id,
            or_(Employee.mfa_last_step.is_(None), Employee.mfa_last_step < step),
        ).values(mfa_last_step=step).execution_options(synchronize_session=False))
        if res.rowcount == 1:
            current.mfa_last_step = step
            return True
    used, remaining = await asyncio.to_thread(consume_recovery_code, current.mfa_recovery_codes, code)
    if used:
        current.mfa_recovery_codes = remaining
        return True
    return False
