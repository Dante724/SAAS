"""Phase 2 (P2-21, P2-22): export services and assets, edit the file, import it back.

The export carries a "Teckli ID" column. On re-import a row with a Teckli ID updates exactly that
record: it is never matched to anything else, never creates a copy, and an ID that isn't this
shop's is a row error. The existing 24-hour undo covers these imports like any other. Cost columns
(service cost price, asset purchase price) are left out for roles that can't see costs.
"""
import csv
import io
import uuid

import openpyxl
import pytest
from sqlalchemy import func, select

from backend.models import AuditLog, Client, Device, Employee, ImportBatch, Role, Service
from backend.services.auth import hash_password

pytestmark = pytest.mark.asyncio
PW = "pw-test-12345"


# ── helpers ──────────────────────────────────────────────────────────────────
async def _shop(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Owner", "email": f"p2x-{uuid.uuid4().hex[:8]}@t.dev", "password": PW})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["org_id"]


async def _staff(client, db, org_id, perms: dict, **role_kw):
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:5]}", permissions=perms, perms_explicit=True, **role_kw)
    db.add(role)
    await db.flush()
    email = f"st-{uuid.uuid4().hex[:6]}@p2x.test"
    db.add(Employee(org_id=org_id, name="Staff", email=email, password_hash=hash_password(PW),
                    active=True, role_id=role.id))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _sheet(body: bytes) -> list[list]:
    ws = openpyxl.load_workbook(io.BytesIO(body)).active
    return [[c.value for c in row] for row in ws.iter_rows()]


def _xlsx(rows) -> bytes:
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def _export(client, H, kind, fmt="xlsx"):
    r = await client.get(f"/api/imports/{kind}/export", params={"fmt": fmt}, headers=H)
    assert r.status_code == 200, r.text
    return r


async def _reimport(client, H, kind, data: bytes, *, commit=True, name="export.xlsx"):
    r = await client.post("/api/imports/parse", headers=H, params={"kind": kind},
                          files={"file": (name, data, "application/octet-stream")})
    assert r.status_code == 200, r.text
    parsed = r.json()
    body = {"headers": parsed["headers"], "rows": parsed["rows"], "mapping": parsed["suggested"],
            "options": {}, "file_name": name}
    return await client.post(f"/api/imports/{kind}/{'commit' if commit else 'preview'}", headers=H, json=body)


async def _services(db, org_id):
    return {s.id: s for s in (await db.execute(select(Service).where(Service.org_id == org_id)
                                               .execution_options(populate_existing=True))).scalars().all()}


