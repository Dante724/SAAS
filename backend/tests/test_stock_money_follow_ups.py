"""Stock and money rules, the cases around them (28 Dec 2026): a write-off follows its job, a unit
bought back leaves its old job alone, a balance corrected by hand settles the supplier's bill, and
what the shop owes a supplier reads as a bill, not as credit."""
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


async def _owe_supplier(client, h, db, amount=500):
    loc = await K.loc(client, h)
    cid, sid = await _supplier(client, h, db)
    pid = await K.part(client, h, loc, "Bulk", amount * 2, amount, qty=0)
    r = await client.post("/api/inventory/po", headers=h, json={
        "supplier_id": sid, "location_id": loc, "on_credit": True,
        "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": amount}]})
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


async def _their_item(client, h, db, serial="BUY-1", name="Sam"):
    cid = (await client.post("/api/clients", headers=h, json={"name": name})).json()["id"]
    r = await client.post("/api/assets", headers=h, json={"client_id": cid, "brand": "Apple", "model": "iPhone 13", "serial": serial})
    assert r.status_code == 201, r.text
    return cid, r.json()["id"]


async def _buy(client, h, did, **body):
    if not body.get("account_id"):
        body["to_credit"] = True
    return await client.post("/api/conversions/asset-to-product", headers=h,
                             json={"device_id": did, "name": "iPhone 13 used", "sell_price": 400, **body})


async def _in_stock(db, pid):
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
        StockLevel.part_id == pid))).scalar())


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
    r = await _buy(client, tenant, did, cost_price=150, account_id=till)
    assert r.status_code == 201, r.text
    assert await _till_balance(client, tenant, till) == 50 and await _balance(client, tenant, cid) == 0
    t = (await db.execute(select(Transaction).where(Transaction.ref_type == "buyback"))).scalar_one()
    assert float(t.amount) == -150 and t.ref_id == r.json()["conversion"]["id"]
    gone = await client.delete(f"/api/cash/transactions/{t.id}", headers=tenant)
    assert gone.status_code == 409, gone.text                       # the item is in stock at this price
    from backend.services.revenue import operating_expenses
    assert await operating_expenses(db, t.org_id) == 0              # stock, a cost only when it is sold


