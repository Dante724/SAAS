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


# ── Work that straddles the switch ───────────────────────────────────────────
async def _plan(client, h, **over):
    svc = (await _new(client, "/api/catalog/services", h, name="Visit", price=80))["id"]
    plan = await _new(client, "/api/memberships/plans", h, name="Home care", price_yearly=300,
                      items=[{"kind": "service", "service_id": svc, "qty": 1}], **over)
    c = (await _new(client, "/api/clients", h, name="Member", phone="+15550111"))["id"]
    return svc, {"plan_id": plan["id"], "client_id": c, "billing": "yearly"}, c


async def _visit(client, h, who, svc, **line):
    oid = (await _new(client, "/api/orders", h, client_id=who, complaint="x"))["id"]
    await _line(client, h, oid, svc, **line)
    return oid


async def _line(client, h, oid, svc, **line):
    await _new(client, f"/api/orders/{oid}/lines", h, description="Visit", kind="service", ref_id=svc,
               line_type="labour", qty=1, unit_price=80, **line)


async def _total(client, h, oid):
    return (await client.get(f"/api/orders/{oid}", headers=h)).json()["total"]


async def _close(client, h, oid, done):
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": done}, headers=h)
    assert r.status_code == 200, r.text


async def test_a_plan_sold_for_an_item_covers_the_customer_while_off(client, tenant):
    svc, sale, c = await _plan(client, tenant)
    dev = (await _new(client, "/api/assets", tenant, owner_type="client", client_id=c, brand="DeWalt", serial="D-1"))["id"]
    m = await _new(client, "/api/memberships", tenant, device_id=dev, **sale)
    other = (await _new(client, "/api/clients", tenant, name="Not", phone="+15550112"))["id"]
    assert await _total(client, tenant, await _visit(client, tenant, c, svc)) == 80      # on: only that item's jobs
    await _switch(client, tenant, False)
    oid = await _visit(client, tenant, c, svc)
    got = (await client.get(f"/api/memberships/order/{oid}", headers=tenant)).json()
    assert await _total(client, tenant, oid) == 0 and [p["id"] for p in got["plans"]] == [m["id"]] and got["offer"] is None
    for body in (sale, {**sale, "device_id": dev}):
        assert (await client.post("/api/memberships", json=body, headers=tenant)).status_code == 409
    # the same limits, and nobody else's jobs
    assert await _total(client, tenant, await _visit(client, tenant, c, svc)) == 80
    assert await _total(client, tenant, await _visit(client, tenant, other, svc)) == 80
    # a job that has the item lists the plan once
    o = await _new(client, "/api/orders", tenant, client_id=c, device_id=dev, complaint="x")
    assert len((await client.get(f"/api/memberships/order/{o['id']}", headers=tenant)).json()["plans"]) == 1
    # another item doesn't make it a second plan
    more = (await _new(client, "/api/assets", tenant, owner_type="client", client_id=c, brand="DeWalt", serial="D-2"))["id"]
    assert (await client.post("/api/memberships", json={**sale, "device_id": more}, headers=tenant)).status_code == 409


@pytest.mark.parametrize("paused", [False, True])
async def test_cover_given_while_off_survives_switching_on(client, tenant, db, paused):
    from backend.models import Membership, MembershipUsage
    svc, sale, c = await _plan(client, tenant)
    done = await _closing_status(client, tenant)
    await _switch(client, tenant, False)
    m = await _new(client, "/api/memberships", tenant, **sale)
    oid = await _visit(client, tenant, c, svc)
    assert await _total(client, tenant, oid) == 0
    await _switch(client, tenant, True)
    if paused:         # a plan that isn't running covers nothing, as ever
        (await db.execute(select(Membership).where(Membership.id == m["id"]))).scalar_one().status = "paused"
        await db.commit()
    await _close(client, tenant, oid, done)
    assert await _total(client, tenant, oid) == (80 if paused else 0)
    used = (await db.execute(select(func.count()).select_from(MembershipUsage).where(MembershipUsage.order_id == oid))).scalar()
    assert used == (0 if paused else 1)


