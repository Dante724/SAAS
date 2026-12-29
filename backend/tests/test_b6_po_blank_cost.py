"""B6 — on a purchase order a blank cost stays blank and a typed 0 stays 0, everywhere.

The second re-test of the blank-cost work found four doors on the PO side where a blank cost was
still turned into 0 (free stock) or crashed:
  #2  a PO line edited with a blank cost was refused (POEditLineIn.unit_cost wasn't nullable), and a
      role that can't see prices editing only a quantity would wipe the stored price.
  #3  /po/merge keyed lines by `unit_cost or 0`, so "2 @ 0" and "3 @ blank" collapsed into "5 @ 0".
  #4  /po/group did `q * c` with a blank (None) cost → 500, and keyed blank and 0 together.
A typed 0 (free on purpose) still stands; a blank stays NULL so receiving falls back to the average.
"""
import pytest
from sqlalchemy import func, select

from backend.models import POLine, PurchaseOrder

pytestmark = pytest.mark.asyncio


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _supplier(client, h, name="Acme"):
    return (await client.post("/api/suppliers", json={"name": name, "phone": "+15551234"}, headers=h)).json()["id"]


async def _part(client, h, name, sku):
    return (await client.post("/api/inventory/parts", json={"name": name, "sku": sku}, headers=h)).json()["id"]


async def _po(client, h, sup, loc, lines, *, draft=False):
    body = {"supplier_id": sup, "location_id": loc, "lines": lines}
    if draft:
        body["draft"] = True
    r = await client.post("/api/inventory/po", json=body, headers=h)
    assert r.status_code == 201, r.text
    j = r.json()
    return j.get("po_id") or j["id"]


async def _lines(db, po_id):
    db.expire_all()
    return (await db.execute(select(POLine).where(POLine.po_id == po_id).order_by(POLine.qty_ordered))).scalars().all()


# ── #2: a PO line can carry a blank cost, and omitting the cost keeps the stored one ─────────────
async def test_po_edit_accepts_a_blank_line_cost(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    p1 = await _part(client, tenant, "Screen", "B6-2a")
    pid = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2, "unit_cost": 10}])
    d = (await client.get(f"/api/inventory/po/{pid}", headers=tenant)).json()
    # clear the cost to blank on purpose (was refused: unit_cost wasn't nullable)
    r = await client.patch(f"/api/inventory/po/{pid}", json={
        "lines": [{"id": d["lines"][0]["id"], "part_id": p1, "qty_ordered": 2, "unit_cost": None}]}, headers=tenant)
    assert r.status_code == 200, r.text
    (ln,) = await _lines(db, pid)
    assert ln.unit_cost is None            # blank stays blank, never coerced to 0


async def test_po_edit_omitting_cost_keeps_the_stored_price(client, tenant, db):
    """A role that can't see prices sends no unit_cost; editing just the quantity must not wipe it."""
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    p1 = await _part(client, tenant, "Board", "B6-2b")
    pid = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2, "unit_cost": 40}])
    d = (await client.get(f"/api/inventory/po/{pid}", headers=tenant)).json()
    r = await client.patch(f"/api/inventory/po/{pid}", json={
        "lines": [{"id": d["lines"][0]["id"], "part_id": p1, "qty_ordered": 5}]}, headers=tenant)   # no unit_cost
    assert r.status_code == 200, r.text
    (ln,) = await _lines(db, pid)
    assert float(ln.qty_ordered) == 5 and float(ln.unit_cost) == 40    # price kept, not wiped to 0


# ── #3: /po/merge keeps a blank cost apart from a typed 0 ────────────────────────────────────────
async def test_merge_keeps_a_blank_cost_apart_from_a_typed_zero(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    p1 = await _part(client, tenant, "Clip", "B6-3")
    a = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2, "unit_cost": 0}], draft=True)
    b = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 3}], draft=True)   # blank
    r = await client.post("/api/inventory/po/merge", json={"po_ids": [a, b]}, headers=tenant)
    assert r.status_code == 200, r.text
    got = {(float(ln.qty_ordered), None if ln.unit_cost is None else float(ln.unit_cost)) for ln in await _lines(db, a)}
    assert got == {(2.0, 0.0), (3.0, None)}     # two lines: free and blank never fused into "5 @ 0"


# ── #4: /po/group handles blank costs (no 500) and keeps blank apart from 0 ──────────────────────
async def test_group_two_blank_lines_same_product_does_not_crash(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    p1 = await _part(client, tenant, "Fuse", "B6-4a")
    a = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2}])   # blank
    b = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 3}])   # blank
    r = await client.post("/api/inventory/po/group", json={"po_ids": [a, b]}, headers=tenant)
    assert r.status_code == 201, r.text    # was 500: q * None
    new_id = r.json()["po_id"]
    lines = await _lines(db, new_id)
    assert len(lines) == 1 and float(lines[0].qty_ordered) == 5 and lines[0].unit_cost is None


async def test_group_keeps_a_blank_cost_apart_from_a_typed_zero(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    p1 = await _part(client, tenant, "Gasket", "B6-4b")
    a = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2, "unit_cost": 0}])   # typed 0
    b = await _po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 3}])                   # blank
    r = await client.post("/api/inventory/po/group", json={"po_ids": [a, b]}, headers=tenant)
    assert r.status_code == 201, r.text
    new_id = r.json()["po_id"]
    got = {(float(ln.qty_ordered), None if ln.unit_cost is None else float(ln.unit_cost)) for ln in await _lines(db, new_id)}
    assert got == {(2.0, 0.0), (3.0, None)}     # free and blank stay separate lines
    total = (await db.execute(select(PurchaseOrder.total).where(PurchaseOrder.id == new_id))).scalar()
    assert float(total) == 0.0                   # blank counts as 0 in the order total, same as free
