"""N1: the file guard finds product photos through the indexed parts.image_blob_id.

- The migration (n1m01) copies old /api/media/<id> and media:<id> photo links into image_blob_id,
  only for files of the same shop, and leaves image_data as it is.
- Merging products carries the photo's blob id with the photo.
- A photo still known only by its image_data link keeps loading (the fallback).
"""
import base64
import importlib.util
import pathlib
import uuid
from datetime import timedelta

from sqlalchemy import text

from backend.models import Part
from backend.services import media
from backend.services.dates import now_utc

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
_MIG = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "n1m01_media_lookup_indexes.py"
_spec = importlib.util.spec_from_file_location("n1m01", _MIG)
n1m01 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(n1m01)


async def _other_shop(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Admin", "email": f"n1-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _org(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()["org_id"]


async def _blob(db, org_id):
    b = await media.store(db, org_id, PNG, name="p.png")
    b.created_at = now_utc() - timedelta(days=2)
    await db.commit()
    return b.id


async def _part(client, h, name):
    r = await client.post("/api/inventory/parts", json={"name": name, "sku": f"N1-{uuid.uuid4().hex[:6]}"}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def test_backfill_copies_same_shop_links_only(client, tenant, db):
    org, other = await _org(client, tenant), await _org(client, await _other_shop(client))
    mine_url, mine_ref, foreign = await _blob(db, org), await _blob(db, org), await _blob(db, other)
    a, b, c, d = [await _part(client, tenant, n) for n in ("A", "B", "C", "D")]
    (await db.get(Part, a)).image_data = f"/api/media/{mine_url}"
    (await db.get(Part, b)).image_data = f"media:{mine_ref}"
    (await db.get(Part, c)).image_data = f"/api/media/{foreign}"     # another shop's file: never linked
    (await db.get(Part, d)).image_data = PNG                           # an inline photo: untouched
    await db.commit()

    await db.execute(text(n1m01.BACKFILL))
    await db.commit()
    db.expire_all()

    got = {p: (await db.get(Part, p)) for p in (a, b, c, d)}
    assert got[a].image_blob_id == mine_url and got[a].image_data == f"/api/media/{mine_url}"
    assert got[b].image_blob_id == mine_ref
    assert got[c].image_blob_id is None
    assert got[d].image_blob_id is None and got[d].image_data == PNG


async def test_photo_known_only_by_its_link_still_loads(client, tenant, db):
    org = await _org(client, tenant)
    bid = await _blob(db, org)
    pid = await _part(client, tenant, "Legacy")
    (await db.get(Part, pid)).image_data = f"/api/media/{bid}"
    await db.commit()
    r = await client.get(f"/api/media/{bid}", headers=tenant)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")


async def test_merging_products_keeps_the_photo_blob(client, tenant, db):
    org = await _org(client, tenant)
    bid = await _blob(db, org)
    target, source = await _part(client, tenant, "Target"), await _part(client, tenant, "Source")
    s = await db.get(Part, source)
    s.image_data, s.image_blob_id = f"/api/media/{bid}", bid
    await db.commit()
    r = await client.post("/api/inventory/parts/merge", json={"target_id": target, "source_ids": [source]}, headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.get(Part, target)).image_blob_id == bid
