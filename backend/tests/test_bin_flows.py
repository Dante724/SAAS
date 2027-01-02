"""Every flow that takes stock out of a bin, tried with the picks a screen, a stale tab or an older
client could send: odd quantities, wrong bins, another warehouse, repeats, undo, and bins switched off."""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import select

from backend.models import StockLevel, StockMovement, StockTransferLine
from backend.tests.test_bin_stock_integrity import _in_step, _sale_line, _shop, _till
from backend.tests.test_inventory_bins_passport_stocktake import (
    SN,
    _add_product_line,
    _bin,
    _loc,
    _order,
    _product,
    _receive,
    _register,
)

pytestmark = pytest.mark.asyncio
pg = pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"), reason="row locks need Postgres")
FULL = {"A1": 3, "B1": 4}
FLOWS = ("till", "job", "new_job", "write_off", "supplier_return", "adjust", "adjust_down", "transfer")


async def _stocked(client):
    H, loc, a, b = await _shop(client)
    pid = (await _product(client, H))["id"]
    await _receive(client, H, loc, pid, 3, bin_id=a)
    await _receive(client, H, loc, pid, 4, bin_id=b)
    return H, loc, a, b, pid


async def _bins(client, H, on):
    r = await client.put("/api/staff/inventory-settings", json={"enable_bins": on}, headers=H)
    assert r.status_code == 200, r.text


async def _far(client, H):
    return (await client.post("/api/staff/locations", json={"name": f"Far {uuid.uuid4().hex[:4]}"}, headers=H)).json()["id"]


async def _sale(client, H, pid, qty, key=None, till=None, **line):
    return await client.post("/api/sales", headers={**H, **({"Idempotency-Key": key} if key else {})}, json={
        "account_id": till or await _till(client, H),
        "lines": [{"kind": "product", "ref_id": pid, "description": "x", "qty": qty, "unit_price": 10, **line}]})


async def _step(client, H, tid, status, **kw):
    return await client.patch(f"/api/transfers/{tid}/status", json={"status": status, **kw}, headers=H)


async def _take(client, H, loc, pid, qty, flow, bins=None, key=None, **extra):
    x = {**({"bins": bins} if bins is not None else {}), **extra}
    K = {**H, **({"Idempotency-Key": key} if key else {})}
    line = {"part_id": pid, "qty": qty, **x}
    if flow == "till":
        return await _sale(client, H, pid, qty, key, **x)
    if flow == "job":
        return await _add_product_line(client, H, await _order(client, H, loc), pid, qty=qty, **x)
    if flow == "new_job":
        c = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()
        return await client.post("/api/orders", headers=K, json={"client_id": c["id"], "location_id": loc, "lines": [
            {"description": "x", "kind": "product", "line_type": "part", "ref_id": pid, "qty": qty, "unit_price": 1, **x}]})
    if flow in ("write_off", "supplier_return"):
        url = "/api/stock-docs/write-offs" if flow == "write_off" else "/api/stock-docs/returns"
        return await client.post(url, headers=K, json={"location_id": loc, "lines": [line]})
    if flow == "transfer":
        r = await client.post("/api/transfers", headers=H, json={
            "from_location_id": loc, "to_location_id": await _far(client, H), "lines": [line]})
        return await _step(client, H, r.json()["id"], "ready") if r.status_code == 201 else r
    down = flow == "adjust_down"
    return await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": -qty if down else qty, "movement_type": "adjust" if down else "writeoff", **x})


async def _raw(db, pid):
    db.expire_all()
    lv = (await db.execute(select(StockLevel.qty_available, StockLevel.qty_reserved).where(StockLevel.part_id == pid))).all()
    mv = (await db.execute(select(StockMovement.qty).where(StockMovement.part_id == pid))).scalars().all()
    assert all(float(a or 0) >= 0 and float(r or 0) >= 0 for a, r in lv), lv
    assert abs(sum(float(a or 0) for a, _ in lv) - sum(float(q) for q in mv)) < 1e-6
    return sum(float(a or 0) for a, _ in lv)


# 1/3 — odd picks ------------------------------------------------------------

@pytest.mark.parametrize("auto", (True, False))
@pytest.mark.parametrize("flow", FLOWS)
async def test_half_units_of_a_whole_unit_product(client, db, flow, auto):
    """1 piece sent as 0.5 from A1 and 0.5 from B1: a counted product must not end with 2.5 in a bin."""
    H, loc, a, b, pid = await _stocked(client)
    await _take(client, H, loc, pid, 1, flow, [{"bin_id": a, "qty": .5, "auto": auto}, {"bin_id": b, "qty": .5, "auto": auto}])
    db.expire_all()
    left = [float(q) for q in (await db.execute(select(StockLevel.qty_available).where(StockLevel.part_id == pid))).scalars()]
    assert all(q == int(q) for q in left), f"fractions of a piece in bins: {left}"


@pytest.mark.parametrize("flow", FLOWS)
@pytest.mark.parametrize("bad", (0, -1, 0.00001))
async def test_zero_negative_or_tiny_pick(client, db, flow, bad):
    H, loc, a, b, pid = await _stocked(client)
    for auto in (True, False):
        r = await _take(client, H, loc, pid, 1, flow, [{"bin_id": a, "qty": 1, "auto": auto}, {"bin_id": b, "qty": bad, "auto": auto}])
        assert r.status_code == 422, r.text
    await _in_step(client, db, H, pid, FULL)


@pytest.mark.parametrize("flow", FLOWS)
async def test_auto_picks_of_any_shape_never_block_or_miscount(client, db, flow):
    """Twice the same bin, more than the line, less than the line, unknown bin, empty id: 1 leaves each time."""
    H, loc, a, b, pid = await _stocked(client)
    await _receive(client, H, loc, pid, 3)
    other = (await _bin(client, H, await _far(client, H), "Z1"))["id"]
    shapes = ([{"bin_id": a, "qty": 1}] * 2, [{"bin_id": a, "qty": 9}], [{"bin_id": other, "qty": 1}],
              [{"bin_id": "nope", "qty": 1}], [{"bin_id": "", "qty": 1}], [{"bin_id": None, "qty": 1}], [])
    for i, s in enumerate(shapes, 1):
        r = await _take(client, H, loc, pid, 1, flow, [{**p, "auto": True} for p in s])
        assert r.status_code < 300, (s, r.text)
        assert await _raw(db, pid) == 10 - i, s


