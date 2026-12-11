"""Phase 2 P2-02 / P2-03: the bulk-run record, the preview (dry run) and undo.

P2-02: every POST /api/orders/bulk writes one bulk_runs row with a bulk_run_rows row per job
       (old and new value, so it can be undone). POST /api/orders/bulk/preview runs the same checks
       without changing anything: "2 will change, 1 skipped (reason)" plus what the change sets off
       through the notification rules ("This will text 2 customers"). silent=True runs the change
       without customer messages, for this run only. Idempotency-Key replays the first run. One
       bulk.completed webhook per run; per-job events past max_events_per_run are dropped.
P2-03: undo of status, assign, priority and archive for 24 hours, refused per job when the job
       changed since the run. Invoices are never undone. Undo needs the same rights as the action.
       Archiving more than 50 jobs needs confirm_count equal to the number of jobs.
"""
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from backend.models import (
    BulkRun,
    BulkRunRow,
    NotificationLog,
    NotificationRule,
    Order,
    WebhookDelivery,
    WebhookEndpoint,
)
from backend.tests.test_orders_bulk_fixes import _person

# ── helpers ─────────────────────────────────────────────────────────────────────────────────────


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _order(client, h, *, phone=True, email=True):
    body = {"name": f"C{uuid.uuid4().hex[:4]}"}
    if phone:
        body["phone"] = f"+1555{uuid.uuid4().int % 10_000_000:07d}"
    if email:
        body["email"] = f"c-{uuid.uuid4().hex[:6]}@example.com"
    r = await client.post("/api/clients", json=body, headers=h)
    assert r.status_code in (200, 201), r.text
    r = await client.post("/api/orders", json={"client_id": r.json()["id"], "complaint": "screen"}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _status_key(client, h, group="in_progress"):
    """A real status of this shop for work orders, in the given group."""
    rows = (await client.get("/api/statuses", headers=h)).json()
    rows = rows if isinstance(rows, list) else rows.get("items", [])
    for s in rows:
        if s.get("status_group") == group and (s.get("record_type") or "work_order") == "work_order":
            return s["key"]
    raise AssertionError(f"no {group} status in {rows}")


async def _bulk(client, h, ids, action, **kw):
    return await client.post("/api/orders/bulk", headers=h, json={"order_ids": ids, "action": action, **kw})


async def _preview(client, h, ids, action, **kw):
    return await client.post("/api/orders/bulk/preview", headers=h,
                             json={"order_ids": ids, "action": action, **kw})


async def _col(db, oid, col):
    db.expire_all()
    return (await db.execute(select(getattr(Order, col)).where(Order.id == oid))).scalar_one()


async def _client_msgs(db, org_id):
    db.expire_all()
    return (await db.execute(select(func.count(NotificationLog.id)).where(
        NotificationLog.org_id == org_id, NotificationLog.scope == "client",
        NotificationLog.trigger_event.in_(("status_changed", "closed", "status_change"))))).scalar()


async def _sms_rule(db, org_id):
    db.add(NotificationRule(org_id=org_id, module="order", scope="client", event="status_changed",
                            channel="sms", active=True))
    await db.commit()


# ── P2-02: preview ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_preview_counts_and_changes_nothing(client, tenant, db):
    st = await _status_key(client, tenant)
    a, b, c = [await _order(client, tenant) for _ in range(3)]
    assert (await _bulk(client, tenant, [c], "set_status", value=st)).status_code == 200
    r = await _preview(client, tenant, [a, b, c, "nope"], "set_status", value=st)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["will_change"] == 2
    reasons = {s["id"]: s["reason"] for s in p["skipped"]}
    assert set(reasons) == {c, "nope"}
    assert p["summary"].startswith("2 will change, 2 skipped (")
    assert p["undoable"] is True
    # nothing moved
    assert await _col(db, a, "status") != st and await _col(db, b, "status") != st


@pytest.mark.asyncio
async def test_preview_says_who_gets_messaged(client, tenant, db):
    me = await _me(client, tenant)
    await _sms_rule(db, me["org_id"])
    st = await _status_key(client, tenant)
    a = await _order(client, tenant)
    b = await _order(client, tenant)
    c = await _order(client, tenant, phone=False)
    p = (await _preview(client, tenant, [a, b, c], "set_status", value=st)).json()
    assert p["messages"]["by_channel"]["sms"] == 2           # c has no phone
    assert "This will text 2 customers" in p["messages"]["text"]
    # assign, priority and archive set off no customer messages
    p2 = (await _preview(client, tenant, [a, b], "set_priority", value="1")).json()
    assert p2["messages"]["customers"] == 0 and p2["messages"]["text"] == ""


@pytest.mark.asyncio
async def test_preview_invoice_is_not_undoable(client, tenant):
    a = await _order(client, tenant)
    p = (await _preview(client, tenant, [a], "create_invoice")).json()
    assert p["undoable"] is False


@pytest.mark.asyncio
async def test_silent_run_sends_no_customer_messages(client, tenant, db):
    me = await _me(client, tenant)
    await _sms_rule(db, me["org_id"])
    st = await _status_key(client, tenant)
    a, b = await _order(client, tenant), await _order(client, tenant)
    before = await _client_msgs(db, me["org_id"])
    r = await _bulk(client, tenant, [a], "set_status", value=st, silent=True)
    assert r.status_code == 200, r.text
    assert await _col(db, a, "status") == st
    assert await _client_msgs(db, me["org_id"]) == before
    # the flag is for that run only: the next run messages as usual
    assert (await _bulk(client, tenant, [b], "set_status", value=st)).status_code == 200
    assert await _client_msgs(db, me["org_id"]) > before


# ── P2-02: the run record ───────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_record_keeps_old_and_new_values(client, tenant, db):
    a, b = await _order(client, tenant), await _order(client, tenant)
    old = await _col(db, a, "priority")
    r = await _bulk(client, tenant, [a, b, "nope"], "set_priority", value="2")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["run_id"] and out["undo_until"]
    run = await db.get(BulkRun, out["run_id"])
    assert run.kind == "bulk" and run.action == "set_priority" and run.entity_type == "order"
    assert run.done_count == 2 and run.skipped_count == 1 and run.undoable is True
    assert run.preview["summary"].startswith("2 will change, 1 skipped")   # the dry run it ran after
    rows = (await db.execute(select(BulkRunRow).where(BulkRunRow.run_id == run.id))).scalars().all()
    by = {x.entity_id: x for x in rows}
    assert by[a].old_value == str(old) and by[a].new_value == "2" and by[a].outcome == "done"
    assert by["nope"].outcome == "skipped" and by["nope"].reason


@pytest.mark.asyncio
async def test_idempotency_key_replays_the_run(client, tenant, db):
    a = await _order(client, tenant)
    h = {**tenant, "Idempotency-Key": uuid.uuid4().hex}
    body = {"order_ids": [a], "action": "set_priority", "value": "1"}
    r1 = await client.post("/api/orders/bulk", headers=h, json=body)
    r2 = await client.post("/api/orders/bulk", headers=h, json=body)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["run_id"] == r2.json()["run_id"]
    me = await _me(client, tenant)
    n = (await db.execute(select(func.count(BulkRun.id)).where(BulkRun.org_id == me["org_id"]))).scalar()
    assert n == 1


@pytest.mark.asyncio
async def test_bulk_completed_webhook_and_event_cap(client, tenant, db, monkeypatch):
    from backend.services import bulk_runs, webhooks
    assert "bulk.completed" in webhooks.EVENT_CATALOGUE
    assert bulk_runs.MAX_EVENTS_PER_RUN == 1000
    monkeypatch.setattr(bulk_runs, "MAX_EVENTS_PER_RUN", 2)
    me = await _me(client, tenant)
    db.add(WebhookEndpoint(org_id=me["org_id"], url="https://hooks.example.com/in",
                           events="order.status_changed,bulk.completed", active=True))
    await db.commit()
    st = await _status_key(client, tenant)
    ids = [await _order(client, tenant) for _ in range(4)]
    r = await _bulk(client, tenant, ids, "set_status", value=st)
    assert r.status_code == 200 and r.json()["updated"] == 4, r.text
    db.expire_all()
    rows = (await db.execute(select(WebhookDelivery).where(WebhookDelivery.org_id == me["org_id"]))).scalars().all()
    events = [d.event for d in rows]
    assert events.count("order.status_changed") == 2
    (done,) = [d for d in rows if d.event == "bulk.completed"]
    payload = done.payload if isinstance(done.payload, dict) else __import__("json").loads(done.payload)
    data = payload.get("data", payload)
    assert data["run_id"] == r.json()["run_id"] and data["count"] == 4 and data["events_dropped"] == 2


# ── P2-03: undo ─────────────────────────────────────────────────────────────────────────────────

async def _undo(client, h, run_id):
    return await client.post(f"/api/bulk-runs/{run_id}/undo", headers=h)


@pytest.mark.asyncio
async def test_undo_status_restores_and_skips_changed_rows(client, tenant, db):
    st = await _status_key(client, tenant)
    a, b = await _order(client, tenant), await _order(client, tenant)
    old = await _col(db, a, "status")
    run = (await _bulk(client, tenant, [a, b], "set_status", value=st, silent=True)).json()["run_id"]
    # b moves on after the run: undo must leave it alone
    other = await _status_key(client, tenant, "ready")
    assert (await client.patch(f"/api/orders/{b}/status", headers=tenant, json={"status": other})).status_code == 200
    r = await _undo(client, tenant, run)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["restored"] == 1 and len(out["skipped"]) == 1
    assert out["skipped"][0]["id"] == b and "changed" in out["skipped"][0]["reason"].lower()
    assert await _col(db, a, "status") == old
    assert await _col(db, b, "status") == other
    # once only
    assert (await _undo(client, tenant, run)).status_code == 409


@pytest.mark.asyncio
async def test_undo_sends_no_customer_messages(client, tenant, db):
    me = await _me(client, tenant)
    await _sms_rule(db, me["org_id"])
    st = await _status_key(client, tenant)
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "set_status", value=st)).json()["run_id"]
    before = await _client_msgs(db, me["org_id"])
    assert (await _undo(client, tenant, run)).json()["restored"] == 1
    assert await _client_msgs(db, me["org_id"]) == before


