"""A new job with several items: saved in one go or not at all, each item under the first one's rules,
and every item prints a label of its own that scans back to it."""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import func, select, update

from backend.models import AssetNumber, Client, Device, Location, Order, OrderItem, Organisation, Role
from backend.tests.test_batch4_perms import _staff
from backend.tests.test_locked_codes import _field
from backend.tests.test_multi_asset_jobs import _on, _shop
from backend.tests.test_printed_codes_scan import _read, _scan, _svg

pytestmark = pytest.mark.asyncio
on_postgres = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"), reason="needs real row locks")
VIN = "1HGCM82633A004352"


async def _phones(client, on=True):
    h = await _shop(client, "mobile_phone")
    if on:
        await _on(client, h)
    cid = (await client.post("/api/clients", json={"name": "Ana", "phone": "+15550001"}, headers=h)).json()["id"]
    return h, cid


async def _take(client, h):
    return (await client.post("/api/assets/generate-serial", json={"asset_type": "Phone"}, headers=h)).json()["serial"]


async def _given(client, h, model, **kw):
    return {"asset_type": "Phone", "asset_brand": "Apple", "asset_model": model, "asset_serial": await _take(client, h),
            "asset_generate": True, **kw}


async def _create(client, h, body, **headers):
    return await client.post("/api/orders", json=body, headers={**h, **headers})


async def _counts(db):
    return [(await db.execute(select(func.count()).select_from(m))).scalar() for m in (Client, Device, AssetNumber, Order, OrderItem)]


