"""P3-08: Marketing report — jobs, revenue and profit per source and campaign, spend and cost per job.

- the figures are Job profitability's (services/profit), grouped by each job's recorded source;
- counter sales are not jobs: left out, so the totals stay Job profitability's;
- spend entered per month gives cost per paying job; months outside the period, in the shop's own
  dates, don't count;
- adding or removing spend needs "Record expenses";
- profit only with "See profit" (greyed with the reason otherwise); the report needs the
  Job profitability right;
- migration mk03, safe downgrade.
"""
import sqlite3
import uuid
from datetime import date

from sqlalchemy import select

from backend.models import Organisation, Sale
from backend.services.dates import now_utc
from backend.tests.test_p1_clients import shop  # noqa: F401 — fixture
from backend.tests.test_tk01_migration import _alembic


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _job(client, h, *, price, cost, source=None, campaign=None, close=True):
    cid = (await client.post("/api/clients", json={"name": "Cust", **({"source": source} if source else {})},
                             headers=h)).json()["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": await _loc(client, h),
                                                "complaint": "fix"}, headers=h)).json()
    await client.post(f"/api/orders/{o['id']}/lines", json={
        "line_type": "part", "kind": "product", "description": "Part", "qty": 1, "unit_price": price,
        "cost_price": cost}, headers=h)
    if campaign:
        r = await client.put(f"/api/marketing/source/order/{o['id']}", headers=h,
                             json={"source": source, "campaign": campaign})
        assert r.status_code == 200, r.text
    if close:
        r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": "closed"}, headers=h)
        assert r.status_code == 200, r.text
    return o["id"]


def _src(rep, name):
    return next(r for r in rep["sources"] if r["source"] == name)


