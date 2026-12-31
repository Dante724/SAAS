"""P2-11 — team notes on the job and the customer (owner decision D12).

A team note is a ChatMessage with kind="note" and direction="note". It belongs to a job and/or a
customer, never to a chat thread, and shows in the chat timeline of that job's / customer's threads
as an internal entry. It must never reach the customer by any path: no transport is called when
it is written, no existing send path ever carries its text, AI drafts, the thread status and the
customer's Communication tab never see it. It IS in the customer's data export (marked internal),
is erased with the customer, and retention deletes it like any other message.

Runs on SQLite (main job) and Postgres (backend-postgres job), like the rest of the suite.
"""
import os
import re
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.models import ChatMessage, ChatThread
from backend.services.dates import now_utc

SECRET = "TEAM-NOTE-" + uuid.uuid4().hex[:10]
BACKEND = Path(__file__).resolve().parents[1]


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _job(client, H, *, phone="+15550111"):
    cid = (await client.post("/api/clients", json={"name": "Sam Rivera", "phone": phone,
                                                   "email": "sam@x.dev"}, headers=H)).json()["id"]
    r = await client.post("/api/orders", json={"client_id": cid, "complaint": "screen"}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"], cid


async def _thread(client, H, db, *, phone="+15550111", order_id=None, opener="Is my phone ready?"):
    r = await client.post("/api/chats/threads", json={"channel": "whatsapp", "contact_phone": phone,
                                                      "first_message": opener}, headers=H)
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    if order_id:
        t = (await db.execute(select(ChatThread).where(ChatThread.id == tid))).scalar_one()
        t.order_id = order_id
        await db.commit()
    return tid


async def _note(client, H, **kw):
    return await client.post("/api/chats/notes", json={"body": SECRET, **kw}, headers=H)


# ── writing and reading ──────────────────────────────────────────────────────

async def test_job_note_shows_in_the_job_chat_timeline_as_internal(client, tenant, db):
    oid, cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    r = await _note(client, tenant, order_id=oid)
    assert r.status_code == 201, r.text
    note = r.json()
    assert note["kind"] == "note" and note["internal"] is True and note["author"] == "Admin"

    items = (await client.get(f"/api/chats/threads/{tid}/messages", headers=tenant)).json()["items"]
    notes = [m for m in items if m.get("kind") == "note"]
    assert len(notes) == 1
    assert notes[0]["body"] == SECRET and notes[0]["direction"] == "note"
    assert notes[0]["author"] == "Admin" and notes[0]["internal"] is True
    # the customer's own messages are still plain messages
    assert [m["kind"] for m in items if m["direction"] == "in"] == ["message"]

    stored = (await db.execute(select(ChatMessage).where(ChatMessage.id == note["id"]))).scalar_one()
    # a job note follows its job (its customer is read through the job)
    assert stored.thread_id is None and stored.order_id == oid and stored.client_id is None
    assert stored.kind == "note" and stored.direction == "note"


async def test_customer_note_shows_in_every_thread_of_that_customer(client, tenant, db):
    _oid, cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db)          # linked to the customer by phone
    assert (await _note(client, tenant, client_id=cid)).status_code == 201
    items = (await client.get(f"/api/chats/threads/{tid}/messages", headers=tenant)).json()["items"]
    assert [m["body"] for m in items if m["kind"] == "note"] == [SECRET]
    listed = (await client.get(f"/api/chats/notes?client_id={cid}", headers=tenant)).json()["items"]
    assert [n["body"] for n in listed] == [SECRET]


async def test_job_notes_list_for_the_note_box(client, tenant):
    oid, cid = await _job(client, tenant)
    await _note(client, tenant, order_id=oid)
    await client.post("/api/chats/notes", json={"body": "customer-only", "client_id": cid}, headers=tenant)
    job = (await client.get(f"/api/chats/notes?order_id={oid}", headers=tenant)).json()["items"]
    assert [n["body"] for n in job] == [SECRET]           # the customer note is not on the job
    cust = (await client.get(f"/api/chats/notes?client_id={cid}", headers=tenant)).json()["items"]
    assert sorted(n["body"] for n in cust) == sorted([SECRET, "customer-only"])  # a job note is the customer's too


async def test_a_job_note_follows_the_job_to_another_customer(client, tenant, db):
    from backend.models import Order
    oid, cid = await _job(client, tenant)
    _o2, other = await _job(client, tenant, phone="+15550999")
    await _note(client, tenant, order_id=oid)
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.client_id = other
    await db.commit()
    old = (await client.get(f"/api/chats/notes?client_id={cid}", headers=tenant)).json()["items"]
    new = (await client.get(f"/api/chats/notes?client_id={other}", headers=tenant)).json()["items"]
    assert old == [] and [n["body"] for n in new] == [SECRET]
    out = (await client.get(f"/api/compliance/gdpr/client/{cid}/export", headers=tenant)).json()
    assert out["team_notes"] == []


