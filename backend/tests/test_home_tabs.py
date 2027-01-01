"""Home's tabs: what the sentence says, what each person may see, the target, what is owed by age, the
estimates card, the periods and the month's forecast. The equalities with the reports are in
test_home_numbers_match, the quality figures in test_home_quality."""
import json
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import (
    Account,
    AuditLog,
    DocumentSignature,
    Expense,
    InvoiceOrder,
    Location,
    NotificationLog,
    Order,
    OrderLine,
    Organisation,
    TimeEntry,
    Transaction,
    WorkOrderType,
)
from backend.services.home_series import buckets, forecast, make_period
from backend.services.home_tabs import compare
from backend.tests.home_shop import NOW, TZ, Shop, freeze

DAY, HOUR = timedelta(days=1), timedelta(hours=1)
MONEY = {"can_view_finance": True, "can_view_reports": True}
OWED = {"can_view_invoices": True, "can_view_item_prices": True}


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    return await Shop(client, db, tenant).open()


async def overview(shop, H=None, q="period=7d"):
    return await shop.get(f"/api/home/overview?{q}", H)


async def sold(shop, service, price, when, n=1, **kw):
    for _ in range(n):
        o = await shop.finished(when, created_at=when - DAY, **kw)
        await shop.line(o, service, price)
    return o


# ── the sentence ───────────────────────────────────────────────────────────────
async def test_the_sentence_names_the_service_behind_the_change(shop):
    now, before = NOW - DAY, NOW - 8 * DAY
    await sold(shop, "Screen repair", 100, before, 4)
    await sold(shop, "Battery", 50, before, 2)
    await sold(shop, "Screen repair", 100, now, 1)
    await sold(shop, "Battery", 50, now, 2)
    for _ in range(2):
        await shop.job(status="est_sent", is_estimate=True, created_at=NOW - 5 * DAY, price=70)
    await shop.job(due_at=NOW - 3 * DAY)
    s = (await overview(shop))["sentence"]
    assert {k: s[k] for k in ("measure", "direction", "change", "change_pct", "previous_exists")} == {
        "measure": "sales", "direction": "down", "change": -300, "change_pct": -60, "previous_exists": True}
    assert s["driver"] == {"kind": "service", "name": "Screen repair"}
    # down: win work back before anything else
    assert s["next"] == {"kind": "quotes", "count": 2, "amount": 140, "to": "/orders?quick=quotes"}
    rows = await shop.get("/api/orders?quick=quotes")
    assert rows["total"] == 2


async def test_the_sentence_without_the_money_right_speaks_of_jobs(shop):
    hand, _ = await shop.person(permissions={})
    kind = await shop.add(WorkOrderType(org_id=shop.org_id, name="Warranty"))
    await sold(shop, "A", 10, NOW - 8 * DAY, 3)
    await sold(shop, "A", 1000, NOW - DAY, 3)
    await sold(shop, "A", 1000, NOW - DAY, 3, type_id=kind)
    late = await shop.job(due_at=NOW - 3 * DAY)
    got = await overview(shop, hand)
    s = got["sentence"]
    assert (s["measure"], s["direction"], s["change"], s["change_pct"]) == ("jobs", "up", 3, 100)
    assert s["driver"] == {"kind": "type", "name": "Warranty"}
    assert s["next"]["kind"] == "late" and s["next"]["order_id"] == late and "amount" not in s["next"]
    assert "1000" not in json.dumps(got)


async def test_the_sentence_says_nothing_with_too_little(shop):
    assert (await overview(shop))["sentence"] is None
    await sold(shop, "A", 100, NOW - DAY, 2)
    assert (await overview(shop))["sentence"] is None
    await shop.job(status="ready")
    s = (await overview(shop))["sentence"]
    assert s["direction"] is None and s["change_pct"] is None and s["next"]["kind"] == "ready"


@pytest.mark.parametrize("now,before,services,types,want", [
    (100, 200, {"A": (0, 90), "B": (100, 110)}, {}, ("down", ("service", "A"))),
    (100, 200, {"A": (60, 100), "B": (40, 80), "C": (0, 20)}, {}, ("down", None)),          # nobody explains half
    (200, 100, {"A": (400, 100), "B": (0, 200)}, {}, ("up", None)),                         # undone by another
    (200, 100, {"A": (40, 20)}, {"labour": (40, 20), "counter": (160, 80)}, ("up", ("type", "Counter sales"))),
    (101, 100, {"A": (1, 0)}, {}, ("same", None)),
    (100, 0, {"A": (100, 0)}, {}, ("up", None)),                                             # nothing to compare with
    (100, 200, {"A": (200, 100)}, {}, ("down", None)),                                       # went the other way
])
def test_the_driver_is_named_only_when_it_explains_most(now, before, services, types, want):
    got = compare("sales", now, before, 50, services, types)
    d = got["driver"]
    assert (got["direction"], d and (d["kind"], d["name"])) == want
    assert compare("sales", now, before, 4, services, types)["direction"] is None


