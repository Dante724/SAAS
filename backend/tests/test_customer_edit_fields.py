"""Editing a customer's name, phone, email and notes after it was created (the customer drawer).

The drawer saves them with PATCH /api/clients/{id}: a name can't be cleared, the duplicate phone/email
rule answers with its own sentence, the edit right is "Create and edit contacts", and another shop's
customer can't be reached.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, Employee, Organisation, Role
from backend.services.auth import hash_password


@pytest.fixture
async def shop(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    org_id = org.id
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()
    loc = owner.location_id

    async def staff(perms: dict):
        role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@cef.test"
        db.add(Employee(org_id=org_id, location_id=loc, role_id=role.id, name="Staff", email=email,
                        password_hash=hash_password("pw-staff-12345"), active=True))
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}

    async def new_client(name, **extra):
        r = await client.post("/api/clients", json={"name": name, **extra}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    return {"org_id": org_id, "staff": staff, "new_client": new_client}


async def _stored(db, cid) -> Client:
    db.expire_all()
    return (await db.execute(select(Client).where(Client.id == cid))).scalar_one()


async def test_name_phone_email_and_notes_save(client, tenant, shop, db):
    cid = await shop["new_client"]("Ana Diaz", phone="+1 647 555 0101")
    r = await client.patch(f"/api/clients/{cid}", headers=tenant, json={
        "name": "Ana Díaz-Ruiz", "phone": "+1 647 555 0202", "email": "ana@example.test", "notes": "Text first"})
    assert r.status_code == 200, r.text
    c = await _stored(db, cid)
    assert (c.name, c.phone, c.email, c.notes) == ("Ana Díaz-Ruiz", "+1 647 555 0202", "ana@example.test", "Text first")


@pytest.mark.parametrize("blank", ["", "   ", None])
async def test_a_name_cannot_be_cleared(client, tenant, shop, db, blank):
    cid = await shop["new_client"]("Ana Diaz")
    r = await client.patch(f"/api/clients/{cid}", headers=tenant, json={"name": blank})
    assert r.status_code == 422, r.text
    assert "name" in r.text.lower()
    assert (await _stored(db, cid)).name == "Ana Diaz"


async def test_a_name_is_saved_trimmed(client, tenant, shop, db):
    cid = await shop["new_client"]("Ana Diaz")
    r = await client.patch(f"/api/clients/{cid}", headers=tenant, json={"name": "  Ana Ruiz  "})
    assert r.status_code == 200, r.text
    assert (await _stored(db, cid)).name == "Ana Ruiz"


async def test_a_duplicate_phone_answers_with_the_rule_sentence(client, tenant, shop, db):
    org = (await db.execute(select(Organisation).where(Organisation.id == shop["org_id"]))).scalar_one()
    org.prohibit_dup_phone = True
    await db.commit()
    await shop["new_client"]("Sam Ortiz", phone="+1 647 555 0199")
    cid = await shop["new_client"]("Ana Diaz", phone="+1 647 555 0101")
    r = await client.patch(f"/api/clients/{cid}", headers=tenant, json={"phone": "(647) 555-0199"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["message"] == "Sam Ortiz already has this number."
    assert (await _stored(db, cid)).phone == "+1 647 555 0101"


async def test_without_the_edit_right_nothing_changes(client, shop, db):
    cid = await shop["new_client"]("Ana Diaz", phone="+1 647 555 0101")
    h = await shop["staff"]({"can_create_clients": False, "can_view_client_info": True})
    r = await client.patch(f"/api/clients/{cid}", headers=h, json={"name": "Changed", "phone": "+1 647 555 0000"})
    assert r.status_code == 403, r.text
    c = await _stored(db, cid)
    assert (c.name, c.phone) == ("Ana Diaz", "+1 647 555 0101")


async def test_with_the_edit_right_staff_can_save(client, shop, db):
    cid = await shop["new_client"]("Ana Diaz")
    h = await shop["staff"]({"can_create_clients": True, "can_view_client_info": True})
    r = await client.patch(f"/api/clients/{cid}", headers=h, json={"name": "Ana Ruiz", "notes": "VIP"})
    assert r.status_code == 200, r.text
    assert (await _stored(db, cid)).name == "Ana Ruiz"


async def test_another_shop_cannot_edit(client, shop, db):
    cid = await shop["new_client"]("Ana Diaz")
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:8]}@cef.test", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.patch(f"/api/clients/{cid}", headers=other, json={"name": "Mine"})).status_code == 404
    assert (await _stored(db, cid)).name == "Ana Diaz"


async def test_a_full_save_cannot_clear_the_name_either(client, tenant, shop, db):
    cid = await shop["new_client"]("Ana Diaz")
    r = await client.put(f"/api/clients/{cid}", headers=tenant, json={"name": "  "})
    assert r.status_code == 422, r.text
    assert (await _stored(db, cid)).name == "Ana Diaz"
