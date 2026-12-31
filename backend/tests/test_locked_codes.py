"""Unlock codes stay locked: what counts as one, when the item's code may change, the daily sweep,
the rules that ask whether a code is filled in, and every place a code must never show."""
import json

import pytest
from sqlalchemy import inspect, literal_column, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import AuditLog, Client, CustomField, Device, Order
from backend.services import crypto, locked_codes
from backend.tests.test_create_job_rules import _layout, _old_field, _org, _person, _type

pytestmark = pytest.mark.asyncio


async def _field(db, tid, key, label, kind="text", **more):
    f = CustomField(org_id=(await _org(db)).id, type_id=tid, entity_type="order", field_key=key, field_label=label,
                    field_type=kind, sort_order=5, **more)
    db.add(f)
    await db.commit()
    return f


async def _job(client, H, tid, cid, serial="S1", **more):
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_serial": serial, **more}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


async def _old_values(db, oid, values):
    """Values saved on the job before codes were locked, without going through the app."""
    await db.execute(text("UPDATE orders SET custom_data = :c WHERE id = :i"), {"c": json.dumps(values), "i": oid})
    await db.commit()
    db.expunge_all()


async def _values(db, oid):
    db.expunge_all()
    return (await db.get(Order, oid)).custom_data


async def _code(client, H, dev):
    return (await client.get(f"/api/assets/{dev}/passcode", headers=H)).json()


async def _setup(client, H, db):
    tid, cid = await _type(client, H), await _person(client, H)
    await _old_field(db, tid)
    return tid, cid


# ── What counts as a code: the field's type and its label now ────────────────
async def test_a_picked_option_is_never_a_code(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "screen_lock_1", "Screen lock", "select", options=["None", "Face ID", "PIN"])
    await _field(db, tid, "passcode_2", "Passcode", "bool")
    o = await _job(client, tenant, tid, cid, device_passcode="4821", custom_data={"screen_lock_1": "Face ID", "passcode_2": True})
    assert o["custom_data"] == {"screen_lock_1": "Face ID", "passcode_2": True}
    r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"screen_lock_1": "PIN"}}, headers=tenant)
    assert r.json()["custom_data"] == {"screen_lock_1": "PIN", "passcode_2": True}
    assert await locked_codes.sweep(db) == 0
    assert await _values(db, o["id"]) == {"screen_lock_1": "PIN", "passcode_2": True}
    assert (await _code(client, tenant, o["device"]["id"]))["passcode"] == "4821"


async def test_a_renamed_field_is_what_it_is_called_now(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _field(db, tid, "notes_0", "Passcode")
    await _field(db, tid, "passcode_1", "Case colour")
    flags = {i["label"]: i["field"]["locked_code"] for i in (await _layout(client, tenant, tid))["items"] if i.get("field")}
    assert flags == {"Passcode": True, "Case colour": False}
    o = await _job(client, tenant, tid, cid, custom_data={"notes_0": "typed-1", "passcode_1": "Red"})
    assert o["custom_data"] == {"passcode_1": "Red"}
    old = await _job(client, tenant, tid, cid, "S2")
    await _old_values(db, old["id"], {"notes_0": "secret77", "passcode_1": "Blue"})
    assert await locked_codes.sweep(db) == 1
    assert await _values(db, old["id"]) == {"passcode_1": "Blue"}
    assert (await _code(client, tenant, old["device"]["id"]))["passcode"] == "secret77"


# ── Saving an open job ───────────────────────────────────────────────────────
async def test_an_old_code_the_form_carries_along_changes_nothing(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "acc_1", "Accessories")
    o = await _job(client, tenant, tid, cid)
    dev = o["device"]["id"]
    await _old_values(db, o["id"], {"passcode_0": "1111-old"})
    await client.put(f"/api/assets/{dev}/passcode", json={"passcode": "9999-new"}, headers=tenant)
    r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"passcode_0": "1111-old", "acc_1": "case"}}, headers=tenant)
    assert r.status_code == 200
    assert (await _code(client, tenant, dev))["passcode"] == "9999-new"
    assert await _values(db, o["id"]) == {"passcode_0": "1111-old", "acc_1": "case"}      # the sweep moves it
    # a code typed there now is the item's; the one it replaces is kept
    await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"passcode_0": "2222"}}, headers=tenant)
    got = await _code(client, tenant, dev)
    assert got["passcode"] == "2222" and [e["code"] for e in got["earlier"]] == ["9999-new"]


