"""Starting another job: pause the previous one, run several at once (time split evenly), or ask."""
import asyncio
import os
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.models import Employee, TimeEntry
from backend.routers import timeclock
from backend.services.dates import now_utc

pytestmark = pytest.mark.asyncio

T = "/api/timeclock"
_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="row locks need Postgres")


async def _jobs(client, tenant, n):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "Rae"}, headers=tenant)).json()["id"]
    return [(await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                               headers=tenant)).json()["id"] for _ in range(n)]


async def _setting(client, tenant, **kw):
    r = await client.put("/api/staff/company", json=kw, headers=tenant)
    assert r.status_code == 200, r.text


async def _start(client, tenant, oid, **kw):
    r = await client.post(f"{T}/start?switch=true", json={"order_id": oid, "category": "job", **kw}, headers=tenant)
    assert r.status_code == 201, r.text
    return r.json()


async def _active(client, tenant):
    r = await client.get(f"{T}/active", headers=tenant)
    assert r.status_code == 200, r.text
    return r.json()


async def _ago(db, eid, minutes):
    """The timer was started this long ago."""
    db.expire_all()
    e = (await db.execute(select(TimeEntry).where(TimeEntry.id == eid))).scalar_one()
    e.started_at = now_utc() - timedelta(minutes=minutes)
    await db.commit()


async def _midday(client, tenant):
    """Put the shop's clock around noon, so a timer started an hour or two ago started today."""
    offset = 12 - now_utc().hour                                       # -11 to 12
    await _setting(client, tenant, timezone=f"Etc/GMT{-offset:+d}")    # these names count west as plus


async def _entry(db, eid):
    db.expire_all()
    return (await db.execute(select(TimeEntry).where(TimeEntry.id == eid))).scalar_one()


async def _entries(db, ids):
    db.expire_all()
    rows = (await db.execute(select(TimeEntry).where(TimeEntry.id.in_(ids)))).scalars().all()
    assert len(rows) == len(ids)
    return rows


async def _labour(client, tenant, oid):
    lines = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["lines"]
    return [round(float(ln["qty"]), 2) for ln in lines if ln["line_type"] == "labour"]


def near(sec, minutes, slack=5):
    assert abs(sec - minutes * 60) <= slack, (sec, minutes * 60)


# ── pause the previous job (the default) ──
async def test_default_pauses_the_previous_job_and_offers_resume(client, tenant, db):
    await _midday(client, tenant)
    a, b = await _jobs(client, tenant, 2)
    first = await _start(client, tenant, a)
    await _ago(db, first["id"], 60)
    second = await _start(client, tenant, b)
    assert second["paused_jobs"] == [first["order_number"]]
    s = await _active(client, tenant)
    assert s["when_another"] == "pause" and s["max_jobs"] == 2
    assert [e["order_id"] for e in s["running"]] == [b] and [e["order_id"] for e in s["paused"]] == [a]
    near(s["paused"][0]["day_sec"], 60)
    # resume: the other one pauses, and this job's clock carries on from its hour
    await _start(client, tenant, a)
    s = await _active(client, tenant)
    assert [e["order_id"] for e in s["running"]] == [a] and [e["order_id"] for e in s["paused"]] == [b]
    near(s["running"][0]["day_sec"], 60)
    assert not (await _entry(db, first["id"])).paused


async def test_stop_is_not_pause(client, tenant):
    a, b = await _jobs(client, tenant, 2)
    await _start(client, tenant, a)
    await client.post(f"{T}/stop", headers=tenant)
    assert (await _active(client, tenant))["paused"] == []
    e = await _start(client, tenant, b)
    r = await client.post(f"{T}/entries/{e['id']}/stop?pause=true", headers=tenant)
    assert r.status_code == 200, r.text
    s = await _active(client, tenant)
    assert s["active"] is None and [p["order_id"] for p in s["paused"]] == [b]


async def test_a_double_tap_keeps_the_running_timer(client, tenant):
    (a,) = await _jobs(client, tenant, 1)
    assert (await _start(client, tenant, a))["id"] == (await _start(client, tenant, a))["id"]


