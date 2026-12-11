"""Finance › Overview "Cash and bank now" (/api/cash/summary) adds every till into one figure in the
shop's home currency. A foreign-currency till (a CHF 1,250 float) was added as if it were home money.
It is converted with the stored rate (Currency.rate = home per 1 unit); with no rate it is listed
separately in `unconverted` and left out of the total, never counted as home money."""
import pytest
from sqlalchemy import update

from backend.models import Account
from backend.tests import secfix_c_helpers as C


async def _set_balance(db, aid, amount, code=None):
    vals = {"balance": amount}
    if code:
        vals["currency_code"] = code
    await db.execute(update(Account).where(Account.id == aid).values(**vals))
    await db.commit()


async def _home(client, H):
    return (await client.get("/api/staff/company", headers=H)).json()["currency_code"]


@pytest.mark.asyncio
async def test_foreign_till_is_converted_with_the_stored_rate(client, db):
    H, _, _ = await C.shop(client)
    home = await _home(client, H)
    fx = "CHF" if home != "CHF" else "EUR"
    r = await client.post("/api/finance/currencies", headers=H, json={"code": fx, "rate": 1.1})
    assert r.status_code == 201, r.text
    till = await C.account(client, H, "Till")
    zurich = await C.account(client, H, "Zurich", currency_code=fx)
    await _set_balance(db, till, 100)
    await _set_balance(db, zurich, 1250)

    s = (await client.get("/api/cash/summary", headers=H)).json()
    assert s["total_cash"] == pytest.approx(100 + 1250 * 1.1)      # 1,475, not 1,350
    assert s["unconverted"] == []
    z = next(a for a in s["accounts"] if a["id"] == zurich)
    assert z["currency_code"] == fx and z["balance"] == 1250        # its own line stays in CHF
    assert z["currency_symbol"]


@pytest.mark.asyncio
async def test_foreign_till_without_a_rate_is_shown_apart_not_summed(client, db):
    H, _, _ = await C.shop(client)
    home = await _home(client, H)
    fx = "JPY" if home != "JPY" else "CHF"
    till = await C.account(client, H, "Till")
    box = await C.account(client, H, "Yen box")
    await _set_balance(db, till, 100)
    await _set_balance(db, box, 5000, code=fx)                      # no rate registered for it

    s = (await client.get("/api/cash/summary", headers=H)).json()
    assert s["total_cash"] == pytest.approx(100)
    assert s["unconverted"] == [{"code": fx, "symbol": s["unconverted"][0]["symbol"], "amount": 5000}]
