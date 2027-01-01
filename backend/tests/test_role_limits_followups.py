"""Follow-ups to per-report rights and price-level access (rp01) and the campaign right.

- Every page on Reports has its own key on a role's Reports list and is refused without it.
- Price levels a role can't use can't be reached through tiers, company defaults, locations,
  new or default levels, or a customer's discount mode.
- A limited role editor keeps what they can't see on the roles they edit.
- A right a role follows (Run marketing campaigns follows Manage company settings) can't be handed
  out by turning on the right it follows.
- Campaigns go only to the contacts the sender can see.
"""
import uuid

import pytest
from sqlalchemy import select, text

from backend.models import Employee, Role
from backend.tests.test_role_reports_and_price_levels import _login_as, _price_types, _register
from backend.tests.test_role_reports_and_price_levels import _role as _api_role

# Pinned on purpose: taking a key away (or renaming one) silently empties it from every role that
# has it. Change this list only together with a migration of roles.report_keys.
ALL_REPORT_KEYS = [
    "payroll", "wo_created", "labor_utilization", "labor_efficiency", "labor_by_job", "labor_cost",
    "wo_closed", "wo_profit", "lead_sources", "cancellations", "dropped_jobs", "lost_money_jobs",
    "profit_by_type", "technicians", "provided_services", "sold_products", "cash_flow", "total_money",
    "payments_received",
    "product_turnover", "inventory_writeoffs", "stock_levels", "stock_valuation", "assortment",
    "purchase_list", "reorder_forecast", "dead_stock", "expiration",
    # the other pages on Reports
    "summary", "total_profit", "wo_profitability", "custom_reports", "business_analytics", "marketing",
    "insights", "feedback",
]
PAGES = ALL_REPORT_KEYS[28:]

SIDE_DOORS = [
    ("GET", "/api/reports/dashboard", "summary"),
    ("GET", "/api/reports/job-profitability", "wo_profitability"),
    ("GET", "/api/reports/total-profit", "total_profit"),
    ("GET", "/api/reports/total-profit.csv", "total_profit"),
    ("GET", "/api/reports/insights/cards", "insights"),
    ("GET", "/api/reports/insights/meta", "insights"),
    ("GET", "/api/custom-reports/sources", "custom_reports"),
    ("GET", "/api/custom-reports", "custom_reports"),
    ("POST", "/api/custom-reports/run", "custom_reports"),
    ("GET", "/api/analytics/fleet", "business_analytics"),
    ("GET", "/api/analytics/business-insights", "business_analytics"),
    ("GET", "/api/marketing/report", "marketing"),
    ("GET", "/api/feedback/list", "feedback"),
]


async def _call(client, method, path, H):
    if method == "POST":
        return await client.post(path, headers=H, json={"config": {"source": "orders", "columns": ["order_number"]}})
    return await client.get(path, headers=H)


def test_report_keys_are_pinned():
    from backend.routers.reports import catalog_keys
    assert catalog_keys() == ALL_REPORT_KEYS


# ── 1. every page on Reports has its own key ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_report_pages_are_refused_without_their_key(client):
    H = await _register(client)
    role = await _api_role(client, H, report_keys=["stock_levels"])
    S = await _login_as(client, H, role["id"])
    for method, path, _key in SIDE_DOORS:
        r = await _call(client, method, path, S)
        assert r.status_code == 403, (path, r.status_code, r.text)
        assert r.json()["detail"] == "You don't have access to this report.", path
    cat = (await client.get("/api/reports/catalog", headers=S)).json()
    assert cat["pages"] == []