async def test_six_items_each_with_its_own_number(client, db):
    h, cid = await _phones(client)
    first = await _given(client, h, "iPhone 1", item_complaint="Screen", complaint="Six phones", client_id=cid)
    more = [await _given(client, h, f"iPhone {n}", complaint=f"Fault {n}", device_passcode=f"code{n}") for n in range(2, 7)]
    r = await _create(client, h, {**first, "more_items": more}, **{"Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    items = (await client.get(f"/api/orders/{oid}/items", headers=h)).json()["items"]
    assert [i["asset"]["model"] for i in items] == [f"iPhone {n}" for n in range(1, 7)]
    assert [i["complaint"] for i in items] == ["Screen", *(f"Fault {n}" for n in range(2, 7))]
    assert [i["is_primary"] for i in items] == [True] + [False] * 5
    numbers = [i["asset"]["serial"] for i in items]
    assert numbers == [first["asset_serial"], *(m["asset_serial"] for m in more)] and len(set(numbers)) == 6
    assert {i["asset"]["client_id"] for i in items} == {cid}
    for n, i in enumerate(items[1:], 2):
        assert (await client.get(f"/api/assets/{i['asset_id']}/passcode", headers=h)).json()["passcode"] == f"code{n}"

    got = (await client.post(f"/api/orders/{oid}/items/labels", json={}, headers=h)).json()
    assert [x["number"] for x in got["items"]] == numbers
    for x in got["items"]:
        for text in (_read(_svg(x["qr"]), 21, "q"), _read(_svg(x["code"]), 18, "c"),
                     _read(_svg(x["bar"]), _width(x["bar"]), "b")):
            assert text == x["number"]
        hit = await _scan(client, h, x["number"])
        assert (hit["type"], hit["id"]) == ("asset", x["asset_id"])
    some = (await client.post(f"/api/orders/{oid}/items/labels", json={"item_ids": [items[3]["id"]]}, headers=h)).json()["items"]
    assert [x["number"] for x in some] == [numbers[3]]


def _width(html):
    return float(html.split("width:")[1].split("mm")[0])


async def test_a_refused_item_leaves_nothing_behind(client, db):
    h, cid = await _phones(client)
    other = (await client.post("/api/clients", json={"name": "Bob", "phone": "+15550002"}, headers=h)).json()["id"]
    await client.post("/api/assets", json={"client_id": other, "brand": "Nokia", "imei": "352099001761481"}, headers=h)
    a, b, c = [await _given(client, h, m) for m in "ABC"]
    before = await _counts(db)
    new = {"new_client": {"name": "Cy", "phone": "+15550003"}, "complaint": "x"}
    for more, status, n in [
            ([b, {"asset_brand": "No number"}], 422, 2),
            ([b, {**c, "asset_serial": b["asset_serial"].lower().replace("-", " ")}], 409, 2),
            ([{**c, "asset_serial": a["asset_serial"]}], 409, 1),
            ([b, {"asset_imei": "35-209900-176148-1"}], 409, 2),
            ([{"device_id": "nope"}], 404, 1),
            ([{**b, "device_passcode": "9" * 65}], 422, 1),
            ([{"asset_serial": "S" * 120}], 422, 1)]:
        r = await _create(client, h, {**new, **a, "more_items": more})
        assert r.status_code == status and r.json()["detail"]["item"] == n and r.json()["detail"]["message"], r.text
        db.expire_all()
        assert await _counts(db) == before, more
    r = await _create(client, h, {**new, **a, "more_items": [{"asset_generate": True}] * 50})
    assert r.status_code == 422 and "50 items" in r.text


async def test_items_on_file_and_who_owns_them(client, db):
    h, cid = await _phones(client)
    own = (await client.post("/api/assets", json={"client_id": cid, "brand": "Nokia", "serial": "N1"}, headers=h)).json()["id"]
    # typing a number on file means that item; an item brings the customer for the ones before it
    r = await _create(client, h, {**await _given(client, h, "A"), "complaint": "x", "more_items": [{"asset_serial": "n1"}, await _given(client, h, "C")]})
    assert r.status_code == 201, r.text
    assert r.json()["client"]["id"] == cid
    items = (await client.get(f"/api/orders/{r.json()['id']}/items", headers=h)).json()["items"]
    assert items[1]["asset_id"] == own and {i["asset"]["client_id"] for i in items} == {cid}
    # the same item twice
    r = await _create(client, h, {"client_id": cid, "device_id": own, "complaint": "x", "more_items": [{"device_id": own}]})
    assert r.status_code == 409 and r.json()["detail"]["item"] == 1
    # a new owner only when said so
    dan = (await client.post("/api/clients", json={"name": "Dan", "phone": "+15550004"}, headers=h)).json()["id"]
    r = await _create(client, h, {"client_id": dan, **await _given(client, h, "D"), "complaint": "x", "more_items": [{"device_id": own, "asset_new_owner": True}]})
    assert r.status_code == 201, r.text
    assert (await client.get(f"/api/assets/{own}", headers=h)).json()["client_id"] == dan


async def test_only_while_it_is_on(client, db):
    h, cid = await _phones(client, on=False)
    assert (await client.get("/api/auth/me", headers=h)).json()["several_items"] is False
    body = {"client_id": cid, "complaint": "x", **await _given(client, h, "A")}
    assert (await _create(client, h, {**body, "more_items": [await _given(client, h, "B")]})).status_code == 409
    r = await _create(client, h, body)          # one item, exactly as before
    assert r.status_code == 201
    assert (await db.execute(select(func.count()).select_from(OrderItem))).scalar() == 0
    await _on(client, h)
    assert (await client.get("/api/auth/me", headers=h)).json()["several_items"] is True
    await client.put("/api/staff/company", json={"enable_asset_tracking": False}, headers=h)
    assert (await client.get("/api/auth/me", headers=h)).json()["several_items"] is False


async def test_a_retry_makes_one_job(client, db):
    h, cid = await _phones(client)
    body = {"client_id": cid, "complaint": "x", **await _given(client, h, "A"), "more_items": [await _given(client, h, "B")]}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    one, two = await _create(client, h, body, **key), await _create(client, h, body, **key)
    assert one.json()["id"] == two.json()["id"]
    assert (await db.execute(select(func.count()).select_from(OrderItem))).scalar() == 2


async def test_adding_items_to_an_open_job(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", **await _given(client, h, "A")})).json()["id"]
    b = await _given(client, h, "B", complaint="No sound", device_passcode="1234")
    r = await client.post(f"/api/orders/{oid}/items", json=b, headers=h)
    assert r.status_code == 201, r.text
    it = r.json()["items"][1]
    assert (it["asset"]["serial"], it["complaint"], it["asset"]["client_id"]) == (b["asset_serial"], "No sound", cid)
    assert (await client.get(f"/api/assets/{it['asset_id']}/passcode", headers=h)).json()["passcode"] == "1234"
    assert (await client.post(f"/api/orders/{oid}/items", json=b, headers=h)).status_code == 409
    assert (await client.post(f"/api/orders/{oid}/items", json={"asset_brand": "X"}, headers=h)).status_code == 422

    # only a name: no number and no label, until it is given one
    r = (await client.post(f"/api/orders/{oid}/items", json={"label": "<b>Charger</b>"}, headers=h)).json()
    iid = r["id"]
    row = (await client.post(f"/api/orders/{oid}/items/labels", json={}, headers=h)).json()["items"][2]
    assert (row["number"], row["qr"], row["bar"]) == (None, None, None)
    line = (await client.post(f"/api/orders/{oid}/lines", json={"description": "Test", "kind": "custom", "line_type": "labour", "qty": 1,
                                                                "unit_price": 5, "order_item_id": iid}, headers=h))
    assert line.status_code in (200, 201), line.text
    for _ in range(2):
        items = (await client.post(f"/api/orders/{oid}/items/{iid}/number", headers=h)).json()["items"]
    assert len(items) == 3 and items[2]["id"] == iid and items[2]["line_count"] == 1
    assert items[2]["asset"]["serial"] and items[2]["asset"]["client_id"] == cid
    row = (await client.post(f"/api/orders/{oid}/items/labels", json={}, headers=h)).json()["items"][2]
    assert row["number"] == items[2]["asset"]["serial"] and "<b>" not in row["qr"] + row["bar"]


async def test_a_long_number_has_no_barcode(client, db):
    h, cid = await _phones(client)
    r = await _create(client, h, {"client_id": cid, "complaint": "x", "asset_vin": VIN, "more_items": [{"asset_imei": "352099001761481"}, {"asset_serial": "É1"}]})
    assert r.status_code == 201, r.text
    vin, imei, odd = (await client.post(f"/api/orders/{r.json()['id']}/items/labels", json={}, headers=h)).json()["items"]
    assert vin["bar"] is None and odd["bar"] is None
    assert _read(_svg(vin["qr"]), 21, "vin") == VIN and _width(imei["bar"]) <= 50
    assert _read(_svg(imei["bar"]), _width(imei["bar"]), "imei") == "352099001761481"


async def test_other_shops_and_roles(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", **await _given(client, h, "A")})).json()["id"]
    theirs, _ = await _phones(client)
    iid = (await client.get(f"/api/orders/{oid}/items", headers=h)).json()["items"][0]["id"]
    assert (await client.post(f"/api/orders/{oid}/items/labels", json={}, headers=theirs)).status_code == 404
    assert (await client.post(f"/api/orders/{oid}/items/{iid}/number", headers=theirs)).status_code == 404


async def test_labels_need_a_right_to_see_items_or_book_them_in(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", **await _given(client, h, "A")})).json()["id"]
    org = (await client.get("/api/auth/me", headers=h)).json()["org_id"]
    for perms, says in (({}, 403), ({"can_view_asset_info": True}, 200), ({"can_create_tickets": True}, 200)):
        them, _, _ = await _staff(client, db, org, f"l{uuid.uuid4().hex[:8]}@example.com", perms)
        r = await client.post(f"/api/orders/{oid}/items/labels", json={}, headers=them)
        assert r.status_code == says, (perms, r.text)


async def test_a_code_the_form_asks_for_is_asked_of_each_item(client, db):
    h, cid = await _phones(client)
    tid = (await client.get("/api/forms/types", headers=h)).json()["items"][0]["id"]
    await _field(db, tid, "passcode_9", "Passcode", required=True)
    a, b = [await _given(client, h, m) for m in "AB"]
    body = {"client_id": cid, "type_id": tid, "complaint": "x", **a, "device_passcode": "1"}
    r = await _create(client, h, {**body, "more_items": [b]})
    assert r.status_code == 422 and r.json()["detail"]["item"] == 1, r.text
    r = await _create(client, h, {**body, "more_items": [{**b, "device_passcode": "2"}]})
    assert r.status_code == 201, r.text


async def _bob(client, h):
    bob = (await client.post("/api/clients", json={"name": "Bob", "phone": "+15550002"}, headers=h)).json()["id"]
    return bob, (await client.post("/api/assets", json={"client_id": bob, "brand": "Nokia", "serial": "BOB1"}, headers=h)).json()["id"]


async def _items(client, h, oid):
    return (await client.get(f"/api/orders/{oid}/items", headers=h)).json()["items"]


async def test_the_problem_of_a_single_item_is_kept(client, db):
    h, cid = await _phones(client)
    r = await _create(client, h, {"client_id": cid, "complaint": "Two came in", "item_complaint": "No sound", "asset_serial": "K1"})
    assert r.status_code == 201, r.text
    assert [i["complaint"] for i in await _items(client, h, r.json()["id"])] == ["No sound"]
    # nothing to keep it on: it goes with what the customer said
    r = await _create(client, h, {"client_id": cid, "complaint": "Came in", "item_complaint": "No sound"})
    assert r.json()["complaint"] == "Came in\nNo sound", r.text
    await client.put("/api/staff/company", json={"multi_asset_jobs": False}, headers=h)
    r = await _create(client, h, {"client_id": cid, "item_complaint": "No sound", "asset_serial": "K2"})
    assert r.status_code == 201 and r.json()["complaint"] == "No sound", r.text


async def test_a_retried_add_adds_one_item(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", **await _given(client, h, "A")})).json()["id"]
    url = f"/api/orders/{oid}/items"
    for body in (await _given(client, h, "B"), {"label": "Charger"}):
        key = {**h, "Idempotency-Key": uuid.uuid4().hex}
        one, two = [await client.post(url, json=body, headers=key) for _ in range(2)]
        assert (one.status_code, two.json()["id"]) == (201, one.json()["id"]), two.text
    assert len(await _items(client, h, oid)) == 3
    # sent again under another key: it says where the number is, and nothing is added
    b = (await _items(client, h, oid))[1]["asset"]["serial"]
    r = await client.post(url, json={"asset_generate": True, "asset_serial": b}, headers=h)
    assert r.status_code == 409 and "already on this job" in r.json()["detail"], r.text
    assert len(await _items(client, h, oid)) == 3


async def test_another_customers_item_follows_the_first_items_rule(client, db):
    h, cid = await _phones(client)
    bob, bobs = await _bob(client, h)
    r = await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "K1", "more_items": [{"device_id": bobs}]})
    assert r.status_code == 201, r.text
    assert [i["asset"]["client_id"] for i in await _items(client, h, r.json()["id"])] == [cid, bob]     # the owner stays the same
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "K2"})).json()["id"]
    r = await client.post(f"/api/orders/{oid}/items", json={"asset_id": bobs}, headers=h)
    assert r.status_code == 201 and r.json()["items"][1]["asset"]["client_id"] == bob, r.text
    # typed, not picked: still refused by name, and never another shop's
    r = await client.post(f"/api/orders/{oid}/items", json={"asset_serial": "bob-1"}, headers=h)
    assert r.status_code == 409
    theirs, _ = await _phones(client)
    _, far = await _bob(client, theirs)
    assert (await client.post(f"/api/orders/{oid}/items", json={"asset_id": far}, headers=h)).status_code == 422
    assert (await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "K3", "more_items": [{"device_id": far}]})).status_code == 404


