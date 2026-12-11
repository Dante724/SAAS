"""Phase 2 (P2-16, P2-18, P2-19): invoices filtered by job, tasks in API v2, task webhooks.

Tasks through the API go through services/tasks_core, the same functions the task screen uses, so
the checks, feed lines, alerts and webhooks are the app's, each exactly once. A key acts as the
person who made it: the tasks that person may see (services/task_visibility) are the tasks the key
may read.
"""
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.models import (
    AuditLog,
    Employee,
    EventFeedItem,
    Invoice,
    InvoiceOrder,
    Role,
    Task,
    WebhookDelivery,
    WebhookEndpoint,
)
from backend.services.auth import hash_password
from backend.services.dates import now_utc

PW = "pw-test-12345"


# ── helpers ──────────────────────────────────────────────────────────────────
async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Owner", "email": f"p2t-{uuid.uuid4().hex[:8]}@t.dev", "password": PW})
    assert r.status_code == 201, r.text
    body = r.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["org_id"]


async def _key(client, H, scopes, password=PW):
    body = {"name": "k", "scopes": scopes, "password": password}
    r = await client.post("/api/api-keys", json=body, headers=H)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['key']}"}


async def _me(client, H):
    return (await client.get("/api/auth/me", headers=H)).json()


async def _employee(client, db, org_id, perms, name="Sam"):
    email = f"p2e-{uuid.uuid4().hex[:8]}@t.dev"
    role = Role(org_id=org_id, name=f"R-{email}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    e = Employee(org_id=org_id, name=name, email=email, password_hash=hash_password(PW), active=True,
                 role_id=role.id)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    tok = (await client.post("/api/auth/token", data={"username": email, "password": PW})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, e


async def _hook(db, org_id, events="*"):
    db.add(WebhookEndpoint(org_id=org_id, url="https://hooks.example.com/in", events=events, active=True))
    await db.commit()


async def _events(db, org_id, name=None):
    q = select(WebhookDelivery).where(WebhookDelivery.org_id == org_id)
    if name:
        q = q.where(WebhookDelivery.event == name)
    rows = (await db.execute(q.order_by(WebhookDelivery.created_at))).scalars().all()
    return [(d.event, json.loads(d.payload)["data"]) for d in rows]


async def _job(client, H, name="Dana"):
    cid = (await client.post("/api/clients", json={"name": name, "phone": "+15550111"}, headers=H)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=H)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/lines", json={
        "line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 50}, headers=H)
    assert r.status_code in (200, 201), r.text
    return cid, oid


async def _invoice_for(client, H, oid):
    """Taking a payment on a job raises its invoice."""
    await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"}, headers=H)
    accts = (await client.get("/api/cash/accounts", headers=H)).json()["items"]
    r = await client.post(f"/api/cash/orders/{oid}/pay",
                          json={"method": "cash", "account_id": accts[0]["id"], "amount": 10}, headers=H)
    assert r.status_code in (200, 201), r.text


# ── P2-16: invoices filtered by job ──────────────────────────────────────────
@pytest.mark.asyncio
async def test_invoices_filter_by_order(client, db):
    H, org = await _register(client)
    A = await _key(client, H, ["invoices:read"])
    _, o1 = await _job(client, H, "One")
    _, o2 = await _job(client, H, "Two")
    _, o3 = await _job(client, H, "Three")
    await _invoice_for(client, H, o1)
    await _invoice_for(client, H, o2)
    inv1 = (await db.execute(select(Invoice).where(Invoice.order_id == o1))).scalar_one()
    inv2 = (await db.execute(select(Invoice).where(Invoice.order_id == o2))).scalar_one()
    # invoice 2 also bills job 3 (a multi-job invoice): found from either job
    db.add(InvoiceOrder(org_id=org, invoice_id=inv2.id, order_id=o3, sort_order=1))
    await db.commit()

    all_ = (await client.get("/api/v2/invoices", headers=A)).json()
    assert all_["total"] == 2
    one = (await client.get(f"/api/v2/invoices?order_id={o1}", headers=A)).json()
    assert one["total"] == 1 and [d["id"] for d in one["data"]] == [inv1.id]
    three = (await client.get(f"/api/v2/invoices?order_id={o3}", headers=A)).json()
    assert three["total"] == 1 and three["data"][0]["id"] == inv2.id and o3 in three["data"][0]["order_ids"]
    none = (await client.get("/api/v2/invoices?order_id=nope", headers=A)).json()
    assert none["total"] == 0 and none["data"] == []
    # combines with the other filters
    assert (await client.get(f"/api/v2/invoices?order_id={o1}&status=zzz", headers=A)).json()["total"] == 0
    assert (await client.get("/api/v2/invoices?order_id=" + "x" * 65, headers=A)).status_code == 422


@pytest.mark.asyncio
async def test_invoices_order_filter_stays_in_the_shop(client, db):
    H1, _ = await _register(client)
    H2, _ = await _register(client)
    _, o1 = await _job(client, H1)
    await _invoice_for(client, H1, o1)
    B = await _key(client, H2, ["invoices:read"])
    r = (await client.get(f"/api/v2/invoices?order_id={o1}", headers=B)).json()
    assert r["total"] == 0 and r["data"] == []


# ── P2-18: tasks in API v2 ───────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_task_scopes(client, db):
    H, _ = await _register(client)
    t = (await client.post("/api/tasks", json={"title": "Call supplier"}, headers=H)).json()
    R = await _key(client, H, ["tasks:read"])
    W = await _key(client, H, ["tasks:write"])
    other = await _key(client, H, ["orders:read", "orders:write"])
    broad_r = await _key(client, H, ["read"])
    broad_w = await _key(client, H, ["read", "write"])

    for k in (R, W, broad_r, broad_w):
        assert (await client.get("/api/v2/tasks", headers=k)).status_code == 200
        assert (await client.get(f"/api/v2/tasks/{t['id']}", headers=k)).status_code == 200
    assert (await client.get("/api/v2/tasks", headers=other)).status_code == 403
    assert (await client.get(f"/api/v2/tasks/{t['id']}", headers=other)).status_code == 403

    for k, want in ((R, 403), (broad_r, 403), (other, 403), (W, 201), (broad_w, 201)):
        assert (await client.post("/api/v2/tasks", json={"title": "x"}, headers=k)).status_code == want
    for k, want in ((R, 403), (broad_r, 403), (W, 200)):
        assert (await client.patch(f"/api/v2/tasks/{t['id']}", json={"title": "y"}, headers=k)).status_code == want
    assert (await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=R)).status_code == 403
    assert (await client.get("/api/v2/tasks", headers={"Authorization": "Bearer nope"})).status_code == 401
    assert (await client.get("/api/v2/tasks")).status_code == 401

    d = (await client.get("/api/v2", headers=R)).json()["data"]
    assert d["resources"]["tasks"] == "/api/v2/tasks"