async def _dev(client, h, c, serial):
    return (await _new(client, "/api/assets", h, owner_type="client", client_id=c, brand="DeWalt", serial=serial))["id"]


async def _uses(db, oid):
    from backend.models import MembershipUsage
    return (await db.execute(select(func.count()).select_from(MembershipUsage).where(MembershipUsage.order_id == oid))).scalar()


async def _marks(db, oid):
    from backend.models import OrderLine
    rows = (await db.execute(select(OrderLine).where(OrderLine.order_id == oid).execution_options(populate_existing=True))).scalars()
    return [(ln.stock_draws or {}).get("client_plan") for ln in rows]


async def _tools(client, h):
    await client.put("/api/staff/company", json={"industry_template": "tools", "multi_asset_jobs": True}, headers=h)


@pytest.mark.parametrize("case", ["job has another item", "item added after", "item added and removed after"])
async def test_cover_given_while_off_is_not_about_an_item(client, tenant, db, case):
    await _tools(client, tenant)
    svc, sale, c = await _plan(client, tenant)
    done = await _closing_status(client, tenant)
    one, two = await _dev(client, tenant, c, "D-1"), await _dev(client, tenant, c, "D-2")
    m = await _new(client, "/api/memberships", tenant, device_id=one, **sale)
    oid = (await _new(client, "/api/orders", tenant, client_id=c, complaint="x",
                      **({"device_id": two} if case == "job has another item" else {})))["id"]
    await _switch(client, tenant, False)
    await _line(client, tenant, oid, svc)
    assert await _total(client, tenant, oid) == 0 and await _marks(db, oid) == [m["id"]]
    await _switch(client, tenant, True)
    if case != "job has another item":
        items = (await _new(client, f"/api/orders/{oid}/items", tenant, asset_id=two))["items"]
        if case.endswith("removed after"):
            assert (await client.delete(f"/api/orders/{oid}/items/{items[0]['id']}", headers=tenant)).status_code == 200
    await _close(client, tenant, oid, done)
    assert await _total(client, tenant, oid) == 0 and await _uses(db, oid) == 1


async def test_closed_reopened_and_closed_across_the_switch_counts_once(client, tenant, db):
    svc, sale, c = await _plan(client, tenant)
    done = await _closing_status(client, tenant)
    await _switch(client, tenant, False)
    await _new(client, "/api/memberships", tenant, **sale)
    oid = (await _new(client, "/api/orders", tenant, client_id=c, complaint="x"))["id"]
    start = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["status"]
    await _line(client, tenant, oid, svc)
    for on in (True, False, True):
        await _close(client, tenant, oid, done)
        assert await _total(client, tenant, oid) == 0 and await _uses(db, oid) == 1
        await _switch(client, tenant, on)
        await _close(client, tenant, oid, start)       # open again
    await _close(client, tenant, oid, done)
    assert await _total(client, tenant, oid) == 0 and await _uses(db, oid) == 1
    # the one included visit is used up
    await _switch(client, tenant, False)
    assert await _total(client, tenant, await _visit(client, tenant, c, svc)) == 80


