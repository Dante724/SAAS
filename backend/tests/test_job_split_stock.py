"""Splitting an item into its own job: each job then owns exactly the units, returns and costs of its
own lines (services/job_split), so whatever is done to either one next puts back what it holds."""
import asyncio
import random

import pytest
from sqlalchemy import func, select

from backend.models import (
    ClientReturn,
    ClientReturnLine,
    NumberSequence,
    Order,
    OrderLine,
    POLine,
    SerialEvent,
    SerializedItem,
    StockItemBatch,
    StockLevel,
    StockMovement,
    StockReservation,
)
from backend.services import job_returns
from backend.services.revenue import job_figures
from backend.tests import kit_helpers as K
from backend.tests import secfix_c_helpers as C
from backend.tests.test_multi_asset_jobs import _on
from backend.tests.test_untracked_products import _empty, _line, _part, _receive, _set, _supplier, pg_only

pytestmark = pytest.mark.asyncio


async def _setup(client, *items, stock=0, estimate=False, track=True):
    """A shop with one product and a job with these items: (headers, location, product, job, {name: item id})."""
    H, _org, loc = await C.shop(client)
    assert (await client.put("/api/staff/company", json={"industry_template": "tools"}, headers=H)).status_code == 200
    await _on(client, H)
    pid = await _part(client, H, track=track)
    if stock:
        await _receive(client, H, pid, loc, stock)
    r = await client.post("/api/orders", headers=H, json={"location_id": loc, "complaint": "x", "is_estimate": estimate})
    oid = r.json()["id"]
    return H, loc, pid, oid, {n: await _item(client, H, oid, n) for n in items or ("drill", "saw")}


