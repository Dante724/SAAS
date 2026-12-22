"""QA 2026-12-13, money numbers in reports.

- Bug 21: Finance › Overview "Profit before tax" was all-time sales minus all-time expenses, with no
  cost of parts, so it never matched the Profit & loss. It is now the P&L's figure for a stated
  period (this month so far, on the shop's calendar), and says which period.
- Bug 22: a foreign-currency till was added 1:1 into report totals (company dashboard money,
  Total money, Cash flow). It is converted with its stored rate; with no rate it is shown apart.
- A customer's typed lead source ("google search ") didn't match the Lead sources list entry
  ("Google search"), so the Marketing report split one source in two.
"""
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from backend.models import Account, Client, Order
from backend.tests import secfix_c_helpers as C
from backend.tests.shop_day import shop_today_for
from backend.tests.test_p3_marketing_report import _job, _report, _src


# ── Bug 21 ──────────────────────────────────────────────────────────────────────────────────
async def _sale_with_cost(client, H, price=100, cost=40):
    """A closed job with a part that cost the shop `cost`: revenue `price`, COGS `cost`."""
    return await _job(client, H, price=price, cost=cost)


@pytest.mark.asyncio
async def test_overview_profit_is_the_pnl_profit_for_the_stated_month(client, tenant, db):
    await _sale_with_cost(client, tenant, price=100, cost=40)
    r = await client.post("/api/finance/expenses", json={"description": "Rent", "amount": 25}, headers=tenant)
    assert r.status_code == 201, r.text

    s = (await client.get("/api/finance/reports/summary", headers=tenant)).json()
    period = s["profit_period"]
    today = await shop_today_for(client, tenant)
    assert period == {"date_from": today.replace(day=1).isoformat(), "date_to": today.isoformat()}
    pnl = (await client.get("/api/finance/pnl", headers=tenant,
                            params={"date_from": period["date_from"], "date_to": period["date_to"]})).json()
    assert pnl["cogs"] == pytest.approx(40)
    assert s["profit_before_tax"] == pytest.approx(pnl["net_profit"])      # 100 − 40 − 25 = 35
    assert s["profit_before_tax"] == pytest.approx(35)
    assert s["gross_profit"] == s["profit_before_tax"]                      # the old key, same figure


@pytest.mark.asyncio
async def test_overview_profit_leaves_out_an_expense_from_an_earlier_month(client, tenant, db):
    today = await shop_today_for(client, tenant)
    last_month = (today.replace(day=1) - timedelta(days=3)).isoformat()
    r = await client.post("/api/finance/expenses", json={
        "description": "Old rent", "amount": 500, "expense_date": last_month}, headers=tenant)
    assert r.status_code == 201, r.text
    s = (await client.get("/api/finance/reports/summary", headers=tenant)).json()
    assert s["total_expenses"] == pytest.approx(500)        # the all-time figure is still all-time
    assert s["profit_before_tax"] == pytest.approx(0)       # but this month's profit doesn't carry it


# ── Bug 22 ──────────────────────────────────────────────────────────────────────────────────
async def _home(client, H):
    return (await client.get("/api/staff/company", headers=H)).json()["currency_code"]


async def _fx_shop(client, db, *, rate: bool):
    H, _, _ = await C.shop(client)
    home = await _home(client, H)
    fx = "CHF" if home != "CHF" else "EUR"
    if rate:
        r = await client.post("/api/finance/currencies", headers=H, json={"code": fx, "rate": 1.1})
        assert r.status_code == 201, r.text
    till = await C.account(client, H, "Till")
    abroad = await C.account(client, H, "Zurich")
    await db.execute(update(Account).where(Account.id == till).values(balance=100))
    await db.execute(update(Account).where(Account.id == abroad).values(balance=1000, currency_code=fx))
    await db.commit()
    return H, fx, till, abroad


