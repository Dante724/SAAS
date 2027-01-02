"""The approval limit holds on the way in too: a delivery can make a placed purchase order cost more."""
import pytest
from sqlalchemy import select, update

from backend.models import ApprovalRequest, AuditLog, Part, StockLevel
from backend.tests.inventory_helpers import limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import product, shop, staff

BUYER = ("can_manage_inventory", "can_create_purchase_orders", "can_view_purchase_price", "can_edit_products")
BLIND = ("can_manage_inventory", "can_create_purchase_orders")


class Env:
    async def go(self, who, method, path, body=None, **headers):
        return await self.client.request(method, path, headers={**who, **headers}, json=body)

    async def receive(self, who, po, body=None, **headers):
        return await self.go(who, "POST", f"/api/inventory/po/{po}/receive", body or {"lines": []}, **headers)

    async def shelf(self, part):
        return float((await self.db.execute(select(StockLevel.qty_available).where(
            StockLevel.part_id == part))).scalar() or 0)

    async def dearer(self, part, cost):
        await self.db.execute(update(Part).where(Part.id == part).values(cost_price=cost, avg_cost=cost))
        await self.db.commit()


@pytest.fixture
async def e(client, db):
    e = Env()
    e.client, e.db = client, db
    e.H, e.org, e.loc = await shop(client)
    e.sup = await supplier(client, e.H)
    e.part = await product(client, e.H, e.loc, cost=10, qty=0)
    e.buyer, _ = await staff(client, e.H, await limited_role(db, e.org, BUYER))
    e.blind, _ = await staff(client, e.H, await limited_role(db, e.org, BLIND))
    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": 100}, headers=e.H)
    assert r.status_code == 200, r.text
    return e


async def _freight(e):
    return (await purchase_order(e.client, e.buyer, e.sup, e.loc, e.part, qty=9))["id"], e.part, {
        "lines": [], "shipment_freight": 9000}


async def _freight_in_cost(e):
    po, part, body = await _freight(e)
    return po, part, {**body, "shipment_freight_to_cost": True}


async def _got_dearer(e):
    po = (await purchase_order(e.client, e.buyer, e.sup, e.loc, e.part, qty=9, cost=None))["id"]
    await e.dearer(e.part, 5000)
    return po, e.part, {"lines": []}


async def _merged(e):
    po = (await purchase_order(e.client, e.buyer, e.sup, e.loc, e.part, qty=9, cost=None))["id"]
    dear = await product(e.client, e.H, e.loc, cost=900, qty=0, name="Dear")
    r = await e.go(e.H, "POST", "/api/inventory/parts/merge", {"target_id": dear, "source_ids": [e.part]})
    assert r.status_code == 200, r.text
    return po, dear, {"lines": []}


@pytest.mark.parametrize("way", [_freight, _freight_in_cost, _got_dearer, _merged])
async def test_a_delivery_over_the_limit_needs_approval_and_then_goes_through(e, way):
    po, part, body = await way(e)
    key = {"Idempotency-Key": "delivery-1"}
    for _ in range(2):
        r = await e.receive(e.buyer, po, body, **key)
        assert r.status_code == 403 and "sent for approval" in r.json()["detail"], r.text
    assert await e.shelf(part) == 0
    asked = (await e.db.execute(select(ApprovalRequest).where(ApprovalRequest.ref_id == po))).scalars().all()
    assert [a.status for a in asked] == ["pending"]
    seen = (await e.go(e.H, "GET", f"/api/inventory/po/{po}")).json()["approval"]
    assert seen["pending"] and seen["can_approve"] and seen["on_receipt"] == float(asked[0].amount) > 100
    assert (await e.go(e.buyer, "POST", f"/api/inventory/po/{po}/approve", {})).status_code == 403
    assert (await e.go(e.H, "POST", f"/api/inventory/po/{po}/approve", {})).status_code == 200
    r = await e.receive(e.buyer, po, body, **key)      # the same key: the refusal is not its answer
    assert r.status_code == 200, r.text
    e.db.expire_all()
    assert await e.shelf(part) == 9


@pytest.mark.parametrize("way", [_freight, _got_dearer, _merged])
async def test_an_approver_receives_it_directly(e, way):
    po, part, body = await way(e)
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert (await e.receive(e.H, po, body)).status_code == 200
    e.db.expire_all()
    assert await e.shelf(part) == 9
    assert (await e.db.execute(select(ApprovalRequest.status).where(
        ApprovalRequest.ref_id == po))).scalars().all() == ["approved"]
    assert (await e.db.execute(select(AuditLog.id).where(
        AuditLog.entity_id == po, AuditLog.action == "po.approve"))).scalars().all()


async def test_freight_over_several_deliveries_counts_together(e):
    po = await purchase_order(e.client, e.buyer, e.sup, e.loc, e.part, qty=5)
    line = po["lines"][0]["id"]
    got = [(await e.receive(e.buyer, po["id"], {"lines": [{"po_line_id": line, "qty": 1}], "shipment_freight": 20})).status_code
           for _ in range(4)]
    assert got == [200, 200, 403, 403]       # 50 of goods, then 20 a time: the third makes 110


