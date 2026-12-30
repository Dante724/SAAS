"""Employee photos, like Orderry's personal avatar (owner, 22 Dec 2026).

Each person sets or removes their own photo from their profile. Everyone in the same shop sees it
in the person circles (one list call, small square thumbnails); another shop never does. A photo
is cropped square, shrunk and stripped of camera data before it is kept. Each change is logged.
"""
import base64
import io
import uuid

from PIL import Image
from sqlalchemy import select

from backend.models import AuditLog, Employee, MediaBlob

PW = "pw-photo-staff-12345"


def _png(w=400, h=300, colour=(30, 90, 200)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _teammate(client, tenant, db):
    """A second person in the same shop, signed in (no special rights)."""
    from backend.models import Role
    from backend.services.auth import hash_password
    me = await _me(client, tenant)
    role = Role(org_id=me["org_id"], name=f"Tech-{uuid.uuid4().hex[:6]}", permissions={}, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"photo-{uuid.uuid4().hex[:8]}@photo.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Priya Tech",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_a_person_sets_their_own_photo_and_teammates_see_it(client, tenant, db):
    tech = await _teammate(client, tenant, db)
    tech_id = (await _me(client, tech))["id"]
    assert (await _me(client, tech))["has_photo"] is False

    r = await client.put("/api/auth/me/photo", json={"data": _png()}, headers=tech)
    assert r.status_code == 200, r.text
    assert (await _me(client, tech))["has_photo"] is True

    photos = (await client.get("/api/staff/photos", headers=tenant)).json()
    thumb = photos[tech_id]
    assert thumb.startswith("data:image/jpeg;base64,")
    img = Image.open(io.BytesIO(base64.b64decode(thumb.split(",", 1)[1])))
    assert img.size == (256, 256)                # cropped square, shrunk


async def test_only_pictures_are_accepted(client, tenant):
    pdf = "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4 not a face").decode()
    r = await client.put("/api/auth/me/photo", json={"data": pdf}, headers=tenant)
    assert r.status_code == 415
    garbage = "data:image/png;base64," + base64.b64encode(b"not really a png").decode()
    assert (await client.put("/api/auth/me/photo", json={"data": garbage}, headers=tenant)).status_code == 415


async def test_removing_the_photo_takes_it_out_and_erases_the_file(client, tenant, db):
    me_id = (await _me(client, tenant))["id"]
    assert (await client.put("/api/auth/me/photo", json={"data": _png()}, headers=tenant)).status_code == 200
    blob_id = (await db.execute(select(Employee.avatar_blob_id).where(Employee.id == me_id))).scalar_one()
    assert blob_id

    # replacing it erases the old file too
    assert (await client.put("/api/auth/me/photo", json={"data": _png(colour=(200, 50, 50))}, headers=tenant)).status_code == 200
    db.expire_all()
    old = (await db.execute(select(MediaBlob).where(MediaBlob.id == blob_id))).scalar_one()
    assert old.size_bytes == 0 and old.inline_data is None and old.storage_key is None

    r = await client.delete("/api/auth/me/photo", headers=tenant)
    assert r.status_code == 204, r.text
    assert me_id not in (await client.get("/api/staff/photos", headers=tenant)).json()
    assert (await _me(client, tenant))["has_photo"] is False


async def test_another_shop_never_sees_the_photo(client, tenant):
    me_id = (await _me(client, tenant))["id"]
    await client.put("/api/auth/me/photo", json={"data": _png()}, headers=tenant)
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert me_id not in (await client.get("/api/staff/photos", headers=other)).json()


async def test_the_change_is_in_the_activity_log(client, tenant, db):
    me_id = (await _me(client, tenant))["id"]
    await client.put("/api/auth/me/photo", json={"data": _png()}, headers=tenant)
    await client.delete("/api/auth/me/photo", headers=tenant)
    actions = (await db.execute(select(AuditLog.action).where(
        AuditLog.entity_type == "employee", AuditLog.entity_id == me_id))).scalars().all()
    assert "employee.photo_set" in actions and "employee.photo_removed" in actions


async def test_a_teammate_can_open_the_stored_photo_file(client, tenant, db):
    """The file behind a photo is shop-wide like the logo, not an owner-only orphan."""
    tech = await _teammate(client, tenant, db)
    tech_id = (await _me(client, tech))["id"]
    await client.put("/api/auth/me/photo", json={"data": _png()}, headers=tech)
    blob_id = (await db.execute(select(Employee.avatar_blob_id).where(Employee.id == tech_id))).scalar_one()
    from datetime import timedelta

    from backend.services.dates import now_utc
    blob = (await db.execute(select(MediaBlob).where(MediaBlob.id == blob_id))).scalar_one()
    blob.created_at = now_utc() - timedelta(days=3)     # past the pending-upload window
    await db.commit()
    other_tech = await _teammate(client, tenant, db)
    assert (await client.get(f"/api/media/{blob_id}", headers=other_tech)).status_code == 200
