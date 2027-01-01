"""Purchase orders and stocktakes follow the role's locations and warehouses, and a location that
isn't this shop's gets a clear answer."""
import pytest
import pytest_asyncio

from backend.tests.inventory_helpers import branch, limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import product, shop, staff

RIGHTS = ("can_manage_inventory", "can_create_purchase_orders", "can_view_purchase_price",
          "can_approve_purchase_orders")


@pytest_asyncio.fixture
async def two(client, db):
    """A shop with two branches and one person limited to the first, by location or by warehouse."""
    H, org, here = await shop(client)
    away = await branch(client, H, "Second")
    sup = await supplier(client, H)
    part = await product(client, H, here)
    return {"H": H, "org": org, "here": here, "away": away, "sup": sup, "part": part}


async def _person(client, db, two, how):
    limit = {"location_scope": "selected", "location_ids": [two["here"]]} if how == "location" \
        else {"warehouse_scope": "selected", "warehouse_ids": [two["here"]]}
    S, _ = await staff(client, two["H"], await limited_role(db, two["org"], RIGHTS, **limit))
    return S


@pytest.mark.parametrize("how", ["location", "warehouse"])
async def test_purchase_orders_follow_the_persons_places(client, db, two, how):
    S = await _person(client, db, two, how)
    mine = await purchase_order(client, two["H"], two["sup"], two["here"], two["part"])
    other = await purchase_order(client, two["H"], two["sup"], two["away"], two["part"])
    draft = await purchase_order(client, two["H"], two["sup"], two["away"], two["part"], draft=True)
    draft2 = await purchase_order(client, two["H"], two["sup"], two["away"], two["part"], draft=True)

    seen = (await client.get("/api/inventory/po", headers=S)).json()
    assert [p["id"] for p in seen["items"]] == [mine["id"]] and seen["total"] == 1
    on_part = (await client.get(f"/api/inventory/parts/{two['part']}/purchase-orders", headers=S)).json()["items"]
    assert {p["id"] for p in on_part} == {mine["id"]}
    coming = (await client.get("/api/suppliers/purchase-orders/incoming", headers=S)).json()["items"]
    assert {p["po_id"] for p in coming} == {mine["id"]}

    po = f"/api/inventory/po/{other['id']}"
    line = other["lines"][0]["id"]
    for method, path, body in [
        ("get", po, None), ("get", f"{po}/receipts", None), ("patch", po, {"notes": "x"}),
        ("post", f"{po}/cancel", {}), ("post", f"{po}/status", {"status": "draft"}),
        ("post", f"{po}/reject", {}), ("post", f"{po}/workflow", {"workflow_status": "po_ordered"}),
        ("post", f"{po}/recost", {}), ("post", f"{po}/invoice", {"supplier_invoice_no": "1"}),
        ("post", f"{po}/receive", {}), ("post", f"{po}/send", {"channel": "email"}),
        ("get", f"/api/print/purchase-order/{other['id']}", None),
        ("post", "/api/inventory/po/merge", {"po_ids": [draft["id"], draft2["id"]]}),
        ("post", "/api/inventory/po/group", {"po_ids": [draft["id"], draft2["id"]]}),
        ("delete", f"/api/suppliers/purchase-orders/{other['id']}/lines/{line}/reserve", None),
        ("post", "/api/inventory/po", {"supplier_id": two["sup"], "location_id": two["away"],
                                       "lines": [{"part_id": two["part"], "qty_ordered": 1}]}),
    ]:
        r = await client.request(method, path, headers=S, **({} if body is None else {"json": body}))
        assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
    assert (await client.get(f"/api/inventory/po/{mine['id']}", headers=S)).status_code == 200
    assert (await client.get(po, headers=two["H"])).status_code == 200


@pytest.mark.parametrize("how", ["location", "warehouse"])
async def test_stocktakes_follow_the_persons_places(client, db, two, how):
    S = await _person(client, db, two, how)
    await product(client, two["H"], two["away"], name="Case")
    mine = (await client.post("/api/stocktake", headers=two["H"], json={"location_id": two["here"]})).json()["id"]
    other = (await client.post("/api/stocktake", headers=two["H"], json={"location_id": two["away"]})).json()["id"]
    assert [s["id"] for s in (await client.get("/api/stocktake", headers=S)).json()["items"]] == [mine]
    st = f"/api/stocktake/{other}"
    for method, path, body in [
        ("get", st, None), ("get", f"{st}/lines", None), ("get", f"{st}/export/csv", None),
        ("get", f"{st}/settlement", None), ("get", f"/api/print/stocktakes/{other}", None),
        ("post", f"{st}/scan", {"code": "x"}), ("post", f"{st}/post", {}), ("delete", st, None),
        ("post", "/api/stocktake", {"location_id": two["away"]}),
    ]:
        r = await client.request(method, path, headers=S, **({} if body is None else {"json": body}))
        assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
    assert (await client.get(f"/api/stocktake/{mine}", headers=S)).status_code == 200


async def test_the_cockpit_counts_the_persons_places(client, db, two):
    S = await _person(client, db, two, "location")
    await purchase_order(client, two["H"], two["sup"], two["away"], two["part"], expected_at="2020-01-01")
    late = await purchase_order(client, two["H"], two["sup"], two["here"], two["part"], expected_at="2020-01-01")
    got = (await client.get("/api/inventory/purchasing/cockpit", headers=S)).json()
    assert [r["po_id"] for r in got["buckets"]["overdue"]] == [late["id"]]


async def test_a_location_that_is_not_this_shops_is_refused(client, db, two):
    other_shop, _org, foreign = await shop(client, "Other")
    for loc in ("made-up", foreign):
        line = {"part_id": two["part"], "qty": 1}
        for path, body in [
            ("/api/inventory/postings", {"location_id": loc, "lines": [{**line, "unit_cost": 1}]}),
            ("/api/stock-docs/write-offs", {"location_id": loc, "lines": [line], "reason": "Broken"}),
            ("/api/stock-docs/returns", {"location_id": loc, "supplier_id": two["sup"], "lines": [line]}),
            ("/api/stocktake", {"location_id": loc}),
            ("/api/transfers", {"from_location_id": loc, "to_location_id": two["here"], "lines": [line]}),
            ("/api/transfers", {"from_location_id": two["here"], "to_location_id": loc, "lines": [line]}),
            (f"/api/inventory/parts/{two['part']}/adjust", {"location_id": loc, "qty": 1, "movement_type": "receive"}),
            ("/api/inventory/reorder-forecast/create-pos", {"location_id": loc}),
        ]:
            r = await client.post(path, headers=two["H"], json=body)
            assert r.status_code in (404, 422), (loc, path, r.status_code, r.text[:200])
