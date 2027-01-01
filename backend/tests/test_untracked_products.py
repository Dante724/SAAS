"""Track inventory off: a product with no quantity (screws, cleaning fluid). It is sold and used freely
at its price and cost, no document or report counts it, and undoing a sale or a job line gives back
exactly what left the shelf, whatever the switch did in between."""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import (
    AuditLog,
    OrderLine,
    Part,
    Sale,
    SaleLine,
    StockItemBatch,
    StockLevel,
    StockMovement,
    StockTransfer,
)
from backend.tests import kit_helpers as K
from backend.tests import secfix_c_helpers as C
from backend.tests.test_import_centre import _import, _xlsx

pytestmark = pytest.mark.asyncio
_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="needs concurrent writers (Postgres)")


async def _flip(client, H, pid, on):
    return await client.put(f"/api/inventory/parts/{pid}", headers=H, json={"name": "Screws " + pid[:6], "track_inventory": on})


async def _set(client, H, pid, on):
    r = await _flip(client, H, pid, on)
    assert r.status_code == 200, r.text


async def _part(client, H, *, track=False, name=None, **extra):
    name = name or "Screws " + uuid.uuid4().hex[:12]
    r = await client.post("/api/inventory/parts", headers=H, json={
        "name": name, "sku": "U-" + uuid.uuid4().hex[:6], "sell_price": 10, "cost_price": 4,
        "track_inventory": track, **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _receive(client, H, pid, loc, qty, cost=4):
    return await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": qty, "movement_type": "receive", "unit_cost": cost})


async def _empty(client, H, pid, loc, qty):
    r = await client.post("/api/stock-docs/write-offs", headers=H, json={
        "location_id": loc, "reason": "x", "lines": [{"part_id": pid, "qty": qty}]})
    assert r.status_code == 201, r.text


async def _nothing_stored(db, pid):
    """No quantity, no hold, no movement and no cost layer was ever written for it."""
    db.expire_all()
    assert not (await db.execute(select(func.count()).select_from(StockMovement).where(StockMovement.part_id == pid))).scalar()
    assert not (await db.execute(select(func.count()).select_from(StockItemBatch).where(StockItemBatch.part_id == pid))).scalar()
    for q, r in (await db.execute(select(StockLevel.qty_available, StockLevel.qty_reserved).where(StockLevel.part_id == pid))).all():
        assert (float(q or 0), float(r or 0)) == (0, 0)


def _line(pid, qty=1, **extra):
    return {"kind": "product", "line_type": "part", "ref_id": pid, "description": "Screws", "qty": qty, "unit_price": 10, **extra}


async def _job(client, H, loc, *lines, estimate=False):
    r = await client.post("/api/orders", headers=H, json={
        "location_id": loc, "complaint": "x", "is_estimate": estimate, "lines": list(lines)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _only(db, oid):
    db.expire_all()
    return (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalar_one()


async def _sell(client, H, box, pid, qty=2):
    return await client.post("/api/sales", headers=H, json={"account_id": box, "lines": [
        {"kind": "product", "ref_id": pid, "description": "Screws", "qty": qty, "unit_price": 10}]})


async def _supplier(client, H):
    return (await client.post("/api/suppliers", json={"name": "Acme"}, headers=H)).json()["id"]


def _plain(r):
    assert r.status_code == 409, r.text
    assert "isn't tracked in stock" in r.json()["detail"], r.text


# ── 1. jobs ──────────────────────────────────────────────────────────────────
async def test_job_uses_it_freely_with_price_and_cost(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc, _line(pid, 3))
    ln = await _only(db, oid)
    assert (ln.pending_stock or 0) == 0 and ln.stock_draws == {"untracked": 3} and float(ln.cost_price) == 4
    o = await K.order(client, H, oid)
    assert o["total"] == pytest.approx(30)
    states = (await client.get(f"/api/orders/{oid}/part-states", headers=H)).json()["items"]
    assert states[ln.id] == {"missing": 0, "untracked": True}

    lid = ln.id
    for qty in (5, 1):
        r = await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": qty})
        assert r.status_code == 200, r.text
        ln = await _only(db, oid)
        assert ln.stock_draws == {"untracked": qty} and (ln.pending_stock or 0) == 0
    added = await K.add_line(client, H, oid, **_line(pid, 2))
    assert added
    for step in ("archive", "restore", "archive"):
        assert (await client.post(f"/api/orders/{oid}/{step}", headers=H, json={"reason": "x"})).status_code == 200, step
    await _nothing_stored(db, pid)
    db.expire_all()
    assert all((x.pending_stock or 0) == 0 for x in
               (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars())


async def test_estimate_kit_copy_and_accepted_recommendation(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    est = await _job(client, H, loc, _line(pid, 2), estimate=True)
    assert (await client.post(f"/api/orders/{est}/convert", headers=H, json={})).status_code == 200
    assert (await _only(db, est)).stock_draws == {"untracked": 2}

    copy = await client.post(f"/api/orders/{est}/duplicate", headers=H, json={})
    assert copy.status_code == 201, copy.text
    ln = await _only(db, copy.json()["id"])
    assert (ln.pending_stock or 0) == 0 and ln.stock_draws == {"untracked": 2}

    kit = await K.kit(client, H, [{"ref_type": "product", "ref_id": pid, "qty": 4}])
    oid = await _job(client, H, loc)
    await K.add_kit(client, H, oid, kit["id"])
    ln = await _only(db, oid)
    assert (ln.pending_stock or 0) == 0 and ln.stock_draws == {"untracked": 4}
    assert (await client.delete(f"/api/orders/{oid}/kits/{ln.bundle_group_id}", headers=H)).status_code == 200

    rec = (await client.post(f"/api/orders/{oid}/recommendations", headers=H, json={
        "title": "Screws", "kind": "product", "ref_id": pid, "qty": 6, "unit_price": 10})).json()
    r = await client.post(f"/api/orders/{oid}/recommendations/{rec['id']}/approve-for-customer", headers=H, json={})
    assert r.status_code == 200, r.text
    ln = await _only(db, oid)
    assert (ln.pending_stock or 0) == 0 and ln.stock_draws == {"untracked": 6}
    await _nothing_stored(db, pid)


async def test_job_never_orders_or_holds_it(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc, _line(pid, 3))
    r = await client.post(f"/api/orders/{oid}/create-po", headers=H, json={
        "supplier_id": await _supplier(client, H), "only_shortfall": False})
    assert r.status_code >= 400 or not r.json().get("line_count"), r.text
    await client.post(f"/api/orders/{oid}/reserve-stock", headers=H, json={})
    to_order = (await client.get("/api/inventory/to-order", headers=H)).json()
    assert pid not in str(to_order)
    await _nothing_stored(db, pid)


# ── 2. counter sales ─────────────────────────────────────────────────────────
async def test_sale_void_and_refund_move_no_stock(client, db):
    H, _org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    pid = await _part(client, H)
    r = await _sell(client, H, box, pid, 3)
    assert r.status_code == 201, r.text
    sale = r.json()["id"]
    ln = (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale))).scalar_one()
    assert ln.stock_draws == {"untracked": True} and float((await db.get(Sale, sale)).total) == 30
    r = await client.post(f"/api/sales/{sale}/returns", headers=H, json={"account_id": box, "lines": [{"line_id": ln.id, "qty": 1}]})
    assert r.status_code == 201, r.text
    assert await C.balance(client, H, box) == pytest.approx(20)
    other = (await _sell(client, H, box, pid, 1)).json()["id"]
    assert (await client.delete(f"/api/sales/{other}", headers=H)).status_code == 200
    await _nothing_stored(db, pid)


async def test_sale_cost_is_the_products_cost_price(client, db):
    H, _org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    pid = await _part(client, H)
    assert (await _sell(client, H, box, pid, 3)).status_code == 201
    rep = (await client.get("/api/reports/run/sold_products", headers=H)).json()
    row = next(x for x in rep["rows"] if "Screws" in str(x))
    assert 12 in (row.values() if isinstance(row, dict) else row), row
    assert 18 in (row.values() if isinstance(row, dict) else row), row


# ── 3. undoing gives back exactly what left the shelf ────────────────────────
@pytest.mark.parametrize("undo", ["remove", "archive", "fewer", "return"])
async def test_used_untracked_never_becomes_stock_on_a_job(client, db, undo):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc, _line(pid, 3))
    lid = (await _only(db, oid)).id
    await _set(client, H, pid, True)
    assert (await _receive(client, H, pid, loc, 10)).status_code == 200
    if undo == "remove":
        r = await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)
    elif undo == "archive":
        r = await client.post(f"/api/orders/{oid}/archive", headers=H, json={"reason": "x"})
    elif undo == "fewer":
        r = await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 1})
    else:
        r = await client.post("/api/returns", headers=H, json={"order_id": oid, "lines": [{"part_id": pid, "qty": 3}]})
    assert r.status_code in (200, 201, 204), r.text
    assert await C.on_hand(db, pid, loc) == 10


async def test_used_untracked_never_becomes_stock_from_a_sale(client, db):
    H, _org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    pid = await _part(client, H)
    a, b, c = [(await _sell(client, H, box, pid)).json()["id"] for _ in range(3)]
    await _set(client, H, pid, True)
    assert (await client.delete(f"/api/sales/{a}", headers=H)).status_code == 200
    lid = (await db.execute(select(SaleLine.id).where(SaleLine.sale_id == b))).scalar_one()
    r = await client.post(f"/api/sales/{b}/returns", headers=H, json={"account_id": box, "lines": [{"line_id": lid, "qty": 2}]})
    assert r.status_code == 201, r.text
    r = await client.post("/api/returns", headers=H, json={"sale_id": c, "lines": [{"part_id": pid, "qty": 1}]})
    assert r.status_code == 201, r.text
    assert await C.on_hand(db, pid, loc) == 0


async def test_a_line_with_both_kinds_gives_back_only_the_counted_ones(client, db):
    """3 added while off, 2 more while on: 5 on the line, 2 left the shelf."""
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc, _line(pid, 3))
    lid = (await _only(db, oid)).id
    await _set(client, H, pid, True)
    await _receive(client, H, pid, loc, 10)
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 5})).status_code == 200
    assert await C.on_hand(db, pid, loc) == 8
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code in (200, 204)
    assert await C.on_hand(db, pid, loc) == 10