async def test_the_note_on_a_covered_line_goes_no_further(client, tenant, db):
    svc, sale, c = await _plan(client, tenant)
    done = await _closing_status(client, tenant)
    other = (await _new(client, "/api/clients", tenant, name="Not", phone="+15550112"))["id"]
    await _switch(client, tenant, False)
    m = await _new(client, "/api/memberships", tenant, **sale)
    # an estimate is never covered, nor is the job it becomes
    est = (await _new(client, "/api/orders", tenant, client_id=c, complaint="x", is_estimate=True))["id"]
    await _line(client, tenant, est, svc)
    assert (await client.post(f"/api/orders/{est}/convert", headers=tenant)).status_code == 200
    assert await _marks(db, est) == [None] and await _total(client, tenant, est) == 80
    oid = await _visit(client, tenant, c, svc)
    assert await _marks(db, oid) == [m["id"]]
    copy = (await _new(client, f"/api/orders/{oid}/duplicate", tenant))["id"]
    assert await _marks(db, copy) == [None]
    # off, then on: the plan runs out of the customer's hands with the job
    await _switch(client, tenant, True)
    r = await client.post(f"/api/orders/{oid}/customer", json={"client_id": other}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _marks(db, oid) == [None] and await _total(client, tenant, oid) == 80
    assert (await client.post(f"/api/orders/{oid}/customer", json={"client_id": c}, headers=tenant)).status_code == 200
    await _close(client, tenant, oid, done)
    assert await _total(client, tenant, oid) == 80 and await _uses(db, oid) == 0


async def test_the_note_keeps_a_part_s_stock_journal(client, tenant):
    from backend.models import OrderLine
    from backend.services.memberships import CLIENT_PLAN, uncover
    line = OrderLine(stock_draws={"layers": [{"batch_id": "b", "location_id": "l", "qty": 1}], CLIENT_PLAN: "m"})
    uncover(line)
    assert line.stock_draws == {"layers": [{"batch_id": "b", "location_id": "l", "qty": 1}]}


async def _code_field(db, org, tid, label, key, **over):
    db.add(CustomField(org_id=org, entity_type="order", type_id=tid, field_key=key, field_label=label,
                       **{"field_type": "text", "required": True, **over}))
    await db.commit()


async def test_a_form_opened_before_the_switch(client, tenant, db):
    """What was typed about the item stays readable on the job; an unlock code is never dropped quietly."""
    org = (await _me(client, tenant))["org_id"]
    tid = await _type(client, tenant)
    await _code_field(db, org, tid, "PIN", "pin_9")
    await _switch(client, tenant, False)
    o = await _new(client, "/api/orders", tenant, type_id=tid, complaint="Broken", **NEW_ITEM, asset_color="Black")
    assert o["device"] is None and o["complaint"] == "Broken\nItem: Apple iPhone 14 SN-1 Black"
    before = (await db.execute(select(func.count()).select_from(Order))).scalar()
    for body in ({"device_passcode": "4821"}, {"custom_data": {"pin_9": "4821"}},
                 {"asset_custom_data": {"passcode": "4821"}},
                 {"device_passcode": "4821", "new_client": {"name": "Fresh", "phone": "+15550166"}}):
        r = await client.post("/api/orders", json={"type_id": tid, "complaint": "x", **body}, headers=tenant)
        assert r.status_code == 422 and "Reload" in r.text and "4821" not in r.text
    r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"pin_9": "4821"}}, headers=tenant)
    assert r.status_code == 422 and "Reload" in r.text
    assert (await db.execute(select(func.count()).select_from(Order))).scalar() == before
    assert (await db.execute(select(Client).where(Client.name == "Fresh"))).first() is None
    # with an item on the job, its code is locked on the item as always
    await _switch(client, tenant, True)
    have = (await _new(client, "/api/orders", tenant, complaint="x", **NEW_ITEM))["device"]["id"]
    await _switch(client, tenant, False)
    o = await _new(client, "/api/orders", tenant, type_id=tid, complaint="x", device_id=have, device_passcode="4821")
    assert o["device"]["has_passcode"] and o["complaint"] == "x"


