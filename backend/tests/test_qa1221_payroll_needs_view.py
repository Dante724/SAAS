"""QA 21 Dec 2026 (H1): a role built from Manager with the Payroll group switched off kept "Manage
payroll runs and schedules" (it sat under Administration). With it alone the role saw everyone's
pay and paid salaries out of a cashbox. Pay amounts now also need "View payroll calculation", and
paying out or voiding a run also needs "Confirm pay"."""
import pytest

from backend.services.permissions import CATALOG
from backend.tests.test_sec_e_scope import _person, _role, two_branches  # noqa: F401  (fixture)

SEES_PAY = [("get", "/api/payroll/calculation?month=2026-11"),
            ("get", "/api/payroll/calculation/detail?employee_id=x&month=2026-11"),
            ("get", "/api/payroll/calculation/export.csv?month=2026-11"),
            ("get", "/api/payroll/runs"),
            ("get", "/api/payroll/rules"),
            ("get", "/api/payroll/coefficients")]
PAYS_OUT = [("get", "/api/payroll/pay-accounts", None),
            ("post", "/api/payroll/runs/nope/pay", {"account_id": "x"}),
            ("post", "/api/payroll/runs/nope/void", {"reason": "test"})]


def test_manage_payroll_is_in_the_payroll_group():
    codes = {g: {c for c, _ in rows} for g, rows in CATALOG.items()}
    assert "can_manage_payroll" in codes["Payroll"]
    assert "can_manage_payroll" not in codes["Administration"]


@pytest.mark.asyncio
async def test_manage_payroll_alone_sees_no_pay(client, db, two_branches):
    s = two_branches
    role = await _role(db, s["org"], "Payroll off", perms_explicit=True,
                       permissions={"can_manage_payroll": True, "can_view_finance": True})
    emp_id, P, _ = await _person(client, db, s["org"], s["l1"], role, "Fay")
    for method, url in SEES_PAY:
        r = await getattr(client, method)(url, headers=P)
        assert r.status_code == 403, (url, r.text)
        assert r.headers.get("X-Missing-Permission") == "can_view_payroll", url
        assert "View payroll calculation" in r.json()["detail"]
    for method, url, body in PAYS_OUT:
        r = await (client.get(url, headers=P) if method == "get" else client.post(url, headers=P, json=body))
        assert r.status_code == 403, (url, r.text)
        assert r.headers.get("X-Missing-Permission") == "can_view_payroll", url
    # someone else's balance and payroll statement
    owner = (await client.get("/api/auth/me", headers=s["H"])).json()["id"]
    assert (await client.get(f"/api/payroll/balance/{owner}", headers=P)).status_code == 403


@pytest.mark.asyncio
async def test_paying_out_needs_confirm_pay(client, db, two_branches):
    s = two_branches
    role = await _role(db, s["org"], "Payroll viewer", perms_explicit=True,
                       permissions={"can_manage_payroll": True, "can_view_payroll": True})
    _, P, _ = await _person(client, db, s["org"], s["l1"], role, "Vic")
    assert (await client.get("/api/payroll/runs", headers=P)).status_code == 200
    assert (await client.get("/api/payroll/calculation?month=2026-11", headers=P)).status_code == 200
    for method, url, body in PAYS_OUT:
        r = await (client.get(url, headers=P) if method == "get" else client.post(url, headers=P, json=body))
        assert r.status_code == 403, (url, r.text)
        assert r.headers.get("X-Missing-Permission") == "can_accrue_payroll", url
        assert "Confirm pay" in r.json()["detail"]
