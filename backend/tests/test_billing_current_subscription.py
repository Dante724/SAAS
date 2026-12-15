"""Only the shop's current Stripe subscription changes its billing.

A shop can end up with a second subscription at Stripe (two checkouts opened at once). Its events
must not overwrite the current one's status, plan, ids or dates: a second subscription that later
goes incomplete, unpaid or cancelled used to make a paying shop read-only. A second *live*
subscription is recorded in the admin log (the customer may be paying twice); nothing is cancelled
or refunded at Stripe. A real re-subscription after a cancel, and a first subscription, still apply
whichever of their events arrives first.
"""
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from backend.models import AdminActionLog
from backend.services.dates import platform_today
from backend.tests.test_billing import _event, _org, _post, _set, _signup, stripe_cfg  # noqa: F401

pytestmark = pytest.mark.asyncio


def _ts(days):
    d = platform_today() + timedelta(days=days)
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).timestamp())


def _sub(sid, status="active", price="price_pm", org_id=None, end_days=30, **kw):
    return {"object": "subscription", "id": sid, "customer": "cus_c", "status": status,
            "current_period_end": _ts(end_days), "cancel_at_period_end": False,
            "metadata": {"org_id": org_id} if org_id else {},
            "items": {"data": [{"id": f"si_{sid}", "price": {"id": price}}]}, **kw}


def _invoice(sid, status="paid", end_days=60, org_id=None):
    # A subscription's invoice carries the subscription's metadata (org_id from Checkout).
    return {"object": "invoice", "id": f"in_{sid}_{time.time_ns()}", "customer": "cus_c", "subscription": sid,
            "status": status, "paid": status == "paid",
            "subscription_details": {"metadata": {"org_id": org_id} if org_id else {}},
            "lines": {"data": [{"type": "subscription", "period": {"start": _ts(0), "end": _ts(end_days)}}]}}


def _checkout(sid, org_id, plan="solo"):
    return {"object": "checkout.session", "mode": "subscription", "status": "complete",
            "payment_status": "paid", "client_reference_id": org_id, "customer": "cus_c",
            "subscription": sid, "metadata": {"org_id": org_id, "plan": plan, "period": "month"}}


async def _paying(client, db):
    """A shop paying Pro monthly on sub_A."""
    hdr, org_id = await _signup(client)
    await _set(db, org_id, sub_status="active", plan="pro", billing_period="month",
               stripe_customer_id="cus_c", stripe_subscription_id="sub_A",
               stripe_subscription_item_id="si_sub_A", stripe_price_id="price_pm",
               billing_period_end=platform_today() + timedelta(days=20),
               sub_end=platform_today() + timedelta(days=20))
    return hdr, org_id


def _snapshot(org):
    return (org.sub_status, org.plan, org.billing_period, org.stripe_subscription_id,
            org.stripe_subscription_item_id, org.stripe_price_id, org.billing_period_end, org.sub_end,
            org.past_due_since, org.cancel_at_period_end)


async def _second_sub_logs(db, org_id):
    db.expire_all()
    return (await db.execute(select(AdminActionLog).where(
        AdminActionLog.org_id == org_id, AdminActionLog.action == "stripe_second_subscription"))).scalars().all()


# ── A second subscription changes nothing ──────────────────────────────────────────────────────
@pytest.mark.parametrize("later", ["incomplete_expired", "unpaid", "canceled", "past_due", "deleted"])
async def test_a_second_subscription_going_bad_leaves_the_paying_shop_alone(client, db, stripe_cfg, later):
    hdr, org_id = await _paying(client, db)
    before = _snapshot(await _org(db, org_id))
    now = int(time.time())
    await _post(client, _event("customer.subscription.created",
                               _sub("sub_B", status="incomplete", price="price_sy", org_id=org_id), created=now))
    if later == "deleted":
        await _post(client, _event("customer.subscription.deleted",
                                   _sub("sub_B", status="canceled", org_id=org_id), created=now + 5))
    else:
        await _post(client, _event("customer.subscription.updated",
                                   _sub("sub_B", status=later, price="price_sy", org_id=org_id), created=now + 5))
    await _post(client, _event("invoice.payment_failed", _invoice("sub_B", status="open"), created=now + 6))
    assert _snapshot(await _org(db, org_id)) == before
    assert (await client.post("/api/clients", json={"name": "Still paying"}, headers=hdr)).status_code == 201


