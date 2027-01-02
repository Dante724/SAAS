from datetime import timedelta
from typing import Optional

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import PyJWTError as JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.db.database import get_db
from backend.models import Employee

# The password every staff account created from the React screen used to get (H1), and the demo
# seed's old passwords that the README published (launch QA F10). They're public knowledge, so they
# can never be set again and never open a session.
OLD_DEFAULT_PASSWORDS = frozenset({"changeme123", "admin123", "tech123"})


def is_old_default_password(password: str | None) -> bool:
    return (password or "") in OLD_DEFAULT_PASSWORDS

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")


# Build 144ai: hash with the `bcrypt` library directly rather than through passlib.
# passlib 1.7.4 (its last release) is incompatible with bcrypt 5.x — its backend
# self-test raises "password cannot be longer than 72 bytes" on import, which broke
# startup on fresh Python 3.13 installs. Calling bcrypt directly works on every
# bcrypt release and stays compatible with existing $2b$-format hashes.
def _pw_bytes(password: str) -> bytes:
    # bcrypt only considers the first 72 bytes; truncate to match (and to avoid the
    # ValueError bcrypt 5.x raises for longer inputs). This mirrors passlib's behaviour.
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(_pw_bytes(plain), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False

def norm_email(email: Optional[str]) -> str:
    """Emails are matched case-insensitively and stored lowercase: A@x.com and a@x.com used to
    be two different accounts."""
    return (email or "").strip().lower()


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """`auth_time` is when the user actually signed in. /refresh carries it forward, so a
    session can slide for at most REFRESH_TOKEN_EXPIRE_MINUTES — before, refreshing every day
    kept one sign-in (or one stolen token) alive forever."""
    import time
    import secrets as _secrets
    to_encode = data.copy()
    now = int(time.time())        # epoch seconds — JWT NumericDate, timezone-free
    auth_time = int(to_encode.setdefault("auth_time", now))
    # One id per sign-in, carried through /refresh like auth_time: logout revokes exactly this
    # session (revoked_sessions) without signing the user out on their other devices.
    to_encode.setdefault("sid", _secrets.token_urlsafe(12))
    ttl = int((expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)).total_seconds())
    session_end = auth_time + settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60
    to_encode.update({"exp": min(now + ttl, session_end)})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def session_expired(auth_time: Optional[int]) -> bool:
    import time
    if auth_time is None:
        return False
    return time.time() >= int(auth_time) + settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60

# While a user owes 2FA enrollment (their org requires it), only these API paths answer:
# enough to load who they are, enroll, refresh and sign out.
MFA_ENROLLMENT_PATHS = ("/api/mfa/", "/api/auth/me", "/api/auth/refresh", "/api/auth/logout")


# One reply for a disabled person and a suspended shop, so it says nothing about which it is.
def account_off_message() -> str:
    return ("This account can't sign in right now. Please contact your shop owner or Teckli "
            f"support ({settings.SUPPORT_EMAIL}).")


def subscription_ended_message() -> str:
    return f"Your Teckli subscription has ended. Please contact Teckli support ({settings.SUPPORT_EMAIL}) to renew."


def payment_overdue_message() -> str:
    return ("This shop's Teckli payment is overdue. The owner can pay in Settings → Billing; "
            "until then the shop is read-only.")


def assert_org_active(org, today=None, *, read_only_ok: bool = False) -> None:
    """Suspended orgs, and lapsed ones past their grace (services/org_live, owner decision 7), are
    locked out of every credential they hold — staff tokens and public-API keys alike.

    A shop held for an unpaid Stripe renewal (off_reason "unpaid") is not live, but its staff may
    still sign in read-only (services/billing.state refuses their writes): staff sign-in and staff
    tokens pass ``read_only_ok=True``. Every other credential (public-API keys) stays refused."""
    from backend.services.org_live import off_reason
    reason = off_reason(org, today)
    if reason == "unpaid":
        if read_only_ok:
            return
        raise HTTPException(status_code=403, detail=payment_overdue_message())
    if reason == "suspended":
        # The admin panel can leave the shop a message ("Payment overdue, call us on ..."); without
        # one, the same reply as a disabled person, so it says nothing about which it is.
        msg = (getattr(org, "suspend_message", None) or "").strip()
        raise HTTPException(status_code=403, detail=msg or account_off_message())
    if reason == "lapsed":
        raise HTTPException(status_code=403, detail=subscription_ended_message())


