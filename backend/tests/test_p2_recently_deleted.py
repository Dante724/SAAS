"""Phase 2, P2-14: recently deleted contacts.

Deleting a contact keeps an encrypted copy for 30 days ("Recently deleted"); restore brings it back
with the same id, so everything that names it (tags, …) is attached again. The daily retention job
purges copies older than 30 days. A GDPR erase never keeps a copy and purges any copy already kept.
Restore needs the same right as delete, and never crosses shops or the caller's contact scope.
"""
import json
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from backend.models import Client, DeletedRecord, Employee, Organisation, Role
from backend.services.auth import hash_password

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def shop(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()
    org_id, location_id = org.id, owner.location_id

    async def staff(perms: dict, *, contact_scope: str = "all", name: str = "Staff"):
        role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                    perms_explicit=True, contact_scope=contact_scope)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@p2.test"
        emp = Employee(org_id=org_id, location_id=location_id, role_id=role.id, name=name, email=email,
                       password_hash=hash_password("pw-staff-12345"), active=True)
        db.add(emp)
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}, emp

    async def new_client(name="Jane Doe", headers=None, **extra):
        r = await client.post("/api/clients", json={"name": name, **extra}, headers=headers or tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    return {"org_id": org.id, "owner_id": owner.id, "owner_name": owner.name,
            "staff": staff, "new_client": new_client}


async def _other_shop(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@other.test"
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _gone(db, cid) -> bool:
    db.expire_all()
    return (await db.execute(select(Client.id).where(Client.id == cid))).scalar_one_or_none() is None


async def _copies(db, cid) -> list:
    db.expire_all()
    return (await db.execute(select(DeletedRecord).where(DeletedRecord.entity_id == cid))).scalars().all()


async def test_delete_keeps_a_copy_listed_with_who_when_and_days_left(client, tenant, shop, db):
    cid = await shop["new_client"]("Jane Doe", phone="+15550001111", email="jane@x.test")
    r = await client.delete(f"/api/clients/{cid}", headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["restorable"] is True
    assert await _gone(db, cid)

    r = await client.get("/api/clients/recently-deleted", headers=tenant)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1
    it = items[0]
    assert it["client_id"] == cid and it["name"] == "Jane Doe"
    assert it["deleted_by"] == shop["owner_name"]
    assert it["days_left"] == 30
    assert it["deleted_at"]


async def test_the_copy_is_encrypted_with_the_token_key(client, tenant, shop, db, monkeypatch):
    from cryptography.fernet import Fernet

    from backend.config import settings
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    cid = await shop["new_client"]("Secret Sam", phone="+15550002222")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    (row,) = await _copies(db, cid)
    assert row.payload_enc.startswith("enc:v1:")
    assert "Secret Sam" not in row.payload_enc and "5550002222" not in row.payload_enc
    # the list still reads it
    items = (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"]
    assert items[0]["name"] == "Secret Sam"


async def test_restore_brings_it_back_with_the_same_id_and_its_links(client, tenant, shop, db):
    cid = await shop["new_client"]("Tagged Tom", phone="+15550003333", notes="VIP")
    tag = (await client.post("/api/tags", json={"name": "VIP"}, headers=tenant))
    assert tag.status_code == 201, tag.text
    tag_id = tag.json()["id"]
    r = await client.post("/api/tags/attach", json={"tag_id": tag_id, "entity_type": "contact", "entity_id": cid},
                          headers=tenant)
    assert r.status_code == 201, r.text

    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["client_id"] == cid

    got = (await client.get(f"/api/clients/{cid}", headers=tenant))
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["name"] == "Tagged Tom" and body["phone"] == "+15550003333" and body["notes"] == "VIP"
    # the tag still names the same id, so it is attached again
    r = await client.get("/api/clients", params={"tag": tag_id}, headers=tenant)
    assert cid in [c["id"] for c in r.json()["items"]]
    # the copy is gone once restored; a second restore finds nothing
    assert await _copies(db, cid) == []
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)).status_code == 404
    assert (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"] == []


async def test_bulk_delete_keeps_copies_too(client, tenant, shop, db):
    a = await shop["new_client"]("A One")
    b = await shop["new_client"]("B Two")
    r = await client.post("/api/clients/bulk-delete", json={"ids": [a, b]}, headers=tenant)
    assert r.status_code == 200 and set(r.json()["deleted"]) == {a, b}
    names = {i["name"] for i in (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"]}
    assert names == {"A One", "B Two"}


async def test_restore_needs_the_delete_right(client, tenant, shop, db):
    cid = await shop["new_client"]("Rights Rita")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    h_no, _ = await shop["staff"]({"can_view_client_info": True})
    assert (await client.get("/api/clients/recently-deleted", headers=h_no)).status_code == 403
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=h_no)).status_code == 403
    assert await _gone(db, cid)
    h_yes, _ = await shop["staff"]({"can_delete_clients": True})
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=h_yes)).status_code == 200
    assert not await _gone(db, cid)


async def test_own_contacts_scope_cannot_see_or_restore_someone_elses(client, tenant, shop, db):
    cid = await shop["new_client"]("Owner's Olga", manager_id=shop["owner_id"])
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    h, _ = await shop["staff"]({"can_delete_clients": True}, contact_scope="own")
    assert (await client.get("/api/clients/recently-deleted", headers=h)).json()["items"] == []
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=h)).status_code == 404
    assert await _gone(db, cid)


