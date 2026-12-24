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
    from backend.services.auth import is_shop_owner
    from backend.services.scoping import role_for
    role = await role_for(db, current)
    if role is None or await is_shop_owner(db, current):
        return None
    return _as_set(getattr(role, field, None))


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
