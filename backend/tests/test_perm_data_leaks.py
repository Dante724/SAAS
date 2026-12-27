"""Re-check of 24 Dec 2026 (PR A): data a role must not see, reached through side doors.

1. Bench history (/api/tech/client|device/{id}/history) showed a technician limited to their own
   jobs every job, invoice and team note of the customer.
2. The walk-in queue (/api/checkins) showed inquiries to roles without "See inquiries".
3. The activity log ("All changes" report) ignored branch and own-job limits.
4. Work orders showed the customer's phone and balance without "View the contact info".
5. The invoice preview and the contact's purchases showed line prices without "View prices".

Each test checks the leak is closed and that someone allowed still sees the data.
"""
import uuid

import pytest

from backend.models import Role
from backend.tests.test_sec_e_scope import _person, _role, two_branches  # noqa: F401  (fixture)

SECRET_NOTE = "Secret team note about Branch2 job"


async def _explicit_role(db, org_id, perms: dict) -> str:
    r = Role(org_id=org_id, name=f"explicit-{uuid.uuid4().hex[:4]}", perms_explicit=True, permissions=perms)
    db.add(r)
    await db.commit()
    return r.id


async def _note(client, H, oid, body=SECRET_NOTE):
    r = await client.post(f"/api/feed/order/{oid}", headers=H, json={
        "item_type": "comment", "body": body, "visibility": "private"})
    assert r.status_code == 201, r.text


@pytest.fixture
async def own_jobs_tech(client, db, two_branches):  # noqa: F811
    """A technician who sees only their own jobs (contacts: all). O2 is the owner's job."""
    s = two_branches
    r = await client.patch(f"/api/orders/{s['o2']}/assign", headers=s["H"], json={"assigned_to_id": s["owner"]})
    assert r.status_code == 200, r.text
    role = await _role(db, s["org"], "OwnJobs", order_scope="own")
    tid, TH, _ = await _person(client, db, s["org"], s["l1"], role, "Benny")
    mine = (await client.post("/api/orders", headers=s["H"], json={
        "client_id": s["secret"], "location_id": s["l1"], "complaint": "battery"})).json()["id"]
    r = await client.patch(f"/api/orders/{mine}/assign", headers=s["H"], json={"assigned_to_id": tid})
    assert r.status_code == 200, r.text
    await _note(client, s["H"], s["o2"])
    return {**s, "TH": TH, "tid": tid, "mine": mine}


# 1 ─ bench history keeps to the jobs the technician may open
@pytest.mark.asyncio
async def test_tech_client_history_keeps_to_own_jobs(client, own_jobs_tech):
    s = own_jobs_tech
    r = await client.get(f"/api/tech/client/{s['secret']}/history", headers=s["TH"])
    assert r.status_code == 200, r.text
    body = r.json()
    ids = {o["id"] for o in body["orders"]}
    assert s["mine"] in ids
    assert s["o2"] not in ids, "another technician's job leaked into bench history"
    assert s["inv2"] not in {i["id"] for i in body["invoices"]}, "an invoice for a hidden job leaked"
    assert all(SECRET_NOTE not in (f["body"] or "") for f in body["recent_activity"]), "a hidden job's note leaked"

    # the owner still sees all of it
    r = await client.get(f"/api/tech/client/{s['secret']}/history", headers=s["H"])
    body = r.json()
    assert s["o2"] in {o["id"] for o in body["orders"]}
    assert s["inv2"] in {i["id"] for i in body["invoices"]}
    assert any(SECRET_NOTE in (f["body"] or "") for f in body["recent_activity"])


@pytest.mark.asyncio
async def test_tech_device_history_keeps_to_own_jobs(client, own_jobs_tech):
    s = own_jobs_tech
    r = await client.post("/api/assets", headers=s["H"], json={
        "client_id": s["secret"], "brand": "Apple", "model": "iPhone 13"})
    assert r.status_code == 201, r.text
    dev = r.json()["id"]
    theirs = (await client.post("/api/orders", headers=s["H"], json={
        "client_id": s["secret"], "location_id": s["l1"], "device_id": dev, "complaint": "glass"})).json()["id"]
    r = await client.patch(f"/api/orders/{theirs}/assign", headers=s["H"], json={"assigned_to_id": s["owner"]})
    assert r.status_code == 200, r.text

    r = await client.get(f"/api/tech/device/{dev}/history", headers=s["TH"])
    assert r.status_code == 200, r.text
    assert theirs not in {o["id"] for o in r.json()["orders"]}
    r = await client.get(f"/api/tech/device/{dev}/history", headers=s["H"])
    assert theirs in {o["id"] for o in r.json()["orders"]}


