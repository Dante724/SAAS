"""Tester bugs from the 2026-12-13 shop-owner QA: jobs, documents, booking and the first-jobs race."""
import pytest


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _job(client, h, **extra):
    loc = await _loc(client, h)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550101"}, headers=h)).json()["id"]
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x", **extra},
                          headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_reopened_job_counts_as_open_again(client, tenant):
    """Bug 9: reopening kept closed_at, so the job stayed 'closed' in Reports and never went overdue."""
    o = await _job(client, tenant, due_at="2020-01-01T10:00:00")

    assert (await client.patch(f"/api/orders/{o['id']}/status", json={"status": "done"},
                               headers=tenant)).status_code == 200
    closed = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert closed["closed_at"]
    assert closed["overdue_by_date"] is False

    assert (await client.patch(f"/api/orders/{o['id']}/status", json={"status": "in_repair"},
                               headers=tenant)).status_code == 200
    reopened = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert reopened["closed_at"] is None
    assert reopened["overdue_by_date"] is True


@pytest.mark.asyncio
async def test_a_new_shop_can_print_a_work_order_and_invoice_from_a_job(client, tenant):
    """Bug 8: a new shop's job offered only Estimate, Sales receipt and labels, with no Work order or Invoice."""
    o = await _job(client, tenant)
    items = (await client.get(f"/api/documents/templates?order_id={o['id']}", headers=tenant)).json()["items"]
    by_name = {t["name"]: t for t in items}
    assert "Work order" in by_name and "Invoice" in by_name, sorted(by_name)
    for name in ("Work order", "Invoice"):
        r = await client.get(f"/api/documents/render/{o['id']}/{by_name[name]['id']}", headers=tenant)
        assert r.status_code == 200, (name, r.text[:300])
        assert o["order_number"] in r.text, name
        assert "{" not in r.json()["html"].split("</style>")[-1], name   # no unfilled {Variable}

    # Seeding runs once: listing again adds nothing. Both are job layouts, so the Invoices page
    # (which fills only {Invoice ...} variables) isn't offered a job-based "Invoice".
    again = (await client.get("/api/documents/templates", headers=tenant)).json()["items"]
    assert sorted(t["name"] for t in again if t["doc_type"] == "work_order") == ["Invoice", "Work order"]
    assert not [t for t in again if t["doc_type"] == "invoice"]


@pytest.mark.asyncio
async def test_a_shop_with_its_own_work_order_layout_gets_no_second_one(client, tenant):
    """Shops that already made their own Work order / Invoice layout (any name) aren't given another."""
    for name, kind in (("Our job sheet", "work_order"), ("Our bill", "invoice")):
        r = await client.post("/api/documents/templates", json={"name": name, "doc_type": kind,
                                                                "body_html": "<p>{Order Number}</p>"},
                              headers=tenant)
        assert r.status_code in (200, 201), r.text
    items = (await client.get("/api/documents/templates", headers=tenant)).json()["items"]
    assert [t["name"] for t in items if t["doc_type"] == "work_order"] == ["Our job sheet"]
    assert [t["name"] for t in items if t["doc_type"] == "invoice"] == ["Our bill"]


async def _booking_shop(client, tenant, db):
    """Online booking on, several bookings per time allowed, the staff step shown, two staff."""
    from sqlalchemy import select

    from backend.models import Organisation
    org = (await db.execute(select(Organisation))).scalars().first()
    org.appointment_enabled = True
    org.appointment_allow_multiple = True
    org.book_show_employee_step = True
    await db.commit()
    r = await client.post("/api/staff/employees", json={
        "name": "Second Tech", "email": "second-tech-tb@test.dev", "password": "pw-second-12345"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    # the first day with free times
    from datetime import date, timedelta
    for i in range(1, 15):
        d = (date.today() + timedelta(days=i)).isoformat()
        slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}")).json().get("slots") or []
        if slots:
            return org, d, slots[0]
    raise AssertionError("no bookable day")


async def _book(client, org, d, t, n):
    return await client.post(f"/api/public/appointment/{org.id}",
                             json={"name": f"Visitor {n}", "phone": f"+1555010{n}", "date": d, "time": t})


@pytest.mark.asyncio
async def test_booking_a_time_one_staff_member_holds_goes_to_another(client, tenant, db):
    """Bug 10: booking always took the first staff member, so a time they held was refused
    ("slot just taken") although someone else was free, and the list kept offering it."""
    org, d, t = await _booking_shop(client, tenant, db)
    first = await _book(client, org, d, t, 1)
    assert first.status_code == 201, first.text
    second = await _book(client, org, d, t, 2)
    assert second.status_code == 201, second.text     # the other staff member takes it

    from backend.services.booking_slots import bookable_staff
    assert len(await bookable_staff(db, org)) == 2
    # Everyone now holds that time: it's no longer offered, and booking it is refused.
    slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}")).json()["slots"]
    assert t not in slots
    days = (await client.get(f"/api/public/appointment/{org.id}/days?start={d}&days=1")).json()["days"]
    assert days[0]["free"] == len(slots)
    assert (await _book(client, org, d, t, 3)).status_code == 409


