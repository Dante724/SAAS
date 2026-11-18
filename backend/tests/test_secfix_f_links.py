"""Security wave PR F (audit public.md F4): a tracking link staff turned off stays off.

Revoking a job's link used to clear the token, which looked exactly like "never had one", so the
public lookup (order number + phone) minted a fresh working link for whoever asked (probe
``test_lookup_reissues_revoked_link``). Now the revocation is recorded
(``orders.public_token_revoked_at``) and only staff "New link" / "Rotate" clears it.

Owner call F4: lookup is the same as today for live links; for a revoked link it answers a plain
"turned off by the shop" message (410), with no send-to-contact.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.db.database import AsyncSessionLocal
from backend.models import AuditLog, Order
from backend.tests.test_flow_comms_fixes import _estimate, _shop

pytestmark = pytest.mark.asyncio

REVOKED = "This link was turned off by the shop. Please contact them."
TURNED_OFF = 'The tracking link for this job is turned off. Press "New link" on the job first, then send again.'


async def _job(client, h):
    phone = f"+1555{uuid.uuid4().int % 10**7:07d}"
    cid = (await client.post("/api/clients", json={"name": "Lu", "phone": phone}, headers=h)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                           headers=h)).json()
    tok = (await client.post(f"/api/orders/{o['id']}/public-link", headers=h)).json()["token"]
    return o, phone, tok


async def _order(oid):
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(Order).where(Order.id == oid)
                                 .execution_options(skip_tenant_filter=True))).scalar_one()


async def test_lookup_does_not_reissue_revoked_link(client, tenant):
    """PROBE test_lookup_reissues_revoked_link."""
    o, phone, old = await _job(client, tenant)
    r = await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=tenant)
    assert r.status_code == 200
    look = await client.post("/api/public/lookup", json={"order_number": o["order_number"], "phone": phone})
    assert look.status_code == 410, look.text
    assert look.json() == {"detail": REVOKED, "revoked": True}
    row = await _order(o["id"])
    assert row.public_token_hash is None and row.public_token_revoked_at is not None
    assert (await client.get(f"/api/public/track/{old}")).status_code == 404


async def test_lookup_same_as_today_for_live_links(client, tenant):
    o, phone, tok = await _job(client, tenant)
    look = await client.post("/api/public/lookup", json={"order_number": o["order_number"], "phone": phone})
    assert look.status_code == 200 and look.json() == {"token": tok, "track_path": f"/track/{tok}"}


async def test_lookup_uses_unique_public_token_for_a_never_minted_job(client, tenant, monkeypatch):
    o, phone, _tok = await _job(client, tenant)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(Order).where(Order.id == o["id"])
                                .execution_options(skip_tenant_filter=True))).scalar_one()
        row.public_token_hash = row.public_token_enc = None    # a legacy job that never had a link
        row.legacy_public_token = None
        await db.commit()
    from backend.routers import orders as orders_router
    calls = []
    real = orders_router.unique_public_token

    async def spy(db):
        calls.append(1)
        return await real(db)
    monkeypatch.setattr(orders_router, "unique_public_token", spy)
    look = await client.post("/api/public/lookup", json={"order_number": o["order_number"], "phone": phone})
    assert look.status_code == 200 and calls
    assert (await client.get(f"/api/public/track/{look.json()['token']}")).status_code == 200


async def test_staff_new_link_clears_revocation(client, tenant):
    o, phone, _tok = await _job(client, tenant)
    await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=tenant)
    r = await client.post(f"/api/orders/{o['id']}/public-link", headers=tenant)
    assert r.status_code == 200
    new = r.json()["token"]
    assert (await _order(o["id"])).public_token_revoked_at is None
    assert (await client.get(f"/api/public/track/{new}")).status_code == 200
    look = await client.post("/api/public/lookup", json={"order_number": o["order_number"], "phone": phone})
    assert look.status_code == 200 and look.json()["token"] == new
    # rotate after a revoke clears it too
    await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=tenant)
    r = await client.post(f"/api/orders/{o['id']}/public-link/rotate", headers=tenant)
    assert r.status_code == 200 and (await _order(o["id"])).public_token_revoked_at is None
    async with AsyncSessionLocal() as db:
        acts = {a for (a,) in (await db.execute(select(AuditLog.action).where(
            AuditLog.entity_id == o["id"]).execution_options(skip_tenant_filter=True))).all()}
    assert {"order.track_link_revoked", "order.track_link_created", "order.track_link_rotated"} <= acts


async def test_send_estimate_after_revoke_is_refused(client):
    H, _me, loc, cid = await _shop(client)
    o, _tok = await _estimate(client, H, loc, cid)
    await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=H)
    r = await client.post(f"/api/orders/{o['id']}/send-estimate", json={"channel": "sms"}, headers=H)
    assert r.status_code == 409 and r.json()["detail"] == TURNED_OFF
    assert (await _order(o["id"])).public_token_hash is None


async def test_publish_recommendation_after_revoke_is_refused(client, tenant, db):
    from backend.models import Organisation
    o, _phone, _tok = await _job(client, tenant)
    org = (await db.execute(select(Organisation).where(Organisation.id == (await _order(o["id"])).org_id))).scalar_one()
    org.oe_allow_recommend = True
    await db.commit()
    rid = (await client.post(f"/api/orders/{o['id']}/recommendations", headers=tenant,
                             json={"title": "Brakes", "kind": "custom", "unit_price": 10})).json()["id"]
    await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=tenant)
    r = await client.post(f"/api/orders/{o['id']}/recommendations/{rid}/publish", headers=tenant)
    assert r.status_code == 409 and r.json()["detail"] == TURNED_OFF
    assert (await _order(o["id"])).public_token_hash is None


async def test_ensure_link_respects_revocation(client, tenant):
    from backend.services import track_links
    o, _phone, tok = await _job(client, tenant)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(Order).where(Order.id == o["id"])
                                .execution_options(skip_tenant_filter=True))).scalar_one()
        assert await track_links.ensure_link(db, row) == tok
        track_links.revoke(row)
        assert track_links.is_revoked(row) and await track_links.ensure_link(db, row) is None
        assert row.public_token_hash is None


async def test_invoice_email_after_revoke_goes_without_the_link(client, capsys):
    H, _me, loc, cid = await _shop(client)
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                           headers=H)).json()
    inv = await client.post("/api/finance/invoices", json={"order_id": o["id"], "client_id": cid, "subtotal": 50},
                            headers=H)
    assert inv.status_code < 300, inv.text
    await client.post(f"/api/orders/{o['id']}/public-link/revoke", headers=H)
    capsys.readouterr()
    r = await client.post(f"/api/finance/invoices/{inv.json()['id']}/send", json={"channel": "sms"}, headers=H)
    assert r.status_code == 200, r.text
    out = capsys.readouterr().out
    assert "[notify:" in out and "/track/" not in out
    assert (await _order(o["id"])).public_token_hash is None