@pytest.mark.asyncio
async def test_task_crud_through_the_api(client, db):
    H, org = await _register(client)
    me = await _me(client, H)
    W = await _key(client, H, ["tasks:write"])
    _, oid = await _job(client, H)

    r = await client.post("/api/v2/tasks", json={
        "title": "Order screen", "description": "iPhone 14", "priority": 2, "order_id": oid,
        "assigned_to_id": me["id"], "due_at": "2030-01-02T10:00:00Z"}, headers=W)
    assert r.status_code == 201, r.text
    t = r.json()["data"]
    assert t["title"] == "Order screen" and t["status"] == "todo" and t["priority"] == 2
    assert t["order_id"] == oid and t["assigned_to_id"] == me["id"] and t["assignee_ids"] == [me["id"]]
    assert t["due_at"] == "2030-01-02T10:00:00Z" and t["created_by_id"] == me["id"]
    assert t["source"] == "api"

    got = (await client.get(f"/api/v2/tasks/{t['id']}", headers=W)).json()["data"]
    assert got["id"] == t["id"] and got["order_id"] == oid
    lst = (await client.get("/api/v2/tasks", headers=W)).json()
    assert lst["total"] == 1 and lst["page"] == 1 and lst["data"][0]["id"] == t["id"]
    assert (await client.get(f"/api/v2/tasks?order_id={oid}", headers=W)).json()["total"] == 1
    assert (await client.get("/api/v2/tasks?order_id=other", headers=W)).json()["total"] == 0
    assert (await client.get("/api/v2/tasks?status=done", headers=W)).json()["total"] == 0
    assert (await client.get(f"/api/v2/tasks?assigned_to_id={me['id']}", headers=W)).json()["total"] == 1

    r = await client.patch(f"/api/v2/tasks/{t['id']}", json={"title": "Order screen (black)", "status": "in_progress"},
                           headers=W)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["title"] == "Order screen (black)" and r.json()["data"]["status"] == "in_progress"

    r = await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=W)
    assert r.status_code == 200, r.text
    done = r.json()["data"]
    assert done["status"] == "done" and done["completed_at"] and done["completed_on_time"] is True
    # completing it again changes nothing
    again = (await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=W)).json()["data"]
    assert again["completed_at"] == done["completed_at"]

    # the app sees the same task, with the same feed the screen writes
    app = (await client.get(f"/api/tasks/{t['id']}", headers=H)).json()
    assert app["status"] == "done"
    feed = [f["body"] for f in (await client.get(f"/api/tasks/{t['id']}/feed", headers=H)).json()["items"]]
    assert "Task completed" in feed and any(b.startswith("Task created") for b in feed)
    # every write is audited as the key's
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org, AuditLog.entity_id == t["id"]))).scalars().all()
    assert {"task.create", "task.update", "task.complete"} <= {a.action for a in rows}


