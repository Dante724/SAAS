"""The job's activity list (GET /api/orders/{id}/activity) and its "mark as read" call: one merged
list without duplicates, paged, filtered per right, scoped like the job, and read-only."""
import base64
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from backend.models import (
    AuditLog,
    ChatMessage,
    ChatThread,
    EventFeedItem,
    NotificationLog,
    Order,
    OrderComment,
    OrderStatusLog,
    Payment,
    Role,
)
from backend.services import job_activity
from backend.tests.secfix_c_helpers import role, shop, staff

PHONE = "+91-9777888999"
PIXEL = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
         "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


async def _job(client, H, *, customer=True):
    body = {"complaint": "Keyboard keys not responding"}
    if customer:
        r = await client.post("/api/clients", json={"name": "Ananya Iyer", "phone": PHONE}, headers=H)
        assert r.status_code in (200, 201), r.text
        body["client_id"] = r.json()["id"]
    r = await client.post("/api/orders", json=body, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _activity(client, H, oid, **params):
    r = await client.get(f"/api/orders/{oid}/activity", params=params, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def _order(db, oid):
    db.expire_all()
    return (await db.execute(select(Order).where(Order.id == oid))).scalar_one()


async def _customer_says(db, oid, text, *, unread=1):
    o = await _order(db, oid)
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="client_message",
                         body=text, author_name="Ananya Iyer", visibility="client"))
    o.client_msg_unread = (o.client_msg_unread or 0) + unread
    await db.commit()


async def _busy_job(client, H, db):
    """A job with one of everything the list merges. Returns its id."""
    oid = await _job(client, H)
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "diagnosed"}, headers=H)
    assert r.status_code == 200, r.text
    r = await client.post("/api/chats/notes", json={"order_id": oid, "body": "Liquid under the top row."}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/feed/order/{oid}", headers=H,
                          json={"item_type": "comment", "body": "Charger is in the drawer.", "visibility": "private"})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/feed/order/{oid}", headers=H,
                          json={"item_type": "photo", "media_data": PIXEL, "media_name": "top-row.png",
                                "media_mime": "image/png", "visibility": "private"})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/orders/{oid}/thread", headers=H,
                          json={"body": "Your MacBook needs a new keyboard. Total ₹7,000."})
    assert r.status_code == 201, r.text
    await _customer_says(db, oid, "Yes, please go ahead.")
    o = await _order(db, oid)
    me = (await client.get("/api/auth/me", headers=H)).json()["id"]
    db.add(Payment(org_id=o.org_id, order_id=oid, client_id=o.client_id, method="cash", kind="prepayment",
                   amount=2000, received_by_id=me))
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body="Payment 2000.00 via cash to Till", author_name="System"))
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body="Amount changed: 5,000 → 7,000", author_name="System"))
    await db.commit()
    return oid


def _kinds(data):
    return [e["kind"] for e in data["items"]]


@pytest.mark.asyncio
async def test_one_list_newest_first_without_duplicates(client, db):
    H, _org, _loc = await shop(client, "Merge Co")
    oid = await _busy_job(client, H, db)
    data = await _activity(client, H, oid, limit=100)
    items = data["items"]

    ids = [e["id"] for e in items]
    assert len(ids) == len(set(ids))
    assert [e["at"] for e in items] == sorted((e["at"] for e in items), reverse=True)
    assert all(e["at"].endswith("Z") for e in items)

    kinds = _kinds(data)
    for kind in ("created", "status", "note", "message_out", "message_in", "payment"):
        assert kind in kinds, (kind, kinds)
    assert kinds.count("status") == 1 and kinds.count("created") == 1
    assert kinds.count("message_out") == 1 and kinds.count("message_in") == 1 and kinds.count("payment") == 1
    texts = [e["text"] or "" for e in items]
    # the sentences the feed keeps for the same actions are folded into the structured rows
    assert not any(t.startswith(("Status changed:", "Message to customer:", "Payment ")) for t in texts)

    status = next(e for e in items if e["kind"] == "status")
    assert status["status"]["to"] == "diagnosed" and status["status"]["to_name"] == "Diagnosed"
    assert status["status"]["from_name"] and status["who"] == "Owner"
    assert next(e for e in items if e["kind"] == "created")["who"] == "Owner"   # a person, not "System"

    out = next(e for e in items if e["kind"] == "message_out")
    assert out["who"] == "Owner" and "new keyboard" in out["text"]
    assert out["delivery"] and out["delivery"]["status"] in ("sent", "failed", "skipped", "not_sent")
    pay = next(e for e in items if e["kind"] == "payment")
    assert pay["amount"] == 2000 and pay["method"] == "cash" and pay["prepayment"] is True and pay["who"] == "Owner"

    # the photo added straight after the note rides on that note
    note = next(e for e in items if e["kind"] == "note" and e["text"] == "Charger is in the drawer.")
    assert note["audience"] == "team" and len(note["attachments"]) == 1
    assert note["attachments"][0]["url"].startswith("/api/media/") and note["attachments"][0]["image"] is True
    assert "file" not in kinds

    assert data["waiting"]["on"] == "us" and data["waiting"]["text"] == "Yes, please go ahead."
    assert data["waiting"]["since"].endswith("Z")
    assert data["unread"] == 1
    # the shop's automatic "job created" text counts as a message to the customer too
    assert data["counts"]["messages"] == 2 + kinds.count("notification") and data["counts"]["status"] == 1
    assert data["counts"]["payments"] == 1 and data["counts"]["files"] == 1 and data["counts"]["notes"] == 2
    assert data["customer"]["first_name"] == "Ananya" and data["customer"]["address"] == PHONE
    assert data["can"] == {"see_messages": True, "message": True, "note": True, "mark_read": True}


