"""The strip over Inventory: each number equals the list it opens, for the whole shop and for one branch."""
import io
from datetime import timedelta

import pytest_asyncio
from openpyxl import Workbook
from sqlalchemy import update

from backend.models import Part
from backend.services.dates import shop_today
from backend.tests.inventory_helpers import branch, limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import job, product, shop, staff

ALL = ("can_manage_inventory", "can_view_purchase_price", "can_create_purchase_orders", "can_view_prices")


@pytest_asyncio.fixture
async def s(client, db):
    H, org, loc = await shop(client)
    return {"H": H, "org": org, "loc": loc, "sup": await supplier(client, H), "db": db, "client": client}


async def _get(s, path, H=None):
    r = await s["client"].get(path, headers=H or s["H"])
    assert r.status_code == 200, r.text
    return r.json()


async def _min(s, pid, n):
    await s["db"].execute(update(Part).where(Part.id == pid).values(min_stock=n))
    await s["db"].commit()


async def _figures_equal_lists(s, H):
    got = await _get(s, "/api/inventory/summary", H)
    low = (await _get(s, "/api/catalog/products?low_stock=true", H))["items"]
    assert got["low"] == len(low) and got["out"] == sum(1 for p in low if p["qty_available"] <= 0)
    for view, n in got["orders"].items():
        assert n == (await _get(s, f"/api/inventory/po?show={view}", H))["total"], view
    held = (await _get(s, "/api/catalog/products?in_stock=true", H))["items"]
    assert got["worth"]["products"] == len(held)
    assert got["worth"]["value"] == round(sum(p["stock_value"] for p in held), 2)
    return got


async def test_each_figure_equals_its_list(s):
    away = await branch(s["client"], s["H"], "Two")
    a = await product(s["client"], s["H"], s["loc"], qty=5)
    r = await s["client"].post(f"/api/inventory/parts/{a}/adjust", headers=s["H"], json={
        "location_id": s["loc"], "qty": 5, "movement_type": "receive", "unit_cost": 20})
    assert r.status_code == 200
    b = await product(s["client"], s["H"], away, qty=2, name="Case")
    c = await product(s["client"], s["H"], s["loc"], qty=0, name="Glue")
    await _min(s, b, 3)
    await _min(s, c, 1)
    today = await shop_today(s["db"], s["org"])
    for loc, days, draft in ((s["loc"], 0, False), (s["loc"], -1, False), (away, 5, False), (s["loc"], 0, True)):
        await purchase_order(s["client"], s["H"], s["sup"], loc, a, draft=draft,
                             expected_at=(today + timedelta(days=days)).isoformat())
    got = await _figures_equal_lists(s, s["H"])
    assert got == {"low": 2, "out": 1, "orders": {"open": 3, "late": 1, "draft": 1},
                   "worth": {"value": 170.0, "products": 2}, "idle": None, "held": None, "own_places": False,
                   "bar": {"show": True, "places": ["low", "open", "worth"], "covered": False, "staff_off": [],
                           "allowed": ["low", "open", "late", "worth", "idle", "held"]}}
    one, _ = await staff(s["client"], s["H"], await limited_role(
        s["db"], s["org"], ALL, location_scope="selected", location_ids=[away]))
    got = await _figures_equal_lists(s, one)
    assert got["orders"] == {"open": 1, "late": 0, "draft": 0} and got["worth"] == {"value": 20.0, "products": 1}
    assert got["own_places"] is True


async def test_worth_is_the_stock_valuation_report(s):
    a = await product(s["client"], s["H"], s["loc"], qty=5)
    await s["client"].post(f"/api/inventory/parts/{a}/adjust", headers=s["H"], json={
        "location_id": s["loc"], "qty": 5, "movement_type": "receive", "unit_cost": 20})
    await s["client"].post("/api/sales", headers=s["H"], json={"lines": [
        {"kind": "product", "ref_id": a, "description": "x", "qty": 5, "unit_price": 50}]})
    one = (await _get(s, f"/api/catalog/products/{a}"))["product"]
    assert (one["stock_value"], one["unit_cost"]) == (100.0, 20.0)      # the 20s are left; the moving average says 75
    assert (await _get(s, "/api/inventory/summary"))["worth"]["value"] == 100.0


