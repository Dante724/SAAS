"""Wrong 2-step codes and wrong password re-checks, counted on the account (security fix wave PR B).

Owner decision 4 (secfix-RULES): about 5 tries per code with back-off, the lock is checked BEFORE
the code is, and nothing but a right code resets it. The counters live on ``employees`` (migration
sb01a), not in the rate limiter: the limiter can't be read before a guess is judged, has no reset,
and forgets everything on a cache flush.

2-step (sign-in, step-up, a key rotation's code): one count per account, whatever asked for the
code. Every 5th wrong code locks the account's 2-step for 15, 30, 60 minutes... (at most 24 hours);
the first lock emails the person (their password was right, so someone may have it). A count with no
miss for 24 hours starts again. Only a right code (or recovery code) resets it.

Password re-checks inside the app (turning 2-step off, changing your own email or password, setting
the Go PIN, confirming a key rotation without 2-step): wrong passwords are counted for 15 minutes
together with wrong sign-in passwords. The 5th wrong one, when it is a re-check, locks re-checks for
15 minutes and signs the person out everywhere (a stolen session can't keep guessing). Sign-in typos
alone never sign anyone out and never block sign-in (its own limiters cover it).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import case, update

from backend.models import Employee

MFA_TRIES = 5
PW_TRIES = 5
FIRST_LOCK = timedelta(minutes=15)
MAX_LOCK = timedelta(hours=24)
MFA_FORGET = timedelta(hours=24)
PW_WINDOW = timedelta(minutes=15)
PW_LOCK = timedelta(minutes=15)


def lock_for(count: int) -> Optional[timedelta]:
    """How long the count'th wrong code locks 2-step for (None: no lock at this count)."""
    if count < MFA_TRIES or count % MFA_TRIES:
        return None
    doublings = min(count // MFA_TRIES - 1, 7)          # 15 min x 2^7 already passes 24 h
    return min(FIRST_LOCK * (2 ** doublings), MAX_LOCK)


def _minutes(until: datetime, now: datetime) -> int:
    return max(1, int((until - now).total_seconds() + 59) // 60)


def _tries(k: int) -> str:
    return f"{k} {'try' if k == 1 else 'tries'} left"


def mfa_locked_message(minutes: int) -> str:
    return (f"Too many wrong codes. Wait {minutes} minutes, then try again with a new code from your "
            "authenticator app. Lost your phone? Use one of your recovery codes, or ask your shop owner "
            "to reset your 2-step.")


def assert_mfa_unlocked(emp: Employee, *, status: int = 429) -> None:
    """Raise while the account's 2-step is locked: checked before any code is looked at, so a
    right code doesn't get in either."""
    now = datetime.utcnow()
    until = getattr(emp, "mfa_locked_until", None)
    if until and until > now:
        mins = _minutes(until, now)
        raise HTTPException(status, mfa_locked_message(mins),
                            headers={"Retry-After": str(mins * 60), "X-MFA-Required": "1"})


async def record_mfa_failure(db, emp: Employee) -> tuple[str, bool]:
    """Count a wrong code. Returns (the sentence to show, whether this one locked 2-step). Commits:
    the count must stand even though the caller then refuses the request."""
    now = datetime.utcnow()
    stale = (Employee.mfa_last_fail_at.is_(None)) | (Employee.mfa_last_fail_at < now - MFA_FORGET)
    count = (await db.execute(
        update(Employee).where(Employee.id == emp.id)
        .values(mfa_fail_count=case((stale, 1), else_=Employee.mfa_fail_count + 1), mfa_last_fail_at=now)
        .returning(Employee.mfa_fail_count).execution_options(synchronize_session=False, skip_activity=True))).scalar_one()
    emp.mfa_fail_count, emp.mfa_last_fail_at = count, now
    lock = lock_for(count)
    if lock is None:
        await db.commit()
        left = MFA_TRIES - count % MFA_TRIES
        return (f"That code didn't match. Check the time on your phone and enter the newest code. "
                f"{_tries(left)} before a short wait."), False
    until = now + lock
    await db.execute(update(Employee).where(Employee.id == emp.id).values(mfa_locked_until=until)
                     .execution_options(synchronize_session=False, skip_activity=True))
    emp.mfa_locked_until = until
    from backend.services import audit
    await audit.record(db, org_id=emp.org_id, actor_id=emp.id, action="auth.mfa_locked",
                       entity_type="employee", entity_id=emp.id,
                       diff={"wrong_codes": count, "locked_minutes": int(lock.total_seconds() // 60)})
    await db.commit()
    if count == MFA_TRIES:          # the first lock in a run: the password was right, so warn them
        await _mail(emp, "Someone tried to sign in to your Teckli account",
                    "Your password was entered correctly, then the 2-step code was wrong 5 times. "
                    f"If this was you, wait {_minutes(until, now)} minutes. If not, change your password now: "
                    f"{_reset_link()}")
    return mfa_locked_message(_minutes(until, now)), True


async def reset_mfa(db, emp: Employee) -> None:
    """A right code: the count starts again. Caller commits."""
    if (emp.mfa_fail_count or 0) or emp.mfa_locked_until is not None:
        emp.mfa_fail_count, emp.mfa_locked_until, emp.mfa_last_fail_at = 0, None, None


# ── password re-checks ─────────────────────────────────────────────────────────────────────────────
def assert_pw_unlocked(emp: Employee) -> None:
    now = datetime.utcnow()
    until = getattr(emp, "pw_locked_until", None)
    if until and until > now:
        mins = _minutes(until, now)
        raise HTTPException(429, f"Too many wrong passwords. Wait {mins} minutes, then try again.",
                            headers={"Retry-After": str(mins * 60)})


async def record_pw_failure(db, emp: Employee, *, signed_in: bool) -> None:
    """Count a wrong password. At sign-in (signed_in=False) it only counts. Inside the app it then
    raises: 403 with the tries left, or, at the 5th, 429 after signing the person out everywhere."""
    now = datetime.utcnow()
    fresh = (Employee.pw_window_start.is_(None)) | (Employee.pw_window_start < now - PW_WINDOW)
    count = (await db.execute(
        update(Employee).where(Employee.id == emp.id)
        .values(pw_fail_count=case((fresh, 1), else_=Employee.pw_fail_count + 1),
                pw_window_start=case((fresh, now), else_=Employee.pw_window_start))
        .returning(Employee.pw_fail_count).execution_options(synchronize_session=False, skip_activity=True))).scalar_one()
    emp.pw_fail_count = count
    if not signed_in:
        await db.commit()
        return
    if count < PW_TRIES:
        await db.commit()
        raise HTTPException(403, f"That password isn't right. {_tries(PW_TRIES - count)}.")
    until = now + PW_LOCK
    await db.execute(update(Employee).where(Employee.id == emp.id)
                     .values(pw_locked_until=until, pw_fail_count=0, pw_window_start=None)
                     .execution_options(synchronize_session=False, skip_activity=True))
    emp.pw_locked_until, emp.pw_fail_count, emp.pw_window_start = until, 0, None
    from backend.services import audit
    from backend.services.sessions import sign_out_everywhere
    await audit.record(db, org_id=emp.org_id, actor_id=emp.id, action="auth.pw_locked",
                       entity_type="employee", entity_id=emp.id, diff={"wrong_passwords": count})
    await sign_out_everywhere(db, emp, actor_id=emp.id, reason="pw_lockout")
    await db.commit()
    msg = ("Too many wrong passwords, so we signed you out on all devices to keep your account safe. "
           "Sign in again, or reset your password if you've forgotten it.")
    await _mail(emp, "We signed you out of Teckli", f"{msg} If this wasn't you, reset your password: {_reset_link()}")
    raise HTTPException(429, msg, headers={"X-Signed-Out": "1"})


async def reset_pw(db, emp: Employee) -> None:
    """A right password: the count starts again. Caller commits."""
    if (emp.pw_fail_count or 0) or emp.pw_window_start is not None:
        emp.pw_fail_count, emp.pw_window_start = 0, None


async def recheck_password(db, emp: Employee, password: Optional[str]) -> None:
    """Re-check the signed-in person's password: refused at once while locked (before bcrypt),
    counted when wrong (services/lockout rules), the count reset when right."""
    from backend.services.auth import verify_password
    assert_pw_unlocked(emp)
    if await asyncio.to_thread(verify_password, password or "", emp.password_hash):
        await reset_pw(db, emp)
        return
    await record_pw_failure(db, emp, signed_in=True)


# ── email ──────────────────────────────────────────────────────────────────────────────────────────
def _reset_link() -> str:
    from backend.routers.auth import _link
    return _link("/reset-password")


async def _mail(emp: Employee, subject: str, body: str) -> None:
    from backend.services import notifications
    from backend.services.notification_rules import send_account_email
    await send_account_email(notifications.send_direct_email, emp.email, subject, body, what="security")
