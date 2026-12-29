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


async def _no_price_receiver(client, db, H):
    """A token for a role that may manage inventory but cannot see purchase prices."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    role = Role(org_id=org, name=f"NP {uuid.uuid4().hex[:4]}", perms_explicit=True,
                permissions={"can_manage_inventory": True, "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    email = f"np-{uuid.uuid4().hex[:6]}@test.dev"
    db.add(Employee(org_id=org, name="No price", email=email,
                    password_hash=hash_password("pw-test-12345"), active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def test_po_receive_blank_cost_message_fits_the_viewer(client, db):
    # The refusal must be actionable for whoever hits it. Someone who can see prices is told they may
    # enter 0 on purpose; a role with no cost box (sees "—") is instead pointed at someone who can
    # price it — the same wording as Scan to stock — never asked to "enter 0" it can't type (383).
    H, loc = await _setup(client)
    sid = await _supplier(client, H)
    pid = await _product(client, H, "POmystery role")          # never priced
    po_id = await _po(client, H, loc, sid, {"part_id": pid, "qty_ordered": 2})
    r = await _receive_all(client, H, po_id)
    assert r.status_code == 422 and "enter 0 on purpose" in r.text, r.text
    NP = await _no_price_receiver(client, db, H)
    r2 = await _receive_all(client, NP, po_id)
    assert r2.status_code == 422, r2.text
    assert "set prices" in r2.text and "enter 0 on purpose" not in r2.text, r2.text
    assert not await _batches(db, pid)                          # nothing booked either way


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


async def _no_price_headers(client, db, H):
    """A staff member who may manage inventory but may NOT see purchase prices."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    org_id = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    role = Role(org_id=org_id, name=f"Stock {uuid.uuid4().hex[:4]}", perms_explicit=True,
                permissions={"can_manage_inventory": True, "can_view_inventory": True,
                             "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    email = f"np-{uuid.uuid4().hex[:6]}@test.dev"
    db.add(Employee(org_id=org_id, name="Stock hand", email=email,
                    password_hash=hash_password("pw-123456789"), active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token",
                             data={"username": email, "password": "pw-123456789"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


# ── B5: the fall-back warning must not leak the cost to a role that can't see prices ─────────────
async def test_adjust_blank_cost_warning_hides_the_amount_from_a_no_price_role(client, db):
    """The adjust/scan-adjust and PO-receipt fall-back warnings carry the amount in a redactable
    `avg_cost` field, never in the free-text message (which the cost middleware can't scrub). So the
    words are safe for everyone and the number is stripped for a role that can't see prices."""
    H, loc = await _setup(client)
    pid = await _product(client, H, "Washer", cost=73)

    # Owner (may see prices): the number is in the field, the message has no digits.
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 2, "movement_type": "receive"}, headers=H)
    assert r.status_code in (200, 201), r.text
    w = next(w for w in r.json()["warnings"] if w["reason"] == "cost_defaulted")
    assert w["avg_cost"] == 73.0
    assert not any(ch.isdigit() for ch in w["message"]), w["message"]

    # No-price role: the amount field is stripped by the middleware; the safe message stays.
    NP = await _no_price_headers(client, db, H)
    r2 = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 1, "movement_type": "receive"}, headers=NP)
    assert r2.status_code in (200, 201), r2.text
    w2 = next(w for w in r2.json()["warnings"] if w["reason"] == "cost_defaulted")
    assert "avg_cost" not in w2, w2
    assert not any(ch.isdigit() for ch in w2["message"]), w2["message"]