async def test_units_that_left_the_shelf_come_back_after_off_and_on(client, db):
    H, _org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    pid = await _part(client, H, track=True)
    await _receive(client, H, pid, loc, 5)
    oid = await _job(client, H, loc, _line(pid, 3))
    lid = (await _only(db, oid)).id
    sale = (await _sell(client, H, box, pid, 2)).json()["id"]
    await _set(client, H, pid, False)
    await _set(client, H, pid, True)
    assert await C.on_hand(db, pid, loc) == 0
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code in (200, 204)
    assert (await client.delete(f"/api/sales/{sale}", headers=H)).status_code == 200
    assert await C.on_hand(db, pid, loc) == 5


async def test_undone_while_off_adds_nothing_and_on_starts_at_zero(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    await _receive(client, H, pid, loc, 3)
    oid = await _job(client, H, loc, _line(pid, 3))
    lid = (await _only(db, oid)).id
    await _set(client, H, pid, False)
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code in (200, 204)
    await _set(client, H, pid, True)
    assert await C.on_hand(db, pid, loc) == 0


# ── 4. stock documents ───────────────────────────────────────────────────────
async def test_no_stock_document_takes_it(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    far = (await client.post("/api/staff/locations", headers=H, json={"name": "Second"})).json()["id"]
    line = {"part_id": pid, "qty": 1}
    _plain(await _receive(client, H, pid, loc, 2))
    _plain(await client.post("/api/inventory/reserve", headers=H, json={"location_id": loc, **line}))
    _plain(await client.post("/api/inventory/postings", headers=H, json={"location_id": loc, "lines": [{**line, "purchase_price": 1}]}))
    _plain(await client.post("/api/stock-docs/write-offs", headers=H, json={"location_id": loc, "lines": [line]}))
    _plain(await client.post("/api/stock-docs/returns", headers=H, json={"location_id": loc, "lines": [line]}))
    _plain(await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": far, "lines": [line]}))
    _plain(await client.post("/api/bins/batches", headers=H, json={"part_id": pid, "location_id": loc, "qty": 1, "unit_cost": 1}))
    _plain(await client.post(f"/api/catalog/products/{pid}/write-off", headers=H, json={"location_id": loc, "qty": 1, "reason": "x"}))
    await _nothing_stored(db, pid)


async def test_full_stocktake_skips_it_and_a_scan_is_refused(client, db):
    H, _org, loc = await C.shop(client)
    pid, other = await _part(client, H), await _part(client, H, track=True, name="Screen")
    await _receive(client, H, other, loc, 2)
    db.add(StockLevel(part_id=pid, location_id=loc, qty_available=0, qty_reserved=0))     # a row left from before
    await db.commit()
    r = await client.post("/api/stocktake", headers=H, json={"location_id": loc})
    assert r.status_code == 201, r.text
    st = (await client.get(f"/api/stocktake/{r.json()['id']}", headers=H)).json()
    assert [x["part_id"] for x in st["lines"]] == [other]
    sku = (await client.get(f"/api/inventory/parts/{pid}", headers=H)).json()["sku"]
    r = await client.post(f"/api/stocktake/{r.json()['id'] if 'id' in r.json() else ''}/scan", headers=H, json={"code": sku})
    _plain(r)


async def test_bulk_adjust_skips_it_and_says_how_many(client, db):
    H, _org, loc = await C.shop(client)
    pid, other = await _part(client, H), await _part(client, H, track=True, name="Screen")
    r = await client.post("/api/inventory/parts/bulk-adjust", headers=H, json={
        "location_id": loc, "rows": [{"part_id": pid, "set_qty": 5}, {"part_id": other, "set_qty": 5}]})
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == 1 and r.json()["skipped_names"][0].startswith("Screws")
    assert await C.on_hand(db, other, loc) == 5
    await _nothing_stored(db, pid)


async def test_import_centre_and_product_sheet(client, db):
    H, org, loc = await C.shop(client)
    out = await _import(client, H, "products", [
        ["Name", "SKU", "Track inventory", "Opening stock"],
        ["Glue", "GLUE-1", "no", None], ["Fluid", "FLUID-1", "no", 5], ["Case", "CASE-1", None, None]],
        options={"location_id": loc})
    assert out["created"] == 2, out
    got = dict((await db.execute(select(Part.sku, Part.track_inventory).where(Part.org_id == org))).all())
    assert got == {"GLUE-1": False, "CASE-1": True}
    # updating without the column leaves it alone; the exported sheet carries it and reads back the same
    await _import(client, H, "products", [["Name", "SKU", "Selling price"], ["Glue", "GLUE-1", 9]])
    sheet = await client.get("/api/catalog/products/export", headers=H)
    r = await client.post("/api/catalog/products/import", headers=H, files={"file": ("p.xlsx", sheet.content, "application/octet-stream")})
    assert r.status_code == 200 and not r.json().get("errors"), r.text
    # a sheet switching a product with stock off reports that row
    await _receive(client, H, (await db.execute(select(Part.id).where(Part.sku == "CASE-1"))).scalar_one(), loc, 2)
    r = await client.post("/api/catalog/products/import", headers=H, files={"file": ("p.xlsx", _xlsx([
        ["Name", "SKU", "Track inventory"], ["Case", "CASE-1", "no"]]), "application/octet-stream")})
    assert r.status_code == 409 and "still in stock" in r.json()["detail"], r.text
    db.expire_all()
    got = dict((await db.execute(select(Part.sku, Part.track_inventory).where(Part.org_id == org))).all())
    assert got == {"GLUE-1": False, "CASE-1": True}


async def test_import_undo_puts_the_switch_back(client, db):
    H, org, _loc = await C.shop(client)
    pid = await _part(client, H, track=True, sku="CASE-1")
    out = await _import(client, H, "products", [["Name", "SKU", "Track inventory"], ["Case", "CASE-1", "no"]])
    db.expire_all()
    assert out["updated"] == 1 and (await db.get(Part, pid)).track_inventory is False
    r = await client.post(f"/api/imports/batches/{out['batch_id']}/undo", headers=H)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.get(Part, pid)).track_inventory is True


# ── 5. purchase orders ───────────────────────────────────────────────────────
async def test_po_is_received_with_its_money_and_no_stock(client, db):
    H, _org, loc = await C.shop(client)
    pid, other = await _part(client, H), await _part(client, H, track=True, name="Screen")
    po = (await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": await _supplier(client, H), "location_id": loc, "on_credit": True, "lines": [
            {"part_id": pid, "qty_ordered": 5, "unit_cost": 3}, {"part_id": other, "qty_ordered": 1, "unit_cost": 20}]})).json()["po_id"]
    assert (await client.post(f"/api/inventory/po/{po}/receive", headers=H, json={})).status_code == 200
    got = (await client.get(f"/api/inventory/po/{po}", headers=H)).json()
    assert got["status"] == "received" and got["total"] == pytest.approx(35)
    assert all(ln["qty_received"] == ln["qty_ordered"] for ln in got["lines"])
    assert await C.on_hand(db, other, loc) == 1
    await _nothing_stored(db, pid)


