"""Phase 1, contacts and products (F13-F18, F23): permission and data-exposure fixes.

F13  a single client delete checks contact scope inside the handler, not only in the router guard
F14  the client Communication tab needs "See customer chats" and contact scope
F15  product export needs "Export products", writes an activity row and tells the owner
F16  bulk client delete is one server action: deletes what it can, reports what it kept and why
F17  "Export selected" clients goes through the server: right, scope, activity row, owner alert
F23  an inquiry's source is copied to the client it becomes, never overwriting
"""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import AuditLog, Client, Employee, Organisation, Role, StaffNotification
from backend.services.auth import hash_password


@pytest.fixture
async def shop(client, tenant, db):
    """The owner's headers plus a factory for staff with an explicit role."""
    org = (await db.execute(select(Organisation))).scalars().first()
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()

    async def staff(perms: dict, *, contact_scope: str = "all", name: str = "Staff"):
        role = Role(org_id=org.id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                    perms_explicit=True, contact_scope=contact_scope)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@p1.test"
        emp = Employee(org_id=org.id, location_id=owner.location_id, role_id=role.id, name=name, email=email,
                       password_hash=hash_password("pw-staff-12345"), active=True)
        db.add(emp)
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}, emp

    async def new_client(name="C", **extra):
        r = await client.post("/api/clients", json={"name": name, **extra}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    return {"org": org, "owner": owner, "org_id": org.id, "owner_id": owner.id,
            "staff": staff, "new_client": new_client}


async def _exists(db, cid) -> bool:
    db.expire_all()
    return (await db.execute(select(Client.id).where(Client.id == cid))).scalar_one_or_none() is not None


# ── F13 ─────────────────────────────────────────────────────────────────────────────────────────
async def test_single_delete_outside_contact_scope_is_refused_by_the_handler(shop, db):
    """The router guard answers 403 today; the handler itself must refuse too (the bulk route has no
    {client_id} in its path, so it cannot lean on the guard)."""
    from backend.routers import clients as clients_router
    _h, emp = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    me = (await db.execute(select(Employee).where(Employee.id == emp.id))).scalar_one()
    with pytest.raises(HTTPException) as e:
        await clients_router.delete_client(client_id=cid, db=db, current=me)
    assert e.value.status_code == 404
    assert await _exists(db, cid)


async def test_single_delete_outside_contact_scope_over_http_keeps_the_client(client, shop, db):
    h, _ = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    r = await client.delete(f"/api/clients/{cid}", headers=h)
    assert r.status_code in (403, 404), r.text
    assert await _exists(db, cid)


async def test_single_delete_of_own_contact_still_works(client, shop, db):
    h, emp = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    cid = await shop["new_client"]("Mine", manager_id=emp.id)
    r = await client.delete(f"/api/clients/{cid}", headers=h)
    assert r.status_code == 200, r.text
    assert not await _exists(db, cid)


# ── F14 ─────────────────────────────────────────────────────────────────────────────────────────
async def test_communication_tab_needs_the_chats_right(client, shop):
    """A role without "See customer chats" (and without replying to or managing chats, which it
    follows) can't read a client's messages."""
    h, _ = await shop["staff"]({"can_view_chats": False, "can_reply_customer": False, "can_manage_chats": False,
                                "can_view_client_info": True})
    cid = await shop["new_client"]("Talker")
    r = await client.get(f"/api/clients/{cid}/communication", headers=h)
    assert r.status_code == 403, r.text


async def test_communication_tab_with_the_right_still_works(client, shop):
    h, _ = await shop["staff"]({"can_view_chats": True})
    cid = await shop["new_client"]("Talker")
    r = await client.get(f"/api/clients/{cid}/communication", headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"items": []}


async def test_communication_tab_outside_contact_scope_is_refused_by_the_handler(shop, db):
    from backend.routers import clients as clients_router
    _h, emp = await shop["staff"]({"can_view_chats": True}, contact_scope="own")
    cid = await shop["new_client"]("Someone else's")
    me = (await db.execute(select(Employee).where(Employee.id == emp.id))).scalar_one()
    with pytest.raises(HTTPException) as e:
        await clients_router.client_communication(client_id=cid, db=db, current=me)
    assert e.value.status_code == 403


# ── F15 ─────────────────────────────────────────────────────────────────────────────────────────
async def _product(client, tenant, name, cost=7):
    r = await client.post("/api/catalog/products", headers=tenant,
                          json={"name": name, "sell_price": 20, "cost_price": cost})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _sheet_names(content: bytes) -> list:
    import io

    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(content)).active
    rows = list(ws.iter_rows(values_only=True))
    head = list(rows[0])
    return [r[head.index("Name")] for r in rows[1:]], [r[head.index("Cost price")] for r in rows[1:]]


