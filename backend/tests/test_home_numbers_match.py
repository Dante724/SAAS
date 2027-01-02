"""A number on Home and the list or report it opens are the same number."""
import json
from datetime import timedelta

import pytest
import pytest_asyncio

from backend.models import Account, Appointment, Lead, Part, Sale, StockLevel, Task
from backend.tests.home_shop import NOW, Shop, freeze

TODAY, MONTH0 = "2026-06-10", "2026-06-01"


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    """A shop with one of everything that used to be counted differently somewhere."""
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    s = await Shop(client, db, tenant).open()
    s.b = await s.branch("B")
    s.hand, s.ana = await s.person(name="Ana", permissions={})
    hour, day = timedelta(hours=1), timedelta(days=1)
    for at, n in ((s.main, 1), (s.b, 2)):
        await s.job(at=at, status="new", due_at=NOW - 2 * day, created_at=NOW - hour, assigned_to_id=s.ana)
        await s.job(at=at, status="in_repair", priority=2, due_at=NOW.replace(hour=20), client_msg_unread=2)
        await s.job(at=at, status="waiting_parts", status_entered_at=NOW - 9 * day)
        await s.job(at=at, status="ready", assigned_to_id=s.ana)
        await s.job(at=at, status="a_status_the_shop_deleted")
        await s.job(at=at, status="ready", archived=True, created_at=NOW - hour, due_at=NOW - day)
        await s.job(at=at, status="est_sent", is_estimate=True, created_at=NOW - 3 * day, due_at=NOW - day, priority=1)
        for when in (NOW - hour, NOW - 4 * day, NOW - 40 * day):
            o = await s.finished(when, at=at, price=100 * n, created_at=when - 2 * day)
            await s.pay(60 * n, order_id=o, when=when)
            await s.invoice(order_id=o, total=100 * n, amount_paid=60 * n)
        gone = await s.finished(at=at, status="dropped", price=500, created_at=NOW - 45 * day)
        await s.invoice(order_id=gone, total=500)
        await s.invoice(order_id=await s.finished(NOW - 2 * day, at=at, price=10 * n), total=10 * n, status="draft",
                        sent_at=None)
        await s.invoice(order_id=await s.job(at=at, status="ready"), total=50, credited=50)
        await s.invoice(order_id=await s.job(at=at, status="ready"), total=50, due=NOW + day)
        await s.add(Sale(org_id=s.org_id, location_id=at, sale_number=f"S-{n}", seller_id=s.owner_id, total=30 * n,
                         paid=True, created_at=NOW - hour),
                    Sale(org_id=s.org_id, location_id=at, sale_number=f"S-{n}v", seller_id=s.owner_id, total=99,
                         paid=True, created_at=NOW - hour, voided_at=NOW))
        await s.add(Lead(org_id=s.org_id, location_id=at, name="L", status="new"),
                    Lead(org_id=s.org_id, location_id=at, name="W", status="won"))
        await s.add(Appointment(org_id=s.org_id, location_id=at, scheduled_for=NOW.replace(hour=9), status="scheduled"),
                    Appointment(org_id=s.org_id, location_id=at, scheduled_for=NOW.replace(hour=9), status="canceled"))
    o = await s.finished(price=40)
    await s.pay(25, order_id=o, method="balance")
    await s.pay(15, order_id=o, method="gift_card")
    await s.pay(5, order_id=o, kind="refund")
    await s.add(Task(org_id=s.org_id, title="Call", status="todo", created_by_id=s.owner_id),
                Task(org_id=s.org_id, title="Done", status="done", created_by_id=s.owner_id))
    base = await s.add(Part(org_id=s.org_id, name="Screen", sku="SCR", min_stock=3))
    await s.add(Part(org_id=s.org_id, name="Plenty", sku="PLN", min_stock=1))
    s.low = base
    return s


def _branch(shop, which):
    return {"all": "", "main": shop.main, "b": shop.b}[which]


