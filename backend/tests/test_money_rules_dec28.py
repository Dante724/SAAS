"""Money rules found wrong in the check against Orderry, 28 Dec 2026: cash moved to the safe made the
drawer read short, a paid sale or job could be deleted without the refund right or an open drawer,
a deleted job's credit counted twice after a restore, and orders Tekly drafts never owed the supplier."""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, PurchaseOrder
from backend.tests.test_p1_money_audit import _acct, _balance, _client, _income, _job, _loc, _staff

pytestmark = pytest.mark.asyncio


def _key(h):
    return {**h, "Idempotency-Key": uuid.uuid4().hex}


async def _open(client, h, opening=0):
    r = await client.post("/api/finance/shifts/open", json={"location_id": await _loc(client, h),
                                                            "opening_float": opening}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def _close(client, h, shift, counted):
    r = await client.post(f"/api/finance/shifts/{shift}/close", json={"closing_float": counted}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _sale(client, h, acc, price=100):
    r = await client.post("/api/sales", json={"account_id": acc, "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": price}]}, headers=_key(h))
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _move_cash(client, h, a, b, amount):
    r = await client.post("/api/cash/transfer", json={"from_account_id": a, "to_account_id": b, "amount": amount},
                          headers=_key(h))
    assert r.status_code in (200, 201), r.text


# ── cash moved between cashboxes ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("other", ["cash", "cashless"])
async def test_a_drop_into_the_safe_or_bank_leaves_the_drawer_right(client, tenant, other):
    till, safe = await _acct(client, tenant, "Till"), await _acct(client, tenant, "Safe", other)
    shift = await _open(client, tenant, 100)
    await _sale(client, tenant, till, 200)
    await _move_cash(client, tenant, till, safe, 150)
    body = await _close(client, tenant, shift, 150)
    assert (body["expected_cash"], body["discrepancy"]) == (150.0, 0.0), body


async def test_change_brought_from_the_safe_is_in_the_drawer(client, tenant):
    till, safe = await _acct(client, tenant, "Till"), await _acct(client, tenant, "Safe")
    await _income(client, tenant, safe, 500)
    await _sale(client, tenant, till, 20)            # the till is the one that takes customers' money
    shift = await _open(client, tenant, 20)
    await _move_cash(client, tenant, safe, till, 80)
    body = await _close(client, tenant, shift, 100)
    assert (body["expected_cash"], body["discrepancy"]) == (100.0, 0.0), body


async def test_the_drawer_at_the_shop_is_told_from_a_company_wide_safe(client, tenant):
    r = await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash",
                                                      "location_id": await _loc(client, tenant)}, headers=tenant)
    till, safe = r.json()["id"], await _acct(client, tenant, "Safe")
    shift = await _open(client, tenant, 0)
    await _income(client, tenant, till, 60)
    await _move_cash(client, tenant, till, safe, 50)
    assert (await _close(client, tenant, shift, 10))["discrepancy"] == 0.0


async def test_a_deleted_transfer_is_out_of_the_count_again(client, tenant):
    till, safe = await _acct(client, tenant, "Till"), await _acct(client, tenant, "Safe")
    await _income(client, tenant, till, 100)   # H-21: a transfer can't overdraw; fund the till first
    shift = await _open(client, tenant, 100)    # (before the shift, so this income isn't in its expected cash)
    await _move_cash(client, tenant, till, safe, 40)
    items = (await client.get(f"/api/cash/transactions?account_id={till}", headers=tenant)).json()["items"]
    tid = next(t["id"] for t in items if t["txn_type"] == "transfer")
    assert (await client.delete(f"/api/cash/transactions/{tid}?reason=x", headers=tenant)).status_code == 200
    assert (await _close(client, tenant, shift, 100))["expected_cash"] == 100.0


