"""Home tiles follow the rights of the page each tile opens (owner 2026-12-18).

Every tile stays on Home, but the dashboard endpoint sends a figure only to someone who may see
it, the same right its page or endpoint checks:
  Sales today      -> can_view_finance (money) and can_view_reports (the Reports page it opens)
  Paid today       -> can_view_finance (Finance)
  To collect       -> can_view_finance and can_view_invoices (the Invoices page it opens)
  In your accounts -> can_view_balance and can_view_finance (Finance); the tills left out for
                      want of an exchange rate are amounts too
Job counts (new today, waiting, urgent, late) open the work-order list, which no right gates.
"""
import uuid

import pytest


async def _owner(client):
    r = await client.post("/api/auth/register", json={"org_name": "Shop", "name": "Owner",
                                                      "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _person(client, H, role_body):
    r = await client.post("/api/settings/rbac/roles", json={"name": f"R{uuid.uuid4().hex[:5]}", **role_body}, headers=H)
    assert r.status_code == 201, r.text
    email = f"p-{uuid.uuid4().hex[:6]}@test.dev"
    r = await client.post("/api/staff/employees", json={"name": "Pat", "email": email, "password": "pw-test-12345",
                                                         "role_id": r.json()["id"]}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _dash(client, H):
    r = await client.get("/api/reports/company-dashboard", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


COUNTS = (("today", "work_orders"), ("kpis", "new"), ("kpis", "urgent"), ("kpis", "overdue"))


@pytest.mark.asyncio
async def test_owner_gets_every_figure(client):
    d = await _dash(client, await _owner(client))
    for sec, f in (*COUNTS, ("today", "revenue"), ("today", "paid"), ("kpis", "receivables"),
                   ("kpis", "total_money"), ("kpis", "cash"), ("kpis", "cashless")):
        assert d[sec][f] is not None, (sec, f)
    assert d["kpis"]["unconverted"] == []


@pytest.mark.asyncio
async def test_technician_gets_only_job_counts(client):
    H = await _owner(client)
    d = await _dash(client, await _person(client, H, {"template": "Specialist"}))
    for sec, f in COUNTS:
        assert d[sec][f] is not None, (sec, f)
    for sec, f in (("today", "revenue"), ("today", "paid"), ("today", "refunds"), ("kpis", "receivables"),
                   ("kpis", "total_money"), ("kpis", "cash"), ("kpis", "cashless"), ("kpis", "unconverted")):
        assert d[sec][f] is None, (sec, f)


@pytest.mark.asyncio
async def test_finance_without_reports_or_invoices_gets_no_sales_or_to_collect(client):
    H = await _owner(client)
    d = await _dash(client, await _person(client, H, {"template": "Full access", "permissions": {
        "can_view_reports": False, "can_view_invoices": False}}))
    assert d["today"]["paid"] is not None and d["kpis"]["total_money"] is not None
    assert d["today"]["revenue"] is None and d["today"]["net_sales"] is None
    assert d["kpis"]["receivables"] is None and d["kpis"]["outstanding"] is None


@pytest.mark.asyncio
async def test_balance_without_finance_gets_no_accounts(client):
    H = await _owner(client)
    d = await _dash(client, await _person(client, H, {"template": "Specialist", "permissions": {
        "can_view_balance": True}}))
    assert d["kpis"]["total_money"] is None and d["kpis"]["cash"] is None
    assert d["kpis"]["unconverted"] is None
