"""Shared setup for the inventory tests: a second branch, a supplier, roles with limits, documents."""
import json
import uuid

from backend.models import Role


async def branch(client, H, name):
    r = await client.post("/api/staff/locations", headers=H, json={"name": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def supplier(client, H, **extra):
    r = await client.post("/api/suppliers", headers=H, json={"name": f"Parts {uuid.uuid4().hex[:4]}", **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def limited_role(db, org_id, rights, **scope):
    if "location_ids" in scope:
        scope["location_ids"] = json.dumps(scope["location_ids"])
    role = Role(org_id=org_id, name=f"R {uuid.uuid4().hex[:5]}", perms_explicit=True,
                permissions={k: True for k in rights}, **scope)
    db.add(role)
    await db.commit()
    return role.id


async def purchase_order(client, H, sup, loc, part, *, qty=4, cost=10.0, draft=False, expected_at=None, **extra):
    r = await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": sup, "location_id": loc, "draft": draft, "expected_at": expected_at, **extra,
        "lines": [{"part_id": part, "qty_ordered": qty, "unit_cost": cost}]})
    assert r.status_code == 201, r.text
    return (await client.get(f"/api/inventory/po/{r.json()['id']}", headers=H)).json()
