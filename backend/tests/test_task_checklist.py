"""Tasks upgrade — structured checklist items + the completion gate.

Ordered, tickable items with an "N of M done" counter; an optional gate that blocks moving a task
to Done while items are unticked (per-task override of the org default).
"""
import uuid

import pytest


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Shop", "name": "Owner",
        "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    assert r.status_code in (200, 201), r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _task(client, H, **kw):
    r = await client.post("/api/tasks", json={"title": "T", **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_checklist_crud_and_ordering(client):
    H = await _owner(client)
    tid = await _task(client, H)
    a = await client.post(f"/api/tasks/{tid}/checklist", json={"text": "Order glass"}, headers=H)
    b = await client.post(f"/api/tasks/{tid}/checklist", json={"text": "Fit it"}, headers=H)
    assert a.status_code == 201 and b.status_code == 201, (a.text, b.text)
    items = (await client.get(f"/api/tasks/{tid}/checklist", headers=H)).json()["items"]
    assert [i["text"] for i in items] == ["Order glass", "Fit it"]
    assert items[0]["sort_order"] < items[1]["sort_order"]
    assert all(i["done"] is False for i in items)


@pytest.mark.asyncio
async def test_toggle_stamps_and_clears(client):
    H = await _owner(client)
    tid = await _task(client, H)
    item = (await client.post(f"/api/tasks/{tid}/checklist", json={"text": "x"}, headers=H)).json()
    me = (await client.get("/api/auth/me", headers=H)).json()
    r = await client.patch(f"/api/tasks/{tid}/checklist/{item['id']}", json={"done": True}, headers=H)
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["done"] is True and done["done_by_id"] == me["id"] and done["done_at"]
    r = await client.patch(f"/api/tasks/{tid}/checklist/{item['id']}", json={"done": False}, headers=H)
    cleared = r.json()
    assert cleared["done"] is False and cleared["done_by_id"] is None and cleared["done_at"] is None


@pytest.mark.asyncio
async def test_delete_item(client):
    H = await _owner(client)
    tid = await _task(client, H)
    item = (await client.post(f"/api/tasks/{tid}/checklist", json={"text": "x"}, headers=H)).json()
    r = await client.delete(f"/api/tasks/{tid}/checklist/{item['id']}", headers=H)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/tasks/{tid}/checklist", headers=H)).json()["items"] == []


@pytest.mark.asyncio
async def test_counter_in_task_payload(client):
    H = await _owner(client)
    tid = await _task(client, H)
    # no items -> no counter
    got = (await client.get(f"/api/tasks/{tid}", headers=H)).json()
    assert not got.get("checklist")
    i1 = (await client.post(f"/api/tasks/{tid}/checklist", json={"text": "a"}, headers=H)).json()
    await client.post(f"/api/tasks/{tid}/checklist", json={"text": "b"}, headers=H)
    await client.patch(f"/api/tasks/{tid}/checklist/{i1['id']}", json={"done": True}, headers=H)
    got = (await client.get(f"/api/tasks/{tid}", headers=H)).json()
    assert got["checklist"] == {"done": 1, "total": 2}
    # also in the list payload
    lst = (await client.get("/api/tasks", headers=H)).json()
    row = next(t for t in lst["items"] if t["id"] == tid)
    assert row["checklist"] == {"done": 1, "total": 2}


async def _set_org_gate(client, H, on):
    r = await client.put("/api/staff/company", json={"require_checklist_done_default": on}, headers=H)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_gate_blocks_done_until_checklist_complete(client):
    H = await _owner(client)
    await _set_org_gate(client, H, True)
    tid = await _task(client, H)
    item = (await client.post(f"/api/tasks/{tid}/checklist", json={"text": "step"}, headers=H)).json()
    r = await client.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=H)
    assert r.status_code == 422, r.text
    assert "checklist" in r.text.lower()
    # status unchanged, not completed
    got = (await client.get(f"/api/tasks/{tid}", headers=H)).json()
    assert got["status"] == "todo" and got["completed_at"] is None
    # finish it, then Done succeeds
    await client.patch(f"/api/tasks/{tid}/checklist/{item['id']}", json={"done": True}, headers=H)
    r = await client.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "done"


@pytest.mark.asyncio
async def test_per_task_override(client):
    H = await _owner(client)
    await _set_org_gate(client, H, True)
    # task explicitly opts OUT of the gate -> Done allowed with unchecked items
    tid = await _task(client, H, require_checklist_done=False)
    await client.post(f"/api/tasks/{tid}/checklist", json={"text": "step"}, headers=H)
    r = await client.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=H)
    assert r.status_code == 200, r.text
    # org gate OFF, but task opts IN -> blocked
    await _set_org_gate(client, H, False)
    tid2 = await _task(client, H, require_checklist_done=True)
    await client.post(f"/api/tasks/{tid2}/checklist", json={"text": "step"}, headers=H)
    r = await client.patch(f"/api/tasks/{tid2}", json={"status": "done"}, headers=H)
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_checklist_on_unknown_task_is_404(client):
    H = await _owner(client)
    r = await client.post(f"/api/tasks/{uuid.uuid4()}/checklist", json={"text": "x"}, headers=H)
    assert r.status_code == 404
