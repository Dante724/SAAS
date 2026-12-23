"""QA 21 Dec 2026 (M6): a fully refunded sale printed "Paid · Thank you!". The receipt now says what
went back, in the words the till's Recent sales uses."""
import pytest


async def _sale(client, h):
    r = await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"}, headers=h)
    till = r.json()["id"]
    s = (await client.post("/api/sales", json={"account_id": till, "lines": [
        {"kind": "service", "description": "A", "qty": 1, "unit_price": 300},
        {"kind": "service", "description": "B", "qty": 1, "unit_price": 200}]}, headers=h)).json()
    lines = (await client.get(f"/api/sales/{s['id']}", headers=h)).json()["lines"]
    return s["id"], till, {ln["description"]: ln["id"] for ln in lines}


async def _return(client, h, sid, till, line_id):
    r = await client.post(f"/api/sales/{sid}/returns", json={"lines": [{"line_id": line_id, "qty": 1}],
                                                            "account_id": till}, headers=h)
    assert r.status_code == 201, r.text


async def _printed(client, h, sid):
    r = await client.get(f"/api/documents/render-sale/{sid}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["html"]


@pytest.mark.asyncio
async def test_receipt_says_paid_partly_refunded_then_refunded(client, tenant):
    sid, till, ln = await _sale(client, tenant)
    html = await _printed(client, tenant, sid)
    assert "Paid &middot; Thank you!" in html or "Paid · Thank you!" in html

    await _return(client, tenant, sid, till, ln["B"])
    html = await _printed(client, tenant, sid)
    assert "Partly refunded" in html and "200.00" in html
    assert (await client.get(f"/api/sales/{sid}/receipt", headers=tenant)).json()["refunded"] == 200

    await _return(client, tenant, sid, till, ln["A"])
    html = await _printed(client, tenant, sid)
    assert "Refunded" in html and "500.00" in html
    assert "Partly" not in html
    assert ">Paid" not in html and "Paid &middot;" not in html
    assert (await client.get(f"/api/sales/{sid}/receipt", headers=tenant)).json()["refunded"] == 500
