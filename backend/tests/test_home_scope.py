"""Home, its "needs you" list and the morning brief cover what the reader may see: their branches,
their own jobs, their cashboxes and their rights, whoever opened Home just before them."""
import json
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import Account, DocumentSignature, Employee, NotificationLog, Order, Organisation
from backend.services import sense, sense_agents
from backend.tests.home_shop import NOW, Shop, freeze

MONEY = {"can_view_finance": True, "can_view_balance": True, "can_view_reports": True, "can_view_invoices": True}


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    from backend.routers import reports
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 30)      # the cache is part of what is tested
    reports._dash_cache.clear()
    yield await Shop(client, db, tenant).open()
    reports._dash_cache.clear()


def only(*ids) -> dict:
    return {"location_scope": "selected", "location_ids": json.dumps(ids)}


async def test_cached_balances_never_cross_to_a_role_with_other_cashboxes(shop):
    small = await shop.add(Account(org_id=shop.org_id, name="Till", payment_option="cash", balance=10))
    await shop.add(Account(org_id=shop.org_id, name="Safe", payment_option="cash", balance=9000))
    one, _ = await shop.person(permissions=MONEY, account_ids=[small])
    assert (await shop.home())["kpis"]["total_money"] == 9010          # fills the cache
    assert (await shop.home(one))["kpis"]["total_money"] == 10
    assert (await shop.home())["kpis"]["total_money"] == 9010          # and not the other way round either


async def test_a_role_with_two_branches_sees_those_two_added_up(shop):
    b, c = await shop.branch("B"), await shop.branch("C")
    for at, price in ((shop.main, 1000), (b, 100), (c, 20)):
        o = await shop.finished(at=at, price=price)
        await shop.pay(price, order_id=o)
        await shop.job(at=at, due_at=NOW - timedelta(days=3))
        await shop.invoice(order_id=o, total=price)
    H, _ = await shop.person(permissions=MONEY, **only(b, c))
    got = await shop.home(H)
    assert got["covers"] == "branches"
    assert got["jobs"]["open"] == 2 and got["jobs"]["overdue"] == 2
    assert got["today"]["revenue"] == 120 and got["today"]["paid"] == 120
    feed = await shop.feed(H)
    assert feed["overdue"]["count"] == 2 and feed["unpaid"]["count"] == 2
    one = await shop.home(H, f"?location_id={b}")
    assert one["covers"] == "branch" and one["today"]["paid"] == 100
    await shop.get(f"/api/reports/company-dashboard?location_id={shop.main}", H, 403)
    await shop.get(f"/api/reports/home-feed?location_id={shop.main}", H, 403)
    none, _ = await shop.person(permissions=MONEY, **only())
    await shop.get("/api/reports/company-dashboard", none, 403)


async def test_contact_balances_are_not_sent_to_a_branch_role(shop):
    H, _ = await shop.person(permissions=MONEY, **only(shop.main))
    kpis = (await shop.home(H))["kpis"]
    assert kpis["ar"] is None and kpis["ap"] is None
    assert (await shop.home())["kpis"]["ar"] is not None


async def test_an_own_jobs_role_counts_its_own_jobs_and_gets_no_shop_money(shop):
    H, me = await shop.person(permissions=MONEY, order_scope="own")
    await shop.job(assigned_to_id=me, due_at=NOW - timedelta(days=1))
    theirs = await shop.job(due_at=NOW - timedelta(days=1))
    await shop.invoice(order_id=theirs)
    await shop.home()                                                 # the owner's copy is cached first
    got = await shop.home(H)
    assert got["covers"] == "own" and got["jobs"]["open"] == 1
    assert [w["employee_id"] for w in got["workload"]] == [me]
    assert got["today"]["revenue"] is None and got["kpis"]["receivables"] is None
    feed = await shop.feed(H)
    assert feed["overdue"]["count"] == 1 and "unpaid" not in feed


async def test_messages_need_the_chat_right(shop):
    await shop.job(client_msg_unread=4)
    assert (await shop.feed())["messages"]["count"] == 1              # jobs, not messages
    no, _ = await shop.person(permissions={"can_view_chats": False})
    assert "messages" not in await shop.feed(no)
    await shop.get("/api/orders?quick=messages", no, 403)


async def test_needs_you_follows_the_branch_picker(shop):
    b = await shop.branch("B")
    late = await shop.job(priority=1, due_at=NOW - timedelta(days=2), client_msg_unread=1)
    await shop.invoice(order_id=late)
    assert {"overdue", "urgent", "messages", "unpaid"} <= set(await shop.feed(q=f"?location_id={shop.main}"))
    assert not {"overdue", "urgent", "messages", "unpaid"} & set(await shop.feed(q=f"?location_id={b}"))


