"""Who may do what with the new features: every built-in role, and roles with one right on or off."""
import pytest

from backend.services.permissions import TEMPLATES, new_role_permissions
from backend.tests.test_batch4_perms import _me, _staff

ROLES = {**{name: new_role_permissions(name) for name in TEMPLATES},
         "Nothing": new_role_permissions(None),
         "Specialist, no contact details": new_role_permissions("Specialist", {"can_view_client_info": False}),
         "Specialist, no adding contacts": new_role_permissions("Specialist", {"can_create_clients": False}),
         "Specialist, assigns work": new_role_permissions("Specialist", {"can_assign_staff": True}),
         "Specialist, own tasks only": new_role_permissions("Specialist", {"can_assign_staff": False})}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ROLES)
async def test_each_role_gets_exactly_what_its_rights_say(client, tenant, db, name):
    may = ROLES[name].get
    org = (await _me(client, tenant))["org_id"]
    h, _, _ = await _staff(client, db, org, "role@x.co", perms=ROLES[name])
    want = lambda ok, good=200: good if ok else 403                             # noqa: E731

    async def call(method, url, expect, who=h, **body):
        r = await client.request(method, url, headers=who, **({"json": body} if body else {}))
        assert r.status_code == expect, f"{name}: {method} {url} gave {r.status_code}, not {expect}: {r.text[:200]}"
        return r.json() if r.content else None

    # Delivery addresses: reading needs contact details, changing needs adding contacts
    c = (await call("POST", "/api/clients", 201, tenant, name="Asha"))["id"]
    url = f"/api/clients/{c}/delivery-addresses"
    a = (await call("POST", url, 201, tenant, label="Home"))["id"]
    await call("GET", url, want(may("can_view_client_info")))
    await call("POST", url, want(may("can_create_clients"), 201), label="Office")
    await call("PATCH", f"{url}/{a}", want(may("can_create_clients")), label="House")
    await call("DELETE", f"{url}/{a}", want(may("can_create_clients")))

    # Tasks: someone else's task stays hidden without the right to assign work
    boss = bool(may("can_assign_staff"))
    me = (await call("GET", "/api/auth/me", 200, tenant))["id"]
    t = (await call("POST", "/api/tasks", 201, tenant, title="Owner's", assigned_to_id=me))["id"]
    await call("POST", f"/api/tasks/{t}/comments", 201, tenant, body="Only us", is_private=True)
    note = (await call("GET", f"/api/tasks/{t}/feed", 200, tenant))["items"][0]
    seen = await call("GET", f"/api/tasks/{t}/feed", 200 if boss else 404)
    assert "Only us" not in str(seen)
    for method, path, body in (("PATCH", "", {"body": "changed"}), ("DELETE", "", {}),
                               ("PATCH", "/visibility", {"visibility": "client"})):
        await call(method, f"/api/tasks/{t}/comments/{note['id']}{path}", 404, **body)      # never another person's
    await call("PATCH", f"/api/tasks/{t}", 200 if boss else 404,
               recurrence_rule='{"frequency": "daily", "interval": 1}', description_html="<p>x</p>")

    # Task templates: own ones are anyone's, the shop's need the right to assign work
    shared = (await call("POST", "/api/task-templates", 201, tenant, name="Shop", title="Shop"))["id"]
    private = (await call("POST", "/api/task-templates", 201, tenant, name="Mine", title="Mine", is_personal=True))["id"]
    await call("PATCH", f"/api/task-templates/{shared}", want(boss), name="Shop 2")
    await call("POST", "/api/task-templates", want(boss, 201), name="New", title="New")
    own = (await call("POST", "/api/task-templates", 201, name="Own", title="Own", is_personal=True))["id"]
    await call("PATCH", f"/api/task-templates/{own}", 200, name="Own 2")
    await call("PATCH", f"/api/task-templates/{own}", want(boss), is_personal=False)
    listed = {x["id"] for x in (await call("GET", "/api/task-templates", 200))["items"]}
    assert shared in listed and private not in listed
    for method, path in (("PATCH", ""), ("DELETE", ""), ("POST", "/apply")):
        await call(method, f"/api/task-templates/{private}{path}", 404, **({"name": "x"} if method == "PATCH" else {}))
    await call("DELETE", f"/api/task-templates/{shared}", want(boss))

    # Money, stock and settings that gained a field
    await call("POST", "/api/finance/expenses", want(may("can_create_expenses"), 201), description="Tea", amount=3, status="paid")
    await call("GET", "/api/finance/expenses", want(may("can_view_finance")))
    part = (await call("POST", "/api/inventory/parts", 201, tenant, name="Screen"))["id"]
    await call("PUT", f"/api/inventory/parts/{part}", want(may("can_edit_products")), name="Screen", track_inventory=False)
    await call("PUT", "/api/staff/company", want(may("can_manage_settings")), enable_asset_tracking=True)


@pytest.mark.asyncio
async def test_a_role_limited_to_its_own_contacts_cannot_reach_other_addresses(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    h, _, _ = await _staff(client, db, org, "own@x.co", perms=new_role_permissions("Specialist"), contact_scope="own")
    c = (await client.post("/api/clients", json={"name": "Asha"}, headers=tenant)).json()["id"]
    await client.patch(f"/api/clients/{c}", json={"manager_id": (await _me(client, tenant))["id"]}, headers=tenant)
    url = f"/api/clients/{c}/delivery-addresses"
    assert (await client.get(url, headers=h)).status_code == 403
    assert (await client.post(url, json={"label": "x"}, headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_another_shop_sees_none_of_it(client, tenant, db):
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "O", "email": "other@y.co",
                                                      "password": "Pw-1234567890"})
    assert r.status_code in (200, 201), r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    c = (await client.post("/api/clients", json={"name": "Asha"}, headers=tenant)).json()["id"]
    t = (await client.post("/api/tasks", json={"title": "x"}, headers=tenant)).json()["id"]
    p = (await client.post("/api/task-templates", json={"name": "n", "title": "x"}, headers=tenant)).json()["id"]
    for url in (f"/api/clients/{c}/delivery-addresses", f"/api/tasks/{t}/feed"):
        assert (await client.get(url, headers=h)).status_code == 404, url
    assert (await client.post(f"/api/task-templates/{p}/apply", headers=h)).status_code == 404
    assert (await client.get("/api/task-templates", headers=h)).json()["items"] == []