async def test_asking_to_keep_both_is_ignored_when_the_shop_pauses(client, tenant):
    a, b = await _jobs(client, tenant, 2)
    await _start(client, tenant, a)
    await _start(client, tenant, b, others="keep")
    assert [e["order_id"] for e in (await _active(client, tenant))["running"]] == [b]


@pytest.mark.parametrize("path", ["start?switch=true", "switch"])
async def test_switching_bills_the_job_left_behind(client, tenant, db, path):
    await _setting(client, tenant, clock_labour_billing=True)
    a, b = await _jobs(client, tenant, 2)
    e = await _start(client, tenant, a)
    await _ago(db, e["id"], 120)
    r = await client.post(f"{T}/{path}", json={"order_id": b}, headers=tenant)
    assert r.status_code == 201, r.text
    assert await _labour(client, tenant, a) == [2.0]


# ── several at once ──
async def test_two_jobs_split_the_time_evenly(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several", clock_labour_billing=True)
    a, b = await _jobs(client, tenant, 2)
    ea, eb = await _start(client, tenant, a), await _start(client, tenant, b)
    await _ago(db, ea["id"], 180)          # alone for an hour, then two hours with b
    await _ago(db, eb["id"], 120)
    s = await _active(client, tenant)
    live = {e["order_id"]: e["duration_sec"] for e in s["running"]}
    near(live[a], 120)
    near(live[b], 60)
    mine = (await client.get(f"{T}/my-work", headers=tenant)).json()
    assert len(mine["running"]) == 2
    panel = (await client.get(f"/api/orders/{a}/labor", headers=tenant)).json()
    near(panel["total_seconds"], 120)
    assert (await client.post(f"{T}/entries/{eb['id']}/stop", headers=tenant)).status_code == 200
    near((await _entry(db, eb["id"])).duration_sec, 60)
    assert (await client.post(f"{T}/entries/{ea['id']}/stop", headers=tenant)).status_code == 200
    near((await _entry(db, ea["id"])).duration_sec, 120)
    assert (await _labour(client, tenant, a), await _labour(client, tenant, b)) == ([2.0], [1.0])


async def test_three_jobs_never_add_up_to_more_than_the_real_time(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several", clock_max_jobs=3)
    ids = [(await _start(client, tenant, o))["id"] for o in await _jobs(client, tenant, 3)]
    for eid, m in zip(ids, (100, 70, 47)):
        await _ago(db, eid, m)
    assert (await client.post(f"{T}/stop", headers=tenant)).status_code == 200    # stops all three
    es = await _entries(db, ids)
    assert all(e.state == "stopped" for e in es)
    real = (max(e.ended_at for e in es) - min(e.started_at for e in es)).total_seconds()
    assert real - 5 <= sum(e.duration_sec for e in es) <= real


async def test_the_limit_pauses_the_oldest(client, tenant):
    await _setting(client, tenant, clock_job_switch="several")
    a, b, c = await _jobs(client, tenant, 3)
    for o in (a, b, c):
        await _start(client, tenant, o)
    s = await _active(client, tenant)
    assert [e["order_id"] for e in s["running"]] == [c, b] and [e["order_id"] for e in s["paused"]] == [a]


async def test_a_break_pauses_every_job(client, tenant):
    await _setting(client, tenant, clock_job_switch="several")
    a, b = await _jobs(client, tenant, 2)
    await _start(client, tenant, a)
    await _start(client, tenant, b)
    r = await client.post(f"{T}/start?switch=true", json={"category": "break"}, headers=tenant)
    assert r.status_code == 201, r.text
    s = await _active(client, tenant)
    assert [e["category"] for e in s["running"]] == ["break"] and len(s["paused"]) == 2
    await _start(client, tenant, a)               # and work ends the break
    assert [e["order_id"] for e in (await _active(client, tenant))["running"]] == [a]


async def test_clocking_out_stops_everything(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several", clock_labour_billing=True)
    a, b, c = await _jobs(client, tenant, 3)
    await client.post(f"{T}/shift/clock-in", headers=tenant)
    ids = [(await _start(client, tenant, o))["id"] for o in (a, b, c)]     # a is paused
    for i in ids[1:]:
        await _ago(db, i, 60)
    r = await client.post(f"{T}/shift/clock-out", headers=tenant)
    assert r.status_code == 200 and r.json()["stopped_timers"] == 2, r.text
    s = await _active(client, tenant)
    assert s["running"] == [] and s["paused"] == []
    assert await _labour(client, tenant, b) == [0.5]


async def test_closing_a_job_splits_its_time_and_drops_its_resume(client, tenant, db):
    from backend.models import Order
    from backend.routers.orders import _stop_job_timers
    await _setting(client, tenant, clock_job_switch="several")
    a, b, c = await _jobs(client, tenant, 3)
    ids = [(await _start(client, tenant, o))["id"] for o in (a, b, c)]     # a is paused
    for i in ids[1:]:
        await _ago(db, i, 60)
    for oid in (a, b):
        order = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
        await _stop_job_timers(db, order)
        await db.commit()
    near((await _entry(db, ids[1])).duration_sec, 30)
    s = await _active(client, tenant)
    assert s["paused"] == [] and [e["order_id"] for e in s["running"]] == [c]


async def test_a_forgotten_pair_stops_at_twelve_hours_in_all(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several")
    ids = [(await _start(client, tenant, o))["id"] for o in await _jobs(client, tenant, 2)]
    for i in ids:
        await _ago(db, i, 30 * 60)
    await client.post(f"{T}/stop", headers=tenant)
    es = await _entries(db, ids)
    assert all(e.needs_review for e in es)
    near(sum(e.duration_sec for e in es), 12 * 60)
    from backend.services import time_review
    rows = (await db.execute(select(TimeEntry))).scalars().all()
    flagged = await time_review.flagged_time(db, rows[0].org_id, {rows[0].employee_id}, now_utc() - timedelta(days=3),
                                             now_utc(), None)
    assert all("stopped at the 12 h limit" in f["reason"] for f in flagged) and len(flagged) == 2


# ── ask each time ──
async def test_ask_follows_the_answer(client, tenant):
    await _setting(client, tenant, clock_job_switch="ask")
    a, b, c = await _jobs(client, tenant, 3)
    await _start(client, tenant, a)
    await _start(client, tenant, b, others="keep")
    assert len((await _active(client, tenant))["running"]) == 2
    await _start(client, tenant, c, others="pause")
    s = await _active(client, tenant)
    assert [e["order_id"] for e in s["running"]] == [c] and len(s["paused"]) == 2
    await _start(client, tenant, a)               # no answer (an older app): the safe one
    assert [e["order_id"] for e in (await _active(client, tenant))["running"]] == [a]


# ── one person's own choice ──
async def test_a_person_can_differ_from_the_shop(client, tenant):
    me = (await client.get("/api/auth/me", headers=tenant)).json()["id"]
    url = f"/api/staff/employees/{me}"
    assert (await client.patch(url, json={"clock_job_switch": "several"}, headers=tenant)).status_code == 200
    a, b = await _jobs(client, tenant, 2)
    await _start(client, tenant, a)
    await _start(client, tenant, b)
    s = await _active(client, tenant)
    assert s["when_another"] == "several" and len(s["running"]) == 2
    assert (await client.patch(url, json={"clock_job_switch": None}, headers=tenant)).status_code == 200
    assert (await _active(client, tenant))["when_another"] == "pause"
    assert (await client.patch(url, json={"clock_job_switch": "all"}, headers=tenant)).status_code == 422


async def test_the_shop_setting_is_checked(client, tenant):
    c = (await client.get("/api/staff/company", headers=tenant)).json()
    assert (c["clock_job_switch"], c["clock_max_jobs"]) == ("pause", 2)
    for bad in ({"clock_job_switch": "x"}, {"clock_max_jobs": 1}, {"clock_max_jobs": 6}):
        assert (await client.put("/api/staff/company", json=bad, headers=tenant)).status_code == 422
    await _setting(client, tenant, clock_job_switch=None, clock_max_jobs=None)


# ── corrections ──
async def _pair(client, tenant, db, minutes=120):
    """Two finished jobs that ran side by side for `minutes`."""
    a, b = await _jobs(client, tenant, 2)
    ids = [(await _start(client, tenant, o))["id"] for o in (a, b)]
    for i in ids:
        await _ago(db, i, minutes)
    await client.post(f"{T}/stop", headers=tenant)
    return (a, b), ids


async def test_an_edit_splits_the_time_again(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several", clock_labour_billing=True)
    (a, b), (ea, eb) = await _pair(client, tenant, db)
    assert (await _labour(client, tenant, a), await _labour(client, tenant, b)) == ([1.0], [1.0])
    e = await _entry(db, ea)
    r = await client.patch(f"{T}/entries/{ea}", json={
        "ended_at": (e.started_at + timedelta(minutes=60)).isoformat()}, headers=tenant)
    assert r.status_code == 200, r.text
    near((await _entry(db, ea)).duration_sec, 30)
    near((await _entry(db, eb)).duration_sec, 90)
    hist = (await client.get(f"{T}/entries/{eb}/audit", headers=tenant)).json()["items"]
    assert hist[-1]["text"] == "Shared time changed from 60 min to 90 min"
    assert (await _labour(client, tenant, a), await _labour(client, tenant, b)) == ([0.5], [1.5])


async def test_a_note_edit_keeps_the_split(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several")
    _, (ea, _eb) = await _pair(client, tenant, db)
    assert (await client.patch(f"{T}/entries/{ea}", json={"note": "x"}, headers=tenant)).status_code == 200
    near((await _entry(db, ea)).duration_sec, 60)


async def test_a_voided_job_gives_its_time_back(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several", clock_labour_billing=True)
    (_a, b), (ea, eb) = await _pair(client, tenant, db)
    assert (await client.delete(f"{T}/entries/{ea}", headers=tenant)).status_code == 200
    near((await _entry(db, eb)).duration_sec, 120)
    assert await _labour(client, tenant, b) == [2.0]


async def test_approved_hours_beside_it_are_not_changed(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several")
    _, (ea, eb) = await _pair(client, tenant, db)
    (await _entry(db, eb)).state = "approved"
    await db.commit()
    r = await client.delete(f"{T}/entries/{ea}", headers=tenant)
    assert r.status_code == 409 and "approved" in r.json()["detail"]
    assert (await _entry(db, ea)).state == "stopped"
    near((await _entry(db, eb)).duration_sec, 60)


async def test_time_added_by_hand_still_cannot_overlap(client, tenant, db):
    await _setting(client, tenant, clock_job_switch="several")
    _, (ea, _eb) = await _pair(client, tenant, db)
    e = await _entry(db, ea)
    r = await client.post(f"{T}/entries", json={
        "started_at": e.started_at.isoformat(), "duration_min": 10, "reason": "x"}, headers=tenant)
    assert r.status_code == 409


@pg_only
@pytest.mark.parametrize("mode,count", [("pause", 1), ("several", 2)])
async def test_starts_at_the_same_moment_respect_the_setting(client, tenant, db, monkeypatch, mode, count):
    await _setting(client, tenant, clock_job_switch=mode)
    orig = timeclock._all_running

    async def slowed(*a, **kw):
        out = await orig(*a, **kw)
        await asyncio.sleep(0.2)
        return out
    monkeypatch.setattr(timeclock, "_all_running", slowed)
    jobs = await _jobs(client, tenant, 3)
    rs = await asyncio.gather(*[client.post(f"{T}/start?switch=true", json={"order_id": o}, headers=tenant)
                                for o in jobs])
    assert [r.status_code for r in rs] == [201] * 3, [r.text for r in rs]
    db.expire_all()
    me = (await db.execute(select(Employee.id))).scalars().all()
    running = (await db.execute(select(TimeEntry).where(
        TimeEntry.employee_id.in_(me), TimeEntry.state == "running"))).scalars().all()
    assert len(running) == count
