"""Settings › Industry › Asset tracking. Off: nobody is asked for an item and none is made, on every
way a job can start; a job that has one keeps it; on again, everything is as it was."""
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import Checkin, Client, CustomField, Device, FormLayout, Lead, Order, Organisation
from backend.tests.test_batch4_perms import _staff
from backend.tests.test_form_required_levels import _closing_status
from backend.tests.test_self_checkin import SIG, _body, _setup

NEW_ITEM = {"asset_brand": "Apple", "asset_model": "iPhone 14", "asset_serial": "SN-1", "asset_generate": False,
            "asset_type": "Phone", "asset_custom_data": {"carrier": "Any"}}


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _switch(client, h, on):
    r = await client.put("/api/staff/company", json={"enable_asset_tracking": on}, headers=h)
    assert r.status_code == 200, r.text


async def _new(client, url, h, code=201, **body):
    r = await client.post(url, json=body, headers=h)
    assert r.status_code == code, r.text
    return r.json()


async def _items(db, org):
    return (await db.execute(select(func.count()).select_from(Device).where(Device.org_id == org))).scalar()


async def _type(client, h, asset="intake", **over):
    """A job type whose form needs the item (`asset`), with a field of its own."""
    tid = (await _new(client, "/api/forms/types", h, name=f"Type {uuid.uuid4().hex[:4]}"))["id"]
    await _new(client, f"/api/forms/types/{tid}/fields", h, field_label="Notes in", field_type="text")
    rows = (await client.get(f"/api/forms/layout?form=order&type_id={tid}", headers=h)).json()["items"]
    save = [{"ref": i["ref"], "visible": True, "required": asset if i["ref"] == "sys:asset" else ""} for i in rows]
    r = await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": save, **over}, headers=h)
    assert r.status_code == 200, r.text
    return tid


async def _layout(client, h, tid):
    return (await client.get(f"/api/forms/layout?form=order&type_id={tid}", headers=h)).json()["items"]


async def _shop(client):
    r = await _new(client, "/api/auth/register", None, org_name="Other", name="O",
                   email=f"o-{uuid.uuid4().hex[:8]}@t.dev", password="pw-test-12345")
    return {"Authorization": f"Bearer {r['access_token']}"}, r["org_id"]


async def test_on_is_the_default_and_unchanged(client, tenant, db):
    me = await _me(client, tenant)
    assert me["asset_tracking"] is True
    assert (await client.get("/api/staff/company", headers=tenant)).json()["enable_asset_tracking"] is True
    tid = await _type(client, tenant)
    r = await client.post("/api/orders", json={"type_id": tid, "complaint": "x"}, headers=tenant)
    assert r.status_code == 422 and "Device / asset" in r.text
    o = await _new(client, "/api/orders", tenant, type_id=tid, complaint="x", **NEW_ITEM)
    assert o["device"]["model"] == "iPhone 14" and await _items(db, me["org_id"]) == 1


async def test_only_someone_who_manages_settings_may_flip_it(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    tech, _, _ = await _staff(client, db, org, "tech@x.co", perms={"can_manage_settings": False, "can_create_tickets": True})
    r = await client.put("/api/staff/company", json={"enable_asset_tracking": False}, headers=tech)
    assert r.status_code == 403 and (await _me(client, tech))["asset_tracking"] is True
    boss, _, _ = await _staff(client, db, org, "boss@x.co", perms={"can_manage_settings": True})
    await _switch(client, boss, False)
    assert (await _me(client, tech))["asset_tracking"] is False
    # an empty value changes nothing
    await _switch(client, tenant, None)
    assert (await _me(client, tenant))["asset_tracking"] is False


async def test_the_change_is_in_the_activity_log(client, tenant, db):
    from backend.models import AuditLog
    org = (await _me(client, tenant))["org_id"]
    await _switch(client, tenant, False)
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org))).scalars().all()
    assert any("enable_asset_tracking" in f"{r.diff}{r.before}{r.after}" for r in rows)


async def test_another_shop_is_unaffected(client, tenant, db):
    other, org = await _shop(client)
    await _switch(client, tenant, False)
    assert (await _me(client, other))["asset_tracking"] is True
    o = await _new(client, "/api/orders", other, complaint="x", **NEW_ITEM)
    assert o["device"] and await _items(db, org) == 1


