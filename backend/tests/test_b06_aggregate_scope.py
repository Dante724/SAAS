"""B-06 (part 2): a role scoped to "own only" work orders/contacts must not see shop-wide money or
other people's customers through the AGGREGATE / PROFIT / DASHBOARD endpoints either.

Part 1 (test_b06_report_scope) closed the raw dumps (custom reports, the per-row standard reports
and the CSV/XLSX export). A real-Postgres re-test then found a scoped technician could still reach
the whole shop's data through:
  - the Reports dashboard (recent_orders list, order counts, the money tiles),
  - the technician-performance, products-sold and services-provided aggregate reports,
  - Revenue by lead source, Total profit (with customer names) and Job profitability.

Order-based aggregates and the dashboard are scoped to the caller's own jobs; the shop-wide money /
customer reports (lead sources, total profit, job profitability) are refused for a scoped role.
Full-access roles and the owner are unchanged.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, Order

pytestmark = pytest.mark.asyncio

# broad perms so the deny comes from the OWN scope, never from a missing report permission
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
    """Job A (assigned to the scoped tech, WidgetA/SvcA, $100) and job B (someone else's,
    WidgetB/SvcB, $200)."""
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


# ── dashboard: counts, recent_orders and money tiles ─────────────────────────────────────────────

async def test_dashboard_scopes_counts_recent_and_money(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = (await client.get("/api/reports/dashboard", headers=tenant)).json()
    assert owner["stats"]["total_orders"] == 2
    assert {o["id"] for o in owner["recent_orders"]} == {s["a"], s["b"]}

    from backend.routers import reports
    reports._dash_cache.clear()
    d = (await client.get("/api/reports/dashboard", headers=s["H"])).json()
    assert d["stats"]["total_orders"] == 1                         # was 2: the whole shop
    assert [o["id"] for o in d["recent_orders"]] == [s["a"]]       # only the assigned job
    assert sum(d["orders_by_status"].values()) == 1
    assert not d["stats"]["revenue"]                               # shop money tile hidden/zeroed
    assert not d["stats"]["outstanding"]


# ── aggregate reports scoped to own jobs ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("key,own_item,other_item", [
    ("sold_products", "WidgetA", "WidgetB"),
    ("provided_services", "SvcA", "SvcB"),
])
async def test_line_reports_show_only_own_jobs(client, tenant, db, key, own_item, other_item):
    s = await _setup(client, tenant, db)
    owner = (await client.get(f"/api/reports/run/{key}", headers=tenant)).json()
    names = {r[0] for r in owner["rows"]}
    assert own_item in names and other_item in names
    mine = await client.get(f"/api/reports/run/{key}", headers=s["H"])
    assert mine.status_code == 200, mine.text
    mnames = {r[0] for r in mine.json()["rows"]}
    assert own_item in mnames and other_item not in mnames        # only the scoped tech's job


async def test_technicians_report_scoped_to_own_jobs(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = (await client.get("/api/reports/run/technicians", headers=tenant)).json()
    assert round(sum(r[2] for r in owner["rows"]), 2) == 600       # both techs (A=200, B=400)
    mine = await client.get("/api/reports/run/technicians", headers=s["H"])
    assert mine.status_code == 200, mine.text
    rows = mine.json()["rows"]
    assert round(sum(r[2] for r in rows), 2) == 200                # only the scoped tech's own job A
    assert all(r[0] == "Scoped tech" for r in rows)


# ── shop-wide money / customer reports refused for a scoped role ───────────────────────────────────

@pytest.mark.parametrize("url", [
    "/api/reports/run/lead_sources",
    "/api/reports/total-profit",
    "/api/reports/total-profit.csv",
    "/api/reports/job-profitability",
])
async def test_shopwide_money_reports_refused_for_scoped_role(client, tenant, db, url):
    s = await _setup(client, tenant, db)
    assert (await client.get(url, headers=tenant)).status_code == 200      # owner still fine
    r = await client.get(url, headers=s["H"])
    assert r.status_code == 403, (url, r.status_code, r.text[:200])


async def test_catalog_hides_shopwide_reports_for_scoped_role(client, tenant, db):
    s = await _setup(client, tenant, db)
    cat = (await client.get("/api/reports/catalog", headers=s["H"])).json()
    runnable = {rep["key"] for tab in cat["tabs"] for rep in tab["reports"]}
    assert "lead_sources" not in runnable
    assert "total_profit" not in cat["pages"] and "wo_profitability" not in cat["pages"]