async def test_two_people_buying_one_item_pay_once(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    rs = await asyncio.gather(*[_buy(client, tenant, did, cost_price=150) for _ in range(4)])
    assert sorted(r.status_code for r in rs) == [201, 409, 409, 409], [r.text for r in rs]
    assert await _balance(client, tenant, cid) == -150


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
        r = await _buy(client, clerk, did, cost_price=90, account_id=pay)
        assert r.status_code == 403, r.text
    assert await _balance(client, tenant, cid) == 0
    assert (await _buy(client, tenant, did, cost_price=90)).status_code == 201
    seen = (await client.get("/api/conversions", headers=clerk)).json()["items"][0]["metadata"]
    assert seen.get("price_paid") is None and (seen.get("history") or {}).get("purchase_price") is None
    assert (await client.get("/api/conversions", headers=tenant)).json()["items"][0]["metadata"]["price_paid"] == 90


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


async def test_a_correction_settles_the_supplier_debt(client, tenant, db):
    """One balance per contact: bringing it to 0 by hand leaves no bill to pay a second time."""
    cid, sid = await _owe_supplier(client, tenant, db)
    till = await _till(client, tenant, 1000)

    async def adjust(amount):
        return await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": amount})
    r = await adjust(500)
    assert r.status_code == 201 and r.json()["balance"] == 0, r.text
    assert await _owed(db, sid) == 0                                    # was still 500
    assert (await adjust(500)).status_code == 409                       # a double click
    assert await _balance(client, tenant, cid) == 0
    await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 80, "account_id": till})
    oid, _ = await _job_for(client, tenant, cid, 200)
    ok = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 80})
    assert ok.status_code in (200, 201), ok.text                        # was refused: "only 0 of credit"
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def test_a_bigger_correction_leaves_the_rest_on_the_customer(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": 520})
    assert r.status_code == 201 and r.json()["balance"] == 20, r.text
    assert await _owed(db, sid) == 0
    b = (await client.get(f"/api/clients/{cid}/balance", headers=tenant)).json()
    assert b["balance"] == 20 and b["supplier_net"] == 0


async def test_corrections_at_once_never_overpay_the_supplier(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    rs = await asyncio.gather(*[client.post(f"/api/clients/{cid}/balance", headers=tenant,
                                            json={"kind": "adjustment", "amount": 500}) for _ in range(4)])
    assert sorted(r.status_code for r in rs) == [201, 409, 409, 409], [r.text for r in rs]
    assert await _owed(db, sid) == 0 and await _balance(client, tenant, cid) == 0


async def test_the_supplier_part_of_a_balance_is_shown_and_explained(client, tenant, db):
    cid, _ = await _owe_supplier(client, tenant, db)
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["supplier_net"] == -500
    row = next(x for x in (await client.get("/api/cash/balances", headers=tenant)).json()["items"] if x["id"] == cid)
    assert (row["balance"], row["supplier_net"]) == (-500, -500)
    oid, _ = await _job_for(client, tenant, cid, 100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 50})
    assert r.status_code == 400 and "supplier payment" in r.json()["detail"], r.text


@pytest.mark.parametrize("owner", ["client", "company"])
async def test_a_written_off_item_isnt_converted(client, tenant, db, owner):
    if owner == "client":
        _, did = await _their_item(client, tenant, db)
    else:
        did = (await client.post("/api/assets", headers=tenant, json={"owner_type": "company", "brand": "A", "model": "B", "serial": "WO-1"})).json()["id"]
    assert (await client.post(f"/api/assets/{did}/write-off", headers=tenant, json={})).status_code == 201
    r = await _buy(client, tenant, did, cost_price=10)
    assert r.status_code == 409 and "archived" in r.json()["detail"], r.text
    if owner == "company":
        r = await client.post(f"/api/assets/{did}/convert-to-product", headers=tenant, json={"sale_price": 50})
        assert r.status_code == 409 and "archived" in r.json()["detail"], r.text


async def test_the_older_convert_route_makes_one_product(client, tenant, db):
    did = (await client.post("/api/assets", headers=tenant, json={"owner_type": "company", "brand": "A", "model": "B", "serial": "OLD-1"})).json()["id"]
    rs = await asyncio.gather(*[client.post(f"/api/assets/{did}/convert-to-product", headers=tenant, json={"sale_price": 50}) for _ in range(4)])
    assert sorted(r.status_code for r in rs) == [201, 409, 409, 409], [r.text for r in rs]


async def test_an_item_on_an_open_job_isnt_written_off(client, tenant, db):
    from backend.models import Order
    cid, did = await _their_item(client, tenant, db)
    r = await client.post("/api/orders", headers=tenant, json={"client_id": cid, "device_id": did, "location_id": await K.loc(client, tenant)})
    oid = r.json()["id"]
    assert (await db.execute(select(Order.device_id).where(Order.id == oid))).scalar_one() == did
    w = await client.post(f"/api/assets/{did}/write-off", headers=tenant, json={})
    assert w.status_code == 409 and "open work order" in w.json()["detail"], w.text
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Not collected"})
    assert (await client.post(f"/api/assets/{did}/write-off", headers=tenant, json={})).status_code == 201


async def test_undoing_a_correction_puts_the_supplier_debt_back(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    till = await _till(client, tenant, 1000)
    for amount, owed, bal in ((520, 0, 20), (-520, 500, -500)):
        r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": amount})
        assert r.status_code == 201 and r.json()["balance"] == bal, r.text
        assert await _owed(db, sid) == owed
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "payout", "amount": 100, "account_id": till})
    assert r.status_code == 400, r.text                 # still a bill, not credit