@pytest.mark.asyncio
async def test_waiting_follows_the_newest_message(client, db):
    H, _org, _loc = await shop(client, "Wait Co")
    oid = await _job(client, H)
    fresh = await _activity(client, H, oid)
    assert fresh["waiting"] is None                 # an automatic text is not a conversation
    automatic = _kinds(fresh).count("notification")
    await _customer_says(db, oid, "Is it ready?")
    assert (await _activity(client, H, oid))["waiting"]["on"] == "us"
    o = await _order(db, oid)
    me = (await client.get("/api/auth/me", headers=H)).json()["id"]
    sent_at = datetime.utcnow() + timedelta(seconds=5)
    db.add(OrderComment(order_id=oid, author_id=me, body="Ready tomorrow.", visible_to_client=True, created_at=sent_at))
    db.add(NotificationLog(org_id=o.org_id, scope="client", channel="sms", trigger_event="comment_added",
                           order_id=oid, client_id=o.client_id, recipient=PHONE,
                           body="Ready tomorrow.\n\nWait Co · WO", status="sent",
                           created_at=sent_at + timedelta(seconds=1)))
    await db.commit()
    data = await _activity(client, H, oid)
    assert data["waiting"]["on"] == "customer" and data["waiting"]["channel"] == "sms"
    assert data["waiting"]["who"] == "Owner" and data["waiting"]["delivered"] is True
    # the delivery row is part of the message, not a second entry
    assert _kinds(data).count("message_out") == 1 and _kinds(data).count("notification") == automatic

    failed_at = sent_at + timedelta(minutes=1)
    db.add(OrderComment(order_id=oid, author_id=me, body="Please call us.", visible_to_client=True, created_at=failed_at))
    db.add(NotificationLog(org_id=o.org_id, scope="client", channel="sms", trigger_event="comment_added",
                           order_id=oid, client_id=o.client_id, recipient=PHONE, body="Please call us.\n\nWait Co",
                           status="dead", error="The provider refused it", created_at=failed_at))
    await db.commit()
    data = await _activity(client, H, oid)
    assert data["waiting"]["on"] == "us" and data["waiting"]["delivered"] is False
    assert data["items"][0]["delivery"] == {"status": "failed", "reason": "The provider refused it"}


@pytest.mark.asyncio
async def test_a_job_with_only_status_history_is_not_empty(client, db):
    """Jobs that never passed the create route have no feed rows, only status history."""
    H, _org, _loc = await shop(client, "Bare Co")
    oid = await _job(client, H)
    await db.execute(EventFeedItem.__table__.delete().where(EventFeedItem.entity_id == oid))
    await db.commit()
    data = await _activity(client, H, oid)
    assert not any(e["id"].startswith("feed:") for e in data["items"])
    created = [e for e in data["items"] if e["kind"] == "created"]
    assert len(created) == 1 and created[0]["id"].startswith("status:")
    assert created[0]["text"] == "Work order created" and created[0]["who"] == "Owner"


