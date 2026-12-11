"""P3-06: marketing source on inquiries, clients, jobs and sales (owner decision D21).

- copied forward at each step (inquiry -> client -> job -> sale) and never overwritten automatically;
- staff corrections need "Create tickets" and are written to the activity log;
- F23: converting an inquiry copies its source to the client without overwriting;
- the shop's own lists (Lead sources, Campaigns) carry a rename to every record;
- migration mk01: backfill from the client, safe downgrade.
"""
import sqlite3
import uuid

import pytest
from sqlalchemy import select

from backend.models import AuditLog, Client, Lead, Order, Organisation, Sale
from backend.services import marketing_source as mk
from backend.tests.test_p1_clients import shop  # noqa: F401 — fixture
from backend.tests.test_tk01_migration import _alembic
from backend.tests.test_tk02_migration import _insert


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _new_client(client, h, **kw):
    r = await client.post("/api/clients", json={"name": "Dana", **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _new_order(client, h, cid):
    r = await client.post("/api/orders", headers=h, json={"client_id": cid, "location_id": await _loc(client, h),
                                                           "complaint": "Cracked screen"})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _lead(client, h, **kw):
    body = {"name": "Lee", "phone": f"+1555{uuid.uuid4().int % 10**7:07d}", **kw}
    r = await client.post("/api/leads", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def _fresh(db, model, rid):
    db.expire_all()
    return (await db.execute(select(model).where(model.id == rid))).scalar_one()


# ── the carry rule ───────────────────────────────────────────────────────────
def test_carry_fills_only_an_empty_source():
    c = Client(name="x")
    assert mk.carry({"source": "Google Maps", "campaign": "Spring"}, c)
    assert (c.source, c.campaign) == ("Google Maps", "Spring")
    assert not mk.carry({"source": "Yelp", "campaign": "Other"}, c)       # never overwritten
    assert (c.source, c.campaign) == ("Google Maps", "Spring")


def test_carry_tops_up_a_campaign_for_the_same_source_only():
    o = Order(source="Facebook")
    assert mk.carry({"source": "facebook", "campaign": "Promo", "medium": "cpc"}, o)
    assert (o.source, o.campaign, o.medium) == ("Facebook", "Promo", "cpc")
    assert not mk.carry({"source": "Facebook", "campaign": "Later"}, o)   # recorded campaign stays


def test_a_campaign_without_a_source_is_not_recorded():
    c = Client(name="x")
    assert not mk.carry({"campaign": "Spring"}, c)
    assert c.campaign is None


def test_an_inquiry_keeps_its_channel_and_marketing_source_apart():
    lead = Lead(source="phone", marketing_source="Yelp")
    assert mk.read(lead)["source"] == "Yelp"
    assert mk.for_channel("walk_in") == "Walk-in" and mk.for_channel("phone") is None


# ── inquiry -> client -> job -> sale ─────────────────────────────────────────
async def test_inquiry_takes_its_source_from_the_channel_or_what_was_given(client, tenant):
    walk = await _lead(client, tenant, source="walk_in")
    assert walk["marketing"]["source"] == "Walk-in" and walk["source"] == "walk_in"
    given = await _lead(client, tenant, source="phone", marketing={"source": "Google Maps", "campaign": "Spring"})
    assert given["marketing"] == {"source": "Google Maps", "campaign": "Spring", "medium": None}
    plain = await _lead(client, tenant, source="phone")
    assert plain["marketing"]["source"] is None


async def test_converting_an_inquiry_copies_its_source_to_the_new_client_and_the_job(client, tenant, db):
    lead = await _lead(client, tenant, marketing={"source": "Instagram", "campaign": "Back to school"})
    r = await client.post(f"/api/leads/{lead['id']}/convert", headers=tenant)
    assert r.status_code == 200, r.text
    c = await _fresh(db, Client, r.json()["client_id"])
    assert (c.source, c.campaign) == ("Instagram", "Back to school")
    o = await _fresh(db, Order, r.json()["order_id"])
    assert (o.source, o.campaign) == ("Instagram", "Back to school")


async def test_conversion_never_overwrites_the_clients_source_but_the_job_keeps_the_inquirys(client, tenant, db):
    cid = await _new_client(client, tenant, source="Referral")
    lead = await _lead(client, tenant, client_id=cid, marketing={"source": "Yelp"})
    r = await client.post(f"/api/leads/{lead['id']}/convert", headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _fresh(db, Client, cid)).source == "Referral"
    assert (await _fresh(db, Order, r.json()["order_id"])).source == "Yelp"


async def test_an_inquiry_with_no_source_gives_the_job_the_clients(client, tenant, db):
    cid = await _new_client(client, tenant, source="Referral")
    lead = await _lead(client, tenant, client_id=cid, source="phone")
    r = await client.post(f"/api/leads/{lead['id']}/convert", headers=tenant)
    assert (await _fresh(db, Order, r.json()["order_id"])).source == "Referral"


async def test_a_new_job_takes_the_clients_source_and_keeps_it_after_the_client_changes(client, tenant, db):
    cid = await _new_client(client, tenant, source="Google search")
    oid = await _new_order(client, tenant, cid)
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["marketing"]["source"] == "Google search"
    r = await client.patch(f"/api/clients/{cid}", json={"source": "Yelp"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _fresh(db, Order, oid)).source == "Google search"      # the job's record stays


async def test_a_new_sale_takes_the_clients_source(client, tenant, db):
    cid = await _new_client(client, tenant, source="Facebook")
    org = (await db.execute(select(Organisation))).scalars().first()
    loc = await _loc(client, tenant)
    sale = Sale(org_id=org.id, location_id=loc, sale_number=f"S-{uuid.uuid4().hex[:6]}",
                seller_id=org.owner_id, client_id=cid)
    db.add(sale)
    await db.commit()
    assert (await _fresh(db, Sale, sale.id)).source == "Facebook"


async def test_a_source_set_on_the_new_job_itself_is_not_replaced_by_the_clients(client, tenant, db):
    cid = await _new_client(client, tenant, source="Facebook")
    org = (await db.execute(select(Organisation))).scalars().first()
    o = Order(org_id=org.id, location_id=await _loc(client, tenant), client_id=cid,
              order_number=f"T-{uuid.uuid4().hex[:6]}", source="Website", campaign="Spring")
    db.add(o)
    await db.commit()
    got = await _fresh(db, Order, o.id)
    assert (got.source, got.campaign) == ("Website", "Spring")


# ── corrections: "Create tickets", activity log ──────────────────────────────
async def test_correcting_a_jobs_source_is_logged_with_before_and_after(client, tenant, db):
    cid = await _new_client(client, tenant, source="Yelp")
    oid = await _new_order(client, tenant, cid)
    r = await client.put(f"/api/marketing/source/order/{oid}", headers=tenant,
                         json={"source": "Google Maps", "campaign": "Spring"})
    assert r.status_code == 200, r.text
    assert r.json() == {"source": "Google Maps", "campaign": "Spring", "medium": None}
    row = (await db.execute(select(AuditLog).where(AuditLog.action == "marketing_source.corrected",
                                                   AuditLog.entity_id == oid))).scalar_one()
    assert row.entity_type == "order"
    assert row.diff["before"]["source"] == "Yelp" and row.diff["after"]["source"] == "Google Maps"
    assert "Yelp" in row.diff["summary"] and "Google Maps" in row.diff["summary"]
    assert (await _fresh(db, Client, cid)).source == "Yelp"           # correcting the job leaves the client


async def test_each_record_type_can_be_corrected(client, tenant, db):
    cid = await _new_client(client, tenant)
    lead = await _lead(client, tenant)
    for entity, rid in (("client", cid), ("lead", lead["id"])):
        r = await client.put(f"/api/marketing/source/{entity}/{rid}", headers=tenant, json={"source": "Referral"})
        assert r.status_code == 200, r.text
        assert (await client.get(f"/api/marketing/source/{entity}/{rid}", headers=tenant)).json()["source"] == "Referral"
    assert (await client.put(f"/api/marketing/source/invoice/{cid}", headers=tenant, json={})).status_code == 404


async def test_an_unchanged_correction_writes_nothing(client, tenant, db):
    cid = await _new_client(client, tenant, source="Yelp")
    await client.put(f"/api/marketing/source/client/{cid}", headers=tenant, json={"source": "Yelp"})
    assert not (await db.execute(select(AuditLog).where(AuditLog.action == "marketing_source.corrected"))).scalars().all()


async def test_correcting_needs_the_create_tickets_right(client, tenant, shop, db):
    h, _emp = await shop["staff"]({"can_create_clients": True, "can_view_all_clients": True})
    cid = await _new_client(client, tenant, source="Yelp")
    r = await client.put(f"/api/marketing/source/client/{cid}", headers=h, json={"source": "Referral"})
    assert r.status_code == 403
    # the client form is a correction too once a source is recorded...
    r = await client.patch(f"/api/clients/{cid}", headers=h, json={"source": "Referral"})
    assert r.status_code == 403
    assert (await _fresh(db, Client, cid)).source == "Yelp"
    # ...but recording the first one is not
    blank = await _new_client(client, tenant)
    r = await client.patch(f"/api/clients/{blank}", headers=h, json={"source": "Referral"})
    assert r.status_code == 200, r.text
    assert (await _fresh(db, Client, blank)).source == "Referral"


async def test_changing_the_source_on_the_client_form_is_logged(client, tenant, db):
    cid = await _new_client(client, tenant, source="Yelp")
    await client.patch(f"/api/clients/{cid}", headers=tenant, json={"source": "Referral"})
    row = (await db.execute(select(AuditLog).where(AuditLog.action == "marketing_source.corrected"))).scalar_one()
    assert row.entity_type == "client" and row.entity_id == cid
    assert row.diff["before"]["source"] == "Yelp" and row.diff["after"]["source"] == "Referral"


async def test_another_shops_record_reads_as_not_found(client, tenant):
    cid = await _new_client(client, tenant, source="Yelp")
    email = f"o-{uuid.uuid4().hex[:6]}@x.dev"
    r = await client.post("/api/auth/register", json={"org_name": "B", "name": "B", "email": email,
                                                       "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.put(f"/api/marketing/source/client/{cid}", headers=other, json={"source": "Referral"})
    assert r.status_code == 404


# ── the shop's lists ─────────────────────────────────────────────────────────
async def test_the_shop_has_a_campaigns_list(client, tenant):
    r = await client.get("/api/directories/by-key/campaign/items", headers=tenant)
    assert r.status_code == 200 and r.json()["name"] == "Campaigns"


async def test_renaming_a_lead_source_carries_jobs_and_inquiries_along(client, tenant, db):
    cid = await _new_client(client, tenant, source="Yelp")
    oid = await _new_order(client, tenant, cid)
    lead = await _lead(client, tenant, marketing={"source": "Yelp"})
    items = (await client.get("/api/directories/by-key/lead_source/items", headers=tenant)).json()
    yelp = next(i for i in items["items"] if i["value"] == "Yelp")
    r = await client.patch(f"/api/directories/items/{yelp['id']}", headers=tenant,
                         json={"value": "Yelp reviews"})
    assert r.status_code == 200, r.text
    assert (await _fresh(db, Order, oid)).source == "Yelp reviews"
    assert (await _fresh(db, Lead, lead["id"])).marketing_source == "Yelp reviews"
    assert (await _fresh(db, Client, cid)).source == "Yelp reviews"


# ── migration mk01 ───────────────────────────────────────────────────────────
def test_mk01_backfills_jobs_and_sales_from_the_client_and_downgrades_safely(tmp_path):
    path = tmp_path / "mk01.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "ch02")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "org", "name": "Shop"})
    _insert(con, "clients", {"id": "c1", "org_id": "org", "name": "A", "source": "Yelp"})
    _insert(con, "clients", {"id": "c2", "org_id": "org", "name": "B", "source": None})
    for oid, cid in (("o1", "c1"), ("o2", "c2"), ("o3", None)):
        _insert(con, "orders", {"id": oid, "org_id": "org", "order_number": oid, "client_id": cid,
                                "location_id": "loc"})
    _insert(con, "sales", {"id": "s1", "org_id": "org", "sale_number": "S1", "client_id": "c1",
                           "location_id": "loc", "seller_id": "e"})
    con.commit()
    con.close()

    _alembic(url, "upgrade", "mk01")
    con = sqlite3.connect(path)
    assert dict(con.execute("SELECT id, source FROM orders")) == {"o1": "Yelp", "o2": None, "o3": None}
    assert dict(con.execute("SELECT id, source FROM sales")) == {"s1": "Yelp"}
    assert {"marketing_source", "campaign", "medium"} <= {r[1] for r in con.execute("PRAGMA table_info('leads')")}
    con.close()

    _alembic(url, "downgrade", "ch02")
    con = sqlite3.connect(path)
    assert "source" not in {r[1] for r in con.execute("PRAGMA table_info('orders')")}
    assert "marketing_source" not in {r[1] for r in con.execute("PRAGMA table_info('leads')")}
    client_cols = {r[1] for r in con.execute("PRAGMA table_info('clients')")}
    assert "source" in client_cols and "campaign" not in client_cols
    assert dict(con.execute("SELECT id, source FROM clients")) == {"c1": "Yelp", "c2": None}
    con.close()


@pytest.mark.parametrize("entity", ["client", "order"])
async def test_reading_a_source_needs_the_record_in_scope(client, tenant, entity):
    r = await client.get(f"/api/marketing/source/{entity}/nope", headers=tenant)
    assert r.status_code == 404