async def test_product_export_requires_can_export_products(client, tenant, shop):
    await _product(client, tenant, "Screen")
    h, _ = await shop["staff"]({"can_manage_inventory": True, "can_export_products": False})
    assert (await client.get("/api/catalog/products/export", headers=h)).status_code == 403
    assert (await client.post("/api/catalog/products/export", headers=h, json={"ids": []})).status_code == 403


async def test_product_export_writes_log_and_alerts_owner(client, tenant, shop, db):
    await _product(client, tenant, "Screen")
    h, emp = await shop["staff"]({"can_export_products": True}, name="Pat")
    emp_id = emp.id
    r = await client.get("/api/catalog/products/export", headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == shop["org_id"], AuditLog.action == "product.export"))).scalars().all()
    assert len(rows) == 1 and rows[0].actor_id == emp_id and rows[0].diff["counts"] == {"products": 1}
    bells = (await db.execute(select(StaffNotification).where(
        StaffNotification.employee_id == shop["owner_id"], StaffNotification.kind == "security.export"))).scalars().all()
    assert len(bells) == 1 and "Pat" in bells[0].title and "1 products" in bells[0].title


async def test_export_selected_products_only_selected_in_org(client, tenant, shop):
    a = await _product(client, tenant, "Alpha")
    await _product(client, tenant, "Beta")
    # another shop's product id is ignored
    import uuid as _u
    other = (await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{_u.uuid4().hex[:8]}@p1.test", "password": "pw-test-12345"})).json()
    oh = {"Authorization": f"Bearer {other['access_token']}"}
    foreign = await _product(client, oh, "Foreign")
    r = await client.post("/api/catalog/products/export", headers=tenant, json={"ids": [a, foreign]})
    assert r.status_code == 200, r.text
    names, _ = _sheet_names(r.content)
    assert names == ["Alpha"]


async def test_product_export_cost_column_still_blank_without_cost_visibility(client, tenant, shop):
    await _product(client, tenant, "Screen", cost=7)
    h, _ = await shop["staff"]({"can_export_products": True, "can_view_purchase_price": False})
    r = await client.get("/api/catalog/products/export", headers=h)
    assert r.status_code == 200, r.text
    names, costs = _sheet_names(r.content)
    assert names == ["Screen"] and costs == [None]


async def test_product_export_right_follows_manage_inventory():
    from types import SimpleNamespace

    from backend.services import permissions as P
    assert "can_export_products" in P.ALL_CODES
    inv = SimpleNamespace(permissions={"can_manage_inventory": True}, perms_explicit=True)
    no_inv = SimpleNamespace(permissions={"can_manage_inventory": False}, perms_explicit=True)
    assert P.role_allows(inv, "can_export_products") and not P.role_allows(no_inv, "can_export_products")
    assert P.new_role_permissions("Specialist")["can_export_products"] is True
    assert P.new_role_permissions(None, {"can_manage_inventory": True})["can_export_products"] is True


# ── F16 ─────────────────────────────────────────────────────────────────────────────────────────
async def _with_history(client, tenant, cid):
    """Give a client history (a job)."""
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    r = await client.post("/api/orders", headers=tenant, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code in (200, 201), r.text


async def test_bulk_delete_partial_never_stops_halfway(client, tenant, shop, db):
    """Deleting 3 clients where #2 has history deletes #1 and #3 and reports #2 with the reason."""
    a, b, c = [await shop["new_client"](n) for n in ("One", "Two", "Three")]
    await _with_history(client, tenant, b)
    r = await client.post("/api/clients/bulk-delete", headers=tenant, json={"ids": [a, b, c]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert sorted(out["deleted"]) == sorted([a, c])
    assert [(s["id"], s["reason"]) for s in out["skipped"]] == [(b, "history")]
    assert out["skipped"][0]["name"] == "Two" and "merge" in out["skipped"][0]["message"].lower()
    assert not await _exists(db, a) and await _exists(db, b) and not await _exists(db, c)


async def test_bulk_delete_one_log_row(client, tenant, shop, db):
    a, b = [await shop["new_client"](n) for n in ("One", "Two")]
    await _with_history(client, tenant, b)
    await client.post("/api/clients/bulk-delete", headers=tenant, json={"ids": [a, b]})
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == shop["org_id"], AuditLog.action == "client.bulk_delete"))).scalars().all()
    assert len(rows) == 1
    assert rows[0].diff["deleted"] == [a] and rows[0].diff["skipped"] == [{"id": b, "reason": "history"}]


async def test_bulk_delete_requires_can_delete_clients(client, shop, db):
    h, _ = await shop["staff"]({"can_delete_clients": False, "can_create_clients": True})
    a = await shop["new_client"]("One")
    r = await client.post("/api/clients/bulk-delete", headers=h, json={"ids": [a]})
    assert r.status_code == 403
    assert await _exists(db, a)


async def test_bulk_delete_other_org_and_out_of_scope_ids_skipped(client, shop, db):
    h, emp = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    mine = await shop["new_client"]("Mine", manager_id=emp.id)
    theirs = await shop["new_client"]("Theirs")
    other = (await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:8]}@p1.test", "password": "pw-test-12345"})).json()
    oh = {"Authorization": f"Bearer {other['access_token']}"}
    foreign = (await client.post("/api/clients", json={"name": "Foreign"}, headers=oh)).json()["id"]
    r = await client.post("/api/clients/bulk-delete", headers=h, json={"ids": [mine, theirs, foreign]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["deleted"] == [mine]
    reasons = {s["id"]: s["reason"] for s in out["skipped"]}
    assert reasons == {theirs: "not_found", foreign: "not_found"}       # never says it exists
    assert await _exists(db, theirs) and await _exists(db, foreign)


async def test_bulk_delete_revokes_portal_links(client, tenant, shop, db):
    from backend.models import ClientPortalLink
    a = await shop["new_client"]("One")
    assert (await client.post(f"/api/clients/{a}/portal-link", headers=tenant)).status_code in (200, 201)
    r = await client.post("/api/clients/bulk-delete", headers=tenant, json={"ids": [a]})
    assert r.json()["deleted"] == [a]
    db.expire_all()
    left = (await db.execute(select(ClientPortalLink).where(ClientPortalLink.client_id == a))).scalars().all()
    assert left == []


async def test_bulk_delete_at_most_500_ids(client, tenant):
    r = await client.post("/api/clients/bulk-delete", headers=tenant, json={"ids": [str(i) for i in range(501)]})
    assert r.status_code == 422


async def test_history_check_query_count_constant(shop, db):
    """One query per referencing column, however many ids."""
    from sqlalchemy import event

    from backend.routers import clients as clients_router
    ids = [await shop["new_client"](f"C{i}") for i in range(3)]
    many = ids + [str(uuid.uuid4()) for _ in range(197)]
    counts = []
    for batch in (ids[:1], many):
        n = 0

        def _count(*_a, **_k):
            nonlocal n
            n += 1
        engine = db.bind.sync_engine
        event.listen(engine, "before_cursor_execute", _count)
        try:
            await clients_router._clients_with_history(db, batch)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        counts.append(n)
    assert counts[0] == counts[1] <= 40


# ── F17 ─────────────────────────────────────────────────────────────────────────────────────────
def _csv_names(text: str) -> list:
    import csv
    import io
    rows = list(csv.reader(io.StringIO(text)))
    return [r[0] for r in rows[1:]]


async def test_export_selected_requires_can_export_clients(client, shop):
    h, _ = await shop["staff"]({"can_export_clients": False, "can_create_clients": True})
    a = await shop["new_client"]("One")
    r = await client.post("/api/clients/export/csv", headers=h, json={"ids": [a]})
    assert r.status_code == 403


async def test_export_selected_only_in_scope_rows_and_ignores_other_org_ids(client, shop):
    h, emp = await shop["staff"]({"can_export_clients": True, "can_view_client_info": True}, contact_scope="own")
    mine = await shop["new_client"]("Mine", manager_id=emp.id)
    theirs = await shop["new_client"]("Theirs")
    await shop["new_client"]("Not selected", manager_id=emp.id)
    other = (await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:8]}@p1.test", "password": "pw-test-12345"})).json()
    oh = {"Authorization": f"Bearer {other['access_token']}"}
    foreign = (await client.post("/api/clients", json={"name": "Foreign"}, headers=oh)).json()["id"]
    r = await client.post("/api/clients/export/csv", headers=h, json={"ids": [mine, theirs, foreign]})
    assert r.status_code == 200, r.text
    assert _csv_names(r.text) == ["Mine"]


async def test_export_selected_alerts_owner_and_logs(client, shop, db):
    h, emp = await shop["staff"]({"can_export_clients": True, "can_view_client_info": True}, name="Sam")
    emp_id = emp.id
    a = await shop["new_client"]("One")
    b = await shop["new_client"]("Two")
    r = await client.post("/api/clients/export/csv", headers=h, json={"ids": [a, b]})
    assert r.status_code == 200, r.text
    assert sorted(_csv_names(r.text)) == ["One", "Two"]
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == shop["org_id"], AuditLog.action == "client.export"))).scalars().all()
    assert len(rows) == 1 and rows[0].actor_id == emp_id and rows[0].diff["counts"] == {"clients": 2}
    bells = (await db.execute(select(StaffNotification).where(
        StaffNotification.employee_id == shop["owner_id"], StaffNotification.kind == "security.export"))).scalars().all()
    assert len(bells) == 1 and "Sam" in bells[0].title and "2 clients" in bells[0].title