async def test_note_validation(client, tenant):
    oid, _cid = await _job(client, tenant)
    _o2, other_client = await _job(client, tenant, phone="+15550999")
    assert (await client.post("/api/chats/notes", json={"body": "  ", "order_id": oid},
                              headers=tenant)).status_code == 400
    assert (await client.post("/api/chats/notes", json={"body": "x"}, headers=tenant)).status_code == 422
    # a job note can't be filed under somebody else's customer
    assert (await client.post("/api/chats/notes", json={"body": "x", "order_id": oid, "client_id": other_client},
                              headers=tenant)).status_code == 422
    assert (await client.post("/api/chats/notes", json={"body": "x" * 4001, "order_id": oid},
                              headers=tenant)).status_code == 422
    assert (await client.get("/api/chats/notes", headers=tenant)).status_code == 422


async def test_another_shop_cannot_read_or_write_notes(client, tenant):
    oid, cid = await _job(client, tenant)
    await _note(client, tenant, order_id=oid)
    email = f"other-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "Eve", "email": email,
                                                       "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await _note(client, other, order_id=oid)).status_code == 404
    assert (await _note(client, other, client_id=cid)).status_code == 404
    assert (await client.get(f"/api/chats/notes?order_id={oid}", headers=other)).status_code == 404


# ── activity log, removing a note, the contact delete guard, API keys, timeline cap ──

async def _audit(db, action, entity_id):
    from backend.models import AuditLog
    db.expire_all()
    return (await db.execute(select(AuditLog).where(AuditLog.action == action,
                                                    AuditLog.entity_id == entity_id))).scalars().all()


async def _staff(client, H, perms):
    role = (await client.post("/api/staff/roles", json={"name": f"R {uuid.uuid4().hex[:6]}", "permissions": perms},
                              headers=H)).json()
    email = f"e-{uuid.uuid4().hex[:6]}@t.dev"
    await client.post("/api/staff/employees", json={"name": "Tech", "email": email, "password": "pw-test-12345",
                                                    "role_id": role["id"]}, headers=H)
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def test_adding_a_note_writes_an_activity_line(client, tenant, db):
    oid, cid = await _job(client, tenant)
    job_note = (await _note(client, tenant, order_id=oid)).json()
    cust_note = (await _note(client, tenant, client_id=cid)).json()
    rows = await _audit(db, "team_note.add", oid)
    assert len(rows) == 1 and rows[0].entity_type == "order" and rows[0].diff["note_id"] == job_note["id"]
    rows = await _audit(db, "team_note.add", cid)
    assert len(rows) == 1 and rows[0].entity_type == "client" and rows[0].diff["note_id"] == cust_note["id"]
    assert all(SECRET not in str(r.diff) for r in rows)        # the log names the note, not its text


async def test_the_author_deletes_their_note_and_it_is_logged(client, tenant, db):
    oid, _cid = await _job(client, tenant)
    n = (await _note(client, tenant, order_id=oid)).json()
    assert n["can_delete"] is True
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=tenant)).status_code == 200
    assert (await client.get(f"/api/chats/notes?order_id={oid}", headers=tenant)).json()["items"] == []
    rows = await _audit(db, "team_note.delete", oid)
    assert len(rows) == 1 and rows[0].diff["note_id"] == n["id"]
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=tenant)).status_code == 404


async def test_someone_else_needs_delete_rights_to_remove_a_note(client, tenant, db):
    oid, _cid = await _job(client, tenant)
    n = (await _note(client, tenant, order_id=oid)).json()
    tech = await _staff(client, tenant, {"can_create_tickets": True})
    items = (await client.get(f"/api/chats/notes?order_id={oid}", headers=tech)).json()["items"]
    assert [i["can_delete"] for i in items] == [False]
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=tech)).status_code == 403
    mine = (await client.post("/api/chats/notes", json={"body": "tech's own", "order_id": oid}, headers=tech)).json()
    assert (await client.delete(f"/api/chats/notes/{mine['id']}", headers=tech)).status_code == 200
    boss = await _staff(client, tenant, {"can_create_tickets": True, "can_delete_orders": True})
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=boss)).status_code == 200


async def test_another_shop_cannot_delete_a_note(client, tenant):
    oid, _cid = await _job(client, tenant)
    n = (await _note(client, tenant, order_id=oid)).json()
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "Eve",
                                                       "email": f"o-{uuid.uuid4().hex[:8]}@t.dev",
                                                       "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=other)).status_code == 404


