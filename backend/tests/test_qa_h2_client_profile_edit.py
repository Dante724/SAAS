"""QA fix H2: a customer's name, phone, email, loyalty tier, discount card and notes can be edited.

The drawer showed them read-only. It now PATCHes them, so the PATCH must keep the shop's rules:
the "no duplicate phone / email" switches, a name that can't be blanked, the edit permission,
and one shop never touching another's customer.
"""
import uuid

import pytest

PW = "pw-test-12345"


async def _register(client, org="Other Co"):
    r = await client.post("/api/auth/register", json={
        "org_name": org, "name": "Admin", "email": f"h2-{uuid.uuid4().hex[:8]}@test.dev", "password": PW})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _as_role(client, h, **role):
    rid = await client.post("/api/settings/rbac/roles", json={"name": f"R-{uuid.uuid4().hex[:4]}", **role},
                            headers=h)
    assert rid.status_code == 201, rid.text
    email = f"tm-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Tm", "email": email, "password": PW, "role_id": rid.json()["id"]}, headers=h)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": PW})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _customer(client, h, **kw):
    r = await client.post("/api/clients", json={"name": "Ana Diaz", **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


PROFILE = {"name": "Ana María Díaz", "phone": "+1 647 555 0101", "email": "ana@shop.test",
           "loyalty_tier": "gold", "discount_card": "CARD-42", "notes": "Prefers texts"}


@pytest.mark.asyncio
async def test_profile_fields_are_saved_by_patch(client, tenant):
    cid = await _customer(client, tenant, phone="555-0100", tax_id="GB1")
    r = await client.patch(f"/api/clients/{cid}", json=PROFILE, headers=tenant)
    assert r.status_code == 200, r.text
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert {k: got[k] for k in PROFILE} == PROFILE
    assert got["tax_id"] == "GB1"                      # untouched


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["", "   ", None])
async def test_name_cannot_be_blanked(client, tenant, name):
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"name": name}, headers=tenant)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "Name is required"      # a sentence, as the drawer shows it
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["name"] == "Ana Diaz"


@pytest.mark.asyncio
async def test_name_is_trimmed(client, tenant):
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"name": "  Ana D  "}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["name"] == "Ana D"


@pytest.mark.asyncio
async def test_patch_keeps_no_duplicate_phone_and_email_rules(client, tenant):
    await client.put("/api/staff/company", json={"prohibit_dup_phone": True, "prohibit_dup_email": True,
                                                 "country": "CA"}, headers=tenant)
    await _customer(client, tenant, phone="(647) 555-0199", email="taken@shop.test")
    cid = (await client.post("/api/clients", json={"name": "Ben"}, headers=tenant)).json()["id"]
    r = await client.patch(f"/api/clients/{cid}", json={"phone": "+1 647 555 0199"}, headers=tenant)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["message"] == "Ana Diaz already has this number."
    r = await client.patch(f"/api/clients/{cid}", json={"email": " TAKEN@shop.test"}, headers=tenant)
    assert r.status_code == 409, r.text
    got = (await client.get(f"/api/clients/{cid}", headers=tenant)).json()
    assert got["phone"] is None and got["email"] is None
    # a contact re-saving its own number is fine
    ana = (await client.get("/api/clients", params={"search": "Ana"}, headers=tenant)).json()["items"][0]
    r = await client.patch(f"/api/clients/{ana['id']}", json={"phone": ana["phone"], "notes": "x"},
                           headers=tenant)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_duplicate_rule_is_per_shop(client, tenant):
    """Another shop's customer with the same number doesn't block this shop's edit."""
    other = await _register(client)
    await client.put("/api/staff/company", json={"prohibit_dup_phone": True}, headers=tenant)
    await _customer(client, other, phone="555-0177")
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"phone": "555-0177"}, headers=tenant)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_other_shop_cannot_edit_profile(client, tenant):
    cid = await _customer(client, tenant)
    other = await _register(client)
    r = await client.patch(f"/api/clients/{cid}", json={"name": "Hijacked"}, headers=other)
    assert r.status_code == 404, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["name"] == "Ana Diaz"


@pytest.mark.asyncio
async def test_edit_needs_the_client_edit_permission(client, tenant):
    cid = await _customer(client, tenant)
    viewer = await _as_role(client, tenant, permissions={"can_create_clients": False})
    r = await client.patch(f"/api/clients/{cid}", json={"name": "Nope"}, headers=viewer)
    assert r.status_code == 403, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["name"] == "Ana Diaz"


# ── review fixes ────────────────────────────────────────────────────────────────────────────
TIER_MSG = "Choose a loyalty tier: Standard, Silver, Gold or VIP."


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", [None, "", "platinum"])
async def test_patch_refuses_a_missing_or_unknown_tier(client, tenant, tier):
    cid = await _customer(client, tenant, loyalty_tier="silver")
    r = await client.patch(f"/api/clients/{cid}", json={"loyalty_tier": tier}, headers=tenant)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == TIER_MSG
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["loyalty_tier"] == "silver"


@pytest.mark.asyncio
async def test_tier_is_read_without_case(client, tenant):
    cid = await _customer(client, tenant)
    r = await client.patch(f"/api/clients/{cid}", json={"loyalty_tier": " VIP "}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["loyalty_tier"] == "vip"


@pytest.mark.asyncio
async def test_create_and_put_refuse_an_unknown_tier(client, tenant):
    r = await client.post("/api/clients", json={"name": "Zed", "loyalty_tier": "platinum"}, headers=tenant)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == TIER_MSG
    cid = await _customer(client, tenant, loyalty_tier="gold")
    r = await client.put(f"/api/clients/{cid}", json={"name": "Ana Diaz", "loyalty_tier": "diamond"}, headers=tenant)
    assert r.status_code == 422, r.text
    assert (await client.get(f"/api/clients/{cid}", headers=tenant)).json()["loyalty_tier"] == "gold"
    r = await client.post("/api/clients", json={"name": "Yan", "loyalty_tier": "Gold"}, headers=tenant)
    assert r.status_code == 201, r.text
    assert (await client.get(f"/api/clients/{r.json()['id']}", headers=tenant)).json()["loyalty_tier"] == "gold"


@pytest.mark.asyncio
async def test_profile_edit_is_in_the_activity_log(client, tenant, db):
    from sqlalchemy import select

    from backend.models import AuditLog
    cid = await _customer(client, tenant, phone="+15550111", email="old@shop.test")
    r = await client.patch(f"/api/clients/{cid}", json={
        "name": "Ana D", "phone": "+15559876", "email": "new@shop.test", "loyalty_tier": "gold"}, headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.entity_id == cid, AuditLog.action == "client.updated"))).scalars().all()
    assert len(rows) == 1
    before, after = rows[0].before, rows[0].after
    assert before["name"] == "Ana Diaz" and after["name"] == "Ana D"
    assert before["loyalty_tier"] == "standard" and after["loyalty_tier"] == "gold"
    assert {"phone", "email"} <= set(before) and {"phone", "email"} <= set(after)   # masked, but recorded
