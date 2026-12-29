"""One number, one item: a VIN, HIN, IMEI or serial can be on one of a shop's items only; an item
with none is given a number that is never used again; old numbers still find the item; duplicates
from before can be merged, and the merge undone."""
import asyncio

import pytest
from sqlalchemy import func, select

from backend.models import AssetMovement, AssetNumber, Client, Device, MergeLog, Order
from backend.services import identifiers as ids

HIN, VIN = "ABC12345D404", "1HGCM82633A004352"


@pytest.fixture
async def second_tenant(client):
    r = await client.post("/api/auth/register", json={"org_name": "Other shop", "name": "Other", "email": "other-shop@test.dev",
                                                      "password": "Str0ng-Pass-123!"})
    assert r.status_code in (200, 201), r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _person(client, h, name):
    return (await client.post("/api/clients", json={"name": name, "phone": f"+1555{abs(hash(name)) % 10**7:07d}"},
                              headers=h)).json()["id"]


async def _job(client, h, cid, **kw):
    return await client.post("/api/orders", json={"client_id": cid, **kw}, headers=h)


async def _item(client, h, cid, **kw):
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "Yamaha", **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _get(client, h, aid):
    return (await client.get(f"/api/assets/{aid}", headers=h)).json()


def test_placeholders_are_not_numbers_and_hins_are_checked():
    for v in ("N/A", "none", "UNKNOWN", "0", "000", "tbd", "-", "xxx", "No serial"):
        assert ids.normalize("serial", v) is None, v
    assert ids.normalize("serial", "X1") == "X1"
    assert ids.normalize("hin", "US-abc12345d404") == HIN
    assert ids.problem("hin", HIN) is None
    assert "I, O or Q" in ids.problem("hin", "ABC1O345D404")


@pytest.mark.asyncio
async def test_an_item_without_a_number_gets_one_that_is_never_reused(client, tenant):
    cid = await _person(client, tenant, "Gen")
    a = (await _job(client, tenant, cid, asset_brand="Stihl", asset_serial="N/A")).json()["device"]
    b = (await _job(client, tenant, cid, asset_generate=True)).json()["device"]
    assert a["is_generated_serial"] and b["is_generated_serial"] and a["serial"] != b["serial"]
    # nobody can type a number the shop gave, whatever the box or spacing
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "X", "vin": a["serial"].lower()}, headers=tenant)
    assert r.status_code == 409 and r.json()["detail"]["asset_id"] == a["id"]
    # the real serial turns up later: the sticker's number still finds the item and stays taken
    assert (await client.put(f"/api/assets/{a['id']}", json={"serial": "REAL-1"}, headers=tenant)).status_code == 200
    got = await _get(client, tenant, a["id"])
    assert got["serial"] == "REAL-1" and got["is_generated_serial"] is False
    hit = (await client.get("/api/assets/lookup", params={"q": a["serial"]}, headers=tenant)).json()["items"][0]
    assert hit["id"] == a["id"] and hit["exact"]
    assert (await client.post("/api/scan/resolve", json={"code": a["serial"]}, headers=tenant)).json().get("id") == a["id"]
    assert (await client.post("/api/assets", json={"client_id": cid, "brand": "X", "serial": a["serial"]},
                              headers=tenant)).status_code == 409
    # blanked: it goes back to the number it was given, not a new one
    await client.put(f"/api/assets/{a['id']}", json={"serial": ""}, headers=tenant)
    assert (await _get(client, tenant, a["id"]))["serial"] == a["serial"]


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value,again", [("hin", HIN, "abc-12345-d404"), ("vin", VIN, VIN.lower()),
                                               ("imei", "352099001761481", "35-209900-176148-1"), ("serial", "SN-9", "sn 9")])