async def test_a_contact_with_only_a_note_can_be_deleted_one_with_a_job_cannot(client, tenant, db):
    lone = (await client.post("/api/clients", json={"name": "Walk-in", "phone": "+15550333"},
                              headers=tenant)).json()["id"]
    await _note(client, tenant, client_id=lone)
    assert (await client.delete(f"/api/clients/{lone}", headers=tenant)).status_code == 200
    db.expire_all()
    assert (await db.execute(select(ChatMessage).where(ChatMessage.client_id == lone))).scalars().all() == []

    oid, cid = await _job(client, tenant)
    await _note(client, tenant, client_id=cid)
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 409
    # bulk delete: the noted-only contact goes, the one with a job is skipped
    lone2 = (await client.post("/api/clients", json={"name": "Walk-in 2", "phone": "+15550444"},
                               headers=tenant)).json()["id"]
    await _note(client, tenant, client_id=lone2)
    r = (await client.post("/api/clients/bulk-delete", json={"ids": [lone2, cid]}, headers=tenant)).json()
    assert r["deleted"] == [lone2] and [s["id"] for s in r["skipped"]] == [cid]
    db.expire_all()
    left = (await db.execute(select(ChatMessage.body).where(ChatMessage.kind == "note"))).scalars().all()
    assert SECRET in left              # the kept contact's note (and the job's) are untouched