async def test_another_shop_cannot_list_or_restore(client, tenant, shop, db):
    cid = await shop["new_client"]("Isolated Ivy")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    other = await _other_shop(client)
    assert (await client.get("/api/clients/recently-deleted", headers=other)).json()["items"] == []
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=other)).status_code == 404
    assert await _gone(db, cid)
    assert len(await _copies(db, cid)) == 1
    # and the owner still can
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)).status_code == 200


async def test_restore_refuses_when_the_copy_would_clash(client, tenant, shop, db):
    """A copy whose phone or email now belongs to nobody else restores; an id already taken (the
    contact was recreated by an import with the same id) is refused rather than overwritten."""
    cid = await shop["new_client"]("Clash Carl")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    db.add(Client(id=cid, org_id=shop["org_id"], name="Someone new"))
    await db.commit()
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 409, r.text
    db.expire_all()
    assert (await db.execute(select(Client.name).where(Client.id == cid))).scalar_one() == "Someone new"


async def test_gdpr_erase_purges_a_kept_copy_of_a_deleted_contact(client, tenant, shop, db):
    cid = await shop["new_client"]("Erase Eve", email="eve@x.test")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    assert len(await _copies(db, cid)) == 1
    r = await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _copies(db, cid) == []
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)).status_code == 404


async def test_gdpr_erase_of_a_live_contact_keeps_no_copy_and_purges_any(client, tenant, shop, db):
    from backend.services import recently_deleted as rd
    cid = await shop["new_client"]("Live Lou", email="lou@x.test")
    # a stale copy under the same id (a contact restored from an older copy, say)
    db.add(DeletedRecord(org_id=shop["org_id"], entity_type="client", entity_id=cid,
                         payload_enc=json.dumps({"id": cid, "name": "Live Lou"}),
                         deleted_at=datetime.utcnow(), expires_at=datetime.utcnow() + timedelta(days=rd.KEEP_DAYS)))
    await db.commit()
    r = await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _copies(db, cid) == []
    assert not await _gone(db, cid)            # erase anonymises the live row, it doesn't delete it


async def test_gdpr_erase_of_another_shops_copy_is_404(client, tenant, shop, db):
    cid = await shop["new_client"]("Mine Mia")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    other = await _other_shop(client)
    assert (await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=other)).status_code == 404
    assert len(await _copies(db, cid)) == 1


async def test_retention_job_purges_copies_older_than_30_days(client, tenant, shop, db):
    from backend.services import retention
    old = await shop["new_client"]("Old Olive")
    new = await shop["new_client"]("New Nina")
    for cid in (old, new):
        assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    db.expire_all()
    (row,) = await _copies(db, old)
    row.deleted_at = datetime.utcnow() - timedelta(days=31)
    row.expires_at = datetime.utcnow() - timedelta(days=1)
    await db.commit()

    out = await retention.purge_all(db)
    assert out["recently_deleted"] == 1
    assert await _copies(db, old) == []
    assert len(await _copies(db, new)) == 1
    names = [i["name"] for i in (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"]]
    assert names == ["New Nina"]


async def test_an_expired_copy_is_not_listed_or_restored_before_the_job_runs(client, tenant, shop, db):
    cid = await shop["new_client"]("Late Lee")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    (row,) = await _copies(db, cid)
    row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    await db.commit()
    assert (await client.get("/api/clients/recently-deleted", headers=tenant)).json()["items"] == []
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)).status_code == 404


async def test_delete_and_restore_are_in_the_activity_log(client, tenant, shop, db):
    from backend.models import AuditLog
    cid = await shop["new_client"]("Logged Liz")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    assert (await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)).status_code == 200
    db.expire_all()
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.entity_id == cid))).scalars().all()
    assert "client.restore" in actions


async def test_restore_when_the_email_now_belongs_to_another_contact(client, tenant, shop, db):
    """Duplicates allowed (the default): the contact comes back next to the new one. With the shop's
    "No duplicate emails" switch on, the restore is refused with who has it, and nothing changes."""
    cid = await shop["new_client"]("First Fay", email="fay@x.test")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    other = await shop["new_client"]("Second Fay", email="fay@x.test")

    org = (await db.execute(select(Organisation).where(Organisation.id == shop["org_id"]))).scalar_one()
    org.prohibit_dup_email = True
    await db.commit()
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 409, r.text
    assert "Second Fay" in r.text
    assert await _gone(db, cid) and len(await _copies(db, cid)) == 1     # all or nothing

    org = (await db.execute(select(Organisation).where(Organisation.id == shop["org_id"]))).scalar_one()
    org.prohibit_dup_email = False
    await db.commit()
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    assert not await _gone(db, cid) and not await _gone(db, other)