async def test_an_open_po_may_stay_when_it_is_switched_off(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    po = (await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": await _supplier(client, H), "location_id": loc,
        "lines": [{"part_id": pid, "qty_ordered": 5, "unit_cost": 3}]})).json()["po_id"]
    await _set(client, H, pid, False)
    assert (await client.post(f"/api/inventory/po/{po}/receive", headers=H, json={})).status_code == 200
    await _nothing_stored(db, pid)


# ── 6 and 9. lists, alerts, reports, search, public API ──────────────────────
async def test_lists_and_reports_leave_it_out(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, name="Loose screws", min_stock=5)
    low = await _part(client, H, track=True, name="Low screen", min_stock=5)
    p = (await client.get(f"/api/inventory/parts/{pid}", headers=H)).json()
    assert p["track_inventory"] is False and p["low_stock"] is False
    only_low = (await client.get("/api/inventory/parts?low_stock=true", headers=H)).json()["items"]
    assert [x["id"] for x in only_low] == [low]
    for url in ("/api/reports/inventory/low-stock", "/api/inventory/reorder-list", "/api/inventory/reorder-forecast",
                "/api/inventory/purchasing/cockpit", *(f"/api/reports/run/{k}" for k in (
                    "stock_levels", "stock_valuation", "assortment", "purchase_list", "reorder_forecast", "dead_stock",
                    "expiration", "product_turnover"))):
        r = await client.get(url, headers=H)
        assert r.status_code == 200, (url, r.text)
        assert "Loose screws" not in r.text and pid not in r.text, url
    assert "Low screen" in (await client.get("/api/reports/inventory/low-stock", headers=H)).text
    hits = {x["name"]: x for x in (await client.get("/api/catalog/search?q=s", headers=H)).json()["items"]}
    assert hits["Loose screws"]["available"] is None and hits["Loose screws"]["track_inventory"] is False
    assert hits["Low screen"]["available"] == 0
    code = (await client.get(f"/api/sales/lookup?code={p['sku']}", headers=H)).json()["items"][0]
    assert code["track_inventory"] is False


