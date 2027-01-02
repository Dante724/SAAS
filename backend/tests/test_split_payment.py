"""Split payment at the till: one sale paid by several methods (e.g. 2,000 cash + 3,000 card).

Each part posts to its own cashbox, change only ever comes out of the cash part, the parts must add
up to what is due, and a return gives each method back what it paid. The old single-account body
keeps working exactly as before."""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Transaction


async def _box(client, h, name, option):
    r = await client.post("/api/cash/accounts", json={"name": name, "payment_option": option}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _balance(client, h, acc):
    items = (await client.get("/api/cash/accounts", headers=h)).json()["items"]
    return next(a for a in items if a["id"] == acc)["balance"]


def _lines(price=5000):
    return [{"kind": "service", "description": "Screen fit", "qty": 1, "unit_price": price}]


async def _legs(db, sale_id):
    db.expire_all()
    rows = (await db.execute(select(Transaction.account_id, Transaction.amount).where(
        Transaction.ref_type == "sale", Transaction.ref_id == sale_id,
        Transaction.txn_type == "income"))).all()
    return sorted((a, float(x)) for a, x in rows)


async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_split_cash_and_card_posts_two_legs(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000, "cash_tendered": 2000},
        {"account_id": card, "amount": 3000}]}, headers=tenant)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["paid"] is True and body["change_due"] == 0
    assert await _legs(db, body["id"]) == sorted([(cash, 2000.0), (card, 3000.0)])
    assert await _balance(client, tenant, cash) == 2000
    assert await _balance(client, tenant, card) == 3000
    sale = (await client.get(f"/api/sales/{body['id']}", headers=tenant)).json()
    assert [(p["account_id"], p["amount"]) for p in sale["payments"]] == [(cash, 2000), (card, 3000)]
    assert (await client.get("/api/sales", headers=tenant)).json()["items"][0]["kinds"] == ["cash", "card"]
    rc = (await client.get(f"/api/sales/{body['id']}/receipt", headers=tenant)).json()
    assert len(rc["payments"]) == 2
    assert "Card" in rc["text"] and "Till" in rc["text"]


@pytest.mark.asyncio
async def test_change_comes_only_from_the_cash_part(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000, "cash_tendered": 2500},
        {"account_id": card, "amount": 3000}]}, headers=tenant)
    assert r.status_code == 201, r.text
    assert r.json()["change_due"] == 500
    assert await _balance(client, tenant, cash) == 2000      # the drawer keeps 2,000, not 2,500
    # a card row can't take more than its part
    r2 = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000},
        {"account_id": card, "amount": 3000, "cash_tendered": 3500}]}, headers=tenant)
    assert r2.status_code == 400, r2.text
    assert "cash" in r2.json()["detail"].lower()


@pytest.mark.asyncio
async def test_parts_that_dont_add_up_are_refused(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 2500}]}, headers=tenant)
    assert r.status_code == 400, r.text
    assert "add up to" in r.json()["detail"]
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 0}, {"account_id": card, "amount": 5000}]}, headers=tenant)
    assert r.status_code == 422, r.text
    # nothing was saved
    assert (await client.get("/api/sales", headers=tenant)).json()["items"] == []