async def test_a_second_live_subscription_is_recorded_for_the_admin_once(client, db, stripe_cfg):
    _hdr, org_id = await _paying(client, db)
    before = _snapshot(await _org(db, org_id))
    now = int(time.time())
    await _post(client, _event("checkout.session.completed", _checkout("sub_B", org_id), created=now))
    await _post(client, _event("customer.subscription.created",
                               _sub("sub_B", price="price_sy", org_id=org_id), created=now))
    await _post(client, _event("invoice.paid", _invoice("sub_B", end_days=90), created=now + 1))
    await _post(client, _event("customer.subscription.updated",
                               _sub("sub_B", price="price_sy", org_id=org_id), created=now + 2))
    assert _snapshot(await _org(db, org_id)) == before          # plan, ids, status and sub_end kept
    logs = await _second_sub_logs(db, org_id)
    assert len(logs) == 1 and logs[0].target == "sub_B" and logs[0].admin_id is None
    assert logs[0].after["subscription"] == "sub_B" and logs[0].before["subscription"] == "sub_A"


async def test_a_non_live_second_subscription_is_not_reported(client, db, stripe_cfg):
    _hdr, org_id = await _paying(client, db)
    await _post(client, _event("customer.subscription.created",
                               _sub("sub_B", status="incomplete", org_id=org_id)))
    await _post(client, _event("customer.subscription.updated",
                               _sub("sub_B", status="incomplete_expired", org_id=org_id)))
    assert await _second_sub_logs(db, org_id) == []


async def test_the_current_subscription_still_updates_normally(client, db, stripe_cfg):
    _hdr, org_id = await _paying(client, db)
    now = int(time.time())
    # a second subscription's event dated later must not make the current one's events "stale"
    await _post(client, _event("customer.subscription.updated", _sub("sub_B", status="unpaid"), created=now + 50))
    await _post(client, _event("customer.subscription.updated",
                               _sub("sub_A", status="past_due", price="price_sm"), created=now))
    org = await _org(db, org_id)
    assert (org.sub_status, org.plan, org.stripe_subscription_id) == ("past_due", "shop", "sub_A")
    await _post(client, _event("invoice.payment_failed", _invoice("sub_A", status="open"), created=now + 1))
    await _post(client, _event("invoice.paid", _invoice("sub_A", end_days=50), created=now + 2))
    org = await _org(db, org_id)
    assert org.sub_end == platform_today() + timedelta(days=50)


async def test_events_in_the_same_second_from_two_subscriptions(client, db, stripe_cfg):
    _hdr, org_id = await _paying(client, db)
    now = int(time.time())
    await _post(client, _event("customer.subscription.updated", _sub("sub_A", status="active"), created=now))
    await _post(client, _event("customer.subscription.updated", _sub("sub_B", status="unpaid"), created=now))
    await _post(client, _event("customer.subscription.deleted", _sub("sub_B", status="canceled"), created=now))
    org = await _org(db, org_id)
    assert (org.sub_status, org.stripe_subscription_id) == ("active", "sub_A")


# ── A first subscription and a re-subscription still apply, in either order ────────────────────
@pytest.mark.parametrize("start", ["trial", "churned", "unpaid"])
@pytest.mark.parametrize("order", ["checkout_first", "subscription_first", "invoice_first"])
async def test_a_new_subscription_is_taken_up_whichever_event_comes_first(client, db, stripe_cfg, start, order):
    hdr, org_id = await _signup(client)
    if start != "trial":       # cancelled earlier, or Stripe gave up on the old one
        await _set(db, org_id, sub_status=start, plan="pro", stripe_customer_id="cus_c",
                   stripe_subscription_id="sub_old", stripe_subscription_item_id="si_sub_old",
                   sub_end=platform_today() - timedelta(days=40))
    now = int(time.time())
    events = {
        "checkout": _event("checkout.session.completed", _checkout("sub_new", org_id, plan="solo"), created=now),
        "subscription": _event("customer.subscription.created",
                               _sub("sub_new", price="price_om", org_id=org_id), created=now),
        "invoice": _event("invoice.paid", _invoice("sub_new", end_days=31, org_id=org_id), created=now),
    }
    first = order.split("_")[0]
    for name in [first] + [n for n in events if n != first]:
        assert (await _post(client, events[name])).status_code == 200
    # the old subscription's last events, arriving late, change nothing
    await _post(client, _event("customer.subscription.deleted", _sub("sub_old", status="canceled"), created=now + 1))
    await _post(client, _event("invoice.payment_failed", _invoice("sub_old", status="open"), created=now + 2))
    org = await _org(db, org_id)
    assert (org.sub_status, org.plan, org.stripe_subscription_id, org.stripe_subscription_item_id) == \
        ("active", "solo", "sub_new", "si_sub_new")
    assert org.sub_end == platform_today() + timedelta(days=31)
    assert await _second_sub_logs(db, org_id) == []
    assert (await client.post("/api/clients", json={"name": "Back"}, headers=hdr)).status_code == 201