@pytest.mark.parametrize("flow", FLOWS)
async def test_chosen_wrong_bins_save_nothing(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    H2 = await _register(client, "Other")
    theirs = (await _bin(client, H2, await _loc(client, H2), "A1"))["id"]
    away = (await _bin(client, H, await _far(client, H), "Z1"))["id"]
    gone = (await _bin(client, H, loc, "G1"))["id"]
    assert (await client.delete(f"/api/bins/{gone}", headers=H)).status_code == 200
    for bins in ([{"bin_id": theirs, "qty": 2}], [{"bin_id": away, "qty": 2}], [{"bin_id": gone, "qty": 2}],
                 [{"bin_id": a, "qty": 1}], [{"bin_id": a, "qty": 3}], [{"bin_id": a, "qty": 1}, {"bin_id": theirs, "qty": 1}],
                 [{"bin_id": None, "qty": 2}]):
        r = await _take(client, H, loc, pid, 2, flow, bins)
        assert r.status_code in (404, 409, 422), (bins, r.status_code, r.text)
        await _in_step(client, db, H, pid, FULL)


@pytest.mark.parametrize("flow", FLOWS)
async def test_chosen_duplicates_add_up(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    r = await _take(client, H, loc, pid, 4, flow, [{"bin_id": a, "qty": 2}, {"bin_id": a, "qty": 2}])
    assert r.status_code == 409, r.text
    await _in_step(client, db, H, pid, FULL)
    r = await _take(client, H, loc, pid, 2, flow, [{"bin_id": a, "qty": 1}, {"bin_id": a, "qty": 1}])
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 4})


# several lines ----------------------------------------------------------------

@pytest.mark.parametrize("flow", ("till", "write_off", "supplier_return", "new_job", "transfer"))
async def test_second_line_short_rolls_the_first_back(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    p2 = (await _product(client, H))["id"]
    await _receive(client, H, loc, p2, 1, bin_id=a)
    await _receive(client, H, loc, p2, 1, bin_id=b)
    r = await _two(client, H, loc, flow, (pid, 1, [{"bin_id": a, "qty": 1}]), (p2, 2, [{"bin_id": a, "qty": 2}]))
    assert r.status_code == 409, r.text
    await _in_step(client, db, H, pid, FULL)
    await _in_step(client, db, H, p2, {"A1": 1, "B1": 1})
    for url in ("/api/sales", "/api/stock-docs/write-offs", "/api/stock-docs/returns", "/api/orders"):
        items = (await client.get(url, headers=H)).json()
        items = items if isinstance(items, list) else items.get("items", [])
        assert items == [], url


async def _two(client, H, loc, flow, *lines):
    if flow == "till":
        return await client.post("/api/sales", headers=H, json={"account_id": await _till(client, H), "lines": [
            {"kind": "product", "ref_id": p, "description": "x", "qty": q, "unit_price": 10, "bins": b} for p, q, b in lines]})
    if flow == "new_job":
        c = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()
        return await client.post("/api/orders", headers=H, json={"client_id": c["id"], "location_id": loc, "lines": [
            {"description": "x", "kind": "product", "line_type": "part", "ref_id": p, "qty": q, "unit_price": 1, "bins": b}
            for p, q, b in lines]})
    ls = [{"part_id": p, "qty": q, "bins": b} for p, q, b in lines]
    if flow == "transfer":
        r = await client.post("/api/transfers", headers=H, json={
            "from_location_id": loc, "to_location_id": await _far(client, H), "lines": ls})
        assert r.status_code == 201, r.text
        return await _step(client, H, r.json()["id"], "ready")
    url = "/api/stock-docs/write-offs" if flow == "write_off" else "/api/stock-docs/returns"
    return await client.post(url, headers=H, json={"location_id": loc, "lines": ls})


@pytest.mark.parametrize("flow", ("till", "write_off", "supplier_return", "new_job", "transfer"))
async def test_prefilled_line_does_not_starve_a_chosen_one(client, db, flow):
    """Line 1 prefilled 2 from A1, line 2 chosen 2 from A1; A1 has 3, the shop 7. The prefilled line
    could give way: the shop has enough and the person's own choice is available."""
    H, loc, a, b, pid = await _stocked(client)
    r = await _two(client, H, loc, flow, (pid, 2, [{"bin_id": a, "qty": 2, "auto": True}]), (pid, 2, [{"bin_id": a, "qty": 2}]))
    assert r.status_code < 300, r.text
    await _raw(db, pid)


# serialized -------------------------------------------------------------------

async def _phones(client):
    H, loc, a, b = await _shop(client)
    pid = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, pid, 2, bin_id=a, serials=SN[:2])
    await _receive(client, H, loc, pid, 3, bin_id=b, serials=SN[2:5])
    return H, loc, a, b, pid


@pytest.mark.parametrize("auto", (True, False))
async def test_serial_job_line_with_bins_and_undo(client, db, auto):
    H, loc, a, b, pid = await _phones(client)
    oid = await _order(client, H, loc)
    r = await _add_product_line(client, H, oid, pid, qty=2, bins=[
        {"bin_id": a, "qty": 1, "auto": auto}, {"bin_id": b, "qty": 1, "auto": auto}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 2})
    lid = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]["id"]
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code in (200, 204)
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 3})


async def test_named_serial_keeps_the_other_chosen_bin(client, db):
    """Serial in A1 named, and bins A1:1 + B1:1 chosen: the second unit must come from B1, not A1."""
    H, loc, a, b, pid = await _phones(client)
    r = await _add_product_line(client, H, await _order(client, H, loc), pid, qty=2, serial_number=SN[0],
                                bins=[{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 1}])
    if r.status_code < 300:
        await _in_step(client, db, H, pid, {"A1": 1, "B1": 2})
    else:
        await _in_step(client, db, H, pid, {"A1": 2, "B1": 3})


@pytest.mark.parametrize("flow", ("till", "write_off", "supplier_return", "adjust", "transfer"))
async def test_serial_product_without_a_serial_is_refused_even_with_bins(client, db, flow):
    H, loc, a, b, pid = await _phones(client)
    for auto in (True, False):
        r = await _take(client, H, loc, pid, 1, flow, [{"bin_id": a, "qty": 1, "auto": auto}])
        assert r.status_code == 422, r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 3})


# undo -------------------------------------------------------------------------

@pytest.mark.parametrize("auto", (True, False))
async def test_sale_return_part_then_other_bin_then_void(client, db, auto):
    H, loc, a, b, pid = await _stocked(client)
    till = await _till(client, H)
    sid = (await _sale(client, H, pid, 4, till=till, bins=[{"bin_id": a, "qty": 2, "auto": auto}, {"bin_id": b, "qty": 2, "auto": auto}])).json()["id"]
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 2})
    lid = await _sale_line(db, sid)
    r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [{"line_id": lid, "qty": 1, "bin_id": a}]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 2})
    r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [{"line_id": lid, "qty": 4, "bin_id": a}]})
    assert r.status_code >= 400
    r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [{"line_id": lid, "qty": 3}]})
    assert r.status_code == 201, r.text
    assert await _raw(db, pid) == 7


