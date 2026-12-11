"""P2-20: a print-ready rota and a per-person, per-day timesheet (print view and CSV).

GET /api/schedules/rota             everyone's planned shifts and absences, a row per person
GET /api/schedules/timesheet-days   worked time per person per day (JSON, or ?format=csv)

The rota follows the planned-shift list's rule (anyone in the shop may read it; names only). The
timesheet follows the timesheet screen's rule: your own days always, anyone else's only with payroll
rights and inside the role's payroll scope. Neither carries pay or cost.
"""
import csv
import io
import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from backend.models import Employee, Role, TimeEntry, WorkSchedule
from backend.services.auth import hash_password

pytestmark = pytest.mark.asyncio
PW = "pw-test-12345"
D0 = date(2026, 11, 2)      # a Monday


async def _shop(client, name="Owner"):
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": name, "email": f"p2r-{uuid.uuid4().hex[:8]}@t.dev", "password": PW})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = (await client.get("/api/auth/me", headers=H)).json()
    return H, r.json()["org_id"], me["id"]


async def _person(client, db, org_id, name, perms=None, **role_kw):
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:5]}", permissions=perms or {}, perms_explicit=True, **role_kw)
    db.add(role)
    await db.flush()
    email = f"p-{uuid.uuid4().hex[:6]}@p2r.test"
    e = Employee(org_id=org_id, name=name, email=email, password_hash=hash_password(PW), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    tok = (await client.post("/api/auth/token", data={"username": email, "password": PW})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, e


def _entry(org, emp, day, start_h, hours, *, order_id=None, billable=True, state="stopped", category="job"):
    s = datetime.combine(day, datetime.min.time()) + timedelta(hours=start_h)
    return TimeEntry(org_id=org, employee_id=emp, started_at=s, ended_at=s + timedelta(hours=hours),
                     duration_sec=int(hours * 3600), billable=billable, state=state, category=category,
                     order_id=order_id, cost_rate=25, source="manual")


async def _seed(db, org, a, b):
    db.add_all([
        WorkSchedule(org_id=org, employee_id=a, day=D0, kind="shift", start_min=9 * 60, end_min=17 * 60),
        WorkSchedule(org_id=org, employee_id=a, day=D0 + timedelta(days=1), kind="vacation"),
        WorkSchedule(org_id=org, employee_id=b, day=D0, kind="shift", start_min=12 * 60, end_min=20 * 60, note="Late"),
        _entry(org, a, D0, 9, 4),
        _entry(org, a, D0, 13.5, 5.5, billable=False, state="approved"),
        _entry(org, a, D0 + timedelta(days=2), 10, 2, state="void"),        # void: never counted
        _entry(org, b, D0, 12, 3),
    ])
    await db.commit()


async def test_rota_lists_everyone_by_day(client, db):
    H, org, me = await _shop(client)
    _, ann = await _person(client, db, org, "Ann")
    _, bob = await _person(client, db, org, "Bob")
    await _seed(db, org, ann.id, bob.id)
    r = await client.get(f"/api/schedules/rota?date_from={D0}&date_to={D0 + timedelta(days=6)}", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["days"][0] == D0.isoformat() and len(d["days"]) == 7
    people = {p["name"]: p for p in d["people"]}
    assert {"Ann", "Bob", "Owner"} <= set(people)
    ann_d = people["Ann"]["days"]
    assert ann_d[D0.isoformat()] == [{"kind": "shift", "start": "09:00", "end": "17:00", "note": None, "planned_hours": 8.0}]
    assert ann_d[(D0 + timedelta(days=1)).isoformat()][0]["kind"] == "vacation"
    assert people["Ann"]["planned_hours"] == 8.0
    assert people["Bob"]["days"][D0.isoformat()][0]["note"] == "Late"
    assert people["Owner"]["days"] == {}
    assert "cost" not in r.text and "wage" not in r.text


async def test_rota_is_any_staff_and_stays_in_the_shop(client, db):
    H, org, _ = await _shop(client)
    SH, ann = await _person(client, db, org, "Ann")
    H2, org2, other = await _shop(client, "Zed")
    db.add(WorkSchedule(org_id=org2, employee_id=other, day=D0, kind="shift"))
    await db.commit()
    r = await client.get(f"/api/schedules/rota?date_from={D0}&date_to={D0}", headers=SH)
    assert r.status_code == 200
    assert "Zed" not in {p["name"] for p in r.json()["people"]}


async def test_rota_and_timesheet_reject_bad_ranges(client):
    H, _, _ = await _shop(client)
    for path in ("rota", "timesheet-days"):
        assert (await client.get(f"/api/schedules/{path}?date_from=x&date_to={D0}", headers=H)).status_code in (400, 422)
        assert (await client.get(f"/api/schedules/{path}?date_from={D0}&date_to={D0 - timedelta(days=1)}",
                                 headers=H)).status_code in (400, 422)
        far = D0 + timedelta(days=100)
        assert (await client.get(f"/api/schedules/{path}?date_from={D0}&date_to={far}", headers=H)).status_code in (400, 422)


async def test_timesheet_days_per_person_per_day(client, db):
    H, org, me = await _shop(client)
    _, ann = await _person(client, db, org, "Ann")
    _, bob = await _person(client, db, org, "Bob")
    await _seed(db, org, ann.id, bob.id)
    r = await client.get(f"/api/schedules/timesheet-days?date_from={D0}&date_to={D0 + timedelta(days=6)}", headers=H)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    key = {(x["employee_name"], x["date"]): x for x in rows}
    a0 = key[("Ann", D0.isoformat())]
    assert a0["planned"] == "09:00–17:00" and a0["first_in"] == "09:00" and a0["last_out"] == "19:00"
    assert a0["worked_hours"] == 9.5 and a0["billable_hours"] == 4.0 and a0["overtime_hours"] == 1.5
    assert a0["entries"] == 2 and a0["approved"] == 1
    a1 = key[("Ann", (D0 + timedelta(days=1)).isoformat())]
    assert a1["planned"] == "Vacation" and a1["worked_hours"] == 0
    assert ("Ann", (D0 + timedelta(days=2)).isoformat()) not in key      # only a void entry: nothing
    assert key[("Bob", D0.isoformat())]["worked_hours"] == 3.0
    assert "cost" not in r.text and "rate" not in r.text
    # sorted by person, then day
    assert [(x["employee_name"], x["date"]) for x in rows] == sorted((x["employee_name"], x["date"]) for x in rows)
    totals = {t["employee_name"]: t for t in r.json()["totals"]}
    assert totals["Ann"]["worked_hours"] == 9.5


async def test_timesheet_days_csv(client, db):
    H, org, _ = await _shop(client)
    _, ann = await _person(client, db, org, "=HYPERLINK(\"x\")")    # a formula-looking name stays text
    _, bob = await _person(client, db, org, "Bob")
    await _seed(db, org, ann.id, bob.id)
    r = await client.get(f"/api/schedules/timesheet-days?date_from={D0}&date_to={D0 + timedelta(days=6)}&format=csv",
                         headers=H)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and ".csv" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][:4] == ["Employee", "Date", "Planned", "First in"]
    names = {x[0] for x in rows[1:]}
    assert "'=HYPERLINK(\"x\")" in names and "Bob" in names


async def test_timesheet_days_follow_payroll_rights(client, db):
    H, org, me = await _shop(client)
    SH, ann = await _person(client, db, org, "Ann")
    _, bob = await _person(client, db, org, "Bob")
    MH, _mgr = await _person(client, db, org, "Manager", {"can_manage_payroll": True},
                             payroll_scope="selected", payroll_employee_ids=[bob.id])
    await _seed(db, org, ann.id, bob.id)
    q = f"date_from={D0}&date_to={D0 + timedelta(days=6)}"
    staff = (await client.get(f"/api/schedules/timesheet-days?{q}", headers=SH)).json()
    assert {x["employee_name"] for x in staff["rows"]} == {"Ann"}               # only their own
    mgr = (await client.get(f"/api/schedules/timesheet-days?{q}", headers=MH)).json()
    assert {x["employee_name"] for x in mgr["rows"]} == {"Bob"}                 # their payroll scope
    owner = (await client.get(f"/api/schedules/timesheet-days?{q}", headers=H)).json()
    assert {x["employee_name"] for x in owner["rows"]} == {"Ann", "Bob"}


async def test_timesheet_days_stay_in_the_shop(client, db):
    H, org, _ = await _shop(client)
    H2, org2, other = await _shop(client, "Zed")
    db.add(_entry(org2, other, D0, 9, 3))
    await db.commit()
    r = (await client.get(f"/api/schedules/timesheet-days?date_from={D0}&date_to={D0}", headers=H)).json()
    assert r["rows"] == []
    assert (await db.execute(select(TimeEntry).where(TimeEntry.org_id == org2))).scalars().all()


async def _export_rows(db, org):
    from backend.models import AuditLog
    return (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                    AuditLog.action == "timesheet.export"))).scalars().all()


