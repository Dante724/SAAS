"""Phase 1 bulk fixes (F2, F3, F4, F5) on POST /api/orders/bulk.

F2: bulk Restore needs the same right as restoring one job ("Delete orders"); a staff member
    with no role could bring deleted jobs back.
F3: bulk Set priority takes only 0-2, skips closed jobs and jobs outside the user's scope, and
    needs "Create tickets" like the single route; bulk Assign takes only a listed teammate of this
    shop, writes the assignment audit per job and alerts the person once.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Employee, Order, Role
from backend.services.auth import hash_password
from backend.services.permissions import new_role_permissions

PW = "pw-staff-12345"


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _person(client, tenant, db, perms, name="Staff"):
    """A signed-in teammate: perms=None = an invitee accepted with no role."""
    me = await _me(client, tenant)
    role_id = None
    if perms is not None:
        role = Role(org_id=me["org_id"], name=f"R{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
        db.add(role)
        await db.flush()
        role_id = role.id
    email = f"bulk-{uuid.uuid4().hex[:8]}@test.dev"
    emp = Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role_id,
                   name=name, email=email, password_hash=hash_password(PW), active=True)
    db.add(emp)
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, emp.id


async def _order(client, h, price=100):
    cid = (await client.post("/api/clients", json={"name": f"C{uuid.uuid4().hex[:4]}"}, headers=h)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "complaint": "screen"}, headers=h)).json()["id"]
    if price:
        r = await client.post(f"/api/orders/{oid}/lines", headers=h, json={
            "line_type": "labour", "kind": "service", "description": "Fix", "qty": 1, "unit_price": price})
        assert r.status_code in (200, 201), r.text
    return oid


async def _bulk(client, h, ids, action, **kw):
    return await client.post("/api/orders/bulk", headers=h, json={"order_ids": ids, "action": action, **kw})


async def _archived(client, tenant):
    oid = await _order(client, tenant)
    r = await _bulk(client, tenant, [oid], "archive", reason="Test")
    assert r.status_code == 200 and r.json()["updated"] == 1, r.text
    return oid


async def _is_archived(db, oid) -> bool:
    db.expire_all()
    return (await db.execute(select(Order.archived).where(Order.id == oid))).scalar_one()


# ── F2: bulk restore needs a permission ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_bulk_restore_by_roleless_non_owner_is_403(client, tenant, db):
    oid = await _archived(client, tenant)
    h, _ = await _person(client, tenant, db, None)
    r = await _bulk(client, h, [oid], "restore")
    assert r.status_code == 403, r.text
    assert await _is_archived(db, oid)


@pytest.mark.asyncio
async def test_bulk_restore_role_without_can_delete_orders_403(client, tenant, db):
    oid = await _archived(client, tenant)
    h, _ = await _person(client, tenant, db, {"can_delete_tickets": True})
    assert (await _bulk(client, h, [oid], "restore")).status_code == 403
    assert await _is_archived(db, oid)


@pytest.mark.asyncio
async def test_owner_without_role_can_bulk_restore(client, tenant, db):
    oid = await _archived(client, tenant)
    me = await _me(client, tenant)
    emp = (await db.execute(select(Employee).where(Employee.id == me["id"]))).scalar_one()
    emp.role_id = None
    await db.commit()
    r = await _bulk(client, tenant, [oid], "restore")
    assert r.status_code == 200 and r.json()["updated"] == 1, r.text
    assert not await _is_archived(db, oid)


@pytest.mark.asyncio
async def test_bulk_archive_needs_can_delete_tickets_too(client, tenant, db):
    oid = await _order(client, tenant)
    h, _ = await _person(client, tenant, db, {"can_delete_orders": True, "can_delete_tickets": False})
    assert (await _bulk(client, h, [oid], "archive", reason="x")).status_code == 403
    assert not await _is_archived(db, oid)


@pytest.mark.asyncio
@pytest.mark.parametrize("perms", [None, {}, {"can_delete_orders": True},
                                   {"can_delete_orders": True, "can_delete_tickets": True}])
async def test_bulk_and_single_restore_same_rights(client, tenant, db, perms):
    a, b = await _archived(client, tenant), await _archived(client, tenant)
    h, _ = await _person(client, tenant, db, perms)
    single = (await client.post(f"/api/orders/{a}/restore", headers=h)).status_code
    bulk = (await _bulk(client, h, [b], "restore")).status_code
    assert (single == 200) == (bulk == 200), (single, bulk)


# ── F3: bulk priority and assign follow the single-job rules ────────────────────────────────────

async def _closed(db, oid):
    """Put a job in the shop's first closed status (no completion gates: set directly)."""
    from backend.models import OrderStatus
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    key = (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == o.org_id, OrderStatus.record_type == "work_order",
        OrderStatus.status_group == "closed").order_by(OrderStatus.key))).scalars().first()
    o.status = key
    await db.commit()


async def _priority(db, oid):
    db.expire_all()
    return (await db.execute(select(Order.priority).where(Order.id == oid))).scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["7", "-1", "high", None])
