"""Write-offs, supplier returns and draft transfers: undo puts back what was taken, at the cost it left
at, in the same warehouse; documents can be corrected; only people of the place can."""
import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import Part, StockItemBatch, StockLevel
from backend.tests.inventory_helpers import branch, limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import on_hand, product, shop, staff

STOCK = ("can_manage_inventory", "can_view_purchase_price")


@pytest_asyncio.fixture
async def s(client, db):
    H, org, loc = await shop(client)
    return {"H": H, "org": org, "loc": loc, "sup": await supplier(client, H), "db": db, "client": client}


async def _receive(s, pid, qty, cost, loc=None):
    r = await s["client"].post(f"/api/inventory/parts/{pid}/adjust", headers=s["H"], json={
        "location_id": loc or s["loc"], "qty": qty, "movement_type": "receive", "unit_cost": cost})
    assert r.status_code == 200, r.text


async def _layers(s, pid):
    s["db"].expire_all()
    rows = (await s["db"].execute(select(StockItemBatch.unit_cost, StockItemBatch.qty_remaining).where(
        StockItemBatch.part_id == pid, StockItemBatch.qty_remaining > 0))).all()
    return sorted((float(c), float(q)) for c, q in rows)


async def _post(s, path, body, H=None):
    r = await s["client"].post(path, headers=H or s["H"], json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


async def _sell(s, pid, qty):
    await _post(s, "/api/sales", {"lines": [{"kind": "product", "ref_id": pid, "description": "x",
                                             "qty": qty, "unit_price": 50}]})


@pytest.mark.parametrize("kind", ["write-offs", "returns"])
async def test_undo_puts_units_back_at_the_cost_they_left_at(s, kind):
    pid = await product(s["client"], s["H"], s["loc"], cost=10, qty=0)
    await _receive(s, pid, 5, 10)
    await _receive(s, pid, 5, 20)
    body = {"location_id": s["loc"], "lines": [{"part_id": pid, "qty": 5}]}
    doc = await _post(s, f"/api/stock-docs/{kind}", {**body, "supplier_id": s["sup"]} if kind == "returns" else body)
    await _sell(s, pid, 5)                              # the 20s go to a customer
    assert await _layers(s, pid) == []
    r = await s["client"].delete(f"/api/stock-docs/{kind}/{doc['id']}", headers=s["H"])
    assert r.status_code == 200, r.text
    assert await _layers(s, pid) == [(10, 5)]           # was 5 at 20: fifty more than was ever bought


async def test_part_of_a_write_off_goes_back_at_its_own_cost(s):
    pid = await product(s["client"], s["H"], s["loc"], cost=10, qty=0)
    await _receive(s, pid, 4, 10)
    await _receive(s, pid, 4, 20)
    doc = await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], "lines": [{"part_id": pid, "qty": 6}]})
    url = f"/api/stock-docs/write-offs/{doc['id']}"
    r = await s["client"].patch(f"{url}/lines/{doc['lines'][0]['id']}", headers=s["H"], json={"qty": 3})
    assert r.status_code == 200, r.text
    assert await _layers(s, pid) == [(10, 1), (20, 4)]  # the last taken come back first
    await s["client"].delete(url, headers=s["H"])
    assert await _layers(s, pid) == [(10, 4), (20, 4)]


async def test_undo_blends_the_average_cost_back(s):
    pid = await product(s["client"], s["H"], s["loc"], cost=10, qty=0)
    await _receive(s, pid, 10, 10)
    doc = await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], "lines": [{"part_id": pid, "qty": 10}]})
    await _receive(s, pid, 10, 30)
    await s["client"].delete(f"/api/stock-docs/write-offs/{doc['id']}", headers=s["H"])
    avg = (await s["db"].execute(select(Part.avg_cost).where(Part.id == pid))).scalar()
    assert float(avg) == 20