async def _item(client, H, oid, name):
    r = await client.post(f"/api/orders/{oid}/items", headers=H, json={"label": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _add(client, H, oid, pid, qty, item, name="Screws", **extra):
    r = await client.post(f"/api/orders/{oid}/lines", headers=H, json={
        **_line(pid, qty), "cost_price": 4, "description": name, "order_item_id": item, **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()["line_id"]


async def _qty(client, H, oid, lid, n):
    r = await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": n})
    assert r.status_code == 200, r.text


async def _remove(client, H, oid, lid):
    r = await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)
    assert r.status_code == 200, r.text


async def _back(client, H, oid, pid, qty, restock=True, serials=None):
    return (await client.post("/api/returns", headers=H, json={"order_id": oid, "lines": [
        {"part_id": pid, "qty": qty, "restock": restock, "serials": serials}]})).status_code


async def _split(client, H, oid, item):
    r = await client.post(f"/api/orders/{oid}/items/{item}/split", headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _step(client, H, oid, what):
    r = await client.post(f"/api/orders/{oid}/{what}", headers=H, json={"reason": "x"})
    assert r.status_code == 200, r.text


async def _out(db, oid, pid):
    """(counted, never counted) units of the job that can still come back."""
    db.expire_all()
    return await job_returns.still_held(db, oid, pid), await job_returns.uncounted_held(db, oid, pid)


async def _cost(db, *oids):
    db.expire_all()
    f = await job_figures(db, list(oids))
    return [f[o]["parts_cost"] for o in oids]


async def _layers(db, pid):
    return float((await db.execute(select(func.coalesce(func.sum(StockItemBatch.qty_remaining), 0))
                                   .where(StockItemBatch.part_id == pid))).scalar())


async def _history(db, pid):
    """The product's history by day, type and place, whoever it is for."""
    db.expire_all()
    out: dict = {}
    for m in (await db.execute(select(StockMovement).where(StockMovement.part_id == pid))).scalars():
        k = (m.created_at, m.movement_type, m.location_id, m.bin_id, m.ref_type, m.created_by_id)
        out[k] = out.get(k, 0) + float(m.qty)
    return out


# ── the item's units go with it ──────────────────────────────────────────────
@pytest.mark.parametrize("returned", [0, 1])
async def test_a_split_off_line_gives_back_all_it_took(client, db, returned):
    H, loc, pid, oid, it = await _setup(client, stock=10)
    lid = await _add(client, H, oid, pid, 5, it["saw"])
    new = await _split(client, H, oid, it["saw"])
    assert await _out(db, oid, pid) == (0, 0) and await _out(db, new, pid) == (5, 0)
    assert await _back(client, H, oid, pid, 1) == 409           # the old job has none of them
    if returned:
        assert await _back(client, H, new, pid, 1) == 201
    await _qty(client, H, new, lid, 4)
    await _remove(client, H, new, lid)
    assert await C.on_hand(db, pid, loc) == 10 == await _layers(db, pid)


async def test_the_records_change_jobs_and_keep_their_dates(client, db):
    H, loc, pid, oid, it = await _setup(client, stock=10)
    await _add(client, H, oid, pid, 2, it["drill"], "one")
    lid = await _add(client, H, oid, pid, 5, it["saw"], "two")
    await _qty(client, H, oid, lid, 3)
    assert await _back(client, H, oid, pid, 3) == 201
    before, had = await _history(db, pid), await _cost(db, oid)
    new = await _split(client, H, oid, it["saw"])
    assert await _history(db, pid) == before
    assert had == [8] and await _cost(db, oid, new) == [0, 8]
    # the old job's line accounts for two of the three that came back, the new one's for the third
    rets = (await db.execute(select(ClientReturn.order_id, ClientReturnLine.qty, ClientReturn.created_at).join(
        ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id))).all()
    assert {(o, float(q)) for o, q, _at in rets} == {(oid, 2), (new, 1)} and len({at for *_x, at in rets}) == 1
    shown = (await client.get("/api/returns", headers=H)).json()["items"]
    assert sorted((r["order_id"], [x["qty"] for x in r["lines"]]) for r in shown) == sorted([(oid, [2]), (new, [1])])


@pytest.mark.parametrize("last", ["archive", "remove"])
@pytest.mark.parametrize("returned", range(6))
async def test_the_same_product_on_both_jobs(client, db, returned, last):
    H, loc, pid, oid, it = await _setup(client, stock=10)
    keeps = await _add(client, H, oid, pid, 2, it["drill"], "one")
    goes = await _add(client, H, oid, pid, 3, it["saw"], "two")
    if returned:
        assert await _back(client, H, oid, pid, returned) == 201
    new = await _split(client, H, oid, it["saw"])
    stays_out = max(2 - returned, 0)
    assert await _out(db, oid, pid) == (stays_out, 0) and await _out(db, new, pid) == (5 - returned - stays_out, 0)
    assert sum(await _cost(db, oid, new)) == 4 * (5 - returned)
    for job, line in ((oid, keeps), (new, goes)):
        out, had = (await _out(db, job, pid))[0], await C.on_hand(db, pid, loc)
        assert await _back(client, H, job, pid, out + 1) == 409
        if last == "remove":
            await _remove(client, H, job, line)
        else:
            await _step(client, H, job, "archive")
        assert await C.on_hand(db, pid, loc) == had + out == await _layers(db, pid)
    assert await C.on_hand(db, pid, loc) == 10
    if last == "archive":
        for job, took in ((oid, 2), (new, 3)):
            await _step(client, H, job, "restore")
            line = (await db.execute(select(OrderLine).where(OrderLine.order_id == job))).scalar_one()
            assert (await client.post(f"/api/orders/{job}/lines/{line.id}/receive-stock", headers=H)).status_code == 200
            assert await _out(db, job, pid) == (took, 0)
        assert await C.on_hand(db, pid, loc) == 5 == await _layers(db, pid)


async def test_a_return_of_several_products_is_divided(client, db):
    H, loc, pid, oid, it = await _setup(client, stock=10)
    other = await _part(client, H, track=True)
    await _receive(client, H, other, loc, 10)
    await _add(client, H, oid, other, 2, it["drill"], "stays")
    lid = await _add(client, H, oid, pid, 4, it["saw"], "goes")
    r = await client.post("/api/returns", headers=H, json={"order_id": oid, "reason": "wrong size", "lines": [
        {"part_id": pid, "qty": 1}, {"part_id": pid, "qty": 1, "restock": False}, {"part_id": other, "qty": 1}]})
    assert r.status_code == 201, r.text
    new = await _split(client, H, oid, it["saw"])
    assert await _out(db, new, pid) == (2, 0) and await _out(db, oid, other) == (1, 0)
    assert await _cost(db, oid, new) == [4, 12]         # the scrapped one still cost the job
    assert set((await db.execute(select(ClientReturn.reason))).scalars()) == {"wrong size"}
    await _remove(client, H, new, lid)
    assert await C.on_hand(db, pid, loc) == 9 and await C.on_hand(db, other, loc) == 9


async def test_a_split_off_job_is_split_again(client, db):
    """An item split off a job that was itself split off, and one whose lines were removed before."""
    H, loc, pid, oid, it = await _setup(client, "a", "b", "c", stock=12)
    lines = {n: await _add(client, H, oid, pid, k, it[n], n) for n, k in (("a", 1), ("b", 2), ("c", 3))}
    mid = await _split(client, H, oid, it["b"])
    extra = await _item(client, H, mid, "d")
    lines["d"] = await _add(client, H, mid, pid, 4, extra, "d")
    end = await _split(client, H, mid, extra)
    await _remove(client, H, oid, lines["a"])
    last = await _split(client, H, oid, it["c"])
    assert [(await _out(db, o, pid))[0] for o in (oid, mid, end, last)] == [0, 2, 4, 3]
    for o, n in ((mid, "b"), (end, "d"), (last, "c")):
        await _remove(client, H, o, lines[n])
    assert await C.on_hand(db, pid, loc) == 12 == await _layers(db, pid)


async def test_a_split_off_job_is_dropped_and_taken_up_again(client, db):
    H, loc, pid, oid, it = await _setup(client, stock=4)
    lid = await _add(client, H, oid, pid, 6, it["saw"])
    new = await _split(client, H, oid, it["saw"])
    opened = (await client.get(f"/api/orders/{new}", headers=H)).json()["status"]
    for status in (await C.status_key(client, H, "dropped"), opened):
        r = await client.patch(f"/api/orders/{new}/status", headers=H, json={"status": status, "reason": "x", "note": "x"})
        assert r.status_code == 200, r.text
        assert await _out(db, oid, pid) == (0, 0) and await _out(db, new, pid) == (4, 0)
        assert await _cost(db, oid, new) == [0, 24 if status == opened else 16]
    assert await C.on_hand(db, pid, loc) == 0
    await _remove(client, H, new, lid)
    assert await C.on_hand(db, pid, loc) == 4 == await _layers(db, pid)


# ── serial numbers and bins ──────────────────────────────────────────────────
async def _serialized(client, H, pid, loc, *serials):
    assert (await client.post(f"/api/catalog/products/{pid}/serialize", headers=H)).status_code == 200
    r = await client.post("/api/inventory/postings", headers=H, json={"location_id": loc, "lines": [
        {"part_id": pid, "qty": len(serials), "purchase_price": 4, "serials": list(serials)}]})
    assert r.status_code == 201, r.text


async def _where(db, pid):
    db.expire_all()
    return dict((await db.execute(select(SerializedItem.serial_number, SerializedItem.order_id)
                                  .where(SerializedItem.part_id == pid))).all())


@pytest.mark.parametrize("returned", [None, "A", "B"])
@pytest.mark.parametrize("first", ["drill", "saw"])
async def test_each_job_keeps_its_own_serial_units(client, db, first, returned):
    H, loc, pid, oid, it = await _setup(client)
    await _serialized(client, H, pid, loc, "A", "B", "C")
    lines = {}
    for name in (first, "saw" if first == "drill" else "drill"):
        lines[name] = await _add(client, H, oid, pid, 1, it[name], name, serial_number={"drill": "A", "saw": "B"}[name])
    if returned:
        assert await _back(client, H, oid, pid, 1, serials=[returned]) == 201
    new = await _split(client, H, oid, it["saw"])
    want = {"A": oid, "B": new, "C": None}
    if returned:
        want[returned] = None
    assert await _where(db, pid) == want
    assert (await _out(db, oid, pid))[0] == (returned != "A") and (await _out(db, new, pid))[0] == (returned != "B")
    numbers = dict((await db.execute(select(Order.id, Order.order_number))).all())
    used = (await db.execute(select(SerializedItem.serial_number, SerialEvent.ref_id, SerialEvent.label).join(
        SerialEvent, SerialEvent.item_id == SerializedItem.id).where(SerialEvent.kind == "used"))).all()
    assert sorted(used) == [("A", oid, f"Used on {numbers[oid]}"), ("B", new, f"Used on {numbers[new]}")]
    if returned != "B":
        assert await _back(client, H, oid, pid, 1, serials=["B"]) == 409
    await _remove(client, H, new, lines["saw"])
    assert await _where(db, pid) == {**want, "B": None} and await C.on_hand(db, pid, loc) == 2 + (returned == "A")
    await _step(client, H, oid, "archive")
    assert set((await _where(db, pid)).values()) == {None} and await C.on_hand(db, pid, loc) == 3


async def test_a_returned_unit_used_again_for_the_other_item(client, db):
    H, loc, pid, oid, it = await _setup(client)
    await _serialized(client, H, pid, loc, "A", "B")
    await _add(client, H, oid, pid, 1, it["saw"], "two", serial_number="A")
    assert await _back(client, H, oid, pid, 1, serials=["A"]) == 201
    await _add(client, H, oid, pid, 1, it["drill"], "one", serial_number="A")
    new = await _split(client, H, oid, it["saw"])
    assert await _where(db, pid) == {"A": oid, "B": None}
    assert await _out(db, oid, pid) == (1, 0) and await _out(db, new, pid) == (0, 0)


async def _two_bins(client, H, pid, loc):
    """Bins A and B with five units of the product each."""
    assert (await client.put("/api/staff/inventory-settings", json={"enable_bins": True}, headers=H)).status_code == 200
    bins = [(await client.post("/api/bins", json={"location_id": loc, "name": n}, headers=H)).json()["id"] for n in "AB"]
    for b in bins:
        r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
            "location_id": loc, "qty": 5, "movement_type": "receive", "unit_cost": 4, "bin_id": b})
        assert r.status_code == 200, r.text
    return bins


async def _in_bins(db, pid, bins):
    db.expire_all()
    have = dict((await db.execute(select(StockLevel.bin_id, StockLevel.qty_available).where(StockLevel.part_id == pid))).all())
    return [float(have[b]) for b in bins]


async def test_units_go_back_to_the_bins_they_left(client, db):
    H, loc, pid, oid, it = await _setup(client)
    bins = await _two_bins(client, H, pid, loc)
    keeps = await _add(client, H, oid, pid, 2, it["drill"], "one", bin_id=bins[1])
    goes = await _add(client, H, oid, pid, 3, it["saw"], "two", bin_id=bins[0])
    new = await _split(client, H, oid, it["saw"])
    assert await _in_bins(db, pid, bins) == [2, 3]
    await _remove(client, H, oid, keeps)
    assert await _in_bins(db, pid, bins) == [2, 5]
    await _qty(client, H, new, goes, 1)
    assert await _in_bins(db, pid, bins) == [4, 5]


async def test_a_replacement_from_another_bin_goes_back_there(client, db):
    H, loc, pid, oid, it = await _setup(client)
    bins = await _two_bins(client, H, pid, loc)
    lid = await _add(client, H, oid, pid, 2, it["saw"], bin_id=bins[0])
    assert await _back(client, H, oid, pid, 2) == 201
    await _qty(client, H, oid, lid, 1)
    assert await _add(client, H, oid, pid, 1, it["saw"], bin_id=bins[1]) == lid
    assert await _in_bins(db, pid, bins) == [5, 4]
    new = await _split(client, H, oid, it["saw"])
    await _remove(client, H, new, lid)
    assert await _in_bins(db, pid, bins) == [5, 5]


async def test_a_return_that_stays_leaves_each_job_its_own_bins(client, db):
    """The new item's unit came back but its return stays with the old job: the bins still add up."""
    H, loc, pid, oid, it = await _setup(client)
    bins = await _two_bins(client, H, pid, loc)
    keeps = await _add(client, H, oid, pid, 2, it["drill"], "one", bin_id=bins[0])
    goes = await _add(client, H, oid, pid, 2, it["saw"], "two", bin_id=bins[1])
    assert await _back(client, H, oid, pid, 1) == 201
    assert await _in_bins(db, pid, bins) == [3, 4]
    new = await _split(client, H, oid, it["saw"])
    await _remove(client, H, oid, keeps)
    await _remove(client, H, new, goes)
    assert await _in_bins(db, pid, bins) == [5, 5]


@pytest.mark.parametrize("how", ["raised", "restored"])
async def test_a_replacement_unit_goes_with_its_item(client, db, how):
    """A unit taken after another one came back is the one with the customer, so it is the item's."""
    H, loc, pid, oid, it = await _setup(client)
    await _serialized(client, H, pid, loc, "A", "B", "C")
    n = 2 if how == "raised" else 1
    lid = await _add(client, H, oid, pid, n, it["saw"])
    on = [s for s, o in (await _where(db, pid)).items() if o]
    assert await _back(client, H, oid, pid, n, serials=on) == 201
    if how == "raised":
        await _qty(client, H, oid, lid, 1)
        await _qty(client, H, oid, lid, 2)
    else:
        await _step(client, H, oid, "archive")
        await _step(client, H, oid, "restore")
        r = await client.post(f"/api/orders/{oid}/lines/{lid}/receive-stock", headers=H, json={})
        assert r.status_code == 200, r.text
    has = [s for s, o in (await _where(db, pid)).items() if o]
    assert len(has) == 1
    new = await _split(client, H, oid, it["saw"])
    assert (await _where(db, pid))[has[0]] == new
    assert await _out(db, oid, pid) == (0, 0) and await _out(db, new, pid) == (1, 0)
    await _remove(client, H, new, lid)
    assert set((await _where(db, pid)).values()) == {None} and await C.on_hand(db, pid, loc) == 3


# ── never counted units ──────────────────────────────────────────────────────
@pytest.mark.parametrize("returned", range(6))
async def test_an_untracked_product_on_both_jobs(client, db, returned):
    H, loc, pid, oid, it = await _setup(client, track=False)
    await _add(client, H, oid, pid, 2, it["drill"], "one")
    await _add(client, H, oid, pid, 3, it["saw"], "two")
    if returned:
        assert await _back(client, H, oid, pid, returned) == 201
    new = await _split(client, H, oid, it["saw"])
    stays_out = max(2 - returned, 0)
    assert await _out(db, oid, pid) == (0, stays_out) and await _out(db, new, pid) == (0, 5 - returned - stays_out)
    assert sum(await _cost(db, oid, new)) == 4 * (5 - returned)
    for job in (oid, new):
        out = (await _out(db, job, pid))[1]
        assert await _back(client, H, job, pid, out + 1) == 409
        assert not out or await _back(client, H, job, pid, out) == 201
    assert not await _history(db, pid) and await C.on_hand(db, pid, loc) == 0


@pytest.mark.parametrize("off_again", [False, True])
async def test_a_product_switched_on_between(client, db, off_again):
    H, loc, pid, oid, it = await _setup(client, track=False)
    lid = await _add(client, H, oid, pid, 2, it["saw"])
    await _set(client, H, pid, True)
    await _receive(client, H, pid, loc, 3)
    assert await _add(client, H, oid, pid, 3, it["saw"]) == lid       # two never counted, three counted
    if off_again:
        await _set(client, H, pid, False)
    new = await _split(client, H, oid, it["saw"])
    assert await _out(db, oid, pid) == (0, 0) and await _out(db, new, pid) == (3, 2)
    await _qty(client, H, new, lid, 4)
    await _qty(client, H, new, lid, 1)
    assert sum(await _out(db, new, pid)) == 1
    await _remove(client, H, new, lid)
    assert await C.on_hand(db, pid, loc) == (0 if off_again else 3)


# ── what the job still waits for ─────────────────────────────────────────────
async def _held(db, model, owner, qty):
    db.expire_all()
    return {o: float(q) for o, q in (await db.execute(select(owner, func.sum(qty)).group_by(owner))).all()}


async def test_holds_and_goods_on_order_follow_what_each_job_waits_for(client, db):
    H, loc, pid, oid, it = await _setup(client)
    await _add(client, H, oid, pid, 2, it["drill"], "one")
    goes = await _add(client, H, oid, pid, 5, it["saw"], "two")
    await _receive(client, H, pid, loc, 3)
    assert (await client.post(f"/api/orders/{oid}/reserve-stock", headers=H, json={})).status_code == 201
    sid = await _supplier(client, H)
    po = (await client.post(f"/api/orders/{oid}/create-po", headers=H, json={"supplier_id": sid, "auto_send": True})).json()
    assert po["po_id"], po
    new = await _split(client, H, oid, it["saw"])
    assert await _held(db, StockReservation, StockReservation.order_id, StockReservation.qty) == {oid: 2, new: 1}
    assert await _held(db, POLine, POLine.reserved_order_id, POLine.qty_ordered) == {new: 4}
    r = await client.post(f"/api/inventory/po/{po['po_id']}/receive", headers=H, json={"lines": []})
    assert r.status_code == 200, r.text
    assert await _out(db, new, pid) == (4, 0) and await _out(db, oid, pid) == (0, 0)
    assert (await client.post(f"/api/orders/{new}/lines/{goes}/receive-stock", headers=H)).status_code == 200
    assert await _out(db, new, pid) == (5, 0) and await C.on_hand(db, pid, loc) == 2
    assert await _held(db, StockReservation, StockReservation.order_id, StockReservation.qty) == {oid: 2, new: 0}


async def test_goods_on_order_for_both_jobs_become_a_line_each(client, db):
    H, loc, pid, oid, it = await _setup(client)
    await _add(client, H, oid, pid, 2, it["drill"], "one")
    await _add(client, H, oid, pid, 3, it["saw"], "two")
    sid = await _supplier(client, H)
    r = await client.post("/api/inventory/po", headers=H, json={"supplier_id": sid, "location_id": loc, "lines": [
        {"part_id": pid, "qty_ordered": 5, "unit_cost": 4}]})
    po = r.json()["id"]
    ln = (await db.execute(select(POLine).where(POLine.po_id == po))).scalar_one()
    ln.reserved_order_id = oid
    await db.commit()
    new = await _split(client, H, oid, it["saw"])
    assert await _held(db, POLine, POLine.reserved_order_id, POLine.qty_ordered) == {oid: 2, new: 3}
    # neither job needs to order any of it again
    for job in (oid, new):
        r = await client.post(f"/api/orders/{job}/create-po", headers=H, json={"supplier_id": sid})
        assert r.status_code == 400, r.text


async def test_estimates_and_kits(client, db):
    H, loc, pid, est, it = await _setup(client, stock=10, estimate=True)
    kit = await K.kit(client, H, [{"ref_type": "product", "ref_id": pid, "qty": 2}])
    await K.add_kit(client, H, est, kit["id"], 2, order_item_id=it["saw"])
    before = await _history(db, pid)
    new = await _split(client, H, est, it["saw"])
    assert await _history(db, pid) == before and await _back(client, H, est, pid, 1) == 409
    assert (await client.post(f"/api/orders/{new}/convert", headers=H, json={})).status_code == 200
    assert await _out(db, new, pid) == (4, 0)

    oid = (await client.post("/api/orders", headers=H, json={"location_id": loc, "complaint": "x"})).json()["id"]
    await _item(client, H, oid, "one")
    two = await _item(client, H, oid, "two")
    group = (await K.add_kit(client, H, oid, kit["id"], 1, order_item_id=two))["bundle_group_id"]
    job = await _split(client, H, oid, two)
    assert await _out(db, oid, pid) == (0, 0) and await _out(db, job, pid) == (2, 0) and await C.on_hand(db, pid, loc) == 4
    assert (await client.delete(f"/api/orders/{job}/kits/{group}", headers=H)).status_code == 200
    assert await C.on_hand(db, pid, loc) == 6


async def test_a_job_split_before_its_records_went_along(client, db):
    """Its movements are still the first job's: splitting it again goes by the lines, as before."""
    H, loc, pid, oid, it = await _setup(client, stock=10)
    await _add(client, H, oid, pid, 3, it["saw"], "two")
    mid = await _split(client, H, oid, it["saw"])
    for m in (await db.execute(select(StockMovement).where(StockMovement.ref_id == mid))).scalars():
        m.ref_id = oid
    await db.commit()
    extra = await _item(client, H, mid, "extra")
    line = (await db.execute(select(OrderLine).where(OrderLine.order_id == mid))).scalar_one()
    line.order_item_id = extra
    await db.commit()
    end = await _split(client, H, mid, extra)
    assert await _out(db, mid, pid) == (0, 0) and await _out(db, end, pid) == (3, 0)
    await _remove(client, H, end, line.id)
    assert await C.on_hand(db, pid, loc) == 10


# ── two people at once ───────────────────────────────────────────────────────
@pg_only
@pytest.mark.parametrize("other", ["qty", "remove", "split", "receive", "return"])
async def test_a_split_beside_another_change(client, db, other):
    """Both requests are held at the same row, then let go together: whichever comes first, every unit
    is on one job or on the shelf."""
    H, loc, pid, oid, it = await _setup(client, stock=10)
    await _add(client, H, oid, pid, 2, it["drill"], "one")
    lid = await _add(client, H, oid, pid, 12 if other == "receive" else 5, it["saw"], "two")
    sid = await _supplier(client, H)
    po = (await client.post(f"/api/orders/{oid}/create-po", headers=H, json={"supplier_id": sid, "auto_send": True})
          ).json().get("po_id") if other == "receive" else None
    saw = f"/api/orders/{oid}/items/{it['saw']}/split"
    await db.commit()
    await db.execute(select(Order.id).where(Order.id == oid).with_for_update(key_share=True))
    if po:
        await db.execute(select(POLine.id).where(POLine.po_id == po).with_for_update())
    calls = [asyncio.create_task(client.post(saw, headers=H)), asyncio.create_task({
        "qty": lambda: client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 1}),
        "remove": lambda: client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H),
        "split": lambda: client.post(saw, headers=H),
        "receive": lambda: client.post(f"/api/inventory/po/{po}/receive", headers=H, json={"lines": []}),
        "return": lambda: client.post("/api/returns", headers=H, json={
            "order_id": oid, "lines": [{"part_id": pid, "qty": 6}]}),
    }[other]())]
    await asyncio.sleep(0.7)
    assert not any(c.done() for c in calls)
    await db.rollback()
    one, two = await asyncio.wait_for(asyncio.gather(*calls), 30)
    codes = {one.status_code, two.status_code}
    assert 201 in codes and codes <= {200, 201, 404, 409, 422}, (one.text, two.text)
    db.expire_all()
    jobs = (await db.execute(select(Order.id))).scalars().all()
    assert len(jobs) == 2
    came = 14 if other == "receive" else 10
    out = sum([(await _out(db, o, pid))[0] for o in jobs])
    assert await C.on_hand(db, pid, loc) + out == came == await _layers(db, pid) + out
    for o in jobs:
        lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == o))).scalars().all()
        assert (await _out(db, o, pid))[0] <= sum(float(ln.qty) - float(ln.pending_stock or 0) for ln in lines)
        for ln in lines:
            await _remove(client, H, o, ln.id)
    assert await C.on_hand(db, pid, loc) == came


