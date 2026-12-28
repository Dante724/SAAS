"""Adding, changing or deleting a bin needs access to its warehouse, like seeing it already does.

A person limited to one location's stock, with "Manage inventory", could add, rename and
delete bins at the shop's other locations.
"""
import uuid

import pytest

from backend.tests.test_batchB_access import _as_role, _register


async def _setup(client):
    H = await _register(client)
    north, south = [(await client.post("/api/staff/locations", json={"name": n}, headers=H)).json()["id"]
                    for n in ("North", "South")]
    T = await _as_role(client, H, permissions={"can_manage_inventory": True},
                       warehouse_scope="selected", warehouse_ids=[north])
    return H, T, north, south


async def _bin(client, h, loc, **extra):
    return await client.post("/api/bins", json={"location_id": loc, "name": f"B-{uuid.uuid4().hex[:6]}", **extra}, headers=h)


@pytest.mark.asyncio
async def test_bins_of_another_location_cannot_be_added_changed_or_deleted(client):
    H, T, north, south = await _setup(client)
    theirs = (await _bin(client, H, south)).json()
    assert (await _bin(client, T, south)).status_code == 403
    assert (await _bin(client, T, south, warehouse_id=theirs["warehouse_id"], is_default=True)).status_code == 403
    r = await client.put(f"/api/bins/{theirs['id']}", json={"location_id": south, "name": "Renamed"}, headers=T)
    assert r.status_code == 403, r.text
    # naming their own location in the body doesn't open the other one's bin
    r = await client.put(f"/api/bins/{theirs['id']}", json={"location_id": north, "name": "Renamed"}, headers=T)
    assert r.status_code == 403, r.text
    assert (await client.delete(f"/api/bins/{theirs['id']}", headers=T)).status_code == 403
    left = (await client.get(f"/api/bins?location_id={south}", headers=H)).json()["items"]
    assert [b["name"] for b in left] == [theirs["name"]]


@pytest.mark.asyncio
async def test_bins_of_their_own_location_still_work(client):
    H, T, north, south = await _setup(client)
    r = await _bin(client, T, north)
    assert r.status_code == 201, r.text
    bid = r.json()["id"]
    r = await client.put(f"/api/bins/{bid}", json={"location_id": north, "name": "Renamed"}, headers=T)
    assert r.status_code == 200 and r.json()["name"] == "Renamed", r.text
    assert (await client.delete(f"/api/bins/{bid}", headers=T)).status_code == 200
    assert (await _bin(client, H, south)).status_code == 201      # the owner isn't limited
