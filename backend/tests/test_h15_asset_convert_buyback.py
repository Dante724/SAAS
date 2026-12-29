"""H-15 (Orderry parity) — converting an asset into a product treats a customer's item as a
buy-back: the payout is recorded (cashbox expense or customer credit) and the asset stops being
the customer's. A customer's phone can't silently become shop stock at cost 0 while still listed
as hers.
"""
import pytest
from sqlalchemy import select

from backend.models import Device

pytestmark = pytest.mark.asyncio


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _client_asset(client, H, loc):
    cid = (await client.post("/api/clients", json={"name": "Jane"}, headers=H)).json()["id"]
    did = (await client.post("/api/assets", headers=H, json={
        "owner_type": "client", "client_id": cid, "brand": "Apple", "model": "iPhone 13",
        "serial": "SN-JANE-1", "location_id": loc})).json()["id"]
    return cid, did


async def test_convert_customer_asset_requires_a_payout_figure(client, tenant):
    loc = await _loc(client, tenant)
    _cid, did = await _client_asset(client, tenant, loc)
    # omitting cost_price (what we paid the customer) is refused
    r = await client.post("/api/conversions/asset-to-product", headers=tenant, json={
        "device_id": did, "sell_price": 200, "location_id": loc})
    assert r.status_code == 422, r.text


async def test_convert_customer_asset_records_credit_and_unlinks(client, tenant, db):
    loc = await _loc(client, tenant)
    cid, did = await _client_asset(client, tenant, loc)
    r = await client.post("/api/conversions/asset-to-product", headers=tenant, json={
        "device_id": did, "cost_price": 120, "sell_price": 200, "location_id": loc,
        "to_credit": True})
    assert r.status_code == 201, r.text

    # the device is no longer the customer's
    dev = (await db.execute(select(Device).where(Device.id == did))).scalar_one()
    assert dev.client_id is None, dev.client_id
    assert dev.owner_type == "company"

    # the customer was credited the buy-back (their balance reflects the 120 owed to them)
    bal = (await client.get(f"/api/clients/{cid}", headers=tenant)).json().get("balance")
    assert bal is not None and abs(float(bal)) >= 120 - 0.01, bal
