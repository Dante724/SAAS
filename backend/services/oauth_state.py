"""OAuth state for the integrations that send the browser to a provider and back (Gmail, Outlook,
QuickBooks): bound to the browser that pressed Connect (security wave PR F, audit public.md F5).

The callbacks are unauthenticated (the provider's redirect carries no Bearer token), and they used
to trust the ``state`` alone. A shop admin could press Connect, take the provider URL (which
already carried a valid state) and get someone else to open it: that person's mailbox or
QuickBooks company was then attached to the admin's shop.

Now ``begin`` makes a random one-time state, keeps only its SHA-256 in ``oauth_states`` with the
person, their shop, their signed-in session (the JWT ``sid``) and the hash of a second random value
set as an HttpOnly cookie on the browser that pressed Connect. ``consume`` accepts the state once,
within settings.OAUTH_STATE_TTL_MIN minutes, only from that browser, while that person is still
active, still signed in on that session and still allowed to manage settings. Anything else is a
plain 400. Redirect URIs are unchanged.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, select

from backend.config import settings
from backend.services.dates import now_utc

OAUTH_MESSAGE = ("This connection link has expired or was opened in a different browser. "
                 "Go back to Settings › Integrations and press Connect again.")
PROVIDERS = ("gmail", "outlook", "qbo")
COOKIE_PATH = "/api/integrations"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def cookie_name(provider: str) -> str:
    return f"tekly_oauth_{provider}"


def _refuse() -> HTTPException:
    return HTTPException(400, OAUTH_MESSAGE)


async def begin(db, request: Request, response: Response, current, provider: str, target_id: str | None) -> str:
    """Start a Connect: returns the state to put in the provider URL, sets the browser cookie."""
    from backend.models import OAuthState
    assert provider in PROVIDERS
    sid = getattr(request.state, "sid", None)
    if not sid:     # a token without a session (API keys never reach these routes)
        raise HTTPException(400, "Sign in again, then press Connect.")
    state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = now_utc()
    db.add(OAuthState(state_hash=_hash(state), provider=provider, org_id=current.org_id, employee_id=current.id,
                      session_sid=str(sid)[:64], browser_hash=_hash(browser), target_id=target_id,
                      created_at=now, expires_at=now + timedelta(minutes=int(settings.OAUTH_STATE_TTL_MIN))))
    # SameSite=Lax: the provider sends the browser back with a top-level GET, which carries it.
    response.set_cookie(cookie_name(provider), browser, max_age=int(settings.OAUTH_STATE_TTL_MIN) * 60,
                        httponly=True, samesite="lax", secure=settings.is_deployed, path=COOKIE_PATH)
    return state


async def consume(db, request: Request, state: str, provider: str | None = None):
    """The OAuthState behind a callback's state, checked and marked used; 400 otherwise.
    `provider`: the one the callback serves (None: the email callback, gmail or outlook)."""
    from backend.models import AuthSession, Employee, OAuthState
    if not state or len(state) > 200:
        raise _refuse()
    q = select(OAuthState).where(OAuthState.state_hash == _hash(state)).execution_options(skip_tenant_filter=True)
    if db.bind.dialect.name == "postgresql":
        q = q.with_for_update()
    st = (await db.execute(q)).scalar_one_or_none()
    if st is None or st.used_at is not None or st.expires_at <= now_utc():
        raise _refuse()
    if provider is not None and st.provider != provider:
        raise _refuse()
    if provider is None and st.provider not in ("gmail", "outlook"):
        raise _refuse()
    cookie = request.cookies.get(cookie_name(st.provider)) or ""
    if not cookie or not hmac.compare_digest(_hash(cookie), st.browser_hash):
        raise _refuse()
    # Single use from here on, whatever the remaining checks say.
    st.used_at = now_utc()
    from backend.db.tenancy import set_tenant
    set_tenant(db, st.org_id)
    emp = (await db.execute(select(Employee).where(Employee.id == st.employee_id,
                                                   Employee.org_id == st.org_id))).scalar_one_or_none()
    sess = (await db.execute(select(AuthSession.revoked_at).where(AuthSession.sid == st.session_sid))).first()
    ok = emp is not None and emp.active and sess is not None and sess[0] is None
    if ok:
        from backend.services.auth import has_perm
        ok = await has_perm(db, emp, "can_manage_settings")
    if ok:
        from backend.services.org_live import org_id_is_live
        ok = await org_id_is_live(db, st.org_id)
    if not ok:
        await db.commit()       # the state is spent
        raise _refuse()
    return st


def clear_cookie(response: Response, provider: str) -> None:
    response.delete_cookie(cookie_name(provider), path=COOKIE_PATH)


async def purge_expired(db) -> int:
    """Housekeeping: states more than a day past their expiry."""
    from backend.models import OAuthState
    res = await db.execute(delete(OAuthState).where(OAuthState.expires_at < now_utc() - timedelta(days=1))
                           .execution_options(skip_tenant_filter=True, skip_activity=True))
    await db.commit()
    return res.rowcount or 0
