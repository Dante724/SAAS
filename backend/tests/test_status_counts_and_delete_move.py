"""Statuses page: each status shows how many jobs use it, and deleting one can move its jobs."""
import pytest


async def _new_order(client, h):
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=h)).json()["id"]
    return (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                              headers=h)).json()


async def _by_key(client, h):
    return {s["key"]: s for s in (await client.get("/api/statuses", headers=h)).json()["items"]}


@pytest.mark.asyncio
async def test_job_counts(client, tenant):
    a = await _new_order(client, tenant)
    b = await _new_order(client, tenant)
    await client.patch(f"/api/orders/{b['id']}/status", json={"status": "waiting_parts"}, headers=tenant)
    c = await _new_order(client, tenant)
    await client.patch(f"/api/orders/{c['id']}/status", json={"status": "done"}, headers=tenant)

    st = await _by_key(client, tenant)
    assert st["new"]["job_count"] == 1 and st["new"]["in_use"] == 1
    assert st["waiting_parts"]["job_count"] == 1
    assert st["done"]["job_count"] == 1                # closed within 30 days
    assert st["in_repair"]["job_count"] == 0
    assert a["id"]
    # other pipelines carry no counts
    inq = (await client.get("/api/statuses?record_type=inquiry", headers=tenant)).json()["items"]
    assert all("job_count" not in s for s in inq)


@pytest.mark.asyncio
async def test_delete_moves_jobs_and_logs(client, tenant):
    o = await _new_order(client, tenant)
    await client.patch(f"/api/orders/{o['id']}/status", json={"status": "waiting_parts"}, headers=tenant)
    st = await _by_key(client, tenant)

    bad = await client.delete(f"/api/statuses/{st['waiting_parts']['id']}?move_to=nope", headers=tenant)
    assert bad.status_code == 400
    self_move = await client.delete(f"/api/statuses/{st['waiting_parts']['id']}?move_to=waiting_parts", headers=tenant)
    assert self_move.status_code == 400

    r = await client.delete(f"/api/statuses/{st['waiting_parts']['id']}?move_to=in_repair", headers=tenant)
    assert r.status_code == 200, r.text
    d = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert d["status"] == "in_repair"
    st2 = await _by_key(client, tenant)
    assert "waiting_parts" not in st2 and st2["in_repair"]["in_use"] == 1


@pytest.mark.asyncio
async def test_delete_without_move_still_works(client, tenant):
    st = await _by_key(client, tenant)
    r = await client.delete(f"/api/statuses/{st['diagnosed']['id']}", headers=tenant)
    assert r.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("end,kind,same", [("done", "finished", "delivered"), ("dropped", "dropped", None)])
async def test_removing_a_status_never_reopens_its_jobs(client, tenant, end, kind, same):
    """Reopening has its own rules (commissions, balance, plan use, locks): not as a side effect."""
    jobs = [await _new_order(client, tenant) for _ in range(2)]
    for o in jobs:
        r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": end, "reason": "x"}, headers=tenant)
        assert r.status_code == 200, r.text
    st = await _by_key(client, tenant)
    if st[end]["is_default"]:
        pytest.skip("the default status can't be removed")
    before = (await client.get(f"/api/orders/{jobs[0]['id']}", headers=tenant)).json()
    for other in {"in_repair", "done", "dropped"} - {end}:
        r = await client.delete(f"/api/statuses/{st[end]['id']}?move_to={other}", headers=tenant)
        assert r.status_code == 409 and f"2 {kind} jobs are in" in r.json()["detail"], r.text
    after = (await client.get(f"/api/orders/{jobs[0]['id']}", headers=tenant)).json()
    assert (after["status"], after["closed_at"]) == (end, before["closed_at"]) and end in await _by_key(client, tenant)
    if same:
        r = await client.delete(f"/api/statuses/{st[end]['id']}?move_to={same}", headers=tenant)
        assert r.status_code == 200, r.text
        moved = (await client.get(f"/api/orders/{jobs[0]['id']}", headers=tenant)).json()
        assert (moved["status"], moved["closed_at"]) == (same, before["closed_at"])


