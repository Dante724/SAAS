"""The finance page's figures and undo actions, server side: operating expenses net out, payroll views
follow the wage's own period, records can be deleted, the payout check counts all card money, a deleted
drawer pay-out leaves the drawer's count, and lists say what each row really allows."""
import csv
import io
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from backend.models import (
    CashDrawerMovement,
    Employee,
    EmployeeBalanceLedger,
    Expense,
    IntegrationMapping,
    Location,
    Organisation,
    PayrollRun,
    Refund,
    Transaction,
)
from backend.services.payroll_views import payslip_rows, wage_in_period
from backend.tests.test_batch2_cash_parity import _loc, _product
from backend.tests.test_qa1213_payroll_pay_flow import _denying, _last_month, _teammate


async def _org(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()["org_id"]


async def _box(client, h, **extra):
    r = await client.post("/api/cash/accounts", json={"name": f"Box {uuid.uuid4().hex[:5]}", **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _txn(client, h, box, kind, amount):
    r = await client.post("/api/cash/transactions", json={
        "account_id": box, "txn_type": kind, "amount": amount, "comment": "t"}, headers=h)
    assert r.status_code == 201, r.text
    return (await _rows(client, h, box))[0]["id"]


async def _ledger(client, h, box=None, **params):
    r = await client.get("/api/cash/transactions", params={**({"account_id": box} if box else {}), **params}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _rows(client, h, box=None):
    return (await _ledger(client, h, box))["items"]


async def _pnl(client, h, **params):
    r = await client.get("/api/finance/pnl", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _summary(client, h, **params):
    r = await client.get("/api/finance/reports/summary", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _expense(client, h, amount=50, **extra):
    r = await client.post("/api/finance/expenses", json={"description": "Rent", "amount": amount, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _recon(client, h, kind):
    items = (await client.get("/api/finance/reconciliation", headers=h)).json()["items"]
    return [i for i in items if i["type"] == kind]


# ── 1: operating expenses ───────────────────────────────────────────────────────────────────

async def test_a_corrected_expense_and_a_reversed_supplier_payment_net_out(client, tenant):
    box = await _box(client, tenant)
    tid = await _txn(client, tenant, box, "expense", 100)
    r = await client.post(f"/api/cash/transactions/{tid}/correct", json={"delta": 40, "reason": "x"}, headers=tenant)
    assert r.status_code == 201, r.text
    assert (await _pnl(client, tenant))["opex"] == 60

    sid = (await client.post("/api/suppliers", json={"name": "S"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/suppliers/{sid}/pay", json={"amount": 100, "account_id": box}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert (await _pnl(client, tenant))["opex"] == 160
    paid = next(t for t in await _rows(client, tenant, box) if t["ref_type"] == "supplier_payment")
    r = await client.post(f"/api/suppliers/{sid}/payments/{paid['id']}/reverse", json={"reason": "x"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert (await _pnl(client, tenant))["opex"] == 60
    assert (await _summary(client, tenant))["total_expenses"] == 60


async def test_a_foreign_cashbox_is_converted_or_named_when_it_has_no_rate(client, tenant):
    r = await client.post("/api/finance/currencies", json={"code": "CHF", "symbol": "CHF", "rate": 2.0}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    await _txn(client, tenant, await _box(client, tenant, currency_code="CHF"), "expense", 100)
    await _txn(client, tenant, await _box(client, tenant, currency_code="SEK"), "expense", 30)
    p, s = await _pnl(client, tenant), await _summary(client, tenant)
    assert p["opex"] == 200 and s["total_expenses"] == 200
    assert p["unconverted"] == s["unconverted"] == [{"code": "SEK", "symbol": "kr", "amount": 30.0}]
    assert p["net_profit"] == s["profit_before_tax"] == -200


async def test_a_customers_own_advance_handed_back_is_no_expense(client, tenant):
    box = await _box(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550001"}, headers=tenant)).json()["id"]
    for kind in ("advance", "payout"):
        r = await client.post(f"/api/clients/{cid}/balance", json={
            "kind": kind, "amount": 80, "account_id": box}, headers=tenant)
        assert r.status_code in (200, 201), r.text
    assert any(t["ref_type"] == "client" and t["amount"] < 0 for t in await _rows(client, tenant, box))
    assert (await _pnl(client, tenant))["opex"] == 0


# ── 3 ───────────────────────────────────────────────────────────────────────────────────────

async def test_accounts_say_which_branch_they_belong_to(client, tenant):
    loc = await _loc(client, tenant)
    tied, shared = await _box(client, tenant, location_id=loc), await _box(client, tenant)
    got = {a["id"]: a["location_id"] for a in (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]}
    assert got[tied] == loc and got[shared] is None


# ── 4 and 5: the wage's own period ──────────────────────────────────────────────────────────

async def _worker(client, h, db, wage_type="fixed", wage=1000):
    r = await client.post("/api/staff/employees", json={
        "name": "Tek", "email": f"{uuid.uuid4().hex}@t.dev", "password": "pw-test-12345"}, headers=h)
    assert r.status_code == 201, r.text
    await db.execute(update(Employee).where(Employee.id == r.json()["id"]).values(wage_type=wage_type, wage_value=wage))
    await db.commit()
    return r.json()["id"]


async def test_payslip_table_and_csv_put_late_pay_in_the_month_it_was_earned(client, tenant, db):
    from backend.services.payroll import CommissionEngine
    org, emp = await _org(client, tenant), await _worker(client, tenant, db)
    ps, pe = _last_month()
    await CommissionEngine(db, org)._post(
        employee_id=emp, entry_type="hourly_wage", amount=Decimal(200), event=None, rule_id=None,
        ref_type="time_entry", ref_id=f"x:{pe}:{pe}", idempotency_key=uuid.uuid4().hex)
    await db.commit()
    now = datetime.utcnow()
    this = now.strftime("%Y-%m")

    async def hourly(month):
        r = await client.get("/api/payroll/calculation", params={"month": month}, headers=tenant)
        return next(i for i in r.json()["items"] if i["employee_id"] == emp)["hourly_total"]
    assert (await hourly(ps[:7]), await hourly(this)) == (200, 0)
    r = await client.get("/api/payroll/calculation/export.csv", params={"month": ps[:7]}, headers=tenant)
    assert next(x for x in csv.DictReader(io.StringIO(r.text)) if x["Employee"] == "Tek")["Hourly"] == "200.0"

    r = await client.post("/api/payroll/run-all", json={
        "period_start": ps, "period_end": pe, "employee_ids": [emp]}, headers=tenant)
    assert r.json()["results"][0]["gross_total"] == 1200, r.text
    first, last = date.fromisoformat(ps), date.fromisoformat(pe)
    slip = await payslip_rows(db, org, emp, ps=first, pe=last, tzname="UTC")
    assert slip["running"] == 1200 and sorted(x["type"] for x in slip["rows"]) == ["base", "hourly wage"]
    after = last + timedelta(days=1)
    later = await payslip_rows(db, org, emp, ps=after, pe=after + timedelta(days=40), tzname="UTC")
    assert later["rows"] == []

    # Reports › Payroll summary puts the same pay in the same month
    async def report(f, t):
        r = await client.get("/api/reports/run/payroll", params={"date_from": str(f), "date_to": str(t)}, headers=tenant)
        d = r.json()
        return dict(zip(d["columns"], next(x for x in d["rows"] if x[0] == "Tek")))
    row = await report(first, last)
    assert (row["Hourly"], row["Base"], row["Total"]) == (200, 1000, 1200)
    assert (await report(after, after + timedelta(days=40)))["Total"] == 0


def test_a_wage_belongs_to_the_days_in_its_reference():
    a, b = date(2026, 11, 1), date(2026, 11, 30)
    late = datetime(2026, 12, 3, 9)
    assert wage_in_period("t:2026-11-30:2026-11-30", late, a, b)
    assert not wage_in_period("t:2026-12-01:2026-12-01", late, a, b)
    assert not wage_in_period("t:bad:worse", late, a, b) and not wage_in_period(None, late, a, b)
    assert wage_in_period(None, datetime(2026, 11, 3), a, b)


async def test_run_all_names_everyone_and_hides_the_raw_error(client, tenant, db, monkeypatch):
    from backend.routers import payroll
    org = await _org(client, tenant)
    emp = await _worker(client, tenant, db)
    ps, pe = _last_month()

    async def broken(*a, **k):
        raise RuntimeError("sqlalche.me/e/20/gkpj secret")
    monkeypatch.setattr(payroll, "_post_accrual", broken)      # fails after the run row was written
    body = {"period_start": ps, "period_end": pe, "employee_ids": [emp]}
    r = await client.post("/api/payroll/run-all", json=body, headers=tenant)
    got = r.json()["results"][0]
    assert got["status"] == "error" and got["employee_name"] == "Tek" and "secret" not in r.text
    assert (await db.execute(select(PayrollRun).where(PayrollRun.org_id == org))).first() is None
    monkeypatch.undo()
    for status in ("accrued", "skipped"):
        got = (await client.post("/api/payroll/run-all", json=body, headers=tenant)).json()["results"][0]
        assert (got["status"], got["employee_name"]) == (status, "Tek")


# ── 7: undo ─────────────────────────────────────────────────────────────────────────────────

async def test_an_expense_can_be_put_right(client, tenant):
    eid = await _expense(client, tenant, 50)
    r = await client.patch(f"/api/finance/expenses/{eid}", json={
        "amount": 75.5, "description": "Power", "category": "Utilities", "expense_date": "2026-11-02"}, headers=tenant)
    assert r.status_code == 200, r.text
    got = (await client.get(f"/api/finance/expenses/{eid}", headers=tenant)).json()
    assert (got["amount"], got["description"], got["category"], got["expense_date"], got["locked_reason"]) == (
        75.5, "Power", "Utilities", "2026-11-02", None)
    for bad in ({"amount": 0}, {"amount": -1}, {"amount": None}, {"description": " "}, {"expense_date": "x"},
                {"status": "nope"}, {"org_id": "x"}):
        assert (await client.patch(f"/api/finance/expenses/{eid}", json=bad, headers=tenant)).status_code == 422, bad
    r = await client.patch(f"/api/finance/expenses/{eid}", json={"location_id": "another-shops"}, headers=tenant)
    assert r.status_code == 404


async def test_a_deleted_expense_leaves_every_list_and_total(client, tenant, db):
    eid = await _expense(client, tenant, 50)
    assert (await _pnl(client, tenant))["opex"] == 50
    r = await client.delete(f"/api/finance/expenses/{eid}", params={"reason": "typed twice"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await _pnl(client, tenant))["opex"] == 0 and (await _summary(client, tenant))["total_expenses"] == 0
    for url in ("expenses", "missing-receipts"):
        assert (await client.get(f"/api/finance/{url}", headers=tenant)).json()["total"] == 0
    assert "Rent" not in (await client.get("/api/finance/export/accountant.csv", headers=tenant)).text
    for call in (client.get, client.delete):
        assert (await call(f"/api/finance/expenses/{eid}", headers=tenant)).status_code == 404
    assert (await client.get(f"/api/finance/attachments/expense/{eid}", headers=tenant)).status_code == 404
    e = (await db.execute(select(Expense).where(Expense.id == eid))).scalar_one()
    assert e.deleted_at and e.deleted_by_id and e.delete_reason == "typed twice"


async def test_an_expense_sent_to_accounting_is_locked(client, tenant, db):
    eid = await _expense(client, tenant)
    db.add(IntegrationMapping(org_id=await _org(client, tenant), integration="qbo", entity_type="expense",
                              local_id=eid, remote_id="9"))
    await db.commit()
    row = (await client.get("/api/finance/expenses", headers=tenant)).json()["items"][0]
    assert row["locked_reason"] == "Already sent to QuickBooks"
    assert (await client.get(f"/api/finance/expenses/{eid}", headers=tenant)).json()["locked_reason"]
    assert (await client.patch(f"/api/finance/expenses/{eid}", json={"amount": 1}, headers=tenant)).status_code == 409
    assert (await client.delete(f"/api/finance/expenses/{eid}", headers=tenant)).status_code == 409


async def _second_branch(client, h):
    r = await client.post("/api/staff/locations", json={"name": "Two"}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _branch_only(client, h, loc):
    r = await client.post("/api/settings/rbac/roles", json={
        "template": "Full access", "name": f"Branch {uuid.uuid4().hex[:4]}", "location_scope": "selected",
        "location_ids": [loc]}, headers=h)
    assert r.status_code in (200, 201), r.text
    return (await _teammate(client, h, r.json()["id"]))[1]


async def test_expense_changes_need_the_right_and_the_branch(client, tenant):
    one, two = await _loc(client, tenant), await _second_branch(client, tenant)
    eid = await _expense(client, tenant, location_id=one)
    _, no_right = await _teammate(client, tenant, await _denying(client, tenant, "can_create_expenses"))
    other = await _branch_only(client, tenant, two)
    for h in (no_right, other):
        assert (await client.patch(f"/api/finance/expenses/{eid}", json={"amount": 1}, headers=h)).status_code == 403
        assert (await client.delete(f"/api/finance/expenses/{eid}", headers=h)).status_code == 403
    mine = await _expense(client, tenant, location_id=two)
    r = await client.patch(f"/api/finance/expenses/{mine}", json={"location_id": one}, headers=other)
    assert r.status_code == 403          # not into a branch they can't use
    r = await client.patch(f"/api/finance/expenses/{mine}", json={"location_id": None}, headers=other)
    assert r.status_code == 403          # nor out of every branch's books
    assert (await client.patch(f"/api/finance/expenses/{mine}", json={"location_id": None}, headers=tenant)).status_code == 200
    # a whole-shop expense is theirs to see, not to change, and the screen is told so
    shop = await _expense(client, tenant)
    assert (await client.patch(f"/api/finance/expenses/{shop}", json={"location_id": two}, headers=other)).status_code == 403
    assert (await client.delete(f"/api/finance/expenses/{shop}", headers=other)).status_code == 403
    assert "whole shop" in (await client.get(f"/api/finance/expenses/{shop}", headers=other)).json()["locked_reason"]
    assert (await client.get(f"/api/finance/expenses/{shop}", headers=tenant)).json()["locked_reason"] is None
    # 14: nor is another branch's expense in their accountant file
    await client.patch(f"/api/finance/expenses/{eid}", json={"description": "Branch one rent"}, headers=tenant)
    assert "Branch one rent" not in (await client.get("/api/finance/export/accountant.csv", headers=other)).text


async def test_freight_a_purchase_order_booked_cannot_be_changed_by_hand(client, tenant):
    eid = await _expense(client, tenant, category="Cost of goods sold",
                         description="Freight on PO PO-1: share of units already sold or used")
    for r in (await client.patch(f"/api/finance/expenses/{eid}", json={"amount": 1}, headers=tenant),
              await client.delete(f"/api/finance/expenses/{eid}", headers=tenant)):
        assert r.status_code == 409 and "purchase order" in r.json()["detail"], r.text


async def test_a_payout_can_be_deleted_by_someone_with_the_right(client, tenant):
    r = await client.post("/api/finance/payouts", json={"gross_amount": 500}, headers=tenant)
    pid = r.json()["id"]
    assert await _recon(client, tenant, "payout_gap")
    _, h = await _teammate(client, tenant, await _denying(client, tenant, "can_delete_transactions"))
    assert (await client.delete(f"/api/finance/payouts/{pid}", headers=h)).status_code == 403
    assert (await client.delete(f"/api/finance/payouts/{pid}", headers=tenant)).status_code == 200
    assert (await client.get("/api/finance/payouts", headers=tenant)).json()["items"] == []
    assert not await _recon(client, tenant, "payout_gap")
    assert (await client.delete(f"/api/finance/payouts/{pid}", headers=tenant)).status_code == 404


async def test_a_bonus_in_a_confirmed_month_cant_be_removed(client, tenant, db):
    emp = await _worker(client, tenant, db)
    ps, pe = _last_month()
    ids = []
    for _ in range(2):
        r = await client.post("/api/payroll/adjustment", json={
            "employee_id": emp, "kind": "bonus", "amount": 10, "month": ps[:7]}, headers=tenant)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    assert (await client.delete(f"/api/payroll/adjustment/{ids[0]}", headers=tenant)).status_code == 200
    await client.post("/api/payroll/run-all", json={
        "period_start": ps, "period_end": pe, "employee_ids": [emp]}, headers=tenant)
    r = await client.delete(f"/api/payroll/adjustment/{ids[1]}", headers=tenant)
    assert r.status_code == 409 and "already confirmed" in r.json()["detail"]
    assert (await db.execute(select(EmployeeBalanceLedger).where(EmployeeBalanceLedger.ref_id == ids[1]))).first() is None


# ── 8 and 9: payouts ────────────────────────────────────────────────────────────────────────

async def test_the_payout_check_counts_counter_sales_and_only_card_accounts(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _product(client, tenant, loc)
    card = await _box(client, tenant, payment_option="card", fee_pct=2)
    bank = await _box(client, tenant)
    r = await client.post("/api/sales", headers=tenant, json={
        "lines": [{"kind": "product", "ref_id": pid, "qty": 1, "unit_price": 50}], "account_id": card, "expected_due": 50})
    assert r.status_code == 201, r.text
    await client.post("/api/finance/payouts", json={"gross_amount": 50, "fee_amount": 1}, headers=tenant)
    assert not await _recon(client, tenant, "payout_gap")
    r = await client.post("/api/cash/transfer", json={
        "from_account_id": card, "to_account_id": bank, "amount": 49}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    assert not await _recon(client, tenant, "payout_gap")       # banking the payout changes nothing
    await client.post("/api/finance/payouts", json={"gross_amount": 20}, headers=tenant)
    gap = (await _recon(client, tenant, "payout_gap"))[0]
    assert gap["title"].startswith("Card deposits and payouts differ by ") and gap["title"].endswith("20")


@pytest.mark.parametrize("bad", [
    {"gross_amount": 0}, {"gross_amount": -5}, {"gross_amount": 10, "fee_amount": -1},
    {"gross_amount": 10, "fee_amount": 11}, {"gross_amount": 10, "net_amount": -1},
    {"gross_amount": 10, "payout_date": "soon"}, {"gross_amount": 1e13}])
async def test_a_payout_that_cant_be_right_is_refused(client, tenant, bad):
    assert (await client.post("/api/finance/payouts", json=bad, headers=tenant)).status_code == 422


@pytest.mark.parametrize("bad", ["NaN", "Infinity"])
async def test_a_payout_must_be_a_real_number(client, tenant, bad):
    r = await client.post("/api/finance/payouts", content=f'{{"gross_amount": {bad}}}',
                          headers={**tenant, "Content-Type": "application/json"})
    assert r.status_code == 422


# ── 11: a drawer pay-out and its transaction are one thing ──────────────────────────────────

async def _drawer(client, h, opening=100):
    r = await client.post("/api/finance/shifts/open", json={
        "location_id": await _loc(client, h), "opening_float": opening}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def _pay_out(client, h, shift, amount=30):
    r = await client.post(f"/api/finance/shifts/{shift}/movement", json={
        "direction": "out", "amount": amount, "note": "oops"}, headers=h)
    assert r.status_code == 201, r.text
    return next(t for t in await _rows(client, h) if t["ref_type"] == "drawer_movement")


async def test_deleting_a_pay_out_takes_it_out_of_the_drawer_and_restoring_puts_it_back(client, tenant, db):
    shift = await _drawer(client, tenant)
    tid = (await _pay_out(client, tenant, shift))["id"]
    current = {"location_id": await _loc(client, tenant)}

    async def moves():
        return len((await client.get("/api/finance/shifts/current", params=current, headers=tenant)).json()["movements"])
    assert (await client.delete(f"/api/cash/transactions/{tid}", headers=tenant)).status_code == 200
    assert await moves() == 0
    assert (await client.post(f"/api/cash/transactions/{tid}/restore", headers=tenant)).status_code == 200
    assert await moves() == 1
    assert (await client.delete(f"/api/cash/transactions/{tid}", headers=tenant)).status_code == 200
    r = await client.post(f"/api/finance/shifts/{shift}/close", json={"closing_float": 100}, headers=tenant)
    assert (r.json()["expected_cash"], r.json()["discrepancy"]) == (100, 0)
    assert (await db.execute(select(CashDrawerMovement.voided_at))).scalar_one() is not None
    # the drawer is counted now: no way back, and the list says so
    row = next(t for t in await _rows(client, tenant) if t["id"] == tid)
    assert row["can_restore"] is False
    assert (await client.post(f"/api/cash/transactions/{tid}/restore", headers=tenant)).status_code == 409


async def test_a_pay_out_of_a_closed_drawer_stays(client, tenant):
    shift = await _drawer(client, tenant)
    t = await _pay_out(client, tenant, shift)
    assert t["can_delete"] is True
    await client.post(f"/api/finance/shifts/{shift}/close", json={"closing_float": 70}, headers=tenant)
    assert next(x for x in await _rows(client, tenant) if x["id"] == t["id"])["can_delete"] is False
    r = await client.delete(f"/api/cash/transactions/{t['id']}", headers=tenant)
    assert r.status_code == 409 and "closed" in r.json()["detail"]


# ── 12 and 13: the ledger ───────────────────────────────────────────────────────────────────

async def test_the_totals_are_the_sums_of_the_columns(client, tenant):
    a, b = await _box(client, tenant), await _box(client, tenant)
    await _txn(client, tenant, a, "income", 1000)
    await client.post("/api/cash/transfer", json={"from_account_id": a, "to_account_id": b, "amount": 400}, headers=tenant)
    got = await _ledger(client, tenant, a, summary=True)
    assert (got["summary"]["income"], got["summary"]["expense"]) == (1000, 400)
    assert got["items"][0]["balance_after"] == 600 and got["items"][0]["balance_hidden"] is False


async def test_a_hidden_balance_is_hidden_row_by_row(client, tenant):
    box = await _box(client, tenant, allowed_actions=["transactions", "income", "expense"])
    await _txn(client, tenant, box, "income", 77)
    _, h = await _teammate(client, tenant, await _denying(client, tenant, "can_manage_accounts"))
    row = (await _rows(client, h, box))[0]
    assert row["balance_after"] is None and row["balance_hidden"] is True
    rows = list(csv.DictReader(io.StringIO((await client.get("/api/finance/export/accountant.csv", headers=h)).text)))
    assert [r["Balance after"] for r in rows if r["Income"] == "77.00"] == [""]


async def test_each_row_says_what_the_endpoints_allow(client, tenant):
    a, b = await _box(client, tenant), await _box(client, tenant)
    gone = await _txn(client, tenant, a, "expense", 5)
    await client.delete(f"/api/cash/transactions/{gone}", headers=tenant)
    await _txn(client, tenant, a, "income", 1000)
    await client.post("/api/cash/transfer", json={"from_account_id": a, "to_account_id": b, "amount": 4}, headers=tenant)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550002"}, headers=tenant)).json()["id"]
    await client.post(f"/api/clients/{cid}/balance", json={"kind": "advance", "amount": 8, "account_id": a}, headers=tenant)
    rows = await _rows(client, tenant, a)
    flags = {r["id"]: (r["can_correct"], r["can_delete"], r["can_restore"]) for r in rows}
    kind = {("client" if r["ref_type"] == "client" else r["status"] if r["status"] == "deleted" else r["txn_type"]):
            flags[r["id"]] for r in rows}
    assert kind == {"client": (False, False, False), "deleted": (False, False, True),
                    "income": (True, True, False), "transfer": (False, True, False)}
    _, h = await _teammate(client, tenant, await _denying(client, tenant, "can_correct_transactions",
                                                          "can_delete_transactions"))
    assert not any(r["can_correct"] or r["can_delete"] or r["can_restore"] for r in await _rows(client, h, a))
    # and they are what really happens
    for r in rows:
        x = await client.post(f"/api/cash/transactions/{r['id']}/correct", json={"delta": 1, "reason": "x"}, headers=tenant)
        assert (x.status_code == 201) is r["can_correct"], x.text
        x = await client.post(f"/api/cash/transactions/{r['id']}/restore", headers=tenant)
        assert (x.status_code == 200) is r["can_restore"], x.text
        x = await client.delete(f"/api/cash/transactions/{r['id']}", headers=tenant)
        assert (x.status_code == 200) is (r["can_delete"] or r["can_restore"]), x.text   # restored above


async def test_net_amount_is_the_figure_after_live_corrections(client, tenant):
    box = await _box(client, tenant)
    tid = await _txn(client, tenant, box, "expense", 100)
    for delta in (40, -5):
        r = await client.post(f"/api/cash/transactions/{tid}/correct", json={"delta": delta, "reason": "x"}, headers=tenant)
        assert r.status_code == 201, r.text
    rows = {r["id"]: r for r in await _rows(client, tenant, box)}
    assert rows[tid]["amount"] == -100 and rows[tid]["net_amount"] == -65
    last = next(r for r in rows.values() if r["amount"] == -5)
    assert last["net_amount"] == -5
    await client.delete(f"/api/cash/transactions/{last['id']}", headers=tenant)
    assert next(r for r in await _rows(client, tenant, box) if r["id"] == tid)["net_amount"] == -60


# ── 14, 15, 20 ──────────────────────────────────────────────────────────────────────────────

async def test_the_accountant_file_is_in_shop_time_with_a_currency(client, tenant, db):
    await db.execute(update(Organisation).values(timezone="Asia/Kolkata"))
    await db.commit()
    box = await _box(client, tenant, currency_code="CHF")
    tid = await _txn(client, tenant, box, "income", 7)
    await db.execute(update(Transaction).where(Transaction.id == tid).values(actual_date=datetime(2025, 12, 31, 21, 0)))
    await db.commit()
    await _expense(client, tenant, 9, expense_date="2026-01-05")
    base = (await client.get("/api/cash/total-money", headers=tenant)).json()["base"]
    r = await client.get("/api/finance/export/accountant.csv?date_from=2026-01-01&date_to=2026-01-31", headers=tenant)
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [(x["Date"], x["Currency"]) for x in rows] == [("2026-01-01 02:30", "CHF"), ("2026-01-05", base)]


async def test_the_overview_follows_the_branch_like_the_pnl(client, tenant):
    one, two = await _loc(client, tenant), await _second_branch(client, tenant)
    await _expense(client, tenant, 30, location_id=one)
    await _expense(client, tenant, 5, location_id=two)
    s, p = await _summary(client, tenant, location_id=two), await _pnl(client, tenant, location_id=two)
    assert s["total_expenses"] == p["opex"] == 5 and s["profit_before_tax"] == -5
    assert s["location_name"] == p["location_name"] == "Two"
    whole = await _summary(client, tenant)
    assert whole["total_expenses"] == 35 and whole["location_name"] is None
    assert (await _pnl(client, tenant))["location_name"] is None
    h = await _branch_only(client, tenant, two)
    assert (await client.get("/api/finance/reports/summary", params={"location_id": one}, headers=h)).status_code == 403
    assert (await _summary(client, h))["location_name"] == "Two"


async def test_missing_receipts_use_shop_days_and_the_cashboxs_symbol(client, tenant, db):
    await db.execute(update(Organisation).values(timezone="Asia/Kolkata"))
    await db.commit()
    foreign = await _txn(client, tenant, await _box(client, tenant, currency_code="EUR"), "expense", 7)
    home = await _txn(client, tenant, await _box(client, tenant), "expense", 8)
    await db.execute(update(Transaction).values(actual_date=datetime(2025, 12, 31, 21, 0)))
    await db.commit()
    got = {i["id"]: i for i in (await client.get("/api/finance/missing-receipts", headers=tenant)).json()["items"]}
    assert got[foreign]["date"] == "2026-01-01"
    assert got[foreign]["currency_symbol"] == "€" and got[home]["currency_symbol"] is None


# ── 19 ──────────────────────────────────────────────────────────────────────────────────────

async def test_a_drawer_looked_at_leaves_the_list(client, tenant, db):
    shift = await _drawer(client, tenant)
    assert (await client.post(f"/api/finance/shifts/{shift}/review", headers=tenant)).status_code == 409   # still open
    await client.post(f"/api/finance/shifts/{shift}/close", json={"closing_float": 90}, headers=tenant)
    item = (await _recon(client, tenant, "drawer_unbalanced"))[0]
    place = (await db.execute(select(Location.name))).scalars().first()
    assert item["ref_type"] == "shift" and item["ref_id"] == shift
    assert item["title"].startswith("Drawer ") and item["title"].endswith("10 short")
    assert item["detail"].startswith(f"{place}, closed ") and "—" not in item["detail"]
    _, h = await _teammate(client, tenant, await _denying(client, tenant, "can_view_finance"))
    assert (await client.post(f"/api/finance/shifts/{shift}/review", headers=h)).status_code == 403
    r = await client.post(f"/api/finance/shifts/{shift}/review", json={"note": "Coffee money"}, headers=tenant)
    assert r.status_code == 200 and r.json()["review_note"] == "Coffee money" and r.json()["reviewed_by"], r.text
    assert not await _recon(client, tenant, "drawer_unbalanced")
    row = (await client.get("/api/finance/shifts", headers=tenant)).json()["items"][0]
    assert row["reviewed_at"] and row["discrepancy"] == -10


async def test_refunds_and_runs_come_in_pages(client, tenant, db):
    org, loc = await _org(client, tenant), await _loc(client, tenant)
    emp = await _worker(client, tenant, db)
    box = await _box(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550003"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc}, headers=tenant)).json()["id"]
    for n in range(3):
        db.add(Refund(org_id=org, order_id=oid, account_id=box, amount=n + 1))
        db.add(PayrollRun(org_id=org, employee_id=emp, period_start=date(2026, n + 1, 1), period_end=date(2026, n + 1, 28),
                          base_salary=10, gross_total=10, status="void" if n == 0 else "accrued"))
    await db.commit()
    for url in ("/api/returns/refunds", "/api/payroll/runs"):
        whole = (await client.get(url, headers=tenant)).json()
        assert (whole["total"], len(whole["items"])) == (3, 3)
        pages = [(await client.get(url, params={"skip": s, "limit": 2}, headers=tenant)).json() for s in (0, 2)]
        assert [len(p["items"]) for p in pages] == [2, 1] and pages[1]["total"] == 3
        assert [i["id"] for p in pages for i in p["items"]] == [i["id"] for i in whole["items"]]
    assert pages[0]["totals"]["gross_total"] == pages[1]["totals"]["gross_total"] == 20
    assert pages[0]["items"][0]["employee_id"] == emp


async def test_reconciliation_links_to_the_invoice_and_the_supplier(client, tenant, db):
    from backend.models import Invoice, Supplier
    org = await _org(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550004"}, headers=tenant)).json()["id"]
    inv = Invoice(org_id=org, client_id=cid, invoice_number="INV-77", total=100, subtotal=100, amount_paid=105, status="paid")
    sup = Supplier(org_id=org, name="Parts Co", client_id=cid, balance=12)
    db.add_all([inv, sup])
    await db.commit()
    paid, drift = (await _recon(client, tenant, "double_paid"))[0], (await _recon(client, tenant, "supplier_drift"))[0]
    assert (paid["ref_type"], paid["ref_id"]) == ("invoice", inv.id)
    assert (drift["ref_type"], drift["ref_id"]) == ("supplier", sup.id)
    from backend.services.currency import org_money
    money = await org_money(db, org)
    assert paid["title"] == f"Invoice INV-77 overpaid by {money(5)}" and money(5) != "5"
    assert paid["detail"] == f"Paid {money(105)} on a {money(100)} invoice."