# ── deleting a paid sale ────────────────────────────────────────────────────────────────────────
async def test_deleting_a_paid_sale_needs_the_refund_right(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    sale = await _sale(client, tenant, till)
    staff = await _staff(client, tenant, deny=("can_refund_cash",))
    r = await client.delete(f"/api/sales/{sale}", headers=staff)
    assert r.status_code == 403, r.text
    assert await _balance(db, till) == 100.0
    assert (await client.delete(f"/api/sales/{sale}", headers=tenant)).status_code == 200
    assert await _balance(db, till) == 0.0


async def test_deleting_a_cash_sale_needs_an_open_drawer_and_comes_out_of_todays(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    first = await _open(client, tenant, 50)
    sale = await _sale(client, tenant, till, 100)
    assert (await _close(client, tenant, first, 150))["discrepancy"] == 0.0
    r = await client.delete(f"/api/sales/{sale}", headers=tenant)
    assert r.status_code == 409 and "drawer" in r.json()["detail"], r.text
    assert await _balance(db, till) == 100.0
    today = await _open(client, tenant, 150)
    assert (await client.delete(f"/api/sales/{sale}", headers=tenant)).status_code == 200
    body = await _close(client, tenant, today, 50)
    assert (body["expected_cash"], body["discrepancy"]) == (50.0, 0.0), body


async def test_deleting_a_sale_from_the_same_drawer_is_counted_once(client, tenant):
    till = await _acct(client, tenant, "Till")
    shift = await _open(client, tenant, 50)
    sale = await _sale(client, tenant, till, 100)
    assert (await client.delete(f"/api/sales/{sale}", headers=tenant)).status_code == 200
    assert (await _close(client, tenant, shift, 50))["expected_cash"] == 50.0


async def test_an_unpaid_or_card_sale_can_be_deleted_with_the_drawer_closed(client, tenant):
    till, card = await _acct(client, tenant, "Till"), await _acct(client, tenant, "Card", "card")
    await _close(client, tenant, await _open(client, tenant), 0)
    assert till
    assert (await client.delete(f"/api/sales/{await _sale(client, tenant, card)}", headers=tenant)).status_code == 200
    assert (await client.delete(f"/api/sales/{await _sale(client, tenant, None)}", headers=tenant)).status_code == 200


# ── deleting a paid job ─────────────────────────────────────────────────────────────────────────
async def _archive(client, h, oid):
    return await client.post(f"/api/orders/{oid}/archive", json={"reason": "x", "refund": True}, headers=h)


async def test_deleting_a_paid_job_needs_the_refund_right_and_an_open_drawer(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    first = await _open(client, tenant)
    oid = await _job(client, tenant, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": till, "amount": 100},
                          headers=_key(tenant))
    assert r.status_code == 200, r.text
    staff = await _staff(client, tenant, deny=("can_refund_cash",))
    assert (await _archive(client, staff, oid)).status_code == 403
    await _close(client, tenant, first, 100)
    assert (await _archive(client, tenant, oid)).status_code == 409
    assert await _balance(db, till) == 100.0
    today = await _open(client, tenant, 100)
    assert (await _archive(client, tenant, oid)).status_code == 200
    assert await _balance(db, till) == 0.0
    assert (await _close(client, tenant, today, 0))["discrepancy"] == 0.0


async def _credit_paid_job(client, h, till):
    cid = await _client(client, h)
    r = await client.post(f"/api/clients/{cid}/balance", json={"kind": "advance", "amount": 100, "account_id": till},
                          headers=_key(h))
    assert r.status_code == 201, r.text
    oid = await _job(client, h, cid, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "balance", "amount": 100}, headers=_key(h))
    assert r.status_code == 200, r.text
    return cid, oid


async def test_a_restored_job_does_not_keep_credit_it_gave_back(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    cid, oid = await _credit_paid_job(client, tenant, till)
    for _ in range(2):              # delete, restore, pay again: the same every time
        r = await _archive(client, tenant, oid)
        assert r.status_code == 200 and r.json()["refunded"] == 0.0, r.text
        db.expire_all()
        assert float((await db.execute(select(Client.balance).where(Client.id == cid))).scalar_one()) == -100.0
        assert (await client.post(f"/api/orders/{oid}/restore", headers=tenant)).status_code == 200
        ctx = (await client.get(f"/api/cash/orders/{oid}/payment-context", headers=tenant)).json()
        assert (ctx["already_paid"], ctx["remaining"]) == (0.0, 100.0), ctx
        r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "balance", "amount": 100},
                              headers=_key(tenant))
        assert r.status_code == 200, r.text
    assert await _balance(db, till) == 100.0


async def test_cash_paid_after_a_restore_still_comes_back(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    _, oid = await _credit_paid_job(client, tenant, till)
    assert (await _archive(client, tenant, oid)).status_code == 200
    assert (await client.post(f"/api/orders/{oid}/restore", headers=tenant)).status_code == 200
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": till, "amount": 100},
                          headers=_key(tenant))
    assert r.status_code == 200, r.text
    r = await _archive(client, tenant, oid)
    assert r.status_code == 200 and r.json()["refunded"] == 100.0, r.text
    assert await _balance(db, till) == 100.0


# ── purchase orders Tekly drafts ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("first, second, want", [(False, True, True), (True, False, True), (False, False, False)])
async def test_merged_orders_still_owe_the_supplier(client, tenant, db, first, second, want):
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    part = (await client.post("/api/inventory/parts", json={"name": "Screen", "cost_price": 5}, headers=tenant)).json()["id"]
    ids = []
    for credit in (first, second):
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sup, "location_id": await _loc(client, tenant), "on_credit": credit, "draft": True,
            "lines": [{"part_id": part, "qty_ordered": 1, "unit_cost": 5}]})
        assert r.status_code in (200, 201), r.text
        ids.append(r.json()["id"])
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": ids})
    assert r.status_code == 200, r.text
    po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_(ids), PurchaseOrder.status == "draft"))).scalar_one()
    assert bool(po.on_credit) is want


