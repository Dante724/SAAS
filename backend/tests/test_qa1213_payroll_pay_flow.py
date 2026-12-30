"""QA 2026-12-13, payroll can be paid from the web (bug 6) and a payout that empties a till says so (bug 26).

- "Run payroll" saves drafts, but nothing could turn a draft into an accrual, so it could never be paid.
- A draft could not be thrown away, and running payroll twice piled up a second draft for the same people.
- Paying from a till with too little in it took the till negative without a word.
"""
import uuid
from datetime import date, timedelta

import pytest


async def _register(client):
    email = f"pf-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _denying(client, H, *codes):
    r = await client.post("/api/settings/rbac/roles", json={"template": "Full access",
        "name": f"No {codes[0]} {uuid.uuid4().hex[:4]}", "permissions": {c: False for c in codes}}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _teammate(client, H, role_id):
    email = f"tm-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Tech", "email": email, "password": "pw-test-12345", "role_id": role_id}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return r.json()["id"], {"Authorization": f"Bearer {tok.json()['access_token']}"}


def _last_month():
    end = date.today().replace(day=1) - timedelta(days=1)
    return end.replace(day=1).isoformat(), end.isoformat()


async def _draft(client, H, emp, ps, pe, base=1000):
    r = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": base, "draft": True}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "draft"
    return r.json()["id"]


async def _balance(client, H, emp):
    return (await client.get(f"/api/payroll/balance/{emp}", headers=H)).json()["balance"]


async def _runs(client, H):
    return (await client.get("/api/payroll/runs", headers=H)).json()["items"]


async def _shop(client):
    H = await _register(client)
    emp, _ = await _teammate(client, H, await _denying(client, H, "can_send_sms"))
    return H, emp


@pytest.mark.asyncio
async def test_a_draft_can_be_accrued_and_then_paid(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    assert await _balance(client, H, emp) == pytest.approx(0.0)

    a = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert a.status_code == 200, a.text
    assert a.json()["status"] == "accrued"
    assert a.json()["gross_total"] == pytest.approx(1000.0)
    assert await _balance(client, H, emp) == pytest.approx(1000.0)
    row = next(r for r in await _runs(client, H) if r["id"] == run_id)
    assert row["status"] == "accrued" and row["accrued_at"]

    till = (await client.post("/api/cash/accounts", json={"name": "Till"}, headers=H)).json()["id"]
    paid = await client.post(f"/api/payroll/runs/{run_id}/pay", json={"account_id": till}, headers=H)
    assert paid.status_code == 200, paid.text
    assert await _balance(client, H, emp) == pytest.approx(0.0)

    again = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert again.status_code == 409          # only a draft can be accrued


@pytest.mark.asyncio
async def test_accruing_a_draft_needs_the_accrue_payroll_permission(client):
    H, emp = await _shop(client)
    _, T = await _teammate(client, H, await _denying(client, H, "can_accrue_payroll"))
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    r = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=T)
    assert r.status_code == 403
    assert next(x for x in await _runs(client, H) if x["id"] == run_id)["status"] == "draft"


@pytest.mark.asyncio
async def test_a_draft_for_the_running_month_cannot_be_accrued_yet(client):
    from backend.models import Organisation
    from backend.services.dates import today_in
    H, emp = await _shop(client)
    today = today_in(Organisation.__table__.c.timezone.default.arg)
    run_id = await _draft(client, H, emp, today.replace(day=1).isoformat(), today.isoformat())
    r = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert r.status_code == 400
    assert "month" in r.json()["detail"]


@pytest.mark.asyncio
async def test_a_draft_is_not_accrued_over_an_existing_accrual(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    # someone accrued the same month by another route in the meantime
    r = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)
    assert r.status_code == 201, r.text
    a = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert a.status_code == 404      # accruing the month threw the stale draft away
    assert await _balance(client, H, emp) == pytest.approx(1000.0)   # paid once, not twice