@pg_only
async def test_a_split_beside_a_new_job(client, db):
    """Both need the next job number and the same stock row, in the same order: neither waits for ever."""
    H, loc, pid, oid, it = await _setup(client)
    await _add(client, H, oid, pid, 3, it["saw"])
    await _receive(client, H, pid, loc, 20)
    r = await client.post(f"/api/orders/{oid}/reserve-stock", headers=H, json={})
    assert r.status_code == 201, r.text
    await db.commit()
    await db.execute(select(NumberSequence.id).where(NumberSequence.doc_type == "order").with_for_update())
    calls = []
    for url, body in (("/api/orders", {"location_id": loc, "complaint": "n", "lines": [_line(pid, 1)]}),
                      (f"/api/orders/{oid}/items/{it['saw']}/split", {})):
        calls.append(asyncio.create_task(client.post(url, headers=H, json=body)))
        await asyncio.sleep(0.7)
    assert not any(c.done() for c in calls)
    await db.rollback()
    done = await asyncio.wait_for(asyncio.gather(*calls), 30)
    assert [r.status_code for r in done] == [201, 201], [r.text for r in done]
    assert await C.on_hand(db, pid, loc) == 19


# ── any order of changes ─────────────────────────────────────────────────────
class _Job:
    """One job by itself: units out with the customer, counted and never counted; per line [qty,
    waiting, never counted, returned before an archive] and its item; its returns, newest last."""

    def __init__(self, lines=None, out=0, loose=0, returns=()):
        self.lines, self.item, self.out, self.loose = lines or {}, {}, out, loose
        self.returns, self.archived = list(returns), False

    def took(self, lids=None):
        return sum(q - w - u for lid, (q, w, u, _r) in self.lines.items() if lids is None or lid in lids)

    def cost(self):
        return max(0, 4 * (sum(q for q, *_ in self.lines.values()) - sum(c + n for c, n, shelf in self.returns if shelf)))

    def split(self, item):
        """The rule: what came back stays as far as the lines that stay account for it."""
        go = {lid for lid, i in self.item.items() if i == item}
        keep = set(self.lines) - go
        back = max(self.took() - self.out - max(self.took(keep), 0), 0)
        never = {side: sum(self.lines[x][2] for x in lids) for side, lids in (("go", go), ("keep", keep))}
        loose_back = max(never["go"] + never["keep"] - self.loose - never["keep"], 0)
        new = _Job({x: self.lines.pop(x) for x in go}, loose=never["go"] - loose_back)
        new.item = {x: self.item.pop(x) for x in go}
        new.out = new.took() - back
        self.out, self.loose = self.out - new.out, self.loose - new.loose
        stay = []
        for c, n, shelf in reversed(self.returns):
            a, b = min(c, back), min(n, loose_back)
            back, loose_back = back - a, loose_back - b
            if a or b:
                new.returns.insert(0, (a, b, shelf))
            stay.insert(0, (c - a, n - b, shelf))
        self.returns = stay
        return new