async def test_check_in_never_asks_for_an_unlock_code_while_off(client, tenant, db):
    s = await _setup(client, tenant)
    org = (await _me(client, tenant))["org_id"]
    for label, key in (("Passcode", "code_1"), ("Gate unlock code", "gate_1")):
        await _code_field(db, org, s["type_id"], label, key, ask_at_checkin=True)
    url = f"/api/public/checkin/{s['token']}"

    async def asked():
        return {x["label"] for x in (await client.get(url)).json()["form"]["job_types"][0]["fields"]}
    assert {"Passcode", "Gate unlock code"} <= await asked()
    answers = {s["field_key"]: "Squeal", "code_1": "4821", "gate_1": "77"}
    # one waiting from before the switch, and one from a page still open after it
    assert (await client.post(url, json=_body(s, answers=answers))).status_code == 201
    await _switch(client, tenant, False)
    assert "Passcode" not in await asked() and "Gate unlock code" in await asked()
    for n, body in enumerate((answers, {k: v for k, v in answers.items() if k != "code_1"})):
        r = await client.post(url, json={**_body(s, answers=body), "phone": f"+1 555 014 330{n}"})
        assert r.status_code == 201, r.text
    for c in (await db.execute(select(Checkin).order_by(Checkin.queue_no))).scalars().all():
        won = await client.post(f"/api/checkins/{c.id}/convert", headers=tenant)
        assert won.status_code == 200, won.text
        await db.refresh(c)
        o = (await db.execute(select(Order).where(Order.id == won.json()["order_id"]))).scalar_one()
        assert "4821" not in f"{o.custom_data}{o.complaint}{c.answers}" and o.custom_data["gate_1"] == "77"
    first = (await db.execute(select(Checkin).order_by(Checkin.queue_no))).scalars().first()
    feed = (await client.get(f"/api/orders/{first.converted_order_id}/activity", headers=tenant)).text
    assert "unlock code from the check-in" in feed


@pytest.mark.parametrize("label,of_item", [
    ("Passcode", True), ("PIN", True), ("Pin code", True), ("Device passcode", True), ("Phone PIN", True), ("Password", True),
    ("Computer password", True), ("Login password", True), ("Screen lock", True), ("Pattern lock", True), ("Unlock code", True),
    ("Home screen passcode", True), ("iCloud password", True),
    ("Door unlock code", False), ("Gate unlock code 2", False), ("Alarm unlock code", False), ("Phone banking password", False),
    ("Wifi password", False), ("Wi-Fi password", False), ("Garage door password", False), ("Lockbox unlock code", False),
    ("Accessories", False), ("Charging pin", False)])
async def test_which_codes_go_with_the_item(client, tenant, db, label, of_item):
    from backend.services import locked_codes
    assert locked_codes.is_item_code_field(label, "text") is of_item
    assert not locked_codes.is_item_code_field(label, "bool")
    tid = await _type(client, tenant, asset="")
    await _code_field(db, (await _me(client, tenant))["org_id"], tid, label, "f_1")
    await _switch(client, tenant, False)
    field = next(i for i in await _layout(client, tenant, tid) if i["key"] == "f_1")
    assert bool(field.get("of_item")) is of_item and field["require"] == ("" if of_item else "intake")
    await _new(client, "/api/orders", tenant, 201 if of_item else 422, type_id=tid, complaint="x")
    body = {"type_id": tid, "complaint": "x", "custom_data": {"f_1": "77"}}
    if of_item:
        await _new(client, "/api/orders", tenant, 422, **body)
    else:
        assert (await _new(client, "/api/orders", tenant, **body))["custom_data"]["f_1"] == "77"
    await _new(client, f"/api/forms/types/{tid}/fields", tenant, 422 if of_item else 201, field_label=label, field_type="text")


async def test_no_blank_item_sticker(client, tenant):
    for name, kind, body in (("Sticker", "label", "<p>SN {Asset Serial Number}</p>"), ("Sheet", "work_order", "<p>{Order Number}</p>")):
        await _new(client, "/api/documents/templates", tenant, name=name, doc_type=kind, body_html=body, auto_print_on="create")
    with_item = await _new(client, "/api/orders", tenant, complaint="x", **NEW_ITEM)
    without = await _new(client, "/api/orders", tenant, complaint="x")

    async def printed(o):
        return [d["name"] for d in (await _new(client, f"/api/documents/auto-print/{o['id']}", tenant, 200))["docs"]]
    assert await printed(with_item) == await printed(without) == ["Sheet", "Sticker"]
    await _switch(client, tenant, False)
    assert await printed(with_item) == ["Sheet", "Sticker"] and await printed(without) == ["Sheet"]


