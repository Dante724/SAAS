"""H-04 (Orderry parity) — a return to supplier credits the ORIGINAL purchase price of the units
returned, not the product's moving average.

Bought 2 @ 100 then 2 @ 200 (moving average 150). Returning 3 units draws the oldest layers first
(2 @ 100 + 1 @ 200 = 400). Teckli credited 3 × 150 = 450, inventing 50 of supplier credit; Orderry
credits what was actually paid for those units (400).
"""
import pytest
from sqlalchemy import select

from backend.models import PurchaseReturn, PurchaseReturnLine, Supplier

pytestmark = pytest.mark.asyncio


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _part(client, H, loc, name="Battery"):
    pid = (await client.post("/api/inventory/parts", json={"name": name, "sku": "H04-1"}, headers=H)).json()["id"]
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                      json={"location_id": loc, "qty": 2, "movement_type": "receive", "unit_cost": 100})
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                      json={"location_id": loc, "qty": 2, "movement_type": "receive", "unit_cost": 200})
    return pid


async def test_supplier_return_credits_actual_fifo_cost_not_average(client, tenant, db):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]

    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "supplier_id": sid, "location_id": loc, "settlement": "balance",
        "lines": [{"part_id": pid, "qty": 3}]})
    assert r.status_code == 201, r.text
    body = r.json()
    # 2 @ 100 + 1 @ 200 = 400, NOT 3 @ 150 = 450
    assert abs(body["total"] - 400.0) < 0.05, body

    # the supplier's balance (what we owe) dropped by the actual cost, not the average
    sup = (await db.execute(select(Supplier).where(Supplier.id == sid))).scalar_one()
    assert abs(float(sup.balance) - (-400.0)) < 0.05, float(sup.balance)

    doc = (await db.execute(select(PurchaseReturn).where(PurchaseReturn.supplier_id == sid))).scalar_one()
    assert abs(float(doc.total) - 400.0) < 0.05
