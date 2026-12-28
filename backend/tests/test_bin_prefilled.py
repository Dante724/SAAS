"""Bins the screen filled in by itself (`auto`): used while they have the stock, and never a reason to
refuse. Someone else empties the bin first and the line still goes through, from where the stock is."""
import pytest

from backend.tests.test_bin_picks import _sale, _stocked
from backend.tests.test_bin_stock_integrity import _in_step, _till
from backend.tests.test_inventory_bins_passport_stocktake import (
    _add_product_line,
    _bin,
    _loc,
    _order,
    _receive,
    _register,
)

pytestmark = pytest.mark.asyncio
FLOWS = ("till", "job", "new_job", "write_off", "supplier_return", "adjust", "transfer")


async def _take(client, H, loc, pid, qty, flow, bins):
    """One line of `flow` taking `qty` with these bins; returns the last response."""
    line = {"part_id": pid, "qty": qty, "bins": bins}
    if flow == "till":
        return await _sale(client, H, pid, qty, await _till(client, H), bins=bins)
    if flow == "job":
        return await _add_product_line(client, H, await _order(client, H, loc), pid, qty=qty, bins=bins)
    if flow == "new_job":
        c = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()
        return await client.post("/api/orders", headers=H, json={"client_id": c["id"], "location_id": loc, "lines": [
            {"description": "x", "kind": "product", "line_type": "part", "ref_id": pid, "qty": qty, "unit_price": 1, "bins": bins}]})
    if flow == "write_off":
        return await client.post("/api/stock-docs/write-offs", headers=H, json={"location_id": loc, "reason": "x", "lines": [line]})
    if flow == "supplier_return":
        return await client.post("/api/stock-docs/returns", headers=H, json={"location_id": loc, "lines": [line]})
    return await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={
        "location_id": loc, "qty": qty, "movement_type": "writeoff", "bins": bins})


async def _packed(client, H, loc, pid, qty, bins, between=None):
    far = (await client.post("/api/staff/locations", json={"name": "Far"}, headers=H)).json()["id"]
    r = await client.post("/api/transfers", headers=H, json={"from_location_id": loc, "to_location_id": far,
                                                             "lines": [{"part_id": pid, "qty": qty, "bins": bins}]})
    assert r.status_code == 201, r.text
    if between:
        await between()
    return r.json()["id"], await client.patch(f"/api/transfers/{r.json()['id']}/status", json={"status": "ready"}, headers=H)


@pytest.mark.parametrize("flow", FLOWS)
async def test_the_prefilled_bin_is_used_while_it_has_the_stock(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)          # 3 in A1, 4 in B1: the server alone would take B1
    bins = [{"bin_id": a, "qty": 2, "auto": True}]
    r = (await _packed(client, H, loc, pid, 2, bins))[1] if flow == "transfer" else await _take(client, H, loc, pid, 2, flow, bins)
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"A1": 1, "B1": 4})


@pytest.mark.parametrize("flow", FLOWS)
async def test_prefilled_bin_emptied_by_someone_else_still_goes_through(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)

    async def others(n=2):
        r = await _take(client, H, loc, pid, n, "write_off", [{"bin_id": a, "qty": n}])
        assert r.status_code == 201, r.text
    bins = [{"bin_id": a, "qty": 2, "auto": True}]
    if flow == "transfer":
        tid, r = await _packed(client, H, loc, pid, 2, bins, others)
        line = (await client.get(f"/api/transfers/{tid}", headers=H)).json()["lines"][0]
        assert {x["bin"]: x["qty"] for x in line["bins"]} == {"A1": 1, "B1": 1}     # what really left
    else:
        await others()
        r = await _take(client, H, loc, pid, 2, flow, bins)
    assert r.status_code < 300, r.text
    await _in_step(client, db, H, pid, {"B1": 3})       # the one left in A1, the rest from B1


@pytest.mark.parametrize("flow", FLOWS)
async def test_a_chosen_bin_stays_strict(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    bins = [{"bin_id": a, "qty": 4}]
    r = (await _packed(client, H, loc, pid, 4, bins))[1] if flow == "transfer" else await _take(client, H, loc, pid, 4, flow, bins)
    assert r.status_code == 409 and "A1" in r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def test_one_chosen_bin_makes_the_whole_line_chosen(client, db):
    H, loc, a, b, pid = await _stocked(client)
    r = await _take(client, H, loc, pid, 5, "till", [{"bin_id": a, "qty": 4}, {"bin_id": b, "qty": 1, "auto": True}])
    assert r.status_code == 409


@pytest.mark.parametrize("flow", ("till", "write_off", "supplier_return", "adjust"))
async def test_not_enough_anywhere_is_still_refused(client, db, flow):
    H, loc, a, b, pid = await _stocked(client)
    r = await _take(client, H, loc, pid, 8, flow, [{"bin_id": b, "qty": 4, "auto": True}, {"bin_id": a, "qty": 3, "auto": True}])
    assert r.status_code == 409, r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 4})


async def test_two_prefilled_lines_of_one_product_in_one_sale(client, db):
    H, loc, a, b, pid = await _stocked(client)
    one = {"kind": "product", "ref_id": pid, "description": "x", "qty": 2, "unit_price": 10, "bins": [{"bin_id": a, "qty": 2, "auto": True}]}
    r = await client.post("/api/sales", headers=H, json={"account_id": await _till(client, H), "lines": [one, one]})
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"B1": 3})


async def test_another_shops_bin_is_never_used(client, db):
    H, loc, a, b, pid = await _stocked(client)
    H2 = await _register(client, "Other")
    theirs = (await _bin(client, H2, await _loc(client, H2), "A1"))["id"]
    r = await _take(client, H, loc, pid, 1, "till", [{"bin_id": theirs, "qty": 1, "auto": True}])
    assert r.status_code == 201, r.text
    await _in_step(client, db, H, pid, {"A1": 3, "B1": 3})


async def test_the_stock_answer_gives_the_order_bins_are_taken_in(client):
    H, loc, a, b, pid = await _stocked(client)
    await _receive(client, H, loc, pid, 1)
    items = (await client.get(f"/api/inventory/parts/{pid}/stock", headers=H)).json()["items"]
    assert [i["bin"] for i in sorted(items, key=lambda i: i["take_order"])] == [None, "B1", "A1"]