@pytest.mark.asyncio
async def test_assignment_names_both_people(client, db):
    H, org_id, _loc = await shop(client, "Assign Co")
    rid = await role(db, org_id, "Tech", can_create_tickets=True, display_in_assignees=True)
    _S, tech_id = await staff(client, H, rid, name="Priya Patel")
    oid = await _job(client, H)
    r = await client.patch(f"/api/orders/{oid}/assign", json={"assigned_to_id": tech_id}, headers=H)
    assert r.status_code == 200, r.text
    entry = next(e for e in (await _activity(client, H, oid))["items"] if e["kind"] == "assignment")
    assert entry["role"] == "technician" and entry["person"] == "Priya Patel" and entry["who"] == "Owner"


@pytest.mark.asyncio
async def test_pages_cover_everything_once(client, db):
    H, _org, _loc = await shop(client, "Page Co")
    oid = await _busy_job(client, H, db)
    everything = await _activity(client, H, oid, limit=100)
    assert everything["next_cursor"] is None
    seen, cursor, pages = [], None, 0
    while True:
        page = await _activity(client, H, oid, limit=2, **({"cursor": cursor} if cursor else {}))
        assert len(page["items"]) <= 2 and page["total"] == everything["total"]
        seen += [e["id"] for e in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            break
        assert pages < 30
    assert seen == [e["id"] for e in everything["items"]]
    assert len(seen) == everything["total"] and pages > 2

    r = await client.get(f"/api/orders/{oid}/activity", params={"cursor": "not-a-cursor"}, headers=H)
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_filter_narrows_the_list_and_keeps_the_counts(client, db):
    H, _org, _loc = await shop(client, "Filter Co")
    oid = await _busy_job(client, H, db)
    full = await _activity(client, H, oid, limit=100)
    msgs = await _activity(client, H, oid, only="messages")
    assert {"message_in", "message_out"} <= set(_kinds(msgs)) <= {"message_in", "message_out", "notification"}
    assert msgs["counts"] == full["counts"] and len(msgs["items"]) == full["counts"]["messages"]
    assert set(_kinds(await _activity(client, H, oid, only="status"))) == {"status"}
    assert set(_kinds(await _activity(client, H, oid, only="payments"))) == {"payment"}
    files = await _activity(client, H, oid, only="files")
    assert len(files["items"]) == 1 and files["items"][0]["attachments"]
    r = await client.get(f"/api/orders/{oid}/activity", params={"only": "secrets"}, headers=H)
    assert r.status_code == 422, r.text


JOBS = {"can_create_tickets": True}
ALL_RIGHTS = {**JOBS, "can_view_chats": True, "can_reply_customer": True, "can_view_client_info": True,
              "can_view_item_prices": True, "can_view_invoices_tab": True}


async def _as(client, db, H, org_id, **perms):
    rid = await role(db, org_id, "Desk", **perms)
    S, _id = await staff(client, H, rid)
    return S


@pytest.mark.asyncio
async def test_without_customer_chats_the_messages_are_left_out(client, db):
    H, org_id, _loc = await shop(client, "Chats Co")
    oid = await _busy_job(client, H, db)
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_chats": False, "can_reply_customer": False})
    data = await _activity(client, S, oid, limit=100)
    assert not {"message_in", "message_out", "notification"} & set(_kinds(data))
    assert data["waiting"] is None and data["unread"] == 0 and data["counts"]["messages"] == 0
    assert data["can"]["see_messages"] is False and data["can"]["message"] is False
    assert data["can"]["mark_read"] is False
    blob = str(data)
    assert "new keyboard" not in blob and "please go ahead" not in blob
    # they still learn that something went out, without what it said or how it was delivered
    assert "Message to customer" in [e["text"] for e in data["items"]]
    assert "note" in _kinds(data) and "status" in _kinds(data)


@pytest.mark.asyncio
async def test_without_the_invoices_tab_payments_are_left_out(client, db):
    H, org_id, _loc = await shop(client, "Money Co")
    oid = await _busy_job(client, H, db)
    o = await _order(db, oid)
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body="Refund 150 from Till", author_name="System",
                         created_at=datetime.utcnow() + timedelta(hours=1)))
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body="Order archived: duplicate (refunded 150)", author_name="System",
                         created_at=datetime.utcnow() + timedelta(hours=2)))
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body="Prepayment 300 to Safe", author_name="System",
                         created_at=datetime.utcnow() + timedelta(hours=3)))
    await db.commit()
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_invoices_tab": False})
    data = await _activity(client, S, oid, limit=100)
    assert "payment" not in _kinds(data) and "refund" not in _kinds(data) and data["counts"]["payments"] == 0
    blob = str(data)
    assert "via cash" not in blob and "Till" not in blob and "refunded" not in blob and "Safe" not in blob
    assert "Order archived: duplicate" in [e["text"] for e in data["items"]]
    # the owner sees the unmatched refund sentence under Payments
    owner = await _activity(client, H, oid, only="payments")
    assert "Refund 150 from Till" in [e["text"] for e in owner["items"]]


