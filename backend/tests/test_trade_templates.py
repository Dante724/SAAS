"""Appliances, garments, watches and clocks, jewelry: the trades that bring their own item form.

The whole way through for each: picking the trade, adding an item, a job with it, its number and
label, finding it again, its history and the customer's page. Garments and jewelry have no number of
their own, so nobody is ever asked for one. Every other shop keeps what it had.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.services import asset_catalog as cat
from backend.services import industry as I

TRADES = ("appliance", "tailoring", "watches", "jeweler")
OWN = ("tailoring", "jeweler")
OLD = ("mobile_phone", "computer", "tools", "small_engine", "powersports", "auto", "bike", "marine", "fleet_truck", "general")
ITEM = {
    "appliance": {"asset_type": "Dryer", "brand": "Whirlpool", "model": "WED4815", "serial": "M12345678",
                  "custom_data": {"power_source": "Gas", "warranty_status": "Out of warranty"}},
    "tailoring": {"asset_type": "Jacket", "model": "Navy wool, two buttons", "custom_data": {"chest": "40 in", "fabric": "Wool"}},
    "watches": {"asset_type": "Wristwatch", "brand": "Seiko", "model": "Prospex", "serial": "8N1234",
                "custom_data": {"movement": "Automatic", "reference_number": "SPB143"}},
    "jeweler": {"asset_type": "Ring", "model": "Solitaire, round diamond", "custom_data": {"metal": "White gold", "ring_size": "6 1/2"}},
}


async def _shop(client, trade):
    r = await client.post("/api/auth/register", json={
        "org_name": "Corner Shop", "name": "Owner", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345", "industry": trade})
    assert r.status_code == 201, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.put("/api/settings/industry-template", json={"template_key": trade}, headers=h)
    assert r.status_code == 200 and r.json()["current"] == trade, r.text
    return h


async def _base(client, h):
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "Pat Long", "phone": "+15550177"}, headers=h)).json()["id"]
    return loc, cid


def _on_job(item):
    return {("asset_" + k if k != "asset_type" else k): v for k, v in item.items()}


# ── what the templates hold ──────────────────────────────────────────────────
def test_only_the_four_bring_their_own_form():
    assert [k for k in I.TEMPLATE_KEYS if I.has_item_form(k)] == list(TRADES)
    assert all(I.item_form(k) is None and "own" not in I.identifier_rule(k) for k in OLD)
    assert [k for k in I.TEMPLATE_KEYS if I.own_numbers(k)] == list(OWN)


@pytest.mark.parametrize("trade", TRADES)
def test_every_field_is_plain_and_suits_the_trade(trade):
    form, groups = I.item_form(trade), {g["label"] for g in I.groups(trade)}
    shown = I.field_schema(trade)
    assert not {"passcode", "imei", "vin", "carrier"} & {f["key"] for f in shown}
    assert len(shown) == len({f["key"] for f in shown})
    for f in form["fields"]:
        assert set(f["groups"]) <= groups
        assert (f["type"] == "select") == bool(f.get("options")), f
    for kind in groups:            # two boxes with one name on the same item would be a puzzle
        names = [f["label"] for f in form["fields"] if not f["groups"] or kind in f["groups"]] + list(form["labels"].values())
        assert len(names) == len(set(names)), kind
    assert form["passcode_groups"] == (["Smartwatch"] if trade == "watches" else [])
    text = str(I.describe(trade)) + str(form)
    assert "—" not in text and "–" not in text and "New " not in I.describe(trade)["wo_button"]
    assert len(I.STARTER_BRANDS[trade]) >= 10


def test_a_shop_saved_under_an_old_word_stays_general_and_a_new_pick_gets_the_trade():
    for word in ("watch", "jewelry", "appliance_repair"):
        assert I.normalize_template_key(word) == "general"
    assert I.resolve_template_key("watch") == "watches"
    assert I.resolve_template_key("jewelry") == "jeweler"
    assert I.resolve_template_key("appliance_repair") == "appliance"
    assert I.resolve_template_key("alterations") == "tailoring"


def test_brands_stay_in_their_own_trade():
    others = {n.lower() for k in OLD for n in cat._builtin_brands(k).values()}
    assert not {"whirlpool", "rolex", "pandora", "levi's"} & others
    assert "apple" not in cat._builtin_brands("appliance")
    assert cat._builtin_models("Samsung", template_key="appliance") == {}
    assert cat._builtin_models("Samsung", template_key="mobile_phone")


# ── the whole way through ────────────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("trade", TRADES)
async def test_from_the_contact_to_the_customers_page(client, trade):
    h = await _shop(client, trade)
    loc, cid = await _base(client, h)
    offered = (await client.get("/api/settings/asset-groups", headers=h)).json()["items"]
    assert [g["label"] for g in offered] == [g["label"] for g in I.groups(trade)]

    item = ITEM[trade]
    r = await client.post("/api/assets", json={"owner_type": "client", "client_id": cid, **item}, headers=h)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    a = (await client.get(f"/api/assets/{aid}", headers=h)).json()
    assert a["template_key"] == trade and a["asset_type"] == item["asset_type"]
    assert all(a["custom_data"][k] == v for k, v in item["custom_data"].items())
    number = a["serial"]
    assert number == item["serial"] if "serial" in item else number and a["is_generated_serial"]

    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "device_id": aid, "complaint": "Please fix"}, headers=h)
    assert r.status_code == 201, r.text
    job = (await client.get(f"/api/orders/{r.json()['id']}", headers=h)).json()
    assert job["device"]["template_key"] == trade and job["device"]["asset_label"] == I.asset_label(trade)

    label = (await client.get(f"/api/assets/{aid}/sticker", headers=h)).json()
    assert label["number"] == number and item["model"].split(",")[0] in label["html"]
    found = (await client.get(f"/api/assets?q={number}", headers=h)).json()
    assert [x["id"] for x in found["items"]] == [aid]
    scan = (await client.post("/api/assets/scan-resolve", json={"identifier": number}, headers=h)).json()
    assert aid in str(scan)
    full = (await client.get(f"/api/assets/{aid}", headers=h)).json()
    assert job["order_number"] in str(full)               # its history

    page = await client.get(f"/api/public/track/{job['public_token']}")
    assert page.status_code == 200, page.text
    assert item["model"] in page.text and "Device" not in str(page.json().get("device"))


@pytest.mark.asyncio
@pytest.mark.parametrize("trade", TRADES)
async def test_an_item_typed_on_the_job_is_one_of_the_trade(client, trade):
    h = await _shop(client, trade)
    loc, cid = await _base(client, h)
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x", **_on_job(ITEM[trade])}, headers=h)
    assert r.status_code == 201, r.text
    d = (await client.get(f"/api/orders/{r.json()['id']}", headers=h)).json()["device"]
    assert d["asset_type"] == ITEM[trade]["asset_type"] and d["serial"]
    assert all(d["custom_data"][k] == v for k, v in ITEM[trade]["custom_data"].items())


@pytest.mark.asyncio
@pytest.mark.parametrize("trade", OWN)
async def test_no_number_is_ever_asked_for(client, trade):
    h = await _shop(client, trade)
    loc, cid = await _base(client, h)
    kind = ITEM[trade]["asset_type"]
    # even where the shop once made the number a must
    form = (await client.get("/api/forms/layout?form=device", headers=h)).json()["items"]
    sent = [{"ref": i["ref"], "visible": True, "required": "intake" if i["key"] == "identifiers" else ""} for i in form]
    assert (await client.put("/api/forms/layout", json={"form": "device", "items": sent}, headers=h)).status_code == 200
    r = await client.post("/api/assets", json={"owner_type": "client", "client_id": cid, "asset_type": kind}, headers=h)
    assert r.status_code == 201, r.text
    a = (await client.get(f"/api/assets/{r.json()['id']}", headers=h)).json()
    assert a["serial"] and a["is_generated_serial"] and a["model"] == kind      # named, not a dash

    # several on one job, none with a number
    assert (await client.put("/api/staff/company", json={"multi_asset_jobs": True}, headers=h)).status_code == 200
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "asset_type": kind, "asset_generate": True,
                                               "more_items": [{"asset_type": kind}, {"asset_type": kind, "asset_model": "Blue"}]}, headers=h)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    items = (await client.get(f"/api/orders/{oid}/items", headers=h)).json()["items"]
    assert len(items) == 3
    r = await client.post(f"/api/orders/{oid}/items", json={"asset_type": kind, "asset_model": "Green"}, headers=h)
    assert r.status_code == 201, r.text
    mine = (await client.get(f"/api/assets?client_id={cid}", headers=h)).json()["items"]
    numbers = [x["serial"] for x in mine]
    assert all(numbers) and len(numbers) == len(set(numbers))

    org = (await client.get("/api/staff/company", headers=h)).json()
    from backend.routers.public import _booking_asset, _booking_id_note

    class Shop:
        industry_template, enable_asset_tracking = trade, True
    assert org["industry_template"] == trade
    assert _booking_asset(Shop)["identifier"] is None and _booking_id_note(Shop, "123") is None


@pytest.mark.asyncio
async def test_an_appliance_still_needs_its_number_on_a_job_with_several(client):
    h = await _shop(client, "appliance")
    loc, cid = await _base(client, h)
    await client.put("/api/staff/company", json={"multi_asset_jobs": True}, headers=h)
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, **_on_job(ITEM["appliance"]),
                                               "more_items": [{"asset_type": "Oven", "asset_brand": "GE"}]}, headers=h)
    assert r.status_code == 422


# ── switching ────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("trade", TRADES)
async def test_switching_there_and_back_loses_nothing(client, trade):
    h = await _shop(client, "general")
    _, cid = await _base(client, h)
    old = (await client.post("/api/assets", json={"owner_type": "client", "client_id": cid, "brand": "Acme", "model": "One", "serial": "OLD-1",
                                                  "custom_data": {"note": "kept"}}, headers=h)).json()["id"]
    before = (await client.get(f"/api/assets/{old}", headers=h)).json()
    form = (await client.get("/api/forms/layout?form=device", headers=h)).json()
    for to in (trade, "general", trade):
        r = await client.put("/api/staff/company", json={"industry_template": to}, headers=h)
        assert r.status_code in (200, 204), r.text
        if to == trade:
            new = (await client.post("/api/assets", json={"owner_type": "client", "client_id": cid, **ITEM[trade],
                                                          "serial": None}, headers=h)).json()["id"]
            # the form of the trade saved meanwhile, as the settings screen does
            own = (await client.get("/api/forms/layout?form=device", headers=h)).json()["items"]
            assert (await client.put("/api/forms/layout", json={"form": "device", "items": [
                {"ref": i["ref"], "visible": i["visible"], "required": i["require"]} for i in own]}, headers=h)).status_code == 200
        else:
            kept = (await client.get(f"/api/assets/{new}", headers=h)).json()
            assert kept["template_key"] == trade and kept["asset_type"] == ITEM[trade]["asset_type"]
            assert all(kept["custom_data"][k] == v for k, v in ITEM[trade]["custom_data"].items())
            back = (await client.get("/api/forms/layout?form=device", headers=h)).json()
            assert {(i["ref"], i["label"], i["visible"]) for i in back["items"]} == {(i["ref"], i["label"], i["visible"]) for i in form["items"]}
        now = (await client.get(f"/api/assets/{old}", headers=h)).json()
        assert all(now[k] == before[k] for k in ("asset_type", "brand", "model", "serial", "template_key", "custom_data"))


@pytest.mark.asyncio
async def test_saving_settings_never_moves_a_shop_off_its_old_word(client, db):
    from backend.models import Organisation
    h = await _shop(client, "general")
    me = (await client.get("/api/auth/me", headers=h)).json()
    org = (await db.execute(select(Organisation).where(Organisation.id == (me.get("org_id") or me["org"]["id"])))).scalar_one()
    org.industry_template = "watch"
    await db.commit()
    r = await client.put("/api/staff/company", json={"industry_template": "watch", "name": "Same Shop"}, headers=h)
    assert r.status_code in (200, 204), r.text
    assert (await client.get("/api/settings/industry-template", headers=h)).json()["current"] == "general"
    await client.put("/api/staff/company", json={"industry_template": "jewelry"}, headers=h)
    assert (await client.get("/api/settings/industry-template", headers=h)).json()["current"] == "jeweler"


# ── forms, names and rights ──────────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("trade", TRADES)
async def test_suggested_fields_suit_the_trade(client, trade):
    from backend.routers import forms
    for form in ("order", "device"):
        names = [s["label"] for s in forms.SUGGESTIONS[form][trade]]
        assert names and not {"Passcode", "IMEI", "Charger received", "Storage", "Carrier"} & set(names)
        assert not {f["label"] for f in I.item_form(trade)["fields"]} & set(names)
    h = await _shop(client, trade)
    groups = (await client.get("/api/documents/templates", headers=h)).json()["variable_groups"]
    device = next(g for g in groups if g["group"] == "Device")["items"]
    first = I.item_form(trade)["fields"][0]["label"]
    assert f"{{Asset {first}}}" in device
    layout = (await client.get("/api/forms/layout?form=device", headers=h)).json()["items"]
    names = {i["key"]: i["label"] for i in layout}
    assert "IMEI" not in names["identifiers"]


@pytest.mark.asyncio
async def test_brands_offered_are_the_trades_own(client):
    h = await _shop(client, "appliance")
    brands = (await client.get("/api/assets/suggest?field=brand&q=", headers=h)).json()["items"]
    assert "Whirlpool" in str(brands) and "Xiaomi" not in str(brands)
    phone = await _shop(client, "mobile_phone")
    for q in ("", "whirl", "rol", "pand"):
        got = str((await client.get(f"/api/assets/suggest?field=brand&q={q}", headers=phone)).json())
        assert not any(n in got for n in ("Whirlpool", "Rolex", "Pandora"))


@pytest.mark.asyncio
async def test_picking_a_trade_needs_the_settings_right(client):
    h = await _shop(client, "general")
    assert (await client.put("/api/settings/industry-template", json={"template_key": "watches"})).status_code == 401
    from backend.tests.test_account_allowed_actions import _staff
    s = await _staff(client, h, {"can_manage_settings": False, "can_create_tickets": True})
    assert (await client.put("/api/settings/industry-template", json={"template_key": "watches"}, headers=s)).status_code == 403
    assert (await client.put("/api/staff/company", json={"industry_template": "watches"}, headers=s)).status_code == 403


# ── the customer's own ways in ───────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("trade,kind,field", [("tailoring", "jacket", "fabric"), ("watches", "wall_clock", "brand")])
async def test_self_check_in_makes_an_item_of_the_trade(client, tenant, trade, kind, field):
    from backend.tests.test_self_checkin import _body, _setup
    s = await _setup(client, tenant, template=trade)
    form = (await client.get(f"/api/public/checkin/{s['token']}")).json()["form"]
    assert form["trade"] is True and form["no_number"] is (trade in OWN)
    body = {**_body(s), "asset_group": kind, "identifier": None, "identifier_kind": None, "reading": None,
            "issue": "Please look at it", "answers": {s["field_key"]: "Squeal", field: "Wool"}}
    r = await client.post(f"/api/public/checkin/{s['token']}", json=body)
    assert r.status_code in (200, 201), r.text
    row = (await client.get("/api/checkins", headers=tenant)).json()["waiting"][0]
    r = await client.post(f"/api/checkins/{row['id']}/convert", headers=tenant)
    assert r.status_code == 200, r.text
    d = (await client.get(f"/api/orders/{r.json()['order_id']}", headers=tenant)).json()["device"]
    label = next(g["label"] for g in I.groups(trade) if g["key"] == kind)
    assert d["asset_type"] == label and d["template_key"] == trade and d["serial"]
    assert (d["custom_data"] or {}).get(field) == "Wool" or d[field] == "Wool"


@pytest.mark.asyncio
async def test_a_trades_field_prints_on_a_document(client):
    h = await _shop(client, "jeweler")
    loc, cid = await _base(client, h)
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x", **_on_job(ITEM["jeweler"])}, headers=h)).json()["id"]
    from backend.tests.kit_helpers import job_print
    html = await job_print(client, h, oid, "<p>{Asset Metal} / {Asset Ring size} / {Asset Hallmark}.</p>")
    assert "White gold / 6 1/2" in html


# ── several items per job starts on for a new tailor ─────────────────────────
async def _new(client, trade):
    r = await client.post("/api/auth/register", json={
        "org_name": "Corner Shop", "name": "Owner", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345", "industry_template": trade})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _pick(client, h, trade, how="company"):
    url, body = ("/api/staff/company", {"industry_template": trade}) if how == "company" \
        else ("/api/settings/industry-template", {"template_key": trade})
    assert (await client.put(url, json=body, headers=h)).status_code == 200


async def _several(client, h):
    """The switch in Settings, which for an eligible trade is also what the job screens follow."""
    co = (await client.get("/api/staff/company", headers=h)).json()
    assert (await client.get("/api/auth/me", headers=h)).json()["several_items"] is co["multi_asset_jobs"]
    return co["multi_asset_jobs"]


@pytest.mark.asyncio
@pytest.mark.parametrize("trade", [k for k in I.TEMPLATE_KEYS])
async def test_only_a_tailor_signs_up_with_several_items_on(client, trade):
    assert await _several(client, await _new(client, trade)) is (trade == "tailoring")


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["company", "industry"])
async def test_switching_to_tailoring_before_the_first_job_turns_it_on_for_good(client, how):
    h = await _new(client, "general")
    await _pick(client, h, "watches", how)
    assert await _several(client, h) is False
    await _pick(client, h, "tailoring", how)
    assert await _several(client, h) is True
    await _pick(client, h, "tools", how)
    assert await _several(client, h) is True
    await _pick(client, h, "general", how)          # not offered here, so it reads as off
    assert await _several(client, h) is False
    await _pick(client, h, "tailoring", how)
    assert await _several(client, h) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["company", "industry"])
async def test_a_shop_with_a_job_is_left_alone(client, how):
    h = await _new(client, "general")
    loc, cid = await _base(client, h)
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "Hem"}, headers=h)
    assert r.status_code == 201, r.text
    await _pick(client, h, "tailoring", how)
    assert await _several(client, h) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["company", "industry"])
async def test_an_owner_who_set_the_switch_keeps_their_choice(client, how):
    h = await _new(client, "tailoring")
    await client.put("/api/staff/company", json={"multi_asset_jobs": False}, headers=h)
    assert await _several(client, h) is False
    await _pick(client, h, "tailoring", how)         # saved again
    await _pick(client, h, "general", how)
    await _pick(client, h, "tailoring", how)
    assert await _several(client, h) is False
    # said in the same save as the trade
    h = await _new(client, "general")
    await client.put("/api/staff/company", json={"industry_template": "tailoring", "multi_asset_jobs": False}, headers=h)
    assert await _several(client, h) is False
