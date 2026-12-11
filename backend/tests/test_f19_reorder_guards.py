"""F19 (plan W1-15): the reorder list and the reorder forecast.

- Both need "Manage inventory" (can_manage_inventory, the right create-pos and reorder-digest use;
  owner decision O2: no new right, no migration).
- Both count only the stock (and, for the forecast, the use) at warehouses the person reaches
  (services/warehouses.reach, built on scoping.allowed_warehouses). `?location_id=` on the list
  must be a place they reach.
- The forecast's unit_cost / est_cost need "View the purchase price" (can_view_purchase_price,
  the right the product export uses through services.redact.can_see_costs).
"""
import uuid

from backend.models import Employee, Role
from backend.services.auth import hash_password

PW = "pw-f19-staff-12345"
INV = {"can_manage_inventory": True}
INV_COST = {"can_manage_inventory": True, "can_view_purchase_price": True}


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, tenant, db, perms, **role_cols):
    me = await _me(client, tenant)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                perms_explicit=True, **role_cols)
    db.add(role)
    await db.flush()
    email = f"f19-{uuid.uuid4().hex[:8]}@f19.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _loc(client, tenant):
    return (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]


async def _low_part(client, tenant, loc, *, name="Low part", stock=1, min_stock=5):
    pid = (await client.post("/api/inventory/parts", headers=tenant, json={
        "name": name, "sku": f"F19-{uuid.uuid4().hex[:6]}", "sell_price": 50, "cost_price": 20,
        "min_stock": min_stock})).json()["id"]
    if stock:
        r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                              json={"location_id": loc, "qty": stock, "movement_type": "receive"})
        assert r.status_code in (200, 201), r.text
    return pid


async def _fast_mover(client, tenant, loc, name="Fast mover"):
    """A product with recent use at `loc`, so the forecast suggests buying it."""
    p = (await client.post("/api/catalog/products", json={
        "name": name, "cost_price": 5, "sell_price": 12}, headers=tenant)).json()
    await client.post(f"/api/inventory/parts/{p['id']}/adjust",
                      json={"location_id": loc, "movement_type": "receive", "qty": 10}, headers=tenant)
    o = (await client.post("/api/orders", json={"location_id": loc, "complaint": "x"}, headers=tenant)).json()
    r = await client.post(f"/api/orders/{o['id']}/lines", json={
        "line_type": "part", "kind": "product", "ref_id": p["id"], "description": name,
        "unit_price": 12, "qty": 8}, headers=tenant)
    assert r.status_code == 201, r.text
    return p["id"]


# ── the right ────────────────────────────────────────────────────────────────────────────────

async def test_reorder_list_requires_can_manage_inventory(client, tenant, db):
    await _low_part(client, tenant, await _loc(client, tenant))
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    r = await client.get("/api/inventory/reorder-list", headers=tech)
    assert r.status_code == 403, r.text
    buyer = await _staff(client, tenant, db, INV)
    r = await client.get("/api/inventory/reorder-list", headers=buyer)
    assert r.status_code == 200, r.text
    assert any(i["name"] == "Low part" for i in r.json()["items"])


async def test_reorder_forecast_requires_can_manage_inventory(client, tenant, db):
    await _fast_mover(client, tenant, await _loc(client, tenant))
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    r = await client.get("/api/inventory/reorder-forecast", headers=tech)
    assert r.status_code == 403, r.text
    buyer = await _staff(client, tenant, db, INV)
    r = await client.get("/api/inventory/reorder-forecast", headers=buyer)
    assert r.status_code == 200, r.text
    assert r.json()["items"]


# ── the cost ─────────────────────────────────────────────────────────────────────────────────

async def test_reorder_forecast_hides_cost_without_purchase_price_right(client, tenant, db):
    pid = await _fast_mover(client, tenant, await _loc(client, tenant))
    buyer = await _staff(client, tenant, db, INV)
    items = (await client.get("/api/inventory/reorder-forecast", headers=buyer)).json()["items"]
    row = next(i for i in items if i["part_id"] == pid)
    assert row["suggest_qty"] > 0
    assert row.get("unit_cost") is None and row.get("est_cost") is None, row


async def test_reorder_forecast_keeps_cost_for_people_who_may_see_it(client, tenant, db):
    pid = await _fast_mover(client, tenant, await _loc(client, tenant))
    for h in (tenant, await _staff(client, tenant, db, INV_COST)):
        items = (await client.get("/api/inventory/reorder-forecast", headers=h)).json()["items"]
        row = next(i for i in items if i["part_id"] == pid)
        assert row["unit_cost"] == 5 and row["est_cost"] == row["suggest_qty"] * 5, row


# ── the places ───────────────────────────────────────────────────────────────────────────────

async def _two_branches(client, tenant):
    l1 = await _loc(client, tenant)
    l2 = (await client.post("/api/staff/locations", json={"name": "Branch Two"}, headers=tenant)).json()["id"]
    return l1, l2


async def test_reorder_list_counts_only_stock_the_role_reaches(client, tenant, db):
    l1, l2 = await _two_branches(client, tenant)
    # nothing at L1, plenty at L2: the shop as a whole is fine, branch L1 is out
    pid = await _low_part(client, tenant, l2, name="Branch part", stock=10, min_stock=5)
    owner = (await client.get("/api/inventory/reorder-list", headers=tenant)).json()["items"]
    assert pid not in [i["id"] for i in owner]

    l1_buyer = await _staff(client, tenant, db, INV, warehouse_scope="selected", warehouse_ids=[l1])
    mine = (await client.get("/api/inventory/reorder-list", headers=l1_buyer)).json()["items"]
    row = next(i for i in mine if i["id"] == pid)
    assert row["available"] == 0, row           # L2's 10 are not counted (or shown) for L1


async def test_reorder_list_location_param_must_be_reachable(client, tenant, db):
    l1, l2 = await _two_branches(client, tenant)
    await _low_part(client, tenant, l1)
    l1_buyer = await _staff(client, tenant, db, INV, warehouse_scope="selected", warehouse_ids=[l1])
    r = await client.get(f"/api/inventory/reorder-list?location_id={l2}", headers=l1_buyer)
    assert r.status_code == 403, r.text
    r = await client.get(f"/api/inventory/reorder-list?location_id={l1}", headers=l1_buyer)
    assert r.status_code == 200, r.text
    # the owner can narrow to one branch too
    pid = await _low_part(client, tenant, l2, name="Only at two", stock=10, min_stock=5)
    at_l1 = (await client.get(f"/api/inventory/reorder-list?location_id={l1}", headers=tenant)).json()["items"]
    assert next(i for i in at_l1 if i["id"] == pid)["available"] == 0


async def test_reorder_forecast_counts_only_places_the_role_reaches(client, tenant, db):
    l1, l2 = await _two_branches(client, tenant)
    pid = await _fast_mover(client, tenant, l2, name="Moves at two")
    owner = (await client.get("/api/inventory/reorder-forecast", headers=tenant)).json()["items"]
    assert pid in [i["part_id"] for i in owner]
    l1_buyer = await _staff(client, tenant, db, INV, warehouse_scope="selected", warehouse_ids=[l1])
    mine = (await client.get("/api/inventory/reorder-forecast", headers=l1_buyer)).json()["items"]
    assert pid not in [i["part_id"] for i in mine], mine     # no use at L1, and L2's stock isn't theirs
