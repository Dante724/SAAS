"""F6 (W1-06): exchange rates were cut to 6 decimal places on the way in and out, so a VND rate of
0.00003931 was stored as 0.000039 (a 0.8% error on every VND amount). Rates now keep every digit
the column holds. The assertions are written against the column's scale, so they keep holding
when the rate columns are widened later (Phase 4, P4-01)."""
from decimal import ROUND_HALF_UP, Decimal

import pytest
from sqlalchemy import select

from backend.models import Currency, CurrencyRateHistory, Transaction
from backend.tests import secfix_c_helpers as C

VND = 0.00003931


def _at_scale(v, column=Currency.__table__.c.rate) -> Decimal:
    """`v` the way the rate column stores it."""
    return Decimal(repr(v)).quantize(Decimal(1).scaleb(-column.type.scale), rounding=ROUND_HALF_UP)


async def _shop(client):
    H, org, loc = await C.shop(client)
    base = (await client.get("/api/finance/currencies", headers=H)).json()["base"]["code"]
    sec = "VND" if base != "VND" else "IDR"
    return H, org, loc, sec


@pytest.mark.asyncio
async def test_rate_keeps_8_decimals_on_save(client, db):
    H, org, _, sec = await _shop(client)
    r = await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": VND})
    assert r.status_code == 201, r.text
    assert Decimal(repr(r.json()["rate"])) == _at_scale(VND)
    cid = r.json()["id"]
    # read back through the list and the history
    items = (await client.get("/api/finance/currencies", headers=H)).json()["items"]
    assert Decimal(repr(next(i for i in items if i["id"] == cid)["rate"])) == _at_scale(VND)
    hist = (await client.get(f"/api/finance/currencies/{cid}/history", headers=H)).json()["items"]
    assert Decimal(repr(hist[0]["rate"])) == _at_scale(VND, CurrencyRateHistory.__table__.c.rate)
    # and in the database
    stored = (await db.execute(select(Currency.rate).where(Currency.id == cid))).scalar_one()
    assert Decimal(str(stored)) == _at_scale(VND)


@pytest.mark.asyncio
async def test_rate_history_not_written_for_sub_6dp_change_bug(client):
    """A change below the 6th decimal is a real change: it must be saved and written to history."""
    H, _, _, sec = await _shop(client)
    cid = (await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": VND})).json()["id"]
    r = await client.patch(f"/api/finance/currencies/{cid}", headers=H, json={"rate": 0.00003932})
    assert r.status_code == 200, r.text
    assert Decimal(repr(r.json()["rate"])) == _at_scale(0.00003932)
    hist = (await client.get(f"/api/finance/currencies/{cid}/history", headers=H)).json()["items"]
    assert len(hist) == 2
    # the same rate again is not a change
    await client.patch(f"/api/finance/currencies/{cid}", headers=H, json={"rate": 0.00003932})
    assert len((await client.get(f"/api/finance/currencies/{cid}/history", headers=H)).json()["items"]) == 2


@pytest.mark.asyncio
async def test_rate_that_rounds_to_zero_is_refused(client):
    H, _, _, sec = await _shop(client)
    r = await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": 1e-12})
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_transfer_rate_snapshot_keeps_8dp(client, db):
    H, org, _, sec = await _shop(client)
    await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": VND})
    till = await C.account(client, H, "Till")
    fx = await C.account(client, H, "Dong box", currency_code=sec)
    await client.post("/api/cash/transactions",
                      json={"account_id": fx, "txn_type": "income", "amount": 1_000_000}, headers=H)  # H-21: fund source
    r = await client.post("/api/cash/transfer", headers=H, json={
        "from_account_id": fx, "to_account_id": till, "amount": 1_000_000})
    assert r.status_code == 201, r.text
    body = r.json()
    assert Decimal(repr(body["rate"])) == _at_scale(VND)
    assert body["credited"] == pytest.approx(39.31)      # 0.000039 would give 39.00
    snaps = (await db.execute(select(Transaction.fx_rate).where(
        Transaction.org_id == org, Transaction.fx_rate.is_not(None)))).scalars().all()
    assert snaps and all(Decimal(str(s)) == _at_scale(VND, Transaction.__table__.c.fx_rate) for s in snaps)


@pytest.mark.asyncio
async def test_inverse_rate_round_trip_within_1e_8(client, db):
    """The document side uses the reciprocal (display per 1 base). A VND-base shop with USD at
    25,438 must not lose the reciprocal to 6 decimals (0.000039 is 0.8% off)."""
    from backend.models import Organisation
    from backend.services import currency as fx

    H, org, _, _ = await _shop(client)
    o = (await db.execute(select(Organisation).where(Organisation.id == org))).scalar_one()
    o.currency_code, o.currency = "VND", "₫"
    await db.commit()
    r = await client.post("/api/finance/currencies", headers=H, json={"code": "USD", "symbol": "$", "rate": 25438})
    assert r.status_code == 201, r.text
    got = await fx.rate_for_code(db, org, "USD")
    assert abs(Decimal(repr(float(got["rate"]))) - Decimal(1) / Decimal(25438)) < Decimal("1e-8")
    assert abs(float(got["rate"]) * 25438 - 1) < 1e-4
