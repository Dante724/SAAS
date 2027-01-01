"""Catalog (services, products, job kits, categories): what the server sends, refuses and keeps.

Dates are fixed far in the past or the future, so nothing here depends on today.
"""
import json
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from backend.models import (
    Appointment,
    Bundle,
    Category,
    ChecklistTemplate,
    ChecklistTemplateItem,
    CustomField,
    Part,
    Service,
)
from backend.routers.catalog_products import _COLS
from backend.tests.test_role_perms_wired import _shop, _teammate
from backend.tests.test_wsc_api_v2 import key

PRICE_COL = _COLS.index("Sell price")
FUTURE, PAST = datetime(2999, 1, 1, 10), datetime(2000, 1, 1, 10)


async def _role(client, H, **permissions):
    """A teammate whose role has only `permissions`."""
    r = await client.post("/api/settings/rbac/roles", json={
        "name": f"R {uuid.uuid4().hex[:4]}", "permissions": permissions}, headers=H)
    assert r.status_code in (200, 201), r.text
    return (await _teammate(client, H, r.json()["id"]))[1]


async def _cat(client, H, kind, name, parent=None):
    r = await client.post("/api/catalog/categories", headers=H,
                          json={"entity_type": kind, "name": name, "parent_id": parent})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _svc(client, H, name="Screen fit", **body):
    r = await client.post("/api/catalog/services", headers=H, json={"name": name, "price": 60, **body})
    assert r.status_code == 201, r.text
    return r.json()


async def _product(client, H, name="Screen", **body):
    r = await client.post("/api/catalog/products", headers=H, json={"name": name, "sell_price": 90, **body})
    assert r.status_code == 201, r.text
    return r.json()


async def _kit(client, H, sid, name="Kit", **body):
    r = await client.post("/api/bundles", headers=H, json={
        "name": name, "components": [{"ref_type": "service", "ref_id": sid, "qty": 2}], **body})
    assert r.status_code == 201, r.text
    return r.json()


async def _services(client, H, **params):
    r = await client.get("/api/catalog/services", headers=H, params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ── 1: prices ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["-1", "1e400", "NaN", "1e15"])
async def test_a_price_that_is_not_real_money_is_refused(client, tenant, bad):
    sid = (await _svc(client, tenant))["id"]
    J, v = {**tenant, "Content-Type": "application/json"}, float(bad)
    for path, body in (
        ("/api/catalog/services", {"name": "S", "price": v}),
        ("/api/catalog/products", {"name": "P", "sell_price": v}),
        ("/api/bundles", {"name": "K", "price_mode": "fixed", "price": v,
                          "components": [{"ref_type": "service", "ref_id": sid}]}),
        ("/api/memberships/plans", {"name": "M", "price_yearly": v}),
        ("/api/memberships/plans", {"name": "M", "price_monthly": v}),
    ):
        r = await client.post(path, headers=J, content=json.dumps(body))   # the client refuses to encode NaN
        assert r.status_code in (400, 422), f"{path} {bad}: {r.status_code} {r.text}"