@pytest.mark.asyncio
async def test_report_pages_open_with_their_key(client):
    H = await _register(client)
    role = await _api_role(client, H, report_keys=PAGES)
    S = await _login_as(client, H, role["id"])
    for method, path, _key in SIDE_DOORS:
        r = await _call(client, method, path, S)
        assert r.status_code == 200, (path, r.status_code, r.text)
    cat = (await client.get("/api/reports/catalog", headers=S)).json()
    assert cat["pages"] == PAGES and cat["tabs"] == []
    # the owner and an unlimited role have every page
    assert (await client.get("/api/reports/catalog", headers=H)).json()["pages"] == PAGES


@pytest.mark.asyncio
async def test_catalog_lists_only_reports_the_role_can_run_but_offers_all_to_the_role_editor(client):
    H = await _register(client)
    role = await _api_role(client, H, permissions={"can_view_payroll": False})
    S = await _login_as(client, H, role["id"])
    cat = (await client.get("/api/reports/catalog", headers=S)).json()
    runnable = {r["key"] for t in cat["tabs"] for r in t["reports"]}
    offered = {r["key"] for t in cat["choices"] for r in t["reports"]}
    assert "payroll" not in runnable and "labor_cost" not in runnable and "wo_created" in runnable
    assert offered == set(ALL_REPORT_KEYS)
    # a limited role is offered only its own list
    lim = await _api_role(client, H, report_keys=["wo_created", "insights"])
    L = await _login_as(client, H, lim["id"])
    cat = (await client.get("/api/reports/catalog", headers=L)).json()
    assert {r["key"] for t in cat["choices"] for r in t["reports"]} == {"wo_created", "insights"}


# ── 5. price levels: tiers, defaults, locations, adding and the default level ─────────────────

