"""QA 21 Dec 2026 (M4): a till sale paid into a card account with a processing fee booked no fee,
so the account's balance and profit said 100% arrived, while a job paid into the same account
(and a card reader sale) took the fee off. The fee belongs to the account, so every way money
comes in now books it the same: its own "fee" line, linked to the sale."""
import pytest
from sqlalchemy import select

from backend.models import Transaction


async def _box(client, h, name, option, fee_pct=0.0, fee_fixed=0.0):
    r = await client.post("/api/cash/accounts", json={"name": name, "payment_option": option,
                                                      "fee_pct": fee_pct, "fee_fixed": fee_fixed}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _balance(client, h, acc):
    items = (await client.get("/api/cash/accounts", headers=h)).json()["items"]
    return next(a for a in items if a["id"] == acc)["balance"]


async def _fees(db, sale_id):
    db.expire_all()
    rows = (await db.execute(select(Transaction.account_id, Transaction.amount, Transaction.status).where(
        Transaction.ref_type == "sale", Transaction.ref_id == sale_id, Transaction.txn_type == "fee"))).all()
    return sorted((a, float(x), s or "active") for a, x, s in rows)


def _lines(price=1000):
    return [{"kind": "service", "description": "Screen fit", "qty": 1, "unit_price": price}]


@pytest.mark.asyncio
async def test_card_sale_books_the_accounts_fee(client, tenant, db):
    card = await _box(client, tenant, "Card", "card", fee_pct=2, fee_fixed=0.30)
    r = await client.post("/api/sales", json={"lines": _lines(), "account_id": card}, headers=tenant)
    assert r.status_code == 201, r.text
    sale = r.json()
    assert await _fees(db, sale["id"]) == [(card, -20.30, "active")]       # 2% of 1,000 + 0.30
    assert await _balance(client, tenant, card) == pytest.approx(979.70)
    # "how it was paid" still shows what the customer paid, not the fee
    got = (await client.get(f"/api/sales/{sale['id']}", headers=tenant)).json()
    assert [(p["account_id"], p["amount"]) for p in got["payments"]] == [(card, 1000)]


@pytest.mark.asyncio
async def test_split_sale_fees_only_the_card_part(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card", fee_pct=2)
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 400, "cash_tendered": 400},
        {"account_id": card, "amount": 600}]}, headers=tenant)
    assert r.status_code == 201, r.text
    assert await _fees(db, r.json()["id"]) == [(card, -12.0, "active")]   # 2% of the 600 on card
    assert await _balance(client, tenant, cash) == 400
    assert await _balance(client, tenant, card) == pytest.approx(588)


@pytest.mark.asyncio
@pytest.mark.parametrize("split", [False, True])
async def test_paying_a_saved_sale_books_the_fee(client, tenant, db, split):
    card = await _box(client, tenant, "Card", "card", fee_pct=3)
    sale = (await client.post("/api/sales", json={"lines": _lines()}, headers=tenant)).json()
    assert sale["paid"] is False and await _fees(db, sale["id"]) == []
    body = {"payments": [{"account_id": card, "amount": 1000}]} if split else {"account_id": card}
    r = await client.post(f"/api/sales/{sale['id']}/pay", json=body, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _fees(db, sale["id"]) == [(card, -30.0, "active")]
    assert await _balance(client, tenant, card) == pytest.approx(970)


@pytest.mark.asyncio
async def test_cash_and_fee_free_accounts_book_nothing(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    r = await client.post("/api/sales", json={"lines": _lines(), "account_id": cash}, headers=tenant)
    assert await _fees(db, r.json()["id"]) == []
    assert await _balance(client, tenant, cash) == 1000


@pytest.mark.asyncio
async def test_deleting_the_sale_takes_the_fee_back(client, tenant, db):
    card = await _box(client, tenant, "Card", "card", fee_pct=2)
    sale = (await client.post("/api/sales", json={"lines": _lines(), "account_id": card}, headers=tenant)).json()
    r = await client.delete(f"/api/sales/{sale['id']}", params={"reason": "Rang up twice"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _fees(db, sale["id"]) == [(card, -20.0, "deleted")]
    assert await _balance(client, tenant, card) == 0


@pytest.mark.asyncio
async def test_job_and_till_charge_the_same_fee(client, tenant):
    card = await _box(client, tenant, "Card", "card", fee_pct=2.9)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+1"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=tenant)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", json={
        "line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 1000}, headers=tenant)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "card", "account_id": card,
                                                               "amount": 1000}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    after_job = await _balance(client, tenant, card)
    await client.post("/api/sales", json={"lines": _lines(), "account_id": card}, headers=tenant)
    assert after_job == pytest.approx(971)
    assert await _balance(client, tenant, card) - after_job == pytest.approx(971)   # same cut each way