@pytest.mark.asyncio
async def test_without_prices_no_amount_reaches_the_reader(client, db):
    H, org_id, _loc = await shop(client, "Price Co")
    oid = await _busy_job(client, H, db)
    r = await client.post("/api/chats/notes", headers=H,
                          json={"order_id": oid, "body": "Quoted 7000 for the keyboard, 1,250.50 for the battery."})
    assert r.status_code == 201, r.text
    o = await _order(db, oid)
    o.total = 7000
    await db.commit()
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_item_prices": False})
    data = await _activity(client, S, oid, limit=100)
    blob = str([e["text"] for e in data["items"]]) + str(data["waiting"])
    assert "7,000" not in blob and "7000" not in blob and "1,250.50" not in blob and "5,000" not in blob
    out = next(e for e in data["items"] if e["kind"] == "message_out")
    assert out["text"] == f"Your MacBook needs a new keyboard. Total {job_activity.AMOUNT_HIDDEN}."
    assert not any((e["text"] or "").startswith("Amount changed") for e in data["items"])
    # with the right, the same text is whole
    full = await _activity(client, H, oid, limit=100)
    assert any("₹7,000" in (e["text"] or "") for e in full["items"])
    assert any((e["text"] or "").startswith("Amount changed") for e in full["items"])


@pytest.mark.asyncio
async def test_without_contact_info_numbers_and_emails_are_left_out(client, db):
    H, org_id, _loc = await shop(client, "Contact Co")
    oid = await _busy_job(client, H, db)
    o = await _order(db, oid)
    db.add(EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=oid, item_type="system",
                         body=f"Owner sent a SMS from their phone to {PHONE}", author_name="System",
                         created_at=datetime.utcnow() + timedelta(hours=1)))
    db.add(NotificationLog(org_id=o.org_id, scope="client", channel="email", trigger_event="status_changed",
                           order_id=oid, client_id=o.client_id, recipient="ananya@example.com",
                           body="Write to ananya@example.com or call 020 7946 0958.", status="sent",
                           created_at=datetime.utcnow() + timedelta(hours=2)))
    await db.commit()
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_client_info": False})
    data = await _activity(client, S, oid, limit=100)
    blob = str(data)
    assert PHONE not in blob and "ananya@example.com" not in blob and "7946" not in blob
    assert data["customer"]["address"] is None and data["customer"]["name"] == "Ananya Iyer"
    assert data["customer"]["channels"] and all(c["address"] is None for c in data["customer"]["channels"])
    sent = next(e for e in data["items"] if e["kind"] == "notification")
    assert "to" not in sent and job_activity.EMAIL_HIDDEN in sent["text"]
    owner = next(e for e in (await _activity(client, H, oid, limit=100))["items"] if e["kind"] == "notification")
    assert owner["to"] == "ananya@example.com" and owner["channel"] == "email"


@pytest.mark.asyncio
async def test_scope_is_the_jobs_own(client, db):
    H, org_id, _loc = await shop(client, "Scope Co")
    oid = await _job(client, H)
    rid = await role(db, org_id, "Own jobs", display_in_assignees=True, **ALL_RIGHTS)
    r = (await db.execute(select(Role).where(Role.id == rid))).scalar_one()
    r.order_scope = "own"
    await db.commit()
    S, tech_id = await staff(client, H, rid, name="Scoped Tech")
    # same answer as opening the job itself
    assert (await client.get(f"/api/orders/{oid}", headers=S)).status_code == 403
    assert (await client.get(f"/api/orders/{oid}/activity", headers=S)).status_code == 403
    assert (await client.post(f"/api/orders/{oid}/activity/read", headers=S)).status_code == 403
    r = await client.patch(f"/api/orders/{oid}/assign", json={"assigned_to_id": tech_id}, headers=H)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/orders/{oid}/activity", headers=S)).status_code == 200


@pytest.mark.asyncio
async def test_another_shops_job_is_not_found(client, db):
    H, _org, _loc = await shop(client, "Mine Co")
    other, _org2, _loc2 = await shop(client, "Theirs Co")
    oid = await _busy_job(client, H, db)
    assert (await client.get(f"/api/orders/{oid}/activity", headers=other)).status_code == 404
    assert (await client.post(f"/api/orders/{oid}/activity/read", headers=other)).status_code == 404
    assert (await _order(db, oid)).client_msg_unread == 1
    assert (await client.get(f"/api/orders/{uuid.uuid4()}/activity", headers=H)).status_code == 404
    assert (await client.get(f"/api/orders/{oid}/activity")).status_code == 401