async def test_new_job_and_estimate_need_and_make_no_item(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    tid = await _type(client, tenant)
    await _switch(client, tenant, False)
    for body in ({}, NEW_ITEM, {"asset_generate": True}, {"is_estimate": True, **NEW_ITEM}):
        o = await _new(client, "/api/orders", tenant, type_id=tid, complaint="Hem the trousers", **body)
        assert o["device"] is None
        if body.get("is_estimate"):
            r = await client.post(f"/api/orders/{o['id']}/convert", headers=tenant)
            assert r.status_code in (200, 201), r.text
    assert await _items(db, org) == 0


async def test_an_item_needed_before_closing_does_not_hold_the_job(client, tenant):
    tid = await _type(client, tenant, asset="close")
    done = await _closing_status(client, tenant)
    o = await _new(client, "/api/orders", tenant, type_id=tid, complaint="x")
    r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": done}, headers=tenant)
    assert r.status_code in (409, 422) and "asset" in r.text.lower()
    await _switch(client, tenant, False)
    r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": done}, headers=tenant)
    assert r.status_code == 200, r.text


async def test_forms_drop_item_fields_and_bring_them_back(client, tenant, db):
    tid = await _type(client, tenant)
    before = await _layout(client, tenant, tid)
    at = [i["ref"] for i in before].index("sys:asset")
    lead = [i["key"] for i in (await client.get("/api/forms/layout?form=lead", headers=tenant)).json()["items"]]
    assert {"device", "serial"} <= set(lead)
    await _switch(client, tenant, False)
    now = await _layout(client, tenant, tid)
    assert [i["ref"] for i in now] == [i["ref"] for i in before if i["ref"] != "sys:asset"]
    lead = [i["key"] for i in (await client.get("/api/forms/layout?form=lead", headers=tenant)).json()["items"]]
    assert not {"device", "serial"} & set(lead)
    # Customize saved meanwhile, without the item on the screen: the shop's choice about it is kept
    save = [{"ref": i["ref"], "visible": i["key"] != "priority", "required": i["require"]} for i in now]
    r = await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": save}, headers=tenant)
    assert r.status_code == 200 and "sys:asset" not in r.text
    await _switch(client, tenant, True)
    after = await _layout(client, tenant, tid)
    assert [i["ref"] for i in after] == [i["ref"] for i in before]
    assert after[at]["require"] == "intake" and after[at]["visible"]
    # a form first saved while it was off keeps the item where it stands by default
    fresh = (await _new(client, "/api/forms/types", tenant, name="Fresh"))["id"]
    start = await _layout(client, tenant, fresh)
    await _switch(client, tenant, False)
    save = [{"ref": i["ref"], "visible": True, "required": i["require"]} for i in await _layout(client, tenant, fresh)]
    await client.put("/api/forms/layout", json={"form": "order", "type_id": fresh, "items": save}, headers=tenant)
    await _switch(client, tenant, True)
    assert [i["ref"] for i in await _layout(client, tenant, fresh)] == [i["ref"] for i in start]
    assert (await db.execute(select(func.count()).select_from(FormLayout).where(FormLayout.type_id == fresh))).scalar() == 1


async def test_an_unlock_code_field_goes_with_the_items(client, tenant, db):
    """A shop's own field for an unlock code is about the item: not asked for, never needed, kept."""
    tid = await _type(client, tenant)
    org = (await _me(client, tenant))["org_id"]
    # from before the locked field existed: a new one is refused
    db.add(CustomField(org_id=org, entity_type="order", type_id=tid, field_key="device_passcode",
                       field_label="Device passcode", field_type="text", required=True))
    await db.commit()
    await _switch(client, tenant, False)
    await _new(client, f"/api/forms/types/{tid}/fields", tenant, field_label="Wifi password", field_type="text")
    await _new(client, f"/api/forms/types/{tid}/fields", tenant, 422, field_label="Phone passcode", field_type="text")
    now = {i["label"]: i for i in await _layout(client, tenant, tid)}
    code = now.get("Device passcode")
    assert code and code["of_item"] and code["require"] == ""
    assert not [i for i in now.values() if i.get("of_item") and i["label"] != "Device passcode"]
    save = [{"ref": i["ref"], "visible": True, "required": i["require"]} for i in now.values() if not i.get("of_item")]
    assert (await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": save}, headers=tenant)).status_code == 200
    names = [e["name"] for e in (await client.get("/api/directories", headers=tenant)).json()["managed_elsewhere"]]
    assert "Asset types" not in names and "Payment methods" in names
    c = (await _new(client, "/api/clients", tenant, name="Pat", phone="+15550188"))["id"]
    await _new(client, "/api/orders", tenant, client_id=c, complaint="x", type_id=tid)
    await _switch(client, tenant, True)
    back = {i["label"]: i for i in await _layout(client, tenant, tid)}
    assert back["Device passcode"]["visible"] and back["Device passcode"]["require"] == "intake" and "of_item" not in back["Device passcode"]


async def test_a_job_with_an_item_keeps_it(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    c = (await _new(client, "/api/clients", tenant, name="Pat", phone="+15550199"))["id"]
    o = await _new(client, "/api/orders", tenant, client_id=c, complaint="x", device_passcode="4821", **NEW_ITEM)
    dev = o["device"]["id"]
    await client.put("/api/staff/company", json={"asset_one_open_ticket": True}, headers=tenant)
    await _switch(client, tenant, False)
    got = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert got["device"]["id"] == dev and got["device"]["serial"] == "SN-1" and got["device"]["has_passcode"]
    row = next(i for i in (await client.get("/api/orders", headers=tenant)).json()["items"] if i["id"] == o["id"])
    assert row["device"]["model"] == "iPhone 14"
    # its sticker still opens the job, and a copy stays about the same item, whatever the hidden rule says
    hit = (await client.post("/api/scan/resolve", json={"code": "SN-1"}, headers=tenant)).json()
    assert hit["open_order"]["id"] == o["id"]
    copy = await _new(client, "/api/orders", tenant, client_id=c, device_id=dev, complaint="same again")
    assert copy["device"]["id"] == dev
    assert (await db.execute(select(func.count()).select_from(Order).where(Order.device_id == dev))).scalar() == 2
    # nothing was changed or removed
    d = (await db.execute(select(Device).where(Device.id == dev))).scalar_one()
    assert (d.brand, d.model, d.serial) == ("Apple", "iPhone 14", "SN-1") and await _items(db, org) == 1
    await _switch(client, tenant, True)
    assert (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()["device"]["id"] == dev


async def test_several_items_per_job_is_off_but_what_is_there_stays(client, tenant):
    await client.put("/api/staff/company", json={"industry_template": "tools"}, headers=tenant)
    await client.put("/api/staff/company", json={"multi_asset_jobs": True}, headers=tenant)
    o = await _new(client, "/api/orders", tenant, complaint="x", **NEW_ITEM)
    url = f"/api/orders/{o['id']}/items"
    assert (await client.get(url, headers=tenant)).json()["enabled"]
    await _new(client, url, tenant, label="Saw")
    await _switch(client, tenant, False)
    got = (await client.get(url, headers=tenant)).json()
    assert not got["enabled"] and len(got["items"]) == 2
    assert (await client.post(url, json={"label": "Drill"}, headers=tenant)).status_code == 409
    fresh = await _new(client, "/api/orders", tenant, complaint="y")
    assert (await client.get(f"/api/orders/{fresh['id']}/items", headers=tenant)).json()["items"] == []
    await _switch(client, tenant, True)
    assert (await client.get(url, headers=tenant)).json()["enabled"]        # its own switch was never touched


async def test_an_inquiry_becomes_a_job_without_an_item(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    asked = {"name": "Ana", "phone": "+15550142", "inquiry": "Screen is cracked", "device_brand": "Apple",
             "device_model": "iPhone 14", "serial": "SN-9"}
    lead = (await _new(client, "/api/leads", tenant, **asked))["id"]
    plain = (await _new(client, "/api/leads", tenant, name="Bo", inquiry="Fix the hem"))["id"]
    await _switch(client, tenant, False)
    won = (await client.post(f"/api/leads/{lead}/convert", headers=tenant)).json()
    job = (await client.get(f"/api/orders/{won['order_id']}", headers=tenant)).json()
    assert job["device"] is None and job["complaint"] == "Screen is cracked\nItem: Apple iPhone 14 SN-9"
    won = (await client.post(f"/api/leads/{plain}/convert?is_estimate=true", headers=tenant)).json()
    assert (await client.get(f"/api/orders/{won['order_id']}", headers=tenant)).json()["complaint"] == "Fix the hem"
    assert await _items(db, org) == 0
    await _switch(client, tenant, True)
    again = (await _new(client, "/api/leads", tenant, **{**asked, "phone": "+15550143"}))["id"]
    won = (await client.post(f"/api/leads/{again}/convert", headers=tenant)).json()
    assert won["device_id"] and await _items(db, org) == 1


async def test_an_appointment_becomes_a_job(client, tenant):
    await _type(client, tenant)
    await _switch(client, tenant, False)
    c = (await _new(client, "/api/clients", tenant, name="Appt", phone="+15550177"))["id"]
    a = await _new(client, "/api/appointments", tenant, client_id=c, scheduled_for="2030-03-04T10:00:00", note="Fitting")
    await _new(client, f"/api/appointments/{a['id']}/to-order?record=work_order", tenant)


async def test_online_booking_asks_for_no_item(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    org.appointment_enabled, org.industry_template = True, "auto"
    await db.commit()
    url = f"/api/public/appointment/{org.id}"
    assert (await client.get(url)).json()["identifier"]["kind"] == "vin"
    await _switch(client, tenant, False)
    page = (await client.get(url)).json()
    assert page["identifier"] is None and page["asset_label"] is None
    # a page left open since before still books; what it sends about the item is left out
    r = await client.post(f"{url}/request", json={"name": "Sam", "phone": "+15550101", "issue": "Paint the door",
                                                  "identifier": "1HGCM82633A004352"})
    assert r.status_code == 201, r.text
    lead = (await db.execute(select(Lead).where(Lead.id == r.json()["lead_id"]))).scalar_one()
    assert "1HGCM" not in lead.inquiry


async def test_self_check_in_asks_for_no_item(client, tenant, db):
    s = await _setup(client, tenant)
    r = await client.post("/api/forms/entity-fields", json={"entity_type": "device", "field_label": "Color code",
                                                           "field_type": "text", "required": True}, headers=tenant)
    from backend.models import CustomField
    f = (await db.execute(select(CustomField).where(CustomField.id == r.json()["id"]))).scalar_one()
    f.ask_at_checkin = True
    await db.commit()
    url = f"/api/public/checkin/{s['token']}"
    assert [x["label"] for x in (await client.get(url)).json()["form"]["device_fields"]] == ["Color code"]
    await _switch(client, tenant, False)
    form = (await client.get(url)).json()["form"]
    assert form["asset_label"] is None and form["reading"] is None
    assert form["groups"] == form["fields"] == form["device_fields"] == []
    assert [x["label"] for x in form["job_types"][0]["fields"]] == ["Noise when braking"]     # the job's own stay
    for n, body in enumerate((  # the page as it is now, and one left open since before
            {"name": "Sam", "job_type_id": s["type_id"], "issue": "Hem", "answers": {s["field_key"]: "Squeal"},
             "signature": SIG, "agree": True}, _body(s))):
        got = await client.post(url, json={**body, "phone": f"+1 555 014 220{n}"})
        assert got.status_code == 201, got.text
        c = (await db.execute(select(Checkin).order_by(Checkin.queue_no.desc()))).scalars().first()
        assert c.identifier_value is None and c.asset_group is None and c.reading_kind is None
        won = await client.post(f"/api/checkins/{c.id}/convert", headers=tenant)
        assert won.status_code == 200, won.text
        assert (await client.get(f"/api/orders/{won.json()['order_id']}", headers=tenant)).json()["device"] is None
    assert await _items(db, (await _me(client, tenant))["org_id"]) == 0


async def test_checked_in_before_and_converted_after(client, tenant, db):
    s = await _setup(client, tenant)
    assert (await client.post(f"/api/public/checkin/{s['token']}",
                              json=_body(s, answers={s["field_key"]: "Squeal", "make": "Honda", "model": "Accord"}))).status_code == 201
    await _switch(client, tenant, False)
    c = (await db.execute(select(Checkin))).scalars().one()
    won = (await client.post(f"/api/checkins/{c.id}/convert", headers=tenant)).json()
    job = (await client.get(f"/api/orders/{won['order_id']}", headers=tenant)).json()
    assert job["device"] is None and "Item: Honda Accord 1HGCM82633A004352" in job["complaint"]


async def test_a_plan_is_sold_to_the_customer_and_covers_their_jobs(client, tenant, db):
    svc = (await _new(client, "/api/catalog/services", tenant, name="Visit", price=80))["id"]
    plan = await _new(client, "/api/memberships/plans", tenant, name="Home care", price_yearly=300,
                      items=[{"kind": "service", "service_id": svc, "qty": 1}])
    c, other = [(await _new(client, "/api/clients", tenant, name=n, phone=p))["id"]
                for n, p in (("Member", "+15550111"), ("Not", "+15550112"))]
    sale = {"plan_id": plan["id"], "client_id": c, "billing": "yearly"}
    await _switch(client, tenant, False)
    m = await _new(client, "/api/memberships", tenant, **sale)
    assert m["device_id"] is None and m["asset"] == ""
    assert (await client.post("/api/memberships", json=sale, headers=tenant)).status_code == 409

    async def visit(who):
        oid = (await _new(client, "/api/orders", tenant, client_id=who, complaint="x"))["id"]
        await _new(client, f"/api/orders/{oid}/lines", tenant, description="Visit", kind="service", ref_id=svc,
                   line_type="labour", qty=1, unit_price=80)
        return (await client.get(f"/api/orders/{oid}", headers=tenant)).json(), \
            (await client.get(f"/api/memberships/order/{oid}", headers=tenant)).json()
    job, plans = await visit(c)
    assert job["total"] == 0 and [p["id"] for p in plans["plans"]] == [m["id"]] and plans["offer"] is None
    assert (await visit(c))[0]["total"] == 80          # the one included visit is used
    job, plans = await visit(other)
    assert job["total"] == 80 and plans["plans"] == []
    # with items kept again, a plan covers the item it is on, as always
    await _switch(client, tenant, True)
    assert (await visit(c))[1]["plans"] == []


async def test_item_on_a_contact_is_untouched(client, tenant, db):
    c = (await _new(client, "/api/clients", tenant, name="Pat", phone="+15550199"))["id"]
    a = await _new(client, "/api/assets", tenant, owner_type="client", client_id=c, brand="DeWalt", serial="D-1")
    await _switch(client, tenant, False)
    # integrations may still read and add items
    assert (await client.get(f"/api/assets/{a['id']}", headers=tenant)).status_code == 200
    assert (await db.execute(select(Client.name).join(Device, Device.client_id == Client.id).where(
        Device.id == a["id"]))).scalar_one() == "Pat"


async def test_messages_and_print_fields_say_nothing_about_items(client, tenant, db):
    from backend.services.message_vars import render_for_order
    org = (await _me(client, tenant))["org_id"]
    with_item = await _new(client, "/api/orders", tenant, complaint="x", **NEW_ITEM)
    without = await _new(client, "/api/orders", tenant, complaint="x")
    text = "Your {Asset Brand} {Asset Model} is ready. Serial: {Asset Serial Number}. The {device} waits."

    async def say(job):
        o = (await db.execute(select(Order).where(Order.id == job["id"]))).scalar_one()
        docs = {"{Asset Brand}": "Apple", "{Asset Model}": "iPhone 14", "{Asset Serial Number}": "SN-1"}
        return (await render_for_order(db, org, o, text, doc_vars=docs))[0]
    full = "Your Apple iPhone 14 is ready. Serial: SN-1. The Apple iPhone 14 waits."
    assert await say(with_item) == full

    async def offered():
        return str((await client.get("/api/notifications/variables", headers=tenant)).json()) \
            + str((await client.get("/api/documents/templates", headers=tenant)).json()["variable_groups"])
    assert "{Asset Model}" in await offered() and "{device}" in await offered()
    await _switch(client, tenant, False)
    assert await say(with_item) == full
    assert await say(without) == "Your order is ready. The order waits."
    assert "{Asset" not in await offered() and "{device}" not in await offered()