async def test_void_puts_back_exactly_and_once(client, db):
    H, loc, a, b, pid = await _stocked(client)
    sid = (await _sale(client, H, pid, 4, bins=[{"bin_id": a, "qty": 3, "auto": True}])).json()["id"]
    await _in_step(client, db, H, pid, {"B1": 3})
    r = await client.request("DELETE", f"/api/sales/{sid}", headers=H, json={"reason": "oops"}, params={"reason": "oops"})
    assert r.status_code == 200, r.text
    await _in_step(client, db, H, pid, FULL)
    await client.request("DELETE", f"/api/sales/{sid}", headers=H, json={"reason": "oops"}, params={"reason": "oops"})
    await _in_step(client, db, H, pid, FULL)


async def test_job_line_qty_edits_return_to_other_bin_then_delete(client, db):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    assert (await _add_product_line(client, H, oid, pid, 3, bins=[{"bin_id": a, "qty": 2}, {"bin_id": b, "qty": 1}])).status_code == 201
    r = await client.post("/api/returns", headers=H, json={"order_id": oid, "lines": [{"part_id": pid, "qty": 1, "bin_id": b}]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 4})
    lid = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]["id"]
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code in (200, 204)
    assert await _raw(db, pid) == 7
    await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)
    assert await _raw(db, pid) == 7


@pytest.mark.parametrize("way", ("job", "sale", "free"))
async def test_return_into_a_wrong_bin_saves_nothing(client, db, way):
    H, loc, a, b, pid = await _stocked(client)
    H2 = await _register(client, "Other")
    theirs = (await _bin(client, H2, await _loc(client, H2), "A1"))["id"]
    away = (await _bin(client, H, await _far(client, H), "Z1"))["id"]
    body, want = {}, dict(FULL)
    if way == "job":
        body["order_id"] = await _order(client, H, loc)
        assert (await _add_product_line(client, H, body["order_id"], pid, 1, bin_id=a)).status_code == 201
        want["A1"] = 2
    if way == "sale":
        body["sale_id"] = (await _sale(client, H, pid, 1, bins=[{"bin_id": a, "qty": 1}])).json()["id"]
        want["A1"] = 2
    for bad in (theirs, away, "nope"):
        r = await client.post("/api/returns", headers=H, json={**body, "lines": [{"part_id": pid, "qty": 1, "bin_id": bad}]})
        assert r.status_code in (404, 409), r.text
        await _in_step(client, db, H, pid, want)


async def test_write_off_two_lines_edit_then_revert(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await client.post("/api/stock-docs/write-offs", headers=H, json={"location_id": loc, "lines": [
        {"part_id": pid, "qty": 2, "bins": [{"bin_id": a, "qty": 1, "auto": True}, {"bin_id": b, "qty": 1, "auto": True}]},
        {"part_id": pid, "qty": 2, "bins": [{"bin_id": b, "qty": 2}]}]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 1})
    d = r.json()
    for q in (1, 3):
        x = await client.patch(f"/api/stock-docs/write-offs/{d['id']}/lines/{d['lines'][1]['id']}", headers=H, json={"qty": q})
        assert x.status_code == 200, x.text
        await _raw(db, pid)
    for _ in range(2):
        assert (await client.delete(f"/api/stock-docs/write-offs/{d['id']}", headers=H)).status_code == 200
        await _in_step(client, db, H, pid, FULL)


@pytest.mark.parametrize("auto", (True, False))
@pytest.mark.parametrize("at", ("ready", "in_transit", "received"))
async def test_transfer_cancel_at_each_stage(client, db, at, auto):
    H, loc, a, b, pid = await _stocked(client)
    tid = (await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": await _far(client, H),
        "lines": [{"part_id": pid, "qty": 4, "bins": [{"bin_id": a, "qty": 3, "auto": auto}, {"bin_id": b, "qty": 1, "auto": auto}]}]})).json()["id"]
    for s in ("ready", "in_transit", "received"):
        assert (await _step(client, H, tid, s)).status_code == 200
        if s == at:
            break
    assert (await _step(client, H, tid, "ready")).status_code >= 400       # repeating takes nothing more
    await _in_step(client, db, H, pid, {"B1": 3})
    r = await _step(client, H, tid, "canceled", return_location_id=loc)
    assert r.status_code == 200, r.text
    await _in_step(client, db, H, pid, FULL)


async def test_transfer_part_received_into_a_deleted_bin(client, db):
    H, loc, a, b, pid = await _stocked(client)
    far = await _far(client, H)
    d = (await _bin(client, H, far, "D1"))["id"]
    tid = (await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": far, "to_bin_id": d,
        "lines": [{"part_id": pid, "qty": 3, "bins": [{"bin_id": a, "qty": 3, "auto": True}]}]})).json()["id"]
    for s in ("ready", "in_transit"):
        assert (await _step(client, H, tid, s)).status_code == 200
    r = await client.post(f"/api/transfers/{tid}/receive", headers=H, json={"lines": [{"part_id": pid, "qty_received": 2}]})
    assert r.status_code == 200, r.text
    assert (await client.delete(f"/api/bins/{d}", headers=H)).status_code == 200
    assert (await _step(client, H, tid, "completed")).status_code == 200
    await _in_step(client, db, H, pid, {"B1": 4, None: 2})


async def test_transfer_draft_bin_deleted_before_packing(client, db):
    H, loc, a, b, pid = await _stocked(client)
    for auto in (True, False):      # a draft's bins can't be edited, so a deleted one gives way
        g = (await _bin(client, H, loc, f"G{auto}"))["id"]
        await _receive(client, H, loc, pid, 1, bin_id=g)
        tid = (await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": await _far(client, H),
            "lines": [{"part_id": pid, "qty": 1, "bins": [{"bin_id": g, "qty": 1, "auto": auto}]}]})).json()["id"]
        assert (await _take(client, H, loc, pid, 1, "write_off", [{"bin_id": g, "qty": 1}])).status_code == 201
        assert (await client.delete(f"/api/bins/{g}", headers=H)).status_code == 200
        assert (await _step(client, H, tid, "ready")).status_code == 200
    assert await _raw(db, pid) == 5      # 7 held, one left with each; two equal bins may go in either order


# 5 — holds and repeats ----------------------------------------------------------

