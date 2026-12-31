"""Job checklists: the part-or-service answer, clearing an answer, the closed-job lock on every
changing route, the fill-in right on its own, and what the customer's page may show."""
import asyncio
import json
import os
import uuid

import pytest
from sqlalchemy import select

from backend.models import OrderChecklistItem, OrderStatus, Recommendation

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="row locks need Postgres")
PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5E"
       "rkJggg==")
PRICE = 90417355        # long enough never to turn up by chance in a random id or a time

ITEMS = [
    {"label": "Screen works", "field_kind": "check_result", "client_visible": True},
    {"label": "Staff only check", "field_kind": "check_result", "client_visible": False},
    {"label": "Part used", "field_kind": "catalog_pick", "required": True, "client_visible": True},
    {"label": "Bench note", "field_kind": "textarea", "required": False, "client_visible": False},
    {"label": "Photo of the back", "field_kind": "file", "required": False, "client_visible": True},
    {"label": "Accessories", "field_kind": "multiselect", "options": ["Case", "Cable"], "required": False,
     "client_visible": True},
]


async def _tpl(client, h, items=ITEMS, name="Internal template name", **extra):
    r = await client.post("/api/checklist-templates", headers=h, json={
        "name": name, "scope": "all", **extra,
        "steps": [{"title": "Internal step", "sections": [{"title": "Internal section", "items": items}]}]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _order(client, h):
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    r = await client.post("/api/orders", json={"location_id": loc, "complaint": "x"}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _attach(client, h, oid, tid):
    r = await client.post(f"/api/orders/{oid}/checklists", json={"template_id": tid}, headers=h)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    items = (await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=h)).json()["items"]
    return cid, {i["label"]: i for i in items}


async def _fill(client, h, oid, cid, item, body):
    return await client.patch(f"/api/orders/{oid}/checklists/{cid}/items/{item['id']}", json=body, headers=h)


async def _product(client, h, name="Glass back"):
    r = await client.post("/api/inventory/parts", json={"name": name, "sku": f"S{uuid.uuid4().hex[:6]}",
                                                        "sell_price": PRICE}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _file(client, h, data=PNG, mime="image/png"):
    r = await client.post("/api/media", headers=h, json={"data": data, "name": "a", "mime": mime})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _role(client, h, **perms):
    r = await client.post("/api/settings/rbac/roles", headers=h,
                          json={"name": f"R-{uuid.uuid4().hex[:4]}", "permissions": perms})
    assert r.status_code == 201, r.text
    email = f"tm-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", headers=h, json={
        "name": "Tm", "email": email, "password": "pw-test-12345", "role_id": r.json()["id"]})
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _move(client, h, oid, key):
    return await client.patch(f"/api/orders/{oid}/status", json={"status": key}, headers=h)


@pytest.mark.asyncio
async def test_part_or_service_answer_counts_as_done_and_lets_the_job_close(client, tenant):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant, [ITEMS[2]]))
    pid = await _product(client, tenant)
    assert (await _move(client, tenant, oid, "done")).status_code == 409

    r = await _fill(client, tenant, oid, cid, items["Part used"],
                    {"value": {"kind": "product", "ref_id": pid, "name": "typed by the caller", "price": 5}})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["value"] == {"kind": "product", "ref_id": pid, "name": "Glass back"}
    assert r.json()["item"]["done"] is True and r.json()["summary"]["status"] == "completed"
    order = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    assert order["lines"] == [] and order["checklists_pending"] is False    # an answer, not a job line
    assert (await _move(client, tenant, oid, "done")).status_code == 200


@pytest.mark.asyncio
async def test_part_or_service_answer_must_be_in_this_shops_catalogue(client, tenant):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant))
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "A", "email": f"o-{uuid.uuid4().hex[:8]}@t.dev", "password": "pw-test-12345"})
    theirs = await _product(client, {"Authorization": f"Bearer {r.json()['access_token']}"}, "Not yours")
    for bad in ({"kind": "product", "ref_id": theirs}, {"kind": "bundle", "ref_id": "x"}, {"kind": "service"},
                {"kind": "product", "ref_id": ["x"]}, "Glass back", ["x"]):
        r = await _fill(client, tenant, oid, cid, items["Part used"], {"value": bad})
        assert r.status_code == 422, (bad, r.text)