async def test_a_number_is_on_one_item_only(client, tenant, db, field, value, again):
    jane, bob = await _person(client, tenant, "Jane"), await _person(client, tenant, "Bob")
    first = (await _job(client, tenant, jane, asset_brand="Sea-Doo", **{f"asset_{field}": value})).json()["device"]
    # same customer: the same item, with what was missing filled in
    second = (await _job(client, tenant, jane, asset_model="GTX", **{f"asset_{field}": again})).json()["device"]
    assert second["id"] == first["id"] and second["model"].upper() == "GTX"
    # nobody chosen: the item brings its owner
    r = (await _job(client, tenant, None, **{f"asset_{field}": again})).json()
    assert r["device"]["id"] == first["id"] and r["client"]["id"] == jane
    # another customer: refused, by name
    r = await _job(client, tenant, bob, **{f"asset_{field}": again})
    assert r.status_code == 409 and r.json()["detail"]["asset_id"] == first["id"] and "Jane" in r.json()["detail"]["message"]
    # every other way in
    assert (await client.post("/api/assets", json={"client_id": bob, "brand": "Q", field: again}, headers=tenant)).status_code == 409
    assert (await client.post(f"/api/clients/{bob}/devices", json={"brand": "Q", field: again}, headers=tenant)).status_code == 409
    other = await _item(client, tenant, bob, serial="OTHER")
    assert (await client.put(f"/api/assets/{other['id']}", json={field: again}, headers=tenant)).status_code == 409
    n = (await db.execute(select(func.count()).select_from(Device).where(getattr(Device, field) == first[field]))).scalar()
    assert n == 1


@pytest.mark.asyncio
async def test_picking_another_customers_item_keeps_or_changes_the_owner(client, tenant):
    jane, bob = await _person(client, tenant, "Jane"), await _person(client, tenant, "Bob")
    a = await _item(client, tenant, jane, hin=HIN)
    r = await _job(client, tenant, bob, device_id=a["id"])
    assert r.status_code in (200, 201) and (await _get(client, tenant, a["id"]))["client_id"] == jane
    r = await _job(client, tenant, bob, device_id=a["id"], asset_new_owner=True)
    assert r.status_code in (200, 201) and (await _get(client, tenant, a["id"]))["client_id"] == bob
    log = (await client.get(f"/api/assets/{a['id']}/movements", headers=tenant)).json()["items"]
    owner = next(m for m in log if m["event_type"] == "owner")
    assert (owner["from_zone"], owner["to_zone"]) == ("Jane", "Bob") and owner["by"]


@pytest.mark.asyncio
async def test_lookup_lists_the_customers_items_and_searches_everyones(client, tenant):
    jane, bob = await _person(client, tenant, "Jane"), await _person(client, tenant, "Bob")
    a, b = await _item(client, tenant, jane, hin=HIN), await _item(client, tenant, bob, vin=VIN)
    get = lambda **p: client.get("/api/assets/lookup", params=p, headers=tenant)  # noqa: E731
    assert [i["id"] for i in (await get(client_id=jane)).json()["items"]] == [a["id"]]
    found = (await get(client_id=jane, q=VIN[:6])).json()["items"]
    assert [i["id"] for i in found] == [b["id"]] and found[0]["client"]["name"] == "Bob" and not found[0]["same_client"]
    assert [i["id"] for i in (await get(client_id=bob, q="yamaha")).json()["items"]] == [b["id"], a["id"]]
    assert "17 characters" in (await get(q="1HG", kind="vin")).json()["problem"]


@pytest.mark.asyncio
async def test_saves_at_the_same_moment_never_share_a_number(client, tenant, db):
    cid = await _person(client, tenant, "Rush")
    rs = await asyncio.gather(*[client.post("/api/assets", json={"client_id": cid, "brand": "B", "hin": HIN},
                                            headers=tenant) for _ in range(8)])
    assert sorted(r.status_code for r in rs) == [201] + [409] * 7
    rs = await asyncio.gather(*[client.post("/api/assets", json={"client_id": cid, "brand": "B"}, headers=tenant)
                                for _ in range(12)])
    assert {r.status_code for r in rs} == {201}
    assert len({r.json()["serial"] for r in rs}) == 12


@pytest.mark.asyncio
async def test_number_changes_are_in_the_history(client, tenant):
    cid = await _person(client, tenant, "Hist")
    a = await _item(client, tenant, cid, hin=HIN)
    await client.put(f"/api/assets/{a['id']}", json={"hin": "ABC12345E404"}, headers=tenant)
    log = (await client.get(f"/api/assets/{a['id']}/movements", headers=tenant)).json()["items"]
    m = next(m for m in log if m["event_type"] == "number")
    assert (m["from_zone"], m["to_zone"]) == (HIN, "ABC12345E404") and m["by"]
    # the mistyped one is free for the item that really has it
    b = await _item(client, tenant, cid, hin=HIN)
    assert b["hin"] == HIN


