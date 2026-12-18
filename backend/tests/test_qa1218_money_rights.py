"""QA 17 Dec 2026, the three high bugs (rules as in Orderry: viewing Finance and taking money are
separate rights, and pay goes out of an account in the employee's currency).

H1. A front-desk role with "Take payments" but not "Use finance" couldn't charge at the till or sell
    a gift card: both loaded the cashbox list from a finance-only endpoint.
H2. Anyone who could ring up a sale could put money into a cashbox through the API without
    "Take payments".
H3. Mark paid offered a foreign-currency till for a payroll run in the shop's currency.
"""
import pytest

from backend.tests import secfix_c_helpers as C

DESK = {"can_create_sales": True, "can_take_payments": True}       # front desk: no finance
BENCH = {"can_create_sales": True}                                   # rings up, doesn't take money


def _sale(pid, acc=None, payments=None):
    body = {"lines": [{"kind": "product", "ref_id": pid, "description": "Cable", "qty": 1, "unit_price": 30.0}]}
    if acc:
        body["account_id"] = acc
    if payments:
        body["payments"] = payments
    return body


async def _setup(client, db, perms):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, price=30.0)
    acc = await C.account(client, H, "Main Cash Drawer")
    rid = await C.role(db, org, "Role", **perms)
    S, sid = await C.staff(client, H, rid, location_id=loc)
    return H, org, loc, pid, acc, S


# ── H2: taking money at the till needs "Take payments" ──────────────────────────────────────────
@pytest.mark.asyncio
async def test_sale_into_a_cashbox_needs_take_payments(client, db):
    H, org, loc, pid, acc, S = await _setup(client, db, BENCH)
    for body in (_sale(pid, acc=acc), _sale(pid, payments=[{"account_id": acc, "amount": 30.0}])):
        r = await client.post("/api/sales", json=body, headers=S)
        assert r.status_code == 403, r.text
        assert "Take payments" in r.text
    assert await C.sales_count(db, org) == 0
    assert await C.balance(client, H, acc) == 0
    assert await C.on_hand(db, pid, loc) == 10

    # ringing it up unpaid is still theirs to do; paying it afterwards is not
    r = await client.post("/api/sales", json=_sale(pid), headers=S)
    assert r.status_code == 201, r.text
    assert r.json()["paid"] is False
    pay = await client.post(f"/api/sales/{r.json()['id']}/pay", json={"account_id": acc}, headers=S)
    assert pay.status_code == 403, pay.text
    assert await C.balance(client, H, acc) == 0


@pytest.mark.asyncio
async def test_front_desk_takes_the_payment(client, db):
    H, org, loc, pid, acc, S = await _setup(client, db, DESK)
    r = await client.post("/api/sales", json=_sale(pid, acc=acc), headers=S)
    assert r.status_code == 201, r.text
    assert r.json()["paid"] is True
    assert await C.balance(client, H, acc) == 30.0


# ── H1: the till and gift cards can list the cashboxes ──────────────────────────────────────────
@pytest.mark.asyncio
async def test_front_desk_lists_cashboxes_without_balances(client, db):
    H, org, loc, pid, acc, S = await _setup(client, db, DESK)
    r = await client.get("/api/cash/accounts", headers=S)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert acc in [a["id"] for a in items]
    assert all("balance" not in a for a in items)            # money taken, not money held
    assert "balance" in (await client.get("/api/cash/accounts", headers=H)).json()["items"][0]   # owner: unchanged

    _, _, _, _, _, B = await _setup(client, db, BENCH)
    assert (await client.get("/api/cash/accounts", headers=B)).status_code == 403


@pytest.mark.asyncio
async def test_front_desk_sells_a_gift_card(client, db):
    H, org, loc, pid, acc, S = await _setup(client, db, DESK)
    cid = (await client.post("/api/clients", json={"name": "Neha", "phone": "+919800000001"}, headers=H)).json()["id"]
    r = await client.post("/api/giftcards", json={"client_id": cid, "value": 500, "account_id": acc}, headers=S)
    assert r.status_code == 201, r.text
    assert await C.balance(client, H, acc) == 500
    # a free (promotional) card is still the owner's call
    r = await client.post("/api/giftcards", json={"client_id": cid, "value": 500}, headers=S)
    assert r.status_code == 403, r.text


# ── H3: payroll pays out of an account in the shop's currency ───────────────────────────────────
async def _fx_and_home(client, H):
    base = (await client.get("/api/finance/currencies", headers=H)).json()["base"]["code"]
    sec = "USD" if base != "USD" else "EUR"
    await client.post("/api/finance/currencies", headers=H, json={"code": sec, "symbol": "$", "rate": 83})
    fx = (await client.post("/api/cash/accounts", headers=H, json={"name": "USD till", "currency_code": sec})).json()
    home = (await client.post("/api/cash/accounts", headers=H, json={"name": "Home till"})).json()
    return fx["id"], home["id"]


@pytest.mark.asyncio
async def test_payroll_pay_accounts_are_in_the_shop_currency(client, db):
    H, org, loc = await C.shop(client)
    fx, home = await _fx_and_home(client, H)
    ids = [a["id"] for a in (await client.get("/api/payroll/pay-accounts", headers=H)).json()["items"]]
    assert home in ids and fx not in ids


@pytest.mark.asyncio
async def test_mark_paid_refuses_a_foreign_currency_till(client, db):
    H, org, loc = await C.shop(client)
    fx, home = await _fx_and_home(client, H)
    emp = (await client.post("/api/staff/employees", headers=H, json={
        "name": "Ben", "email": "ben-qa1218@t.dev", "password": C.PW})).json()["id"]
    run = (await client.post("/api/payroll/run", headers=H, json={
        "employee_id": emp, "period_start": "2026-08-01", "period_end": "2026-08-31", "base_salary": 9500})).json()
    r = await client.post(f"/api/payroll/runs/{run['id']}/pay", json={"account_id": fx}, headers=H)
    assert r.status_code == 422, r.text
    assert "but pay is in" in r.text                   # refused up front, in payroll's own words
    assert await C.balance(client, H, fx) == 0
    from sqlalchemy import select

    from backend.models import EmployeeBalanceLedger
    db.expire_all()
    payouts = (await db.execute(select(EmployeeBalanceLedger).where(
        EmployeeBalanceLedger.employee_id == emp, EmployeeBalanceLedger.entry_type == "payout"))).scalars().all()
    assert payouts == []
    r = await client.post(f"/api/payroll/runs/{run['id']}/pay", json={"account_id": home}, headers=H)
    assert r.status_code == 200, r.text            # nothing half-written by the refused attempt


@pytest.mark.asyncio
async def test_card_reader_charge_for_a_sale_needs_take_payments(client, db, monkeypatch):
    """Review of PR 324: the reader was a second way to put a sale's money in a cashbox."""
    from backend.config import settings
    monkeypatch.setattr(settings, "CARD_READERS_ENABLED", True)
    H, org, loc, pid, acc, S = await _setup(client, db, {**BENCH, "can_take_card_payments": True})
    sale = (await client.post("/api/sales", json=_sale(pid), headers=S)).json()
    r = await client.post("/api/payments/terminal/charge", json={"sale_id": sale["id"], "amount": 30.0, "account_id": acc,
                                                         "terminal_id": "none"}, headers=S)
    assert r.status_code == 403, r.text
    assert r.headers.get("X-Missing-Permission") == "can_take_payments"