# ── rights and reach ───────────────────────────────────────────────────────────
async def test_what_a_person_may_not_see_is_absent(shop):
    await sold(shop, "A", 777, NOW - DAY)
    await shop.add(Account(org_id=shop.org_id, name="Till", payment_option="cash", balance=888))
    await shop.add(NotificationLog(org_id=shop.org_id, channel="sms", recipient="x", trigger_event="agent.quote",
                                   status="draft", body="Hi"))
    got = await overview(shop)
    assert got["measures"] == ["sales", "profit", "jobs_finished"]
    assert got["tabs"] == ["overview", "business", "team"] and got["covers"] == "shop"
    assert got["accounts"] == {"total": 888, "cash": 888, "bank": 0, "unconverted": []}
    assert got["watchdog_count"] >= 0 and got["drafts_count"] == 1 and "my_jobs" not in got

    hand, _ = await shop.person(permissions={})
    got = await overview(shop, hand)
    assert got["measures"] == ["jobs_finished"] and got["tabs"] == ["overview"]
    for key in ("to_collect", "accounts", "watchdog_count", "drafts_count"):
        assert key not in got, key
    assert set(got["performance"]) == {"on_time", "estimates", "first_time"}
    for path in ("business", "team", "series?measure=sales", "series?measure=profit"):
        await shop.get(f"/api/home/{path}", hand, 403)
    assert (await shop.get("/api/home/series?measure=jobs_finished&period=7d", hand))["total"] == 1

    sales, _ = await shop.person(permissions=MONEY)
    got = await overview(shop, sales)
    assert got["measures"] == ["sales", "jobs_finished"] and "accounts" not in got and "to_collect" not in got
    await shop.get("/api/home/series?measure=profit", sales, 403)
    page = await shop.get("/api/home/business?period=7d", sales)
    assert "profit" not in page and "owed" not in page
    assert all("margin_pct" not in r for r in page["sales_types"]["rows"])
    team = await shop.get("/api/home/team?period=7d&extras=hours_weeks", sales)
    assert "hours_weeks" not in team and all("clocked_hours" not in p for p in team["people"] if p["id"] != "me")

    # profit takes the cost right as well: beside sales it gives the costs away
    half, _ = await shop.person(permissions={**MONEY, "can_see_profit": True})
    assert "profit" not in (await overview(shop, half))["measures"]
    full, _ = await shop.person(permissions={**MONEY, "can_see_profit": True, "can_view_purchase_price": True})
    page = await shop.get("/api/home/business?period=7d", full)
    assert page["profit"]["value"] == 777
    assert next(r for r in page["sales_types"]["rows"] if r["key"] == "parts")["margin_pct"] is None


async def test_a_person_of_their_own_jobs_sees_only_those(shop):
    own, ana = await shop.person(name="Ana", order_scope="own", permissions={**MONEY, "can_view_invoices": True})
    await sold(shop, "A", 500, NOW - DAY, 2)
    await sold(shop, "A", 40, NOW - DAY, assigned_to_id=ana)
    await shop.job(priority=1)
    late = await shop.job(assigned_to_id=ana, due_at=NOW - 2 * DAY, client_id=await shop.customer("Cy"))
    soon = await shop.job(assigned_to_id=ana, due_at=NOW + DAY)
    got = await overview(shop, own)
    assert got["covers"] == "own" and got["measures"] == ["jobs_finished"] and got["jobs"]["open"] == 2
    assert [(j["id"], j["late"], j["customer"], j["stage"]) for j in got["my_jobs"]] == [
        (late, True, "Cy", "new"), (soon, False, None, "new")]
    assert "to_collect" not in got and "500" not in json.dumps(got)
    await shop.get("/api/home/business", own, 403)
    team = await shop.get("/api/home/team?period=7d", own)
    assert [(p["name"], p["finished"]) for p in team["people"]] == [("Ana", 1)] and team["unassigned"]["open"] == 0
    mine = await shop.get("/api/home/mine?period=7d", own)
    assert (mine["finished"]["value"], mine["finished"]["previous"]) == (1, 0) and sum(p["value"] for p in mine["points"]) == 1


async def test_a_branch_persons_numbers_are_their_branchs(shop):
    b = await shop.branch("B", TZ)
    two, _ = await shop.person(permissions={**MONEY, **OWED}, location_scope="selected",
                               location_ids=json.dumps([b]))
    await sold(shop, "A", 500, NOW - DAY)
    await sold(shop, "A", 40, NOW - DAY, at=b)
    got = await shop.get("/api/home/business?period=7d", two)
    assert got["sales_types"]["total"] == 40 == (await shop.get(
        f"/api/home/business?period=7d&location_id={b}"))["sales_types"]["total"]
    assert got["owed"]["total"] == 40
    got = await overview(shop, two)
    assert got["covers"] == "branch" and "target" not in got["performance"]
    await shop.get(f"/api/home/overview?location_id={shop.main}", two, 403)


