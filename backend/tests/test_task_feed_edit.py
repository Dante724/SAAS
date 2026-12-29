"""Tasks upgrade — the task comment feed: edit, soft-delete (tombstone) and the
internal-note / customer-visible toggle.

- A comment's author may correct it ("· edited" marker) or remove it (a tombstone keeps the
  author and time but drops the text).
- Deleting someone else's comment needs can_delete_others_comments; editing is author-only.
- A task note is an internal note (private) by default; making one customer-visible (visibility
  "client") needs can_make_task_comment_customer_visible. Both are OPT-IN, off until granted.
- System feed lines ("Task created", …) are never editable or deletable.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Employee, Role
from backend.services.auth import hash_password


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["org_id"]


async def _employee(client, db, org_id, perms):
    role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"e-{uuid.uuid4().hex[:8]}@test.dev"
    e = Employee(org_id=org_id, name="Tech", email=email,
                 password_hash=hash_password("pw-123456789"), active=True, role_id=role.id)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    tok = (await client.post("/api/auth/token", data={
        "username": email, "password": "pw-123456789"})).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, e


async def _task(client, H, **kw):
    r = await client.post("/api/tasks", json={"title": "T", **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _comment(client, H, tid, body="hello", **kw):
    r = await client.post(f"/api/tasks/{tid}/comments", json={"body": body, **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


async def _feed(client, H, tid):
    return (await client.get(f"/api/tasks/{tid}/feed", headers=H)).json()["items"]


def _comments(items):
    return [i for i in items if i["kind"] == "comment"]


@pytest.mark.asyncio
async def test_author_edits_own_comment(client):
    H, _ = await _owner(client)
    tid = await _task(client, H)
    c = await _comment(client, H, tid, "frist draft")
    r = await client.patch(f"/api/tasks/{tid}/feed/{c['id']}", json={"body": "first draft"}, headers=H)
    assert r.status_code == 200, r.text
    item = _comments(await _feed(client, H, tid))[0]
    assert item["body"] == "first draft"
    assert item["edited_at"] and item["edited"] is True
    assert item["deleted"] is False


@pytest.mark.asyncio
async def test_author_deletes_own_comment_leaves_tombstone(client):
    H, _ = await _owner(client)
    tid = await _task(client, H)
    c = await _comment(client, H, tid, "secret details")
    r = await client.delete(f"/api/tasks/{tid}/feed/{c['id']}", headers=H)
    assert r.status_code == 200, r.text
    item = _comments(await _feed(client, H, tid))[0]
    assert item["deleted"] is True and item["deleted_at"]
    assert not item["body"]                 # text dropped
    assert item["author_name"]              # author + time kept for the tombstone
    # the removed text must not leak anywhere in the feed payload
    assert "secret details" not in str(await _feed(client, H, tid))


@pytest.mark.asyncio
async def test_delete_others_comment_needs_permission(client, db):
    H, org_id = await _owner(client)
    tid = await _task(client, H)
    c = await _comment(client, H, tid, "owner note")
    # a manager who can see the task but lacks the right
    Hb, _ = await _employee(client, db, org_id, {"can_assign_staff": True})
    r = await client.delete(f"/api/tasks/{tid}/feed/{c['id']}", headers=Hb)
    assert r.status_code == 403, r.text
    # editing someone else's comment is never allowed (author-only), even with the delete right
    Hc, _ = await _employee(client, db, org_id,
                            {"can_assign_staff": True, "can_delete_others_comments": True})
    r = await client.patch(f"/api/tasks/{tid}/feed/{c['id']}", json={"body": "x"}, headers=Hc)
    assert r.status_code == 403, r.text
    # but with the right they may delete it
    r = await client.delete(f"/api/tasks/{tid}/feed/{c['id']}", headers=Hc)
    assert r.status_code == 200, r.text
    assert _comments(await _feed(client, H, tid))[0]["deleted"] is True


@pytest.mark.asyncio
async def test_note_is_internal_by_default(client):
    H, _ = await _owner(client)
    tid = await _task(client, H)
    await _comment(client, H, tid, "n")
    item = _comments(await _feed(client, H, tid))[0]
    assert item["visibility"] == "private"
    assert item["customer_visible"] is False


@pytest.mark.asyncio
async def test_customer_visible_toggle_is_gated(client, db):
    H, org_id = await _owner(client)
    tid = await _task(client, H)
    c = await _comment(client, H, tid, "n")
    # a staffer who can see/comment on the task but lacks the customer-visible right
    Hb, eb = await _employee(client, db, org_id, {"can_assign_staff": True})
    r = await client.patch(f"/api/tasks/{tid}/feed/{c['id']}",
                           json={"visibility": "client"}, headers=Hb)
    assert r.status_code == 403, r.text
    # the owner has every right, so may flip it
    r = await client.patch(f"/api/tasks/{tid}/feed/{c['id']}",
                           json={"visibility": "client"}, headers=H)
    assert r.status_code == 200, r.text
    assert _comments(await _feed(client, H, tid))[0]["customer_visible"] is True
    # turning it back to internal needs no special right
    r = await client.patch(f"/api/tasks/{tid}/feed/{c['id']}",
                           json={"visibility": "private"}, headers=Hb)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_posting_a_customer_visible_note_is_gated(client, db):
    H, org_id = await _owner(client)
    tid = await _task(client, H)
    Hb, _ = await _employee(client, db, org_id, {"can_assign_staff": True})
    r = await client.post(f"/api/tasks/{tid}/comments",
                          json={"body": "hi", "visibility": "client"}, headers=Hb)
    assert r.status_code == 403, r.text
    # owner may
    r = await client.post(f"/api/tasks/{tid}/comments",
                          json={"body": "hi", "visibility": "client"}, headers=H)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_system_lines_are_not_editable_or_deletable(client):
    H, _ = await _owner(client)
    tid = await _task(client, H)
    sys_item = next(i for i in await _feed(client, H, tid) if i["kind"] == "system")
    r = await client.patch(f"/api/tasks/{tid}/feed/{sys_item['id']}", json={"body": "x"}, headers=H)
    assert r.status_code == 422, r.text
    r = await client.delete(f"/api/tasks/{tid}/feed/{sys_item['id']}", headers=H)
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_feed_item_on_unknown_task_is_404(client):
    H, _ = await _owner(client)
    r = await client.patch(f"/api/tasks/{uuid.uuid4()}/feed/{uuid.uuid4()}",
                           json={"body": "x"}, headers=H)
    assert r.status_code == 404