async def test_timesheet_csv_of_others_needs_the_payroll_export_right_and_is_logged(client, db):
    """Downloading other people's time is a payroll export: its own right (as the labour reports)
    and an activity row. The print view keeps the screen's rule."""
    H, org, _ = await _shop(client)
    SH, ann = await _person(client, db, org, "Ann")
    _, bob = await _person(client, db, org, "Bob")
    MH, _m = await _person(client, db, org, "Manager", {"can_manage_payroll": True},
                           payroll_scope="selected", payroll_employee_ids=[bob.id])
    XH, _x = await _person(client, db, org, "Exporter", {"can_manage_payroll": True, "can_export_payroll": True},
                           payroll_scope="selected", payroll_employee_ids=[bob.id])
    await _seed(db, org, ann.id, bob.id)
    q = f"date_from={D0}&date_to={D0 + timedelta(days=6)}"
    assert (await client.get(f"/api/schedules/timesheet-days?{q}", headers=MH)).status_code == 200   # print view
    assert (await client.get(f"/api/schedules/timesheet-days?{q}&format=csv", headers=MH)).status_code == 403
    assert await _export_rows(db, org) == []
    r = await client.get(f"/api/schedules/timesheet-days?{q}&format=csv", headers=XH)
    assert r.status_code == 200, r.text
    rows = await _export_rows(db, org)
    assert len(rows) == 1 and rows[0].actor_id == _x.id
    # your own time is yours to download: no right needed, nothing logged
    assert (await client.get(f"/api/schedules/timesheet-days?{q}&format=csv", headers=SH)).status_code == 200
    assert len(await _export_rows(db, org)) == 1
    # the owner may, and it's logged
    assert (await client.get(f"/api/schedules/timesheet-days?{q}&format=csv", headers=H)).status_code == 200
    assert len(await _export_rows(db, org)) == 2