async def _snapshot(db, oid):
    o = await _order(db, oid)
    counts = {}
    for model, col in ((EventFeedItem, EventFeedItem.entity_id), (OrderComment, OrderComment.order_id),
                       (ChatMessage, ChatMessage.order_id), (OrderStatusLog, OrderStatusLog.order_id),
                       (Payment, Payment.order_id), (NotificationLog, NotificationLog.order_id),
                       (AuditLog, AuditLog.entity_id)):
        counts[model.__name__] = (await db.execute(select(func.count()).select_from(model).where(col == oid))).scalar_one()
    return o.client_msg_unread, o.updated_at, o.status, counts


@pytest.mark.asyncio
async def test_reading_changes_nothing(client, db):
    H, _org, _loc = await shop(client, "Still Co")
    oid = await _busy_job(client, H, db)
    before = await _snapshot(db, oid)
    assert before[0] == 1
    for params in ({}, {"only": "messages"}, {"limit": 2}):
        await _activity(client, H, oid, **params)
    assert await _snapshot(db, oid) == before


@pytest.mark.asyncio
async def test_mark_as_read_is_its_own_call(client, db):
    H, org_id, _loc = await shop(client, "Read Co")
    oid = await _busy_job(client, H, db)
    before = await _snapshot(db, oid)

    no_chats = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_chats": False, "can_reply_customer": False})
    assert (await client.post(f"/api/orders/{oid}/activity/read", headers=no_chats)).status_code == 403
    assert await _snapshot(db, oid) == before

    reader = await _as(client, db, H, org_id, **{**JOBS, "can_view_chats": True})
    r = await client.post(f"/api/orders/{oid}/activity/read", headers=reader)
    assert r.status_code == 200 and r.json() == {"ok": True, "cleared": 1}, r.text
    after = await _snapshot(db, oid)
    assert after[0] == 0
    assert after[1:3] == before[1:3]          # only the count moved, not the job's save version
    assert {k: v for k, v in after[3].items() if k != "AuditLog"} == {k: v for k, v in before[3].items() if k != "AuditLog"}
    assert (await _activity(client, H, oid))["unread"] == 0
    r = await client.post(f"/api/orders/{oid}/activity/read", headers=reader)
    assert r.json() == {"ok": True, "cleared": 0}

    # a role that may only reply can clear it too (replying implies reading)
    await _customer_says(db, oid, "Thanks!")
    replier = await _as(client, db, H, org_id, **{**JOBS, "can_reply_customer": True})
    assert (await client.post(f"/api/orders/{oid}/activity/read", headers=replier)).json()["cleared"] == 1


@pytest.mark.asyncio
async def test_the_older_endpoints_still_clear_on_read(client, db):
    H, _org, _loc = await shop(client, "Legacy Co")
    oid = await _busy_job(client, H, db)
    assert (await client.get(f"/api/orders/{oid}/thread", headers=H)).status_code == 200
    assert (await _order(db, oid)).client_msg_unread == 0
    await _customer_says(db, oid, "Hello?")
    assert (await client.get(f"/api/feed/order/{oid}", headers=H)).status_code == 200
    assert (await _order(db, oid)).client_msg_unread == 0


@pytest.mark.asyncio
async def test_a_job_without_a_customer_has_nobody_to_message(client, db):
    H, _org, _loc = await shop(client, "Walk-in Co")
    oid = await _job(client, H, customer=False)
    data = await _activity(client, H, oid)
    assert data["customer"] is None and data["can"]["message"] is False and data["can"]["note"] is True
    assert data["waiting"] is None


def test_money_masker():
    mask = job_activity.money_masker("₹", [7000, 450.5, 0, None])
    assert mask("Total ₹7,000.") == f"Total {job_activity.AMOUNT_HIDDEN}."
    assert mask("7000 all in, or $45 for the cable") == f"{job_activity.AMOUNT_HIDDEN} all in, or {job_activity.AMOUNT_HIDDEN} for the cable"
    assert mask("450.50 paid, 1,00,000 INR quoted") == f"{job_activity.AMOUNT_HIDDEN} paid, {job_activity.AMOUNT_HIDDEN} quoted"
    assert mask("Call at 3 about WO-00003, 2 keys stuck") == "Call at 3 about WO-00003, 2 keys stuck"
    assert mask(None) is None and mask("") == ""


