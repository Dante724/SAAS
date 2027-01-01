"""144az — technician "My Work" endpoint + dispute flow (ADR 144ax dispute surface)."""
from datetime import datetime, timedelta

import pytest


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


@pytest.mark.asyncio
async def test_my_work_lists_my_assigned_lines(client, tenant):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    loc = await _loc(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                           headers=tenant)).json()
    await client.post(f"/api/orders/{o['id']}/lines", json={
        "line_type": "labour", "kind": "service", "description": "Brakes",
        "qty": 1, "unit_price": 100, "technician_id": me["id"], "booked_hours": 1.0}, headers=tenant)
    mw = (await client.get("/api/timeclock/my-work", headers=tenant)).json()
    assert "today_seconds" in mw and "week_seconds" in mw
    assert any(ln["description"] == "Brakes" and ln["booked_hours"] == 1.0 for ln in mw["lines"])


@pytest.mark.asyncio
async def test_dispute_then_resolve_is_audited(client, tenant):
    start = datetime(2026, 9, 3, 9, 0, 0)
    e = (await client.post("/api/timeclock/entries", json={
        "category": "admin", "started_at": start.isoformat(),
        "ended_at": (start + timedelta(hours=1)).isoformat()}, headers=tenant)).json()
    eid = e["id"]
    # tech flags it
    r = await client.post(f"/api/timeclock/entries/{eid}/dispute", json={"note": "only worked 30m"}, headers=tenant)
    assert r.status_code == 200 and r.json()["disputed"] is True
    detail = next(x for x in (await client.get("/api/timeclock/entries", headers=tenant)).json()["items"] if x["id"] == eid)
    assert detail["disputed"] is True and detail["dispute_note"] == "only worked 30m"
    # manager resolves
    r2 = await client.post(f"/api/timeclock/entries/{eid}/resolve-dispute", headers=tenant)
    assert r2.status_code == 200 and r2.json()["disputed"] is False
    # both actions in the audit trail
    trail = (await client.get(f"/api/timeclock/entries/{eid}/audit", headers=tenant)).json()["items"]
    actions = [a["action"] for a in trail]
    assert "dispute" in actions and "resolve_dispute" in actions


@pytest.mark.asyncio
async def test_a_dispute_reaches_the_managers_who_may_see_it_and_the_answer_comes_back(client, tenant, db):
    from sqlalchemy import select, update

    from backend.models import Employee, Location, NotificationPreference, Organisation, Role, StaffNotification
    from backend.tests.test_clock_roster_privacy import _emp_headers
    tech, tid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    _, coworker = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    _, boss = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    _, elsewhere = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    role = await db.get(Role, (await db.get(Employee, elsewhere)).role_id)
    role.payroll_scope, role.payroll_employee_ids = "selected", [coworker]
    _, muted = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    _, left = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    org = role.org_id
    db.add(NotificationPreference(org_id=org, employee_id=muted, kind="timesheet.dispute", enabled=False))
    (await db.get(Employee, left)).active = False
    await db.execute(update(Location).where(Location.org_id == org).values(timezone="Asia/Kolkata"))
    await db.execute(update(Organisation).where(Organisation.id == org).values(timezone="Asia/Kolkata"))
    await db.commit()
    owner = (await client.get("/api/auth/me", headers=tenant)).json()["id"]
    eid = (await client.post("/api/timeclock/entries", json={"employee_id": tid, "category": "admin",
        "started_at": "2026-09-02T20:00:00Z", "duration_min": 90}, headers=tenant)).json()["id"]

    async def bells():
        return (await db.execute(select(StaffNotification).where(
            StaffNotification.kind == "timesheet.dispute").order_by(StaffNotification.created_at))).scalars().all()
    r = await client.post(f"/api/timeclock/entries/{eid}/dispute", json={"note": "I left at 4"}, headers=tech)
    assert r.json()["told"] == 2
    got = await bells()
    assert {b.employee_id for b in got} == {owner, boss}
    assert got[0].body == "I left at 4" and got[0].deep_link == f"/timesheets?employee={tid}&on=2026-09-03"
    again = await client.post(f"/api/timeclock/entries/{eid}/dispute", json={"note": "I left at 4"}, headers=tech)
    assert again.json()["told"] == 0 and len(await bells()) == 2

    for _ in range(2):                                    # settled once, told once
        assert (await client.post(f"/api/timeclock/entries/{eid}/resolve-dispute", headers=tenant)).status_code == 200
    mine = [b for b in await bells() if b.employee_id == tid]
    assert len(mine) == 1 and mine[0].deep_link == "/my-work" and "1h 30m" in mine[0].body


@pytest.mark.asyncio
async def test_voiding_a_disputed_entry_answers_it_and_a_running_one_gives_no_hours(client, tenant, db):
    from sqlalchemy import select

    from backend.models import StaffNotification
    from backend.tests.test_clock_roster_privacy import _emp_headers
    tech, tid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    done = (await client.post("/api/timeclock/entries", json={"employee_id": tid, "category": "admin",
        "started_at": "2026-09-03T15:00:00Z", "duration_min": 90}, headers=tenant)).json()["id"]
    live = (await client.post("/api/timeclock/start", json={"category": "admin"}, headers=tech)).json()["id"]
    for eid in (done, live):
        assert (await client.post(f"/api/timeclock/entries/{eid}/dispute", json={"note": "x"}, headers=tech)).status_code == 200
    assert (await client.delete(f"/api/timeclock/entries/{done}", headers=tenant)).status_code == 200
    assert (await client.post(f"/api/timeclock/entries/{live}/resolve-dispute", headers=tenant)).status_code == 200
    said = (await db.execute(select(StaffNotification.body).where(
        StaffNotification.employee_id == tid, StaffNotification.kind == "timesheet.dispute"))).scalars().all()
    assert len(said) == 2 and any(s.endswith("voided the entry.") for s in said)
    assert any(s.endswith("settled it.") for s in said)
    items = (await client.get("/api/timeclock/entries", headers=tech)).json()["items"]
    assert not any(i["disputed"] for i in items)
