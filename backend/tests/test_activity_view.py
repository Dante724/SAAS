"""Security fix wave, PR L: reading the activity log. Pay is hidden without the new right (the
port of exploit M3: a settings manager read every wage change in the audit list and the SIEM
export), location-limited viewers see their locations, names cost one query, and every row reads
as a sentence."""
import json
import re
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from backend.models import AuditLog, Location, Role


async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "View Co", "name": "Owner", "email": f"av-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    b = r.json()
    H = {"Authorization": f"Bearer {b['access_token']}"}
    me = (await client.get("/api/auth/me", headers=H)).json()
    return H, b["org_id"], me["id"]


async def _role(db, org, name, perms, **cols):
    r = Role(org_id=org, name=name, permissions=perms, perms_explicit=True, **cols)
    db.add(r)
    await db.commit()
    return r.id


async def _teammate(client, H, role_id, name="Viewer"):
    email = f"tm-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": name, "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return r.json()["id"], {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _wage_change(client, H, emp_id):
    r = await client.patch(f"/api/staff/employees/{emp_id}", json={"wage_type": "hourly", "wage_value": 31.5},
                           headers=H)
    assert r.status_code == 200, r.text


def _has_wage(siem: str) -> bool:
    """Is the test wage (31.5) anywhere in a SIEM export, other than inside a line's timestamp?
    A raw substring check is flaky: a ts such as "...T11:48:31.593225" contains "31.5"."""
    for line in siem.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        row.pop("ts", None)
        if re.search(r"(?<![\d.])31\.5(?![\d])", json.dumps(row)):
            return True
    return False


def test_has_wage_ignores_timestamps():
    stamp = json.dumps({"ts": "2026-12-11T11:48:31.593225", "action": "auth.login", "diff": {"ip": "127.0.0.1"}})
    hidden = json.dumps({"ts": "2026-12-11T10:00:00", "diff": {"wage_value": {"hidden": True}}})
    shown = json.dumps({"ts": "2026-12-11T10:00:00", "diff": {"wage_value": 31.5}})
    near = json.dumps({"ts": "2026-12-11T10:00:00", "diff": {"amount": 131.55}})
    assert not _has_wage(f"{stamp}\n{hidden}\n")
    assert not _has_wage(near)
    assert _has_wage(f"{stamp}\n{shown}\n")


def _wage_rows(items):
    return [i for i in items if i["entity_type"] == "employee" and "wage_value" in json.dumps(
        [i["before"], i["after"], i["diff"]])]


# 13 ─ M3: pay hidden from a settings manager without the pay right, shown with it, in the list
# and in the SIEM export
@pytest.mark.asyncio
async def test_pay_hidden_without_the_right(client, db):
    H, org, owner = await _register(client)
    no_pay = await _role(db, org, "Settings", {"can_manage_settings": True, "can_manage_employees": True})
    with_pay = await _role(db, org, "Payroll", {"can_manage_settings": True, "can_view_payroll": True,
                                                "can_view_pay_in_activity_log": True})
    tech, _ = await _teammate(client, H, no_pay, "Tech")
    await _wage_change(client, H, tech)
    _, V = await _teammate(client, H, no_pay, "Viewer")
    _, P = await _teammate(client, H, with_pay, "Payer")

    r = await client.get("/api/compliance/audit?entity_type=employee", headers=V)
    assert r.status_code == 200, r.text
    rows = _wage_rows(r.json()["items"])
    assert rows, "the wage change is not in the list"
    for i in rows:
        assert i["pay_hidden"] is True and "pay details hidden" in i["summary"]
        blob = json.dumps([i["before"], i["after"], i["diff"]])
        assert "31.5" not in blob and '"hidden": true' in blob
    siem = (await client.get("/api/siem/audit.ndjson", headers=V)).text
    assert not _has_wage(siem) and '"pay_hidden":true' in siem

    r = await client.get("/api/compliance/audit?entity_type=employee", headers=P)
    rows = _wage_rows(r.json()["items"])
    assert rows and all(not i["pay_hidden"] for i in rows)
    assert any("31.5" in json.dumps([i["before"], i["after"], i["diff"]]) for i in rows)
    assert _has_wage((await client.get("/api/siem/audit.ndjson", headers=P)).text)
    # the owner sees pay
    r = await client.get("/api/compliance/audit?entity_type=employee", headers=H)
    assert all(not i["pay_hidden"] for i in r.json()["items"])


