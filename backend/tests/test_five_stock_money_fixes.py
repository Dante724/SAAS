"""Five stock and money rules put right (28 Dec 2026).

1. Purchase orders Tekly drafts itself are on credit, so the supplier's bill shows up on receipt.
2. What the shop owes a contact as a supplier is never spent or paid out as customer credit.
3. The "Recalculate balances" rebuild is gone (it charged refunded and dropped jobs again).
4. Dropping a job leaves the parts it used where they are; staff remove the unused ones.
5. A customer's own item is bought from them (price, payment, new owner) before it is shop stock."""
import asyncio

import pytest
from sqlalchemy import func, select

from backend.models import (
    AssetMovement,
    ClientLedgerEntry,
    Device,
    Part,
    SerializedItem,
    StockLevel,
    Supplier,
    Transaction,
)
from backend.services import reconcile
from backend.tests import kit_helpers as K

pytestmark = pytest.mark.asyncio
P = {"line_type": "part", "kind": "product", "description": "Part", "unit_price": 50}


async def _supplier(client, h, db, name="Acme"):
    """A contact that is both a customer and a supplier: (client id, supplier id)."""
    r = await client.post("/api/clients", headers=h, json={"name": name, "is_supplier": True})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    return cid, (await db.execute(select(Supplier.id).where(Supplier.client_id == cid))).scalar_one()


async def _owed(db, sid):
    db.expire_all()
    return float((await db.execute(select(Supplier.balance).where(Supplier.id == sid))).scalar_one())


async def _balance(client, h, cid):
    return (await client.get(f"/api/clients/{cid}", headers=h)).json()["balance"]


async def _till(client, h, money=0):
    aid = (await client.post("/api/cash/accounts", headers=h, json={"name": "Till", "payment_option": "cash"})).json()["id"]
    if money:
        r = await client.post("/api/cash/transactions", headers=h, json={"account_id": aid, "txn_type": "income", "amount": money})
        assert r.status_code in (200, 201), r.text
    return aid


async def _till_balance(client, h, aid):
    items = (await client.get("/api/cash/accounts", headers=h)).json()
    return next(a for a in (items.get("items") if isinstance(items, dict) else items) if a["id"] == aid)["balance"]


async def _receive_all(client, h, po_id):
    r = await client.get(f"/api/inventory/po/{po_id}", headers=h)
    po = r.json()
    if po["status"] == "draft":
        s = await client.post(f"/api/inventory/po/{po_id}/status", headers=h, json={"status": "ordered"})
        assert s.status_code == 200, s.text
    r = await client.post(f"/api/inventory/po/{po_id}/receive", headers=h, json={
        "lines": [{"po_line_id": ln["id"], "qty": ln["qty_ordered"]} for ln in po["lines"]]})
    assert r.status_code == 200, r.text


# ── 1 ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", ["reorder", "job", "new_po_default"])
async def test_orders_tekly_drafts_are_owed_to_the_supplier_on_receipt(client, tenant, db, how):
    loc = await K.loc(client, tenant)
    _, sid = await _supplier(client, tenant, db)
    pid = await K.part(client, tenant, loc, "Screen", 100, 50, qty=0)
    if how == "reorder":
        r = await client.post("/api/inventory/reorder-list/draft-pos", headers=tenant, json={
            "location_id": loc, "items": [{"part_id": pid, "qty": 5, "supplier_id": sid}]})
        po = r.json()["created"][0]["po_id"] if r.status_code in (200, 201) else None
    elif how == "job":
        oid, _ = await K.job(client, tenant, loc)
        await K.add_line(client, tenant, oid, ref_id=pid, qty=5, cost_price=50, **P)
        r = await client.post(f"/api/orders/{oid}/create-po", headers=tenant, json={"supplier_id": sid})
        po = r.json().get("po_id") or r.json().get("id")
    else:
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sid, "location_id": loc, "lines": [{"part_id": pid, "qty_ordered": 5, "unit_cost": 50}]})
        po = r.json().get("po_id") or r.json().get("id")
    assert r.status_code in (200, 201), r.text
    await _receive_all(client, tenant, po)
    assert await _owed(db, sid) == 250          # was 0: the bill never appeared