async def test_a_new_subscription_is_not_held_back_by_the_old_ones_clock(client, db, stripe_cfg):
    """Re-subscribing from unpaid: the old subscription's last event can be dated after the new
    one's first events (Stripe doesn't promise order); the new subscription is still taken up."""
    hdr, org_id = await _signup(client)
    await _set(db, org_id, sub_status="unpaid", plan="pro", stripe_customer_id="cus_c",
               stripe_subscription_id="sub_old", stripe_subscription_item_id="si_sub_old")
    now = int(time.time())
    await _post(client, _event("customer.subscription.updated", _sub("sub_old", status="unpaid"), created=now + 30))
    await _post(client, _event("customer.subscription.created",
                               _sub("sub_new", price="price_om", org_id=org_id), created=now))
    org = await _org(db, org_id)
    assert (org.sub_status, org.stripe_subscription_id, org.plan) == ("active", "sub_new", "solo")
    # the old one's later events are now another subscription's
    await _post(client, _event("customer.subscription.deleted", _sub("sub_old", status="canceled"), created=now + 60))
    assert (await _org(db, org_id)).sub_status == "active"
    assert (await client.post("/api/clients", json={"name": "Paid"}, headers=hdr)).status_code == 201


# ── A new checkout closes the shop's earlier open checkout pages ────────────

def _open_pages(monkeypatch, pages, fail_expire=()):
    """A fake Stripe listing `pages` of open checkout sessions; records every call."""
    from fastapi import HTTPException

    from backend.services import billing
    calls = []

    async def fake(method, path, data=None):
        calls.append((method, path))
        if method == "GET" and path.startswith("/checkout/sessions?"):
            after = path.split("starting_after=")[1] if "starting_after=" in path else None
            i = 0 if after is None else next(n for n, p in enumerate(pages) if p[-1]["id"] == after) + 1
            return {"data": pages[i], "has_more": i + 1 < len(pages)}
        if path.endswith("/expire"):
            if path.split("/")[2] in fail_expire:
                raise HTTPException(502, "x")
            return {"status": "expired"}
        if path == "/checkout/sessions":
            return {"id": "cs_new", "url": "https://checkout.stripe.test/cs_new"}
        raise AssertionError(path)
    monkeypatch.setattr(billing, "_stripe", fake)
    return calls


@pytest.mark.asyncio
async def test_new_checkout_expires_this_shops_open_pages(client, db, stripe_cfg, monkeypatch):
    hdr, org_id = await _signup(client)
    page = lambda sid, org, mode="subscription": {"id": sid, "client_reference_id": org, "mode": mode}  # noqa: E731
    calls = _open_pages(monkeypatch, [
        [page("cs_a", org_id), page("cs_other", "another-shop"), page("cs_pay", org_id, "payment")],
        [page("cs_b", org_id)]], fail_expire={"cs_b"})
    r = await client.post("/api/billing/checkout", json={"plan": "shop", "period": "month"}, headers=hdr)
    assert r.status_code == 200 and r.json()["url"].endswith("cs_new")
    expired = [p for m, p in calls if p.endswith("/expire")]
    assert expired == ["/checkout/sessions/cs_a/expire", "/checkout/sessions/cs_b/expire"]
    lists = [p for m, p in calls if m == "GET"]
    assert len(lists) == 2 and "starting_after=cs_pay" in lists[1] and "customer=" not in lists[0]
    assert calls[-1] == ("POST", "/checkout/sessions")      # the new page is made last


@pytest.mark.asyncio
async def test_checkout_lists_by_customer_when_the_shop_has_one(client, db, stripe_cfg, monkeypatch):
    hdr, org_id = await _signup(client)
    await _set(db, org_id, stripe_customer_id="cus_9")
    calls = _open_pages(monkeypatch, [[]])
    assert (await client.post("/api/billing/checkout", json={"plan": "pro"}, headers=hdr)).status_code == 200
    assert "customer=cus_9" in calls[0][1] and "status=open" in calls[0][1]


@pytest.mark.asyncio
async def test_checkout_with_a_live_subscription_touches_nothing(client, db, stripe_cfg, monkeypatch):
    hdr, org_id = await _signup(client)
    await _set(db, org_id, sub_status="past_due", stripe_subscription_id="sub_1")
    calls = _open_pages(monkeypatch, [[]])
    assert (await client.post("/api/billing/checkout", json={"plan": "pro"}, headers=hdr)).status_code == 409
    assert calls == []
