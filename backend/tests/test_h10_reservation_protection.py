"""H-10 (Orderry parity) — reserved parts are really protected.

(a) A write-off or a return to supplier may not take units reserved for a job; only free stock
    (on-hand minus holds) can leave that way. The till already blocks this.
(b) 'Hold stock' only reserves what the job still needs: parts already taken from the shelf aren't
    reserved again, so a job never ties up double what it needs.
"""
import pytest
from sqlalchemy import select

from backend.models import Part
from backend.services import stock_rows

pytestmark = pytest.mark.asyncio


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _part(client, H, loc, qty=5):
    pid = (await client.post("/api/inventory/parts", json={"name": "Coil", "sku": "H10"}, headers=H)).json()["id"]
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                      json={"location_id": loc, "qty": qty, "movement_type": "receive", "unit_cost": 10})
    return pid


async def _reserve_all_to_estimate(client, H, loc, pid, qty):
    cid = (await client.post("/api/clients", json={"name": "Hold"}, headers=H)).json()["id"]
    est = (await client.post("/api/orders", headers=H, json={
        "client_id": cid, "location_id": loc, "is_estimate": True,
        "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "Coil",
                   "qty": qty, "unit_price": 1}]})).json()["id"]
    r = await client.post(f"/api/orders/{est}/reserve-stock", json={"hold_days": 7}, headers=H)
    assert r.json()["reserved"], r.text
    return est


async def test_writeoff_cannot_take_reserved_stock(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, qty=5)
    await _reserve_all_to_estimate(client, tenant, loc, pid, 5)   # all 5 held → 0 free
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                          json={"location_id": loc, "qty": 1, "movement_type": "writeoff"})
    assert r.status_code == 409, r.text
    assert "reserved" in r.text.lower()


async def test_return_to_supplier_cannot_take_reserved_stock(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, qty=5)
    await _reserve_all_to_estimate(client, tenant, loc, pid, 5)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "supplier_id": sid, "location_id": loc, "settlement": "balance", "lines": [{"part_id": pid, "qty": 1}]})
    assert r.status_code == 409, r.text
    assert "reserved" in r.text.lower()


async def test_free_stock_beyond_the_hold_can_still_be_written_off(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, qty=5)
    await _reserve_all_to_estimate(client, tenant, loc, pid, 3)   # 3 held, 2 free
    ok = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                           json={"location_id": loc, "qty": 2, "movement_type": "writeoff"})
    assert ok.status_code in (200, 201), ok.text
    # the 3rd would dip into the hold
    bad = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                            json={"location_id": loc, "qty": 1, "movement_type": "writeoff"})
    assert bad.status_code == 409, bad.text


async def test_hold_stock_does_not_reserve_parts_already_taken(client, tenant, db):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, qty=5)
    cid = (await client.post("/api/clients", json={"name": "Job"}, headers=tenant)).json()["id"]
    # a real job that takes 4 off the shelf
    job = (await client.post("/api/orders", headers=tenant, json={
        "client_id": cid, "location_id": loc, "complaint": "x",
        "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "Coil",
                   "qty": 4, "unit_price": 1}]})).json()["id"]
    # Hold stock: the 4 are already used, so nothing more should be reserved
    r = await client.post(f"/api/orders/{job}/reserve-stock", json={"hold_days": 7}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    db.expire_all()
    avail, reserved = await stock_rows.totals(db, pid, loc)
    assert avail == 1, avail          # 5 − 4 taken
    assert reserved == 0, reserved    # the taken 4 are NOT reserved on top
