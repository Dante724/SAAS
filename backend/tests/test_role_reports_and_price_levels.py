"""Per-report rights and price-level access on a role (Orderry: one tick per report on the role's
Reports tab, and "Access to prices" with one tick per price level).

- report_keys: null = every report (every role today). A list = only those reports: the catalog
  lists only them and running or exporting another one is refused. The owner always has them all.
- price_type_ids: null = every price level. A list = only those: the price level list shows only
  them, they're the only ones that can be set as a customer's personal level, and a customer's
  personal level the role can't use isn't applied to a line (the line keeps the standard price).
"""
import uuid

import pytest


async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "R Co", "name": "Owner", "email": f"rp-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _role(client, H, **fields):
    r = await client.post("/api/settings/rbac/roles", json={
        "name": f"Role {uuid.uuid4().hex[:6]}", "template": "Full access", **fields}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


async def _login_as(client, H, role_id):
    email = f"st-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Staff", "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def _keys(catalog: dict) -> set:
    return {r["key"] for t in catalog["tabs"] for r in t["reports"]}


# ── reports ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_default_role_sees_and_runs_every_report(client):
    H = await _register(client)
    role = await _role(client, H)
    assert role["report_keys"] is None                       # null = all reports
    S = await _login_as(client, H, role["id"])
    owner_keys = _keys((await client.get("/api/reports/catalog", headers=H)).json())
    staff_keys = _keys((await client.get("/api/reports/catalog", headers=S)).json())
    assert staff_keys == owner_keys and "wo_created" in staff_keys
    assert (await client.get("/api/reports/run/wo_created", headers=S)).status_code == 200


@pytest.mark.asyncio
async def test_restricted_role_catalog_run_and_export(client):
    H = await _register(client)
    role = await _role(client, H, report_keys=["wo_created", "stock_levels"])
    assert sorted(role["report_keys"]) == ["stock_levels", "wo_created"]
    S = await _login_as(client, H, role["id"])
    assert _keys((await client.get("/api/reports/catalog", headers=S)).json()) == {"wo_created", "stock_levels"}
    assert (await client.get("/api/reports/run/wo_created", headers=S)).status_code == 200
    for path in ("/api/reports/run/wo_closed", "/api/reports/export/wo_closed", "/api/reports/export-csv/wo_closed"):
        r = await client.get(path, headers=S)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["detail"] == "You don't have access to this report."
    assert (await client.get("/api/reports/export-csv/wo_created", headers=S)).status_code == 200
    # the owner is never limited, and the activity log (not in the list) still opens
    assert "wo_closed" in _keys((await client.get("/api/reports/catalog", headers=H)).json())
    assert (await client.get("/api/reports/run/wo_closed", headers=H)).status_code == 200
    assert (await client.get("/api/reports/run/activity_log", headers=S)).status_code == 200


@pytest.mark.asyncio
async def test_role_api_validates_report_keys(client):
    H = await _register(client)
    bad = await client.post("/api/settings/rbac/roles", json={"name": "X", "report_keys": ["nope"]}, headers=H)
    assert bad.status_code == 422 and "nope" in bad.text
    none = await client.post("/api/settings/rbac/roles", json={"name": "Y", "report_keys": []}, headers=H)
    assert none.status_code == 422
    role = await _role(client, H, report_keys=["wo_created"])
    # leaving it out keeps it; sending null widens back to all
    kept = await client.put(f"/api/settings/rbac/roles/{role['id']}", json={"name": role["name"]}, headers=H)
    assert kept.json()["report_keys"] == ["wo_created"]
    allr = await client.put(f"/api/settings/rbac/roles/{role['id']}", json={"name": role["name"], "report_keys": None},
                            headers=H)
    assert allr.status_code == 200 and allr.json()["report_keys"] is None


@pytest.mark.asyncio
async def test_editor_cannot_hand_out_reports_they_lack(client):
    H = await _register(client)
    editor = await _role(client, H, report_keys=["wo_created"], permissions={"can_manage_roles": True})
    E = await _login_as(client, H, editor["id"])
    wider = await client.post("/api/settings/rbac/roles", json={"name": "Wide", "report_keys": None}, headers=E)
    assert wider.status_code == 403
    ok = await client.post("/api/settings/rbac/roles", json={"name": "Narrow", "report_keys": ["wo_created"]}, headers=E)
    assert ok.status_code == 201, ok.text


# ── price levels ────────────────────────────────────────────────────────────────────────────────

async def _price_types(client, H):
    a = (await client.post("/api/pricing/types", json={"name": "Retail", "markup_pct": 100}, headers=H)).json()
    b = (await client.post("/api/pricing/types", json={"name": "Wholesale", "markup_pct": 20}, headers=H)).json()
    return a, b


@pytest.mark.asyncio
async def test_price_type_list_default_and_restricted(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    everyone = await _role(client, H)
    assert everyone["price_type_ids"] is None
    S_all = await _login_as(client, H, everyone["id"])
    ids_all = {p["id"] for p in (await client.get("/api/pricing/types", headers=S_all)).json()["items"]}
    assert {retail["id"], wholesale["id"]} <= ids_all

    limited = await _role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, limited["id"])
    ids = {p["id"] for p in (await client.get("/api/pricing/types", headers=S)).json()["items"]}
    assert ids == {retail["id"]}
    # the owner still sees every level
    owner_ids = {p["id"] for p in (await client.get("/api/pricing/types", headers=H)).json()["items"]}
    assert {retail["id"], wholesale["id"]} <= owner_ids
    # a product's per-level prices leave the hidden level out
    prod = (await client.post("/api/catalog/products", json={"name": "Bolt", "cost_price": 50, "sell_price": 99},
                              headers=H)).json()
    prices = (await client.get(f"/api/pricing/parts/{prod['id']}/prices", headers=S)).json()["prices"]
    assert {p["price_type_id"] for p in prices} == {retail["id"]}
    assert (await client.get(f"/api/pricing/types/{wholesale['id']}/items", headers=S)).status_code == 404


@pytest.mark.asyncio
async def test_role_api_validates_price_type_ids(client):
    H = await _register(client)
    retail, _ = await _price_types(client, H)
    bad = await client.post("/api/settings/rbac/roles", json={"name": "X", "price_type_ids": ["nope"]}, headers=H)
    assert bad.status_code == 422
    other = await _register(client)
    theirs = (await client.post("/api/pricing/types", json={"name": "Theirs", "markup_pct": 5}, headers=other)).json()
    cross = await client.post("/api/settings/rbac/roles", json={"name": "Y", "price_type_ids": [theirs["id"]]}, headers=H)
    assert cross.status_code == 422
    assert (await client.post("/api/settings/rbac/roles", json={"name": "Z", "price_type_ids": []},
                              headers=H)).status_code == 422
    ok = await _role(client, H, price_type_ids=[retail["id"]])
    assert ok["price_type_ids"] == [retail["id"]]


@pytest.mark.asyncio
async def test_cannot_give_customer_a_price_level_the_role_cant_use(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    role = await _role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    r = await client.post("/api/clients", json={"name": "Buyer", "disc_materials_mode": "price_type",
                                                "disc_materials_price_type_id": wholesale["id"]}, headers=S)
    assert r.status_code == 403 and "price level" in r.json()["detail"]
    ok = await client.post("/api/clients", json={"name": "Buyer", "disc_materials_mode": "price_type",
                                                 "disc_materials_price_type_id": retail["id"]}, headers=S)
    assert ok.status_code == 201, ok.text
    p = await client.patch(f"/api/clients/{ok.json()['id']}", json={"disc_services_price_type_id": wholesale["id"],
                                                                     "disc_services_mode": "price_type"}, headers=S)
    assert p.status_code == 403


@pytest.mark.asyncio
async def test_customer_level_the_role_cant_use_is_not_applied(client):
    """A customer's personal price level the role can't use leaves the line at the price typed
    (the standard price), never the hidden level's price."""
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    prod = (await client.post("/api/catalog/products", json={"name": "Bolt", "cost_price": 50, "sell_price": 99},
                              headers=H)).json()
    cl = (await client.post("/api/clients", json={"name": "Trade", "disc_materials_mode": "price_type",
                                                   "disc_materials_price_type_id": wholesale["id"]}, headers=H)).json()
    loc = (await client.get("/api/staff/locations", headers=H)).json()
    loc_id = loc[0]["id"] if isinstance(loc, list) else loc["items"][0]["id"]

    async def line_price(headers):
        o = (await client.post("/api/orders", json={"location_id": loc_id, "client_id": cl["id"], "complaint": "x"},
                               headers=headers)).json()
        r = await client.post(f"/api/orders/{o['id']}/lines", json={
            "line_type": "part", "kind": "product", "ref_id": prod["id"], "description": "Bolt",
            "unit_price": 99, "qty": 1}, headers=headers)
        assert r.status_code == 201, r.text
        return round((await client.get(f"/api/orders/{o['id']}", headers=H)).json()["lines"][0]["unit_price"])

    assert await line_price(H) == 60                                  # owner: wholesale applies (50 + 20%)
    limited = await _role(client, H, price_type_ids=[retail["id"]])
    assert await line_price(await _login_as(client, H, limited["id"])) == 99
    everyone = await _role(client, H)
    assert await line_price(await _login_as(client, H, everyone["id"])) == 60


# ── migration ───────────────────────────────────────────────────────────────────────────────────

def test_rp01_migration_adds_nullable_columns(tmp_path):
    """Existing roles come out with both lists null (= everything, today's access)."""
    import sqlite3

    from backend.tests.test_tk01_migration import _alembic
    from backend.tests.test_tk02_migration import _insert
    path = tmp_path / "rp01.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "ph01")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "org", "name": "Shop"})
    _insert(con, "roles", {"id": "r1", "org_id": "org", "name": "Desk"})
    con.commit()
    con.close()

    _alembic(url, "upgrade", "rp01")
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info('roles')")}
    assert {"report_keys", "price_type_ids"} <= cols
    assert con.execute("SELECT report_keys, price_type_ids FROM roles WHERE id='r1'").fetchone() == (None, None)
    con.close()

    _alembic(url, "downgrade", "ph01")
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info('roles')")}
    assert not ({"report_keys", "price_type_ids"} & cols)
    con.close()
