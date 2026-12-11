"""Security fix wave, PR C1 (logic F7, F8, F9): separation of duties in payroll.

- A manager removed a penalty the owner gave them (the same as a bonus to themself).
- A manager made a 5000% commission rule for themself, or edited a shop-wide rule that pays them.
  Rules that pay you are someone else's to change; shop-wide rules are the owner's; amounts are
  bounded (percent 0-100, coefficient 0-10).
- A bonus could be backdated into 2020 or into a month an accrued run already covers. Now: no month
  more than a year back, none an accrued or paid run covers, none in the future."""
from datetime import date, datetime

import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C

PAY_MGR = {"can_manage_payroll": True, "can_view_payroll": True, "can_create_bonuses": True,
           "can_create_penalties": True, "can_accrue_payroll": True, "can_config_exceptional_commissions": True}


async def _setup(client, db):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Payroll", **PAY_MGR)
    M, mid = await C.staff(client, H, rid, location_id=loc, name="Mia")
    return H, org, loc, M, mid


def _rule(employee_id, **kw):
    return {"employee_id": employee_id, "name": "Commission", "event": kw.pop("event", "order_closed"),
            "calc_type": "percent", "amount": 10, "coefficient": 1, **kw}


async def _event(client, H):
    r = await client.get("/api/payroll/rules", headers=H)
    return r.json()["events"][0]


# ── the probes ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_manager_removes_own_penalty(client, db):
    H, org, loc, M, mid = await _setup(client, db)
    r = await client.post("/api/payroll/adjustment", json={"employee_id": mid, "kind": "penalty", "amount": 200,
                                                           "note": "Late"}, headers=H)
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    r = await client.delete(f"/api/payroll/adjustment/{eid}", headers=M)
    assert r.status_code == 403, r.text
    assert "remove your own bonus or penalty" in r.json()["detail"]
    r = await client.delete(f"/api/payroll/adjustment/{eid}", headers=H)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_manager_self_commission_rule(client, db):
    H, org, loc, M, mid = await _setup(client, db)
    ev = await _event(client, H)
    r = await client.post("/api/payroll/rules", json=_rule(mid, event=ev, amount=5000, coefficient=100), headers=M)
    assert r.status_code in (403, 422), r.text
    r = await client.post("/api/payroll/rules", json=_rule(mid, event=ev), headers=M)
    assert r.status_code == 403, r.text
    r = await client.post("/api/payroll/rules", json=_rule(None, event=ev), headers=M)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Only the owner can change rules that cover everyone, including you."
    r = await client.post("/api/payroll/rules", json=_rule(mid, event=ev, amount=5000), headers=H)
    assert r.status_code == 422, r.text
    r = await client.post("/api/payroll/rules", json=_rule(mid, event=ev), headers=H)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_backdate_adjustment_into_paid_month(client, db):
    from backend.models import Employee, PayrollRun
    from backend.services.dates import now_utc
    H, org, loc, M, mid = await _setup(client, db)
    rid = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid, location_id=loc, name="Tom")
    r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 50,
                                                           "month": "2020-01"}, headers=M)
    assert r.status_code == 422, r.text
    assert "in the last year for Tom" in r.json()["detail"]
    # Tom joined long ago; the month before last is accrued
    today = now_utc().date()
    y, m = (today.year, today.month - 2) if today.month > 2 else (today.year - 1, today.month + 10)
    covered = f"{y:04d}-{m:02d}"
    emp = (await db.execute(select(Employee).where(Employee.id == tid))).scalar_one()
    emp.created_at = datetime(2024, 1, 1)
    from calendar import monthrange
    db.add(PayrollRun(org_id=org, employee_id=tid, period_start=date(y, m, 1),
                      period_end=date(y, m, monthrange(y, m)[1]), status="accrued"))
    await db.commit()
    r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 50,
                                                           "month": covered}, headers=M)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "That month's payroll is already accrued. Add it to this month instead."
    r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 50,
                                                           "month": covered}, headers=H)
    assert r.status_code == 409, r.text            # the owner too
    r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 50,
                                                           "month": today.strftime("%Y-%m")}, headers=M)
    assert r.status_code == 201, r.text


# ── the plan's extra tests ───────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_adjustment_month_must_be_real_and_not_future(client, db):
    from backend.services.dates import now_utc
    H, org, loc, M, mid = await _setup(client, db)
    rid = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid, location_id=loc)
    today = now_utc().date()
    nxt = f"{today.year + (today.month == 12):04d}-{(today.month % 12) + 1:02d}"
    for month in (nxt, "2026-13", "soon"):
        r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 5,
                                                               "month": month}, headers=M)
        assert r.status_code == 422, (month, r.text)
    r = await client.post("/api/payroll/adjustment", json={"employee_id": tid, "kind": "bonus", "amount": 5},
                          headers=M)
    assert r.status_code == 201, r.text           # no month: today, as before


@pytest.mark.asyncio
async def test_rules_that_pay_you_cannot_be_edited_or_removed_by_you(client, db):
    from backend.models import CommissionRule
    H, org, loc, M, mid = await _setup(client, db)
    ev = await _event(client, H)
    mine = (await client.post("/api/payroll/rules", json=_rule(mid, event=ev), headers=H)).json()["id"]
    shopwide = (await client.post("/api/payroll/rules", json=_rule(None, event=ev), headers=H)).json()["id"]
    rid = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid, location_id=loc)
    other = (await client.post("/api/payroll/rules", json=_rule(tid, event=ev), headers=M))
    assert other.status_code == 201, other.text      # someone else's rule: as before
    assert (await client.put(f"/api/payroll/rules/{mine}", json=_rule(mid, event=ev, amount=50), headers=M)).status_code == 403
    assert (await client.delete(f"/api/payroll/rules/{mine}", headers=M)).status_code == 403
    assert (await client.put(f"/api/payroll/rules/{shopwide}", json=_rule(None, event=ev, amount=50),
                             headers=M)).status_code == 403
    assert (await client.delete(f"/api/payroll/rules/{shopwide}", headers=M)).status_code == 403
    # moving someone else's rule onto yourself
    r = await client.put(f"/api/payroll/rules/{other.json()['id']}", json=_rule(mid, event=ev), headers=M)
    assert r.status_code == 403, r.text
    db.expire_all()
    assert (await db.execute(select(CommissionRule.active).where(CommissionRule.id == mine))).scalar() is True


@pytest.mark.asyncio
async def test_rule_bounds(client, db):
    H, org, loc, M, mid = await _setup(client, db)
    ev = await _event(client, H)
    for bad in ({"amount": 101}, {"amount": -1}, {"coefficient": 11}, {"coefficient": -0.5},
                {"calc_type": "flat", "amount": 1e12}):
        r = await client.post("/api/payroll/rules", json=_rule(None, event=ev, **bad), headers=H)
        assert r.status_code == 422, (bad, r.text)
    r = await client.post("/api/payroll/rules", json=_rule(None, event=ev, amount=100, coefficient=10), headers=H)
    assert r.status_code == 201, r.text
    r = await client.post("/api/payroll/rules", json=_rule(None, event=ev, calc_type="flat", amount=250), headers=H)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_separation_of_duties_refusals_are_logged(client, db):
    from backend.models import AuditLog
    H, org, loc, M, mid = await _setup(client, db)
    ev = await _event(client, H)
    assert (await client.post("/api/payroll/rules", json=_rule(mid, event=ev), headers=M)).status_code == 403
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                    AuditLog.action == "payroll.refused"))).scalars().all()
    assert rows and rows[0].actor_id == mid
