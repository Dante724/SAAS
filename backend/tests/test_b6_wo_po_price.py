"""B6 — a work order's purchase order prices each line from the PRODUCT's own known cost first.

The job line's stored cost_price is a blend of units already drawn from stock, so it under-prices
the units still to buy (an average of 15 showed as 11.67, or 5 when all were added at once). And a
job line cost of 0 can't be told from "never set", so it must never make the order line free.

So: the product's own known cost (moving average, then list cost), then the job line's cost only if
it is above 0, else a BLANK line (received at the product's cost on arrival), never 0.
"""
import pytest
from sqlalchemy import select

from backend.models import Part, POLine

pytestmark = pytest.mark.asyncio


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _client(client, h):
    return (await client.post("/api/clients", json={"name": "C", "phone": "+15550123"}, headers=h)).json()["id"]


async def _supplier(client, h):
    return (await client.post("/api/suppliers", json={"name": "Acme"}, headers=h)).json()["id"]


async def _part(client, h, name, sku, cost_price):
    return (await client.post("/api/inventory/parts",
                              json={"name": name, "sku": sku, "cost_price": cost_price}, headers=h)).json()["id"]


async def _wo_po(client, h, loc, cid, sid, lines):
    # An estimate avoids the create-time stock write-off, so a catalog line with no stock still orders
    # its full quantity and the setup stays about the cost, not about seeding stock.
    oid = (await client.post("/api/orders", headers=h, json={
        "client_id": cid, "location_id": loc, "is_estimate": True, "complaint": "x", "lines": lines})).json()["id"]
    return (await client.post(f"/api/orders/{oid}/create-po", headers=h, json={"supplier_id": sid})).json()


async def _po_lines(db, po_id):
    db.expire_all()
    return (await db.execute(select(POLine).where(POLine.po_id == po_id))).scalars().all()


def _line(pid=None, cost_price=0.0, qty=1, desc="Part"):
    row = {"line_type": "part", "kind": "product", "description": desc, "qty": qty, "unit_price": 30, "cost_price": cost_price}
    if pid:
        row["ref_id"] = pid
    return row


async def test_wo_po_uses_the_products_average_not_the_blended_job_cost(client, tenant, db):
    """Some units in stock: later receipts raised the average, so the job line's blended cost is stale."""
    loc, cid, sid = await _loc(client, tenant), await _client(client, tenant), await _supplier(client, tenant)
    pid = await _part(client, tenant, "Board", "WB-1", 10)
    part = await db.get(Part, pid)
    part.avg_cost = 15
    await db.commit()
    po = await _wo_po(client, tenant, loc, cid, sid, [_line(pid, cost_price=11.67, qty=4, desc="Board")])
    lines = await _po_lines(db, po["po_id"])
    assert len(lines) == 1
    assert float(lines[0].unit_cost) == 15.0        # the product's average, not the job line's 11.67


async def test_wo_po_uses_the_list_cost_when_there_is_no_average(client, tenant, db):
    """None in stock: no moving average, but the product has a list cost — use it over the job line's."""
    loc, cid, sid = await _loc(client, tenant), await _client(client, tenant), await _supplier(client, tenant)
    pid = await _part(client, tenant, "Listed", "WB-2", 8)
    po = await _wo_po(client, tenant, loc, cid, sid, [_line(pid, cost_price=5, qty=3, desc="Listed")])
    lines = await _po_lines(db, po["po_id"])
    assert len(lines) == 1
    assert float(lines[0].unit_cost) == 8.0         # the product's list cost, not the job line's 5


async def test_wo_po_line_is_blank_when_product_and_job_both_lack_a_cost(client, tenant, db):
    """None in stock and never priced, job line cost 0 → BLANK, never booked in free (0 vs never-set)."""
    loc, cid, sid = await _loc(client, tenant), await _client(client, tenant), await _supplier(client, tenant)
    pid = await _part(client, tenant, "Unpriced", "WB-3", 0)
    po = await _wo_po(client, tenant, loc, cid, sid, [_line(pid, cost_price=0, qty=2, desc="Unpriced")])
    lines = await _po_lines(db, po["po_id"])
    assert len(lines) == 1
    assert lines[0].unit_cost is None               # blank, not 0


async def test_wo_po_for_a_product_that_exists_only_on_the_job(client, tenant, db):
    """A new product (no catalog part yet): a real job cost becomes its cost; a 0 stays blank."""
    loc, cid, sid = await _loc(client, tenant), await _client(client, tenant), await _supplier(client, tenant)
    po = await _wo_po(client, tenant, loc, cid, sid, [
        _line(cost_price=42, desc="Priced Custom"),
        _line(cost_price=0, desc="Free Custom")])
    costs = {(None if ln.unit_cost is None else round(float(ln.unit_cost), 2)) for ln in await _po_lines(db, po["po_id"])}
    assert 42.0 in costs        # the job cost became the new product's cost
    assert None in costs        # the 0-cost custom line is blank, not free
