"""Security wave PR F (audit public.md F2): billing and the platform suspension are two switches.

Before PR F the platform admin's kill switch was a value of the billing column
(``sub_status = "suspended"``) and every Stripe Billing webhook rewrote that column, so a renewal or
a cancel quietly lifted a suspension (probe ``test_stripe_event_lifts_admin_suspension``).

Now ``organisations.admin_status`` is the admin's switch (suspend / unsuspend only) and
``sub_status`` is billing only. Stripe events still update billing for a suspended shop, the shop
stays off, and the admin log gets a note. The admin console still reads "suspended", so its
screens don't change. Owner call F5: an ADMIN-suspended shop's public track page and portal say
"This shop isn't taking requests online right now. Please contact the shop directly."; a lapsed
shop (decision 7) keeps the read-only view.
"""
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend.db.database import AsyncSessionLocal
from backend.models import AdminActionLog, Organisation
from backend.services import org_live
from backend.services.dates import platform_today
from backend.tests.admin_helpers import admin_headers
from backend.tests.test_stripe_sub_end import (
    _day,
    _event,
    _invoice,
    _post,
    _subscription,
    _ts,
    stripe_cfg,  # noqa: F401  (autouse fixture)
)

pytestmark = pytest.mark.asyncio

OFF = "This shop isn't taking requests online right now. Please contact the shop directly."


async def _shop(client, n, **fields):
    email = f"f-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Split Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    oid = r.json()["org_id"]
    async with AsyncSessionLocal() as db:
        org = await db.get(Organisation, oid)
        org.sub_status = "active"
        org.stripe_customer_id, org.stripe_subscription_id = f"cus_{n}", f"sub_{n}"
        for k, v in fields.items():
            setattr(org, k, v)
        await db.commit()
    return oid, {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _org(oid):
    async with AsyncSessionLocal() as db:
        return await db.get(Organisation, oid)


async def _job_token(client, h):
    phone = f"+1555{uuid.uuid4().int % 10**7:07d}"
    cid = (await client.post("/api/clients", json={"name": "Cu", "phone": phone}, headers=h)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                           headers=h)).json()
    return (await client.get(f"/api/orders/{o['id']}", headers=h)).json()["public_token"]


async def _suspend(client, H, oid, reason="SMS pumping"):
    r = await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": reason}, headers=H)
    assert r.status_code == 200, r.text


# ── Probe (public.md F2) ───────────────────────────────────────────────────────────────────────
EVENTS = [
    ("checkout.session.completed", lambda n: {"object": "checkout.session", "mode": "subscription",
                                              "customer": f"cus_{n}", "subscription": f"sub_{n}",
                                              "status": "complete", "payment_status": "paid",
                                              "metadata": {}}, "active"),
    ("customer.subscription.created", lambda n: _subscription(n, _ts(30)), "active"),
    ("customer.subscription.updated", lambda n: _subscription(n, _ts(30)), "active"),
    ("customer.subscription.deleted", lambda n: _subscription(n, _ts(30), status="canceled"), "churned"),
    ("invoice.payment_failed", lambda n: _invoice(n, _ts(30), status="open"), "past_due"),
    ("invoice.paid", lambda n: _invoice(n, _ts(30)), None),
]


@pytest.mark.parametrize("etype,obj,billing", EVENTS, ids=[e[0] for e in EVENTS])
async def test_stripe_events_never_lift_admin_suspension(client, etype, obj, billing):
    """PROBE test_stripe_event_lifts_admin_suspension: a signed Stripe event for a suspended shop
    updates billing only; the shop stays suspended (staff, public actions), with an admin-log note."""
    H, _ = await admin_headers(client)
    n = f"p{uuid.uuid4().hex[:6]}"
    start = "past_due" if billing == "active" else "active"
    oid, h = await _shop(client, n, sub_status=start, past_due_since=platform_today() if start == "past_due" else None)
    token = await _job_token(client, h)
    await _suspend(client, H, oid)

    r = await _post(client, _event(etype, obj(n)))
    assert r.status_code == 200, r.text

    org = await _org(oid)
    assert org_live.is_suspended(org) and org.admin_status == "suspended"
    if billing:
        assert org.sub_status == billing                       # Stripe's view is still kept
    assert (await client.get("/api/auth/me", headers=h)).status_code in (401, 403)
    msg = await client.post(f"/api/public/track/{token}/message", json={"body": "Hello?"})
    assert msg.status_code == 403
    async with AsyncSessionLocal() as db:
        notes = (await db.execute(select(AdminActionLog).where(
            AdminActionLog.org_id == oid, AdminActionLog.action == "stripe_event_while_suspended"))).scalars().all()
    if billing and billing != start:
        assert len(notes) == 1 and notes[0].before == {"billing_status": start}
        assert notes[0].after == {"billing_status": billing}