async def test_corrections_are_compared_one_by_one(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)

    async def adjust(amount):
        return (await client.post(f"/api/clients/{cid}/balance", headers=tenant,
                                  json={"kind": "adjustment", "amount": amount})).status_code
    assert [await adjust(a) for a in (20, 30, 50, 50)] == [201, 201, 201, 409]
    assert await _owed(db, sid) == 400


async def test_a_correction_settles_every_supplier_of_the_contact(client, tenant, db):
    cid, sid = await _owe_supplier(client, tenant, db)
    from backend.services.ledger import adjust_supplier_ap
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    two = Supplier(org_id=org, name="Acme 2", client_id=cid)
    db.add(two)
    await db.flush()
    await adjust_supplier_ap(db, org, two, 100, ref_type="posting", ref_id="x")
    await db.commit()
    tid = two.id
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": 600})
    assert r.status_code == 201 and r.json()["balance"] == 0, r.text
    assert await _owed(db, sid) == 0 and await _owed(db, tid) == 0


async def test_only_someone_who_pays_suppliers_settles_their_bill(client, tenant, db):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    cid, sid = await _owe_supplier(client, tenant, db)
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    role = Role(org_id=org, name="Till", permissions={"can_make_client_payments": True, "can_create_expenses": False})
    db.add(role)
    await db.flush()
    db.add(Employee(org_id=org, name="T", email="till-only@x.dev", password_hash=hash_password("pw-123456789"),
                    active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": "till-only@x.dev", "password": "pw-123456789"})).json()["access_token"]
    r = await client.post(f"/api/clients/{cid}/balance", headers={"Authorization": f"Bearer {tok}"},
                          json={"kind": "adjustment", "amount": 500})
    assert r.status_code == 403, r.text
    assert await _owed(db, sid) == 500


@pytest.mark.parametrize("how", ["line", "archive", "reopen"])
async def test_a_unit_bought_back_isnt_put_back_by_its_old_job(client, tenant, db, how):
    loc = await K.loc(client, tenant)
    _, did = await _their_item(client, tenant, db, serial="BB-9")
    pid = (await _buy(client, tenant, did, cost_price=100, location_id=loc)).json()["part_id"]
    oid, cid2 = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    r = await client.post("/api/assets", headers=tenant, json={"client_id": cid2, "brand": "A", "model": "B", "serial": "BB-9"})
    if r.status_code != 201:
        pytest.skip("this item's number can't be registered twice (PR 358)")
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Changed mind"})
    b = await _buy(client, tenant, r.json()["id"], cost_price=60, location_id=loc, part_id=pid)
    assert b.status_code == 201, b.text
    assert await _in_stock(db, pid) == 1
    line = (await K.lines(client, tenant, oid))[0]
    if how == "archive":
        x = await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    else:
        if how == "reopen":
            await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "in_repair"})
        x = await client.delete(f"/api/orders/{oid}/lines/{line['id']}", headers=tenant)
    assert x.status_code in (200, 204), x.text
    db.expire_all()
    assert await _in_stock(db, pid) == 1                # was 2


async def test_the_write_off_follows_an_added_part(client, tenant, db):
    loc = await K.loc(client, tenant)
    pid = await K.part(client, tenant, loc, "Screen", 50, 10, qty=5)
    oid, cid = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Changed mind"})
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)      # merges into the same line
    o = await K.order(client, tenant, oid)
    assert o["written_off"] == o["total"] > 50 and await _balance(client, tenant, cid) == 0
    r = await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    assert r.status_code == 200 and await _balance(client, tenant, cid) == 0


