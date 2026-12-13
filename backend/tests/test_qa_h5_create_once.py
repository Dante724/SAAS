"""QA H5: a double click on "Create product & add stock" or "Create job kit" made two.

Both creates now honour the app's Idempotency-Key (backend/services/idempotency.py): the drawer
sends one key per create, and a repeat with that key gets the first answer back instead of a
second product / kit (or, for a product, a confusing "name already used" error for the one it
just made). The key is per shop: another shop's request with the same key is its own.
"""
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import Bundle, Part
from backend.tests import kit_helpers as K


async def _other_shop(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _count(db, model, name) -> int:
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(model).where(model.name == name))).scalar_one()


PRODUCT = {"name": "iPhone 13 screen", "sku": "IP13-SCR", "sell_price": 120, "cost_price": 60}


@pytest.mark.asyncio
async def test_product_create_sent_twice_with_one_key_makes_one(client, tenant, db):
    h = {**tenant, "Idempotency-Key": "web-" + uuid.uuid4().hex}
    first = await client.post("/api/catalog/products", headers=h, json=PRODUCT)
    assert first.status_code == 201, first.text
    again = await client.post("/api/catalog/products", headers=h, json=PRODUCT)
    assert again.status_code == 201, again.text      # the replay answers as the create did
    assert again.json()["id"] == first.json()["id"]
    assert await _count(db, Part, PRODUCT["name"]) == 1


@pytest.mark.asyncio
async def test_product_create_new_key_still_checks_the_name(client, tenant):
    first = await client.post("/api/catalog/products", json=PRODUCT,
                              headers={**tenant, "Idempotency-Key": "web-" + uuid.uuid4().hex})
    assert first.status_code == 201, first.text
    second = await client.post("/api/catalog/products", json=PRODUCT,
                               headers={**tenant, "Idempotency-Key": "web-" + uuid.uuid4().hex})
    assert second.status_code == 409, second.text            # a real second create is still refused


@pytest.mark.asyncio
async def test_product_key_is_per_shop(client, tenant, db):
    key = "web-" + uuid.uuid4().hex
    mine = await client.post("/api/catalog/products", json=PRODUCT, headers={**tenant, "Idempotency-Key": key})
    other = await _other_shop(client)
    theirs = await client.post("/api/catalog/products", json=PRODUCT, headers={**other, "Idempotency-Key": key})
    assert theirs.status_code == 201, theirs.text
    assert theirs.json()["id"] != mine.json()["id"]          # not handed the first shop's product
    assert (await client.get(f"/api/catalog/products/{mine.json()['id']}", headers=other)).status_code == 404
    assert await _count(db, Part, PRODUCT["name"]) == 2


async def _kit_body(client, h):
    pid = await K.part(client, h, await K.loc(client, h), "Screen", 50, 10, qty=0)
    return {"name": "Screen replacement kit", "price_mode": "sum", "price": 0,
            "components": [{"ref_type": "product", "ref_id": pid, "qty": 1}]}


@pytest.mark.asyncio
async def test_kit_create_sent_twice_with_one_key_makes_one(client, tenant, db):
    body = await _kit_body(client, tenant)
    h = {**tenant, "Idempotency-Key": "web-" + uuid.uuid4().hex}
    first = await client.post("/api/bundles", headers=h, json=body)
    assert first.status_code == 201, first.text
    again = await client.post("/api/bundles", headers=h, json=body)
    assert again.status_code == 201, again.text      # the replay answers as the create did
    assert again.json()["id"] == first.json()["id"]
    assert await _count(db, Bundle, body["name"]) == 1


@pytest.mark.asyncio
async def test_kit_key_is_per_shop(client, tenant, db):
    key = "web-" + uuid.uuid4().hex
    mine = await client.post("/api/bundles", json=await _kit_body(client, tenant),
                             headers={**tenant, "Idempotency-Key": key})
    assert mine.status_code == 201, mine.text
    other = await _other_shop(client)
    theirs = await client.post("/api/bundles", json=await _kit_body(client, other),
                               headers={**other, "Idempotency-Key": key})
    assert theirs.status_code == 201, theirs.text
    assert theirs.json()["id"] != mine.json()["id"]
    ids = {b["id"] for b in (await client.get("/api/bundles", headers=other)).json()["items"]}
    assert mine.json()["id"] not in ids