async def _service(client, H, **kw):
    r = await client.post("/api/catalog/services", json={"name": "Screen fit", "price": 80, "cost_price": 30, **kw},
                          headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _snapshot(recs: dict) -> dict:
    """Every column of every record: what "changes nothing" is checked against."""
    return {k: {c.key: getattr(v, c.key) for c in v.__table__.columns} for k, v in recs.items()}


def _col(rows, label):
    return rows[0].index(label)


# ── P2-21: services ──────────────────────────────────────────────────────────
async def test_services_export_has_the_import_columns_and_ids(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="Screen fit", price=80, cost_price=30)
    b = await _service(client, H, name="Battery swap", price=45, cost_price=12)
    rows = _sheet((await _export(client, H, "services")).content)
    head = rows[0]
    assert head[0] == "Teckli ID" and {"Name", "Price", "Cost price", "Barcode"} <= set(head)
    by_id = {r[0]: r for r in rows[1:]}
    assert set(by_id) == {a, b}
    assert by_id[a][_col(rows, "Name")] == "Screen fit" and float(by_id[a][_col(rows, "Cost price")]) == 30
    # one activity row per export
    acts = (await db.execute(select(AuditLog).where(AuditLog.org_id == org, AuditLog.action == "service.export"))).scalars().all()
    assert len(acts) == 1

    csv_rows = list(csv.reader(io.StringIO((await _export(client, H, "services", "csv")).content.decode("utf-8-sig"))))
    assert csv_rows[0][0] == "Teckli ID" and {r[0] for r in csv_rows[1:]} == {a, b}


async def test_services_reimport_matches_on_id_even_after_a_rename(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="Screen fit", price=80)
    b = await _service(client, H, name="Battery swap", price=45)
    rows = _sheet((await _export(client, H, "services")).content)
    name, price = _col(rows, "Name"), _col(rows, "Price")
    for r in rows[1:]:
        if r[0] == a:
            r[name], r[price] = "Screen fit (OLED)", 95      # renamed: a name match would miss it
    r = await _reimport(client, H, "services", _xlsx(rows))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["created"] == 0 and {x["matched_on"] for x in out["rows"]} == {"id"}
    s = await _services(db, org)
    assert set(s) == {a, b}                                 # no copies
    assert s[a].name == "Screen fit (OLED)" and float(s[a].price) == 95
    assert s[b].name == "Battery swap" and float(s[b].price) == 45


async def test_services_reimport_twice_changes_nothing_the_second_time(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="Screen fit", price=80)
    original = _snapshot(await _services(db, org))
    rows = _sheet((await _export(client, H, "services")).content)

    # an unchanged export imported back is a no-op on every record, every column
    r = await _reimport(client, H, "services", _xlsx(rows))
    assert r.status_code == 200 and r.json()["created"] == 0
    assert all(x["changes"] == [] for x in r.json()["rows"])
    assert _snapshot(await _services(db, org)) == original

    # an edited file applies once; the same file again is refused and changes nothing
    rows[1][_col(rows, "Price")] = 99
    data = _xlsx(rows)
    assert (await _reimport(client, H, "services", data)).status_code == 200
    before = _snapshot(await _services(db, org))
    assert float(before[a]["price"]) == 99 and set(before) == {a}
    assert (await _reimport(client, H, "services", data)).status_code == 409
    assert _snapshot(await _services(db, org)) == before


async def test_services_unknown_or_foreign_id_is_an_error_not_a_new_record(client, db):
    H1, org1 = await _shop(client)
    H2, org2 = await _shop(client)
    mine = await _service(client, H1, name="Mine", price=10)
    theirs = await _service(client, H2, name="Theirs", price=20)
    rows = [["Teckli ID", "Name", "Price"], [theirs, "Hijack", 1], ["no-such-id", "Ghost", 2], [mine, "Mine", 11]]
    r = await _reimport(client, H1, "services", _xlsx(rows))
    assert r.status_code == 200, r.text
    out = r.json()
    verdicts = [x["action"] for x in out["rows"]]
    assert verdicts == ["error", "error", "update"]
    assert "Teckli ID" in out["rows"][0]["errors"][0]
    assert out["created"] == 0
    other = (await _services(db, org2))[theirs]
    assert other.name == "Theirs" and float(other.price) == 20
    assert set(await _services(db, org1)) == {mine}


async def test_a_file_exported_under_the_old_name_still_updates_its_records(client, db):
    """Files exported before the Teckli rename head the column "Tekly ID"."""
    H, org = await _shop(client)
    a = await _service(client, H, name="A", price=1)
    out = (await _reimport(client, H, "services", _xlsx([["Tekly ID", "Name", "Price"], [a, "A", 7]]))).json()
    assert out["created"] == 0
    s = await _services(db, org)
    assert set(s) == {a} and float(s[a].price) == 7


async def test_services_id_row_cannot_take_another_services_barcode(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="A", price=1, barcode="111")
    b = await _service(client, H, name="B", price=2, barcode="222")
    r = await _reimport(client, H, "services", _xlsx([["Teckli ID", "Barcode"], [a, "222"]]))
    out = r.json()
    assert out["rows"][0]["action"] == "error"
    s = await _services(db, org)
    assert s[a].barcode == "111" and s[b].barcode == "222"


async def test_services_same_id_twice_in_one_file(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="A", price=1)
    out = (await _reimport(client, H, "services", _xlsx([["Teckli ID", "Price"], [a, 5], [a, 6]]))).json()
    assert [x["action"] for x in out["rows"]] == ["update", "error"]
    assert float((await _services(db, org))[a].price) == 5


async def test_services_reimport_can_be_undone(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="Screen fit", price=80)
    rows = _sheet((await _export(client, H, "services")).content)
    rows[1][_col(rows, "Price")] = 120
    out = (await _reimport(client, H, "services", _xlsx(rows))).json()
    assert float((await _services(db, org))[a].price) == 120
    r = await client.post(f"/api/imports/batches/{out['batch_id']}/undo", headers=H)
    assert r.status_code == 200, r.text
    assert float((await _services(db, org))[a].price) == 80
    assert (await db.execute(select(ImportBatch).where(ImportBatch.id == out["batch_id"]))).scalar_one().undone_at


async def test_services_export_hides_cost_without_the_right(client, db):
    H, org = await _shop(client)
    a = await _service(client, H, name="Screen fit", price=80, cost_price=30)
    staff = await _staff(client, db, org, {"can_edit_labors": True, "can_view_labors": True})
    rows = _sheet((await _export(client, staff, "services")).content)
    assert "Cost price" not in rows[0] and rows[1][0] == a
    assert not any("30" == str(v) or v == 30 for v in rows[1][1:] if v is not None and rows[0][rows[1].index(v)] != "Price")
    # and a cost column they add back is ignored on import
    rows[0].append("Cost price")
    rows[1].append(1)
    out = (await _reimport(client, staff, "services", _xlsx(rows))).json()
    assert any("Cost columns ignored" in w for w in out["warnings"])
    assert float((await _services(db, org))[a].cost_price) == 30


async def test_export_needs_the_list_right_and_stays_in_the_shop(client, db):
    H1, org1 = await _shop(client)
    H2, _ = await _shop(client)
    await _service(client, H1, name="Mine", price=1)
    theirs = await _service(client, H2, name="Theirs", price=2)
    nobody = await _staff(client, db, org1, {})
    assert (await client.get("/api/imports/services/export", headers=nobody)).status_code == 403
    assert (await client.get("/api/imports/assets/export", headers=nobody)).status_code == 403
    rows = _sheet((await _export(client, H1, "services")).content)
    assert theirs not in {r[0] for r in rows[1:]}
    assert (await client.get("/api/imports/clients/export", headers=H1)).status_code == 404
    assert (await client.get("/api/imports/services/export?fmt=pdf", headers=H1)).status_code == 422


# ── P2-22: assets ────────────────────────────────────────────────────────────
async def _assets(db, org_id):
    return {d.id: d for d in (await db.execute(select(Device).where(Device.org_id == org_id)
                                               .execution_options(populate_existing=True))).scalars().all()}


async def _seed_assets(db, org_id):
    c = Client(org_id=org_id, name="Dana", phone="+15550100", email="dana@x.dev")
    db.add(c)
    await db.flush()
    a = Device(org_id=org_id, brand="Apple", model="iPhone 13", serial="SER1", imei="356938035643809",
               asset_type="Device", owner_type="client", client_id=c.id, asset_status="in_use", purchase_price=500)
    b = Device(org_id=org_id, brand="Bosch", model="Drill", serial="SER2", asset_type="Tool",
               owner_type="company", asset_status="in_stock", purchase_price=120)
    db.add_all([a, b])
    await db.commit()
    return a.id, b.id


async def test_assets_export_and_reimport_on_id(client, db):
    H, org = await _shop(client)
    a, b = await _seed_assets(db, org)
    rows = _sheet((await _export(client, H, "assets")).content)
    head = rows[0]
    assert head[0] == "Teckli ID" and {"Brand", "Model", "Serial", "IMEI", "Purchase price", "Owner phone"} <= set(head)
    by_id = {r[0]: r for r in rows[1:]}
    assert set(by_id) == {a, b}
    assert by_id[a][head.index("Owner phone")] == "+15550100"
    assert float(by_id[b][head.index("Purchase price")]) == 120

    # change the serial: a serial match would miss it, the ID finds it
    by_id[b][head.index("Serial")] = "SER2-NEW"
    by_id[b][head.index("Color")] = "Green"
    r = await _reimport(client, H, "assets", _xlsx(rows))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["created"] == 0 and {x["matched_on"] for x in out["rows"]} == {"id"}
    d = await _assets(db, org)
    assert set(d) == {a, b}
    assert d[b].serial == "SER2-NEW" and d[b].color == "Green" and d[a].client_id is not None

    # the same file again is refused; the records don't move
    assert (await _reimport(client, H, "assets", _xlsx(rows))).status_code == 409
    assert (await _assets(db, org))[b].serial == "SER2-NEW"

    # and the 24-hour undo puts it back
    assert (await client.post(f"/api/imports/batches/{out['batch_id']}/undo", headers=H)).status_code == 200
    d = await _assets(db, org)
    assert d[b].serial == "SER2" and d[b].color is None


async def test_assets_export_hides_cost_and_owner_contacts_without_the_rights(client, db):
    H, org = await _shop(client)
    a, b = await _seed_assets(db, org)
    staff = await _staff(client, db, org, {"can_view_asset_info": True, "can_manage_inventory": True})
    rows = _sheet((await _export(client, staff, "assets")).content)
    assert "Purchase price" not in rows[0]
    assert "Owner phone" not in rows[0] and "Owner email" not in rows[0]
    # Skip the Tekly ID column: a random UUID can contain "500" by chance and fail this check.
    id_col = rows[0].index("Teckli ID")
    assert all("500" not in str(v) and "+15550100" not in str(v)
               for r in rows for i, v in enumerate(r) if v is not None and i != id_col)
    # re-importing that file keeps the owner and the price
    rows[1][rows[0].index("Color")] = "Blue"
    out = (await _reimport(client, staff, "assets", _xlsx(rows))).json()
    assert out["created"] == 0
    d = await _assets(db, org)
    assert float(d[a].purchase_price) == 500 and d[a].client_id is not None

    seer = await _staff(client, db, org, {"can_view_asset_info": True, "can_see_asset_cost": True})
    assert "Purchase price" in _sheet((await _export(client, seer, "assets")).content)[0]


async def test_assets_foreign_id_and_stolen_identifiers_are_refused(client, db):
    H1, org1 = await _shop(client)
    H2, org2 = await _shop(client)
    a, b = await _seed_assets(db, org1)
    x, _ = await _seed_assets(db, org2)
    rows = [["Teckli ID", "Brand", "Serial"], [x, "Hijack", "Z"], [b, "Bosch", "SER1"]]
    out = (await _reimport(client, H1, "assets", _xlsx(rows))).json()
    assert [r["action"] for r in out["rows"]] == ["error", "error"]      # foreign id; SER1 is asset a's
    assert (await _assets(db, org2))[x].brand == "Apple"
    assert (await _assets(db, org1))[b].serial == "SER2"
    assert (await db.execute(select(func.count()).select_from(Device).where(Device.org_id == org1))).scalar() == 2


async def test_template_is_unchanged_by_the_id_column(client):
    H, _ = await _shop(client)
    for kind in ("services", "assets"):
        r = await client.get(f"/api/imports/{kind}/template", params={"fmt": "csv"}, headers=H)
        assert "Teckli ID" not in r.content.decode("utf-8-sig").splitlines()[0]


async def test_assets_export_shows_only_owner_contacts_the_role_may_see(client, db):
    """A role limited to its own contacts gets no phone or email for other people's clients, and
    re-importing that file keeps every owner."""
    H, org = await _shop(client)
    a, b = await _seed_assets(db, org)
    staff = await _staff(client, db, org, {"can_view_asset_info": True, "can_view_client_info": True,
                                           "can_export_clients": True, "can_manage_inventory": True},
                         contact_scope="own")
    rows = _sheet((await _export(client, staff, "assets")).content)
    assert "Owner phone" in rows[0]
    assert all("+15550100" not in str(v) and "dana@x.dev" not in str(v) for r in rows for v in r if v is not None)
    rows[1][rows[0].index("Color")] = "Blue"
    assert (await _reimport(client, staff, "assets", _xlsx(rows))).status_code == 200
    d = await _assets(db, org)
    assert d[a].client_id is not None and d[a].owner_type == "client"


async def test_assets_reimport_keeps_owner_when_clients_share_a_phone(client, db):
    """Family members on one number: an unchanged file never moves an asset to the other one."""
    H, org = await _shop(client)
    mum = Client(org_id=org, name="Mum", phone="+15550142")
    kid = Client(org_id=org, name="Kid", phone="+15550142")
    db.add_all([mum, kid])
    await db.flush()
    pa = Device(org_id=org, brand="Apple", model="iPad", serial="FAM1", asset_type="Device",
                owner_type="client", client_id=mum.id, asset_status="in_use")
    pb = Device(org_id=org, brand="Apple", model="iPhone", serial="FAM2", asset_type="Device",
                owner_type="client", client_id=kid.id, asset_status="in_use")
    db.add_all([pa, pb])
    await db.commit()
    want = {pa.id: mum.id, pb.id: kid.id}
    rows = _sheet((await _export(client, H, "assets")).content)
    rows[1][rows[0].index("Color")] = "Red"          # an edit, so the file is new to the import centre
    r = await _reimport(client, H, "assets", _xlsx(rows))
    assert r.status_code == 200, r.text
    assert {k: v.client_id for k, v in (await _assets(db, org)).items()} == want


async def test_reimport_never_puts_one_identifier_on_two_records(client, db):
    H, org = await _shop(client)
    a, b = await _seed_assets(db, org)
    rows = [["Teckli ID", "Brand", "IMEI"], [b, "Bosch", "490154203237518"], ["", "Nokia", "490154203237518"]]
    out = (await _reimport(client, H, "assets", _xlsx(rows))).json()
    assert "error" in [x["action"] for x in out["rows"]]
    assert (await db.execute(select(func.count()).select_from(Device).where(
        Device.org_id == org, Device.imei == "490154203237518"))).scalar() <= 1

    s1 = await _service(client, H, name="Screen fit")
    rows = [["Teckli ID", "Name", "Barcode"], [s1, "Glass fit", "BC-9"], ["", "Glass fit", ""],
            ["", "Other", "BC-9"]]
    out = (await _reimport(client, H, "services", _xlsx(rows))).json()
    assert [x["action"] for x in out["rows"]][1:] == ["error", "error"]
    svc = await _services(db, org)
    assert sum(1 for v in svc.values() if v.name == "Glass fit") <= 1
    assert sum(1 for v in svc.values() if v.barcode == "BC-9") <= 1


async def test_an_export_is_a_run_in_the_activity_log(client, db):
    """Each export is recorded as a bulk run of kind "export" (no undo: nothing changed)."""
    from backend.models import BulkRun
    H, org = await _shop(client)
    await _service(client, H, name="Screen fit")
    await _service(client, H, name="Battery swap")
    await _export(client, H, "services", "csv")
    runs = (await db.execute(select(BulkRun).where(BulkRun.org_id == org))).scalars().all()
    assert [(r.kind, r.entity_type, r.action, r.done_count, r.undoable) for r in runs] == \
        [("export", "service", "export", 2, False)]
    items = (await client.get("/api/bulk-runs", headers=H)).json()["items"]
    assert [(i["kind"], i["title"], i["can_undo"]) for i in items] == [("export", "Exported 2 services", False)]
    one = await client.get(f"/api/bulk-runs/{items[0]['id']}", headers=H)
    assert one.status_code == 200, one.text
    assert (await client.post(f"/api/bulk-runs/{items[0]['id']}/undo", headers=H)).status_code in (400, 409)
    H2, _ = await _shop(client)
    assert (await client.get("/api/bulk-runs", headers=H2)).json()["items"] == []


async def test_a_default_technician_gets_no_owner_contacts(client, db):
    """Owner phone/email in a file is a client export: it needs the client-export right too, which
    the default technician (Specialist) role doesn't have."""
    from backend.services.permissions import new_role_permissions
    H, org = await _shop(client)
    await _seed_assets(db, org)
    tech = await _staff(client, db, org, new_role_permissions("Specialist"))
    rows = _sheet((await _export(client, tech, "assets")).content)
    assert "Owner phone" not in rows[0] and "Owner email" not in rows[0]
    assert all("+15550100" not in str(v) and "dana@x.dev" not in str(v) for r in rows for v in r if v is not None)
    # with the right (and client details) they're there
    seer = await _staff(client, db, org, {"can_view_asset_info": True, "can_view_client_info": True,
                                          "can_export_clients": True})
    assert "Owner phone" in _sheet((await _export(client, seer, "assets")).content)[0]


async def test_record_id_columns_from_other_systems_are_not_tekly_ids(client, db):
    H, org = await _shop(client)
    data = _xlsx([["Record ID", "Name", "Price"], ["10023", "Screen fit", 80]])
    r = await client.post("/api/imports/parse", headers=H, params={"kind": "services"},
                          files={"file": ("other.xlsx", data, "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert "id" not in [v for v in (r.json()["suggested"] or {}).values()]
    out = await _reimport(client, H, "services", data)
    assert out.status_code == 200, out.text
    assert out.json()["created"] == 1


async def test_service_name_claims_ignore_case_and_spaces(client, db):
    H, org = await _shop(client)
    s1 = await _service(client, H, name="Screen fit")
    plan = {"headers": ["Teckli ID", "Name"], "rows": [[s1, "Glass Fit "], ["", " glass fit"]],
            "mapping": {"Teckli ID": "id", "Name": "name"}, "options": {}, "file_name": "x.xlsx"}
    out = (await client.post("/api/imports/services/preview", headers=H, json=plan)).json()
    assert [x["action"] for x in out["rows"]].count("error") == 1


async def test_export_warns_when_it_has_more_rows_than_an_import_reads(client, db, monkeypatch):
    from backend.services import importer
    H, org = await _shop(client)
    await _service(client, H, name="A")
    await _service(client, H, name="B")
    assert "x-export-warning" not in (await _export(client, H, "services")).headers
    monkeypatch.setattr(importer, "MAX_IMPORT_ROWS", 1)
    r = await _export(client, H, "services")
    assert "1" in r.headers["x-export-warning"] and len(_sheet(r.content)) == 3   # nothing cut off
