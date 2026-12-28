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


async def _part(client, h, name, sku, cost_price=2):
    return (await client.post("/api/inventory/parts",
                              json={"name": name, "sku": sku, "cost_price": cost_price}, headers=h)).json()["id"]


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
