"""P3-05 — "Your part has arrived".

Stock coming in (PO receipt, posting, count-in, transfer in …) for a product a job waiting for
parts needs, which makes the job's part available, flags the job, tells its technician (or its
manager), and offers a customer text that a person sends. Never sent automatically.
"""
import uuid

import httpx
import pytest
from sqlalchemy import select

from backend.config import settings
from backend.models import NotificationLog, OrderLine, PartArrival, StaffNotification
from backend.services import part_arrivals as svc
from backend.services.twilio_voice import TEST_FROM_NUMBER

pytestmark = pytest.mark.asyncio


# ── helpers ─────────────────────────────────────────────────────────────────────
async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _loc2(client, h):
    r = await client.post("/api/staff/locations", json={"name": f"Branch {uuid.uuid4().hex[:4]}"}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _part(client, h, name="iPhone 13 screen"):
    r = await client.post("/api/catalog/products", json={
        "name": f"{name}", "sku": f"SKU-{uuid.uuid4().hex[:6]}", "cost_price": 10, "sell_price": 100}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _tech(client, h, name="Tech"):
    email = f"tech-{uuid.uuid4().hex[:6]}@test.dev"
    r = await client.post("/api/staff/employees", json={"name": name, "email": email, "password": "pw-test-12345"},
                          headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _job(client, h, loc, pid, *, qty=1, status="waiting_parts", assignee=None, manager=None,
               phone="+15550123", email=None, texts_ok=None):
    """A job for an iPhone 14 with `qty` of the product on it and none in stock (pending)."""
    cl = {"name": "Dana", "phone": phone}
    if email:
        cl["email"] = email
    if texts_ok is not None:
        cl["consent_phone"] = texts_ok
    r = await client.post("/api/clients", json=cl, headers=h)
    assert r.status_code in (200, 201), r.text
    cid = r.json()["id"]
    body = {"client_id": cid, "location_id": loc, "complaint": "cracked screen",
            "asset_brand": "Apple", "asset_model": "iPhone 14",
            "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "iPhone 13 screen",
                       "qty": qty, "unit_price": 100, "cost_price": 10}]}
    if assignee:
        body["assigned_to_id"] = assignee
    if manager:
        body["manager_id"] = manager
    r = await client.post("/api/orders", headers=h, json=body)
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    if status != "new":
        r = await client.patch(f"/api/orders/{oid}/status", json={"status": status}, headers=h)
        assert r.status_code == 200, r.text
    return oid


async def _pending(db, oid):
    db.expire_all()
    return sum(float(ln.pending_stock or 0) for ln in (await db.execute(
        select(OrderLine).where(OrderLine.order_id == oid))).scalars().all())


async def _adjust_in(client, h, loc, pid, qty):
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": qty, "movement_type": "receive", "unit_cost": 10}, headers=h)
    assert r.status_code == 200, r.text


async def _po(client, h, loc, pid, qty):
    sid = (await client.post("/api/suppliers", json={"name": f"Acme {uuid.uuid4().hex[:4]}"}, headers=h)).json()["id"]
    r = await client.post("/api/inventory/po", json={"supplier_id": sid, "location_id": loc,
                                                      "lines": [{"part_id": pid, "qty_ordered": qty, "unit_cost": 10}]},
                          headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _alerts(db, oid):
    db.expire_all()
    return (await db.execute(select(PartArrival).where(PartArrival.order_id == oid))).scalars().all()


async def _bells(db, emp_id):
    db.expire_all()
    return (await db.execute(select(StaffNotification).where(
        StaffNotification.employee_id == emp_id, StaffNotification.kind == svc.KIND))).scalars().all()


async def _flags(client, h, *ids):
    r = await client.get(f"/api/part-arrivals/flags?ids={','.join(ids)}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ── every way stock comes in ────────────────────────────────────────────────────
async def test_po_receipt_flags_the_waiting_job_and_tells_its_technician(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    assert await _pending(db, oid) == 1
    po = await _po(client, tenant, loc, pid, 1)
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=tenant, json={})
    assert r.status_code == 200, r.text
    assert await _flags(client, tenant, oid) == {oid: "iPhone 13 screen"}
    bells = await _bells(db, tech)
    assert len(bells) == 1 and bells[0].title == "Part arrived: iPhone 13 screen"
    assert bells[0].deep_link == f"/orders?open={oid}"
    feed = (await client.get(f"/api/feed/order/{oid}", headers=tenant)).text
    assert "Part arrived: iPhone 13 screen" in feed


async def test_po_raised_from_the_job_flags_it_when_written_off_on_arrival(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    sid = (await client.post("/api/suppliers", json={"name": f"S {uuid.uuid4().hex[:4]}"}, headers=tenant)).json()["id"]
    po = (await client.post(f"/api/orders/{oid}/create-po", headers=tenant,
                            json={"supplier_id": sid, "auto_send": True})).json()
    assert po["ok"], po
    r = await client.post(f"/api/inventory/po/{po['po_id']}/receive", headers=tenant, json={})
    assert r.status_code == 200, r.text
    assert await _pending(db, oid) == 0          # written off to the job on arrival
    assert list(await _flags(client, tenant, oid)) == [oid]
    assert len(await _bells(db, tech)) == 1


async def test_stock_count_in_flags_the_job(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert list(await _flags(client, tenant, oid)) == [oid]
    assert len(await _bells(db, tech)) == 1


async def test_posting_flags_the_job(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    r = await client.post("/api/inventory/postings", json={"location_id": loc, "lines": [
        {"part_id": pid, "qty": 2, "purchase_price": 10}]}, headers=tenant)
    assert r.status_code == 201, r.text
    assert list(await _flags(client, tenant, oid)) == [oid]


async def test_transfer_in_flags_the_job_at_the_receiving_branch_only(client, tenant, db):
    a, b = await _loc(client, tenant), await _loc2(client, tenant)
    pid, tech = await _part(client, tenant), await _tech(client, tenant)
    await _adjust_in(client, tenant, a, pid, 2)
    job_b = await _job(client, tenant, b, pid, assignee=tech)
    t = await client.post("/api/transfers", json={"from_location_id": a, "to_location_id": b,
                                                   "lines": [{"part_id": pid, "qty": 1}]}, headers=tenant)
    assert t.status_code == 201, t.text
    tid = t.json()["id"]
    for st in ("ready", "in_transit", "received"):
        r = await client.patch(f"/api/transfers/{tid}/status", json={"status": st}, headers=tenant)
        assert r.status_code == 200, f"{st}: {r.text}"
    assert await _flags(client, tenant, job_b) == {}           # still on the road
    r = await client.patch(f"/api/transfers/{tid}/status", json={"status": "completed"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert list(await _flags(client, tenant, job_b)) == [job_b]


async def test_stock_at_another_branch_flags_nothing(client, tenant, db):
    a, b = await _loc(client, tenant), await _loc2(client, tenant)
    pid, tech = await _part(client, tenant), await _tech(client, tenant)
    job_b = await _job(client, tenant, b, pid, assignee=tech)
    await _adjust_in(client, tenant, a, pid, 3)
    assert await _flags(client, tenant, job_b) == {}
    assert await _bells(db, tech) == []


# ── who gets told, and when not ─────────────────────────────────────────────────
async def test_manager_is_told_when_nobody_is_assigned(client, tenant, db):
    loc, pid, mgr = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant, "Mgr")
    await _job(client, tenant, loc, pid, manager=mgr)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert len(await _bells(db, mgr)) == 1


async def test_a_job_not_waiting_for_parts_is_not_flagged(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech, status="new")
    await _adjust_in(client, tenant, loc, pid, 1)
    assert await _flags(client, tenant, oid) == {}
    assert await _bells(db, tech) == []


async def test_not_enough_arrived_flags_nothing(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, qty=3, assignee=tech)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert await _flags(client, tenant, oid) == {}
    await _adjust_in(client, tenant, loc, pid, 2)                 # now all 3 are here
    assert list(await _flags(client, tenant, oid)) == [oid]


async def test_oldest_waiting_job_gets_the_part_first(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    first = await _job(client, tenant, loc, pid)
    second = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert list(await _flags(client, tenant, first, second)) == [first]


async def test_one_alert_per_job_per_arrival(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    await _adjust_in(client, tenant, loc, pid, 1)
    await _adjust_in(client, tenant, loc, pid, 1)                  # more of the same: already covered
    po = await _po(client, tenant, loc, pid, 2)
    await client.post(f"/api/inventory/po/{po}/receive", headers=tenant, json={})
    assert len(await _alerts(db, oid)) == 1
    assert len(await _bells(db, tech)) == 1


async def test_stock_reserved_for_another_job_frees_nothing(client, tenant, db):
    loc, pid, tech = await _loc(client, tenant), await _part(client, tenant), await _tech(client, tenant)
    waiting = await _job(client, tenant, loc, pid, assignee=tech)
    other = await _job(client, tenant, loc, pid, status="new")      # its own PO, earmarked for it
    sid = (await client.post("/api/suppliers", json={"name": f"S {uuid.uuid4().hex[:4]}"}, headers=tenant)).json()["id"]
    po = (await client.post(f"/api/orders/{other}/create-po", headers=tenant,
                            json={"supplier_id": sid, "auto_send": True})).json()
    assert po["ok"], po
    r = await client.post(f"/api/inventory/po/{po['po_id']}/receive", headers=tenant, json={})
    assert r.status_code == 200, r.text
    assert await _pending(db, other) == 0
    assert await _flags(client, tenant, waiting) == {}
    assert await _bells(db, tech) == []


async def test_moving_stock_inside_the_branch_is_not_an_arrival(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, qty=2)
    await _adjust_in(client, tenant, loc, pid, 1)                  # 1 of the 2 needed: not yet
    assert await _flags(client, tenant, oid) == {}
    from backend.services import stock_rows
    await stock_rows.draw(db, pid, loc, 1)                         # what a bin move does: out, then in
    await stock_rows.add(db, pid, loc, 1)
    await db.commit()
    assert await _alerts(db, oid) == []


# ── the flag clears when someone acts, or the job moves on ──────────────────────
async def test_dismiss_clears_the_flag(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    a = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()["alert"]
    assert a["parts"] == "iPhone 13 screen"
    r = await client.post(f"/api/part-arrivals/{a['id']}/dismiss", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _flags(client, tenant, oid) == {}
    assert (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json() == {"alert": None}
    assert (await client.post(f"/api/part-arrivals/{a['id']}/dismiss", headers=tenant)).status_code == 409


async def test_moving_the_job_on_clears_the_flag(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert list(await _flags(client, tenant, oid)) == [oid]
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "in_repair"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _flags(client, tenant, oid) == {}


# ── the customer text: offered, never sent on its own ───────────────────────────
class _FakeTwilio:
    sent: list = []

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, data=None, auth=None):
        _FakeTwilio.sent.append(data)
        return httpx.Response(201, json={"sid": "SM1"})


@pytest.fixture
def twilio(monkeypatch):
    _FakeTwilio.sent = []
    monkeypatch.setattr(httpx, "AsyncClient", _FakeTwilio)
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "ACoperator000000000000000000000000")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "operator-token")
    monkeypatch.setattr(settings, "TWILIO_FROM", TEST_FROM_NUMBER)
    return _FakeTwilio


async def test_the_text_is_never_sent_automatically(client, tenant, db, twilio):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    sent_before = len(twilio.sent)
    await _adjust_in(client, tenant, loc, pid, 1)
    po = await _po(client, tenant, loc, pid, 1)
    await client.post(f"/api/inventory/po/{po}/receive", headers=tenant, json={})
    assert len(twilio.sent) == sent_before
    db.expire_all()
    logs = (await db.execute(select(NotificationLog).where(NotificationLog.order_id == oid,
                                                           NotificationLog.channel == "sms"))).scalars().all()
    assert not any("has arrived" in (n.body or "") for n in logs)


async def test_one_tap_sends_the_ready_made_text(client, tenant, db, twilio):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"]["can_send"] is True and got["offer"]["reason"] is None
    assert got["offer"]["text"].startswith("Good news, the part for your Apple iPhone 14 has arrived.")
    r = await client.post(f"/api/part-arrivals/{got['alert']['id']}/text", headers=tenant)
    assert r.status_code == 201 or r.status_code == 200, r.text
    assert r.json()["delivery"]["status"] == "sent"
    assert len(twilio.sent) == 1 and "has arrived" in twilio.sent[0]["Body"]
    assert await _flags(client, tenant, oid) == {}                 # acted on
    a = (await _alerts(db, oid))[0]
    assert a.cleared_how == "sent"


async def test_two_taps_text_the_customer_once(client, tenant, db, twilio, monkeypatch):
    """A double tap, two people at once, or a retry after a slow answer: the customer gets one text."""
    from backend.routers import orders as orders_router
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    aid = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()["alert"]["id"]
    real, second = orders_router.post_customer_message, []

    async def while_sending(*a, **kw):
        if not second:                       # the second tap lands while the first is still being sent
            second.append(None)
            second[0] = await client.post(f"/api/part-arrivals/{aid}/text", headers=tenant)
        return await real(*a, **kw)

    monkeypatch.setattr(orders_router, "post_customer_message", while_sending)
    first = await client.post(f"/api/part-arrivals/{aid}/text", headers=tenant)
    assert first.status_code == 200, first.text
    assert second[0].status_code == 409
    assert len(twilio.sent) == 1


async def test_a_text_that_did_not_go_out_can_be_tried_again(client, tenant, db, twilio, monkeypatch):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    aid = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()["alert"]["id"]
    ok = twilio.post

    async def refused(self, url, data=None, auth=None):
        return httpx.Response(400, json={"message": "nope"})

    monkeypatch.setattr(twilio, "post", refused)
    r = await client.post(f"/api/part-arrivals/{aid}/text", headers=tenant)
    assert r.json()["delivery"]["status"] == "failed"
    assert oid in await _flags(client, tenant, oid)                # still there to act on
    monkeypatch.setattr(twilio, "post", ok)
    r = await client.post(f"/api/part-arrivals/{aid}/text", headers=tenant)
    assert r.json()["delivery"]["status"] == "sent" and len(twilio.sent) == 1


async def test_no_integration_at_all_greys_the_button_with_the_reason(client, tenant, db, monkeypatch):
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "")
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, email="dana@example.com")
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"]["can_send"] is False and got["offer"]["channel"] is None
    assert got["offer"]["reason"] == "Texts and emails aren't set up. Connect one in Settings → Integrations."
    r = await client.post(f"/api/part-arrivals/{got['alert']['id']}/text", headers=tenant)
    assert r.status_code == 409 and "aren't set up" in r.text
    assert list(await _flags(client, tenant, oid)) == [oid]         # still there to act on


class _FakeEmail:
    sent: list = []

    async def send(self, *, recipient, subject, body, **kw):
        _FakeEmail.sent.append((recipient, body))
        return {"status": "sent"}


@pytest.fixture
def email_set_up(monkeypatch):
    """The shop has email set up (texting stays as each test leaves it)."""
    from backend.services import customer_messages as cm
    real = cm._adapter_for
    _FakeEmail.sent = []
    monkeypatch.setattr(cm, "_adapter_for", lambda ch, creds=None: _FakeEmail() if ch == "email" else real(ch, creds))
    return _FakeEmail


async def test_customer_who_said_no_to_texts_gets_an_email(client, tenant, db, twilio, email_set_up):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, email="dana@example.com", texts_ok=False)
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"]["can_send"] is True and got["offer"]["channel"] == "email"
    r = await client.post(f"/api/part-arrivals/{got['alert']['id']}/text", headers=tenant)
    assert r.status_code == 201 or r.status_code == 200, r.text
    assert r.json()["delivery"]["channel"] == "email"
    assert twilio.sent == []                                        # never a text they said no to
    assert email_set_up.sent and email_set_up.sent[0][0] == "dana@example.com"


async def test_only_email_set_up_uses_email(client, tenant, db, monkeypatch, email_set_up):
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "")
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, email="dana@example.com")
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"]["channel"] == "email" and got["offer"]["can_send"] is True


async def test_customer_who_said_no_to_texts_and_has_no_email_is_not_messaged(client, tenant, db, twilio):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, texts_ok=False)
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"]["can_send"] is False
    assert got["offer"]["reason"] == "The customer doesn't want texts."
    r = await client.post(f"/api/part-arrivals/{got['alert']['id']}/text", headers=tenant)
    assert r.status_code == 409
    assert twilio.sent == []


async def test_text_button_is_greyed_without_a_mobile_number(client, tenant, db, twilio):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, phone="")
    await _adjust_in(client, tenant, loc, pid, 1)
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()
    assert got["offer"] == {"text": got["offer"]["text"], "can_send": False, "channel": None,
                            "reason": "The customer has no mobile number."}


# ── permissions ─────────────────────────────────────────────────────────────────
async def _login_as_role(client, h, perms: dict):
    role = (await client.post("/api/staff/roles", json={"name": f"R {uuid.uuid4().hex[:6]}", "permissions": perms},
                              headers=h)).json()
    email = f"u-{uuid.uuid4().hex[:6]}@test.dev"
    await client.post("/api/staff/employees", json={"name": "U", "email": email, "password": "pw-test-12345",
                                                    "role_id": role["id"]}, headers=h)
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def test_no_permission_to_message_customers_greys_and_refuses(client, tenant, db, twilio):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    h = await _login_as_role(client, tenant, {"can_reply_customer": False})
    got = (await client.get(f"/api/part-arrivals/order/{oid}", headers=h)).json()
    assert got["offer"]["can_send"] is False
    assert got["offer"]["reason"] == "You don't have permission to message customers."
    r = await client.post(f"/api/part-arrivals/{got['alert']['id']}/text", headers=h)
    assert r.status_code == 403
    assert twilio.sent == []


async def test_flags_only_for_jobs_the_person_may_see(client, tenant, db):
    """A role limited to its own jobs can't read another technician's flag by asking for its id."""
    from backend.models import Role
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=await _tech(client, tenant))
    await _adjust_in(client, tenant, loc, pid, 1)
    name = f"Own {uuid.uuid4().hex[:6]}"
    role = (await client.post("/api/staff/roles", json={"name": name, "permissions": {}}, headers=tenant)).json()
    row = (await db.execute(select(Role).where(Role.id == role["id"]))).scalar_one()
    row.order_scope = "own"
    await db.commit()
    email = f"u-{uuid.uuid4().hex[:6]}@test.dev"
    await client.post("/api/staff/employees", json={"name": "U", "email": email, "password": "pw-test-12345",
                                                    "role_id": role["id"]}, headers=tenant)
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    assert (await client.get(f"/api/part-arrivals/order/{oid}", headers=h)).status_code == 403
    assert await _flags(client, h, oid) == {}
    assert oid in await _flags(client, tenant, oid)


async def test_another_shop_sees_nothing(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    a = (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json()["alert"]
    email = f"other-{uuid.uuid4().hex[:6]}@test.dev"
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "O", "email": email,
                                                      "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert await _flags(client, other, oid) == {}
    assert (await client.get(f"/api/part-arrivals/order/{oid}", headers=other)).status_code == 404
    assert (await client.post(f"/api/part-arrivals/{a['id']}/dismiss", headers=other)).status_code == 404
    assert (await client.post(f"/api/part-arrivals/{a['id']}/text", headers=other)).status_code == 404


# ── the shop's on/off switch ─────────────────────────────────────────────────────
async def _switch(client, h, on):
    r = await client.put("/api/staff/company", json={"part_arrived_alerts": on}, headers=h)
    assert r.status_code == 200, r.text


async def test_the_switch_starts_on_and_is_saved(client, tenant):
    assert (await client.get("/api/staff/company", headers=tenant)).json()["part_arrived_alerts"] is True
    await _switch(client, tenant, False)
    assert (await client.get("/api/staff/company", headers=tenant)).json()["part_arrived_alerts"] is False
    await _switch(client, tenant, None)            # an empty value changes nothing
    assert (await client.get("/api/staff/company", headers=tenant)).json()["part_arrived_alerts"] is False


async def _tech_with_role(client, h):
    from backend.services.inventory_alerts import ALERT_PERM
    role = (await client.post("/api/staff/roles", json={
        "name": f"Tech {uuid.uuid4().hex[:6]}", "permissions": {ALERT_PERM: True, "display_in_assignees": True}}, headers=h)).json()
    r = await client.post("/api/staff/employees", json={
        "name": "Tech", "email": f"t-{uuid.uuid4().hex[:6]}@test.dev", "password": "pw-test-12345",
        "role_id": role["id"]}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


@pytest.mark.parametrize("on", [True, False])
async def test_the_technician_gets_exactly_one_alert_either_way(client, tenant, db, on):
    """On: "Part arrived". Off: nothing is flagged, and the older "job can resume" alert comes back."""
    from backend.services.inventory_alerts import KIND_UNBLOCKED
    await _switch(client, tenant, on)
    tech = await _tech_with_role(client, tenant)
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid, assignee=tech)
    po = await _po(client, tenant, loc, pid, 1)
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=tenant, json={})
    assert r.status_code == 200, r.text            # stock comes in the same either way
    assert (oid in await _flags(client, tenant, oid)) is on
    assert len(await _alerts(db, oid)) == (1 if on else 0)
    kinds = (await db.execute(select(StaffNotification.kind).where(
        StaffNotification.employee_id == tech, StaffNotification.kind.in_([svc.KIND, KIND_UNBLOCKED])))).scalars().all()
    assert kinds == [svc.KIND if on else KIND_UNBLOCKED]


async def test_only_people_who_manage_settings_can_switch_it(client, tenant):
    h = await _login_as_role(client, tenant, {"can_manage_settings": False})
    r = await client.put("/api/staff/company", json={"part_arrived_alerts": False}, headers=h)
    assert r.status_code == 403
    assert (await client.get("/api/staff/company", headers=tenant)).json()["part_arrived_alerts"] is True


async def test_a_shop_the_previous_version_creates_has_it_on(db, tenant):
    """The column's default lives in the database: an insert that doesn't name it still works."""
    from sqlalchemy import inspect
    cols = await db.run_sync(lambda s: inspect(s.connection()).get_columns("organisations"))
    col = next(c for c in cols if c["name"] == "part_arrived_alerts")
    assert col["nullable"] is False and str(col["default"]).strip("'()").lower() in ("true", "1")


async def test_switching_off_clears_what_is_showing_for_good(client, tenant, db):
    loc, pid, other = await _loc(client, tenant), await _part(client, tenant), await _part(client, tenant, "Battery")
    oid, later = await _job(client, tenant, loc, pid), await _job(client, tenant, loc, other)
    await _adjust_in(client, tenant, loc, pid, 1)
    assert oid in await _flags(client, tenant, oid)
    await _switch(client, tenant, True)            # saving the page again with it on clears nothing
    assert oid in await _flags(client, tenant, oid)
    await _switch(client, tenant, False)
    assert await _flags(client, tenant, oid) == {}
    assert (await client.get(f"/api/part-arrivals/order/{oid}", headers=tenant)).json() == {"alert": None}
    await _switch(client, tenant, True)
    assert await _flags(client, tenant, oid) == {}                     # old ones don't come back
    await _adjust_in(client, tenant, loc, other, 1)
    assert later in await _flags(client, tenant, later)                # new deliveries are flagged again


async def test_one_shops_switch_leaves_other_shops_alone(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    oid = await _job(client, tenant, loc, pid)
    await _adjust_in(client, tenant, loc, pid, 1)
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "O",
                                                      "email": f"o-{uuid.uuid4().hex[:6]}@test.dev", "password": "pw-test-12345"})
    await _switch(client, {"Authorization": f"Bearer {r.json()['access_token']}"}, False)
    assert oid in await _flags(client, tenant, oid)


# ── pure helper ─────────────────────────────────────────────────────────────────
async def test_ready_shares_free_stock_oldest_first():
    assert svc._ready([1, 1, 2], 2) == [True, True, False]
    assert svc._ready([0, 3], 0) == [True, False]
    assert svc.customer_text(None).startswith("Good news, the part for your device has arrived.")
