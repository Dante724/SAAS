"""An invoice is overdue from the day after its last day to pay, on its branch's calendar, and every
screen that says so agrees: To collect, the Invoices list, "needs you", the brief and the reminders."""
import json
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import Invoice, InvoiceOrder, Order, Organisation
from backend.services import sense_agents
from backend.services.dates import now_utc
from backend.tests.home_shop import Shop, freeze

MONEY = {"can_view_finance": True, "can_view_balance": True, "can_view_reports": True, "can_view_invoices": True,
         "can_view_item_prices": True}


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    return await Shop(client, db, tenant).open()


async def _says(shop, q: str = "", H=None) -> dict:
    """{screen: how many invoices it calls overdue}, and the ages of Business."""
    home = await shop.get("/api/home/overview?period=30d" + q, H)
    owed = (await shop.get("/api/home/business?period=30d" + q, H))["owed"]
    out = {"home": home["to_collect"]["overdue_invoices"], "business": owed["overdue_invoices"],
           "list": (await shop.get("/api/finance/invoices?status=overdue" + q, H))["total"]}
    unpaid = (await shop.get("/api/finance/invoices?status=unpaid" + q, H))["items"]
    out["days"] = sum(i["days_late"] > 0 for i in unpaid)
    if H is None:
        brief = await shop.get("/api/sense/brief?watchdog=false" + q)
        out["brief"] = sum(a["count"] for a in brief["attention"] if a["key"] == "overdue_invoices")
    assert len(set(out.values())) == 1, out
    return {"overdue": out["home"], "ages": {b["key"]: b["invoices"] for b in owed["buckets"] if b["invoices"]}}


PICKED = datetime(2026, 6, 10)                       # 10 June, chosen on the invoice form
MOMENT = datetime(2026, 6, 11, 3, 0, 0, 5)           # 10 June 20:00 in Los Angeles, worked out by the app


@pytest.mark.parametrize("due", [PICKED, MOMENT])
@pytest.mark.parametrize("now,late", [
    (datetime(2026, 6, 10, 2), 0),             # 9 June, 19:00 in the shop
    (datetime(2026, 6, 10, 19), 0),            # 10 June, noon
    (datetime(2026, 6, 11, 6, 59), 0),         # 10 June, a minute to midnight
    (datetime(2026, 6, 11, 7), 1),             # 11 June
    (datetime(2026, 6, 18, 6, 59), 7),
    (datetime(2026, 6, 18, 7), 8)])
async def test_overdue_starts_the_day_after(shop, monkeypatch, due, now, late):
    cy = await shop.customer()
    await shop.invoice(client_id=cy, total=50, due=due)
    freeze(monkeypatch, now)
    age = "not_due" if not late else "1_7" if late <= 7 else "8_14"
    assert await _says(shop) == {"overdue": int(late > 0), "ages": {age: 1}}
    one = (await shop.get("/api/finance/invoices"))["items"][0]
    assert one["days_late"] == late == (await shop.get(f"/api/finance/invoices/{one['id']}"))["days_late"]
    org = await shop.db.get(Organisation, shop.org_id)
    for wait in (1, 7, 8):
        got = await sense_agents._candidates(shop.db, org, "collections", {"wait_days": wait}, now)
        assert len(got) == (late >= wait), wait


@pytest.mark.parametrize("due", [PICKED, datetime(2026, 6, 10, 8, 0, 0, 5)])
async def test_a_branch_goes_by_its_own_calendar(shop, monkeypatch, due):
    """Tokyo is a day ahead: overdue there while the shop's own branch still has the whole day."""
    tokyo = await shop.branch("Tokyo", "Asia/Tokyo")
    for at in (shop.main, tokyo):
        await shop.invoice(order_id=await shop.finished(price=50, at=at), total=50, due=due)
    freeze(monkeypatch, datetime(2026, 6, 10, 14, 59))         # 10 June 23:59 there
    assert (await _says(shop))["overdue"] == 0
    freeze(monkeypatch, datetime(2026, 6, 10, 15))             # 11 June there, 10 June 08:00 here
    assert (await _says(shop))["overdue"] == 1
    assert (await _says(shop, f"&location_id={tokyo}"))["overdue"] == 1
    assert (await _says(shop, f"&location_id={shop.main}"))["overdue"] == 0