def test_contact_masker():
    mask = job_activity.contact_masker([PHONE, None])
    assert mask(f"Sent to {PHONE}") == f"Sent to {job_activity.NUMBER_HIDDEN}"
    assert mask("Mail a@b.co or ring (020) 7946-0958") == f"Mail {job_activity.EMAIL_HIDDEN} or ring {job_activity.NUMBER_HIDDEN}"
    assert mask("Booked 2026-12-29 14:00, WO-00003, serial SN12345") == "Booked 2026-12-29 14:00, WO-00003, serial SN12345"


async def test_waiting_starts_over_with_a_new_customer(client, tenant, db):
    oid = await _job(client, tenant)
    await _customer_says(db, oid, "Yes, please go ahead.")
    assert (await _activity(client, tenant, oid))["waiting"]["text"] == "Yes, please go ahead."
    r = await client.post("/api/clients", json={"name": "Rohan Mehta", "phone": "+91-9000000001"}, headers=tenant)
    r = await client.post(f"/api/orders/{oid}/customer", json={"client_id": r.json()["id"]}, headers=tenant)
    assert r.status_code == 200, r.text
    a = await _activity(client, tenant, oid)
    assert a["waiting"] is None and a["customer"]["first_name"] == "Rohan"
    assert "Customer changed from Ananya Iyer to Rohan Mehta" in [e["text"] for e in a["items"]]
    assert "Yes, please go ahead." in [e["text"] for e in a["items"]]      # the history itself stays
    await _customer_says(db, oid, "Is it ready?")
    assert (await _activity(client, tenant, oid))["waiting"]["text"] == "Is it ready?"


async def test_nobody_waits_on_a_finished_job(client, tenant, db):
    oid = await _job(client, tenant)
    await _customer_says(db, oid, "Thanks!")
    assert (await _activity(client, tenant, oid))["waiting"]["finished"] is False
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "done", "allow_unpaid": True}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _activity(client, tenant, oid))["waiting"]["finished"] is True


def _line(o, body, at):
    return EventFeedItem(org_id=o.org_id, entity_type="order", entity_id=o.id, item_type="system", body=body,
                         author_name="System", created_at=at)


def test_ordinary_numbers_stay_readable():
    money = job_activity.money_masker("₹", [1200, 15, 64, 10, 2026])
    for text in ("iPhone 15 screen", "Windows 10 reinstall", "64 GB model", "Booked for 30.12.2026",
                 "Called at 10.30", "Order WO-2026 follow up"):
        assert money(text) == text
    assert "450" not in job_activity.money_masker(None, [450])("Payment 450.0 via cash", True)
    assert "45.50" not in job_activity.money_masker(None, [])("Price 45.50 to 40.00", True)
    contact = job_activity.contact_masker([PHONE, None])
    for text in ("IMEI 356938035643809", "Serial 4521 8890 1123", "Due 30.12.2026", "Part 661-12345678 ordered",
                 "Tracking 9400111899223344", "Open 09.00-17.30"):
        assert contact(text) == text
    assert contact("Ring 97778 88999") == f"Ring {job_activity.NUMBER_HIDDEN}"
    assert job_activity.contact_masker(["-", None])("Re-seated the Wi-Fi antenna") == "Re-seated the Wi-Fi antenna"


async def test_two_messages_in_a_row_each_keep_their_own_delivery(client, tenant):
    r = await client.post("/api/clients", json={"name": "No Phone"}, headers=tenant)
    r = await client.post("/api/orders", json={"complaint": "x", "client_id": r.json()["id"]}, headers=tenant)
    oid = r.json()["id"]
    for body in ("First try", "Second try"):
        assert (await client.post(f"/api/orders/{oid}/thread", json={"body": body}, headers=tenant)).status_code == 201
    data = await _activity(client, tenant, oid)
    out = [e["delivery"]["status"] for e in data["items"] if e["kind"] == "message_out"]
    assert out == ["not_sent", "not_sent"] and data["waiting"]["on"] == "us"


async def test_a_retried_message_is_sent_once(client, tenant):
    oid = await _job(client, tenant)
    key = {**tenant, "Idempotency-Key": "activity-retry-1"}
    first = await client.post(f"/api/orders/{oid}/thread", json={"body": "Ready at 5"}, headers=key)
    again = await client.post(f"/api/orders/{oid}/thread", json={"body": "Ready at 5"}, headers=key)
    assert first.status_code == 201 and again.json()["id"] == first.json()["id"]
    assert _kinds(await _activity(client, tenant, oid)).count("message_out") == 1


