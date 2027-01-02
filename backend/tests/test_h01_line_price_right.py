"""H-01 (Orderry parity) — a technician can't price a job line away from the catalog unless they
hold the 'edit sale price' right. Orderry checks that right when a line is ADDED, not only when it
is edited; Teckli only checked it on edit, so a tech could send unit_price=1 for an 1,800 battery.

The right is enforced on both the add-line endpoint and order creation. A tech who can SEE prices
but can't edit them is refused (as on update_line); the owner and anyone holding the right are
unaffected; a catalog line at its catalog price always goes through.
"""
import pytest

from backend.tests.secfix_c_helpers import product, role, shop, staff

pytestmark = pytest.mark.asyncio


async def _client_id(client, H):
    return (await client.post("/api/clients", json={"name": "C", "phone": "+15550100"}, headers=H)).json()["id"]


@pytest.fixture
async def shop_tech(client, db):
    H, org_id, loc = await shop(client, "H01 Co")
    rid = await role(db, org_id, name="Tech", can_create_tickets=True, can_add_products=True,
                     can_view_item_prices=True, can_view_purchase_price=True, can_add_without_stock=True)
    S, _eid = await staff(client, H, rid, name="Tech")
    pid = await product(client, H, loc, price=1800.0, cost=900.0, qty=10, name="Battery")
    return H, S, loc, pid


async def test_add_line_tech_cannot_underprice_catalog_part(shop_tech, client):
    H, S, loc, pid = shop_tech
    cid = await _client_id(client, H)
    oid = (await client.post("/api/orders", headers=S, json={
        "client_id": cid, "location_id": loc, "complaint": "x"})).json()["id"]
    # the attack: add the 1,800 battery for 1
    r = await client.post(f"/api/orders/{oid}/lines", headers=S, json={
        "line_type": "part", "kind": "product", "ref_id": pid, "description": "Battery",
        "qty": 1, "unit_price": 1})
    assert r.status_code == 403, r.text
    assert r.headers.get("X-Missing-Permission") == "can_edit_sale_price_no_approval"


async def test_add_line_tech_may_add_at_catalog_price(shop_tech, client):
    H, S, loc, pid = shop_tech
    cid = await _client_id(client, H)
    oid = (await client.post("/api/orders", headers=S, json={
        "client_id": cid, "location_id": loc, "complaint": "x"})).json()["id"]
    # the catalog price (the default the drawer shows) always goes through
    r = await client.post(f"/api/orders/{oid}/lines", headers=S, json={
        "line_type": "part", "kind": "product", "ref_id": pid, "description": "Battery",
        "qty": 1, "unit_price": 1800})
    assert r.status_code == 201, r.text


async def test_create_order_tech_cannot_underprice_catalog_part(shop_tech, client):
    H, S, loc, pid = shop_tech
    cid = await _client_id(client, H)
    r = await client.post("/api/orders", headers=S, json={
        "client_id": cid, "location_id": loc, "complaint": "x",
        "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "Battery",
                   "qty": 1, "unit_price": 1}]})
    assert r.status_code == 403, r.text
    assert r.headers.get("X-Missing-Permission") == "can_edit_sale_price_no_approval"


async def test_owner_may_set_any_price(shop_tech, client):
    H, S, loc, pid = shop_tech
    cid = await _client_id(client, H)
    oid = (await client.post("/api/orders", headers=H, json={
        "client_id": cid, "location_id": loc, "complaint": "x"})).json()["id"]
    r = await client.post(f"/api/orders/{oid}/lines", headers=H, json={
        "line_type": "part", "kind": "product", "ref_id": pid, "description": "Battery",
        "qty": 1, "unit_price": 1})
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("may_set_price", [False, True])
async def test_without_view_prices_a_catalog_part_is_billed_at_its_price(client, db, may_set_price):
    """The catalog sends this role no price, so the screen has none to send back: never billed at 0."""
    H, org_id, loc = await shop(client, f"Unseen {may_set_price}")
    rid = await role(db, org_id, name="Helper", can_create_tickets=True, can_add_products=True, can_add_without_stock=True,
                     can_view_item_prices=False, can_edit_sale_price_no_approval=may_set_price)
    S, _eid = await staff(client, H, rid, name="Helper")
    pid = await product(client, H, loc, price=1800.0, cost=900.0, qty=10, name="Battery")
    line = {"line_type": "part", "kind": "product", "ref_id": pid, "description": "Battery", "qty": 1, "unit_price": 0}
    r = await client.post("/api/orders", headers=S, json={
        "client_id": await _client_id(client, H), "location_id": loc, "complaint": "x", "lines": [line]})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    assert (await client.post(f"/api/orders/{oid}/lines", headers=S, json=line)).status_code == 201
    got = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"]
    assert got and {ln["unit_price"] for ln in got} == {1800.0}
