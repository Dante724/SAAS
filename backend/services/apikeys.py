"""Public REST API authentication (Phase 2B, hardened in apih1).

API keys look like `tk_<prefix>_<secret>` (keys made before the Teckli rename start with `rok_` and
keep working). Only the sha256 hash is stored. The
public-API dependency resolves a bearer token to an org context (an ApiPrincipal),
checks scopes, and stamps last_used. Management of keys (create/list/rotate/revoke) lives
in routers/apikeys.py under the normal employee session.

Scopes (apih1):
- ``read``: every GET on /api/v1.
- ``write``: the POST routes. ``write`` implies ``read``.
- ``costs:read``: cost fields (product cost_price, time-entry cost_rate / billable_rate) appear
  in responses. Without it they are left out. Only someone who may see costs can mint it.
- ``<resource>:read`` / ``<resource>:write`` (WS-C): narrow a key to one resource on /api/v2.
  ``<resource>:write`` implies ``<resource>:read``. A broad scope covers every v2 resource except
  ``webhooks``, which always needs an explicit ``webhooks:read`` / ``webhooks:write``. v1 needs a
  broad scope.
Keys made before apih1 keep the scopes they were stored with. The legacy ``*`` means read and
write, never costs:read.
"""
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import ApiKey

SCOPES = ("read", "write", "costs:read")
DEFAULT_SCOPES = ("read",)
DEFAULT_TTL = timedelta(days=365)
ROTATION_GRACE = timedelta(hours=24)
MAX_ACTIVE_KEYS = 25
LAST_USED_EVERY = timedelta(minutes=1)

# auto_error=False: we raise our own 401s (same messages as before), and the scheme still lands
# in the OpenAPI document as the bearer security requirement.
bearer_scheme = HTTPBearer(auto_error=False, scheme_name="ApiKey",
                           description="A Teckli API key: `Authorization: Bearer tk_…`. "
                                       "Create one in Settings → Integrations → API keys.")


# New keys start with tk_ (Tekly). Keys issued under the old RepairOS name start with rok_ and are
# still accepted until they expire or are rotated.
KEY_PREFIX = "tk_"
KEY_PREFIXES = ("tk_", "rok_")


def is_api_key(token: str) -> bool:
    return token.startswith(KEY_PREFIXES)


def generate_key() -> tuple[str, str, str]:
    """Return (full_plaintext_key, prefix, sha256_hash). Shown once at creation."""
    prefix = secrets.token_hex(4)            # 8 hex chars
    secret = secrets.token_urlsafe(24)
    full = f"{KEY_PREFIX}{prefix}_{secret}"
    return full, f"{KEY_PREFIX}{prefix}", hashlib.sha256(full.encode()).hexdigest()


def hash_key(full: str) -> str:
    return hashlib.sha256(full.encode()).hexdigest()


# WS-C: resource scopes narrow a key to one resource ("inquiries:read", "products:write"). They
# work on /api/v2 only; v1 needs a broad read / write.
RESOURCES = ("contacts", "orders", "estimates", "products", "appointments", "invoices", "credit_notes",
             "time_entries", "inquiries", "tags", "services", "bundles", "webhooks", "locations", "employees", "tasks")
BROAD = ("read", "write", "*")
# Never implied by a broad scope: managing webhooks would let any old "read,write" key subscribe
# a URL of its choosing to every event, so it needs an explicit webhooks:read / webhooks:write.
EXPLICIT_ONLY = ("webhooks",)
RESOURCE_SCOPES = tuple(f"{r}:{a}" for r in RESOURCES for a in ("read", "write"))
ALL_SCOPES = SCOPES + RESOURCE_SCOPES

# WS-C: per-key request budget, enforced when the key is checked. The shop-wide middleware
# limit (RATE_LIMIT_USER_PER_MIN, bucketed on the key id) still applies on top; the headers
# report whichever of the two is closer to running out.
DEFAULT_RATE_PER_MIN = 120
MAX_RATE_PER_MIN = 6000


def parse_scopes(raw: Optional[str]) -> set[str]:
    """The scopes stored on a key row (lenient: unknown names are kept but grant nothing)."""
    return {s.strip() for s in (raw or "").split(",") if s.strip()}