async def test_a_text_reply_ends_the_wait_on_the_job_it_answers(client, tenant, db):
    oid, other = await _job(client, tenant), await _job(client, tenant)
    org, person = (lambda o: (o.org_id, o.client_id))(await _order(db, oid))
    (await _order(db, other)).client_id = person
    t0 = datetime.utcnow() + timedelta(hours=1)
    db.add(OrderComment(order_id=oid, body="Ready for pickup", visible_to_client=True, created_at=t0))
    db.add(NotificationLog(org_id=org, scope="client", channel="sms", trigger_event="comment_added",
                           order_id=oid, client_id=person, body="Ready for pickup", status="sent",
                           created_at=t0 + timedelta(seconds=1)))
    thread = ChatThread(org_id=org, channel="sms", contact_phone=PHONE, client_id=person)
    db.add(thread)
    await db.flush()
    db.add(ChatMessage(org_id=org, thread_id=thread.id, direction="in", body="Great, coming at 5",
                       status="received", created_at=t0 + timedelta(minutes=5)))
    await db.commit()
    data = await _activity(client, tenant, oid)
    assert (data["waiting"]["on"], data["waiting"]["text"], data["waiting"]["channel"]) == ("us", "Great, coming at 5", "sms")
    assert "coming at 5" not in str(await _activity(client, tenant, other))     # the same customer's other job


async def test_a_message_that_came_in_later_stays_unread(client, tenant, db):
    oid = await _job(client, tenant)
    await _customer_says(db, oid, "First")
    seen = (await _activity(client, tenant, oid))["waiting"]["since"]
    await _customer_says(db, oid, "Second, while the panel was open", unread=2)
    r = await client.post(f"/api/orders/{oid}/activity/read", json={"up_to": seen}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _activity(client, tenant, oid))["unread"] == 1


async def test_payment_warnings_are_never_folded_away(client, tenant, db):
    oid = await _job(client, tenant)
    o = await _order(db, oid)
    at = datetime.utcnow() + timedelta(hours=1)
    db.add(Payment(org_id=o.org_id, order_id=oid, client_id=o.client_id, method="card", kind="payment", amount=500, paid_at=at))
    db.add(_line(o, "Payment 500.0 via card to Till", at))
    db.add(_line(o, "Paid on a cancelled payment link (stripe, 500). Check for a double payment and refund if needed.", at))
    db.add(_line(o, "Refund 80 deleted: entered on the wrong job", at + timedelta(seconds=9)))
    await db.commit()
    text = str((await _activity(client, tenant, oid))["items"])
    assert "double payment" in text and "wrong job" in text and "via card to Till" not in text


async def test_a_role_without_chats_never_reads_a_sent_text(client, db):
    H, org_id, _loc = await shop(client, "Words Co")
    oid = await _job(client, H)
    o = await _order(db, oid)
    at = datetime.utcnow() + timedelta(hours=1)
    db.add(_line(o, "Notification sent (SMS): Ready. Pickup code 4411", at))
    db.add(_line(o, "Customer left feedback: 2 — Call me back", at))
    await db.commit()
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_chats": False, "can_reply_customer": False})
    texts = [e["text"] for e in (await _activity(client, S, oid))["items"]]
    assert "Notification sent (SMS)" in texts and "Customer left feedback" in texts


async def test_payments_follow_both_invoice_rights(client, db):
    H, org_id, _loc = await shop(client, "Both Co")
    oid = await _busy_job(client, H, db)
    S = await _as(client, db, H, org_id, **{**ALL_RIGHTS, "can_view_invoices": False})
    assert "payment" not in _kinds(await _activity(client, S, oid, limit=100))


async def test_a_photo_joins_only_a_note_the_same_people_see(client, tenant):
    oid = await _job(client, tenant)
    for item in ({"item_type": "comment", "body": "Fan replaced", "visibility": "private"},
                 {"item_type": "photo", "media_data": PIXEL, "media_name": "a.png", "media_mime": "image/png", "visibility": "client"}):
        assert (await client.post(f"/api/feed/order/{oid}", headers=tenant, json=item)).status_code == 201
    items = (await _activity(client, tenant, oid))["items"]
    assert next(e for e in items if e["text"] == "Fan replaced")["attachments"] == []
    assert next(e for e in items if e["kind"] == "file")["audience"] == "customer"