@pytest.mark.asyncio
async def test_a_draft_can_be_discarded_but_an_accrual_cannot(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    d = await client.delete(f"/api/payroll/runs/{run_id}", headers=H)
    assert d.status_code == 200, d.text
    assert all(r["id"] != run_id for r in await _runs(client, H))

    accrued = (await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)).json()["id"]
    d2 = await client.delete(f"/api/payroll/runs/{accrued}", headers=H)
    assert d2.status_code == 409             # an accrual is voided with a reason, not deleted
    assert any(r["id"] == accrued for r in await _runs(client, H))


@pytest.mark.asyncio
async def test_discarding_a_draft_needs_the_accrue_payroll_permission(client):
    H, emp = await _shop(client)
    _, T = await _teammate(client, H, await _denying(client, H, "can_accrue_payroll"))
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    assert (await client.delete(f"/api/payroll/runs/{run_id}", headers=T)).status_code == 403


@pytest.mark.asyncio
async def test_running_payroll_twice_does_not_pile_up_drafts(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    body = {"period_start": ps, "period_end": pe, "employee_ids": [emp], "draft": True}
    first = await client.post("/api/payroll/run-all", json=body, headers=H)
    assert first.status_code == 201 and first.json()["accrued"] == 1, first.text
    second = await client.post("/api/payroll/run-all", json=body, headers=H)
    assert second.status_code == 201, second.text
    assert second.json()["accrued"] == 0 and second.json()["skipped"] == 1
    assert "draft" in second.json()["results"][0]["reason"]

    single = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 5, "draft": True}, headers=H)
    assert single.status_code == 409
    assert len([r for r in await _runs(client, H) if r["employee_id"] == emp]) == 1


@pytest.mark.asyncio
async def test_no_draft_is_saved_over_a_month_already_accrued(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    r = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)
    assert r.status_code == 201, r.text
    bulk = await client.post("/api/payroll/run-all", json={
        "period_start": ps, "period_end": pe, "employee_ids": [emp], "draft": True}, headers=H)
    assert bulk.json()["skipped"] == 1 and bulk.json()["accrued"] == 0


@pytest.mark.asyncio
async def test_paying_more_than_the_till_holds_goes_through_and_says_so(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    run_id = (await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)).json()["id"]
    till = (await client.post("/api/cash/accounts", json={"name": "Till"}, headers=H)).json()["id"]
    paid = await client.post(f"/api/payroll/runs/{run_id}/pay", json={"account_id": till}, headers=H)
    assert paid.status_code == 200, paid.text          # a warning, not a block
    assert paid.json()["overdrawn"] is True
    assert paid.json()["account_balance"] == pytest.approx(-1000.0)


# ── PR 315 review fixes ──────────────────────────────────────────────────────