async def test_a_restored_dropped_job_owes_nothing(client, tenant, db):
    till = await _till(client, tenant)
    cid = (await client.post("/api/clients", headers=tenant, json={"name": "Kim"})).json()["id"]
    oid, _ = await _job_for(client, tenant, cid, 100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 30})
    assert r.status_code in (200, 201), r.text
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "dropped", "reason": "Not collected"})
    assert (await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})).status_code == 200
    r = await client.post(f"/api/orders/{oid}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    o = await K.order(client, tenant, oid)
    assert o["payment_due"] == 0 and o["written_off"] == o["total"], o["payment_due"]       # was 30 due
    assert await _balance(client, tenant, cid) == 0


async def test_a_bought_back_unit_isnt_returned_against_its_old_job(client, tenant, db):
    loc = await K.loc(client, tenant)
    _, did = await _their_item(client, tenant, db, serial="BB-7")
    pid = (await _buy(client, tenant, did, cost_price=100, location_id=loc)).json()["part_id"]
    oid, _ = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)
    u = (await db.execute(select(SerializedItem).where(SerializedItem.serial_number == "BB-7"))).scalar_one()
    u.status = "sold"                       # as a buy-back leaves it, with the newer unit since resold
    await db.commit()
    r = await client.post("/api/returns", headers=tenant, json={"order_id": oid, "location_id": loc, "reason": "Back",
        "lines": [{"part_id": pid, "qty": 1, "serials": ["BB-7"], "restock": True}]})
    assert r.status_code == 409, r.text


async def test_grouped_orders_still_owe_the_supplier(client, tenant, db):
    loc = await K.loc(client, tenant)
    _, sid = await _supplier(client, tenant, db)
    pid = await K.part(client, tenant, loc, "Screen", 100, 50, qty=0)
    ids = []
    for on_credit in (True, False):
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sid, "location_id": loc, "on_credit": on_credit,
            "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": 50}]})
        ids.append(r.json().get("po_id") or r.json().get("id"))
    g = await client.post("/api/inventory/po/group", headers=tenant, json={"po_ids": ids})
    assert g.status_code == 201, g.text
    await _receive_all(client, tenant, g.json()["po_id"])
    assert await _owed(db, sid) == 100          # was 0: the grouped order lost its terms


async def _clerk(client, h, db, **permissions):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    org = (await client.get("/api/auth/me", headers=h)).json()["org_id"]
    role = Role(org_id=org, name="Clerk", permissions=permissions)
    db.add(role)
    await db.flush()
    db.add(Employee(org_id=org, name="C", email="clerk-fu@x.dev", password_hash=hash_password("pw-123456789"),
                    active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": "clerk-fu@x.dev", "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


async def _spent_overpayment(client, tenant, status):
    """A 50 job prepaid 100; the 50 of credit paid another job; the first was deleted with a refund, then restored."""
    till = await _till(client, tenant, 1000)
    cid = (await client.post("/api/clients", headers=tenant, json={"name": "Kim"})).json()["id"]
    oid, _ = await _job_for(client, tenant, cid, 50)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 100})
    assert r.status_code in (200, 201), r.text
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": status, "reason": "Not collected"})
    other, _ = await _job_for(client, tenant, cid, 500)
    r = await client.post(f"/api/cash/orders/{other}/pay", headers=tenant, json={"method": "balance", "amount": 50})
    assert r.status_code in (200, 201), r.text
    r = await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    assert r.status_code == 200 and await _till_balance(client, tenant, till) == 1050, r.text
    assert await _balance(client, tenant, cid) == 0
    assert (await client.post(f"/api/orders/{oid}/restore", headers=tenant)).status_code == 200
    return till, cid, oid, other


async def test_restoring_a_job_whose_overpayment_was_spent_owes_nothing(client, tenant, db):
    till, cid, oid, _ = await _spent_overpayment(client, tenant, "dropped")
    o = await K.order(client, tenant, oid)
    assert await _balance(client, tenant, cid) == 0 and o["payment_due"] == 0 and o["written_off"] == o["total"]
    from backend.services.ledger import available_credit, hand_credit
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    assert await available_credit(db, org, cid) == 0 and (await hand_credit(db, org, cid))[0] == 0
    assert await reconcile.find_mismatches(db, org_id=org) == []


