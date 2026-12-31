"""H-09 (Orderry parity) — two stock takes of the same warehouse don't cut stock twice.

Book says 25. Two counts are opened, both count 20, and both are posted. Teckli applied each
count's variance (−5) against the book as it then was: 25 → 20 → 15, so five units vanished.
Orderry's stock take sets the balance to the counted number, so the second count re-bases against
the new book and the shelf ends at 20.
"""
import pytest
from sqlalchemy import select

from backend.models import Part
from backend.services import stock_rows

pytestmark = pytest.mark.asyncio


async def _loc(client, H):
    return (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]


async def _start_and_count(client, H, loc, pid, counted):
    st = (await client.post("/api/stocktake", headers=H,
                            json={"location_id": loc, "kind": "full"})).json()
    st_id = st["id"]
    lines = (await client.get(f"/api/stocktake/{st_id}", headers=H)).json()["lines"]
    line = next(row for row in lines if row["part_id"] == pid)
    r = await client.patch(f"/api/stocktake/{st_id}/lines/{line['id']}", headers=H,
                           json={"counted_qty": counted})
    assert r.status_code == 200, r.text
    return st_id


async def test_two_counts_of_the_same_warehouse_dont_cut_stock_twice(client, tenant, db):
    loc = await _loc(client, tenant)
    pid = (await client.post("/api/inventory/parts", json={"name": "Coil", "sku": "H09"}, headers=tenant)).json()["id"]
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                      json={"location_id": loc, "qty": 25, "movement_type": "receive", "unit_cost": 1})

    # both counts opened while the book still says 25, both count 20
    a = await _start_and_count(client, tenant, loc, pid, 20)
    b = await _start_and_count(client, tenant, loc, pid, 20)

    ra = await client.post(f"/api/stocktake/{a}/post", headers=tenant)
    assert ra.status_code == 200, ra.text
    rb = await client.post(f"/api/stocktake/{b}/post", headers=tenant)
    assert rb.status_code == 200, rb.text

    db.expire_all()
    avail, _res = await stock_rows.totals(db, pid, loc)
    assert avail == 20, avail       # set to the counted number, NOT 25 − 5 − 5 = 15
