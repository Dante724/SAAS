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


# ── PR 317 review fixes ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_not_delivered_reply_is_not_delivered_on_the_customer_timeline(client, tenant):
    from backend.services import chat_status as cs
    assert {"failed", "not_delivered"} <= set(cs.UNDELIVERED)
    cid = (await client.post("/api/clients", json={"name": "Timeline Tess", "phone": "+15550107777"},
                             headers=tenant)).json()["id"]
    t = (await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+15550107777"},
                           headers=tenant)).json()
    assert t["client_id"] == cid
    r = await client.post(f"/api/chats/threads/{t['id']}/send", json={"body": "Your phone is ready"},
                          headers=tenant)
    assert r.json()["status"] == "not_delivered"
    items = (await client.get(f"/api/clients/{cid}/communication", headers=tenant)).json()["items"]
    out = [i for i in items if i["body"] == "Your phone is ready"]
    assert out and out[0]["delivered"] is False


@pytest.mark.asyncio
async def test_new_chat_number_is_stored_e164_and_inbound_reply_joins_it(client, tenant, db):
    from backend.services import chat_status as cs
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    t = (await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+1 555 555 0123"},
                           headers=tenant)).json()
    assert t["contact_phone"] == "+15555550123"
    thread, msg = await cs.ingest_inbound(db, org, channel="sms", handle="+15555550123", body="Thanks!")
    await db.commit()
    assert msg is not None and thread.id == t["id"]


@pytest.mark.asyncio
async def test_new_chat_twice_for_one_number_returns_the_same_thread(client, tenant):
    a = (await client.post("/api/chats/threads", json={"channel": "whatsapp", "contact_phone": "+1 555 555 0144"},
                           headers=tenant)).json()
    b = (await client.post("/api/chats/threads", json={"channel": "whatsapp", "contact_phone": "+15555550144"},
                           headers=tenant)).json()
    assert a["id"] == b["id"]
    other = (await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+15555550144"},
                               headers=tenant)).json()
    assert other["id"] != a["id"]        # a different channel is a different conversation


@pytest.mark.asyncio
async def test_issuing_a_portal_link_is_logged(client, tenant, db):
    from sqlalchemy import select

    from backend.models import AuditLog
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    cid = (await client.post("/api/clients", json={"name": "Portal Pat"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/clients/{cid}/portal-link", headers=tenant)
    assert r.status_code == 200, r.text
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                    AuditLog.action == "client.portal_link_issue"))).scalars().all()
    assert len(rows) == 1 and rows[0].entity_id == cid
    assert r.json()["portal_token"] not in str(rows[0].diff or "")     # the token itself is never logged
