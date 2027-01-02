"""Bins and serial units stay in step (found comparing Teckli bins with Orderry, 2026-12-27).

For every flow that moves stock, the quantity in each bin must equal the in-stock serial units whose
passport names that bin, and the movements must say which bin changed. Each test moves real stock
through the API and ends in `_in_step`.
"""
import uuid

import pytest
from sqlalchemy import select, update

from backend.models import Part, SerializedItem, StockLevel, StockMovement, StorageBin
from backend.services import reconcile
from backend.tests.test_inventory_bins_passport_stocktake import (
    SN,
    _add_product_line,
    _bin,
    _by_bin,
    _loc,
    _order,
    _product,
    _receive,
    _register,
    _start,
    _stock,
    _units,
)


async def _in_step(client, db, H, pid, want: dict):
    """Stock per bin == `want` == in-stock units per bin == movements per bin, and the sweep agrees."""
    qty: dict = {}
    for i in (await _stock(client, H, pid))["items"]:
        if i["available"]:
            qty[i["bin"]] = qty.get(i["bin"], 0) + i["available"]
    assert qty == want, f"stock per bin {qty}, wanted {want}"
    db.expire_all()
    names = dict((await db.execute(select(StorageBin.id, StorageBin.name))).all())
    if (await db.execute(select(Part.serialized).where(Part.id == pid))).scalar_one():
        units: dict = {}
        for (b,) in (await db.execute(select(SerializedItem.bin_id).where(
                SerializedItem.part_id == pid, SerializedItem.status == "in_stock"))).all():
            units[names.get(b)] = units.get(names.get(b), 0) + 1
        assert units == want, f"units per bin {units}, wanted {want}"
    moved: dict = {}
    for b, q in (await db.execute(select(StockMovement.bin_id, StockMovement.qty).where(
            StockMovement.part_id == pid))).all():
        moved[names.get(b)] = moved.get(names.get(b), 0) + float(q)
    assert {b: q for b, q in moved.items() if abs(q) > 1e-6} == want, f"movements per bin {moved}, wanted {want}"
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def _shop(client, *, default=None):
    """A shop that uses bins, with A1 and B1 (`default` names the default one)."""
    H = await _register(client)
    r = await client.put("/api/staff/inventory-settings", json={"enable_bins": True}, headers=H)
    assert r.status_code == 200, r.text
    loc = await _loc(client, H)
    a = await _bin(client, H, loc, "A1", is_default=default == "A1")
    b = await _bin(client, H, loc, "B1", is_default=default == "B1")
    return H, loc, a["id"], b["id"]


async def _status(client, H, pid):
    return {u["serial_number"]: u["status"] for u in await _units(client, H, pid)}


async def _uid(client, H, pid, sn):
    return next(u["id"] for u in await _units(client, H, pid) if u["serial_number"] == sn)


async def _scan(client, H, st, *codes, **kw):
    for c in codes:
        r = await client.post(f"/api/stocktake/{st}/scan", json={"code": c, **kw}, headers=H)
        assert r.status_code == 200, r.text


async def _post(client, H, st, **kw):
    r = await client.post(f"/api/stocktake/{st}/post", json=kw, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def _till(client, H):
    return (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=H)).json()["id"]


async def _sell(client, H, pid, qty, till=None, serials=None):
    line = {"kind": "product", "ref_id": pid, "description": "x", "qty": qty, "unit_price": 10}
    if serials:
        line["serials"] = serials
    r = await client.post("/api/sales", headers=H, json={"lines": [line], **({"account_id": till} if till else {})})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _sale_line(db, sale_id):
    from backend.models import SaleLine
    return (await db.execute(select(SaleLine.id).where(SaleLine.sale_id == sale_id))).scalar_one()


async def _return_sale(client, db, H, sale_id, till, qty, serials=None):
    r = await client.post(f"/api/sales/{sale_id}/returns", headers=H, json={
        "reason": "x", "account_id": till, "lines": [{"line_id": await _sale_line(db, sale_id), "qty": qty,
                                                      **({"serials": serials} if serials else {})}]})
    assert r.status_code in (200, 201), r.text