@pytest.mark.parametrize("which", ["all", "main", "b"])
async def test_job_counts_equal_the_work_order_list(shop, which):
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    jobs = (await shop.home(q=f"?{loc[1:]}"))["jobs"]

    async def n(q):
        return (await shop.get(f"/api/orders?is_estimate=false&{q}{loc}"))["total"]
    for key, q in (("open", "quick=open"), ("new", "group=new"), ("in_progress", "group=in_progress"),
                   ("waiting", "group=pending"), ("ready", "group=ready"), ("overdue", "quick=late"),
                   ("due_today", "quick=due_today"), ("urgent", "quick=urgent"),
                   ("unassigned", "quick=open&assigned_to_id=__none")):
        assert jobs[key] == await n(q) > 0, key
    assert jobs["open"] == sum(jobs[k] for k in ("new", "in_progress", "waiting", "ready"))
    assert jobs["open"] == await n("group=new,in_progress,pending,ready")


@pytest.mark.parametrize("q", [
    "group=ready", "group=new,in_progress", "quick=late", "quick=open", "quick=stuck", "quick=quotes",
    "assigned_to_id=__none&quick=open", "assigned_to_id=ANA&quick=open", "group=closed", "group=dropped",
    f"created_from={MONTH0}&created_to={TODAY}", f"closed_from={MONTH0}&closed_to={TODAY}"])
async def test_a_link_opens_the_same_jobs_on_the_board(shop, q):
    for loc in ("", f"&location_id={shop.b}"):
        q = q.replace("ANA", shop.ana)
        kind = "" if "quotes" in q else "&is_estimate=false"
        rows = await shop.get(f"/api/orders?{q}{kind}{loc}&limit=200")
        board = await shop.get(f"/api/orders/board?{q}{loc}")
        assert sum(c["count"] for c in board["columns"]) == rows["total"] > 0
        cards = {x["id"] for c in board["columns"] for x in c["cards"]}
        ended = ("closed", "dropped")
        want = {o["id"] for o in rows["items"]} if "closed" in q or "dropped" in q else {
            x["id"] for c in board["columns"] if c["group"] not in ended for x in c["cards"]}
        assert cards == want
        if "created" not in q:
            assert cards == {o["id"] for o in rows["items"]}


async def test_workload_equals_each_persons_list(shop):
    home = await shop.home()
    assert sum(w["open"] for w in home["workload"]) == home["jobs"]["open"]
    for w in home["workload"]:
        who = w["employee_id"] or "__none"
        assert w["open"] == (await shop.get(f"/api/orders?quick=open&assigned_to_id={who}"))["total"]
        assert w["overdue"] == (await shop.get(f"/api/orders?quick=late&assigned_to_id={who}"))["total"]


@pytest.mark.parametrize("which", ["all", "main", "b"])
async def test_needs_you_counts_equal_their_lists(shop, which):
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    feed = await shop.feed(q=f"?{loc[1:]}")
    lists = {"overdue": "/api/orders?quick=late", "messages": "/api/orders?quick=messages",
             "ready": "/api/orders?group=ready", "urgent": "/api/orders?quick=urgent",
             "unpaid": "/api/finance/invoices?status=unpaid", "inquiries": "/api/leads?open_only=true"}
    assert set(lists) <= set(feed)
    for key, url in lists.items():
        assert feed[key]["count"] == (await shop.get(url + loc))["total"], key
    low = (await shop.get("/api/catalog/products?low_stock=true"))
    assert feed["lowstock"]["count"] == low["total"] >= 1
    assert shop.low in {i["id"] for i in low["items"]}
    assert feed["tasks"]["count"] == (await shop.get("/api/tasks?status=todo,in_progress"))["total"] == 1


@pytest.mark.parametrize("which", ["all", "main", "b"])
async def test_overdue_invoices_in_the_brief_equal_the_invoice_list(shop, which):
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    brief = await shop.get(f"/api/sense/brief?watchdog=false{loc}")
    got = next(a for a in brief["attention"] if a["key"] == "overdue_invoices")
    page = await shop.get(f"/api/finance/invoices?status=overdue&limit=200{loc}")
    assert got["count"] == page["total"] > 0
    assert got["to"] == "/invoices?status=overdue"
    for key, q in (("stuck", "stuck"), ("cold_quotes", "quotes")):
        line = next(a for a in brief["attention"] if a["key"] == key)
        assert line["count"] == (await shop.get(f"/api/orders?quick={q}{loc}"))["total"] > 0
    assert brief["today"]["due"] == (await shop.get(f"/api/orders?quick=due_today{loc}"))["total"] > 0