async def test_ready_for_pickup_leaves_out_estimates_deleted_jobs_and_hidden_statuses(shop):
    await shop.job(status="ready")
    await shop.job(status="ready", archived=True)
    await shop.job(status="est_sent", is_estimate=True)
    assert (await shop.feed())["ready"]["count"] == 1
    hid, _ = await shop.person(permissions={}, hidden_status_keys=["ready"])
    assert "ready" not in await shop.feed(hid)


async def test_today_is_the_branchs_day(shop):
    """19:00 UTC on 10 June is already 11 June on a branch in Auckland."""
    nz = await shop.branch("Auckland", "Pacific/Auckland")
    await shop.job(at=nz, created_at=NOW - timedelta(hours=8))         # 10 June 23:00 there: yesterday
    await shop.job(at=nz, created_at=NOW - timedelta(hours=6))         # 11 June 01:00 there: today
    assert (await shop.home(q=f"?location_id={nz}"))["today"]["work_orders"] == 1
    rep = await shop.get(f"/api/reports/run/wo_created?date_from=2026-06-11&date_to=2026-06-11&location_id={nz}")
    assert rep["row_count"] == 1


# ── the morning brief ─────────────────────────────────────────────────────────
async def _reader(shop, *ids):
    r = await shop.client.put("/api/sense/settings", headers=shop.owner, json={
        "brief": {"recipients": list(ids), "hour": 0, "email": True}})
    assert r.status_code == 200, r.text


async def test_the_brief_covers_the_readers_branches(shop):
    b = await shop.branch("B")
    yesterday = NOW - timedelta(days=1)
    for at, price in ((shop.main, 1000), (b, 100)):
        o = await shop.finished(yesterday, at=at, price=price)
        await shop.pay(price, order_id=o, when=yesterday)
        await shop.invoice(order_id=o, total=price)
    H, me = await shop.person(permissions=MONEY, **only(b))
    await _reader(shop, me)
    got = await shop.get("/api/sense/brief", H)
    assert got["yesterday"] == {"jobs_closed": 1, "paid": 100}
    owed = next(a for a in got["attention"] if a["key"] == "overdue_invoices")
    assert owed["count"] == 1 and owed["amount"] == 100
    await shop.get(f"/api/sense/brief?location_id={shop.main}", H, 403)


async def test_the_brief_of_an_own_jobs_reader_holds_no_shop_money(shop):
    yesterday = NOW - timedelta(days=1)
    await shop.pay(70, order_id=await shop.finished(yesterday, price=70), when=yesterday)
    H, me = await shop.person(permissions=MONEY, order_scope="own")
    await _reader(shop, me)
    got = await shop.get("/api/sense/brief", H)
    assert got["yesterday"] == {"jobs_closed": 0}


async def test_emailed_briefs_follow_each_reader(shop, monkeypatch):
    sent = {}

    async def email(db, org_id, *, recipient, subject, body):
        sent[recipient] = (subject, body)
    monkeypatch.setattr(sense, "_send_email", email)
    b = await shop.branch("B")
    yesterday = NOW - timedelta(days=1)
    await shop.pay(1000, order_id=await shop.finished(yesterday, price=1000), when=yesterday)
    await shop.pay(33, order_id=await shop.finished(yesterday, at=b, price=33), when=yesterday)
    _, one = await shop.person(permissions=MONEY, **only(b))
    _, own = await shop.person(permissions=MONEY, order_scope="own")
    await _reader(shop, one, own)
    assert await sense.send_briefs(shop.db, shop.org_id, now=NOW) == 1
    mails = {e.id: sent[e.email] for e in (await shop.db.execute(select(Employee).where(
        Employee.org_id == shop.org_id))).scalars() if e.email in sent}
    assert len(mails) == 3
    assert "33" in mails[one][1] and "1,0" not in mails[one][1]
    assert "0 jobs closed." in mails[own][1]
    assert "1,033" in mails[shop.owner_id][1]
    assert all("—" not in subject + body for subject, body in mails.values())


async def test_brief_yesterday_matches_homes_rules(shop):
    """Dropped jobs aren't finished work, and a counter sale is money in."""
    from backend.models import Sale
    yesterday = NOW - timedelta(days=1)
    await shop.finished(yesterday)
    await shop.finished(yesterday, status="dropped")
    await shop.add(Sale(org_id=shop.org_id, location_id=shop.main, sale_number="S-1", seller_id=shop.owner_id,
                        total=30, paid=True, created_at=yesterday))
    b = await sense.build_brief(shop.db, shop.org_id, show_money=True, now=NOW)
    assert b["yesterday"] == {"jobs_closed": 1, "paid": 30}


