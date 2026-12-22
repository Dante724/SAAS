"""QA 2026-12-22, the three high-severity money bugs.

H1. The front desk ("Take payments", no finance) couldn't charge at the till or sell a gift card:
    the cashbox list and gift-card selling both needed finance.
H2. Anyone who could ring up a sale could put money into any cashbox through the sale API, with no
    "Take payments" check.
H3. Paying payroll out of a till held in another currency took the home-currency amount out in the
    till's own money (₹9,500 as $9,500).
"""
import uuid
from datetime import date, timedelta

import pytest


async def _register(client):
    email = f"mg-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _role(client, H, **perms):
    r = await client.post("/api/settings/rbac/roles", json={"template": "Specialist",
        "name": f"R {uuid.uuid4().hex[:6]}", "permissions": perms}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _person(client, H, role_id):
    email = f"p-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Staff", "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return r.json()["id"], {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _shop(client):
    H = await _register(client)
    till = (await client.post("/api/cash/accounts", json={"name": "Main Cash"}, headers=H)).json()["id"]
    _, desk = await _person(client, H, await _role(client, H, can_take_payments=True, can_view_finance=False))
    _, bench = await _person(client, H, await _role(client, H, can_take_payments=False, can_view_finance=False))
    return H, till, desk, bench


def _sale(account_id=None, price=200):
    return {"account_id": account_id, "lines": [
        {"kind": "service", "ref_id": None, "description": "Diagnostic", "qty": 1, "unit_price": price}]}


async def _balance(client, H, acc):
    accts = (await client.get("/api/cash/accounts", headers=H)).json()["items"]
    return next(a for a in accts if a["id"] == acc)["balance"]


# ── H1 ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_front_desk_sees_the_cashboxes_without_balances(client):
    H, till, desk, bench = await _shop(client)
    assert (await client.get("/api/cash/accounts", headers=desk)).status_code == 403   # finance list stays finance
    r = await client.get("/api/cash/payment-accounts", headers=desk)
    assert r.status_code == 200, r.text
    row = next(a for a in r.json()["items"] if a["id"] == till)
    assert row["name"] == "Main Cash" and row["balance"] is None
    own = next(a for a in (await client.get("/api/cash/payment-accounts", headers=H)).json()["items"] if a["id"] == till)
    assert own["balance"] is not None
    no = await client.get("/api/cash/payment-accounts", headers=bench)
    assert no.status_code == 403 and "Take payments" in no.json()["detail"]


@pytest.mark.asyncio
async def test_front_desk_can_sell_a_gift_card_into_the_till(client):
    H, till, desk, bench = await _shop(client)
    cid = (await client.post("/api/clients", json={"name": "Neha"}, headers=H)).json()["id"]
    r = await client.post("/api/giftcards", json={"value": 500, "client_id": cid, "account_id": till}, headers=desk)
    assert r.status_code == 201, r.text
    assert await _balance(client, H, till) == pytest.approx(500)
    # Selling still needs Take payments; a free card still needs the settings right.
    assert (await client.post("/api/giftcards", json={"value": 500, "client_id": cid, "account_id": till},
                              headers=bench)).status_code == 403
    assert (await client.post("/api/giftcards", json={"value": 500, "client_id": cid},
                              headers=desk)).status_code == 403


# ── H2 ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_seller_without_take_payments_cant_put_money_in_a_cashbox(client):
    H, till, desk, bench = await _shop(client)
    r = await client.post("/api/sales", json=_sale(till), headers=bench)
    assert r.status_code == 403, r.text
    assert "Take payments" in r.json()["detail"]
    assert await _balance(client, H, till) == pytest.approx(0)
    assert (await client.get("/api/sales", headers=H)).json()["items"] == []     # nothing saved

    # Saving it unpaid is still selling; taking the money later is refused the same way.
    parked = await client.post("/api/sales", json=_sale(None), headers=bench)
    assert parked.status_code == 201, parked.text
    assert parked.json()["paid"] is False
    pay = await client.post(f"/api/sales/{parked.json()['id']}/pay", json={"account_id": till}, headers=bench)
    assert pay.status_code == 403, pay.text
    assert await _balance(client, H, till) == pytest.approx(0)

    # The front desk takes it.
    ok = await client.post(f"/api/sales/{parked.json()['id']}/pay", json={"account_id": till}, headers=desk)
    assert ok.status_code == 200, ok.text
    assert await _balance(client, H, till) == pytest.approx(200)


@pytest.mark.asyncio
async def test_front_desk_charges_at_the_till(client):
    H, till, desk, _ = await _shop(client)
    r = await client.post("/api/sales", json=_sale(till), headers=desk)
    assert r.status_code == 201, r.text
    assert r.json()["paid"] is True
    assert await _balance(client, H, till) == pytest.approx(200)


@pytest.mark.asyncio
async def test_sale_into_an_unknown_cashbox_saves_nothing(client):
    H, _, desk, _ = await _shop(client)
    r = await client.post("/api/sales", json=_sale(str(uuid.uuid4())), headers=desk)
    assert r.status_code == 404, r.text
    assert (await client.get("/api/sales", headers=H)).json()["items"] == []


# ── H3 ─────────────────────────────────────────────────────────────────

def _last_month():
    end = date.today().replace(day=1) - timedelta(days=1)
    return end.replace(day=1).isoformat(), end.isoformat()


@pytest.mark.asyncio
async def test_payroll_cant_be_paid_out_of_a_foreign_currency_till(client):
    H = await _register(client)
    home = (await client.get("/api/staff/company", headers=H)).json()["currency_code"]
    fx = "USD" if home != "USD" else "EUR"
    assert (await client.post("/api/finance/currencies", headers=H, json={"code": fx, "rate": 83})).status_code == 201
    usd = (await client.post("/api/cash/accounts", json={"name": "USD till", "currency_code": fx}, headers=H)).json()["id"]
    till = (await client.post("/api/cash/accounts", json={"name": "Main Cash"}, headers=H)).json()["id"]
    emp, _ = await _person(client, H, await _role(client, H))
    ps, pe = _last_month()
    run = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 9500, "draft": True}, headers=H)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    assert (await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)).status_code == 200

    r = await client.post(f"/api/payroll/runs/{run_id}/pay", json={"account_id": usd}, headers=H)
    assert r.status_code == 422, r.text
    assert fx in r.json()["detail"] and home in r.json()["detail"]
    assert await _balance(client, H, usd) == pytest.approx(0)
    assert (await client.get(f"/api/payroll/balance/{emp}", headers=H)).json()["balance"] == pytest.approx(9500)

    ok = await client.post(f"/api/payroll/runs/{run_id}/pay", json={"account_id": till}, headers=H)
    assert ok.status_code == 200, ok.text
    assert await _balance(client, H, till) == pytest.approx(-9500)
