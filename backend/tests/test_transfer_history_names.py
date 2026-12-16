"""A transfer's history names the person who drafted, sent or canceled it, not "System"."""
import pytest

from backend.tests.test_qa_w3_d_stock import _two_shops
from backend.tests.test_stocktake_postings_print import _part, _stock


@pytest.mark.asyncio
async def test_transfer_history_names_who_did_it(client, tenant):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    name = me.get("name") or (me.get("employee") or {}).get("name")
    assert name
    a, b = await _two_shops(client, tenant)
    p = await _part(client, tenant, sku="TH-1", barcode="TH-1")
    await _stock(client, tenant, p["id"], 5)
    t = (await client.post("/api/transfers", headers=tenant, json={
        "from_location_id": a, "to_location_id": b, "lines": [{"part_id": p["id"], "qty": 1}]})).json()
    r = await client.patch(f"/api/transfers/{t['id']}/status", json={"status": "ready"}, headers=tenant)
    assert r.status_code == 200, r.text
    events = (await client.get(f"/api/transfers/{t['id']}", headers=tenant)).json()["events"]
    assert len(events) >= 2
    assert all(e["author"] == name for e in events), events