async def test_brief_due_today_is_on_the_shop_clock(shop):
    await shop.job(due_at=NOW.replace(hour=20))                        # 20:00 tonight, shop time
    await shop.job(due_at=(NOW + timedelta(days=1)).replace(hour=3))   # 03:00 tomorrow
    b = await sense.build_brief(shop.db, shop.org_id, show_money=True, now=NOW)
    assert b["today"]["due"] == 1
    assert (await shop.home())["jobs"]["due_today"] == 1


async def test_brief_says_what_it_checked(shop):
    got = await shop.get("/api/sense/brief?watchdog=false")
    assert got["checked_at"] == "2026-06-10T19:00:00Z" and got["checks_run"] >= 4 and got["attention"] == []
    more = await shop.get("/api/sense/brief")
    assert more["checks_run"] == got["checks_run"] + 1                 # the owner's Watchdog line


async def test_watchdog_says_when_and_what_it_checked(shop):
    got = await shop.get("/api/sense/watchdog")
    assert got["checked_at"] == "2026-06-10T19:00:00Z" and got["checks_run"] == len(got["checks"]) == 4
    assert {c["key"]: c["looked_at"] for c in got["checks"]} == {
        "big_discounts": 0, "refunds": 0, "voids": 0, "cash_short": 0}


async def test_watchdog_dates_are_shop_days_and_titles_plain(shop):
    from backend.models import Refund
    till = await shop.add(Account(org_id=shop.org_id, name="Till", payment_option="cash", balance=0))
    _, ana = await shop.person(name="Ana")
    when = NOW.replace(day=9, hour=5)                                   # 8 June, 22:00 in the shop
    job = await shop.job()
    await shop.add(*[Refund(org_id=shop.org_id, order_id=job, account_id=till, amount=20, created_by_id=ana,
                            created_at=when) for _ in range(3)])
    got = await sense.watchdog(shop.db, shop.org_id, now=NOW)
    flag = got["flags"][0]
    assert flag["title"] == "Unusual number of refunds: Ana"
    assert {e["date"] for e in flag["evidence"]} == {"2026-06-08"} and flag["evidence"][0]["order_id"] == job
    assert next(c for c in got["checks"] if c["key"] == "refunds") == {
        "key": "refunds", "label": "Refunds", "looked_at": 3, "flagged": 1}


async def test_scorecard_matches_the_technician_report(shop):
    _, ana = await shop.person(name="Ana")
    await shop.finished(price=100, assigned_to_id=ana)
    await shop.finished(price=900, assigned_to_id=ana, status="dropped")
    card = next(r for r in (await shop.get("/api/sense/watchdog"))["scorecard"] if r["employee_id"] == ana)
    rep = next(t for t in (await shop.get("/api/analytics/technician-productivity?days=30"))["technicians"]
               if t["technician_id"] == ana)
    assert (card["jobs_closed"], card["value"]) == (rep["jobs_closed"], rep["revenue"]) == (1, 100)


# ── messages that ask a customer to pay or answer ─────────────────────────────
async def _drafts(shop, agent):
    org = (await shop.db.execute(select(Organisation).where(Organisation.id == shop.org_id))).scalar_one()
    return await sense_agents._candidates(shop.db, org, agent, {"wait_days": 1, "months": 6}, NOW)


async def test_a_payment_reminder_asks_only_for_what_is_owed(shop):
    cy = await shop.customer()
    part = await shop.invoice(client_id=cy, total=100, credited=60)
    await shop.invoice(client_id=cy, total=100, credited=100)                            # nothing left
    await shop.invoice(client_id=cy, order_id=await shop.finished(status="dropped", client_id=cy))
    await shop.invoice(client_id=cy, order_id=await shop.finished(archived=True, client_id=cy))
    got = await _drafts(shop, "collections")
    assert [c[0] for c in got] == [part] and "for $40 is now due" in got[0][4]
    b = await sense.build_brief(shop.db, shop.org_id, show_money=True, now=NOW)
    owed = next(a for a in b["attention"] if a["key"] == "overdue_invoices")
    assert owed["count"] == 1 and owed["amount"] == 40


