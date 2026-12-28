"""Bulk adjust under contention and repeats.

Follow-ups to the all-or-nothing fix (test_bulk_adjust_atomic.py):

* The same product listed twice in "Set to" must end on the asked number, not add up: every change
  is resolved against a running count per product, not a stale read, so set 9 then set 9 is 9.
* An Idempotency-Key makes a retried save (a lost reply) replay the first answer instead of applying
  the batch a second time.
* A `delta` that is really a scanned barcode is a 4xx with the quantity hint, never a 500.
* /inventory/stock-at reports on-hand AT one location, so the screen sets the quantity there and no
  longer sends an unchanged product's all-locations total to one location.
* On Postgres only: two batches that take the same products in opposite order don't deadlock, and
  two people setting the same products to the same number can't lose an update and land on a higher
  figure. Both come from locking the products (and their stock rows) in id order before any read.
"""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import StockLevel

pytestmark = pytest.mark.asyncio

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
IS_PG = _URL.startswith("postgresql")
pg_only = pytest.mark.skipif(not IS_PG, reason="row-lock contention is Postgres-only; SQLite serialises writes")

URL = "/api/inventory/parts/bulk-adjust"


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _part(client, h, name, sku, cost_price=2, uom="pcs"):
    return (await client.post("/api/inventory/parts",
                              json={"name": name, "sku": sku, "cost_price": cost_price, "uom": uom}, headers=h)).json()["id"]


async def _qty(db, pid, loc=None):
    db.expire_all()
    q = select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(StockLevel.part_id == pid)
    if loc is not None:
        q = q.where(StockLevel.location_id == loc)
    return float((await db.execute(q)).scalar() or 0)