@pytest.mark.parametrize("flow", ("till", "job", "new_job", "transfer", "write_off", "supplier_return", "adjust"))
@pytest.mark.parametrize("auto", (True, False, None))
async def test_stock_held_for_a_job(client, db, flow, auto):
    """6 of 7 held for a job; someone without the override asks for 2. auto None = no bins sent."""
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    r = await client.post("/api/inventory/reserve", headers=H, json={"part_id": pid, "location_id": loc, "qty": 6, "order_id": oid})
    assert r.status_code == 201, r.text
    from backend.tests.test_scoping_crm_chat import _scoped_login
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    T, _e, _r = await _scoped_login(client, db, org, email=f"h-{pid[:8]}@x.dev")
    r = await _take(client, T, loc, pid, 2, flow, None if auto is None else [{"bin_id": a, "qty": 2, "auto": auto}])
    if flow in ("till", "job", "new_job", "transfer"):
        assert r.status_code == 409, r.text
        await _in_step(client, db, H, pid, FULL)
    else:
        await _raw(db, pid)


@pytest.mark.parametrize("flow", ("till", "new_job", "write_off", "supplier_return"))
async def test_same_key_twice_takes_once(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    till, key = await _till(client, H), uuid.uuid4().hex
    c = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()["id"]
    pick = [{"bin_id": a, "qty": 2, "auto": True}]
    ln = {"kind": "product", "line_type": "part", "ref_id": pid, "description": "x", "qty": 2, "unit_price": 10, "bins": pick}
    url, body = {
        "till": ("/api/sales", {"account_id": till, "lines": [ln]}),
        "new_job": ("/api/orders", {"client_id": c, "location_id": loc, "lines": [ln]}),
        "write_off": ("/api/stock-docs/write-offs", {"location_id": loc, "lines": [{"part_id": pid, "qty": 2, "bins": pick}]}),
        "supplier_return": ("/api/stock-docs/returns", {"location_id": loc, "lines": [{"part_id": pid, "qty": 2, "bins": pick}]}),
    }[flow]
    K = {**H, "Idempotency-Key": key}
    first, again = await client.post(url, headers=K, json=body), await client.post(url, headers=K, json=body)
    assert first.status_code == 201 and again.json()["id"] == first.json()["id"], again.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 4})


async def test_refused_chosen_bin_frees_the_key(client, db):
    H, loc, a, b, pid = await _stocked(client)
    key = uuid.uuid4().hex
    assert (await _sale(client, H, pid, 4, key, bins=[{"bin_id": a, "qty": 4}])).status_code == 409
    r = await _sale(client, H, pid, 4, key, bins=[{"bin_id": b, "qty": 4}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 3})


# 3 — two warehouses at one address --------------------------------------------------

async def _two_warehouses(client):
    """W1 (default) with 1 in A1; a second warehouse at the same address with 5 in its bin X1."""
    H, loc, a, _b = await _shop(client)
    r = await client.post("/api/settings/warehouses", headers=H, json={"name": "Back room", "location_id": loc, "kind": "product"})
    assert r.status_code in (200, 201), r.text
    w2 = r.json()["id"]
    x = (await _bin(client, H, loc, "X1", warehouse_id=w2))["id"]
    pid = (await _product(client, H))["id"]
    await _receive(client, H, loc, pid, 1, bin_id=a)
    await _receive(client, H, loc, pid, 5, bin_id=x)
    ws = (await client.get("/api/settings/warehouses", headers=H)).json()
    ws = ws if isinstance(ws, list) else ws["items"]
    w1 = next(w["id"] for w in ws if w.get("location_id") == loc and w["id"] != w2 and w.get("kind", "product") == "product")
    return H, loc, w1, w2, a, x, pid


@pytest.mark.parametrize("kind", ("write-offs", "returns"))
async def test_document_of_one_warehouse_never_takes_another_warehouses_bin(client, db, kind):
    H, loc, w1, w2, a, x, pid = await _two_warehouses(client)
    send = lambda **ln: client.post(f"/api/stock-docs/{kind}", headers=H, json={   # noqa: E731
        "warehouse_id": w1, "lines": [{"part_id": pid, "qty": 3, **ln}]})
    r = await send()
    assert r.status_code == 409
    r = await send(bins=[{"bin_id": a, "qty": 3, "auto": True}])
    await _raw(db, pid)
    assert r.status_code == 409, "the warehouse holds 1, yet 3 left it: 2 came from the other warehouse's bin"
    await _in_step(client, db, H, pid, {"A1": 1, "X1": 5})


@pytest.mark.parametrize("flow", FLOWS)
async def test_person_limited_to_one_warehouse(client, db, flow):
    from backend.tests.test_scoping_crm_chat import _scoped_login
    H, loc, w1, w2, a, x, pid = await _two_warehouses(client)
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    T, _e, _r = await _scoped_login(client, db, org, email=f"q-{pid[:8]}@x.dev", warehouse_scope="selected", warehouse_ids=[w1])
    for bins in ([{"bin_id": x, "qty": 1}], [{"bin_id": x, "qty": 1, "auto": True}], [{"bin_id": a, "qty": 1, "auto": True}, {"bin_id": x, "qty": 1, "auto": True}]):
        await _take(client, T, loc, pid, sum(p["qty"] for p in bins), flow, bins)
        db.expire_all()
        left = (await db.execute(select(StockLevel.qty_available).where(StockLevel.part_id == pid, StockLevel.bin_id == x))).scalar_one()
        assert float(left) == 5


# 6 — the switch ---------------------------------------------------------------------

@pytest.mark.parametrize("flow", FLOWS)
async def test_switch_off_no_bins_sent_same_as_before(client, db, flow):
    """Runs on the commit before the PR too: loose first, then the fullest bin."""
    H, loc, a, b, pid = await _stocked(client)
    await _bins(client, H, False)
    await _receive(client, H, loc, pid, 1)
    r = await _take(client, H, loc, pid, 6, flow)
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"A1": 2})


@pytest.mark.parametrize("flow", ("job", "write_off", "supplier_return"))
async def test_switch_off_single_bin_id_spills_as_before(client, db, flow):
    """`bin_id` (which existed before the PR) with the switch off: it used to be "from here first"."""
    H, loc, a, b, pid = await _stocked(client)
    await _bins(client, H, False)
    r = await _take(client, H, loc, pid, 4, flow, bin_id=a)
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"B1": 3})


@pytest.mark.parametrize("flow", FLOWS)
async def test_switch_off_chosen_bins_from_a_stale_tab(client, db, flow):
    """The owner turned bins off; an open tab still sends a chosen, short bin. Nothing about bins should come back."""
    H, loc, a, b, pid = await _stocked(client)
    await _bins(client, H, True)
    await _bins(client, H, False)
    r = await _take(client, H, loc, pid, 4, flow, [{"bin_id": a, "qty": 4}])
    assert r.status_code < 300, r.text


