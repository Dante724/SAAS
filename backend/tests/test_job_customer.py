"""Adding a customer to an open job and changing who it is for (services/job_customer)."""
import uuid

import pytest
from sqlalchemy import select

from backend.models import (
    Device,
    DocumentSignature,
    Employee,
    EventFeedItem,
    Feedback,
    FeedbackSettings,
    Invoice,
    NotificationLog,
    Order,
    Payment,
    PaymentIntent,
    Recommendation,
    Role,
    Task,
)

pytestmark = pytest.mark.asyncio


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _person(client, h, name, phone=None):
    r = await client.post("/api/clients", json={"name": name, "phone": phone or f"+1555{uuid.uuid4().int % 10**7:07d}"}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _job(client, h, cid=None, price=1000, **extra):
    r = await client.post("/api/orders", json={"location_id": await _loc(client, h), "complaint": "No sound",
                                               **({"client_id": cid} if cid else {}), **extra}, headers=h)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    if price:
        r = await client.post(f"/api/orders/{oid}/lines", json={
            "line_type": "labour", "kind": "custom", "description": "Repair", "qty": 1, "unit_price": price}, headers=h)
        assert r.status_code in (200, 201), r.text
    return oid


async def _till(client, h):
    r = await client.post("/api/cash/accounts", json={"name": f"Cash {uuid.uuid4().hex[:4]}", "payment_option": "cash"}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _pay(client, h, oid, amount, till=None):
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={
        "method": "cash", "account_id": till or await _till(client, h), "amount": amount}, headers=h)
    assert r.status_code == 200, r.text


async def _balance(client, h, cid):
    return (await client.get(f"/api/clients/{cid}/balance", headers=h)).json()["balance"]


async def _set(client, h, oid, cid, **body):
    return await client.post(f"/api/orders/{oid}/customer", json={"client_id": cid, **body}, headers=h)


async def _check(client, h, oid, cid=None):
    r = await client.get(f"/api/orders/{oid}/customer-change", params={"client_id": cid} if cid else {}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _detail(client, h, oid):
    return (await client.get(f"/api/orders/{oid}", headers=h)).json()


async def _login_as(client, db, h, perms=None, **role):
    """A staff member whose role denies what's in ``perms``."""
    me = (await client.get("/api/auth/me", headers=h)).json()
    org_id = (await db.execute(select(Employee.org_id).where(Employee.id == me["id"]))).scalar_one()
    from backend.services.auth import create_access_token
    from backend.services.permissions import ALL_CODES
    r = Role(org_id=org_id, name=uuid.uuid4().hex[:8], permissions={**{c: True for c in ALL_CODES}, **(perms or {})}, **role)
    db.add(r)
    await db.flush()
    e = Employee(org_id=org_id, name="Sam Staff", email=f"{uuid.uuid4().hex[:8]}@test.dev", role_id=r.id,
                 password_hash="x", active=True)
    db.add(e)
    await db.commit()
    token = create_access_token({"sub": e.id})
    return {"Authorization": f"Bearer {token}"}, e.id


# ── Adding ───────────────────────────────────────────────────────────────────
async def test_add_to_paid_job_brings_its_money(client, tenant, db):
    """Paid in full before there was a customer, then closed: they owe nothing."""
    oid = await _job(client, tenant)
    await _pay(client, tenant, oid, 700)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={
        "method": "cash", "account_id": await _till(client, tenant), "amount": 300}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _check(client, tenant, oid, ravi))["blocked"] is None
    r = await _set(client, tenant, oid, ravi)
    assert r.status_code == 200, r.text
    d = await _detail(client, tenant, oid)
    assert d["client"]["id"] == ravi
    assert d["job_due"] == 0
    assert await _balance(client, tenant, ravi) == pytest.approx(-1000)
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _balance(client, tenant, ravi) == pytest.approx(0)
    assert {p.client_id for p in (await db.execute(select(Payment).where(Payment.order_id == oid))).scalars()} == {ravi}


async def test_add_after_part_refund(client, tenant):
    oid = await _job(client, tenant)
    till = await _till(client, tenant)
    await _pay(client, tenant, oid, 1000, till)
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": till, "amount": 400, "reason": "Goodwill"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    assert await _balance(client, tenant, ravi) == pytest.approx(-600)


async def test_add_moves_the_jobs_invoices(client, tenant, db):
    oid = await _job(client, tenant)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    await _pay(client, tenant, oid, 1000)
    ravi = await _person(client, tenant, "Ravi Kumar")
    before = (await db.execute(select(Invoice.total, Invoice.status, Invoice.amount_paid).where(Invoice.id == inv))).one()
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    db.expire_all()
    row = (await db.execute(select(Invoice).where(Invoice.id == inv))).scalar_one()
    assert row.client_id == ravi
    assert (row.total, row.status, row.amount_paid) == tuple(before)
    assert await _balance(client, tenant, ravi) == pytest.approx(-1000)


async def test_add_gives_the_ownerless_item_an_owner(client, tenant, db):
    oid = await _job(client, tenant, asset_brand="Apple", asset_model="MacBook Pro 14", asset_serial="SER-1")
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    dev = (await db.execute(select(Device).join(Order, Order.device_id == Device.id).where(Order.id == oid))).scalar_one()
    assert dev.client_id == ravi


async def test_closed_job_is_locked(client, tenant):
    oid = await _job(client, tenant)
    await _pay(client, tenant, oid, 1000)
    await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=tenant)
    ravi = await _person(client, tenant, "Ravi Kumar")
    r = await _set(client, tenant, oid, ravi)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "closed"
    assert "Reopen" in r.json()["detail"]["message"]


