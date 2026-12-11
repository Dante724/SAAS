"""Security fix wave, PR L: the role-rights framework (owner decision 1). Three-way rights are two
booleans, the discount cap is a role column, every new right is stored on every role from what it
can do today (nothing breaks), and the role editor only shows a right once something enforces it."""
import importlib.util
import itertools
import pathlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.services import permissions as P
from backend.services.rights import discount_decision, role_level, role_value


def _role(perms, explicit=True, **cols):
    return SimpleNamespace(permissions=perms, perms_explicit=explicit, max_discount_pct=cols.get("cap"))


# 20 ─ levels, values and the discount decision
def test_levels_values_and_discount_decision():
    assert role_level(_role({"can_set_discount": False}), "sale_discount") == "deny"
    assert role_level(_role({"can_set_discount": True, "can_discount_no_approval": False}), "sale_discount") == "approval"
    # no value for the new half yet: it follows today's right (a role made after the migration)
    assert role_level(_role({"can_set_discount": True}), "sale_discount") == "allow"
    assert role_level(_role({"can_set_discount": True, "can_discount_no_approval": True}), "sale_discount") == "allow"
    # the invalid pair reads as "No"
    assert role_level(_role({"can_set_discount": False, "can_discount_no_approval": True}), "sale_discount") == "deny"
    assert role_level(None, "sale_discount") == "deny"
    assert role_value(_role({}, cap=Decimal("20")), "max_discount_pct") == Decimal("20")
    assert role_value(_role({}), "max_discount_pct") is None
    with pytest.raises(KeyError):
        role_value(_role({}), "nope")
    d = discount_decision
    assert d("deny", None, 5, True) == "deny"
    assert d("approval", None, 1, True) == "approval"
    assert d("allow", None, 100, True) == "allow"
    assert d("allow", None, 100, False) == "approval"
    assert d("allow", Decimal("20"), 25, False) == "approval"
    assert d("allow", Decimal("20"), 20, False) == "allow"
    assert d("allow", None, 25, False, shop_threshold=20) == "approval"     # NULL cap = the shop's limit
    assert d("allow", None, 25, False, shop_threshold=0) == "allow"


@pytest.mark.asyncio
async def test_perm_level_owner_no_role_and_api_key(client, db):
    from backend.models import Employee
    from backend.services.rights import perm_level, perm_value
    r = await client.post("/api/auth/register", json={
        "org_name": "R Co", "name": "Owner", "email": f"rf-{uuid.uuid4().hex[:8]}@t.dev", "password": "pw-test-12345"})
    owner = (await db.execute(select(Employee).where(Employee.org_id == r.json()["org_id"]))).scalar_one()
    assert await perm_level(db, owner, "sale_discount") == "allow"
    assert await perm_value(db, owner, "max_discount_pct") is None
    roleless = SimpleNamespace(id="x", org_id=owner.org_id, role_id=None, api_key_id=None)
    assert await perm_level(db, roleless, "sale_discount") == "deny"
    api = SimpleNamespace(id=None, org_id=owner.org_id, role_id=None, api_key_id="k")
    assert await perm_level(db, api, "sale_discount") == "deny"      # PR A: a key acts as its creator


# 21
def test_invalid_pair_rejected():
    errs = P.permission_errors({"can_set_discount": False, "can_discount_no_approval": True})
    assert errs and "can_discount_no_approval" in errs[0]
    assert P.permission_errors({"can_set_discount": True, "can_discount_no_approval": True}) == []
    assert P.permission_errors({"can_refund_cash": True}) == []          # pending codes may be stored
    assert P.permission_errors({"can_fly": True})


# 22 ─ no self-widening: caps and new rights
async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "G Co", "name": "Owner", "email": f"rg-{uuid.uuid4().hex[:8]}@t.dev", "password": "pw-test-12345"})
    b = r.json()
    return {"Authorization": f"Bearer {b['access_token']}"}, b["org_id"]


async def _login_as(client, H, role_id):
    email = f"ed-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Editor", "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