def normalize_scopes(value) -> list[str]:
    """Scopes asked for when a key is minted: a list or a csv. The legacy '*' is stored as
    read + write. Raises ValueError naming anything unknown, or when nothing is picked."""
    if value is None:
        return list(DEFAULT_SCOPES)
    items = [x.strip() for x in value.split(",")] if isinstance(value, str) else [str(x).strip() for x in value]
    out: list[str] = []
    for s in (x for x in items if x):
        if s not in BROAD and s not in ALL_SCOPES:
            raise ValueError(f"Unknown scope “{s[:60]}”. Use read, write, costs:read or "
                             f"<resource>:read|write with a resource from: {', '.join(RESOURCES)}")
        for t in (("read", "write") if s == "*" else (s,)):
            if t not in out:
                out.append(t)
    if not out:
        raise ValueError("Pick at least one scope")
    return out


def validate_scopes(value) -> list[str]:
    """normalize_scopes for callers outside a request model: a 422 instead of ValueError."""
    try:
        return normalize_scopes(value)
    except ValueError as e:
        raise HTTPException(422, str(e))


def effective_scopes(stored: set[str]) -> set[str]:
    """What a stored scope set allows. Legacy '*' is read + write (never costs:read); write
    implies read, both broad and per resource ("orders:write" ⇒ "orders:read")."""
    out = {s for s in stored if s in ALL_SCOPES}
    if "*" in stored:
        out |= {"read", "write"}
    if "write" in out:
        out.add("read")
    out |= {s[:-len(":write")] + ":read" for s in out if s.endswith(":write")}
    return out


@dataclass
class KeyActor:
    """Who a key acts as (owner decision 2, Orderry: a key's actions are its creator's), worked
    out again on every request: the creator, their role now, and whether they own the shop."""
    creator: object            # backend.models.Employee
    role: object = None        # backend.models.Role, or None for the owner without a role
    is_owner: bool = False

    @property
    def id(self) -> str:
        return self.creator.id

    @property
    def name(self) -> str:
        return self.creator.name or "the person who made it"

    def allows(self, perm: Optional[str]) -> bool:
        if not perm or self.is_owner:
            return True
        from backend.services.permissions import role_allows
        return role_allows(self.role, perm)


@dataclass
class ApiPrincipal:
    org_id: str
    key_id: str
    scopes: set[str]
    actor: Optional[KeyActor] = None

    @property
    def creator_id(self) -> Optional[str]:
        return self.actor.id if self.actor else None

    @property
    def can_see_costs(self) -> bool:
        return "costs:read" in self.scopes

    def allows(self, action: str, resource: Optional[str] = None) -> bool:
        """Without a resource (v1) only a broad scope counts. With one (v2), a broad scope
        covers every resource except the explicit-only ones (webhooks), and
        "<resource>:<action>" covers that resource."""
        eff = effective_scopes(self.scopes)
        if resource is None:
            return action in eff
        if resource not in EXPLICIT_ONLY and action in eff:
            return True
        return f"{resource}:{action}" in eff

    def require(self, scope: str, resource: Optional[str] = None) -> None:
        if self.allows(scope, resource):
            return
        need = f"{resource}:{scope}" if resource else scope
        raise HTTPException(403, f"API key lacks '{need}' scope")


def key_lookup_clause(token_hash: str, now: datetime):
    """SQL condition: an active, unexpired key whose current secret (or, during a rotation's
    grace period, previous secret) hashes to token_hash."""
    return and_(
        ApiKey.active == True,  # noqa: E712
        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now),
        or_(ApiKey.key_hash == token_hash,
            and_(ApiKey.previous_key_hash == token_hash, ApiKey.previous_expires_at > now)),
    )


async def _authenticate(creds: Optional[HTTPAuthorizationCredentials], db: AsyncSession,
                        method: str = "GET") -> tuple[ApiKey, ApiPrincipal]:
    if creds is None or not creds.credentials:
        raise HTTPException(401, "Missing API key (Authorization: Bearer tk_...)",
                            headers={"WWW-Authenticate": "Bearer"})
    token = creds.credentials.strip()
    if not is_api_key(token):
        raise HTTPException(401, "Not a public API key", headers={"WWW-Authenticate": "Bearer"})
    now = datetime.utcnow()
    row = (await db.execute(select(ApiKey).where(key_lookup_clause(hash_key(token), now)))).scalars().first()
    if not row:
        raise HTTPException(401, "Invalid, expired or revoked API key", headers={"WWW-Authenticate": "Bearer"})
    # A key stops with the person who made it, and never does more than they may do NOW (owner
    # decision 2; SEC-09 for the location scope): resolve_key_actor checks it on every request.
    actor = await resolve_key_actor(db, row)
    # A suspended or lapsed shop's integrations stop with it (keys used to keep working).
    from backend.models import Organisation
    from backend.services.auth import assert_org_active
    from backend.services.billing import enforce_api_key
    org = (await db.execute(select(Organisation).where(
        Organisation.id == row.org_id))).scalar_one_or_none()
    assert_org_active(org)
    enforce_api_key(org, method)   # API access is Pro; a read-only shop's keys can only read
    # Same flush-time shop guard as signed-in staff (db/tenancy.py): an API write can't touch
    # or point at another shop's rows.
    db.sync_session.info["tenant_org"] = row.org_id
    # The activity log records every change this request makes as this key's (db/activity.py).
    # The key's creator is NOT put in "actor_id": db/actors.py would then stamp them as the person
    # who gave a discount or made a refund, which they didn't (the key's row names the key).
    db.sync_session.info["api_key_id"] = row.id
    scopes = parse_scopes(row.scopes)
    if "costs:read" in scopes and not actor.allows(_cost_perm()):
        scopes = scopes - {"costs:read"}      # costs:read follows the creator's purchase-price right
    return row, ApiPrincipal(org_id=row.org_id, key_id=row.id, scopes=scopes, actor=actor)