async def test_a_page_link_with_a_time_zone_is_refused(client, tenant):
    oid = await _job(client, tenant)
    cursor = base64.urlsafe_b64encode(b'["2026-01-01T00:00:00+00:00", "x"]').decode()
    r = await client.get(f"/api/orders/{oid}/activity", params={"cursor": cursor}, headers=tenant)
    assert r.status_code == 422


async def test_staff_are_offered_only_the_ways_a_customer_can_be_reached(client, tenant):
    """A phone, an email, or both; never one they opted out of. The address follows the contact right."""
    async def ways(**person):
        r = await client.post("/api/clients", headers=tenant, json={"name": "Asha Rao", **person})
        assert r.status_code == 201, r.text
        o = await client.post("/api/orders", headers=tenant, json={"complaint": "x", "client_id": r.json()["id"]})
        assert o.status_code == 201, o.text
        return [(c["channel"], c["address"]) for c in (await _activity(client, tenant, o.json()["id"]))["customer"]["channels"]]
    assert await ways(phone="+12025550143", email="asha@example.com") == [("sms", "+12025550143"), ("email", "asha@example.com")]
    assert await ways(email="asha2@example.com") == [("email", "asha2@example.com")]
    assert await ways(phone="+12025550144", email="asha3@example.com", consent_phone=False) == [("email", "asha3@example.com")]


async def test_a_customer_who_wants_no_texts_or_emails_is_not_offered_one(client, tenant):
    """Opted out of both: the message is only shown on their job page, and nothing says "Text to"."""
    async def person(**who):
        r = await client.post("/api/clients", headers=tenant, json={"name": "Asha Rao", **who})
        assert r.status_code == 201, r.text
        o = await client.post("/api/orders", headers=tenant, json={"complaint": "x", "client_id": r.json()["id"]})
        return (await _activity(client, tenant, o.json()["id"]))["customer"]
    out = await person(phone="+12025550143", email="asha@example.com", consent_phone=False, consent_email=False)
    assert (out["channel"], out["address"], out["channels"], out["opted_out"]) == (None, None, [], True)
    nothing = await person()
    assert (nothing["channel"], nothing["channels"], nothing["opted_out"]) == (None, [], False)
    assert (await person(phone="+12025550144"))["opted_out"] is False


async def _went_to(db, oid):
    db.expire_all()
    logs = (await db.execute(select(NotificationLog).where(
        NotificationLog.order_id == oid, NotificationLog.trigger_event == "comment_added",
        NotificationLog.scope == "client"))).scalars().all()
    said = (await db.execute(select(OrderComment).where(
        OrderComment.order_id == oid, OrderComment.visible_to_client == True))).scalars().all()  # noqa: E712
    return [n.client_id for n in logs], len(said)


async def test_a_message_never_goes_to_someone_else_than_the_screen_showed(client, tenant, db):
    """The job's customer changed after the box was opened: nothing is saved or sent (409)."""
    oid = await _job(client, tenant)
    shown = (await _activity(client, tenant, oid))["customer"]
    b = (await client.post("/api/clients", headers=tenant, json={"name": "Bina", "phone": "+12025550199"})).json()["id"]
    r = await client.post(f"/api/orders/{oid}/customer", headers=tenant, json={"client_id": b})
    assert r.status_code == 200, r.text
    msg, key = {"body": "Hi Ananya, your bill is 500", "client_id": shown["id"]}, {**tenant, "Idempotency-Key": "changed-1"}
    for _ in range(2):       # a retry with the same key is refused the same way
        r = await client.post(f"/api/orders/{oid}/thread", headers=key, json=msg)
        assert r.status_code == 409 and "different customer" in r.json()["detail"], r.text
    assert await _went_to(db, oid) == ([], 0)
    now = (await _activity(client, tenant, oid))["customer"]
    assert now["id"] == b
    r = await client.post(f"/api/orders/{oid}/thread", headers=tenant, json={"body": "Hi Bina", "client_id": now["id"]})
    assert r.status_code == 201, r.text
    assert await _went_to(db, oid) == ([b], 1)
    # Callers that don't say who they saw are answered as before.
    assert (await client.post(f"/api/orders/{oid}/thread", headers=tenant, json={"body": "Hello"})).status_code == 201
    (await _order(db, oid)).client_id = None
    await db.commit()
    r = await client.post(f"/api/orders/{oid}/thread", headers=tenant, json={"body": "Hello", "client_id": b})
    assert r.status_code == 409 and "no customer" in r.json()["detail"]
