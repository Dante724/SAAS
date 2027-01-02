"""H-37 — the purchase-order spend-approval limit: OPTIONAL, OFF by default, and once ON it
can't be bypassed, with a proper approve/reject flow behind its own permission.

Owner decision (29 Dec 2026): keep Teckli's numeric PO limit (Build 144ah) but make it an
optional, off-by-default control — blank/zero = no gate at all (small-shop default, matching
plain Orderry, where no approval wording appears). When on, only POs at/above the limit need
approval; placing one needs the dedicated `can_approve_purchase_orders` right. A role without it
is never dead-ended: the PO is parked as a pending approval request a manager can approve/reject.

NOT Orderry parity (Orderry's PO approval is a status workflow with no numeric limit) — this is
Teckli's own hardening, held as its own security PR.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import ApprovalRequest, AuditLog
from backend.tests import secfix_c_helpers as C


async def _supplier(client, H, **extra):
    r = await client.post("/api/suppliers", json={"name": "Acme Parts", **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _po(client, H, loc, cost):
    """A draft PO with one line at `cost` (total = cost)."""
    sup = await _supplier(client, H, email="o@acme.dev")
    pid = await C.product(client, H, loc, name=f"Part {uuid.uuid4().hex[:8]}")
    r = await client.post("/api/inventory/po", json={
        "supplier_id": sup, "location_id": loc, "draft": True,
        "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": cost}]}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["po_id"]


async def _set_limit(client, H, amount):
    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": amount}, headers=H)
    assert r.status_code == 200, r.text


async def _order(client, headers, po_id):
    return await client.post(f"/api/inventory/po/{po_id}/status", json={"status": "ordered"}, headers=headers)


async def _requests(db, org, po_id):
    db.expire_all()
    return (await db.execute(select(ApprovalRequest).where(
        ApprovalRequest.org_id == org, ApprovalRequest.ref_type == "purchase_order",
        ApprovalRequest.ref_id == po_id).order_by(ApprovalRequest.created_at))).scalars().all()


async def _audits(db, org, action):
    db.expire_all()
    return (await db.execute(select(AuditLog).where(
        AuditLog.org_id == org, AuditLog.action == action))).scalars().all()


# ── 1. OFF by default ─────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_no_gate_when_limit_unset(client, db):
    """A brand-new org has no approval gate: a large PO flows with no approval, no parked
    request, placed by a plain stockroom tech."""
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc, name="Stu")
    po_id = await _po(client, H, loc, 999999)
    r = await _order(client, S, po_id)
    assert r.status_code == 200, r.text
    assert await _requests(db, org, po_id) == []
    # and the drawer shows no approval wording when the gate is off
    got = (await client.get(f"/api/inventory/po/{po_id}", headers=H)).json()
    assert got.get("approval", {}).get("over") in (False, None)


# ── 2. Only a manager sets the limit, and the change is logged ──────────────────
@pytest.mark.asyncio
async def test_technician_cannot_raise_po_approval_limit(client, db):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc, name="Stu")

    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": 500000}, headers=S)
    assert r.status_code == 403, r.text
    # other inventory fields stay editable by the tech
    r = await client.put("/api/staff/inventory-settings", json={"default_vehicle_type": "Van"}, headers=S)
    assert r.status_code == 200, r.text
    # the owner can set the limit, and it's recorded in the activity log
    await _set_limit(client, H, 1500)
    rows = await _audits(db, org, "settings.po_approval_limit")
    assert rows and float(rows[-1].diff.get("to")) == 1500


# ── 3. Placing over the limit without the right parks for approval (no dead-end) ─
@pytest.mark.asyncio
async def test_over_limit_mark_ordered_parks_for_approval(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc, name="Stu")
    po_id = await _po(client, H, loc, 100000)

    r = await _order(client, S, po_id)
    assert r.status_code == 403 and "approval" in r.text.lower(), r.text
    reqs = await _requests(db, org, po_id)
    assert len(reqs) == 1 and reqs[0].status == "pending" and reqs[0].kind == "po"
    # a second blocked attempt does not pile up a duplicate request
    await _order(client, S, po_id)
    assert len(await _requests(db, org, po_id)) == 1
    # the owner (who holds the approval right) places it → ordered, request approved, logged
    r = await _order(client, H, po_id)
    assert r.status_code == 200 and r.json()["status"] == "ordered", r.text
    reqs = await _requests(db, org, po_id)
    assert reqs[0].status == "approved"
    assert await _audits(db, org, "po.approve")


# ── 4. Sending over the limit without the right parks too ───────────────────────
@pytest.mark.asyncio
async def test_over_limit_send_parks_for_approval(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc, name="Stu")
    po_id = await _po(client, H, loc, 100000)

    r = await client.post(f"/api/inventory/po/{po_id}/send", json={"channel": "email"}, headers=S)
    assert r.status_code == 403 and "approval" in r.text.lower(), r.text
    assert len(await _requests(db, org, po_id)) == 1


# ── 5. Receiving can't slip past the gate ───────────────────────────────────────
@pytest.mark.asyncio
async def test_receive_cannot_bypass_limit(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    po_id = await _po(client, H, loc, 100000)   # draft, over the limit
    # a draft can't be received at all — it must be ordered first, which needs approval
    r = await client.post(f"/api/inventory/po/{po_id}/receive", json={"lines": []}, headers=H)
    assert r.status_code == 409 and "ordered" in r.text.lower(), r.text


# ── 6. The approval right is a right of its own, not "manage settings" ──────────
@pytest.mark.asyncio
async def test_approval_right_is_separate_from_settings(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    # role A: the approval right, but NOT settings → can place over the limit
    a = await C.role(db, org, "Buyer", can_manage_inventory=True, can_create_purchase_orders=True,
                     can_approve_purchase_orders=True)
    A, _ = await C.staff(client, H, a, location_id=loc, name="Ada")
    po1 = await _po(client, H, loc, 100000)
    assert (await _order(client, A, po1)).status_code == 200

    # role B: settings but approval explicitly OFF → may set the limit, may NOT place over it
    b = await C.role(db, org, "Admin", can_manage_inventory=True, can_create_purchase_orders=True,
                     can_manage_settings=True, can_view_purchase_price=True, can_approve_purchase_orders=False)
    B, _ = await C.staff(client, H, b, location_id=loc, name="Ben")
    assert (await client.put("/api/staff/inventory-settings",
                             json={"po_approval_threshold": 2000}, headers=B)).status_code == 200
    po2 = await _po(client, H, loc, 100000)
    assert (await _order(client, B, po2)).status_code == 403

    # role C: settings without purchase prices → the limit is a cost figure: neither read nor set
    c = await C.role(db, org, "Office", can_manage_settings=True, can_view_purchase_price=False)
    cat, _ = await C.staff(client, H, c, location_id=loc, name="Cat")
    assert (await client.put("/api/staff/inventory-settings",
                             json={"po_approval_threshold": 9000}, headers=cat)).status_code == 403
    assert "po_approval_threshold" not in (await client.get("/api/staff/inventory-settings", headers=cat)).json()
    assert (await client.get("/api/staff/inventory-settings", headers=H)).json()["po_approval_threshold"] == 2000


# ── 7. Reject keeps the PO in draft and logs it ─────────────────────────────────
@pytest.mark.asyncio
async def test_reject_keeps_draft_and_logs(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc, name="Stu")
    po_id = await _po(client, H, loc, 100000)
    assert (await _order(client, S, po_id)).status_code == 403

    r = await client.post(f"/api/inventory/po/{po_id}/reject", json={"reason": "too dear"}, headers=H)
    assert r.status_code == 200, r.text
    reqs = await _requests(db, org, po_id)
    assert reqs[0].status == "rejected"
    got = (await client.get(f"/api/inventory/po/{po_id}", headers=H)).json()
    assert got["status"] == "draft"
    assert await _audits(db, org, "po.reject")

    # a role without the approval right can't reject either
    r = await client.post(f"/api/inventory/po/{po_id}/reject", json={}, headers=S)
    assert r.status_code == 403, r.text


# ── 8. The PO detail exposes the approval state for the drawer ──────────────────
@pytest.mark.asyncio
async def test_get_po_exposes_approval_state(client, db):
    H, org, loc = await C.shop(client)
    await _set_limit(client, H, 1000)
    po_id = await _po(client, H, loc, 100000)
    ap = (await client.get(f"/api/inventory/po/{po_id}", headers=H)).json()["approval"]
    assert ap["over"] is True and ap["needs"] is True
    assert ap["can_approve"] is True            # the owner always may
    assert float(ap["limit"]) == 1000
