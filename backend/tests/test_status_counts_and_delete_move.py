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