@pytest.mark.asyncio
async def test_undo_assign_priority_archive(client, tenant, db):
    me = await _me(client, tenant)
    a, b, c = [await _order(client, tenant) for _ in range(3)]
    old_assignee = await _col(db, a, "assigned_to_id")
    r1 = (await _bulk(client, tenant, [a], "assign", value=me["id"])).json()["run_id"]
    r2 = (await _bulk(client, tenant, [b], "set_priority", value="2")).json()["run_id"]
    r3 = (await _bulk(client, tenant, [c], "archive", reason="tidy")).json()["run_id"]
    assert await _col(db, a, "assigned_to_id") == me["id"]
    assert await _col(db, c, "archived") is True
    for run in (r1, r2, r3):
        r = await _undo(client, tenant, run)
        assert r.status_code == 200 and r.json()["restored"] == 1, r.text
    assert await _col(db, a, "assigned_to_id") == old_assignee
    assert await _col(db, b, "priority") == 0
    assert await _col(db, c, "archived") is False


@pytest.mark.asyncio
async def test_undo_expires_after_24_hours(client, tenant, db):
    a = await _order(client, tenant)
    run_id = (await _bulk(client, tenant, [a], "set_priority", value="1")).json()["run_id"]
    run = await db.get(BulkRun, run_id)
    run.created_at = run.created_at - timedelta(hours=25)
    run.undo_until = run.undo_until - timedelta(hours=25)
    await db.commit()
    r = await _undo(client, tenant, run_id)
    assert r.status_code == 409 and "24 hours" in r.text
    assert await _col(db, a, "priority") == 1