@pytest.mark.asyncio
async def test_an_answer_can_be_cleared_and_files_alone_keep_it(client, tenant):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant, [ITEMS[0]]))
    it = items["Screen works"]
    assert (await _fill(client, tenant, oid, cid, it, {"value": "fail"})).json()["summary"]["result"] == "failed"
    kept = (await _fill(client, tenant, oid, cid, it, {"file_ids": []})).json()["item"]
    assert kept["value"] == "fail" and kept["done"] is True
    r = (await _fill(client, tenant, oid, cid, it, {"value": None})).json()
    assert r["item"]["value"] is None and r["item"]["done"] is False and r["item"]["done_at"] is None
    assert r["summary"]["status"] == "in_progress" and r["summary"]["result"] is None
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["checklists_pending"] is True


@pytest.mark.asyncio
async def test_an_answer_says_who_gave_it_and_a_later_photo_does_not_change_that(client, tenant):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant, [ITEMS[0], ITEMS[4]]))
    screen, photo = items["Screen works"], items["Photo of the back"]
    assert screen["done_by_name"] is None and screen["done_at"] is None
    tech = await _role(client, tenant, can_edit_checklist=True)
    first = await _fill(client, tech, oid, cid, screen, {"value": "pass"})
    assert first.status_code == 200, first.text
    first = first.json()["item"]
    assert first["done_by_name"] == "Tm" and first["done_at"]

    me = (await client.get("/api/auth/me", headers=tenant)).json()["name"]
    files = {"file_ids": [await _file(client, tenant)]}
    later = (await _fill(client, tenant, oid, cid, screen, files)).json()["item"]
    assert later["file_ids"] and (later["done_by_name"], later["done_at"]) == ("Tm", first["done_at"])
    again = (await _fill(client, tenant, oid, cid, screen, {"value": "fail"})).json()["item"]
    assert again["done_by_name"] == me      # a new answer is whoever gave it
    assert (await _fill(client, tenant, oid, cid, photo, files)).json()["item"]["done_by_name"] == me   # here the photo is the answer
    shown = (await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=tenant)).json()["items"]
    assert [i["done_by_name"] for i in shown] == [me, me]
    gone = (await _fill(client, tenant, oid, cid, screen, {"value": None})).json()["item"]
    assert gone["done_by_name"] is None and gone["done_at"] is None


@pytest.mark.asyncio
async def test_the_older_simple_list_says_who_ticked(client, tenant):
    oid = await _order(client, tenant)
    r = await client.post(f"/api/orders/{oid}/checklist", json={"label": "Charger returned"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    item = (await client.get(f"/api/orders/{oid}/checklist", headers=tenant)).json()["items"][0]
    assert item["done_by_name"] is None
    me = (await client.get("/api/auth/me", headers=tenant)).json()["name"]
    r = await client.patch(f"/api/orders/{oid}/checklist/{item['id']}", json={"done": True}, headers=tenant)
    assert r.json()["item"]["done_by_name"] == me
    assert (await client.get(f"/api/orders/{oid}/checklist", headers=tenant)).json()["items"][0]["done_by_name"] == me


LISTS = {"can_create_checklist": True, "can_edit_checklist": True, "can_delete_checklist": True}


async def _every_change(client, h, oid, tid, cid, item, flat_id):
    """Each route that changes a checklist, the deletes last."""
    base = f"/api/orders/{oid}"
    return {
        "attach": (await client.post(f"{base}/checklists", json={"template_id": tid}, headers=h)).status_code,
        "fill": (await _fill(client, h, oid, cid, item, {"value": "pass"})).status_code,
        "clear": (await _fill(client, h, oid, cid, item, {"value": None})).status_code,
        "add": (await client.post(f"{base}/checklist", json={"label": "Late", "required": False}, headers=h)).status_code,
        "tick": (await client.patch(f"{base}/checklist/{flat_id}", json={"done": True}, headers=h)).status_code,
        "flat remove": (await client.delete(f"{base}/checklist/{flat_id}", headers=h)).status_code,
        "remove": (await client.delete(f"{base}/checklists/{cid}", headers=h)).status_code,
    }


async def _job_with_both_lists(client, h):
    oid = await _order(client, h)
    tid = await _tpl(client, h, [{**ITEMS[0], "required": False}], name=f"T-{uuid.uuid4().hex[:6]}")
    cid, items = await _attach(client, h, oid, tid)
    r = await client.post(f"/api/orders/{oid}/checklist", json={"label": "Old", "required": False}, headers=h)
    return oid, tid, cid, items["Screen works"], r.json()["items"][0]["id"]


@pytest.mark.asyncio
async def test_closed_job_refuses_every_checklist_change_until_reopened(client, tenant):
    T = await _role(client, tenant, **LISTS, can_edit_closed_ticket=False)
    job = await _job_with_both_lists(client, tenant)
    oid = job[0]
    was = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["status"]
    assert (await _move(client, tenant, oid, "done")).status_code == 200
    got = await _every_change(client, T, *job)
    assert set(got.values()) == {403}, got
    r = await _fill(client, T, oid, job[2], job[3], {"value": "pass"})
    assert "Edit closed work orders" in r.json()["detail"]
    assert (await client.get(f"/api/orders/{oid}/checklists/{job[2]}", headers=T)).status_code == 200    # still readable

    assert (await _move(client, tenant, oid, was)).status_code == 200
    got = await _every_change(client, T, *job)
    assert set(got.values()) <= {200, 201}, got


@pytest.mark.asyncio
async def test_status_that_locks_edits_stops_everyone(client, tenant, db):
    job = await _job_with_both_lists(client, tenant)
    key = (await client.get(f"/api/orders/{job[0]}", headers=tenant)).json()["status"]
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.key == key, OrderStatus.record_type == "work_order"))).scalars().first()
    st.locks_edits = True
    await db.commit()
    got = await _every_change(client, tenant, *job)
    assert set(got.values()) == {409}, got


