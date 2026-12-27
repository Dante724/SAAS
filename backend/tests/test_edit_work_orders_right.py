"""Owner 24 Dec 2026: an "Edit work orders" right (can_edit_tickets), like Orderry. Until now any role
that could open a job could change it: a payroll-only role moved its status and type and saved it.

- A role with the right turned off can read the job but not change it.
- Every role made before the right keeps editing if it already did job work (creates, closes or
  assigns jobs, adds services or parts), so no shop loses anything; one with none of those can't.
- New roles from a template get it; others follow their job rights unless it was sent.
"""
import uuid

import pytest

from backend.models import Role
from backend.services.permissions import ALL_CODES, new_role_permissions, role_allows
from backend.tests.test_sec_e_scope import _person, _role, two_branches  # noqa: F401  (fixture)


def test_right_is_in_the_catalog_with_a_plain_label():
    from backend.services.permissions import CATALOG
    labels = dict(p for group in CATALOG.values() for p in group)
    assert labels.get("can_edit_tickets") == "Edit work orders"
    assert "can_edit_tickets" in ALL_CODES


def test_roles_made_before_the_right_keep_what_they_did():
    tech = Role(name="t", perms_explicit=True, permissions={"can_add_services": True})
    desk = Role(name="d", perms_explicit=True, permissions={"can_create_tickets": True})
    payroll = Role(name="p", perms_explicit=True, permissions={"can_view_payroll": True, "can_manage_payroll": True})
    legacy = Role(name="l", perms_explicit=False, permissions={})
    assert role_allows(tech, "can_edit_tickets") and role_allows(desk, "can_edit_tickets")
    assert role_allows(legacy, "can_edit_tickets")
    assert not role_allows(payroll, "can_edit_tickets")
    assert not role_allows(Role(name="x", perms_explicit=True, permissions={"can_create_tickets": True, "can_edit_tickets": False}), "can_edit_tickets")


def test_new_roles():
    assert new_role_permissions("Specialist")["can_edit_tickets"] is True
    assert new_role_permissions(None, {"can_view_payroll": True})["can_edit_tickets"] is False
    # an API client sending only job rights (the editor sends every code) still gets editing
    assert new_role_permissions(None, {"can_create_tickets": True})["can_edit_tickets"] is True
    assert new_role_permissions(None, {"can_create_tickets": True, "can_edit_tickets": False})["can_edit_tickets"] is False


@pytest.mark.asyncio
async def test_role_without_the_right_reads_but_cannot_change_a_job(client, db, two_branches):  # noqa: F811
    s = two_branches
    rid = await _role(db, s["org"], "Payroll", perms_explicit=True,
                      permissions={"can_view_payroll": True, "can_manage_payroll": True})
    _, P, _ = await _person(client, db, s["org"], s["l1"], rid, f"Pat{uuid.uuid4().hex[:3]}")
    oid = s["o1"]
    assert (await client.get(f"/api/orders/{oid}", headers=P)).status_code == 200
    statuses = (await client.get("/api/statuses", headers=s["H"])).json()
    items = statuses.get("items", statuses) if isinstance(statuses, dict) else statuses
    now = (await client.get(f"/api/orders/{oid}", headers=s["H"])).json()["status"]
    other = next(st["key"] for st in items if st.get("status_group") not in ("closed", "dropped")
                 and not st.get("is_terminal") and st["key"] != now)
    r = await client.patch(f"/api/orders/{oid}/status", headers=P, json={"status": other})
    assert r.status_code == 403, r.text
    r = await client.patch(f"/api/orders/{oid}/priority", headers=P, json={"priority": 1})
    assert r.status_code == 403, r.text
    r = await client.patch(f"/api/orders/{oid}/notes", headers=P, json={"notes": "changed by payroll"})
    assert r.status_code == 403, r.text
    # the owner still changes it
    r = await client.patch(f"/api/orders/{oid}/status", headers=s["H"], json={"status": other})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_role_with_job_work_still_changes_a_job(client, db, two_branches):  # noqa: F811
    s = two_branches
    rid = await _role(db, s["org"], "Bench", perms_explicit=True, permissions={"can_add_services": True})
    _, T, _ = await _person(client, db, s["org"], s["l1"], rid, f"Ben{uuid.uuid4().hex[:3]}")
    r = await client.patch(f"/api/orders/{s['o1']}/notes", headers=T, json={"notes": "bench note"})
    assert r.status_code == 200, r.text
