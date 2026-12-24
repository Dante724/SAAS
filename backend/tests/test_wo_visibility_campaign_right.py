"""Owner 24 Dec 2026, two role rules.

1. "Run marketing campaigns" (can_manage_campaigns): writing and sending SMS/email campaigns gets
   its own right instead of riding on "Manage company settings". A role with no value for it yet
   follows "Manage company settings", so nobody gains or loses anything today.

2. "Only work orders assigned to them" (order_scope="own") matches Orderry's "My orders": the
   work orders where the person is the assigned technician OR the manager. Unassigned work orders
   are no longer shown to such roles.
"""
import pytest

from backend.models import Role
from backend.services.permissions import CATALOG, new_role_permissions, role_allows
from backend.services.scoping import AccessScope, order_visible
from backend.tests.test_record_scope import scoped  # noqa: F401  (fixture)


# ── 1. Run marketing campaigns ────────────────────────────────────────────────────────────────
def test_campaign_right_is_in_the_catalog_with_a_plain_label():
    labels = dict(p for group in CATALOG.values() for p in group)
    assert labels.get("can_manage_campaigns") == "Run marketing campaigns"


def test_roles_without_a_value_follow_manage_settings():
    admin = Role(name="a", perms_explicit=True, permissions={"can_manage_settings": True})
    desk = Role(name="d", perms_explicit=True, permissions={"can_create_tickets": True})
    legacy = Role(name="l", perms_explicit=False, permissions={})
    legacy_no_settings = Role(name="ln", perms_explicit=False, permissions={"can_manage_settings": False})
    assert role_allows(admin, "can_manage_campaigns")
    assert role_allows(legacy, "can_manage_campaigns")
    assert not role_allows(desk, "can_manage_campaigns")
    assert not role_allows(legacy_no_settings, "can_manage_campaigns")
    # an explicit value wins either way
    marketer = Role(name="m", perms_explicit=True, permissions={"can_manage_campaigns": True})
    no_campaigns = Role(name="n", perms_explicit=True,
                        permissions={"can_manage_settings": True, "can_manage_campaigns": False})
    assert role_allows(marketer, "can_manage_campaigns")
    assert not role_allows(no_campaigns, "can_manage_campaigns")


def test_new_roles_follow_manage_settings_unless_sent():
    assert new_role_permissions("Specialist")["can_manage_campaigns"] is False
    assert new_role_permissions(None, {"can_manage_settings": True})["can_manage_campaigns"] is True
    assert new_role_permissions(None, {"can_create_tickets": True})["can_manage_campaigns"] is False
    assert new_role_permissions(None, {"can_manage_campaigns": True})["can_manage_campaigns"] is True
    assert new_role_permissions(None, {"can_manage_settings": True,
                                       "can_manage_campaigns": False})["can_manage_campaigns"] is False


async def _staff(client, db, org_id, loc, permissions):
    from backend.tests.test_sec_e_scope import _person, _role
    rid = await _role(db, org_id, "Mk", perms_explicit=True, permissions=permissions)
    _, H, _ = await _person(client, db, org_id, loc, rid, "Mia")
    return H


async def _shop(client, tenant):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    return me["org_id"], loc


@pytest.mark.asyncio
async def test_campaign_right_alone_writes_and_sends(client, tenant, db):
    org, loc = await _shop(client, tenant)
    H = await _staff(client, db, org, loc, {"can_manage_campaigns": True})
    r = await client.post("/api/comms/campaigns", headers=H, json={"name": "Spring", "channel": "email",
                                                                   "subject": "Hi", "body": "Sale"})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/comms/campaigns/{r.json()['id']}/send", headers=H)
    assert r.status_code == 200, r.text
    # the right doesn't open company settings
    assert (await client.put("/api/marketing/settings", headers=H, json={"show_medium": True})).status_code == 403