@pytest.mark.asyncio
async def test_no_undo_for_invoices(client, tenant, db):
    a = await _order(client, tenant)
    await client.post(f"/api/orders/{a}/lines", headers=tenant, json={
        "line_type": "labour", "kind": "service", "description": "Fix", "qty": 1, "unit_price": 50})
    out = (await _bulk(client, tenant, [a], "create_invoice")).json()
    assert out["run_id"] and out["undo_until"] is None
    r = await _undo(client, tenant, out["run_id"])
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_undo_needs_the_same_right_as_the_action(client, tenant, db):
    me = await _me(client, tenant)
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "assign", value=me["id"])).json()["run_id"]
    # a teammate who may see the activity but not assign
    h, _ = await _person(client, tenant, db, {"can_manage_settings": True, "can_view_orders": True})
    r = await _undo(client, h, run)
    assert r.status_code == 403, r.text
    assert await _col(db, a, "assigned_to_id") == me["id"]


@pytest.mark.asyncio
async def test_someone_elses_run_is_not_found_without_settings_right(client, tenant, db):
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "set_priority", value="1")).json()["run_id"]
    h, _ = await _person(client, tenant, db, {"can_create_tickets": True})
    assert (await _undo(client, h, run)).status_code == 404
    assert (await client.get(f"/api/bulk-runs/{run}", headers=h)).status_code == 404


