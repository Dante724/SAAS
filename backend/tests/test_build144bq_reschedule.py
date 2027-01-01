"""Build 144bq — drag-reschedule on the scheduler timeline. PATCH /appointments/{id}
moves an appointment in time and/or to another technician, with the same
no-double-appointment guard as create; status-only PATCH still works."""
import uuid
from datetime import datetime, timedelta

from backend.services.dates import now_utc


async def _tenant(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Bq Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _emp(client, H):
    return (await client.get("/api/staff/employees", headers=H))


async def _mk(client, H, emp_id, hhmm, dur=60, day=None):
    day = day or now_utc().date().isoformat()
    r = await client.post("/api/appointments", json={
        "employee_id": emp_id, "scheduled_for": f"{day}T{hhmm}:00",
        "duration_min": dur, "client_name": "Cust"}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


async def test_reschedule_time(client):
    H = await _tenant(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    b = await _mk(client, H, me["id"], "10:00")
    day = now_utc().date().isoformat()
    r = await client.patch(f"/api/appointments/{b['id']}", json={"scheduled_for": f"{day}T14:00:00"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["scheduled_for"].endswith("14:00:00")


async def test_reschedule_clash_blocked(client):
    H = await _tenant(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    await _mk(client, H, me["id"], "15:00")          # occupies 15:00-16:00
    b2 = await _mk(client, H, me["id"], "10:00")
    day = now_utc().date().isoformat()
    # try to move b2 onto the 15:00 slot → clash
    r = await client.patch(f"/api/appointments/{b2['id']}", json={"scheduled_for": f"{day}T15:30:00"}, headers=H)
    assert r.status_code == 409, r.text


async def test_status_only_patch_still_works(client):
    H = await _tenant(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    b = await _mk(client, H, me["id"], "11:00")
    r = await client.patch(f"/api/appointments/{b['id']}", json={"status": "no_show"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "no_show"


async def test_empty_patch_rejected(client):
    H = await _tenant(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    b = await _mk(client, H, me["id"], "12:00")
    r = await client.patch(f"/api/appointments/{b['id']}", json={}, headers=H)
    assert r.status_code == 400, r.text


async def test_unassigned_appointments_can_share_a_time(client):
    """Nobody is assigned, so nobody is double-booked: a move is allowed as it is on create."""
    H = await _tenant(client)
    a = await _mk(client, H, None, "10:00")
    await _mk(client, H, None, "14:00")
    day = now_utc().date().isoformat()
    r = await client.patch(f"/api/appointments/{a['id']}", json={"scheduled_for": f"{day}T14:00:00"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["scheduled_for"].endswith("14:00:00")


async def test_move_to_a_person_and_back_to_nobody(client):
    H = await _tenant(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    a = await _mk(client, H, None, "10:00")
    await _mk(client, H, me["id"], "10:30")
    url = f"/api/appointments/{a['id']}"
    # that person is busy from 10:30
    assert (await client.patch(url, json={"employee_id": me["id"]}, headers=H)).status_code == 409
    day = now_utc().date().isoformat()
    r = await client.patch(url, json={"employee_id": me["id"], "scheduled_for": f"{day}T15:00:00"}, headers=H)
    assert r.status_code == 200 and r.json()["employee_id"] == me["id"], r.text
    # a time-only move keeps the person; "" takes the visit off them
    r = await client.patch(url, json={"scheduled_for": f"{day}T16:00:00"}, headers=H)
    assert r.json()["employee_id"] == me["id"]
    r = await client.patch(url, json={"employee_id": ""}, headers=H)
    assert r.status_code == 200 and r.json()["employee_id"] is None, r.text


async def test_cannot_move_to_another_shops_person(client):
    H, other = await _tenant(client), await _tenant(client)
    them = (await client.get("/api/auth/me", headers=other)).json()
    a = await _mk(client, H, None, "10:00")
    r = await client.patch(f"/api/appointments/{a['id']}", json={"employee_id": them["id"]}, headers=H)
    assert r.status_code == 404, r.text
