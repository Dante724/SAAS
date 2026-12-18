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


async def test_preview_shows_a_price_level_above_list(client, tenant):
    # a customer on a price level above list pays more: the preview's total is that, not the list sum
    pt = (await client.post("/api/pricing/types", json={"name": "Premium", "markup_pct": 200}, headers=tenant)).json()
    prod = (await client.post("/api/catalog/products", json={"name": "Cable", "cost_price": 100, "sell_price": 150},
                              headers=tenant)).json()
    c = await _neha(client, tenant, disc_materials_mode="price_type", disc_materials_price_type_id=pt["id"])
    p = (await client.post("/api/orders/price-preview", json={"client_id": c["id"], "lines": [
        {"description": "Cable", "kind": "product", "ref_id": prod["id"], "qty": 1, "unit_price": 150}]},
        headers=tenant)).json()
    assert p["subtotal"] == 150 and p["total"] == 300 and p["discount"] == -150


async def test_preview_reads_the_customer_once(client, tenant, db):
    from sqlalchemy import event
    c = await _neha(client, tenant, disc_materials_mode="percent", disc_materials_value=10)
    seen = []

    def hit(_conn, _cur, stmt, *_a, **_k):
        if "FROM clients" in stmt:
            seen.append(stmt)
    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", hit)
    try:
        r = await client.post("/api/orders/price-preview", json={"client_id": c["id"], "lines": LINES * 10}, headers=tenant)
    finally:
        event.remove(engine, "before_cursor_execute", hit)
    assert r.status_code == 200, r.text
    assert len(seen) == 1, seen


async def test_preview_caps_the_lines(client, tenant):
    one = {"description": "x", "kind": "service", "qty": 1, "unit_price": 1}
    ok = await client.post("/api/orders/price-preview", json={"client_id": None, "lines": [one] * 200}, headers=tenant)
    assert ok.status_code == 200, ok.text
    too = await client.post("/api/orders/price-preview", json={"client_id": None, "lines": [one] * 201}, headers=tenant)
    assert too.status_code == 422


async def test_preview_open_to_estimates_only_role(client, tenant):
    import uuid
    roles = (await client.get("/api/settings/rbac/roles", headers=tenant)).json()["items"]
    r = await client.post("/api/settings/rbac/roles", json={"name": f"Quoter {uuid.uuid4().hex[:4]}",
                          "permissions": {"can_create_estimates": True, "can_create_tickets": False}}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    role_id = r.json()["id"]
    email = f"q-{uuid.uuid4().hex[:6]}@test.dev"
    e = await client.post("/api/staff/employees", json={"name": "Quinn", "email": email, "password": "pw-emp-12345",
                                                        "role_id": role_id}, headers=tenant)
    assert e.status_code == 201, e.text
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-emp-12345"})).json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    neha = await _neha(client, tenant, disc_materials_mode="percent", disc_materials_value=10)
    ok = await client.post("/api/orders/price-preview", json={"client_id": neha["id"], "lines": LINES}, headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json()["total"] == 2020
    assert roles is not None