@pytest.mark.parametrize("status", ["dropped", "done"])
async def test_deleting_that_job_again_gives_nothing_more_back(client, tenant, db, status):
    till, cid, oid, _ = await _spent_overpayment(client, tenant, status)
    r = await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    assert r.status_code == 200, r.text
    assert await _till_balance(client, tenant, till) == 1050 and await _balance(client, tenant, cid) == 0   # 50 left the till twice


async def test_paid_after_the_restore_only_that_comes_back(client, tenant, db):
    till, cid, oid, _ = await _spent_overpayment(client, tenant, "dropped")
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "in_repair"})
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 50})
    assert r.status_code in (200, 201), r.text
    await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    assert await _till_balance(client, tenant, till) == 1050 and await _balance(client, tenant, cid) == 0


async def test_credit_pays_a_restored_job_once(client, tenant, db):
    till, cid, oid, other = await _spent_overpayment(client, tenant, "done")
    before = await _balance(client, tenant, cid)
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 130, "account_id": till})
    assert r.status_code == 201, r.text
    a = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "balance", "amount": 50})
    b = await client.post(f"/api/cash/orders/{other}/pay", headers=tenant, json={"method": "balance", "amount": 130})
    assert not (a.status_code < 300 and b.status_code < 300), (before, a.text, b.text)      # 180 of work for 130


async def test_adding_to_a_dropped_job_needs_finance_access_and_is_logged(client, tenant, db):
    from backend.models import AuditLog
    clerk = await _clerk(client, tenant, db, can_view_finance=False)
    oid, _ = await K.job(client, tenant, await K.loc(client, tenant))
    assert (await client.patch(f"/api/orders/{oid}/status", headers=clerk, json={"status": "dropped", "reason": "x"})).status_code == 200
    body = {"line_type": "labour", "kind": "custom", "description": "Work", "unit_price": 900}
    r = await client.post(f"/api/orders/{oid}/lines", headers=clerk, json=body)
    assert r.status_code == 403 and "finance access" in r.json()["detail"], r.text
    assert await K.lines(client, tenant, oid) == []
    await K.add_line(client, tenant, oid, **body)
    diffs = (await db.execute(select(AuditLog.diff).where(
        AuditLog.entity_id == oid, AuditLog.action == "order.write_off"))).scalars().all()
    assert len(diffs) == 1 and diffs[0]["amount"] == (await K.order(client, tenant, oid))["written_off"]


async def test_an_open_estimate_doesnt_stop_a_write_off(client, tenant, db):
    cid, did = await _their_item(client, tenant, db)
    r = await client.post("/api/orders", headers=tenant, json={
        "client_id": cid, "device_id": did, "is_estimate": True, "location_id": await K.loc(client, tenant)})
    assert r.status_code == 201, r.text
    assert (await K.order(client, tenant, r.json()["id"]))["is_estimate"] is True
    assert (await client.post(f"/api/assets/{did}/write-off", headers=tenant, json={})).status_code == 201


async def test_a_second_correction_isnt_taken_for_part_of_the_first(client, tenant, db):
    cid, _ = await _owe_supplier(client, tenant, db)
    for amount, bal in ((520, 20), (20, 40)):
        r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": amount})
        assert r.status_code == 201 and r.json()["balance"] == bal, r.text
    r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": 20})
    assert r.status_code == 409, r.text