async def test_two_codes_typed_on_one_job_are_both_kept(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "pattern_lock_1", "Pattern lock")
    o = await _job(client, tenant, tid, cid, device_passcode="4821", custom_data={"pattern_lock_1": "L shape"})
    assert await _code(client, tenant, o["device"]["id"]) == {"passcode": "4821, Pattern lock: L shape", "earlier": []}
    found = (await client.get("/api/assets/lookup?q=S1", headers=tenant)).json()["items"][0]
    assert found["has_passcode"] is True and "4821" not in str(found)
    long = "9" * 140        # more than the locked field holds
    o = await _job(client, tenant, tid, cid, "S2", custom_data={"passcode_0": long})
    assert o["custom_data"] == {} and o["device"]["has_passcode"]
    assert [e["code"] for e in (await _code(client, tenant, o["device"]["id"]))["earlier"]] == [long]


# ── The daily sweep ──────────────────────────────────────────────────────────
async def test_the_sweep_keeps_the_items_code_and_loses_none(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    o = await _job(client, tenant, tid, cid, device_passcode="now-1")
    dev = o["device"]["id"]
    await _old_values(db, o["id"], {"passcode_0": "old-2", "note": "n"})
    assert await locked_codes.sweep(db) == 1
    assert await _values(db, o["id"]) == {"note": "n"}
    assert await _code(client, tenant, dev) == {
        "passcode": "now-1", "earlier": [{"code": "old-2", "label": "Passcode", "job": o["order_number"]}]}
    # removing the item's passcode removes them all
    r = await client.put(f"/api/assets/{dev}/passcode", json={"passcode": None}, headers=tenant)
    assert r.json()["has_passcode"] is False
    assert await _code(client, tenant, dev) == {"passcode": None, "earlier": []}


async def test_the_sweep_reads_the_job_again_before_it_writes(client, tenant, db, monkeypatch):
    tid, cid = await _setup(client, tenant, db)
    o = await _job(client, tenant, tid, cid)
    await _old_values(db, o["id"], {"passcode_0": "55", "note": "before"})
    real, done = locked_codes._sweep_job, []

    async def sweep_job(*a):
        if not done:        # someone saves the job after the sweep read its page, before it takes this job
            done.append(1)
            async with AsyncSession(db.bind) as other:
                await _old_values(other, o["id"], {"passcode_0": "55", "note": "typed by staff"})
        return await real(*a)
    monkeypatch.setattr(locked_codes, "_sweep_job", sweep_job)
    assert await locked_codes.sweep(db) == 1 and done
    assert await _values(db, o["id"]) == {"note": "typed by staff"}


async def test_one_bad_job_stops_nothing_and_its_code_is_not_logged(client, tenant, db, monkeypatch, caplog):
    tid, cid = await _setup(client, tenant, db)
    ids = []
    for n in range(3):
        ids.append((await _job(client, tenant, tid, cid, f"S{n}"))["id"])
        await _old_values(db, ids[-1], {"passcode_0": f"code-{n}"})
    real = crypto.encrypt

    def encrypt(v):
        if v == "code-1":
            raise RuntimeError(f"cannot store {v}")
        return real(v)
    monkeypatch.setattr(crypto, "encrypt", encrypt)
    assert await locked_codes.sweep(db) == 2
    assert [await _values(db, i) for i in ids] == [{}, {"passcode_0": "code-1"}, {}]
    assert ids[1] in caplog.text and "RuntimeError" in caplog.text and "code-1" not in caplog.text


async def test_the_encryption_step_runs_when_the_sweep_fails(monkeypatch):
    from backend.core import scheduled
    from backend.db import secret_json
    ran = []

    async def broken(db):
        raise RuntimeError("the code is 4821")
    monkeypatch.setattr(locked_codes, "sweep", broken)
    monkeypatch.setattr(secret_json, "encrypt_plain_rows", lambda conn: ran.append(1) or 0)
    with pytest.raises(RuntimeError) as e:
        await scheduled.encrypt_plain_passcodes()
    assert ran and "4821" not in str(e.value)


# ── Rules that ask whether it is filled in ───────────────────────────────────
async def _needed_to_close(client, H, tid, fid):
    items = [{"ref": i["ref"], "visible": i["visible"], "required": "close" if i["ref"] == f"cf:{fid}" else i["require"]}
             for i in (await _layout(client, H, tid))["items"]]
    assert (await client.put("/api/forms/layout", json={"form": "order", "type_id": tid, "items": items}, headers=H)).status_code == 200


async def _close(client, H, oid):
    return await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=H)