async def test_words_that_are_not_numbers(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "K1"})).json()["id"]
    before = await _counts(db)
    for text in ("N/A", "---"):
        r = await client.post(f"/api/orders/{oid}/items", json={"asset_serial": text, "label": "Case"}, headers=h)
        assert r.status_code == 422 and "Generate" in r.json()["detail"], r.text
    assert (await _counts(db))[1:4] == before[1:4]
    r = await client.post(f"/api/orders/{oid}/items", json={"asset_serial": "K9", "label": "Case"}, headers=h)
    assert r.json()["items"][1]["label"] == "Case"


async def test_a_named_item_gets_the_kind_of_the_main_one(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "K1", "asset_type": "Tablet"})).json()["id"]
    bare = (await _create(client, h, {"client_id": cid, "complaint": "x"})).json()["id"]
    name = "n" * 96 + " END"
    first = (await client.get("/api/settings/asset-groups", headers=h)).json()["items"][0]["label"]
    for job, kind in ((oid, "Tablet"), (bare, first)):
        url = f"/api/orders/{job}/items"
        assert (await client.post(url, json={"label": name + "x"}, headers=h)).status_code == 422
        iid = (await client.post(url, json={"label": name}, headers=h)).json()["id"]
        it = (await client.post(f"{url}/{iid}/number", headers=h)).json()["items"][-1]["asset"]
        assert (it["model"], it["asset_type"]) == (name, kind)