# ── Changing ─────────────────────────────────────────────────────────────────
async def test_change_keeps_prices_and_item_by_default(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya, asset_brand="Apple", asset_model="MacBook Pro 14", asset_serial="SER-2")
    c = await _check(client, tenant, oid, rohan)
    assert c["blocked"] is None and c["items"] == {"label": "Apple MacBook Pro 14", "count": 1}
    assert c["from"]["name"] == "Ananya Iyer" and c["to"]["name"] == "Rohan Mehta"
    before = (await _detail(client, tenant, oid))["total"]
    assert (await _set(client, tenant, oid, rohan)).status_code == 200
    d = await _detail(client, tenant, oid)
    assert d["client"]["id"] == rohan and d["total"] == before
    dev = (await db.execute(select(Device).where(Device.id == d["device"]["id"]))).scalar_one()
    assert dev.client_id == ananya
    feed = (await client.get(f"/api/feed/order/{oid}", headers=tenant)).json()["items"]
    assert [i["body"] for i in feed if i["item_type"] == "customer"] == ["Customer changed from Ananya Iyer to Rohan Mehta"]
    assert not any(i["media_name"] for i in feed if i["item_type"] == "customer")


async def test_change_can_hand_over_the_item(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya, asset_brand="Apple", asset_serial="SER-3")
    assert (await _set(client, tenant, oid, rohan, move_items=True)).status_code == 200
    dev = (await db.execute(select(Device).join(Order, Order.device_id == Device.id).where(Order.id == oid))).scalar_one()
    assert dev.client_id == rohan


async def test_item_question_needs_the_inventory_right(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya, asset_brand="Apple", asset_serial="SER-4")
    h, _ = await _login_as(client, db, tenant, {"can_manage_inventory": False})
    assert (await _check(client, h, oid, rohan))["items"] is None
    assert (await _set(client, h, oid, rohan, move_items=True)).status_code == 200
    dev = (await db.execute(select(Device).join(Order, Order.device_id == Device.id).where(Order.id == oid))).scalar_one()
    assert dev.client_id == ananya


async def test_payment_blocks_until_refunded(client, tenant):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    till = await _till(client, tenant)
    await _pay(client, tenant, oid, 400, till)
    b = (await _check(client, tenant, oid))["blocked"]
    assert b["code"] == "paid" and b["open"] == "billing" and "400" in b["message"]
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "paid"
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": till, "amount": 400, "reason": "Wrong person"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert (await _detail(client, tenant, oid))["job_due"] == pytest.approx(600)      # the refund lowered the job
    assert "refund_owed" in [w["code"] for w in (await _check(client, tenant, oid, rohan))["warnings"]]
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 200, r.text
    assert (await _detail(client, tenant, oid))["job_due"] == pytest.approx(1000)     # and the work is still to be paid
    assert await _balance(client, tenant, ananya) == pytest.approx(0)
    assert await _balance(client, tenant, rohan) == pytest.approx(0)
    await _pay(client, tenant, oid, 1000, till)
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _balance(client, tenant, ananya) == pytest.approx(0)
    assert await _balance(client, tenant, rohan) == pytest.approx(0)


