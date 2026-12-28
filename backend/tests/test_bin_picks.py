"""The bin picker: a line takes stock from exactly the bins chosen on it, and puts it back in the bin
chosen. Every test ends with bins, units and movements in step (`_in_step`)."""
import pytest

from backend.tests.test_bin_stock_integrity import _in_step, _return_sale, _sale_line, _shop, _till
from backend.tests.test_inventory_bins_passport_stocktake import (
    SN,
    _add_product_line,
    _bin,
    _order,
    _product,
    _receive,
)

pytestmark = pytest.mark.asyncio


async def _stocked(client, **kw):
    """3 in A1 and 4 in B1: a draw nobody chose would take B1 first."""
    H, loc, a, b = await _shop(client, **kw)
    pid = (await _product(client, H))["id"]
    await _receive(client, H, loc, pid, 3, bin_id=a)
    await _receive(client, H, loc, pid, 4, bin_id=b)
    return H, loc, a, b, pid


async def _sale(client, H, pid, qty, till, **line):
    return await client.post("/api/sales", headers=H, json={"account_id": till, "lines": [
        {"kind": "product", "ref_id": pid, "description": "x", "qty": qty, "unit_price": 10, **line}]})


def _docs(kind):
    return "/api/stock-docs/write-offs" if kind == "write_off" else "/api/stock-docs/returns"


async def test_till_sells_from_the_bins_shown(client, db):
    H, loc, a, b, pid = await _stocked(client)
    till = await _till(client, H)
    r = await _sale(client, H, pid, 3, till, bins=[{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 2}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 2})


async def test_till_refuses_a_short_bin_and_sells_nothing(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await _sale(client, H, pid, 4, await _till(client, H), bins=[{"bin_id": a, "qty": 4}])
    assert r.status_code == 409 and "in bin A1" in r.text and "Only 3" in r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def test_loose_stock_can_be_chosen_and_never_spills_into_a_bin(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await _receive(client, H, loc, pid, 2)
    till = await _till(client, H)
    r = await _sale(client, H, pid, 3, till, bins=[{"bin_id": None, "qty": 3}])
    assert r.status_code == 409 and "outside a bin" in r.text
    r = await _sale(client, H, pid, 2, till, bins=[{"bin_id": None, "qty": 2}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def test_bins_must_add_up_to_the_line(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await _sale(client, H, pid, 3, await _till(client, H), bins=[{"bin_id": a, "qty": 1}])
    assert r.status_code == 422 and "add up to 1" in r.text


async def test_another_shops_bin_is_refused(client, db):
    H, loc, a, b, pid = await _stocked(client)
    _H2, _loc2, other, _b2 = await _shop(client)
    r = await _sale(client, H, pid, 1, await _till(client, H), bins=[{"bin_id": other, "qty": 1}])
    assert r.status_code == 404


async def test_a_unit_leaves_its_own_bin_whatever_the_line_says(client, db):
    H, loc, a, b = await _shop(client)
    pid = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, pid, 1, bin_id=a, serials=SN[:1])
    await _receive(client, H, loc, pid, 1, bin_id=b, serials=SN[1:2])
    r = await _sale(client, H, pid, 1, await _till(client, H), serials=SN[1:2], bins=[{"bin_id": a, "qty": 1}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 1})


async def test_till_lookup_says_which_bins(client, db):
    H, loc, a, b, pid = await _stocked(client)
    sku = "PICK-1"
    await client.put(f"/api/inventory/parts/{pid}", headers=H, json={"name": "Picked", "sku": sku})
    it = (await client.get("/api/sales/lookup", params={"code": sku}, headers=H)).json()["items"][0]
    assert [(x["bin"], x["available"]) for x in it["bins"]] == [("B1", 4), ("A1", 3)]


@pytest.mark.parametrize("kind", ["write_off", "supplier_return"])
async def test_documents_take_the_bins_chosen(client, db, kind):
    H, loc, a, b, pid = await _stocked(client)
    send = lambda **ln: client.post(_docs(kind), headers=H, json={   # noqa: E731
        "location_id": loc, "lines": [{"part_id": pid, **ln}]})
    r = await send(qty=5, bin_id=a)
    assert r.status_code == 409 and "in bin A1" in r.text
    r = await send(qty=3, bins=[{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 2}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 2})
    r = await client.delete(f"{_docs(kind)}/{r.json()['id']}", headers=H)
    assert r.status_code == 200, r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def test_adjust_in_and_out_of_a_bin(client, db):
    H, loc, a, b, pid = await _stocked(client)
    send = lambda **kw: client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,   # noqa: E731
                                    json={"location_id": loc, "movement_type": "adjust", **kw})
    assert (await send(qty=2, bin_id=a)).status_code == 200
    r = await send(qty=-6, bin_id=a)
    assert r.status_code == 409 and "Only 5" in r.text
    assert (await send(qty=-4, bin_id=a)).status_code == 200
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 4})


async def test_job_takes_the_bins_chosen_and_the_line_names_them(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await client.put("/api/staff/inventory-settings", json={"enable_bins": True}, headers=H)
    oid = await _order(client, H, loc)
    r = await _add_product_line(client, H, oid, pid, 4, bin_id=a)
    assert r.status_code == 409 and "in bin A1" in r.text
    r = await _add_product_line(client, H, oid, pid, 4, bins=[{"bin_id": a, "qty": 3}, {"bin_id": b, "qty": 1}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"B1": 3})
    line = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]
    assert line["bins"] == ["A1", "B1"] and line["pending_stock"] == 0


async def test_job_with_more_than_the_shop_has_keeps_the_rest_pending(client, db):
    H, loc, a, _b = await _shop(client)
    pid = (await _product(client, H))["id"]
    await _receive(client, H, loc, pid, 2, bin_id=a)
    oid = await _order(client, H, loc)
    r = await _add_product_line(client, H, oid, pid, 5, bin_id=a)
    assert r.status_code == 201, r.text
    line = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]
    assert line["pending_stock"] == 3
    await _in_step(client, db, H, pid, {})