# ── P2-03: type the count to archive more than 50 ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_archive_over_threshold_needs_confirm_count(client, tenant, db, monkeypatch):
    from backend.services import bulk_runs
    assert bulk_runs.CONFIRM_COUNT_OVER == 50
    monkeypatch.setattr(bulk_runs, "CONFIRM_COUNT_OVER", 2)
    ids = [await _order(client, tenant) for _ in range(3)]
    p = (await _preview(client, tenant, ids, "archive")).json()
    assert p["needs_confirm_count"] is True
    r = await _bulk(client, tenant, ids, "archive", reason="x")
    assert r.status_code == 422 and "3" in r.text
    r = await _bulk(client, tenant, ids, "archive", reason="x", confirm_count=2)
    assert r.status_code == 422
    assert not await _col(db, ids[0], "archived")
    r = await _bulk(client, tenant, ids, "archive", reason="x", confirm_count=3)
    assert r.status_code == 200 and r.json()["updated"] == 3, r.text
    # at or under the threshold nothing changes for the user
    more = [await _order(client, tenant) for _ in range(2)]
    assert (await _bulk(client, tenant, more, "archive", reason="x")).status_code == 200


# ── P2-01: the activity log of runs ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_runs_and_rows(client, tenant, db):
    st = await _status_key(client, tenant)
    ids = [await _order(client, tenant) for _ in range(2)]
    run = (await _bulk(client, tenant, ids, "set_status", value=st, silent=True)).json()["run_id"]
    r = await client.get("/api/bulk-runs", headers=tenant)
    assert r.status_code == 200, r.text
    (item,) = [i for i in r.json()["items"] if i["id"] == run]
    assert item["count"] == 2 and item["can_undo"] is True
    assert "2 work orders" in item["title"] and item["title"].startswith("Changed status")
    d = (await client.get(f"/api/bulk-runs/{run}", headers=tenant)).json()
    assert {x["entity_id"] for x in d["rows"]} == set(ids)
    assert all(x["label"] for x in d["rows"])          # the order number, readable
    assert (await _undo(client, tenant, run)).status_code == 200
    (item,) = [i for i in (await client.get("/api/bulk-runs", headers=tenant)).json()["items"] if i["id"] == run]
    assert item["can_undo"] is False and item["undone_at"]
    assert item["undo_result"]["restored"] == 2


@pytest.mark.asyncio
async def test_runs_are_tenant_scoped(client, tenant, db):
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "set_priority", value="1")).json()["run_id"]
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(f"/api/bulk-runs/{run}", headers=other)).status_code == 404
    assert (await _undo(client, other, run)).status_code == 404
    assert all(i["id"] != run for i in (await client.get("/api/bulk-runs", headers=other)).json()["items"])




# ── review follow-ups: scope, archived jobs, assignee rules, retry ─────────────────────────────

