"""Phase 1, contacts and products (F13-F18, F23): permission and data-exposure fixes.

F13  a single client delete checks contact scope inside the handler, not only in the router guard
F14  the client Communication tab needs "See customer chats" and contact scope
F15  product export needs "Export products", writes an activity row and tells the owner
F16  bulk client delete is one server action: deletes what it can, reports what it kept and why
F17  "Export selected" clients goes through the server: right, scope, activity row, owner alert
F23  an inquiry's source is copied to the client it becomes, never overwriting
"""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import AuditLog, Client, Employee, Organisation, Role, StaffNotification
from backend.services.auth import hash_password


@pytest.fixture
async def shop(client, tenant, db):
    """The owner's headers plus a factory for staff with an explicit role."""
    org = (await db.execute(select(Organisation))).scalars().first()
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()

    async def staff(perms: dict, *, contact_scope: str = "all", name: str = "Staff"):
        role = Role(org_id=org.id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                    perms_explicit=True, contact_scope=contact_scope)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@p1.test"
        emp = Employee(org_id=org.id, location_id=owner.location_id, role_id=role.id, name=name, email=email,
                       password_hash=hash_password("pw-staff-12345"), active=True)
        db.add(emp)
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}, emp

    async def new_client(name="C", **extra):
        r = await client.post("/api/clients", json={"name": name, **extra}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    return {"org": org, "owner": owner, "org_id": org.id, "owner_id": owner.id,
            "staff": staff, "new_client": new_client}


async def _exists(db, cid) -> bool:
    db.expire_all()
    return (await db.execute(select(Client.id).where(Client.id == cid))).scalar_one_or_none() is not None


# ── F13 ─────────────────────────────────────────────────────────────────────────────────────────
async def test_single_delete_outside_contact_scope_is_refused_by_the_handler(shop, db):
    """The router guard answers 403 today; the handler itself must refuse too (the bulk route has no
    {client_id} in its path, so it cannot lean on the guard)."""
    from backend.routers import clients as clients_router
    _h, emp = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    me = (await db.execute(select(Employee).where(Employee.id == emp.id))).scalar_one()
    with pytest.raises(HTTPException) as e:
        await clients_router.delete_client(client_id=cid, db=db, current=me)
    assert e.value.status_code == 404
    assert await _exists(db, cid)


async def test_single_delete_outside_contact_scope_over_http_keeps_the_client(client, shop, db):
    h, _ = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    r = await client.delete(f"/api/clients/{cid}", headers=h)
    assert r.status_code in (403, 404), r.text
    assert await _exists(db, cid)


async def test_single_delete_of_own_contact_still_works(client, shop, db):
    h, emp = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Mine", manager_id=emp.id)
    r = await client.delete(f"/api/clients/{cid}", headers=h)
    assert r.status_code == 200, r.text
    assert not await _exists(db, cid)


# ── F14 ─────────────────────────────────────────────────────────────────────────────────────────
async def test_communication_tab_needs_the_chats_right(client, shop):
    """A role without "See customer chats" (and without replying to or managing chats, which it
    follows) can't read a client's messages."""
    h, _ = await shop["staff"]({"can_view_chats": False, "can_reply_customer": False, "can_manage_chats": False,
                                "can_view_client_info": True})
    cid = await shop["new_client"]("Talker")
    r = await client.get(f"/api/clients/{cid}/communication", headers=h)
    assert r.status_code == 403, r.text


async def test_communication_tab_with_the_right_still_works(client, shop):
    h, _ = await shop["staff"]({"can_view_chats": True})
    cid = await shop["new_client"]("Talker")
    r = await client.get(f"/api/clients/{cid}/communication", headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"items": []}


async def test_communication_tab_outside_contact_scope_is_refused_by_the_handler(shop, db):
    from backend.routers import clients as clients_router
    _h, emp = await shop["staff"]({"can_view_chats": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    me = (await db.execute(select(Employee).where(Employee.id == emp.id))).scalar_one()
    with pytest.raises(HTTPException) as e:
        await clients_router.client_communication(client_id=cid, db=db, current=me)
    assert e.value.status_code == 403