async def test_an_order_raised_from_a_job_owes_the_supplier(client, tenant, db):
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=tenant, json={
        "client_id": await _client(client, tenant), "complaint": "job",
        "lines": [{"line_type": "part", "kind": "product", "description": "Screen", "qty": 1, "unit_price": 20, "cost_price": 8}]})
    r = await client.post(f"/api/orders/{r.json()['id']}/create-po", json={"supplier_id": sup}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert [bool(x) for x in (await db.execute(select(PurchaseOrder.on_credit).where(
        PurchaseOrder.supplier_id == sup))).scalars()] == [True]


@pytest.mark.parametrize("how", ["forecast", "reorder list"])
async def test_orders_drafted_from_the_reorder_screens_owe_the_supplier(client, tenant, db, how):
    loc = await _loc(client, tenant)
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    part = (await client.post("/api/catalog/products", json={"name": "Mover", "cost_price": 5, "sell_price": 12,
                                                             "default_supplier_id": sup}, headers=tenant)).json()["id"]
    await client.post(f"/api/inventory/parts/{part}/adjust", headers=tenant,
                      json={"location_id": loc, "movement_type": "receive", "qty": 10})
    oid = (await client.post("/api/orders", json={"location_id": loc, "complaint": "x"}, headers=tenant)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "part", "kind": "product", "ref_id": part, "description": "Mover", "unit_price": 12, "qty": 8})
    if how == "forecast":
        r = await client.post("/api/inventory/reorder-forecast/create-pos", json={}, headers=tenant)
    else:
        r = await client.post("/api/inventory/reorder-list/draft-pos", headers=tenant,
                              json={"location_id": loc, "items": [{"part_id": part, "qty": 3}]})
    assert r.status_code == 201, r.text
    assert [bool(x) for x in (await db.execute(select(PurchaseOrder.on_credit).where(
        PurchaseOrder.supplier_id == sup))).scalars()] == [True]
