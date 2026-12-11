"""F20 (plan W1-17, eng review M13): creating a cash-flow category changes the books, so it needs
"Create, edit and delete accounts" (can_manage_accounts), the right the account create, edit and
delete routes use. Seeing finance (can_view_finance) is only enough to list them."""
import uuid

from backend.models import Employee, Role
from backend.services.auth import hash_password

PW = "pw-f20-staff-12345"


async def _staff(client, tenant, db, perms):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"f20-{uuid.uuid4().hex[:8]}@f20.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_view_only_finance_role_cannot_create_a_cash_flow_category(client, tenant, db):
    viewer = await _staff(client, tenant, db, {"can_view_finance": True})
    r = await client.post("/api/cash/flow-items", json={"name": "Sneaky", "direction": "expense"}, headers=viewer)
    assert r.status_code == 403, r.text
    names = [i["name"] for i in (await client.get("/api/cash/flow-items", headers=viewer)).json()["items"]]
    assert "Sneaky" not in names            # and listing still works for them


async def test_account_managers_and_the_owner_still_create_categories(client, tenant, db):
    mgr = await _staff(client, tenant, db, {"can_view_finance": True, "can_manage_accounts": True})
    for h, name in ((mgr, "Rent"), (tenant, "Utilities")):
        r = await client.post("/api/cash/flow-items", json={"name": name, "direction": "expense"}, headers=h)
        assert r.status_code == 201, r.text
        assert r.json()["name"] == name