@pytest.mark.asyncio
async def test_a_tier_is_deleted_only_through_its_own_price_level(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    tier = (await client.post(f"/api/pricing/types/{wholesale['id']}/tiers", json={"min_qty": 10, "markup_pct": 5},
                              headers=H)).json()
    role = await _api_role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    await client.delete(f"/api/pricing/types/{retail['id']}/tiers/{tier['id']}", headers=S)
    left = (await client.get(f"/api/pricing/types/{wholesale['id']}/tiers", headers=H)).json()["items"]
    assert [t["id"] for t in left] == [tier["id"]]


@pytest.mark.asyncio
async def test_company_defaults_only_take_levels_the_caller_can_use(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    other = await _register(client)
    theirs = (await client.post("/api/pricing/types", json={"name": "T", "markup_pct": 5}, headers=other)).json()
    assert (await client.put("/api/pricing/defaults", json={"price_type_sales_id": theirs["id"]},
                             headers=H)).status_code == 422
    assert (await client.put("/api/pricing/defaults", json={"price_type_tickets_id": wholesale["id"]},
                             headers=H)).status_code == 200
    role = await _api_role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    r = await client.put("/api/pricing/defaults", json={"price_type_sales_id": wholesale["id"]}, headers=S)
    assert r.status_code == 403
    # the hidden level reads as empty, and saving the screen (empty) keeps it
    got = (await client.get("/api/pricing/defaults", headers=S)).json()
    assert got["price_type_tickets_id"] is None
    ok = await client.put("/api/pricing/defaults", json={**got, "price_type_sales_id": retail["id"]}, headers=S)
    assert ok.status_code == 200, ok.text
    owner = (await client.get("/api/pricing/defaults", headers=H)).json()
    assert owner["price_type_tickets_id"] == wholesale["id"] and owner["price_type_sales_id"] == retail["id"]
    # replacing the hidden one is refused
    assert (await client.put("/api/pricing/defaults", json={"price_type_tickets_id": retail["id"]},
                             headers=S)).status_code == 403


@pytest.mark.asyncio
async def test_location_price_level_must_be_usable(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    role = await _api_role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    loc = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]
    r = await client.put(f"/api/staff/locations/{loc['id']}", json={"name": loc["name"], "price_type_id": wholesale["id"]},
                         headers=S)
    assert r.status_code == 403
    r = await client.put(f"/api/staff/locations/{loc['id']}", json={"name": loc["name"], "price_type_id": retail["id"]},
                         headers=S)
    assert r.status_code == 200, r.text
    r = await client.post("/api/staff/locations", json={"name": "Two", "price_type_id": wholesale["id"]}, headers=S)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_a_limited_role_cant_add_levels_or_change_the_default(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    role = await _api_role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    r = await client.post("/api/pricing/types", json={"name": "New", "markup_pct": 1}, headers=S)
    assert r.status_code == 403 and r.json()["detail"] == "Only someone who can use every price level can add new ones."
    r = await client.put(f"/api/pricing/types/{retail['id']}", json={"name": "Retail", "markup_pct": 100,
                                                                     "is_default": True}, headers=S)
    assert r.status_code == 403
    # editing the level otherwise still works, and leaving "default" out keeps it as it is
    assert (await client.put(f"/api/pricing/types/{retail['id']}", json={"name": "Retail", "markup_pct": 100,
                                                                         "is_default": True}, headers=H)).status_code == 200
    r = await client.put(f"/api/pricing/types/{retail['id']}", json={"name": "Retail+", "markup_pct": 90}, headers=S)
    assert r.status_code == 200, r.text
    assert r.json()["is_default"] is True


# ── 7. a customer's discount mode switched onto a hidden saved level ──────────────────────────

@pytest.mark.asyncio
async def test_switching_discount_mode_onto_a_hidden_saved_level_is_refused(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    cl = (await client.post("/api/clients", json={"name": "Trade", "disc_materials_mode": "percent",
                                                   "disc_materials_value": 5,
                                                   "disc_materials_price_type_id": wholesale["id"]}, headers=H)).json()
    role = await _api_role(client, H, price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    r = await client.patch(f"/api/clients/{cl['id']}", json={"disc_materials_mode": "price_type"}, headers=S)
    assert r.status_code == 403, r.text


# ── 9. a role row that's gone gives nothing ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_missing_role_row_fails_closed(client, db):
    from backend.services.role_limits import allowed_price_type_ids, allowed_report_keys
    H = await _register(client)
    await _price_types(client, H)
    me = (await client.get("/api/auth/me", headers=H)).json()
    # never saved: a person whose role_id points at a role row that isn't there
    emp = Employee(id=str(uuid.uuid4()), org_id=me["org_id"], name="Ghost", role_id=str(uuid.uuid4()), active=True)
    assert await allowed_price_type_ids(db, emp) == set()
    assert await allowed_report_keys(db, emp) == set()


# ── 10. stale entries on a saved role ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_stale_saved_entries_are_dropped_and_new_unknown_ones_refused(client, db):
    H = await _register(client)
    retail, _ = await _price_types(client, H)
    role = await _api_role(client, H, report_keys=["wo_created"], price_type_ids=[retail["id"]])
    gone_pt = str(uuid.uuid4())
    row = (await db.execute(select(Role).where(Role.id == role["id"]))).scalar_one()
    row.report_keys = ["wo_created", "an_old_report"]
    row.price_type_ids = [retail["id"], gone_pt]
    await db.commit()
    listed = [r for r in (await client.get("/api/settings/rbac/roles", headers=H)).json()["items"]
              if r["id"] == role["id"]][0]
    assert listed["report_keys"] == ["wo_created"] and listed["price_type_ids"] == [retail["id"]]
    # the role editor sends the list back as the server gave it, or with the old entries: both save
    ok = await client.put(f"/api/settings/rbac/roles/{role['id']}", headers=H, json={
        "name": role["name"], "report_keys": ["wo_created", "an_old_report"], "price_type_ids": [retail["id"], gone_pt]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["report_keys"] == ["wo_created"] and ok.json()["price_type_ids"] == [retail["id"]]
    bad = await client.put(f"/api/settings/rbac/roles/{role['id']}", headers=H, json={
        "name": role["name"], "report_keys": ["wo_created", "brand_new_typo"]})
    assert bad.status_code == 422 and "brand_new_typo" in bad.text


# ── 15. a limited editor keeps what they can't see ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_limited_editor_keeps_entries_they_cant_see(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    editor = await _api_role(client, H, report_keys=["wo_created", "stock_levels"], price_type_ids=[retail["id"]],
                             permissions={"can_manage_roles": True})
    E = await _login_as(client, H, editor["id"])
    target = await _api_role(client, H, report_keys=["wo_created", "wo_closed"], price_type_ids=[wholesale["id"]])
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={
        "name": target["name"], "report_keys": ["stock_levels"], "price_type_ids": [retail["id"]]})
    assert r.status_code == 200, r.text
    assert set(r.json()["report_keys"]) == {"stock_levels", "wo_closed"}
    assert set(r.json()["price_type_ids"]) == {retail["id"], wholesale["id"]}
    # only their own ticks left, nothing of theirs ticked: the hidden ones keep the role valid
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={
        "name": target["name"], "report_keys": [], "price_type_ids": []})
    assert r.status_code == 200, r.text
    assert r.json()["report_keys"] == ["wo_closed"] and r.json()["price_type_ids"] == [wholesale["id"]]
    # still can't add what they don't have
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={
        "name": target["name"], "report_keys": ["payroll"]})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_limited_editor_on_a_role_with_all_reports(client):
    H = await _register(client)
    retail, wholesale = await _price_types(client, H)
    editor = await _api_role(client, H, report_keys=["wo_created", "stock_levels"], price_type_ids=[retail["id"]],
                             permissions={"can_manage_roles": True})
    E = await _login_as(client, H, editor["id"])
    target = await _api_role(client, H)
    # every one of theirs left ticked: the role keeps all of them
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={
        "name": target["name"], "report_keys": ["wo_created", "stock_levels"], "price_type_ids": [retail["id"]]})
    assert r.status_code == 200, r.text
    assert r.json()["report_keys"] is None and r.json()["price_type_ids"] is None
    # leaving the field out keeps "all" too
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={"name": target["name"]})
    assert r.status_code == 200 and r.json()["report_keys"] is None
    # unticking one of theirs takes away only that one
    r = await client.put(f"/api/settings/rbac/roles/{target['id']}", headers=E, json={
        "name": target["name"], "report_keys": ["wo_created"], "price_type_ids": []})
    assert r.status_code == 200, r.text
    assert set(r.json()["report_keys"]) == set(ALL_REPORT_KEYS) - {"stock_levels"}
    assert r.json()["price_type_ids"] == [wholesale["id"]]


# ── 8. a followed right isn't handed out by turning on what it follows ────────────────────────

@pytest.mark.asyncio
async def test_turning_on_settings_doesnt_hand_out_campaigns_the_editor_lacks(client, tenant, db):
    from backend.services.permissions import role_allows
    from backend.tests.test_sec_e_scope import _person
    from backend.tests.test_sec_e_scope import _role as _db_role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    editor = await _db_role(db, org, "Ed", perms_explicit=True, permissions={
        "can_manage_roles": True, "can_manage_settings": True, "can_manage_campaigns": False})
    _, E, _ = await _person(client, db, org, loc, editor, "Eddie")
    target = await _db_role(db, org, "Desk", perms_explicit=True, permissions={})
    r = await client.put(f"/api/settings/rbac/roles/{target}", headers=E, json={
        "name": "Desk", "permissions": {"can_manage_settings": True}})
    assert r.status_code == 200, r.text
    assert r.json()["permissions"].get("can_manage_campaigns") is False
    row = (await db.execute(select(Role).where(Role.id == target).execution_options(populate_existing=True))).scalar_one()
    assert role_allows(row, "can_manage_settings") and not role_allows(row, "can_manage_campaigns")


@pytest.mark.asyncio
async def test_rbac_catalog_reports_what_rights_follow(client):
    H = await _register(client)
    cat = (await client.get("/api/settings/rbac/catalog", headers=H)).json()
    assert cat["follows"]["all"]["can_manage_campaigns"] == ["can_manage_settings"]
    assert "can_view_leads" in cat["follows"]["any"]


# ── 6. campaigns go only to the contacts the sender can see ──────────────────────────────────

@pytest.mark.asyncio
async def test_own_contacts_sender_reaches_only_their_contacts(client, tenant, db):
    from backend.tests.test_sec_e_scope import _person
    from backend.tests.test_sec_e_scope import _role as _db_role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    rid = await _db_role(db, org, "Mk", perms_explicit=True, contact_scope="own",
                         permissions={"can_manage_campaigns": True, "can_view_clients": True})
    mid, M, _ = await _person(client, db, org, loc, rid, "Mia")
    for name, mgr in (("Mine", mid), ("Theirs", None)):
        r = await client.post("/api/clients", headers=tenant, json={
            "name": name, "email": f"{name.lower()}-{uuid.uuid4().hex[:6]}@c.dev", "manager_id": mgr})
        assert r.status_code == 201, r.text
    c = await client.post("/api/comms/campaigns", headers=M, json={"name": "S", "channel": "email", "body": "x"})
    assert c.status_code == 201, c.text
    r = await client.post(f"/api/comms/campaigns/{c.json()['id']}/send", headers=M)
    assert r.status_code == 200, r.text
    assert r.json()["recipients"] == 1
    # the owner's campaign reaches both
    c = await client.post("/api/comms/campaigns", headers=tenant, json={"name": "O", "channel": "email", "body": "x"})
    r = await client.post(f"/api/comms/campaigns/{c.json()['id']}/send", headers=tenant)
    assert r.json()["recipients"] >= 2


# ── 11. API keys need a role with every report and price level ───────────────────────────────

def test_role_limited_to_reports_or_price_levels_is_not_shop_wide():
    from backend.services.apikeys import role_is_shop_wide
    assert role_is_shop_wide(Role(name="a", permissions={}))
    assert not role_is_shop_wide(Role(name="b", permissions={}, report_keys=["wo_created"]))
    assert not role_is_shop_wide(Role(name="c", permissions={}, price_type_ids=["x"]))


# ── 12. no limit is SQL NULL ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_no_limit_is_stored_as_sql_null(client, db):
    H = await _register(client)
    role = await _api_role(client, H)
    row = (await db.execute(text("SELECT report_keys IS NULL, price_type_ids IS NULL FROM roles WHERE id = :i"),
                            {"i": role["id"]})).one()
    assert tuple(row) == (1, 1) or tuple(row) == (True, True)


@pytest.mark.asyncio
async def test_me_tells_the_role_editor_its_own_lists(client):
    H = await _register(client)
    retail, _ = await _price_types(client, H)
    me = (await client.get("/api/auth/me", headers=H)).json()
    assert me["report_keys"] is None and me["price_type_ids"] is None
    role = await _api_role(client, H, report_keys=["wo_created"], price_type_ids=[retail["id"]])
    S = await _login_as(client, H, role["id"])
    me = (await client.get("/api/auth/me", headers=S)).json()
    assert me["report_keys"] == ["wo_created"] and me["price_type_ids"] == [retail["id"]]


@pytest.mark.asyncio
async def test_limited_manager_cant_give_someone_a_role_with_more_reports(client):
    H = await _register(client)
    boss = await _api_role(client, H, report_keys=["wo_created"],
                           permissions={"can_manage_employees": True, "can_manage_roles": True})
    B = await _login_as(client, H, boss["id"])
    wide = await _api_role(client, H)
    r = await client.post("/api/staff/employees", headers=B, json={
        "name": "New", "email": f"n-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345", "role_id": wide["id"]})
    assert r.status_code == 403, r.text