def _cost_perm() -> str:
    from backend.services.redact import COST_PERM
    return COST_PERM


def creator_status(creator, role, is_owner: bool, today=None) -> str:
    """Why a key's creator can (or can't) stand behind it now: active | missing | inactive |
    outside_dates | no_key_rights. Pure, so the key list can say it for many keys at once."""
    if creator is None:
        return "missing"
    if not creator.active or getattr(creator, "must_reset_password", False):
        return "inactive"
    from backend.services.dates import platform_today
    today = today or platform_today()
    if (creator.access_start and creator.access_start > today) or (creator.access_end and creator.access_end < today):
        return "outside_dates"
    if not is_owner and _block_reason(role):
        return "no_key_rights"
    return "active"


async def actor_for(db: AsyncSession, emp) -> KeyActor:
    """A person as a key would see them: their role now, and whether they own the shop."""
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    owner = await is_shop_owner(db, emp)
    role = (await db.execute(select(Role).where(Role.id == emp.role_id))).scalar_one_or_none() \
        if emp.role_id else None
    return KeyActor(creator=emp, role=role, is_owner=owner)


async def resolve_key_actor(db: AsyncSession, row: ApiKey) -> KeyActor:
    """Who this key acts as, re-checked now. 401 when the creator is missing, switched off, outside
    their access dates, frozen for a password reset, or no longer someone who may hold a key
    (creator_key_block: settings rights and a role that sees the whole shop)."""
    from backend.models import Employee
    creator = (await db.execute(select(Employee).where(
        Employee.id == row.created_by_id, Employee.org_id == row.org_id))).scalar_one_or_none() \
        if row.created_by_id else None
    actor = await actor_for(db, creator) if creator is not None else None
    status = creator_status(creator, actor.role if actor else None, bool(actor and actor.is_owner))
    if status != "active":
        who = creator.name if creator is not None and creator.name else "the person who made it"
        raise HTTPException(401, f"This key stopped because {who} no longer has access. Make a new key in "
                                 "Settings > Integrations > API keys.", headers={"WWW-Authenticate": "Bearer"})
    return actor


KEY_MANAGER_PERM = "can_manage_settings"


def role_is_shop_wide(role) -> bool:
    """No data limits at all: every location, every record, every warehouse and cashbox, no
    hidden statuses. ("selected" with no locations picked counts as limited.) Payroll scope is
    not compared: no API key surface reads payroll."""
    if role is None:
        return False
    if any((getattr(role, f, None) or "all") != "all"
           for f in ("location_scope", "order_scope", "contact_scope", "warehouse_scope")):
        return False
    if getattr(role, "account_ids", None) or getattr(role, "hidden_status_keys", None):
        return False
    # rp01: a role limited to some reports or price levels is limited too (None = all of them)
    return getattr(role, "report_keys", None) is None and getattr(role, "price_type_ids", None) is None


def _block_reason(role) -> Optional[str]:
    from backend.services.permissions import role_allows
    if role is None or not role_allows(role, KEY_MANAGER_PERM):
        return "Only someone who manages settings can make API keys"
    if not role_is_shop_wide(role):
        return ("An API key works on the whole shop, so it can only be made by the owner or someone "
                "whose role isn't limited to some locations, records, warehouses, cashboxes, statuses, "
                "reports or price levels")
    return None


async def creator_key_block(db: AsyncSession, emp) -> Optional[str]:
    """Why this person may not hold (make, or keep using) an API key, or None if they may.
    SEC-09: a key acts on the whole shop, so only the owner or a key manager whose role sees the
    whole shop can stand behind one."""
    actor = await actor_for(db, emp)
    return None if actor.is_owner else _block_reason(actor.role)