class _Shop:
    def __init__(self):
        self.on, self.shelf = True, 0

    def take(self, job, lid, n):
        q, w, u, r = job.lines.get(lid, (0, 0, 0, 0))
        got = min(n, self.shelf) if self.on else 0
        self.shelf, job.out = self.shelf - got, job.out + got
        job.loose += 0 if self.on else n
        job.lines[lid] = (q + n, w + n - got, u, r) if self.on else (q + n, w, u + n, r)

    def give(self, job, n):
        job.out -= n
        self.shelf += n if self.on else 0

    def less(self, job, lid, n):
        q, w, u, r = job.lines[lid]
        waiting = min(n, w)
        left = n - waiting
        mine = min(left, u, job.loose)
        counted = min(left - mine, q - w - u, job.out)
        left -= mine + counted
        others = min(left, job.loose - mine)
        job.loose -= mine + others
        self.give(job, counted + min(left - others, job.out - counted))
        job.lines[lid] = (q - n, w - waiting, u - mine - min(left, u - mine), min(r, w - waiting))

    def back(self, job, n, restock):
        counted = min(n, job.out)
        job.out -= counted
        self.shelf += counted if self.on and restock else 0
        job.loose -= n - counted
        job.returns.append((counted, n - counted, restock))

    def archive(self, job):
        gone = job.took() - job.out
        for lid in sorted(job.lines):
            q, w, u, r = job.lines[lid]
            k = min(gone, q - w - u)
            gone -= k
            job.lines[lid] = (q, q - u, u, r + k)
        self.give(job, job.out)
        job.archived = True

    def restore(self, job):
        job.archived = False
        if not self.on:
            job.loose += sum(w - r for _q, w, _u, r in job.lines.values())
            job.lines = {lid: (q, 0, u + w, 0) for lid, (q, w, u, _r) in job.lines.items()}


