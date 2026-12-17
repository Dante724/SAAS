"""QA 2026-12-13, batch 4: settings, team and permissions.

Bug 16  Settings › Finance invoice defaults read back from GET /staff/company.
Bug 17  A shop with no job type gets a default one, so a job-form field can be added.
Bug 20  An invite says whether it was emailed; if not, the inviter gets the link to pass on.
P1      A permission refusal names the right in plain words, never its code.
"""
import uuid

import pytest


async def _staff(client, h, perms):
    rid = (await client.post("/api/settings/rbac/roles", json={"name": f"R-{uuid.uuid4().hex[:4]}",
                                                               "permissions": perms}, headers=h)).json()["id"]
    email = f"tm-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={"name": "Tm", "email": email, "password": "pw-test-12345",
                                                        "role_id": rid}, headers=h)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


@pytest.mark.asyncio
async def test_bug16_company_returns_invoice_defaults_after_save(client, tenant):
    r = await client.put("/api/staff/company", json={"auto_draft_invoice_on_close": True,
                                                    "default_invoice_display": "simplified"}, headers=tenant)
    assert r.status_code == 200, r.text
    c = (await client.get("/api/staff/company", headers=tenant)).json()
    assert c["auto_draft_invoice_on_close"] is True
    assert c["default_invoice_display"] == "simplified"


@pytest.mark.asyncio
async def test_bug17_new_shop_has_a_default_job_type_to_add_fields_to(client, tenant):
    items = (await client.get("/api/forms/types", headers=tenant)).json()["items"]
    assert len(items) == 1 and items[0]["is_default"], items
    r = await client.post(f"/api/forms/types/{items[0]['id']}/fields",
                          json={"field_label": "Screen protector", "field_type": "text"}, headers=tenant)
    assert r.status_code == 201, r.text
    # Seeded once: reading again doesn't add another.
    again = (await client.get("/api/forms/types", headers=tenant)).json()["items"]
    assert [t["id"] for t in again] == [items[0]["id"]]


@pytest.mark.asyncio
async def test_bug17_a_shop_that_deleted_its_types_is_not_reseeded(client, tenant):
    seeded = (await client.get("/api/forms/types", headers=tenant)).json()["items"]
    assert len(seeded) == 1
    assert (await client.delete(f"/api/forms/types/{seeded[0]['id']}", headers=tenant)).status_code == 200
    assert (await client.get("/api/forms/types", headers=tenant)).json()["items"] == []


async def _role(client, h):
    from backend.tests.invite_role import any_role
    return await any_role(client, h)


@pytest.mark.asyncio
async def test_bug20_invite_not_emailed_returns_link_to_copy(client, tenant, monkeypatch):
    import backend.services.notifications as n

    async def failed(*a, **k):
        return {"status": "failed", "error": "No email provider is configured"}
    monkeypatch.setattr(n, "send_direct_email", failed)
    r = await client.post("/api/staff/invites", json={"email": f"x-{uuid.uuid4().hex[:6]}@t.dev", "name": "X",
                                                      "role_id": await _role(client, tenant)}, headers=tenant)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["emailed"] is False
    assert "/accept-invite?token=" in body["invite_url"]
    assert body["reason"] == "no_provider"


@pytest.mark.asyncio
async def test_bug20_invite_send_failed_with_a_provider_says_so(client, tenant, monkeypatch):
    """PR 316 review: with an email service set up but the send failing, the inviter must not be
    told no email service is set up."""
    import backend.services.notifications as n

    async def failed(*a, **k):
        return {"status": "failed", "error": "SMTP 550 mailbox unavailable"}
    monkeypatch.setattr(n, "send_direct_email", failed)
    monkeypatch.setattr(n, "email_provider_configured", lambda: True)
    r = await client.post("/api/staff/invites", json={"email": f"z-{uuid.uuid4().hex[:6]}@t.dev", "name": "Z",
                                                      "role_id": await _role(client, tenant)}, headers=tenant)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["emailed"] is False
    assert body["reason"] == "send_failed"
    assert "/accept-invite?token=" in body["invite_url"]


@pytest.mark.asyncio
async def test_bug20_invite_emailed_says_so_and_keeps_the_link_private(client, tenant, monkeypatch):
    import backend.services.notifications as n

    async def sent(*a, **k):
        return {"status": "sent", "error": None}
    monkeypatch.setattr(n, "send_direct_email", sent)
    r = await client.post("/api/staff/invites", json={"email": f"y-{uuid.uuid4().hex[:6]}@t.dev", "name": "Y",
                                                      "role_id": await _role(client, tenant)}, headers=tenant)
    assert r.status_code == 201, r.text
    assert r.json()["emailed"] is True
    assert "invite_url" not in r.json()


@pytest.mark.asyncio
async def test_p1_permission_refusal_uses_plain_words(client, tenant):
    tech = await _staff(client, tenant, {"can_manage_settings": False})
    r = await client.put("/api/staff/company", json={"name": "Nope"}, headers=tech)
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert "can_" not in detail
    assert "Manage company settings" in detail
    assert r.headers.get("x-missing-permission") == "can_manage_settings"


@pytest.mark.asyncio
async def test_bug17_parallel_first_loads_seed_one_default_type(client, tenant, db):
    """Several screens read job types at once on a new shop's first load: one default, not two."""
    import asyncio

    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.models import WorkOrderType
    from backend.routers.forms import ensure_default_type
    TestSession = async_sessionmaker(db.bind, expire_on_commit=False)
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]

    async def one():
        async with TestSession() as s:
            await ensure_default_type(s, org)
    await asyncio.gather(one(), one(), one())
    async with TestSession() as s:
        n = (await s.execute(select(func.count()).select_from(WorkOrderType)
                             .where(WorkOrderType.org_id == org))).scalar()
    assert n == 1


async def test_bug17_request_that_loses_the_seed_race_still_answers(client, tenant, db, monkeypatch):
    """Another load seeds the type between this request's check and its insert: this request
    skips its insert and still lists the types (it used to answer 500)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.models import WorkOrderType
    from backend.routers import forms
    real = forms._valid_initial_status

    async def another_load_seeds_first(dbx, org_id, x):
        async with async_sessionmaker(db.bind, expire_on_commit=False)() as other:
            other.add(WorkOrderType(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"tekly:default-job-type:{org_id}")),
                                    org_id=org_id, name="Repair", is_default=True, sort_order=0))
            await other.commit()
        return await real(dbx, org_id, x)
    monkeypatch.setattr(forms, "_valid_initial_status", another_load_seeds_first)
    r = await client.get("/api/forms/types", headers=tenant)
    assert r.status_code == 200, r.text
    assert [t["name"] for t in r.json()["items"]] == ["Repair"]