@pytest.mark.asyncio
async def test_task_api_validation(client, db):
    H, _ = await _register(client)
    W = await _key(client, H, ["tasks:write"])
    for body in ({}, {"title": ""}, {"title": "x" * 501}, {"title": "x", "priority": 9},
                 {"title": "x", "nope": 1}, {"title": "x", "status": "done"}):
        assert (await client.post("/api/v2/tasks", json=body, headers=W)).status_code == 422, body
    t = (await client.post("/api/v2/tasks", json={"title": "x"}, headers=W)).json()["data"]
    assert (await client.patch(f"/api/v2/tasks/{t['id']}", json={"status": "bogus"}, headers=W)).status_code == 422
    assert (await client.patch(f"/api/v2/tasks/{t['id']}", json={"nope": 1}, headers=W)).status_code == 422
    assert (await client.post("/api/v2/tasks", json={"title": "x", "due_at": "tomorrow"}, headers=W)).status_code in (400, 422)
    assert (await client.get("/api/v2/tasks/missing", headers=W)).status_code == 404
    assert (await client.patch("/api/v2/tasks/missing", json={"title": "y"}, headers=W)).status_code == 404
    assert (await client.post("/api/v2/tasks/missing/complete", headers=W)).status_code == 404
    assert (await client.get("/api/v2/tasks?page_size=1000", headers=W)).status_code == 422


@pytest.mark.asyncio
async def test_task_api_idempotency(client, db):
    H, org = await _register(client)
    W = await _key(client, H, ["tasks:write"])
    hdr = {**W, "Idempotency-Key": "abc-123"}
    a = await client.post("/api/v2/tasks", json={"title": "once"}, headers=hdr)
    b = await client.post("/api/v2/tasks", json={"title": "once"}, headers=hdr)
    assert a.status_code == 201 and b.status_code in (200, 201) and a.json()["data"]["id"] == b.json()["data"]["id"]
    n = (await db.execute(select(Task).where(Task.org_id == org, Task.title == "once"))).scalars().all()
    assert len(n) == 1


@pytest.mark.asyncio
async def test_task_api_tenant_isolation(client, db):
    H1, org1 = await _register(client)
    H2, org2 = await _register(client)
    t1 = (await client.post("/api/tasks", json={"title": "shop one"}, headers=H1)).json()
    _, o1 = await _job(client, H1)
    other1 = (await _me(client, H1))["id"]
    B = await _key(client, H2, ["tasks:write"])

    assert (await client.get("/api/v2/tasks", headers=B)).json()["total"] == 0
    assert (await client.get(f"/api/v2/tasks/{t1['id']}", headers=B)).status_code == 404
    assert (await client.patch(f"/api/v2/tasks/{t1['id']}", json={"title": "pwned"}, headers=B)).status_code == 404
    assert (await client.post(f"/api/v2/tasks/{t1['id']}/complete", headers=B)).status_code == 404
    # links to another shop's job or person are refused
    assert (await client.post("/api/v2/tasks", json={"title": "x", "order_id": o1}, headers=B)).status_code == 404
    r = await client.post("/api/v2/tasks", json={"title": "x", "assigned_to_id": other1}, headers=B)
    assert r.status_code in (403, 404, 422)
    row = (await db.execute(select(Task).where(Task.id == t1["id"]))).scalar_one()
    assert row.title == "shop one" and row.status == "todo"
    assert (await db.execute(select(Task).where(Task.org_id == org2))).scalars().all() == []


