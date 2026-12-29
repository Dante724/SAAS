"""H-37 (security/consistency hardening, NOT Orderry parity) — the purchase-order spend-approval
limit is the owner's and can't be bypassed.

Note: Orderry has no numeric PO approval limit (its approval is a status workflow). Tekly's
`po_approval_threshold` (Build 144ah) is our own feature; the deep test found two holes in it:
1. a technician with stockroom rights could raise the limit in Settings > Inventory;
2. 'Mark as ordered' placed a PO without checking the limit (only 'Send' did).
Both are closed here. Held unmerged pending an owner product decision (keep the numeric limit
hardened vs. drop it to match Orderry's status-only approval).
"""
import pytest

from backend.tests import secfix_c_helpers as C


async def _supplier(client, H, **extra):
    r = await client.post("/api/suppliers", json={"name": "Acme Parts", **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_technician_cannot_raise_po_approval_limit(client, db):
    H, org, loc = await C.shop(client)
    # a stock-managing tech WITHOUT settings rights
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, sid = await C.staff(client, H, rid, location_id=loc, name="Stu")

    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": 500000}, headers=S)
    assert r.status_code == 403, r.text
    # other inventory fields stay editable by the tech
    r = await client.put("/api/staff/inventory-settings", json={"default_vehicle_type": "Van"}, headers=S)
    assert r.status_code == 200, r.text
    # the owner can set the limit
    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": 1000}, headers=H)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_mark_as_ordered_respects_approval_limit(client, db):
    H, org, loc = await C.shop(client)
    assert (await client.put("/api/staff/inventory-settings",
                             json={"po_approval_threshold": 1000}, headers=H)).status_code == 200
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True)
    S, sid = await C.staff(client, H, rid, location_id=loc, name="Stu")

    # a draft PO worth 100,000 — over the limit
    sup = await _supplier(client, H, email="o@acme.dev")
    pid = await C.product(client, H, loc)
    po_id = (await client.post("/api/inventory/po", json={
        "supplier_id": sup, "location_id": loc, "draft": True,
        "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": 100000}]}, headers=H)).json()["po_id"]

    # the tech can't mark it ordered (this used to skip the limit)
    r = await client.post(f"/api/inventory/po/{po_id}/status", json={"status": "ordered"}, headers=S)
    assert r.status_code == 403, r.text
    # a manager (owner) can
    r = await client.post(f"/api/inventory/po/{po_id}/status", json={"status": "ordered"}, headers=H)
    assert r.status_code == 200, r.text