async def _duplicate(db, a_id, org_field="hin"):
    """A second item with the same number, as shops had before (written past the rule)."""
    src = dict((await db.execute(select(Device.__table__).where(Device.id == a_id))).mappings().one())
    src.update(id=f"dup-{a_id}", brand=None, color="Red", serial="OLD-7")
    await db.execute(Device.__table__.insert().values(**src))
    await db.execute(AssetNumber.__table__.insert().values(
        id=f"n-{a_id}", org_id=src["org_id"], device_id=src["id"], kind="serial", key="OLD7", value="OLD-7",
        current=True, generated=False, created_at=src["created_at"]))
    await db.commit()
    return src["id"]


@pytest.mark.asyncio
async def test_merge_and_undo(client, tenant, db, monkeypatch):
    from cryptography.fernet import Fernet

    from backend.config import settings
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    jane, bob = await _person(client, tenant, "Jane"), await _person(client, tenant, "Bob")
    a = await _item(client, tenant, jane, hin=HIN)
    dup = await _duplicate(db, a["id"])
    o1 = (await _job(client, tenant, jane, device_id=a["id"])).json()["id"]
    o2 = (await _job(client, tenant, bob, device_id=dup)).json()["id"]
    groups = (await client.get("/api/assets/duplicates", headers=tenant)).json()["groups"]
    assert len(groups) == 1 and {i["id"] for i in groups[0]["items"]} == {a["id"], dup}
    body = {"target_id": a["id"], "source_ids": [dup]}
    p = (await client.post("/api/assets/merge/preview", json=body, headers=tenant)).json()
    assert p["jobs"] == 1 and "color" in p["fills"]
    r = await client.post("/api/assets/merge", json=body, headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert {o.device_id for o in (await db.execute(select(Order).where(Order.id.in_([o1, o2])))).scalars()} == {a["id"]}
    kept = await _get(client, tenant, a["id"])
    assert kept["color"] == "Red" and kept["serial"] == "OLD-7" and kept["brand"] == "Yamaha"
    assert (await client.get(f"/api/assets/{dup}", headers=tenant)).status_code == 404
    assert (await client.get("/api/assets/duplicates", headers=tenant)).json()["groups"] == []
    log = (await db.execute(select(MergeLog))).scalars().one()
    log_id = log.id
    assert "OLD-7" not in str(log.source_snapshots)      # kept encrypted
    # not a contact merge
    assert (await client.post(f"/api/clients/merge/{log_id}/undo", headers=tenant)).status_code == 404

    r = await client.post(f"/api/assets/merge/{log_id}/undo", headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.get(Order, o2)).device_id == dup and (await db.get(Order, o1)).device_id == a["id"]
    back = await _get(client, tenant, a["id"])
    assert back["color"] is None and back["serial"] is None and back["hin"] == HIN
    hit = (await client.get("/api/assets/lookup", params={"q": "OLD7"}, headers=tenant)).json()["items"][0]
    assert hit["id"] == dup
    assert (await client.post(f"/api/assets/merge/{log_id}/undo", headers=tenant)).status_code == 409


@pytest.mark.asyncio
async def test_another_shop_is_never_involved(client, tenant, second_tenant, db):
    cid, theirs = await _person(client, tenant, "Mine"), await _person(client, second_tenant, "Theirs")
    a = await _item(client, tenant, cid, hin=HIN)
    b = await _item(client, second_tenant, theirs, hin=HIN)       # the same boat can visit two shops
    assert (await client.get("/api/assets/lookup", params={"q": HIN}, headers=second_tenant)).json()["items"][0]["id"] == b["id"]
    for path in ("merge", "merge/preview"):
        r = await client.post(f"/api/assets/{path}", json={"target_id": b["id"], "source_ids": [a["id"]]}, headers=second_tenant)
        assert r.status_code == 404
    assert (await client.get(f"/api/assets/{a['id']}/sticker", headers=second_tenant)).status_code == 404
    assert (await _job(client, second_tenant, theirs, device_id=a["id"])).status_code == 404


@pytest.mark.asyncio
async def test_stickers(client, tenant):
    cid = await _person(client, tenant, "Label")
    a = await _item(client, tenant, cid, hin=HIN, model="<b>FX</b>")
    r = (await client.get(f"/api/assets/{a['id']}/sticker", params={"number": "hin"}, headers=tenant)).json()
    assert r["number"] == HIN and "<svg" in r["html"] and "<b>FX</b>" not in r["html"]
    assert (await client.get(f"/api/assets/{a['id']}/sticker", params={"number": "vin"}, headers=tenant)).status_code == 422
    assert (await client.get("/api/staff/inventory-settings", headers=tenant)).json()["asset_sticker_auto"] is True
    await client.put("/api/staff/inventory-settings", json={"asset_sticker_auto": False}, headers=tenant)
    assert (await client.get("/api/staff/inventory-settings", headers=tenant)).json()["asset_sticker_auto"] is False


@pytest.mark.asyncio
async def test_erasure_forgets_the_numbers(client, tenant, db):
    cid = await _person(client, tenant, "Gone")
    a = await _item(client, tenant, cid, hin=HIN)
    await client.put(f"/api/assets/{a['id']}", json={"hin": "ABC12345E404"}, headers=tenant)
    assert (await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)).status_code == 200
    db.expire_all()
    keys = (await db.execute(select(AssetNumber.key).where(AssetNumber.device_id == a["id"]))).scalars().all()
    assert not {HIN, "ABC12345E404"} & set(keys)
    notes = (await db.execute(select(AssetMovement).where(AssetMovement.asset_id == a["id"]))).scalars().all()
    assert not any(HIN in str((m.from_zone, m.to_zone, m.note)) for m in notes)


