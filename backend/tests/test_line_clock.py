"""The clock on each line of work: all of the line's time, who is on it, what this person can resume,
and how many jobs share each second. Times are set around now, so no test depends on the hour."""
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from backend.models import Order, OrderLine, Role, TimeEntry
from backend.services.dates import now_utc
from backend.tests import secfix_c_helpers as C

pytestmark = pytest.mark.asyncio
T = "/api/timeclock"


def near(sec, minutes, slack=5):
    assert abs(sec - minutes * 60) <= slack, (sec, minutes * 60)


async def _job(client, H, loc, n=2):
    lines = [{"kind": "custom", "line_type": "labour", "description": f"Work {i}", "qty": 1, "unit_price": 100,
              "booked_hours": 1} for i in range(n)]
    r = await client.post("/api/orders", headers=H, json={"location_id": loc, "complaint": "x", "lines": lines})
    assert r.status_code == 201, r.text
    got = (await client.get(f"/api/orders/{r.json()['id']}", headers=H)).json()["lines"]
    return r.json()["id"], [ln["id"] for ln in sorted(got, key=lambda x: x["description"])]


async def _start(client, H, oid, line=None, **kw):
    r = await client.post(f"{T}/start?switch=true", headers=H,
                          json={"order_id": oid, "order_line_id": line, "category": "job", **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _stop(client, H, eid, pause=False):
    r = await client.post(f"{T}/entries/{eid}/stop?pause={str(pause).lower()}", json={}, headers=H)
    assert r.status_code == 200, r.text


async def _set(db, eid, **values):
    db.expire_all()
    e = (await db.execute(select(TimeEntry).where(TimeEntry.id == eid))).scalar_one()
    for k, v in values.items():
        setattr(e, k, v)
    await db.commit()


def _ago(minutes):
    return now_utc() - timedelta(minutes=minutes)


async def _labor(client, H, oid):
    r = await client.get(f"/api/orders/{oid}/labor", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def _people(client, H, oid, line):
    return [p for p in (await _labor(client, H, oid))["people"] if p["order_line_id"] == line]


async def test_running_paused_resumed_and_clocked_out(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, b) = await _job(client, H, loc)
    assert await _people(client, H, oid, a) == []
    e = await _start(client, H, oid, a)
    await _set(db, e, started_at=_ago(25))
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"], p["entry_id"], p["jobs"]) == (True, False, e, 1)
    near(p["total_seconds"], 25)
    assert await _people(client, H, oid, b) == []
    await _stop(client, H, e, pause=True)
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"], p["entry_id"]) == (False, True, None)
    near(p["total_seconds"], 25)
    again = await _start(client, H, oid, a)
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"], p["entry_id"]) == (True, False, again)
    near(p["total_seconds"], 25)                  # carries on from where it was
    await _stop(client, H, again)
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"]) == (False, False)


async def test_the_line_keeps_the_time_of_other_days(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    old = await _start(client, H, oid, a)
    await _stop(client, H, old, pause=True)
    await _set(db, old, started_at=_ago(3 * 1440), ended_at=_ago(3 * 1440 - 40), duration_sec=2400)
    [p] = await _people(client, H, oid, a)
    assert p["paused"] is False                   # a paused job is offered for a day
    near(p["total_seconds"], 40)
    now = await _start(client, H, oid, a)
    await _set(db, now, started_at=_ago(10))
    [p] = await _people(client, H, oid, a)
    near(p["total_seconds"], 50)


async def test_switching_lines_pauses_the_first(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, b) = await _job(client, H, loc)
    await _start(client, H, oid, a)
    await _start(client, H, oid, b)
    [pa], [pb] = await _people(client, H, oid, a), await _people(client, H, oid, b)
    assert (pa["paused"], pa["running"]) == (True, False) and (pb["paused"], pb["running"]) == (False, True)


async def test_lines_running_together_share_the_time_and_say_so(client, db):
    H, _, loc = await C.shop(client)
    assert (await client.put("/api/staff/company", json={"clock_job_switch": "several"}, headers=H)).status_code == 200
    oid, (a, b) = await _job(client, H, loc)
    other, _ = await _job(client, H, loc)
    ea, eb = await _start(client, H, oid, a), await _start(client, H, oid, b)
    for e in (ea, eb):
        await _set(db, e, started_at=_ago(30))
    [pa], [pb] = await _people(client, H, oid, a), await _people(client, H, oid, b)
    assert pa["jobs"] == pb["jobs"] == 2
    near(pa["total_seconds"], 15)
    near(pb["total_seconds"], 15)
    await _stop(client, H, eb)
    [pa] = await _people(client, H, oid, a)
    assert pa["jobs"] == 1
    await _start(client, H, other)                # a job elsewhere shares it too
    [pa] = await _people(client, H, oid, a)
    assert pa["jobs"] == 2


async def test_two_people_on_a_line_and_the_whole_job(client, db):
    H, org, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    S, sid = await C.staff(client, H, await C.role(db, org, can_view_all_orders=True), name="Rahul", location_id=loc)
    mine, theirs = await _start(client, H, oid, a), await _start(client, S, oid, a)
    await _set(db, mine, started_at=_ago(10))
    await _set(db, theirs, started_at=_ago(20))
    rows = {p["name"]: p for p in await _people(client, H, oid, a)}
    assert set(rows) == {"Owner", "Rahul"} and all(p["running"] and p["jobs"] == 1 for p in rows.values())
    lab = await _labor(client, H, oid)
    near(sum(p["total_seconds"] for p in lab["people"]), 30)
    assert abs(lab["by_line"][0]["total_seconds"] - 1800) <= 5          # the same number as the report's
    await _start(client, S, oid)                                        # the whole job
    [whole] = await _people(client, H, oid, None)
    assert whole["employee_id"] == sid and whole["running"]


async def test_a_voided_stretch_does_not_count(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    e = await _start(client, H, oid, a)
    await _set(db, e, started_at=_ago(30))
    await _stop(client, H, e, pause=True)
    assert (await client.delete(f"{T}/entries/{e}", headers=H)).status_code == 200
    assert await _people(client, H, oid, a) == []


async def test_nothing_to_resume_on_a_closed_job(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    await _stop(client, H, await _start(client, H, oid, a), pause=True)
    await C.close(client, H, oid)
    [p] = await _people(client, H, oid, a)
    assert p["paused"] is False


async def test_a_role_limited_to_its_own_jobs_cannot_read_another_jobs_clock(client, db):
    H, org, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    await _start(client, H, oid, a)
    me = (await client.get("/api/auth/me", headers=H)).json()["id"]
    (await db.get(Order, oid)).assigned_to_id = me
    rid = await C.role(db, org, can_view_tickets=True)
    (await db.get(Role, rid)).order_scope = "own"
    await db.commit()
    S, _ = await C.staff(client, H, rid, location_id=loc)
    assert (await client.get(f"/api/orders/{oid}/labor", headers=S)).status_code == 403
    X, _, _ = await C.shop(client, "Other shop")
    assert (await client.get(f"/api/orders/{oid}/labor", headers=X)).status_code == 404


async def test_reading_the_clock_adds_no_line_to_the_bill(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, _) = await _job(client, H, loc)
    await _stop(client, H, await _start(client, H, oid, a), pause=True)
    await _labor(client, H, oid)
    n = (await db.execute(select(func.count()).select_from(OrderLine).where(OrderLine.order_id == oid))).scalar()
    assert n == 2
