"""Which reports and which price levels a person's role lets them use (Orderry: a tick per report on
the role's Reports tab, and "Access to prices" with a tick per price level).

Both are lists on the role (roles.report_keys, roles.price_type_ids). None means no limit: every
role made before these existed, the shop owner, an API key with no role. Callers treat None as
"everything" and a set as "only these".
"""
from typing import Optional

from fastapi import HTTPException

from backend.models import Employee

REPORT_REFUSED = "You don't have access to this report."
PRICE_LEVEL_REFUSED = "You can't use this price level."


def _as_set(value) -> Optional[set]:
    if value is None:
        return None
    from backend.routers.rbac import _id_list
    return set(_id_list(value))


async def _limit(db, current: Employee, field: str) -> Optional[set]:
    """Cheap on purpose (every report route asks): no role = no list to read (the owner, an API key
    with no role; a teammate with no role has no rights to open anything anyway), and the owner
    query runs only for a role that has a list."""
    if not getattr(current, "role_id", None):
        return None
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    # db.get: the role is usually loaded already this request (require_perm), so no extra query
    role = await db.get(Role, current.role_id)
    value = getattr(role, field, None) if role is not None else set()
    if value is None or await is_shop_owner(db, current):
        return None
    # A person whose role row is gone (role_id set, no row) gets nothing, never everything (fail
    # closed, like permissions.role_allows).
    return set() if role is None else _as_set(value)


async def allowed_report_keys(db, current: Employee) -> Optional[set]:
    """The report keys this person may open, or None for all of them."""
    return await _limit(db, current, "report_keys")


async def allowed_price_type_ids(db, current: Employee) -> Optional[set]:
    """The price levels (PriceType ids) this person may use, or None for all of them."""
    return await _limit(db, current, "price_type_ids")


async def assert_price_type_allowed(db, current: Employee, price_type_id: Optional[str],
                                    status: int = 403) -> None:
    if not price_type_id:
        return
    allowed = await allowed_price_type_ids(db, current)
    if allowed is not None and price_type_id not in allowed:
        raise HTTPException(status, PRICE_LEVEL_REFUSED)


async def assert_report_allowed(db, current: Employee, key: str) -> None:
    """The one check for a report or a report page (Total profit, Custom reports, Insights…) the
    role's Reports list may leave out. 403 with a plain message, like a catalog report."""
    allowed = await allowed_report_keys(db, current)
    if allowed is not None and key not in allowed:
        raise HTTPException(403, REPORT_REFUSED)


def report_allowed(key: str):
    """FastAPI dependency form of assert_report_allowed, for a route or a whole router."""
    from fastapi import Depends

    from backend.db.database import get_db
    from backend.services.auth import get_current_employee

    async def dep(db=Depends(get_db), current: Employee = Depends(get_current_employee)) -> None:
        await assert_report_allowed(db, current, key)
    return dep


def refuse_scope_limited():
    """FastAPI dependency: 403 a role that sees only its own work when it asks for a whole-shop
    money/customer aggregate (B-06), for a route or a whole router."""
    from fastapi import Depends

    from backend.db.database import get_db
    from backend.services.auth import get_current_employee

    async def dep(db=Depends(get_db), current: Employee = Depends(get_current_employee)) -> None:
        from backend.services.scoping import assert_not_scope_limited
        await assert_not_scope_limited(db, current)
    return dep


PRICE_LEVEL_LOCKED = "You can't change a price level you can't use."


async def guard_price_type_change(db, current: Employee, old: Optional[str], new: Optional[str]) -> Optional[str]:
    """A price-level setting (a company default, a location's level) being changed from `old` to
    `new`. Returns the value to save.

    - The new level must be one the caller may use (that it's this shop's is checked on save,
      db/soft_refs).
    - A level the caller can't use is shown to them as empty (they can't see it). Saving that
      screen sends it back empty, which keeps the level; replacing it with another is refused."""
    new = new or None
    if new == (old or None):
        return new
    if new:
        # Another shop's id, or nobody's, is refused when it's saved (db/soft_refs, SEC-08).
        await assert_price_type_allowed(db, current, new)
    allowed = await allowed_price_type_ids(db, current)
    if old and allowed is not None and old not in allowed:
        if not new:
            return old
        raise HTTPException(403, PRICE_LEVEL_LOCKED)
    return new