@pytest.mark.asyncio
async def test_a_status_can_still_attach_its_checklist_on_closing(client, tenant):
    await _tpl(client, tenant, auto_status_keys=[{"record_type": "work_order", "key": "done"}])
    T = await _role(client, tenant, can_edit_tickets=True, can_close_tickets=True,
                    can_edit_closed_ticket=False)
    oid = await _order(client, tenant)
    assert (await _move(client, T, oid, "done")).status_code == 200
    assert len((await client.get(f"/api/orders/{oid}/checklists", headers=tenant)).json()["items"]) == 1


@pytest.mark.asyncio
async def test_fill_in_right_works_on_its_own_and_is_needed(client, tenant):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant))
    only = await _role(client, tenant, can_edit_checklist=True, can_edit_tickets=False,
                       can_create_checklist=False, can_delete_checklist=False)
    assert (await _fill(client, only, oid, cid, items["Screen works"], {"value": "pass"})).status_code == 200
    without = await _role(client, tenant, can_edit_checklist=False)
    assert (await _fill(client, without, oid, cid, items["Screen works"], {"value": "fail"})).status_code == 403


@pytest.mark.asyncio
async def test_customer_page_shows_flagged_answers_and_nothing_else(client, tenant, db):
    oid = await _order(client, tenant)
    cid, items = await _attach(client, tenant, oid, await _tpl(client, tenant))
    pid = await _product(client, tenant)
    token = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["public_token"]
    url = f"/api/public/track/{token}"
    assert (await client.get(url)).json()["checklist"] == []      # nothing answered yet

    fid = (await client.post("/api/media", json={"data": PNG, "name": "secret-name.png", "mime": "image/png"},
                             headers=tenant)).json()["id"]
    for label, body in {
        "Screen works": {"value": "pass", "file_ids": [fid]},
        "Staff only check": {"value": "fail"},
        "Part used": {"value": {"kind": "product", "ref_id": pid}},
        "Bench note": {"value": "passcode 48210377"},
        "Photo of the back": {"file_ids": [fid]},
        "Accessories": {"value": ["Case"]},
    }.items():
        assert (await _fill(client, tenant, oid, cid, items[label], body)).status_code == 200, label
    r = await client.post(f"/api/orders/{oid}/checklist", json={"label": "Old simple item"}, headers=tenant)
    await client.patch(f"/api/orders/{oid}/checklist/{r.json()['items'][0]['id']}", json={"done": True}, headers=tenant)

    page = await client.get(url)
    assert page.json()["checklist"] == [
        {"label": "Screen works", "field_kind": "check_result", "value": "pass"},
        {"label": "Part used", "field_kind": "catalog_pick", "value": "Glass back"},
        {"label": "Photo of the back", "field_kind": "file", "value": None},
        {"label": "Accessories", "field_kind": "multiselect", "value": ["Case"]},
    ]
    # Long made-up numbers: a short one turns up by chance in the page's random ids. A price is looked
    # for with and without its commas.
    plain = page.text.replace(",", "")
    for hidden in ("Staff only check", "Bench note", "48210377", "Old simple item", "Internal", str(PRICE),
                   pid, fid, "secret-name", "done_by"):
        assert hidden not in page.text and hidden not in plain, hidden

    # an answer stored in an odd shape gives up its name at most
    row = (await db.execute(select(OrderChecklistItem).where(
        OrderChecklistItem.id == items["Part used"]["id"]))).scalar_one()
    row.value = json.dumps({"name": "Glass back", "cost_price": 3133731337, "staff": "Priya"})
    await db.commit()
    page = await client.get(url)
    assert "3133731337" not in page.text and "Priya" not in page.text


