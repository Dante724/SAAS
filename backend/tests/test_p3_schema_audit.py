"""Schema audit 2026-12-13: copies of a marketing value stay together when a list value is renamed
or two customers are merged."""
import uuid
from datetime import date, datetime

from sqlalchemy import select, update

from backend.models import Appointment, Client, Directory, DirectoryItem, Location, MarketingSpend


async def _org(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()["org_id"]


async def _second_shop(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Second shop", "name": "Owner", "email": f"so-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _item(client, h, db, key, value):
    await client.get("/api/directories", headers=h)          # makes the starter lists
    org = await _org(client, h)
    d = (await db.execute(select(Directory.id).where(Directory.org_id == org, Directory.key == key))).scalar_one()
    iid = (await db.execute(select(DirectoryItem.id).where(
        DirectoryItem.directory_id == d, DirectoryItem.value == value))).scalar_one_or_none()
    if iid:
        return iid
    r = await client.post(f"/api/directories/{d}/items", json={"value": value}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _seed(client, h, db):
    org = await _org(client, h)
    loc = (await db.execute(select(Location.id).where(Location.org_id == org))).scalars().first()
    db.add(MarketingSpend(org_id=org, month=date(2026, 11, 1), source="Yelp", campaign="Summer", amount=50))
    db.add(Appointment(org_id=org, location_id=loc, client_name="Sam", source="Yelp", campaign="Summer",
                       scheduled_for=datetime(2026, 12, 20, 10)))
    await db.commit()
    r = await client.put("/api/marketing/settings", headers=h, json={
        "kiosk_sources": ["Yelp", "Referral"],
        "tracking_numbers": [{"number": "+15550100", "source": "Yelp", "campaign": "Summer"}]})
    assert r.status_code == 200, r.text
    return org


async def _stored(client, h, db, org):
    db.expire_all()
    out = [tuple((await db.execute(select(m.source, m.campaign).where(m.org_id == org))).one())
           for m in (MarketingSpend, Appointment)]
    s = (await client.get("/api/marketing/settings", headers=h)).json()
    return out, s["kiosk_sources"], [(n["source"], n["campaign"]) for n in s["tracking_numbers"]]


async def test_renaming_a_source_and_a_campaign_reaches_every_copy(client, tenant, db):
    other_tenant = await _second_shop(client)
    org, other = await _seed(client, tenant, db), await _seed(client, other_tenant, db)
    for key, old, new in (("lead_source", "Yelp", "Yelp ads"), ("campaign", "Summer", "Summer 26")):
        r = await client.patch(f"/api/directories/items/{await _item(client, tenant, db, key, old)}",
                               json={"value": new}, headers=tenant)
        assert r.status_code == 200, r.text
    pair = ("Yelp ads", "Summer 26")
    assert await _stored(client, tenant, db, org) == ([pair, pair], ["Yelp ads", "Referral"], [pair])
    old = ("Yelp", "Summer")                                 # another shop's copies don't move
    assert await _stored(client, other_tenant, db, other) == ([old, old], ["Yelp", "Referral"], [old])


async def test_merging_two_sources_leaves_one_kiosk_button(client, tenant, db):
    org = await _seed(client, tenant, db)
    src = await _item(client, tenant, db, "lead_source", "Yelp")
    tgt = await _item(client, tenant, db, "lead_source", "Referral")
    r = await client.post(f"/api/directories/items/{src}/merge", json={"target_id": tgt}, headers=tenant)
    assert r.status_code == 200, r.text
    pair = ("Referral", "Summer")
    assert await _stored(client, tenant, db, org) == ([pair, pair], ["Referral"], [pair])


async def _clients(client, h, db, keep, dup):
    ids = []
    for name, v in (("Keep", keep), ("Dup", dup)):
        cid = (await client.post("/api/clients", json={"name": name}, headers=h)).json()["id"]
        await db.execute(update(Client).where(Client.id == cid).values(**dict(zip(("source", "campaign", "medium"), v))))
        await db.commit()
        ids.append(cid)
    return ids


async def _marketing(db, cid):
    db.expire_all()
    return tuple((await db.execute(select(Client.source, Client.campaign, Client.medium).where(Client.id == cid))).one())


async def test_merging_customers_keeps_the_campaign_and_undo_puts_it_back(client, tenant, db):
    a, b = await _clients(client, tenant, db, (None, None, None), ("Yelp", "Summer", "cpc"))
    r = await client.post("/api/clients/merge", json={"target_id": a, "source_ids": [b]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _marketing(db, a) == ("Yelp", "Summer", "cpc")
    u = await client.post(f"/api/clients/merge/{r.json()['merge_log_id']}/undo", headers=tenant)
    assert u.status_code == 200, u.text
    assert await _marketing(db, a) == (None, None, None)
    assert await _marketing(db, b) == ("Yelp", "Summer", "cpc")


async def test_merging_never_mixes_two_different_sources(client, tenant, db):
    a, b = await _clients(client, tenant, db, ("Referral", None, None), ("Yelp", "Summer", "cpc"))
    r = await client.post("/api/clients/merge", json={"target_id": a, "source_ids": [b]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _marketing(db, a) == ("Referral", None, None)
