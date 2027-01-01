"""Several items per job: the same part added for two items stays two lines, one for each."""
import pytest

from backend.tests.test_multi_asset_jobs import _job, _on, _shop


async def _part(client, h):
    r = await client.post("/api/inventory/parts", json={"name": "Battery", "sku": "BAT-1", "sell_price": 20, "cost_price": 8}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _add(client, h, oid, part, item, qty=1):
    body = {"line_type": "part", "kind": "product", "ref_id": part, "description": "Battery", "qty": qty, "unit_price": 20}
    if item is not None:
        body["order_item_id"] = item
    r = await client.post(f"/api/orders/{oid}/lines", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _lines(client, h, oid):
    detail = (await client.get(f"/api/orders/{oid}", headers=h)).json()
    return {ln["order_item_id"]: float(ln["qty"]) for ln in detail["lines"]}, float(detail["total"]), len(detail["lines"])


@pytest.mark.asyncio
async def test_each_item_keeps_its_own_parts(client):
    h = await _shop(client)
    await _on(client, h)
    oid, _, _ = await _job(client, h)
    r = await client.post(f"/api/orders/{oid}/items", json={"label": "Second drill"}, headers=h)
    one, two = (i["id"] for i in r.json()["items"])
    part = await _part(client, h)

    await _add(client, h, oid, part, one)
    assert not (await _add(client, h, oid, part, two)).get("merged")
    assert not (await _add(client, h, oid, part, None)).get("merged")      # the whole job's own
    assert await _lines(client, h, oid) == ({one: 1, two: 1, None: 1}, 60, 3)

    # added again for the same item, or again for the whole job, it still joins its line
    assert (await _add(client, h, oid, part, two, qty=2))["merged"]
    assert (await _add(client, h, oid, part, ""))["merged"]
    assert await _lines(client, h, oid) == ({one: 1, two: 3, None: 2}, 120, 3)
    items = {i["id"]: i for i in (await client.get(f"/api/orders/{oid}/items", headers=h)).json()["items"]}
    assert (items[one]["total"], items[two]["total"]) == (20, 60)


@pytest.mark.asyncio
async def test_a_job_without_items_still_joins_equal_lines(client):
    h = await _shop(client)
    oid, _, _ = await _job(client, h)
    part = await _part(client, h)
    await _add(client, h, oid, part, None)
    assert (await _add(client, h, oid, part, None))["merged"]
    assert await _lines(client, h, oid) == ({None: 2}, 40, 1)