@pytest.mark.asyncio
async def test_customer_page_never_shows_another_jobs_checks(client, tenant):
    tid = await _tpl(client, tenant)
    a, b = await _order(client, tenant), await _order(client, tenant)
    cid, items = await _attach(client, tenant, a, tid)
    await _fill(client, tenant, a, cid, items["Screen works"], {"value": "pass"})
    token = (await client.get(f"/api/orders/{b}", headers=tenant)).json()["public_token"]
    assert (await client.get(f"/api/public/track/{token}")).json()["checklist"] == []


async def _two_people(client, tenant, items=ITEMS):
    """A job with one checklist, a technician ("Tm") and the shop's owner."""
    oid = await _order(client, tenant)
    cid, made = await _attach(client, tenant, oid, await _tpl(client, tenant, items))
    me = (await client.get("/api/auth/me", headers=tenant)).json()["name"]
    return oid, cid, made, await _role(client, tenant, can_edit_checklist=True), me


@pytest.mark.asyncio
async def test_an_answer_someone_else_gave_meanwhile_is_not_overwritten(client, tenant):
    oid, cid, items, tech, me = await _two_people(client, tenant)
    it = items["Screen works"]
    assert (await _fill(client, tech, oid, cid, it, {"value": "fail", "was": None})).status_code == 200
    r = await _fill(client, tenant, oid, cid, it, {"value": "pass", "was": None})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {"code": "answer_changed",
                                  "message": "Tm has changed this answer since you opened it. Yours wasn't saved."}
    # the same answer twice is nobody's loss, and the first one keeps their name
    r = await _fill(client, tenant, oid, cid, it, {"value": "fail", "was": None})
    assert r.status_code == 200 and r.json()["item"]["done_by_name"] == "Tm"
    # having seen it, it can be changed
    r = await _fill(client, tenant, oid, cid, it, {"value": "pass", "was": "fail"})
    assert r.status_code == 200 and r.json()["item"]["done_by_name"] == me
    # cleared meanwhile
    await _fill(client, tech, oid, cid, it, {"value": None, "was": "pass"})
    r = await _fill(client, tenant, oid, cid, it, {"value": "caution", "was": "pass"})
    assert r.status_code == 409 and "Someone has cleared this answer" in r.json()["detail"]["message"]
    # an older caller doesn't say what it was showing, and is not checked
    assert (await _fill(client, tenant, oid, cid, it, {"value": "caution"})).status_code == 200


@pytest.mark.asyncio
async def test_two_peoples_photos_both_stay_and_taking_one_away_keeps_who_added_them(client, tenant):
    oid, cid, items, tech, me = await _two_people(client, tenant)
    it = items["Photo of the back"]
    a, b, c = [await _file(client, tenant) for _ in range(3)]
    await _fill(client, tenant, oid, cid, it, {"add_file_ids": [a]})
    both = (await _fill(client, tech, oid, cid, it, {"add_file_ids": [b, c]})).json()["item"]
    assert both["file_ids"] == [a, b, c] and both["done_by_name"] == "Tm"
    fewer = (await _fill(client, tenant, oid, cid, it, {"remove_file_ids": [c]})).json()["item"]
    assert fewer["file_ids"] == [a, b]
    assert (fewer["done_by_name"], fewer["done_at"]) == ("Tm", both["done_at"])
    whole = (await _fill(client, tenant, oid, cid, it, {"file_ids": [a]})).json()["item"]     # older callers
    assert whole["file_ids"] == [a] and (whole["done_by_name"], whole["done_at"]) == ("Tm", both["done_at"])
    none = (await _fill(client, tenant, oid, cid, it, {"remove_file_ids": [a]})).json()["item"]
    assert none["done"] is False and none["done_by_name"] is None


@pytest.mark.asyncio
async def test_each_file_says_what_it_is(client, tenant):
    oid, cid, items, _, _ = await _two_people(client, tenant)
    photo = await _file(client, tenant)
    pdf = await _file(client, tenant, "data:application/pdf;base64,JVBERi0xLjQKJSVFT0YK", "application/pdf")
    await _fill(client, tenant, oid, cid, items["Screen works"], {"add_file_ids": [photo, pdf]})
    got = (await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=tenant)).json()["items"][0]["file_types"]
    assert got[pdf] == "application/pdf" and got[photo].startswith("image/")