async def test_one_open_ticket_looks_at_every_item(client, db):
    h, cid = await _phones(client)
    await db.execute(update(Organisation).values(asset_one_open_ticket=True))
    await db.commit()
    r = await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "P1", "more_items": [{"asset_serial": "P2"}]})
    assert r.status_code == 201, r.text
    r = await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "P2"})
    assert r.status_code == 409 and "open work order" in r.text
    r = await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "P3", "more_items": [{"asset_serial": "P2"}]})
    assert r.status_code == 409 and r.json()["detail"]["item"] == 1
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": "P4"})).json()["id"]
    r = await client.post(f"/api/orders/{oid}/items", json={"asset_serial": "P2"}, headers=h)
    assert r.status_code == 409 and "open work order" in r.text
    # an estimate is not a ticket, until it becomes a job
    est = await _create(client, h, {"client_id": cid, "complaint": "x", "is_estimate": True, "asset_serial": "P5", "more_items": [{"asset_serial": "P2"}]})
    assert est.status_code == 201, est.text
    r = await client.post(f"/api/orders/{est.json()['id']}/convert", json={}, headers=h)
    assert r.status_code == 409 and "open work order" in r.text


@on_postgres
async def test_two_jobs_with_the_same_numbers_the_other_way_round(client, db):
    h, cid = await _phones(client)

    def job(n):
        return {"client_id": cid, "complaint": "x", "asset_serial": n[0], "more_items": [{"asset_serial": s} for s in n[1:]]}
    for t in range(4):
        n = [f"S{t}A{i}X" for i in range(8)]
        got = await asyncio.gather(_create(client, h, job(n)), _create(client, h, job(n[::-1])))
        assert {r.status_code for r in got} <= {201, 409}, [r.text for r in got]
        assert 201 in {r.status_code for r in got}
    assert (await _counts(db))[1:3] == [32, 32]