@pytest.mark.asyncio
async def test_a_kit_price_is_rounded_like_a_service_price(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    k = await _kit(client, tenant, sid, price_mode="fixed", price=19.999)
    assert k["price"] == k["effective_price"] == 20
    r = await client.put(f"/api/bundles/{k['id']}", headers=tenant, json={"name": "Kit", "price": 10.006})
    assert r.json()["price"] == 10.01


# ── 2 and 10: the kits list, and a kit's category ────────────────────────────

@pytest.mark.asyncio
async def test_kits_list_has_what_the_screen_shows(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    cid = await _cat(client, tenant, "bundle", "Phones")
    made = await _kit(client, tenant, sid, category_id=cid)
    assert (made["category_id"], made["category_name"]) == (cid, "Phones")
    row = (await client.get("/api/bundles", headers=tenant)).json()["items"][0]
    assert row["category_id"] == cid and row["category_name"] == "Phones"
    assert row["price_mode"] == "sum" and row["price"] == 0 and row["broken"] is False
    assert row["sum_price"] == row["effective_price"] == 120

    r = await client.put(f"/api/bundles/{made['id']}", headers=tenant, json={"name": "Kit", "category_id": None})
    assert r.status_code == 200 and r.json()["category_id"] is None and r.json()["category_name"] is None


@pytest.mark.asyncio
async def test_a_kit_takes_only_a_kit_category_of_this_shop(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    wrong_kind = await _cat(client, tenant, "product", "Parts")
    other, *_ = await _shop(client, "can_view_item_prices")
    elsewhere = await _cat(client, other, "bundle", "Theirs")
    k = await _kit(client, tenant, sid)
    for cid in (wrong_kind, elsewhere, "nope"):
        r = await client.post("/api/bundles", headers=tenant, json={
            "name": "K", "category_id": cid, "components": [{"ref_type": "service", "ref_id": sid}]})
        assert r.status_code == 404, r.text
        r = await client.put(f"/api/bundles/{k['id']}", headers=tenant, json={"name": "K", "category_id": cid})
        assert r.status_code == 404, r.text


# ── 8: selling prices need the "View prices" right ───────────────────────────

@pytest.mark.asyncio
async def test_lists_hide_prices_without_the_right(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    sid = (await _svc(client, H))["id"]
    pid = (await _product(client, H, repair_price=95))["id"]
    await _kit(client, H, sid, price_mode="fixed", price=100)

    s = (await _services(client, T))["items"][0]
    p = (await client.get("/api/catalog/products", headers=T)).json()["items"][0]
    one = (await client.get(f"/api/catalog/products/{pid}", headers=T)).json()["product"]
    k = (await client.get("/api/bundles", headers=T)).json()["items"][0]
    assert s["price"] is None and s["margin_pct"] is None
    for row in (p, one):
        assert row["sell_price"] is None and row["repair_price"] is None and row["margin_pct"] is None
    assert k["price"] is None and k["sum_price"] is None and k["effective_price"] is None
    assert k["components"][0]["std_price"] is None

    # everyone else still sees them
    assert (await _services(client, H))["items"][0]["price"] == 60
    assert (await client.get("/api/bundles", headers=H)).json()["items"][0]["effective_price"] == 100


@pytest.mark.asyncio
async def test_the_till_keeps_its_prices(client):
    """A cashier without "View prices" still rings sales up: the till reads these two lists."""
    H, T, *_ = await _shop(client, "can_view_item_prices")
    sid = (await _svc(client, H))["id"]
    await _product(client, H)
    await _kit(client, H, sid)
    assert (await _services(client, T))["items"][0]["price"] == 60
    assert (await client.get("/api/catalog/products", headers=T)).json()["items"][0]["sell_price"] == 90
    assert (await client.get("/api/bundles", headers=T)).json()["items"][0]["effective_price"] is None


@pytest.mark.asyncio
async def test_saving_a_form_that_hides_prices_keeps_them(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    sid = (await _svc(client, H))["id"]
    pid = (await _product(client, H, repair_price=95))["id"]
    kid = (await _kit(client, H, sid, price_mode="fixed", price=100))["id"]

    r = await client.put(f"/api/catalog/services/{sid}", headers=T, json={"name": "Renamed", "price": 0})
    assert r.status_code == 200 and r.json()["price"] is None
    r = await client.put(f"/api/catalog/products/{pid}", headers=T,
                         json={"name": "Renamed", "sell_price": 0, "repair_price": None})
    assert r.status_code == 200 and r.json()["sell_price"] is None
    r = await client.put(f"/api/bundles/{kid}", headers=T, json={"name": "Renamed", "price": 0})
    assert r.status_code == 200 and r.json()["price"] is None

    s = (await _services(client, H))["items"][0]
    p = (await client.get(f"/api/catalog/products/{pid}", headers=H)).json()["product"]
    k = (await client.get("/api/bundles", headers=H)).json()["items"][0]
    assert (s["name"], s["price"]) == ("Renamed", 60)
    assert (p["name"], p["sell_price"], p["repair_price"]) == ("Renamed", 90, 95)
    assert (k["name"], k["price"]) == ("Renamed", 100)


# ── 6 and 9: plans, and where a service is used ──────────────────────────────

async def _plan(client, H, sid, **body):
    r = await client.post("/api/memberships/plans", headers=H, json={
        "name": "Gold", "price_yearly": 100, "items": [{"kind": "service", "service_id": sid}], **body})
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_kit_cannot_be_switched_to_a_price_nobody_set(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    kid = (await _kit(client, H, (await _svc(client, H))["id"]))["id"]
    r = await client.put(f"/api/bundles/{kid}", headers=T, json={"name": "Kit", "price_mode": "fixed"})
    assert r.status_code == 200, r.text
    k = (await client.get("/api/bundles", headers=H)).json()["items"][0]
    assert (k["price_mode"], k["effective_price"]) == ("sum", 120)


@pytest.mark.asyncio
async def test_what_a_plan_is_worth_needs_sight_of_prices_and_its_price_is_rounded(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    plan = await _plan(client, H, (await _svc(client, H))["id"], price_yearly=99.999, price_monthly=9.994)
    assert (plan["price_yearly"], plan["price_monthly"], plan["value_yearly"]) == (100, 9.99, 60)
    seen = (await client.get("/api/memberships/plans", headers=T)).json()["items"][0]
    assert seen["value_yearly"] is None


@pytest.mark.asyncio
async def test_the_api_cannot_archive_a_service_still_in_use(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    kid = (await _kit(client, tenant, sid))["id"]
    K = await key(client, tenant)
    r = await client.patch(f"/api/v2/services/{sid}", headers=K, json={"active": False})
    assert r.status_code == 409 and "1 job kit" in r.text, r.text
    assert (await client.delete(f"/api/bundles/{kid}", headers=tenant)).status_code == 200
    r = await client.patch(f"/api/v2/services/{sid}", headers=K, json={"active": False})
    assert r.status_code == 200 and r.json()["data"]["active"] is False


async def _delete_refused(client, H, sid, *words):
    r = await client.delete(f"/api/catalog/services/{sid}", headers=H)
    assert r.status_code == 409, r.text
    for w in words:
        assert w in r.json()["detail"], r.json()["detail"]


async def _delete_ok(client, H, sid):
    r = await client.delete(f"/api/catalog/services/{sid}", headers=H)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_plan_member_count_is_live_members_only(client, tenant, db):
    from datetime import date

    from backend.models import Membership
    sid = (await _svc(client, tenant))["id"]
    plan = await _plan(client, tenant, sid)
    org = (await db.execute(select(Service.org_id).where(Service.id == sid))).scalar_one()
    cid = (await client.post("/api/clients", json={"name": "Ravi"}, headers=tenant)).json()["id"]
    day = date(2999, 1, 1)
    for st in ("scheduled", "active", "paused", "cancelled", "lapsed"):
        db.add(Membership(org_id=org, plan_id=plan["id"], client_id=cid, status=st, term_start=day,
                          term_end=day, period_start=day, period_end=day))
    await db.commit()
    rows = (await client.get("/api/memberships/plans", headers=tenant)).json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    assert [p["members"] for p in rows] == [3]


@pytest.mark.asyncio
async def test_service_in_a_membership_plan_cannot_be_deleted(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    plan = await _plan(client, tenant, sid)
    await _delete_refused(client, tenant, sid, "membership plan", "Gold")
    # a plan that is switched off and has no members doesn't hold it
    r = await client.put(f"/api/memberships/plans/{plan['id']}", headers=tenant, json={
        "name": "Gold", "price_yearly": 100, "active": False,
        "items": [{"kind": "service", "service_id": sid}]})
    assert r.status_code == 200, r.text
    await _delete_ok(client, tenant, sid)


@pytest.mark.asyncio
async def test_service_with_an_upcoming_appointment_cannot_be_deleted(client, tenant, db):
    sid = (await _svc(client, tenant))["id"]
    org = (await db.execute(select(Service.org_id).where(Service.id == sid))).scalar_one()
    rows = [Appointment(org_id=org, service_id=sid, status="booked", scheduled_for=PAST),
            Appointment(org_id=org, service_id=sid, status="canceled", scheduled_for=FUTURE),
            Appointment(org_id=org, service_id=sid, status="booked", scheduled_for=FUTURE)]
    db.add_all(rows)
    await db.commit()
    await _delete_refused(client, tenant, sid, "1 upcoming appointment")
    rows[2].status = "canceled"
    await db.commit()
    await _delete_ok(client, tenant, sid)


@pytest.mark.asyncio
async def test_service_suggested_by_a_checklist_or_field_cannot_be_deleted(client, tenant, db):
    sid = (await _svc(client, tenant))["id"]
    org = (await db.execute(select(Service.org_id).where(Service.id == sid))).scalar_one()
    t = ChecklistTemplate(org_id=org, name="Intake")
    f = CustomField(org_id=org, entity_type="order", field_key="water", field_label="Water damage",
                    field_type="bool", upsell_ref_id=sid, upsell_kind="service")
    db.add_all([t, f])
    await db.flush()
    db.add(ChecklistTemplateItem(org_id=org, template_id=t.id, label="Battery", upsell_ref_id=sid,
                                 upsell_kind="service"))
    await db.commit()
    await _delete_refused(client, tenant, sid, "checklist", "Intake", "custom field", "Water damage")
    used = (await client.get("/api/bundles/using", params={"ref_type": "service", "ref_id": sid},
                             headers=tenant)).json()["items"]
    assert {u["where"] for u in used} == {"checklist", "custom field"}
    t.active = False
    await db.delete(f)
    await db.commit()
    await _delete_ok(client, tenant, sid)


@pytest.mark.asyncio
async def test_a_kit_is_deletable_and_old_jobs_keep_their_lines(client, tenant):
    sid = (await _svc(client, tenant))["id"]
    kid = (await _kit(client, tenant, sid))["id"]
    await _delete_refused(client, tenant, sid, "job kit", "Kit")
    assert (await client.delete(f"/api/bundles/{kid}", headers=tenant)).status_code == 200
    await _delete_ok(client, tenant, sid)


# ── 11: a service's category text follows its category ───────────────────────

@pytest.mark.asyncio
async def test_service_category_text_follows_the_category(client, tenant, db):
    a = await _cat(client, tenant, "service", "Screens")
    b = await _cat(client, tenant, "service", "Boards")
    s = await _svc(client, tenant, category_id=a, category="stale")
    assert s["category"] == s["category_name"] == "Screens"

    async def stored():
        return (await db.execute(select(Service.category, Service.category_id)
                                 .where(Service.id == s["id"]))).one()
    assert tuple(await stored()) == ("Screens", a)
    r = await client.put(f"/api/catalog/services/{s['id']}", headers=tenant, json={"name": "X", "category_id": b})
    assert r.json()["category"] == "Boards"
    await client.patch(f"/api/catalog/categories/{b}", json={"name": "Logic boards"}, headers=tenant)
    await db.rollback()
    assert tuple(await stored()) == ("Logic boards", b)
    r = await client.put(f"/api/catalog/services/{s['id']}", headers=tenant, json={"name": "X", "category_id": None})
    assert r.json()["category"] is None and r.json()["category_id"] is None


@pytest.mark.asyncio
async def test_old_services_read_right_without_a_backfill(client, tenant, db):
    cid = await _cat(client, tenant, "service", "Screens")
    org = (await db.execute(select(Category.org_id).where(Category.id == cid))).scalar_one()
    db.add_all([Service(org_id=org, name="Old", category_id=cid, category=None),
                Service(org_id=org, name="Text only", category="Typed")])
    await db.commit()
    rows = {s["name"]: s for s in (await _services(client, tenant))["items"]}
    assert rows["Old"]["category"] == "Screens" and rows["Text only"]["category"] == "Typed"
    hits = (await client.get("/api/catalog/search?type=service", headers=tenant)).json()["items"]
    assert {h["name"]: h["category"] for h in hits} == {"Old": "Screens", "Text only": "Typed"}
    assert [s["name"] for s in (await _services(client, tenant, category="Screens"))["items"]] == ["Old"]
    # saving such a form (no category picked) keeps the typed text
    r = await client.put(f"/api/catalog/services/{rows['Text only']['id']}", headers=tenant,
                         json={"name": "Text only", "category_id": None})
    assert r.json()["category"] == "Typed"


@pytest.mark.asyncio
async def test_a_service_takes_only_a_service_category_of_this_shop(client, tenant):
    wrong = await _cat(client, tenant, "product", "Parts")
    for cid in (wrong, "nope"):
        r = await client.post("/api/catalog/services", headers=tenant, json={"name": "S", "category_id": cid})
        assert r.status_code == 404, r.text


# ── 16: who may change service categories ────────────────────────────────────

@pytest.mark.asyncio
async def test_service_editors_manage_service_categories_only(client, tenant):
    L = await _role(client, tenant, can_edit_labors=True, can_view_labors=True)
    cid = await _cat(client, L, "service", "Screens")
    kid = await _cat(client, L, "service", "Glass", parent=cid)
    assert (await client.patch(f"/api/catalog/categories/{kid}", json={"name": "Glass only", "parent_id": None},
                               headers=L)).status_code == 200
    assert (await client.delete(f"/api/catalog/categories/{kid}", headers=L)).status_code == 200
    for kind in ("product", "bundle"):
        r = await client.post("/api/catalog/categories", json={"entity_type": kind, "name": "No"}, headers=L)
        assert r.status_code == 403, r.text
        other = await _cat(client, tenant, kind, "Theirs")
        assert (await client.patch(f"/api/catalog/categories/{other}", json={"name": "No"},
                                   headers=L)).status_code == 403
        assert (await client.delete(f"/api/catalog/categories/{other}", headers=L)).status_code == 403


@pytest.mark.asyncio
async def test_category_rights_for_other_roles(client, tenant):
    stock = await _role(client, tenant, can_manage_inventory=True)
    for kind in ("service", "product", "bundle"):
        await _cat(client, stock, kind, "Any")
    neither = await _role(client, tenant, can_view_labors=True)
    r = await client.post("/api/catalog/categories", json={"entity_type": "service", "name": "No"}, headers=neither)
    assert r.status_code == 403


# ── 17: archived items don't hold a category ─────────────────────────────────

@pytest.mark.asyncio
async def test_archived_items_do_not_block_deleting_a_category(client, tenant, db):
    for kind, model in (("service", Service), ("product", Part), ("bundle", Bundle)):
        cid = await _cat(client, tenant, kind, "Old")
        org = (await db.execute(select(Category.org_id).where(Category.id == cid))).scalar_one()
        row = model(org_id=org, name=f"Gone {kind}", category_id=cid, active=False)
        db.add(row)
        await db.commit()
        rid = row.id
        r = await client.delete(f"/api/catalog/categories/{cid}", headers=tenant)
        assert r.status_code == 200, r.text
        await db.rollback()
        assert (await db.execute(select(model.category_id).where(model.id == rid))).scalar_one() is None


# ── 18: a category filter includes what is below it ──────────────────────────

@pytest.mark.asyncio
async def test_category_filter_includes_sub_categories(client, tenant):
    async def tree(kind):
        top = await _cat(client, tenant, kind, "Top")
        mid = await _cat(client, tenant, kind, "Mid", parent=top)
        return top, mid, await _cat(client, tenant, kind, "Leaf", parent=mid)
    st, sm, sl = await tree("service")
    await _svc(client, tenant, "s-top", category_id=st)
    leaf = await _svc(client, tenant, "s-leaf", category_id=sl)
    await _svc(client, tenant, "s-none")
    got = await _services(client, tenant, category_id=st)
    assert got["total"] == 2 and [s["name"] for s in got["items"]] == ["s-leaf", "s-top"]
    assert [s["name"] for s in (await _services(client, tenant, category_id=sm))["items"]] == ["s-leaf"]

    pt, _pm, pl = await tree("product")
    await _product(client, tenant, "p-leaf", category_id=pl)
    r = (await client.get("/api/catalog/products", params={"category_id": pt}, headers=tenant)).json()
    assert [p["name"] for p in r["items"]] == ["p-leaf"]

    bt, _bm, bl = await tree("bundle")
    await _kit(client, tenant, leaf["id"], "k-leaf", category_id=bl)
    r = (await client.get("/api/bundles", params={"category_id": bt}, headers=tenant)).json()
    assert [b["name"] for b in r["items"]] == ["k-leaf"]


# ── 20: names ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_names_are_trimmed_and_never_blank(client, tenant):
    s = await _svc(client, tenant, "  Screen fit ")
    p = await _product(client, tenant, "  Screen ")
    k = await _kit(client, tenant, s["id"], "  Kit ")
    assert (s["name"], p["name"], k["name"]) == ("Screen fit", "Screen", "Kit")
    comp = [{"ref_type": "service", "ref_id": s["id"]}]
    for path, rid, body in (("/api/catalog/services", s["id"], {}), ("/api/catalog/products", p["id"], {}),
                            ("/api/bundles", k["id"], {"components": comp})):
        for name in ("", "   "):
            r = await client.post(path, json={**body, "name": name}, headers=tenant)
            assert r.status_code in (400, 422), f"POST {path}: {r.status_code}"
            r = await client.put(f"{path}/{rid}", json={"name": name}, headers=tenant)
            assert r.status_code in (400, 422), f"PUT {path}: {r.status_code}"
        r = await client.put(f"{path}/{rid}", json={"name": "  New "}, headers=tenant)
        assert r.status_code == 200 and r.json()["name"] == "New", r.text


@pytest.mark.asyncio
async def test_api_v2_names_and_service_category(client, tenant):
    K = await key(client, tenant)
    cid = await _cat(client, tenant, "service", "Screens")
    s = await _svc(client, tenant, category_id=cid)
    assert (await client.get(f"/api/v2/services/{s['id']}", headers=K)).json()["data"]["category"] == "Screens"
    comp = [{"ref_type": "service", "ref_id": s["id"]}]
    for path, body, verb in (("services", {}, client.patch), ("products", {}, client.patch),
                             ("bundles", {"components": comp}, client.put)):
        r = await client.post(f"/api/v2/{path}", json={**body, "name": "  A "}, headers=K)
        assert r.status_code == 201 and r.json()["data"]["name"] == "A", r.text
        rid = r.json()["data"]["id"]
        assert (await client.post(f"/api/v2/{path}", json={**body, "name": "  "}, headers=K)).status_code in (400, 422)
        assert (await verb(f"/api/v2/{path}/{rid}", json={"name": "  "}, headers=K)).status_code in (400, 422)
        r = await verb(f"/api/v2/{path}/{rid}", json={"name": " B "}, headers=K)
        assert r.status_code == 200 and r.json()["data"]["name"] == "B", r.text


# ── paging ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_services_pages_cover_every_service_once(client, tenant, db):
    first = await _svc(client, tenant, "Same")
    org = (await db.execute(select(Service.org_id).where(Service.id == first["id"]))).scalar_one()
    db.add_all([Service(org_id=org, name="Same") for _ in range(449)])
    await db.commit()
    seen = []
    for skip in (0, 200, 400):
        page = await _services(client, tenant, skip=skip, limit=500)
        assert page["total"] == 450 and page["limit"] == 200 and page["skip"] == skip
        seen += [s["id"] for s in page["items"]]
    assert len(seen) == len(set(seen)) == 450


@pytest.mark.asyncio
async def test_a_repeated_service_create_makes_one_service(client, tenant):
    body, H = {"name": "Screen fit", "price": 60}, {**tenant, "Idempotency-Key": "form-1"}
    a = await client.post("/api/catalog/services", json=body, headers=H)
    b = await client.post("/api/catalog/services", json=body, headers=H)
    assert a.status_code == b.status_code == 201 and a.json()["id"] == b.json()["id"]
    assert (await _services(client, tenant))["total"] == 1
    c = await client.post("/api/catalog/services", json=body, headers={**tenant, "Idempotency-Key": "form-2"})
    assert c.status_code == 201 and c.json()["id"] != a.json()["id"]


@pytest.mark.asyncio
async def test_inventory_parts_hide_prices_and_keep_them(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    pid = (await _product(client, H, sku="SCR-1", repair_price=95))["id"]

    async def rows(who):
        return [(await client.get("/api/inventory/parts", headers=who)).json()["items"][0],
                (await client.get(f"/api/inventory/parts/{pid}", headers=who)).json(),
                (await client.get("/api/inventory/scan", params={"code": "SCR-1"}, headers=who)).json()["product"]]
    for row in await rows(T):
        assert row["id"] == pid
        assert row["sell_price"] is None and row["repair_price"] is None and row["margin_pct"] is None
    r = await client.put(f"/api/inventory/parts/{pid}", headers=T,
                         json={"name": "Renamed", "sell_price": 0, "repair_price": 0})
    assert r.status_code == 200, r.text
    for row in await rows(H):
        assert (row["name"], row["sell_price"], row["repair_price"]) == ("Renamed", 90, 95)


@pytest.mark.asyncio
async def test_export_variants_and_custom_reports_hide_prices_too(client):
    import io

    import openpyxl
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    pid = (await _product(client, H))["id"]

    async def exported(h):
        r = await client.get("/api/catalog/products/export", headers=h)
        assert r.status_code == 200, r.text
        rows = list(openpyxl.load_workbook(io.BytesIO(r.content)).active.values)
        return rows[1][PRICE_COL]
    assert (await exported(H), await exported(T)) == (90, None)
    for h, price in ((H, 90), (T, None)):
        r = await client.post(f"/api/catalog/products/{pid}/variants", headers=h,
                              json={"variant_attrs": {"Color": uuid.uuid4().hex[:5]}})
        assert r.status_code == 201 and r.json()["sell_price"] == price, r.text
    from backend.services.custom_reports import SENSITIVE, sources_meta
    assert SENSITIVE["price"] == "can_view_item_prices"
    shown = {f["key"] for f in sources_meta({"price"})["products"]["fields"]}
    assert not shown & {"sell_price", "repair_price"}


@pytest.mark.asyncio
async def test_a_kit_made_without_sight_of_prices_is_not_free(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    await _kit(client, T, (await _svc(client, H))["id"], price_mode="fixed", price=0)
    k = (await client.get("/api/bundles", headers=H)).json()["items"][0]
    assert (k["price_mode"], k["effective_price"]) == ("sum", 120)


@pytest.mark.asyncio
async def test_the_api_cannot_archive_a_product_still_in_a_kit(client, tenant):
    pid = (await _product(client, tenant))["id"]
    r = await client.post("/api/bundles", headers=tenant, json={
        "name": "Kit", "components": [{"ref_type": "product", "ref_id": pid, "qty": 1}]})
    assert r.status_code == 201, r.text
    r = await client.patch(f"/api/v2/products/{pid}", headers=await key(client, tenant), json={"active": False})
    assert r.status_code == 409 and "1 job kit" in r.text, r.text


@pytest.mark.asyncio
async def test_bulk_price_changes_need_sight_of_the_prices(client):
    H, T, *_ = await _shop(client, "can_view_item_prices", "can_create_sales")
    pid = (await _product(client, H, cost_price=100))["id"]
    calls = (("/api/catalog/products/bulk", {"ids": [pid], "action": "price", "price_pct": 10}),
             ("/api/inventory/parts/bulk", {"part_ids": [pid], "action": "adjust_price_pct", "number": 10}),
             ("/api/inventory/parts/apply-markup", {"part_ids": [pid], "markup_pct": 50}))

    async def price():
        return (await client.get(f"/api/catalog/products/{pid}", headers=H)).json()["product"]["sell_price"]
    for path, body in calls:
        r = await client.post(path, json=body, headers=T)
        assert r.status_code == 403 and r.headers["X-Missing-Permission"] == "can_view_item_prices", r.text
        assert await price() == 90
    # other bulk changes stay open to them, and the price ones to people who see prices
    r = await client.post("/api/inventory/parts/bulk", headers=T,
                          json={"part_ids": [pid], "action": "set_min_stock", "number": 2})
    assert r.status_code == 200, r.text
    for path, body in calls:
        assert (await client.post(path, json=body, headers=H)).status_code == 200
    assert await price() == 150
