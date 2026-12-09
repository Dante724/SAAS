"""F21 (architect M3): a file not tied to a job or customer used to open for the whole shop.

/api/media/{id} now works out what an unbound file is, kind by kind, and applies that kind's rule:

- a supplier's invoice on a purchase order: "View the purchase price" (it shows what we pay);
- a file on an inquiry's timeline: the inquiry's own right and scope (as the feed route);
- the shop logo and product images: shop-wide, as before;
- a fresh upload not attached yet (the uploader's preview before save): open, as before;
- anything else (an unknown kind, an old orphan): the owner only. Fail closed.
"""
import base64
import uuid
from datetime import timedelta

from sqlalchemy import select

from backend.models import Employee, Lead, MediaBlob, Organisation, Part, Role
from backend.services import media
from backend.services.auth import hash_password
from backend.services.dates import now_utc

PW = "pw-f21-staff-12345"
PDF = "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4 supplier invoice: unit cost 5.00").decode()
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, tenant, db, perms):
    me = await _me(client, tenant)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"f21-{uuid.uuid4().hex[:8]}@f21.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _old_blob(db, org_id, payload=PNG, name="file.png"):
    """A blob written two days ago (past the pending-upload window)."""
    b = await media.store(db, org_id, payload, name=name)
    b.created_at = now_utc() - timedelta(days=2)
    await db.commit()
    return b.id


async def _po_invoice(client, tenant):
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    pid = (await client.post("/api/inventory/parts", json={"name": "Belt", "sku": f"B-{uuid.uuid4().hex[:4]}"},
                             headers=tenant)).json()["id"]
    po_id = (await client.post("/api/inventory/po", headers=tenant, json={
        "supplier_id": sid, "location_id": loc,
        "lines": [{"part_id": pid, "qty_ordered": 1, "unit_cost": 5}]})).json()["po_id"]
    r = await client.post(f"/api/inventory/po/{po_id}/invoice", headers=tenant,
                          json={"supplier_invoice_total": 5, "invoice_file": PDF, "invoice_name": "inv.pdf"})
    assert r.status_code == 200, r.text
    return (await client.get(f"/api/inventory/po/{po_id}", headers=tenant)).json()["supplier_invoice_file"]["url"]


# ── purchase-order supplier invoices ─────────────────────────────────────────────────────────

async def test_technician_cannot_open_a_po_supplier_invoice(client, tenant, db):
    url = await _po_invoice(client, tenant)
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    r = await client.get(url, headers=tech)
    assert r.status_code == 403, r.status_code
    assert b"%PDF" not in r.content
    # managing inventory is not enough either: the file shows what the shop pays
    buyer = await _staff(client, tenant, db, {"can_manage_inventory": True})
    assert (await client.get(url, headers=buyer)).status_code == 403


async def test_purchase_price_viewers_and_the_owner_open_the_po_invoice(client, tenant, db):
    url = await _po_invoice(client, tenant)
    costs = await _staff(client, tenant, db, {"can_view_purchase_price": True})
    for h in (tenant, costs):
        r = await client.get(url, headers=h)
        assert r.status_code == 200 and r.content.startswith(b"%PDF")


# ── unknown kinds fail closed ────────────────────────────────────────────────────────────────

async def test_an_unknown_old_file_opens_for_the_owner_only(client, tenant, db):
    bid = await _old_blob(db, (await _me(client, tenant))["org_id"])
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    assert (await client.get(f"/api/media/{bid}", headers=tech)).status_code == 403
    assert (await client.get(f"/api/media/{bid}", headers=tenant)).status_code == 200


# ── kinds that stay open ─────────────────────────────────────────────────────────────────────

async def test_a_fresh_upload_still_opens_for_the_preview_before_save(client, tenant, db):
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    up = await client.post("/api/media", json={"data": PNG, "name": "intake.png"}, headers=tech)
    assert up.status_code == 201, up.text
    assert (await client.get(up.json()["url"], headers=tech)).status_code == 200


async def test_product_images_still_load_for_everyone(client, tenant, db):
    org_id = (await _me(client, tenant))["org_id"]
    pid = (await client.post("/api/inventory/parts", json={"name": "Pic", "sku": f"P-{uuid.uuid4().hex[:4]}"},
                             headers=tenant)).json()["id"]
    by_id = await _old_blob(db, org_id)
    by_url = await _old_blob(db, org_id)
    part = await db.get(Part, pid)
    part.image_blob_id = by_id
    pid2 = (await client.post("/api/inventory/parts", json={"name": "Pic2", "sku": f"Q-{uuid.uuid4().hex[:4]}"},
                              headers=tenant)).json()["id"]
    (await db.get(Part, pid2)).image_data = f"/api/media/{by_url}"
    await db.commit()
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    for bid in (by_id, by_url):
        r = await client.get(f"/api/media/{bid}", headers=tech)
        assert r.status_code == 200 and r.content.startswith(b"\x89PNG"), r.status_code


async def test_the_shop_logo_still_loads_for_everyone(client, tenant, db):
    org_id = (await _me(client, tenant))["org_id"]
    bid = await _old_blob(db, org_id, name="logo.png")
    (await db.get(Organisation, org_id)).logo_data = f"/api/media/{bid}"
    await db.commit()
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    r = await client.get(f"/api/media/{bid}", headers=tech)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    # the usual inline data-URL logo is untouched: settings still return it
    (await db.get(Organisation, org_id)).logo_data = PNG
    await db.commit()
    co = (await client.get("/api/staff/company", headers=tenant))
    if co.status_code == 200:
        assert co.json().get("logo_data") == PNG


# ── inquiry timeline files ───────────────────────────────────────────────────────────────────

async def test_an_inquiry_file_follows_the_inquiry_right(client, tenant, db):
    org_id = (await _me(client, tenant))["org_id"]
    lead = Lead(org_id=org_id, name="Walk-in", source="phone")
    db.add(lead)
    await db.commit()
    r = await client.post(f"/api/feed/lead/{lead.id}", headers=tenant, json={
        "item_type": "file", "media_data": PDF, "media_name": "quote.pdf"})
    assert r.status_code == 201, r.text
    url = r.json().get("media_url") or f"/api/media/{(await db.execute(select(MediaBlob.id).where(MediaBlob.org_id == org_id, MediaBlob.name == 'quote.pdf'))).scalar_one()}"
    no_leads = await _staff(client, tenant, db, {"can_view_stock": True, "can_view_leads": False})
    assert (await client.get(url, headers=no_leads)).status_code == 403
    leads = await _staff(client, tenant, db, {"can_view_leads": True})
    assert (await client.get(url, headers=leads)).status_code == 200