async def test_worth_is_only_for_people_who_see_costs(s):
    await product(s["client"], s["H"], s["loc"])
    desk, _ = await staff(s["client"], s["H"], await limited_role(s["db"], s["org"], ("can_manage_inventory",)))
    got = await _get(s, "/api/inventory/summary", desk)
    assert got["worth"] is None


async def test_orders_are_found_by_number_supplier_and_product(s):
    a = await product(s["client"], s["H"], s["loc"], name="Blue screen")
    po = await purchase_order(s["client"], s["H"], s["sup"], s["loc"], a)
    for text, n in ((po["po_number"], 1), ("Parts", 1), ("blue", 1), ("zzz", 0)):
        r = await s["client"].get("/api/inventory/po", headers=s["H"], params={"search": text})
        assert r.json()["total"] == n, text
    row = (await _get(s, "/api/inventory/po"))["items"][0]
    assert row["supplier_name"].startswith("Parts") and row["location_name"] and row["late"] is False


async def test_what_jobs_still_need_counts_each_unit_once(s):
    """A part already taken from stock for a job isn't needed again, and a received or canceled
    order isn't on its way."""
    a = await product(s["client"], s["H"], s["loc"], qty=2)
    oid, _ = await job(s["client"], s["H"], s["loc"])
    r = await s["client"].post(f"/api/orders/{oid}/lines", headers=s["H"], json={
        "kind": "product", "line_type": "part", "ref_id": a, "description": "Cable", "qty": 2, "unit_price": 30})
    assert r.status_code in (200, 201), r.text
    assert (await _get(s, "/api/inventory/to-order"))["items"] == []      # was "2 short"
    oid2, _ = await job(s["client"], s["H"], s["loc"])
    from backend.models import OrderLine
    s["db"].add(OrderLine(order_id=oid2, kind="product", line_type="part", ref_id=a, description="Cable",
                          qty=3, unit_price=30, pending_stock=3))
    await s["db"].commit()
    gone = await purchase_order(s["client"], s["H"], s["sup"], s["loc"], a, qty=9)
    r = await s["client"].post(f"/api/inventory/po/{gone['id']}/cancel", headers=s["H"])
    assert r.status_code == 200, r.text
    await purchase_order(s["client"], s["H"], s["sup"], s["loc"], a, qty=1)
    got = await _get(s, "/api/inventory/to-order")
    assert [(i["needed"], i["on_order"], i["shortfall"]) for i in got["items"]] == [(3, 1, 2)]
    assert got["summary"]["jobs_waiting"] == 1


def _sheet(*rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    return {"file": ("p.xlsx", out.getvalue())}


async def test_a_sheet_changes_only_what_the_role_may(s):
    a = await product(s["client"], s["H"], s["loc"], name="Cable")
    sku = (await _get(s, f"/api/catalog/products/{a}"))["product"]["sku"]
    rows = (["Name", "SKU", "Cost price", "Sell price"], ["Cable", sku, 1, 2], ["Fresh", "F-1", 3, 4])
    url = "/api/catalog/products/import"
    desk, _ = await staff(s["client"], s["H"], await limited_role(s["db"], s["org"], ("can_manage_inventory",)))
    assert (await s["client"].post(url, headers=desk, files=_sheet(*rows))).status_code == 403
    adder, _ = await staff(s["client"], s["H"], await limited_role(
        s["db"], s["org"], ("can_manage_inventory", "can_create_products")))
    r = (await s["client"].post(url, headers=adder, files=_sheet(*rows))).json()
    assert (r["created"], r["updated"]) == (1, 0) and r["errors"][0]["message"] == "Your role can't edit products"
    now = {p["name"]: p for p in (await _get(s, "/api/catalog/products"))["items"]}
    assert (now["Cable"]["cost_price"], now["Cable"]["sell_price"]) == (10, 30)
    assert now["Fresh"]["cost_price"] == 0                    # a cost this person can't see isn't set unseen
