"""Batch 2 — cash / till / cashbox Orderry-parity HIGH findings (deep-test 2026-12-27).

- H-17  A drawer pay-in / pay-out moves the cashbox balance and posts to the books.
- H-21  A transfer can't take a cashbox below zero (atomic overdraw guard).
- H-56  A till sale can't be booked into another branch's cashbox.
- H-58  A cashbox's Access tab (income/expense/transfer) gates EVERY movement — sales,
        refunds and job payments included — not only the Cash page's manual entries.
"""
import uuid

import pytest

ALL = ["balance", "transactions", "income", "transfer_in", "expense", "transfer_out"]


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _accounts(client, h, payment_option=None):
    url = "/api/cash/accounts" + (f"?payment_option={payment_option}" if payment_option else "")
    return (await client.get(url, headers=h)).json()["items"]


async def _cash_account(client, h, location_id):
    for a in await _accounts(client, h, "cash"):
        if a.get("location_id") == location_id:
            return a
    raise AssertionError("no cash account for location")


async def _balance(client, h, account_id):
    for a in await _accounts(client, h):
        if a["id"] == account_id:
            return a.get("balance")
    raise AssertionError("account not listed")


async def _set_actions(client, h, acc, actions):
    r = await client.put(f"/api/cash/accounts/{acc['id']}", json={
        "name": acc["name"], "payment_option": acc["payment_option"],
        "is_company": acc.get("is_company", False), "location_id": acc.get("location_id"),
        "allowed_actions": actions}, headers=h)
    assert r.status_code == 200, r.text


async def _box(client, h, name, actions=None, **extra):
    body = {"name": name, "payment_option": "cash", "is_company": True, **extra}
    if actions is not None:
        body["allowed_actions"] = actions
    r = await client.post("/api/cash/accounts", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _manual(client, h, acc_id, kind, amount):
    return await client.post("/api/cash/transactions",
                             json={"account_id": acc_id, "txn_type": kind, "amount": amount}, headers=h)


async def _product(client, h, location_id, sell=50.0, qty=10):
    pid = (await client.post("/api/inventory/parts", headers=h, json={
        "name": f"Widget {uuid.uuid4().hex[:5]}", "sku": "SKU-" + uuid.uuid4().hex[:6],
        "sell_price": sell, "cost_price": 10.0})).json()["id"]
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=h,
                      json={"location_id": location_id, "qty": qty, "movement_type": "receive"})
    return pid


async def _sale(client, h, pid, account_id, price=50.0):
    return await client.post("/api/sales", headers=h, json={
        "lines": [{"kind": "product", "ref_id": pid, "qty": 1, "unit_price": price}],
        "account_id": account_id, "cash_tendered": price, "expected_due": price})


# ─────────────────────────── H-58 ───────────────────────────

@pytest.mark.asyncio
async def test_h58_income_off_blocks_a_till_sale(client, tenant):
    """A cashbox with Income unticked must refuse a POS sale into it, not only a manual pay-in."""
    loc = await _loc(client, tenant)
    till = await _cash_account(client, tenant, loc)
    await _set_actions(client, tenant, till, [a for a in ALL if a != "income"])
    pid = await _product(client, tenant, loc)
    r = await _sale(client, tenant, pid, till["id"])
    assert r.status_code == 403, r.text
    assert "income" in r.json()["detail"].lower()
    # nothing landed in the cashbox
    assert (await _balance(client, tenant, till["id"])) in (0, 0.0)


@pytest.mark.asyncio
async def test_h58_expense_off_blocks_a_job_refund(client, tenant):
    """A cashbox with Expense unticked must refuse paying a job overpayment back out of it."""
    loc = await _loc(client, tenant)
    till = await _cash_account(client, tenant, loc)
    cid = (await client.post("/api/clients", json={"name": "Pat"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc},
                             headers=tenant)).json()["id"]
    await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100}, headers=tenant)
    # prepay 150 (income allowed) → 50 overpaid
    r = await client.post(f"/api/cash/orders/{oid}/prepay",
                          json={"amount": 150, "account_id": till["id"], "method": "cash"}, headers=tenant)
    assert r.status_code == 201, r.text
    await _set_actions(client, tenant, till, [a for a in ALL if a != "expense"])
    back = await client.post(f"/api/cash/orders/{oid}/refund",
                             json={"amount": 50, "account_id": till["id"], "method": "cash"}, headers=tenant)
    assert back.status_code == 403, back.text
    assert "expense" in back.json()["detail"].lower()


# ─────────────────────────── H-17 ───────────────────────────