async def _report(client, h, **params):
    r = await client.get("/api/marketing/report", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def test_jobs_revenue_and_profit_per_source_and_campaign(client, tenant):
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    await _job(client, tenant, price=50, cost=10, source="Yelp")
    await _job(client, tenant, price=200, cost=50, source="Google Maps", campaign="Spring")
    await _job(client, tenant, price=40, cost=0)
    await _job(client, tenant, price=999, cost=1, source="Yelp", close=False)       # open: not counted
    rep = await _report(client, tenant)
    yelp = _src(rep, "Yelp")
    assert (yelp["jobs"], yelp["revenue"], yelp["profit"]) == (2, 150, 110)
    assert yelp["campaigns"] == []
    gm = _src(rep, "Google Maps")
    assert (gm["jobs"], gm["revenue"], gm["profit"]) == (1, 200, 150)
    assert [c["campaign"] for c in gm["campaigns"]] == ["Spring"] and gm["campaigns"][0]["profit"] == 150
    assert rep["sources"][-1]["source"] == "Not recorded" and rep["sources"][-1]["revenue"] == 40
    assert rep["sources"][0]["source"] == "Google Maps"                               # biggest first
    assert rep["totals"]["jobs"] == 4 and rep["profit_locked"] is None


async def test_the_totals_are_job_profitabilitys(client, tenant):
    await _job(client, tenant, price=120, cost=45, source="Yelp")
    await _job(client, tenant, price=80, cost=20, source="Referral")
    rep = await _report(client, tenant)
    jp = (await client.get("/api/reports/job-profitability", headers=tenant)).json()["totals"]
    assert rep["totals"]["revenue"] == jp["revenue"] and rep["totals"]["profit"] == jp["margin"]
    assert rep["totals"]["jobs"] == jp["jobs"]


async def test_counter_sales_are_not_counted_as_jobs(client, tenant, db):
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    cid = (await client.post("/api/clients", json={"name": "Buyer", "source": "Instagram"}, headers=tenant)).json()["id"]
    org = (await db.execute(select(Organisation))).scalars().first()
    db.add(Sale(org_id=org.id, location_id=await _loc(client, tenant), sale_number=f"S-{uuid.uuid4().hex[:5]}",
                seller_id=org.owner_id, client_id=cid, total=60, total_cost=25, tax=0, paid=True))
    await db.commit()
    rep = await _report(client, tenant)
    assert [r["source"] for r in rep["sources"]] == ["Yelp"]
    jp = (await client.get("/api/reports/job-profitability", headers=tenant)).json()["totals"]
    assert (rep["totals"]["jobs"], rep["totals"]["revenue"]) == (jp["jobs"], jp["revenue"]) == (1, 100)


async def test_spend_gives_cost_per_job_and_only_counts_months_in_the_period(client, tenant):
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    await _job(client, tenant, price=100, cost=30, source="Google Maps", campaign="Spring")
    month = now_utc().strftime("%Y-%m")
    for body in ({"month": month, "source": "Yelp", "amount": 60},
                 {"month": month, "source": "Google Maps", "campaign": "Spring", "amount": 45.5},
                 {"month": "2020-01", "source": "Yelp", "amount": 1000}):
        r = await client.post("/api/marketing/spend", headers=tenant, json=body)
        assert r.status_code == 201, r.text
    rep = await _report(client, tenant)
    yelp = _src(rep, "Yelp")
    assert (yelp["spend"], yelp["cost_per_job"]) == (60, 30)
    gm = _src(rep, "Google Maps")
    assert gm["campaigns"][0]["spend"] == 45.5 and gm["campaigns"][0]["cost_per_job"] == 45.5
    assert rep["totals"]["spend"] == 105.5
    items = (await client.get("/api/marketing/spend", headers=tenant)).json()["items"]
    assert {i["month"] for i in items} == {month}


async def test_cost_per_job_counts_only_jobs_that_brought_in_money(client, tenant):
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    await _job(client, tenant, price=0, cost=10, source="Yelp")          # a free warranty job
    r = await client.post("/api/marketing/spend", headers=tenant,
                          json={"month": now_utc().strftime("%Y-%m"), "source": "Yelp", "amount": 80})
    assert r.status_code == 201
    yelp = _src(await _report(client, tenant), "Yelp")
    assert (yelp["jobs"], yelp["paying_jobs"], yelp["cost_per_job"]) == (2, 1, 80)


async def _spend_rows(db, *months):
    from backend.models import MarketingSpend
    org = (await db.execute(select(Organisation))).scalars().first()
    for m in months:
        db.add(MarketingSpend(org_id=org.id, month=m, source="Yelp", amount=10))
    await db.commit()
    return org.id


async def test_a_shop_west_of_utc_gets_only_its_own_months_spend(tenant, db):
    from backend.routers.reports import _report_window
    from backend.services.marketing_report import spend_in
    org = await _spend_rows(db, date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1))
    tz = "America/New_York"
    df, dt = _report_window("2026-11-01", "2026-11-30", tz)        # ends 05:00 UTC on Dec 1
    assert [s.month for s in await spend_in(db, org, df, dt, tz)] == [date(2026, 11, 1)]


async def test_a_shop_east_of_utc_gets_only_its_own_months_spend(tenant, db):
    from backend.routers.reports import _report_window
    from backend.services.marketing_report import spend_in
    org = await _spend_rows(db, date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1))
    tz = "Asia/Tokyo"
    df, dt = _report_window("2026-11-01", "2026-11-30", tz)        # starts 15:00 UTC on Oct 31
    assert [s.month for s in await spend_in(db, org, df, dt, tz)] == [date(2026, 11, 1)]


async def test_spend_with_no_jobs_still_shows(client, tenant):
    r = await client.post("/api/marketing/spend", headers=tenant,
                          json={"month": now_utc().strftime("%Y-%m"), "source": "Website", "amount": 300})
    assert r.status_code == 201
    radio = _src(await _report(client, tenant), "Website")
    assert (radio["jobs"], radio["spend"], radio["cost_per_job"]) == (0, 300, None)