@pytest.mark.parametrize("which", ["all", "main", "b"])
@pytest.mark.parametrize("period,start", [("today", TODAY), ("7d", "2026-06-04"), ("30d", "2026-05-12"),
                                          ("month", MONTH0)])
async def test_period_figures_equal_the_reports(shop, which, period, start):
    """Sales and profit: the tile = the line = sales by type = the report. Jobs: the report and the list."""
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    rng = f"date_from={start}&date_to={TODAY}{loc}"

    async def line(measure):
        got = await shop.get(f"/api/home/series?measure={measure}&period={period}{loc}")
        assert (got["from"], got["to"]) == (start, TODAY)
        assert round(sum(p["value"] for p in got["points"]), 2) == got["total"], measure
        assert round(sum(p["value"] for p in got["previous_points"]), 2) == got["previous_total"], measure
        return got
    sales, profit, jobs = [await line(m) for m in ("sales", "profit", "jobs_finished")]
    total = (await shop.get(f"/api/reports/total-profit?{rng}"))["totals"]
    assert sales["total"] == total["revenue"] > 0
    done = await shop.get(f"/api/reports/run/wo_closed?{rng}")
    assert jobs["total"] == done["row_count"] == (await shop.get(
        f"/api/orders?closed_from={start}&closed_to={TODAY}{loc}"))["total"] > 0

    page = await shop.get(f"/api/home/business?period={period}{loc}")
    assert page["sales_types"]["total"] == sales["total"]
    assert round(sum(r["amount"] for r in page["sales_types"]["rows"]), 2) == sales["total"]
    assert (page["profit"]["value"], page["profit"]["previous"]) == (profit["total"], profit["previous_to_date"])
    pnl = await shop.get(f"/api/finance/pnl?{rng}")
    assert pnl["net_profit"] == profit["total"]
    team = await shop.get(f"/api/home/team?period={period}{loc}")
    rep = await shop.get(f"/api/reports/run/technicians?{rng}&basis=earned")
    assert {p["name"]: p["sales"] for p in team["people"] if p["sales"]} | (
        {"Unassigned": team["unassigned"]["sales"]}) == {r[0]: r[2] for r in rep["rows"]}
    # one meaning of finished: the people and nobody's jobs are the shop's, and each count is its list's
    top = (await shop.get(f"/api/home/overview?period={period}{loc}"))["jobs_finished"]
    assert top["value"] == jobs["total"] == sum(x["finished"] for x in [*team["people"], team["unassigned"]])
    assert top["previous"] == jobs["previous_to_date"] and top["to"] == jobs["list_to"]
    assert (team["from"], team["to"]) == (start, TODAY) and "technicians" in team["report_to"]
    for x in [{**top, "finished": top["value"], "finished_to": top["to"]}, *team["people"], team["unassigned"]]:
        q = x["finished_to"].split("?")[1].replace("assignee=", "assigned_to_id=")
        assert x["finished"] == (await shop.get(f"/api/orders?{q}{loc}"))["total"]

    home = await shop.home(q=f"?{loc[1:]}")
    if period == "today":
        assert home["today"]["revenue"] == sales["total"]
    if period == "month":
        assert home["monthly"]["revenue"] == sales["total"] and home["monthly"]["work_orders_won"] == jobs["total"]


