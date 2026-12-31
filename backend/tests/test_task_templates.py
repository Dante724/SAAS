"""Tasks upgrade — personal task templates.

Each person keeps their own small library of reusable task boilerplate (a title and an optional
rich description). Applying one to a task REPLACES the title and description. Templates are
personal this round: you never see or touch someone else's.
"""
import uuid

import pytest

from backend.models import Employee, Role
from backend.services.auth import hash_password


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    b = r.json()
    return {"Authorization": f"Bearer {b['access_token']}"}, b["org_id"]


async def _employee(client, db, org_id, perms=None):
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms or {}, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"e-{uuid.uuid4().hex[:8]}@test.dev"
    e = Employee(org_id=org_id, name="Tech", email=email,
                 password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


DOC = {"type": "doc", "content": [
    {"type": "paragraph", "content": [{"type": "text", "text": "Call the customer first."}]}]}


@pytest.mark.asyncio
async def test_template_crud(client):
    H, _ = await _owner(client)
    r = await client.post("/api/task-templates",
                          json={"title": "Diagnostic", "description_doc": DOC}, headers=H)
    assert r.status_code == 201, r.text
    tpl = r.json()
    assert tpl["title"] == "Diagnostic" and tpl["description_doc"] == DOC
    lst = (await client.get("/api/task-templates", headers=H)).json()["items"]
    assert [t["title"] for t in lst] == ["Diagnostic"]
    r = await client.patch(f"/api/task-templates/{tpl['id']}", json={"title": "Full diagnostic"}, headers=H)
    assert r.status_code == 200 and r.json()["title"] == "Full diagnostic"
    r = await client.delete(f"/api/task-templates/{tpl['id']}", headers=H)
    assert r.status_code == 200
    assert (await client.get("/api/task-templates", headers=H)).json()["items"] == []


@pytest.mark.asyncio
async def test_templates_are_personal(client, db):
    H, org_id = await _owner(client)
    tpl = (await client.post("/api/task-templates", json={"title": "Mine"}, headers=H)).json()
    Hb = await _employee(client, db, org_id)
    # the other person sees none of the owner's templates
    assert (await client.get("/api/task-templates", headers=Hb)).json()["items"] == []
    # and can't read, edit or delete one that isn't theirs
    assert (await client.patch(f"/api/task-templates/{tpl['id']}",
                               json={"title": "x"}, headers=Hb)).status_code == 404
    assert (await client.delete(f"/api/task-templates/{tpl['id']}", headers=Hb)).status_code == 404


@pytest.mark.asyncio
async def test_apply_template_replaces_title_and_description(client):
    H, _ = await _owner(client)
    tpl = (await client.post("/api/task-templates",
                             json={"title": "Diagnostic", "description_doc": DOC}, headers=H)).json()
    r = await client.post("/api/tasks", json={"title": "placeholder", "description": "old"}, headers=H)
    tid = r.json()["id"]
    r = await client.post(f"/api/tasks/{tid}/apply-template",
                          json={"template_id": tpl["id"]}, headers=H)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["title"] == "Diagnostic"
    assert got["description_doc"] == DOC
    assert "Call the customer first." in (got["description"] or "")   # shadow regenerated


@pytest.mark.asyncio
async def test_apply_unknown_template_is_404(client):
    H, _ = await _owner(client)
    tid = (await client.post("/api/tasks", json={"title": "t"}, headers=H)).json()["id"]
    r = await client.post(f"/api/tasks/{tid}/apply-template",
                          json={"template_id": str(uuid.uuid4())}, headers=H)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_template_title_required_and_capped(client):
    H, _ = await _owner(client)
    assert (await client.post("/api/task-templates", json={"title": ""}, headers=H)).status_code == 422
    assert (await client.post("/api/task-templates",
                              json={"title": "x" * 257}, headers=H)).status_code == 422


@pytest.mark.asyncio
async def test_template_rejects_bad_doc(client):
    H, _ = await _owner(client)
    bad = {"type": "doc", "content": [{"type": "script", "content": []}]}
    r = await client.post("/api/task-templates", json={"title": "t", "description_doc": bad}, headers=H)
    assert r.status_code == 422
