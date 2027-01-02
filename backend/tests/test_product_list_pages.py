"""The stock list asks for one page at a time: what is in stock, the order of the columns and
"select all" are worked out on the server, so the screen never needs the whole catalog."""
import pytest

from backend.models import Part, StockLevel
from backend.tests.inventory_helpers import branch, limited_role
from backend.tests.secfix_c_helpers import shop, staff

URL = "/api/catalog/products"


async def _stock(client, db):
    """Ten products: three in stock here, one only at the other branch, one without a quantity."""
    H, org, here = await shop(client)
    there = await branch(client, H, "Second")
    rows = {}
    for i, (name, qty, cost, price) in enumerate([
            ("apple", 3, 5, 20), ("Banana", 9, 1, 30), ("cherry", 1, 9, 10), ("Date", 0, 2, 40), ("elder", 0, 3, 50),
            ("Fig", 0, 4, 60), ("grape", 0, 6, 70), ("Honey", 0, 7, 80), ("iris", 0, 8, 90)]):
        p = Part(org_id=org, name=name, sku=f"PG-{i}", cost_price=cost, avg_cost=0, sell_price=price, min_stock=0)
        db.add(p)
        await db.flush()
        if qty:
            db.add(StockLevel(org_id=org, part_id=p.id, location_id=here, qty_available=qty))
        rows[name] = p.id
    db.add(StockLevel(org_id=org, part_id=rows["elder"], location_id=there, qty_available=4))
    loose = Part(org_id=org, name="Juice", sku="PG-9", cost_price=1, sell_price=5, track_inventory=False)
    db.add(loose)
    await db.commit()
    return H, org, here, rows


async def _names(client, H, **params):
    r = await client.get(URL, params={"limit": 50, **params}, headers=H)
    assert r.status_code == 200, r.text
    return [p["name"] for p in r.json()["items"]], r.json()


async def test_availability_is_filtered_before_the_page_is_cut(client, db):
    H, *_ = await _stock(client, db)
    got, r = await _names(client, H, avail="in", limit=2)
    assert got == ["apple", "Banana"] and r["total"] == 5 and r["matches"] == 10
    got, _ = await _names(client, H, avail="in", limit=3, skip=2)
    assert got == ["cherry", "elder", "Juice"]                    # no quantity kept: always there to use
    got, r = await _names(client, H, avail="out")
    assert got == ["Date", "Fig", "grape", "Honey", "iris"] and r["total"] == 5


@pytest.mark.parametrize("sort,want", [
    ("qty_available", "Banana"), ("sell_price", "iris"), ("cost_price", "cherry"), ("name", "Juice"), ("stock_value", "apple")])
async def test_every_column_sorts_over_the_whole_list(client, db, sort, want):
    H, *_ = await _stock(client, db)
    got, _ = await _names(client, H, sort=sort, dir="desc", limit=1)
    assert got == [want]


async def test_the_plain_list_and_its_order_stay_as_they_were(client, db):
    H, *_ = await _stock(client, db)
    whole = (await client.get(URL, headers=H)).json()
    assert len(whole["items"]) == whole["total"] == 10 and "matches" not in whole


async def test_select_all_and_picking_by_id(client, db):
    H, org, here, rows = await _stock(client, db)
    r = (await client.get(URL, params={"avail": "in", "ids_only": "true"}, headers=H)).json()
    assert len(r["ids"]) == 5 and "items" not in r
    picked = (await client.get(URL, params={"ids": f"{rows['cherry']},{rows['iris']},nope"}, headers=H)).json()
    assert {p["name"] for p in picked["items"]} == {"cherry", "iris"}
    only = (await client.get(URL, params={"tracked": "true", "limit": 50}, headers=H)).json()
    assert "Juice" not in [p["name"] for p in only["items"]] and only["total"] == 9


async def test_a_hidden_cost_cannot_be_read_from_the_order(client, db):
    H, org, here, rows = await _stock(client, db)
    S, _ = await staff(client, H, await limited_role(db, org, ("can_manage_inventory",)))
    for sort in ("cost_price", "stock_value", "margin", "sell_price"):
        got, _ = await _names(client, S, sort=sort, dir="desc")
        assert got == sorted(got, key=str.lower), sort


async def test_stock_takes_are_searched_past_the_newest_hundred(client, db):
    from datetime import datetime, timedelta

    from backend.models import Stocktake
    H, org, here = await shop(client)
    for i in range(130):
        db.add(Stocktake(org_id=org, location_id=here, status="posted", note="Christmas" if i == 0 else None,
                         created_at=datetime(2026, 1, 1) + timedelta(days=i)))
    await db.commit()
    r = (await client.get("/api/stocktake", params={"limit": 50}, headers=H)).json()
    assert len(r["items"]) == 50 and r["total"] == 130
    r = (await client.get("/api/stocktake", params={"search": "christmas"}, headers=H)).json()
    assert r["total"] == 1 and r["items"][0]["note"] == "Christmas"
    r = (await client.get("/api/stocktake", params={"limit": 50, "skip": 100}, headers=H)).json()
    assert len(r["items"]) == 30