# 14 ─ location scope: a location-limited viewer sees their locations' rows, and shop-wide rows only
# when they made them
@pytest.mark.asyncio
async def test_location_scoped_viewer(client, db):
    H, org, owner = await _register(client)
    a, b = Location(org_id=org, name="North"), Location(org_id=org, name="South")
    db.add_all([a, b])
    await db.commit()
    scoped = await _role(db, org, "North desk", {"can_manage_settings": True},
                         location_scope="selected", location_ids=json.dumps([a.id]))
    me, V = await _teammate(client, H, scoped)
    db.add_all([
        AuditLog(org_id=org, action="x.north", entity_type="x", location_id=a.id),
        AuditLog(org_id=org, action="x.south", entity_type="x", location_id=b.id),
        AuditLog(org_id=org, action="x.shop_other", entity_type="x", actor_id=owner),
        AuditLog(org_id=org, action="x.shop_mine", entity_type="x", actor_id=me),
    ])
    await db.commit()
    seen = {i["action"] for i in (await client.get("/api/compliance/audit?entity_type=x", headers=V)).json()["items"]}
    assert seen == {"x.north", "x.shop_mine"}
    seen = {i["action"] for i in (await client.get("/api/compliance/audit?entity_type=x", headers=H)).json()["items"]}
    assert seen == {"x.north", "x.south", "x.shop_other", "x.shop_mine"}
    north = [i for i in (await client.get("/api/compliance/audit?entity_type=x", headers=H)).json()["items"]
             if i["action"] == "x.north"]
    assert north[0]["location"] == "North"


# 15 ─ names: one query for all the people on the page; keyset paging
@pytest.mark.asyncio
async def test_names_one_query_and_paging(client, db):
    from backend.models import Employee
    from backend.services.activity_view import list_activity
    H, org, owner = await _register(client)
    for i in range(5):
        db.add(AuditLog(org_id=org, action=f"p.{i}", entity_type="p", actor_id=owner))
    await db.commit()
    viewer = (await db.execute(select(Employee).where(Employee.id == owner))).scalar_one()
    stmts = []

    def count(conn, cursor, statement, params, context, executemany):
        stmts.append(statement)
    eng = db.bind.sync_engine
    event.listen(eng, "before_cursor_execute", count)
    try:
        page = await list_activity(db, viewer, entity_type="p", limit=3)
    finally:
        event.remove(eng, "before_cursor_execute", count)
    assert len([s for s in stmts if "FROM employees" in s and "employees.name" in s]) == 1
    assert len(page["items"]) == 3 and page["next_cursor"]
    rest = await list_activity(db, viewer, entity_type="p", limit=3, cursor=page["next_cursor"])
    assert len(rest["items"]) == 2 and rest["next_cursor"] is None
    assert {i["action"] for i in page["items"] + rest["items"]} == {f"p.{i}" for i in range(5)}


# 16 ─ the sentences
def test_summary_sentences():
    from backend.services.activity_text import render
    names = {"e1": "Anna", "e2": "Marc"}

    def row(**k):
        base = dict(actor_id=None, actor_type="staff", api_key_id=None, source="staff", source_detail=None,
                    action="", entity_type="", subject=None, before=None, after=None, diff=None, approver_id=None)
        base.update(k)
        return SimpleNamespace(**base)

    assert render(row(actor_id="e1", action="refund.created", entity_type="refund", subject="1234",
                      after={"amount": "40.00", "method": "cash"}, approver_id="e2"), names, True, "eur") \
        == "Anna refunded €40 cash on #1234 (approved by Marc)"
    assert render(row(actor_id="e1", action="client.updated", entity_type="client",
                      after={"phone": "x", "notes": "y"}), names, True) == "Anna changed phone and notes on customer"
    assert render(row(actor_type="webhook", source="webhook", source_detail="Stripe", action="payment.updated",
                      entity_type="payment", subject="WO-12", after={"status": "paid"}), names, True) \
        == "Stripe webhook changed status on payment WO-12"
    assert render(row(actor_type="system", source="system", source_detail="membership-sweep",
                      action="invoice.created", entity_type="invoice"), names, True) \
        == "Tekly (nightly job: membership-sweep) created invoice"
    assert render(row(actor_id="e1", action="employee.updated", entity_type="employee",
                      after={"wage_value": {"hidden": True}}), names, False, pay_hidden=True) \
        == "Anna changed pay rate on team member (pay details hidden)"