async def test_adjust_up_with_bins_lands_in_them_or_is_refused(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": 2, "movement_type": "adjust", "bins": [{"bin_id": a, "qty": 2}]})
    if r.status_code < 300:
        await _in_step(client, db, H, pid, {"A1": 5, "B1": 4})


async def test_transfer_empty_to_bin(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": await _far(client, H),
                                                            "to_bin_id": "", "lines": [{"part_id": pid, "qty": 1, "to_bin_id": ""}]})
    assert r.status_code == 201, r.text
    assert (await db.execute(select(StockTransferLine.to_bin_id))).scalars().all()[-1] is None


async def test_scan_onto_a_line_with_chosen_bins(client, db):
    H, loc, a, b, pid = await _stocked(client)
    await client.put(f"/api/inventory/parts/{pid}", headers=H, json={"name": "P", "sku": "QA1-S"})
    tid = (await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": await _far(client, H),
        "lines": [{"part_id": pid, "qty": 2, "bins": [{"bin_id": a, "qty": 2}]}]})).json()["id"]
    assert (await client.post(f"/api/transfers/{tid}/scan", headers=H, json={"code": "QA1-S"})).status_code == 200
    assert (await _step(client, H, tid, "ready")).status_code == 200
    left = {i["bin"]: i["available"] for i in (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]}
    assert left["A1"] <= 1, f"the 2 chosen from A1 should still leave A1: {left}"


async def test_job_same_product_twice_merges_with_bins(client, db):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    for bins in ([{"bin_id": a, "qty": 1, "auto": True}], [{"bin_id": b, "qty": 1}]):
        assert (await _add_product_line(client, H, oid, pid, 1, bins=bins)).status_code == 201
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 3})
    r = await _add_product_line(client, H, oid, pid, 3, bins=[{"bin_id": a, "qty": 3}])
    assert r.status_code == 409
    await _in_step(client, db, H, pid, {"A1": 2, "B1": 3})
    assert sum(x["qty"] for x in (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"]) == 2


@pytest.mark.parametrize("flow", ("till", "job", "new_job"))
async def test_override_takes_held_stock_and_void_restores_the_hold(client, db, flow):
    """The owner may take held units: with a prefilled bin the stock and the hold both move, never below zero."""
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    await client.post("/api/inventory/reserve", headers=H, json={"part_id": pid, "location_id": loc, "qty": 6, "order_id": oid})
    r = await _take(client, H, loc, pid, 4, flow, [{"bin_id": a, "qty": 4, "auto": True}])
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"B1": 3})
    held = (await db.execute(select(StockLevel.qty_reserved).where(StockLevel.part_id == pid))).scalars().all()
    assert sum(map(float, held)) == 3


@pytest.mark.parametrize("auto", (True, False))
async def test_job_wants_more_than_the_shop_has(client, db, auto):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    r = await _add_product_line(client, H, oid, pid, 9, bins=[{"bin_id": a, "qty": 3, "auto": auto}, {"bin_id": b, "qty": 4, "auto": auto}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {})
    ln = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]
    assert ln["pending_stock"] == 2
    assert (await client.delete(f"/api/orders/{oid}/lines/{ln['id']}", headers=H)).status_code in (200, 204)
    await _in_step(client, db, H, pid, FULL)


async def test_serial_job_half_from_each_bin(client, db):
    H, loc, a, b, pid = await _phones(client)
    r = await _add_product_line(client, H, await _order(client, H, loc), pid, qty=1, bins=[{"bin_id": a, "qty": .5}, {"bin_id": b, "qty": .5}])
    if r.status_code < 300:
        await _in_step(client, db, H, pid, {"A1": 2, "B1": 2})


# 8 — the rest of the rules --------------------------------------------------------

@pytest.mark.parametrize("bins", (None, True))
async def test_the_till_sells_whole_pieces_only(client, db, bins):
    H, loc, a, b, pid = await _stocked(client)
    r = await _sale(client, H, pid, 1.5, **({"bins": [{"bin_id": a, "qty": 1.5}]} if bins else {}))
    assert r.status_code == 422 and "whole" in r.text
    await _in_step(client, db, H, pid, FULL)


@pytest.mark.parametrize("flow", ("job", "write_off", "supplier_return"))
async def test_with_bins_on_a_single_short_bin_id_is_refused(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    assert (await _take(client, H, loc, pid, 5, flow, bin_id=a)).status_code == 409
    await _in_step(client, db, H, pid, FULL)


@pytest.mark.parametrize("kind", ("write-offs", "returns"))
async def test_a_warehouse_refuses_a_chosen_bin_of_another_and_uses_its_own(client, db, kind):
    H, loc, w1, w2, a, x, pid = await _two_warehouses(client)
    send = lambda w, qty, **ln: client.post(f"/api/stock-docs/{kind}", headers=H, json={   # noqa: E731
        "warehouse_id": w, "lines": [{"part_id": pid, "qty": qty, **ln}]})
    r = await send(w1, 1, bins=[{"bin_id": x, "qty": 1}])
    assert r.status_code == 409 and "another warehouse" in r.text
    assert (await send(w2, 2)).status_code == 201
    await _in_step(client, db, H, pid, {"A1": 1, "X1": 3})
    rows = (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]
    assert {i["bin"]: i["bin_warehouse_id"] for i in rows}["X1"] == w2 and all(i["whole"] for i in rows)


async def test_a_draft_whose_chosen_bin_ran_short_can_be_sent_from_another(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": await _far(client, H),
        "lines": [{"part_id": pid, "qty": 2, "bins": [{"bin_id": a, "qty": 2}]}]})
    tid = r.json()["id"]
    assert (await _take(client, H, loc, pid, 3, "write_off", [{"bin_id": a, "qty": 3}])).status_code == 201
    line = (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]["id"]
    ready = lambda qty=2, ln=line, bin_id=b: _step(client, H, tid, "ready", lines=[   # noqa: E731
        {"line_id": ln, "bins": [{"bin_id": bin_id, "qty": qty}]}])
    assert (await _step(client, H, tid, "ready")).status_code == 409
    assert (await ready(qty=1)).status_code == 422
    assert (await ready(ln="nope")).status_code == 404
    assert (await ready(bin_id=a)).status_code == 409
    got = (await client.get(f"/api/transfers/{tid}", headers=H)).json()
    assert got["status"] == "draft" and [x["bin"] for x in got["lines"][0]["bins"]] == ["A1"]
    r = await ready()
    assert r.status_code == 200, r.text
    await _in_step(client, db, H, pid, {"B1": 2})
    assert [x["bin"] for x in (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]["bins"]] == ["B1"]


