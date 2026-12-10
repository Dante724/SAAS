"""F7 (W1-07): the home (base) currency could be changed after invoices and payments existed, so
every past amount would then show in the wrong currency. `PUT /company` now refuses a change of
`currency_code` with 409 once the shop has money in its books. The lock is worked out at the
time of the change with EXISTS queries (no stamped column that could go stale)."""
import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C


async def _company(client, H):
    return (await client.get("/api/staff/company", headers=H)).json()


def _other(code):
    return "GBP" if code != "GBP" else "EUR"


async def _change(client, H, code, **extra):
    return await client.put("/api/staff/company", headers=H, json={"currency_code": code, **extra})


def _is_lock(r):
    assert r.status_code == 409, r.text
    body = r.json()
    d = body.get("detail")
    text = d if isinstance(d, str) else d.get("message", str(body)) if isinstance(d, dict) else str(body)
    assert "home currency" in text.lower(), text
    assert text.startswith("Home currency can't change once "), text
    assert "Contact support if it was set up wrong." in text, text
    assert "\u2014" not in text, text      # no em dash in UI copy
    return text


@pytest.mark.asyncio
async def test_base_currency_locked_once_invoices_exist(client, db):
    from backend.models import Invoice
    H, org, _ = await C.shop(client)
    before = (await _company(client, H))["currency_code"]
    db.add(Invoice(org_id=org, invoice_number="INV-1", total=10))
    await db.commit()
    text = _is_lock(await _change(client, H, _other(before)))
    assert text == (f"Home currency can't change once invoices exist, because past amounts are in {before}. "
                    "Contact support if it was set up wrong."), text
    assert (await _company(client, H))["currency_code"] == before


@pytest.mark.asyncio
async def test_base_currency_locked_once_transactions_exist(client):
    H, org, loc = await C.shop(client)
    before = (await _company(client, H))["currency_code"]
    till = await C.account(client, H, "Till")
    oid, _ = await C.job(client, H, loc, amount=50)
    await C.pay(client, H, oid, till, 50)
    _is_lock(await _change(client, H, _other(before)))
    assert (await _company(client, H))["currency_code"] == before


@pytest.mark.asyncio
async def test_base_currency_locked_once_foreign_account_exists(client):
    H, _, _ = await C.shop(client)
    before = (await _company(client, H))["currency_code"]
    sec = "JPY" if before != "JPY" else "CHF"
    r = await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": 0.5})
    assert r.status_code == 201, r.text
    await C.account(client, H, "Yen box", currency_code=sec)
    _is_lock(await _change(client, H, _other(before)))


@pytest.mark.asyncio
async def test_base_currency_locked_once_extra_currency_is_set_up(client):
    """Extra currencies hold rates *against the home currency*: a new home would make them wrong."""
    H, _, _ = await C.shop(client)
    before = (await _company(client, H))["currency_code"]
    sec = "JPY" if before != "JPY" else "CHF"
    await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": 0.5})
    _is_lock(await _change(client, H, _other(before)))


@pytest.mark.asyncio
async def test_base_currency_change_allowed_on_empty_shop(client):
    H, _, _ = await C.shop(client)
    before = (await _company(client, H))["currency_code"]
    r = await _change(client, H, _other(before))
    assert r.status_code == 200, r.text
    assert (await _company(client, H))["currency_code"] == _other(before)


@pytest.mark.asyncio
async def test_resaving_settings_with_the_same_code_is_fine_once_locked(client, db):
    """The settings screen sends every field on save: an unchanged code must not trip the lock."""
    from backend.models import Invoice
    H, org, _ = await C.shop(client)
    co = await _company(client, H)
    db.add(Invoice(org_id=org, invoice_number="INV-1", total=10))
    await db.commit()
    r = await client.put("/api/staff/company", headers=H, json={
        "currency_code": co["currency_code"], "currency": co["currency"], "name": "Renamed"})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_code_change_derives_symbol(client):
    H, _, _ = await C.shop(client)
    co = await _company(client, H)
    target = "GBP" if co["currency_code"] != "GBP" else "EUR"
    # the screen resends the old symbol next to the new code: the new code's symbol wins
    r = await _change(client, H, target, currency=co["currency"])
    assert r.status_code == 200, r.text
    after = await _company(client, H)
    assert after["currency_code"] == target
    assert after["currency"] == {"GBP": "£", "EUR": "€"}[target]


@pytest.mark.asyncio
async def test_symbol_only_change_cannot_contradict_code(client):
    H, _, _ = await C.shop(client)
    await _change(client, H, "USD")
    r = await client.put("/api/staff/company", headers=H, json={"currency": "₹"})
    assert r.status_code == 422, r.text
    assert (await _company(client, H))["currency"] == "$"
    # a shop's own spelling of its symbol is still fine
    r = await client.put("/api/staff/company", headers=H, json={"currency": "US$"})
    assert r.status_code == 200, r.text
    assert (await _company(client, H))["currency"] == "US$"