@pytest.mark.parametrize("which", ["all", "main", "b"])
async def test_what_is_open_and_owed_equals_home_and_the_lists(shop, which):
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    got = await shop.get(f"/api/home/overview?period=month{loc}")
    home = await shop.home(q=f"?{loc[1:]}")
    assert {k: got["jobs"][k] for k in ("open", "urgent", "in_progress", "ready")} == {
        k: home["jobs"][k] for k in ("open", "urgent", "in_progress", "ready")}
    for stage in got["jobs"]["stages"]:
        assert stage["count"] == (await shop.get(f"/api/orders?group={stage['group']}{loc}"))["total"] > 0
    assert got["to_collect"]["amount"] == home["kpis"]["receivables"] > 0
    for key, n in (("unpaid", "invoices"), ("overdue", "overdue_invoices")):
        assert got["to_collect"][n] == (await shop.get(f"/api/finance/invoices?status={key}{loc}"))["total"] > 0
    owed = (await shop.get(f"/api/home/business?period=month{loc}"))["owed"]
    assert owed["total"] == got["to_collect"]["amount"]
    assert round(sum(b["amount"] for b in owed["buckets"]) + owed["not_invoiced"]["amount"], 2) == owed["total"]
    assert owed["not_invoiced"]["amount"] >= 0


async def test_finished_is_by_closing_day_and_money_by_the_day_earned(shop):
    """Billed last month, closed this week: this week's job, last month's sale."""
    before = {m: (await shop.get(f"/api/home/series?measure={m}&period=7d"))["total"] for m in ("sales", "jobs_finished")}
    o = await shop.finished(NOW - timedelta(days=1), created_at=NOW - timedelta(days=40), price=70, assigned_to_id=shop.ana)
    await shop.invoice(order_id=o, total=70, sent_at=NOW - timedelta(days=35), created_at=NOW - timedelta(days=35))
    team = await shop.get("/api/home/team?period=7d")
    ana = next(p for p in team["people"] if p["id"] == shop.ana)
    assert (ana["finished"], ana["sales"], ana["turnaround_hours"]) == (1, 0, 39 * 24)
    mine = await shop.get("/api/home/mine?period=7d", shop.hand)
    assert mine["finished"]["value"] == 1 and {p["date"]: p["value"] for p in mine["points"]}["2026-06-09"] == 1
    after = {m: (await shop.get(f"/api/home/series?measure={m}&period=7d"))["total"] for m in ("sales", "jobs_finished")}
    assert after == {"sales": before["sales"], "jobs_finished": before["jobs_finished"] + 1}


async def test_turnaround_equals_business_insights(shop):
    for when in (1, 3):
        await shop.finished(NOW - timedelta(days=when), created_at=NOW - timedelta(days=when, hours=10 * when),
                            assigned_to_id=shop.ana)
    got = {p["id"]: p for p in (await shop.get("/api/home/team?period=7d"))["people"]}[shop.ana]
    assert got["turnaround_hours"] == 20
    page = (await shop.get("/api/analytics/technician-productivity?days=7"))["technicians"]
    assert got["finished"] == next(t["jobs_closed"] for t in page if t["technician"] == "Ana") == 2


async def test_appointments_today_equal_the_day_list(shop):
    for at in ("", shop.main, shop.b):
        loc = f"&location_id={at}" if at else ""
        day = await shop.get(f"/api/appointments?date_str={TODAY}{loc}")
        rows = day["items"] if isinstance(day, dict) else day
        assert (await shop.home(q=f"?{loc[1:]}"))["appointments"]["today"] == len(
            [a for a in rows if a["status"] != "canceled"]) > 0


async def test_payments_received_needs_the_money_right_and_the_whole_shop(shop):
    url = f"/api/reports/run/payments_received?date_from={TODAY}&date_to={TODAY}"
    plain, _ = await shop.person(permissions={"can_view_reports": True})
    await shop.get(url, plain, 403)
    own, _ = await shop.person(permissions={"can_view_finance": True, "can_view_reports": True}, order_scope="own")
    await shop.get(url, own, 403)
    two, _ = await shop.person(permissions={"can_view_finance": True, "can_view_reports": True},
                               location_scope="selected", location_ids=json.dumps([shop.b]))
    assert (await shop.get(url, two))["total"] == (await shop.home(two))["today"]["paid"] > 0


async def test_unknown_filters_are_refused(shop):
    await shop.get("/api/orders?group=nonsense", status=422)
    await shop.get("/api/home/overview?period=year", status=422)
