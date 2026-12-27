"""Editing a recommendation: leaving qty or unit_price out keeps it; sending null is refused (422)
instead of storing an empty amount the customer would be quoted."""
import pytest

from backend.tests.test_build144bd_recommendations import _add_rec, _order, _tenant


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["qty", "unit_price"])
async def test_null_qty_or_price_is_refused(client, field):
    H = await _tenant(client)
    oid = (await _order(client, H))["id"]
    rec = await _add_rec(client, H, oid, price=80)
    rid = rec["id"]
    r = await client.patch(f"/api/orders/{oid}/recommendations/{rid}", json={field: None}, headers=H)
    assert r.status_code == 422, r.text
    got = next(x for x in (await client.get(f"/api/orders/{oid}/recommendations", headers=H)).json()["items"]
               if x["id"] == rid)
    assert (got["qty"], got["unit_price"]) == (1, 80)


@pytest.mark.asyncio
async def test_leaving_them_out_keeps_them_and_values_still_save(client):
    H = await _tenant(client)
    oid = (await _order(client, H))["id"]
    rid = (await _add_rec(client, H, oid, price=80))["id"]
    r = await client.patch(f"/api/orders/{oid}/recommendations/{rid}", json={"title": "Rotors"}, headers=H)
    assert r.status_code == 200, r.text
    assert (r.json()["title"], r.json()["qty"], r.json()["unit_price"]) == ("Rotors", 1, 80)
    r = await client.patch(f"/api/orders/{oid}/recommendations/{rid}", json={"qty": 2, "unit_price": 95.5},
                           headers=H)
    assert r.status_code == 200, r.text
    assert (r.json()["qty"], r.json()["unit_price"]) == (2, 95.5)