@pytest.mark.asyncio
async def test_guard_refuses_wider_cap_and_rights(client, db):
    from backend.models import Role
    H, org = await _register(client)
    editor = Role(org_id=org, name="Lead", perms_explicit=True, max_discount_pct=10,
                  permissions={**{c: True for c in P.ALL_CODES}, "can_refund_cash": False})
    target = Role(org_id=org, name="Desk", perms_explicit=True, permissions={"can_create_tickets": True})
    db.add_all([editor, target])
    await db.commit()
    E = await _login_as(client, H, editor.id)
    r = await client.put(f"/api/settings/rbac/roles/{target.id}", json={"name": "Desk", "max_discount_pct": 15},
                         headers=E)
    assert r.status_code == 403 and "discount limit" in r.json()["detail"]
    r = await client.put(f"/api/settings/rbac/roles/{target.id}", json={"name": "Desk", "max_discount_pct": 10},
                         headers=E)
    assert r.status_code == 200 and r.json()["max_discount_pct"] == 10
    # an unchanged cap is never re-checked; an untouched pending right is kept
    r = await client.put(f"/api/settings/rbac/roles/{target.id}", json={"name": "Desk 2"}, headers=E)
    assert r.status_code == 200 and r.json()["max_discount_pct"] == 10
    r = await client.put(f"/api/settings/rbac/roles/{target.id}",
                         json={"name": "Desk", "permissions": {"can_refund_cash": True}}, headers=E)
    assert r.status_code == 403 and "can_refund_cash" in r.json()["detail"]
    r = await client.put(f"/api/settings/rbac/roles/{target.id}", json={"name": "Desk", "max_discount_pct": 120},
                         headers=H)
    assert r.status_code == 422
    # the owner has no cap
    r = await client.put(f"/api/settings/rbac/roles/{target.id}", json={"name": "Desk", "max_discount_pct": 50},
                         headers=H)
    assert r.status_code == 200 and r.json()["max_discount_pct"] == 50
    cat = (await client.get("/api/settings/rbac/catalog", headers=H)).json()
    assert cat["levels"]["sale_discount"]["codes"] == ["can_set_discount", "can_discount_no_approval"]
    assert cat["limits"]["max_discount_pct"]["max"] == 100


# 23 ─ the migration helper, rule by rule
def test_grant_al1_codes_rules():
    g = P.grant_al1_codes
    # explicit role: each new right copies what it follows
    perms, changed = g({"can_set_discount": True, "can_create_returns": True, "can_transfer_money": False,
                        "can_manage_settings": True, "can_export_clients": False, "can_view_payroll": True,
                        "can_manage_payroll": True, "can_edit_sale_price": True}, True)
    assert changed
    assert perms["can_discount_no_approval"] is True and perms["can_edit_sale_price_no_approval"] is True
    assert all(perms[c] is True for c in ("can_refund_cash", "can_refund_cashless", "can_refund_to_balance",
                                          "can_refund_gift_card"))
    assert perms["can_override_fx_rate"] is False and perms["can_export_whole_shop"] is False
    assert perms["can_view_pay_in_activity_log"] is True and perms["can_approve_time"] is True
    assert perms["can_export_gift_card_codes"] is False
    # legacy deny-wins role: written False only where today's code is off
    perms, _ = g({"can_create_returns": False}, False)
    assert perms["can_refund_cash"] is False and "can_discount_no_approval" not in perms
    assert perms["can_export_gift_card_codes"] is False      # follows nothing
    legacy = SimpleNamespace(permissions=perms, perms_explicit=False)
    assert P.role_allows(legacy, "can_discount_no_approval") and not P.role_allows(legacy, "can_refund_cash")
    # the shop creator's {"all": "write"} role is untouched, and still has no gift-card export
    perms, changed = g({"all": "write"}, False)
    assert perms == {"all": "write"} and not changed
    assert not P.role_allows(SimpleNamespace(permissions=perms, perms_explicit=False), "can_export_gift_card_codes")
    # re-running changes nothing
    once, _ = g({"can_set_discount": True}, True)
    assert g(once, True) == (once, False)


