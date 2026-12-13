"""QA fix H1: a customer's tax ID, registration number and billing address survive a save.

The client endpoint never returned these three fields, so the customer drawer loaded them as
blank and its next save PATCHed them back to null: any edit to an unrelated field wiped them.
"""
import uuid

import pytest

BILLING = {"tax_id": "GB123456789", "reg_no": "09876543", "billing_address": "1 Ledger Lane, Leeds"}


async def _other_tenant(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Admin B", "email": f"b-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _customer(client, h):
    r = await client.post("/api/clients", json={"name": "Acme Ltd", **BILLING}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_get_returns_billing_fields(client, tenant):
    cid = await _customer(client, tenant)
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert {k: got.get(k) for k in BILLING} == BILLING


@pytest.mark.asyncio
async def test_patch_of_another_field_keeps_billing_fields(client, tenant):
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"addr_city": "York"}, headers=tenant)
    assert r.status_code == 200, r.text
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert got["addr_city"] == "York"
    assert {k: got.get(k) for k in BILLING} == BILLING


@pytest.mark.asyncio
async def test_billing_fields_can_be_changed_and_cleared(client, tenant):
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"tax_id": "GB000", "billing_address": None},
                           headers=tenant)
    assert r.status_code == 200, r.text
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert got["tax_id"] == "GB000" and got["billing_address"] is None
    assert got["reg_no"] == BILLING["reg_no"]


@pytest.mark.asyncio
async def test_other_shop_cannot_read_or_change_billing_fields(client, tenant):
    cid = await _customer(client, tenant)
    other = await _other_tenant(client)
    assert (await client.get(f"/api/clients/{cid}", headers=other)).status_code == 404
    r = await client.patch(f"/api/clients/{cid}", json={"tax_id": "HACKED"}, headers=other)
    assert r.status_code == 404, r.text
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert got["tax_id"] == BILLING["tax_id"]