@pytest.mark.asyncio
async def test_a_number_a_customer_types_is_never_attached_or_refused(client, tenant, db):
    from backend.db.asset_numbers import set_aside_taken
    jane, bob = await _person(client, tenant, "Jane"), await _person(client, tenant, "Bob")
    await _item(client, tenant, jane, hin=HIN)
    org = (await db.execute(select(Client.org_id).where(Client.id == bob))).scalar_one()
    d = Device(org_id=org, client_id=bob, owner_type="client", brand="Boat", hin="abc 12345 d404")
    await set_aside_taken(db, d)
    db.add(d)
    await db.commit()
    assert d.hin is None and d.is_generated_serial and HIN in d.watch_out


# ── found in review ────────────────────────────────────────────────────────────────────────────
async def _old_item(db, like_id, **cols):
    """An item saved before the rule: straight into the table, with no register row."""
    src = dict((await db.execute(select(Device.__table__).where(Device.id == like_id))).mappings().one())
    src.update(id=f"old-{like_id}-{len(cols)}", serial=None, hin=None, vin=None, imei=None, is_generated_serial=False, **{})
    src.update(cols)
    await db.execute(Device.__table__.insert().values(**src))
    await db.commit()
    return src["id"]


@pytest.mark.asyncio
async def test_an_old_item_without_a_number_gets_one_when_used(client, tenant, db):
    cid = await _person(client, tenant, "Old")
    a = await _item(client, tenant, cid)
    old, old2 = await _old_item(db, a["id"]), await _old_item(db, a["id"], color="Blue")
    r = await _job(client, tenant, cid, device_id=old)
    assert r.status_code in (200, 201), r.text
    assert r.json()["device"]["is_generated_serial"] and r.json()["device"]["serial"]
    r = await client.get(f"/api/assets/{old2}/sticker", headers=tenant)
    assert r.status_code == 200 and r.json()["number"] == (await _get(client, tenant, old2))["serial"]


@pytest.mark.asyncio
async def test_a_corrected_number_goes_to_one_of_many_simultaneous_saves(client, tenant):
    cid = await _person(client, tenant, "Race")
    a = await _item(client, tenant, cid, hin=HIN)
    await client.put(f"/api/assets/{a['id']}", json={"hin": "ABC12345E404"}, headers=tenant)
    rs = await asyncio.gather(*[client.post("/api/assets", json={"client_id": cid, "brand": "B", "hin": HIN},
                                            headers=tenant) for _ in range(6)])
    assert sorted(r.status_code for r in rs) == [201] + [409] * 5


@pytest.mark.asyncio
async def test_an_old_duplicate_keeps_its_number_and_can_still_be_edited(client, tenant, db):
    cid = await _person(client, tenant, "Dup")
    a = await _item(client, tenant, cid, hin=HIN)
    b = await _old_item(db, a["id"], hin="abc-12345 d404")
    assert (await client.put(f"/api/assets/{b}", json={"imei": "352099001761481"}, headers=tenant)).status_code == 200
    await client.put(f"/api/assets/{a['id']}", json={"hin": "ABC12345E404"}, headers=tenant)
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "C", "hin": HIN}, headers=tenant)
    assert r.status_code == 409 and r.json()["detail"]["asset_id"] == b