async def test_bulk_min_stock_skips_it(client, db):
    H, _org, _loc = await C.shop(client)
    pid, other = await _part(client, H), await _part(client, H, track=True, name="Screen")
    r = await client.post("/api/inventory/parts/bulk", headers=H, json={
        "part_ids": [pid, other], "action": "set_min_stock", "number": 3})
    assert r.status_code == 200, r.text
    assert [b["id"] for b in r.json()["blocked"]] == [pid]


# ── 7. switching ─────────────────────────────────────────────────────────────
async def test_off_is_refused_while_the_quantity_is_used(client, db):
    H, org, loc = await C.shop(client)

    async def refused(pid, words):
        r = await _flip(client, H, pid, False)
        assert r.status_code == 409 and words in r.json()["detail"], r.text
        db.expire_all()
        assert (await db.get(Part, pid)).track_inventory is True

    pid = await _part(client, H, track=True)
    await _receive(client, H, pid, loc, 2)
    await refused(pid, "2 still in stock")

    waiting = await _part(client, H, track=True)
    oid = await _job(client, H, loc, _line(waiting, 1))
    await refused(waiting, "open work orders still wait")
    assert (await client.post(f"/api/orders/{oid}/archive", headers=H, json={"reason": "x"})).status_code == 200
    await _set(client, H, waiting, False)
    # restored after the switch: it waits for nothing
    assert (await client.post(f"/api/orders/{oid}/restore", headers=H, json={})).status_code == 200
    ln = await _only(db, oid)
    assert (ln.pending_stock or 0) == 0 and ln.stock_draws == {"untracked": 1}

    moving = await _part(client, H, track=True)
    await _receive(client, H, moving, loc, 1)
    far = (await client.post("/api/staff/locations", headers=H, json={"name": "Second"})).json()["id"]
    tid = (await client.post("/api/transfers", headers=H, json={
        "from_location_id": loc, "to_location_id": far, "lines": [{"part_id": moving, "qty": 1}]})).json()["id"]
    for st in ("ready", "in_transit"):
        assert (await client.patch(f"/api/transfers/{tid}/status", headers=H, json={"status": st})).status_code == 200
    assert (await db.get(StockTransfer, tid)).status == "in_transit"
    await refused(moving, "open transfer")

    counted = await _part(client, H, track=True)
    await _receive(client, H, counted, loc, 1)
    assert (await client.post("/api/stocktake", headers=H, json={"location_id": loc})).status_code == 201
    await _empty(client, H, counted, loc, 1)
    await refused(counted, "open stocktake")

    unit = await _part(client, H, track=True)
    assert (await client.post(f"/api/catalog/products/{unit}/serialize", headers=H)).status_code == 200
    await refused(unit, "serial number")


