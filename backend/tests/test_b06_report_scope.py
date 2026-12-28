"""B-06 (launch blocker): a role scoped to "own only" work orders/contacts must see only its own
rows through the reporting layer too — custom reports, the standard reports and the CSV export —
not the whole shop's jobs and customers.

Before this fix the Contacts and Work-orders LIST pages filtered correctly, but Reports did not:
a scoped technician could run a custom report (or a standard report, or its CSV export) and pull
back every order and every customer in the shop, phone and email included. Report access alone
could dump the whole customer list.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, Order

pytestmark = pytest.mark.asyncio

REPORT_PERMS = {"can_view_reports": True, "can_view_orders": True}


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _scoped_login(client, db, org_id, *, permissions=None, **role_kw):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    email = f"own-{uuid.uuid4().hex[:8]}@x.dev"
    role = Role(org_id=org_id, name=f"Own {uuid.uuid4().hex[:4]}", permissions=permissions or {}, **role_kw)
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


async def _client(client, H, name):
    return (await client.post("/api/clients", json={"name": name}, headers=H)).json()["id"]


async def _order(client, H, cid, loc):
    return (await client.post("/api/orders", json={"client_id": cid, "location_id": loc}, headers=H)).json()["id"]


async def _setup(client, tenant, db):
    """Two customers and two jobs; exactly one of each belongs to the scoped technician
    (assigned job / managed contact). The other is someone else's."""
    me = await _me(client, tenant)
    org = me["org_id"]
    loc = await _loc(client, tenant)
    H, emp = await _scoped_login(client, db, org, permissions=REPORT_PERMS, perms_explicit=True,
                                 order_scope="own", contact_scope="own")
    mine_c = await _client(client, tenant, "Mine Co")
    other_c = await _client(client, tenant, "Other Co")
    mine_o = await _order(client, tenant, mine_c, loc)
    _other_o = await _order(client, tenant, other_c, loc)
    # make exactly one job and one contact the scoped tech's own
    c = (await db.execute(select(Client).where(Client.id == mine_c))).scalar_one()
    c.manager_id = emp.id
    o = (await db.execute(select(Order).where(Order.id == mine_o))).scalar_one()
    o.assigned_to_id = emp.id
    await db.commit()
    return {"org": org, "loc": loc, "H": H, "emp": emp, "mine_c": mine_c, "mine_o": mine_o}


# ── (a) custom reports ──────────────────────────────────────────────────────────────────────────

async def test_custom_report_orders_shows_only_own_jobs(client, tenant, db):
    s = await _setup(client, tenant, db)
    cfg = {"config": {"source": "orders", "columns": ["order_number", "status"]}}
    owner = (await client.post("/api/custom-reports/run", json=cfg, headers=tenant)).json()
    assert owner["row_count"] == 2                                   # the whole shop
    r = await client.post("/api/custom-reports/run", json=cfg, headers=s["H"])
    assert r.status_code == 200, r.text
    assert r.json()["row_count"] == 1                               # only the assigned job


async def test_custom_report_contacts_shows_only_own_customers(client, tenant, db):
    s = await _setup(client, tenant, db)
    cfg = {"config": {"source": "clients", "columns": ["name"]}}
    owner = (await client.post("/api/custom-reports/run", json=cfg, headers=tenant)).json()
    assert owner["row_count"] == 2
    r = await client.post("/api/custom-reports/run", json=cfg, headers=s["H"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row_count"] == 1                                   # only the managed contact
    assert [row[0] for row in body["rows"]] == ["Mine Co"]


# ── (b) a standard report ─────────────────────────────────────────────────────────────────────────

async def test_standard_work_orders_created_shows_only_own_jobs(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = (await client.get("/api/reports/run/wo_created", headers=tenant)).json()
    assert owner["row_count"] == 2
    r = await client.get("/api/reports/run/wo_created", headers=s["H"])
    assert r.status_code == 200, r.text
    assert r.json()["row_count"] == 1


# ── (c) the CSV export ──────────────────────────────────────────────────────────────────────────

async def test_csv_export_shows_only_own_jobs(client, tenant, db):
    s = await _setup(client, tenant, db)
    owner = await client.get("/api/reports/export-csv/wo_created", headers=tenant)
    assert owner.status_code == 200
    assert len(owner.text.strip().splitlines()) == 1 + 2            # header + 2 jobs
    r = await client.get("/api/reports/export-csv/wo_created", headers=s["H"])
    assert r.status_code == 200, r.text
    assert len(r.text.strip().splitlines()) == 1 + 1               # header + own job only