async def test_a_named_unit_leaves_its_own_cost_layer(s):
    r = await s["client"].post("/api/catalog/products", headers=s["H"], json={
        "name": "Phone", "sku": "PH-1", "serialized": True, "cost_price": 100, "sell_price": 300})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    for sn, cost in (("SNA1", 100), ("SNB2", 200)):
        r = await s["client"].post(f"/api/inventory/parts/{pid}/adjust", headers=s["H"], json={
            "location_id": s["loc"], "qty": 1, "movement_type": "receive", "unit_cost": cost, "serials": [sn]})
        assert r.status_code == 200, r.text
    from backend.models import SerializedItem
    unit = (await s["db"].execute(select(SerializedItem.id).where(SerializedItem.serial_number == "SNB2"))).scalar()
    doc = await _post(s, "/api/stock-docs/returns", {"location_id": s["loc"], "supplier_id": s["sup"], "lines": [
        {"part_id": pid, "qty": 1, "serialized_item_id": unit}]})
    assert doc["total"] == 200 and await _layers(s, pid) == [(100, 1)]


async def test_documents_can_be_corrected_only_by_people_of_the_place(s):
    away = await branch(s["client"], s["H"], "Two")
    pid = await product(s["client"], s["H"], s["loc"])
    w = await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], "reason": "Broken",
                                                      "lines": [{"part_id": pid, "qty": 2}]})
    r = await _post(s, "/api/stock-docs/returns", {"location_id": s["loc"], "supplier_id": s["sup"],
                                                   "lines": [{"part_id": pid, "qty": 1}]})
    other, _ = await staff(s["client"], s["H"], await limited_role(
        s["db"], s["org"], STOCK, warehouse_scope="selected", warehouse_ids=[away]))
    wo, ret = f"/api/stock-docs/write-offs/{w['id']}", f"/api/stock-docs/returns/{r['id']}"
    for method, url, body in (("patch", wo, {"reason": "x"}), ("patch", f"{wo}/lines/{w['lines'][0]['id']}", {"qty": 1}),
                              ("delete", wo, None), ("patch", ret, {"note": "x"}), ("delete", ret, None),
                              ("get", wo, None), ("get", ret, None)):
        got = await s["client"].request(method, url, headers=other, **({"json": body} if body else {}))
        assert got.status_code == 403, (method, url, got.status_code, got.text)
    got = await s["client"].patch(wo, headers=s["H"], json={"reason": "Water damage", "note": "Shelf leak"})
    assert got.status_code == 200 and got.json()["reason"] == "Water damage" and got.json()["note"] == "Shelf leak"
    got = await s["client"].patch(ret, headers=s["H"], json={"note": "Wrong color"})
    assert got.status_code == 200 and got.json()["note"] == "Wrong color"
    one = (await s["client"].get(ret, headers=s["H"])).json()
    assert one["lines"][0]["part_name"] == "Cable" and one["location_name"]
    row = (await s["client"].get("/api/stock-docs/returns", headers=s["H"])).json()["items"][0]
    assert row["part_name"] == "Cable" and row["qty"] == 1


async def test_a_second_warehouse_keeps_its_own_stock(s):
    """Two warehouses at one address: what is taken from one goes back to it, never to the other."""
    r = await s["client"].post("/api/settings/warehouses", headers=s["H"], json={
        "name": "Back room", "kind": "product", "scope": "location", "location_id": s["loc"]})
    assert r.status_code == 201, r.text
    second = r.json()["id"]
    pid = await product(s["client"], s["H"], s["loc"], qty=5)
    t = await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], "lines": [{"part_id": pid, "qty": 2}]})
    from backend.services import stock_rows
    await stock_rows.add(s["db"], pid, s["loc"], 3, warehouse_id=second)
    await s["db"].commit()
    await s["client"].delete(f"/api/stock-docs/write-offs/{t['id']}", headers=s["H"])
    s["db"].expire_all()
    held = {}
    for wid, q in (await s["db"].execute(select(StockLevel.warehouse_id, StockLevel.qty_available).where(
            StockLevel.part_id == pid))).all():
        held[wid == second] = held.get(wid == second, 0) + float(q)
    assert held == {False: 5, True: 3}