# ── The two switches ──────────────────────────────────────────────────────────────────────────
async def test_suspend_sets_only_admin_status(client):
    H, _ = await admin_headers(client)
    oid, _h = await _shop(client, f"s{uuid.uuid4().hex[:6]}")
    bad = await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "x"}, headers=H)
    assert bad.status_code == 422
    await _suspend(client, H, oid, reason="Chargebacks")
    org = await _org(oid)
    assert (org.admin_status, org.sub_status, org.admin_status_reason) == ("suspended", "active", "Chargebacks")
    assert org.admin_status_at is not None
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(AdminActionLog).where(
            AdminActionLog.org_id == oid, AdminActionLog.action == "suspend"))).scalar_one()
    assert row.before == {"admin_status": "active"} and row.after["admin_status"] == "suspended"


async def test_unsuspend_restores_access_with_current_billing(client):
    H, _ = await admin_headers(client)
    n = f"u{uuid.uuid4().hex[:6]}"
    oid, h = await _shop(client, n)
    await _suspend(client, H, oid)
    r = await _post(client, _event("customer.subscription.deleted", _subscription(n, _ts(3), status="canceled")))
    assert r.status_code == 200
    r = await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "Sorted out"}, headers=H)
    assert r.status_code == 200, r.text
    org = await _org(oid)
    assert (org.admin_status, org.sub_status) == ("active", "churned")
    me = await client.get("/api/auth/me", headers=h)   # sessions were ended by the suspension
    assert me.status_code == 401 or me.json()["billing"]["read_only"] is True


async def test_unsuspend_of_a_custom_shop_still_takes_a_status(client):
    H, _ = await admin_headers(client)
    oid, _h = await _shop(client, f"c{uuid.uuid4().hex[:6]}", billing_mode="custom", stripe_subscription_id=None,
                          sub_status="trial")
    await _suspend(client, H, oid)
    r = await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "Paid by wire", "status": "active"},
                          headers=H)
    assert r.status_code == 200, r.text
    assert (await _org(oid)).sub_status == "active"


@pytest.mark.parametrize("admin,billing,sub_end,live", [
    ("active", "active", None, True),
    ("suspended", "active", None, False),
    ("active", "active", -30, False),          # past its grace (decision 7)
    ("active", "active", -2, True),            # inside the grace
    ("active", "churned", None, True),         # read-only, not switched off
])
async def test_access_needs_both(admin, billing, sub_end, live):
    today = date(2026, 11, 16)
    org = SimpleNamespace(admin_status=admin, sub_status=billing, active=True, suspend_message=None,
                          sub_end=today + timedelta(days=sub_end) if sub_end is not None else None)
    assert org_live.org_is_live(org, today) is live


async def test_churned_shop_is_read_only_for_staff(client):
    oid, h = await _shop(client, f"r{uuid.uuid4().hex[:6]}", sub_status="churned")
    me = await client.get("/api/auth/me", headers=h)
    assert me.status_code == 200 and me.json()["billing"]["read_only"] is True