async def test_serials_and_expiry_need_it_on(client):
    H, _org, _loc = await C.shop(client)
    pid = await _part(client, H)
    for body in ({"serialized": True}, {"expiry_tracking": True}):
        r = await client.put(f"/api/catalog/products/{pid}", headers=H, json={"name": "Screws 2", **body})
        assert r.status_code == 409 and "need Track inventory" in r.json()["detail"], r.text
        r = await client.post("/api/catalog/products", headers=H, json={"name": "X", "track_inventory": False, **body})
        assert r.status_code == 409, r.text
    assert (await client.post(f"/api/catalog/products/{pid}/serialize", headers=H)).status_code == 409


async def test_switch_keeps_its_cost_is_logged_and_needs_the_right(client, db):
    H, org, loc = await C.shop(client)
    r = await client.post("/api/inventory/parts", headers=H, json={"name": "Glue", "sku": "GL", "sell_price": 9})
    pid = r.json()["id"]
    await _receive(client, H, pid, loc, 1, cost=7)
    await _empty(client, H, pid, loc, 1)

    S, _ = await C.staff(client, H, await C.role(db, org, can_see_inventory=True, can_view_inventory=True, can_manage_inventory=True))
    assert (await _flip(client, S, pid, False)).status_code == 403
    other, _o, _l = await C.shop(client, "Other Co")
    assert (await _flip(client, other, pid, False)).status_code == 404
    db.expire_all()
    assert (await db.get(Part, pid)).track_inventory is True

    # the product card sends its (empty) cost box back too
    r = await client.put(f"/api/catalog/products/{pid}", headers=H, json={"name": "Glue", "cost_price": 0, "track_inventory": False})
    assert r.status_code == 200, r.text
    db.expire_all()
    p = await db.get(Part, pid)
    assert float(p.cost_price) == 7 and float(p.avg_cost or 0) == 0
    logged = (await db.execute(select(AuditLog.after).where(AuditLog.org_id == org, AuditLog.entity_id == pid))).scalars().all()
    assert any("track_inventory" in str(d) for d in logged), logged