async def test_an_approved_order_is_received_without_asking_again(e):
    po = await purchase_order(e.client, e.H, e.sup, e.loc, e.part, qty=9, cost=33.3333)     # placed by an approver
    line = po["lines"][0]["id"]
    for n in (4, 5):
        r = await e.receive(e.buyer, po["id"], {"lines": [{"po_line_id": line, "qty": n}]})
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["placed", "raised", "grouped"])
async def test_what_an_approver_placed_without_prices_is_received_by_anyone(e, how):
    """The order's typed total is 0 then, so what they agreed to is what it came to."""
    dear = await product(e.client, e.H, e.loc, cost=900, qty=0, name="Dear")
    po = await purchase_order(e.client, e.H, e.sup, e.loc, dear, qty=1 if how == "raised" else 3, cost=None)
    i = po["id"]
    if how == "raised":
        r = await e.go(e.H, "PATCH", f"/api/inventory/po/{i}", {"lines": [
            {"id": po["lines"][0]["id"], "part_id": dear, "qty_ordered": 3}]})
        assert r.status_code == 200, r.text
    elif how == "grouped":
        two = await purchase_order(e.client, e.H, e.sup, e.loc, dear, qty=1, cost=None)
        r = await e.go(e.H, "POST", "/api/inventory/po/group", {"po_ids": [i, two["id"]]})
        assert r.status_code == 201, r.text
        i = r.json()["po_id"]
    r = await e.receive(e.buyer, i)
    assert r.status_code == 200, r.text


async def test_declining_leaves_the_order_placed_and_it_can_ask_again(e):
    po, _, body = await _freight(e)
    await e.receive(e.buyer, po, body)
    assert (await e.go(e.H, "POST", f"/api/inventory/po/{po}/reject", {})).status_code == 200
    seen = (await e.go(e.H, "GET", f"/api/inventory/po/{po}")).json()
    assert seen["status"] == "ordered" and not seen["approval"]["pending"]
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert (await e.receive(e.buyer, po)).status_code == 200       # without the freight it was fine all along


async def test_the_limit_is_left_out_without_cost_rights(e):
    po, _, body = await _got_dearer(e)
    refused = await e.receive(e.blind, po, body)
    assert refused.status_code == 403 and not any(c.isdigit() for c in refused.json()["detail"].split("goes over")[1])
    seen = (await e.go(e.blind, "GET", f"/api/inventory/po/{po}")).json()["approval"]
    assert "limit" not in seen and seen["on_receipt"] is None and seen["pending"]
    for who, has in ((e.blind, False), (e.buyer, True), (e.H, True)):
        got = (await e.go(who, "GET", "/api/staff/inventory-settings")).json()
        assert ("po_approval_threshold" in got) is has


async def test_only_a_role_that_sees_the_limit_changes_it(e):
    manager, _ = await staff(e.client, e.H, await limited_role(e.db, e.org, (*BLIND, "can_manage_settings")))
    r = await e.go(manager, "PUT", "/api/staff/inventory-settings", {"po_approval_threshold": 0})
    assert r.status_code == 403, r.text
    assert (await e.go(manager, "PUT", "/api/staff/inventory-settings", {"enable_bins": False})).status_code == 200
    assert (await e.go(e.H, "GET", "/api/staff/inventory-settings")).json()["po_approval_threshold"] == 100


async def _asked(e, who, po):
    return (await e.go(who, "GET", f"/api/inventory/po/{po}")).json()["approval"].get("freight")


async def test_the_freight_typed_with_the_request_is_kept_until_the_goods_are_in(e):
    """Whoever approves or receives doesn't have to ask for it or type it again."""
    po, part, body = await _freight_in_cost(e)
    assert await _asked(e, e.H, po) is None
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert await _asked(e, e.H, po) == await _asked(e, e.buyer, po) == 9000
    assert await _asked(e, e.blind, po) is None                # a cost, like the limit
    assert (await e.receive(e.buyer, po, {"lines": [], "shipment_freight": 8000})).status_code == 403
    assert await _asked(e, e.H, po) == 8000                    # corrected
    assert (await e.go(e.H, "POST", f"/api/inventory/po/{po}/approve", {})).status_code == 200
    assert await _asked(e, e.buyer, po) == 8000
    assert (await e.receive(e.buyer, po, {"lines": [], "shipment_freight": 8000})).status_code == 200
    assert await _asked(e, e.H, po) is None
    e.db.expire_all()
    assert await e.shelf(part) == 9


async def test_freight_of_a_declined_or_cheaper_delivery_is_not_offered(e):
    po, _part, body = await _freight(e)
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert (await e.go(e.H, "POST", f"/api/inventory/po/{po}/reject", {})).status_code == 200
    assert await _asked(e, e.H, po) is None
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert await _asked(e, e.H, po) == 9000
    assert (await e.receive(e.buyer, po, {"lines": [], "shipment_freight": 0})).status_code == 200
    assert await _asked(e, e.H, po) is None


async def test_someone_who_sees_no_costs_receives_it_with_the_freight_that_was_asked_for(e):
    """Their screen has no box for it, so it can't be left out without a word."""
    nocost, _ = await staff(e.client, e.H, await limited_role(e.db, e.org, (*BLIND, "can_approve_purchase_orders")))
    po, part, body = await _freight_in_cost(e)
    assert (await e.receive(e.buyer, po, body)).status_code == 403
    assert (await e.receive(nocost, po)).status_code == 200
    assert (await e.go(e.H, "GET", f"/api/inventory/po/{po}")).json()["shipment_freight"] == 9000