@pytest.mark.asyncio
async def test_settings_without_the_campaign_right_cannot_run_campaigns(client, tenant, db):
    org, loc = await _shop(client, tenant)
    H = await _staff(client, db, org, loc, {"can_manage_settings": True, "can_manage_campaigns": False})
    r = await client.post("/api/comms/campaigns", headers=H, json={"name": "No", "channel": "sms", "body": "x"})
    assert r.status_code == 403, r.text
    cid = (await client.post("/api/comms/campaigns", headers=tenant,
                             json={"name": "Owner's", "channel": "email", "body": "x"})).json()["id"]
    assert (await client.post(f"/api/comms/campaigns/{cid}/send", headers=H)).status_code == 403


@pytest.mark.asyncio
async def test_settings_role_saved_before_the_right_keeps_running_campaigns(client, tenant, db):
    org, loc = await _shop(client, tenant)
    H = await _staff(client, db, org, loc, {"can_manage_settings": True})
    r = await client.post("/api/comms/campaigns", headers=H, json={"name": "Old", "channel": "email", "body": "x"})
    assert r.status_code == 201, r.text


# ── 2. Only work orders assigned to them ──────────────────────────────────────────────────────
class _O:
    def __init__(self, assigned=None, manager=None):
        self.assigned_to_id, self.manager_id = assigned, manager
        self.location_id, self.status = "L", "new"


def test_own_scope_is_technician_or_manager_only():
    s = AccessScope(employee_id="me", locations=None, own_orders=True)
    assert order_visible(s, _O(assigned="me"))
    assert order_visible(s, _O(manager="me"))
    assert order_visible(s, _O(assigned="other", manager="me"))
    assert not order_visible(s, _O())                      # unassigned: no longer shown
    assert not order_visible(s, _O(assigned="other", manager="boss"))


def _ids(body):
    items = body.get("items", body) if isinstance(body, dict) else body
    return {o["id"] for o in items}


@pytest.mark.asyncio
async def test_own_scope_lists_and_opens_only_assigned_or_managed(client, tenant, scoped):  # noqa: F811
    h, tech, other = scoped["h"], scoped["tech"], scoped["other"]
    mine = await scoped["order"](assignee=tech.id)
    managed = await scoped["order"]()
    r = await client.patch(f"/api/orders/{managed}/assign", headers=tenant,
                           json={"assigned_to_id": other.id, "manager_id": tech.id})
    assert r.status_code == 200, r.text
    unassigned = await scoped["order"]()
    theirs = await scoped["order"](assignee=other.id)

    listed = _ids((await client.get("/api/orders?limit=200", headers=h)).json())
    assert {mine, managed} <= listed
    assert unassigned not in listed and theirs not in listed
    assert (await client.get(f"/api/orders/{managed}", headers=h)).status_code == 200
    assert (await client.get(f"/api/orders/{unassigned}", headers=h)).status_code == 403
    assert (await client.get(f"/api/orders/{theirs}", headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_own_scope_creator_still_sees_the_work_order_they_create(client, tenant, scoped):  # noqa: F811
    """Like Orderry, whoever creates a work order is its manager unless one is picked, so a technician
    limited to their own work orders doesn't lose one the moment they save it."""
    h = scoped["h"]
    cid = (await client.post("/api/clients", json={"name": "Walk-in"}, headers=h)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    r = await client.post("/api/orders", headers=h, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    assert (await client.get(f"/api/orders/{oid}", headers=h)).status_code == 200


@pytest.mark.asyncio
async def test_own_scope_creator_becomes_manager_of_an_unassigned_work_order(client, tenant, db):
    from backend.tests.test_sec_e_scope import _person, _role
    org, loc = await _shop(client, tenant)
    rid = await _role(db, org, "OwnJobs", order_scope="own")          # contacts: all
    tid, T, _ = await _person(client, db, org, loc, rid, "Tom")
    cid = (await client.post("/api/clients", json={"name": "No manager"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", headers=T, json={"client_id": cid, "location_id": loc, "complaint": "x"})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    body = (await client.get(f"/api/orders/{oid}", headers=T))
    assert body.status_code == 200, body.text
    assert body.json()["manager_id"] == tid and body.json().get("assigned_to_id") is None
    # a full-access desk creating one leaves the manager empty, as before
    r = await client.post("/api/orders", headers=tenant, json={"client_id": cid, "location_id": loc, "complaint": "y"})
    assert (await client.get(f"/api/orders/{r.json()['id']}", headers=tenant)).json()["manager_id"] is None
