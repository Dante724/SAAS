"""A bin's name typed into a stock count means that bin, as scanning its label does, and never
becomes a product called "Unknown item A1"."""
import pytest

from backend.tests.test_bin_picks import _stocked
from backend.tests.test_bin_stock_integrity import _shop
from backend.tests.test_bins_setting_off import _set
from backend.tests.test_inventory_bins_passport_stocktake import _bin, _lines, _product, _start

pytestmark = pytest.mark.asyncio


async def _scan(client, H, st, code, **kw):
    return await client.post(f"/api/stocktake/{st}/scan", json={"code": code, **kw}, headers=H)


async def _import(client, H, st, code, **kw):
    r = await client.post(f"/api/stocktake/{st}/import", headers=H,
                          json={"rows": [{"code": code, "counted_qty": 2}], **kw})
    assert r.status_code == 200, r.text
    return r.json()


async def _made_up(client, H):
    items = (await client.get("/api/catalog/products", headers=H)).json()["items"]
    return [p["name"] for p in items if p["name"].startswith("Unknown item")]


@pytest.mark.parametrize("register", (False, True))
async def test_a_typed_bin_name_selects_the_bin(client, register):
    H, loc, a, b, pid = await _stocked(client)
    st = await _start(client, H, loc, kind="partial")
    for typed in ("A1", " a1 "):
        r = await _scan(client, H, st, typed, register_unknown=register)
        assert r.status_code == 200, r.text
        assert r.json()["bin"] == {"id": a, "name": "A1"} and r.json()["by_bin"] is True
    assert (await _lines(client, H, st))["items"] == []
    assert await _made_up(client, H) == []


async def test_a_product_code_wins_over_a_bin_of_the_same_name(client):
    H, loc, *_ = await _shop(client)
    pid = (await _product(client, H, sku="A1"))["id"]
    r = await _scan(client, H, await _start(client, H, loc, kind="partial"), "A1")
    assert r.status_code == 200 and r.json()["part_id"] == pid


async def test_the_name_means_the_bin_at_the_counted_location(client):
    H, loc, a, _b = await _shop(client)
    r = await client.post("/api/staff/locations", json={"name": "Annex"}, headers=H)
    assert r.status_code in (200, 201), r.text
    annex = r.json()["id"]
    await _bin(client, H, annex, "A1")
    await _bin(client, H, annex, "Z9")
    st = await _start(client, H, loc, kind="partial")
    r = await _scan(client, H, st, "A1")
    assert r.status_code == 200 and r.json()["bin"]["id"] == a, r.text
    r = await _scan(client, H, st, "Z9", register_unknown=True)
    assert r.status_code == 409 and "another location" in r.text
    assert await _made_up(client, H) == []


async def test_a_one_bin_count_refuses_another_bins_name(client):
    H, loc, a, _b = await _shop(client)
    st = await _start(client, H, loc, bin_id=a)
    assert (await _scan(client, H, st, "A1")).json()["bin"]["id"] == a
    r = await _scan(client, H, st, "B1", register_unknown=True)
    assert r.status_code == 409 and "one bin only" in r.text


async def test_an_unknown_code_becomes_a_product_only_when_asked(client):
    H, loc, *_ = await _shop(client)
    st = await _start(client, H, loc, kind="partial")
    assert (await _scan(client, H, st, "NOPE-1")).status_code == 404
    assert await _made_up(client, H) == []
    r = await _scan(client, H, st, "NOPE-1", register_unknown=True)
    assert r.status_code == 200 and r.json()["is_unknown"] is True
    assert await _made_up(client, H) == ["Unknown item NOPE-1"]


async def test_an_imported_bin_name_is_not_a_product(client):
    H, loc, *_ = await _shop(client)
    c = await _bin(client, H, loc, "C1")
    st = await _start(client, H, loc, kind="partial")
    for code in ("A1", c["barcode"]):
        r = await _import(client, H, st, code, register_unknown=True)
        assert r["applied"] == 0 and "is a bin" in r["errors"][0]["error"]
    assert await _made_up(client, H) == []


async def test_with_bins_off_a_bin_name_is_just_an_unknown_code(client):
    H, loc, *_ = await _shop(client)
    c = await _bin(client, H, loc, "C1")
    await _set(client, H, False)
    st = await _start(client, H, loc, kind="partial")
    r = await _scan(client, H, st, "A1")
    assert r.status_code == 404 and "bin" not in r.text.lower()
    errors = (await _import(client, H, st, "A1"))["errors"]
    assert "bin" not in errors[0]["error"].lower()
    # a label on the shelf is refused without saying why it exists, as in a scan
    r = await _import(client, H, st, c["barcode"], register_unknown=True)
    assert r["applied"] == 0 and "bin" not in r["errors"][0]["error"].lower().replace(c["barcode"].lower(), "")
    assert await _made_up(client, H) == []
    r = await _scan(client, H, st, "A1", register_unknown=True)
    assert r.status_code == 200 and r.json()["is_unknown"] is True
