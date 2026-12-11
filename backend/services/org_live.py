"""Is a shop live? The one answer every background job and public page uses.

A shop is live when it is switched on (``Organisation.active``) and the platform admin has not
suspended it (``admin_status == "suspended"``, set only by routers/admin.suspend). Suspension is the
platform's kill switch (unpaid accounts, SMS pumping on the operator's Twilio), so a suspended
shop sends nothing, bills nothing and takes no new work from its public pages, exactly like a
switched-off one. Nothing is deleted or marked done meanwhile: queued messages and webhooks wait,
and unsuspending (which only puts ``admin_status`` back) picks everything up again.

Two switches (security wave PR F, audit public.md F2). ``admin_status`` is the admin's switch and
``sub_status`` is billing only (Stripe webhooks, or the admin for custom shops). A Stripe event
can't lift a suspension any more: it updates billing and the shop stays off. Billing on its own
never switches a shop off; it makes it read-only (services/billing.state).

An ADMIN-suspended shop's public track page and customer portal are off too (owner call F5:
"This shop isn't taking requests online right now. Please contact the shop directly.");
a lapsed shop keeps the read-only view (``public_links_off``).

Lapsed shops (owner decision 7). A shop whose term end (``sub_end``, a platform-set UTC date: the
term's last day) has passed and that isn't suspended is *lapsed*. For ``SUB_LAPSE_GRACE_DAYS``
(default 7) days after sub_end it keeps normal service and its owner sees a "renew" banner
(``lapse_info``, on /api/auth/me). After that it is held exactly like a suspended shop by every gate
here and by staff sign-in (services/auth.assert_org_active). Renewing (moving sub_end forward)
reopens it. This module is the only place that rule, or the suspension test, is written; a test
(test_d7_lapsed_grace) fails on a stray ``admin_status == "suspended"`` or ``sub_end <`` elsewhere.

Only sub_end counts. A custom-billed shop's ``billing_period_end`` and a trial's ``trial_ends_at``
make a shop read-only (services/billing), not switched off, and are unchanged by this rule.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

SUSPENDED = "suspended"

PUBLIC_OFF_MESSAGE = ("This shop isn't taking requests online right now. "
                      "Please contact the shop directly.")
# The public pay page's wording: the customer only learns that online payment is off, never why.
PAY_OFF_MESSAGE = ("This shop isn't taking payments online right now. "
                   "Please contact the shop directly.")


def grace_days() -> int:
    from backend.config import settings
    return max(0, int(settings.SUB_LAPSE_GRACE_DAYS))


def _today(today: Optional[date]) -> date:
    from backend.services.dates import platform_today
    return today or platform_today()


def _lapse_cutoff(today: Optional[date]) -> date:
    """A term that ended before this day is past its grace."""
    return _today(today) - timedelta(days=grace_days())


def is_suspended(org) -> bool:
    """The platform admin suspended this shop (never a billing state)."""
    return getattr(org, "admin_status", None) == SUSPENDED


def public_links_off(org) -> bool:
    """Owner call F5: the track page and portal of an ADMIN-suspended shop are off. A lapsed shop
    keeps the read-only view (its customers' devices may still be in the shop)."""
    return is_suspended(org)


def suspended_clause():
    """SQL condition on ``Organisation``: the admin suspended the shop (the admin console's
    "suspended" segment). The same test as ``is_suspended``."""
    from backend.models import Organisation
    return Organisation.admin_status == SUSPENDED


def org_lapsed(org, today: Optional[date] = None) -> bool:
    """The term has ended (sub_end is behind us) and the shop isn't suspended: grace or past it."""
    end = getattr(org, "sub_end", None)
    return bool(org is not None and end is not None and not is_suspended(org) and end < _today(today))


def grace_ends_at(org) -> Optional[date]:
    """The last day of a lapsed shop's normal service."""
    end = getattr(org, "sub_end", None)
    return end + timedelta(days=grace_days()) if end is not None else None


def off_reason(org, today: Optional[date] = None) -> Optional[str]:
    """Why the platform holds this shop: "suspended", "lapsed" (past its grace), or None."""
    if org is None:
        return None
    if is_suspended(org):
        return "suspended"
    end = getattr(org, "sub_end", None)
    if end is not None and end < _lapse_cutoff(today):
        return "lapsed"
    return None


def lapse_info(org, today: Optional[date] = None) -> dict:
    """What the owner's "renew" banner needs (on /api/auth/me)."""
    lapsed = org_lapsed(org, today)
    end = getattr(org, "sub_end", None)
    return {"lapsed": lapsed, "sub_end": end.isoformat() if end else None,
            "grace_ends_at": grace_ends_at(org).isoformat() if lapsed else None}


def live_org_clause(today: Optional[date] = None):
    """SQL condition on ``Organisation``: the shop is live (join or select Organisation with it).
    The same rule as ``off_reason``; the grace cutoff is a date computed here, so the comparison is
    a plain date compare on SQLite and Postgres alike."""
    from backend.models import Organisation
    return and_(Organisation.active == True,  # noqa: E712
                Organisation.admin_status != SUSPENDED,
                or_(Organisation.sub_end.is_(None), Organisation.sub_end >= _lapse_cutoff(today)))


def org_is_live(org, today: Optional[date] = None) -> bool:
    """The same rule for an Organisation already loaded."""
    return bool(org is not None and getattr(org, "active", True) and off_reason(org, today) is None)


async def org_id_is_live(db: AsyncSession, org_id: Optional[str]) -> bool:
    if not org_id:
        return False
    from backend.models import Organisation
    return (await db.execute(select(Organisation.id).where(
        Organisation.id == org_id, live_org_clause()))).first() is not None


async def assert_public_live(db: AsyncSession, org_id: Optional[str]) -> None:
    """Public pages that take new work, messages or money refuse a shop that isn't live."""
    if not await org_id_is_live(db, org_id):
        raise HTTPException(403, PUBLIC_OFF_MESSAGE)


class PublicOff(HTTPException):
    """403 for a public page of an admin-suspended shop (owner call F5). main.py renders it as
    ``{"detail", "off": true, "shop": {name, phone, email}}``; the track page and portal show
    PUBLIC_OFF_MESSAGE with the shop's contact. Nothing says why."""

    def __init__(self, shop: dict):
        super().__init__(403, PUBLIC_OFF_MESSAGE, headers={"Cache-Control": "no-store"})
        self.shop = shop


async def assert_public_view_open(db: AsyncSession, org_id: Optional[str], location_id: Optional[str] = None) -> None:
    """The read-only public views (track page, portal) refuse an ADMIN-suspended shop; one column
    read. A lapsed shop keeps the view."""
    if not org_id:
        return
    from backend.models import Location, Organisation
    org = (await db.execute(select(Organisation.admin_status, Organisation.name, Organisation.company_phone,
                                   Organisation.company_email).where(Organisation.id == org_id))).first()
    if org is None or not public_links_off(org):
        return
    phone = None
    if location_id:
        phone = (await db.execute(select(Location.phone).where(Location.id == location_id))).scalar_one_or_none()
    raise PublicOff({"name": org.name, "phone": phone or org.company_phone or None,
                     "email": org.company_email or None})