async def test_contact_delete_keeps_a_30_day_copy_without_its_team_notes(client, tenant, db):
    """P2-14 keeps a restorable copy of a deleted contact. Its team notes still go with the
    contact: they are not in the copy, and restoring the contact does not bring them back."""
    from backend.models import DeletedRecord
    from backend.services import recently_deleted
    lone = (await client.post("/api/clients", json={"name": "Walk-in", "phone": "+15550555"},
                              headers=tenant)).json()["id"]
    await _note(client, tenant, client_id=lone)
    assert (await client.delete(f"/api/clients/{lone}", headers=tenant)).status_code == 200
    db.expire_all()
    assert (await db.execute(select(ChatMessage).where(ChatMessage.client_id == lone))).scalars().all() == []
    kept = (await db.execute(select(DeletedRecord).where(DeletedRecord.entity_id == lone))).scalars().all()
    assert len(kept) == 1
    assert SECRET not in str(recently_deleted.snapshot_of(kept[0]))     # the copy holds the contact only
    listed = (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"]
    assert lone in [i["client_id"] for i in listed]

    r = await client.post(f"/api/clients/recently-deleted/{lone}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.execute(select(ChatMessage).where(ChatMessage.client_id == lone))).scalars().all() == []
    notes = (await client.get(f"/api/chats/notes?client_id={lone}", headers=tenant)).json()
    assert notes["items"] == []
    # the restored contact takes new notes as usual
    assert (await _note(client, tenant, client_id=lone)).status_code in (200, 201)


async def test_api_keys_cannot_use_team_notes(client, tenant):
    oid, _cid = await _job(client, tenant)
    n = (await _note(client, tenant, order_id=oid)).json()
    made = await client.post("/api/api-keys", json={"name": "zap", "scopes": ["read", "write"],
                                                    "password": "pw-test-12345"}, headers=tenant)
    assert made.status_code == 201, made.text
    key = {"Authorization": f"Bearer {made.json()['key']}"}
    assert (await client.post("/api/chats/notes", json={"body": "x", "order_id": oid}, headers=key)).status_code == 401
    assert (await client.get(f"/api/chats/notes?order_id={oid}", headers=key)).status_code == 401
    assert (await client.delete(f"/api/chats/notes/{n['id']}", headers=key)).status_code == 401


async def test_the_timeline_shows_only_the_newest_notes(client, tenant, db, monkeypatch):
    from backend.routers import chats
    monkeypatch.setattr(chats, "TIMELINE_NOTES", 3)
    me = await _me(client, tenant)
    oid, _cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    base = now_utc() - timedelta(hours=1)
    for i in range(5):
        db.add(ChatMessage(org_id=me["org_id"], order_id=oid, kind="note", direction="note", status="note",
                           body=f"n{i}", created_at=base + timedelta(minutes=i)))
    await db.commit()
    items = (await client.get(f"/api/chats/threads/{tid}/messages", headers=tenant)).json()["items"]
    assert [m["body"] for m in items if m["kind"] == "note"] == ["n2", "n3", "n4"]
    assert [m["direction"] for m in items if m["kind"] == "message"] == ["in"]
    assert "can_delete" not in items[0]          # no delete control in the timeline


# ── never reaches the customer ───────────────────────────────────────────────

@pytest.fixture
def transports(monkeypatch):
    """Record every outbound call any provider could make: the notification adapters (SMS,
    WhatsApp via Twilio, email via SMTP, the simulated adapter), the Meta / WhatsApp Cloud sender,
    and raw HTTP (Twilio, Meta Graph, Telegram, any webhook) and SMTP at the socket's door."""
    import smtplib

    import httpx

    from backend.services import messaging, notifications

    sent: list[str] = []

    def rec(*parts):
        sent.append(" ".join(str(p) for p in parts if p is not None))

    for cls in (notifications.SimulatedAdapter, notifications.SmtpEmailAdapter, notifications.TwilioAdapter):
        orig = cls.send

        async def spy(self, *a, _orig=orig, **kw):
            rec(kw.get("recipient"), kw.get("subject"), kw.get("body"), *a)
            return await _orig(self, *a, **kw)
        monkeypatch.setattr(cls, "send", spy)

    orig_msg = messaging.send

    async def msg_spy(channel, to, body, creds=None):
        rec(channel, to, body)
        return await orig_msg(channel, to, body, creds)
    monkeypatch.setattr(messaging, "send", msg_spy)

    orig_http = httpx.AsyncClient.send

    async def http_spy(self, request, *a, **kw):
        if request.url.host != "test":       # the test's own calls into the app are not outbound
            rec(request.url, request.content.decode(errors="ignore") if request.content else "")
        return await orig_http(self, request, *a, **kw)
    monkeypatch.setattr(httpx.AsyncClient, "send", http_spy)

    def smtp_spy(self, from_addr, to_addrs, msg, *a, **kw):
        rec("smtp", to_addrs, msg)
        return {}
    monkeypatch.setattr(smtplib.SMTP, "sendmail", smtp_spy)
    return sent


async def test_writing_a_note_calls_no_transport_and_is_not_a_reply(client, tenant, db, transports):
    oid, cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    before = (await db.execute(select(ChatThread).where(ChatThread.id == tid))).scalar_one()
    status, last_msg = before.status, before.last_message_at
    assert (await _note(client, tenant, order_id=oid)).status_code == 201
    assert (await _note(client, tenant, client_id=cid)).status_code == 201
    assert transports == []
    db.expire_all()
    t = (await db.execute(select(ChatThread).where(ChatThread.id == tid))).scalar_one()
    assert t.last_outbound_at is None and t.status == status == "new" and t.last_message_at == last_msg


async def test_no_existing_send_path_ever_carries_a_note(client, tenant, db, transports, monkeypatch):
    """Write notes, then drive every path that sends to a customer: a chat reply on each channel,
    the client Communication tab on each channel, the AI draft, converting the chat, a status
    change that fires the customer notification, an invoice email. The note text is in none."""
    oid, cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    await _note(client, tenant, order_id=oid)
    await _note(client, tenant, client_id=cid)

    from backend.services import ai as ai_svc
    drafts: list[str] = []

    async def fake_suggest(*, customer_message, context=""):
        drafts.append(customer_message + " " + context)
        return {"reply": "ok"}
    monkeypatch.setattr(ai_svc, "suggest_reply", fake_suggest)

    t = (await db.execute(select(ChatThread).where(ChatThread.id == tid))).scalar_one()
    for channel in ("whatsapp", "sms", "email", "facebook", "instagram"):
        t.channel = channel
        await db.commit()
        r = await client.post(f"/api/chats/threads/{tid}/send", json={"body": f"reply on {channel}"},
                              headers=tenant)
        assert r.status_code == 201, r.text
    for channel in ("email", "sms", "whatsapp", "facebook", "instagram"):
        await client.post(f"/api/clients/{cid}/communication", json={"channel": channel, "body": "hello"},
                          headers=tenant)
    assert (await client.post(f"/api/ai/chat/{tid}/suggest", headers=tenant)).status_code == 200
    await client.post(f"/api/clients/{cid}/communication/suggest", json={}, headers=tenant)
    await client.post(f"/api/chats/threads/{tid}/to-lead", headers=tenant)
    # an automatic customer text on every status change, with the customer-facing variables
    from backend.models import NotificationRule, NotificationTemplate
    from backend.services import notification_rules as nr
    from backend.tests.secfix_c_helpers import status_key
    org_id = (await _me(client, tenant))["org_id"]
    tpl = NotificationTemplate(org_id=org_id, channel="sms", trigger_event="status_change", active=True,
                               body_template="Hi {client_first_name}, job {order_number} is {status}. {portal_link}")
    db.add(tpl)
    await db.flush()
    for event in ("created", "status_changed", "closed"):
        db.add(NotificationRule(org_id=org_id, module="order", scope="client", event=event,
                                channel="sms", template_id=tpl.id, active=True))
    await db.commit()
    for group in ("in_progress", "ready", "closed"):
        key = await status_key(client, tenant, group)
        if key:
            await client.patch(f"/api/orders/{oid}/status", json={"status": key}, headers=tenant)
    await nr.evaluate(db, org_id=org_id, order_id=oid, event="created")
    await nr.run_due(db, org_id=org_id)
    # the chat converted into a job (a fresh thread, so it has no job yet) carries no note either
    tid2 = await _thread(client, tenant, db, phone="+15550111", opener="another question")
    await client.post(f"/api/chats/threads/{tid2}/to-order", headers=tenant)

    assert transports, "the send paths above should have reached the transports"
    assert [x for x in transports if "Hi Sam" in x], "the automatic status text should have gone out"
    assert [x for x in transports if "reply on instagram" in x]   # Meta (the comms tab only records)
    assert not [s for s in transports if SECRET in s]
    assert drafts and not [d for d in drafts if SECRET in d]


async def test_ai_draft_with_only_a_note_has_nothing_to_answer(client, tenant, db, monkeypatch):
    oid, _cid = await _job(client, tenant)
    r = await client.post("/api/chats/threads", json={"channel": "sms", "contact_phone": "+15550111"},
                          headers=tenant)
    tid = r.json()["id"]
    t = (await db.execute(select(ChatThread).where(ChatThread.id == tid))).scalar_one()
    t.order_id = oid
    await db.commit()
    await _note(client, tenant, order_id=oid)
    assert (await client.post(f"/api/ai/chat/{tid}/suggest", headers=tenant)).status_code == 400


async def test_notes_stay_out_of_the_thread_list_and_the_communication_tab(client, tenant, db):
    oid, cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    await _note(client, tenant, order_id=oid)
    threads = (await client.get("/api/chats/threads", headers=tenant)).json()["items"]
    row = next(x for x in threads if x["id"] == tid)
    assert row["last_body"] != SECRET and row["status"] == "new"
    comms = (await client.get(f"/api/clients/{cid}/communication", headers=tenant)).json()["items"]
    assert comms and not [m for m in comms if m["body"] == SECRET]


async def test_inbound_dedupe_ignores_notes(db, client, tenant):
    """chat_status.ingest_inbound de-dupes provider ids among messages only."""
    from backend.services import chat_status
    me = await _me(client, tenant)
    oid, _cid = await _job(client, tenant)
    db.add(ChatMessage(org_id=me["org_id"], order_id=oid, kind="note", direction="note", body="n",
                       external_id="dup-1", status="note"))
    await db.commit()
    thread, msg = await chat_status.ingest_inbound(db, me["org_id"], channel="sms", handle="+15550222",
                                                   body="hi", external_id="dup-1")
    assert msg is not None


# ── data rights and retention ────────────────────────────────────────────────

async def test_export_includes_notes_marked_internal(client, tenant, db):
    oid, cid = await _job(client, tenant)
    await _thread(client, tenant, db, order_id=oid)
    await _note(client, tenant, order_id=oid)
    out = (await client.get(f"/api/compliance/gdpr/client/{cid}/export", headers=tenant)).json()
    assert not [c for c in out["conversations"] if c["body"] == SECRET]
    notes = out["team_notes"]
    assert len(notes) == 1 and notes[0]["body"] == SECRET
    assert notes[0]["internal"] is True and notes[0]["author"] == "Admin"


async def test_erasing_the_customer_erases_their_notes(client, tenant, db):
    oid, cid = await _job(client, tenant)
    await _note(client, tenant, order_id=oid)
    await _note(client, tenant, client_id=cid)
    assert (await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)).status_code == 200
    db.expire_all()
    bodies = (await db.execute(select(ChatMessage.body).where(
        ChatMessage.kind == "note", (ChatMessage.client_id == cid) | (ChatMessage.order_id == oid)))).scalars().all()
    assert bodies == ["[erased]", "[erased]"]


async def test_retention_deletes_old_notes_like_messages(client, tenant, db):
    from backend.services import retention
    me = await _me(client, tenant)
    oid, _cid = await _job(client, tenant)
    old_id = (await _note(client, tenant, order_id=oid)).json()["id"]
    new_id = (await client.post("/api/chats/notes", json={"body": "fresh", "order_id": oid},
                                headers=tenant)).json()["id"]
    old = (await db.execute(select(ChatMessage).where(ChatMessage.id == old_id))).scalar_one()
    old.created_at = now_utc() - timedelta(days=400)
    await db.commit()
    done = await retention.purge_org(db, retention._Org(me["org_id"], {"messages": 365}))
    assert done.get("messages", 0) >= 1
    left = (await db.execute(select(ChatMessage.id).where(ChatMessage.kind == "note",
                                                          ChatMessage.order_id == oid))).scalars().all()
    assert left == [new_id]


async def test_a_note_row_fits_the_columns(db, client, tenant):
    """Postgres enforces VARCHAR lengths (SQLite doesn't): store a note with the longest kind,
    direction and status values the code writes. Runs on both in CI."""
    me = await _me(client, tenant)
    oid, cid = await _job(client, tenant)
    m = ChatMessage(org_id=me["org_id"], order_id=oid, client_id=cid, kind="note", direction="note",
                    status="note", body="x" * 4000)
    db.add(m)
    await db.commit()
    got = (await db.execute(select(ChatMessage).where(ChatMessage.id == m.id))).scalar_one()
    assert (got.kind, got.direction, got.thread_id) == ("note", "note", None)
    # an old-style insert without kind takes the server default
    from sqlalchemy import text
    tid = await _thread(client, tenant, db)
    mid = uuid.uuid4().hex
    await db.execute(text("INSERT INTO chat_messages (id, org_id, thread_id, direction, body, status, created_at) "
                          "VALUES (:i, :o, :t, 'out', 'b', 'sent', :c)"),
                     {"i": mid, "o": me["org_id"], "t": tid, "c": now_utc()})
    await db.commit()
    assert (await db.execute(text("SELECT kind FROM chat_messages WHERE id = :i"), {"i": mid})).scalar() == "message"


# ── who reads the column ─────────────────────────────────────────────────────

READERS = {"routers/ai.py", "routers/chats.py", "routers/clients.py", "routers/compliance.py",
           "services/chat_status.py", "services/retention.py",
           "services/job_activity.py",      # the job's Activity: signed-in staff endpoints only
           "migrations/versions/ch01_chat_kind.py"}


def test_reader_list_of_chat_message_kind_is_pinned():
    """Every file that reads ChatMessage.kind is a file that must keep notes away from the customer
    (or put them in the export / retention). A new reader means a new path to check: add it here
    only after making sure it can never send a note's text to anyone outside the shop."""
    pat = re.compile(r"ChatMessage\.kind\b|[\"']chat_messages[\"'],\s*sa\.Column\([\"']kind[\"']")
    found = set()
    for p in BACKEND.rglob("*.py"):
        rel = p.relative_to(BACKEND).as_posix()
        if rel.startswith("tests/") or rel == "models/__init__.py":
            continue
        if pat.search(p.read_text(encoding="utf-8")):
            found.add(rel)
    assert found == READERS


def test_only_these_files_touch_chat_messages_at_all():
    """Portal, tracking page, email digests, notifications, webhooks other than chats.py: none of
    them reads chat_messages, so none can carry a note. Pinned so a new reader is a reviewed one."""
    pat = re.compile(r"\bChatMessage\b|[\"']chat_messages[\"']")
    found = set()
    for p in BACKEND.rglob("*.py"):
        rel = p.relative_to(BACKEND).as_posix()
        if rel.startswith(("tests/", "migrations/")):
            continue
        if pat.search(p.read_text(encoding="utf-8")):
            found.add(rel)
    assert found == (READERS - {"migrations/versions/ch01_chat_kind.py"}) | {
        "models/__init__.py", "db/tenancy.py", "db/activity_policy.py"}


# ── the migration: up, down, up, on real data ────────────────────────────────

def _sqlite_rows(path, sql):
    import sqlite3
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


CH01_PARENT = "at01"  # parity head that ch01 sits on


def _run_up_down_up(alembic, rows, execute, seed):
    alembic("upgrade", CH01_PARENT)
    seed()
    alembic("upgrade", "ch01")
    # the existing message is untouched and is a plain message
    assert rows("SELECT id, thread_id, direction, body, status, kind FROM chat_messages") == [
        ("mA", "thA", "out", "Your phone is ready", "sent", "message")]
    execute("INSERT INTO clients (id, org_id, name) VALUES ('clA', 'orgA', 'Sam')",
            "INSERT INTO chat_messages (id, org_id, thread_id, client_id, kind, direction, body, status) "
            "VALUES ('nA', 'orgA', NULL, 'clA', 'note', 'note', 'internal', 'note')")
    alembic("downgrade", CH01_PARENT)
    # notes (no thread) go; the customer's messages stay exactly as they were
    assert rows("SELECT id, thread_id, direction, body, status FROM chat_messages") == [
        ("mA", "thA", "out", "Your phone is ready", "sent")]
    alembic("upgrade", "ch01")
    assert rows("SELECT id, kind FROM chat_messages") == [("mA", "message")]
    alembic("upgrade", "head")


@pytest.mark.skipif((os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="SQLite file database; the Postgres job runs test_ch01_up_down_up_postgres")
def test_ch01_up_down_up_sqlite(tmp_path):
    from backend.tests.test_deploy_safe_migrations import _alembic, _insert
    path = tmp_path / "ch01.db"
    url = f"sqlite+aiosqlite:///{path}"

    def alembic(*args):
        r = _alembic(url, *args)
        assert r.returncode == 0, r.stderr[-3000:]

    def seed():
        import sqlite3
        con = sqlite3.connect(path)
        _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
        _insert(con, "chat_threads", {"id": "thA", "org_id": "orgA", "channel": "sms", "contact_phone": "+1555",
                                      "status": "replied", "is_spam": 0})
        _insert(con, "chat_messages", {"id": "mA", "org_id": "orgA", "thread_id": "thA", "direction": "out",
                                       "body": "Your phone is ready", "status": "sent"})
        con.commit()
        con.close()

    def execute(*stmts):
        import sqlite3
        con = sqlite3.connect(path)
        from backend.tests.test_deploy_safe_migrations import _insert as ins
        ins(con, "clients", {"id": "clA", "org_id": "orgA", "name": "Sam"})
        ins(con, "chat_messages", {"id": "nA", "org_id": "orgA", "thread_id": None, "client_id": "clA",
                                   "kind": "note", "direction": "note", "body": "internal", "status": "note"})
        con.commit()
        con.close()

    _run_up_down_up(alembic, lambda sql: _sqlite_rows(path, sql), execute, seed)


@pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="Postgres: the backend-postgres job runs this")
def test_ch01_up_down_up_postgres():
    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    from backend.tests.test_deploy_safe_migrations import _SUITE_URL, _alembic, _pg, _pg_insert, _pg_url
    url = _pg_url()
    base = make_url(_SUITE_URL).database
    db_isolation.run(db_isolation.create_postgres(url, base))
    try:
        def alembic(*args):
            r = _alembic(url, *args)
            assert r.returncode == 0, r.stderr[-3000:]

        def seed():
            _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"}))
            _pg(url, _pg_insert(url, "chat_threads", {"id": "thA", "org_id": "orgA", "channel": "sms",
                                                      "contact_phone": "+1555", "status": "replied"}))
            _pg(url, _pg_insert(url, "chat_messages", {"id": "mA", "thread_id": "thA", "direction": "out",
                                                       "body": "Your phone is ready", "status": "sent"}))

        def execute(*_stmts):
            _pg(url, _pg_insert(url, "clients", {"id": "clA", "org_id": "orgA", "name": "Sam"}))
            _pg(url, _pg_insert(url, "chat_messages", {"id": "nA", "org_id": "orgA", "client_id": "clA",
                                                       "kind": "note", "direction": "note", "body": "internal",
                                                       "status": "note"}))

        _run_up_down_up(alembic, lambda sql: [tuple(r) for r in _pg(url, sql)], execute, seed)
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, base))