async def test_amounts_need_the_right_to_the_list_they_open(shop):
    """What customers owe opens the jobs to collect on, which takes the price right as well; so does
    what the waiting quotes come to."""
    cy = await shop.customer()
    await shop.finished(price=700, client_id=cy)
    await shop.job(is_estimate=True, status="est_sent", price=333, client_id=cy, created_at=NOW - 5 * DAY)
    for perms, owed, amount in (({**MONEY, **OWED}, True, 333), ({**MONEY, "can_view_invoices": True}, False, None),
                                ({**MONEY, "can_view_item_prices": True}, False, 333), (MONEY, False, None)):
        H, _ = await shop.person(permissions=perms)
        got = await overview(shop, H)
        step = got["sentence"]["next"]
        assert (step["kind"], step["count"], step.get("amount")) == ("quotes", 1, amount), perms
        assert ("to_collect" in got) is owed and ("owed" in await shop.get("/api/home/business", H)) is owed
        assert (await shop.client.get("/api/orders?quick=owed", headers=H)).status_code == (200 if owed else 403)


@pytest.mark.parametrize("work,shown", [
    ({}, True), ({"closed": 89}, True), ({"closed": 91}, False), ({"closed": 1, "status": "dropped"}, False),
    ({"archived": True}, False), ({"clocked": 89}, True), ({"clocked": 91}, False),
    ({"clocked": 1, "state": "void"}, False), (None, False)])
async def test_my_numbers_is_for_people_with_work_of_their_own(shop, work, shown, monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 60)
    H, me = await shop.person()
    other, _ = await shop.person()
    if work is not None:
        kw = dict(work)
        clocked, closed = kw.pop("clocked", None), kw.pop("closed", None)
        if clocked:
            await shop.add(TimeEntry(org_id=shop.org_id, employee_id=me, started_at=NOW - clocked * DAY,
                                     ended_at=NOW - clocked * DAY + HOUR, duration_sec=3600,
                                     **{"state": "stopped", **kw}))
        elif closed:
            await shop.finished(NOW - closed * DAY, assigned_to_id=me, created_at=NOW - 99 * DAY, **kw)
        else:
            await shop.job(assigned_to_id=me, created_at=NOW - 200 * DAY, **kw)
    assert ("mine" in (await overview(shop, H))["tabs"]) is shown
    assert "mine" not in (await overview(shop, other))["tabs"]           # nor from the other's kept answer
    own, _ = await shop.person(order_scope="own")
    assert "mine" in (await overview(shop, own))["tabs"]                 # the page such a role has


async def _pnl(shop, link, H=None, loc=""):
    """What Finance > Profit & loss shows for Home's link."""
    url = urlsplit(link)
    q = dict(parse_qsl(url.query))
    assert url.path == "/finance" and q["tab"] == "pnl"
    return (await shop.get(f"/api/finance/pnl?date_from={q['from']}&date_to={q['to']}{loc}", H))["net_profit"]


async def test_profit_opens_a_page_with_the_same_profit(shop):
    """After parts, wages and running costs, for the shop, a branch and a role of two branches. What
    belongs to no branch is named when one is picked, and the branches less it are the shop."""
    b = await shop.branch("B", "Asia/Tokyo")
    boxes = {at: await shop.cashbox(location_id=at) for at in (shop.main, b, None)}
    for at, sales, wages, rent in ((shop.main, 1000, 300, 40), (b, 700, 200, 30)):
        await shop.finished(price=sales, at=at)
        await shop.add(Transaction(org_id=shop.org_id, account_id=boxes[at], txn_type="expense", amount=-wages,
                                   actual_date=NOW - 2 * HOUR, status="active"),
                       Expense(org_id=shop.org_id, description="Rent", location_id=at, amount=rent, expense_date=date(2026, 6, 9)))
    await shop.add(Transaction(org_id=shop.org_id, account_id=boxes[None], txn_type="expense", amount=-100,
                               actual_date=NOW - 2 * HOUR, status="active"),
                   Transaction(org_id=shop.org_id, account_id=boxes[None], txn_type="fee", amount=-5,
                               actual_date=NOW - 2 * HOUR, status="active"),
                   Expense(org_id=shop.org_id, description="Rent", amount=60, expense_date=date(2026, 6, 9)),
                   Expense(org_id=shop.org_id, description="Rent", amount=999, expense_date=date(2026, 4, 9)))      # another month

    async def profit(loc="", H=None):
        for q in ("period=custom&from=2026-06-09&to=2026-06-10", "period=7d", "period=month"):
            card = (await shop.get(f"/api/home/business?{q}{loc}", H))["profit"]
            line = await shop.get(f"/api/home/series?measure=profit&{q}{loc}", H)
            assert card["value"] == line["total"] == await _pnl(shop, card["to"], H, loc) and line["list_to"] == card["to"]
            assert card.get("shop_costs_left_out") == line.get("shop_costs_left_out")
        return card
    whole, main, there = await profit(), await profit(f"&location_id={shop.main}"), await profit(f"&location_id={b}")
    assert (whole["value"], main["value"], there["value"]) == (965, 660, 470)
    assert "shop_costs_left_out" not in whole and main["shop_costs_left_out"] == there["shop_costs_left_out"] == 165
    assert main["value"] + there["value"] - 165 == whole["value"]
    assert (await shop.get(f"/api/home/business?period=today&location_id={shop.main}"))["profit"]["shop_costs_left_out"] == 105
    # a role of some branches is not told what the rest of the shop spends
    perms = {**MONEY, "can_see_profit": True, "can_view_purchase_price": True}
    for ids, loc, want in (([b], "", 470), ([shop.main, b], "", 1130), ([shop.main, b], f"&location_id={b}", 470)):
        H, _ = await shop.person(permissions=perms, location_scope="selected", location_ids=json.dumps(ids))
        card = await profit(loc, H)
        assert card["value"] == want and "shop_costs_left_out" not in card