async def test_a_draft_transfer_can_be_corrected(s):
    away = await branch(s["client"], s["H"], "Two")
    a = await product(s["client"], s["H"], s["loc"], qty=5)
    b = await product(s["client"], s["H"], s["loc"], qty=5, name="Case")
    r = await _post(s, "/api/transfers", {"from_location_id": s["loc"], "to_location_id": away, "note": "old",
                                          "lines": [{"part_id": a, "qty": 2}]})
    url = f"/api/transfers/{r['id']}"
    got = await s["client"].put(url, headers=s["H"], json={
        "from_location_id": s["loc"], "to_location_id": away, "note": "new",
        "lines": [{"part_id": b, "qty": 3}, {"part_id": a, "qty": 1}]})
    assert got.status_code == 200, got.text
    now = (await s["client"].get(url, headers=s["H"])).json()
    assert now["note"] == "new" and {(ln["part_id"], ln["qty"]) for ln in now["lines"]} == {(a, 1), (b, 3)}
    assert await on_hand(s["db"], a, s["loc"]) == 5        # a draft holds nothing
    r = await s["client"].patch(f"{url}/status", headers=s["H"], json={"status": "ready"})
    assert r.status_code == 200, r.text
    got = await s["client"].put(url, headers=s["H"], json={
        "from_location_id": s["loc"], "to_location_id": away, "lines": [{"part_id": a, "qty": 1}]})
    assert got.status_code == 409


async def test_a_transfer_is_created_once(s):
    away = await branch(s["client"], s["H"], "Two")
    a = await product(s["client"], s["H"], s["loc"], qty=5)
    body = {"from_location_id": s["loc"], "to_location_id": away, "lines": [{"part_id": a, "qty": 2}]}
    got = [(await s["client"].post("/api/transfers", headers={**s["H"], "Idempotency-Key": "t-1"}, json=body)).json()["id"]
           for _ in range(2)]
    assert got[0] == got[1]


async def test_goods_with_no_warehouse_named_go_to_the_default_one(s):
    """The other warehouse holds more: a delivery still lands in the location's default warehouse."""
    r = await s["client"].post("/api/settings/warehouses", headers=s["H"], json={
        "name": "Back room", "kind": "product", "scope": "location", "location_id": s["loc"]})
    second = r.json()["id"]
    pid = await product(s["client"], s["H"], s["loc"], qty=0)
    from backend.services import stock_rows
    await stock_rows.add(s["db"], pid, s["loc"], 50, warehouse_id=second)
    await s["db"].commit()
    await _receive(s, pid, 4, 10)
    s["db"].expire_all()
    held = {w == second: float(q) for w, q in (await s["db"].execute(select(
        StockLevel.warehouse_id, StockLevel.qty_available).where(StockLevel.part_id == pid))).all()}
    assert held == {True: 50, False: 4}


async def test_a_cash_refund_names_the_account_it_goes_into(s):
    """Without one the stock would leave and the refund would be written nowhere."""
    pid = await product(s["client"], s["H"], s["loc"], qty=5)
    sup = await supplier(s["client"], s["H"])
    r = await s["client"].post("/api/stock-docs/returns", headers=s["H"], json={
        "location_id": s["loc"], "supplier_id": sup, "settlement": "cash", "lines": [{"part_id": pid, "qty": 2}]})
    assert r.status_code == 422, r.text
    assert "account" in r.json()["detail"]
    assert await on_hand(s["db"], pid, s["loc"]) == 5


async def test_a_count_can_be_cleared_again(s):
    """Emptying a mistyped count means "not counted": posting leaves that product's stock alone."""
    pid = await product(s["client"], s["H"], s["loc"], qty=7)
    st = await _post(s, "/api/stocktake", {"location_id": s["loc"], "kind": "full"})
    url = f"/api/stocktake/{st['id']}"
    line = next(x for x in (await s["client"].get(url, headers=s["H"])).json()["lines"] if x["part_id"] == pid)
    for v in (3, None):
        r = await s["client"].patch(f"{url}/lines/{line['id']}", headers=s["H"], json={"counted_qty": v})
        assert r.status_code == 200, r.text
    now = next(x for x in (await s["client"].get(url, headers=s["H"])).json()["lines"] if x["part_id"] == pid)
    assert now["counted_qty"] is None
    r = await s["client"].post(f"{url}/post", headers=s["H"], json={"uncounted": "keep"})
    assert r.status_code == 200, r.text
    assert await on_hand(s["db"], pid, s["loc"]) == 7