async def test_credit_and_cash_orders_dont_merge_or_group(client, tenant, db):
    loc = await K.loc(client, tenant)
    _, sid = await _supplier(client, tenant, db)
    pid = await K.part(client, tenant, loc, "Screen", 100, 50, qty=0)

    async def po(on_credit, draft):
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sid, "location_id": loc, "on_credit": on_credit, "draft": draft,
            "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": 50}]})
        assert r.status_code in (200, 201), r.text
        return r.json().get("po_id") or r.json().get("id")
    for path, draft in (("merge", True), ("group", False)):
        mixed = await client.post(f"/api/inventory/po/{path}", headers=tenant,
                                  json={"po_ids": [await po(True, draft), await po(False, draft)]})
        assert mixed.status_code == 409 and "on credit" in mixed.json()["detail"], mixed.text
    g = await client.post("/api/inventory/po/group", headers=tenant, json={"po_ids": [await po(True, False), await po(True, False)]})
    assert g.status_code == 201, g.text
    await _receive_all(client, tenant, g.json()["po_id"])
    assert await _owed(db, sid) == 100          # was 0: the grouped order lost its terms


# ── 2 ──────────────────────────────────────────────────────────────────────────────────────────
async def _owe_supplier(client, h, db, amount=500):
    loc = await K.loc(client, h)
    cid, sid = await _supplier(client, h, db)
    pid = await K.part(client, h, loc, "Bulk", amount * 2, amount, qty=0)
    r = await client.post("/api/inventory/po", headers=h, json={
        "supplier_id": sid, "location_id": loc, "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": amount}]})
    await _receive_all(client, h, r.json().get("po_id") or r.json().get("id"))
    assert await _owed(db, sid) == amount
    return cid, sid


async def _job_for(client, h, cid, price):
    r = await client.post("/api/orders", headers=h, json={"client_id": cid, "location_id": await K.loc(client, h)})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    await K.add_line(client, h, oid, line_type="labour", kind="custom", description="Work", unit_price=price)
    return oid, (await K.order(client, h, oid))["total"]


async def test_supplier_debt_is_not_customer_credit(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    oid, total = await _job_for(client, tenant, cid, 100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": total})
    assert r.status_code == 400, r.text         # was accepted, out of what we owe them for goods
    till = await _till(client, tenant, 1000)
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant,
                          json={"kind": "payout", "amount": 100, "account_id": till})
    assert r.status_code == 400, r.text
    o = await K.order(client, tenant, oid)
    assert o["client_credit_free"] == 0 and o["client_supplier_net"] == -500
    r = await client.post(f"/api/suppliers/{sid}/pay", headers=tenant, json={"account_id": till, "amount": 500})
    assert r.status_code == 200, r.text         # the debt is still there to pay, once
    assert await _owed(db, sid) == 0 and await _balance(client, tenant, cid) == 0


async def test_real_credit_is_spendable_whatever_is_owed_to_them(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    till = await _till(client, tenant)
    await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 80, "account_id": till})
    oid, _ = await _job_for(client, tenant, cid, 200)
    over = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 81})
    assert over.status_code == 400 and "80" in over.json()["detail"], over.text
    ok = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 80})
    assert ok.status_code in (200, 201), ok.text
    assert await _owed(db, sid) == 500          # the supplier side never moved


async def test_overpaying_a_supplier_doesnt_eat_their_customer_credit(client, tenant, db):
    cid, sid = await _supplier(client, tenant, db)
    till = await _till(client, tenant, 100)
    await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 80, "account_id": till})
    assert (await client.post(f"/api/suppliers/{sid}/pay", headers=tenant, json={"account_id": till, "amount": 100})).status_code == 200
    oid, _ = await _job_for(client, tenant, cid, 200)
    ok = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 80})
    assert ok.status_code in (200, 201), ok.text


# ── 3 ──────────────────────────────────────────────────────────────────────────────────────────
async def test_the_balance_rebuild_is_gone(client, tenant):
    r = await client.post("/api/staff/ledger/rebuild", headers=tenant, json={})
    assert r.status_code in (404, 405), r.text


# ── 4 ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("before", [None, "ready", "done"])
async def test_a_dropped_job_keeps_its_used_part_and_its_cost(client, tenant, db, before):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Screen", 50, 10, qty=5)
    oid, cid = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    if before:
        assert (await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": before})).status_code == 200
    r = await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Never came back"})
    assert r.status_code == 200, r.text
    assert await K.stock(client, tenant, pid) == 4          # was 5: the part is inside the device
    assert (await K.order(client, tenant, oid))["nothing_done"] is False
    from backend.models import Order
    from backend.services.profit import job_figures
    job = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    figs = await job_figures(db, job.org_id, [job])
    assert float(figs[oid]["cogs"]) == 10, figs             # the shop's loss shows
    # taken up again: the same part is still on it, not taken twice
    assert (await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "in_repair"})).status_code == 200
    assert await K.stock(client, tenant, pid) == 4


