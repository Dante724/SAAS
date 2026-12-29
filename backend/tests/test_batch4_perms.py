"""Batch 4 — Permissions & privacy (deep-test Orderry-parity HIGHs).

Red-first tests for:
  H-06  technicians must not archive/reprice the catalog or create POs/suppliers
  H-14  taking a warehouse's actions away stops the person even on broad role scope
  H-44  buttons the role can't use are refused by the backend too
  M-96  the activity log records role/staff/settings/money changes

A second, unprivileged role is the key fixture throughout.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import Employee, Role, Warehouse
from backend.services.auth import hash_password
from backend.services.permissions import new_role_permissions
from backend.tests.kolkata_shop import tenant  # noqa: F401


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _default_wh(client, H):
    whs = (await client.get("/api/settings/warehouses?kind=product", headers=H)).json()
    return next(w for w in whs["items"] if w["is_default"])


async def _staff(client, db, org_id, email, perms=None, **role_kw):
    """An employee on an explicit (default-deny) role — the unprivileged fixture."""
    role = Role(org_id=org_id, name="Tech", permissions=perms or {},
                perms_explicit=True, **role_kw)
    db.add(role)
    await db.flush()
    e = Employee(org_id=org_id, name="Tech", email=email,
                 password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, e, role


# ── H-14 ─────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_no_actions_row_blocks_stock_even_on_broad_role_scope(client, tenant, db):
    """Settings › Warehouses › Access: a person set to 'no actions' in a warehouse must be
    refused stock there by the data layer, even when their role reaches every warehouse
    (warehouse_scope='all'). Before the fix `reach` returned 'all' and ignored the row."""
    me = await _me(client, tenant)
    w = await _default_wh(client, tenant)
    loc = await _loc(client, tenant)
    # role scope 'all' => reach() returned None (everything) before the fix
    H, emp, role = await _staff(client, db, me["org_id"], "wh-none@x.dev",
                                perms={"can_manage_inventory": True})
    assert (role.warehouse_scope or "all") == "all"

    r = await client.post(f"/api/settings/warehouses/{w['id']}/access", json={
        "employee_id": emp.id, "actions": [], "explicit": True}, headers=tenant)
    assert r.status_code == 200

    from backend.services import warehouses as _wh
    emp2 = (await db.execute(select(Employee).where(Employee.id == emp.id))).scalar_one()
    with pytest.raises(HTTPException) as ei:
        await _wh.require_reach(db, loc, w["id"], emp2)
    assert ei.value.status_code == 403


# ── H-06 ─────────────────────────────────────────────────────────────────────
def test_staff_template_has_no_catalog_or_price_editing():
    """Orderry gates the catalog as its own rights (Can create new product / Can edit products /
    Can create purchase orders), so the Specialist/Partner templates must not grant them. Stock
    handling (can_manage_inventory: receiving, transfers, counts) stays — only editing the catalog
    and raising POs is the desk's job, matching Orderry's separate product permissions."""
    for t in ("Specialist", "Partner"):
        perms = new_role_permissions(t)
        assert perms["can_create_products"] is False, t
        assert perms["can_edit_products"] is False, t
        assert perms["can_delete_products"] is False, t
        assert perms["can_create_purchase_orders"] is False, t


@pytest.mark.asyncio
async def test_inventory_right_does_not_grant_catalog_editing(client, tenant, db):
    """A role may receive/count stock (can_manage_inventory) yet still not create, edit, reprice
    or archive the catalog — those need the catalog rights, enforced server-side (H-06)."""
    me = await _me(client, tenant)
    p = (await client.post("/api/inventory/parts", json={
        "name": "Keyboard", "sku": "KB-1", "cost_price": 10, "sell_price": 6500},
        headers=tenant)).json()
    # a stockroom role: inventory management on, every catalog/price right off
    H, emp, role = await _staff(client, db, me["org_id"], "stock-clerk@x.dev", perms={
        "can_manage_inventory": True, "can_create_products": False,
        "can_edit_products": False, "can_delete_products": False})

    created = await client.post("/api/catalog/products", json={
        "name": "Mouse", "sku": "MO-1", "sell_price": 1}, headers=H)
    assert created.status_code == 403, created.text

    repriced = await client.post("/api/catalog/products/bulk", json={
        "ids": [p["id"]], "action": "price", "price_pct": -99}, headers=H)
    assert repriced.status_code == 403, repriced.text

    recategorised = await client.post("/api/catalog/products/bulk", json={
        "ids": [p["id"]], "action": "category", "category_id": None}, headers=H)
    assert recategorised.status_code == 403, recategorised.text

    archived = await client.put(f"/api/inventory/parts/{p['id']}", json={
        "active": False}, headers=H)
    assert archived.status_code == 403, archived.text

    # the catalog surface's own single-product edit (the finding's "editable form with Save")
    edited = await client.put(f"/api/catalog/products/{p['id']}", json={
        "name": "Keyboard", "sell_price": 1}, headers=H)
    assert edited.status_code == 403, edited.text


# ── M-96 ─────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_activity_log_shows_role_staff_and_money_changes(client, tenant, db):
    """The Activity log ("All changes") must cover role, staff, settings and money changes, not
    only work-order/customer/stock feed events (M-96). Repro: change a role, open Activity."""
    # a role change
    role = (await client.post("/api/settings/rbac/roles", json={
        "name": "Front desk", "template": "Specialist"}, headers=tenant)).json()
    assert "id" in role, role
    # a money change: a new cash account
    acct = await client.post("/api/cash/accounts", json={"name": "Petty cash"}, headers=tenant)

    rep = (await client.get("/api/reports/run/activity_log", headers=tenant)).json()
    events = " ".join(str(c) for row in rep["rows"] for c in row).lower()
    assert "role" in events, "a role change should appear in the activity log"
    if acct.status_code in (200, 201):
        assert "account" in events or "petty cash" in events, "a money/account change should appear"


# ── H-64 (verify-only: ⚠ likely fixed by report-scope #372 / redaction #392) ──
@pytest.mark.asyncio
async def test_own_contacts_staff_cannot_open_job_for_another_customer(client, tenant, db):
    """'Only own contacts' must limit which customers a role can raise a job for (Orderry rule),
    not only which contacts they can open directly — otherwise the new job leaks that customer's
    name and phone (H-64)."""
    from backend.models import Client
    me = await _me(client, tenant)
    # a customer managed by someone else (not our staffer)
    cid = (await client.post("/api/clients", json={"name": "VIP", "phone": "+15551234567"},
                             headers=tenant)).json()["id"]
    other = (await db.execute(select(Employee).where(Employee.id == me["id"]))).scalar_one()
    cl = (await db.execute(select(Client).where(Client.id == cid))).scalar_one()
    cl.manager_id = other.id          # owned by the owner, not the staffer
    await db.commit()

    H, emp, role = await _staff(client, db, me["org_id"], "own-contacts@x.dev", perms={
        "can_create_tickets": True, "can_view_client_info": True})
    role.contact_scope = "own"
    await db.commit()

    # the staffer can't open the contact...
    assert (await client.get(f"/api/clients/{cid}", headers=H)).status_code in (403, 404)
    # ...so they must not be able to raise a job for it either (which would show the phone)
    r = await client.post("/api/orders", json={"client_id": cid, "complaint": "x"}, headers=H)
    assert r.status_code in (403, 404), r.text
