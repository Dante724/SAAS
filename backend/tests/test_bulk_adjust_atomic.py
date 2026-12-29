"""Bulk adjust is all-or-nothing.

Each row used to commit on its own (bulk_adjust called adjust_stock, which committed per row). So a
refused row — e.g. a never-priced product counted up, which B-01 refuses rather than booking at 0 —
left the earlier rows saved while the person saw only an error, and pressing Apply again in add/
subtract mode re-applied those rows, doubling them (2, then 5, then 8). Now the batch is validated
first and applied in one transaction: a refusal saves none of it, and a re-press can't double-count.

The same tests run on SQLite locally and on Postgres in CI (the db fixture picks the configured DB).
"""
import pytest
from sqlalchemy import func, select

from backend.models import StockLevel

pytestmark = pytest.mark.asyncio


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _part(client, h, name, sku, cost_price=None):
    body = {"name": name, "sku": sku}
    if cost_price is not None:
        body["cost_price"] = cost_price
    return (await client.post("/api/inventory/parts", json=body, headers=h)).json()["id"]


async def _qty(db, pid):
    db.expire_all()
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
                                   .where(StockLevel.part_id == pid))).scalar() or 0)


async def test_a_refused_middle_row_saves_none_of_the_batch(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Good A", "BA-A", cost_price=2)     # priced
    bad = await _part(client, tenant, "No Cost Mid", "BA-MID")          # never priced
    c = await _part(client, tenant, "Good C", "BA-C", cost_price=2)     # priced
    r = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": [
        {"part_id": a, "delta": 3},
        {"part_id": bad, "delta": 4},     # a count-up with no cost refuses the WHOLE batch
        {"part_id": c, "delta": 2},
    ]}, headers=tenant)
    assert r.status_code == 422, r.text
    assert "No Cost Mid" in r.text and "cost" in r.text.lower()
    # none of the batch was saved — the good rows before and after the bad one did not move
    assert await _qty(db, a) == 0.0
    assert await _qty(db, c) == 0.0
    assert await _qty(db, bad) == 0.0


async def test_pressing_apply_again_after_a_refusal_does_not_double(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Dbl A", "DB-A", cost_price=2)
    bad = await _part(client, tenant, "Dbl No Cost", "DB-NC")
    rows = [{"part_id": a, "delta": 3}, {"part_id": bad, "delta": 5}]
    # press, press, press — each refused, each saving nothing (never 3, 6, 9)
    for _ in range(3):
        r = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": rows}, headers=tenant)
        assert r.status_code == 422, r.text
        assert await _qty(db, a) == 0.0
    # once the batch is valid it applies exactly once
    ok = await client.post("/api/inventory/parts/bulk-adjust", json={
        "location_id": loc, "rows": [{"part_id": a, "delta": 3}]}, headers=tenant)
    assert ok.status_code == 200, ok.text
    assert await _qty(db, a) == 3.0


async def test_refusal_names_every_product_that_needs_a_cost(client, tenant, db):
    loc = await _loc(client, tenant)
    n1 = await _part(client, tenant, "Needy One", "N-1")
    n2 = await _part(client, tenant, "Needy Two", "N-2")
    priced = await _part(client, tenant, "Priced", "N-OK", cost_price=5)
    r = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": [
        {"part_id": n1, "delta": 1}, {"part_id": priced, "delta": 1}, {"part_id": n2, "delta": 1}]}, headers=tenant)
    assert r.status_code == 422, r.text
    assert "Needy One" in r.text and "Needy Two" in r.text     # both named, not just the first
    assert await _qty(db, priced) == 0.0                        # and the priced row was not saved


async def test_a_valid_batch_still_applies_in_one_go(client, tenant, db):
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Valid A", "V-A", cost_price=2)
    b = await _part(client, tenant, "Valid B", "V-B", cost_price=3)
    r = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": [
        {"part_id": a, "delta": 4}, {"part_id": b, "delta": 6}]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["adjusted"] == 2
    assert await _qty(db, a) == 4.0 and await _qty(db, b) == 6.0


async def test_a_count_down_into_held_stock_saves_none_of_the_batch(client, tenant, db):
    from backend.tests.test_h10_reservation_protection import _reserve_all_to_estimate
    loc = await _loc(client, tenant)
    a = await _part(client, tenant, "Free A", "HD-A", cost_price=2)
    held = await _part(client, tenant, "Held", "HD-H", cost_price=2)
    c = await _part(client, tenant, "Free C", "HD-C", cost_price=2)
    ok = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": [
        {"part_id": p, "delta": 5} for p in (a, held, c)]}, headers=tenant)
    assert ok.status_code == 200, ok.text
    await _reserve_all_to_estimate(client, tenant, loc, held, 4)      # 4 of 5 held for a job, 1 free
    r = await client.post("/api/inventory/parts/bulk-adjust", json={"location_id": loc, "rows": [
        {"part_id": a, "delta": -1}, {"part_id": held, "delta": -2}, {"part_id": c, "delta": -1}]}, headers=tenant)
    assert r.status_code == 409, r.text
    assert "Held" in r.text and "reserved" in r.text
    assert [await _qty(db, p) for p in (a, held, c)] == [5.0, 5.0, 5.0]