async def test_admin_api_still_reports_suspended(client):
    H, _ = await admin_headers(client)
    oid, _h = await _shop(client, f"a{uuid.uuid4().hex[:6]}")
    await _suspend(client, H, oid)
    t = (await client.get(f"/api/admin/tenants/{oid}", headers=H)).json()
    shop = t.get("shop", t)
    assert (shop["sub_status"], shop["billing_status"], shop["admin_status"]) == ("suspended", "active", "suspended")
    assert shop["segment"] == "suspended"
    sus = (await client.get("/api/admin/tenants?segment=suspended&limit=200", headers=H)).json()
    paid = (await client.get("/api/admin/tenants?segment=paid&limit=200", headers=H)).json()
    items = lambda j: {s["id"] for s in (j.get("items") or j.get("shops") or [])}  # noqa: E731
    assert oid in items(sus) and oid not in items(paid)


async def test_patch_tenant_cannot_change_stripe_owned_status(client):
    H, _ = await admin_headers(client)
    oid, _h = await _shop(client, f"t{uuid.uuid4().hex[:6]}")
    r = await client.patch(f"/api/admin/tenants/{oid}", json={"sub_status": "churned", "reason": "test it"}, headers=H)
    assert r.status_code == 409 and r.json()["detail"] == "Stripe sets this shop's billing status. Change it in Stripe."
    assert (await _org(oid)).sub_status == "active"
    # a shop with no Stripe subscription: as today
    oid2, _h = await _shop(client, f"t{uuid.uuid4().hex[:6]}", stripe_subscription_id=None, sub_status="trial")
    r = await client.patch(f"/api/admin/tenants/{oid2}", json={"sub_status": "active", "reason": "Paid"}, headers=H)
    assert r.status_code == 200, r.text
    # a suspended shop: unsuspend first
    await _suspend(client, H, oid2)
    r = await client.patch(f"/api/admin/tenants/{oid2}", json={"sub_status": "trial", "reason": "Paid"}, headers=H)
    assert r.status_code == 409 and "Unsuspend" in r.json()["detail"]


# ── F5: public links off for an admin-suspended shop only ───────────────────────────────────────
async def test_suspended_shop_public_links_off(client):
    H, _ = await admin_headers(client)
    oid, h = await _shop(client, f"l{uuid.uuid4().hex[:6]}")
    token = await _job_token(client, h)
    portal = (await client.post("/api/clients", json={"name": "Po", "phone": "+15550001111"}, headers=h)).json()
    plink = await client.post(f"/api/clients/{portal['id']}/portal-link", headers=h)
    assert plink.status_code == 200, plink.text
    ptoken = plink.json()["token"]
    assert (await client.get(f"/api/public/track/{token}")).status_code == 200
    await _suspend(client, H, oid)
    r = await client.get(f"/api/public/track/{token}")
    assert r.status_code == 403 and r.json()["detail"] == OFF and r.json()["off"] is True
    assert "suspend" not in r.text.lower()
    assert r.json()["shop"]["name"] == "Split Co"
    p = await client.get(f"/api/public/portal/{ptoken}")
    assert p.status_code == 403 and p.json()["detail"] == OFF and p.json()["off"] is True
    assert (await client.get(f"/api/public/appointment/{oid}")).status_code == 403


async def test_lapsed_shop_keeps_the_read_only_track_view(client):
    oid, h = await _shop(client, f"g{uuid.uuid4().hex[:6]}")
    token = await _job_token(client, h)
    from backend.config import settings
    async with AsyncSessionLocal() as db:
        (await db.get(Organisation, oid)).sub_end = platform_today() - timedelta(days=settings.SUB_LAPSE_GRACE_DAYS + 2)
        await db.commit()
    assert (await client.get(f"/api/public/track/{token}")).status_code == 200
    assert (await client.post(f"/api/public/track/{token}/message", json={"body": "Hi"})).status_code == 403


async def test_sub_end_257_unchanged_while_suspended(client):
    H, _ = await admin_headers(client)
    n = f"e{uuid.uuid4().hex[:6]}"
    oid, _h = await _shop(client, n, sub_end=_day(2))
    await _suspend(client, H, oid)
    r = await _post(client, _event("invoice.paid", _invoice(n, _ts(32))))
    assert r.status_code == 200
    org = await _org(oid)
    assert org.sub_end == _day(32) and org.admin_status == "suspended"
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(AdminActionLog).where(
            AdminActionLog.org_id == oid, AdminActionLog.action == "stripe_renewal"))).scalars().first()
