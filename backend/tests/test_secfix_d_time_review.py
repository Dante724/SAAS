"""Security fix wave, PR D (audit logic F3 / H5): staff time requests.

The probe (`test_probe_time::test_tech_manual_entry_not_flagged`) showed a technician with no payroll
rights could log 20 hours for themself, backdated or in the future, and the next timesheet approval
paid it (520) without anyone being asked to look. Now:

- time someone logs or changes for themself, and time logged through the API, is a "Request": it is
  flagged for review, keeps the reason and the creator, and holds up approval of its period until a
  manager confirms it (owner call D1). Normal clock punches are never flagged;
- a manager's entry for someone else counts as reviewed by that manager, labelled "Added by <name>"
  (D1); the owner's own entries count as self-approved, labelled so (D4);
- future ends, entries over 24 h and overlaps are refused; 12 h or more is flagged (D2);
- requests aren't declined by age (D3);
- an edit of an approved entry's times takes it back out of payroll (the reopen wage reversal);
- nobody confirms or approves their own hours, and only approved hours reach payroll.
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

pytestmark = pytest.mark.asyncio


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
def _now():
    return datetime.utcnow().replace(microsecond=0)


def _at(days_ago: int, hour: int = 6) -> datetime:
    d = _now() - timedelta(days=days_ago)
    return d.replace(hour=hour, minute=0, second=0)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


WIN = {"date_from": (_now() - timedelta(days=45)).date().isoformat(),
       "date_to": (_now() + timedelta(days=1)).date().isoformat()}


async def _register(client):
    email = f"sd-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Olivia Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    body = r.json()
    H = {"Authorization": f"Bearer {body['access_token']}"}
    me = (await client.get("/api/auth/me", headers=H)).json()
    return H, body["org_id"], me["id"]


async def _role(db, org_id, perms=None):
    from backend.models import Role
    if perms is None:
        return (await db.execute(select(Role.id).where(Role.org_id == org_id, Role.name == "admin"))).scalar_one()
    role = Role(org_id=org_id, name=f"r-{uuid.uuid4().hex[:4]}", permissions=perms)
    db.add(role)
    await db.commit()
    return role.id


async def _teammate(client, db, H, role_id, name, rate=20):
    from backend.models import Employee
    email = f"tm-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": name, "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    e = (await db.execute(select(Employee).where(Employee.id == eid))).scalar_one()
    e.hourly_cost_rate = rate
    await db.commit()
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return eid, {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _shop(client, db):
    """Owner, a manager (Marc, payroll rights) and a technician (Tom, none)."""
    H, org, owner = await _register(client)
    mgr, MH = await _teammate(client, db, H, await _role(db, org), "Marc Manager")
    tech, TH = await _teammate(client, db, H, await _role(db, org, {"can_manage_payroll": False,
                                                                   "can_view_payroll": False}), "Tom Tech")
    return {"H": H, "org": org, "owner": owner, "mgr": mgr, "MH": MH, "tech": tech, "TH": TH}


async def _add(client, headers, start: datetime, minutes: float, **kw):
    return await client.post("/api/timeclock/entries", json={
        "category": "admin", "started_at": _iso(start), "duration_min": minutes, **kw}, headers=headers)


async def _approve(client, H, emp):
    return await client.post("/api/timeclock/timesheet/approve", json={"employee_id": emp, **WIN}, headers=H)


async def _wages(db, org, emp) -> float:
    from backend.models import EmployeeBalanceLedger as L
    db.expire_all()
    return float((await db.execute(select(func.coalesce(func.sum(L.amount), 0)).where(
        L.org_id == org, L.employee_id == emp, L.entry_type == "hourly_wage"))).scalar())


async def _fresh(db, rid):
    from backend.models import TimeEntry
    return (await db.execute(select(TimeEntry).where(TimeEntry.id == rid)
                             .execution_options(populate_existing=True))).scalar_one()


async def _sheet_entry(client, H, emp, eid):
    r = await client.get("/api/timeclock/timesheet", params={"employee_id": emp, **WIN}, headers=H)
    assert r.status_code == 200, r.text
    return next(x for x in r.json()["entries"] if x["id"] == eid)


# ── the probe, flipped ────────────────────────────────────────────────────────────────────────────
async def test_probe_self_logged_manual_time_is_a_request_and_blocks_approval(client, db):
    s = await _shop(client, db)
    start = _at(3)
    # no reason: refused with what to do next
    r = await _add(client, s["TH"], start, 1200)
    assert r.status_code == 422, r.text
    assert "Say why you're adding this time" in r.text
    # in the future: refused
    r = await _add(client, s["TH"], _now() + timedelta(hours=2), 60, reason="extra shift")
    assert r.status_code == 400, r.text
    assert "can't end in the future" in r.text
    # the 20 h self-logged entry is created, but as a request
    r = await _add(client, s["TH"], start, 1200, reason="forgot to start the timer")
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    e = await _fresh(db, eid)
    assert e.needs_review is True and e.review_reason == "manual"
    assert e.request_reason == "forgot to start the timer" and e.created_by_id == s["tech"]
    assert (e.original_started_at, e.original_ended_at) == (e.started_at, e.ended_at)
    assert r.json()["request"] is True
    # the manager's approval of the range is held up, naming it
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 409, r.text
    [f] = r.json()["detail"]["flagged"]
    assert "added this time by hand" in f["reason"] and "forgot to start the timer" in f["reason"]
    assert f["request"] is True and f["created_by_name"] == "Tom Tech"
    assert f["request_reason"] == "forgot to start the timer"
    assert await _wages(db, s["org"], s["tech"]) == 0          # was 520 with no question asked
    assert (await _fresh(db, eid)).state == "stopped"
    # a manager confirms it, then the range approves and pays
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": [eid], "reason": "Checked with Tom"},
                          headers=s["MH"])
    assert r.status_code == 200 and r.json()["confirmed"] == 1, r.text
    e = await _fresh(db, eid)
    assert e.needs_review is False and e.reviewed_by_id == s["mgr"] and e.reviewed_at is not None
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 200, r.text
    assert r.json()["wage_posted"] == 520


# ── normal punches are never flagged ─────────────────────────────────────────────────────────────
async def test_normal_clock_punches_are_never_flagged(client, db):
    from backend.models import Shift, TimeEntry
    s = await _shop(client, db)
    T = s["TH"]
    r = await client.post("/api/timeclock/start", json={"category": "admin"}, headers=T)
    assert r.status_code == 201, r.text
    r = await client.post("/api/timeclock/start?switch=true", json={"category": "other"}, headers=T)   # a switch
    assert r.status_code == 201, r.text
    r = await client.post("/api/timeclock/stop", headers=T)
    assert r.status_code == 200, r.text
    r = await client.post("/api/timeclock/shift/clock-in", headers=T)
    assert r.status_code == 201, r.text
    r = await client.post("/api/timeclock/shift/clock-out", headers=T)
    assert r.status_code == 200, r.text
    db.expire_all()
    rows = (await db.execute(select(TimeEntry).where(TimeEntry.employee_id == s["tech"]))).scalars().all()
    assert len(rows) == 2
    for e in rows:
        assert e.needs_review is False and e.review_reason is None and e.source == "timer", e
    shifts = (await db.execute(select(Shift).where(Shift.employee_id == s["tech"]))).scalars().all()
    assert shifts and not any(x.needs_review for x in shifts)
    # the timesheet shows no Request, and the range approves in one step, as today
    for e in rows:
        x = await _sheet_entry(client, s["MH"], s["tech"], e.id)
        assert x["request"] is False and x["created_by_name"] is None
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 200, r.text


# ── nobody approves their own hours ──────────────────────────────────────────────────────────────
async def test_nobody_confirms_or_approves_their_own_hours(client, db):
    s = await _shop(client, db)
    r = await _add(client, s["MH"], _at(2), 240, reason="stock take after hours")
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    assert (await _fresh(db, eid)).needs_review is True           # a manager's own time is a request too
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": [eid], "reason": "ok"}, headers=s["MH"])
    assert r.status_code == 403, r.text
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={"reason": "ok"}, headers=s["MH"])
    assert r.status_code == 200 and r.json()["needs_review"] is True, r.text   # own save never clears
    r = await client.post(f"/api/timeclock/entries/{eid}/approve", headers=s["MH"])
    assert r.status_code == 403, r.text
    r = await _approve(client, s["MH"], s["mgr"])
    assert r.status_code == 403, r.text
    assert await _wages(db, s["org"], s["mgr"]) == 0
    # the owner (or another manager) can
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": [eid], "reason": "ok"}, headers=s["H"])
    assert r.status_code == 200 and r.json()["confirmed"] == 1, r.text
    assert (await _approve(client, s["H"], s["mgr"])).status_code == 200


async def test_confirm_all_clears_a_batch_of_other_peoples_requests(client, db):
    from backend.models import TimeEntryAudit
    s = await _shop(client, db)
    ids = []
    for d in (5, 4, 3):
        r = await _add(client, s["TH"], _at(d), 60, reason=f"day {d}")
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    own = (await _add(client, s["MH"], _at(5), 60, reason="mine")).json()["id"]
    # a technician can't confirm anything
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": ids}, headers=s["TH"])
    assert r.status_code == 403, r.text
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": [*ids, own]}, headers=s["MH"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["confirmed"] == 3 and [x["id"] for x in body["skipped"]] == [own]
    for i in ids:
        e = await _fresh(db, i)
        assert e.needs_review is False and e.reviewed_by_id == s["mgr"]
    assert (await _fresh(db, own)).needs_review is True
    db.expire_all()
    rows = (await db.execute(select(TimeEntryAudit).where(
        TimeEntryAudit.time_entry_id.in_(ids), TimeEntryAudit.action == "confirm"))).scalars().all()
    assert len(rows) == 3 and all(a.actor_id == s["mgr"] for a in rows)
    assert (await _approve(client, s["MH"], s["tech"])).status_code == 200


async def test_approving_time_follows_the_approve_hours_right(client, db):
    s = await _shop(client, db)
    no_time = await _role(db, s["org"], {"can_manage_payroll": True, "can_approve_time": False})
    pay, PH = await _teammate(client, db, s["H"], no_time, "Pat Payroll")
    eid = (await _add(client, s["MH"], _at(2), 60, employee_id=s["tech"])).json()["id"]
    assert (await client.post(f"/api/timeclock/entries/{eid}/approve", headers=PH)).status_code == 403
    assert (await _approve(client, PH, s["tech"])).status_code == 403
    r = await client.post("/api/timeclock/entries/confirm", json={"ids": [eid]}, headers=PH)
    assert r.status_code == 403, r.text
    # and a manager entry made by someone without the right is a request, not reviewed
    r = await _add(client, PH, _at(3), 60, employee_id=s["tech"], reason="covering")
    assert r.status_code == 201, r.text
    assert (await _fresh(db, r.json()["id"])).needs_review is True
    from backend.services.permissions import ALL_CODES, CATALOG, PENDING_CODES
    assert "can_approve_time" in ALL_CODES and "can_approve_time" not in PENDING_CODES
    assert "can_approve_time" in dict(CATALOG["Payroll"])


async def test_a_no_role_employee_who_is_not_the_owner_manages_nobody(client, db):
    from backend.models import Employee
    s = await _shop(client, db)
    e = (await db.execute(select(Employee).where(Employee.id == s["tech"]))).scalar_one()
    e.role_id = None
    await db.commit()
    r = await _add(client, s["TH"], _at(2), 60, employee_id=s["mgr"], reason="x")
    assert r.status_code == 403, r.text
    r = await client.get("/api/timeclock/entries", headers=s["TH"])
    assert r.status_code == 200 and all(x["employee_id"] == s["tech"] for x in r.json()["items"])


# ── edits ─────────────────────────────────────────────────────────────────────────────────────────
async def test_an_edit_after_approval_takes_the_entry_out_of_payroll(client, db):
    from backend.models import TimeEntryAudit
    s = await _shop(client, db)
    start = _at(4)
    eid = (await _add(client, s["MH"], start, 480, employee_id=s["tech"])).json()["id"]
    assert (await _approve(client, s["MH"], s["tech"])).status_code == 200
    assert await _wages(db, s["org"], s["tech"]) == 160
    # the technician changes their approved hours: back to stopped, a request, wage taken back
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={
        "ended_at": _iso(start + timedelta(hours=9)), "reason": "stayed late"}, headers=s["TH"])
    assert r.status_code == 200, r.text
    e = await _fresh(db, eid)
    assert e.state == "stopped" and e.approved_by_id is None
    assert e.needs_review is True and e.review_reason == "self_edit" and e.request_reason == "stayed late"
    assert (e.original_started_at, e.original_ended_at) == (start, start + timedelta(hours=8))
    assert await _wages(db, s["org"], s["tech"]) == 0
    db.expire_all()
    assert (await db.execute(select(TimeEntryAudit.id).where(
        TimeEntryAudit.time_entry_id == eid, TimeEntryAudit.action == "unapprove"))).first()
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 409 and "changed their own hours" in r.text, r.text
    # the manager confirms; approval pays the new hours once (8 h + 1 h overtime)
    assert (await client.post("/api/timeclock/entries/confirm", json={"ids": [eid]}, headers=s["MH"])).status_code == 200
    assert (await _approve(client, s["MH"], s["tech"])).status_code == 200
    assert await _wages(db, s["org"], s["tech"]) == 190
    # a manager's own correction of approved time also takes it back, but needs no confirm
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={
        "ended_at": _iso(start + timedelta(hours=8))}, headers=s["MH"])
    assert r.status_code == 200, r.text
    assert await _wages(db, s["org"], s["tech"]) == 0
    e = await _fresh(db, eid)
    assert e.state == "stopped" and e.needs_review is False and e.reviewed_by_id == s["mgr"]
    assert (e.original_started_at, e.original_ended_at) == (start, start + timedelta(hours=8))


async def test_an_edit_into_accrued_payroll_is_refused(client, db):
    from backend.models import PayrollRun
    s = await _shop(client, db)
    start = _at(4)
    eid = (await _add(client, s["MH"], start, 480, employee_id=s["tech"])).json()["id"]
    assert (await _approve(client, s["MH"], s["tech"])).status_code == 200
    day = start.date()
    db.add(PayrollRun(org_id=s["org"], employee_id=s["tech"], period_start=day - timedelta(days=1),
                      period_end=day + timedelta(days=1), status="accrued"))
    await db.commit()
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={
        "ended_at": _iso(start + timedelta(hours=9)), "reason": "late"}, headers=s["MH"])
    assert r.status_code == 409, r.text
    assert "already confirmed" in r.text and "bonus or penalty" in r.text
    e = await _fresh(db, eid)
    assert e.state == "approved" and e.duration_sec == 8 * 3600
    assert await _wages(db, s["org"], s["tech"]) == 160


async def test_self_edit_keeps_the_first_punch_and_is_a_request(client, db):
    s = await _shop(client, db)
    r = await client.post("/api/timeclock/start", json={"category": "admin"}, headers=s["TH"])
    eid = r.json()["id"]
    assert (await client.post("/api/timeclock/stop", headers=s["TH"])).status_code == 200
    e = await _fresh(db, eid)
    punch = (e.started_at, e.ended_at)
    new_start = e.started_at - timedelta(hours=1)
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={
        "started_at": _iso(new_start), "reason": "forgot to start the timer"}, headers=s["TH"])
    assert r.status_code == 200, r.text
    assert r.json()["request"] is True and r.json()["review_reason"] == "self_edit"
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={
        "started_at": _iso(new_start - timedelta(minutes=5)), "reason": "a bit earlier"}, headers=s["TH"])
    e = await _fresh(db, eid)
    assert (e.original_started_at, e.original_ended_at) == punch     # the clock's punch, kept once
    x = await _sheet_entry(client, s["MH"], s["tech"], eid)
    assert x["original_started_at"] and x["request_reason"] == "a bit earlier"


async def test_voiding_a_request_and_logging_it_again_is_still_a_request(client, db):
    s = await _shop(client, db)
    eid = (await _add(client, s["TH"], _at(2), 120, reason="x")).json()["id"]
    assert (await client.delete(f"/api/timeclock/entries/{eid}", headers=s["TH"])).status_code == 200
    r = await _add(client, s["TH"], _at(2), 120, reason="again")
    assert r.status_code == 201 and (await _fresh(db, r.json()["id"])).needs_review is True


# ── D2: refused and flagged ──────────────────────────────────────────────────────────────────────
async def test_future_too_long_and_overlapping_entries_are_refused(client, db):
    s = await _shop(client, db)
    for headers, extra in ((s["TH"], {}), (s["MH"], {"employee_id": s["tech"]}), (s["H"], {})):
        r = await _add(client, headers, _now() - timedelta(minutes=30), 60, reason="r", **extra)
        assert r.status_code == 400 and "can't end in the future" in r.text, r.text
        r = await _add(client, headers, _at(10), 24 * 60 + 1, reason="r", **extra)
        assert r.status_code == 400 and "longer than 24 hours" in r.text, r.text
    assert (await _add(client, s["MH"], _at(6), 120, employee_id=s["tech"])).status_code == 201
    r = await _add(client, s["MH"], _at(6) + timedelta(hours=1), 120, employee_id=s["tech"])
    assert r.status_code == 409, r.text
    # the API is held to the same rules
    k = await client.post("/api/api-keys", json={"name": "zap", "scopes": ["read", "write"], "password": "pw-test-12345"}, headers=s["H"])
    A = {"Authorization": f"Bearer {k.json()['key']}"}
    r = await client.post("/api/v1/time-entries", headers=A, json={
        "employee_id": s["tech"], "started_at": _iso(_now() - timedelta(minutes=10)), "duration_min": 60})
    assert r.status_code == 400 and "future" in r.text, r.text


async def test_twelve_hours_or_more_is_flagged_even_from_a_manager(client, db):
    s = await _shop(client, db)
    r = await _add(client, s["MH"], _at(8), 12 * 60, employee_id=s["tech"])
    assert r.status_code == 201, r.text
    e = await _fresh(db, r.json()["id"])
    assert e.needs_review is True and e.review_reason == "too_long"
    assert r.json()["request"] is False
    r = await _approve(client, s["H"], s["tech"])
    assert r.status_code == 409 and "longer than a 12 h shift" in r.text, r.text
    # 11 h 59 is not
    r = await _add(client, s["MH"], _at(9), 12 * 60 - 1, employee_id=s["tech"])
    assert (await _fresh(db, r.json()["id"])).needs_review is False


# ── D1 / D4 labels ───────────────────────────────────────────────────────────────────────────────
async def test_a_managers_entry_for_someone_else_is_reviewed_and_labelled(client, db):
    s = await _shop(client, db)
    r = await _add(client, s["MH"], _at(2), 120, employee_id=s["tech"])
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    e = await _fresh(db, eid)
    assert e.needs_review is False and e.created_by_id == s["mgr"] and e.reviewed_by_id == s["mgr"]
    x = await _sheet_entry(client, s["MH"], s["tech"], eid)
    assert x["request"] is False and x["created_by_name"] == "Marc Manager" and x["self_approved"] is False
    assert (await _approve(client, s["H"], s["tech"])).status_code == 200


async def test_the_owners_own_entries_are_self_approved_and_labelled(client, db):
    s = await _shop(client, db)
    r = await _add(client, s["H"], _at(2), 120)
    assert r.status_code == 201, r.text                     # no reason needed: nobody to ask
    eid = r.json()["id"]
    e = await _fresh(db, eid)
    assert e.needs_review is False and e.reviewed_by_id == s["owner"] and e.created_by_id == s["owner"]
    x = await _sheet_entry(client, s["H"], s["owner"], eid)
    assert x["self_approved"] is True and x["request"] is False


async def test_api_time_is_a_request_and_clients_still_get_201(client, db):
    s = await _shop(client, db)
    k = await client.post("/api/api-keys", json={"name": "zap", "scopes": ["read", "write"], "password": "pw-test-12345"}, headers=s["H"])
    A = {"Authorization": f"Bearer {k.json()['key']}"}
    r = await client.post("/api/v1/time-entries", headers=A, json={
        "employee_id": s["tech"], "started_at": _iso(_at(3)), "duration_min": 90})
    assert r.status_code == 201, r.text
    e = await _fresh(db, r.json()["data"]["id"])
    assert e.needs_review is True and e.review_reason == "api"
    assert e.request_reason == "Logged through the API" and e.created_by_id == s["owner"]
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 409 and "logged through the API" in r.text, r.text


# ── only approved hours reach payroll; old requests wait ─────────────────────────────────────────
async def test_only_approved_hours_reach_payroll(client, db):
    s = await _shop(client, db)
    eid = (await _add(client, s["TH"], _at(3), 240, reason="weekend job")).json()["id"]
    assert await _wages(db, s["org"], s["tech"]) == 0
    assert (await client.post("/api/timeclock/entries/confirm", json={"ids": [eid]}, headers=s["MH"])).status_code == 200
    assert await _wages(db, s["org"], s["tech"]) == 0              # confirming isn't paying
    r = await client.post(f"/api/timeclock/entries/{eid}/approve", headers=s["MH"])
    assert r.status_code == 200 and r.json()["wage_posted"] == 80, r.text
    assert await _wages(db, s["org"], s["tech"]) == 80


async def test_old_requests_stay_pending(client, db):
    s = await _shop(client, db)
    eid = (await _add(client, s["TH"], _at(40), 60, reason="old")).json()["id"]
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 409, r.text
    assert (await _fresh(db, eid)).state == "stopped"


async def test_attendance_paid_staff_are_not_held_up_by_a_labour_request(client, db):
    from backend.models import Employee
    s = await _shop(client, db)
    e = (await db.execute(select(Employee).where(Employee.id == s["tech"]))).scalar_one()
    e.hourly_basis = "attendance"
    await db.commit()
    r = await _add(client, s["TH"], _at(3), 60, reason="job time")
    assert r.status_code == 201 and (await _fresh(db, r.json()["id"])).needs_review is True
    r = await _approve(client, s["MH"], s["tech"])
    assert r.status_code == 200 and r.json()["wage_posted"] == 0, r.text


async def test_the_activity_log_reads_like_a_sentence():
    from types import SimpleNamespace

    from backend.services.activity_text import render
    names = {"t": "Tom Tech", "m": "Marc Manager"}

    def row(action, actor, emp, minutes=90):
        return SimpleNamespace(action=action, actor_id=actor, actor_type="staff", api_key_id=None, entity_type="time_entry",
                               entity_id="x", diff={"employee_id": emp, "minutes": minutes}, before=None, after=None,
                               approver_id=None, subject=None, source="web")
    assert render(row("time_entry.request", "t", "t"), names, True) == \
        "Tom Tech logged time by hand for themself, waiting for a manager (1h 30m)"
    assert render(row("time_entry.confirm", "m", "t", 45), names, True) == \
        "Marc Manager confirmed hand-logged time for Tom Tech (45m)"
    assert render(row("time_entry.self_edit", "t", "t"), names, True).startswith("Tom Tech changed their own hours")