@pytest.mark.asyncio
async def test_the_us_prefix_is_the_same_hin(client, tenant):
    cid = await _person(client, tenant, "Us")
    a = await _item(client, tenant, cid, hin=f"US-{HIN}")
    assert a["hin"] == HIN
    assert (await client.post("/api/assets", json={"client_id": cid, "brand": "C", "serial": f"US{HIN}"},
                              headers=tenant)).status_code == 409
    hit = (await client.get("/api/assets/lookup", params={"q": f"us-{HIN}"}, headers=tenant)).json()["items"]
    assert [i["id"] for i in hit] == [a["id"]] and hit[0]["exact"]


@pytest.mark.asyncio
async def test_a_second_number_on_a_job_is_kept_or_refused_never_dropped(client, tenant):
    cid = await _person(client, tenant, "Two")
    a = (await _job(client, tenant, cid, asset_generate=True)).json()["device"]
    await client.put(f"/api/assets/{a['id']}", json={"hin": HIN}, headers=tenant)
    d = (await _job(client, tenant, cid, asset_hin=HIN, asset_serial="REAL9")).json()["device"]
    assert (d["id"], d["serial"], d["is_generated_serial"]) == (a["id"], "REAL9", False)
    r = await _job(client, tenant, cid, asset_hin=HIN, asset_serial="WRONG1")
    assert r.status_code == 409 and "REAL9" in r.json()["detail"]["message"]


@pytest.mark.asyncio
async def test_merged_numbers_stay_with_the_kept_item_and_undo_never_makes_a_clash(client, tenant):
    cid = await _person(client, tenant, "M")
    a, b = await _item(client, tenant, cid, serial="S1"), await _item(client, tenant, cid, serial="S2")
    log = (await client.post("/api/assets/merge", json={"target_id": a["id"], "source_ids": [b["id"]]},
                             headers=tenant)).json()["merge_log_id"]
    assert (await _job(client, tenant, cid, asset_vin="", asset_serial="S2")).json()["device"]["id"] == a["id"]
    # staff move S2 onto the kept item, then correct it: now it's free, and taken by a third item
    await client.put(f"/api/assets/{a['id']}", json={"serial": "S2"}, headers=tenant)
    await client.put(f"/api/assets/{a['id']}", json={"serial": "S1"}, headers=tenant)
    assert (await client.post("/api/assets", json={"client_id": cid, "brand": "C", "serial": "S2"}, headers=tenant)).status_code == 201
    r = await client.post(f"/api/assets/merge/{log}/undo", headers=tenant)
    assert r.status_code == 409 and "S2" in r.json()["detail"]["message"]


@pytest.mark.asyncio
async def test_erasure_gives_a_fresh_registered_number_and_leaves_no_name(client, tenant, db):
    jane, bob = await _person(client, tenant, "Janet"), await _person(client, tenant, "Bob")
    a = (await _job(client, tenant, jane, asset_generate=True)).json()["device"]
    sold = await _item(client, tenant, jane, serial="SOLD1")
    await client.post(f"/api/assets/{sold['id']}/transfer", json={"to_client_id": bob}, headers=tenant)
    mine, his = await _item(client, tenant, jane, serial="JANES1"), await _item(client, tenant, bob, serial="BOBS1")
    await client.post("/api/assets/merge", json={"target_id": his["id"], "source_ids": [mine["id"]]}, headers=tenant)
    assert (await client.post(f"/api/compliance/gdpr/client/{jane}/erase", headers=tenant)).status_code == 200
    db.expire_all()
    now = await _get(client, tenant, a["id"])
    assert now["serial"] and now["serial"] != a["serial"]
    r = await client.post("/api/assets", json={"client_id": bob, "brand": "C", "serial": now["serial"]}, headers=tenant)
    assert r.status_code == 409
    notes = (await db.execute(select(AssetMovement))).scalars().all()
    assert not any("Janet" in str((m.from_zone, m.to_zone, m.note)) or "JANES1" in str(m.note) for m in notes)
    assert "JANES1" not in (await db.execute(select(AssetNumber.key))).scalars().all()
    assert (await db.execute(select(func.count()).select_from(MergeLog))).scalar() == 0