async def _drop_bin(db, bin_id):
    """The bin is retired while its stock is out (deleting an empty bin is allowed)."""
    await db.execute(update(StorageBin).where(StorageBin.id == bin_id).values(active=False))
    await db.commit()


# ── 1. A plain count has no bin information ──────────────────────────────────

async def test_plain_count_keeps_units_in_their_bin(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    st = await _start(client, H, loc)
    await _scan(client, H, st, *SN[:2])
    assert (await _post(client, H, st))["adjustments"] == 0
    await _in_step(client, db, H, p, {"A1": 2})
    uid = await _uid(client, H, p, SN[0])
    hist = (await client.get(f"/api/serials/{uid}", headers=H)).json()["history"]
    assert [h["kind"] for h in hist] == ["received", "counted"]


async def test_plain_count_shortage_comes_out_of_the_missing_units_bin(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await _receive(client, H, loc, p, 2, bin_id=b, serials=SN[1:3])
    st = await _start(client, H, loc)
    await _scan(client, H, st, SN[1], SN[2])       # the one in A1 is missing; B1 holds more
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"B1": 2})
    assert await _status(client, H, p) == {SN[0]: "written_off", SN[1]: "in_stock", SN[2]: "in_stock"}


@pytest.mark.parametrize("gone", ("sold", "written_off"))
async def test_plain_count_finds_a_unit_the_books_had_gone(client, db, gone):
    H, loc, a, _b = await _shop(client, default="A1")
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    if gone == "sold":
        await _sell(client, H, p, 1, serials=[SN[0]])
    else:
        r = await client.post("/api/stock-docs/write-offs", headers=H, json={"location_id": loc, "lines": [
            {"part_id": p, "qty": 1, "serialized_item_id": await _uid(client, H, p, SN[0])}]})
        assert r.status_code == 201, r.text
    st = await _start(client, H, loc)
    await _scan(client, H, st, *SN[:2])
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"A1": 2})
    assert set((await _status(client, H, p)).values()) == {"in_stock"}


async def test_plain_count_one_found_and_one_missing_with_no_variance(client, db):
    """Two in the books, two counted, but one of them is a sold unit: it is back, the other is gone."""
    H, loc, a, b = await _shop(client, default="A1")
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await _receive(client, H, loc, p, 2, bin_id=b, serials=SN[1:3])
    await _sell(client, H, p, 1, serials=[SN[0]])
    st = await _start(client, H, loc)
    await _scan(client, H, st, SN[0], SN[1])
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"A1": 1, "B1": 1})
    assert await _status(client, H, p) == {SN[0]: "in_stock", SN[1]: "in_stock", SN[2]: "written_off"}


async def test_plain_count_two_found_and_one_missing(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 3, bin_id=a, serials=SN[:3])
    await _sell(client, H, p, 2, serials=SN[:2])
    st = await _start(client, H, loc)
    await _scan(client, H, st, *SN[:2])            # both sold ones are here, the third isn't: +1
    await _post(client, H, st)
    await _in_step(client, db, H, p, {None: 2})    # no default bin: found units are unbinned
    assert (await _status(client, H, p))[SN[2]] == "written_off"


async def test_a_unit_sold_after_it_was_counted_stays_sold(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    st = await _start(client, H, loc)
    await _scan(client, H, st, *SN[:2])
    await _sell(client, H, p, 1, serials=[SN[0]])
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"A1": 1})
    assert await _status(client, H, p) == {SN[0]: "sold", SN[1]: "in_stock"}


async def test_plain_count_with_the_quantity_typed(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 3, bin_id=a, serials=SN[:3])
    st = await _start(client, H, loc)
    line = (await client.get(f"/api/stocktake/{st}/lines", headers=H)).json()["items"][0]
    r = await client.patch(f"/api/stocktake/{st}/lines/{line['id']}", json={"counted_qty": 1}, headers=H)
    assert r.status_code == 200, r.text
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"A1": 1})


