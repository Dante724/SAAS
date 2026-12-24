"""The role card, the role editor and the server agree on what a role can do (24 Dec 2026).

A seeded legacy technician (perms_explicit False, 65 stored codes) showed "Can do 65" on its card
and 62 in the editor while role_allows granted 58: the card ignored rights a role has no value
for, the editor didn't know the always-opt-in codes. The role list now sends `effective` (what
role_allows grants for every catalogue code) and both screens read it; saving the editor with no
changes must leave every right exactly as it was.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Role
from backend.services import permissions as P


async def _owner(client):
    r = await client.post("/api/auth/register", json={"org_name": "Shop", "name": "Owner",
                                                      "email": f"o-{uuid.uuid4().hex[:8]}@test.dev", "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed_technician_perms() -> dict:
    from scripts.seed import TECHNICIAN_FINANCE_DENIALS
    return {**P.TEMPLATES["Specialist"], **{code: False for code in TECHNICIAN_FINANCE_DENIALS}}


async def _legacy_technician(client, db, H) -> str:
    r = await client.post("/api/settings/rbac/roles", json={"name": "technician", "permissions": {}}, headers=H)
    assert r.status_code == 201, r.text
    role = (await db.execute(select(Role).where(Role.id == r.json()["id"]))).scalar_one()
    role.permissions = _seed_technician_perms()
    role.perms_explicit = False
    await db.commit()
    return role.id


async def _allowed(db, role_id) -> dict:
    db.expire_all()
    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one()
    return {c: P.role_allows(role, c) for c in sorted(P.STORED_CODES)}


@pytest.mark.asyncio
async def test_role_list_sends_what_the_server_grants(client, db):
    H = await _owner(client)
    rid = await _legacy_technician(client, db, H)
    items = (await client.get("/api/settings/rbac/roles", headers=H)).json()["items"]
    tech = next(i for i in items if i["id"] == rid)
    want = {c: v for c, v in (await _allowed(db, rid)).items() if c in P.ALL_CODES}
    assert tech["effective"] == want
    # the codes the old screens counted as on while the server refuses them
    for code in ("can_change_kit_price", "can_use_sense_suggestions", "can_approve_agent_sends",
                 "can_override_reservation", "can_merge_products", "can_export_gift_card_codes",
                 "can_manage_campaigns"):
        assert tech["effective"][code] is False, code
    assert sum(tech["effective"].values()) < len(P.ALL_CODES) - len(
        [c for c, v in tech["permissions"].items() if v is False and c in P.ALL_CODES])


@pytest.mark.asyncio
async def test_saving_the_editor_unchanged_keeps_every_right(client, db):
    H = await _owner(client)
    rid = await _legacy_technician(client, db, H)
    before = await _allowed(db, rid)
    tech = next(i for i in (await client.get("/api/settings/rbac/roles", headers=H)).json()["items"] if i["id"] == rid)
    # what the editor sends when opened and saved: every switch as shown, from `effective`
    body = {"name": tech["name"], "permissions": dict(tech["effective"]),
            **{k: tech[k] for k in ("contact_scope", "order_scope", "location_scope", "location_ids",
                                    "warehouse_scope", "warehouse_ids", "account_ids", "payroll_scope",
                                    "payroll_visibility_days", "hidden_status_keys", "home_feed_sources",
                                    "home_route", "max_discount_pct", "report_keys", "price_type_ids")}}
    r = await client.put(f"/api/settings/rbac/roles/{rid}", json=body, headers=H)
    assert r.status_code == 200, r.text
    assert await _allowed(db, rid) == before
    assert r.json()["effective"] == {c: v for c, v in before.items() if c in P.ALL_CODES}