async def test_to_collect_opens_the_jobs_that_add_up_to_it(shop):
    """Most of what is owed is on no invoice yet, so the unpaid invoices are not the list behind it."""
    cy = await shop.customer()
    billed = await shop.finished(price=300, client_id=cy)
    await shop.invoice(order_id=billed, total=300)
    await shop.finished(price=500, client_id=cy)
    await shop.job(price=90, client_id=cy)
    await shop.invoice(total=70)                                                      # bills no job
    got = (await overview(shop))["to_collect"]
    assert (got["amount"], got["jobs"], got["without_job"], got["to"]) == (960, 3, 70, "/orders?quick=owed")
    assert got["not_invoiced"] == {"amount": 590, "jobs": 2}
    rows = (await shop.get("/api" + got["to"]))["items"]
    assert len(rows) == got["jobs"] and sum(o["owed"] for o in rows) + got["without_job"] == got["amount"]
    here = (await overview(shop, q=f"period=7d&location_id={shop.main}"))["to_collect"]
    assert (here["amount"], here["without_job"]) == (890, 0)


async def test_total_profit_says_which_jobs_it_counts(shop):
    """Billed this week and not closed: a job with sales, not a finished one."""
    await shop.invoice(order_id=await shop.job(price=70, status="in_repair"), total=70)
    got = await shop.get("/api/reports/total-profit?date_from=2026-06-04&date_to=2026-06-10")
    assert got["buckets"]["jobs"]["count"] == 1 and got["labels"] == {"jobs": "Jobs with sales"}
    assert (await overview(shop))["jobs_finished"]["value"] == 0


async def test_profit_names_the_spending_it_could_not_count(shop):
    eur = await shop.cashbox(currency_code="EUR")
    await shop.finished(price=1000)
    await shop.add(Transaction(org_id=shop.org_id, account_id=eur, txn_type="expense", amount=-400,
                               actual_date=NOW - 2 * HOUR, status="active"))
    left_out = [{"code": "EUR", "symbol": "€", "amount": 400}]
    for q, want in (("period=month", left_out), ("period=custom&from=2026-06-01&to=2026-06-09", [])):
        page = (await shop.get(f"/api/home/business?{q}"))["profit"]
        line = await shop.get(f"/api/home/series?measure=profit&{q}")
        assert page["unconverted"] == line["unconverted"] == want
    assert page["value"] == 0 and "unconverted" not in await shop.get("/api/home/series?measure=sales&period=month")


async def test_another_shop_is_never_counted(shop):
    other = Organisation(name="Other")
    shop.db.add(other)
    await shop.db.flush()
    there = await shop.add(Location(org_id=other.id, name="There"))
    o = await shop.add(Order(org_id=other.id, location_id=there, order_number="X", complaint="x", status="done", total=999,
                             created_at=NOW - 2 * DAY, closed_at=NOW - DAY))
    await shop.add(OrderLine(org_id=other.id, order_id=o, line_type="labour", kind="service", description="Theirs",
                             qty=1, unit_price=999, total=999))
    for path in ("business?period=7d", "team?period=7d", "overview?period=7d", "series?measure=sales&period=7d"):
        got = json.dumps(await shop.get(f"/api/home/{path}"))
        assert "999" not in got and "Theirs" not in got