async def test_plain_count_repairs_units_an_older_count_unbinned(client, db):
    """What the old bug left behind (quantity 0, units in stock with no bin): the next count fixes it."""
    H, loc, a, _b = await _shop(client, default="A1")
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    await db.execute(update(StockLevel).where(StockLevel.part_id == p).values(qty_available=0))
    await db.execute(update(SerializedItem).where(SerializedItem.part_id == p).values(bin_id=None))
    db.add(StockMovement(part_id=p, location_id=loc, bin_id=a, movement_type="adjust", qty=-2, ref_type="stocktake"))
    await db.commit()
    st = await _start(client, H, loc)
    await _scan(client, H, st, *SN[:2])
    await _post(client, H, st)
    await _in_step(client, db, H, p, {None: 2})


async def test_by_bin_count_still_moves_a_unit_and_writes_off_the_one_it_replaced(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    await _receive(client, H, loc, p, 1, bin_id=b, serials=[SN[2]])
    st = await _start(client, H, loc, bin_id=a)
    await _scan(client, H, st, SN[0], SN[2])       # B1's unit is in A1, SN[1] isn't: no variance
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"A1": 2})
    assert (await _status(client, H, p))[SN[1]] == "written_off"


async def test_a_unit_moved_after_it_was_counted_stays_where_it_went(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    st = await _start(client, H, loc, by_bin=True)
    await _scan(client, H, st, SN[0], bin_id=a)
    r = await client.post("/api/bins/transfer", headers=H, json={
        "part_id": p, "source_bin_id": a, "destination_bin_id": b, "qty": 1})
    assert r.status_code == 200, r.text
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"B1": 1})


@pytest.mark.parametrize("default,want", (("B1", {"A1": 5, "B1": 1}), (None, {"A1": 5, None: 1})))
async def test_plain_count_surplus_goes_to_the_default_bin(client, db, default, want):
    H, loc, a, _b = await _shop(client, default=default)
    p = (await _product(client, H, barcode="4006381333931"))["id"]
    await _receive(client, H, loc, p, 5, bin_id=a)
    st = await _start(client, H, loc)
    await _scan(client, H, st, "4006381333931", qty=6)
    await _post(client, H, st)
    await _in_step(client, db, H, p, want)


async def test_plain_count_shortage_says_which_bins_it_came_from(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, barcode="4006381333931"))["id"]
    await _receive(client, H, loc, p, 3, bin_id=a)
    await _receive(client, H, loc, p, 2, bin_id=b)
    st = await _start(client, H, loc)
    await _scan(client, H, st, "4006381333931", qty=1)
    await _post(client, H, st)
    await _in_step(client, db, H, p, {"B1": 1})


# ── 2. Write-offs and supplier returns ───────────────────────────────────────

DOCS = {"write-offs": {"reason": "damaged"}, "returns": {"settlement": "balance"}}


async def _doc(client, H, kind, loc, *lines):
    r = await client.post(f"/api/stock-docs/{kind}", headers=H, json={"location_id": loc, **DOCS[kind],
                                                                      "lines": list(lines)})
    assert r.status_code == 201, r.text
    return r.json()


async def _undo(client, H, kind, doc):
    r = await client.delete(f"/api/stock-docs/{kind}/{doc['id']}", headers=H)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("kind", DOCS)
async def test_undoing_a_document_puts_the_unit_back_in_its_bin(client, db, kind):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    d = await _doc(client, H, kind, loc, {"part_id": p, "qty": 1, "serialized_item_id": await _uid(client, H, p, SN[0])})
    await _in_step(client, db, H, p, {"A1": 1})
    await _undo(client, H, kind, d)
    await _in_step(client, db, H, p, {"A1": 2})


