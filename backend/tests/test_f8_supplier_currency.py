"""F8 follow-up (QA N4): a supplier's Currency defaulted to "₹" in the model, so a new US shop
saw rupees on every supplier it added. A new supplier now takes the shop's own symbol, by every
route that creates one (Suppliers screen, a contact marked as supplier); an explicit value wins."""
import uuid

import pytest


async def _shop(client, **extra):
    r = await client.post("/api/auth/register", json={
        "org_name": "Sup Co", "name": "Owner", "email": f"s-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345", **extra})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _supplier(client, H, sid):
    rows = (await client.get("/api/suppliers", headers=H)).json()
    rows = rows.get("items", rows) if isinstance(rows, dict) else rows
    return next(s for s in rows if s["id"] == sid)


@pytest.mark.asyncio
async def test_new_supplier_takes_the_shops_symbol_not_rupees(client):
    H = await _shop(client, country="US")
    r = await client.post("/api/suppliers", json={"name": "Acme", "email": "a@acme.test"}, headers=H)
    assert r.status_code in (200, 201), r.text
    assert (await _supplier(client, H, r.json()["id"]))["currency"] == "$"


@pytest.mark.asyncio
async def test_explicit_supplier_currency_is_kept(client):
    H = await _shop(client, country="US")
    r = await client.post("/api/suppliers", json={"name": "Euro Parts", "currency": "€"}, headers=H)
    assert (await _supplier(client, H, r.json()["id"]))["currency"] == "€"


@pytest.mark.asyncio
async def test_contact_marked_supplier_takes_the_shops_symbol(client):
    H = await _shop(client, country="GB")
    r = await client.post("/api/clients", json={"name": "Parts Ltd", "is_supplier": True}, headers=H)
    assert r.status_code in (200, 201), r.text
    rows = (await client.get("/api/suppliers", headers=H)).json()
    rows = rows.get("items", rows) if isinstance(rows, dict) else rows
    assert [s["currency"] for s in rows if s["name"] == "Parts Ltd"] == ["£"]


@pytest.mark.asyncio
async def test_indian_shop_suppliers_still_rupees(client):
    H = await _shop(client, country="IN")
    r = await client.post("/api/suppliers", json={"name": "Mumbai Parts"}, headers=H)
    assert (await _supplier(client, H, r.json()["id"]))["currency"] == "₹"
