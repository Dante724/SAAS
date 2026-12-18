"""QA 12-18 M8 — the new-job form's total matches the saved job. POST /orders/price-preview prices
the form's lines with the customer's standing discount exactly as creating the job does, so the
form can show the discount as its own line instead of a total the saved job won't have."""
import uuid


async def _loc(client, tenant):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()
    return loc[0]["id"] if isinstance(loc, list) else loc["items"][0]["id"]


LINES = [
    {"description": "Labour", "kind": "service", "qty": 1, "unit_price": 400},
    {"description": "Battery", "kind": "product", "qty": 1, "unit_price": 1800},
]


async def _neha(client, tenant, **disc):
    return (await client.post("/api/clients", json={"name": "Neha", **disc}, headers=tenant)).json()


async def test_preview_matches_the_saved_job(client, tenant):
    neha = await _neha(client, tenant, disc_materials_mode="percent", disc_materials_value=10)
    r = await client.post("/api/orders/price-preview", json={"client_id": neha["id"], "lines": LINES}, headers=tenant)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["subtotal"] == 2200
    assert p["discount"] == 180
    assert p["total"] == 2020
    assert [ln["total"] for ln in p["lines"]] == [400, 1620]

    # the same lines saved as a job come to the same total
    o = await client.post("/api/orders", json={"location_id": await _loc(client, tenant), "client_id": neha["id"],
                                               "complaint": "battery", "lines": LINES}, headers=tenant)
    assert o.status_code == 201, o.text
    saved = (await client.get(f"/api/orders/{o.json()['id']}", headers=tenant)).json()
    assert round(sum(ln["total"] for ln in saved["lines"]), 2) == p["total"]


async def test_preview_services_discount_and_manual_discount_wins(client, tenant):
    c = await _neha(client, tenant, disc_services_mode="percent", disc_services_value=25)
    lines = [dict(LINES[0]), {**LINES[1]}, {"description": "Screen fit", "kind": "service", "qty": 1,
                                            "unit_price": 200, "discount": 5}]
    p = (await client.post("/api/orders/price-preview", json={"client_id": c["id"], "lines": lines}, headers=tenant)).json()
    # labour 25% off, the part untouched, a line with its own 5% keeps it
    assert [ln["total"] for ln in p["lines"]] == [300, 1800, 190]
    assert p["discount"] == 110 and p["total"] == 2290


async def test_preview_without_a_customer_is_the_plain_sum(client, tenant):
    p = (await client.post("/api/orders/price-preview", json={"client_id": None, "lines": LINES}, headers=tenant)).json()
    assert p == {"subtotal": 2200, "discount": 0, "total": 2200,
                 "lines": [{"subtotal": 400, "total": 400}, {"subtotal": 1800, "total": 1800}]}


async def test_preview_ignores_another_shops_customer(client, tenant):
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "O",
                                                      "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    theirs = await _neha(client, other, disc_materials_mode="percent", disc_materials_value=50)
    r = await client.post("/api/orders/price-preview", json={"client_id": theirs["id"], "lines": LINES}, headers=tenant)
    assert r.status_code == 404
