"""Undoing a stock document puts back exactly what left: free goods stay free, cheap goods keep their four
decimals, and the average cost is as if the document never happened."""
import pytest
from sqlalchemy import select, update

from backend.models import Part, StockItemBatch, StockMovement
from backend.tests.inventory_helpers import supplier
from backend.tests.secfix_c_helpers import product, shop


async def _receive(client, H, loc, pid, qty, cost):
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": qty, "movement_type": "receive", "unit_cost": cost})
    assert r.status_code == 200, r.text


async def _document(client, H, loc, pid, kind, qty):
    body = {"location_id": loc, "lines": [{"part_id": pid, "qty": qty}]}
    if kind == "returns":
        body["supplier_id"] = await supplier(client, H)
    r = await client.post(f"/api/stock-docs/{kind}", headers=H, json=body)
    assert r.status_code == 201, r.text
    return f"/api/stock-docs/{kind}/{r.json()['id']}"


async def _worth(db, pid):
    """([(units left, cost)] on the layers, the average cost)."""
    db.expire_all()
    layers = (await db.execute(select(StockItemBatch.qty_remaining, StockItemBatch.unit_cost).where(
        StockItemBatch.part_id == pid, StockItemBatch.qty_remaining > 0))).all()
    avg = (await db.execute(select(Part.avg_cost).where(Part.id == pid))).scalar()
    return sorted((float(q), float(c)) for q, c in layers), float(avg or 0)


@pytest.mark.parametrize("kind", ["write-offs", "returns"])
@pytest.mark.parametrize("cost", [0, 0.0034, 12.3456])
async def test_undone_goods_are_worth_what_they_were(client, db, kind, cost):
    H, _org, loc = await shop(client)
    pid = await product(client, H, loc, qty=0, cost=10)
    await _receive(client, H, loc, pid, 5, cost)
    before = await _worth(db, pid)
    doc = await _document(client, H, loc, pid, kind, 5)
    left = (await db.execute(select(StockMovement.unit_cost).where(
        StockMovement.part_id == pid, StockMovement.qty < 0))).scalars().one()
    assert left is not None and float(left) == cost
    assert (await client.delete(doc, headers=H)).status_code == 200
    assert await _worth(db, pid) == before


@pytest.mark.parametrize("kind", ["write-offs", "returns"])
@pytest.mark.parametrize("first,average", [(10, 15), (0, 10)])
async def test_undone_goods_weigh_into_the_average_again(client, db, kind, first, average):
    """10 units at the first cost, 4 leave, 10 more come in at 20: undone, it is 10 and 10 again."""
    H, _org, loc = await shop(client)
    pid = await product(client, H, loc, qty=0, cost=10)
    await _receive(client, H, loc, pid, 10, first)
    doc = await _document(client, H, loc, pid, kind, 4)
    await _receive(client, H, loc, pid, 10, 20)
    assert (await client.delete(doc, headers=H)).status_code == 200
    assert (await _worth(db, pid))[1] == average


async def test_units_no_cost_was_recorded_for_say_so(client, db):
    """Stock from before cost layers: its movement has no cost, and undoing makes no free layer of it."""
    H, _org, loc = await shop(client)
    pid = await product(client, H, loc, qty=5, cost=10)
    await db.execute(update(StockItemBatch).where(StockItemBatch.part_id == pid).values(qty_remaining=0))
    await db.commit()
    doc = await _document(client, H, loc, pid, "write-offs", 2)
    assert (await db.execute(select(StockMovement.unit_cost).where(
        StockMovement.part_id == pid, StockMovement.qty < 0))).scalars().one() is None
    assert (await client.delete(doc, headers=H)).status_code == 200
    assert await _worth(db, pid) == ([(2.0, 10.0)], 10.0)
