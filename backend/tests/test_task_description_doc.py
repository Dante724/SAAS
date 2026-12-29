"""Tasks upgrade — wiring the canonical rich description through create/update/serialize.

description_doc is the canonical rich text; Task.description is the plain-text shadow regenerated
from it (so list previews, notification bodies and the LIKE search keep working). No backfill:
a legacy task keeps its plain description until its first rich edit.
"""
import uuid

import pytest


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _doc(text):
    return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


@pytest.mark.asyncio
async def test_create_with_doc_stores_doc_and_shadow(client):
    H = await _owner(client)
    r = await client.post("/api/tasks", json={"title": "Rich", "description_doc": _doc("order the glass")}, headers=H)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["description_doc"] == _doc("order the glass")
    assert body["description"] == "order the glass"   # shadow regenerated from the doc


@pytest.mark.asyncio
async def test_create_with_legacy_description_leaves_doc_null(client):
    H = await _owner(client)
    r = await client.post("/api/tasks", json={"title": "Plain", "description": "just text"}, headers=H)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["description"] == "just text"
    assert body["description_doc"] is None   # no backfill


@pytest.mark.asyncio
async def test_patch_doc_onto_legacy_row_migrates_and_rewrites_shadow(client):
    H = await _owner(client)
    created = (await client.post("/api/tasks", json={"title": "T", "description": "old plain"}, headers=H)).json()
    assert created["description_doc"] is None
    r = await client.patch(f"/api/tasks/{created['id']}",
                           json={"description_doc": _doc("brand new rich")}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["description_doc"] == _doc("brand new rich")
    assert body["description"] == "brand new rich"


@pytest.mark.asyncio
async def test_invalid_doc_is_422_with_no_partial_write(client):
    H = await _owner(client)
    before = (await client.get("/api/tasks", headers=H)).json()["total"]
    bad = {"type": "doc", "content": [{"type": "heading", "attrs": {"level": 1}, "content": []}]}
    r = await client.post("/api/tasks", json={"title": "Bad", "description_doc": bad}, headers=H)
    assert r.status_code == 422, r.text
    after = (await client.get("/api/tasks", headers=H)).json()["total"]
    assert after == before   # nothing created


@pytest.mark.asyncio
async def test_invalid_doc_on_patch_leaves_task_untouched(client):
    H = await _owner(client)
    created = (await client.post("/api/tasks", json={"title": "Keep", "description": "safe"}, headers=H)).json()
    bad = {"type": "doc", "content": [{"type": "paragraph", "content": [
        {"type": "text", "text": "x", "marks": [{"type": "link", "attrs": {"href": "javascript:alert(1)"}}]}]}]}
    r = await client.patch(f"/api/tasks/{created['id']}", json={"description_doc": bad}, headers=H)
    assert r.status_code == 422, r.text
    again = (await client.get(f"/api/tasks/{created['id']}", headers=H)).json()
    assert again["description"] == "safe" and again["description_doc"] is None


@pytest.mark.asyncio
async def test_doc_text_shadow_is_searchable(client):
    H = await _owner(client)
    await client.post("/api/tasks", json={"title": "Findme", "description_doc": _doc("unobtanium widget")}, headers=H)
    found = (await client.get("/api/tasks?q=unobtanium", headers=H)).json()
    assert any(t["title"] == "Findme" for t in found["items"])