@pytest.mark.asyncio
async def test_ticking_a_ticked_simple_check_keeps_who_ticked_it(client, tenant):
    oid, _, _, tech, _ = await _two_people(client, tenant)
    url = f"/api/orders/{oid}/checklist"
    await client.post(url, json={"label": "Charger returned"}, headers=tenant)
    iid = (await client.get(url, headers=tenant)).json()["items"][0]["id"]
    first = (await client.patch(f"{url}/{iid}", json={"done": True}, headers=tech)).json()["item"]
    again = (await client.patch(f"{url}/{iid}", json={"done": True}, headers=tenant)).json()["item"]
    assert again == first and first["done_by_name"] == "Tm"


UPSELL = [{"label": "Battery", "field_kind": "check_result", "upsell_price": 50, "upsell_kind": "custom",
           "upsell_comparator": "fail"}]


@pytest.mark.asyncio
async def test_a_photo_does_not_bring_back_a_declined_recommendation(client, tenant, db):
    oid, cid, items, _, _ = await _two_people(client, tenant, UPSELL)
    it = items["Battery"]
    await _fill(client, tenant, oid, cid, it, {"value": "fail"})
    rec = (await db.execute(select(Recommendation).where(Recommendation.order_id == oid))).scalar_one()
    rec.status = "declined"
    await db.commit()
    for body in ({"add_file_ids": [await _file(client, tenant)]}, {"file_ids": []}, {"value": "fail"}):
        assert (await _fill(client, tenant, oid, cid, it, body)).status_code == 200
    db.expire_all()
    recs = (await db.execute(select(Recommendation.status).where(Recommendation.order_id == oid))).scalars().all()
    assert recs == ["declined"]


@pytest.mark.asyncio
async def test_prices_are_left_out_for_a_role_that_cannot_see_them_and_survive_its_edits(client, tenant):
    oid = await _order(client, tenant)
    tid = await _tpl(client, tenant, UPSELL)
    cid, items = await _attach(client, tenant, oid, tid)
    assert items["Battery"]["upsell_price"] == 50
    blind = await _role(client, tenant, can_edit_checklist=True, can_view_item_prices=False,
                        can_manage_checklist_templates=True)
    seen = [(await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=blind)).json(),
            (await _fill(client, blind, oid, cid, items["Battery"], {"value": "pass"})).json(),
            (await client.get("/api/checklist-templates", headers=blind)).json(),
            (await client.get(f"/api/checklist-templates/{tid}", headers=blind)).json()]
    assert all("upsell_price" not in json.dumps(x) for x in seen)

    check = seen[-1]["steps"][0]["sections"][0]["items"][0]
    async def save(method, path, name, item):
        r = await client.request(method, path, headers=blind, json={"name": name, "steps": [
            {"title": "S", "sections": [{"title": "", "items": [item]}]}]})
        assert r.status_code in (200, 201) and "upsell_price" not in r.text, r.text
        return r.json()["id"]
    copy = await save("POST", "/api/checklist-templates", "Copy", check)
    await save("PUT", f"/api/checklist-templates/{tid}", "Renamed", {**check, "label": "Battery health"})
    for t in (tid, copy):
        kept = (await client.get(f"/api/checklist-templates/{t}", headers=tenant)).json()
        assert kept["steps"][0]["sections"][0]["items"][0]["upsell_price"] == 50


@pg_only
@pytest.mark.asyncio
async def test_checks_answered_at_once_finish_the_list_and_one_answer_wins(client, tenant, db):
    for n in range(4):
        oid = await _order(client, tenant)
        tid = await _tpl(client, tenant, [{**UPSELL[0], "label": f"L{k}"} for k in range(4)], name=f"T{n}")
        cid, items = await _attach(client, tenant, oid, tid)
        rs = await asyncio.gather(*[_fill(client, tenant, oid, cid, i, {"value": "pass"}) for i in items.values()])
        assert [r.status_code for r in rs] == [200] * 4
        got = (await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=tenant)).json()
        assert got["summary"]["status"] == "completed"
        one = items["L0"]
        rs = await asyncio.gather(*[_fill(client, tenant, oid, cid, one, {"value": v, "was": "pass"})
                                    for v in ("fail", "caution", "unknown")])
        assert sorted(r.status_code for r in rs) == [200, 409, 409]
        await asyncio.gather(*[_fill(client, tenant, oid, cid, one, {"value": "fail"}) for _ in range(3)])
        assert len((await db.execute(select(Recommendation.id).where(Recommendation.order_id == oid))).all()) <= 1
        files = [await _file(client, tenant) for _ in range(3)]
        await asyncio.gather(*[_fill(client, tenant, oid, cid, one, {"add_file_ids": [f]}) for f in files])
        got = (await client.get(f"/api/orders/{oid}/checklists/{cid}", headers=tenant)).json()["items"][0]
        assert sorted(got["file_ids"]) == sorted(files)