async def test_the_migration_keeps_products_in_use_tracked(client, db):
    """Until now the switch changed nothing, so some products may be off and still hold stock."""
    import importlib
    from unittest import mock

    from sqlalchemy import text
    ut01 = importlib.import_module("backend.migrations.versions.ut01_track_inventory_is_real")
    H, _org, loc = await C.shop(client)
    full, waiting, free = [await _part(client, H, track=True) for _ in range(3)]
    await _receive(client, H, full, loc, 2)
    await _job(client, H, loc, _line(waiting))
    await _receive(client, H, free, loc, 1, cost=6)
    await _empty(client, H, free, loc, 1)
    await db.execute(text("UPDATE parts SET track_inventory = false"))
    sql = []
    with mock.patch.object(ut01, "op", mock.Mock(execute=sql.append)):
        ut01.upgrade()
    for q in sql:
        await db.execute(text(q))
    await db.commit()
    got = {p.id: (p.track_inventory, float(p.avg_cost or 0)) for p in (await db.execute(
        select(Part).where(Part.id.in_([full, waiting, free])).execution_options(populate_existing=True))).scalars()}
    assert got[full] == (True, 4) and got[waiting][0] is True and got[free] == (False, 0)


async def test_default_is_on(client, db):
    H, _org, _loc = await C.shop(client)
    r = await client.post("/api/catalog/products", headers=H, json={"name": "A", "sell_price": 1})
    assert r.status_code == 201 and (await db.get(Part, r.json()["id"])).track_inventory is True
    r = await client.post("/api/catalog/products", headers=H, json={"name": "B", "sell_price": 1, "track_inventory": False})
    assert r.status_code == 201 and (await db.get(Part, r.json()["id"])).track_inventory is False