@on_postgres
async def test_a_job_opened_and_added_to_at_the_same_moment(client, db):
    h, cid = await _phones(client)
    oid = (await _create(client, h, {"client_id": cid, "complaint": "x", **await _given(client, h, "A")})).json()["id"]
    url = f"/api/orders/{oid}/items"
    got = await asyncio.gather(*[client.post(f"{url}/labels", json={}, headers=h) for _ in range(4)],
                               *[client.get(url, headers=h) for _ in range(3)])
    assert {r.status_code for r in got} == {200} and len(await _items(client, h, oid)) == 1
    for n in range(47):
        assert (await client.post(url, json={"label": f"c{n}"}, headers=h)).status_code == 201
    got = await asyncio.gather(*[client.post(url, json={"label": f"z{n}"}, headers=h) for n in range(6)])
    assert sorted(r.status_code for r in got) == [201, 201, 422, 422, 422, 422]
    assert len(await _items(client, h, oid)) == 50


async def test_a_collected_item_can_come_in_again(client, db):
    h, cid = await _phones(client)
    await db.execute(update(Organisation).values(asset_one_open_ticket=True))
    await db.commit()

    async def job(*numbers):
        return await _create(client, h, {"client_id": cid, "complaint": "x", "asset_serial": numbers[0], "more_items": [{"asset_serial": n} for n in numbers[1:]]})
    oid = (await job("P1", "P2", "P3")).json()["id"]
    first, second, _ = await _items(client, h, oid)
    assert [(await job(n)).status_code for n in ("P1", "P2", "P3")] == [409] * 3
    for it in (first, second):
        r = await client.patch(f"/api/orders/{oid}/items/{it['id']}", json={"collected": True}, headers=h)
        assert r.status_code == 200, r.text
    assert [(await job(n)).status_code for n in ("P1", "P2", "P3")] == [201, 201, 409]
    # each is on its new job now, so it can't be put back on the old one, nor on a third
    assert [(await job(n)).status_code for n in ("P1", "P2")] == [409, 409]
    r = await client.patch(f"/api/orders/{oid}/items/{second['id']}", json={"collected": False}, headers=h)
    assert r.status_code == 409 and "open work order" in r.text