async def creator_key_scopes(db: AsyncSession, emp, scopes: set) -> set:
    """The key's scopes, capped by what its creator may see now: costs:read needs the creator to
    still see purchase prices."""
    if "costs:read" in scopes:
        from backend.services.auth import has_perm
        from backend.services.redact import COST_PERM
        if not await has_perm(db, emp, COST_PERM):
            scopes = set(scopes) - {"costs:read"}
    return scopes


def key_rate_limit(row: ApiKey) -> int:
    return min(max(getattr(row, "rate_limit_per_min", None) or DEFAULT_RATE_PER_MIN, 1), MAX_RATE_PER_MIN)


async def _enforce_key_limit(row: ApiKey, request: Optional[Request]) -> None:
    """WS-C per-key limit. The result goes on request.state so RateLimitMiddleware can report
    the binding limit in X-RateLimit-*; a 429 here carries those headers itself."""
    from backend.services.ratelimit import aenforce
    limit = key_rate_limit(row)
    try:
        remaining = await aenforce("api-key-min", row.id, limit, 60)
    except HTTPException as e:
        raise HTTPException(429, "Rate limit exceeded for this API key",
                            headers={**(e.headers or {}), "X-RateLimit-Limit": str(limit),
                                     "X-RateLimit-Remaining": "0"})
    if request is not None:
        request.state.api_key_rate = (limit, remaining)


async def _touch(db: AsyncSession, row: ApiKey) -> None:
    """Stamp last_used_at at most once a minute per key (it used to be a write + commit on
    every request). Runs only after the scope check passed."""
    now = datetime.utcnow()
    if row.last_used_at and now - row.last_used_at < LAST_USED_EVERY:
        return
    await db.execute(update(ApiKey).where(
        ApiKey.id == row.id,
        or_(ApiKey.last_used_at.is_(None), ApiKey.last_used_at < now - LAST_USED_EVERY),
    ).values(last_used_at=now).execution_options(synchronize_session=False))
    await db.commit()


# ── The key's creator's role caps every route (owner decision 2; finding M3) ─────────────────────
# (resource, action) -> the permission the staff screen that does the same thing needs. None: that
# screen needs no permission of its own (the creator already sees the whole shop: SEC-09). The
# creator always has can_manage_settings (creator_key_block), so those entries never refuse; they
# are listed so tests/test_sec_b_apikeys checks every route has an answer.
ROUTE_PERMS: dict[tuple[Optional[str], str], Optional[str]] = {
    (None, "read"): None,                                   # v1 discovery
    ("contacts", "read"): "can_view_client_info", ("contacts", "write"): "can_create_clients",
    ("orders", "read"): None, ("orders", "write"): "can_create_tickets",
    ("estimates", "read"): None, ("estimates", "write"): "can_create_estimates",
    ("products", "read"): None, ("products", "write"): "can_create_products",
    ("appointments", "read"): None, ("appointments", "write"): "can_create_tickets",
    ("invoices", "read"): "can_view_invoices", ("invoices", "write"): "can_create_invoices",
    ("credit_notes", "read"): "can_view_credit_notes", ("credit_notes", "write"): "can_create_credit_notes",
    ("time_entries", "read"): None, ("time_entries", "write"): "can_manage_payroll",
    ("inquiries", "read"): None, ("inquiries", "write"): "can_create_tickets",
    ("tags", "read"): None, ("tags", "write"): "can_manage_settings",
    ("services", "read"): "can_view_labors", ("services", "write"): "can_edit_labors",
    ("bundles", "read"): None, ("bundles", "write"): "can_manage_bundles",
    ("webhooks", "read"): None, ("webhooks", "write"): "can_manage_settings",
    ("locations", "read"): None, ("locations", "write"): "can_manage_settings",
    ("employees", "read"): "can_manage_employees", ("employees", "write"): "can_manage_employees",
    # Tasks need no right of their own on the staff screen: anyone may make one for themselves.
    # services/tasks_core checks the rest as the key's creator (can_assign_staff to give work to
    # someone else; what they may see follows services/task_visibility).
    ("tasks", "read"): None, ("tasks", "write"): None,
}
_DEFAULT = object()


def route_perm_for(scope: Optional[str], resource: Optional[str], perm=_DEFAULT) -> Optional[str]:
    """The permission a key route needs from the key's creator (KeyError: nobody mapped it)."""
    if perm is not _DEFAULT:
        return perm
    if scope is None:
        return None
    return ROUTE_PERMS[(resource, scope)]