# ── 7 and 8. the guard, and both at once ─────────────────────────────────────
async def test_the_stock_rows_refuse_it_whatever_the_path(client, db):
    from fastapi import HTTPException

    from backend.services import stock_posting, stock_rows
    H, org, loc = await C.shop(client)
    pid = await _part(client, H)
    part = await db.get(Part, pid)
    for call in (lambda: stock_rows.add(db, pid, loc, 1), lambda: stock_rows.reserve(db, pid, loc, 1),
                 lambda: stock_posting.apply_receipt_line(db, org_id=org, part=part, location_id=loc, qty=1,
                                                          unit_cost=1, created_by_id=None, ref_type="x")):
        with pytest.raises(HTTPException) as e:
            await call()
        assert e.value.status_code == 409
    await db.rollback()


@pg_only
async def test_off_and_a_delivery_at_once_never_leave_stock_on_it(client, db):
    H, _org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    box = await C.account(client, H, "Till")
    for i in range(12):
        pid = await _part(client, H, track=True)
        po = (await client.post("/api/inventory/po", headers=H, json={
            "supplier_id": sid, "location_id": loc, "lines": [{"part_id": pid, "qty_ordered": 5, "unit_cost": 3}]})).json()["po_id"]
        arrive = (client.post(f"/api/inventory/po/{po}/receive", headers=H, json={}) if i % 2
                  else _receive(client, H, pid, loc, 5))
        off, got, sold = await asyncio.gather(_flip(client, H, pid, False), arrive, _sell(client, H, box, pid, 1))
        assert off.status_code in (200, 409) and got.status_code in (200, 409) and sold.status_code in (201, 409), (
            off.text, got.text, sold.text)
        db.expire_all()
        on = (await db.get(Part, pid)).track_inventory
        have = await C.on_hand(db, pid, loc)
        assert on == (off.status_code == 409)
        if not on:
            assert have == 0, i
        elif got.status_code == 200:
            took = sold.status_code == 201 and (await db.execute(select(SaleLine.stock_draws).where(
                SaleLine.sale_id == sold.json()["id"]))).scalar_one().get("untracked") is None
            assert have == (4 if took else 5), i


@pg_only
async def test_off_and_a_job_line_at_once_agree(client, db):
    H, _org, loc = await C.shop(client)
    for i in range(10):
        pid = await _part(client, H, track=True)
        oid = await _job(client, H, loc)
        off, add = await asyncio.gather(_flip(client, H, pid, False),
                                        client.post(f"/api/orders/{oid}/lines", headers=H, json=_line(pid, 2)))
        assert off.status_code in (200, 409) and add.status_code in (200, 201), (off.text, add.text)
        ln = await _only(db, oid)
        on = (await db.get(Part, pid)).track_inventory
        assert (float(ln.pending_stock or 0), ln.stock_draws) == ((2, None) if on else (0, {"untracked": 2})), i
