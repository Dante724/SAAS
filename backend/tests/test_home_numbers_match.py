"""A number on Home and the list or report it opens are the same number."""
import json
from datetime import timedelta

import pytest
import pytest_asyncio

from backend.models import Account, Appointment, Feedback, Lead, Part, Sale, StockLevel, Task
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
@pytest.mark.parametrize("period,start", [("today", TODAY), ("7d", "2026-06-04"), ("month", MONTH0)])
async def test_period_figures_equal_the_reports(shop, which, period, start):
    at = _branch(shop, which)
    loc = f"&location_id={at}" if at else ""
    got = await shop.get(f"/api/home/period?period={period}{loc}")
    assert (got["from"], got["to"]) == (start, TODAY)
    rng = f"date_from={start}&date_to={TODAY}{loc}"

    async def rep(key):
        return await shop.get(f"/api/reports/run/{key}?{rng}")
    made, done, paid = await rep("wo_created"), await rep("wo_closed"), await rep("payments_received")
    assert got["jobs_created"]["value"] == made["row_count"] == (await shop.get(
        f"/api/orders?is_estimate=false&created_from={start}&created_to={TODAY}{loc}"))["total"]
    assert got["jobs_finished"]["value"] == done["row_count"] == (await shop.get(
        f"/api/orders?closed_from={start}&closed_to={TODAY}{loc}"))["total"] > 0
    assert got["paid"]["value"] == paid["total"] > 0
    assert sum(r[-1] for r in paid["rows"]) == pytest.approx(paid["total"])
    total = await shop.get(f"/api/reports/total-profit?{rng}")
    assert got["sales"]["value"] == total["totals"]["revenue"] > 0

    home = await shop.home(q=f"?{loc[1:]}")
    if period == "today":
        assert home["today"]["revenue"] == got["sales"]["value"] and home["today"]["paid"] == got["paid"]["value"]
        assert home["today"]["work_orders"] == got["jobs_created"]["value"]
    if period == "month":
        assert home["monthly"]["revenue"] == got["sales"]["value"] and home["monthly"]["paid"] == got["paid"]["value"]
        assert home["monthly"]["work_orders_won"] == got["jobs_finished"]["value"]
        assert home["monthly"]["avg_work_order"] == got["average_job"]["value"]


async def test_the_period_before_is_the_same_length_to_the_same_hour(shop):
    yesterday = NOW - timedelta(days=1)
    await shop.pay(7, order_id=await shop.job(), when=yesterday - timedelta(minutes=5))
    await shop.pay(1000, order_id=await shop.job(), when=yesterday + timedelta(minutes=5))      # later than now, yesterday
    got = await shop.get("/api/home/period?period=today")
    assert got["previous"] == {"from": "2026-06-09", "to": "2026-06-09"} and got["paid"]["previous"] == 7
    week = await shop.get("/api/home/period?period=7d")
    assert week["previous"] == {"from": "2026-05-28", "to": "2026-06-03"}
    month = await shop.get("/api/home/period?period=month")
    assert month["previous"] == {"from": "2026-05-01", "to": "2026-05-10"}


async def test_turnaround_equals_business_insights(shop):
    for when in (1, 3):
        await shop.finished(NOW - timedelta(days=when), created_at=NOW - timedelta(days=when, hours=10 * when))
    from backend.services import home
    w = home.period_windows("7d", "America/Los_Angeles")
    got = await shop.get("/api/home/period?period=7d")
    rep = await shop.get("/api/analytics/business-insights?days=7")
    assert str(w["from"]) == got["from"]
    assert got["turnaround_hours"]["value"] == rep["avg_turnaround_hours"]


async def test_appointments_today_equal_the_day_list(shop):
    for at in ("", shop.main, shop.b):
        loc = f"&location_id={at}" if at else ""
        day = await shop.get(f"/api/appointments?date_str={TODAY}{loc}")
        rows = day["items"] if isinstance(day, dict) else day
        assert (await shop.home(q=f"?{loc[1:]}"))["appointments"]["today"] == len(
            [a for a in rows if a["status"] != "canceled"]) > 0


async def test_rating_equals_the_feedback_page(shop):
    assert (await shop.get("/api/home/period?period=month"))["rating"] is None        # nobody has rated
    o = await shop.finished()
    await shop.add(*[Feedback(org_id=shop.org_id, order_id=o, system="five_point", rating=r, token=f"t{r}",
                              submitted_at=NOW - timedelta(days=3)) for r in (5, 4)],
                   Feedback(org_id=shop.org_id, order_id=o, system="five_point", rating=1, token="old",
                            submitted_at=NOW - timedelta(days=200)))
    got = (await shop.get("/api/home/period?period=month"))["rating"]
    page = await shop.get(f"/api/feedback/list?date_from={got['from']}&date_to={got['to']}")
    assert got["average"] == page["avg_five_point"] == 4.5 and got["count"] == 2


async def test_period_hides_what_the_role_may_not_see(shop):
    got = await shop.get("/api/home/period?period=month", shop.hand)
    assert got["jobs_finished"]["value"] > 0
    for key in ("sales", "paid", "refunds", "average_job", "turnaround_hours", "rating"):
        assert got[key] is None, key
    money, _ = await shop.person(permissions={"can_view_finance": True})
    got = await shop.get("/api/home/period?period=month", money)
    assert got["paid"]["value"] > 0 and got["sales"] is None             # sales opens Reports
    own, _ = await shop.person(permissions={"can_view_finance": True, "can_view_reports": True}, order_scope="own")
    got = await shop.get("/api/home/period?period=month", own)
    assert got["paid"] is None and got["jobs_finished"]["value"] == 0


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
    await shop.get("/api/home/period?period=year", status=422)