async def test_unused_parts_come_off_a_dropped_job_once(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Screen", 50, 10, qty=5)
    oid, cid = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Changed mind"})
    line = (await K.lines(client, tenant, oid))[0]
    for _ in range(2):
        await client.delete(f"/api/orders/{oid}/lines/{line['id']}", headers=tenant)
    assert await K.stock(client, tenant, pid) == 5
    assert (await K.order(client, tenant, oid))["written_off"] == 0     # nothing left to write off
    assert await _balance(client, tenant, cid) == 0


# ── 5 ──────────────────────────────────────────────────────────────────────────────────────────
async def _their_item(client, h, db, serial="BUY-1", name="Sam"):
    cid = (await client.post("/api/clients", headers=h, json={"name": name})).json()["id"]
    r = await client.post("/api/assets", headers=h, json={"client_id": cid, "brand": "Apple", "model": "iPhone 13", "serial": serial})
    assert r.status_code == 201, r.text
    return cid, r.json()["id"]


async def _buy(client, h, did, **body):
    return await client.post("/api/conversions/asset-to-product", headers=h,
                             json={"device_id": did, "name": "iPhone 13 used", "sell_price": 400, **body})


async def _in_stock(db, pid):
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
        StockLevel.part_id == pid))).scalar())


async def test_a_customers_item_needs_a_price(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    r = await _buy(client, tenant, did, create_stock_unit=True)
    assert r.status_code == 422 and "price" in r.json()["detail"], r.text     # was free, and still theirs
    assert (await _buy(client, tenant, did, cost_price=-5)).status_code == 422
    d = (await db.execute(select(Device).where(Device.id == did))).scalar_one()
    assert d.client_id == cid and d.converted_to_part_id is None


async def test_buying_a_customers_item_on_their_balance(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    r = await _buy(client, tenant, did, cost_price=150)            # stock unit not asked for: it still lands
    assert r.status_code == 201, r.text
    pid = r.json()["part_id"]
    assert await _in_stock(db, pid) == 1
    assert float((await db.execute(select(SerializedItem.unit_cost).where(SerializedItem.part_id == pid))).scalar_one()) == 150
    d = (await db.execute(select(Device).where(Device.id == did))).scalar_one()
    assert (d.owner_type, d.client_id, float(d.purchase_price)) == ("company", None, 150)
    assert (await db.execute(select(AssetMovement.to_zone).where(AssetMovement.asset_id == did))).scalars().all()[-1] == "Company"
    assert await _balance(client, tenant, cid) == -150
    # it is real credit: they can spend it
    oid, _ = await _job_for(client, tenant, cid, 200)
    ok = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 150})
    assert ok.status_code in (200, 201), ok.text
    assert await reconcile.find_mismatches(db, org_id=d.org_id) == []