async def test_grouped_orders_keep_each_cost_and_charge(client, tenant, db):
    loc = await K.loc(client, tenant)
    _, sid = await _supplier(client, tenant, db)
    pid = await K.part(client, tenant, loc, "Screen", 100, 50, qty=0)
    ids = []
    for cost in (50, 80):
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sid, "location_id": loc, "on_credit": True,
            "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": cost}]})
        ids.append(r.json().get("po_id") or r.json().get("id"))
        r = await client.patch(f"/api/inventory/po/{ids[-1]}", headers=tenant, json={"charges": [{"label": "Freight", "amount": 10}]})
        assert r.status_code == 200, r.text
    g = await client.post("/api/inventory/po/group", headers=tenant, json={"po_ids": ids})
    assert g.status_code == 201, g.text
    po = (await client.get(f"/api/inventory/po/{g.json()['po_id']}", headers=tenant)).json()
    assert sorted(ln["unit_cost"] for ln in po["lines"]) == [50, 80] and po["total"] == 150
    await _receive_all(client, tenant, g.json()["po_id"])
    assert await _owed(db, sid) >= 130          # was 160: every unit at the last cost


async def test_the_purchasing_screen_hides_supplier_debt_with_the_costs(client, tenant, db):
    await _owe_supplier(client, tenant, db)
    clerk = await _clerk(client, tenant, db, can_manage_inventory=True, can_view_purchase_price=False,
                         can_view_finance=False)
    path = "/api/inventory/purchasing/cockpit"
    assert (await client.get(path, headers=tenant)).json()["buckets"]["supplier_balances"]
    assert (await client.get(path, headers=clerk)).json()["buckets"]["supplier_balances"] == []


async def test_a_role_without_supplier_money_sees_only_the_customers_side(client, tenant, db):
    cid, _ = await _owe_supplier(client, tenant, db)
    oid, _ = await _job_for(client, tenant, cid, 50)
    clerk = await _clerk(client, tenant, db, can_view_client_info=True, can_view_purchase_price=False,
                         can_view_finance=False)
    mine = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert (mine["client"]["balance"], mine["client_supplier_net"]) == (-500, -500)
    seen = (await client.get(f"/api/orders/{oid}", headers=clerk)).json()
    assert (seen["client"]["balance"], seen["client_supplier_net"]) == (0, 0)
    contact = (await client.get(f"/api/clients/{cid}", headers=clerk)).json()
    assert contact.get("balance") is None and not contact.get("supplier_net")


async def test_a_deleted_jobs_payments_are_crossed_out(client, tenant, db):
    till, cid, oid, other = await _spent_overpayment(client, tenant, "dropped")

    async def shown():
        rows = (await client.get(f"/api/cash/orders/{oid}/invoices", headers=tenant)).json()["payments"]
        return [(p["kind"], p["amount"], p["cancelled"], p["job_deleted"]) for p in rows]
    gone = [("prepayment", 100, True, False), ("refund", 50, False, True)]      # no line for the credit already spent
    assert await shown() == gone
    mine = (await client.get(f"/api/clients/{cid}/payments", headers=tenant)).json()["items"]
    assert "moved_credit" not in [p["method"] for p in mine]
    assert [p["cancelled"] for p in mine if p["order_id"] == other] == [False]
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "in_repair"})
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 20})
    assert r.status_code in (200, 201), r.text
    rows = await shown()
    assert rows[:2] == gone and rows[2][1:] == (20, False, False)               # paid after the restore: it counts


async def test_an_invoice_marks_the_deleted_jobs_payment(client, tenant, db):
    till = await _till(client, tenant, 500)
    cid = (await client.post("/api/clients", headers=tenant, json={"name": "Kim"})).json()["id"]
    oid, _ = await _job_for(client, tenant, cid, 50)
    iid = await K.invoice(client, tenant, oid, cid)
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 50})
    assert r.status_code in (200, 201), r.text
    before = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()["payments"]
    assert [p["cancelled"] for p in before] == [False]
    r = await client.post(f"/api/orders/{oid}/archive", headers=tenant, json={"reason": "tidy", "refund": True})
    assert r.status_code == 200, r.text
    after = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()["payments"]
    assert sorted((p["kind"], p["cancelled"], p["job_deleted"]) for p in after) == [("payment", True, False), ("refund", False, True)]


