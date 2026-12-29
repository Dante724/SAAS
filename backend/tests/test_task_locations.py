"""Tasks upgrade — a task's location as a visibility filter.

A task scoped to a location is only visible to people whose role includes that location (reusing
the existing role location scope). A task with no location is shop-wide. The same scope stops you
giving a task to a location you can't use.
"""
import json
import uuid

import pytest

from backend.models import Employee, Role
from backend.services.auth import hash_password

PW = "pw-loc-12345"


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    b = r.json()
    return {"Authorization": f"Bearer {b['access_token']}"}, b["org_id"]


async def _scoped_manager(client, db, org_id, loc_ids):
    """A manager (sees every task by assignment) but restricted to `loc_ids` by role."""
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}",
                permissions={"can_assign_staff": True}, perms_explicit=True,
                location_scope="selected", location_ids=json.dumps(loc_ids))
    db.add(role)
    await db.flush()
    email = f"m-{uuid.uuid4().hex[:8]}@test.dev"
    e = Employee(org_id=org_id, name="Manny", email=email, location_id=loc_ids[0],
                 password_hash=hash_password(PW), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": email, "password": PW})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


async def _task(client, H, **kw):
    return await client.post("/api/tasks", json={"title": "T", **kw}, headers=H)


@pytest.fixture
async def world(client, db):
    H, org_id = await _owner(client)
    l1 = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    l2 = (await client.post("/api/staff/locations", headers=H, json={"name": "Branch 2"})).json()["id"]
    at_l1 = (await _task(client, H, location_id=l1)).json()["id"]
    at_l2 = (await _task(client, H, location_id=l2)).json()["id"]
    no_loc = (await _task(client, H, location_id=None)).json()["id"]
    Hm = await _scoped_manager(client, db, org_id, [l1])
    return {"H": H, "org": org_id, "l1": l1, "l2": l2,
            "at_l1": at_l1, "at_l2": at_l2, "no_loc": no_loc, "Hm": Hm}


@pytest.mark.asyncio
async def test_scoped_role_sees_only_its_locations(world, client):
    lst = (await client.get("/api/tasks", headers=world["Hm"])).json()["items"]
    ids = {t["id"] for t in lst}
    assert world["at_l1"] in ids
    assert world["no_loc"] in ids        # no location = shop-wide
    assert world["at_l2"] not in ids     # another branch's task is hidden


@pytest.mark.asyncio
async def test_scoped_role_gets_404_on_a_hidden_location_task(world, client):
    r = await client.get(f"/api/tasks/{world['at_l2']}", headers=world["Hm"])
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_owner_sees_every_location(world, client):
    lst = (await client.get("/api/tasks", headers=world["H"])).json()["items"]
    ids = {t["id"] for t in lst}
    assert {world["at_l1"], world["at_l2"], world["no_loc"]} <= ids


@pytest.mark.asyncio
async def test_cannot_put_a_task_in_a_location_you_cant_use(world, client):
    r = await _task(client, world["Hm"], location_id=world["l2"])
    assert r.status_code == 403, r.text
    # its own location is fine
    assert (await _task(client, world["Hm"], location_id=world["l1"])).status_code == 201