async def test_buying_a_customers_item_from_the_till(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    till = await _till(client, tenant, 200)
    r = await _buy(client, tenant, did, cost_price=150, pay_account_id=till)
    assert r.status_code == 201, r.text
    assert await _till_balance(client, tenant, till) == 50 and await _balance(client, tenant, cid) == 0
    t = (await db.execute(select(Transaction).where(Transaction.ref_type == "buyback"))).scalar_one()
    assert float(t.amount) == -150 and t.ref_id == did
    gone = await client.delete(f"/api/cash/transactions/{t.id}", headers=tenant)
    assert gone.status_code == 409, gone.text                       # the item is in stock at this price
    from backend.services.revenue import operating_expenses
    assert await operating_expenses(db, t.org_id) == 0              # stock, a cost only when it is sold


async def test_a_free_item_costs_nothing_and_pays_nothing(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    d = (await db.execute(select(Device).where(Device.id == did))).scalar_one()
    d.purchase_price = 900                                          # what the customer once paid isn't our cost
    await db.commit()
    r = await _buy(client, tenant, did, cost_price=0)
    assert r.status_code == 201, r.text
    assert float((await db.execute(select(Part.cost_price).where(Part.id == r.json()["part_id"]))).scalar_one()) == 0
    assert await _balance(client, tenant, cid) == 0
    assert (await db.execute(select(func.count()).select_from(ClientLedgerEntry).where(ClientLedgerEntry.client_id == cid))).scalar() == 0


async def test_an_item_without_a_number_is_never_paid_for_without_a_unit(client, tenant, db):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    cid = (await client.post("/api/clients", headers=tenant, json={"name": "Lee"})).json()["id"]
    d = Device(org_id=me["org_id"], client_id=cid, owner_type="client", brand="Sony", model="A7")
    db.add(d)
    await db.commit()
    did = d.id
    r = await _buy(client, tenant, did, cost_price=50)
    if r.status_code == 201:                    # given a number on the way (PR 358): then it is in stock
        assert await _in_stock(db, r.json()["part_id"]) == 1
        return
    assert r.status_code == 422 and "serial" in r.json()["detail"], r.text
    assert await _balance(client, tenant, cid) == 0


async def test_two_people_buying_one_item_pay_once(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    rs = await asyncio.gather(*[_buy(client, tenant, did, cost_price=150) for _ in range(4)])
    assert sorted(r.status_code for r in rs) == [201, 409, 409, 409], [r.text for r in rs]
    assert await _balance(client, tenant, cid) == -150


async def test_the_shops_own_item_converts_as_before(client, tenant, db):
    r = await client.post("/api/assets", headers=tenant, json={"owner_type": "company", "brand": "Apple", "model": "iPad", "serial": "OWN-1"})
    did = r.json()["id"]
    till = await _till(client, tenant, 100)
    assert (await _buy(client, tenant, did, cost_price=10, pay_account_id=till)).status_code == 422
    ok = await _buy(client, tenant, did, cost_price=10, create_stock_unit=True, location_id=await K.loc(client, tenant))
    assert ok.status_code == 201, ok.text
    assert await _till_balance(client, tenant, till) == 100


async def test_buying_needs_the_right_to_give_credit_and_hides_the_price(client, tenant, db):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    cid, did = await _their_item(client, tenant, db)
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    role = Role(org_id=org, name="Converter", permissions={
        "can_convert_asset_to_product": True, "can_make_client_payments": False, "can_create_expenses": False,
        "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    db.add(Employee(org_id=org, name="T", email="conv-only@x.dev", password_hash=hash_password("pw-123456789"),
                    active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": "conv-only@x.dev", "password": "pw-123456789"})).json()["access_token"]
    clerk = {"Authorization": f"Bearer {tok}"}
    till = await _till(client, tenant, 500)
    for pay in (None, till):
        r = await _buy(client, clerk, did, cost_price=90, pay_account_id=pay)
        assert r.status_code == 403, r.text
    assert await _balance(client, tenant, cid) == 0
    assert (await _buy(client, tenant, did, cost_price=90)).status_code == 201
    assert "90" not in str((await client.get("/api/conversions", headers=clerk)).json()["items"][0]["metadata"].get("purchase_price"))


async def test_the_write_off_follows_a_smaller_quantity(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Screen", 50, 10, qty=5)
    oid, cid = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=2, **P)
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Changed mind"})
    line = (await K.lines(client, tenant, oid))[0]
    r = await client.patch(f"/api/orders/{oid}/lines/{line['id']}", headers=tenant, json={"qty": 1})
    assert r.status_code == 200, r.text
    o = await K.order(client, tenant, oid)
    assert await K.stock(client, tenant, pid) == 4 and o["written_off"] == o["total"] > 0
    assert await _balance(client, tenant, cid) == 0


async def test_one_of_several_items_on_an_open_job_isnt_bought(client, tenant, db):
    from backend.models import Order, OrderItem
    cid, did = await _their_item(client, tenant, db)
    oid, _ = await _job_for(client, tenant, cid, 100)
    org = (await db.execute(select(Order.org_id).where(Order.id == oid))).scalar_one()
    db.add(OrderItem(org_id=org, order_id=oid, asset_id=did))
    await db.commit()
    r = await _buy(client, tenant, did, cost_price=90)
    assert r.status_code == 409 and "open work order" in r.json()["detail"], r.text


async def test_buying_back_a_unit_sold_through_a_job(client, tenant, db):
    loc = await K.loc(client, tenant)
    cid, did = await _their_item(client, tenant, db, serial="BB-1")
    pid = (await _buy(client, tenant, did, cost_price=100, location_id=loc)).json()["part_id"]
    oid, cid2 = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    body = {"client_id": cid2, "brand": "Apple", "model": "iPhone 13", "serial": "BB-1"}
    r = await client.post("/api/assets", headers=tenant, json=body)
    if r.status_code != 201:
        pytest.skip("this item's number can't be registered twice (PR 358)")
    again = r.json()["id"]
    assert (await _buy(client, tenant, again, cost_price=60, location_id=loc)).status_code == 409   # still on an open job
    assert (await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "done"})).status_code == 200
    ok = await _buy(client, tenant, again, cost_price=60, location_id=loc)
    assert ok.status_code == 201, ok.text                           # was 409: "already in stock"
    states = (await db.execute(select(SerializedItem.status).where(SerializedItem.serial_number == "BB-1"))).scalars().all()
    assert sorted(states) == ["in_stock", "sold"]
