"""The create form's rules on the server: a new job needs a customer unless the shop said otherwise,
unlock codes go to the item's locked field, an estimate can be approved once it is sent, and the
customer's history shows only what the person booking in may see."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.models import Client, CustomField, Device, Order, Organisation, StaffNotification
from backend.services import locked_codes
from backend.services.dates import now_utc

pytestmark = pytest.mark.asyncio


async def _type(client, H):
    return (await client.get("/api/forms/types", headers=H)).json()["items"][0]["id"]


async def _person(client, H, name="Asha"):
    return (await client.post("/api/clients", json={"name": name, "phone": "+14165550100"}, headers=H)).json()["id"]


async def _layout(client, H, tid):
    return (await client.get(f"/api/forms/layout?form=order&type_id={tid}", headers=H)).json()


async def _set_customer(client, H, tid, required):
    items = [{"ref": i["ref"], "visible": i["visible"], "required": required if i["ref"] == "sys:client" else i["require"]}
             for i in (await _layout(client, H, tid))["items"]]
    assert (await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": items}, headers=H)).status_code == 200


async def _org(db):
    return (await db.execute(select(Organisation).order_by(Organisation.created_at.desc()))).scalars().first()


# ── A new job needs a customer ───────────────────────────────────────────────
async def test_a_new_job_needs_a_customer_by_default(client, tenant):
    tid = await _type(client, tenant)
    for est in (False, True):
        r = await client.post("/api/orders", json={"type_id": tid, "complaint": "No power", "is_estimate": est}, headers=tenant)
        assert r.status_code == 422 and r.json()["detail"] == "Choose a customer first, or add a new one."
    cid = await _person(client, tenant)
    assert (await client.post("/api/orders", json={"type_id": tid, "client_id": cid}, headers=tenant)).status_code == 201


async def test_a_shop_can_make_the_customer_optional_for_one_job_type(client, tenant):
    tid = await _type(client, tenant)
    other = (await client.post("/api/forms/types", json={"name": "Bench work"}, headers=tenant)).json()["id"]
    await _set_customer(client, tenant, other, "")
    assert (await client.post("/api/orders", json={"type_id": other}, headers=tenant)).status_code == 201
    assert (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).status_code == 422


async def test_a_form_saved_before_the_rule_keeps_its_choice(client, tenant, db):
    from backend.models import FormLayout
    tid = await _type(client, tenant)
    db.add(FormLayout(org_id=(await _org(db)).id, entity="order", type_id=tid, data=[
        {"ref": "sys:complaint", "visible": True, "required": ""}]))
    await db.commit()
    assert (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).status_code == 201


async def test_the_shops_own_item_needs_no_customer(client, tenant, db):
    tid = await _type(client, tenant)
    dev = Device(org_id=(await _org(db)).id, owner_type="company", brand="Apple", model="iPhone 12", serial="LOANER1")
    db.add(dev)
    await db.commit()
    assert (await client.post("/api/orders", json={"type_id": tid, "device_id": dev.id}, headers=tenant)).status_code == 201


async def test_an_item_on_file_brings_its_owner(client, tenant):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_serial": "SN-77", "asset_brand": "Dell"}, headers=tenant)
    r = await client.post("/api/orders", json={"type_id": tid, "asset_serial": "SN-77", "is_estimate": True}, headers=tenant)
    assert r.status_code == 201 and r.json()["client"]["id"] == cid


async def test_a_copy_is_a_new_job_and_an_old_one_still_works(client, tenant):
    tid = await _type(client, tenant)
    await _set_customer(client, tenant, tid, "")
    oid = (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).json()["id"]
    await _set_customer(client, tenant, tid, "intake")
    r = await client.post(f"/api/orders/{oid}/duplicate", json={}, headers=tenant)
    assert r.status_code == 422 and "need a customer" in r.json()["detail"]
    # the job saved without one still opens, saves and closes
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).status_code == 200
    assert (await client.patch(f"/api/orders/{oid}/notes", json={"tech_notes": "ok"}, headers=tenant)).status_code == 200
    assert (await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=tenant)).status_code == 200


async def test_a_shop_that_was_here_first_gets_notice(client, tenant, db):
    from backend.services.customer_rule import KIND, send_notices
    tid = await _type(client, tenant)
    org = await _org(db)
    org.customer_rule_from = now_utc().date() + timedelta(days=14)
    await db.commit()
    lay = await _layout(client, tenant, tid)
    assert lay["customer_required_from"] == org.customer_rule_from.isoformat()
    assert (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).status_code == 201
    assert await send_notices(db) >= 1
    told = (await db.execute(select(StaffNotification).where(StaffNotification.kind == KIND,
                                                             StaffNotification.org_id == org.id))).scalars().all()
    assert len(told) == 1 and "need a customer" in told[0].title
    assert await send_notices(db) == 0          # once
    # changing something else on the form, without a word about Customer, doesn't opt out of the rule
    await _set_customer(client, tenant, tid, None)
    assert (await _layout(client, tenant, tid))["customer_required_from"]
    org.customer_rule_from = now_utc().date() - timedelta(days=1)
    await db.commit()
    lay = await _layout(client, tenant, tid)
    assert lay["customer_required_from"] is None
    assert next(i for i in lay["items"] if i["ref"] == "sys:client")["require"] == "intake"
    assert (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).status_code == 422


async def test_optional_chosen_during_the_notice_stays_after_the_start_date(client, tenant, db):
    tid = await _type(client, tenant)
    org = await _org(db)
    org.customer_rule_from = now_utc().date() + timedelta(days=14)
    await db.commit()
    await _set_customer(client, tenant, tid, "")            # what the notice tells the owner to do
    assert (await _layout(client, tenant, tid))["customer_required_from"] is None
    org.customer_rule_from = now_utc().date() - timedelta(days=1)
    await db.commit()
    assert (await client.post("/api/orders", json={"type_id": tid}, headers=tenant)).status_code == 201


# ── A new customer is saved with the job, or not at all ──────────────────────
async def _names(client, H):
    return [c["name"] for c in (await client.get("/api/clients", headers=H)).json()["items"]]


async def test_a_new_customer_is_saved_with_the_job(client, tenant, db):
    tid = await _type(client, tenant)
    who = {"name": "Meera Nair", "phone": "+14165550177", "email": "meera@example.com"}
    H = {**tenant, "Idempotency-Key": "job-1"}
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": who, "asset_serial": "N1", "is_estimate": True}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["client"]["name"] == "Meera Nair"
    from backend.models import AuditLog
    logged = (await db.execute(select(AuditLog).where(AuditLog.entity_id == r.json()["client"]["id"]))).scalars().all()
    assert [x.action for x in logged] == ["client.created"]      # the contact has its own activity row
    again = await client.post("/api/orders", json={"type_id": tid, "new_client": who, "asset_serial": "N1", "is_estimate": True}, headers=H)
    assert again.json()["id"] == r.json()["id"] and await _names(client, tenant) == ["Meera Nair"]


async def test_a_refused_job_leaves_no_customer_behind(client, tenant):
    tid = await _type(client, tenant)
    who = {"name": "Meera Nair", "phone": "+14165550177"}
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": who, "asset_serial": "N1",
                                               "device_passcode": "9" * 65}, headers=tenant)
    assert r.status_code == 422 and await _names(client, tenant) == []


async def test_a_new_customer_follows_the_rules_of_adding_one(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    who = {"name": "Meera Nair", "phone": "(416) 555-0100"}
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "new_client": who}, headers=tenant)
    assert r.status_code == 422
    (await _org(db)).prohibit_dup_phone = True
    await db.commit()
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": who}, headers=tenant)
    assert r.status_code == 409
    assert r.json()["detail"]["about"] == "customer" and r.json()["detail"]["existing_id"] == cid
    from backend.tests.test_sec_e_scope import _person as _staff
    from backend.tests.test_sec_e_scope import _role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "NoAdd", permissions={"can_create_tickets": True, "can_create_clients": False})
    _, kim, _ = await _staff(client, db, org, loc, rid, "Kim")
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": {"name": "X", "phone": "+14165550199"}}, headers=kim)
    assert r.status_code == 403


FULL = {"name": "Nair Co", "phone": "+14165550177", "email": "n@example.com", "client_type": "company", "addr_street": "12 High St",
        "addr_city": "Pune", "addr_region": "MH", "addr_postcode": "411001", "addr_country": "IN", "source": "Referral",
        "loyalty_tier": "gold", "discount_card": "D-9", "notes": "Gate 4", "currency_code": "INR"}


async def test_the_full_contact_form_is_saved_with_the_job_as_contacts_saves_it(client, tenant, db):
    tid = await _type(client, tenant)
    f = await client.post("/api/forms/entity-fields", json={"entity_type": "client", "field_label": "VAT group", "field_type": "text"}, headers=tenant)
    assert f.status_code == 201, f.text
    full, H = {**FULL, "custom_data": {f.json()["field_key"]: "Standard"}}, {**tenant, "Idempotency-Key": "job-full"}
    job = {"type_id": tid, "new_client": full, "asset_serial": "N1"}
    r = await client.post("/api/orders", json=job, headers=H)
    assert r.status_code == 201, r.text
    assert (await client.post("/api/orders", json=job, headers=H)).json()["id"] == r.json()["id"]
    alone = await client.post("/api/clients", json={**full, "phone": "+14165550188", "email": "o@example.com"}, headers=tenant)
    db.expire_all()
    rows = (await db.execute(select(Client).where(Client.name == "Nair Co"))).scalars().all()
    assert len(rows) == 2
    skip = {"id", "phone", "email", "created_at", "updated_at"}
    ours, theirs = sorted(rows, key=lambda c: c.id == alone.json()["id"])
    diff = [c.key for c in Client.__table__.columns if c.key not in skip and getattr(ours, c.key) != getattr(theirs, c.key)]
    assert [k for k in diff if "token" not in k and "number" not in k] == []
    assert ours.address and ours.addr_city == "Pune" and ours.notes == "Gate 4" and ours.custom_data == full["custom_data"]


async def test_the_full_contact_form_keeps_the_shops_rules_and_is_all_or_nothing(client, tenant):
    tid = await _type(client, tenant)
    f = await client.post("/api/forms/entity-fields", json={"entity_type": "client", "field_label": "VAT group", "field_type": "text", "required": True}, headers=tenant)
    key = f.json()["field_key"]
    lay = (await client.get("/api/forms/layout?form=client", headers=tenant)).json()["items"]
    items = [{"ref": i["ref"], "visible": True, "required": "intake" if i["ref"] == "sys:source" else i["require"]} for i in lay]
    assert (await client.put("/api/forms/layout", json={"form": "client", "items": items}, headers=tenant)).status_code == 200
    ok = {**FULL, "custom_data": {key: "Standard"}}
    for who, extra in [({**ok, "source": None}, {}), ({**ok, "custom_data": {}}, {}), (ok, {"device_passcode": "9" * 65}), ({**ok, "client_type": None}, {})]:
        r = await client.post("/api/orders", json={"type_id": tid, "new_client": who, "asset_serial": "N1", **extra}, headers=tenant)
        assert r.status_code == 422, r.text
        alone = await client.post("/api/clients", json=who, headers=tenant) if not extra else None
        if alone is not None:
            assert alone.status_code == 422
            if who["client_type"]:
                told, own = r.json()["detail"], alone.json()["detail"]
                assert told["about"] == "customer" and told["message"] == (own["message"] if isinstance(own, dict) else own)
        assert await _names(client, tenant) == []
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": ok, "asset_serial": "N1"}, headers=tenant)
    assert r.status_code == 201, r.text


PERSON = {"name": "Rohan Mehta", "phone": "+14165550123", "add_key": "web-1"}


@pytest.mark.parametrize("no_twice", [False, True])
@pytest.mark.parametrize("first,then", [("contact", "contact"), ("contact", "job"), ("job", "contact"), ("job", "job")])
async def test_someone_sent_again_after_a_lost_reply_is_one_contact_with_the_new_details(client, tenant, db, no_twice, first, then):
    tid = await _type(client, tenant)
    if no_twice:
        assert (await client.put("/api/staff/company", json={"prohibit_dup_phone": True}, headers=tenant)).status_code == 200

    async def send(how, who, n):
        H = {**tenant, "Idempotency-Key": f"try-{n}"}       # another form, or changed since: another request
        r = await (client.post("/api/clients", json=who, headers=H) if how == "contact"
                   else client.post("/api/orders", json={"type_id": tid, "new_client": who, "asset_serial": f"N{n}"}, headers=H))
        assert r.status_code == 201, r.text
        return r.json()["id"] if how == "contact" else r.json()["client"]["id"]
    a = await send(first, {**PERSON, "notes": "Gate 4"}, 1)
    b = await send(then, {**PERSON, "email": "r@example.com", "addr_city": "Pune", "notes": ""}, 2)
    assert a == b and await _names(client, tenant) == ["Rohan Mehta"]
    db.expire_all()
    c = (await db.execute(select(Client).where(Client.id == a))).scalar_one()
    assert (c.email, c.addr_city, c.notes) == ("r@example.com", "Pune", "Gate 4") and "Pune" in c.address


async def test_the_key_of_someone_added_never_reaches_anyone_else(client, tenant, db):
    a = await client.post("/api/clients", json=PERSON, headers=tenant)
    other = await client.post("/api/clients", json={**PERSON, "name": "Zoe Hart", "phone": "+14165550888"}, headers=tenant)
    from backend.tests.test_sec_e_scope import _person as _staff
    from backend.tests.test_sec_e_scope import _role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    _, kim, _ = await _staff(client, db, org, loc, await _role(db, org, "Desk", permissions={"can_create_clients": True}), "Kim")
    theirs = await client.post("/api/clients", json={**PERSON, "notes": "Mine"}, headers=kim)
    assert len({r.json()["id"] for r in (a, other, theirs)}) == 3
    refused = await client.post("/api/clients", json={"name": "Lee", "phone": "+14165550999", "add_key": "web-2", "addr_country": "Nowhere"}, headers=tenant)
    assert refused.status_code == 422
    assert (await client.post("/api/clients", json={"name": "Lee", "phone": "+14165550999", "add_key": "web-2"}, headers=tenant)).status_code == 201


async def test_a_required_address_is_filled_in_by_any_of_its_parts(client, tenant):
    tid = await _type(client, tenant)
    lay = (await client.get("/api/forms/layout?form=client", headers=tenant)).json()["items"]
    items = [{"ref": i["ref"], "visible": True, "required": "intake" if i["ref"] == "sys:address" else i["require"]} for i in lay]
    assert (await client.put("/api/forms/layout", json={"form": "client", "items": items}, headers=tenant)).status_code == 200
    for n, (part, ok) in enumerate([({}, False), ({"addr_city": "  "}, False), ({"addr_street": "12 High St"}, True), ({"addr_city": "Pune"}, True), ({"address": "12 High St"}, True)]):
        who = {"name": f"P{n}", "phone": f"+1416555020{n}", **part}
        r = await client.post("/api/clients", json=who, headers=tenant)
        assert r.status_code == (201 if ok else 422), (part, r.text)
        if "address" not in part:
            r = await client.post("/api/orders", json={"type_id": tid, "new_client": {**who, "phone": f"+1416555030{n}"}, "asset_serial": f"N{n}"}, headers=tenant)
            assert r.status_code == (201 if ok else 422), (part, r.text)


async def test_the_public_api_takes_no_new_customer_on_a_job():
    from backend.routers import v1
    assert set(v1.OrderIn.model_fields) == {"client_id", "location_id", "complaint", "assigned_to_id", "duration_min"}
    assert v1.OrderIn.model_config["extra"] == "forbid"
    assert set(v1.ContactIn.model_fields) == {"name", "phone", "email", "address", "client_type"}


# ── Unlock codes ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("label,secret", [
    ("Passcode", True), ("Device passcode", True), ("Login password", True), ("Pattern lock", True), ("PIN", True),
    ("Screen lock", True), ("Phone PIN", True), ("Charging pin", False), ("Lock removed", False), ("Wheel lock key", False),
    ("Accessories received", False), ("Block heater", False)])
async def test_which_fields_ask_for_an_unlock_code(label, secret):
    assert locked_codes.is_code_field(label, "text") is secret
    assert locked_codes.is_code_field(label, "bool") is False and locked_codes.is_code_field(label, "select") is False


async def test_no_new_readable_passcode_fields(client, tenant):
    tid = await _type(client, tenant)
    body = {"field_label": "Passcode", "field_type": "text"}
    r = await client.post(f"/api/forms/types/{tid}/fields", json=body, headers=tenant)
    assert r.status_code == 422 and "locked field" in r.json()["detail"]
    f = (await client.post(f"/api/forms/types/{tid}/fields", json={**body, "field_label": "Case colour"}, headers=tenant)).json()
    assert (await client.put(f"/api/forms/fields/{f['id']}", json=body, headers=tenant)).status_code == 422
    sugg = {s["label"] for s in (await _layout(client, tenant, tid))["suggestions"]}
    assert not {s for s in sugg if locked_codes.is_code_field(s, "text")}


async def _old_field(db, tid, label="Passcode", key="passcode_0", required=False):
    f = CustomField(org_id=(await _org(db)).id, type_id=tid, entity_type="order", field_key=key, field_label=label,
                    field_type="text", required=required, sort_order=0)
    db.add(f)
    await db.commit()
    return f


async def test_a_code_typed_in_a_shops_old_field_is_locked_on_the_item(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _old_field(db, tid, required=True)
    f = next(x for x in (await client.get(f"/api/forms/types/{tid}/fields", headers=tenant)).json()["items"] if x["field_key"] == "passcode_0")
    assert f["locked_code"] is True
    base = {"type_id": tid, "client_id": cid, "asset_brand": "Apple", "asset_serial": "S1"}
    assert (await client.post("/api/orders", json=base, headers=tenant)).status_code == 422      # still required
    o = (await client.post("/api/orders", json={**base, "custom_data": {"passcode_0": "xy-4821", "note": "a"}}, headers=tenant)).json()
    assert o["custom_data"] == {"note": "a"} and "xy-4821" not in str(o) and o["device"]["has_passcode"]
    look = await client.get(f"/api/assets/{o['device']['id']}/passcode", headers=tenant)
    assert look.json()["passcode"] == "xy-4821"
    # the same on an open job, and through the locked field itself
    r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"passcode_0": "zz-99"}}, headers=tenant)
    assert r.json()["custom_data"] == {"note": "a"}
    assert (await client.get(f"/api/assets/{o['device']['id']}/passcode", headers=tenant)).json()["passcode"] == "zz-99"
    r = await client.post("/api/orders", json={**base, "asset_serial": "S2", "device_passcode": "00-11"}, headers=tenant)
    assert r.status_code == 201


async def test_codes_saved_before_move_to_the_item_and_none_is_lost(client, tenant, db):
    from backend.services import crypto
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _old_field(db, tid)
    first = (await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_serial": "S1", "asset_brand": "Apple"}, headers=tenant)).json()
    org = await _org(db)
    dev = first["device"]["id"]
    rows = [Order(org_id=org.id, order_number=f"WO-9000{i}", client_id=cid, device_id=dev if i < 3 else None, status="new",
                  location_id=(await db.get(Order, first["id"])).location_id, public_token=f"t{i}", barcode=f"b{i}",
                  created_at=now_utc() - timedelta(days=i), custom_data={"passcode_0": code, "note": "n"})
            for i, code in ((1, "new-1"), (2, "old-2"), (3, "loose-3"))]
    db.add_all(rows)
    await db.commit()
    assert await locked_codes.sweep(db) == 2
    for o in rows:
        await db.refresh(o)
    assert rows[0].custom_data == {"note": "n"} and rows[1].custom_data == {"note": "n"}
    assert rows[2].custom_data["passcode_0"] == "loose-3"       # no item to lock it on: left where it was
    d = await db.get(Device, dev, populate_existing=True)
    assert crypto.decrypt(d.passcode_enc) == "new-1"
    assert locked_codes.earlier(d) == [{"code": "old-2", "label": "Passcode", "job": "WO-90002"}]
    assert await locked_codes.sweep(db) == 0


async def test_a_copy_does_not_carry_the_code(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    o = (await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_brand": "Apple", "is_estimate": True}, headers=tenant)).json()
    row = await db.get(Order, o["id"])
    row.custom_data = {"passcode_0": "ab-1", "note": "n"}
    await db.commit()
    copy = (await client.post(f"/api/orders/{o['id']}/duplicate", json={}, headers=tenant)).json()
    assert (await client.get(f"/api/orders/{copy['id']}", headers=tenant)).json()["custom_data"] == {"note": "n"}


# ── Estimates ────────────────────────────────────────────────────────────────
async def _estimate(client, H):
    tid, cid = await _type(client, H), await _person(client, H)
    o = (await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "is_estimate": True, "lines": [
        {"line_type": "labour", "kind": "service", "description": "Battery", "qty": 1, "unit_price": 50}]}, headers=H)).json()
    return o["id"], o["public_token"]


async def test_a_draft_estimate_cannot_be_approved_until_it_is_sent(client, tenant):
    oid, tok = await _estimate(client, tenant)
    page = (await client.get(f"/api/public/track/{tok}")).json()
    assert page["awaiting_approval"] is False
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "A"})
    assert r.status_code == 403
    await client.patch(f"/api/orders/{oid}/status", json={"status": "est_sent"}, headers=tenant)
    assert (await client.get(f"/api/public/track/{tok}")).json()["awaiting_approval"] is True
    assert (await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "A"})).status_code == 200


async def test_sending_an_estimate_marks_it_sent(client, tenant, monkeypatch):
    from backend.services import customer_messages as cm

    async def ok(*a, **k):
        return "sent", None
    monkeypatch.setattr(cm, "transport", ok)
    oid, _ = await _estimate(client, tenant)
    r = await client.post(f"/api/orders/{oid}/send-estimate", json={"channel": "sms"}, headers=tenant)
    assert r.json()["ok"] is True, r.text
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["status"] == "est_sent"


async def test_a_message_that_did_not_go_out_leaves_the_draft(client, tenant):
    oid, _ = await _estimate(client, tenant)
    r = await client.post(f"/api/orders/{oid}/send-estimate", json={"channel": "sms"}, headers=tenant)
    assert r.json()["ok"] is False
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["status"] == "est_draft"


async def _answerable(client, tok):
    return (await client.get(f"/api/public/track/{tok}")).json()["awaiting_approval"]


async def _status(client, H, oid, key=None):
    if key:
        assert (await client.patch(f"/api/orders/{oid}/status", json={"status": key}, headers=H)).status_code == 200
    return (await client.get(f"/api/orders/{oid}", headers=H)).json()["status"]


async def test_copying_the_link_shares_the_estimate(client, tenant):
    oid, tok = await _estimate(client, tenant)
    assert not await _answerable(client, tok)
    assert (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"] == tok
    assert await _status(client, tenant, oid) == "est_sent" and await _answerable(client, tok)


async def test_a_shared_estimate_stays_answerable_when_staff_move_it(client, tenant):
    for share in ("link", "status"):
        oid, tok = await _estimate(client, tenant)
        if share == "link":
            await client.post(f"/api/orders/{oid}/public-link", headers=tenant)
        else:
            await _status(client, tenant, oid, "est_sent")
        await _status(client, tenant, oid, "est_draft")
        assert await _answerable(client, tok), share


async def test_a_new_version_has_to_be_shared_again(client, tenant):
    oid, tok = await _estimate(client, tenant)
    await client.post(f"/api/orders/{oid}/public-link", headers=tenant)
    assert (await client.post(f"/api/orders/{oid}/estimate/revisions", json={}, headers=tenant)).status_code == 201
    assert not await _answerable(client, tok)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "A"})
    assert r.status_code == 403
    await client.post(f"/api/orders/{oid}/public-link", headers=tenant)
    assert await _answerable(client, tok)


async def test_an_estimate_from_before_the_release_stays_answerable(client, tenant, db):
    """crf01 marks every estimate there is as shared: its link may be out in ways nothing recorded."""
    oid, tok = await _estimate(client, tenant)
    (await db.get(Order, oid)).estimate_shared_revision = 1
    await db.commit()
    assert await _status(client, tenant, oid) == "est_draft" and await _answerable(client, tok)
    assert (await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "A"})).status_code == 200


async def test_the_link_in_a_message_shares_the_estimate(client, tenant, monkeypatch):
    from backend.services import customer_messages as cm

    async def ok(*a, **k):
        return "sent", None
    monkeypatch.setattr(cm, "transport", ok)
    oid, tok = await _estimate(client, tenant)
    await client.post(f"/api/orders/{oid}/thread", json={"body": "We are working on it"}, headers=tenant)
    assert not await _answerable(client, tok)
    r = await client.post(f"/api/orders/{oid}/thread", json={"body": f"Here it is: https://shop.test/track/{tok}"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert await _status(client, tenant, oid) == "est_sent" and await _answerable(client, tok)


async def test_a_message_template_with_the_link_shares_it_too(client, tenant, monkeypatch):
    from backend.services import notification_rules as nr

    async def sent(*a, **k):
        return "sent"
    monkeypatch.setattr(nr, "deliver_now", sent)
    oid, tok = await _estimate(client, tenant)
    r = await client.post(f"/api/orders/{oid}/notify", json={"channel": "sms", "body": f"https://shop.test/track/{tok}"}, headers=tenant)
    assert r.json()["ok"] is True
    assert await _status(client, tenant, oid) == "est_sent" and await _answerable(client, tok)


async def test_the_next_customer_has_to_be_sent_it_themselves(client, tenant, db):
    oid, tok = await _estimate(client, tenant)
    await client.post(f"/api/orders/{oid}/public-link", headers=tenant)
    r = await client.post("/api/clients", json={"name": "Rohan", "client_type": "person", "phone": "+14165550188"}, headers=tenant)
    r = await client.post(f"/api/orders/{oid}/customer", json={"client_id": r.json()["id"]}, headers=tenant)
    assert r.status_code == 200, r.text
    from backend.routers.public import _can_sign
    db.expunge_all()
    assert not await _can_sign(db, await db.get(Order, oid))
    new = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    assert new != tok and await _answerable(client, new)


@pytest.mark.parametrize("allowed,after", [("est_draft", "est_draft"), ("est_draft,est_sent", "est_sent"), ("est_sent", "est_sent")])
async def test_sharing_never_takes_the_answer_away(client, tenant, db, monkeypatch, allowed, after):
    from backend.services import customer_messages as cm

    async def ok(*a, **k):
        return "sent", None
    monkeypatch.setattr(cm, "transport", ok)
    made = [await _estimate(client, tenant) for _ in range(2)]
    (await _org(db)).oe_approval_statuses = allowed
    await db.commit()
    await client.post(f"/api/orders/{made[0][0]}/public-link", headers=tenant)
    assert (await client.post(f"/api/orders/{made[1][0]}/send-estimate", json={"channel": "sms"}, headers=tenant)).json()["ok"] is True
    for oid, tok in made:
        assert await _status(client, tenant, oid) == after and await _answerable(client, tok)


# ── Checklists and history ───────────────────────────────────────────────────
async def test_checklists_picked_on_the_form_go_on_with_the_job(client, tenant):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    t = (await client.post("/api/checklist-templates", json={"name": "Check-in", "steps": [
        {"title": "In", "sections": [{"title": "Look", "items": [{"label": "Powers on"}]}]}]}, headers=tenant)).json()
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "checklist_template_ids": [t["id"]]}, headers=tenant)
    assert r.status_code == 201
    got = (await client.get(f"/api/orders/{r.json()['id']}/checklists", headers=tenant)).json()["items"]
    assert [c["title"] for c in got] == ["Check-in"]
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "checklist_template_ids": ["nope"]}, headers=tenant)
    assert r.status_code == 404


async def test_history_names_past_work_and_what_is_covered(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    o = (await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_brand": "Apple", "asset_model": "MacBook", "lines": [
        {"line_type": "labour", "kind": "service", "description": "Battery replaced", "qty": 1, "unit_price": 50}]}, headers=tenant)).json()
    row = await db.get(Order, o["id"])
    row.warranty_until = now_utc().date() + timedelta(days=30)
    (await db.get(Client, cid)).watch_out = "Call before spending"
    await db.commit()
    h = (await client.get(f"/api/clients/{cid}/job-history", headers=tenant)).json()
    assert h["jobs"] == 1 and h["watch_out"] == "Call before spending"
    assert h["past_jobs"][0]["what"] == "Battery replaced" and h["past_jobs"][0]["item"] == "Apple MacBook"
    assert h["warranties"][0]["order_number"] == o["order_number"] and h["warranties"][0]["device_id"] == o["device"]["id"]


async def test_history_hides_money_and_other_peoples_jobs(client, tenant, db):
    from backend.tests.test_sec_e_scope import _person as _staff
    from backend.tests.test_sec_e_scope import _role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await client.post("/api/orders", json={"type_id": tid, "client_id": cid}, headers=tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own", permissions={"can_view_client_info": False})
    _, kim, _ = await _staff(client, db, org, loc, rid, "Kim")
    h = (await client.get(f"/api/clients/{cid}/job-history", headers=kim)).json()
    assert h["jobs"] == 0 and h["past_jobs"] == [] and h["balance"] is None
    assert (await client.get(f"/api/clients/{cid}/job-history", headers=tenant)).json()["jobs"] == 1


async def test_history_follows_the_role(client, tenant, db):
    from backend.tests.test_sec_e_scope import _person as _staff
    from backend.tests.test_sec_e_scope import _role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "lines": [
        {"line_type": "labour", "kind": "service", "description": "Battery", "qty": 1, "unit_price": 50}]}, headers=tenant)
    no = {"can_create_tickets": False, "can_create_estimates": False}
    rid = await _role(db, org, "NoPrices", permissions={**no, "can_view_client_info": True, "can_view_item_prices": False})
    _, kim, _ = await _staff(client, db, org, loc, rid, "Kim")
    h = (await client.get(f"/api/clients/{cid}/job-history", headers=kim)).json()
    assert h["jobs"] == 1 and h["past_jobs"][0]["total"] is None
    assert (await client.get(f"/api/clients/{cid}/job-history", headers=tenant)).json()["past_jobs"][0]["total"] == 50
    rid = await _role(db, org, "Neither", permissions={**no, "can_view_client_info": False})
    _, lee, _ = await _staff(client, db, org, loc, rid, "Lee")
    assert (await client.get(f"/api/clients/{cid}/job-history", headers=lee)).status_code == 403


async def test_another_shops_customer_is_not_found(client, tenant):
    assert (await client.get("/api/clients/nope/job-history", headers=tenant)).status_code == 404


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
async def test_a_new_customer_needs_a_real_name(client, tenant, db, name):
    tid = await _type(client, tenant)
    before = len(await _names(client, tenant))
    r = await client.post("/api/orders", json={"type_id": tid, "new_client": {"name": name, "phone": "+14165550177"}}, headers=tenant)
    assert r.status_code == 422, r.text
    assert len(await _names(client, tenant)) == before


async def test_the_form_calls_the_date_what_the_open_job_calls_it(client, tenant):
    tid = await _type(client, tenant)
    layout = await _layout(client, tenant, tid)
    assert next(i["label"] for i in layout["items"] if i["ref"] == "sys:scheduled_for") == "Booked for"
    items = [{"ref": i["ref"], "visible": i["visible"], "required": "intake" if i["ref"] == "sys:scheduled_for" else i["require"]} for i in layout["items"]]
    assert (await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": items}, headers=tenant)).status_code == 200
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": await _person(client, tenant)}, headers=tenant)
    assert r.status_code == 422 and r.json()["detail"] == "Fill in Booked for first."