async def _limited(client, h, db, **role):
    """Someone with a narrow role in the same shop."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    org = (await db.execute(select(Client.org_id).limit(1))).scalar_one()
    perms = role.pop("permissions")
    rl = Role(org_id=org, name="Narrow", permissions=perms, **role)
    db.add(rl)
    await db.flush()
    db.add(Employee(org_id=org, name="Tim", email="tim-narrow@test.dev", role_id=rl.id,
                    password_hash=hash_password("pw-test-12345"), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": "tim-narrow@test.dev", "password": "pw-test-12345"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_a_narrow_role_learns_nothing_about_other_peoples_customers(client, tenant, db):
    jane = await _person(client, tenant, "Secretjane")
    a = await _item(client, tenant, jane, serial="SN77")
    await client.put(f"/api/assets/{a['id']}/passcode", json={"passcode": "4321"}, headers=tenant)
    tim = await _limited(client, tenant, db, order_scope="own", contact_scope="own",
                         permissions={"can_create_tickets": True, "can_view_asset_info": True})
    for body in ({"asset_serial": "sn77"}, {"device_id": a["id"]}):
        r = await client.post("/api/orders", json=body, headers=tim)
        assert r.status_code == 403 and "Secretjane" not in r.text
    assert (await client.get(f"/api/assets/{a['id']}/passcode", headers=tim)).status_code == 403
    for q in ("", "Secretjane", "SN7"):
        assert (await client.get("/api/assets/lookup", params={"q": q}, headers=tim)).json()["items"] == []
    r = await client.get("/api/assets/lookup", params={"q": "SN77"}, headers=tim)
    assert r.json()["items"][0]["owner_hidden"] and "Secretjane" not in r.text


@pytest.mark.asyncio
async def test_looking_items_up_needs_a_reason_to(client, tenant, db):
    jane = await _person(client, tenant, "Jane")
    a = await _item(client, tenant, jane, serial="SN77")
    tim = await _limited(client, tenant, db, permissions={"can_view_asset_info": False, "can_create_tickets": False,
                                                             "can_manage_inventory": False})
    assert (await client.post("/api/assets/generate-serial", json={}, headers=tim)).status_code == 403
    assert (await client.get("/api/assets/lookup", headers=tim)).status_code == 403
    assert (await client.get(f"/api/assets/{a['id']}/sticker", headers=tim)).status_code == 403


@pytest.mark.asyncio
async def test_too_long_is_a_plain_message(client, tenant):
    cid = await _person(client, tenant, "Long")
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "C", "vin": "A1" * 30}, headers=tenant)
    assert r.status_code == 422 and "too long" in r.text


@pytest.mark.asyncio
async def test_a_role_kept_to_one_location_cannot_merge_or_reassign_anothers_items(client, tenant, db):
    from backend.models import Location
    cid, bob = await _person(client, tenant, "Loc"), await _person(client, tenant, "Bob")
    a = await _item(client, tenant, cid, hin=HIN)
    b = await _duplicate(db, a["id"])
    org = (await db.execute(select(Client.org_id).where(Client.id == cid))).scalar_one()
    mine, theirs = Location(org_id=org, name="Mine"), Location(org_id=org, name="Theirs")
    db.add_all([mine, theirs])
    await db.flush()
    await db.execute(Device.__table__.update().where(Device.id.in_([a["id"], b])).values(location_id=theirs.id))
    await db.commit()
    body = {"target_id": a["id"], "source_ids": [b]}
    log = (await client.post("/api/assets/merge", json=body, headers=tenant)).json()
    tim = await _limited(client, tenant, db, location_scope="selected", location_ids=f'["{mine.id}"]',
                         permissions={"can_manage_inventory": True, "can_view_asset_info": True, "can_create_tickets": True})
    assert (await client.post(f"/api/assets/merge/{log['merge_log_id']}/undo", headers=tim)).status_code == 403
    assert (await client.post(f"/api/assets/merge/{log['merge_log_id']}/undo", headers=tenant)).status_code == 200
    assert (await client.post("/api/assets/merge", json=body, headers=tim)).status_code == 403
    r = await client.post("/api/orders", json={"client_id": bob, "device_id": a["id"], "asset_new_owner": True}, headers=tim)
    assert r.status_code in (403, 404), r.text
    assert (await _get(client, tenant, a["id"]))["client_id"] == cid


@pytest.mark.asyncio
async def test_an_import_finds_the_item_by_any_number_and_says_when_the_owner_changes(client, tenant):
    from backend.tests.test_import_centre import _parse, _run, _xlsx
    ann = await _person(client, tenant, "Ann")
    bob = (await client.post("/api/clients", json={"name": "Bob", "phone": "+15557770002"}, headers=tenant)).json()["id"]
    a = await _item(client, tenant, ann, hin=HIN)
    parsed = await _parse(client, tenant, "assets", _xlsx([["Brand", "HIN", "Owner phone"],
                                                           ["Yamaha", "us-abc12345d404", "+15557770002"]]))
    row = (await _run(client, tenant, "assets", parsed)).json()["rows"][0]
    assert "Changes the owner from Ann to Bob" in str(row["warnings"]) and not row["errors"]
    assert (await _run(client, tenant, "assets", parsed, commit=True)).status_code == 200
    assert (await _get(client, tenant, a["id"]))["client_id"] == bob       # the same item, not a second one
    moves = (await client.get(f"/api/assets/{a['id']}/movements", headers=tenant)).text
    assert "Changed by an import" in moves and "Ann" in moves and "Bob" in moves


# ── archived items (rules check against Orderry, 28 Dec 2026) ──────────────────────────────────
async def _archive_item(client, h, aid):
    assert (await client.post(f"/api/assets/{aid}/write-off", json={}, headers=h)).status_code == 201


@pytest.mark.asyncio
async def test_archiving_an_item_frees_its_number(client, tenant, db):
    cid = await _person(client, tenant, "Arch")
    old = await _item(client, tenant, cid, hin=HIN)
    given = (await _job(client, tenant, cid, asset_generate=True)).json()["device"]
    for a in (old, given):
        await _archive_item(client, tenant, a["id"])
    # typed on a job: a new item, not the archived one
    r = await _job(client, tenant, cid, asset_brand="Yamaha", asset_hin=HIN)
    assert r.status_code in (200, 201) and r.json()["device"]["id"] != old["id"], r.text
    assert (await _get(client, tenant, old["id"]))["hin"] == HIN          # the record keeps what it was
    # a number the shop gave isn't printed for another item
    again = (await _job(client, tenant, cid, asset_generate=True)).json()["device"]
    assert again["serial"] != given["serial"]
    assert (await client.get("/api/assets/duplicates", headers=tenant)).json()["groups"] == []
    r = await client.post("/api/scan/resolve", json={"code": HIN}, headers=tenant)
    assert r.json().get("id") != old["id"], r.text


@pytest.mark.asyncio
async def test_an_archived_item_back_in_for_a_job_is_in_use_again(client, tenant, db):
    cid = await _person(client, tenant, "Back")
    a = await _item(client, tenant, cid, hin=HIN)
    await _archive_item(client, tenant, a["id"])
    assert (await _job(client, tenant, cid, device_id=a["id"])).status_code in (200, 201)
    assert (await _get(client, tenant, a["id"]))["asset_status"] == "in_use"
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "C", "hin": HIN}, headers=tenant)
    assert r.status_code == 409 and r.json()["detail"]["asset_id"] == a["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_archived", [True, False])
async def test_merging_a_live_item_with_an_archived_one_keeps_it_in_the_lists(client, tenant, db, monkeypatch, keep_archived):
    from cryptography.fernet import Fernet

    from backend.config import settings
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    cid = await _person(client, tenant, "Mix")
    gone, live = await _item(client, tenant, cid, hin=HIN), await _item(client, tenant, cid, vin=VIN)
    await _archive_item(client, tenant, gone["id"])
    target, source = (gone, live) if keep_archived else (live, gone)
    r = await client.post("/api/assets/merge", json={"target_id": target["id"], "source_ids": [source["id"]]}, headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await _get(client, tenant, target["id"]))["asset_status"] != "written_off"
    for n in (HIN, VIN):
        hit = (await client.get("/api/assets/lookup", params={"q": n}, headers=tenant)).json()["items"]
        assert [i["id"] for i in hit] == [target["id"]], n
    r = await client.post(f"/api/assets/merge/{r.json()['merge_log_id']}/undo", headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await _get(client, tenant, gone["id"]))["asset_status"] == "written_off"
    rows = {(n.device_id, n.key) for n in (await db.execute(select(AssetNumber))).scalars()}
    assert rows == {(live["id"], VIN)}


@pytest.mark.asyncio
async def test_clearing_the_customer_does_not_make_the_item_the_shops(client, tenant):
    cid = await _person(client, tenant, "Own")
    a = await _item(client, tenant, cid)
    for body in ({"client_id": None}, {"client_id": ""}, {"client_id": None, "owner_type": "client"}):
        r = await client.put(f"/api/assets/{a['id']}", json=body, headers=tenant)
        assert r.status_code == 400, r.text
    assert (await _get(client, tenant, a["id"]))["owner_type"] == "client"
    r = await client.put(f"/api/assets/{a['id']}", json={"owner_type": "company", "client_id": None}, headers=tenant)
    assert r.status_code == 200 and r.json()["owner_type"] == "company"


@pytest.mark.asyncio
async def test_an_item_that_became_a_product_cannot_go_on_a_job(client, tenant, db):
    cid = await _person(client, tenant, "Conv")
    a = await _item(client, tenant, cid)
    part = (await client.post("/api/inventory/parts", json={"name": "Used", "cost_price": 5}, headers=tenant)).json()["id"]
    await db.execute(Device.__table__.update().where(Device.id == a["id"]).values(converted_to_part_id=part))
    await db.commit()
    r = await _job(client, tenant, cid, device_id=a["id"])
    assert r.status_code == 409 and "product" in r.json()["detail"], r.text


# ── Generate shows the number before the item is saved ─────────────────────────────────────────
async def _take(client, h, asset_type="Camera"):
    r = await client.post("/api/assets/generate-serial", json={"asset_type": asset_type}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["serial"]


@pytest.mark.asyncio
async def test_generate_gives_a_different_number_every_time(client, tenant, second_tenant):
    first = await _take(client, tenant)
    assert first.startswith("CAM-")
    rs = await asyncio.gather(*[client.post("/api/assets/generate-serial", json={"asset_type": "Camera"}, headers=tenant)
                                for _ in range(6)])
    assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
    assert len({first, *(r.json()["serial"] for r in rs)}) == 7
    # an item saved without tapping Generate doesn't get one that is on somebody's screen
    cid = await _person(client, tenant, "Later")
    saved = (await _job(client, tenant, cid, asset_generate=True)).json()["device"]["serial"]
    assert saved.split("-")[-1] == "000008"
    assert await _take(client, second_tenant) == first        # each shop counts on its own


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["job", "asset"])
async def test_the_number_shown_is_the_number_saved(client, tenant, way):
    cid = await _person(client, tenant, "Shown")
    await _take(client, tenant)
    n = await _take(client, tenant)                          # tapped twice: the second one is on screen
    if way == "job":
        got = (await _job(client, tenant, cid, asset_generate=True, asset_serial=n)).json()["device"]
    else:
        got = await _item(client, tenant, cid, generate_number=True, serial=n)
    assert got["serial"] == n and got["is_generated_serial"] is True
    # it stays with the item for good, like any number the shop gave
    await client.put(f"/api/assets/{got['id']}", json={"serial": "REAL-7"}, headers=tenant)
    hit = (await client.get("/api/assets/lookup", params={"q": n}, headers=tenant)).json()["items"]
    assert [i["id"] for i in hit] == [got["id"]]


@pytest.mark.asyncio
async def test_a_generated_number_someone_used_first_is_refused_not_shared(client, tenant, db):
    ann, bob = await _person(client, tenant, "Ann"), await _person(client, tenant, "Bob")
    n = await _take(client, tenant)
    first = await _item(client, tenant, ann, serial=n)       # typed by hand, by somebody else
    for who in (ann, bob):
        r = await _job(client, tenant, who, asset_generate=True, asset_serial=n.lower())
        assert r.status_code == 409 and "Generate" in r.json()["detail"]["message"], r.text
    r = await client.post("/api/assets", json={"client_id": bob, "brand": "X", "generate_number": True, "serial": n}, headers=tenant)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "given_number_taken", r.text
    assert (await db.execute(select(func.count(Order.id)))).scalar() == 0
    assert (await _get(client, tenant, first["id"]))["is_generated_serial"] is False


@pytest.mark.asyncio
async def test_a_typed_serial_is_never_marked_as_given(client, tenant):
    cid = await _person(client, tenant, "Typed")
    a = await _item(client, tenant, cid, serial="SN-55")
    b = await _item(client, tenant, cid, vin=VIN, generate_number=True)
    assert a["is_generated_serial"] is False and b["is_generated_serial"] is False
