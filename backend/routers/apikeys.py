"""API key management (Phase 2B, hardened in apih1). Lives under the normal employee session;
the keys it mints authenticate the public /api/v1 and /api/v2 surfaces.

- Listing, creating, rotating and revoking all need can_manage_settings.
- PR B (owner decision 2, Orderry-style keys): a key acts as its creator, re-checked on every request
  (services/apikeys.resolve_key_actor). A key may not be minted with a per-thing scope its maker's
  role doesn't allow. Only the shop owner makes a full-access key (broad write), with a fresh 2-step
  code (or the password for someone without 2-step during the beta, owner call B2). Rotation is for
  the key's creator or the owner, never widens the key, needs the same proof, and records who
  rotated it (created_by_id stays: the key keeps acting as its creator). Revoking stays quick: the
  creator, the owner, or a key manager whose role sees the whole shop.
- Scopes are a fixed set: broad read / write / costs:read, plus <resource>:read|write for v2
  (services/apikeys.py). A new key defaults to read only.
- Each key has its own per-minute rate limit (default 120, at most 6000).
- costs:read can only be granted by someone whose role may see costs.
- Keys expire (default one year), and an org holds at most MAX_ACTIVE_KEYS active keys.
- Rotation issues a new secret; the old one keeps working for ROTATION_GRACE.
"""
from datetime import datetime, timedelta
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import ApiKey, Employee
from backend.services import audit
from backend.services.apikeys import (
    ALL_SCOPES,
    DEFAULT_RATE_PER_MIN,
    DEFAULT_SCOPES,
    DEFAULT_TTL,
    EXPLICIT_ONLY,
    MAX_ACTIVE_KEYS,
    MAX_RATE_PER_MIN,
    RESOURCES,
    ROTATION_GRACE,
    ROUTE_PERMS,
    SCOPES,
    actor_for,
    creator_key_block,
    creator_status,
    effective_scopes,
    generate_key,
    key_rate_limit,
    normalize_scopes,
    parse_scopes,
    perm_label,
)
from backend.services.auth import require_perm

router = APIRouter(prefix="/api/api-keys", tags=["api-keys"])

_MANAGE = require_perm("can_manage_settings")


def _status(k: ApiKey, now: datetime) -> str:
    if not k.active:
        return "revoked"
    if k.expires_at and k.expires_at <= now:
        return "expired"
    return "active"


def _ser(k: ApiKey, people: Optional[dict] = None) -> dict:
    now = datetime.utcnow()
    people = people or {}
    emps, roles, owner_id = people.get("emps", {}), people.get("roles", {}), people.get("owner_id")
    creator = emps.get(k.created_by_id)
    rotated_by = getattr(k, "rotated_by_id", None)
    rotator = emps.get(rotated_by) if rotated_by else None
    status = creator_status(creator, roles.get(creator.role_id) if creator is not None else None,
                            creator is not None and creator.id == owner_id)
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "scopes": k.scopes,
            "scope_list": sorted(parse_scopes(k.scopes)),
            "rate_limit_per_min": getattr(k, "rate_limit_per_min", None), "effective_rate_limit_per_min": key_rate_limit(k),
            "active": k.active, "status": _status(k, now),
            "expires_at": k.expires_at.isoformat() if k.expires_at else None,
            "rotated_at": k.rotated_at.isoformat() if k.rotated_at else None,
            "previous_expires_at": (k.previous_expires_at.isoformat()
                                    if k.previous_expires_at and k.previous_expires_at > now else None),
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "created_at": k.created_at.isoformat() if k.created_at else None,
            "created_by_id": k.created_by_id,
            # The key acts as this person ("This key can do what <name> can do.").
            "created_by_name": creator.name if creator else None,
            # A4: a key whose creator has left keeps working; the list says so, so it gets reviewed.
            "creator_inactive": bool(creator is not None and creator.active is False),
            # PR B: active | missing | inactive | outside_dates | no_key_rights (anything but
            # active: the key is paused until that person's access is back).
            "creator_status": status,
            "rotated_by_id": rotated_by,
            "rotated_by_name": rotator.name if rotator else None}


async def _people(db: AsyncSession, keys, org_id: str) -> dict:
    """Creators and rotators, their roles and the shop owner: three queries for any number of keys."""
    from backend.models import Organisation, Role
    ids = {i for k in keys for i in (k.created_by_id, getattr(k, "rotated_by_id", None)) if i}
    emps = {e.id: e for e in (await db.execute(select(Employee).where(
        Employee.id.in_(ids), Employee.org_id == org_id))).scalars().all()} if ids else {}
    role_ids = {e.role_id for e in emps.values() if e.role_id}
    roles = {r.id: r for r in (await db.execute(select(Role).where(
        Role.id.in_(role_ids), Role.org_id == org_id))).scalars().all()} if role_ids else {}
    owner_id = (await db.execute(select(Organisation.owner_id).where(Organisation.id == org_id))).scalar_one_or_none()
    return {"emps": emps, "roles": roles, "owner_id": owner_id}