async def test_a_form_customized_across_the_switch_keeps_the_item(client, tenant, db):
    tid = await _type(client, tenant)
    await _code_field(db, (await _me(client, tenant))["org_id"], tid, "Passcode", "code_1")
    before = [(i["ref"], i["visible"], i["require"]) for i in await _layout(client, tenant, tid)]

    async def save(rows):
        r = await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": [
            {"ref": i["ref"], "visible": True, "required": i["require"]} for i in rows]}, headers=tenant)
        assert r.status_code == 200, r.text
    await _switch(client, tenant, False)
    now = await _layout(client, tenant, tid)
    await save(now)                                       # with the hidden field sent back, blank
    await _switch(client, tenant, True)
    assert [(i["ref"], i["visible"], i["require"]) for i in await _layout(client, tenant, tid)] == before
    await save([i for i in now if not i.get("of_item")])      # opened while off, saved after switching on
    assert [(i["ref"], i["visible"], i["require"]) for i in await _layout(client, tenant, tid)] == before


async def test_a_job_sheet_says_nothing_about_an_item_it_has_not(client, tenant):
    from backend.routers.documents import DEFAULT_ESTIMATE_HTML
    with_item = await _new(client, "/api/orders", tenant, complaint="x", **NEW_ITEM)
    without = await _new(client, "/api/orders", tenant, complaint="x")
    rows = ("<table><tbody><tr><td><b>Serial</b></td><td>{Asset Serial Number}</td></tr>"
            "<tr><td>Cost</td><td>{Asset Cost}</td><td>Number</td><td>{Order Number}</td></tr></tbody></table>")

    async def sheet(o, body):
        return (await _new(client, "/api/documents/print-view", tenant, 200, body_html=body, doc_type="work_order", order_id=o["id"]))["html"]
    full = await sheet(with_item, rows)
    await _switch(client, tenant, False)
    assert await sheet(with_item, rows) == full and "SN-1" in full
    bare = await sheet(without, rows)
    assert "Serial" not in bare and "Cost" not in bare and "0.00" not in bare
    assert "Number" in bare and without["order_number"] in bare and bare.count("<td") == 4
    estimate = await sheet(without, DEFAULT_ESTIMATE_HTML)
    assert "Device" not in estimate and "Valid until" in estimate
    assert "Device" in await sheet(with_item, DEFAULT_ESTIMATE_HTML)


@pytest.mark.parametrize("cell,kept", [
    ("Device", False), ("<strong>Serial number:</strong>", False), ("<p>Asset / model</p>", False),
    ("ACME Repairs", True), ("<b>ACME</b><br>12 Main Street", True), ("<img src='https://x.test/l.png'>", True),
    ("<img src='https://x.test/l.png'> Device", True), ("<a href='https://x.test'>Device</a>", True), ("Device<br>Model", True),
    ("Items left over 90 days are recycled. Sign here: ____", True), ("Call us:", True), ("{Order Number}", True)])
async def test_only_the_items_own_label_leaves_the_sheet(cell, kept):
    from backend.routers.documents import _drop_item_cells
    row = f"<tr><td>{cell}</td><td>{{Asset Model}}</td><td>Total</td></tr>"
    out = _drop_item_cells(f"<table>{row}</table>")
    assert (f"<td>{cell}</td>" in out) is kept and "<td>Total</td>" in out and "{Asset" not in out
    alone = _drop_item_cells(f"<table><tr><td>{cell}</td><td>{{Asset Model}}</td></tr></table>")
    assert (cell in alone) is kept and ("<tr>" in alone) is kept
    # nor does the item's own cell go when the shop put more in it
    more = "<tr><td>Device</td><td>{Asset Model} Ask us about cases <img src='https://x.test/c.png'></td></tr>"
    assert _drop_item_cells(more) == more