@pytest.mark.asyncio
async def test_h17_drawer_payout_moves_the_cashbox_and_the_books(client, tenant):
    """A 50 pay-out must leave the till's cashbox balance and show as an expense in the books."""
    loc = await _loc(client, tenant)
    till = await _cash_account(client, tenant, loc)
    sid = (await client.post("/api/finance/shifts/open",
                             json={"location_id": loc, "opening_float": 200}, headers=tenant)).json()["id"]
    # a cash sale of 60 into the till (books now 60)
    pid = await _product(client, tenant, loc)
    assert (await _sale(client, tenant, pid, till["id"], price=60)).status_code == 201
    before = await _balance(client, tenant, till["id"])
    assert before == 60.0

    r = await client.post(f"/api/finance/shifts/{sid}/movement",
                          json={"direction": "out", "amount": 50, "note": "coffee"}, headers=tenant)
    assert r.status_code == 201, r.text
    after = await _balance(client, tenant, till["id"])
    assert after == 10.0, f"pay-out didn't move the till balance: {before} -> {after}"

    # it shows as an expense in the books
    rows = (await client.get(f"/api/cash/transactions?account_id={till['id']}&limit=200",
                             headers=tenant)).json()["items"]
    payout = [t for t in rows if t["txn_type"] == "expense" and abs(t["amount"]) == 50.0]
    assert payout, f"no 50 expense booked for the pay-out: {[t['txn_type'] for t in rows]}"

    # pay-in puts money back
    r = await client.post(f"/api/finance/shifts/{sid}/movement",
                          json={"direction": "in", "amount": 25, "note": "change"}, headers=tenant)
    assert r.status_code == 201, r.text
    assert (await _balance(client, tenant, till["id"])) == 35.0


@pytest.mark.asyncio
async def test_h17_payout_not_double_counted_at_close(client, tenant):
    """The books posting for a pay-out must not also be re-counted in the drawer's expected cash."""
    loc = await _loc(client, tenant)
    sid = (await client.post("/api/finance/shifts/open",
                             json={"location_id": loc, "opening_float": 200}, headers=tenant)).json()["id"]
    await client.post(f"/api/finance/shifts/{sid}/movement",
                      json={"direction": "out", "amount": 30, "note": "bank run"}, headers=tenant)
    # expected = 200 opening - 30 pay-out = 170 (NOT 140 — the books leg must not double count)
    r = await client.post(f"/api/finance/shifts/{sid}/close?closing_float=170", headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["expected_cash"] == 170.0, r.json()


# ─────────────────────────── H-21 ───────────────────────────

@pytest.mark.asyncio
async def test_h21_overdraw_guard_is_atomic(client, tenant, db):
    """Two withdrawals that both read the same balance can't both go through (the guard rides on a
    conditional UPDATE, so the loser's row count is 0). Exercised on SQLite and Postgres in CI."""
    from fastapi import HTTPException
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.models import Account, Organisation
    from backend.routers.cash import post_transaction

    a = await _box(client, tenant, "Race box")
    assert (await _manual(client, tenant, a["id"], "income", 100)).status_code == 201
    org_id = (await db.execute(select(Organisation))).scalars().first().id
    TestSession = async_sessionmaker(db.bind, expire_on_commit=False)
    wins = 0
    for _ in range(2):   # each tries to take the whole 100 out; only one can
        async with TestSession() as s:
            try:
                await post_transaction(s, org_id, a["id"], "expense", -100,
                                       ref_type="manual", allow_overdraw=False)
                await s.commit()
                wins += 1
            except HTTPException as e:
                assert e.status_code == 422
                await s.rollback()
    assert wins == 1, f"{wins} withdrawals of 100 succeeded against a 100 balance"
    assert (await _balance(client, tenant, a["id"])) in (0, 0.0)


@pytest.mark.asyncio
async def test_h21_transfer_cannot_overdraw(client, tenant):
    a = await _box(client, tenant, "Safe A")
    b = await _box(client, tenant, "Safe B")
    assert (await _manual(client, tenant, a["id"], "income", 100)).status_code == 201
    r = await client.post("/api/cash/transfer", json={
        "from_account_id": a["id"], "to_account_id": b["id"], "amount": 500}, headers=tenant)
    assert r.status_code in (400, 422), r.text
    # neither side moved
    assert (await _balance(client, tenant, a["id"])) == 100.0
    assert (await _balance(client, tenant, b["id"])) in (0, 0.0)
    # transferring what it holds is fine
    ok = await client.post("/api/cash/transfer", json={
        "from_account_id": a["id"], "to_account_id": b["id"], "amount": 100}, headers=tenant)
    assert ok.status_code == 201, ok.text
    assert (await _balance(client, tenant, a["id"])) in (0, 0.0)
    assert (await _balance(client, tenant, b["id"])) == 100.0


# ─────────────────────────── H-56 ───────────────────────────

@pytest.mark.asyncio
async def test_h56_sale_cannot_book_into_another_branch_cashbox(client, tenant):
    loc1 = await _loc(client, tenant)
    loc2 = (await client.post("/api/staff/locations", json={"name": "Branch Two"},
                              headers=tenant)).json()["id"]
    till1 = await _cash_account(client, tenant, loc1)
    till2 = await _cash_account(client, tenant, loc2)
    pid = await _product(client, tenant, loc1)      # stock + sale location is loc1

    # paying into the OTHER branch's drawer is refused
    bad = await _sale(client, tenant, pid, till2["id"])
    assert bad.status_code == 422, bad.text

    # paying into this branch's own drawer is fine
    ok = await _sale(client, tenant, pid, till1["id"])
    assert ok.status_code == 201, ok.text

    # a company-wide cashbox is shared by every branch
    shared = await _box(client, tenant, "Company safe", payment_option="cash", is_company=True)
    pid2 = await _product(client, tenant, loc1)
    ok2 = await _sale(client, tenant, pid2, shared["id"])
    assert ok2.status_code == 201, ok2.text
