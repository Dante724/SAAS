"""QA 2026-12-13, batch 5: inventory, chats.

Bug 5   A double-click on "Create product" / "Create job kit" made two. The drawer sends one
        Idempotency-Key per opened form; a repeat with it returns the first answer.
Bug 18  With no provider for the channel a chat reply was stored as "sent". It is now stored
        as not delivered, and the thread isn't marked replied.
"""
import uuid

import pytest

from backend.tests.kit_helpers import service


@pytest.mark.asyncio
async def test_bug5_create_product_twice_with_one_key_makes_one(client, tenant):
    key = {**tenant, "Idempotency-Key": str(uuid.uuid4())}
    body = {"name": f"Screen {uuid.uuid4().hex[:6]}", "sell_price": 50}
    a = await client.post("/api/catalog/products", json=body, headers=key)
    b = await client.post("/api/catalog/products", json=body, headers=key)
    assert a.status_code == 201, a.text
    assert b.status_code in (200, 201), b.text
    assert a.json()["id"] == b.json()["id"]
    r = await client.get(f"/api/catalog/products?q={body['name']}", headers=tenant)
    items = r.json().get("items", r.json())
    assert len([p for p in items if p["name"] == body["name"]]) == 1


@pytest.mark.asyncio
async def test_bug5_create_job_kit_twice_with_one_key_makes_one(client, tenant):
    sid = await service(client, tenant, "Labour", 30)
    key = {**tenant, "Idempotency-Key": str(uuid.uuid4())}
    body = {"name": f"Kit {uuid.uuid4().hex[:6]}", "price_mode": "sum", "price": 0,
            "components": [{"ref_type": "service", "ref_id": sid, "qty": 1}]}
    a = await client.post("/api/bundles", json=body, headers=key)
    b = await client.post("/api/bundles", json=body, headers=key)
    assert a.status_code == 201, a.text
    assert b.status_code in (200, 201), b.text
    assert a.json()["id"] == b.json()["id"]
    kits = (await client.get("/api/bundles", headers=tenant)).json()
    kits = kits.get("items", kits)
    assert len([k for k in kits if k["name"] == body["name"]]) == 1


@pytest.mark.asyncio
async def test_bug18_reply_with_no_provider_is_stored_as_not_delivered(client, tenant):
    t = (await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+15550109999"},
                           headers=tenant)).json()
    r = await client.post(f"/api/chats/threads/{t['id']}/send", json={"body": "Ready to collect"}, headers=tenant)
    assert r.status_code == 201, r.text
    res = r.json()
    assert res["simulated"] is True
    assert res["status"] == "not_delivered"
    assert res["thread_status"] != "replied"
    msgs = (await client.get(f"/api/chats/threads/{t['id']}/messages", headers=tenant)).json()["items"]
    out = [m for m in msgs if m["direction"] == "out"]
    assert out and out[-1]["status"] == "not_delivered"


@pytest.mark.asyncio
async def test_bug18_send_twice_with_one_key_stores_one_message(client, tenant):
    t = (await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+15550108888"},
                           headers=tenant)).json()
    key = {**tenant, "Idempotency-Key": str(uuid.uuid4())}
    a = await client.post(f"/api/chats/threads/{t['id']}/send", json={"body": "On our way"}, headers=key)
    b = await client.post(f"/api/chats/threads/{t['id']}/send", json={"body": "On our way"}, headers=key)
    assert a.status_code == 201 and b.status_code in (200, 201), (a.text, b.text)
    assert a.json()["id"] == b.json()["id"]
    msgs = (await client.get(f"/api/chats/threads/{t['id']}/messages", headers=tenant)).json()["items"]
    assert len([m for m in msgs if m["direction"] == "out"]) == 1