async def test_job_choice_that_skips_stock_is_refused(client, db):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    r = await _add_product_line(client, H, oid, pid, 5, bins=[{"bin_id": a, "qty": 2}])
    assert r.status_code == 422
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


@pytest.mark.parametrize("way", ["till", "walk_in", "job"])
async def test_customer_return_goes_into_the_bin_chosen(client, db, way):
    H, loc, a, b, pid = await _stocked(client)
    if way == "job":
        oid = await _order(client, H, loc)
        assert (await _add_product_line(client, H, oid, pid, 2, bin_id=a)).status_code == 201
        r = await client.post("/api/returns", headers=H, json={
            "order_id": oid, "lines": [{"part_id": pid, "qty": 2, "bin_id": b}]})
    else:
        till = await _till(client, H)
        sid = (await _sale(client, H, pid, 2, till, bins=[{"bin_id": a, "qty": 2}])).json()["id"]
        got = (await client.get(f"/api/sales/{sid}", headers=H)).json()
        assert got["lines"][0]["sold_from"] == ["A1"]
        if way == "till":
            r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [
                {"line_id": await _sale_line(db, sid), "qty": 2, "bin_id": b}]})
        else:
            r = await client.post("/api/returns", headers=H, json={
                "sale_id": sid, "lines": [{"part_id": pid, "qty": 2, "bin_id": b}]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 6})


async def test_returned_unit_moves_to_the_bin_chosen(client, db):
    H, loc, a, b = await _shop(client)
    pid = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, pid, 1, bin_id=a, serials=SN[:1])
    till = await _till(client, H)
    sid = (await _sale(client, H, pid, 1, till, serials=SN[:1])).json()["id"]
    r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [
        {"line_id": await _sale_line(db, sid), "qty": 1, "serials": SN[:1], "bin_id": b}]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"B1": 1})


