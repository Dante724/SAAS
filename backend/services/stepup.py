"""Step-up: "confirm it's you" before a sensitive action, plus the Teckli Go payment PIN.

PR E built the prompt (whole-shop exports, owner call E1); PR B extends it in place (API-key rotation
and full-access keys, owner decision 2; the account lockouts, owner decision 4; the Go PIN, B3).

The prompt: the password, or the 2-step code when 2-step sign-in is on. POST /api/auth/step-up
(routers/stepup.py) gives a short token (10 minutes) the app sends back in the X-Step-Up header. The
token is bound to the person AND to this sign-in (its session id), and it carries a `typ` claim, so it
can never be used as a session (services/auth.get_current_employee refuses any token with a `typ`).

Limits:
- 5 prompts per 15 minutes, counted BEFORE the password or code is checked (PR E).
- A 2-step code is judged in one place (``verify_second_factor``: each TOTP step once, or an unused
  recovery code), and every miss, from sign-in, this prompt or a key rotation, counts toward the
  account's 2-step lock (services/lockout, PR B), which is also checked before the code is.
- A password here is an in-app re-check (services/lockout.recheck_password): counted with sign-in
  failures; the 5th wrong one signs the person out everywhere.

``require_fresh_mfa`` (PR B) is the check for an API-key rotation or a full-access key. Any of these
count: a step-up token in X-Step-Up; the 2-step code (or, without 2-step during the beta, the password:
owner call B2) in the same request; or a 2-step code on this sign-in in the last 10 minutes (a 2-step
sign-in, or a step-up with the code).

The Go payment PIN (finding L1, owner call B3): a right PIN marks the sign-in fresh for 5 minutes, and
every request from that phone while it's fresh pushes it forward, like the app's own idle rule
(frontend go/lib/idle.ts). Money routes refuse a Go sign-in whose person has a PIN and isn't fresh.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import or_, select, update

from backend.config import settings
from backend.models import AuthSession, Employee, Organisation
from backend.services import lockout
from backend.services.auth import get_current_employee

TTL_SECONDS = 600
TYP = "step_up"
HEADER = "X-Step-Up"
TRIES, WINDOW = 5, 900
REQUIRED = "Confirm it's you to export. Enter your password (or your 2-step code) and try again."
WRONG_PASSWORD = "That password isn't right. Try again."
WRONG_CODE = "That 2-step code didn't work. Enter the current code from your app, or a recovery code."
CODE_NEEDED = "2-step sign-in is on for your account: enter the code from your app."

FRESH_MFA = timedelta(seconds=TTL_SECONDS)   # a 2-step code on this sign-in counts for 10 minutes
PIN_IDLE = timedelta(minutes=5)              # go/lib/idle.ts RECHECK_MS
PIN_SLIDE_EVERY = timedelta(seconds=60)      # at most one write a minute per phone


# ── the step-up token (PR E) ───────────────────────────────────────────────────────────────────────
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


def has_token(request: Optional[Request], current) -> bool:
    if request is None:
        return False
    claims = _claims(request.headers.get(HEADER))
    return bool(claims and claims.get("sub") == current.id and claims.get("sid") == getattr(request.state, "sid", None))


def is_stepped_up(request: Request, current) -> bool:
    if has_token(request, current):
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
        lockout.assert_mfa_unlocked(current)                   # the account's 2-step lock (PR B)
        if not (code or "").strip():
            raise HTTPException(401, CODE_NEEDED)
        if not await verify_second_factor(db, current, code.strip()):
            msg, locked = await lockout.record_mfa_failure(db, current)
            raise HTTPException(429 if locked else 401, msg if locked else WRONG_CODE)
        await lockout.reset_mfa(db, current)
        await _stamp_mfa(db)
    else:
        if not password:
            raise HTTPException(401, WRONG_PASSWORD)
        await lockout.recheck_password(db, current, password)  # 403 tries left / 429 signed out (PR B)
    from backend.services.audit import record
    await record(db, org_id=current.org_id, actor_id=current.id, action="auth.step_up",
                 entity_type="employee", entity_id=current.id,
                 diff={"via": "mfa" if current.mfa_enabled else "password"})
    await db.commit()
    return {"step_up_token": issue(current.id, getattr(request.state, "sid", None)),
            "expires_in": TTL_SECONDS}


# ── the second factor, judged in one place (PR B) ───────────────────────────────────────────────────
async def verify_second_factor(db, emp: Employee, code: str) -> bool:
    """Is this a right TOTP code (each step once) or an unused recovery code? Does NOT count or
    lock: callers check the lock first and call lockout.record_mfa_failure on False."""
    from backend.services.crypto import decrypt
    from backend.services.mfa import consume_recovery_code, verify_step
    code = (code or "").strip()
    if not code or not emp.mfa_secret:
        return False
    step = verify_step(decrypt(emp.mfa_secret), code)
    if step is not None and emp.mfa_last_step is not None and step <= emp.mfa_last_step:
        step = None                                            # each code works once
    if step is not None:
        # A conditional UPDATE: two requests racing with one intercepted code can't both pass.
        res = await db.execute(update(Employee).where(
            Employee.id == emp.id, or_(Employee.mfa_last_step.is_(None), Employee.mfa_last_step < step),
        ).values(mfa_last_step=step).execution_options(synchronize_session=False))
        if res.rowcount == 1:
            emp.mfa_last_step = step
            return True
    used, remaining = await asyncio.to_thread(consume_recovery_code, emp.mfa_recovery_codes, code)
    if used:
        emp.mfa_recovery_codes = remaining
        return True
    return False


def _info(db) -> dict:
    return getattr(db, "sync_session", db).info


def current_sid(db) -> Optional[str]:
    """The signed-in session's id (get_current_employee puts it on the db session)."""
    return _info(db).get("auth_sid")


