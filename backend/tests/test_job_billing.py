"""The job's Billing tab: a payout with its reason, a prepayment's card fee and comment, and the
older job endpoints following the same rights as the job's Activity."""
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from backend.models import Transaction
from backend.tests.test_job_activity import PHONE, _activity, _busy_job, _customer_says
from backend.tests.test_job_activity import _job as _activity_job
from backend.tests.test_job_activity import _order as _row
from backend.tests.test_p1_money_audit import _acct, _balance, _client, _job, _staff

pytestmark = pytest.mark.asyncio


async def _card(client, h, pct=2.0):
    r = await client.post("/api/cash/accounts", json={"name": "Card", "payment_option": "card", "fee_pct": pct}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _prepay(client, h, oid, acc, amount, method="cash", **more):
    r = await client.post(f"/api/cash/orders/{oid}/prepay", headers=h,
                          json={"amount": amount, "account_id": acc, "method": method, **more})
    assert r.status_code == 201, r.text
    return r.json()


async def _ctx(client, h, oid):
    r = await client.get(f"/api/cash/orders/{oid}/payment-context", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _fees(db, acc):
    db.expire_all()
    return float((await db.execute(select(func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.account_id == acc, Transaction.txn_type == "fee", Transaction.status != "deleted"))).scalar_one())


async def _money(client, h, oid):
    r = await client.get(f"/api/cash/orders/{oid}/invoices", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["payments"]


# ── the card service's cut ──────────────────────────────────────────────────────────────────────

async def test_a_prepayment_costs_the_same_fee_as_a_payment(client, tenant, db):
    card = await _card(client, tenant)
    first, second = await _job(client, tenant, price=100), await _job(client, tenant, price=100)
    r = await client.post(f"/api/cash/orders/{first}/pay", headers=tenant,
                          json={"amount": 100, "account_id": card, "method": "card"})
    assert r.status_code == 200 and r.json()["fee"] == 2, r.text
    assert (await _prepay(client, tenant, second, card, 100, "card"))["fee"] == 2
    assert await _fees(db, card) == -4 and await _balance(db, card) == 196
    till = await _acct(client, tenant, "Till")
    assert (await _prepay(client, tenant, await _job(client, tenant), till, 50))["fee"] == 0
    assert await _balance(db, till) == 50


async def test_a_prepayment_on_a_new_job_costs_the_fee_too(client, tenant, db):
    card = await _card(client, tenant)
    r = await client.post("/api/orders", headers=tenant, json={
        "complaint": "x", "prepayment": {"amount": 50, "account_id": card, "method": "card"}})
    assert r.status_code == 201, r.text
    assert await _fees(db, card) == -1 and await _balance(db, card) == 49


@pytest.mark.parametrize("kind", ["pay", "prepay"])
async def test_money_back_leaves_the_fee_with_the_card_service(client, tenant, db, kind):
    """A payout, deleting that payout and deleting the job treat both kinds of payment alike."""
    card = await _card(client, tenant)
    oid = await _job(client, tenant, price=200)
    r = await client.post(f"/api/cash/orders/{oid}/{kind}", headers=tenant,
                          json={"amount": 100, "account_id": card, "method": "card"})
    assert r.status_code in (200, 201), r.text
    r = await client.post("/api/returns/refunds", headers=tenant,
                          json={"order_id": oid, "amount": 40, "account_id": card, "reason": "Changed their mind"})
    assert r.status_code == 201, r.text
    assert await _fees(db, card) == -2 and await _balance(db, card) == 58
    r = await client.delete(f"/api/returns/refunds/{r.json()['id']}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _fees(db, card) == -2 and await _balance(db, card) == 98
    r = await client.delete(f"/api/orders/{oid}?reason=duplicate", headers=tenant)
    assert r.status_code == 200 and r.json()["refunded"] == 100, r.text
    assert await _fees(db, card) == -2 and await _balance(db, card) == -2


# ── payouts ─────────────────────────────────────────────────────────────────────────────────────

async def test_a_payout_keeps_its_reason_on_the_job(client, tenant, db):
    till = await _acct(client, tenant, "Front desk till")
    oid = await _job(client, tenant, price=7920)
    await _prepay(client, tenant, oid, till, 2000, comment="Holding the part")
    ctx = await _ctx(client, tenant, oid)
    assert ctx["payout_max"] == 2000 and ctx["payout_keeps_total"] == 2000

    body = {"order_id": oid, "account_id": till, "reason": "Changed their mind on part of the work"}
    r = await client.post("/api/returns/refunds", json={**body, "amount": 2000.01}, headers=tenant)
    assert r.status_code == 400, r.text                   # never more than was paid
    r = await client.post("/api/returns/refunds", json={**body, "amount": 500}, headers=tenant)
    assert r.status_code == 201, r.text

    ctx = await _ctx(client, tenant, oid)
    assert (ctx["order_total"], ctx["already_paid"], ctx["remaining"], ctx["payout_max"]) == (7920, 1500, 6420, 1500)
    out, came_in = await _money(client, tenant, oid)
    assert (out["kind"], out["amount"], out["comment"]) == ("refund", 500, body["reason"])
    assert out["account"] == "Front desk till" and out["method"] == "cash" and out["by"] == "Admin"
    assert (came_in["kind"], came_in["comment"], came_in["by"]) == ("prepayment", "Holding the part", "Admin")

    items = (await _activity(client, tenant, oid))["items"]
    entry = next(e for e in items if e["kind"] == "refund")
    assert (entry["amount"], entry["text"], entry["who"]) == (500, body["reason"], "Admin")
    assert next(e for e in items if e["kind"] == "payment")["text"] == "Holding the part"


async def test_paying_back_a_normal_payment_says_the_total_goes_down(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"amount": 100, "account_id": till, "method": "cash"},
                          headers=tenant)
    assert r.status_code == 200, r.text
    ctx = await _ctx(client, tenant, oid)
    assert ctx["payout_max"] == 100 and ctx["payout_keeps_total"] == 0
    r = await client.post("/api/returns/refunds", headers=tenant,
                          json={"order_id": oid, "account_id": till, "amount": 30, "reason": "Goodwill"})
    assert r.status_code == 201, r.text
    ctx = await _ctx(client, tenant, oid)
    assert (ctx["order_total"], ctx["remaining"], ctx["payout_max"]) == (70, 0, 70)


async def test_the_deposit_refund_endpoint_keeps_a_reason_too(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    await _prepay(client, tenant, oid, till, 40)
    r = await client.post(f"/api/cash/orders/{oid}/refund", headers=tenant,
                          json={"amount": 10, "account_id": till, "comment": "Paying by card instead"})
    assert r.status_code == 201, r.text
    assert (await _money(client, tenant, oid))[0]["comment"] == "Paying by card instead"


async def test_payout_figures_need_the_refund_right(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant)
    await _prepay(client, tenant, oid, till, 40)
    cashier = await _staff(client, tenant, deny=("can_create_returns",))
    assert "payout_max" not in await _ctx(client, cashier, oid)
    # someone who may give money back but not take it can open the window
    payer = await _staff(client, tenant, deny=("can_take_payments", "can_view_finance"))
    assert (await _ctx(client, payer, oid))["payout_max"] == 40
    neither = await _staff(client, tenant, deny=("can_take_payments", "can_view_finance", "can_create_returns"))
    assert (await client.get(f"/api/cash/orders/{oid}/payment-context", headers=neither)).status_code == 403


# ── the older job endpoints follow the Activity's rights ─────────────────────────────────────────

async def _older(client, h, oid):
    feed = await client.get(f"/api/feed/order/{oid}", headers=h)
    thread = await client.get(f"/api/orders/{oid}/thread", headers=h)
    job = await client.get(f"/api/orders/{oid}", headers=h)
    assert (feed.status_code, thread.status_code, job.status_code) == (200, 200, 200)
    return feed.json()["items"], thread.json()["items"], job.json()


async def test_older_endpoints_are_unchanged_with_every_right(client, tenant, db):
    oid = await _busy_job(client, tenant, db)
    feed, thread, job = await _older(client, tenant, oid)
    texts = [i["body"] for i in feed]
    assert "Yes, please go ahead." in texts and "Payment 2000.00 via cash to Till" in texts
    assert "Amount changed: 5,000 → 7,000" in texts
    assert [m["body"] for m in thread] == ["Your MacBook needs a new keyboard. Total ₹7,000.", "Yes, please go ahead."]
    assert any(c["visible_to_client"] for c in job["comments"])
    assert (await _row(db, oid)).client_msg_unread == 0


async def test_without_customer_chats_the_older_endpoints_leave_messages_out(client, tenant, db):
    oid = await _busy_job(client, tenant, db)
    tech = await _staff(client, tenant, deny=("can_view_chats",))
    feed, thread, job = await _older(client, tech, oid)
    assert thread == []
    said = " ".join([i["body"] or "" for i in feed] + [c["body"] for c in job["comments"]])
    assert "go ahead" not in said and "new keyboard" not in said
    assert "Charger is in the drawer." in said                     # the team's own notes stay
    assert job["client_msg_unread"] == 0
    assert (await _row(db, oid)).client_msg_unread == 1             # still waiting for someone who can read it


async def test_without_prices_or_contacts_the_older_endpoints_hide_them(client, tenant, db):
    oid = await _busy_job(client, tenant, db)
    await _customer_says(db, oid, f"Call me on {PHONE}")
    tech = await _staff(client, tenant, deny=("can_view_item_prices", "can_view_client_info", "can_view_invoices_tab"))
    feed, thread, job = await _older(client, tech, oid)
    said = " ".join([i["body"] or "" for i in feed] + [m["body"] for m in thread] + [c["body"] for c in job["comments"]])
    assert "7,000" not in said and "2000" not in said and "9777888999" not in said
    assert "Your MacBook needs a new keyboard." in said and "Call me on" in said
    assert not any((i["body"] or "").startswith(("Payment ", "Amount changed")) for i in feed)


async def test_a_photo_stays_in_the_older_timeline(client, tenant, db):
    oid = await _busy_job(client, tenant, db)
    tech = await _staff(client, tenant, deny=("can_view_chats", "can_view_item_prices"))
    feed, _thread, _job_ = await _older(client, tech, oid)
    assert [i["media_url"] for i in feed if i["item_type"] == "photo"][0].startswith("/api/media/")


async def test_a_job_without_a_customer_still_opens_for_a_limited_role(client, tenant):
    oid = await _activity_job(client, tenant, customer=False)
    tech = await _staff(client, tenant, deny=("can_view_chats", "can_view_item_prices", "can_view_client_info"))
    feed, thread, _ = await _older(client, tech, oid)
    assert thread == [] and any(i["body"] == "Work order created" for i in feed)


async def test_the_job_says_what_is_paid_and_which_lines_are_invoiced(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    await _prepay(client, tenant, oid, till, 40)
    job = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert (job["job_paid"], job["job_due"]) == (40, 60)
    url, line = f"/api/cash/orders/{oid}/invoices", job["lines"][0]["id"]
    before = (await client.get(url, headers=tenant)).json()
    assert (before["whole"], before["billed_lines"]) == (None, {})
    made = (await client.post(url, json={"line_ids": [line]}, headers=tenant)).json()
    after = (await client.get(url, headers=tenant)).json()
    assert (after["whole"], after["billed_lines"]) == (None, {line: made["invoice_number"]})

    other = await _job(client, tenant, price=100)
    r = await client.post("/api/finance/invoices", json={"order_id": other}, headers=tenant)
    assert r.status_code == 201, r.text
    got = (await client.get(f"/api/cash/orders/{other}/invoices", headers=tenant)).json()
    assert (got["whole"], got["billed_lines"]) == (r.json()["invoice_number"], {})


async def test_a_prepayment_split_over_an_invoice_is_still_one_payment(client, tenant):
    """Billing part of a job puts only part of the prepayment on that invoice. Staff took one payment."""
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    r = await client.post(f"/api/orders/{oid}/lines", headers=tenant,
                          json={"kind": "custom", "description": "Clean", "qty": 1, "unit_price": 50})
    assert r.status_code in (200, 201), r.text
    await _prepay(client, tenant, oid, till, 80, comment="First part")
    line = next(row for row in (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["lines"] if row["total"] == 50)
    r = await client.post(f"/api/cash/orders/{oid}/invoices", json={"line_ids": [line["id"]]}, headers=tenant)
    assert r.status_code == 201, r.text
    assert [(p["kind"], p["amount"], p["comment"]) for p in await _money(client, tenant, oid)] == [("prepayment", 80, "First part")]
    acts = (await client.get(f"/api/orders/{oid}/activity?only=payments", headers=tenant)).json()["items"]
    assert [a["amount"] for a in acts] == [80]


async def test_what_a_job_holds_for_its_customer_is_less_after_a_payout(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    await _prepay(client, tenant, oid, till, 80)
    job = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert (job["client_held_here"], job["job_paid"]) == (80, 80)
    r = await client.post("/api/returns/refunds", headers=tenant,
                          json={"account_id": till, "amount": 30, "order_id": oid, "reason": "Too much taken"})
    assert r.status_code == 201, r.text
    job = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert (job["client_held_here"], job["job_paid"], job["client"]["balance"]) == (50, 50, -50)
    assert (await client.delete(f"/api/returns/refunds/{r.json()['id']}?reason=mistake", headers=tenant)).status_code == 200
    job = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert (job["client_held_here"], job["job_paid"]) == (80, 80)


async def test_a_payout_needs_a_reason(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    await _prepay(client, tenant, oid, till, 80)
    for reason in ({}, {"reason": None}, {"reason": "   "}):
        r = await client.post("/api/returns/refunds", headers=tenant,
                              json={"account_id": till, "amount": 30, "order_id": oid, **reason})
        assert r.status_code == 400 and "Say why" in r.json()["detail"], r.text
    assert [p["kind"] for p in await _money(client, tenant, oid)] == ["prepayment"]


async def test_a_job_tells_what_its_customer_owes_or_prepaid_only_with_view_prices(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid = await _job(client, tenant, price=100)
    await _prepay(client, tenant, oid, till, 80)
    desk = await _staff(client, tenant, deny=("can_view_item_prices",))
    for who, sees in ((tenant, True), (desk, False)):
        job = (await client.get(f"/api/orders/{oid}", headers=who)).json()
        row = next(o for o in (await client.get("/api/orders", headers=who)).json()["items"] if o["id"] == oid)
        for got in (job, row):
            assert got["client"]["balance"] == (-80 if sees else None)
            assert got["prepayment_total"] == (80 if sees else None)
            assert got["client"]["name"]
        assert ("client_held_here" in job, "client_credit_free" in job) == (sees, sees)
    made = await client.post("/api/orders", headers=desk, json={"client_id": job["client"]["id"], "complaint": "Screen"})
    assert made.status_code == 201, made.text
    assert (made.json()["client"]["balance"], made.json()["prepayment_total"]) == (None, None)


async def _two_invoices(client, h):
    """A job of 200 with its two lines on an invoice each."""
    oid = await _job(client, h, price=100)
    r = await client.post(f"/api/orders/{oid}/lines", headers=h,
                          json={"kind": "custom", "description": "Clean", "qty": 1, "unit_price": 100})
    assert r.status_code in (200, 201), r.text
    ids = []
    for line in (await client.get(f"/api/orders/{oid}", headers=h)).json()["lines"]:
        r = await client.post(f"/api/cash/orders/{oid}/invoices", json={"line_ids": [line["id"]]}, headers=h)
        assert r.status_code == 201, r.text
        ids.append(r.json()["invoice_id"])
    return oid, ids


async def _listed(client, h, oid):
    """The amounts on the Billing tab and in Activity: always the same list."""
    acts = (await client.get(f"/api/orders/{oid}/activity?only=payments", headers=h)).json()["items"]
    amounts = sorted(p["amount"] for p in await _money(client, h, oid))
    assert sorted(a["amount"] for a in acts) == amounts
    return amounts


@pytest.mark.parametrize("ref", [None, "cheque 12"])
async def test_two_payments_dated_the_same_day_stay_two(client, tenant, ref):
    """Backdated payments all carry the same time of day, so they can match in everything."""
    till = await _acct(client, tenant, "Till")
    oid, invoices = await _two_invoices(client, tenant)
    day = (date.today() - timedelta(days=3)).isoformat()
    for inv, amount in zip(invoices, (60, 25), strict=True):
        r = await client.post(f"/api/finance/invoices/{inv}/pay", headers=tenant, json={
            "amount": amount, "method": "cash", "account_id": till, "paid_at": day, "reference": ref})
        assert r.status_code < 300, r.text
    assert await _listed(client, tenant, oid) == [25, 60]


async def test_one_payment_over_two_invoices_is_listed_once(client, tenant):
    till = await _acct(client, tenant, "Till")
    oid, _ = await _two_invoices(client, tenant)
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant,
                          json={"amount": 150, "account_id": till, "method": "cash"})
    assert r.status_code == 200, r.text
    assert await _listed(client, tenant, oid) == [150]
    r = await client.post(f"/api/cash/orders/{oid}/pay", headers=tenant,
                          json={"amount": 50, "account_id": till, "method": "cash"})
    assert r.status_code == 200, r.text
    assert await _listed(client, tenant, oid) == [50, 150]
    r = await client.post("/api/returns/refunds", headers=tenant, json={
        "order_id": oid, "account_id": till, "amount": 120, "reason": "Changed their mind"})
    assert r.status_code == 201, r.text
    assert await _listed(client, tenant, oid) == [50, 120, 150]      # one payout off both invoices


async def _gift(client, h, cid, oid, value):
    code = (await client.post("/api/giftcards", json={"value": value, "client_id": cid}, headers=h)).json()["code"]
    r = await client.post(f"/api/orders/{oid}/redeem-giftcard", json={"code": code}, headers=h)
    assert r.status_code < 300, r.text
    return code


@pytest.mark.parametrize("option", ["cash", "card"])
async def test_a_payout_never_offers_what_a_gift_card_paid(client, tenant, option):
    """That part goes back to the card, so the window offers exactly what the server pays out."""
    acc = await (_acct(client, tenant, "Till") if option == "cash" else _card(client, tenant, 0))
    cid = await _client(client, tenant)
    oid = await _job(client, tenant, cid, price=100)
    await _gift(client, tenant, cid, oid, 30)
    ctx = await _ctx(client, tenant, oid)
    assert (ctx["already_paid"], ctx["payout_max"], ctx["payout_keeps_total"]) == (30, 0, 0)
    await _prepay(client, tenant, oid, acc, 50, option)
    ctx = await _ctx(client, tenant, oid)
    assert ctx["payout_max"] == 50

    async def pay_out(amount):
        return await client.post("/api/returns/refunds", headers=tenant, json={
            "order_id": oid, "account_id": acc, "amount": amount, "reason": "Changed their mind"})
    assert (await pay_out(ctx["payout_max"] + 1)).status_code == 409
    assert (await pay_out(ctx["payout_max"])).status_code == 201
    assert (await _ctx(client, tenant, oid))["payout_max"] == 0


async def test_an_estimate_takes_no_prepayment(client, tenant):
    till = await _acct(client, tenant, "Till")
    r = await client.post("/api/orders", headers=tenant, json={"complaint": "x", "is_estimate": True})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/cash/orders/{r.json()['id']}/prepay", headers=tenant,
                          json={"amount": 20, "account_id": till})
    assert r.status_code == 422 and "deposit" in r.json()["detail"], r.text


async def test_money_back_is_said_once_and_only_to_those_who_see_payments(client, tenant):
    """A deposit handed back, an overpayment handed back and money returned to a gift card."""
    till = await _acct(client, tenant, "Till")
    cid = await _client(client, tenant)
    oid = await _job(client, tenant, cid, price=100)
    code = await _gift(client, tenant, cid, oid, 30)
    await _prepay(client, tenant, oid, till, 90)

    async def back(amount):
        r = await client.post(f"/api/cash/orders/{oid}/refund", headers=tenant,
                              json={"amount": amount, "account_id": till, "comment": "Asked for it"})
        assert r.status_code == 201, r.text
    await back(20)      # the overpayment
    await back(10)      # part of the deposit
    r = await client.post(f"/api/orders/{oid}/giftcard-refund", headers=tenant, json={"code": code, "amount": 5})
    assert r.status_code < 300, r.text
    items = (await _activity(client, tenant, oid))["items"]
    assert sorted(e["amount"] for e in items if e["kind"] == "refund") == [5, 10, 20]
    said = [e["text"] for e in items if e["kind"] != "refund" and e["text"]]
    assert not [t for t in said if "refund" in t.lower() or "given back" in t]
    staff = await _staff(client, tenant, deny=("can_view_invoices_tab", "can_view_finance"))
    seen = (await _activity(client, staff, oid))["items"]
    assert not [e for e in seen if e["kind"] in ("payment", "refund") or "refund" in (e["text"] or "").lower()
                or "given back" in (e["text"] or "")]