def test_migration_copy_matches_the_service():
    p = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "al1a1_activity_log.py"
    spec = importlib.util.spec_from_file_location("al1a1", p)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    # al1a1 froze the rights it wrote; later FOLLOWS entries have their own migration (p1c01)
    assert mig.FOLLOWS == {c: P.FOLLOWS[c] for c in P.AL1_CODES} and mig.OPT_IN == P.OPT_IN
    samples = [{}, {"all": "write"}, {"can_set_discount": True}, {"can_create_returns": False},
               {c: True for c in P.ALL_CODES}, {c: False for c in P.ALL_CODES}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert mig.grant(perms, explicit) == P.grant_al1_codes(perms, explicit)


# 24 ─ EQUIVALENCE (nothing breaks): after the migration, the new discount decision blocks exactly
# what today's _guard_discount_approval blocks, and the refund and time-approval rights follow
# today's gates
def _old_guard(perms_eff, pct, thr) -> bool:
    """orders._guard_discount_approval, as a pure function: True = blocked."""
    if pct <= 0 or perms_eff.get("can_approve_discount") is not False:
        return False
    if pct >= 100:
        return True
    return thr > 0 and pct > thr


def test_discount_rule_equivalence():
    bools = (True, False)
    for explicit, set_d, approve, pct, thr in itertools.product(
            bools, bools, bools, (0, 5, 20, 25, 99, 100), (0, 20)):
        perms = {"can_set_discount": set_d, "can_approve_discount": approve,
                 "can_create_returns": set_d, "can_manage_payroll": approve}
        new, _ = P.grant_al1_codes(perms, explicit)
        role = SimpleNamespace(permissions=new, perms_explicit=explicit, max_discount_pct=None)
        eff = P.effective_permissions(role)
        old_blocked = _old_guard(eff, pct, thr)
        level = role_level(role, "sale_discount")
        if not eff["can_set_discount"]:
            assert level == "deny"             # today: refused by the can_set_discount check
            continue
        got = discount_decision(level, role_value(role, "max_discount_pct"), pct,
                                P.role_allows(role, "can_approve_discount"), thr)
        assert (got == "approval") == old_blocked, (explicit, set_d, approve, pct, thr, got)
        assert got != "deny"
        for code in ("can_refund_cash", "can_refund_cashless", "can_refund_to_balance", "can_refund_gift_card"):
            assert P.role_allows(role, code) == eff["can_create_returns"]
        assert P.role_allows(role, "can_approve_time") == eff["can_manage_payroll"]


# 25 ─ the role editor tells the truth: pending rights are stored but not shown; the pay right is
def test_catalog_shows_only_enforced_rights():
    assert not set(P.PENDING_CODES) & P.ALL_CODES
    # enforced by the activity list, but not in the editor yet: PR L has no visible change
    assert "can_view_pay_in_activity_log" in P.PENDING_CODES
    assert P.STORED_CODES == P.ALL_CODES | set(P.PENDING_CODES)
    # new_role_permissions keeps its contract (the editor's codes only); a role with no value for a
    # new right reads it from what it follows (role_allows), so roles made between PRs need nothing
    assert set(P.new_role_permissions()) == P.ALL_CODES

    def role(perms):
        return SimpleNamespace(permissions=perms, perms_explicit=True)
    mgr = role(P.new_role_permissions("Manager"))
    assert all(P.role_allows(mgr, c) for c in P.PENDING_CODES if c != "can_export_gift_card_codes")
    assert not P.role_allows(mgr, "can_export_gift_card_codes")
    tech = role(P.new_role_permissions("Specialist"))
    for c in ("can_view_pay_in_activity_log", "can_refund_cash", "can_approve_time", "can_discount_no_approval"):
        assert not P.role_allows(tech, c), c
    # PR C1: the technician templates change prices at the till only with a manager's PIN
    assert P.role_allows(tech, "can_edit_sale_price") and not P.role_allows(tech, "can_edit_sale_price_no_approval")
    full = role(P.new_role_permissions("Full access"))
    assert not P.role_allows(full, "can_export_gift_card_codes") and P.role_allows(full, "can_refund_cash")
    assert not P.role_allows(role(P.new_role_permissions()), "can_refund_cash")
    # a stored value wins over the default
    assert not P.role_allows(role({**P.new_role_permissions("Manager"), "can_refund_cash": False}), "can_refund_cash")


def test_snapshot_keeps_pending_rights():
    perms, _ = P.grant_al1_codes({"can_create_returns": False}, False)      # what al1a1 stored
    legacy = SimpleNamespace(permissions=perms, perms_explicit=False)
    snap = P.explicit_permissions(legacy)
    assert snap["can_override_fx_rate"] is True and snap["can_refund_cash"] is False
    assert snap["can_export_gift_card_codes"] is False


def test_permission_errors_rejects_bad_types():
    with pytest.raises(HTTPException):
        from backend.routers.rbac import _validate
        _validate({"can_refund_cash": "yes"})