# ── the target ─────────────────────────────────────────────────────────────────
async def test_only_the_owner_sets_the_target(shop):
    put = shop.client.put
    url = "/api/home/target"
    boss, _ = await shop.person(permissions={**MONEY, "can_manage_settings": True})
    hand, _ = await shop.person(permissions=MONEY)
    for H in (boss, hand):
        assert (await put(url, json={"amount": 5}, headers=H)).status_code == 403
    for bad in (0, -5, "x", 1e12):
        assert (await put(url, json={"amount": bad}, headers=shop.owner)).status_code == 422
    assert (await put(url, json={"amount": 400.004}, headers=shop.owner)).json() == {"target": 400}
    log = (await shop.db.execute(select(AuditLog).where(AuditLog.action == "home.target.update"))).scalars().one()
    assert "400" in json.dumps(log.diff, default=str)

    await sold(shop, "A", 500, NOW - DAY)
    await sold(shop, "A", 50, NOW - 9 * DAY)                       # this month, before these 7 days
    await sold(shop, "A", 999, NOW - 20 * DAY)
    for q in ("period=7d", "period=month", "period=today"):        # the ring is always this month
        assert (await overview(shop, hand, q))["performance"]["target"] == {
            "pct": 137.5, "reached": 550, "target": 400, "to_go": 0}
    assert (await shop.get("/api/home/series?measure=sales&period=month"))["target"] == 400
    assert "target" not in await shop.get("/api/home/series?measure=jobs_finished&period=month")
    at = f"location_id={shop.main}"
    assert "target" not in (await overview(shop, q=at))["performance"]
    assert (await shop.get(f"/api/home/series?measure=sales&{at}"))["target"] is None
    assert (await put(url, json={"amount": None}, headers=shop.owner)).json() == {"target": None}
    assert (await overview(shop))["performance"]["target"] is None


# ── what is owed, by age ───────────────────────────────────────────────────────
async def test_owed_by_age_adds_up_to_to_collect_by_hand(shop):
    a = await shop.finished(price=100)
    await shop.invoice(order_id=a, total=100, due=NOW + DAY)                      # not due: 100
    b = await shop.finished(price=200)
    await shop.invoice(order_id=b, total=150, due=NOW - 3 * DAY)                  # 150 three days late, 50 not billed
    c = await shop.finished(price=80)
    await shop.pay(30, order_id=c)                                                # paid on the job, not on the invoice
    await shop.invoice(order_id=c, total=80, due=NOW - 10 * DAY)                  # 50 is left
    d, e = await shop.finished(price=10), await shop.finished(price=20)
    both = await shop.invoice(total=30, due=NOW - 20 * DAY)                       # one invoice for two jobs
    await shop.add(InvoiceOrder(invoice_id=both, order_id=d), InvoiceOrder(invoice_id=both, order_id=e))
    await shop.invoice(total=7, due=NOW - 90 * DAY)                               # no job at all
    await shop.finished(price=60)                                                 # finished, never billed
    f = await shop.finished(price=500, status="dropped")
    await shop.invoice(order_id=f, total=500)
    await shop.invoice(order_id=await shop.job(price=5), total=5, status="draft", due=None)
    got = (await shop.get("/api/home/business?period=7d"))["owed"]
    assert {x["key"]: (x["amount"], x["invoices"]) for x in got["buckets"]} == {
        "not_due": (100, 1), "1_7": (150, 1), "8_14": (50, 1), "15_30": (30, 1), "30_plus": (7, 1)}
    assert got["not_invoiced"] == {"amount": 50 + 60 + 5, "jobs": 3}
    assert got["total"] == 452 == (await shop.home())["kpis"]["receivables"]
    assert (got["overdue"], got["overdue_invoices"], got["invoices"]) == (237, 4, 5)


# ── estimates ──────────────────────────────────────────────────────────────────
async def test_estimates_by_hand(shop):
    async def made(status="est_sent", when=NOW - 2 * DAY, **kw):
        return await shop.job(status=status, is_estimate=True, created_at=when, **kw)

    async def signed(order, decision, revision=1):
        await shop.add(DocumentSignature(org_id=shop.org_id, order_id=order, doc_type="estimate", revision=revision,
                                         decision=decision, signer_name="Cy"))
    await made()                                                                    # waiting
    await made("est_draft")                                                         # never sent: nowhere
    await made("est_canceled")                                                      # dropped unsent: nowhere
    await made("est_canceled", estimate_shared_revision=1)                          # declined
    await signed(await made(), "decline")                                           # declined by the customer
    await signed(await made(estimate_shared_revision=2, estimate_revision=2), "decline")      # an older version: waiting
    await made("est_accepted", closed_at=NOW - DAY)                                 # approved
    job = await shop.job(created_at=NOW - 2 * DAY)                                  # staff made it a job: approved
    from backend.models import OrderStatusLog
    await shop.add(OrderStatusLog(org_id=shop.org_id, order_id=job, from_status=None, to_status="new",
                                  changed_at=NOW - DAY, note="Converted from estimate E-1"))
    await shop.job(created_at=NOW - 2 * DAY)                                        # a job like any other
    await made(when=NOW - 9 * DAY, estimate_approved_at=NOW - 8 * DAY)
    got = (await shop.get("/api/home/business?period=7d"))["estimates"]
    assert got == {"approved": 2, "waiting": 2, "declined": 2, "counted": 6, "approved_pct": 33.3, "previous_pct": 100}
    ring = (await overview(shop))["performance"]["estimates"]
    assert ring == {"value": 33.3, "previous": 100, "approved": 2, "counted": 6}


