"""What sales were made of: labour, parts, the counter and the rest add up to net sales to the cent, on
the day each sale was earned, and the reports Home opens show the same amounts."""
import random
from datetime import timedelta

import pytest
import pytest_asyncio

from backend.models import ClientReturn, ClientReturnLine, CreditNote, Part, Refund, Sale
from backend.services import revenue
from backend.services.sales_mix import sales_mix
from backend.tests.home_shop import NOW, Shop, freeze

DAY = timedelta(days=1)
WINDOW = (NOW - 7 * DAY, NOW)
DATES = "date_from=2026-06-04&date_to=2026-06-10"


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    return await Shop(client, db, tenant).open()


async def mix(shop, places=None, window=WINDOW):
    got = (await sales_mix(shop.db, shop.org_id, [window], places))[0]
    want = (await revenue.net_sales(shop.db, shop.org_id, *window, places))["revenue"]
    assert round(sum(got["types"].values()), 2) == want == got["net"]["revenue"]
    return got


async def run(shop, key, basis="earned", H=None):
    r = await shop.get(f"/api/reports/run/{key}?{DATES}&basis={basis}", H)
    return r, {row[0]: row for row in r["rows"]}


async def test_by_hand(shop):
    """Job 1: screen repair 100 and a screen 60 (cost 20), 10% tax, a 16 coupon: 144, so 90 and 54.
    36 of it is refunded before tax: 22.50 off labour, 13.50 off parts.
    Job 2: a 50 repair and a 10 fee. Job 3, dropped: billed 100, kept 30, all labour. Counter: 40 less a
    5 return. An invoice with no job: 25. A 6 credit note on job 2's invoice: 5 off labour, 1 off the fee."""
    a = await shop.finished(NOW - DAY)
    await shop.line(a, "Screen repair", 100, tax=10)
    await shop.line(a, "Screen", 60, tax=10, part=True, cost_price=20)
    await shop.line(a, "Coupon SPRING", -16, tax=10, line_type="fee", kind="custom", line_role="coupon")
    await shop.pay(158.4, order_id=a)
    await shop.pay(39.6, order_id=a, kind="refund")
    b = await shop.finished(NOW - DAY, price=50)
    await shop.line(b, "Rush", 10, line_type="fee", kind="custom")
    inv = await shop.invoice(order_id=b, total=60, credited=6)
    await shop.add(CreditNote(org_id=shop.org_id, invoice_id=inv, status="issued", subtotal=6, total=6, issued_at=NOW))
    c = await shop.finished(NOW - DAY, price=100, status="dropped")
    await shop.pay(30, order_id=c)
    await shop.add(Sale(org_id=shop.org_id, location_id=shop.main, sale_number="S1", seller_id=shop.owner_id,
                        total=40, total_cost=15, paid=True, created_at=NOW - DAY))
    await shop.add(Refund(org_id=shop.org_id, account_id=await shop.cashbox(), amount=5, created_at=NOW - DAY))
    await shop.invoice(total=25, subtotal=25, issued_at=NOW - DAY)
    got = await mix(shop)
    assert got["types"] == {"labour": 67.5 + 45 + 30, "parts": 40.5, "counter": 35, "other": 25 + 9}
    assert got["cost"]["parts"] == 20
    assert {n: (round(r["amount"], 2), len(r["jobs"])) for n, r in got["items"]["labour"].items()} == {
        "Screen repair": (67.5, 1), "Fix": (75, 2)}


async def test_many_windows_at_once_equal_each_alone(shop):
    """A year drawn by the week reads over a hundred windows in one pass, off running totals."""
    rnd = random.Random(7)
    b = await shop.branch("B")
    for n in range(40):
        at, when = rnd.choice([shop.main, b]), NOW - rnd.randint(-5, 24 * 40) * timedelta(hours=1)
        o = await shop.finished(when, at=at, status=rnd.choice(["done", "done", "dropped"]), price=rnd.randint(500, 9999) / 100,
                                created_at=NOW - 60 * DAY)
        await shop.line(o, "P", rnd.randint(100, 999) / 100, part=True, tax=8.25, cost_price=rnd.randint(1, 99) / 100)
        if n % 3 == 0:
            await shop.pay(20, order_id=o, when=when)
            await shop.pay(rnd.randint(1, 19), order_id=o, kind="refund", when=when + rnd.randint(0, 9) * DAY)
    edge = NOW - 3 * DAY
    await shop.finished(edge, price=11.11)                       # on the very edge of two windows
    windows = [(None, None), (NOW - 20 * DAY, None), (None, NOW - 20 * DAY), (edge, NOW), (NOW - 9 * DAY, edge),
               (edge, edge), (NOW, NOW - DAY), (NOW - 90 * DAY, NOW - 80 * DAY),
               *[(NOW - a * DAY, NOW - (a - 7) * DAY) for a in range(7, 49, 7)]]
    for places in (None, b, [shop.main, b]):
        jobs, back = [{} for _ in windows], [{} for _ in windows[:3]]
        many = await revenue.net_sales_windows(shop.db, shop.org_id, windows, places, jobs=jobs, refunds=back)
        for w, got, mine in zip(windows, many, jobs):
            alone: dict = {}
            assert got == await revenue.net_sales(shop.db, shop.org_id, *w, places, jobs=alone), (places, w)
            assert mine == alone and got["jobs_count"] == len(alone)
        assert round(sum(back[0].values()), 2) == many[0]["refunds"] > 0