async def _worker(client, db, h, perms, **scope):
    rid = (await client.post("/api/staff/roles", json={"name": "R" + uuid.uuid4().hex[:5], "permissions": perms}, headers=h)).json()["id"]
    if scope:
        await db.execute(update(Role).where(Role.id == rid).values(**scope))
        await db.commit()
    email = f"s{uuid.uuid4().hex[:6]}@test.dev"
    r = await client.post("/api/staff/employees", json={"name": "Tech", "email": email, "password": "pw-test-12345", "role_id": rid}, headers=h)
    assert r.status_code < 300, r.text
    token = (await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, r.json()["id"]


async def test_the_passcode_of_every_item_follows_the_first_items_limits(client, db):
    h, cid = await _phones(client)
    body = {"client_id": cid, "complaint": "x", "asset_serial": "A1", "device_passcode": "1111",
            "more_items": [{"asset_serial": f"A{n}", "device_passcode": str(n) * 4} for n in (2, 3, 4)]}
    r = await _create(client, h, body)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    items = await _items(client, h, oid)

    async def codes(who):
        return [(await client.get(f"/api/assets/{i['asset_id']}/passcode", headers=who)).status_code for i in items]

    async def job(**values):
        await db.execute(update(Order).where(Order.id == oid).values(**values))
        await db.commit()
    sees = {"can_view_asset_info": True, "can_create_tickets": True}
    row = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    here, status = row.location_id, row.status
    away = Location(org_id=row.org_id, name="Away")
    db.add(away)
    await db.commit()
    away_id = away.id

    own, me = await _worker(client, db, h, sees, order_scope="own")
    await job(assigned_to_id=None, manager_id=None)
    assert await codes(own) == [403] * 4
    await job(assigned_to_id=me)
    assert await codes(own) == [200] * 4
    assert (await client.get(f"/api/assets/{items[1]['asset_id']}/passcode", headers=own)).json()["passcode"] == "2222"

    there, _ = await _worker(client, db, h, sees, location_scope="selected", location_ids=f'["{here}"]')
    assert await codes(there) == [200] * 4
    await job(location_id=away_id)
    assert await codes(there) == [403] * 4
    await job(location_id=here)

    hidden, _ = await _worker(client, db, h, sees, hidden_status_keys=f'["{status}"]')
    other, _ = await _worker(client, db, h, sees, hidden_status_keys='["some_other"]')
    assert (await codes(hidden), await codes(other)) == ([403] * 4, [200] * 4)

    blind, them = await _worker(client, db, h, {"can_create_tickets": True}, order_scope="own")
    await job(manager_id=them)
    assert await codes(blind) == [403] * 4
    theirs, _ = await _phones(client)
    assert await codes(theirs) == [404] * 4

    # taken off the job, or split off to someone else's: no longer theirs
    url = f"/api/orders/{oid}/items"
    assert (await client.delete(f"{url}/{items[2]['id']}", headers=h)).status_code == 200
    r = await client.post(f"{url}/{items[3]['id']}/split", headers=h)
    assert r.status_code == 201, r.text
    await db.execute(update(Order).where(Order.split_from_order_id == oid).values(assigned_to_id=None, manager_id=None))
    await db.commit()
    assert await codes(own) == [200, 200, 403, 403]


@on_postgres
async def test_one_open_ticket_when_two_people_pick_and_type_the_same_item(client, db):
    h, cid = await _phones(client)
    await db.execute(update(Organisation).values(asset_one_open_ticket=True))
    await db.commit()
    for n in range(5):
        item = (await client.post("/api/assets", json={"client_id": cid, "serial": f"RACE{n}Z", "imei": f"35209900176148{n}"}, headers=h)).json()["id"]
        base = {"client_id": cid, "complaint": "x"}
        got = await asyncio.gather(
            _create(client, h, {**base, "device_id": item}),
            _create(client, h, {**base, "asset_serial": f"OTHER{n}", "more_items": [{"asset_serial": f"race{n}z"}]}),
            _create(client, h, {**base, "asset_imei": f"35209900176148{n}"}))
        assert sorted(r.status_code for r in got) == [201, 409, 409], [r.text[:200] for r in got]