@pytest.mark.parametrize("kind", DOCS)
async def test_undoing_a_line_drawn_from_several_bins_refills_each(client, db, kind):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a)
    await _receive(client, H, loc, p, 3, bin_id=b)
    d = await _doc(client, H, kind, loc, {"part_id": p, "qty": 4, "bins": [{"bin_id": a, "qty": 2}, {"bin_id": b, "qty": 2}]})
    await _in_step(client, db, H, p, {"B1": 1})
    await _undo(client, H, kind, d)
    await _in_step(client, db, H, p, {"A1": 2, "B1": 3})


@pytest.mark.parametrize("kind", DOCS)
@pytest.mark.parametrize("default,want", (("B1", {"B1": 1}), (None, {None: 1})))
async def test_undoing_into_a_deleted_bin(client, db, kind, default, want):
    H, loc, a, _b = await _shop(client, default=default)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=SN[:1])
    d = await _doc(client, H, kind, loc, {"part_id": p, "qty": 1, "serialized_item_id": await _uid(client, H, p, SN[0])})
    assert (await client.delete(f"/api/bins/{a}", headers=H)).status_code == 200
    await _undo(client, H, kind, d)
    qty = {b: q for b, q in _by_bin(await _stock(client, H, p)).items() if q}
    assert qty == want
    db.expire_all()
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def test_editing_a_write_off_settles_against_the_bins_it_used(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a)
    await _receive(client, H, loc, p, 3, bin_id=b)
    d = await _doc(client, H, "write-offs", loc, {"part_id": p, "qty": 2})
    await _in_step(client, db, H, p, {"A1": 2, "B1": 1})           # the fullest bin first
    url = f"/api/stock-docs/write-offs/{d['id']}/lines/{d['lines'][0]['id']}"
    assert (await client.patch(url, json={"qty": 1}, headers=H)).status_code == 200
    await _in_step(client, db, H, p, {"A1": 2, "B1": 2})
    assert (await client.patch(url, json={"qty": 4}, headers=H)).status_code == 200
    await _in_step(client, db, H, p, {"A1": 1})
    await _undo(client, H, "write-offs", d)
    await _in_step(client, db, H, p, {"A1": 2, "B1": 3})


@pytest.mark.parametrize("kind", DOCS)
async def test_a_document_without_a_bin_draws_in_the_fixed_order(client, db, kind):
    """Unbinned stock first, then the fullest bin, whatever order the rows were made in."""
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a)
    await _receive(client, H, loc, p, 4, bin_id=b)
    await _receive(client, H, loc, p, 2)
    await _doc(client, H, kind, loc, {"part_id": p, "qty": 3})
    await _in_step(client, db, H, p, {"A1": 1, "B1": 3})


# ── 3. Customer returns against a job ────────────────────────────────────────

async def _return_job(client, H, oid, pid, sn):
    r = await client.post("/api/returns", headers=H, json={
        "reason": "x", "order_id": oid, "lines": [{"part_id": pid, "qty": 1, "serials": [sn]}]})
    assert r.status_code == 201, r.text