@pytest.mark.asyncio
async def test_old_single_account_body_unchanged(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    r = await client.post("/api/sales", json={"lines": _lines(50), "account_id": cash, "cash_tendered": 60},
                          headers=tenant)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["paid"] is True and body["change_due"] == 10
    assert await _legs(db, body["id"]) == [(cash, 50.0)]
    sale = (await client.get(f"/api/sales/{body['id']}", headers=tenant)).json()
    assert sale["account_id"] == cash
    rc = (await client.get(f"/api/sales/{body['id']}/receipt", headers=tenant)).json()
    assert "Paid by" not in rc["text"]                       # a single-method receipt reads as before
    r = await client.post("/api/sales", json={"lines": _lines(50), "account_id": cash, "cash_tendered": 40},
                          headers=tenant)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_return_of_a_split_sale_refunds_each_method(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    s = (await client.post("/api/sales", json={"lines": [
        {"kind": "service", "description": "A", "qty": 1, "unit_price": 3000},
        {"kind": "service", "description": "B", "qty": 1, "unit_price": 2000}], "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 3000}]}, headers=tenant)).json()
    lines = (await client.get(f"/api/sales/{s['id']}", headers=tenant)).json()["lines"]
    a = next(ln["id"] for ln in lines if ln["description"] == "A")
    # default: each method gets back its share (3,000 of 5,000 → 1,200 cash, 1,800 card)
    r = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": a, "qty": 1}]},
                          headers=tenant)
    assert r.status_code == 201, r.text
    assert r.json()["refunded"] == 3000
    assert sorted((x["account_id"], x["amount"]) for x in r.json()["refunds"]) == sorted([(cash, 1200), (card, 1800)])
    assert await _balance(client, tenant, cash) == 800
    assert await _balance(client, tenant, card) == 1200
    b = next(ln["id"] for ln in lines if ln["description"] == "B")
    # the cashier may choose the split, but never more back to a method than it paid
    over = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": b, "qty": 1}],
                             "refunds": [{"account_id": cash, "amount": 2000}]}, headers=tenant)
    assert over.status_code == 400, over.text
    assert "800" in over.json()["detail"]
    ok = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": b, "qty": 1}],
                           "refunds": [{"account_id": cash, "amount": 800}, {"account_id": card, "amount": 1200}]},
                           headers=tenant)
    assert ok.status_code == 201, ok.text
    assert await _balance(client, tenant, cash) == 0
    assert await _balance(client, tenant, card) == 0


@pytest.mark.asyncio
async def test_split_sale_old_return_body_capped_per_method(client, tenant, db):
    """The old body (one account_id) on a split sale: fine within what that method paid, refused above."""
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    s = (await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 3000}]}, headers=tenant)).json()
    line = (await client.get(f"/api/sales/{s['id']}", headers=tenant)).json()["lines"][0]["id"]
    r = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": line, "qty": 1}],
                          "account_id": cash}, headers=tenant)
    assert r.status_code == 400, r.text
    assert await _balance(client, tenant, cash) == 2000


