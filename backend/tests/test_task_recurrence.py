"""Tasks upgrade — recurrence (Orderry model).

- The next instance is created ON COMPLETION, with its due date from the intended schedule anchor
  (the current due date), never from completed_at — so a weekly task closed late still lands a week
  after the *scheduled* day (no drift).
- A new instance carries the title, rich description, priority, assignees and checklist (reset to
  unticked) and the recurrence rule.
- Completing twice (reopen then complete again) spawns only ONE successor (idempotent).
- A completion blocked by the checklist gate spawns nothing.
- "This and following" edits the series going forward; "this" detaches this occurrence but keeps
  the series running. Deleting "this and following" ends the series; deleting "this" keeps it.
- A "Repeating" filter lists tasks with an active series.
- Creating/editing a repeating series needs can_edit_task_recurrence (OPT-IN, off until granted).
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Employee, Role, Task
from backend.services.auth import hash_password


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    b = r.json()
    return {"Authorization": f"Bearer {b['access_token']}"}, b["org_id"]


async def _employee(client, db, org_id, perms):
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"e-{uuid.uuid4().hex[:8]}@test.dev"
    e = Employee(org_id=org_id, name="Tech", email=email,
                 password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


async def _task(client, H, **kw):
    r = await client.post("/api/tasks", json={"title": "T", **kw}, headers=H)
    return r


async def _done(client, H, tid):
    return await client.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=H)


async def _series(client, H, series_id):
    """Every task in a series, newest due first, via the Repeating-unfiltered list."""
    lst = (await client.get("/api/tasks?archived=false", headers=H)).json()["items"]
    return [t for t in lst if t.get("recurrence_series_id") == series_id]


@pytest.mark.asyncio
async def test_completing_spawns_the_next_instance_schedule_anchored(client):
    H, _ = await _owner(client)
    r = await _task(client, H, due_at="2027-03-01", priority=2,
                    recurrence={"freq": "weekly", "interval": 1})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["recurrence_series_id"]
    assert t["recurrence"] == {"freq": "weekly", "interval": 1}
    # complete it "today" (far from the due date) — the next due is anchored to the schedule
    done = await _done(client, H, t["id"])
    assert done.status_code == 200, done.text
    nxt = [x for x in await _series(client, H, t["recurrence_series_id"]) if x["id"] != t["id"]]
    assert len(nxt) == 1
    n = nxt[0]
    assert n["due_at"].startswith("2027-03-08")   # +7 days from the scheduled 03-01, not from now
    assert n["status"] == "todo" and n["priority"] == 2
    assert n["recurrence"] == {"freq": "weekly", "interval": 1}


@pytest.mark.asyncio
async def test_new_instance_copies_checklist_reset(client):
    H, _ = await _owner(client)
    t = (await _task(client, H, due_at="2027-03-01",
                     recurrence={"freq": "daily", "interval": 2})).json()
    i1 = (await client.post(f"/api/tasks/{t['id']}/checklist", json={"text": "a"}, headers=H)).json()
    await client.post(f"/api/tasks/{t['id']}/checklist", json={"text": "b"}, headers=H)
    await client.patch(f"/api/tasks/{t['id']}/checklist/{i1['id']}", json={"done": True}, headers=H)
    await _done(client, H, t["id"])
    nxt = next(x for x in await _series(client, H, t["recurrence_series_id"]) if x["id"] != t["id"])
    assert nxt["due_at"].startswith("2027-03-03")   # +2 days
    items = (await client.get(f"/api/tasks/{nxt['id']}/checklist", headers=H)).json()["items"]
    assert [i["text"] for i in items] == ["a", "b"]
    assert all(i["done"] is False for i in items)


@pytest.mark.asyncio
async def test_double_complete_spawns_one_successor(client):
    H, _ = await _owner(client)
    t = (await _task(client, H, due_at="2027-03-01",
                     recurrence={"freq": "weekly", "interval": 1})).json()
    await _done(client, H, t["id"])
    # reopen and complete again
    await client.patch(f"/api/tasks/{t['id']}", json={"status": "todo"}, headers=H)
    await _done(client, H, t["id"])
    nxt = [x for x in await _series(client, H, t["recurrence_series_id"]) if x["id"] != t["id"]]
    assert len(nxt) == 1, [x["due_at"] for x in nxt]


@pytest.mark.asyncio
async def test_checklist_gate_block_spawns_nothing(client):
    H, _ = await _owner(client)
    await client.put("/api/staff/company", json={"require_checklist_done_default": True}, headers=H)
    t = (await _task(client, H, due_at="2027-03-01",
                     recurrence={"freq": "weekly", "interval": 1})).json()
    await client.post(f"/api/tasks/{t['id']}/checklist", json={"text": "step"}, headers=H)
    r = await _done(client, H, t["id"])
    assert r.status_code == 422
    assert len(await _series(client, H, t["recurrence_series_id"])) == 1   # only the original


@pytest.mark.asyncio
async def test_repeating_filter(client):
    H, _ = await _owner(client)
    rec = (await _task(client, H, due_at="2027-03-01",
                       recurrence={"freq": "weekly", "interval": 1})).json()
    await _task(client, H)   # a plain one-off
    lst = (await client.get("/api/tasks?repeating=true", headers=H)).json()["items"]
    ids = {t["id"] for t in lst}
    assert rec["id"] in ids
    assert all(t["recurrence"] for t in lst)
    # a completed occurrence is no longer "active" (its rule passes to the successor)
    await _done(client, H, rec["id"])
    lst2 = (await client.get("/api/tasks?repeating=true", headers=H)).json()["items"]
    assert rec["id"] not in {t["id"] for t in lst2}
    assert len(lst2) == 1   # the freshly spawned successor


@pytest.mark.asyncio
async def test_recurrence_needs_permission(client, db):
    H, org_id = await _owner(client)
    Hlimited = await _employee(client, db, org_id, {"can_assign_staff": True})
    r = await _task(client, Hlimited, due_at="2027-03-01",
                    recurrence={"freq": "weekly", "interval": 1})
    assert r.status_code == 403, r.text
    # a plain task is fine for the same role
    assert (await _task(client, Hlimited)).status_code == 201


@pytest.mark.asyncio
async def test_recurrence_requires_a_due_date(client):
    H, _ = await _owner(client)
    r = await _task(client, H, recurrence={"freq": "weekly", "interval": 1})
    assert r.status_code == 422
    assert "due" in r.text.lower()


@pytest.mark.asyncio
async def test_bad_rule_is_422(client):
    H, _ = await _owner(client)
    for bad in ({"freq": "hourly", "interval": 1}, {"freq": "weekly", "interval": 0},
                {"interval": 1}, {"freq": "weekly"}):
        r = await _task(client, H, due_at="2027-03-01", recurrence=bad)
        assert r.status_code == 422, (bad, r.text)


@pytest.mark.asyncio
async def test_edit_following_changes_the_series(client):
    H, _ = await _owner(client)
    t = (await _task(client, H, due_at="2027-03-01",
                     recurrence={"freq": "weekly", "interval": 1})).json()
    # change the cadence for this and following
    r = await client.patch(f"/api/tasks/{t['id']}",
                           json={"recurrence": {"freq": "weekly", "interval": 2},
                                 "recurrence_scope": "this_and_following"}, headers=H)
    assert r.status_code == 200, r.text
    await _done(client, H, t["id"])
    nxt = next(x for x in await _series(client, H, t["recurrence_series_id"]) if x["id"] != t["id"])
    assert nxt["due_at"].startswith("2027-03-15")   # +14 days (interval 2)


@pytest.mark.asyncio
async def test_delete_this_and_following_ends_series_delete_this_keeps_it(client):
    H, _ = await _owner(client)
    # end the series
    t = (await _task(client, H, due_at="2027-03-01",
                     recurrence={"freq": "weekly", "interval": 1})).json()
    r = await client.delete(f"/api/tasks/{t['id']}?recurrence_scope=this_and_following", headers=H)
    assert r.status_code == 200, r.text
    assert await _series(client, H, t["recurrence_series_id"]) == [] \
        or all(x["id"] == t["id"] for x in await _series(client, H, t["recurrence_series_id"]))

    # delete "this" occurrence only -> a successor continues the series
    t2 = (await _task(client, H, due_at="2027-03-01",
                      recurrence={"freq": "weekly", "interval": 1})).json()
    r = await client.delete(f"/api/tasks/{t2['id']}?recurrence_scope=this", headers=H)
    assert r.status_code == 200, r.text
    live = [x for x in await _series(client, H, t2["recurrence_series_id"]) if x["id"] != t2["id"]]
    assert len(live) == 1 and live[0]["due_at"].startswith("2027-03-08")