async def test_restore_after_30_days_is_refused_even_if_the_job_has_not_run(client, tenant, shop, db):
    cid = await shop["new_client"]("Thirty-one Theo")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    (row,) = await _copies(db, cid)
    row.deleted_at = datetime.utcnow() - timedelta(days=31)
    row.expires_at = row.deleted_at + timedelta(days=30)
    await db.commit()
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 404 and "30 days" in r.text


# ── review fixes ────────────────────────────────────────────────────────────────────────────────

async def test_restore_brings_back_a_date_field(client, tenant, shop, db):
    """membership_offer_snoozed_until is a Date (not a DateTime): the copy stores it as text and the
    restore must turn it back into a date (else SQLite raises TypeError, Postgres DataError)."""
    from datetime import date
    cid = await shop["new_client"]("Snoozy Sue")
    c = (await db.execute(select(Client).where(Client.id == cid))).scalar_one()
    c.membership_offer_snoozed_until = date(2027, 1, 15)
    await db.commit()
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    back = (await db.execute(select(Client).where(Client.id == cid))).scalar_one()
    assert back.membership_offer_snoozed_until == date(2027, 1, 15)


async def test_restore_drops_links_to_rows_deleted_since_and_says_so(client, tenant, shop, db):
    """Delete A (whose payer is B), then delete B: A's copy still names B. Restoring A must not
    point at a missing row (a foreign-key error on Postgres): the link is dropped and reported."""
    from backend.models import PriceType
    payer = await shop["new_client"]("Payer Bob")
    a = await shop["new_client"]("Child Ann", payer_id=payer)
    pt = PriceType(org_id=shop["org_id"], name="Trade")
    db.add(pt)
    await db.flush()
    pt_id = pt.id
    ann = (await db.execute(select(Client).where(Client.id == a))).scalar_one()
    assert ann.payer_id == payer
    ann.disc_services_price_type_id = pt_id
    await db.commit()

    assert (await client.delete(f"/api/clients/{a}", headers=tenant)).status_code == 200
    assert (await client.delete(f"/api/clients/{payer}", headers=tenant)).status_code == 200
    await db.execute(PriceType.__table__.delete().where(PriceType.id == pt_id))
    await db.commit()

    r = await client.post(f"/api/clients/recently-deleted/{a}/restore", headers=tenant)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "payer link not restored" in body["links_not_restored"]
    assert any("price" in x for x in body["links_not_restored"])
    db.expire_all()
    back = (await db.execute(select(Client).where(Client.id == a))).scalar_one()
    assert back.payer_id is None and back.disc_services_price_type_id is None
    # the payer can still be restored on its own
    assert (await client.post(f"/api/clients/recently-deleted/{payer}/restore", headers=tenant)).status_code == 200


async def test_gdpr_erase_of_a_deleted_contact_also_removes_its_tags(client, tenant, shop, db):
    from backend.models import Taggable
    cid = await shop["new_client"]("Tagged Erin")
    tag_id = (await client.post("/api/tags", json={"name": "Erase-me"}, headers=tenant)).json()["id"]
    assert (await client.post("/api/tags/attach", json={"tag_id": tag_id, "entity_type": "contact",
                                                        "entity_id": cid}, headers=tenant)).status_code == 201
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    assert (await client.post(f"/api/compliance/gdpr/client/{cid}/erase", headers=tenant)).status_code == 200
    db.expire_all()
    left = (await db.execute(select(Taggable).where(Taggable.entity_id == cid))).scalars().all()
    assert left == []


async def test_two_restores_at_once_answer_409_not_500(client, tenant, shop, db, monkeypatch):
    """The second of two simultaneous restores loses the race on the primary key: 409, not a 500."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from backend.routers import clients as clients_router
    cid = await shop["new_client"]("Racy Rae")
    assert (await client.delete(f"/api/clients/{cid}", headers=tenant)).status_code == 200
    real = clients_router._guard_duplicates

    async def other_restore_wins(*a, **kw):
        await real(*a, **kw)
        async with AsyncSession(db.bind) as s:  # the other request commits first
            s.add(Client(id=cid, org_id=shop["org_id"], name="Racy Rae"))
            await s.commit()
    monkeypatch.setattr(clients_router, "_guard_duplicates", other_restore_wins)
    r = await client.post(f"/api/clients/recently-deleted/{cid}/restore", headers=tenant)
    assert r.status_code == 409, r.text
    assert "already restored" in r.text.lower()