async def test_a_sale_says_when_some_of_it_came_from_outside_a_bin(client):
    H, loc, a, b, pid = await _stocked(client)
    await _receive(client, H, loc, pid, 1)
    sold = lambda *bins: _sale(client, H, pid, len(bins), bins=[{"bin_id": x, "qty": 1} for x in bins])   # noqa: E731
    for bins, want in (((a, None), (["A1"], True)), ((a, b), (["A1", "B1"], False))):
        sale = (await sold(*bins)).json()["id"]
        line = (await client.get(f"/api/sales/{sale}", headers=H)).json()["lines"][0]
        assert (sorted(line["sold_from"]), line["sold_loose"]) == want


async def test_a_transfer_line_can_go_back_to_the_default_bin_on_receipt(client, db):
    H, loc, a, b, pid = await _stocked(client)
    far = await _far(client, H)
    await _bin(client, H, far, "D1", is_default=True)
    z = (await _bin(client, H, far, "Z1"))["id"]
    tid = (await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": far,
        "to_bin_id": z, "lines": [{"part_id": pid, "qty": 1}]})).json()["id"]
    for step in ("ready", "in_transit"):
        assert (await _step(client, H, tid, step)).status_code == 200
    line = (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]
    assert line["to_bin"] == "Z1"
    r = await client.post(f"/api/transfers/{tid}/receive", headers=H, json={
        "lines": [{"line_id": line["id"], "qty_received": 1, "to_bin_id": ""}]})
    assert r.status_code == 200, r.text
    assert (await _step(client, H, tid, "completed")).status_code == 200
    rows = (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]
    assert [i["bin"] for i in rows if i["location_id"] == far and i["available"]] == ["D1"]