async def get_current_employee(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> Employee:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        employee_id: str = payload.get("sub")
        if employee_id is None:
            raise credentials_exception
        # Special-purpose tokens (e.g. the device-limit "pick a device to sign out" token) are
        # never a session.
        if payload.get("typ"):
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    # The role rides along in the same query so the cost-redaction decision is made here, once,
    # instead of by the middleware opening a second session after the endpoint.
    from backend.models import Role
    row = (await db.execute(select(Employee, Role).outerjoin(Role, Role.id == Employee.role_id)
                            .where(Employee.id == employee_id))).first()
    employee, role = (row[0], row[1]) if row else (None, None)
    if employee is None or not employee.active:
        raise credentials_exception
    # The flush-time tenant guard (db/tenancy.py) refuses writes to another shop's rows.
    db.sync_session.info["tenant_org"] = employee.org_id
    # Remembered for response-level rules (cost redaction in main.py) without re-reading the token.
    request.state.employee_id = employee.id
    request.state.employee_role_id = employee.role_id
    # PR E: which sign-in this is and when it happened, for "confirm it's you" (services/stepup)
    request.state.sid, request.state.auth_time = payload.get("sid"), payload.get("auth_time")
    if employee.role_id:
        from backend.services.permissions import role_allows
        from backend.services.redact import COST_PERM
        request.state.can_see_costs = role is not None and role_allows(role, COST_PERM)
    else:
        # No role: the shop owner sees everything, a roleless invitee nothing.
        request.state.can_see_costs = await is_shop_owner(db, employee)
    # Lost-device logout: a token carrying a stale version is rejected. Tokens
    # minted before this feature have no "tv" claim and stay valid until expiry.
    tv = payload.get("tv")
    if tv is not None and int(tv) != int(employee.token_version or 0):
        raise credentials_exception
    # Signed out on this device (POST /logout): the token stays mathematically valid until it
    # expires, so the session id is checked against the revocation list.
    sid = payload.get("sid")
    request.state.sid = sid      # PR F: OAuth states are bound to this signed-in session
    if sid:
        from backend.models import AuthSession, RevokedSession
        dev = (await db.execute(select(AuthSession.revoked_at, AuthSession.last_seen_at,
                                       AuthSession.client, AuthSession.pin_fresh_until)
                                .where(AuthSession.sid == sid))).first()
        if dev is not None:
            # Signed out from "Signed-in devices" (by them, an admin, or to make room at the limit).
            if dev[0] is not None:
                raise credentials_exception
            # PR B: which sign-in this is (a fresh 2-step code, the Go payment PIN: services/stepup).
            db.sync_session.info["auth_sid"] = sid
            from backend.services.sessions import touch
            await touch(db, sid, dev[1])
            from backend.services.stepup import slide_pin
            await slide_pin(db, sid, dev[2], dev[3])
        elif (await db.execute(select(RevokedSession.sid).where(RevokedSession.sid == sid))).first():
            # Tokens from before devices were tracked: still honour a sign-out.
            raise credentials_exception
    # Build 144do (security): enforce org lifecycle + employee access window on
    # EVERY request, not just at login. Previously a suspended/expired org's
    # existing tokens stayed valid for up to the 24h token lifetime ("instant
    # suspension" wasn't instant). Fail-closed: block suspended/expired orgs and
    # out-of-window employees. Platform admins use a separate identity and are
    # unaffected.
    from backend.models import Organisation
    from backend.services.dates import platform_today
    org = (await db.execute(select(Organisation).where(
        Organisation.id == employee.org_id))).scalar_one_or_none()
    today = platform_today()   # platform-set dates: UTC, not the tenant-controlled timezone
    assert_org_active(org, today, read_only_ok=True)   # an unpaid shop: read-only (below)
    # Subscription: a read-only shop (trial over, cancelled, unpaid) can't write, and Pro
    # routes need Pro — one gate for every staff route (services/billing.py).
    from backend.services.billing import enforce_request
    enforce_request(org, request, today)
    if (employee.access_start and employee.access_start > today) or \
       (employee.access_end and employee.access_end < today):
        raise HTTPException(status_code=403, detail="Your access is outside its allowed dates.")
    # Org-mandated 2FA is enforced here, on every request — not just flagged at login for the
    # client to (maybe) act on. Checked per request so tokens issued earlier are covered too.
    if org is not None and getattr(org, "require_mfa", False) and not employee.mfa_enabled:
        if not request.url.path.startswith(MFA_ENROLLMENT_PATHS):
            raise HTTPException(status_code=403, detail="Set up two-factor authentication to continue.",
                                headers={"X-MFA-Enrollment-Required": "1"})
    # Who is acting on this request's session: backend/db/actors.py stamps it on discounts,
    # refunds and drawer closes, whichever route makes them.
    db.info["actor_id"] = employee.id
    # Audit SEC-02: the role's cashbox restriction rides on the session, so post_transaction and
    # the cash reads enforce it on every route (services/scoping). The owner is never restricted.
    from backend.services import scoping
    allowed = scoping.allowed_accounts(role) if role is not None else None
    if allowed is not None and await is_shop_owner(db, employee):
        allowed = None
    scoping.bind_account_scope(db, allowed)
    return employee


async def is_shop_owner(db: AsyncSession, employee: Employee) -> bool:
    """The shop's creator (organisations.owner_id). Their sign-up role is an explicit
    allow-list, so without this a permission added later would lock the owner out of it."""
    from backend.models import Organisation
    owner_id = (await db.execute(select(Organisation.owner_id).where(
        Organisation.id == employee.org_id))).scalar_one_or_none()
    return bool(owner_id) and owner_id == employee.id


async def assert_not_self(db: AsyncSession, current: Employee, employee_id: str, what: str) -> None:
    """Separation of duties for pay: nobody approves, rewards or pays themself — except the
    owner, who answers to no one in their own shop."""
    if employee_id == current.id and not await is_shop_owner(db, current):
        raise HTTPException(403, f"You can't {what}. Ask the owner or another manager.")


async def has_perm(db: AsyncSession, employee: Employee, perm_key: str) -> bool:
    """Does this person's role grant the permission? (services/permissions.role_allows.)
    The shop owner has every permission. Anyone else with no role has none: an invitee
    accepted without a role used to be treated as the owner."""
    if getattr(employee, "api_key_id", None) and not getattr(employee, "id", None):
        return False          # an API key with nobody behind it (PR B: a key acts as its creator)
    if await is_shop_owner(db, employee):
        return True
    if not employee.role_id:
        return False
    from backend.models import Role
    from backend.services.permissions import role_allows
    role = (await db.execute(select(Role).where(Role.id == employee.role_id))).scalar_one_or_none()
    if role is None:
        return False          # a dangling role id never fails open
    return role_allows(role, perm_key)


async def assert_perm(db: AsyncSession, employee: Employee, perm_key: str) -> None:
    """In-handler variant of require_perm, for permissions that depend on the request
    (e.g. which report is being run)."""
    if not await has_perm(db, employee, perm_key):
        raise permission_refused(perm_key)


def permission_label(perm_key: str) -> str:
    """The role editor's plain name for a permission code (e.g. "Manage company settings")."""
    from backend.services.permissions import CATALOG, PENDING_CODES
    for group in CATALOG.values():
        for code, label in group:
            if code == perm_key:
                return label
    if perm_key in PENDING_CODES:
        return PENDING_CODES[perm_key][1]
    words = perm_key.removeprefix("can_").replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def permission_refused(perm_key: str) -> HTTPException:
    """QA 12-13 P1: a refusal names the right as the role editor does, never its code. The code
    rides in a header for API clients and tests."""
    return HTTPException(
        status_code=403,
        detail=f"This needs the \u201c{permission_label(perm_key)}\u201d permission. "
               "Ask the owner to add it to your role.",
        headers={"X-Missing-Permission": perm_key})


def require_perm(perm_key: str):
    """Dependency factory for role-based gating (see has_perm). The shop owner is always
    allowed."""
    async def _checker(
        db: AsyncSession = Depends(get_db),
        current: Employee = Depends(get_current_employee),
    ) -> Employee:
        await assert_perm(db, current, perm_key)
        return current
    return _checker


def require_perm_any(*perm_keys: str):
    """require_perm for a route that any one of these rights opens; a refusal names the first.
    The handler checks the rest when the right needed depends on the record."""
    async def _checker(
        db: AsyncSession = Depends(get_db),
        current: Employee = Depends(get_current_employee),
    ) -> Employee:
        for key in perm_keys:
            if await has_perm(db, current, key):
                return current
        raise permission_refused(perm_keys[0])
    return _checker


async def check_location_access(db, current, location_id):
    """Item 2: enforce role location scope. A location-scoped role may only act on its allowed
    locations; no role, all-scope, the owner or no location => allowed. One rule for every caller
    (services/scoping.assert_location, PR E)."""
    from backend.services.scoping import assert_location
    await assert_location(db, current, location_id)


async def record_scope(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
) -> None:
    """Router dependency enforcing role record scope on {order_id}/{client_id} routes."""
    from backend.services.scoping import guard_record_scope
    await guard_record_scope(request, db, current)