@pytest.mark.asyncio
async def test_void_of_a_split_sale_takes_each_leg_back(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    s = (await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 3000}]}, headers=tenant)).json()
    r = await client.delete(f"/api/sales/{s['id']}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _balance(client, tenant, cash) == 0
    assert await _balance(client, tenant, card) == 0


@pytest.mark.asyncio
async def test_parked_sale_paid_split(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    s = (await client.post("/api/sales", json={"lines": _lines()}, headers=tenant)).json()
    assert s["paid"] is False
    bad = await client.post(f"/api/sales/{s['id']}/pay", json={"payments": [
        {"account_id": cash, "amount": 1000}, {"account_id": card, "amount": 3000}]}, headers=tenant)
    assert bad.status_code == 400
    r = await client.post(f"/api/sales/{s['id']}/pay", json={"payments": [
        {"account_id": cash, "amount": 2000, "cash_tendered": 2100}, {"account_id": card, "amount": 3000}]},
        headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["paid"] is True and r.json()["change_due"] == 100
    assert await _legs(db, s["id"]) == sorted([(cash, 2000.0), (card, 3000.0)])


@pytest.mark.asyncio
async def test_split_pay_retry_with_same_key_pays_once(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    card = await _box(client, tenant, "Card", "card")
    s = (await client.post("/api/sales", json={"lines": _lines()}, headers=tenant)).json()
    body = {"payments": [{"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 3000}]}
    h = {**tenant, "Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    first = await client.post(f"/api/sales/{s['id']}/pay", json=body, headers=h)
    again = await client.post(f"/api/sales/{s['id']}/pay", json=body, headers=h)
    assert first.status_code == 200 and again.status_code == 200, again.text
    assert again.json() == first.json()
    assert len(await _legs(db, s["id"])) == 2
    # and a new sale charged twice with one key is one sale
    h2 = {**tenant, "Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    sb = {"lines": _lines(), **body}
    one = await client.post("/api/sales", json=sb, headers=h2)
    two = await client.post("/api/sales", json=sb, headers=h2)
    assert one.json()["id"] == two.json()["id"]
    assert len(await _legs(db, one.json()["id"])) == 2


@pytest.mark.asyncio
async def test_other_shops_account_is_refused(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    other = await _register(client)
    theirs = await _box(client, other, "Their card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": theirs, "amount": 3000}]}, headers=tenant)
    assert r.status_code == 404, r.text
    assert await _balance(client, other, theirs) == 0
    assert await _balance(client, tenant, cash) == 0


@pytest.mark.asyncio
async def test_both_account_id_and_payments_refused(client, tenant, db):
    cash = await _box(client, tenant, "Till", "cash")
    r = await client.post("/api/sales", json={"lines": _lines(), "account_id": cash, "payments": [
        {"account_id": cash, "amount": 5000}]}, headers=tenant)
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_same_cashbox_twice_is_refused_and_nothing_posts(client, tenant, db):
    """QA L8: two lines on one cashbox were accepted (two takings legs, two change sums for one drawer)."""
    cash = await _box(client, tenant, "Till", "cash")
    before = await _balance(client, tenant, cash)
    r = await client.post("/api/sales", json={"lines": _lines(1000), "payments": [
        {"account_id": cash, "amount": 600, "cash_tendered": 600},
        {"account_id": cash, "amount": 400}]}, headers=tenant)
    assert r.status_code == 400 and "chosen twice" in r.json()["detail"], r.text
    assert await _balance(client, tenant, cash) == before
    # paying a parked sale the same way is refused too
    card = await _box(client, tenant, "Card", "card")
    parked = (await client.post("/api/sales", json={"lines": _lines(1000)}, headers=tenant)).json()
    assert parked["paid"] is False
    r = await client.post(f"/api/sales/{parked['id']}/pay", json={"payments": [
        {"account_id": card, "amount": 500}, {"account_id": card, "amount": 500}]}, headers=tenant)
    assert r.status_code == 400 and "chosen twice" in r.json()["detail"], r.text
    assert await _legs(db, parked["id"]) == []
    ok = await client.post(f"/api/sales/{parked['id']}/pay", json={"payments": [
        {"account_id": cash, "amount": 400, "cash_tendered": 400}, {"account_id": card, "amount": 600}]}, headers=tenant)
    assert ok.status_code == 200, ok.text


@pytest.mark.asyncio
async def test_cash_received_on_one_card_cashbox_is_refused_like_a_split(client, tenant):
    """QA L17: a card line in a split refused "Cash received", but one card cashbox took it and
    answered change_due 50, telling the cashier to hand back change the terminal never gave."""
    card = await _box(client, tenant, "Card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(1000), "account_id": card, "cash_tendered": 1050},
                          headers=tenant)
    assert r.status_code == 400 and "only be entered on a cash payment" in r.json()["detail"], r.text
    parked = (await client.post("/api/sales", json={"lines": _lines(1000)}, headers=tenant)).json()
    r = await client.post(f"/api/sales/{parked['id']}/pay", json={"account_id": card, "cash_tendered": 1050},
                          headers=tenant)
    assert r.status_code == 400 and "only be entered on a cash payment" in r.json()["detail"], r.text
    assert await _balance(client, tenant, card) == 0
    # a full card payment, the way the till sends it, goes through
    ok = await client.post(f"/api/sales/{parked['id']}/pay", json={"account_id": card}, headers=tenant)
    assert ok.status_code == 200 and ok.json()["paid"] is True and ok.json()["change_due"] is None, ok.text
    assert await _balance(client, tenant, card) == 1000