async def _session(db) -> Optional[AuthSession]:
    sid = current_sid(db)
    if not sid:
        return None
    return (await db.execute(select(AuthSession).where(AuthSession.sid == sid))).scalar_one_or_none()


async def _stamp_mfa(db) -> None:
    sess = await _session(db)
    if sess is not None:
        sess.mfa_verified_at = datetime.utcnow()


def _need(code: str, message: str, status: int = 403, headers=None) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message}, headers=headers)


async def check_code(db, emp: Employee, code: str, *, status: int = 403) -> None:
    """A 2-step code typed with an action: refused while locked, counted when wrong, and on a hit
    the sign-in is stamped fresh. Caller commits."""
    try:
        lockout.assert_mfa_unlocked(emp)
    except HTTPException as e:
        raise _need("mfa_locked", e.detail, 429, e.headers)
    if not await verify_second_factor(db, emp, code):
        msg, locked = await lockout.record_mfa_failure(db, emp)
        raise _need("mfa_locked" if locked else "mfa_code_wrong", msg, 429 if locked else status)
    await lockout.reset_mfa(db, emp)
    await _stamp_mfa(db)


async def require_fresh_mfa(db, current: Employee, *, code: Optional[str], password: Optional[str],
                            what: str, request: Optional[Request] = None) -> str:
    """Prove it's you before `what` ("rotate an API key"). Returns how: "step_up" (an X-Step-Up
    token), "mfa_code", "session" (a 2-step code on this sign-in in the last 10 minutes) or
    "password". Raises 403 with a code the screen can act on: mfa_step_up_required, mfa_code_wrong,
    password_required, password_wrong, mfa_enrollment_required."""
    if has_token(request, current):
        return "step_up"
    if current.mfa_enabled and current.mfa_secret:
        if (code or "").strip():
            await check_code(db, current, code)
            return "mfa_code"
        sess = await _session(db)
        if sess is not None and sess.mfa_verified_at and datetime.utcnow() - sess.mfa_verified_at <= FRESH_MFA:
            return "session"
        raise _need("mfa_step_up_required", f"Enter the 6-digit code from your authenticator app to {what}.")
    required = (await db.execute(select(Organisation.require_mfa).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    if required:
        raise _need("mfa_enrollment_required",
                    f"To {what}, first turn on 2-step sign-in in Settings > Security. It takes a minute.")
    if not password:
        raise _need("password_required", f"Enter your password to {what}.")
    try:
        await lockout.recheck_password(db, current, password)
    except HTTPException as e:
        raise _need("password_wrong" if e.status_code == 403 else "password_locked", e.detail,
                    e.status_code, e.headers)
    return "password"


# ── the Go payment PIN (PR B) ──────────────────────────────────────────────────────────────────────
async def mark_pin_fresh(db) -> None:
    sid = current_sid(db)
    if sid:
        await db.execute(update(AuthSession).where(AuthSession.sid == sid)
                         .values(pin_fresh_until=datetime.utcnow() + PIN_IDLE))


async def slide_pin(db, sid: str, client: Optional[str], fresh_until: Optional[datetime]) -> None:
    """A request from a Go phone whose PIN is fresh keeps it fresh (the app's idle rule): the window
    moves to 5 minutes from now, written at most once a minute. Lapsed stays lapsed."""
    if client != "go" or fresh_until is None:
        return
    now = datetime.utcnow()
    if fresh_until <= now or fresh_until - now > PIN_IDLE - PIN_SLIDE_EVERY:
        return
    await db.execute(update(AuthSession).where(AuthSession.sid == sid, AuthSession.pin_fresh_until > now)
                     .values(pin_fresh_until=now + PIN_IDLE))
    await db.commit()


async def assert_payment_pin(db, current) -> None:
    """Refuse money (a payment, a pay link) from a Teckli Go sign-in whose person has a PIN but
    hasn't entered it lately. Web sessions and people without a PIN: no change."""
    if not getattr(current, "pin_hash", None):
        return
    sid = current_sid(db)
    if not sid:
        return
    row = (await db.execute(select(AuthSession.client, AuthSession.pin_fresh_until)
                            .where(AuthSession.sid == sid))).first()
    if row is None or row[0] != "go":
        return
    if row[1] is not None and row[1] > datetime.utcnow():
        return
    raise _need("pin_required", "Enter your PIN to take this payment.")