# ── the blocks that are off until switched on ──────────────────────────────────
async def test_extras_only_when_asked_for(shop):
    for name, price, n in (("A", 10, 3), ("B", 100, 1), ("C", 5, 1), ("D", 4, 1), ("E", 3, 1), ("F", 2, 1)):
        await sold(shop, name, price, NOW - DAY, n)
    await sold(shop, "Old", 1, datetime(2026, 4, 20, 12))
    got = await shop.get("/api/home/business?period=7d")
    assert "top_services" not in got and "jobs" not in got
    got = await shop.get("/api/home/business?period=7d&extras=top_services,jobs")
    assert [(s["name"], s["amount"], s["jobs"]) for s in got["top_services"]] == [
        ("B", 100, 1), ("A", 30, 3), ("C", 5, 1), ("D", 4, 1), ("E", 3, 1)]
    weeks = got["jobs"]["weeks"]
    assert len(weeks) == 8 and (weeks[0]["from"], weeks[-1]["from"]) == ("2026-04-20", "2026-06-08")      # Mondays
    assert weeks[0] == {"from": "2026-04-20", "created": 0, "finished": 1}
    assert weeks[-1]["finished"] == weeks[-1]["created"] == 8
    await shop.get("/api/home/business?extras=secrets", status=422)
    await shop.get("/api/home/team?extras=jobs", status=422)


async def test_hours_by_week(shop):
    from backend.models import TimeEntry
    for when, hours, billable in ((NOW - DAY, 2, True), (NOW - 2 * DAY, 1, False), (datetime(2026, 4, 20, 12), 3, True),
                                  (datetime(2026, 4, 20, 2), 9, True)):       # still Sunday 19 April in the shop
        await shop.add(TimeEntry(org_id=shop.org_id, employee_id=shop.owner_id, started_at=when, state="stopped",
                                 ended_at=when + hours * HOUR, duration_sec=hours * 3600, billable=billable))
    got = (await shop.get("/api/home/team?period=7d&extras=hours_weeks"))["hours_weeks"]
    assert len(got) == 8 and got[0] == {"from": "2026-04-20", "billed": 3, "clocked": 3}
    assert got[-1] == {"from": "2026-06-08", "billed": 2, "clocked": 3}
    assert "hours_weeks" not in await shop.get("/api/home/team?period=7d")


# ── periods ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("q,days,before", [
    ("period=today", ("2026-06-10", "2026-06-10"), ("2026-06-09", "2026-06-09")),
    ("period=7d", ("2026-06-04", "2026-06-10"), ("2026-05-28", "2026-06-03")),
    ("period=30d", ("2026-05-12", "2026-06-10"), ("2026-04-12", "2026-05-11")),
    ("period=month", ("2026-06-01", "2026-06-10"), ("2026-05-01", "2026-05-10")),
    ("period=custom&from=2026-05-04&to=2026-05-06", ("2026-05-04", "2026-05-06"), ("2026-05-01", "2026-05-03")),
    ("period=custom&from=2026-06-09&to=2026-07-30", ("2026-06-09", "2026-06-10"), ("2026-06-07", "2026-06-08")),
])
async def test_the_periods_and_the_ones_before(shop, q, days, before):
    got = await overview(shop, q=q)
    assert (got["from"], got["to"]) == days and tuple(got["previous"].values()) == before


@pytest.mark.parametrize("q", ["period=year", "period=custom", "period=custom&from=2026-06-02&to=2026-06-01",
                               "period=custom&from=nope&to=2026-06-01", "period=custom&from=2026-07-01&to=2026-07-02",
                               "period=custom&from=2024-01-01&to=2026-06-01"])
async def test_bad_dates_are_refused(shop, q):
    await shop.get(f"/api/home/overview?{q}", status=422)


async def test_a_running_day_is_compared_to_the_same_hour(shop):
    yesterday = NOW - DAY
    await sold(shop, "A", 7, yesterday - timedelta(minutes=5))
    await sold(shop, "A", 1000, yesterday + timedelta(minutes=5))
    await sold(shop, "A", 3, NOW - 2 * HOUR)
    got = await shop.get("/api/home/series?measure=sales&period=today")
    assert got["unit"] == "hour" and [p["hour"] for p in got["points"]] == list(range(13))
    assert got["points"][10]["value"] == 3 == got["total"]
    assert (got["previous_to_date"], got["previous_total"], len(got["previous_points"])) == (7, 1007, 24)
    month = await shop.get("/api/home/series?measure=sales&period=month")
    assert len(month["points"]) == 10 and len(month["previous_points"]) == 31
    assert (await shop.get("/api/home/business?period=today"))["profit"]["previous"] == 7


