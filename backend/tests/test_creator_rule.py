"""The creator of a work order stays on it when their role sees only their own work orders
(services/creator_rule). Every employee create path uses the one rule: the New work order form,
Duplicate, an appointment turned into a work order and an inquiry converted by an employee.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_sec_e_scope import _person, _role
from backend.tests.test_wo_visibility_campaign_right import _shop


async def _order(client, H, oid):
    return await client.get(f"/api/orders/{oid}", headers=H)


@pytest.mark.asyncio
async def test_customer_manager_default_doesnt_hide_the_work_order_from_its_creator(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    bid, _B, _ = await _person(client, db, org, loc, rid, "Bob")
    cid = (await client.post("/api/clients", json={"name": "C", "manager_id": bid}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code == 201, r.text
    g = await _order(client, T, r.json()["id"])
    assert g.status_code == 200, g.text
    # the creator manages it; the customer's account manager keeps it as the technician
    assert g.json()["manager_id"] == tid and g.json()["assigned_to_id"] == bid


@pytest.mark.asyncio
async def test_a_manager_the_user_picked_is_kept(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    bid, _B, _ = await _person(client, db, org, loc, rid, "Bob")
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc, "complaint": "x",
                                                         "manager_id": bid})
    assert r.status_code == 201, r.text
    o = (await _order(client, tenant, r.json()["id"])).json()
    assert o["manager_id"] == bid and o["assigned_to_id"] is None


@pytest.mark.asyncio
async def test_duplicate_keeps_the_manager_and_the_creator_sees_the_copy(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc,
                                                              "complaint": "x"})).json()["id"]
    d = await client.post(f"/api/orders/{oid}/duplicate", headers=T, json={})
    assert d.status_code == 201, d.text
    g = await _order(client, T, d.json()["id"])
    assert g.status_code == 200, g.text
    assert g.json()["manager_id"] == tid
    # a full-access desk's copy carries the manager too (like split and continue)
    d = await client.post(f"/api/orders/{oid}/duplicate", headers=tenant, json={})
    assert (await _order(client, tenant, d.json()["id"])).json()["manager_id"] == tid


@pytest.mark.asyncio
async def test_appointment_booked_for_someone_else_stays_with_its_creator(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    bid, _B, _ = await _person(client, db, org, loc, rid, "Bob")
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    when = (datetime.utcnow() + timedelta(days=2)).replace(microsecond=0).isoformat()
    a = await client.post("/api/appointments", headers=tenant, json={"client_id": cid, "employee_id": bid,
                                                                     "scheduled_for": when})
    assert a.status_code == 201, a.text
    r = await client.post(f"/api/appointments/{a.json()['id']}/to-order", headers=T)
    assert r.status_code == 201, r.text
    g = await _order(client, T, r.json()["order_id"])
    assert g.status_code == 200, g.text
    assert g.json()["manager_id"] == tid and g.json()["assigned_to_id"] == bid


@pytest.mark.asyncio
async def test_inquiry_converted_by_an_own_scope_employee_stays_with_them(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    bid, _B, _ = await _person(client, db, org, loc, rid, "Bob")
    lead = await client.post("/api/leads", headers=tenant, json={"name": "Ann", "phone": "+15550001111",
                                                                 "manager_id": bid})
    assert lead.status_code in (200, 201), lead.text
    r = await client.post(f"/api/leads/{lead.json()['id']}/convert", headers=T)
    assert r.status_code in (200, 201), r.text
    oid = r.json().get("order_id") or r.json().get("id")
    g = await _order(client, T, oid)
    assert g.status_code == 200, g.text
    assert g.json()["manager_id"] == tid and g.json()["assigned_to_id"] == bid


@pytest.mark.asyncio
async def test_creator_not_in_the_managers_list_is_assigned_instead(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnNoMgr", order_scope="own", perms_explicit=True, permissions={
        "can_create_tickets": True, "can_view_tickets": True,
        "display_in_managers": False, "display_in_assignees": True})
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code == 201, r.text
    o = (await _order(client, tenant, r.json()["id"])).json()
    assert o["manager_id"] is None and o["assigned_to_id"] == tid


@pytest.mark.asyncio
async def test_creator_in_neither_list_is_not_put_on_the_work_order(client, tenant, db):
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnNoLists", order_scope="own", perms_explicit=True, permissions={
        "can_create_tickets": True, "can_view_tickets": True,
        "display_in_managers": False, "display_in_assignees": False})
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code == 201, r.text
    o = (await _order(client, tenant, r.json()["id"])).json()
    assert o["manager_id"] is None and o["assigned_to_id"] is None