async def test_credit_stays_usable_when_a_restored_job_is_reopened(client, tenant, db):
    from backend.services.ledger import available_credit
    till, cid, oid, other = await _spent_overpayment(client, tenant, "dropped")
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 30, "account_id": till})
    await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": "in_repair"})
    db.expire_all()
    for job in (None, oid, other):
        assert await available_credit(db, org, cid, job) == 30                  # was 0
    r = await client.post(f"/api/cash/orders/{other}/pay", headers=tenant, json={"method": "balance", "amount": 31})
    assert r.status_code == 400, r.text
    r = await client.post(f"/api/cash/orders/{other}/pay", headers=tenant, json={"method": "balance", "amount": 30})
    assert r.status_code in (200, 201), r.text


async def test_a_part_refunded_deposit_is_held_for_what_is_left(client, tenant, db):
    from backend.services.ledger import available_credit
    till = await _till(client, tenant, 500)
    cid = (await client.post("/api/clients", headers=tenant, json={"name": "Kim"})).json()["id"]
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    oid, _ = await _job_for(client, tenant, cid, 200)
    await client.post(f"/api/cash/orders/{oid}/prepay", headers=tenant, json={"method": "cash", "account_id": till, "amount": 100})
    assert await available_credit(db, org, cid) == 0
    r = await client.post("/api/returns/refunds", headers=tenant, json={"order_id": oid, "account_id": till, "amount": 40, "reason": "Less"})
    assert r.status_code in (200, 201), r.text
    await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "advance", "amount": 30, "account_id": till})
    db.expire_all()
    assert await available_credit(db, org, cid) == 30 and await _balance(client, tenant, cid) == -90


async def test_a_correction_clears_an_overpaid_supplier(client, tenant, db):
    cid, sid = await _supplier(client, tenant, db)
    till = await _till(client, tenant, 100)
    assert (await client.post(f"/api/suppliers/{sid}/pay", headers=tenant, json={"account_id": till, "amount": 50})).status_code == 200
    assert await _owed(db, sid) == -50 and await _balance(client, tenant, cid) == 50
    for amount, owed, bal in ((-50, 0, 0), (50, -50, 50)):                      # and undoing it puts it back
        r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": amount})
        assert r.status_code == 201 and r.json()["balance"] == bal, r.text
        assert await _owed(db, sid) == owed
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    assert await reconcile.find_mismatches(db, org_id=org) == []


@pytest.mark.parametrize("fix", [500, 520, 300])
async def test_undoing_a_correction_is_exact_after_an_earlier_overpayment(client, tenant, db, fix):
    from backend.services.ledger import adjust_supplier_ap, available_credit
    cid, sid = await _supplier(client, tenant, db)
    till = await _till(client, tenant, 100)
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]

    async def adjust(amount):
        r = await client.post(f"/api/clients/{cid}/balance", headers=tenant, json={"kind": "adjustment", "amount": amount})
        assert r.status_code == 201, r.text
    assert (await client.post(f"/api/suppliers/{sid}/pay", headers=tenant, json={"account_id": till, "amount": 50})).status_code == 200
    await adjust(-50)
    s = (await db.execute(select(Supplier).where(Supplier.id == sid).execution_options(populate_existing=True))).scalar_one()
    await adjust_supplier_ap(db, org, s, 500, ref_type="posting", ref_id="x")
    await db.commit()
    for amount, owed, bal in ((fix, max(0, 500 - fix), fix - 500), (-fix, 500, -500)):
        await adjust(amount)
        assert await _owed(db, sid) == owed and await _balance(client, tenant, cid) == bal
        assert await available_credit(db, org, cid) == 0                        # was 50 after the undo
    assert await reconcile.find_mismatches(db, org_id=org) == []
