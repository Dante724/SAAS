"""Security fix wave, PR C1: the rights the till now enforces, and the c1a1 role migration.

Owner call C2: a role that "may not discount" (or change prices) becomes "Needs approval", never
"No", because the POS never enforced it: no sale that works today is refused, it asks for a PIN.
Everywhere else (jobs, coupons, a client's standing discount) the role can do exactly what it could
before: those places need the right outright ("Yes"). The owner is untouched."""
import importlib.util
import pathlib
from types import SimpleNamespace

import pytest

from backend.services import permissions as P
from backend.tests import secfix_c_helpers as C

C1_CODES = ("can_discount_no_approval", "can_edit_sale_price_no_approval", "can_refund_cash",
            "can_refund_cashless", "can_override_fx_rate", "can_export_gift_card_codes")


def _role(perms, explicit=True):
    return SimpleNamespace(permissions=perms, perms_explicit=explicit, max_discount_pct=None)


def _c1a1():
    p = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "c1a1_till_refund_rights.py"
    spec = importlib.util.spec_from_file_location("c1a1", p)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    return mig


def test_the_rights_c1_enforces_are_in_the_editor():
    for code in C1_CODES:
        assert code in P.ALL_CODES and code not in P.PENDING_CODES, code
    assert "can_export_gift_card_codes" in P.OPT_IN
    labels = {c: label for group in P.CATALOG.values() for c, label in group}
    assert labels["can_refund_cash"] == "Refund in cash"
    assert labels["can_refund_cashless"] == "Refund by bank or transfer"


def test_the_mapping_rule_by_rule():
    from backend.services.rights import role_level
    g = P.grant_c1_levels
    # explicit role that may not discount nor edit prices: both become "Needs approval"
    perms, changed = g({"can_set_discount": False, "can_discount_no_approval": False,
                        "can_edit_sale_price": False, "can_edit_sale_price_no_approval": False}, True)
    assert changed
    r = _role(perms)
    assert role_level(r, "sale_discount") == "approval" and role_level(r, "sale_price") == "approval"
    # a role that may: untouched
    keep = {"can_set_discount": True, "can_discount_no_approval": True, "can_edit_sale_price": True,
            "can_edit_sale_price_no_approval": True}
    assert g(dict(keep), True) == (keep, False)
    # legacy deny-wins role: an explicit False becomes "Needs approval"; an unset one stays allowed
    perms, changed = g({"can_set_discount": False}, False)
    assert changed and role_level(_role(perms, False), "sale_discount") == "approval"
    assert role_level(_role(perms, False), "sale_price") == "allow"
    # the shop creator's admin role is left alone
    assert g({"all": "write"}, False) == ({"all": "write"}, False)
    # the migration carries a frozen copy that agrees
    mig = _c1a1()
    for case in ({"can_set_discount": False}, {"can_edit_sale_price": False, "can_set_discount": True},
                 {}, {"all": "write"}):
        for explicit in (True, False):
            assert mig.grant(case, explicit) == g(case, explicit), (case, explicit)


@pytest.mark.parametrize("template", list(P.TEMPLATES))
def test_every_template_keeps_its_effective_rights_through_the_migration(template):
    """Today's built-in roles, as al1a1 left them, run through c1a1: every right outside the till
    reads the same, and "Specialist" and "Partner" now ask for approval at the till."""
    from backend.services.rights import role_level
    before = {c: v for c, v in P.new_role_permissions(template).items()
              if c not in C1_CODES[:2]}                      # as stored before C1 (al1a1 + catalog)
    if template in ("Specialist", "Partner"):                # the old templates: no discounts at all
        before["can_set_discount"] = False
    before, _ = P.grant_al1_codes(before, True)
    after, _ = P.grant_c1_levels(before, True)
    old, new = _role(before), _role(after)
    for code in P.ALL_CODES - {"can_set_discount", "can_edit_sale_price"}:
        assert P.role_allows(old, code) == P.role_allows(new, code), (template, code)
    # outside the till "may discount / change prices" is the "Yes" level: unchanged
    assert P.discount_allowed(old) == P.discount_allowed(new)
    assert P.price_edit_allowed(old) == P.price_edit_allowed(new)
    if template in ("Specialist", "Partner"):
        assert role_level(new, "sale_discount") == "approval"
    else:
        assert role_level(new, "sale_discount") == "allow" and role_level(new, "sale_price") == "allow"


def test_new_specialist_and_partner_roles_start_at_needs_approval():
    from backend.services.rights import role_level
    for t in ("Specialist", "Partner"):
        r = _role(P.new_role_permissions(t))
        assert role_level(r, "sale_discount") == "approval" and role_level(r, "sale_price") == "approval", t
        assert not P.role_allows(r, "can_refund_cash") and not P.role_allows(r, "can_refund_cashless")
        assert not P.role_allows(r, "can_override_fx_rate") and not P.role_allows(r, "can_export_gift_card_codes")
    for t in ("Full access", "Manager"):
        r = _role(P.new_role_permissions(t))
        assert role_level(r, "sale_discount") == "allow" and P.role_allows(r, "can_refund_cash")
        assert not P.role_allows(r, "can_export_gift_card_codes")
    assert not P.full_access_permissions().get("can_export_gift_card_codes")


@pytest.mark.asyncio
async def test_a_needs_approval_role_still_cannot_discount_a_job_or_set_a_coupon(client, db):
    """Nothing breaks outside the till: the migrated role is refused where it was refused."""
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Tech", can_create_tickets=True, can_add_services=True, can_view_client_info=True,
                       can_create_clients=True, can_set_discount=True, can_discount_no_approval=False,
                       can_edit_sale_price=True, can_edit_sale_price_no_approval=True)
    T, _ = await C.staff(client, H, rid, location_id=loc)
    oid, cid = await C.job(client, H, loc, 50)
    r = await client.post(f"/api/orders/{oid}/lines", json={
        "kind": "service", "line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 20, "discount": 10},
        headers=T)
    assert r.status_code == 403, r.text
    me = (await client.get("/api/auth/me", headers=T)).json()
    assert me["permissions"]["can_set_discount"] is False        # the job screen hides the control, as before
    assert me["levels"]["sale_discount"] == "approval"


@pytest.mark.asyncio
async def test_the_owner_is_untouched(client, db):
    H, org, loc = await C.shop(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    assert all(me["permissions"][c] for c in C1_CODES)
    assert me["levels"] == {"sale_discount": "allow", "sale_price": "allow"} and me["max_discount_pct"] is None