@pytest.mark.asyncio
async def test_task_api_follows_the_creators_visibility(client, db):
    """A key made by someone without can_assign_staff reads only what that person may see."""
    H, org = await _register(client)
    SH, sam = await _employee(client, db, org, {"can_manage_settings": True})
    _, ann = await _employee(client, db, org, {}, name="Ann")
    me = await _me(client, H)
    mine = (await client.post("/api/tasks", json={"title": "sam's", "assigned_to_id": sam.id}, headers=H)).json()
    pool = (await client.post("/api/tasks", json={"title": "pool"}, headers=H)).json()
    hidden = (await client.post("/api/tasks", json={"title": "ann's", "assigned_to_id": ann.id}, headers=H)).json()
    owners = (await client.post("/api/tasks", json={"title": "owner's", "assigned_to_id": me["id"]}, headers=H)).json()

    K = await _key(client, SH, ["tasks:write"])
    titles = {t["title"] for t in (await client.get("/api/v2/tasks", headers=K)).json()["data"]}
    assert titles == {"sam's", "pool"}
    assert (await client.get(f"/api/v2/tasks/{mine['id']}", headers=K)).status_code == 200
    assert (await client.get(f"/api/v2/tasks/{pool['id']}", headers=K)).status_code == 200
    for t in (hidden, owners):
        assert (await client.get(f"/api/v2/tasks/{t['id']}", headers=K)).status_code == 404
        assert (await client.patch(f"/api/v2/tasks/{t['id']}", json={"title": "z"}, headers=K)).status_code == 404
        assert (await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=K)).status_code == 404
    # nor can the key hand work to someone else: Sam's role can't assign staff
    r = await client.post("/api/v2/tasks", json={"title": "for ann", "assigned_to_id": ann.id}, headers=K)
    assert r.status_code == 403
    # the owner's key sees everything
    OK = await _key(client, H, ["tasks:read"])
    assert (await client.get("/api/v2/tasks", headers=OK)).json()["total"] == 4


# ── P2-19: task webhooks ─────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_task_events_are_in_the_catalogue(client):
    from backend.services.webhooks import EVENT_CATALOGUE
    assert {"task.created", "task.assigned", "task.status_changed", "task.completed",
            "task.overdue"} <= set(EVENT_CATALOGUE)


@pytest.mark.asyncio
async def test_task_webhooks_fire_once_from_the_screen(client, db):
    H, org = await _register(client)
    await _hook(db, org)
    me = await _me(client, H)
    _, sam = await _employee(client, db, org, {})

    t = (await client.post("/api/tasks", json={"title": "Fit screen", "assigned_to_id": me["id"]}, headers=H)).json()
    evs = await _events(db, org)
    assert [e for e, _ in evs if e.startswith("task.")] == ["task.created", "task.assigned"]
    assert evs[0][1]["id"] == t["id"] and evs[0][1]["title"] == "Fit screen"
    assert dict(evs)["task.assigned"]["assigned_ids"] == [me["id"]]

    await client.patch(f"/api/tasks/{t['id']}", json={"assignee_ids": [me["id"], sam.id]}, headers=H)
    assigned = await _events(db, org, "task.assigned")
    assert len(assigned) == 2 and assigned[1][1]["assigned_ids"] == [sam.id]

    await client.patch(f"/api/tasks/{t['id']}", json={"status": "in_progress"}, headers=H)
    changed = await _events(db, org, "task.status_changed")
    assert len(changed) == 1 and changed[0][1]["status"] == "in_progress"
    assert changed[0][1]["previous_status"] == "todo"

    old = (await db.execute(select(Task).where(Task.id == t["id"]))).scalar_one()
    old.updated_at = now_utc() - timedelta(hours=1)     # the payload must show this change's time
    await db.commit()
    await client.patch(f"/api/tasks/{t['id']}", json={"status": "done"}, headers=H)
    await client.patch(f"/api/tasks/{t['id']}", json={"title": "Fit screen!"}, headers=H)   # no status event
    assert len(await _events(db, org, "task.status_changed")) == 2
    completed = await _events(db, org, "task.completed")
    assert len(completed) == 1 and completed[0][1]["status"] == "done" and completed[0][1]["completed_at"]
    stamped = completed[0][1]["updated_at"]
    assert stamped > (now_utc() - timedelta(minutes=5)).replace(microsecond=0).isoformat() + "Z"
    # a title edit, a comment, a delete and a restore send no task event
    before = len(await _events(db, org))
    await client.post(f"/api/tasks/{t['id']}/comments", json={"body": "hi"}, headers=H)
    await client.delete(f"/api/tasks/{t['id']}", headers=H)
    await client.post(f"/api/tasks/{t['id']}/restore", headers=H)
    assert len(await _events(db, org)) == before