async def test_a_cancelled_or_closed_quote_is_never_chased(shop):
    cy = await shop.customer()
    old = NOW - timedelta(days=5)
    live = await shop.job(status="est_sent", is_estimate=True, client_id=cy, created_at=old)
    await shop.job(status="est_canceled", is_estimate=True, client_id=cy, created_at=old)
    await shop.job(status="est_sent", is_estimate=True, client_id=cy, created_at=old, closed_at=NOW)
    assert [c[0] for c in await _drafts(shop, "quote_followup")] == [live]
    b = await sense.build_brief(shop.db, shop.org_id, show_money=True, now=NOW)
    assert next(a for a in b["attention"] if a["key"] == "cold_quotes")["count"] == 1
    assert (await shop.get("/api/orders?quick=quotes"))["total"] == 1


@pytest.mark.parametrize("given,waiting", [
    (dict(status="est_draft", estimate_shared_revision=None), False),                     # still being written
    (dict(status="est_draft", estimate_shared_revision=1), True),                         # its link was sent or copied
    (dict(status="est_draft", estimate_shared_revision=1, estimate_revision=2), False),   # changed since it was sent
    (dict(status="est_draft", estimate_shared_revision=2, estimate_revision=2), True),
    (dict(status="est_sent", status_entered_at=NOW - timedelta(hours=1)), False),         # sent this morning
    (dict(status="est_sent", estimate_approved_at=NOW), False),
])
async def test_only_an_estimate_the_customer_was_given_is_waiting(shop, given, waiting):
    cy = await shop.customer()
    await shop.job(is_estimate=True, client_id=cy, created_at=NOW - timedelta(days=5), **given)
    assert len(await _drafts(shop, "quote_followup")) == waiting
    assert (await shop.get("/api/orders?quick=quotes"))["total"] == waiting
    b = await sense.build_brief(shop.db, shop.org_id, show_money=True, now=NOW)
    assert any(a["key"] == "cold_quotes" for a in b["attention"]) is waiting


async def test_a_declined_estimate_is_answered_whatever_its_status(shop):
    """A shop can have no status for a declined one: it stays where it was."""
    o = await shop.job(status="est_sent", is_estimate=True, client_id=await shop.customer(), created_at=NOW - timedelta(days=5))
    assert len(await _drafts(shop, "quote_followup")) == 1
    await shop.add(DocumentSignature(org_id=shop.org_id, order_id=o, doc_type="estimate", decision="decline", revision=1))
    assert await _drafts(shop, "quote_followup") == []
    assert await _quote_check(shop, o) == sense_agents.NOT_NEEDED


async def _quote_check(shop, order_id):
    """Why a follow-up written before now would be stopped, or None."""
    from backend.models import NotificationLog, Order
    org = await shop.db.get(Organisation, shop.org_id)
    o = await shop.db.get(Order, order_id)
    msg = NotificationLog(org_id=shop.org_id, client_id=o.client_id, channel="sms", body="x")
    return (await sense_agents._still_due(shop.db, org, "quote_followup", order_id, msg, 2, NOW))[0]


async def test_a_waiting_follow_up_stops_when_the_estimate_has_a_new_version(shop):
    """Written while it was with the customer; by the time it goes, they haven't been given this version."""
    o = await shop.job(status="est_sent", is_estimate=True, client_id=await shop.customer(), created_at=NOW - timedelta(days=5))
    assert await _quote_check(shop, o) is None
    (await shop.db.get(Order, o)).estimate_revision = 2
    await shop.db.commit()
    assert await _quote_check(shop, o) == sense_agents.NOT_NEEDED


@pytest.mark.parametrize("change,verdict", [
    ({}, "go"), ({"credited": 100}, "stop"), ({"credited": 30}, "stop"), ({"amount_paid": 100, "status": "paid"}, "stop"),
    ("drop", "stop"), ("delete", "stop")])
async def test_a_reminder_is_checked_again_just_before_it_is_sent(shop, monkeypatch, change, verdict):
    from backend.models import Invoice, Order
    cy = await shop.customer()
    o = await shop.finished(client_id=cy)
    inv = await shop.invoice(order_id=o, client_id=cy, total=100)
    body = (await _drafts(shop, "collections"))[0][4]
    msg = NotificationLog(org_id=shop.org_id, client_id=cy, channel="email", status="scheduled", recipient="c@x.test",
                          trigger_event=f"agent.collections:{inv}", body=body)
    await shop.client.put("/api/sense/settings", headers=shop.owner, json={"agents": {"collections": {"on": True}}})

    async def on(db, org_id):
        return {"agents": {"collections": {"on": True}}}

    async def now_open(*a, **k):
        return NOW
    monkeypatch.setattr(sense_agents, "agent_settings", lambda cfg: {"collections": {"on": True}})
    monkeypatch.setattr(sense_agents, "next_open", now_open)
    monkeypatch.setattr(sense_agents, "platform_off", lambda: False)
    if isinstance(change, dict):
        row = (await shop.db.execute(select(Invoice).where(Invoice.id == inv))).scalar_one()
    else:
        row = (await shop.db.execute(select(Order).where(Order.id == o))).scalar_one()
        change = {"status": "dropped"} if change == "drop" else {"archived": True}
    for k, v in change.items():
        setattr(row, k, v)
    await shop.db.commit()
    assert (await sense_agents.send_check(shop.db, shop.org_id, msg, NOW))[0] == verdict