async def test_return_without_a_choice_goes_back_where_it_was_sold_from(client, db):
    H, loc, a, b, pid = await _stocked(client)
    till = await _till(client, H)
    sid = (await _sale(client, H, pid, 2, till, bins=[{"bin_id": a, "qty": 2}])).json()["id"]
    await _return_sale(client, db, H, sid, till, 2)
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def _second_shop(client, H):
    r = await client.post("/api/staff/locations", json={"name": "Annex"}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _step(client, H, tid, status):
    return await client.patch(f"/api/transfers/{tid}/status", json={"status": status}, headers=H)


async def test_transfer_leaves_and_lands_in_the_bins_chosen(client, db):
    H, loc, a, b, pid = await _stocked(client)
    far = await _second_shop(client, H)
    c, d = (await _bin(client, H, far, "C1", is_default=True))["id"], (await _bin(client, H, far, "D1"))["id"]
    r = await client.post("/api/transfers", headers=H, json={
        "from_location_id": loc, "to_location_id": far, "to_bin_id": d,
        "lines": [{"part_id": pid, "qty": 3, "bins": [{"bin_id": a, "qty": 2}, {"bin_id": b, "qty": 1}]}]})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    got = (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]
    assert [(x["bin"], x["qty"]) for x in got["bins"]] == [("A1", 2), ("B1", 1)] and got["to_bin"] == "D1"
    for s in ("ready", "in_transit", "received", "completed"):
        r = await _step(client, H, tid, s)
        assert r.status_code == 200, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 3, "D1": 3})
    assert c


async def test_transfer_bin_can_change_on_arrival_and_must_be_at_the_destination(client, db):
    H, loc, a, b, pid = await _stocked(client)
    far = await _second_shop(client, H)
    await _bin(client, H, far, "C1", is_default=True)
    d = (await _bin(client, H, far, "D1"))["id"]
    body = {"from_location_id": loc, "to_location_id": far, "lines": [{"part_id": pid, "qty": 1}]}
    assert (await client.post("/api/transfers", headers=H, json={**body, "to_bin_id": a})).status_code == 409
    tid = (await client.post("/api/transfers", headers=H, json=body)).json()["id"]
    for s in ("ready", "in_transit"):
        assert (await _step(client, H, tid, s)).status_code == 200
    r = await client.post(f"/api/transfers/{tid}/receive", headers=H,
                          json={"lines": [{"part_id": pid, "qty_received": 1, "to_bin_id": d}]})
    assert r.status_code == 200, r.text
    assert (await _step(client, H, tid, "completed")).status_code == 200
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 3, "D1": 1})


async def test_transfer_whose_bin_ran_short_says_so(client, db):
    H, loc, a, b, pid = await _stocked(client)
    far = await _second_shop(client, H)
    tid = (await client.post("/api/transfers", headers=H, json={
        "from_location_id": loc, "to_location_id": far,
        "lines": [{"part_id": pid, "qty": 3, "bins": [{"bin_id": a, "qty": 3}]}]})).json()["id"]
    r = await _sale(client, H, pid, 1, await _till(client, H), bins=[{"bin_id": a, "qty": 1}])
    assert r.status_code == 201, r.text
    r = await _step(client, H, tid, "ready")
    assert r.status_code == 409 and "in bin A1" in r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 4})


async def test_stock_list_filters_by_bin_and_names_bins_only_when_the_setting_is_on(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await client.put("/api/staff/inventory-settings", json={"enable_bins": False}, headers=H)
    loose = (await _product(client, H))["id"]
    await _receive(client, H, loc, loose, 1)
    ids = lambda r: {i["id"] for i in r.json()["items"]}   # noqa: E731
    assert ids(await client.get("/api/catalog/products", params={"bin_id": a}, headers=H)) == {pid}
    assert ids(await client.get("/api/catalog/products", params={"bin_id": "none"}, headers=H)) == {loose}
    r = await client.get("/api/catalog/products", headers=H)
    assert all(i["bins"] == [] for i in r.json()["items"])
    await client.put("/api/staff/inventory-settings", json={"enable_bins": True}, headers=H)
    r = await client.get("/api/catalog/products", headers=H)
    assert [(x["bin"], x["available"]) for x in next(i for i in r.json()["items"] if i["id"] == pid)["bins"]] \
        == [("B1", 4), ("A1", 3)]