async def test_same_product_twice_in_set_to_ends_on_the_asked_number(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Dup Set", "DUP-1")
    # start at 5, then two rows both "set to 9": a running count makes the second a no-op, so 9 (not 13)
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": a, "delta": 5}]}, headers=tenant)
    r = await client.post(URL, json={"location_id": loc, "rows": [
        {"part_id": a, "set_qty": 9}, {"part_id": a, "set_qty": 9}]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _qty(db, a) == 9.0


async def test_set_then_delta_on_one_product_composes(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Compose", "CMP-1")
    r = await client.post(URL, json={"location_id": loc, "rows": [
        {"part_id": a, "set_qty": 10}, {"part_id": a, "delta": -4}]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _qty(db, a) == 6.0


async def test_a_retry_with_the_same_idempotency_key_applies_once(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Idem", "IDEM-1")
    key = f"test-{uuid.uuid4().hex}"
    body = {"location_id": loc, "rows": [{"part_id": a, "delta": 3}]}
    h = {**tenant, "Idempotency-Key": key}
    r1 = await client.post(URL, json=body, headers=h)
    r2 = await client.post(URL, json=body, headers=h)      # a lost reply, re-sent with the same key
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    assert await _qty(db, a) == 3.0                          # applied once, not doubled to 6


async def test_a_barcode_typed_as_a_delta_is_rejected_not_a_500(client, tenant):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Barcode Delta", "BC-1")
    r = await client.post(URL, json={"location_id": loc, "rows": [
        {"part_id": a, "delta": 8901234567890}]}, headers=tenant)   # a scanned EAN-13, not a quantity
    assert r.status_code == 422, r.text


async def test_stock_at_reports_on_hand_for_the_location(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "At Loc A", "AL-1")
    b = await _part(client, tenant, "At Loc B", "AL-2")
    await client.post(URL, json={"location_id": loc, "rows": [
        {"part_id": a, "delta": 7}, {"part_id": b, "delta": 4}]}, headers=tenant)
    r = await client.get(f"/api/inventory/stock-at?location_id={loc}&part_ids={a},{b}", headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["levels"] == {a: 7.0, b: 4.0}


async def test_a_typed_zero_sets_the_stock_to_zero(client, tenant, db):
    # An empty box in "Set to" is left out by the screen (leave the product alone); a value that does
    # reach the server — here a real 0 — is honoured and writes the stock off to nothing (QA 391 #4).
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Zero Out", "ZERO-1")
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": a, "delta": 6}]}, headers=tenant)
    r = await client.post(URL, json={"location_id": loc, "rows": [{"part_id": a, "set_qty": 0}]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _qty(db, a) == 0.0


async def test_rows_that_cancel_out_net_to_no_change_not_a_500(client, tenant, db):
    # Fractional rows that sum to nothing (0.1 + 0.2 − 0.3) must net to exactly zero, not a 1e-17
    # residue that the quantity scale then rejects with a 500 (QA 391 #7).
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Cable m", "CBL-1", uom="m")   # sold by the metre → fractional
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": a, "delta": 0.3}]}, headers=tenant)
    before = await _qty(db, a)
    for rows in ([{"part_id": a, "delta": 0.1}, {"part_id": a, "delta": -0.1}],
                 [{"part_id": a, "delta": 0.1}, {"part_id": a, "delta": 0.2}, {"part_id": a, "delta": -0.3}],
                 [{"part_id": a, "set_qty": 0.3}]):
        r = await client.post(URL, json={"location_id": loc, "rows": rows}, headers=tenant)
        assert r.status_code == 200, (rows, r.text)
    assert await _qty(db, a) == before            # nothing really moved


async def test_several_huge_rows_summed_past_the_limit_are_422_not_500(client, tenant, db):
    # Each row is under the per-row ceiling, but three of them net past the single-movement limit. That
    # must be a clear 422 before it reaches the quantity field (which would 500), and save nothing.
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Huge Sum", "HG-1")
    before = await _qty(db, a)
    r = await client.post(URL, json={"location_id": loc, "rows": [{"part_id": a, "delta": 999_999_999}] * 3}, headers=tenant)
    assert r.status_code == 422, r.text
    assert await _qty(db, a) == before


async def test_stock_at_and_bulk_adjust_see_only_the_reachable_warehouse(client, tenant, db):
    # A person whose role lists one warehouse (W1 holds 2) must not see the cage W2 (holds 3) at the
    # same location: stock-at shows their 2, and "Set to 2" — their own count — is a no-op, not a write
    # that fights the all-warehouses total of 5 (QA 391 #5).
    from backend.tests.test_e1_inventory_reach import _two_warehouses
    loc, w1, w2, pid, H = await _two_warehouses(client, tenant, db)
    at = await client.get(f"/api/inventory/stock-at?location_id={loc}&part_ids={pid}", headers=H)
    assert at.status_code == 200, at.text
    assert at.json()["levels"] == {pid: 2.0}         # their warehouse only, not 2 + 3
    r = await client.post(URL, json={"location_id": loc, "rows": [{"part_id": pid, "set_qty": 2}]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["adjusted"] == 0                 # already at their count, so nothing changes
    db.expire_all()
    total = float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
                                    .where(StockLevel.part_id == pid))).scalar() or 0)
    assert total == 5.0                              # the cage's 3 is untouched


async def test_stock_at_403_for_a_location_the_person_cannot_use(client, tenant, db):
    # Asking for a location the person can't reach is a 403, not a silent empty list (QA 391 #2).
    from backend.tests.test_e1_inventory_reach import _two_warehouses
    loc, w1, w2, pid, H = await _two_warehouses(client, tenant, db)
    far = (await client.post("/api/staff/locations", json={"name": "Far at"}, headers=tenant)).json()["id"]
    r = await client.get(f"/api/inventory/stock-at?location_id={far}&part_ids={pid}", headers=H)
    assert r.status_code == 403, r.text
    assert (await client.get(f"/api/inventory/stock-at?location_id={far}&part_ids={pid}", headers=tenant)).status_code == 200


async def test_reachable_locations_list_leaves_out_an_unusable_one(client, tenant, db):
    # The bulk-adjust drawer asks /staff/locations?reachable=1: a location the person can't use is left
    # out for them, while an unrestricted role still sees every location (QA 391 #2).
    from backend.tests.test_e1_inventory_reach import _two_warehouses
    loc, w1, w2, pid, H = await _two_warehouses(client, tenant, db)
    far = (await client.post("/api/staff/locations", json={"name": "Far list"}, headers=tenant)).json()["id"]
    mine = {x["id"] for x in (await client.get("/api/staff/locations?reachable=1", headers=H)).json()["items"]}
    assert loc in mine and far not in mine
    owner = {x["id"] for x in (await client.get("/api/staff/locations?reachable=1", headers=tenant)).json()["items"]}
    assert far in owner


@pg_only
async def test_opposite_order_batches_do_not_deadlock(client, tenant, db):
    loc = await _loc(client, tenant)
    ids = [await _part(client, tenant, f"Deadlock {i}", f"DL-{i}") for i in range(8)]
    fwd = [{"part_id": p, "delta": 1} for p in ids]
    rev = list(reversed(fwd))
    # Opposite row orders held the row locks in opposite orders under the old per-row code → Postgres
    # deadlock (one request a 500). Locking the products in id order up front means neither waits on the
    # other out of order, so both commit.
    r1, r2 = await asyncio.gather(
        client.post(URL, json={"location_id": loc, "rows": fwd}, headers=tenant),
        client.post(URL, json={"location_id": loc, "rows": rev}, headers=tenant),
    )
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    for p in ids:
        assert await _qty(db, p) == 2.0        # each batch added 1, both landed


@pg_only
async def test_undo_a_write_off_beside_a_bulk_adjust_does_not_deadlock(client, tenant, db):
    # Undoing a write-off puts stock back, taking the same row locks a bulk adjust takes. The create
    # path already locked products first; the delete path did not, so the two could grab the rows in
    # opposite orders and deadlock (500). Now both lock products in id order first (QA 391 #1).
    loc = await _loc(client, tenant)
    ids = [await _part(client, tenant, f"WoUndo {i}", f"WOU-{i}") for i in range(8)]
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": p, "delta": 50} for p in ids]}, headers=tenant)
    for _ in range(8):
        doc = (await client.post("/api/stock-docs/write-offs", headers=tenant,
               json={"location_id": loc, "reason": "x", "lines": [{"part_id": p, "qty": 1} for p in ids]})).json()["id"]
        undo = client.delete(f"/api/stock-docs/write-offs/{doc}", headers=tenant)
        adj = client.post(URL, json={"location_id": loc, "rows": [{"part_id": p, "delta": 1} for p in reversed(ids)]}, headers=tenant)
        r1, r2 = await asyncio.gather(undo, adj)
        assert max(r1.status_code, r2.status_code) < 500, (r1.status_code, r1.text, r2.status_code, r2.text)


@pg_only
async def test_undo_a_return_beside_a_bulk_adjust_does_not_deadlock(client, tenant, db):
    # Same as the write-off undo, for a supplier return's delete path (QA 391 #1).
    loc = await _loc(client, tenant)
    sup = (await client.post("/api/suppliers", json={"name": "Sup"}, headers=tenant)).json()["id"]
    ids = [await _part(client, tenant, f"RetUndo {i}", f"RTU-{i}") for i in range(8)]
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": p, "delta": 50} for p in ids]}, headers=tenant)
    for _ in range(8):
        doc = (await client.post("/api/stock-docs/returns", headers=tenant,
               json={"location_id": loc, "supplier_id": sup, "settlement": "balance",
                     "lines": [{"part_id": p, "qty": 1} for p in ids]})).json()["id"]
        undo = client.delete(f"/api/stock-docs/returns/{doc}", headers=tenant)
        adj = client.post(URL, json={"location_id": loc, "rows": [{"part_id": p, "delta": 1} for p in reversed(ids)]}, headers=tenant)
        r1, r2 = await asyncio.gather(undo, adj)
        assert max(r1.status_code, r2.status_code) < 500, (r1.status_code, r1.text, r2.status_code, r2.text)


@pg_only
async def test_two_people_setting_the_same_value_do_not_lose_an_update(client, tenant, db):
    loc = await _loc(client, tenant)
    ids = [await _part(client, tenant, f"Race {i}", f"RC-{i}") for i in range(6)]
    await client.post(URL, json={"location_id": loc, "rows": [{"part_id": p, "delta": 5} for p in ids]}, headers=tenant)
    rows = [{"part_id": p, "set_qty": 8} for p in ids]
    # Two people both "Set to 8" at once. Without a lock each read 5, each wrote +3, landing on 11.
    # Reading after the lock means the second sees 8 and makes no change — the answer stays 8.
    r1, r2 = await asyncio.gather(
        client.post(URL, json={"location_id": loc, "rows": rows}, headers=tenant),
        client.post(URL, json={"location_id": loc, "rows": rows}, headers=tenant),
    )
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    for p in ids:
        assert await _qty(db, p) == 8.0