async def test_a_code_on_the_item_counts_when_closing(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    f = await _old_field(db, tid)
    await _needed_to_close(client, tenant, tid, f.id)
    o = await _job(client, tenant, tid, cid)
    r = await _close(client, tenant, o["id"])
    assert r.status_code == 409 and "Passcode" in r.text
    await client.put(f"/api/assets/{o['device']['id']}/passcode", json={"passcode": "4821"}, headers=tenant)
    assert (await _close(client, tenant, o["id"])).status_code == 200
    swept = await _job(client, tenant, tid, cid, "S2")
    await _old_values(db, swept["id"], {"passcode_0": "55"})
    assert await locked_codes.sweep(db) == 1
    assert (await _close(client, tenant, swept["id"])).status_code == 200


async def test_a_code_on_the_item_counts_for_show_when_and_status_rules(client, tenant, db):
    from backend.routers.forms import status_gate_block
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    code = await _old_field(db, tid)
    after = await _field(db, tid, "tested_1", "Unlock tested", show_when_field_key="passcode_0", show_when_op="filled")
    await _needed_to_close(client, tenant, tid, after.id)
    o = await _job(client, tenant, tid, cid, device_passcode="0000")
    r = await _close(client, tenant, o["id"])
    assert r.status_code == 409 and "Unlock tested" in r.text
    code = await db.get(CustomField, code.id)
    code.gate_status_key, code.gate_comparator, code.gate_value = "done", "is", "0000"
    await db.commit()
    assert "Passcode" in await status_gate_block(db, code.org_id, await db.get(Order, o["id"]), "done")
    # the same at intake
    after = await db.get(CustomField, after.id)
    after.required = True
    await db.commit()
    r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_serial": "S9", "device_passcode": "1"}, headers=tenant)
    assert r.status_code == 422 and "Unlock tested" in r.text


# ── A copy never carries one ─────────────────────────────────────────────────
@pytest.mark.parametrize("path", ["continue", "duplicate"])
async def test_a_linked_job_or_copy_never_gets_an_unswept_code(client, tenant, db, path):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _field(db, tid, "notes_0", "Passcode")
    await _field(db, tid, "acc_1", "Accessories")
    await _field(db, tid, "passcode_1", "Case colour")
    o = await _job(client, tenant, tid, cid)
    await _close(client, tenant, o["id"])
    await _old_values(db, o["id"], {"notes_0": "secret77", "passcode_9": "deleted field", "acc_1": "case", "passcode_1": "Red"})
    r = await client.post(f"/api/orders/{o['id']}/{path}", json={}, headers=tenant)
    assert r.status_code == 201, r.text
    assert await _values(db, r.json()["id"]) == {"acc_1": "case", "passcode_1": "Red"}


async def test_a_code_is_not_filled_in_from_the_last_job(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "remark_1", "Remark", autofill_source="last_order.passcode_0")
    o = await _job(client, tenant, tid, cid)
    await _old_values(db, o["id"], {"passcode_0": "ZQXSECRET"})
    r = await client.get(f"/api/forms/autofill?type_id={tid}&client_id={cid}", headers=tenant)
    assert r.json() == {"values": {}}


# ── Places a code must never show ────────────────────────────────────────────
async def test_no_code_is_written_to_any_table(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _old_field(db, tid)
    await _field(db, tid, "notes_1", "Pattern lock")
    old = await _job(client, tenant, tid, cid)
    await _old_values(db, old["id"], {"passcode_0": "ZQXSECRET1", "notes_1": "ZQXSECRET2", "x": "shown"})
    assert await locked_codes.sweep(db) == 1
    await _job(client, tenant, tid, cid, "S2", custom_data={"passcode_0": "ZQXSECRET3", "notes_1": "ZQXSECRET4"})
    await client.patch(f"/api/orders/{old['id']}/custom-data", json={"custom_data": {"notes_1": "ZQXSECRET5"}}, headers=tenant)
    found, looked = set(), 0
    async with AsyncSession(db.bind) as other:
        conn = await other.connection()
        cols = await conn.run_sync(lambda c: {t: [x["name"] for x in inspect(c).get_columns(t)] for t in inspect(c).get_table_names()})
        for t, names in cols.items():       # every column as the database has it, not as the models read it
            rows = (await conn.execute(select(*(literal_column(f'"{n}"') for n in names)).select_from(table(t)))).all()
            looked += len(rows)
            if "ZQXSECRET" in str(rows):
                found.add(t)
    assert looked and "orders" in cols
    assert found == {"devices"}      # the locked fields (plain here only because tests have no key)


async def test_old_activity_rows_are_masked_when_read_and_left_as_stored(client, tenant, db):
    tid = await _type(client, tenant)
    await _field(db, tid, "notes_0", "Passcode")
    org = await _org(db)
    before = {"custom_data": {"passcode_9": "ZQXOLD1", "notes_0": "ZQXOLD2", "x": "shown"}}
    row = AuditLog(org_id=org.id, action="order.updated", entity_type="orders", entity_id="o1", before=before,
                   after={"custom_data": {"x": "shown"}}, diff={"custom_data": [before["custom_data"], None]})
    db.add(row)
    await db.commit()
    r = await client.get("/api/compliance/audit", headers=tenant)
    assert "ZQXOLD" not in r.text
    got = next(i for i in r.json()["items"] if i["id"] == row.id)
    assert got["before"]["custom_data"] == {"passcode_9": "[changed]", "notes_0": "[changed]", "x": "shown"}
    db.expunge_all()
    assert (await db.get(AuditLog, row.id)).before == before


async def test_a_curated_activity_row_is_masked_too(client, tenant, db):
    from backend.services import audit
    org = await _org(db)
    await audit.record(db, org_id=org.id, actor_id=None, action="client.update", entity_type="client", entity_id="c1",
                       diff={"custom_data": [{"login_password_0": "ZQXA"}, {"login_password_0": "ZQXB"}]})
    await db.commit()
    row = (await db.execute(select(AuditLog).where(AuditLog.entity_id == "c1"))).scalar_one()
    assert row.diff == {"custom_data": [{"login_password_0": "[changed]"}, {"login_password_0": "[changed]"}]}


async def test_a_code_is_never_printed_exported_or_on_the_customers_page(client, tenant, db):
    from backend.routers.documents import _custom_fields_block
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    org = await _org(db)
    await _field(db, tid, "notes_0", "Passcode", show_on_print=True, show_in_portal=True)
    await _field(db, tid, "acc_1", "Accessories", show_on_print=True, show_in_portal=True)
    db.add(CustomField(org_id=org.id, entity_type="client", field_key="login_0", field_label="Login password",
                       field_type="text", sort_order=0, show_on_print=True, show_in_portal=True))
    await db.commit()
    o = await _job(client, tenant, tid, cid)
    await _old_values(db, o["id"], {"notes_0": "ZQXSECRET", "acc_1": "case"})
    (await db.get(Client, cid)).custom_data = {"login_0": "ZQXSECRET"}
    await db.commit()
    order, person = await db.get(Order, o["id"]), await db.get(Client, cid)
    block = str(await _custom_fields_block(db, org.id, order=order, client=person))
    assert "case" in block and "ZQXSECRET" not in block
    r = await client.post("/api/documents/print-view", headers=tenant, json={
        "body_html": "<p>{Order Passcode} {Client Login password} {Order Accessories}</p>", "doc_type": "work_order", "order_id": o["id"]})
    assert r.status_code == 200 and "case" in r.text and "ZQXSECRET" not in r.text
    tok = (await client.post(f"/api/orders/{o['id']}/public-link", headers=tenant)).json()["token"]
    page = await client.get(f"/api/public/track/{tok}")
    assert "case" in page.text and "ZQXSECRET" not in page.text
    assert "ZQXSECRET" not in (await client.get(f"/api/compliance/gdpr/client/{cid}/export", headers=tenant)).text


async def test_the_public_api_leaves_codes_out_of_inquiries():
    from backend.routers.v2 import _inq

    class Key:
        org_id = "o"

        def allows(self, *a):
            return True

    class NoFields:
        async def execute(self, *a):
            return type("R", (), {"all": lambda s: [type("F", (), {"field_key": "q_0", "field_label": "Passcode", "field_type": "text"})()]})()
    rows = await _inq(NoFields(), Key(), [{"custom_data": {"q_0": "ZQX", "passcode_1": "ZQX", "x": "y"}, "client_id": "c"}])
    assert rows == [{"custom_data": {"x": "y"}, "client_id": "c"}]


async def test_erasing_a_customer_erases_the_earlier_codes_too(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    a = await _job(client, tenant, tid, cid, device_passcode="1")
    await _old_values(db, a["id"], {"passcode_0": "old"})
    await locked_codes.sweep(db)
    dev = a["device"]["id"]
    assert (await _code(client, tenant, dev))["earlier"]
    assert (await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)).status_code == 200
    db.expunge_all()
    d = await db.get(Device, dev)
    assert d.passcode_enc is None and d.passcode_earlier_enc is None


# ── Joining two items keeps every code ───────────────────────────────────────
async def test_joining_items_keeps_the_codes_of_both(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    a = await _job(client, tenant, tid, cid, "A1", device_passcode="code-a")
    b = await _job(client, tenant, tid, cid, "B1", device_passcode="code-b")
    c = await _job(client, tenant, tid, cid, "C1", device_passcode="code-a")
    await _old_values(db, a["id"], {"passcode_0": "old-a"})
    await _old_values(db, b["id"], {"passcode_0": "old-b"})
    await locked_codes.sweep(db)
    keep, others = a["device"]["id"], [b["device"]["id"], c["device"]["id"]]
    r = await client.post("/api/assets/merge", json={"target_id": keep, "source_ids": others}, headers=tenant)
    assert r.status_code == 200, r.text
    got = await _code(client, tenant, keep)
    assert got["passcode"] == "code-a" and [e["code"] for e in got["earlier"]] == ["old-a", "code-b", "old-b"]
    r = await client.post(f"/api/assets/merge/{r.json()['merge_log_id']}/undo", headers=tenant)
    assert r.status_code == 200, r.text
    assert [e["code"] for e in (await _code(client, tenant, keep))["earlier"]] == ["old-a"]
    got = await _code(client, tenant, others[0])
    assert got["passcode"] == "code-b" and [e["code"] for e in got["earlier"]] == ["old-b"]


async def test_joining_keeps_codes_from_before_the_locked_field_and_for_an_item_without_one(client, tenant, db):
    tid, cid = await _setup(client, tenant, db)
    a, b, c = [await _job(client, tenant, tid, cid, s, **more) for s, more in (("A1", {}), ("B1", {}), ("C1", {"device_passcode": "code-c"}))]
    await db.execute(text("UPDATE devices SET custom_data = :c WHERE id = :i"), {"c": '{"passcode": "plain-b"}', "i": b["device"]["id"]})
    await db.commit()
    keep = a["device"]["id"]
    await client.post("/api/assets/merge", json={"target_id": keep, "source_ids": [b["device"]["id"], c["device"]["id"]]}, headers=tenant)
    got = await _code(client, tenant, keep)
    assert got["passcode"] == "plain-b" and [e["code"] for e in got["earlier"]] == ["code-c"]
    db.expunge_all()
    assert "passcode" not in ((await db.get(Device, keep)).custom_data or {})


# ── A code that can't be read any more ───────────────────────────────────────
@pytest.fixture
def keys(monkeypatch):
    from cryptography.fernet import Fernet

    from backend.config import settings
    made = [Fernet.generate_key().decode() for _ in range(2)]

    def use(n):
        monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", made[n])
    use(0)
    return use


@pytest.mark.parametrize("way", ["job field", "new job", "item"])
async def test_a_code_locked_with_a_lost_key_is_never_lost_or_an_error(client, tenant, db, keys, way):
    tid, cid = await _setup(client, tenant, db)
    o = await _job(client, tenant, tid, cid, device_passcode="first")
    dev = o["device"]["id"]
    await _old_values(db, o["id"], {"passcode_0": "older"})
    await locked_codes.sweep(db)
    keys(1)
    assert await _code(client, tenant, dev) == {"passcode": None, "earlier": [], "unreadable": True}
    if way == "job field":
        r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"passcode_0": "typed"}}, headers=tenant)
    elif way == "new job":
        await client.patch(f"/api/orders/{o['id']}/status", json={"status": "done"}, headers=tenant)
        r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "device_id": dev, "device_passcode": "typed"}, headers=tenant)
    else:
        r = await client.put(f"/api/assets/{dev}/passcode", json={"passcode": "typed"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert (await _code(client, tenant, dev))["passcode"] == "typed"
    # another code typed on top: still nothing written over
    r = await client.patch(f"/api/orders/{o['id']}/custom-data", json={"custom_data": {"passcode_0": "again"}}, headers=tenant)
    assert [e["code"] for e in (await _code(client, tenant, dev))["earlier"]] == ["typed"]
    keys(0)     # the key is back, and so are the codes locked with it
    assert {"first", "older"} <= {e["code"] for e in (await _code(client, tenant, dev))["earlier"]}


async def test_an_old_jobs_code_goes_beside_one_that_cannot_be_read(client, tenant, db, keys):
    tid, cid = await _setup(client, tenant, db)
    o = await _job(client, tenant, tid, cid, device_passcode="first")
    dev = o["device"]["id"]
    keys(1)
    await _old_values(db, o["id"], {"passcode_0": "older"})
    assert await locked_codes.sweep(db) == 1
    got = await _code(client, tenant, dev)
    assert got["unreadable"] and [e["code"] for e in got["earlier"]] == ["older"]
    keys(0)
    assert (await _code(client, tenant, dev))["passcode"] == "first"


# ── Locked after create ──────────────────────────────────────────────────────
async def test_a_passcode_field_locked_after_create_stays_locked(client, tenant, db):
    tid, cid = await _type(client, tenant), await _person(client, tenant)
    await _field(db, tid, "passcode_0", "Passcode", lock_after_create=True)
    o = await _job(client, tenant, tid, cid, custom_data={"passcode_0": "first"})
    patch = lambda oid, v: client.patch(f"/api/orders/{oid}/custom-data", json={"custom_data": {"passcode_0": v}}, headers=tenant)  # noqa: E731
    assert (await patch(o["id"], "second")).json()["custom_data"] == {}
    assert await _code(client, tenant, o["device"]["id"]) == {"passcode": "first", "earlier": []}
    empty = await _job(client, tenant, tid, cid, "S2")          # left empty at create: can still be filled in, once
    await patch(empty["id"], "later")
    await patch(empty["id"], "third")
    assert await _code(client, tenant, empty["device"]["id"]) == {"passcode": "later", "earlier": []}


# ── The stored answer of a retried create ────────────────────────────────────
async def test_a_stored_retry_answer_holds_no_code_and_the_retry_still_gets_it(client, tenant, db):
    from backend.models import IdempotencyRecord
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "notes_7", "Login password")
    body = {"type_id": tid, "client_id": cid, "custom_data": {"passcode_0": "ZQX-1", "notes_7": "ZQX-2", "case": "Red"}}
    H = {**tenant, "Idempotency-Key": "k-1"}
    first = (await client.post("/api/orders", json=body, headers=H)).json()
    assert first["device"] is None and first["custom_data"]["passcode_0"] == "ZQX-1"
    db.expunge_all()
    stored = (await db.execute(select(IdempotencyRecord.response).where(IdempotencyRecord.key == "k-1"))).scalar_one()
    assert "ZQX" not in json.dumps(stored) and stored["id"] == first["id"]
    assert (await client.post("/api/orders", json=body, headers=H)).json() == first
    await _old_values(db, first["id"], {"case": "Red"})         # the code has moved to an item since
    assert (await client.post("/api/orders", json=body, headers=H)).json()["custom_data"] == {"case": "Red"}


# ── A code that is too long once locked ──────────────────────────────────────
@pytest.mark.parametrize("letter,most", [("a", 127), ("é", 63), ("→", 42), ("प", 42)])
async def test_what_fits_goes_by_the_length_once_encrypted(keys, letter, most):
    assert locked_codes.fits(letter * most) and len(crypto.encrypt(letter * most)) <= 255
    assert not locked_codes.fits(letter * (most + 1)) and len(crypto.encrypt(letter * 64 * 2)) > 255


async def _enc(db, dev):
    db.expunge_all()
    return (await db.get(Device, dev)).passcode_enc


async def test_a_typed_code_that_is_too_long_is_refused(client, tenant, db, keys):
    tid, cid = await _setup(client, tenant, db)
    o = await _job(client, tenant, tid, cid, device_passcode="→" * 42)
    dev = o["device"]["id"]
    assert len(await _enc(db, dev)) <= 255
    for long in ("→" * 43, "प" * 64, "a" * 65):
        r = await client.put(f"/api/assets/{dev}/passcode", json={"passcode": long}, headers=tenant)
        assert r.status_code == 422 and "too long" in r.json()["detail"]
        for more in ({"device_passcode": long}, {"asset_custom_data": {"passcode": long}}):
            r = await client.post("/api/orders", json={"type_id": tid, "client_id": cid, "asset_serial": "S2", **more}, headers=tenant)
            assert r.status_code == 422 and "too long" in r.json()["detail"]
    assert (await _code(client, tenant, dev))["passcode"] == "→" * 42


async def test_an_older_code_that_is_too_long_is_kept_as_an_earlier_one(client, tenant, db, keys):
    tid, cid = await _setup(client, tenant, db)
    await _field(db, tid, "pattern_lock_1", "Pattern lock")
    a, b, c = [await _job(client, tenant, tid, cid, s) for s in ("A1", "B1", "C1")]
    long = "→" * 60
    await _old_values(db, a["id"], {"passcode_0": long})
    await _old_values(db, b["id"], {"passcode_0": "प" * 30, "pattern_lock_1": "→" * 20})     # each fits, both don't
    assert await locked_codes.sweep(db) == 2
    got = await _code(client, tenant, a["device"]["id"])
    assert got["passcode"] is None and [e["code"] for e in got["earlier"]] == [long]
    got = await _code(client, tenant, b["device"]["id"])
    assert got["passcode"] == "प" * 30 and [e["code"] for e in got["earlier"]] == ["→" * 20]
    assert len(await _enc(db, b["device"]["id"])) <= 255
    # one saved on the item itself, before the locked field: another change to the item still saves
    dev = c["device"]["id"]
    await db.execute(text("UPDATE devices SET custom_data = :c WHERE id = :i"), {"c": json.dumps({"passcode": long}), "i": dev})
    await db.commit()
    assert (await client.put(f"/api/assets/{dev}", json={"color": "Red"}, headers=tenant)).status_code == 200
    assert [e["code"] for e in (await _code(client, tenant, dev))["earlier"]] == [long]
    db.expunge_all()
    assert "passcode" not in ((await db.get(Device, dev)).custom_data or {})


async def test_an_items_older_long_code_does_not_stop_a_new_job_on_it(client, tenant, db, keys):
    tid, cid = await _setup(client, tenant, db)
    dev = (await _job(client, tenant, tid, cid))["device"]["id"]
    await db.execute(text("UPDATE devices SET custom_data = :c WHERE id = :i"), {"c": json.dumps({"passcode": "→" * 60}), "i": dev})
    await db.commit()
    await _job(client, tenant, tid, cid, asset_custom_data={"storage": "128 GB"})
    assert [e["code"] for e in (await _code(client, tenant, dev))["earlier"]] == ["→" * 60]


async def test_joining_items_never_overfills_the_locked_field(client, tenant, db, keys):
    tid, cid = await _setup(client, tenant, db)
    a, b = [(await _job(client, tenant, tid, cid, s))["device"]["id"] for s in ("A1", "B1")]
    await db.execute(text("UPDATE devices SET custom_data = :c WHERE id = :i"), {"c": json.dumps({"passcode": "→" * 60}), "i": b})
    await db.commit()
    r = await client.post("/api/assets/merge", json={"target_id": a, "source_ids": [b]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _enc(db, a) is None
    assert [e["code"] for e in (await _code(client, tenant, a))["earlier"]] == ["→" * 60]
