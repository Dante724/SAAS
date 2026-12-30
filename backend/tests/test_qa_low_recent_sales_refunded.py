"""QA low #4: a refunded sale still read "Paid" in the till's Recent sales with no refunded mark.
The sales list now says how much of each sale went back to the customer."""
import pytest

from backend.tests.test_b5_pos_quote import _product, _till


async def _sale(client, tenant, till, pid, qty=2):
    s = (await client.post("/api/sales", json={"account_id": till, "lines": [
        {"kind": "product", "ref_id": pid, "description": "Charger", "qty": qty, "unit_price": 100}]},
        headers=tenant)).json()
    line_id = (await client.get(f"/api/sales/{s['id']}", headers=tenant)).json()["lines"][0]["id"]
    return s["id"], line_id


def _row(rows, sid):
    return next(r for r in rows if r["id"] == sid)


@pytest.mark.asyncio
async def test_sales_list_says_what_was_refunded(client, tenant, db):
    till = await _till(client, tenant)
    pid, _ = await _product(client, tenant, db, qty=10, price=100)
    full, full_line = await _sale(client, tenant, till, pid)
    part, part_line = await _sale(client, tenant, till, pid)
    kept, _ = await _sale(client, tenant, till, pid)
    r = await client.post(f"/api/sales/{full}/returns",
                          json={"account_id": till, "lines": [{"line_id": full_line, "qty": 2}]}, headers=tenant)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/sales/{part}/returns",
                          json={"account_id": till, "lines": [{"line_id": part_line, "qty": 1}]}, headers=tenant)
    assert r.status_code == 201, r.text
    rows = (await client.get("/api/sales", headers=tenant)).json()["items"]
    assert _row(rows, full)["refunded"] == pytest.approx(200)
    assert _row(rows, part)["refunded"] == pytest.approx(100)
    assert _row(rows, kept)["refunded"] == 0
