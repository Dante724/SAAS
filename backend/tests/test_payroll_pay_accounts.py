"""A role with payroll rights but no finance right (a bookkeeper who only runs payroll) must be
able to choose the account pay comes out of, without seeing account balances (owner 2026-12-17)."""
import pytest

from backend.tests.test_sec_e_scope import _person, _role, two_branches  # noqa: F401  (fixture)


@pytest.mark.asyncio
async def test_payroll_only_role_lists_pay_accounts_without_balances(client, db, two_branches):
    s = two_branches
    H = s["H"]
    till = (await client.post("/api/cash/accounts", headers=H,
                              json={"name": "Front till", "payment_option": "cash"})).json()
    payroll_only = await _role(db, s["org"], "Payroll only", perms_explicit=True,
                               permissions={"can_manage_payroll": True, "can_view_payroll": True,
                                            "can_accrue_payroll": True})
    _, P, _ = await _person(client, db, s["org"], s["l1"], payroll_only, "Pam")

    assert (await client.get("/api/cash/accounts", headers=P)).status_code == 403   # unchanged
    r = await client.get("/api/payroll/pay-accounts", headers=P)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert any(a["id"] == till["id"] and a["name"] == "Front till" for a in items)
    assert all("balance" not in a for a in items)

    # the owner sees balances, for the "left below zero" warning
    own = (await client.get("/api/payroll/pay-accounts", headers=H)).json()["items"]
    assert all("balance" in a for a in own)


@pytest.mark.asyncio
async def test_pay_accounts_refused_without_payroll_right(client, db, two_branches):
    s = two_branches
    r = await client.get("/api/payroll/pay-accounts", headers=s["Z"])
    assert r.status_code == 403
