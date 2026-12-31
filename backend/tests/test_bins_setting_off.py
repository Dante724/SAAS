"""The "Shelf and bin locations" setting is off until a shop turns it on, and turning it off only hides
bins: stock stays in its bins, and sales, jobs, counts and imports go on working."""
import pytest

from backend.tests.test_bin_picks import _sale, _stocked
from backend.tests.test_bin_stock_integrity import _in_step, _shop, _till
from backend.tests.test_inventory_bins_passport_stocktake import (
    _add_product_line,
    _bin,
    _order,
    _product,
    _register,
    _start,
)

pytestmark = pytest.mark.asyncio


async def _set(client, H, on):
    r = await client.put("/api/staff/inventory-settings", json={"enable_bins": on}, headers=H)
    assert r.status_code == 200, r.text


async def test_a_new_shop_starts_with_bins_off(client):
    H = await _register(client)
    assert (await client.get("/api/staff/inventory-settings", headers=H)).json()["enable_bins"] is False


async def test_turning_it_off_moves_nothing_and_selling_goes_on(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await _set(client, H, True)
    await _set(client, H, False)
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})
    r = await _sale(client, H, pid, 5, await _till(client, H))          # more than either bin holds
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 2})
    r = await _add_product_line(client, H, await _order(client, H, loc), pid, qty=1)
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 1})
    await _set(client, H, True)
    await _in_step(client, db, H, pid, {"A1": 1})


@pytest.mark.parametrize("counted,left", ((7, {"A1": 3, "B1": 4}), (5, None), (9, None)))
async def test_a_count_covers_every_bin_as_one_number(client, db, counted, left):
    H, loc, a, b, pid = await _stocked(client)
    await _set(client, H, False)
    st = await _start(client, H, loc)
    lines = [x for x in (await client.get(f"/api/stocktake/{st}/lines", headers=H)).json()["items"] if x["part_id"] == pid]
    assert [(x["bin"], x["system_qty"]) for x in lines] == [(None, 7)]
    sheet = (await client.get(f"/api/stocktake/{st}/export/csv", headers=H)).text
    assert sheet.splitlines()[0] == "code,barcode,mpn,name,system_qty,counted_qty"
    r = await client.patch(f"/api/stocktake/{st}/lines/{lines[0]['id']}", json={"counted_qty": counted}, headers=H)
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/stocktake/{st}/post", json={}, headers=H)).status_code == 200
    items = (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]
    assert sum(i["available"] for i in items) == counted
    if left:
        await _in_step(client, db, H, pid, left)


async def test_a_bin_label_scan_is_no_bin_and_never_a_new_product(client):
    H, loc, *_ = await _shop(client)
    await _set(client, H, False)
    c = await _bin(client, H, loc, "C1")
    assert (await client.post("/api/scan/resolve", json={"code": c["barcode"]}, headers=H)).json()["matched"] is False
    st = await _start(client, H, loc, kind="partial")
    r = await client.post(f"/api/stocktake/{st}/scan", json={"code": c["barcode"], "register_unknown": True}, headers=H)
    assert r.status_code == 409 and "bin" not in r.text.lower().replace(c["barcode"].lower(), "")


async def test_a_count_started_bin_by_bin_can_be_finished(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await _set(client, H, True)
    st = await _start(client, H, loc, by_bin=True)
    await _set(client, H, False)
    head = (await client.get(f"/api/stocktake/{st}/export/csv", headers=H)).text.splitlines()[0]
    assert "bin" in head.split(",")
    for x in (await client.get(f"/api/stocktake/{st}/lines", headers=H)).json()["items"]:
        if x["bin_id"] == a:
            await client.patch(f"/api/stocktake/{st}/lines/{x['id']}", json={"counted_qty": 2}, headers=H)
    assert (await client.post(f"/api/stocktake/{st}/post", json={}, headers=H)).status_code == 200
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 4})


async def test_import_and_templates_name_no_bin(client):
    H, loc, *_ = await _shop(client)
    await _set(client, H, False)
    await _product(client, H)

    async def seen():
        kinds = (await client.get("/api/imports/kinds", headers=H)).json()["products"]["fields"]
        t = (await client.get("/api/documents/templates", headers=H)).json()
        return ("bin" in [f["key"] for f in kinds],
                "Bin" in (await client.get("/api/imports/products/template", params={"fmt": "csv"}, headers=H)).text.replace("BIN", ""),
                "Bin label" in [i["name"] for i in t["items"]], "{Product Bin Location}" in t["variables"])
    assert await seen() == (False,) * 4
    await _set(client, H, True)
    assert await seen() == (True,) * 4