@pytest.mark.asyncio
async def test_task_webhooks_fire_once_from_the_api(client, db):
    H, org = await _register(client)
    await _hook(db, org, "task.created,task.completed,task.status_changed")
    W = await _key(client, H, ["tasks:write"])
    t = (await client.post("/api/v2/tasks", json={"title": "API task"}, headers=W)).json()["data"]
    await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=W)
    await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=W)
    assert [e for e, _ in await _events(db, org)] == ["task.created", "task.status_changed", "task.completed"]


@pytest.mark.asyncio
async def test_task_webhooks_for_part_requests_and_shops(client, db):
    H1, org1 = await _register(client)
    H2, org2 = await _register(client)
    await _hook(db, org1)
    await _hook(db, org2)
    _, oid = await _job(client, H1)
    r = await client.post("/api/tasks/part-request", json={"order_id": oid, "description": "Battery"}, headers=H1)
    assert r.status_code == 201, r.text
    assert [e for e, _ in await _events(db, org1)].count("task.created") == 1
    assert await _events(db, org2, "task.created") == []


@pytest.mark.asyncio
async def test_task_overdue_webhook_fires_once_per_spell(client, db, monkeypatch):
    from backend.services import task_alerts
    from backend.services.task_alerts import sweep_overdue

    async def open_now(*a, **k):
        return False
    monkeypatch.setattr(task_alerts, "_held", open_now)   # whatever the hour the test runs at
    H, org = await _register(client)
    await _hook(db, org, "task.overdue")
    me = await _me(client, H)
    t = (await client.post("/api/tasks", json={"title": "late", "assigned_to_id": me["id"]}, headers=H)).json()
    pool = (await client.post("/api/tasks", json={"title": "nobody's"}, headers=H)).json()
    for tid in (t["id"], pool["id"]):
        row = (await db.execute(select(Task).where(Task.id == tid))).scalar_one()
        row.due_at = now_utc() - timedelta(hours=2)
    await db.commit()
    await sweep_overdue(db, org)
    await sweep_overdue(db, org)
    evs = await _events(db, org, "task.overdue")
    assert sorted(d["id"] for _, d in evs) == sorted([t["id"], pool["id"]])
    assert all(d["status"] == "todo" for _, d in evs)

    # Someone joining a late task re-arms the staff alert for the newcomer only; the integration
    # already heard about this lateness, so no second task.overdue.
    _, sam = await _employee(client, db, org, {})
    for tid in (t["id"], pool["id"]):
        r = await client.patch(f"/api/tasks/{tid}", json={"assignee_ids": [me["id"], sam.id]}, headers=H)
        assert r.status_code == 200, r.text
    await sweep_overdue(db, org)
    assert len(await _events(db, org, "task.overdue")) == 2

    # A new spell (due moved later, then that passes too) is a new event.
    row = (await db.execute(select(Task).where(Task.id == t["id"]))).scalar_one()
    row.due_at, row.overdue_alerted_at = now_utc() - timedelta(minutes=5), None
    await db.commit()
    await sweep_overdue(db, org)
    assert len(await _events(db, org, "task.overdue")) == 3


@pytest.mark.asyncio
async def test_task_events_do_not_reach_other_events_subscribers(client, db):
    H, org = await _register(client)
    await _hook(db, org, "order.created")
    await client.post("/api/tasks", json={"title": "quiet"}, headers=H)
    assert await _events(db, org) == []