@pytest.mark.parametrize("today,last,whole", [
    (28, 28, False), (29, 28, True), (30, 28, True), (31, 28, True)])
def test_a_month_next_to_a_shorter_one(monkeypatch, today, last, whole):
    """On 31 March all of February is over: its last day is compared whole, not up to this hour."""
    freeze(monkeypatch, datetime(2026, 3, today, 17))           # 10:00 in the shop
    p = make_period("month", TZ)
    assert p.prev_end == date(2026, 2, last)
    assert p.before[1] == (datetime(2026, 3, 1, 8) - timedelta(microseconds=1) if whole else datetime(2026, 2, 28, 18))
    seven = make_period("7d", TZ)                               # any other period still stops at this hour
    assert seven.before[1].date() == seven.prev_end and seven.before[1].hour in (17, 18)


def test_the_hours_of_a_day_the_clocks_change(monkeypatch):
    for day, hours in (("2026-03-08", 23), ("2026-11-01", 25)):
        freeze(monkeypatch, datetime.fromisoformat(day) + timedelta(hours=40))
        unit, _, before = buckets(make_period("today", TZ))
        assert unit == "hour" and len(before) == hours
        ends = [z for _, _, z in before[:-1]]
        assert all(z + timedelta(microseconds=1) == a for z, (_, a, _) in zip(ends, before[1:]))


@pytest.mark.parametrize("first,unit", [("2026-04-10", "day"), ("2025-06-11", "week")])
async def test_the_longest_lines_end_on_the_reports_total(shop, first, unit):
    """62 days and a whole year: the widest statements these pages send."""
    await sold(shop, "A", 33.33, NOW - 50 * DAY, 3)
    await sold(shop, "A", 10.01, NOW - 2 * DAY, 2)
    rep = (await shop.get(f"/api/reports/total-profit?date_from={first}&date_to=2026-06-10"))["totals"]
    for measure, want in (("sales", rep["revenue"]), ("profit", rep["revenue"]), ("jobs_finished", 5)):
        got = await shop.get(f"/api/home/series?measure={measure}&period=custom&from={first}&to=2026-06-10")
        assert got["unit"] == unit and got["total"] == want == pytest.approx(sum(p["value"] for p in got["points"]))


def test_a_long_period_is_drawn_by_the_week(monkeypatch):
    freeze(monkeypatch)
    unit, now, before = buckets(make_period("custom", TZ, "2026-01-01", "2026-06-10"))
    assert unit == "week" and len(now) == len(before) == 23 and now[-1][0] == {"date": "2026-06-04"}


# ── where the month is heading ─────────────────────────────────────────────────
def history(value, until=date(2026, 6, 10), start=date(2026, 4, 1)) -> dict:
    days = [start + timedelta(days=i) for i in range((until - start).days + 1)]
    return {d: float(value(d)) for d in days}


def test_the_forecast_follows_the_shops_week():
    """Open Monday to Friday at 100 a day, 200 on Fridays. June 2026: 22 weekdays, 4 of them Fridays."""
    def usual(d): return 0 if d.weekday() > 4 else 200 if d.weekday() == 4 else 100
    got, why = forecast(history(usual), date(2026, 6, 10))
    assert why is None and got["total"] == 2600
    assert got["points"][0] == {"date": "2026-06-10", "total": 900} and len(got["points"]) == 21
    steps = {p["date"]: p["total"] for p in got["points"]}
    assert steps["2026-06-13"] == steps["2026-06-14"] == steps["2026-06-12"]        # closed at the weekend
    # before today's first sale the day still has all of its usual to bring; a better day keeps what it has
    days = history(usual)
    days[date(2026, 6, 10)] = 0.0
    assert forecast(days, date(2026, 6, 10))[0]["total"] == 2600
    days[date(2026, 6, 10)] = 450.0
    assert forecast(days, date(2026, 6, 10))[0]["total"] == 2950


def test_one_huge_job_is_not_expected_again():
    days = history(lambda d: 100)
    days[date(2026, 5, 20)] = 50_000.0
    got = forecast(days, date(2026, 6, 10))[0]["total"]
    assert got == 3000 + 2 * 25 or 3000 <= got <= 3000 + 3 * 25 + 0.01      # a Wednesday counted as 300 once in 8
    days[date(2026, 6, 3)] = 50_000.0                                        # this month's own is kept as it is
    assert 52_900 <= forecast(days, date(2026, 6, 10))[0]["total"] <= 53_100