async def test_change_with_a_draft_invoice_after_a_refund(client, tenant, db):
    """The refund came off the draft invoice too, so it goes back on both."""
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    till = await _till(client, tenant)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    await _pay(client, tenant, oid, 400, till)
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": till, "amount": 400, "reason": "Wrong person"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 200, r.text
    db.expire_all()
    row = (await db.execute(select(Invoice).where(Invoice.id == inv))).scalar_one()
    assert float(row.total) == pytest.approx(1000) and row.client_id == rohan
    assert (await _detail(client, tenant, oid))["job_due"] == pytest.approx(1000)


async def test_blocked_amount_is_hidden_without_the_price_right(client, tenant, db):
    ananya = await _person(client, tenant, "Ananya Iyer")
    oid = await _job(client, tenant, ananya)
    await _pay(client, tenant, oid, 400)
    h, _ = await _login_as(client, db, tenant, {"can_view_item_prices": False})
    assert "400" not in (await _check(client, h, oid))["blocked"]["message"]
    assert (await _detail(client, h, oid))["job_due"] is None


async def test_draft_invoice_moves_and_sent_one_blocks(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    assert "draft_invoice" in [w["code"] for w in (await _check(client, tenant, oid, rohan))["warnings"]]
    assert (await _set(client, tenant, oid, rohan)).status_code == 200
    db.expire_all()
    row = (await db.execute(select(Invoice).where(Invoice.id == inv))).scalar_one()
    assert row.client_id == rohan
    row.status = "issued"
    await db.commit()
    r = await _set(client, tenant, oid, ananya)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invoice_sent"


@pytest.mark.parametrize("status", ["pending", "failed"])     # a failed link keeps its Pay button
async def test_open_pay_link_blocks(client, tenant, db, status):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    org_id = (await db.execute(select(Order.org_id).where(Order.id == oid))).scalar_one()
    db.add(PaymentIntent(org_id=org_id, order_id=oid, amount=1000, currency="usd", provider="simulated", status=status))
    await db.commit()
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "pay_link_open"


async def test_used_coupon_blocks(client, tenant, db):
    from backend.models import OrderLine
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    db.add(OrderLine(order_id=oid, line_type="fee", kind="custom", description="Coupon", qty=1, unit_price=-10,
                     total=-10, line_role="coupon"))
    await db.commit()
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 409 and r.json()["detail"] == {
        "code": "redemption", "open": "work",
        "message": "Ananya Iyer's coupon is used on this job. Take it off first, then change the customer."}


async def test_shared_invoice_blocks(client, tenant):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    a, b = await _job(client, tenant, ananya), await _job(client, tenant, ananya)
    inv = (await client.post("/api/finance/invoices", json={"order_id": a}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/finance/invoices/{inv}/orders", json={"order_id": b}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    r = await _set(client, tenant, b, rohan)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invoice_shared"


# ── What was shared with the old customer ────────────────────────────────────
async def test_old_link_dies_and_new_page_starts_clean(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    old = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    r = await client.post(f"/api/public/track/{old}/message", json={"body": "My door code is 1234"})
    assert r.status_code in (200, 201), r.text
    org_id = (await db.execute(select(Order.org_id).where(Order.id == oid))).scalar_one()
    pic = EventFeedItem(org_id=org_id, entity_type="order", entity_id=oid, item_type="photo", visibility="client",
                        media_data="data:image/png;base64,iVBORw0KGgo=", media_mime="image/png")
    db.add_all([pic, NotificationLog(org_id=org_id, order_id=oid, client_id=ananya, channel="sms", recipient="+15550001",
                                     body="Ready", status="scheduled")])
    await db.commit()
    assert (await _set(client, tenant, oid, rohan)).status_code == 200
    assert (await client.get(f"/api/public/track/{old}")).status_code == 404
    new = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    page = await client.get(f"/api/public/track/{new}")
    assert page.status_code == 200 and "door code" not in page.text and page.json()["updates"] == []
    assert (await client.get(f"/api/public/track/{new}/media/feed/{pic.id}")).status_code == 404
    assert "door code" in str((await client.get(f"/api/orders/{oid}/thread", headers=tenant)).json())
    db.expire_all()
    log = (await db.execute(select(NotificationLog).where(NotificationLog.order_id == oid,
                                                          NotificationLog.client_id == ananya,
                                                          NotificationLog.body == "Ready"))).scalar_one()
    assert log.status == "skipped"


async def test_estimate_gets_a_new_version_the_new_customer_answers(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya, is_estimate=True)
    old = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    assert (await _check(client, tenant, oid, rohan))["warnings"] == []      # having a link isn't having been sent it
    org_id = (await db.execute(select(Order.org_id).where(Order.id == oid))).scalar_one()
    db.add(NotificationLog(org_id=org_id, order_id=oid, client_id=ananya, channel="sms", recipient="+15550001",
                           body="Your estimate", trigger_event="estimate_sent", status="sent"))
    await db.commit()
    assert [w["code"] for w in (await _check(client, tenant, oid, rohan))["warnings"]] == ["estimate_sent"]
    r = await client.post(f"/api/public/track/{old}/respond", json={"decision": "decline", "reason": "Too much"})
    assert r.status_code == 200, r.text
    assert (await _detail(client, tenant, oid))["estimate_decline_reason"] == "Too much"
    r = await client.post(f"/api/orders/{oid}/estimate/revisions", json={}, headers=tenant)     # reopens it
    assert r.status_code == 201, r.text
    rev = (await _detail(client, tenant, oid))["estimate_revision"]
    r = await _set(client, tenant, oid, rohan)
    assert r.status_code == 200, r.text
    d = await _detail(client, tenant, oid)
    assert d["estimate_revision"] == rev + 1 and not d["estimate_approved_at"]
    assert (await client.get(f"/api/public/track/{old}")).status_code == 404


async def test_approval_is_warned_about_and_not_carried_over(client, tenant, db):
    from datetime import datetime
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.estimate_approved_at, o.signature = datetime.utcnow(), "data:image/png;base64,iVBORw0KGgo="
    await db.commit()
    w = (await _check(client, tenant, oid, rohan))["warnings"]
    assert {"code": "approved", "message": "Ananya approved this work. Rohan has not, so ask them before you go on."} in w
    assert (await _set(client, tenant, oid, rohan)).status_code == 200
    assert not (await _detail(client, tenant, oid))["signed"]
    assert "approved" not in [x["code"] for x in (await _check(client, tenant, oid, ananya))["warnings"]]


async def test_erasing_the_old_customer_reaches_the_job_they_left(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    tok = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    await client.post(f"/api/public/track/{tok}/message", json={"body": "My door code is 1234"})
    await _set(client, tenant, oid, rohan)
    tok = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    await client.post(f"/api/public/track/{tok}/message", json={"body": "When is it ready"})
    r = await client.post(f"/api/compliance/gdpr/client/{ananya}/erase", headers=tenant)
    assert r.status_code == 200, r.text
    text = (await client.get(f"/api/feed/order/{oid}", headers=tenant)).text
    assert "door code" not in text and "Ananya" not in text and "When is it ready" in text


# ── Who may, and stale screens ───────────────────────────────────────────────
async def test_rights_and_scope(client, tenant, db):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    h, _ = await _login_as(client, db, tenant, {"can_edit_tickets": False})
    assert (await _set(client, h, oid, rohan)).status_code == 403
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:6]}@test.dev", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await _set(client, other, oid, rohan)).status_code == 404
    theirs = await _person(client, other, "Not Yours")
    assert (await _set(client, tenant, oid, theirs)).status_code == 404
    assert (await _detail(client, tenant, oid))["client"]["id"] == ananya


async def test_stale_screen_is_refused(client, tenant):
    ananya, rohan = await _person(client, tenant, "Ananya Iyer"), await _person(client, tenant, "Rohan Mehta")
    oid = await _job(client, tenant, ananya)
    seen = (await _detail(client, tenant, oid))["updated_at"]
    r = await client.post(f"/api/orders/{oid}/customer", json={"client_id": rohan}, headers={**tenant, "If-Match": seen})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/orders/{oid}/customer", json={"client_id": ananya}, headers={**tenant, "If-Match": seen})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_order"


async def test_by_phone_and_no_customer_filter(client, tenant, db):
    ananya = await _person(client, tenant, "Ananya Iyer", "+16475550199")
    r = (await client.get("/api/clients/by-phone", params={"phone": "(647) 555-0199"}, headers=tenant)).json()
    assert r["match"]["id"] == ananya and r["in_use"]
    r = (await client.get("/api/clients/by-phone", params={"phone": "6475550111"}, headers=tenant)).json()
    assert r == {"match": None, "in_use": False}
    lone, _named = await _job(client, tenant, price=0), await _job(client, tenant, ananya, price=0)
    rows = (await client.get("/api/orders", params={"client_id": "__none"}, headers=tenant)).json()["items"]
    assert [o["id"] for o in rows] == [lone]


async def test_unpaid_handover_needs_a_customer(client, tenant):
    """Even a manager can't hand the item over unpaid when there is nobody to owe the money."""
    oid = await _job(client, tenant)
    st = (await client.get("/api/statuses", headers=tenant)).json()
    st = st.get("items", st) if isinstance(st, dict) else st
    pay = next(s for s in st if s.get("require_payment") and not s.get("is_estimate"))
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": pay["key"], "allow_unpaid": True}, headers=tenant)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "unpaid_no_customer", r.text
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": pay["key"], "allow_unpaid": True}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _balance(client, tenant, ravi) == pytest.approx(1000)


# ── Found by the review of this change ───────────────────────────────────────
async def _org(db, oid):
    return (await db.execute(select(Order.org_id).where(Order.id == oid))).scalar_one()


async def _pair(client, h):
    return await _person(client, h, "Ananya Iyer"), await _person(client, h, "Rohan Mehta")


async def test_old_refund_cannot_be_deleted_after_a_change(client, tenant):
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    till = await _till(client, tenant)
    await _pay(client, tenant, oid, 400, till)
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": till, "amount": 400, "reason": "x"}, headers=tenant)
    rid = r.json().get("id") or r.json().get("refund_id") or r.json()["refund"]["id"]
    assert (await _set(client, tenant, oid, b)).status_code == 200
    r = await client.delete(f"/api/returns/refunds/{rid}", headers=tenant)
    assert r.status_code == 409, r.text
    assert (await _detail(client, tenant, oid))["job_due"] == pytest.approx(1000)
    assert await _balance(client, tenant, a) == pytest.approx(0)


async def test_pay_link_settling_while_a_customer_is_added_reaches_them(client, tenant, db):
    from backend.services import payments as pay
    oid = await _job(client, tenant)
    r = await client.post("/api/payments/checkout", json={"order_id": oid, "amount": 1000, "account_id": await _till(client, tenant)}, headers=tenant)
    assert r.status_code == 201, r.text
    intent = (await db.execute(select(PaymentIntent).where(PaymentIntent.order_id == oid))).scalar_one()
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()   # read before the change, as while waiting
    assert stale.client_id is None
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    await pay.mark_succeeded(db, intent)
    await db.commit()
    assert await _balance(client, tenant, ravi) == pytest.approx(-1000)


async def test_plain_old_link_dies_too(client, tenant, db):
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.public_token_hash = o.public_token_enc = None
    o.legacy_public_token = tok = uuid.uuid4().hex
    await db.commit()
    assert (await client.get(f"/api/public/track/{tok}")).status_code == 200
    assert (await _set(client, tenant, oid, b)).status_code == 200
    assert (await client.get(f"/api/public/track/{tok}")).status_code == 404


async def test_new_customer_sees_no_earlier_answers(client, tenant, db):
    from datetime import datetime
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    db.add_all([Recommendation(org_id=await _org(db, oid), order_id=oid, title=t, qty=1, unit_price=90, status=st,
                               decline_reason="not_now" if st == "declined" else None, decided_by_name="Ananya Iyer",
                               decided_at=datetime.utcnow()) for t, st in (("Battery", "declined"), ("Screen", "approved"))])
    await db.commit()
    assert (await _set(client, tenant, oid, b)).status_code == 200
    new = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    page = await client.get(f"/api/public/track/{new}")
    assert "Ananya" not in page.text
    assert {r["title"]: (r["status"], r["decline_reason"], r["decided_at"]) for r in page.json()["recommendations"]} == {
        "Battery": ("sent", None, None), "Screen": ("approved", None, None)}


@pytest.mark.parametrize("rated", [False, True])
async def test_each_customer_rates_for_themselves(client, tenant, db, rated):
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    org_id = await _org(db, oid)
    fs = (await db.execute(select(FeedbackSettings).where(FeedbackSettings.org_id == org_id))).scalar_one_or_none()
    if fs is None:
        fs = FeedbackSettings(org_id=org_id)
        db.add(fs)
    fs.active = True
    fb = Feedback(org_id=org_id, order_id=oid, client_id=a, system="five_point")
    db.add(fb)
    await db.commit()
    if rated:
        assert (await client.post(f"/api/feedback/public/{fb.token}", json={"rating": 1})).status_code == 200
    assert (await _set(client, tenant, oid, b)).status_code == 200
    assert (await client.post(f"/api/feedback/public/{fb.token}", json={"rating": 2})).status_code == (409 if rated else 404)
    new = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    page = (await client.get(f"/api/public/track/{new}")).json()
    assert not page["feedback"]["submitted"] and page["feedback"]["rating"] is None
    r = await client.post(f"/api/public/track/{new}/feedback", json={"rating": 5})
    assert r.status_code == 200, r.text
    db.expire_all()
    rows = (await db.execute(select(Feedback.client_id, Feedback.rating).where(Feedback.order_id == oid))).all()
    assert set(rows) == ({(a, 1), (b, 5)} if rated else {(b, 5)})


async def test_merging_the_old_customer_keeps_erasure_and_history(client, tenant):
    a, b = await _pair(client, tenant)
    kept = await _person(client, tenant, "Ananya I.")
    oid = await _job(client, tenant, a)
    tok = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    await client.post(f"/api/public/track/{tok}/message", json={"body": "My door code is 1234"})
    assert (await _set(client, tenant, oid, b)).status_code == 200

    async def line():
        feed = (await client.get(f"/api/feed/order/{oid}", headers=tenant)).json()["items"]
        return [i["body"] for i in feed if i["item_type"] == "customer"]
    merge = {"target_id": kept, "source_ids": [a]}
    r = await client.post("/api/clients/merge", json=merge, headers=tenant)
    assert r.status_code == 200, r.text
    assert await line() == ["Customer changed from Ananya I. to Rohan Mehta"]
    r = await client.post(f"/api/clients/merge/{r.json()['merge_log_id']}/undo", headers=tenant)
    assert r.status_code == 200, r.text
    assert await line() == ["Customer changed from Ananya Iyer to Rohan Mehta"]
    assert (await client.post("/api/clients/merge", json=merge, headers=tenant)).status_code == 200
    assert (await client.post(f"/api/compliance/gdpr/client/{kept}/erase", headers=tenant)).status_code == 200
    assert "door code" not in (await client.get(f"/api/feed/order/{oid}", headers=tenant)).text


async def test_message_caught_mid_send_is_not_retried(client, tenant, db):
    from backend.services import notification_rules as nr
    from backend.services.dates import now_utc
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    org_id = await _org(db, oid)
    log = NotificationLog(org_id=org_id, order_id=oid, client_id=a, channel="sms", recipient="+15550001", scope="client",
                          body="Your MacBook is ready", status="sending", claimed_at=now_utc(), send_at=now_utc())
    db.add(log)
    await db.commit()
    assert (await _set(client, tenant, oid, b)).status_code == 200
    await db.refresh(log)
    nr._record(log, {"status": "failed", "error": "timeout"})
    assert await nr._hold_or_skip(db, org_id, log, now_utc()) and log.status == "skipped"


async def test_erasing_the_new_customer_keeps_the_old_approval(client, tenant, db):
    a, b = await _pair(client, tenant)
    oid = await _job(client, tenant, a)
    org_id = await _org(db, oid)
    sig = dict(org_id=org_id, order_id=oid, decision="accept", signature_png="data:image/png;base64,iVBORw0KGgo=")
    old = DocumentSignature(**sig, signer_name="Ananya Iyer", revision=1)
    db.add(old)
    await db.commit()
    assert (await _set(client, tenant, oid, b)).status_code == 200
    new = DocumentSignature(**sig, signer_name="Rohan Mehta", revision=2)
    db.add(new)
    await db.commit()
    assert (await client.post(f"/api/compliance/gdpr/client/{b}/erase", headers=tenant)).status_code == 200
    await db.refresh(old)
    await db.refresh(new)
    assert (old.signer_name, new.signer_name) == ("Ananya Iyer", None)


async def test_adding_fills_in_the_jobs_tasks(client, tenant, db):
    oid = await _job(client, tenant)
    t = Task(org_id=await _org(db, oid), order_id=oid, title="Call back")
    db.add(t)
    await db.commit()
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    await db.refresh(t)
    assert t.client_id == ravi


async def test_quickbooks_gets_the_new_name(client, tenant, db, monkeypatch):
    from backend.core.jobs import job_runner
    from backend.models import IntegrationMapping
    sent = []
    monkeypatch.setattr(job_runner, "enqueue", lambda fn, *a, **k: sent.append((k.get("name"), *a)))
    oid = await _job(client, tenant)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    org_id = await _org(db, oid)
    db.add(IntegrationMapping(org_id=org_id, integration="qbo", entity_type="invoice", local_id=inv, remote_id="77"))
    await db.commit()
    ravi = await _person(client, tenant, "Ravi Kumar")
    assert (await _set(client, tenant, oid, ravi)).status_code == 200
    assert ("qbo-customer", org_id, [("contact", ravi), ("invoice", inv)]) in sent
