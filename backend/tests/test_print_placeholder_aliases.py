"""QA Dec 2026: the demo "Work order receipt" printed "{Items Table}" and "{Technician}" as raw
text, and the template editor offered "{Items Table}" as a chip. Both short names now print
the same as "{All Items Table}" and "{Technician Name}"."""
import pathlib

import pytest


async def _order(client, tenant):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "Asha Rao"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc},
                             headers=tenant)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", json={
        "line_type": "labour", "kind": "service", "description": "Screen fit", "unit_price": 10,
        "qty": 1}, headers=tenant)
    return oid


@pytest.mark.asyncio
async def test_short_table_and_technician_names_print(client, tenant):
    oid = await _order(client, tenant)
    body = "<p>{Items Table}</p><p><b>Technician:</b> {Technician}</p>"
    r = await client.post("/api/documents/preview", json={"body_html": body, "order_id": oid,
                                                          "doc_type": "work_order"}, headers=tenant)
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    assert "{Items Table}" not in html and "{Technician}" not in html
    assert "<table" in html and "Screen fit" in html


def test_demo_receipt_says_customer_and_uses_known_names():
    seed = (pathlib.Path(__file__).resolve().parents[2] / "scripts" / "seed.py").read_text()
    assert "<b>Client:</b>" not in seed
    assert "{Items Table}" not in seed and "{Technician}" not in seed
