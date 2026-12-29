"""Orderry-parity write-off permissions (h51).

Write-off used to ride the broad `can_manage_inventory` right. Orderry gates it behind dedicated
rights (help.orderry.com article 9145981):
  - asset write-off  → "Can write-off assets"           (can_write_off_assets)
  - stock write-off  → a "Write-offs" group:            (can_view/create/edit/delete_write_offs)

These tests prove the split end to end:
  (a) a role WITHOUT the right is 403'd; a role WITH it succeeds;
  (b) `can_manage_inventory` alone no longer authorises any write-off;
  (c) the new lower-role templates default the rights OFF (our choice, not documented Orderry);
  (d) every write-off and its reversal lands in the activity log (AuditLog).
The migration is covered in test_h51_migration.py.
"""
import pytest
from sqlalchemy import select

from backend.models import AuditLog, Employee, Role
from backend.services.auth import hash_password
from backend.services.permissions import new_role_permissions


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _staff(client, db, org_id, email, perms):
    """An employee on an explicit (default-deny) role carrying exactly `perms`."""
    role = Role(org_id=org_id, name="Bench", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    e = Employee(org_id=org_id, name="Bench", email=email,
                 password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


async def _asset(client, H, serial="WO-AST-1"):
    r = await client.post("/api/assets", json={
        "asset_type": "device", "brand": "Apple", "model": "iPad", "serial": serial,
        "owner_type": "company"}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _part_with_stock(client, H, loc, sku, qty=10):
    p = (await client.post("/api/inventory/parts", json={"name": "WO Part", "sku": sku}, headers=H)).json()
    await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": p["id"], "qty": qty, "purchase_price": 5}]}, headers=H)
    return p["id"]


async def _make_write_off(client, H, loc, pid, qty=1, reason="damaged"):
    r = await client.post("/api/stock-docs/write-offs", json={
        "location_id": loc, "reason": reason, "lines": [{"part_id": pid, "qty": qty}]}, headers=H)
    return r


# ── ASSET write-off → can_write_off_assets ──────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_asset_write_off_needs_the_asset_right(client, tenant, db):
    me = await _me(client, tenant)
    aid1 = await _asset(client, tenant, "WO-AST-A")
    aid2 = await _asset(client, tenant, "WO-AST-B")

    # No write-off right (but can view assets) → refused
    no = await _staff(client, db, me["org_id"], "no-asset-wo@x.dev",
                      {"can_view_asset_info": True, "can_write_off_assets": False})
    r = await client.post(f"/api/assets/{aid1}/write-off", json={"note": "x"}, headers=no)
    assert r.status_code == 403, r.text

    # The right alone (no can_manage_inventory) → allowed
    yes = await _staff(client, db, me["org_id"], "yes-asset-wo@x.dev",
                       {"can_view_asset_info": True, "can_write_off_assets": True})
    r = await client.post(f"/api/assets/{aid2}/write-off", json={"note": "Water damage"}, headers=yes)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_manage_inventory_alone_does_not_authorise_asset_write_off(client, tenant, db):
    """The whole point of the split: broad inventory management no longer writes off assets."""
    me = await _me(client, tenant)
    aid = await _asset(client, tenant, "WO-AST-C")
    H = await _staff(client, db, me["org_id"], "inv-only-asset@x.dev",
                     {"can_view_asset_info": True, "can_manage_inventory": True,
                      "can_write_off_assets": False})
    r = await client.post(f"/api/assets/{aid}/write-off", json={}, headers=H)
    assert r.status_code == 403, r.text


# ── STOCK write-off create → can_create_write_offs ──────────────────────────────────────────
@pytest.mark.asyncio
async def test_stock_write_off_create_needs_the_create_right(client, tenant, db):
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    pid = await _part_with_stock(client, tenant, loc, "WO-CR")

    no = await _staff(client, db, me["org_id"], "no-stock-create@x.dev", {"can_create_write_offs": False})
    r = await _make_write_off(client, no, loc, pid)
    assert r.status_code == 403, r.text

    yes = await _staff(client, db, me["org_id"], "yes-stock-create@x.dev", {"can_create_write_offs": True})
    r = await _make_write_off(client, yes, loc, pid)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_manage_inventory_alone_does_not_authorise_stock_write_off(client, tenant, db):
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    pid = await _part_with_stock(client, tenant, loc, "WO-CR2")
    H = await _staff(client, db, me["org_id"], "inv-only-stock@x.dev",
                     {"can_manage_inventory": True, "can_create_write_offs": False})
    r = await _make_write_off(client, H, loc, pid)
    assert r.status_code == 403, r.text


# ── STOCK write-off list + delete → can_view / can_delete_write_offs ─────────────────────────
@pytest.mark.asyncio
async def test_stock_write_off_list_needs_the_view_right(client, tenant, db):
    me = await _me(client, tenant)
    no = await _staff(client, db, me["org_id"], "no-view-wo@x.dev", {"can_view_write_offs": False})
    r = await client.get("/api/stock-docs/write-offs", headers=no)
    assert r.status_code == 403, r.text

    yes = await _staff(client, db, me["org_id"], "yes-view-wo@x.dev", {"can_view_write_offs": True})
    r = await client.get("/api/stock-docs/write-offs", headers=yes)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_stock_write_off_delete_needs_the_delete_right(client, tenant, db):
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    pid = await _part_with_stock(client, tenant, loc, "WO-DEL", qty=20)
    doc_a = (await _make_write_off(client, tenant, loc, pid)).json()["id"]
    doc_b = (await _make_write_off(client, tenant, loc, pid)).json()["id"]

    no = await _staff(client, db, me["org_id"], "no-del-wo@x.dev",
                      {"can_create_write_offs": True, "can_delete_write_offs": False})
    r = await client.delete(f"/api/stock-docs/write-offs/{doc_a}", headers=no)
    assert r.status_code == 403, r.text

    # can_manage_inventory alone must not authorise deletion either
    inv = await _staff(client, db, me["org_id"], "inv-del-wo@x.dev",
                       {"can_manage_inventory": True, "can_delete_write_offs": False})
    r = await client.delete(f"/api/stock-docs/write-offs/{doc_a}", headers=inv)
    assert r.status_code == 403, r.text

    yes = await _staff(client, db, me["org_id"], "yes-del-wo@x.dev", {"can_delete_write_offs": True})
    r = await client.delete(f"/api/stock-docs/write-offs/{doc_b}", headers=yes)
    assert r.status_code == 200, r.text
    assert r.json().get("stock_restored")


# ── Templates: the new rights default OFF for the bench (our optional-off choice) ───────────
def test_lower_role_templates_default_write_off_off():
    for t in ("Specialist", "Partner"):
        perms = new_role_permissions(t)
        for code in ("can_write_off_assets", "can_view_write_offs", "can_create_write_offs",
                     "can_edit_write_offs", "can_delete_write_offs"):
            assert perms[code] is False, (t, code)


def test_manager_and_full_access_keep_write_off():
    for t in ("Manager", "Full access"):
        perms = new_role_permissions(t)
        for code in ("can_write_off_assets", "can_create_write_offs", "can_delete_write_offs"):
            assert perms[code] is True, (t, code)


# ── Activity log: every write-off and its reversal is recorded ──────────────────────────────
@pytest.mark.asyncio
async def test_write_offs_are_in_the_activity_log(client, tenant, db):
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    pid = await _part_with_stock(client, tenant, loc, "WO-LOG", qty=20)
    doc = (await _make_write_off(client, tenant, loc, pid, reason="spoiled")).json()["id"]
    await client.delete(f"/api/stock-docs/write-offs/{doc}", headers=tenant)
    aid = await _asset(client, tenant, "WO-AST-LOG")
    await client.post(f"/api/assets/{aid}/write-off", json={"note": "scrapped"}, headers=tenant)

    actions = set((await db.execute(
        select(AuditLog.action).where(AuditLog.org_id == me["org_id"]))).scalars().all())
    assert "write_off.created" in actions
    assert "write_off.reverted" in actions
    assert "asset.write_off" in actions