async def _own_jobs_tech(client, tenant, db):
    """A technician whose role sees only their own jobs (M3), with rights to bulk-assign."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    me = await _me(client, tenant)
    role = Role(org_id=me["org_id"], name=f"Own{uuid.uuid4().hex[:5]}", order_scope="own", perms_explicit=True,
                permissions={"can_view_orders": True, "can_create_tickets": True, "can_assign_staff": True})
    db.add(role)
    await db.flush()
    email = f"own-{uuid.uuid4().hex[:6]}@test.dev"
    emp = Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Tech",
                   email=email, password_hash=hash_password("pw-staff-12345"), active=True)
    db.add(emp)
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, emp.id


@pytest.mark.asyncio
async def test_run_detail_shows_nothing_about_jobs_out_of_reach(client, tenant, db):
    me = await _me(client, tenant)
    hidden = await _order(client, tenant)               # a colleague's job (assigned to the owner)
    assert (await _bulk(client, tenant, [hidden], "assign", value=me["id"])).status_code == 200
    h, _ = await _own_jobs_tech(client, tenant, db)
    out = (await _bulk(client, h, [hidden], "set_priority", value="2")).json()
    assert out["updated"] == 0 and out["skipped"][0]["reason"] == "Order not found"
    d = (await client.get(f"/api/bulk-runs/{out['run_id']}", headers=h)).json()
    (row,) = d["rows"]
    assert row["label"] == "Not available"
    assert row["client_name"] is None and row["old_value"] is None and row["old_label"] is None
    assert (await db.get(BulkRunRow, (await db.execute(select(BulkRunRow.id).where(
        BulkRunRow.run_id == out["run_id"]))).scalar_one())).old_value is None


@pytest.mark.asyncio
async def test_status_run_skips_archived_jobs_like_the_preview(client, tenant, db):
    st = await _status_key(client, tenant)
    a, b = await _order(client, tenant), await _order(client, tenant)
    assert (await _bulk(client, tenant, [b], "archive", reason="x")).status_code == 200
    old_b = await _col(db, b, "status")
    p = (await _preview(client, tenant, [a, b], "set_status", value=st)).json()
    assert p["will_change"] == 1
    out = (await _bulk(client, tenant, [a, b], "set_status", value=st, silent=True)).json()
    assert out["updated"] == 1 and out["skipped"][0]["id"] == b
    assert await _col(db, b, "status") == old_b


@pytest.mark.asyncio
async def test_undo_status_leaves_jobs_archived_since(client, tenant, db):
    st = await _status_key(client, tenant)
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "set_status", value=st, silent=True)).json()["run_id"]
    assert (await _bulk(client, tenant, [a], "archive", reason="x")).status_code == 200
    out = (await _undo(client, tenant, run)).json()
    assert out["restored"] == 0 and "archived" in out["skipped"][0]["reason"].lower()
    assert await _col(db, a, "status") == st


@pytest.mark.asyncio
async def test_undo_assign_skips_a_person_no_longer_assignable(client, tenant, db):
    from backend.models import Employee
    me = await _me(client, tenant)
    a = await _order(client, tenant)
    _, tech_id = await _person(client, tenant, db, {"can_view_orders": True, "display_in_assignees": True})
    db.expire_all()
    first = (await _bulk(client, tenant, [a], "assign", value=tech_id))
    assert first.status_code == 200 and first.json()["updated"] == 1, first.text
    run = (await _bulk(client, tenant, [a], "assign", value=me["id"])).json()["run_id"]
    emp = await db.get(Employee, tech_id)
    emp.active = False                                   # left the shop since
    await db.commit()
    out = (await _undo(client, tenant, run)).json()
    assert out["restored"] == 0 and len(out["skipped"]) == 1
    assert await _col(db, a, "assigned_to_id") == me["id"]


@pytest.mark.asyncio
async def test_failed_undo_can_be_tried_again(client, tenant, db, monkeypatch):
    from backend.routers import bulk_runs as router
    a = await _order(client, tenant)
    run = (await _bulk(client, tenant, [a], "set_priority", value="2")).json()["run_id"]

    async def boom(*_a, **_k):
        raise RuntimeError("worker died")
    monkeypatch.setattr(router, "_undo_rows", boom)
    try:
        failed = await _undo(client, tenant, run)
        assert failed.status_code == 500
    except RuntimeError:
        pass                                            # the test client may re-raise instead
    monkeypatch.undo()
    r = await _undo(client, tenant, run)
    assert r.status_code == 200 and r.json()["restored"] == 1, r.text
    assert await _col(db, a, "priority") == 0


@pytest.mark.asyncio
async def test_list_runs_accepts_a_timezone_in_before(client, tenant):
    a = await _order(client, tenant)
    await _bulk(client, tenant, [a], "set_priority", value="1")
    r = await client.get("/api/bulk-runs", headers=tenant, params={"before": "2999-01-01T00:00:00+02:00"})
    assert r.status_code == 200 and len(r.json()["items"]) == 1


@pytest.mark.asyncio
async def test_empty_selection_and_the_500_cap(client, tenant):
    assert (await _preview(client, tenant, [], "set_priority", value="1")).status_code == 400
    assert (await _bulk(client, tenant, [], "set_priority", value="1")).status_code == 400
    too_many = [str(uuid.uuid4()) for _ in range(501)]
    assert (await _preview(client, tenant, too_many, "set_priority", value="1")).status_code == 422
    assert (await _bulk(client, tenant, too_many, "set_priority", value="1")).status_code == 422
