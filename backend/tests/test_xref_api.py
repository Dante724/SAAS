"""Cross-references — card CRUD, search across the three surfaces, audit, permissions and the
org toggle. Uses the app test path (create_all), so the model/service must agree with it.
The uniqueness/race case is marked to run on Postgres where the real constraint bites."""
import os

import pytest
from sqlalchemy import select

from backend.models import AuditLog, Employee, Organisation, Part, PartCrossRef, Role
from backend.services.auth import hash_password

ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")


async def _mk_product(client, headers, name="Brake pad", **extra):
    r = await client.post("/api/catalog/products", json={"name": name, **extra}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _get(client, headers, pid):
    return (await client.get(f"/api/catalog/products/{pid}", headers=headers)).json()


# ── CRUD ─────────────────────────────────────────────────────────────────────────────────────
async def test_create_with_cross_refs_round_trips(client, tenant):
    pid = await _mk_product(client, tenant, cross_refs=["0123-ABC", "OEM.9"])
    got = (await _get(client, tenant, pid))["product"]
    assert got["cross_refs"] == ["0123-ABC", "OEM.9"]


async def test_partial_update_does_not_wipe_refs(client, tenant):
    pid = await _mk_product(client, tenant, cross_refs=["0123-ABC"])
    r = await client.put(f"/api/catalog/products/{pid}", json={"name": "Brake pad 2", "sell_price": 9}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _get(client, tenant, pid))["product"]["cross_refs"] == ["0123-ABC"]


async def test_explicit_empty_list_clears(client, tenant):
    pid = await _mk_product(client, tenant, cross_refs=["0123-ABC"])
    await client.put(f"/api/catalog/products/{pid}", json={"name": "Brake pad", "cross_refs": []}, headers=tenant)
    assert (await _get(client, tenant, pid))["product"]["cross_refs"] == []


async def test_dedicated_section_endpoint(client, tenant):
    pid = await _mk_product(client, tenant)
    r = await client.put(f"/api/catalog/products/{pid}/cross-refs",
                         json={"entries": ["0123-ABC", "OEM.9"]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert r.json()["cross_refs"] == ["0123-ABC", "OEM.9"]
    # saving the section doesn't touch other product fields
    assert (await _get(client, tenant, pid))["product"]["name"] == "Brake pad"


async def test_replace_is_a_minimal_diff(client, tenant, db):
    pid = await _mk_product(client, tenant, cross_refs=["AAA1", "BBB2"])
    row_b = (await db.execute(select(PartCrossRef).where(PartCrossRef.part_id == pid, PartCrossRef.norm == "bbb2"))).scalar_one()
    await client.put(f"/api/catalog/products/{pid}/cross-refs", json={"entries": ["BBB2", "CCC3"]}, headers=tenant)
    got = (await _get(client, tenant, pid))["product"]["cross_refs"]
    assert set(got) == {"BBB2", "CCC3"}
    # B's row is the same row (kept, not churned)
    kept = (await db.execute(select(PartCrossRef).where(PartCrossRef.part_id == pid, PartCrossRef.norm == "bbb2"))).scalar_one()
    assert kept.id == row_b.id


async def test_warnings_surface_but_product_saves(client, tenant):
    pid = await _mk_product(client, tenant)
    r = await client.put(f"/api/catalog/products/{pid}/cross-refs",
                         json={"entries": ["ok1", "ab", "ok2"]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert set(r.json()["cross_refs"]) == {"ok1", "ok2"}
    assert any("ab" in w for w in r.json()["warnings"])


async def test_over_cap_blocks(client, tenant):
    pid = await _mk_product(client, tenant)
    r = await client.put(f"/api/catalog/products/{pid}/cross-refs",
                         json={"entries": [f"REF-{i:04d}" for i in range(101)]}, headers=tenant)
    assert r.status_code == 422
    assert (await _get(client, tenant, pid))["product"]["cross_refs"] == []


async def test_per_variant_independence(client, tenant):
    pid = await _mk_product(client, tenant, cross_refs=["BASE-1"])
    v = await client.post(f"/api/catalog/products/{pid}/variants",
                          json={"variant_attrs": {"Size": "L"}}, headers=tenant)
    assert v.status_code in (200, 201), v.text
    vid = v.json()["id"]
    await client.put(f"/api/catalog/products/{vid}/cross-refs", json={"entries": ["VAR-9"]}, headers=tenant)
    got = await _get(client, tenant, pid)
    assert got["product"]["cross_refs"] == ["BASE-1"]
    assert [x for x in got["variants"] if x["id"] == vid][0]["cross_refs"] == ["VAR-9"]


@pytest.mark.skipif(not ON_PG, reason="the real unique constraint + IntegrityError only bite on Postgres")
async def test_double_submit_idempotent(client, tenant, db):
    pid = await _mk_product(client, tenant)
    for _ in range(2):
        r = await client.put(f"/api/catalog/products/{pid}/cross-refs", json={"entries": ["DUP-1"]}, headers=tenant)
        assert r.status_code == 200, r.text
    n = (await db.execute(select(PartCrossRef).where(PartCrossRef.part_id == pid))).scalars().all()
    assert len(n) == 1


# ── search ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("q", ["0123abc", "0123-abc", "0123 ABC", "0123.abc", "0123/abc"])
async def test_search_matches_normalized_three_surfaces(client, tenant, q):
    pid = await _mk_product(client, tenant, name="Zzz unique part", cross_refs=["0123-ABC"])
    inv = (await client.get(f"/api/inventory/parts?search={q}", headers=tenant)).json()
    assert any(p["id"] == pid for p in inv["items"])
    prods = (await client.get(f"/api/catalog/products?q={q}", headers=tenant)).json()
    assert any(p["id"] == pid for p in prods["items"])
    cat = (await client.get(f"/api/catalog/search?q={q}&type=product", headers=tenant)).json()
    assert any(it.get("ref_id") == pid for it in cat["items"])


async def test_no_partial_match(client, tenant):
    pid = await _mk_product(client, tenant, name="Zzz partial part", cross_refs=["0123-ABC"])
    cat = (await client.get("/api/catalog/search?q=0123&type=product", headers=tenant)).json()
    assert not any(it.get("ref_id") == pid for it in cat["items"]), "a prefix must not match on the cross-ref path"


async def test_leading_zero_is_significant(client, tenant):
    pid = await _mk_product(client, tenant, name="Zzz zero part", cross_refs=["0123-ABC"])
    cat = (await client.get("/api/catalog/search?q=123-ABC&type=product", headers=tenant)).json()
    assert not any(it.get("ref_id") == pid for it in cat["items"])


async def test_scan_path_ignores_cross_refs(client, tenant, db):
    # a cross-ref used as a scanned code must NOT resolve the product (stock integrity)
    pid = await _mk_product(client, tenant, name="Zzz scan part", cross_refs=["SCANREF9"])
    from backend.services import product_codes
    org = (await db.execute(select(Organisation))).scalars().first()
    hit = await product_codes.find_by_code(db, org.id, "SCANREF9")
    assert hit is None


async def test_match_hint_and_ranking(client, tenant):
    direct = await _mk_product(client, tenant, name="Direct sku part", sku="SHARED9")
    xref = await _mk_product(client, tenant, name="Xref only part", cross_refs=["SHARED9"])
    cat = (await client.get("/api/catalog/search?q=SHARED9&type=product", headers=tenant)).json()
    ids = [it["ref_id"] for it in cat["items"] if it["ref_id"] in (direct, xref)]
    assert ids.index(direct) < ids.index(xref), "a direct sku hit ranks above a cross-ref-only hit"
    xrow = [it for it in cat["items"] if it["ref_id"] == xref][0]
    assert xrow.get("matched_cross_ref") == "SHARED9"


async def test_tenant_isolation(client, tenant, db):
    pid = await _mk_product(client, tenant, name="Zzz tenant part", cross_refs=["ZZZ9"])
    # a second org must never see org A's cross-ref
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop B", "name": "Owner B", "email": "ownerb-xref@t.dev", "password": "pw-ownerb-12345"})
    assert r.status_code in (200, 201), r.text
    hb = {"Authorization": f"Bearer {r.json()['access_token']}"}
    cat = (await client.get("/api/catalog/search?q=ZZZ9&type=product", headers=hb)).json()
    assert not any(it.get("ref_id") == pid for it in cat["items"])


# ── audit ────────────────────────────────────────────────────────────────────────────────────
async def test_audit_row_written(client, tenant, db):
    pid = await _mk_product(client, tenant)
    await client.put(f"/api/catalog/products/{pid}/cross-refs", json={"entries": ["AUD-1"]}, headers=tenant)
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.action == "product.cross_refs.updated", AuditLog.entity_id == pid))).scalars().all()
    assert rows, "a cross-ref save must write an audit row"
    assert rows[-1].diff and "cross_refs" in rows[-1].diff


# ── permissions ──────────────────────────────────────────────────────────────────────────────
async def _scoped_user(db, perms, email):
    org = (await db.execute(select(Organisation))).scalars().first()
    admin = (await db.execute(select(Employee).where(Employee.org_id == org.id))).scalars().first()
    role = Role(org_id=org.id, name="Scoped", permissions=perms, perms_explicit=True)  # default-deny
    db.add(role)
    await db.flush()
    emp = Employee(org_id=org.id, location_id=admin.location_id, role_id=role.id, name="Scoped",
                   email=email, password_hash=hash_password("pw-scoped-123456"), active=True)
    db.add(emp)
    await db.commit()
    return email


async def test_viewer_cannot_write(client, tenant, db):
    pid = await _mk_product(client, tenant, cross_refs=["READ-1"])
    await _scoped_user(db, {}, "viewer-xref@t.dev")
    r = await client.post("/api/auth/token", data={"username": "viewer-xref@t.dev", "password": "pw-scoped-123456"})
    vh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.put(f"/api/catalog/products/{pid}/cross-refs",
                             json={"entries": ["HACK-9"]}, headers=vh)).status_code == 403


async def test_viewer_can_read_and_search(client, tenant, db):
    pid = await _mk_product(client, tenant, name="Zzz viewer part", cross_refs=["VIEW-9"])
    await _scoped_user(db, {}, "viewer2-xref@t.dev")
    r = await client.post("/api/auth/token", data={"username": "viewer2-xref@t.dev", "password": "pw-scoped-123456"})
    vh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    got = (await client.get(f"/api/catalog/products/{pid}", headers=vh)).json()["product"]
    assert got["cross_refs"] == ["VIEW-9"]
    cat = (await client.get("/api/catalog/search?q=VIEW-9&type=product", headers=vh)).json()
    assert any(it.get("ref_id") == pid for it in cat["items"])


# ── org toggle ───────────────────────────────────────────────────────────────────────────────
async def test_toggle_default_on_for_existing_org(client, tenant):
    s = (await client.get("/api/staff/inventory-settings", headers=tenant)).json()
    assert s["enable_cross_refs"] is True


async def test_toggle_off_hides_everything(client, tenant):
    pid = await _mk_product(client, tenant, name="Zzz off part", cross_refs=["OFF-9"])
    await client.put("/api/staff/inventory-settings", json={"enable_cross_refs": False}, headers=tenant)
    # GET omits the wording entirely
    got = (await _get(client, tenant, pid))["product"]
    assert "cross_refs" not in got
    # search no longer finds it via the cross-ref
    cat = (await client.get("/api/catalog/search?q=OFF-9&type=product", headers=tenant)).json()
    assert not any(it.get("ref_id") == pid for it in cat["items"])
