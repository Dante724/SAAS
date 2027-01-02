"""Undoing a stock document puts back exactly what left: free goods stay free, cheap goods keep their four
decimals, and the average cost is as if the document never happened."""
import pytest
from sqlalchemy import delete, select, update

from backend.models import Part, StockItemBatch, StockMovement
from backend.tests.inventory_helpers import branch, supplier
from backend.tests.secfix_c_helpers import account, on_hand, product, shop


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


async def _leave(client, H, loc, pid, how):
    """Two units leave the shelf; returns what brings exactly them back."""
    async def ok(method, path, body=None):
        r = await client.request(method, path, headers=H, **({} if body is None else {"json": body}))
        assert r.status_code < 300, r.text
        return r.json()
    if how == "write-off":
        doc = await _document(client, H, loc, pid, "write-offs", 2)
        return lambda: ok("DELETE", doc)
    if how == "transfer":
        t = (await ok("POST", "/api/transfers", {"from_location_id": loc, "to_location_id": await branch(client, H, "B"),
                                                 "lines": [{"part_id": pid, "qty": 2}]}))["id"]
        await ok("PATCH", f"/api/transfers/{t}/status", {"status": "ready"})
        return lambda: ok("PATCH", f"/api/transfers/{t}/status", {"status": "canceled"})
    if how == "job":
        cid = (await ok("POST", "/api/clients", {"name": "Ann"}))["id"]
        o = (await ok("POST", "/api/orders", {"client_id": cid, "location_id": loc, "complaint": "x"}))["id"]
        await ok("POST", f"/api/orders/{o}/lines", {"kind": "product", "line_type": "part", "ref_id": pid,
                                                    "description": "Cable", "qty": 2, "unit_price": 30})
        line = (await ok("GET", f"/api/orders/{o}"))["lines"][0]["id"]
        return lambda: ok("DELETE", f"/api/orders/{o}/lines/{line}")
    box = await account(client, H, "Box")
    s = await ok("POST", "/api/sales", {"location_id": loc, "account_id": box, "lines": [
        {"kind": "product", "ref_id": pid, "qty": 2, "unit_price": 50}]})
    sid = s.get("id") or s.get("sale_id")
    if how == "sale deleted":
        return lambda: ok("DELETE", f"/api/sales/{sid}")
    line = (await ok("GET", f"/api/sales/{sid}"))["lines"][0]["id"]
    return lambda: ok("POST", f"/api/sales/{sid}/returns", {"lines": [{"line_id": line, "qty": 2}], "account_id": box})


@pytest.mark.parametrize("second", ["sale returned", "sale deleted", "job"])
@pytest.mark.parametrize("first", ["write-off", "transfer", "job", "sale returned"])
async def test_every_unit_back_on_the_shelf_is_back_on_a_cost_layer(client, db, first, second):
    """Two deliveries of two at one cost, two units out one way and two another way, all brought back:
    the first to return may fill the layer the second came from."""
    H, _org, loc = await shop(client)
    pid = await product(client, H, loc, qty=0, cost=10)
    for _ in range(2):
        await _receive(client, H, loc, pid, 2, 10)
    back = [await _leave(client, H, loc, pid, how) for how in (first, second)]
    for bring in back:
        await bring()
    assert await on_hand(db, pid, loc) == 4
    layers, average = await _worth(db, pid)
    assert sum(q for q, _c in layers) == 4 and {c for _q, c in layers} == {10.0} and average == 10


@pytest.mark.parametrize("end", ["arrived", "canceled", "cost known later"])
async def test_units_of_an_unknown_cost_are_never_free_goods_after_a_transfer(client, db, end):
    """Stock nobody ever gave a cost: it travels as "unknown", not as 0."""
    H, _org, loc = await shop(client)
    away = await branch(client, H, "B")
    pid = await product(client, H, loc, qty=5, cost=10)
    await db.execute(delete(StockItemBatch).where(StockItemBatch.part_id == pid))
    await db.execute(update(Part).where(Part.id == pid).values(cost_price=0, avg_cost=0))
    await db.commit()
    t = (await client.post("/api/transfers", headers=H, json={
        "from_location_id": loc, "to_location_id": away, "lines": [{"part_id": pid, "qty": 2}]})).json()["id"]
    for step in ("ready", *(("canceled",) if end == "canceled" else ("in_transit", "received", "completed"))):
        if step == "completed" and end == "cost known later":
            await db.execute(update(Part).where(Part.id == pid).values(cost_price=7))
            await db.commit()
        r = await client.patch(f"/api/transfers/{t}/status", headers=H, json={"status": step})
        assert r.status_code == 200, r.text
    assert (await db.execute(select(StockMovement.unit_cost).where(
        StockMovement.part_id == pid, StockMovement.movement_type == "transfer_out"))).scalars().all() == [None]
    assert (await _worth(db, pid))[0] == ([(2.0, 7.0)] if end == "cost known later" else [])
