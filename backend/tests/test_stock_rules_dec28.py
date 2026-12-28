"""Stock rules checked against Orderry (28 Dec 2026): what is held for a job is used first and let go
when it ends, parts are taken once however often the button is pressed, and free goods cost nothing."""
import asyncio

import pytest
from sqlalchemy import func, select

from backend.models import Part, StockLevel, StockReservation
from backend.tests import kit_helpers as K

pytestmark = pytest.mark.asyncio
P = {"line_type": "part", "kind": "product", "description": "Screen", "unit_price": 50, "cost_price": 10}


async def _shelf(db, pid):
    db.expire_all()
    q, r = (await db.execute(select(func.sum(StockLevel.qty_available), func.sum(StockLevel.qty_reserved)).where(
        StockLevel.part_id == pid))).one()
    return float(q or 0), float(r or 0)


async def _receive(client, h, loc, pid, qty, cost=10):
    r = await client.post("/api/inventory/postings", headers=h, json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": qty, "purchase_price": cost}]})
    assert r.status_code == 201, r.text


async def _waiting(client, h, need=2, arrived=5):
    """A job waiting for parts, which then arrive."""
    loc = await K.loc(client, h)
    pid = await K.part(client, h, loc, "Screen", 50, 10, qty=0)
    oid, _ = await K.job(client, h, loc)
    await K.add_line(client, h, oid, ref_id=pid, qty=need, **P)
    await _receive(client, h, loc, pid, arrived)
    return oid, pid, (await K.lines(client, h, oid))[0]["id"], loc


async def test_using_the_parts_uses_the_ones_held_for_the_job(client, tenant, db):
    oid, pid, line, _ = await _waiting(client, tenant)
    r = await client.post(f"/api/orders/{oid}/reserve-stock", json={}, headers=tenant)
    assert r.status_code == 201, r.text
    assert await _shelf(db, pid) == (5, 2)
    r = await client.post(f"/api/orders/{oid}/lines/{line}/receive-stock", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _shelf(db, pid) == (3, 0)
    # it has all it needs: there is nothing left to hold
    await client.post(f"/api/orders/{oid}/reserve-stock", json={}, headers=tenant)
    assert await _shelf(db, pid) == (3, 0)


@pytest.mark.parametrize("status", ["done", "dropped"])
async def test_a_job_that_ends_lets_its_held_parts_go(client, tenant, db, status):
    oid, pid, line, _ = await _waiting(client, tenant)
    await client.post(f"/api/orders/{oid}/reserve-stock", json={}, headers=tenant)
    if status == "done":        # the part wasn't needed after all
        await client.delete(f"/api/orders/{oid}/lines/{line}", headers=tenant)
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": status, "reason": "x"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _shelf(db, pid) == (5, 0)
    assert not (await db.execute(select(StockReservation).where(StockReservation.released == False))).scalars().all()  # noqa: E712


async def test_pressing_use_from_stock_twice_takes_the_parts_once(client, tenant, db):
    oid, pid, line, _ = await _waiting(client, tenant)
    rs = await asyncio.gather(*[client.post(f"/api/orders/{oid}/lines/{line}/receive-stock", headers=tenant)
                                for _ in range(4)])
    assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
    assert await _shelf(db, pid) == (3, 0)
    assert (await client.delete(f"/api/orders/{oid}/lines/{line}", headers=tenant)).status_code == 200
    assert await _shelf(db, pid) == (5, 0)


async def _free_goods(client, h, loc, qty=10):
    pid = await K.part(client, h, loc, "Gift", 50, 100, qty=0)            # catalog cost 100
    sup = (await client.post("/api/suppliers", json={"name": "Sup"}, headers=h)).json()["id"]
    await _po(client, h, loc, sup, pid, qty, 0)
    return pid, sup


async def _po(client, h, loc, sup, pid, qty, cost):
    r = await client.post("/api/inventory/po", headers=h, json={
        "supplier_id": sup, "location_id": loc, "on_credit": True,
        "lines": [{"part_id": pid, "qty_ordered": qty, "unit_cost": cost}]})
    assert r.status_code in (200, 201), r.text
    po = (await client.get(f"/api/inventory/po/{r.json()['id']}", headers=h)).json()
    r = await client.post(f"/api/inventory/po/{po['id']}/receive", headers=h, json={
        "lines": [{"po_line_id": po["lines"][0]["id"], "qty": qty}]})
    assert r.status_code == 200, r.text


async def test_free_goods_average_as_free(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid, sup = await _free_goods(client, tenant, loc)
    await _po(client, tenant, loc, sup, pid, 10, 20)
    db.expire_all()
    assert float((await db.get(Part, pid)).avg_cost) == 10            # was 60


async def test_free_goods_sent_back_are_worth_nothing(client, tenant):
    loc = await K.loc(client, tenant)
    pid, sup = await _free_goods(client, tenant, loc)
    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "supplier_id": sup, "location_id": loc, "lines": [{"part_id": pid, "qty": 10}]})
    assert r.status_code == 201, r.text
    assert float(r.json()["total"]) == 0                                 # was 1000