async def test_an_invoice_made_on_closing_is_due_on_a_day(shop, monkeypatch):
    """Kept as a day, like one picked by hand, so every screen shows the same one."""
    from backend.services.invoicing import auto_draft_on_close
    freeze(monkeypatch, datetime(2026, 6, 11, 3))              # 10 June, 20:00 in the shop
    org = await shop.db.get(Organisation, shop.org_id)
    org.auto_draft_invoice_on_close, org.default_due_days = True, 14
    o = await shop.db.get(Order, await shop.finished(price=50, when=now_utc()))
    inv = await auto_draft_on_close(shop.db, o)
    assert inv.due_at == datetime(2026, 6, 24)


async def test_an_invoice_for_two_branches_is_in_both(shop):
    b2, b3 = await shop.branch("B2"), await shop.branch("B3")
    cy = await shop.customer()
    a, b = await shop.finished(price=100, client_id=cy), await shop.finished(price=60, client_id=cy, at=b2)
    inv = await shop.invoice(order_id=a, client_id=cy, total=160)
    await shop.add(InvoiceOrder(invoice_id=inv, order_id=a), InvoiceOrder(invoice_id=inv, order_id=b))
    await shop.invoice(client_id=cy, total=70)                 # for no job: the whole shop's alone

    async def counts(H=None, loc=""):
        q = f"&location_id={loc}" if loc else ""
        home = (await shop.get("/api/home/overview?period=30d" + q, H))["to_collect"]
        unpaid = (await shop.get("/api/finance/invoices?status=unpaid" + q, H))["total"]
        feed = (await shop.feed(H, "?" + q[1:])).get("unpaid", {}).get("count", 0)
        assert home["invoices"] == unpaid == feed
        assert home["overdue_invoices"] == (await _says(shop, q, H))["overdue"] == unpaid
        return home["amount"], unpaid
    assert await counts() == (230, 2)
    assert await counts(loc=shop.main) == (100, 1)
    assert await counts(loc=b2) == (60, 1)
    assert await counts(loc=b3) == (0, 0)
    for places, want in (([b2, b3], (60, 1)), ([b2], (60, 1)), ([shop.main, b2], (160, 1))):
        H, _ = await shop.person(location_scope="selected", location_ids=json.dumps(places), permissions=MONEY)
        assert await counts(H) == want, places
    rows = (await shop.db.execute(select(Invoice.id).where(Invoice.org_id == shop.org_id))).scalars().all()
    assert (await shop.get("/api/finance/invoices"))["total"] == len(rows) == 2


async def test_days_late_do_not_depend_on_the_time_of_day(shop, monkeypatch):
    await shop.invoice(client_id=await shop.customer(), total=50, due=PICKED)
    for hour in (7, 19, 30):
        freeze(monkeypatch, datetime(2026, 6, 17) + timedelta(hours=hour))         # all of 17 June
        assert (await _says(shop))["ages"] == {"1_7": 1}


async def test_days_late_is_nothing_where_nothing_is_owed(shop):
    """Exactly the overdue list's invoices have days."""
    cy = await shop.customer()
    for status, paid, job in (("draft", 0, None), ("canceled", 0, None), ("paid", 50, None), ("issued", 50, None),
                              ("issued", 0, "dropped"), ("issued", 0, None), ("partial", 20, "done")):
        o = await shop.finished(status=job, client_id=cy) if job else None
        await shop.invoice(client_id=cy, total=50, due=PICKED - timedelta(days=5), status=status, amount_paid=paid, order_id=o)
    rows = (await shop.get("/api/finance/invoices"))["items"]
    late = {i["id"] for i in (await shop.get("/api/finance/invoices?status=overdue"))["items"]}
    assert len(rows) == 7 and len(late) == 2 and {i["id"] for i in rows if i["days_late"]} == late


async def test_a_role_that_cannot_see_a_status_counts_what_its_list_shows(shop):
    """An invoice whose only job sits in a hidden status is in nobody's count for that role."""
    cy = await shop.customer()
    await shop.invoice(order_id=await shop.finished(price=100, client_id=cy), total=100, client_id=cy, due=datetime(2026, 6, 1))
    await shop.invoice(order_id=await shop.job(price=70, status="ready", client_id=cy), total=70, client_id=cy,
                       due=datetime(2026, 6, 1))
    H, _ = await shop.person(permissions=MONEY, hidden_status_keys=json.dumps(["ready"]))
    assert (await _says(shop))["overdue"] == 2 and (await _says(shop, H=H))["overdue"] == 1
    got = (await shop.get("/api/home/overview?period=30d", H))["to_collect"]
    assert (got["amount"], got["invoices"], got["overdue_amount"]) == (100, 1, 100)
    assert (await shop.feed(H))["unpaid"]["count"] == 1