@pytest.mark.asyncio
async def test_rolled_back_task_writes_send_nothing(client, db, monkeypatch):
    """The outbox row commits with the task or not at all."""
    from backend.services import tasks_core
    H, org = await _register(client)
    await _hook(db, org)

    async def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(tasks_core, "send_pushes", boom)   # after the commit: the task stays
    monkeypatch.setattr(tasks_core, "feed", boom)          # before it: nothing is written
    r = await client.post("/api/tasks", json={"title": "never"}, headers=H)
    assert r.status_code == 500
    assert await _events(db, org) == []
    assert (await db.execute(select(EventFeedItem).where(EventFeedItem.org_id == org))).scalars().all() == []


@pytest.mark.asyncio
async def test_converting_an_inquiry_sends_its_call_back_task_events_once(client, db):
    H, org = await _register(client)
    await _hook(db, org, "task.status_changed,task.completed")
    lead = (await client.post("/api/leads", json={"name": "Call Me", "phone": "+14155550177"}, headers=H)).json()
    t = (await client.post("/api/tasks", json={"title": "Call back", "lead_id": lead["id"]}, headers=H)).json()
    r = await client.post(f"/api/leads/{lead['id']}/convert", headers=H)
    assert r.status_code == 200, r.text
    evs = await _events(db, org)
    assert [e for e, _ in evs] == ["task.status_changed", "task.completed"]
    assert all(d["id"] == t["id"] and d["status"] == "done" for _, d in evs)
    assert evs[0][1]["previous_status"] == "todo"


@pytest.mark.asyncio
async def test_legacy_missed_call_task_sends_task_created_once(client, db):
    H, org = await _register(client)
    await _hook(db, org, "task.created")
    off = await client.put("/api/leads/missed-call-settings", json={"enabled": False}, headers=H)
    assert off.status_code == 200, off.text       # the inquiry flow off: the older task-only automation
    await client.put("/api/comms/automations/task_on_missed_call", json={"enabled": True}, headers=H)
    sec = (await client.get("/api/settings/webhook-secret", headers=H)).json()["webhook_secret"]
    r = await client.post(f"/api/comms/calls/webhook?org_id={org}", json={
        "provider": "test", "direction": "inbound", "from_number": "+15550199",
        "to_number": "+1999", "status": "missed"}, headers={"X-Webhook-Token": sec})
    assert r.status_code == 201, r.text
    tid = r.json()["follow_up_task_id"]
    assert tid
    evs = await _events(db, org)
    assert [(e, d["id"], d["source"]) for e, d in evs] == [("task.created", tid, "missed_call")]


@pytest.mark.asyncio
async def test_api_treats_deleted_tasks_as_gone(client, db):
    H, org = await _register(client)
    W = await _key(client, H, ["tasks:read", "tasks:write"])
    t = (await client.post("/api/tasks", json={"title": "binned"}, headers=H)).json()
    assert (await client.delete(f"/api/tasks/{t['id']}", headers=H)).status_code in (200, 204)
    assert (await client.get(f"/api/v2/tasks/{t['id']}", headers=W)).status_code == 404
    assert (await client.patch(f"/api/v2/tasks/{t['id']}", json={"title": "x"}, headers=W)).status_code == 404
    assert (await client.post(f"/api/v2/tasks/{t['id']}/complete", headers=W)).status_code == 404
    r = await client.post("/api/v2/tasks", json={"title": "child", "parent_task_id": t["id"]}, headers=W)
    assert r.status_code == 404
    row = (await db.execute(select(Task).where(Task.id == t["id"]))).scalar_one()
    assert row.title == "binned" and row.status == "todo"


@pytest.mark.asyncio
async def test_task_webhooks_leave_out_the_free_text_description(client, db):
    """Endpoints on "*" get task events too: the description (free text, may hold customer details)
    stays out of the payload; an integration reads it with tasks:read."""
    H, org = await _register(client)
    await _hook(db, org)
    R = await _key(client, H, ["tasks:read"])
    t = (await client.post("/api/tasks", json={"title": "Call", "description": "Customer PIN 1234"},
                           headers=H)).json()
    evs = await _events(db, org)
    assert evs and all("description" not in d for _, d in evs)
    assert not any("1234" in json.dumps(d) for _, d in evs)
    got = (await client.get(f"/api/v2/tasks/{t['id']}", headers=R)).json()["data"]
    assert got["description"] == "Customer PIN 1234"