async def _agree(client, db, H, loc, pid, shop, jobs, trail):
    assert await C.on_hand(db, pid, loc) == shop.shelf == await _layers(db, pid), trail
    moved = (await db.execute(select(func.coalesce(func.sum(StockMovement.qty), 0)).where(StockMovement.part_id == pid))).scalar()
    assert float(moved) == shop.shelf, trail
    costs = await _cost(db, *jobs)
    for (oid, job), cost in zip(jobs.items(), costs):
        lines = {ln.id: (float(ln.qty), float(ln.pending_stock or 0), (ln.stock_draws or {}).get("untracked", 0),
                         (ln.stock_draws or {}).get("waiting_back", 0))
                 for ln in (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars()}
        assert lines == job.lines, trail
        assert await _out(db, oid, pid) == (job.out, job.loose), (oid, trail)
        assert cost == job.cost(), (oid, trail)
        if not job.archived:
            assert await _back(client, H, oid, pid, job.out + job.loose + 1) == 409, trail


@pytest.mark.parametrize("seed", [0, 1, 3, 5, 6, 7])
async def test_any_order_of_changes_keeps_both_jobs_right(client, db, seed):
    rnd = random.Random(seed)
    H, loc, pid, first, it = await _setup(client, "a", "b", "c")
    shop, jobs, items, trail = _Shop(), {first: _Job()}, {first: list(it.values())}, []
    await _receive(client, H, pid, loc, 12)
    shop.shelf = 12
    for _ in range(45):
        oid = rnd.choice(list(jobs))
        job, n = jobs[oid], rnd.randint(1, 4)
        can = ["receive"] * shop.on + ["switch"] * (1 + seed % 2)
        if job.archived:
            can += ["restore"] * 4
        else:
            can += (["add"] * 5 + ["archive"] + (["edit"] * 3 + ["remove"]) * bool(job.lines)
                    + ["back"] * (4 * (job.out + job.loose > 0)) + ["split"] * (3 * (len(items[oid]) > 1 and bool(job.lines))))
        what = rnd.choice(can)
        trail.append((what, n, list(jobs).index(oid)))
        if what == "switch":
            if shop.on and shop.shelf:
                await _empty(client, H, pid, loc, shop.shelf)
                shop.shelf = 0
            waits = shop.on and any(w for j in jobs.values() if not j.archived for _q, w, _u, _r in j.lines.values())
            r = await client.put(f"/api/catalog/products/{pid}", headers=H, json={"name": "S", "track_inventory": not shop.on})
            assert r.status_code == (409 if waits else 200), (r.text, trail)
            shop.on = shop.on if waits else not shop.on
        elif what == "receive":
            assert (await _receive(client, H, pid, loc, n)).status_code == 200, trail
            shop.shelf += n
        elif what == "add":
            item = rnd.choice(items[oid])
            lid = await _add(client, H, oid, pid, n, item, item[:8] + rnd.choice("xy"))
            shop.take(job, lid, n)
            job.item[lid] = item
        elif what == "remove":
            lid = rnd.choice(sorted(job.lines))
            await _remove(client, H, oid, lid)
            shop.less(job, lid, job.lines[lid][0])
            del job.lines[lid], job.item[lid]
        elif what == "edit":
            lid = rnd.choice(sorted(job.lines))
            was = job.lines[lid][0]
            await _qty(client, H, oid, lid, n)
            if n > was:
                shop.take(job, lid, n - was)
            elif n < was:
                shop.less(job, lid, was - n)
        elif what == "back":
            n, restock = min(n, job.out + job.loose), rnd.random() < 0.8
            assert await _back(client, H, oid, pid, n, restock) == 201, trail
            shop.back(job, n, restock)
        elif what == "split":
            item = rnd.choice(sorted(set(job.item.values()))) if len(set(job.item.values())) else items[oid][0]
            new = await _split(client, H, oid, item)
            jobs[new], items[new] = job.split(item), [item, await _item(client, H, new, "more")]
            items[oid].remove(item)
        else:
            await _step(client, H, oid, what)
            getattr(shop, what)(job)
        await _agree(client, db, H, loc, pid, shop, jobs, trail)
    assert any(what == "split" for what, *_ in trail)