async def test_bulk_priority_out_of_range_is_422(client, tenant, db, value):
    oid = await _order(client, tenant)
    r = await _bulk(client, tenant, [oid], "set_priority", value=value)
    assert r.status_code == 422, r.text
    assert (await _priority(db, oid)) in (0, None)


@pytest.mark.asyncio
async def test_bulk_priority_skips_closed_job(client, tenant, db):
    open_, closed = await _order(client, tenant), await _order(client, tenant)
    await _closed(db, closed)
    h, _ = await _person(client, tenant, db, {"can_create_tickets": True, "can_edit_closed_ticket": False})
    r = await _bulk(client, h, [open_, closed], "set_priority", value="2")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] == 1 and [s["id"] for s in body["skipped"]] == [closed]
    assert await _priority(db, open_) == 2
    assert (await _priority(db, closed)) in (0, None)


@pytest.mark.asyncio
async def test_bulk_priority_writes_the_feed_line(client, tenant, db):
    oid = await _order(client, tenant)
    assert (await _bulk(client, tenant, [oid], "set_priority", value="1")).status_code == 200
    feed = (await client.get(f"/api/feed/order/{oid}", headers=tenant)).json()
    text = str(feed)
    assert "Priority changed: Normal" in text and "High" in text


@pytest.mark.asyncio
async def test_bulk_priority_ignores_out_of_scope_orders(client, tenant, db):
    me = await _me(client, tenant)
    oid = await _order(client, tenant)
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.assigned_to_id = me["id"]          # someone else's job
    await db.commit()
    perms = new_role_permissions("Specialist")
    perms["can_create_tickets"] = True
    h, emp = await _person(client, tenant, db, perms)
    rid = (await db.execute(select(Employee.role_id).where(Employee.id == emp))).scalar_one()
    role = (await db.execute(select(Role).where(Role.id == rid))).scalar_one()
    role.order_scope = "own"
    await db.commit()
    r = await _bulk(client, h, [oid], "set_priority", value="2")
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 0
    assert (await _priority(db, oid)) in (0, None)


@pytest.mark.asyncio
async def test_bulk_and_single_priority_need_create_tickets(client, tenant, db):
    oid = await _order(client, tenant)
    h, _ = await _person(client, tenant, db, {"can_create_tickets": False})
    assert (await _bulk(client, h, [oid], "set_priority", value="2")).status_code == 403
    assert (await client.patch(f"/api/orders/{oid}/priority", headers=h, json={"priority": 2})).status_code == 403
    assert (await _priority(db, oid)) in (0, None)


async def _assignee(db, oid):
    db.expire_all()
    return (await db.execute(select(Order.assigned_to_id).where(Order.id == oid))).scalar_one()


@pytest.mark.asyncio
async def test_bulk_assign_rejects_other_org_employee(client, tenant, db):
    other = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "Eve", "email": f"o-{uuid.uuid4().hex[:8]}@t.dev", "password": "pw-test-12345"})
    eve = (await _me(client, {"Authorization": f"Bearer {other.json()['access_token']}"}))["id"]
    oid = await _order(client, tenant)
    r = await _bulk(client, tenant, [oid], "assign", value=eve)
    assert r.status_code == 404, r.text        # as the tenancy guard answers: indistinguishable from no such id
    assert await _assignee(db, oid) is None


@pytest.mark.asyncio
async def test_bulk_assign_rejects_unlisted_employee(client, tenant, db):
    _, emp = await _person(client, tenant, db, {"display_in_assignees": False}, name="Hidden")
    oid = await _order(client, tenant)
    r = await _bulk(client, tenant, [oid], "assign", value=emp)
    assert r.status_code == 422, r.text
    assert await _assignee(db, oid) is None


@pytest.mark.asyncio
async def test_bulk_assign_writes_assignment_audit_per_order(client, tenant, db):
    from backend.models import AuditLog
    _, emp = await _person(client, tenant, db, new_role_permissions("Specialist"), name="Marc")
    a, b = await _order(client, tenant), await _order(client, tenant)
    r = await _bulk(client, tenant, [a, b], "assign", value=emp)
    assert r.status_code == 200 and r.json()["updated"] == 2, r.text
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(AuditLog.action == "order.assign",
                                                    AuditLog.entity_id.in_([a, b])))).scalars().all()
    assert sorted(r.entity_id for r in rows) == sorted([a, b])
    assert all(r.diff == {"assigned_to_id": {"from": None, "to": emp}} for r in rows)


@pytest.mark.asyncio
async def test_bulk_assign_alerts_assignee_once(client, tenant, db, monkeypatch):
    from backend.services import push
    calls = []

    async def fake_notify(db_, **kw):
        calls.append(kw)
    monkeypatch.setattr(push, "notify", fake_notify)
    _, emp = await _person(client, tenant, db, new_role_permissions("Specialist"), name="Marc")
    ids = [await _order(client, tenant) for _ in range(3)]
    r = await _bulk(client, tenant, ids, "assign", value=emp)
    assert r.status_code == 200 and r.json()["updated"] == 3, r.text
    assert len(calls) == 1 and calls[0]["employee_id"] == emp and calls[0]["kind"] == "job.assigned"
