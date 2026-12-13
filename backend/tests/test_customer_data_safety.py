"""Customer details: what is returned, who may read it, and what a save may change.

1. The contact read returns the billing fields its form edits (tax ID, registration number,
   billing address), so a form never saves them back as blanks.
2. The message delivery log needs "See customer chats" and follows the caller's job and contact scope.
3. "View the client info": without it a contact shows its name and job details, not its contact
   details, money or notes; and a save from such a role never writes over the hidden values.
4. A photo removed from a job (or a recommendation removed) is no longer served on the customer's
   tracking or portal links.
5. Switching a teammate off ends their sessions, so switching them back on doesn't revive them.
"""
import base64
import uuid

import pytest
from sqlalchemy import select

from backend.models import Client, Employee, NotificationLog, Order, Organisation, Role
from backend.services.auth import hash_password

BILLING = {"tax_id": "TX-998877", "reg_no": "REG-4455", "billing_address": "1 Ledger Way, Springfield"}
HIDDEN_DETAILS = {"phone": "+1 647 555 0101", "email": "pat@example.test", "notes": "Gate code 4411",
                  "birthday": "1990-04-02", "discount_card": "CARD-77", **BILLING}


@pytest.fixture
async def shop(client, tenant, db):
    """The owner's headers plus a factory for staff with an explicit role."""
    org = (await db.execute(select(Organisation))).scalars().first()
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()

    async def staff(perms: dict, *, contact_scope: str = "all", order_scope: str = "all"):
        role = Role(org_id=org.id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                    perms_explicit=True, contact_scope=contact_scope, order_scope=order_scope)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@cds.test"
        emp = Employee(org_id=org.id, location_id=owner.location_id, role_id=role.id, name="Staff",
                       email=email, password_hash=hash_password("pw-staff-12345"), active=True)
        db.add(emp)
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}, emp

    async def new_client(name="C", **extra):
        r = await client.post("/api/clients", json={"name": name, **extra}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    return {"org": org, "org_id": org.id, "owner": owner, "staff": staff, "new_client": new_client}


async def _second_shop(client):
    email = f"other-{uuid.uuid4().hex[:8]}@cds.test"
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _stored(db, cid) -> Client:
    db.expire_all()
    return (await db.execute(select(Client).where(Client.id == cid))).scalar_one()


# ── 1. the billing fields come back, and a partial save keeps them ─────────────────────────────
async def test_contact_read_returns_the_billing_fields(client, tenant, shop):
    cid = await shop["new_client"]("Billing Co", client_type="company", **BILLING)
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    for k, v in BILLING.items():
        assert got[k] == v, k
    listed = (await client.get("/api/clients", params={"search": "Billing Co"}, headers=tenant)).json()["items"]
    assert listed and all(listed[0][k] == v for k, v in BILLING.items())


async def test_a_partial_save_keeps_the_billing_fields(client, tenant, shop, db):
    cid = await shop["new_client"]("Keep Co", **BILLING)
    r = await client.patch(f"/api/clients/{cid}", json={"custom_data": {}}, headers=tenant)
    assert r.status_code == 200, r.text
    c = await _stored(db, cid)
    assert (c.tax_id, c.reg_no, c.billing_address) == tuple(BILLING.values())


async def test_another_shop_cannot_read_the_billing_fields(client, shop):
    cid = await shop["new_client"]("Private Co", **BILLING)
    other = await _second_shop(client)
    assert (await client.get(f"/api/clients/{cid}", headers=other)).status_code == 404


# ── 2. the message delivery log ────────────────────────────────────────────────────────────────
async def _order(client, tenant, cid):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _log(db, org_id, *, order_id=None, client_id=None, body="Your repair is ready"):
    row = NotificationLog(org_id=org_id, channel="sms", order_id=order_id, client_id=client_id,
                          recipient="+1 647 555 0101", body=body, status="sent")
    db.add(row)
    await db.commit()
    return row.id


NO_CHATS = {"can_view_chats": False, "can_reply_customer": False, "can_manage_chats": False}


async def test_delivery_log_needs_the_chats_right(client, tenant, shop, db):
    cid = await shop["new_client"]("Logged")
    oid = await _order(client, tenant, cid)
    await _log(db, shop["org_id"], order_id=oid, client_id=cid)
    h, _ = await shop["staff"](NO_CHATS)
    r = await client.get("/api/notifications/log", headers=h)
    assert r.status_code == 403, r.text
    assert (await client.get("/api/notifications/log", params={"order_id": oid}, headers=h)).status_code == 403


async def test_delivery_log_with_the_right_lists_the_shops_messages(client, tenant, shop, db):
    cid = await shop["new_client"]("Logged")
    oid = await _order(client, tenant, cid)
    lid = await _log(db, shop["org_id"], order_id=oid, client_id=cid)
    h, _ = await shop["staff"]({"can_view_chats": True})
    r = await client.get("/api/notifications/log", headers=h)
    assert r.status_code == 200, r.text
    assert lid in {i["id"] for i in r.json()["items"]}
    r = await client.get("/api/notifications/log", params={"order_id": oid}, headers=h)
    assert r.status_code == 200 and lid in {i["id"] for i in r.json()["items"]}
    assert {i["order_id"] for i in r.json()["items"]} == {oid}


async def test_delivery_log_follows_contact_scope(client, tenant, shop, db):
    h, emp = await shop["staff"]({"can_view_chats": True}, contact_scope="own")
    mine = await shop["new_client"]("Mine", manager_id=emp.id)
    theirs = await shop["new_client"]("Theirs")
    my_log = await _log(db, shop["org_id"], client_id=mine)
    their_log = await _log(db, shop["org_id"], client_id=theirs)
    r = await client.get("/api/notifications/log", headers=h)
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert my_log in ids and their_log not in ids
    assert (await client.get("/api/notifications/log", params={"client_id": theirs}, headers=h)).status_code == 403


async def test_delivery_log_follows_job_scope(client, tenant, shop, db):
    h, emp = await shop["staff"]({"can_view_chats": True}, order_scope="own")
    cid = await shop["new_client"]("Job owner")
    oid = await _order(client, tenant, cid)
    owner_id = (await db.execute(select(Organisation.owner_id))).scalars().first()
    db.expire_all()
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.assigned_to_id = owner_id          # someone else's job
    await db.commit()
    lid = await _log(db, shop["org_id"], order_id=oid, client_id=cid)
    r = await client.get("/api/notifications/log", headers=h)
    assert r.status_code == 200, r.text
    assert lid not in {i["id"] for i in r.json()["items"]}
    assert (await client.get("/api/notifications/log", params={"order_id": oid}, headers=h)).status_code == 403


async def test_delivery_log_is_per_shop(client, shop, db):
    cid = await shop["new_client"]("Logged")
    lid = await _log(db, shop["org_id"], client_id=cid)
    other = await _second_shop(client)
    r = await client.get("/api/notifications/log", headers=other)
    assert r.status_code == 200
    assert lid not in {i["id"] for i in r.json()["items"]}


# ── 3. "View the client info" ──────────────────────────────────────────────────────────────────
NO_INFO = {"can_view_client_info": False, "can_create_clients": True}


async def test_without_client_info_a_contact_shows_its_name_not_its_details(client, shop):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"](NO_INFO)
    r = await client.get(f"/api/clients/{cid}", headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["name"] == "Pat Doe" and got["client_info_hidden"] is True
    for k in HIDDEN_DETAILS:
        assert got[k] is None, k
    assert got["balance"] is None and got["disc_services_value"] is None
    assert "devices" in got and "order_count" in got     # what a job needs stays


async def test_without_client_info_the_list_and_pickers_show_names_only(client, shop):
    await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"](NO_INFO)
    for params in ({"search": "Pat"}, {"q": "Pat"}):
        r = await client.get("/api/clients", params=params, headers=h)
        assert r.status_code == 200, r.text
        row = r.json()["items"][0]
        assert row["name"] == "Pat Doe" and row["phone"] is None and row["email"] is None
        assert row["client_info_hidden"] is True


async def test_with_client_info_the_details_show(client, shop):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"]({"can_view_client_info": True})
    got = (await client.get(f"/api/clients/{cid}", headers=h)).json()
    assert got["client_info_hidden"] is False
    for k, v in HIDDEN_DETAILS.items():
        assert got[k] == v, k


async def test_without_client_info_a_full_save_keeps_the_hidden_values(client, shop, db):
    """The PUT form sends every field; the hidden ones arrive blank and must not be written."""
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"](NO_INFO)
    shown = (await client.get(f"/api/clients/{cid}", headers=h)).json()
    body = {k: shown.get(k) for k in ("name", "client_type", "phone", "email", "notes", "birthday",
                                      "tax_id", "reg_no", "billing_address", "discount_card")}
    body["name"] = "Pat Doe Jr"
    r = await client.put(f"/api/clients/{cid}", json=body, headers=h)
    assert r.status_code == 200, r.text
    c = await _stored(db, cid)
    assert c.name == "Pat Doe Jr"
    for k, v in HIDDEN_DETAILS.items():
        assert getattr(c, k) == v, k


async def test_without_client_info_a_partial_save_cannot_change_hidden_values(client, shop, db):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"](NO_INFO)
    r = await client.patch(f"/api/clients/{cid}", json={"phone": None, "tax_id": ""}, headers=h)
    assert r.status_code == 403, r.text
    c = await _stored(db, cid)
    assert c.phone == HIDDEN_DETAILS["phone"] and c.tax_id == HIDDEN_DETAILS["tax_id"]
    # a field the role can see still saves
    r = await client.patch(f"/api/clients/{cid}", json={"name": "Renamed"}, headers=h)
    assert r.status_code == 200, r.text
    assert (await _stored(db, cid)).name == "Renamed"


async def test_client_info_does_not_cross_shops(client, shop):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    other = await _second_shop(client)
    assert (await client.get(f"/api/clients/{cid}", headers=other)).status_code == 404
    r = await client.get("/api/clients", params={"search": "Pat"}, headers=other)
    assert r.status_code == 200 and r.json()["items"] == []


# ── 4. removed photos on the customer's links ──────────────────────────────────────────────────
RAW = b"\x89PNG\r\n\x1a\n" + b"B" * 2_000
PNG = "data:image/png;base64," + base64.b64encode(RAW).decode()


async def _job_with_photo(client, tenant, db):
    from backend.services import portal_links
    cid = (await client.post("/api/clients", json={"name": "Photo"}, headers=tenant)).json()["id"]
    oid = await _order(client, tenant, cid)
    r = await client.post(f"/api/feed/order/{oid}", headers=tenant, json={
        "item_type": "photo", "media_data": PNG, "media_name": "p.png", "media_mime": "image/png",
        "visibility": "client"})
    assert r.status_code == 201, r.text
    db.expire_all()
    order = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    cl = (await db.execute(select(Client).where(Client.id == cid))).scalar_one()
    ptoken = await portal_links.issue(db, cl)
    await db.commit()
    tok = (await client.get(f"/api/orders/{oid}", headers=tenant)).json().get("public_token") or order.public_token
    return oid, r.json()["id"], tok, ptoken


async def test_a_removed_job_photo_is_not_served_to_the_customer(client, tenant, db):
    oid, item, tok, ptoken = await _job_with_photo(client, tenant, db)
    track, portal = f"/api/media/track/{tok}/feed/{item}", f"/api/media/portal/{ptoken}/{oid}/feed/{item}"
    assert (await client.get(track)).status_code == 200
    assert (await client.get(portal)).status_code == 200
    assert (await client.delete(f"/api/feed/item/{item}", headers=tenant)).status_code == 200
    assert (await client.get(track)).status_code == 404
    assert (await client.get(portal)).status_code == 404


async def test_a_photo_made_internal_is_not_served_to_the_customer(client, tenant, db):
    oid, item, tok, ptoken = await _job_with_photo(client, tenant, db)
    r = await client.patch(f"/api/feed/item/{item}", json={"visibility": "private"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/media/track/{tok}/feed/{item}")).status_code == 404
    assert (await client.get(f"/api/media/portal/{ptoken}/{oid}/feed/{item}")).status_code == 404


async def test_a_removed_recommendation_photo_is_not_served_to_the_customer(client, tenant, db):
    oid, _item, tok, ptoken = await _job_with_photo(client, tenant, db)
    org = (await db.execute(select(Organisation))).scalars().first()
    org.oe_allow_recommend = True
    await db.commit()
    r = await client.post(f"/api/orders/{oid}/recommendations", headers=tenant,
                          json={"title": "Brakes", "kind": "custom", "unit_price": 10, "media_data": PNG})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert (await client.post(f"/api/orders/{oid}/recommendations/{rid}/publish", headers=tenant)).status_code < 300
    track, portal = f"/api/media/track/{tok}/rec/{rid}", f"/api/media/portal/{ptoken}/{oid}/rec/{rid}"
    assert (await client.get(track)).status_code == 200
    assert (await client.get(portal)).status_code == 200
    assert (await client.delete(f"/api/orders/{oid}/recommendations/{rid}", headers=tenant)).status_code == 204
    assert (await client.get(track)).status_code == 404
    assert (await client.get(portal)).status_code == 404


async def test_another_shops_link_cannot_open_the_photo(client, tenant, db):
    _oid, item, _tok, _ptoken = await _job_with_photo(client, tenant, db)
    other = await _second_shop(client)
    cid = (await client.post("/api/clients", json={"name": "O"}, headers=other)).json()["id"]
    oid2 = await _order(client, other, cid)
    tok2 = (await client.get(f"/api/orders/{oid2}", headers=other)).json()["public_token"]
    assert (await client.get(f"/api/media/track/{tok2}/feed/{item}")).status_code == 404


# ── 5. switching a teammate off ends their sessions ────────────────────────────────────────────
async def _teammate(client, shop):
    h, emp = await shop["staff"]({})
    assert (await client.get("/api/auth/me", headers=h)).status_code == 200
    return h, emp


@pytest.mark.parametrize("how", ["delete", "patch"])
async def test_switching_a_teammate_off_ends_their_sessions(client, tenant, shop, how):
    h, emp = await _teammate(client, shop)
    if how == "delete":
        r = await client.delete(f"/api/staff/employees/{emp.id}", headers=tenant)
    else:
        r = await client.patch(f"/api/staff/employees/{emp.id}", json={"active": False}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401
    r = await client.patch(f"/api/staff/employees/{emp.id}", json={"active": True}, headers=tenant)
    assert r.status_code == 200, r.text
    # back on: they sign in again; the old sign-in stays ended
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401
    tok = (await client.post("/api/auth/token", data={"username": emp.email, "password": "pw-staff-12345"})).json()
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok['access_token']}"})).status_code == 200


async def test_staff_without_the_right_cannot_switch_a_teammate_off(client, shop):
    h, _ = await shop["staff"]({"can_manage_employees": False})
    other_h, other = await _teammate(client, shop)
    assert (await client.delete(f"/api/staff/employees/{other.id}", headers=h)).status_code == 403
    assert (await client.get("/api/auth/me", headers=other_h)).status_code == 200


async def test_another_shop_cannot_switch_a_teammate_off(client, shop):
    h, emp = await _teammate(client, shop)
    other = await _second_shop(client)
    assert (await client.delete(f"/api/staff/employees/{emp.id}", headers=other)).status_code == 404
    assert (await client.get("/api/auth/me", headers=h)).status_code == 200


@pytest.mark.parametrize("path", ["/api/clients/duplicates", "/api/clients/{cid}/calls", "/api/clients/{cid}/balance"])
async def test_client_detail_routes_need_client_info(client, shop, path):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    url = path.format(cid=cid)
    h, _ = await shop["staff"](NO_INFO)
    assert (await client.get(url, headers=h)).status_code == 403
    h_ok, _ = await shop["staff"]({"can_view_client_info": True})
    assert (await client.get(url, headers=h_ok)).status_code == 200


async def test_client_export_needs_client_info_too(client, shop):
    await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    h, _ = await shop["staff"]({"can_export_clients": True, "can_view_client_info": False})
    assert (await client.get("/api/clients/export/csv", headers=h)).status_code == 403
    h_ok, _ = await shop["staff"]({"can_export_clients": True, "can_view_client_info": True})
    r = await client.get("/api/clients/export/csv", headers=h_ok)
    assert r.status_code == 200 and "Pat Doe" in r.text


async def test_client_detail_routes_stay_per_shop(client, shop):
    cid = await shop["new_client"]("Pat Doe", **HIDDEN_DETAILS)
    other = await _second_shop(client)
    for url in (f"/api/clients/{cid}/calls", f"/api/clients/{cid}/balance"):
        assert (await client.get(url, headers=other)).status_code == 404
