"""QA H4: stock transfers were stuck in Draft (the web had no way to move them on).

The transfer drawer walks a transfer through the steps the server allows: draft -> ready ->
in transit -> (check what arrived) -> received -> completed, or cancel. These tests replay that
walk the way the drawer sends it, each step clicked twice, and check the stock moved exactly once:
off the source shelf at "ready", onto the destination at "completed", with a confirmed shortage
not landing. Another shop can't see, move or receive the transfer.
"""
import pytest
from sqlalchemy import func, select

from backend.models import StockLevel, StockMovement


async def _setup(client, h, qty=10):
    locs = (await client.get("/api/staff/locations", headers=h)).json()
    a = (locs["items"] if isinstance(locs, dict) else locs)[0]["id"]
    b = (await client.post("/api/staff/locations", json={"name": "Back store"}, headers=h)).json()["id"]
    part = (await client.post("/api/inventory/parts", json={"name": "Brake pad", "sku": "BP-H4"},
                              headers=h)).json()["id"]
    r = await client.post(f"/api/inventory/parts/{part}/adjust", headers=h,
                          json={"location_id": a, "qty": qty, "movement_type": "receive"})
    assert r.status_code in (200, 201), r.text
    return a, b, part


async def _on_hand(db, part, loc) -> float:
    db.expire_all()
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
        StockLevel.part_id == part, StockLevel.location_id == loc))).scalar_one())


async def _step(client, h, tid, status):
    """The drawer's button: the first click moves it, a second identical click is refused."""
    first = await client.patch(f"/api/transfers/{tid}/status", json={"status": status}, headers=h)
    assert first.status_code == 200, first.text
    again = await client.patch(f"/api/transfers/{tid}/status", json={"status": status}, headers=h)
    assert again.status_code in (400, 409), again.text


@pytest.mark.asyncio
async def test_draft_to_completed_moves_stock_once(client, tenant, db):
    a, b, part = await _setup(client, tenant)
    tid = (await client.post("/api/transfers", headers=tenant, json={
        "from_location_id": a, "to_location_id": b, "lines": [{"part_id": part, "qty": 4}]})).json()["id"]
    detail = (await client.get(f"/api/transfers/{tid}", headers=tenant)).json()
    assert detail["status"] == "draft" and detail["stages"][0] == "draft"
    assert await _on_hand(db, part, a) == 10            # a draft moves nothing

    await _step(client, tenant, tid, "ready")
    assert await _on_hand(db, part, a) == 6             # off the source shelf, once
    await _step(client, tenant, tid, "in_transit")
    assert await _on_hand(db, part, a) == 6 and await _on_hand(db, part, b) == 0

    # the person at the far end counts the box: 3 of 4 arrived (sent twice: the second just repeats)
    line = detail["lines"][0]["line_id"]
    for _ in range(2):
        r = await client.post(f"/api/transfers/{tid}/receive", headers=tenant,
                              json={"lines": [{"line_id": line, "qty_received": 3}]})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "received" and r.json()["discrepancies"] == 1

    await _step(client, tenant, tid, "completed")
    assert await _on_hand(db, part, a) == 6
    assert await _on_hand(db, part, b) == 3             # what arrived lands, once
    ins = (await db.execute(select(func.count()).select_from(StockMovement).where(
        StockMovement.ref_id == tid, StockMovement.movement_type == "transfer_in"))).scalar_one()
    assert ins == 1
    r = await client.patch(f"/api/transfers/{tid}/status", json={"status": "canceled"}, headers=tenant)
    assert r.status_code == 409                          # completed is final


@pytest.mark.asyncio
async def test_cancel_a_ready_transfer_puts_stock_back_once(client, tenant, db):
    a, b, part = await _setup(client, tenant)
    tid = (await client.post("/api/transfers", headers=tenant, json={
        "from_location_id": a, "to_location_id": b, "lines": [{"part_id": part, "qty": 4}]})).json()["id"]
    await _step(client, tenant, tid, "ready")
    assert await _on_hand(db, part, a) == 6
    r = await client.patch(f"/api/transfers/{tid}/status", json={"status": "canceled"}, headers=tenant)
    assert r.status_code == 200, r.text
    again = await client.patch(f"/api/transfers/{tid}/status", json={"status": "canceled"}, headers=tenant)
    assert again.status_code == 409
    assert await _on_hand(db, part, a) == 10


@pytest.mark.asyncio
async def test_another_shop_cannot_see_move_or_receive_it(client, tenant, db):
    import uuid
    a, b, part = await _setup(client, tenant)
    tid = (await client.post("/api/transfers", headers=tenant, json={
        "from_location_id": a, "to_location_id": b, "lines": [{"part_id": part, "qty": 4}]})).json()["id"]
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(f"/api/transfers/{tid}", headers=other)).status_code == 404
    assert tid not in {t["id"] for t in (await client.get("/api/transfers", headers=other)).json()["items"]}
    r = await client.patch(f"/api/transfers/{tid}/status", json={"status": "ready"}, headers=other)
    assert r.status_code == 404
    r = await client.post(f"/api/transfers/{tid}/receive", headers=other,
                          json={"lines": [{"part_id": part, "qty_received": 1}]})
    assert r.status_code == 404
    assert (await client.get(f"/api/transfers/{tid}", headers=tenant)).json()["status"] == "draft"
    assert await _on_hand(db, part, a) == 10


@pytest.mark.asyncio
async def test_new_transfer_sent_twice_with_one_key_makes_one(client, tenant, db):
    import uuid

    from backend.models import StockTransfer
    a, b, part = await _setup(client, tenant)
    body = {"from_location_id": a, "to_location_id": b, "lines": [{"part_id": part, "qty": 2}]}
    h = {**tenant, "Idempotency-Key": "web-" + uuid.uuid4().hex}
    first = await client.post("/api/transfers", headers=h, json=body)
    again = await client.post("/api/transfers", headers=h, json=body)
    assert first.status_code == 201 and again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    db.expire_all()
    n = (await db.execute(select(func.count()).select_from(StockTransfer).where(
        StockTransfer.from_location_id == a))).scalar_one()
    assert n == 1