async def test_a_movement_names_the_document_behind_it(s):
    pid = await product(s["client"], s["H"], s["loc"], qty=0)
    po = await purchase_order(s["client"], s["H"], await supplier(s["client"], s["H"]), s["loc"], pid)
    r = await s["client"].post(f"/api/inventory/po/{po['id']}/receive", headers=s["H"], json={
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty": 4}]})
    assert r.status_code == 200, r.text
    w = await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], "lines": [{"part_id": pid, "qty": 1}]})
    rows = (await s["client"].get(f"/api/inventory/parts/{pid}/movements", headers=s["H"])).json()
    by = {r["ref_type"]: r["document"] for r in rows}
    assert by["write_off"] == w["number"]
    assert by["po"] == po["po_number"]


async def test_expired_stock_is_listed_only_for_the_warehouses_a_person_reaches(s):
    from datetime import datetime

    from backend.models import Warehouse
    away = await branch(s["client"], s["H"], "Two")
    pid = await product(s["client"], s["H"], s["loc"])
    await _receive(s, pid, 1, 10, away)
    places = dict((await s["db"].execute(select(Warehouse.location_id, Warehouse.id).where(
        Warehouse.org_id == s["org"]))).all())
    for loc, qty in ((s["loc"], 3), (away, 2)):
        s["db"].add(StockItemBatch(org_id=s["org"], part_id=pid, location_id=loc, warehouse_id=places[loc],
                                   qty_received=qty, qty_remaining=qty, unit_cost=10, expiry_date=datetime(2020, 1, 1)))
    await s["db"].commit()
    other, _ = await staff(s["client"], s["H"], await limited_role(
        s["db"], s["org"], STOCK, warehouse_scope="selected", warehouse_ids=[places[away]]))
    for H, want in ((s["H"], [2, 3]), (other, [2])):
        got = (await s["client"].get("/api/stock-docs/write-offs/suggestions", headers=H)).json()
        assert sorted(i["qty"] for i in got["items"]) == want
        assert got["total_value"] == sum(want) * 10


async def test_documents_made_in_the_same_moment_list_the_last_number_first(s):
    from datetime import datetime

    from sqlalchemy import update

    from backend.models import PurchaseOrder, PurchaseReturn, StockTransfer, WriteOff
    away = await branch(s["client"], s["H"], "Two")
    pid = await product(s["client"], s["H"], s["loc"], qty=50)
    line = {"lines": [{"part_id": pid, "qty": 1}]}
    for _ in range(4):
        await _post(s, "/api/stock-docs/write-offs", {"location_id": s["loc"], **line})
        await _post(s, "/api/stock-docs/returns", {"location_id": s["loc"], "supplier_id": s["sup"], **line})
        await _post(s, "/api/transfers", {"from_location_id": s["loc"], "to_location_id": away, **line})
        await purchase_order(s["client"], s["H"], s["sup"], s["loc"], pid)
    for model in (WriteOff, PurchaseReturn, StockTransfer, PurchaseOrder):
        await s["db"].execute(update(model).values(created_at=datetime(2026, 1, 5, 9)))
    await s["db"].commit()
    for path, key in (("stock-docs/write-offs", "number"), ("stock-docs/returns", "number"),
                      ("transfers", "transfer_number"), ("inventory/po", "po_number")):
        got = [r[key] for r in (await s["client"].get(f"/api/{path}", headers=s["H"])).json()["items"]]
        assert len(got) == 4 and got == sorted(got, reverse=True), path


async def test_transfer_history_counts_products_in_words(s):
    from backend.models import EventFeedItem
    away = await branch(s["client"], s["H"], "Two")
    pid = await product(s["client"], s["H"], s["loc"])
    t = await _post(s, "/api/transfers", {"from_location_id": s["loc"], "to_location_id": away,
                                          "lines": [{"part_id": pid, "qty": 1}]})
    s["db"].add(EventFeedItem(org_id=s["org"], entity_type="transfer", entity_id=t["id"], item_type="system",
                              body="Transfer T-1 drafted (2 line(s))"))      # as it was written before
    await s["db"].commit()
    got = [e["body"] for e in (await s["client"].get(f"/api/transfers/{t['id']}", headers=s["H"])).json()["events"]]
    assert any(b.endswith("drafted (1 product)") for b in got) and "Transfer T-1 drafted (2 products)" in got