@pytest.mark.asyncio
@pytest.mark.parametrize("target,word", [("done", "finish"), ("dropped", "drop")])
async def test_removing_a_status_never_finishes_its_jobs(client, tenant, target, word):
    """Closing has its own rules too (billing, commissions, warranty, what the shop asks for first)."""
    o = await _new_order(client, tenant)
    r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": "in_repair"}, headers=tenant)
    assert r.status_code == 200, r.text
    st = await _by_key(client, tenant)
    url = f"/api/statuses/{st['in_repair']['id']}?move_to="
    r = await client.delete(url + target, headers=tenant)
    assert r.status_code == 409 and "1 open job is in" in r.json()["detail"], r.text
    assert f"would {word} it" in r.json()["detail"] and "another open status" in r.json()["detail"]
    job = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert (job["status"], job["closed_at"]) == ("in_repair", None) and "in_repair" in await _by_key(client, tenant)
    assert (await client.delete(url + "diagnosed", headers=tenant)).status_code == 200
    # with no jobs in it, any target will do
    assert (await client.delete(f"/api/statuses/{st['waiting_parts']['id']}?move_to={target}", headers=tenant)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("key,group,says", [
    ("done", "ready", "1 finished job is in 'Done'. Changing the stage of this status would reopen it. Move it to "
                      "another finished status first, or add a separate status for that stage."),
    ("done", "dropped", "would drop it"), ("dropped", "closed", "1 dropped job is"), ("in_repair", "closed", "would finish it"),
])
async def test_a_status_with_jobs_keeps_its_stage(client, tenant, key, group, says):
    """A finished job whose status became an open one would be in no list: open ones have no closing day."""
    o = await _new_order(client, tenant)
    r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": key, "reason": "x"}, headers=tenant)
    assert r.status_code == 200, r.text
    st = (await _by_key(client, tenant))[key]

    async def put(**kw):
        return await client.put(f"/api/statuses/{st['id']}", headers=tenant, json={
            "name": st["name"], "color": st["color"], "status_group": st["status_group"], **kw})
    r = await put(status_group=group, name="Renamed")
    assert r.status_code == 409 and says in r.json()["detail"], r.text
    now = (await _by_key(client, tenant))[key]
    assert (now["name"], now["status_group"]) == (st["name"], st["status_group"])
    assert (await put(name="Renamed")).status_code == 200                       # anything else can change
    if key == "in_repair":
        assert (await put(status_group="ready")).status_code == 200             # from open to open


@pytest.mark.asyncio
async def test_deleted_jobs_are_named_and_never_sent_looking_for(client, tenant):
    """No list shows a deleted job. Changing a stage still counts them, as they can be put back, and says so;
    removing a status leaves them behind in it, so put back they are as they were."""
    jobs = [await _new_order(client, tenant) for _ in range(3)]
    for o in jobs:
        r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": "in_repair"}, headers=tenant)
        assert r.status_code == 200, r.text
    st = (await _by_key(client, tenant))["in_repair"]
    change = {"name": st["name"], "color": st["color"], "status_group": "closed"}

    async def gone(o): assert (await client.delete(f"/api/orders/{o['id']}", headers=tenant)).status_code == 200
    await gone(jobs[0])
    r = await client.put(f"/api/statuses/{st['id']}", headers=tenant, json=change)
    assert r.status_code == 409 and "3 open jobs (1 of them deleted) are in" in r.json()["detail"]
    assert "Put the deleted ones back first. Move them to another open status" in r.json()["detail"]
    r = await client.delete(f"/api/statuses/{st['id']}?move_to=done", headers=tenant)
    assert r.status_code == 409 and "2 open jobs are in" in r.json()["detail"] and "deleted" not in r.json()["detail"]
    await gone(jobs[1])
    await gone(jobs[2])
    r = await client.put(f"/api/statuses/{st['id']}", headers=tenant, json=change)
    assert r.status_code == 409 and "3 deleted open jobs are in" in r.json()["detail"]
    assert (await client.delete(f"/api/statuses/{st['id']}?move_to=done", headers=tenant)).status_code == 200
    assert (await client.post(f"/api/orders/{jobs[0]['id']}/restore", headers=tenant)).status_code == 200
    job = (await client.get(f"/api/orders/{jobs[0]['id']}", headers=tenant)).json()
    assert job["closed_at"] is None
    assert (await client.get("/api/orders?quick=open", headers=tenant)).json()["total"] == 1


@pytest.mark.asyncio
async def test_a_status_without_jobs_can_change_stage(client, tenant):
    st = (await _by_key(client, tenant))["delivered"]
    r = await client.put(f"/api/statuses/{st['id']}", headers=tenant, json={
        "name": st["name"], "color": st["color"], "status_group": "ready"})
    assert r.status_code == 200 and r.json()["status_group"] == "ready"
