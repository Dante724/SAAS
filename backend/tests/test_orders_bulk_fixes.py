"""Phase 1 bulk fixes (F2, F3, F4, F5) on POST /api/orders/bulk.

F2: bulk Restore needs the same right as restoring one job ("Delete orders"); a staff member
    with no role could bring deleted jobs back.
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