async def test_job_returns_put_each_unit_back_in_its_own_bin(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await _receive(client, H, loc, p, 1, bin_id=b, serials=[SN[1]])
    oid = await _order(client, H, loc)
    for sn in SN[:2]:
        assert (await _add_product_line(client, H, oid, p, serial_number=sn)).status_code == 201
    await _in_step(client, db, H, p, {})
    await _return_job(client, H, oid, p, SN[1])
    await _in_step(client, db, H, p, {"B1": 1})
    await _return_job(client, H, oid, p, SN[0])
    await _in_step(client, db, H, p, {"A1": 1, "B1": 1})


async def test_removing_a_job_line_gives_back_units_and_stock_together(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await _receive(client, H, loc, p, 1, bin_id=b, serials=[SN[1]])       # the newest unit
    oid = await _order(client, H, loc)
    assert (await _add_product_line(client, H, oid, p, serial_number=SN[1])).status_code == 201
    r = await _add_product_line(client, H, oid, p, serial_number=SN[0], description="Other")
    assert r.status_code == 201, r.text
    assert (await client.delete(f"/api/orders/{oid}/lines/{r.json()['line_id']}", headers=H)).status_code == 200
    await _in_step(client, db, H, p, {"A1": 1})


async def test_job_return_into_a_deleted_bin_goes_to_the_default_bin(client, db):
    H, loc, a, _b = await _shop(client, default="B1")
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    oid = await _order(client, H, loc)
    assert (await _add_product_line(client, H, oid, p, serial_number=SN[0])).status_code == 201
    await _drop_bin(db, a)
    await _return_job(client, H, oid, p, SN[0])
    assert {k: v for k, v in _by_bin(await _stock(client, H, p)).items() if v} == {"B1": 1}
    db.expire_all()
    unit = (await db.execute(select(SerializedItem).where(SerializedItem.part_id == p))).scalar_one()
    assert unit.status == "in_stock" and unit.bin_id == _b


# ── 4. Sale returns, voids and transfers ─────────────────────────────────────

async def test_sale_return_goes_back_to_the_bins_it_was_sold_from(client, db):
    H, loc, a, b = await _shop(client, default="B1")
    till = await _till(client, H)
    p = (await _product(client, H))["id"]
    await _receive(client, H, loc, p, 3, bin_id=a)
    await _receive(client, H, loc, p, 1, bin_id=b)
    sale = await _sell(client, H, p, 4, till)
    await _in_step(client, db, H, p, {})
    await _return_sale(client, db, H, sale, till, 1)
    await _in_step(client, db, H, p, {"B1": 1})          # the last bin drawn, first
    await _return_sale(client, db, H, sale, till, 3)
    await _in_step(client, db, H, p, {"A1": 3, "B1": 1})


@pytest.mark.parametrize("walk_in", (False, True))
async def test_sale_return_of_a_unit(client, db, walk_in):
    H, loc, a, b = await _shop(client, default="B1")
    till = await _till(client, H)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await _receive(client, H, loc, p, 1, bin_id=b, serials=[SN[1]])
    sale = await _sell(client, H, p, 2, till, serials=SN[:2])
    if walk_in:
        r = await client.post("/api/returns", headers=H, json={
            "reason": "x", "sale_id": sale, "lines": [{"part_id": p, "qty": 1, "serials": [SN[0]]}]})
        assert r.status_code == 201, r.text
    else:
        await _return_sale(client, db, H, sale, till, 1, [SN[0]])
    await _in_step(client, db, H, p, {"A1": 1})


@pytest.mark.parametrize("default,want", (("B1", {"B1": 1}), (None, {None: 1})))
async def test_sale_return_when_the_bin_is_gone(client, db, default, want):
    H, loc, a, _b = await _shop(client, default=default)
    till = await _till(client, H)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    sale = await _sell(client, H, p, 1, till, serials=[SN[0]])
    await _drop_bin(db, a)
    await _return_sale(client, db, H, sale, till, 1)
    assert {k: v for k, v in _by_bin(await _stock(client, H, p)).items() if v} == want
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def test_voiding_a_sale_after_its_bin_was_deleted(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    sale = await _sell(client, H, p, 1, serials=[SN[0]])
    await _drop_bin(db, a)
    assert (await client.delete(f"/api/sales/{sale}", headers=H)).status_code == 200
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def _two_shops(client, H, loc, default=True):
    two = (await client.post("/api/staff/locations", json={"name": f"Two {uuid.uuid4().hex[:4]}"}, headers=H)).json()["id"]
    t1 = await _bin(client, H, two, "T1", is_default=default)
    return two, t1["id"]


async def _transfer(client, H, src, dst, line, *steps, received=None):
    r = await client.post("/api/transfers", headers=H, json={
        "from_location_id": src, "to_location_id": dst, "lines": [line]})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    for s in steps:
        if s == "completed" and received is not None:
            r = await client.post(f"/api/transfers/{tid}/receive", headers=H, json={"lines": [
                {"part_id": line["part_id"], **received}]})
            assert r.status_code == 200, r.text
        r = await client.patch(f"/api/transfers/{tid}/status", headers=H, json={"status": s})
        assert r.status_code == 200, r.text
    return tid


ALL_STEPS = ("ready", "in_transit", "received", "completed")


@pytest.mark.parametrize("serialized", (False, True))
@pytest.mark.parametrize("default", (True, False))
async def test_completed_transfer_lands_in_the_destination_default_bin(client, db, serialized, default):
    H, loc, a, _b = await _shop(client)
    two, _t = await _two_shops(client, H, loc, default)
    p = (await _product(client, H, serialized=serialized))["id"]
    sns = SN[:3] if serialized else None
    await _receive(client, H, loc, p, 3, bin_id=a, serials=sns)
    await _transfer(client, H, loc, two, {"part_id": p, "qty": 2, **({"serials": SN[:2]} if serialized else {})},
                    *ALL_STEPS)
    await _in_step(client, db, H, p, {"A1": 1, "T1" if default else None: 2})


async def test_transfer_with_a_missing_unit(client, db):
    H, loc, a, _b = await _shop(client)
    two, _t = await _two_shops(client, H, loc)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    await _transfer(client, H, loc, two, {"part_id": p, "qty": 2, "serials": SN[:2]}, *ALL_STEPS,
                    received={"qty_received": 1, "serials": [SN[0]]})
    await _in_step(client, db, H, p, {"T1": 1})


@pytest.mark.parametrize("serialized", (False, True))
async def test_cancelling_a_packed_transfer_refills_the_bins(client, db, serialized):
    H, loc, a, b = await _shop(client)
    two, _t = await _two_shops(client, H, loc)
    p = (await _product(client, H, serialized=serialized))["id"]
    await _receive(client, H, loc, p, 1, cost=5, bin_id=a, serials=[SN[0]] if serialized else None)
    await _receive(client, H, loc, p, 2, cost=7, bin_id=b, serials=SN[1:3] if serialized else None)
    line = {"part_id": p, "qty": 3, **({"serials": SN[:3]} if serialized else {})}
    await _transfer(client, H, loc, two, line, "ready")
    await _in_step(client, db, H, p, {})
    await _transfer_cancel(client, H)
    await _in_step(client, db, H, p, {"A1": 1, "B1": 2})


async def _transfer_cancel(client, H, **kw):
    tid = (await client.get("/api/transfers", headers=H)).json()["items"][0]["id"]
    r = await client.patch(f"/api/transfers/{tid}/status", headers=H, json={"status": "canceled", **kw})
    assert r.status_code == 200, r.text


async def test_cancelling_a_shipped_transfer(client, db):
    """Taken back at the source: its own bins. Taken in at the other shop: its default bin."""
    H, loc, a, _b = await _shop(client)
    two, _t = await _two_shops(client, H, loc)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    for back, want in ((loc, {"A1": 2}), (two, {"A1": 1, "T1": 1})):
        tid = await _transfer(client, H, loc, two, {"part_id": p, "qty": 1, "serials": [SN[0]]}, "ready", "in_transit")
        r = await client.patch(f"/api/transfers/{tid}/status", headers=H,
                               json={"status": "canceled", "return_location_id": back})
        assert r.status_code == 200, r.text
        await _in_step(client, db, H, p, want)


# ── From code reading: parts used when a purchase order arrives ──────────────

async def _po_for_job(client, H, db, loc, pid, qty):
    """A job waiting for `qty` of the product, with a purchase order raised for it."""
    from backend.models import POLine
    oid = await _order(client, H, loc)
    assert (await _add_product_line(client, H, oid, pid, qty)).status_code == 201
    sup = (await client.post("/api/suppliers", json={"name": "S"}, headers=H)).json()["id"]
    r = await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": sup, "location_id": loc, "lines": [{"part_id": pid, "qty_ordered": qty, "unit_cost": 5}]})
    assert r.status_code == 201, r.text
    po = r.json()["id"]
    line = (await db.execute(select(POLine).where(POLine.po_id == po))).scalar_one()
    line.reserved_order_id = oid
    await db.commit()
    return oid, po, line.id


async def test_parts_used_on_arrival_come_out_of_the_bin_received_into(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H))["id"]
    _oid, po, ln = await _po_for_job(client, H, db, loc, p, 1)
    await _receive(client, H, loc, p, 5, bin_id=b)            # other stock, in a fuller bin
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=H,
                          json={"lines": [{"po_line_id": ln, "qty": 1, "bin_id": a}]})
    assert r.status_code == 200, r.text
    await _in_step(client, db, H, p, {"B1": 5})


async def test_parts_used_on_arrival_take_a_unit_that_is_here(client, db):
    """An older unit of the same product at another location must not be the one put on the job."""
    H, loc, a, _b = await _shop(client)
    two, t1 = await _two_shops(client, H, loc)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, two, p, 1, bin_id=t1, serials=[SN[0]])
    _oid, po, ln = await _po_for_job(client, H, db, loc, p, 1)
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=H,
                          json={"lines": [{"po_line_id": ln, "qty": 1, "bin_id": a, "serials": [SN[1]]}]})
    assert r.status_code == 200, r.text
    assert await _status(client, H, p) == {SN[0]: "in_stock", SN[1]: "allocated_to_order"}
    await _in_step(client, db, H, p, {"T1": 1})