# ── one person's layout ───────────────────────────────────────────────────────
async def test_home_layout_is_checked_before_it_is_kept(shop):
    async def put(value):
        return (await shop.client.put("/api/prefs/listview:home", headers=shop.owner, json={"value": value})).status_code
    good = {"v": 1, "hidden": ["sentence"], "shown": ["urgent"], "order": ["chart", "figures"], "tab": "business",
            "period": "30d", "snooze": {"overdue": {"until": "2026-06-11T07:00:00Z", "count": 3},
                                        "lowstock": {"never": True}}}
    assert await put(good) == 200
    assert (await shop.get("/api/prefs/listview:home"))["value"] == good
    for bad in ({}, {"v": 2}, {"v": 1, "hidden": "sales"}, {"v": 1, "order": ["a", "a"]}, {"v": 1, "note": "x"},
                {"v": 1, "hidden": [f"b{i}" for i in range(61)]}, {"v": 1, "hidden": ["<b>"]}, {"v": 1, "period": "year"},
                {"v": 1, "tab": "money"}, {"v": 1, "snooze": {"overdue": {"never": False}}},
                {"v": 1, "snooze": {"overdue": {"count": 3}}}):
        assert await put(bad) == 422, bad
    assert (await shop.get("/api/prefs/listview:home"))["value"] == good


@pytest.mark.parametrize("until,kept", [
    ("2026-06-11T09:00:00+02:00", "2026-06-11T07:00:00Z"), ("2026-06-11T07:00:00", "2026-06-11T07:00:00Z"),
    ("2027-06-10T00:00:00Z", "2027-06-10T00:00:00Z"), ("2027-06-13T00:00:00Z", None),
    ("9999-12-31T23:59:59-01:00", None), ("0001-01-01T00:00:00+05:00", None)])
async def test_a_line_is_put_away_for_a_year_at_most_in_utc(shop, until, kept):
    await shop.job(priority=1)
    r = await shop.client.put("/api/prefs/listview:home", headers=shop.owner, json={
        "value": {"v": 1, "snooze": {"urgent": {"until": until, "count": 1}}}})
    assert r.status_code == (200 if kept else 422), r.text
    saved = (await shop.get("/api/prefs/listview:home"))["value"]
    assert saved == ({"v": 1, "snooze": {"urgent": {"until": kept, "count": 1}}} if kept else {})
    assert (await shop.feed())["urgent"]["snoozed"] is bool(kept)


# ── lines put away ────────────────────────────────────────────────────────────
async def _put_away(shop, H=None, **snooze):
    r = await shop.client.put("/api/prefs/listview:home", json={"value": {"v": 1, "snooze": snooze}}, headers=H or shop.owner)
    assert r.status_code == 200, r.text


async def test_a_line_put_away_is_returned_and_comes_back_when_it_grows(shop):
    await shop.job(priority=1)
    later, before = (NOW + timedelta(days=1)).isoformat() + "Z", (NOW - timedelta(minutes=1)).isoformat() + "Z"
    await _put_away(shop, urgent={"until": later, "count": 1})
    got = await shop.get("/api/reports/home-feed")
    line = next(i for i in got["items"] if i["key"] == "urgent")
    assert (line["count"], line["snoozed"], list(got["snoozed"])) == (1, True, ["urgent"])
    hand, _ = await shop.person()
    assert (await shop.get("/api/reports/home-feed", hand))["snoozed"] == {}             # each person's own
    await shop.job(priority=1)
    line = (await shop.feed())["urgent"]
    assert (line["count"], line["snoozed"]) == (2, False)
    await _put_away(shop, urgent={"never": True})
    assert (await shop.feed())["urgent"]["snoozed"] is True
    await _put_away(shop, urgent={"until": before, "count": 9})
    assert (await shop.feed())["urgent"]["snoozed"] is False
