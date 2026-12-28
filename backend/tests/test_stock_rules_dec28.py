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


# ── a delivery typed in wrong can be undone ──────────────────────────────────────────────────────
async def _supplier(client, h):
    return (await client.post("/api/suppliers", json={"name": "Sup"}, headers=h)).json()["id"]


async def _owed(client, h, sid):
    return next(s["balance"] for s in (await client.get("/api/inventory/suppliers", headers=h)).json()["items"]
                if s["id"] == sid)


async def _last_posting(client, h):
    rows = (await client.get("/api/inventory/movements", headers=h)).json()["items"]
    return next(r["posting_id"] for r in rows if r["posting_id"])


async def test_a_mistyped_delivery_is_undone(client, tenant, db):
    from backend.services.reconcile import find_mismatches
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Battery", 50, 10, qty=5)
    sid = await _supplier(client, tenant)
    r = await client.post("/api/inventory/postings", headers=tenant, json={
        "location_id": loc, "supplier_id": sid, "note": "INV-9",
        "lines": [{"part_id": pid, "qty": 10, "purchase_price": 1000}]})
    assert r.status_code == 201, r.text
    assert await _owed(client, tenant, sid) == 10000
    did = await _last_posting(client, tenant)
    doc = (await client.get(f"/api/inventory/postings/{did}", headers=tenant)).json()
    assert (doc["status"], doc["supplier"], doc["note"], doc["total"], doc["used"]) == ("posted", "Sup", "INV-9", 10000, [])
    r = await client.delete(f"/api/inventory/postings/{did}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _shelf(db, pid) == (5, 0)
    assert await _owed(client, tenant, sid) == 0
    part = await db.get(Part, pid)
    assert (float(part.avg_cost), float(part.cost_price)) == (10, 10)
    assert await find_mismatches(db) == []
    assert (await client.delete(f"/api/inventory/postings/{did}", headers=tenant)).status_code == 409
    assert await _shelf(db, pid) == (5, 0)


async def test_a_delivery_in_use_cannot_be_undone(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Battery", 50, 10, qty=0)
    await _receive(client, tenant, loc, pid, 3)
    did = await _last_posting(client, tenant)
    oid, _ = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    r = await client.delete(f"/api/inventory/postings/{did}", headers=tenant)
    assert r.status_code == 409 and "already used" in r.json()["detail"]
    assert await _shelf(db, pid) == (2, 0)
    assert (await client.get(f"/api/inventory/postings/{did}", headers=tenant)).json()["used"] == ["Battery"]


async def test_undoing_keeps_parts_held_for_a_job(client, tenant, db):
    oid, pid, _line, _ = await _waiting(client, tenant)
    await client.post(f"/api/orders/{oid}/reserve-stock", json={}, headers=tenant)
    r = await client.delete(f"/api/inventory/postings/{await _last_posting(client, tenant)}", headers=tenant)
    assert r.status_code == 409 and "held for a job" in r.json()["detail"]
    assert await _shelf(db, pid) == (5, 2)


async def test_two_undos_at_once_take_the_stock_out_once(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Battery", 50, 10, qty=5)
    await _receive(client, tenant, loc, pid, 5)
    did = await _last_posting(client, tenant)
    rs = await asyncio.gather(*[client.delete(f"/api/inventory/postings/{did}", headers=tenant) for _ in range(3)])
    assert sorted(r.status_code for r in rs) == [200, 409, 409], [r.text for r in rs]
    assert await _shelf(db, pid) == (5, 0)


async def test_another_shop_cannot_see_or_undo_a_delivery(client, tenant):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Battery", 50, 10, qty=0)
    await _receive(client, tenant, loc, pid, 5)
    did = await _last_posting(client, tenant)
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "B", "email": "b@other.test", "password": "Passw0rd!23x"})
    assert r.status_code in (200, 201), r.text
    tenant_b = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(f"/api/inventory/postings/{did}", headers=tenant_b)).status_code == 404
    assert (await client.delete(f"/api/inventory/postings/{did}", headers=tenant_b)).status_code == 404


# ── buying a customer's item records the money ───────────────────────────────────────────────────
async def _item(client, h, serial="BB-1"):
    c = (await client.post("/api/clients", json={"name": "Owner", "phone": "+15550001"}, headers=h)).json()["id"]
    r = await client.post("/api/assets", headers=h, json={
        "owner_type": "client", "client_id": c, "asset_type": "Phone", "brand": "Acme", "model": "X1", "serial": serial})
    assert r.status_code == 201, r.text
    return r.json()["id"], c


async def _buy(client, h, did, **body):
    return await client.post("/api/conversions/asset-to-product", headers=h, json={"device_id": did, "name": "X1", **body})


async def test_buying_an_item_needs_its_price_and_how_it_was_paid(client, tenant, db):
    did, _ = await _item(client, tenant)
    assert (await _buy(client, tenant, did)).status_code == 422
    assert (await _buy(client, tenant, did, cost_price=80)).status_code == 422
    assert not (await db.execute(select(Part))).scalars().all()          # nothing half done


async def test_buying_an_item_from_a_cashbox(client, tenant, db):
    from backend.models import Account, Device
    from backend.services.revenue import operating_expenses
    did, cid = await _item(client, tenant)
    till = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"}, headers=tenant)).json()["id"]
    r = await _buy(client, tenant, did, cost_price=80, sell_price=200, account_id=till)
    assert r.status_code == 201, r.text
    assert await _shelf(db, r.json()["part_id"]) == (1, 0)
    assert float((await db.get(Account, till)).balance) == -80
    d = await db.get(Device, did)
    assert (d.owner_type, d.client_id) == ("company", None)
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["balance"] == 0
    assert await operating_expenses(db, d.org_id) == 0                   # it is stock, a cost once it is sold
    assert (await _buy(client, tenant, did, cost_price=80, account_id=till)).status_code == 409


async def test_buying_an_item_for_credit(client, tenant, db):
    did, cid = await _item(client, tenant)
    r = await _buy(client, tenant, did, cost_price=80, to_credit=True)
    assert r.status_code == 201, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["balance"] == -80


async def test_an_item_on_an_open_job_or_archived_is_not_bought(client, tenant, db):
    from backend.models import Order, OrderItem
    did, _ = await _item(client, tenant)
    oid, _c = await K.job(client, tenant, await K.loc(client, tenant))
    org = (await db.get(Order, oid)).org_id
    db.add(OrderItem(org_id=org, order_id=oid, asset_id=did))            # a second item on somebody's job
    await db.commit()
    r = await _buy(client, tenant, did, cost_price=0)
    assert r.status_code == 409 and "open work order" in r.json()["detail"]
    other, _ = await _item(client, tenant, serial="BB-2")
    await client.post(f"/api/assets/{other}/write-off", json={}, headers=tenant)
    assert (await _buy(client, tenant, other, cost_price=0)).status_code == 409