def perm_label(perm: str) -> str:
    from backend.services.permissions import CATALOG
    for items in CATALOG.values():
        for code, label in items:
            if code == perm:
                return label[:1].lower() + label[1:]
    return perm


def denied_by_role(p: "ApiPrincipal") -> list[str]:
    """The resource:action pairs this key's scopes reach but its creator's role doesn't allow."""
    if p.actor is None:
        return []
    out = set()
    for (res, action), perm in ROUTE_PERMS.items():
        if res and perm and p.allows(action, res) and not p.actor.allows(perm):
            out.add(f"{res}:{action}")
    return sorted(out)


def _enforce_after():
    from datetime import date

    from backend.config import settings
    raw = (getattr(settings, "KEY_ROLE_CAP_ENFORCE_AFTER", "") or "").strip()
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


async def _role_denied(db: AsyncSession, p: "ApiPrincipal", perm: str, response) -> None:
    """The creator's role doesn't allow this. Refuse (403), or during the owner-approved warn-only
    window (KEY_ROLE_CAP_ENFORCE_AFTER) let it through with a warning and an activity row."""
    who = p.actor.name if p.actor else "the person who made it"
    what = perm_label(perm)
    after = _enforce_after()
    from backend.services.dates import platform_today
    if after is not None and platform_today() < after:
        if response is not None:
            response.headers["Warning"] = (f'299 tekly "From {after.isoformat()} this key will stop doing this '
                                           f'({perm}). It can do what {who} can do."')
        from backend.services.ratelimit import aenforce
        try:   # one row per key and right an hour, not one per request
            await aenforce("key-would-refuse", f"{p.key_id}:{perm}", 1, 3600)
        except HTTPException:
            return
        from backend.services import audit
        await audit.record(db, org_id=p.org_id, actor_id=None, action="apikey.would_refuse",
                           entity_type="api_key", entity_id=p.key_id,
                           diff={"permission": perm, "acts_as": p.creator_id, "enforced_from": after.isoformat()})
        await db.commit()
        return
    raise HTTPException(403, {"code": "creator_role_denies", "permission": perm,
                              "message": f"This key can do what {who} can do, and {who}'s role doesn't allow "
                                         f"“{what}”. Ask the owner to give {who} that right, or make a new key."})


def require_scope(scope: Optional[str], resource: Optional[str] = None, perm=_DEFAULT, *,
                  perm_of: Optional[str] = None):
    """Dependency factory: authenticate the key, apply its own rate limit, enforce a scope
    (optionally for one resource; None = any valid key), check the creator's role allows what
    the route does (ROUTE_PERMS, or `perm=` for one route; `perm_of` names the resource a v1 route
    is about, since v1 scopes are broad), then stamp last use."""
    from fastapi import Response

    async def _dep(
        request: Request,
        response: Response,
        creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
        db: AsyncSession = Depends(get_db),
    ) -> ApiPrincipal:
        row, principal = await _authenticate(creds, db, request.method)
        await _enforce_key_limit(row, request)
        if scope is not None:
            principal.require(scope, resource)
            need = route_perm_for(scope, perm_of or resource, perm)
            if need and not principal.actor.allows(need):
                await _role_denied(db, principal, need, response)
        await _touch(db, row)
        return principal
    _dep._key_scope = (scope, perm_of or resource, perm)
    return _dep


# Kept for callers that only need "a valid key" (it means the broad read scope).
get_api_principal = require_scope("read")
# Any valid key, whatever its scopes (v2 discovery shows a key its own shop and scopes).
any_api_key = require_scope(None)


async def flag_creator_keys(db: AsyncSession, emp, *, actor_id: Optional[str], why: str) -> int:
    """The creator just lost access (switched off, dates ended): their keys stop at the next request
    (resolve_key_actor). They're flagged, not revoked, so access coming back brings them back; each
    gets an activity row so the owner can see which integrations stopped and why. Caller commits."""
    from backend.services import audit
    now = datetime.utcnow()
    rows = (await db.execute(select(ApiKey).where(
        ApiKey.org_id == emp.org_id, ApiKey.created_by_id == emp.id, ApiKey.active == True,  # noqa: E712
        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now)))).scalars().all()
    for k in rows:
        await audit.record(db, org_id=emp.org_id, actor_id=actor_id, action="apikey.creator_lost_access",
                           entity_type="api_key", entity_id=k.id,
                           diff={"name": k.name, "prefix": k.prefix, "creator": emp.name, "why": why})
    return len(rows)
