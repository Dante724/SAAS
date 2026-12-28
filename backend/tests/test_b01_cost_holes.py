"""Launch blocker B-01, the remaining holes found on the Postgres re-test.

The blank-cost guard and one costing basis landed for /postings, but stock could still book at a
wrong or zero cost through four other doors, corrupting valuation:
  1. /postings/commit accepted a NEGATIVE cost.
  2. the "adjust" and "scan-adjust" stock endpoints booked a blank cost at 0 with no fallback.
  3. a purchase-order line received with no cost booked at 0.
Each must follow the same rule as /postings: a blank cost takes the product's last known cost (with a
warning) or is refused when there's nothing to fall back on; a cost entered on purpose (incl. 0 for
free stock) stands; a negative cost is rejected.
"""
import uuid

from sqlalchemy import select

from backend.models import Part, StockItemBatch


async def _setup(client):
    email = f"holes-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Holes Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    locs = (await client.get("/api/staff/locations", headers=H)).json()
    loc = (locs if isinstance(locs, list) else locs["items"])[0]["id"]
    return H, loc


async def _product(client, H, name, *, cost=None, sku=None):
    body = {"name": name, "sell_price": 50}
    if cost is not None:
        body["cost_price"] = cost
    if sku:
        body["sku"] = sku
    return (await client.post("/api/catalog/products", json=body, headers=H)).json()["id"]


async def _batches(db, pid):
    return (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == pid))).scalars().all()


async def _supplier(client, H):
    return (await client.post("/api/suppliers", json={"name": "Acme"}, headers=H)).json()["id"]


# ── Hole 1: /postings/commit must reject a negative cost ─────────────────────
async def test_posting_commit_rejects_a_negative_cost(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Widget", cost=10)
    r = await client.post("/api/inventory/postings/commit", json={
        "location_id": loc, "rows": [{"part_id": pid, "qty": 2, "purchase_price": -5}]}, headers=H)
    assert r.status_code == 422, r.text
    assert not await _batches(db, pid)


# ── Hole 2: adjust / scan-adjust must not book a blank cost at 0 ─────────────
async def test_adjust_refuses_a_blank_cost_when_there_is_nothing_to_fall_back_on(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Mystery")        # no cost_price
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 3, "movement_type": "receive"}, headers=H)   # no unit_cost
    assert r.status_code == 422, r.text
    assert not await _batches(db, pid)


async def test_adjust_blank_cost_takes_the_last_known_cost_and_warns(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Cable", cost=7)
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 2, "movement_type": "receive"}, headers=H)   # no unit_cost
    assert r.status_code in (200, 201), r.text
    assert r.json().get("warnings"), r.json()
    assert all(float(b.unit_cost) == 7.0 for b in await _batches(db, pid))


async def test_adjust_rejects_a_negative_cost(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Knob", cost=3)
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 1, "movement_type": "receive", "unit_cost": -2}, headers=H)
    assert r.status_code == 422, r.text


async def test_scan_adjust_refuses_a_blank_cost_when_there_is_nothing_to_fall_back_on(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Scanme", sku="SC-9")   # no cost_price
    r = await client.post("/api/inventory/scan-adjust", json={
        "code": "SC-9", "location_id": loc, "qty": 1, "movement_type": "receive"}, headers=H)
    assert r.status_code == 422, r.text
    assert not await _batches(db, pid)


async def test_scan_adjust_accepts_a_cost_so_the_refusal_can_be_satisfied(client, db):
    # scan-adjust refuses a blank cost like every inflow path, so it must be able to carry one
    # (an explicit cost, or a deliberate 0 for free stock) — otherwise a no-cost part is un-scannable.
    H, loc = await _setup(client)
    pid = await _product(client, H, "Scanme2", sku="SC-10")   # no cost_price
    r = await client.post("/api/inventory/scan-adjust", json={
        "code": "SC-10", "location_id": loc, "qty": 2, "movement_type": "receive", "unit_cost": 7}, headers=H)
    assert r.status_code in (200, 201), r.text
    assert [float(b.unit_cost) for b in await _batches(db, pid)] == [7.0]
    r = await client.post("/api/inventory/scan-adjust", json={
        "code": "SC-10", "location_id": loc, "qty": 1, "movement_type": "receive", "unit_cost": 0}, headers=H)
    assert r.status_code in (200, 201), r.text


async def test_explicit_zero_cost_on_adjust_is_still_allowed(client, db):
    H, loc = await _setup(client)
    pid = await _product(client, H, "Freebie", cost=2)
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 3, "movement_type": "receive", "unit_cost": 0}, headers=H)
    assert r.status_code in (200, 201), r.text
    assert all(float(b.unit_cost) == 0.0 for b in await _batches(db, pid))


# ── Hole 3: a PO line received with no cost must not book at 0 ───────────────
async def _po(client, H, loc, sid, line):
    r = await client.post("/api/inventory/po", json={
        "supplier_id": sid, "location_id": loc, "lines": [line]}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["po_id"]


async def _receive_all(client, H, po_id):
    po = (await client.get(f"/api/inventory/po/{po_id}", headers=H)).json()
    lines = po.get("lines") or po.get("items") or []
    return await client.post(f"/api/inventory/po/{po_id}/receive", json={
        "lines": [{"po_line_id": ln["id"], "qty": ln["qty_ordered"]} for ln in lines]}, headers=H)


async def test_po_receive_refuses_a_blank_cost_line_with_no_prior_cost(client, db):
    H, loc = await _setup(client)
    sid = await _supplier(client, H)
    pid = await _product(client, H, "POmystery")          # no cost_price
    po_id = await _po(client, H, loc, sid, {"part_id": pid, "qty_ordered": 2})   # no unit_cost → blank
    r = await _receive_all(client, H, po_id)
    assert r.status_code == 422, r.text
    assert not await _batches(db, pid)


async def test_po_receive_blank_cost_line_takes_the_last_known_cost(client, db):
    H, loc = await _setup(client)
    sid = await _supplier(client, H)
    pid = await _product(client, H, "POcable", cost=9)
    po_id = await _po(client, H, loc, sid, {"part_id": pid, "qty_ordered": 2})   # no unit_cost → blank
    r = await _receive_all(client, H, po_id)
    assert r.status_code in (200, 201), r.text
    assert all(float(b.unit_cost) == 9.0 for b in await _batches(db, pid))


async def test_po_receive_explicit_zero_cost_line_is_free_on_purpose(client, db):
    H, loc = await _setup(client)
    sid = await _supplier(client, H)
    pid = await _product(client, H, "POfree", cost=5)
    po_id = await _po(client, H, loc, sid, {"part_id": pid, "qty_ordered": 2, "unit_cost": 0})
    r = await _receive_all(client, H, po_id)
    assert r.status_code in (200, 201), r.text
    assert all(float(b.unit_cost) == 0.0 for b in await _batches(db, pid))
