"""Build 144dn — clock privacy + manager roster.

Every employee only sees their OWN clock; a manager (can_manage_payroll) gets a
live roster of who is clocked in and where. A non-manager is denied the roster
and cannot read another employee's timesheet.
"""
import uuid

import pytest


async def _emp_headers(client, H, perms=None):
    role_id = None
    if perms is not None:
        role_id = (await client.post("/api/staff/roles", json={"name": f"R {uuid.uuid4().hex[:6]}", "permissions": perms}, headers=H)).json()["id"]
    email = f"e-{uuid.uuid4().hex[:6]}@t.dev"
    body = {"name": "Emp", "email": email, "password": "pw-test-12345"}
    if role_id:
        body["role_id"] = role_id
    eid = (await client.post("/api/staff/employees", json=body, headers=H)).json()["id"]
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}, eid


@pytest.mark.asyncio
async def test_roster_is_manager_only_and_lists_who_is_clocked_in(client, tenant):
    H = tenant  # owner/manager

    # a plain worker clocks in
    worker, wid = await _emp_headers(client, H, perms={"can_manage_payroll": False})
    ci = await client.post("/api/timeclock/shift/clock-in", headers=worker)
    assert ci.status_code == 201, ci.text

    # manager sees the worker on the roster, with a location
    r = await client.get("/api/timeclock/roster", headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"]["on_shift"] >= 1
    assert any(row["employee_id"] == wid and row["location_name"] for row in body["on_shift"])

    # the worker themselves is NOT allowed to see the org roster
    denied = await client.get("/api/timeclock/roster", headers=worker)
    assert denied.status_code == 403


@pytest.mark.asyncio
async def test_worker_only_sees_own_clock(client, tenant):
    H = tenant
    a_hdr, a_id = await _emp_headers(client, H, perms={"can_manage_payroll": False})
    b_hdr, b_id = await _emp_headers(client, H, perms={"can_manage_payroll": False})

    # worker A's own active shift/timer endpoints are self-scoped
    act = (await client.get("/api/timeclock/active", headers=a_hdr)).json()
    assert "active" in act  # None until a timer runs — the point is it's A's own view

    # A cannot read B's timesheet
    denied = await client.get(
        f"/api/timeclock/timesheet?employee_id={b_id}&date_from=2024-01-01&date_to=2024-01-02",
        headers=a_hdr)
    assert denied.status_code == 403

    # A's /entries never leaks B, even if A passes B's id
    ent = (await client.get(f"/api/timeclock/entries?employee_id={b_id}", headers=a_hdr)).json()
    items = ent.get("items", []) if isinstance(ent, dict) else ent
    assert all(e.get("employee_id") == a_id for e in items)


@pytest.mark.asyncio
async def test_manager_can_read_any_timesheet(client, tenant):
    H = tenant
    _, wid = await _emp_headers(client, H, perms={"can_manage_payroll": False})
    r = await client.get(
        f"/api/timeclock/timesheet?employee_id={wid}&date_from=2024-01-01&date_to=2024-01-02",
        headers=H)
    assert r.status_code == 200
    assert r.json()["employee_id"] == wid


@pytest.mark.asyncio
async def test_roster_lists_only_people_inside_the_managers_payroll_scope(client, tenant, db):
    from backend.models import Employee, Role
    worker, wid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    other, oid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    for h in (worker, other):
        assert (await client.post("/api/timeclock/shift/clock-in", headers=h)).status_code == 201
        assert (await client.post("/api/timeclock/start", json={"category": "admin"}, headers=h)).status_code in (200, 201)
    boss, bid = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    role = await db.get(Role, (await db.get(Employee, bid)).role_id)
    role.payroll_scope, role.payroll_employee_ids = "selected", [wid]
    await db.commit()

    body = (await client.get("/api/timeclock/roster", headers=boss)).json()
    assert {r["employee_id"] for r in body["on_shift"]} == {wid}
    assert {r["employee_id"] for r in body["timers"]} == {wid}
    assert body["counts"] == {"on_shift": len(body["on_shift"]), "running_timers": len(body["timers"])}
    everyone = (await client.get("/api/timeclock/roster", headers=tenant)).json()
    assert {wid, oid} <= {r["employee_id"] for r in everyone["on_shift"]}


@pytest.mark.asyncio
async def test_a_job_outside_the_role_is_marked_so_the_screens_dont_link_it(client, tenant, db):
    from backend.models import Employee, Role
    tech, tid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False, "display_in_assignees": True})
    role = await db.get(Role, (await db.get(Employee, tid)).role_id)
    role.order_scope = "own"
    await db.commit()
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    jobs = {}
    for name, extra in (("mine", {"assigned_to_id": tid}), ("line only", {})):
        o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x", **extra},
                               headers=tenant)).json()
        ln = await client.post(f"/api/orders/{o['id']}/lines", json={
            "line_type": "labour", "kind": "service", "description": name, "qty": 1, "unit_price": 10,
            "technician_id": tid}, headers=tenant)
        assert ln.status_code in (200, 201), ln.text
        jobs[name] = o["id"]
    work = (await client.get("/api/timeclock/my-work", headers=tech)).json()
    assert {o["order_id"]: o["can_open"] for o in work["orders"]} == {jobs["mine"]: True, jobs["line only"]: False}
    line = next(ln for ln in work["lines"] if ln["order_id"] == jobs["line only"])
    r = await client.post("/api/timeclock/start", json={"order_id": line["order_id"], "order_line_id": line["line_id"]}, headers=tech)
    assert r.status_code == 201, r.text
    entries = (await client.get("/api/timeclock/entries", headers=tech)).json()["items"]
    assert [e["can_open"] for e in entries] == [False]
    assert (await client.get(f"/api/orders/{jobs['line only']}", headers=tech)).status_code == 403


@pytest.mark.asyncio
async def test_planned_against_worked_counts_what_the_timesheet_counts(client, tenant, db):
    from backend.models import Employee, Role
    worker, wid = await _emp_headers(client, tenant, perms={"can_manage_payroll": False})
    ids = []
    for hour in ("09", "12"):
        r = await client.post("/api/timeclock/entries", json={"employee_id": wid, "category": "admin",
            "started_at": f"2026-08-05T{hour}:00:00Z", "duration_min": 60}, headers=tenant)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    assert (await client.delete(f"/api/timeclock/entries/{ids[0]}", headers=tenant)).status_code in (200, 204)
    q = f"employee_id={wid}&date_from=2026-08-01&date_to=2026-08-31"
    got = (await client.get(f"/api/schedules/compare?{q}", headers=tenant)).json()
    sheet = (await client.get(f"/api/timeclock/timesheet?{q}", headers=tenant)).json()
    assert got["actual_hours"] == sheet["total_hours"] == 1.0

    boss, bid = await _emp_headers(client, tenant, perms={"can_manage_payroll": True})
    role = await db.get(Role, (await db.get(Employee, bid)).role_id)
    role.payroll_scope, role.payroll_employee_ids = "selected", [bid]
    await db.commit()
    assert (await client.get(f"/api/schedules/compare?{q}", headers=boss)).status_code == 403