# ── Owner decision 2026-12-11: team notes replace "Manager notes" (orders.diagnosis) ──────────
# ch02 copies each job's non-empty manager note into one team note on that job (author none,
# dated at the job's last change), once. The old column stays for its other readers.

MOVED_LABEL = "From manager notes"


def _ch02_round_trip(alembic, rows, execute, insert_order):
    alembic("upgrade", "ch01")
    insert_order("ordBlank", "orgA", "   ")
    insert_order("ordNone", "orgA", None)
    insert_order("ordB", "orgB", "Customer dropped it twice")
    execute("UPDATE orders SET diagnosis = 'Board-level repair, quote 2h', updated_at = '2026-11-02 10:00:00', "
            "created_at = '2026-11-01 09:00:00' WHERE id = 'ordA'",
            "UPDATE orders SET updated_at = '2026-10-05 08:00:00', created_at = '2026-10-01 08:00:00' WHERE id = 'ordB'")
    # a note someone wrote by hand before the copy: never touched by ch02, either way
    execute("INSERT INTO chat_messages (id, org_id, order_id, kind, direction, body, status, created_at) "
            "VALUES ('handA', 'orgA', 'ordA', 'note', 'note', 'by hand', 'note', '2026-11-03 00:00:00')")
    q = ("SELECT order_id, org_id, author_id, thread_id, client_id, kind, direction, body, "
         "substr(CAST(created_at AS TEXT), 1, 19) FROM chat_messages WHERE kind = 'note' AND id <> 'handA' "
         "ORDER BY order_id")
    want = [("ordA", "orgA", None, None, None, "note", "note", "Board-level repair, quote 2h", "2026-11-02 10:00:00"),
            ("ordB", "orgB", None, None, None, "note", "note", "Customer dropped it twice", "2026-10-05 08:00:00")]
    alembic("upgrade", "ch02")
    assert rows(q) == want
    # the old column is untouched (its other readers keep working)
    assert rows("SELECT id, diagnosis FROM orders WHERE id IN ('ordA', 'ordB') ORDER BY id") == [
        ("ordA", "Board-level repair, quote 2h"), ("ordB", "Customer dropped it twice")]
    # idempotent: the copy statement run again adds nothing
    from backend.tests.test_p2_team_notes import _ch02_module
    execute(_ch02_module().COPY_SQL)
    assert rows(q) == want
    alembic("downgrade", "ch01")
    assert rows(q) == []                                                   # only the copies go
    assert rows("SELECT id, body FROM chat_messages WHERE id = 'handA'") == [("handA", "by hand")]
    alembic("upgrade", "ch02")
    assert rows(q) == want
    alembic("upgrade", "head")