async def test_the_reports_add_up_to_the_types(shop):
    a = await shop.finished(NOW - DAY, created_at=NOW - 60 * DAY, price=80)          # taken in long before
    await shop.line(a, "Battery", 33.33, part=True, cost_price=10, tax=7)
    await shop.pay(20, order_id=a)
    await shop.pay(7.77, order_id=a, kind="refund")
    b = await shop.job(status="in_repair", price=45)                                 # billed before it is done
    await shop.invoice(order_id=b, total=45, sent_at=NOW - DAY)
    await shop.job(status="ready", price=999)                                        # not earned yet
    await shop.finished(NOW - 20 * DAY, price=500, created_at=NOW - 60 * DAY)
    await shop.add(Sale(org_id=shop.org_id, location_id=shop.main, sale_number="S1", seller_id=shop.owner_id,
                        total=40, paid=True, created_at=NOW - DAY))
    types = (await mix(shop, window=(NOW - 7 * DAY + timedelta(hours=12), NOW)))["types"]
    for key, kind in (("provided_services", "labour"), ("sold_products", "parts")):
        r, rows = await run(shop, key)
        assert round(sum(x[2] for x in rows.values()), 2) == pytest.approx(types[kind], abs=0.011)
        assert r["basis"] == "earned" and "first billed" in r["basis_note"]
    # as before when not asked: the jobs taken in, ready or closed, and what the counter sold
    r, rows = await run(shop, "provided_services", "created")
    assert r["basis"] == "created" and rows["Fix"][2] == 999
    assert (await shop.get(f"/api/reports/run/provided_services?{DATES}"))["rows"] == r["rows"]


async def test_goods_back_on_the_shelf(shop):
    part = await shop.add(Part(org_id=shop.org_id, name="Screen", sku="S"))
    a = await shop.finished(NOW - DAY)
    await shop.line(a, "Screen", 120, part=True, qty=3, cost_price=10, ref_id=part)
    await shop.pay(120, order_id=a)
    ret = await shop.add(ClientReturn(org_id=shop.org_id, order_id=a, location_id=shop.main))
    await shop.add(ClientReturnLine(return_id=ret, part_id=part, qty=1, restock=True))
    await shop.pay(40, order_id=a, kind="refund")
    _, rows = await run(shop, "sold_products")
    assert rows["Screen"][1:5] == [2, 80, 20, 60]
    assert (await mix(shop))["types"]["parts"] == 80


async def test_technicians_match_business_and_analytics(shop):
    _, ana = await shop.person(name="Ana")
    _, ben = await shop.person(name="Ben")
    a = await shop.finished(NOW - DAY, price=100, assigned_to_id=ana, created_at=NOW - 50 * DAY)
    await shop.line(a, "Screen", 50, part=True, cost_price=20, technician_id=ben)
    await shop.finished(NOW - DAY, price=70, assigned_to_id=ben)
    await shop.finished(NOW - DAY, price=5)
    await shop.finished(NOW - DAY, price=900, assigned_to_id=ben, status="dropped")
    _, rows = await run(shop, "technicians")
    assert rows == {"Ana": ["Ana", 1, 150, 130], "Ben": ["Ben", 1, 70, 70], "Unassigned": ["Unassigned", 1, 5, 5]}
    page = (await shop.get("/api/analytics/technician-productivity?days=7"))["technicians"]
    assert {t["technician"]: (t["jobs_closed"], t["revenue"]) for t in page} == {n: (r[1], r[2]) for n, r in rows.items()}


async def test_a_branch_and_a_person_see_their_own(shop):
    b = await shop.branch("B")
    hand, ana = await shop.person(name="Ana", order_scope="own", permissions={"can_view_reports": True})
    await shop.finished(NOW - DAY, price=10)
    await shop.finished(NOW - DAY, price=20, at=b)
    mine = await shop.finished(NOW - DAY, price=40, at=b, assigned_to_id=ana)
    await shop.pay(40, order_id=mine)
    await shop.pay(10, order_id=mine, kind="refund")
    assert (await mix(shop, b))["types"]["labour"] == 50
    assert (await mix(shop, shop.main))["types"]["labour"] == 10
    _, rows = await run(shop, "provided_services", H=hand)
    assert rows["Fix"][2] == 30


async def test_an_export_says_which_dates_it_uses(shop):
    import io

    import openpyxl
    await shop.finished(NOW - DAY, price=10)
    r = await shop.client.get(f"/api/reports/export/provided_services?{DATES}&basis=earned", headers=shop.owner)
    sheet = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert "first billed" in sheet["A3"].value and sheet["A4"].value == "Service"
    await shop.get(f"/api/reports/run/provided_services?{DATES}&basis=nope", status=422)