@pytest.mark.parametrize("days,today,why", [
    (history(lambda d: 100), date(2026, 6, 7), "too_early"),
    (history(lambda d: 100, start=date(2026, 5, 1)), date(2026, 6, 10), "not_enough_history"),       # first months
    (history(lambda d: 100, start=date(2026, 4, 15)), date(2026, 6, 10), "not_enough_history"),
    (history(lambda d: 100 if d.month != 5 else 0), date(2026, 6, 10), "not_enough_history"),        # closed in May
    ({}, date(2026, 6, 10), "not_enough_history"),
])
def test_no_forecast_without_enough_to_go_by(days, today, why):
    assert forecast(days, today) == (None, why)


@pytest.mark.parametrize("back,given", [
    (-5000.0, False),          # the month would end below nothing
    (-2000.0, True),           # most of the month given back, and still above nothing
    (-50.0, True)])
def test_no_forecast_when_refunds_took_the_month_back(back, given):
    days = history(lambda d: 100)
    days[date(2026, 6, 9)] = back
    got, why = forecast(days, date(2026, 6, 10))
    assert (got is not None) is given and why == (None if given else "refunds")


async def test_the_forecast_through_the_page(shop):
    day = datetime(2026, 4, 1, 19)
    while day < NOW:
        await sold(shop, "A", 100, day)
        day += DAY
    await sold(shop, "A", 100, NOW - HOUR)
    got = await shop.get("/api/home/series?measure=sales&period=month")
    assert got["forecast"]["total"] == 3000 and got["forecast_reason"] is None and got["total"] == 1000
    jobs = await shop.get("/api/home/series?measure=jobs_finished&period=month")
    assert jobs["forecast"]["total"] == 30
    for q, why in (("measure=sales&period=7d", "not_this_month"), ("measure=profit&period=month", "not_for_profit")):
        got = await shop.get(f"/api/home/series?{q}")
        assert got["forecast"] is None and got["forecast_reason"] == why


# ── one block failing, and what a page costs ───────────────────────────────────
async def test_one_figure_failing_leaves_the_rest(shop, monkeypatch):
    from backend.services import home_tabs

    async def broken(*a, **k):
        from sqlalchemy import text
        await shop.db.execute(text("SELECT nothing FROM nowhere"))
    await sold(shop, "A", 100, NOW - DAY)
    monkeypatch.setattr(home_tabs, "owed_now", broken)
    r = (await shop.client.get("/api/home/business?period=7d", headers=shop.owner)).json()
    assert r["owed"] == {"error": True} and r["sales_types"]["total"] == 100 and r["estimates"]["approved"] == 0
    r = (await shop.client.get("/api/home/overview?period=7d", headers=shop.owner)).json()
    assert r["to_collect"] == {"error": True} and r["jobs"]["open"] == 0 and r["performance"]["on_time"]


async def test_a_failed_answer_is_not_kept(shop, monkeypatch):
    from backend.config import settings
    from backend.services import home_tabs
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 60)
    real = home_tabs.owed_now

    async def broken(*a, **k):
        raise RuntimeError
    monkeypatch.setattr(home_tabs, "owed_now", broken)
    url = "/api/home/business?period=7d"
    assert (await shop.client.get(url, headers=shop.owner)).json()["owed"] == {"error": True}
    monkeypatch.setattr(home_tabs, "owed_now", real)
    first = await shop.get(url)
    assert first["owed"]["total"] == 0
    await shop.finished(price=50)
    assert (await shop.get(url))["owed"] == first["owed"]                    # kept for a few seconds
    sales, _ = await shop.person(permissions=MONEY)
    assert "owed" not in await shop.get(url, sales)                          # never another reader's answer


@pytest.mark.parametrize("path,most", [
    ("overview?period=7d", 57), ("series?measure=sales&period=month", 28), ("series?measure=profit&period=month", 29),
    ("series?measure=jobs_finished&period=month", 13), ("business?period=7d", 37),
    ("business?period=7d&extras=top_services,jobs", 40), ("team?period=7d&extras=hours_weeks", 28), ("mine?period=7d", 11)])
async def test_a_page_costs_the_same_however_many_jobs(shop, path, most):
    from sqlalchemy import event
    engine = shop.db.get_bind()

    async def fill(n):
        for i in range(n):
            o = await sold(shop, f"S{i}", 10, NOW - DAY, due_at=NOW - 2 * DAY, assigned_to_id=shop.owner_id)
            await shop.pay(2, order_id=o, kind="refund")
            await shop.invoice(order_id=o, total=10)

    async def cost():
        seen = []

        def note(conn, cur, statement, *a): seen.append(statement)
        event.listen(engine, "before_cursor_execute", note)
        try:
            await shop.get(f"/api/home/{path}")
        finally:
            event.remove(engine, "before_cursor_execute", note)
        return len(seen)
    await fill(2)
    few = await cost()
    await fill(6)
    many = await cost()
    assert few == many <= most
