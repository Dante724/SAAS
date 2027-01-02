"""144ah — PO spend-approval gate: over-threshold POs need a manager to send."""
import pytest
from sqlalchemy import select

from backend.models import ApprovalRequest, Employee, Organisation, Role, Supplier
from backend.services.auth import hash_password


async def _login(client, email, pw):
    r = await client.post("/api/auth/token", data={"username": email, "password": pw})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _po(client, tenant, sid, loc, cost, draft=True):
    pid = (await client.post("/api/inventory/parts", json={"name": f"P{cost}", "sku": f"S{cost}"}, headers=tenant)).json()["id"]
    return (await client.post("/api/inventory/po", headers=tenant, json={
        "supplier_id": sid, "location_id": loc, "draft": draft,
        "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": cost}]})).json()["po_id"]


@pytest.mark.asyncio
async def test_over_threshold_needs_manager(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    admin = (await db.execute(select(Employee).where(Employee.org_id == org.id))).scalars().first()
    org.po_approval_threshold = 100
    # restricted role: explicitly denied settings management (a buyer, not a manager)
    role = Role(org_id=org.id, name="Buyer", permissions={"can_manage_settings": False})
    db.add(role)
    await db.flush()
    buyer = Employee(org_id=org.id, location_id=admin.location_id, role_id=role.id,
                     name="Buyer", email="buyer@appr.test", password_hash=hash_password("pw-buyer-123"), active=True)
    db.add(buyer)
    await db.commit()
    # H-16: emailing a PO needs the supplier's email on file (this test is about the approval gate)
    sid = (await client.post("/api/suppliers", json={"name": "Acme", "email": "acme@appr.test"}, headers=tenant)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]

    big = await _po(client, tenant, sid, loc, 250)     # > 100
    small = await _po(client, tenant, sid, loc, 40)    # < 100
    bh = await _login(client, "buyer@appr.test", "pw-buyer-123")

    # buyer blocked on the big PO, allowed on the small one
    blocked = await client.post(f"/api/inventory/po/{big}/send", headers=bh, json={"channel": "email"})
    assert blocked.status_code == 403
    detail = blocked.json()["detail"]
    # H-37: the over-limit PO is parked for approval, not dead-ended; this buyer can see prices,
    # so the total is named in the refusal.
    assert "approval limit" in detail and "250" in detail
    asked = (await db.execute(select(ApprovalRequest).where(ApprovalRequest.ref_id == big))).scalars().all()
    assert [(a.status, float(a.amount)) for a in asked] == [("pending", 250)]
    assert (await client.post(f"/api/inventory/po/{small}/send", headers=bh, json={"channel": "email"})).status_code == 200
    # admin (no restricted role) can send the big one
    assert (await client.post(f"/api/inventory/po/{big}/send", headers=tenant, json={"channel": "email"})).status_code == 200


@pytest.mark.asyncio
async def test_over_threshold_refusal_hides_the_total_from_a_no_price_role(client, tenant, db):
    """392: the PO total is a cost figure. A buyer without the purchase-price right who trips the
    approval gate is told only that it's over the limit — the total never appears in the refusal."""
    org = (await db.execute(select(Organisation))).scalars().first()
    admin = (await db.execute(select(Employee).where(Employee.org_id == org.id))).scalars().first()
    org.po_approval_threshold = 100
    role = Role(org_id=org.id, name="BuyerNoPrice",
                permissions={"can_manage_settings": False, "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    emp = Employee(org_id=org.id, location_id=admin.location_id, role_id=role.id, name="NP Buyer",
                   email="npbuyer@appr.test", password_hash=hash_password("pw-buyer-123"), active=True)
    db.add(emp)
    await db.commit()
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    big = await _po(client, tenant, sid, loc, 250)      # total 250 > 100
    bh = await _login(client, "npbuyer@appr.test", "pw-buyer-123")

    r = await client.post(f"/api/inventory/po/{big}/send", headers=bh, json={"channel": "email"})
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert "over the approval limit" in detail       # still told why it's blocked
    assert "PO total" not in detail and "250" not in detail   # but the cost figure is withheld
    assert (await db.execute(select(ApprovalRequest.status).where(ApprovalRequest.ref_id == big))).scalars().all() == ["pending"]


@pytest.mark.asyncio
async def test_sent_message_to_supplier_omits_the_po_total(client, tenant, db):
    """392: the message written into the supplier's inbox thread lists the parts and quantities only. The PO
    total is kept out of it, since staff without the purchase-price right can read the thread."""
    import re

    from backend.models import InboxMessage, Supplier
    org = (await db.execute(select(Organisation))).scalars().first()
    cid = (await client.post("/api/clients", json={"name": "Acme Co", "email": "acme@x.dev"}, headers=tenant)).json()["id"]
    sid = (await client.post("/api/suppliers", json={"name": "Acme", "email": "acme@x.dev"}, headers=tenant)).json()["id"]
    sup = (await db.execute(select(Supplier).where(Supplier.id == sid))).scalar_one()
    sup.client_id = cid          # a linked supplier gets a thread + message on send
    await db.commit()
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    po = await _po(client, tenant, sid, loc, 250)        # a 250.00 total that must not leak

    sent = await client.post(f"/api/inventory/po/{po}/send", headers=tenant, json={"channel": "email"})
    assert sent.status_code == 200 and sent.json()["logged"] is True
    msg = (await db.execute(select(InboxMessage).where(InboxMessage.org_id == org.id))).scalars().all()[-1]
    assert "1 x P250" in msg.body
    assert not re.search(r"\b250\b", msg.body) and not re.search(r"\d+[.,]\d{2}", msg.body)   # no total / money figure


@pytest.mark.asyncio
async def test_threshold_roundtrips_through_settings(client, tenant):
    await client.put("/api/staff/inventory-settings", headers=tenant, json={"po_approval_threshold": 500})
    got = (await client.get("/api/staff/inventory-settings", headers=tenant)).json()
    assert got["po_approval_threshold"] == 500