# ── From code reading: bins, movements and the nightly check ─────────────────

async def test_deleting_a_bin_leaves_no_unit_pointing_at_it(client, db):
    """Only possible once stock and units had drifted: the bin reads empty while a unit names it."""
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    await db.execute(update(StockLevel).where(StockLevel.part_id == p).values(qty_available=0))
    await db.commit()
    assert (await client.delete(f"/api/bins/{a}", headers=H)).status_code == 200
    db.expire_all()
    assert (await db.execute(select(SerializedItem.bin_id).where(SerializedItem.part_id == p))).scalar_one() is None


async def test_the_sweep_compares_units_with_the_bin_quantity(client, db):
    H, loc, a, b = await _shop(client)
    p = (await _product(client, H, serialized=True))["id"]
    await _receive(client, H, loc, p, 2, bin_id=a, serials=SN[:2])
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org, checks=("unit_bin",)) == []
    await db.execute(update(SerializedItem).where(SerializedItem.serial_number == SN[0], SerializedItem.part_id == p)
                     .values(bin_id=None))
    await db.commit()
    found = {m.entity_id: (m.stored, m.derived) for m in
             await reconcile.find_mismatches(db, org_id=org, checks=("unit_bin",))}
    assert found == {f"{p}@{loc}/{a}": (2, 1), f"{p}@{loc}/unbinned": (0, 1)}
    assert {m.check for m in await reconcile.find_mismatches(db, org_id=org)} == {"unit_bin"}


async def test_the_sweep_allows_stock_from_before_serials_were_turned_on(client, db):
    H, loc, a, _b = await _shop(client)
    p = (await _product(client, H))["id"]
    await _receive(client, H, loc, p, 3, bin_id=a)
    assert (await client.post(f"/api/catalog/products/{p}/serialize", headers=H)).status_code == 200
    await _receive(client, H, loc, p, 1, bin_id=a, serials=[SN[0]])
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []
    # and a count of it keeps the known unit while the unnamed stock goes short
    st = await _start(client, H, loc)
    line = (await client.get(f"/api/stocktake/{st}/lines", headers=H)).json()["items"][0]
    await client.patch(f"/api/stocktake/{st}/lines/{line['id']}", json={"counted_qty": 2}, headers=H)
    await _post(client, H, st)
    assert {k: v for k, v in _by_bin(await _stock(client, H, p)).items() if v} == {"A1": 2}
    assert await _status(client, H, p) == {SN[0]: "in_stock"}
