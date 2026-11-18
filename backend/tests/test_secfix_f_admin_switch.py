"""The platform admin's direct on/off switch for a shop (owner, approving PR #262: "there should be a
direct option to suspend or turn on").

The console's Suspend / Turn back on buttons call POST /api/admin/tenants/{id}/suspend and /unsuspend.
Both act on ``admin_status`` only and never on the billing status Stripe owns:
- Suspend needs a reason, signs out the shop's staff, and turns off its public pages, kiosk and texts.
- Turn back on clears the suspension; billing stays exactly as Stripe (or the billing terms) set it.
- Both write the admin action log; only admins whose role has the "suspend" permission may use them.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.db.database import AsyncSessionLocal
from backend.models import AdminActionLog, Checkin, Organisation
from backend.services import org_live
from backend.services.dates import platform_today
from backend.tests.admin_helpers import admin_headers
from backend.tests.test_self_checkin import _body, _setup
from backend.tests.test_stripe_sub_end import (
    _event,
    _post,
    _subscription,
    _ts,
    stripe_cfg,  # noqa: F401  (autouse fixture)
)

pytestmark = pytest.mark.asyncio


async def _shop(client, n, **fields):
    email = f"sw-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Switch Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    oid = r.json()["org_id"]
    async with AsyncSessionLocal() as db:
        org = await db.get(Organisation, oid)
        org.sub_status = "active"
        org.stripe_customer_id, org.stripe_subscription_id = f"cus_{n}", f"sub_{n}"
        for k, v in fields.items():
            setattr(org, k, v)
        await db.commit()
    return oid, {"Authorization": f"Bearer {r.json()['access_token']}"}, email


async def _org(oid):
    async with AsyncSessionLocal() as db:
        return await db.get(Organisation, oid)


async def _log(oid, action):
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(AdminActionLog).where(
            AdminActionLog.org_id == oid, AdminActionLog.action == action))).scalars().all()


# a) ────────────────────────────────────────────────────────────────────────────────────────────
async def test_a_stripe_event_cannot_lift_an_admin_suspension(client):
    H, _ = await admin_headers(client)
    n = f"a{uuid.uuid4().hex[:6]}"
    oid, h, _e = await _shop(client, n, sub_status="past_due", past_due_since=platform_today())
    assert (await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=H)).status_code == 200
    assert (await _post(client, _event("customer.subscription.updated", _subscription(n, _ts(30))))).status_code == 200
    org = await _org(oid)
    assert org.admin_status == "suspended" and org_live.is_suspended(org) and org.sub_status == "active"


# b) ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("billing", ["past_due", "churned", "active"])
async def test_b_turn_back_on_lifts_it_and_billing_stays_as_stripe_set_it(client, billing):
    H, _ = await admin_headers(client)
    n = f"b{uuid.uuid4().hex[:6]}"
    oid, _h, email = await _shop(client, n)
    assert (await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=H)).status_code == 200
    status = {"past_due": "past_due", "churned": "canceled", "active": "active"}[billing]
    etype = "customer.subscription.deleted" if billing == "churned" else "customer.subscription.updated"
    assert (await _post(client, _event(etype, _subscription(n, _ts(30), status=status)))).status_code == 200
    # an old client may still send a "status": it never changes billing any more
    r = await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "Sorted out", "status": "trial"},
                          headers=H)
    assert r.status_code == 200, r.text
    org = await _org(oid)
    assert org.admin_status == "active" and not org_live.is_suspended(org) and org.sub_status == billing
    assert org.suspend_message is None
    login = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    assert login.status_code == 200, login.text           # staff can sign in again
    row = (await _log(oid, "unsuspend"))[-1]
    assert row.before["admin_status"] == "suspended" and row.after["admin_status"] == "active"
    assert row.after["billing_status"] == billing and row.reason == "Sorted out"


async def test_b_turn_back_on_leaves_a_custom_shops_billing_too(client):
    H, _ = await admin_headers(client)
    oid, _h, _e = await _shop(client, f"c{uuid.uuid4().hex[:6]}", billing_mode="custom",
                              stripe_subscription_id=None, sub_status="trial")
    await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=H)
    r = await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "Paid", "status": "active"}, headers=H)
    assert r.status_code == 200
    assert (await _org(oid)).sub_status == "trial"     # billing terms are their own action


# c) ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body", [{}, {"reason": ""}, {"reason": "  "}, {"reason": "    "}, {"reason": "ab"}])
async def test_c_suspend_needs_a_reason(client, body):
    H, _ = await admin_headers(client)
    oid, h, _e = await _shop(client, f"r{uuid.uuid4().hex[:6]}")
    r = await client.post(f"/api/admin/tenants/{oid}/suspend", json=body, headers=H)
    assert r.status_code == 422
    assert (await _org(oid)).admin_status == "active"
    assert (await client.get("/api/auth/me", headers=h)).status_code == 200
    assert not await _log(oid, "suspend")


async def test_c_turn_back_on_needs_a_reason_too(client):
    H, _ = await admin_headers(client)
    oid, _h, _e = await _shop(client, f"q{uuid.uuid4().hex[:6]}")
    await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=H)
    assert (await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "  "}, headers=H)).status_code == 422
    assert (await _org(oid)).admin_status == "suspended"


# d) ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", ["sales", "sales_am", "support", "account_manager"])
async def test_d_roles_without_the_suspend_right_get_403_on_both(client, role):
    from backend.services.admin_access import BUILTIN_ROLES
    assert not BUILTIN_ROLES[role]["permissions"].get("suspend")
    OWN, _ = await admin_headers(client)
    H, _ = await admin_headers(client, role=role)
    oid, _h, _e = await _shop(client, f"d{uuid.uuid4().hex[:6]}", sub_status="trial", stripe_subscription_id=None)
    assert (await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=H)).status_code == 403
    assert (await _org(oid)).admin_status == "active"
    assert (await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "Abuse"}, headers=OWN)).status_code == 200
    assert (await client.post(f"/api/admin/tenants/{oid}/unsuspend", json={"reason": "Fine"}, headers=H)).status_code == 403
    assert (await _org(oid)).admin_status == "suspended"


# e) ────────────────────────────────────────────────────────────────────────────────────────────
async def test_e_suspend_signs_staff_out_and_turns_off_public_pages_kiosk_and_texts(client, monkeypatch):
    from backend.services import checkin as svc
    from backend.services import notifications, org_creds
    sent = []

    class _Sms:
        async def send(self, recipient, subject, body):
            sent.append(recipient)
            return {"status": "sent"}

    async def creds(db, org_id, kind, **kw):
        return {"account_sid": "AC1", "auth_token": "t", "from_number": "+15550000000"}
    monkeypatch.setattr(org_creds, "effective", creds)
    monkeypatch.setattr(notifications, "_adapter_for", lambda channel, c: _Sms())

    H, _ = await admin_headers(client)
    oid, h, email = await _shop(client, f"e{uuid.uuid4().hex[:6]}")
    s = await _setup(client, h)
    p = s["point"]
    assert (await client.put(f"/api/checkins/points/{p['id']}", json={**p, "kiosk": True}, headers=h)).status_code == 200
    kiosk = f"/api/public/checkin/{s['token']}"
    dev = (await client.post(f"{kiosk}/pair", headers=h)).json()["device_secret"]
    first = await client.post(kiosk, json=_body(s), headers={"X-Kiosk-Device": dev})
    assert first.status_code == 201 and first.json()["texted"] is True and len(sent) == 1
    phone = f"+1555{uuid.uuid4().int % 10**7:07d}"
    cid = (await client.post("/api/clients", json={"name": "Cu", "phone": phone}, headers=h)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"}, headers=h)).json()
    track = (await client.post(f"/api/orders/{o['id']}/public-link", headers=h)).json()["token"]
    portal = (await client.post(f"/api/clients/{cid}/portal-link", headers=h)).json()["token"]

    r = await client.post(f"/api/admin/tenants/{oid}/suspend", json={"reason": "SMS pumping"}, headers=H)
    assert r.status_code == 200
    row = (await _log(oid, "suspend"))[-1]
    assert row.reason == "SMS pumping" and row.after["admin_status"] == "suspended" and row.admin_email

    # staff: the open session is gone and signing in again is refused
    assert (await client.get("/api/auth/me", headers=h)).status_code in (401, 403)
    assert (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).status_code == 403
    # public pages
    assert (await client.get(f"/api/public/track/{track}")).status_code == 403
    assert (await client.get(f"/api/public/portal/{portal}")).status_code == 403
    assert (await client.get(f"/api/public/appointment/{oid}")).status_code == 403
    # kiosk: even the paired tablet takes no check-ins
    assert (await client.get(kiosk, headers={"X-Kiosk-Device": dev})).status_code == 403
    assert (await client.post(kiosk, json=_body(s, phone="+1 555 040 0001"),
                              headers={"X-Kiosk-Device": dev})).status_code == 403
    # texts
    async with AsyncSessionLocal() as db:
        c = (await db.execute(select(Checkin).where(Checkin.org_id == oid)
                              .execution_options(skip_tenant_filter=True))).scalars().first()
        assert await svc.text_customer(db, c, "+1 555 014 2290", "Called", "checkin_called") == "skipped"
    assert len(sent) == 1
    # Stripe's billing is untouched by the switch
    assert (await _org(oid)).sub_status == "active"