async def test_whole_client_export_is_logged_too(client, tenant, shop, db):
    await shop["new_client"]("One")
    r = await client.get("/api/clients/export/csv", headers=tenant)
    assert r.status_code == 200 and _csv_names(r.text) == ["One"]
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == shop["org_id"], AuditLog.action == "client.export"))).scalars().all()
    assert len(rows) == 1


async def test_export_selected_at_most_5000_ids(client, tenant):
    r = await client.post("/api/clients/export/csv", headers=tenant, json={"ids": [str(i) for i in range(5001)]})
    assert r.status_code == 422


# ── F23 ─────────────────────────────────────────────────────────────────────────────────────────
async def _lead(client, tenant, **kw):
    r = await client.post("/api/leads", headers=tenant, json={"name": "Lee", "phone": "+15550101", **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _source_of(db, cid):
    db.expire_all()
    return (await db.execute(select(Client.source).where(Client.id == cid))).scalar_one()


async def test_converting_a_phone_inquiry_copies_its_source_to_the_new_client(client, tenant, db):
    # P3-06: the inquiry's marketing source is copied; the channel (phone) is how they reached the
    # shop, not where they heard of it, so a phone inquiry with no source leaves the client blank.
    lid = await _lead(client, tenant, source="phone", marketing={"source": "Google Maps"})
    r = await client.post(f"/api/leads/{lid}/convert", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _source_of(db, r.json()["client_id"]) == "Google Maps"
    bare = await client.post(f"/api/leads/{await _lead(client, tenant, phone='+15550199', source='phone')}/convert",
                             headers=tenant)
    assert await _source_of(db, bare.json()["client_id"]) is None


async def test_conversion_fills_a_blank_source_on_an_existing_client(client, tenant, shop, db):
    cid = await shop["new_client"]("Known")
    lid = await _lead(client, tenant, source="instagram", client_id=cid)
    r = await client.post(f"/api/leads/{lid}/convert", headers=tenant)
    assert r.status_code == 200 and r.json()["client_id"] == cid
    assert await _source_of(db, cid) == "Instagram"     # the channel that says where: the list's value


async def test_conversion_never_overwrites_an_existing_client_source(client, tenant, shop, db):
    cid = await shop["new_client"]("Known", source="Google ads")
    lid = await _lead(client, tenant, source="walk_in", client_id=cid)
    r = await client.post(f"/api/leads/{lid}/convert", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _source_of(db, cid) == "Google ads"