@router.get("")
async def list_keys(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(_MANAGE),
):
    rows = (await db.execute(select(ApiKey).where(
        ApiKey.org_id == current.org_id).order_by(desc(ApiKey.created_at)))).scalars().all()
    people = await _people(db, rows, current.org_id)
    return {"items": [_ser(k, people) for k in rows], "available_scopes": list(SCOPES),
            "resources": list(RESOURCES), "explicit_only": list(EXPLICIT_ONLY),
            "resource_scopes": [s for s in ALL_SCOPES if s not in SCOPES],
            "default_rate_limit_per_min": DEFAULT_RATE_PER_MIN, "max_rate_limit_per_min": MAX_RATE_PER_MIN,
            "max_active": MAX_ACTIVE_KEYS}


class KeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("API key", min_length=1, max_length=120)
    # Broad read / write / costs:read, or <resource>:read|write (API v2). A list or the old csv.
    scopes: list[str] = Field(default_factory=lambda: list(DEFAULT_SCOPES), min_length=1)
    # Days until the key stops working. Default one year; null = never expires.
    expires_in_days: Optional[int] = Field(int(DEFAULT_TTL.days), ge=1, le=3650)
    # WS-C: requests per minute for this key (default DEFAULT_RATE_PER_MIN).
    rate_limit_per_min: Optional[int] = Field(None, ge=1, le=MAX_RATE_PER_MIN)
    # PR B: proof it's you for a full-access key (owner only): the 6-digit 2-step code, or the
    # password for someone without 2-step.
    mfa_code: Optional[str] = Field(None, max_length=40)
    password: Optional[str] = Field(None, max_length=200)

    @field_validator("scopes", mode="before")
    @classmethod
    def _scopes(cls, v: Union[str, list, None]):
        return normalize_scopes(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


FULL_ACCESS_ONLY_OWNER = ("Only the shop owner can make a key that can do everything. Pick the things this key "
                          "needs, or ask the owner.")


async def _mint_check(db: AsyncSession, current: Employee, scopes: list[str], *, rotating: bool = False):
    """What `current` may put on a key now: the SEC-09 holder rule, owner-only full access, each
    per-thing scope within their role, and costs:read only for someone who sees purchase prices.
    Returns their KeyActor."""
    # SEC-09: a key acts on the whole shop, so a creator limited to some locations, records,
    # warehouses, cashboxes or statuses can't mint one (and a key stops if its creator is narrowed
    # later: services/apikeys.resolve_key_actor checks the same rule on every use).
    blocked = await creator_key_block(db, current)
    if blocked:
        raise HTTPException(403, blocked)
    actor = await actor_for(db, current)
    if "write" in scopes and not actor.is_owner:
        raise HTTPException(403, {"code": "owner_only_full_access", "message": (
            "Only the shop owner can rotate a key that can do everything. Pick narrower access, or ask the owner."
            if rotating else FULL_ACCESS_ONLY_OWNER)})
    for sc in scopes:
        if ":" not in sc or sc == "costs:read":
            continue
        res, action = sc.split(":", 1)
        perm = ROUTE_PERMS.get((res, action))
        if perm and not actor.allows(perm):
            raise HTTPException(403, {"code": "scope_beyond_role", "message": (
                f"Your role doesn't allow “{perm_label(perm)}”, so a key you make can't do {sc} either.")})
    if "costs:read" in scopes:
        from backend.services.redact import COST_PERM
        if not actor.allows(COST_PERM):
            raise HTTPException(403, "Only someone who can see purchase prices can grant costs:read")
    return actor


@router.post("", status_code=201)
async def create_key(
    data: KeyIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(_MANAGE),
):
    scopes = sorted(set(data.scopes))
    await _mint_check(db, current, scopes)
    confirmed = None
    if "write" in scopes:      # full access: the owner, proving it's them (owner decision 2)
        from backend.services.stepup import require_fresh_mfa
        confirmed = await require_fresh_mfa(db, current, code=data.mfa_code, password=data.password,
                                            what="make a key that can do everything", request=request)
    now = datetime.utcnow()
    active = (await db.execute(select(func.count()).select_from(ApiKey).where(
        ApiKey.org_id == current.org_id, ApiKey.active == True,  # noqa: E712
        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now)))).scalar() or 0
    if active >= MAX_ACTIVE_KEYS:
        raise HTTPException(409, f"This shop already has {MAX_ACTIVE_KEYS} active API keys. Revoke one first.")
    full, prefix, key_hash = generate_key()
    expires = now + timedelta(days=data.expires_in_days) if data.expires_in_days else None
    k = ApiKey(org_id=current.org_id, name=data.name, prefix=prefix, key_hash=key_hash,
               scopes=",".join(scopes), rate_limit_per_min=data.rate_limit_per_min,
               created_by_id=current.id, expires_at=expires)
    db.add(k)
    await db.flush()
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="apikey.create",
                       entity_type="api_key", entity_id=k.id,
                       diff={"name": k.name, "scopes": k.scopes, "rate_limit_per_min": k.rate_limit_per_min,
                             "expires_at": expires.isoformat() if expires else None,
                             **({"confirmed_with": confirmed} if confirmed else {})})
    await db.commit()
    await db.refresh(k)
    # the plaintext is returned exactly once
    return {**_ser(k, await _people(db, [k], current.org_id)), "key": full,
            "note": "Store this key now — it will not be shown again."}


