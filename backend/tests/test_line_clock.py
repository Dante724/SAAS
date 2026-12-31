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
    assert (p["running"], p["paused"], p["entry_ids"], p["jobs"]) == (True, False, [e], 1)
    near(p["total_seconds"], 25)
    assert await _people(client, H, oid, b) == []
    await _stop(client, H, e, pause=True)
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"], p["entry_ids"]) == (False, True, [])
    near(p["total_seconds"], 25)
    again = await _start(client, H, oid, a)
    [p] = await _people(client, H, oid, a)
    assert (p["running"], p["paused"], p["entry_ids"]) == (True, False, [again])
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


async def test_two_timers_on_one_row_are_both_named(client, db):
    """Several at once: removing a line leaves its timer on the whole job, beside another one there."""
    H, _, loc = await C.shop(client)
    assert (await client.put("/api/staff/company", json={"clock_job_switch": "several"}, headers=H)).status_code == 200
    oid, (a, _b) = await _job(client, H, loc)
    both = [await _start(client, H, oid, a), await _start(client, H, oid)]
    for e in both:
        await _set(db, e, started_at=_ago(30))
    assert (await client.delete(f"/api/orders/{oid}/lines/{a}", headers=H)).status_code == 200
    [p] = await _people(client, H, oid, None)
    assert sorted(p["entry_ids"]) == sorted(both) and p["jobs"] == 2 and p["running"]
    near(p["total_seconds"], 30)
    for e in p["entry_ids"]:
        await _stop(client, H, e, pause=True)
    [p] = await _people(client, H, oid, None)
    assert (p["running"], p["paused"], p["entry_ids"]) == (False, True, [])


async def test_a_clock_past_the_limit_reads_what_it_becomes_when_stopped(client, db):
    H, _, loc = await C.shop(client)
    oid, (a, b) = await _job(client, H, loc)
    e = await _start(client, H, oid, a)
    [p] = await _people(client, H, oid, a)
    assert 12 * 3600 - 60 < p["left_seconds"] <= 12 * 3600
    await _set(db, e, started_at=_ago(15 * 60))
    [live] = await _people(client, H, oid, a)
    assert (live["total_seconds"], live["left_seconds"]) == (12 * 3600, 0)
    active = (await client.get(f"{T}/active", headers=H)).json()["active"]
    assert (active["duration_sec"], active["left_sec"]) == (12 * 3600, 0)
    await _stop(client, H, e)
    [done] = await _people(client, H, oid, a)
    assert done["total_seconds"] == live["total_seconds"]
    # a finished entry keeps the time it has, over the limit too (a manager's own correction)
    me = (await client.get("/api/auth/me", headers=H)).json()["id"]
    await _set(db, e, duration_sec=13 * 3600, ended_at=_ago(120))
    [p] = await _people(client, H, oid, a)
    assert p["employee_id"] == me and p["total_seconds"] == 13 * 3600


async def test_the_limit_changes_only_running_entries():
    """Pay and bills are made from finished entries: their seconds are what was stored, whatever they are."""
    from backend.services.labour import entry_seconds, seconds_left
    now = now_utc()
    for hours in (1, 12, 15, 30):
        start = now - timedelta(hours=hours)
        assert entry_seconds(TimeEntry(started_at=start, ended_at=now, duration_sec=hours * 3600 + 7), now) == hours * 3600 + 7
        assert entry_seconds(TimeEntry(started_at=start), now) == min(hours, 12) * 3600
        assert seconds_left(TimeEntry(started_at=start), now) == max(0, 12 - hours) * 3600


async def test_stopping_a_forgotten_clock_bills_the_same_time(client, db):
    H, _, loc = await C.shop(client)
    r = await client.put("/api/staff/company", json={"clock_labour_billing": True, "default_labour_rate": 100}, headers=H)
    assert r.status_code == 200, r.text
    oid, (a, _b) = await _job(client, H, loc)
    e = await _start(client, H, oid, a)
    await _set(db, e, started_at=_ago(15 * 60), billable_rate=100)
    await _people(client, H, oid, a)                       # reading the live time stores nothing
    db.expire_all()
    row = (await db.execute(select(TimeEntry).where(TimeEntry.id == e))).scalar_one()
    assert row.ended_at is None and not row.duration_sec
    await _stop(client, H, e)
    lines = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"]
    [billed] = [ln for ln in lines if ln["ref_id"] == e]
    assert billed["total"] == 1200                         # 12 h, flagged for review, as before