async def _bonus(client, H, emp, ps, amount=200, kind="bonus"):
    r = await client.post("/api/payroll/adjustment", json={
        "employee_id": emp, "kind": kind, "amount": amount, "month": ps[:7]}, headers=H)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_accruing_a_draft_counts_manual_bonuses_and_penalties(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _bonus(client, H, emp, ps, 200)
    await _bonus(client, H, emp, ps, 50, kind="penalty")
    run_id = await _draft(client, H, emp, ps, pe)
    a = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert a.status_code == 200, a.text
    assert a.json()["gross_total"] == pytest.approx(1150.0)
    row = next(r for r in await _runs(client, H) if r["id"] == run_id)
    assert row["bonuses_total"] == pytest.approx(200.0) and row["penalties_total"] == pytest.approx(50.0)
    # the bonus and penalty were on the balance already: accruing posts only the base
    assert await _balance(client, H, emp) == pytest.approx(1150.0)
    till = (await client.post("/api/cash/accounts", json={"name": "Till"}, headers=H)).json()["id"]
    paid = await client.post(f"/api/payroll/runs/{run_id}/pay", json={"account_id": till}, headers=H)
    assert paid.status_code == 200, paid.text
    assert await _balance(client, H, emp) == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_run_all_counts_manual_bonuses(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _bonus(client, H, emp, ps, 200)
    r = await client.post("/api/payroll/run-all", json={
        "period_start": ps, "period_end": pe, "employee_ids": [emp]}, headers=H)
    assert r.status_code == 201, r.text
    res = r.json()["results"][0]
    assert res["status"] == "accrued" and res["gross_total"] == pytest.approx(200.0)
    assert await _balance(client, H, emp) == pytest.approx(200.0)


async def _live(client, H, emp):
    return [r for r in await _runs(client, H) if r["employee_id"] == emp]


@pytest.mark.asyncio
async def test_accruing_with_run_discards_the_stale_draft(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _draft(client, H, emp, ps, pe)
    r = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)
    assert r.status_code == 201, r.text
    assert [x["status"] for x in await _live(client, H, emp)] == ["accrued"]


@pytest.mark.asyncio
async def test_accruing_with_run_all_discards_the_stale_draft(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _draft(client, H, emp, ps, pe)
    r = await client.post("/api/payroll/run-all", json={
        "period_start": ps, "period_end": pe, "employee_ids": [emp]}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["results"][0]["status"] == "accrued"
    assert [x["status"] for x in await _live(client, H, emp)] == ["accrued"]


@pytest.mark.asyncio
async def test_accruing_from_the_calculation_discards_the_stale_draft(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _draft(client, H, emp, ps, pe)
    r = await client.post("/api/payroll/calculation/accrue", json={"employee_id": emp, "month": ps[:7]}, headers=H)
    assert r.status_code == 201, r.text
    assert [x["status"] for x in await _live(client, H, emp)] == ["accrued"]


@pytest.mark.asyncio
async def test_accruing_a_draft_locks_the_employee_row_without_breaking(client):
    # the employee-row lock (SELECT ... FOR KEY SHARE) is a no-op on SQLite and must not error
    H, emp = await _shop(client)
    ps, pe = _last_month()
    run_id = await _draft(client, H, emp, ps, pe)
    a = await client.post(f"/api/payroll/runs/{run_id}/accrue", headers=H)
    assert a.status_code == 200, a.text


@pytest.mark.asyncio
async def test_an_expense_sent_twice_with_one_key_is_recorded_once(client):
    H = await _register(client)
    key = {"Idempotency-Key": f"exp-{uuid.uuid4()}"}
    body = {"category": "Rent", "description": "Rent", "amount": 120}
    a = await client.post("/api/finance/expenses", json=body, headers={**H, **key})
    b = await client.post("/api/finance/expenses", json=body, headers={**H, **key})
    assert a.status_code == 201, a.text
    assert b.status_code == 201, b.text
    assert a.json()["id"] == b.json()["id"]
    items = (await client.get("/api/finance/expenses", headers=H)).json()["items"]
    assert len([e for e in items if e["description"] == "Rent"]) == 1


@pytest.mark.asyncio
async def test_run_for_one_person_counts_manual_bonuses_and_penalties(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _bonus(client, H, emp, ps, 200)
    await _bonus(client, H, emp, ps, 50, kind="penalty")
    r = await client.post("/api/payroll/run", json={
        "employee_id": emp, "period_start": ps, "period_end": pe, "base_salary": 1000}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["gross_total"] == pytest.approx(1150.0)
    assert r.json()["bonuses_total"] == pytest.approx(200.0) and r.json()["penalties_total"] == pytest.approx(50.0)
    assert await _balance(client, H, emp) == pytest.approx(1150.0)
    till = (await client.post("/api/cash/accounts", json={"name": "Till"}, headers=H)).json()["id"]
    paid = await client.post(f"/api/payroll/runs/{r.json()['id']}/pay", json={"account_id": till}, headers=H)
    assert paid.status_code == 200, paid.text
    assert await _balance(client, H, emp) == pytest.approx(0.0)