async def test_a_returned_part_no_longer_shows_on_the_job_line(client):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    assert (await _add_product_line(client, H, oid, pid, 2, bins=[
        {"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 1}])).status_code == 201
    bins = lambda o: o.json()["lines"][0]["bins"]   # noqa: E731
    assert bins(await client.get(f"/api/orders/{oid}", headers=H)) == ["A1", "B1"]
    r = await client.post("/api/returns", headers=H, json={"order_id": oid, "lines": [
        {"part_id": pid, "qty": 1, "bin_id": a}]})
    assert r.status_code in (200, 201), r.text
    assert bins(await client.get(f"/api/orders/{oid}", headers=H)) == ["B1"]


async def test_with_bins_off_no_answer_names_a_bin(client):
    H, loc, a, b, pid = await _stocked(client)
    await client.put(f"/api/inventory/parts/{pid}", headers=H, json={"name": "P", "sku": "OFF-1"})
    sale = (await _sale(client, H, pid, 1, bins=[{"bin_id": a, "qty": 1}])).json()["id"]
    far = await _far(client, H)
    z = (await _bin(client, H, far, "Z1"))["id"]
    body = {"from_location_id": loc, "to_location_id": far, "to_bin_id": z,
            "lines": [{"part_id": pid, "qty": 1, "bins": [{"bin_id": a, "qty": 1}]}]}
    tid = (await client.post("/api/transfers", headers=H, json=body)).json()["id"]
    await _bins(client, H, False)
    assert (await client.get("/api/sales/lookup", params={"code": "OFF-1"}, headers=H)).json()["items"][0]["bins"] == []
    assert (await client.get(f"/api/sales/{sale}", headers=H)).json()["lines"][0]["sold_from"] == []
    line = (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]
    assert (line["bins"], line["to_bin_id"], line["to_bin"]) == ([], None, None)
    body["to_bin_id"] = "gone"      # from a tab left open: ignored, not refused
    assert (await client.post("/api/transfers", headers=H, json=body)).status_code == 201


async def test_rows_are_locked_in_a_fixed_order():
    from backend.services import stock_locks, stock_rows
    seen = []

    class Db:
        info = {stock_locks._HELD: {"p": None}}      # the product itself comes first (test_stock_lock_order)

        async def execute(self, q):
            seen.append(str(q))
            raise RuntimeError

    with pytest.raises(RuntimeError):
        await stock_rows.rows(Db(), "p", "l", lock=True)
    assert "ORDER BY stock_levels.id" in seen[0]


# Second retest: bins sent with "ready", whole pieces, stock coming in, and lock order.

async def _up(client, H, loc, pid, qty, **kw):
    return await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": qty, "movement_type": "adjust", **kw})


async def _left(client, H, pid):
    out = {}
    for i in (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]:
        if i["available"]:
            out[i["bin"]] = out.get(i["bin"], 0) + i["available"]
    return out


async def _draft(client, H, loc, *lines, far=None):
    r = await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": far or await _far(client, H),
                                                            "lines": list(lines)})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    return tid, (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"]


async def _saved(db, tid):
    db.expire_all()
    from backend.models import StockTransfer
    st = (await db.execute(select(StockTransfer.status).where(StockTransfer.id == tid))).scalar_one()
    ls = (await db.execute(select(StockTransferLine.id, StockTransferLine.qty, StockTransferLine.bins, StockTransferLine.serial_ids)
                           .where(StockTransferLine.transfer_id == tid).order_by(StockTransferLine.id))).all()
    return st, [tuple(x) for x in ls]


@pytest.mark.parametrize("flow", FLOWS)
@pytest.mark.parametrize("on", (True, False))
async def test_fraction_line_of_a_piece_product(client, db, flow, on):
    """1.5 pieces, no bins / auto / chosen: never a fraction left in a bin."""
    H, loc, a, b, pid = await _stocked(client)
    await _bins(client, H, on)
    got = {}
    for name, bins in (("none", None), ("auto", [{"bin_id": a, "qty": 1.5, "auto": True}]), ("one", [{"bin_id": a, "qty": 1.5}]),
                       ("two", [{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": .5}])):
        got[name] = (await _take(client, H, loc, pid, 1.5, flow, bins)).status_code
    assert set(got.values()) == {422}, got
    await _in_step(client, db, H, pid, FULL)


async def test_adjust_up_total_must_match(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await _up(client, H, loc, pid, 2, bins=[{"bin_id": a, "qty": 5}])
    assert r.status_code == 422, f"asked for 5 in A1 but qty 2: {r.status_code}, now {await _left(client, H, pid)}"


async def test_adjust_up_two_bins_refused_and_back_down(client, db):
    H, loc, a, b, pid = await _stocked(client)
    assert (await _up(client, H, loc, pid, 2, bins=[{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 1}])).status_code == 422
    await _in_step(client, db, H, pid, FULL)
    assert (await _up(client, H, loc, pid, 2, bins=[{"bin_id": a, "qty": 2}])).status_code == 200
    await _in_step(client, db, H, pid, {"A1": 5, "B1": 4})
    assert (await _up(client, H, loc, pid, -2, bins=[{"bin_id": a, "qty": 2}])).status_code == 200
    await _in_step(client, db, H, pid, FULL)


async def test_adjust_up_into_no_bin(client, db):
    """A person says "in no bin" while the warehouse has a default bin."""
    H, loc, a, b = await _shop(client, default="A1")
    pid = (await _product(client, H))["id"]
    assert (await _up(client, H, loc, pid, 2, unit_cost=0, bins=[{"bin_id": None, "qty": 2}])).status_code == 200
    await _in_step(client, db, H, pid, {None: 2})


@pytest.mark.parametrize("way", ("till", "job", "adjust"))
async def test_switch_off_stale_bin_for_stock_coming_in(client, db, way):
    """Off = ignored: a tab still naming a bin deleted since must not block the goods coming back."""
    H, loc, a, b, pid = await _stocked(client)
    g = (await _bin(client, H, loc, "G1"))["id"]
    assert (await client.delete(f"/api/bins/{g}", headers=H)).status_code == 200
    await _bins(client, H, False)
    if way == "till":
        till = await _till(client, H)
        sid = (await _sale(client, H, pid, 1, till=till)).json()["id"]
        r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={"account_id": till, "lines": [
            {"line_id": await _sale_line(db, sid), "qty": 1, "bin_id": g}]})
    elif way == "job":
        oid = await _order(client, H, loc)
        await _add_product_line(client, H, oid, pid, 1)
        r = await client.post("/api/returns", headers=H, json={"order_id": oid, "lines": [{"part_id": pid, "qty": 1, "bin_id": g}]})
    else:
        r = await _up(client, H, loc, pid, 1, bin_id=g)
    assert r.status_code < 300, r.text


@pg
@pytest.mark.parametrize("on", (True, False))
@pytest.mark.parametrize("free,locked", (("till", "job"), ("write_off", "job"), ("adjust", "job"), ("till", "transfer"),
                                         ("write_off", "till_bins"), ("adjust", "till_bins"), ("till", "write_off_bins")))
async def test_pg_unlocked_draw_meets_a_locking_one(client, db, monkeypatch, free, locked, on):
    """`free` sends no bins and spans both bins (updates the fuller one first, no lock taken before);
    `locked` locks every row of the product in id order. The second starts inside the first's gap."""
    from sqlalchemy.ext.asyncio import AsyncSession
    H, loc, a, b = await _shop(client)
    await _bins(client, H, on)
    real, gate = AsyncSession.execute, {}

    async def execute(self, q, *x, **k):
        t = str(q) if not isinstance(q, str) else q
        if gate and "FROM stock_levels" in t and "FOR UPDATE" in t[-60:]:
            try:
                await asyncio.wait_for(gate["go"].wait(), 3)
            except asyncio.TimeoutError:
                pass
        res = await real(self, q, *x, **k)
        if gate and t.startswith("UPDATE stock_levels") and not gate["go"].is_set():
            gate["go"].set()
            await asyncio.sleep(.25)
        return res
    monkeypatch.setattr(AsyncSession, "execute", execute)
    codes = []
    for i in range(4):
        pid = (await _product(client, H))["id"]
        big, small = (a, b) if i % 2 else (b, a)
        await _receive(client, H, loc, pid, 4, bin_id=small)
        await _receive(client, H, loc, pid, 5, bin_id=big)
        bins = [{"bin_id": a, "qty": 1}, {"bin_id": b, "qty": 1}]
        flow = locked.replace("_bins", "")
        gate["go"] = asyncio.Event()
        rs = await asyncio.wait_for(asyncio.gather(_take(client, H, loc, pid, 6, free),
                                                   _take(client, H, loc, pid, 2, flow, bins if locked.endswith("_bins") else None)), 90)
        gate.clear()
        codes.append(tuple(r.status_code for r in rs))
    assert max(max(c) for c in codes) < 500, codes


BAD = ("other_shop", "other_location", "deleted", "unknown", "mixed_other_shop", "short", "total_low", "total_high", "half", "twice_same_bin", "loose_none")


@pytest.mark.parametrize("bad", BAD)
async def test_ready_with_wrong_bins_changes_nothing(client, db, bad):
    H, loc, a, b, pid = await _stocked(client)
    _H2, _l, theirs, _b, _p = await _stocked(client)
    far = await _far(client, H)
    away, gone = (await _bin(client, H, far, "Z1"))["id"], (await _bin(client, H, loc, "G1"))["id"]
    await client.delete(f"/api/bins/{gone}", headers=H)
    tid, ls = await _draft(client, H, loc, {"part_id": pid, "qty": 2, "bins": [{"bin_id": a, "qty": 2}]}, far=far)
    assert (await _take(client, H, loc, pid, 2, "write_off", [{"bin_id": a, "qty": 2}])).status_code == 201
    assert (await _step(client, H, tid, "ready")).status_code == 409
    before = await _saved(db, tid)
    bins = {"other_shop": [(theirs, 2)], "other_location": [(away, 2)], "deleted": [(gone, 2)], "unknown": [("nope", 2)],
            "mixed_other_shop": [(b, 1), (theirs, 1)], "short": [(a, 2)], "total_low": [(b, 1)], "total_high": [(b, 3)],
            "half": [(a, .5), (b, 1.5)], "twice_same_bin": [(a, 1), (a, 1)], "loose_none": [(None, 2)]}[bad]
    r = await _step(client, H, tid, "ready", lines=[{"line_id": ls[0]["id"], "bins": [{"bin_id": x, "qty": q} for x, q in bins]}])
    left = await _left(client, H, pid)
    assert r.status_code in (404, 409, 422), f"{r.status_code}, stock now {left}"
    assert left == {"A1": 1, "B1": 4} and await _saved(db, tid) == before


async def test_changing_a_quantity_keeps_whole_pieces(client, db):
    H, loc, a, b, pid = await _stocked(client)
    oid = await _order(client, H, loc)
    await _add_product_line(client, H, oid, pid, 1)
    lid = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]["id"]
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 1.5})).status_code == 422
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 2})).status_code == 200
    assert await _raw(db, pid) == 5