async def test_spend_is_for_one_of_the_shops_lead_sources(client, tenant):
    month = now_utc().strftime("%Y-%m")
    bad = await client.post("/api/marketing/spend", headers=tenant, json={"month": month, "source": "Yelpp", "amount": 5})
    assert bad.status_code == 422 and bad.json()["detail"] == "Pick a source from your Lead sources list"
    ok = await client.post("/api/marketing/spend", headers=tenant, json={"month": month, "source": "google MAPS", "amount": 5})
    assert ok.status_code == 201 and ok.json()["source"] == "Google Maps"          # the list's spelling
    await client.get("/api/directories", headers=tenant)
    did = (await client.get("/api/directories/by-key/lead_source/items", headers=tenant)).json()["directory_id"]
    await client.post(f"/api/directories/{did}/items", json={"value": "Radio"}, headers=tenant)
    assert (await client.post("/api/marketing/spend", headers=tenant,
                              json={"month": month, "source": "Radio", "amount": 5})).status_code == 201


async def test_spend_is_checked_and_can_be_deleted(client, tenant):
    bad = await client.post("/api/marketing/spend", headers=tenant, json={"month": "2026-11", "source": "Yelp", "amount": -5})
    assert bad.status_code == 422
    bad = await client.post("/api/marketing/spend", headers=tenant, json={"month": "Nov", "source": "Yelp", "amount": 5})
    assert bad.status_code == 422
    sid = (await client.post("/api/marketing/spend", headers=tenant,
                             json={"month": now_utc().strftime("%Y-%m"), "source": "Yelp", "amount": 5})).json()["id"]
    assert (await client.delete(f"/api/marketing/spend/{sid}", headers=tenant)).status_code == 200
    assert (await client.get("/api/marketing/spend", headers=tenant)).json()["items"] == []


async def test_profit_is_greyed_with_the_reason_without_see_profit(client, tenant, shop):
    await _job(client, tenant, price=100, cost=30, source="Yelp")
    h, _ = await shop["staff"]({"can_view_cashflow": True, "can_view_purchase_price": True, "can_see_profit": False})
    rep = await _report(client, h)
    assert rep["profit_locked"] == "Needs the See estimated profit right"
    yelp = _src(rep, "Yelp")
    assert yelp["revenue"] == 100 and yelp.get("profit") is None
    assert rep["totals"].get("profit") is None


async def test_the_report_needs_the_job_profitability_right(client, tenant, shop):
    h, _ = await shop["staff"]({"can_view_cashflow": False, "can_see_profit": True})
    assert (await client.get("/api/marketing/report", headers=h)).status_code == 403
    assert (await client.post("/api/marketing/spend", headers=h,
                              json={"month": "2026-11", "source": "Yelp", "amount": 5})).status_code == 403


async def test_adding_or_removing_spend_needs_record_expenses(client, tenant, shop):
    body = {"month": "2026-11", "source": "Yelp", "amount": 5}
    viewer, _ = await shop["staff"]({"can_view_cashflow": True, "can_create_expenses": False})
    assert (await client.post("/api/marketing/spend", headers=viewer, json=body)).status_code == 403
    sid = (await client.post("/api/marketing/spend", headers=tenant, json=body)).json()["id"]
    assert (await client.delete(f"/api/marketing/spend/{sid}", headers=viewer)).status_code == 403
    assert len((await client.get("/api/marketing/spend", headers=viewer,
                                 params={"date_from": "2026-11-01", "date_to": "2026-11-30"})).json()["items"]) == 1
    keeper, _ = await shop["staff"]({"can_view_cashflow": True, "can_create_expenses": True})
    assert (await client.post("/api/marketing/spend", headers=keeper, json=body)).status_code == 201


def test_mk03_creates_and_drops_the_spend_table(tmp_path):
    path = tmp_path / "mk03.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "mk03")
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info('marketing_spend')")}
    assert {"month", "source", "campaign", "amount"} <= cols
    con.close()
    _alembic(url, "downgrade", "mk02")
    con = sqlite3.connect(path)
    assert not con.execute("SELECT name FROM sqlite_master WHERE name = 'marketing_spend'").fetchall()
    assert {"source"} <= {r[1] for r in con.execute("PRAGMA table_info('appointments')")}
    con.close()


def test_month_start():
    from backend.services.marketing_report import month_start
    assert month_start(date(2026, 11, 17)) == date(2026, 11, 1)
