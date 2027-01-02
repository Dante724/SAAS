"""Security fix wave PR B (API keys): a key acts as its creator, checked at use; rotation is for
the creator or the owner only, never widens, and needs a fresh 2-step code (or the password for
someone without 2-step, owner call B2); only the owner makes a full-access key.

Probe (security review 2026-11-14, auth.md H1), rebuilt to assert the exploit is BLOCKED:
- a manager limited to some locations or their own records rotated the OWNER's key and got its
  shop-wide secret (with cost prices).
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from backend.models import ApiKey, AuditLog, Employee, Organisation, Role
from backend.services import crypto, mfa, ratelimit
from backend.services.apikeys import generate_key
from backend.services.dates import platform_today

PW = "pw-test-12345"


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    monkeypatch.setattr(ratelimit, "_redis", False)
    monkeypatch.setattr(ratelimit, "_aredis", False)
    monkeypatch.setattr(ratelimit, "_aredis_retry_at", 1e18)
    ratelimit._HITS.clear()
    yield
    ratelimit._HITS.clear()


async def _owner(client):
    email = f"own-{uuid.uuid4().hex[:8]}@keys.test"
    r = await client.post("/api/auth/register", json={
        "org_name": "Key Shop", "name": "Olive Owner", "email": email, "password": PW})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["employee_id"], r.json()["org_id"]


async def _role(client, h, permissions, **extra):
    r = await client.post("/api/settings/rbac/roles", headers=h, json={
        "name": f"R {uuid.uuid4().hex[:6]}", "permissions": permissions, **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _staff(client, h, role_id, name="Max Manager"):
    em = f"m-{uuid.uuid4().hex[:6]}@keys.test"
    r = await client.post("/api/staff/employees", headers=h, json={
        "name": name, "email": em, "password": PW, "role_id": role_id})
    assert r.status_code == 201, r.text
    t = await client.post("/api/auth/token", data={"username": em, "password": PW})
    assert t.status_code == 200, t.text
    return r.json()["id"], {"Authorization": f"Bearer {t.json()['access_token']}"}


async def _db_key(db, org_id, creator_id, scopes="read,write,costs:read"):
    full, prefix, h = generate_key()
    k = ApiKey(org_id=org_id, name="Owner's integration", prefix=prefix, key_hash=h, scopes=scopes,
               created_by_id=creator_id)
    db.add(k)
    await db.commit()
    return k.id, {"Authorization": f"Bearer {full}"}


async def _mfa_on(db, emp_id):
    secret = mfa.new_secret()
    e = await db.get(Employee, emp_id)
    e.mfa_enabled, e.mfa_secret = True, crypto.encrypt(secret)
    await db.commit()
    return secret


KEYMGR = {"can_manage_settings": True, "can_view_client_info": True}


# ── Probe H1: a scoped manager can't rotate the owner's key ─────────────────────────────────────
@pytest.mark.asyncio
async def test_non_creator_non_owner_cannot_rotate(client, db):
    oh, owner_id, org_id = await _owner(client)
    loc = (await client.get("/api/staff/locations", headers=oh)).json()["items"][0]["id"]
    rid = await _role(client, oh, KEYMGR, location_scope="selected", location_ids=[loc])
    _, mh = await _staff(client, oh, rid)
    kid, kh = await _db_key(db, org_id, owner_id)
    before = (await db.get(ApiKey, kid)).key_hash
    assert (await client.post("/api/api-keys", headers=mh, json={"name": "x", "scopes": ["read"]})).status_code == 403
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=mh, json={"password": PW})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "rotate_creator_or_owner"
    assert "Only the person who made this key, or the shop owner" in r.json()["detail"]["message"]
    db.expire_all()
    k = await db.get(ApiKey, kid)
    assert k.key_hash == before and k.rotated_by_id is None
    assert (await client.get("/api/v2", headers=kh)).status_code == 200      # the owner's key still works


@pytest.mark.asyncio
async def test_shop_wide_manager_cannot_rotate_the_owners_key_either(client, db):
    oh, owner_id, org_id = await _owner(client)
    rid = await _role(client, oh, {**KEYMGR, "can_view_purchase_price": True})
    _, mh = await _staff(client, oh, rid)
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=mh, json={"password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "rotate_creator_or_owner"


@pytest.mark.asyncio
async def test_revoke_needs_creator_owner_or_an_unlimited_key_manager(client, db):
    oh, owner_id, org_id = await _owner(client)
    loc = (await client.get("/api/staff/locations", headers=oh)).json()["items"][0]["id"]
    rid = await _role(client, oh, KEYMGR, location_scope="selected", location_ids=[loc])
    _, mh = await _staff(client, oh, rid)
    kid, kh = await _db_key(db, org_id, owner_id)
    assert (await client.delete(f"/api/api-keys/{kid}", headers=mh)).status_code == 403
    assert (await client.get("/api/v2", headers=kh)).status_code == 200
    wide = await _role(client, oh, KEYMGR)
    _, wh = await _staff(client, oh, wide)
    assert (await client.delete(f"/api/api-keys/{kid}", headers=wh)).status_code == 200   # incident response stays quick


# ── Rotation: fresh 2-step (or password without 2-step), never widens, records who ───────────────
@pytest.mark.asyncio
async def test_rotation_without_fresh_2fa_refused(client, db):
    oh, owner_id, org_id = await _owner(client)
    secret = await _mfa_on(db, owner_id)
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up_required", r.text
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"mfa_code": "000000"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_code_wrong", r.text
    db.expire_all()
    assert (await db.get(Employee, owner_id)).mfa_fail_count == 1         # counts toward the 2-step lock
    # A password is not enough for someone who has 2-step on.
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up_required"
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"mfa_code": mfa.totp(secret)})
    assert r.status_code == 200, r.text
    db.expire_all()
    k = await db.get(ApiKey, kid)
    assert k.rotated_by_id == owner_id and k.created_by_id == owner_id
    assert (await db.get(Employee, owner_id)).mfa_fail_count == 0
    # The code just used stamps this session: another rotation within 10 minutes needs no code.
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={})
    assert r.status_code == 200, r.text
    # ... but not after 11 minutes.
    from backend.models import AuthSession
    for s in (await db.execute(select(AuthSession).where(AuthSession.employee_id == owner_id))).scalars():
        s.mfa_verified_at = datetime.utcnow() - timedelta(minutes=11)
    await db.commit()
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up_required"


@pytest.mark.asyncio
async def test_step_up_endpoint_stamps_the_session(client, db):
    oh, owner_id, org_id = await _owner(client)
    secret = await _mfa_on(db, owner_id)
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post("/api/auth/step-up", headers=oh, json={"code": mfa.totp(secret)})
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={})).status_code == 200


@pytest.mark.asyncio
async def test_rotation_without_2fa_takes_the_password(client, db):
    """Owner call B2: during the beta, someone without 2-step confirms with their password."""
    oh, owner_id, org_id = await _owner(client)
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "password_required"
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"password": "wrong"})
    assert r.status_code == 403 and "tries left" in r.json()["detail"]["message"]
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"password": PW})
    assert r.status_code == 200, r.text
    row = (await db.execute(select(AuditLog).where(AuditLog.action == "apikey.rotate",
                                                   AuditLog.entity_id == kid))).scalars().first()
    assert row is not None and row.actor_id == owner_id
    assert (row.diff or {}).get("confirmed_with") == "password"


@pytest.mark.asyncio
async def test_require_2_step_shop_needs_2fa_not_password(client, db):
    oh, owner_id, org_id = await _owner(client)
    secret = await _mfa_on(db, owner_id)
    org = await db.get(Organisation, org_id)
    org.require_mfa = True
    await db.commit()
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=oh, json={"password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up_required"
    assert (await client.post(f"/api/api-keys/{kid}/rotate", headers=oh,
                              json={"mfa_code": mfa.totp(secret)})).status_code == 200


@pytest.mark.asyncio
async def test_rotation_never_escalates(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, {**KEYMGR, "can_create_clients": True})
    mid, mh = await _staff(client, oh, rid)
    r = await client.post("/api/api-keys", headers=mh, json={"name": "crm", "scopes": ["contacts:write"]})
    assert r.status_code == 201, r.text
    kid = r.json()["id"]
    # wider than stored
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=mh,
                          json={"password": PW, "scopes": ["contacts:write", "orders:write"]})
    assert r.status_code == 403, r.text
    # the creator lost can_create_clients: rotating contacts:write as is would mint what they can't
    role = await db.get(Role, rid)
    role.permissions = {**role.permissions, "can_create_clients": False}
    await db.commit()
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=mh, json={"password": PW})
    assert r.status_code == 403, r.text
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers=mh, json={"password": PW, "scopes": ["contacts:read"]})
    assert r.status_code == 200, r.text
    db.expire_all()
    k = await db.get(ApiKey, kid)
    assert k.scopes == "contacts:read" and k.created_by_id == mid and k.rotated_by_id == mid


# ── Minting ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_full_access_by_non_owner_refused(client, db):
    oh, owner_id, _ = await _owner(client)
    rid = await _role(client, oh, KEYMGR)
    _, mh = await _staff(client, oh, rid)
    r = await client.post("/api/api-keys", headers=mh, json={"name": "all", "scopes": ["read", "write"], "password": PW})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "owner_only_full_access", r.text
    assert "Only the shop owner can make a key that can do everything" in r.json()["detail"]["message"]
    # The owner: needs the code (2-step on) ...
    secret = await _mfa_on(db, owner_id)
    r = await client.post("/api/api-keys", headers=oh, json={"name": "all", "scopes": ["read", "write"]})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_step_up_required"
    r = await client.post("/api/api-keys", headers=oh, json={"name": "all", "scopes": ["read", "write"],
                                                             "mfa_code": mfa.totp(secret)})
    assert r.status_code == 201, r.text
    # Read-only and per-thing keys need no code (unchanged).
    _, mh2 = await _staff(client, oh, rid)
    assert (await client.post("/api/api-keys", headers=mh2, json={"name": "ro", "scopes": ["read"]})).status_code == 201


@pytest.mark.asyncio
async def test_full_access_owner_without_2fa_confirms_with_password(client, db):
    oh, _, _ = await _owner(client)
    r = await client.post("/api/api-keys", headers=oh, json={"name": "all", "scopes": ["read", "write"]})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "password_required"
    r = await client.post("/api/api-keys", headers=oh, json={"name": "all", "scopes": ["read", "write"], "password": PW})
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_mint_refuses_scopes_the_role_lacks(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, KEYMGR)          # no can_create_clients
    _, mh = await _staff(client, oh, rid)
    r = await client.post("/api/api-keys", headers=mh, json={"name": "crm", "scopes": ["contacts:write"]})
    assert r.status_code == 403, r.text
    assert "contacts:write" in r.json()["detail"]["message"] or "Create customers" in r.json()["detail"]["message"]


# ── At use: the key can do what its creator can do now ──────────────────────────────────────────
@pytest.mark.asyncio
async def test_creator_downgraded_key_loses_rights(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, {**KEYMGR, "can_create_clients": True})
    _, mh = await _staff(client, oh, rid, name="Max Manager")
    key = (await client.post("/api/api-keys", headers=mh, json={"name": "crm", "scopes": ["contacts:write"]})).json()["key"]
    kh = {"Authorization": f"Bearer {key}"}
    assert (await client.post("/api/v2/contacts", headers=kh, json={"name": "Dana"})).status_code == 201
    role = await db.get(Role, rid)
    role.permissions = {**role.permissions, "can_create_clients": False}
    await db.commit()
    r = await client.post("/api/v2/contacts", headers=kh, json={"name": "Dana 2"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "creator_role_denies"
    assert "Max Manager" in r.json()["detail"]["message"]
    assert (await client.get("/api/v2/contacts", headers=kh)).status_code == 200
    idx = (await client.get("/api/v2", headers=kh)).json()["data"]
    assert "contacts:write" in idx["denied_by_role"] and idx["acts_as"]["name"] == "Max Manager"


@pytest.mark.asyncio
async def test_m3_settings_manager_key_cannot_exceed_role(client, db):
    """M3: a role that may manage settings but not see customers made a read,write key and
    read every customer through it. The owner made the key here (legacy), the manager is the
    creator on record: the role caps it."""
    oh, _, org_id = await _owner(client)
    rid = await _role(client, oh, {"can_manage_settings": True})
    mid, _ = await _staff(client, oh, rid)
    _, kh = await _db_key(db, org_id, mid, scopes="read,write")
    r = await client.get("/api/v1/contacts", headers=kh)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "creator_role_denies"
    assert (await client.get("/api/v2/tags", headers=kh)).status_code == 200   # what the role allows still works


@pytest.mark.asyncio
async def test_creator_deactivated_key_401(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, KEYMGR)
    mid, mh = await _staff(client, oh, rid)
    key = (await client.post("/api/api-keys", headers=mh, json={"name": "ro", "scopes": ["read"]})).json()["key"]
    kh = {"Authorization": f"Bearer {key}"}
    assert (await client.get("/api/v2/contacts", headers=kh)).status_code == 200
    assert (await client.delete(f"/api/staff/employees/{mid}", headers=oh)).status_code == 200
    r = await client.get("/api/v2/contacts", headers=kh)
    assert r.status_code == 401 and "no longer has access" in r.json()["detail"]
    items = (await client.get("/api/api-keys", headers=oh)).json()["items"]
    assert items[0]["creator_status"] == "inactive" and items[0]["creator_inactive"] is True
    rows = (await db.execute(select(AuditLog).where(AuditLog.action == "apikey.creator_lost_access"))).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_creator_outside_access_dates_refused(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, KEYMGR)
    mid, mh = await _staff(client, oh, rid)
    key = (await client.post("/api/api-keys", headers=mh, json={"name": "ro", "scopes": ["read"]})).json()["key"]
    kh = {"Authorization": f"Bearer {key}"}
    e = await db.get(Employee, mid)
    e.access_end = platform_today() - timedelta(days=1)
    await db.commit()
    assert (await client.get("/api/v1/contacts", headers=kh)).status_code == 401
    items = (await client.get("/api/api-keys", headers=oh)).json()["items"]
    assert items[0]["creator_status"] == "outside_dates"
    e.access_end, e.access_start = None, platform_today() + timedelta(days=1)
    await db.commit()
    assert (await client.get("/api/v1/contacts", headers=kh)).status_code == 401
    e.access_start = None
    await db.commit()
    assert (await client.get("/api/v1/contacts", headers=kh)).status_code == 200


@pytest.mark.asyncio
async def test_location_scope_applies_to_key_requests(client, db):
    oh, _, _ = await _owner(client)
    rid = await _role(client, oh, KEYMGR)
    _, mh = await _staff(client, oh, rid)
    key = (await client.post("/api/api-keys", headers=mh, json={"name": "ro", "scopes": ["read"]})).json()["key"]
    kh = {"Authorization": f"Bearer {key}"}
    loc = (await client.get("/api/staff/locations", headers=oh)).json()["items"][0]["id"]
    role = await db.get(Role, rid)
    role.location_scope, role.location_ids = "selected", f'["{loc}"]'
    await db.commit()
    assert (await client.get("/api/v1/contacts", headers=kh)).status_code == 401
    assert (await client.get("/api/v2/contacts", headers=kh)).status_code == 401
    items = (await client.get("/api/api-keys", headers=oh)).json()["items"]
    assert items[0]["creator_status"] == "no_key_rights"
    role.location_scope = "all"
    await db.commit()
    assert (await client.get("/api/v2/contacts", headers=kh)).status_code == 200


@pytest.mark.asyncio
async def test_api_write_logged_with_key_id(client, db):
    """The activity row names the key (PR L keeps actor_id empty for a key: db/actors.py would
    otherwise stamp the creator as the person who gave a discount they never gave)."""
    oh, owner_id, org_id = await _owner(client)
    kid, kh = await _db_key(db, org_id, owner_id, scopes="contacts:write")
    r = await client.post("/api/v2/contacts", headers=kh, json={"name": "Logged"})
    assert r.status_code == 201, r.text
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org_id, AuditLog.api_key_id == kid))).scalars().all()
    assert rows and all(r.actor_type == "api_key" for r in rows)


@pytest.mark.asyncio
async def test_list_says_who_the_key_acts_as(client, db):
    oh, owner_id, org_id = await _owner(client)
    await _db_key(db, org_id, owner_id, scopes="read")
    item = (await client.get("/api/api-keys", headers=oh)).json()["items"][0]
    assert item["created_by_name"] == "Olive Owner" and item["creator_status"] == "active"
    assert "rotated_by_name" in item


# ── The route-permission table covers every key route ──────────────────────────────────────────
def test_route_perm_table_is_complete():
    from backend.services.apikeys import route_perm_for
    from backend.tests.test_route_permission_gate import _walk
    from main import app

    def specs(dependant):
        for d in dependant.dependencies:
            if getattr(d.call, "_key_scope", None) is not None:
                yield d.call._key_scope
            yield from specs(d)

    seen = 0
    for route in _walk(app.routes):
        if "/api/v1" not in route.path and "/api/v2" not in route.path:
            continue
        found = list(specs(route.dependant))
        if route.path.endswith(("/openapi.json", "/docs")):
            continue
        assert found, f"{route.path} {route.methods}: no API key dependency"
        for spec in found:
            seen += 1
            try:
                route_perm_for(*spec)
            except KeyError:
                pytest.fail(f"{route.path} {route.methods}: no permission mapped for {spec}")
    assert seen >= 60, seen


def test_builtin_roles_and_owner_lose_nothing():
    """The cap is a no-op for keys made by the owner or a built-in role that can hold keys
    (Full access, Manager): every mapped permission is granted by those templates."""
    from types import SimpleNamespace

    from backend.services.apikeys import ROUTE_PERMS
    from backend.services.permissions import TEMPLATES, new_role_permissions, role_allows
    needed = {p for p in ROUTE_PERMS.values() if p}
    for name in ("Full access", "Manager"):
        role = SimpleNamespace(permissions=new_role_permissions(name), perms_explicit=True,
                               location_scope="all", order_scope="all", contact_scope="all",
                               warehouse_scope="all", account_ids=None, hidden_status_keys=None)
        denied = sorted(p for p in needed if not role_allows(role, p))
        assert denied == [], (name, denied)
    assert "Partner" in TEMPLATES and "Specialist" in TEMPLATES   # can't hold keys at all (no can_manage_settings)


# ── The pre-merge report (read-only) ─────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_apikey_role_report_counts_affected_keys(client, db):
    from backend.scripts.apikey_role_report import build, render
    oh, owner_id, org_id = await _owner(client)
    await _db_key(db, org_id, owner_id, scopes="read,write")                       # a: owner
    wide = await _role(client, oh, {**KEYMGR, "can_create_clients": True})
    wid, _ = await _staff(client, oh, wide)
    await _db_key(db, org_id, wid, scopes="contacts:write")                        # b: role allows it
    narrow = await _role(client, oh, {"can_manage_settings": True})
    nid, _ = await _staff(client, oh, narrow)
    await _db_key(db, org_id, nid, scopes="read,write")                            # c: role denies customers etc.
    gone = await _role(client, oh, KEYMGR)
    gid, _ = await _staff(client, oh, gone)
    e = await db.get(Employee, gid)
    e.access_end = platform_today() - timedelta(days=2)
    await db.commit()
    await _db_key(db, org_id, gid, scopes="read")                                  # d: outside dates
    rep = await build(db)
    shop = next(s for s in rep["shops"] if s["affected"] and s["by_class"]["a"] == 1)
    assert shop["by_class"] == {"a": 1, "b": 1, "c": 1, "d": 1, "e": 0}, shop
    assert shop["flags"]["f"] == 1
    c = next(a for a in shop["affected"] if a["cls"] == "c")
    assert any(d.startswith("contacts:read") for d in c["denied"])
    assert "AFFECTED (c + d)" in render(rep)


@pytest.mark.asyncio
async def test_pr_e_step_up_token_confirms_a_rotation(client, db):
    """One "confirm it's you" for the whole app: PR E's step-up token (X-Step-Up) also confirms
    a key rotation, so an API client can step up once and then rotate."""
    oh, owner_id, org_id = await _owner(client)
    kid, _ = await _db_key(db, org_id, owner_id)
    r = await client.post("/api/auth/step-up", headers=oh, json={"password": PW})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/api-keys/{kid}/rotate", headers={**oh, "X-Step-Up": r.json()["step_up_token"]}, json={})
    assert r.status_code == 200, r.text
    row = (await db.execute(select(AuditLog).where(AuditLog.action == "apikey.rotate",
                                                   AuditLog.entity_id == kid))).scalars().first()
    assert (row.diff or {}).get("confirmed_with") == "step_up"