@pytest.mark.asyncio
async def test_a_brand_and_model_learned_by_another_request_meanwhile_are_reused(db, tenant, monkeypatch):
    """Bug 25: two of a new shop's first jobs for the same new brand, created at once, both saw the
    brand missing and both inserted it; the loser failed with 409 on the unique index. Here the
    other request's rows land between this request's check and its insert."""
    from sqlalchemy import func, select

    from backend.models import AssetBrand, AssetModel, Organisation
    from backend.services import asset_catalog as ac
    org_id = (await db.execute(select(Organisation.id))).scalars().first()
    tk = ac.I.normalize_template_key(None)

    from sqlalchemy import insert
    real_execute = db.execute
    calls = {"n": 0}

    async def execute_while_another_request_learns_it(stmt, *a, **k):
        res = await real_execute(stmt, *a, **k)
        calls["n"] += 1
        if calls["n"] == 2:
            # This request has just looked twice and found no "Zorbix". The other request now
            # writes the same brand and model before this one inserts.
            bid = "other-request-brand"
            await real_execute(insert(AssetBrand).values(id=bid, org_id=org_id, template_key=tk,
                                                         asset_group_id=None, name="Zorbix", is_system=False))
            await real_execute(insert(AssetModel).values(id="other-request-model", org_id=org_id,
                                                         template_key=tk, brand_id=bid, name="Z1", is_system=False))
        return res

    monkeypatch.setattr(db, "execute", execute_while_another_request_learns_it)
    brand, model = await ac.canonical(db, org_id, None, "Zorbix", "Z1")
    monkeypatch.setattr(db, "execute", real_execute)
    await db.commit()
    assert (brand, model) == ("Zorbix", "Z1")
    n_b = (await db.execute(select(func.count()).select_from(AssetBrand).where(
        AssetBrand.org_id == org_id, AssetBrand.name == "Zorbix"))).scalar()
    n_m = (await db.execute(select(func.count()).select_from(AssetModel).where(
        AssetModel.org_id == org_id, AssetModel.name == "Z1"))).scalar()
    assert (n_b, n_m) == (1, 1)


@pytest.mark.asyncio
async def test_a_model_learned_by_another_request_meanwhile_is_reused(db, tenant, monkeypatch):
    """Bug 25, the model half: the brand is known, and another request adds the same new model
    between this request's model lookup and its insert (uq_asset_model_name)."""
    from sqlalchemy import func, insert, select

    from backend.models import AssetBrand, AssetModel, Organisation
    from backend.services import asset_catalog as ac
    org_id = (await db.execute(select(Organisation.id))).scalars().first()
    tk = ac.I.normalize_template_key(None)
    await ac.canonical(db, org_id, None, "Quxel", None)     # the brand already exists
    await db.commit()
    bid = (await db.execute(select(AssetBrand.id).where(
        AssetBrand.org_id == org_id, AssetBrand.name == "Quxel"))).scalar_one()

    real_execute = db.execute
    calls = {"n": 0}

    async def execute_while_another_request_learns_it(stmt, *a, **k):
        res = await real_execute(stmt, *a, **k)
        calls["n"] += 1
        if calls["n"] == 3:   # brand lookup, brand check, model lookup: all done, model not found
            await real_execute(insert(AssetModel).values(id="other-request-model-2", org_id=org_id,
                                                         template_key=tk, brand_id=bid, name="Q9", is_system=False))
        return res

    monkeypatch.setattr(db, "execute", execute_while_another_request_learns_it)
    assert await ac.canonical(db, org_id, None, "Quxel", "Q9") == ("Quxel", "Q9")
    monkeypatch.setattr(db, "execute", real_execute)
    await db.commit()
    assert (await db.execute(select(func.count()).select_from(AssetModel).where(
        AssetModel.org_id == org_id, AssetModel.name == "Q9"))).scalar() == 1
