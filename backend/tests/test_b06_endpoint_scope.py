"""B-06 (part 3): close the remaining shop-wide leaks to an "own only" role.

Parts 1-2 scoped the custom reports, the per-row standard reports, the CSV/XLSX export, the Reports
dashboard, the technician / sold-products / provided-services aggregates, and refused the shop-wide
money/customer reports (lead sources, total profit, job profitability). A real-Postgres re-test then
found a role scoped to "own only" work orders/contacts could STILL reach shop-wide money/customers
through:
  1. /api/analytics/* (location comparison, trends, business insights, technician productivity) —
     owner-level roll-ups with no per-person version → refused for a scoped role.
  2. /api/reports/insights/data (build-your-own diagrams/trends over all orders/sales/payments) →
     refused for a scoped role.
  3. /api/reports/orders/by-status (by-status counts) → scoped to the caller's own jobs.
  4. /api/reports/company-dashboard still showed shop-wide MONEY (sales today, to-collect, account
     balances, monthly revenue) to a scoped role that happened to hold finance perms → those money
     tiles are hidden/zeroed for a scoped role (its job counts stay its own).

Full-access roles and the owner are unchanged throughout. The scoped role below is given broad
feature perms on purpose, so any leak comes from the OWN record scope, not a missing permission.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, Order

pytestmark = pytest.mark.asyncio

REPORT_PERMS = {"can_view_reports": True, "can_view_orders": True, "can_see_profit": True,
                "can_view_purchase_price": True, "can_view_cashflow": True, "can_view_balance": True,
                "can_view_finance": True, "can_view_invoices": True, "can_export_sales": True}


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _closed_key(client, H):
    sts = (await client.get("/api/statuses", headers=H)).json()
    items = sts.get("items", sts) if isinstance(sts, dict) else sts
    return next(s["key"] for s in items if s.get("status_group") == "closed")


async def _scoped_login(client, db, org_id):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    email = f"own-{uuid.uuid4().hex[:8]}@x.dev"
    role = Role(org_id=org_id, name=f"Own {uuid.uuid4().hex[:4]}", permissions=REPORT_PERMS,
                perms_explicit=True, order_scope="own", contact_scope="own")
    db.add(role)
    await db.flush()
    emp = Employee(org_id=org_id, name="Scoped tech", email=email,
                   password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(emp)
    await db.commit()
    await db.refresh(emp)
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, emp


async def _job(client, tenant, loc, cid, product, service, price, close_key):
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc}, headers=tenant)).json()["id"]
    for kind, desc in (("product", product), ("service", service)):
        r = await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
            "line_type": "part" if kind == "product" else "labour", "kind": kind,
            "description": desc, "qty": 1, "unit_price": price})
        assert r.status_code in (200, 201), r.text
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": close_key}, headers=tenant)
    assert r.status_code == 200, r.text
    return oid


async def _setup(client, tenant, db):
    """Job A (assigned to the scoped tech, $100) and job B (someone else's, $200)."""
    me = await _me(client, tenant)
    org = me["org_id"]
    loc = await _loc(client, tenant)
    ck = await _closed_key(client, tenant)
    H, emp = await _scoped_login(client, db, org)
    mine_c = (await client.post("/api/clients", json={"name": "Mine Co"}, headers=tenant)).json()["id"]
    other_c = (await client.post("/api/clients", json={"name": "Other Co"}, headers=tenant)).json()["id"]
    a = await _job(client, tenant, loc, mine_c, "WidgetA", "SvcA", 100, ck)
    b = await _job(client, tenant, loc, other_c, "WidgetB", "SvcB", 200, ck)
    c = (await db.execute(select(Client).where(Client.id == mine_c))).scalar_one()
    c.manager_id = emp.id
    o = (await db.execute(select(Order).where(Order.id == a))).scalar_one()
    o.assigned_to_id = emp.id
    ob = (await db.execute(select(Order).where(Order.id == b))).scalar_one()
    ob.assigned_to_id = me["id"]
    await db.commit()
    from backend.routers import reports
    reports._dash_cache.clear()
    return {"org": org, "loc": loc, "H": H, "emp": emp, "me": me, "a": a, "b": b}


# ── 1. /api/analytics/* refused for a scoped role ──────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "/api/analytics/location-comparison",
    "/api/analytics/trends",
    "/api/analytics/business-insights",
    "/api/analytics/technician-productivity",
])
async def test_analytics_refused_for_scoped_role(client, tenant, db, url):
    s = await _setup(client, tenant, db)
    assert (await client.get(url, headers=tenant)).status_code == 200      # owner still fine
    r = await client.get(url, headers=s["H"])
    assert r.status_code == 403, (url, r.status_code, r.text[:200])


# ── 2. /api/reports/insights/data refused for a scoped role ────────────────────────────────────────

@pytest.mark.parametrize("qs", [
    "?kind=diagram&subject=closed_orders&metric=amount",
    "?kind=trend&subject=sales&metric=amount",
    "?kind=diagram&subject=payments&metric=amount",
])
async def test_insights_data_refused_for_scoped_role(client, tenant, db, qs):
    s = await _setup(client, tenant, db)
    assert (await client.get("/api/reports/insights/data" + qs, headers=tenant)).status_code == 200
    r = await client.get("/api/reports/insights/data" + qs, headers=s["H"])
    assert r.status_code == 403, (qs, r.status_code, r.text[:200])


# ── 3. /api/reports/orders/by-status scoped to own jobs ─────────────────────────────────────────────

async def test_orders_by_status_scoped_to_own_jobs(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = (await client.get("/api/reports/orders/by-status", headers=tenant)).json()
    assert sum(owner.values()) == 2                                   # whole shop
    mine = await client.get("/api/reports/orders/by-status", headers=s["H"])
    assert mine.status_code == 200, mine.text
    assert sum(mine.json().values()) == 1                            # only the scoped tech's job A


# ── 4. company-dashboard money hidden for a scoped role (counts stay its own) ────────────────────────

async def test_company_dashboard_hides_money_for_scoped_role(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = (await client.get("/api/reports/company-dashboard", headers=tenant)).json()
    # the owner sees real shop-wide money somewhere across today / kpis / monthly
    assert any(v for v in (owner["today"]["revenue"], owner["kpis"]["ar"],
                           owner["kpis"]["receivables"], owner["monthly"]["revenue"]))

    from backend.routers import reports
    reports._dash_cache.clear()
    d = (await client.get("/api/reports/company-dashboard", headers=s["H"])).json()
    # money tiles are hidden (None) despite the role holding finance perms — own-scope wins
    for fld in ("revenue", "paid", "cash_collected", "net_sales"):
        assert d["today"][fld] is None, ("today", fld, d["today"][fld])
    for fld in ("receivables", "outstanding", "ar", "ap", "total_money", "cash", "cashless"):
        assert d["kpis"][fld] is None, ("kpis", fld, d["kpis"][fld])
    for fld in ("revenue", "paid", "cash_collected", "net_sales", "avg_work_order"):
        assert d["monthly"][fld] is None, ("monthly", fld, d["monthly"][fld])
    # its own job counts are still present (the work-order list has no money)
    assert d["kpis"]["new"] is not None