async def test_old_half_pieces_can_still_be_put_right(client, db):
    """1.5 of what is now a whole-piece product, saved earlier: returned, voided, removed or set to a whole number."""
    from sqlalchemy import update

    from backend.models import Part
    H, loc, a, b = await _shop(client)
    till = await _till(client, H)

    async def saved(flow):
        pid = (await _product(client, H, uom="m"))["id"]
        await _receive(client, H, loc, pid, 9, bin_id=a)
        r = await _take(client, H, loc, pid, 1.5, flow, **({"till": till} if flow == "till" else {}))
        assert r.status_code < 300, r.text
        await db.execute(update(Part).where(Part.id == pid).values(uom="pcs"))
        await db.commit()
        return pid, r.json()
    for how in ("till", "walk_in", "void"):
        pid, sale = await saved("till")
        sid = sale["id"]
        if how == "till":
            r = await client.post(f"/api/sales/{sid}/returns", headers=H, json={
                "account_id": till, "lines": [{"line_id": await _sale_line(db, sid), "qty": 1.5}]})
        elif how == "walk_in":
            half = await client.post("/api/returns", headers=H, json={"sale_id": sid, "lines": [{"part_id": pid, "qty": .5}]})
            assert half.status_code == 422
            r = await client.post("/api/returns", headers=H, json={"sale_id": sid, "lines": [{"part_id": pid, "qty": 1.5}]})
        else:
            r = await client.request("DELETE", f"/api/sales/{sid}", headers=H, json={"reason": "x"}, params={"reason": "x"})
        assert r.status_code < 300, (how, r.text)
        assert await _raw(db, pid) == 9, how
    for how in ("fix", "remove"):
        pid, _r = await saved("new_job")
        jobs = (await client.get("/api/orders", headers=H)).json()
        oid = next(o["id"] for o in (jobs.get("items") or jobs.get("orders")))
        lid = next(x["id"] for x in (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"] if x["ref_id"] == pid)
        url = f"/api/orders/{oid}/lines/{lid}"
        r = await (client.patch(url, headers=H, json={"qty": 2}) if how == "fix" else client.delete(url, headers=H))
        assert r.status_code < 300, (how, r.text)
        assert await _raw(db, pid) == (7 if how == "fix" else 9)
        pid, doc = await saved("write_off")
        url = f"/api/stock-docs/write-offs/{doc['id']}"
        if how == "fix":
            docs = (await client.get("/api/stock-docs/write-offs", headers=H)).json()
            ln = next(d for d in (docs.get("items") or docs) if d["id"] == doc["id"])["lines"][0]["id"]
            r = await client.patch(f"{url}/lines/{ln}", headers=H, json={"qty": 2})
        else:
            r = await client.delete(url, headers=H)
        assert r.status_code < 300, (how, r.text)
        assert await _raw(db, pid) == (7 if how == "fix" else 9)
    pid, doc = await saved("supplier_return")
    assert (await client.delete(f"/api/stock-docs/returns/{doc['id']}", headers=H)).status_code < 300
    assert await _raw(db, pid) == 9


async def test_half_an_hour_of_labour_and_half_a_metre_are_fine(client, db):
    H, loc, a, b = await _shop(client)
    oid = await _order(client, H, loc)
    r = await client.post(f"/api/orders/{oid}/lines", headers=H, json={
        "description": "Labour", "kind": "service", "line_type": "labour", "qty": 1.5, "unit_price": 10})
    assert r.status_code == 201, r.text
    lid = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]["id"]
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 2.25})).status_code == 200


async def test_a_job_line_says_when_some_of_it_came_from_outside_a_bin(client):
    H, loc, a, b, pid = await _stocked(client)
    await _receive(client, H, loc, pid, 1)
    oid = await _order(client, H, loc)
    await _add_product_line(client, H, oid, pid, 2, bins=[{"bin_id": a, "qty": 1}, {"bin_id": None, "qty": 1}])
    assert (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"][0]["bins"] == ["A1", "outside a bin"]


@pg
@pytest.mark.parametrize("flow", ("till", "write_off", "job"))
@pytest.mark.parametrize("shape", ("other_bin_on", "other_bin_off", "no_bins"))
async def test_pg_stock_leaves_while_more_of_it_arrives(client, monkeypatch, shape, flow):
    """1 piece leaves the fullest bin while 2 arrive in another one (or in no bin): neither may answer
    500. A pause after each stock write and row lock makes the two overlap."""
    from sqlalchemy.ext.asyncio import AsyncSession
    real = AsyncSession.execute

    async def execute(self, q, *x, **k):
        res = await real(self, q, *x, **k)
        t = str(q)
        if t.startswith("UPDATE stock_levels") or "FOR UPDATE" in t[-60:] or "FOR NO KEY UPDATE" in t[-60:]:
            await asyncio.sleep(.02)
        return res
    H, loc, a, b = await _shop(client)
    till, codes = await _till(client, H), []
    monkeypatch.setattr(AsyncSession, "execute", execute)
    for i in range(6):
        pid = (await _product(client, H))["id"]
        await _bins(client, H, True)
        if shape == "no_bins":
            await _receive(client, H, loc, pid, 25)
        else:
            await _receive(client, H, loc, pid, 5, bin_id=a)
            await _receive(client, H, loc, pid, 20, bin_id=b)
        await _bins(client, H, shape == "other_bin_on")
        out = _take(client, H, loc, pid, 1, flow, **({"till": till} if flow == "till" else {}))
        come = client.post("/api/inventory/postings", headers=H, json={"location_id": loc, "lines": [
            {"part_id": pid, "qty": 2, "purchase_price": 7, **({} if shape == "no_bins" else {"bin_id": a})}]})
        rs = await asyncio.wait_for(asyncio.gather(*((out, come) if i % 2 else (come, out))), 60)
        codes += [r.status_code for r in rs]
        left = (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]
        assert sum(x["available"] for x in left) == 26, codes
    assert max(codes) < 300, codes


@pg
async def test_pg_merging_products_waits_for_a_line_being_saved(client, db):
    """A movement for the old product that isn't committed yet still ends up on the kept one."""
    H, loc, a, b = await _shop(client)
    keep, old = (await _product(client, H))["id"], (await _product(client, H))["id"]
    db.add(StockMovement(part_id=old, location_id=loc, movement_type="adjust", qty=0, ref_type="late"))
    await db.flush()
    merge = asyncio.create_task(client.post("/api/inventory/parts/merge", headers=H, json={"target_id": keep, "source_ids": [old]}))
    done, _wait = await asyncio.wait({merge}, timeout=1)
    assert not done
    await db.commit()
    r = await asyncio.wait_for(merge, 30)
    assert r.status_code == 200, r.text
    assert (await db.execute(select(StockMovement.part_id).where(StockMovement.ref_type == "late"))).scalar_one() == keep