async def _run(client, H, key):
    r = await client.get(f"/api/reports/run/{key}", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_company_dashboard_converts_a_foreign_till(client, db):
    H, fx, *_ = await _fx_shop(client, db, rate=True)
    k = (await client.get("/api/reports/company-dashboard", headers=H)).json()["kpis"]
    assert k["cash"] == pytest.approx(100 + 1000 * 1.1)      # 1,200, not 1,100
    assert k["total_money"] == pytest.approx(1200)
    assert k["unconverted"] == []


@pytest.mark.asyncio
async def test_company_dashboard_shows_a_till_with_no_rate_apart(client, db):
    H, fx, *_ = await _fx_shop(client, db, rate=False)
    k = (await client.get("/api/reports/company-dashboard", headers=H)).json()["kpis"]
    assert k["cash"] == pytest.approx(100)
    assert k["total_money"] == pytest.approx(100)
    assert k["unconverted"] == [{"code": fx, "amount": 1000}]


@pytest.mark.asyncio
async def test_total_money_report_converts_and_never_sums_1_to_1(client, db):
    H, fx, *_ = await _fx_shop(client, db, rate=True)
    rep = await _run(client, H, "total_money")
    bal = rep["columns"].index("Balance")
    rows = {r[0]: r for r in rep["rows"]}
    assert rows["Till"][bal] == pytest.approx(100)
    assert rows["Zurich"][bal] == pytest.approx(1100)                       # in home money
    assert fx in rows["Zurich"][rep["columns"].index("In its own currency")]  # and its own, as text


@pytest.mark.asyncio
async def test_total_money_report_leaves_a_till_with_no_rate_out_of_the_sum(client, db):
    H, fx, *_ = await _fx_shop(client, db, rate=False)
    rep = await _run(client, H, "total_money")
    bal = rep["columns"].index("Balance")
    rows = {r[0]: r for r in rep["rows"]}
    assert rows["Zurich"][bal] in ("", None)                                # nothing to add up
    own = rows["Zurich"][rep["columns"].index("In its own currency")]
    assert fx in own and "no exchange rate" in own
    numbers = [r[bal] for r in rep["rows"] if isinstance(r[bal], (int, float))]
    assert sum(numbers) == pytest.approx(100)


async def _income(client, H, account, amount):
    r = await client.post("/api/cash/transactions", json={"account_id": account, "txn_type": "income",
                                                          "amount": amount}, headers=H)
    assert r.status_code in (200, 201), r.text


@pytest.mark.asyncio
async def test_cash_flow_converts_foreign_movements(client, db):
    H, fx, till, abroad = await _fx_shop(client, db, rate=True)
    await _income(client, H, till, 10)
    await _income(client, H, abroad, 100)
    rep = await _run(client, H, "cash_flow")
    net = rep["columns"].index("Net amount")
    assert sum(r[net] for r in rep["rows"] if isinstance(r[net], (int, float))) == pytest.approx(10 + 110)
    # past movements are converted at today's stored rate, and the report says so
    notes = [r[0] for r in rep["rows"] if r[net] in ("", None)]
    assert notes == ["Note: amounts in other currencies use the current exchange rate"]


@pytest.mark.asyncio
async def test_cash_flow_in_home_money_only_has_no_rate_note(client, db):
    H, fx, till, abroad = await _fx_shop(client, db, rate=True)
    await _income(client, H, till, 10)
    rep = await _run(client, H, "cash_flow")
    assert not [r for r in rep["rows"] if "exchange rate" in str(r[0])]


@pytest.mark.asyncio
async def test_cash_flow_shows_movements_with_no_rate_apart(client, db):
    H, fx, till, abroad = await _fx_shop(client, db, rate=False)
    await _income(client, H, till, 10)
    await _income(client, H, abroad, 100)
    rep = await _run(client, H, "cash_flow")
    net = rep["columns"].index("Net amount")
    assert sum(r[net] for r in rep["rows"] if isinstance(r[net], (int, float))) == pytest.approx(10)
    apart = [r for r in rep["rows"] if r[net] in ("", None)]
    assert len(apart) == 1
    assert fx in apart[0][-1] and "no exchange rate" in apart[0][-1]


# ── Lead source snapped to the list ─────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_typed_lead_source_is_snapped_to_the_list_entry(client, tenant, db):
    await client.get("/api/directories", headers=tenant)                  # the default lists exist
    cid = (await client.post("/api/clients", json={"name": "Ravi"}, headers=tenant)).json()["id"]
    r = await client.patch(f"/api/clients/{cid}", json={"source": "  google SEARCH "}, headers=tenant)
    assert r.status_code == 200, r.text
    c = (await db.execute(select(Client).where(Client.id == cid).execution_options(populate_existing=True))).scalar_one()
    assert c.source == "Google search"
    # not on the list: kept as typed
    cid2 = (await client.post("/api/clients", json={"name": "Mia"}, headers=tenant)).json()["id"]
    await client.patch(f"/api/clients/{cid2}", json={"source": "Church bulletin"}, headers=tenant)
    c2 = (await db.execute(select(Client).where(Client.id == cid2).execution_options(populate_existing=True))).scalar_one()
    assert c2.source == "Church bulletin"


@pytest.mark.asyncio
async def test_marketing_report_groups_spellings_of_one_list_source(client, tenant, db):
    await client.get("/api/directories", headers=tenant)
    a = await _job(client, tenant, price=100, cost=30, source="Yelp")
    b = await _job(client, tenant, price=50, cost=10, source="Yelp")
    # an older job whose source was stored as typed, before it was snapped
    await db.execute(update(Order).where(Order.id == b).values(source="yelp "))
    await db.commit()
    rep = await _report(client, tenant)
    assert _src(rep, "Yelp")["jobs"] == 2
    assert not [s for s in rep["sources"] if s["source"] != "Yelp" and s["source"].strip().lower() == "yelp"]
    assert a


# Review of #318: snapping must not turn an unchanged older spelling into a "correction". A client saved
# before snapping as "yelp " with a campaign, edited (phone only) by someone without "Create tickets",
# must save, keep its campaign, and log no source change.
@pytest.mark.asyncio
async def test_editing_a_client_with_an_older_spelling_of_a_list_source_is_not_a_correction(client, tenant, db):
    from backend.models import AuditLog
    from backend.tests.test_flow_comms_fixes import _limited
    await client.get("/api/directories", headers=tenant)
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    cid = (await client.post("/api/clients", json={"name": "Old Yelp"}, headers=tenant)).json()["id"]
    await db.execute(update(Client).where(Client.id == cid).values(source="yelp ", campaign="Spring promo"))
    await db.commit()
    H2 = await _limited(client, db, me["org_id"], can_create_tickets=False)
    for method in ("patch", "put"):
        body = {"name": "Old Yelp", "phone": "+15555550100", "source": "yelp "}
        r = await getattr(client, method)(f"/api/clients/{cid}", json=body, headers=H2)
        assert r.status_code == 200, (method, r.text)
    c = (await db.execute(select(Client).where(Client.id == cid).execution_options(populate_existing=True))).scalar_one()
    assert c.campaign == "Spring promo"
    assert c.source.strip().lower() == "yelp"
    logs = (await db.execute(select(AuditLog).where(AuditLog.entity_id == cid))).scalars().all()
    assert not [a for a in logs if "source" in (a.action or "")], [a.action for a in logs]


# ── Review of #318: Overview and P&L agree for a branch-limited user, and stay lean ─────────────
def _branch_tz_same_day() -> str:
    """A branch clock that isn't the shop's (UTC) but is on the same calendar day right now, so the
    shop's "today" and the branch's "today" agree whatever hour the suite runs. A fixed New York
    clock made these tests fail every night 00:00-05:00 UTC, when New York is still on yesterday
    and an expense dated the shop's today is rightly outside the branch's month-so-far."""
    from datetime import datetime, timezone
    return "Asia/Kolkata" if datetime.now(timezone.utc).hour < 12 else "America/New_York"


async def _branch_setup(client, tenant, db, *, branches=1, tz=None):
    """A main-branch job (1000) and expense (300), `branches` extra branches (in `tz`, not the
    shop's clock) each with a 100 job and a 25 expense, and a login limited to those branches."""
    import uuid
    tz = tz or _branch_tz_same_day()

    from backend.models import Location
    from backend.tests.test_w4_reports_scope import REPORT_PERMS, _branch, _loc, _me, _scoped_login
    from backend.tests.test_w4_reports_scope import _job as _loc_job
    me = await _me(client, tenant)
    main = await _loc(client, tenant)
    await _loc_job(client, tenant, main, 1000)
    period = (await client.get("/api/finance/reports/summary", headers=tenant)).json()["profit_period"]
    r = await client.post("/api/finance/expenses", headers=tenant, json={
        "description": "Main rent", "amount": 300, "location_id": main, "expense_date": period["date_to"]})
    assert r.status_code == 201, r.text
    locs = []
    for i in range(branches):
        b = await _branch(db, me["org_id"], name=f"Branch {i}")
        await db.execute(update(Location).where(Location.id == b).values(timezone=tz))
        await db.commit()
        await _loc_job(client, tenant, b, 100)
        r = await client.post("/api/finance/expenses", headers=tenant, json={
            "description": f"Rent {i}", "amount": 25, "location_id": b, "expense_date": period["date_to"]})
        assert r.status_code == 201, r.text
        locs.append(b)
    ids = ",".join(f'"{x}"' for x in locs)
    H, _e, _r = await _scoped_login(client, db, me["org_id"], email=f"br-{uuid.uuid4().hex[:6]}@x.dev",
                                     permissions=REPORT_PERMS, perms_explicit=True,
                                     location_scope="selected", location_ids=f"[{ids}]")
    return H, locs


@pytest.mark.asyncio
async def test_branch_overview_profit_equals_the_branch_pnl(client, tenant, db):
    H, (b,) = await _branch_setup(client, tenant, db)
    s = (await client.get("/api/finance/reports/summary", headers=H)).json()
    period = s["profit_period"]
    params = {**period, "location_id": b}
    mine = (await client.get("/api/finance/pnl", headers=H, params=params)).json()
    owners = (await client.get("/api/finance/pnl", headers=tenant, params=params)).json()
    assert mine["opex"] == pytest.approx(25)             # the branch's own expense, not the shop's 325
    assert mine["net_profit"] == pytest.approx(75)       # 100 − 25
    assert s["profit_before_tax"] == pytest.approx(mine["net_profit"])
    assert owners["net_profit"] == pytest.approx(mine["net_profit"])
    # the whole-shop P&L still has every expense
    shop = (await client.get("/api/finance/pnl", headers=tenant, params=period)).json()
    assert shop["opex"] == pytest.approx(325)


async def _summary_statements(client, db, H) -> int:
    from backend.tests.test_g4_speed import _Count
    await client.get("/api/finance/reports/summary", headers=H)       # warm
    with _Count(db.bind.sync_engine) as c:
        r = await client.get("/api/finance/reports/summary", headers=H)
    assert r.status_code == 200, r.text
    return c.n


@pytest.mark.asyncio
async def test_branch_summary_statements_do_not_grow_per_branch(client, tenant, db):
    H1, _ = await _branch_setup(client, tenant, db, branches=1)
    H3, locs = await _branch_setup(client, tenant, db, branches=3)
    one, three = await _summary_statements(client, db, H1), await _summary_statements(client, db, H3)
    # the same statements over a list of branches (it was 46 for one branch, 110 for three)
    assert three <= one, (one, three)
    s = (await client.get("/api/finance/reports/summary", headers=H3)).json()
    assert s["total_revenue"] == pytest.approx(300)
    assert s["total_expenses"] == pytest.approx(75)
    assert s["profit_before_tax"] == pytest.approx(300 - 75)


# Coordinator follow-up on #318: /pnl with no location_id gave a branch-limited role the whole
# shop's P&L (a scoping leak, already on roadmap/orderry-parity). It now covers the caller's
# branches only, the same figures as their Overview; another branch is refused like elsewhere.
@pytest.mark.asyncio
@pytest.mark.parametrize("branches", [1, 2])
async def test_branch_pnl_without_a_location_covers_only_the_callers_branches(client, tenant, db, branches):
    H, locs = await _branch_setup(client, tenant, db, branches=branches)
    s = (await client.get("/api/finance/reports/summary", headers=H)).json()
    period = s["profit_period"]
    r = await client.get("/api/finance/pnl", headers=H, params=period)
    assert r.status_code == 200, r.text
    mine = r.json()
    assert mine["revenue"] == pytest.approx(100 * branches)        # not the main branch's 1000
    assert mine["opex"] == pytest.approx(25 * branches)            # not the main branch's 300
    assert mine["net_profit"] == pytest.approx(s["profit_before_tax"])
    assert mine["invoice_count"] == 0       # the main branch's invoices aren't counted
    # the owner's P&L is still the whole shop
    shop = (await client.get("/api/finance/pnl", headers=tenant, params=period)).json()
    assert shop["revenue"] == pytest.approx(1000 + 100 * branches)
    assert shop["opex"] == pytest.approx(300 + 25 * branches)


@pytest.mark.asyncio
async def test_branch_pnl_for_another_branch_is_refused(client, tenant, db):
    from backend.tests.test_w4_reports_scope import _loc
    H, _ = await _branch_setup(client, tenant, db)
    main = await _loc(client, tenant)
    r = await client.get("/api/finance/pnl", headers=H, params={"location_id": main})
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_pnl_invoice_count_follows_the_branch(client, tenant, db):
    from backend.models import Invoice
    H, (b,) = await _branch_setup(client, tenant, db)
    # an invoice on the branch job, one on the main job
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    for i, o in enumerate((await db.execute(select(Order).where(Order.org_id == org))).scalars().all()):
        db.add(Invoice(org_id=org, order_id=o.id, invoice_number=f"T-{i}", status="issued", total=1, subtotal=1))
    await db.commit()
    period = (await client.get("/api/finance/reports/summary", headers=H)).json()["profit_period"]
    mine = (await client.get("/api/finance/pnl", headers=H, params=period)).json()
    one = (await client.get("/api/finance/pnl", headers=tenant, params={**period, "location_id": b})).json()
    shop = (await client.get("/api/finance/pnl", headers=tenant, params=period)).json()
    assert mine["invoice_count"] == one["invoice_count"] == shop["invoice_count"] - 1