async def _own_key(db: AsyncSession, current: Employee, key_id: str) -> ApiKey:
    k = (await db.execute(select(ApiKey).where(
        ApiKey.id == key_id, ApiKey.org_id == current.org_id))).scalar_one_or_none()
    if not k:
        raise HTTPException(404, "Key not found")
    return k


class RotateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Proof it's you: the 6-digit 2-step code (or none, within 10 minutes of a 2-step sign-in or
    # step-up), or the password for someone without 2-step (owner call B2).
    mfa_code: Optional[str] = Field(None, max_length=40)
    password: Optional[str] = Field(None, max_length=200)
    # Narrower access for the new secret (never wider than the key has). Left out: unchanged.
    scopes: Optional[list[str]] = None

    @field_validator("scopes", mode="before")
    @classmethod
    def _scopes(cls, v):
        return None if v is None else normalize_scopes(v)


@router.post("/{key_id}/rotate")
async def rotate_key(
    key_id: str,
    request: Request,
    data: Optional[RotateIn] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(_MANAGE),
):
    """Issue a new secret for the key. The old secret keeps working for 24 hours so the
    integration can be updated without downtime. Name and expiry stay the same.

    PR B (finding H1): only the key's creator or the shop owner may rotate it; the access can only
    stay or narrow, within what the rotator could make now; it needs a fresh 2-step code (or the
    password without 2-step). The key keeps acting as its creator; rotated_by_id records who did it."""
    data = data or RotateIn()
    k = await _own_key(db, current, key_id)
    now = datetime.utcnow()
    if _status(k, now) != "active":
        raise HTTPException(409, "Only an active key can be rotated")
    from backend.services.auth import is_shop_owner
    if k.created_by_id != current.id and not await is_shop_owner(db, current):
        raise HTTPException(403, {"code": "rotate_creator_or_owner",
                                  "message": "Only the person who made this key, or the shop owner, can rotate it."})
    stored = sorted(set(normalize_scopes(sorted(parse_scopes(k.scopes)) or None)))
    new = sorted(set(data.scopes)) if data.scopes is not None else stored
    if not set(new) <= effective_scopes(set(stored)):
        raise HTTPException(403, {"code": "rotate_cannot_widen",
                                  "message": "Rotating can't give a key more access. Make a new key for that."})
    await _mint_check(db, current, new, rotating=True)
    from backend.services.stepup import require_fresh_mfa
    confirmed = await require_fresh_mfa(db, current, code=data.mfa_code, password=data.password,
                                        what="rotate an API key", request=request)
    full, prefix, new_hash = generate_key()
    before = {"prefix": k.prefix, "scopes": k.scopes}
    k.previous_key_hash = k.key_hash
    k.previous_expires_at = now + ROTATION_GRACE
    k.key_hash, k.prefix, k.rotated_at, k.rotated_by_id = new_hash, prefix, now, current.id
    if new != stored:
        k.scopes = ",".join(new)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="apikey.rotate",
                       entity_type="api_key", entity_id=k.id,
                       diff={"name": k.name, "old_secret_valid_until": k.previous_expires_at.isoformat(),
                             "before": before, "after": {"prefix": k.prefix, "scopes": k.scopes},
                             "acts_as": k.created_by_id, "confirmed_with": confirmed})
    await db.commit()
    await db.refresh(k)
    from backend.core.observability import forget_key
    forget_key(k.previous_key_hash)
    return {**_ser(k, await _people(db, [k], current.org_id)), "key": full,
            "note": "Store this key now — it will not be shown again. The old key works for 24 more hours."}


@router.delete("/{key_id}")
async def revoke_key(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(_MANAGE),
):
    k = await _own_key(db, current, key_id)
    # PR B: the creator, the owner, or a key manager who sees the whole shop. A manager limited to
    # some locations or records can't switch off the owner's integrations. No 2-step: revoking
    # has to stay quick in an incident.
    if k.created_by_id != current.id and await creator_key_block(db, current):
        raise HTTPException(403, "Only the person who made this key, the shop owner, or someone whose role "
                                 "covers the whole shop can revoke it.")
    k.active = False
    # A revoke also ends a rotation's grace period at once.
    k.previous_expires_at = None
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="apikey.revoke",
                       entity_type="api_key", entity_id=k.id, diff={"name": k.name})
    await db.commit()
    from backend.core.observability import forget_key
    forget_key(k.key_hash)
    if k.previous_key_hash:
        forget_key(k.previous_key_hash)
    return {"ok": True, "revoked": key_id}