# 4 ─ contact details follow "View the contact info"
@pytest.mark.asyncio
async def test_phone_hidden_without_contact_info(client, db, two_branches):  # noqa: F811
    s = two_branches
    role = await _explicit_role(db, s["org"], {"can_create_tickets": True})
    _, NH, _ = await _person(client, db, s["org"], s["l1"], role, "Nina")

    r = await client.get(f"/api/tech/client/{s['secret']}/history", headers=NH)
    assert r.status_code == 200, r.text
    assert r.json()["client"]["phone"] is None
    assert r.json()["client"]["email"] is None

    r = await client.get("/api/orders", headers=NH)
    assert r.status_code == 200, r.text
    rows = [o for o in r.json()["items"] if o["id"] == s["o2"]]
    assert rows and rows[0]["client"]["phone"] is None
    assert rows[0]["client"]["balance"] is None

    r = await client.get(f"/api/orders/{s['o2']}", headers=NH)
    assert r.status_code == 200, r.text
    assert r.json()["client"]["phone"] is None

    # the owner still sees the phone
    r = await client.get(f"/api/orders/{s['o2']}", headers=s["H"])
    assert r.json()["client"]["phone"] == "+15550002222"
    r = await client.get(f"/api/tech/client/{s['secret']}/history", headers=s["H"])
    assert r.json()["client"]["phone"] == "+15550002222"


# 2 ─ the walk-in queue is inquiries: "See inquiries" or "Create work orders" (who works the queue)
@pytest.mark.asyncio
async def test_walk_in_queue_needs_see_inquiries(client, db, two_branches):  # noqa: F811
    s = two_branches
    no_leads = await _explicit_role(db, s["org"], {"can_view_payroll": True})
    _, PH, _ = await _person(client, db, s["org"], s["l1"], no_leads, "Paula")
    r = await client.get("/api/checkins", headers=PH)
    assert r.status_code == 403, r.text
    r = await client.get("/api/checkins/count", headers=PH)
    assert r.status_code == 200 and r.json()["waiting"] == 0, r.text

    desk = await _explicit_role(db, s["org"], {"can_view_leads": True})
    _, DH, _ = await _person(client, db, s["org"], s["l1"], desk, "Desmond")
    assert (await client.get("/api/checkins", headers=DH)).status_code == 200
    assert (await client.get("/api/checkins", headers=s["H"])).status_code == 200


# 3 ─ the activity log keeps to the viewer's branch and jobs
@pytest.mark.asyncio
async def test_activity_log_keeps_to_branch(client, two_branches):  # noqa: F811
    s = two_branches
    await _note(client, s["H"], s["o2"])            # O2 is at branch 2
    await _note(client, s["H"], s["o1"], body="Branch1 note visible")

    r = await client.get("/api/reports/run/activity_log", headers=s["M"])
    assert r.status_code == 200, r.text
    events = [row[2] for row in r.json()["rows"]]
    assert "Branch1 note visible" in events
    assert SECRET_NOTE not in events, "a branch-2 note leaked into a branch-1 manager's activity log"

    r = await client.get("/api/reports/run/activity_log", headers=s["H"])
    assert SECRET_NOTE in [row[2] for row in r.json()["rows"]]


# 5 ─ line prices follow "View prices of labors, services, products"
@pytest.mark.asyncio
async def test_prices_hidden_without_view_prices(client, db, two_branches):  # noqa: F811
    s = two_branches
    role = await _explicit_role(db, s["org"], {"can_create_tickets": True, "can_view_client_info": True})
    _, NH, _ = await _person(client, db, s["org"], s["l1"], role, "Nico")

    r = await client.get(f"/api/orders/{s['o2']}/invoice-preview", headers=NH)
    assert r.status_code == 200, r.text
    for ln in r.json()["lines"]:
        assert "unit_price" not in ln and "total" not in ln

    r = await client.get(f"/api/clients/{s['secret']}/purchases", headers=NH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["items"], "the purchases still list what was bought"
    for it in body["items"]:
        assert "unit_price" not in it and "total" not in it
    assert body["summary"]["total_spent"] is None

    # the owner still sees prices
    r = await client.get(f"/api/orders/{s['o2']}/invoice-preview", headers=s["H"])
    assert all("unit_price" in ln for ln in r.json()["lines"])
    r = await client.get(f"/api/clients/{s['secret']}/purchases", headers=s["H"])
    assert r.json()["summary"]["total_spent"] == 200
