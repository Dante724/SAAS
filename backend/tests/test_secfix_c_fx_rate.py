"""Security fix wave, PR C1 (logic F4): a cross-currency transfer took any rate the caller sent, so
10 EUR moved at rate 1000 put 10,000 on the till's books. The rate now comes from Settings ›
Currencies; a different one needs "Change the exchange rate on a transfer" and must stay within 2%
of it, the owner included (owner call C9). The transfer screen never sends a rate: nothing changes."""
import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C


async def _setup(client, rate=1.2):
    H, org, loc = await C.shop(client)
    base_code = (await client.get("/api/finance/currencies", headers=H)).json()["base"]["code"]
    sec = "EUR" if base_code != "EUR" else "GBP"
    if rate:
        r = await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": rate})
        assert r.status_code in (200, 201), r.text
    till = await C.account(client, H, "Till")
    fx = await C.account(client, H, "Euro box", currency_code=sec)
    # H-21: a transfer can't overdraw the source, so fund the Euro box these tests transfer out of
    # (the rate logic under test is unaffected; the destination till is left at 0 on purpose).
    await client.post("/api/cash/transactions",
                      json={"account_id": fx, "txn_type": "income", "amount": 100000}, headers=H)
    return H, org, loc, till, fx, sec


def _t(frm, to, amount, rate=None):
    body = {"from_account_id": frm, "to_account_id": to, "amount": amount}
    if rate is not None:
        body["rate"] = rate
    return body


@pytest.mark.asyncio
async def test_transfer_arbitrary_rate(client, db):
    H, org, loc, till, fx, sec = await _setup(client)
    rid = await C.role(db, org, "Cash", can_transfer_money=True, can_view_cashbox=True, can_view_finance=True,
                       can_override_fx_rate=False)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 10, rate=1000), headers=S)
    assert r.status_code == 403, r.text
    assert "Settings › Currencies" in r.json()["detail"]
    assert await C.balance(client, H, till) == 0
    # with the right, but far from the registry rate
    rid = await C.role(db, org, "Cash2", can_transfer_money=True, can_view_cashbox=True, can_view_finance=True,
                       can_override_fx_rate=True)
    S2, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 10, rate=1000), headers=S2)
    assert r.status_code == 422 and "within 2%" in r.json()["detail"], r.text
    # the owner too
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 10, rate=1000), headers=H)
    assert r.status_code == 422, r.text
    # no rate sent: the registry's
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 10), headers=S)
    assert r.status_code == 201, r.text
    assert r.json()["credited"] == pytest.approx(12.0) and r.json()["rate"] == pytest.approx(1.2)


@pytest.mark.asyncio
async def test_an_override_within_two_percent_is_allowed_and_logged(client, db):
    from backend.models import AuditLog
    H, org, loc, till, fx, sec = await _setup(client)
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 100, rate=1.22), headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["credited"] == pytest.approx(122.0)
    row = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                   AuditLog.action == "cash.fx_rate_override"))).scalars().first()
    assert row is not None and row.diff["registry_rate"] == pytest.approx(1.2) and row.diff["rate"] == pytest.approx(1.22)
    # sending the registry rate itself is not an override
    rid = await C.role(db, org, "Cash", can_transfer_money=True, can_view_cashbox=True, can_view_finance=True,
                       can_override_fx_rate=False)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    assert (await client.post("/api/cash/transfer", json=_t(fx, till, 10, rate=1.2), headers=S)).status_code == 201


@pytest.mark.asyncio
async def test_same_currency_unchanged_and_a_missing_rate_says_where_to_set_it(client, db):
    H, org, loc, till, fx, sec = await _setup(client, rate=None)
    safe = await C.account(client, H, "Safe")
    await client.post("/api/cash/transactions",
                      json={"account_id": till, "txn_type": "income", "amount": 100}, headers=H)  # H-21: fund source
    r = await client.post("/api/cash/transfer", json=_t(till, safe, 5, rate=99), headers=H)
    assert r.status_code == 201 and r.json()["credited"] == 5, r.text
    r = await client.post("/api/cash/transfer", json=_t(fx, till, 10), headers=H)
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == f"Set the {sec} exchange rate in Settings › Currencies first."