def _ch02_module(name="ch02_manager_notes_to_team_notes"):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        f"_mig_{name}", BACKEND / "migrations" / "versions" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ch02_follows_ch01():
    assert _ch02_module().down_revision == "ch01"
    assert _ch02_module("ch01_chat_kind").down_revision == CH01_PARENT


@pytest.mark.skipif((os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="SQLite file database; the Postgres job runs test_ch02_up_down_up_postgres")
def test_ch02_up_down_up_sqlite(tmp_path):
    import sqlite3

    from backend.tests.test_deploy_safe_migrations import _alembic, _insert, _two_shops
    path = tmp_path / "ch02.db"
    url = f"sqlite+aiosqlite:///{path}"

    def alembic(*args):
        r = _alembic(url, *args)
        assert r.returncode == 0, r.stderr[-3000:]

    def execute(*stmts):
        con = sqlite3.connect(path)
        for s in stmts:
            con.execute(s)
        con.commit()
        con.close()

    def insert_order(oid, org, diagnosis):
        con = sqlite3.connect(path)
        if not con.execute("SELECT 1 FROM organisations WHERE id = ?", (org,)).fetchone():
            _insert(con, "organisations", {"id": org, "name": org, "account_id": f"acct-{org}"})
        _insert(con, "orders", {"id": oid, "org_id": org, "order_number": oid, "diagnosis": diagnosis})
        con.commit()
        con.close()

    alembic("upgrade", CH01_PARENT)
    con = sqlite3.connect(path)
    _two_shops(con)
    con.commit()
    con.close()
    _ch02_round_trip(alembic, lambda sql: _sqlite_rows(path, sql), execute, insert_order)


@pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="Postgres: the backend-postgres job runs this")
def test_ch02_up_down_up_postgres():
    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    from backend.tests.test_deploy_safe_migrations import _SUITE_URL, _alembic, _pg, _pg_insert, _pg_url
    url = _pg_url()
    base = make_url(_SUITE_URL).database
    db_isolation.run(db_isolation.create_postgres(url, base))
    try:
        def alembic(*args):
            r = _alembic(url, *args)
            assert r.returncode == 0, r.stderr[-3000:]

        def execute(*stmts):
            _pg(url, *stmts)

        def insert_order(oid, org, diagnosis):
            if not _pg(url, f"SELECT 1 FROM organisations WHERE id = '{org}'"):
                _pg(url, _pg_insert(url, "organisations", {"id": org, "name": org, "account_id": f"acct-{org}"}))
                _pg(url, _pg_insert(url, "locations", {"id": f"loc-{org}", "org_id": org, "name": "Main"}))
            _pg(url, _pg_insert(url, "orders", {"id": oid, "org_id": org, "order_number": oid, "location_id": f"loc-{org}",
                                                "diagnosis": diagnosis}))

        alembic("upgrade", CH01_PARENT)
        insert_order("ordA", "orgA", None)
        _ch02_round_trip(alembic, lambda sql: [tuple(r) for r in _pg(url, sql)], execute, insert_order)
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, base))


async def test_a_moved_manager_note_shows_where_it_came_from(client, tenant, db):
    me = await _me(client, tenant)
    oid, _cid = await _job(client, tenant)
    tid = await _thread(client, tenant, db, order_id=oid)
    mod = _ch02_module()
    db.add(ChatMessage(id=mod.MOVED_PREFIX + oid, org_id=me["org_id"], order_id=oid, kind="note",
                       direction="note", status="note", body="Old manager note", author_id=None))
    await db.commit()
    box = (await client.get(f"/api/chats/notes?order_id={oid}", headers=tenant)).json()["items"]
    assert [(n["body"], n["author"]) for n in box] == [("Old manager note", MOVED_LABEL)]
    timeline = (await client.get(f"/api/chats/threads/{tid}/messages", headers=tenant)).json()["items"]
    assert [(m["body"], m["author"]) for m in timeline if m["kind"] == "note"] == [("Old manager note", MOVED_LABEL)]
