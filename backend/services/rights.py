"""Role rights beyond yes/no: three-way rights ("Yes / Needs approval / No") and numeric limits.

The building blocks PRs C, D and E call (the security fix wave, PR L adds them, unenforced but
for the activity log's pay right). Storage (services/permissions): a three-way right is two
booleans in Role.permissions (LEVELS), a limit is a role column (LIMITS). The owner is always
"allow" with no limit. `has_perm` and `role_allows` are unchanged.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from sqlalchemy import select

from backend.services.permissions import LEVELS, LIMITS, role_allows

Level = Literal["allow", "approval", "deny"]
_CACHE = "_role_cache"


async def actor_role(db, actor):
    """(role, is_owner) for a person, cached on the session. An API key (orders.ApiActor) acts as
    its creator (PR B): their role and ownership; a key with nobody behind it has no role (deny)."""
    if actor is None or (getattr(actor, "api_key_id", None) and not getattr(actor, "id", None)):
        return None, False
    session = getattr(db, "sync_session", db)
    cache = session.info.setdefault(_CACHE, {})
    hit = cache.get(actor.id)
    if hit is not None:
        return hit
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    owner = await is_shop_owner(db, actor)
    role = None
    if not owner and actor.role_id:
        role = (await db.execute(select(Role).where(Role.id == actor.role_id))).scalar_one_or_none()
    cache[actor.id] = (role, owner)
    return role, owner


def role_level(role, level_key: str) -> Level:
    """A role's three-way right. "No" whenever the base code is off, whatever the second says."""
    base, direct = LEVELS[level_key]
    if not role_allows(role, base):
        return "deny"
    return "allow" if role_allows(role, direct) else "approval"


def role_value(role, key: str) -> Decimal | None:
    """A role's numeric limit (None = no limit of its own)."""
    if key not in LIMITS:
        raise KeyError(key)
    v = getattr(role, key, None) if role is not None else None
    return None if v is None else Decimal(str(v))


async def perm_level(db, actor, level_key: str) -> Level:
    role, owner = await actor_role(db, actor)
    if owner:
        return "allow"
    if role is None:
        return "deny"
    return role_level(role, level_key)


async def perm_value(db, actor, key: str) -> Decimal | None:
    role, owner = await actor_role(db, actor)
    if owner:
        return None
    return role_value(role, key)


def discount_decision(level: Level, cap: Decimal | None, pct, can_approve_discount: bool,
                      shop_threshold=None) -> Level:
    """May this discount (as a % of the line) be given right away, after approval, or not at all?

    Today's rule (orders._guard_discount_approval) is kept exactly: without "approve discounts",
    a 100% discount and anything over the limit need approval. The limit is the role's own cap,
    or the shop's discount approval % when the role has none (NULL)."""
    if level == "deny":
        return "deny"
    if level == "approval":
        return "approval"                 # "Needs approval": every discount, whatever its size
    if can_approve_discount:
        return "allow"
    p = Decimal(str(pct or 0))
    if p <= 0:
        return "allow"
    if p >= 100:
        return "approval"
    limit = cap
    if limit is None and shop_threshold not in (None, 0) and Decimal(str(shop_threshold)) > 0:
        limit = Decimal(str(shop_threshold))
    return "approval" if limit is not None and p > limit else "allow"


async def can_approve(db, approver, level_key: str, requester_id: str | None) -> bool:
    """Can this person approve someone else's request under a three-way right? They must have the
    right outright ("allow"), and nobody approves their own request (the owner excepted)."""
    role, owner = await actor_role(db, approver)
    if owner:
        return True
    if approver is None or (requester_id and approver.id == requester_id):
        return False
    return role is not None and role_level(role, level_key) == "allow"
