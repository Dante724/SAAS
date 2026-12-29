"""H-11 (Orderry parity) — the shop owner can always take stock reserved for another job.

The override decision in _maybe_deduct read the role's permission map, where the opt-in
'can_override_reservation' is off by default. An owner whose account carries an explicit role
(the realistic modern setup) was therefore refused every override — "a manager must approve" —
even though the owner holds every right (auth.is_shop_owner). Orderry lets the owner always take
reserved goods. The fix routes the decision through auth.has_perm, which is owner-aware.
"""
import pytest
from sqlalchemy import select

from backend.models import Employee, Organisation, Role
from backend.tests.secfix_c_helpers import product, shop

pytestmark = pytest.mark.asyncio


async def _client_id(client, H, name="C"):
    return (await client.post("/api/clients", json={"name": name, "phone": "+15550123"}, headers=H)).json()["id"]


async def _give_owner_a_role(db, org_id):
    """Assign the shop owner an explicit role that does NOT tick can_override_reservation."""
    owner_id = (await db.execute(select(Organisation.owner_id).where(Organisation.id == org_id))).scalar_one()
    r = Role(org_id=org_id, name="Administrator", perms_explicit=True,
             permissions={"can_reserve_stock": True, "can_create_tickets": True,
                          "can_add_products": True, "can_view_item_prices": True,
                          "can_view_purchase_price": True})
    db.add(r)
    await db.flush()
    emp = (await db.execute(select(Employee).where(Employee.id == owner_id))).scalar_one()
    emp.role_id = r.id
    await db.commit()


async def test_owner_with_a_role_can_override_a_reservation(client, db):
    H, org_id, loc = await shop(client, "H11 Co")
    pid = await product(client, H, loc, price=50.0, cost=20.0, qty=1, name="Screen")  # one in stock

    # Job A (an estimate, so it reserves rather than consumes) holds the only unit.
    a_cid = await _client_id(client, H, "A")
    job_a = (await client.post("/api/orders", headers=H, json={
        "client_id": a_cid, "location_id": loc, "is_estimate": True, "complaint": "A",
        "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "Screen",
                   "qty": 1, "unit_price": 50}]})).json()["id"]
    r = await client.post(f"/api/orders/{job_a}/reserve-stock", json={"hold_days": 7}, headers=H)
    assert r.json()["reserved"] and r.json()["reserved"][0]["qty"] == 1, r.text

    # Now the owner carries an explicit role without the override permission.
    await _give_owner_a_role(db, org_id)

    # Job B needs that same unit. As the owner, the override must succeed (Orderry).
    b_cid = await _client_id(client, H, "B")
    job_b = (await client.post("/api/orders", headers=H, json={
        "client_id": b_cid, "location_id": loc, "complaint": "B"})).json()["id"]
    r = await client.post(f"/api/orders/{job_b}/lines", headers=H, json={
        "line_type": "part", "kind": "product", "ref_id": pid, "description": "Screen",
        "qty": 1, "unit_price": 50})
    assert r.status_code == 201, r.text
