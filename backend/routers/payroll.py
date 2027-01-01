"""Payroll & commissions API (Mandate 1)."""
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import paging as _paging
from backend.db.database import get_db
from backend.services.dates import now_utc, parse_date, shop_today
from backend.models import (
    CommissionRule,
    Employee,
    EmployeeBalanceLedger,
    PayrollRun,
)
from backend.services.auth import assert_not_self, assert_perm, get_current_employee, has_perm, require_perm
from backend.services.payroll import CommissionEngine, _money
from backend.services.payroll_views import (
    adjustments,
    assert_payroll_scope,
    assert_payroll_scope_all,
    commission_breakdown,
    expected_base,
    in_scope,
    is_reversal,
    live_adjustments,
    payroll_scope_ids,
    reversal_key,
    wage_in_period,
)
from backend.services.money import q2
from backend.services.commission_input import check_commission_basis, check_commission_calc_type

log = logging.getLogger("tekly.payroll")

router = APIRouter(prefix="/api/payroll", tags=["payroll"])


def require_perms(*codes: str):
    """Like require_perm, for several rights at once: each is checked in turn, so a refusal names
    the first one missing."""
    async def _checker(
        db: AsyncSession = Depends(get_db),
        current: Employee = Depends(get_current_employee),
    ) -> Employee:
        for code in codes:
            await assert_perm(db, current, code)
        return current
    return _checker


# QA 21 Dec 2026 (H1): Manage payroll alone (it sat under Administration, so a role built with the
# Payroll group switched off kept it) showed everyone's pay and paid salaries out of a cashbox.
# Anything that shows pay amounts also needs View payroll calculation; paying out or voiding a run
# also needs Confirm pay.
SEES_PAY = require_perms("can_manage_payroll", "can_view_payroll")
PAYS_OUT = require_perms("can_manage_payroll", "can_view_payroll", "can_accrue_payroll")

EVENTS = ["order_created", "order_closed", "order_closed_success", "order_closed_fail",
          "labor_performed", "product_sold",
          "assignee_labor", "assignee_product", "task_closed"]  # Build 86 / 144ds
TIMINGS = ["on_close", "immediately", "on_status"]
TERMS = ["any", "on_time", "overdue", "urgent"]
LEVELS = ["generic", "product", "category", "service", "profile"]
_NOT_ACCRUED = ("draft", "void")   # runs that don't hold a period (overlap guards skip them)


async def _audit(db, current, action: str, entity_type: str, entity_id, diff: Optional[dict] = None):
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action=action,
                       entity_type=entity_type, entity_id=entity_id, diff=diff)


def _ser_rule(r: CommissionRule) -> dict:
    return {
        "id": r.id, "employee_id": r.employee_id, "name": r.name, "event": r.event,
        "calc_type": r.calc_type, "percent_basis": r.percent_basis,
        "amount": float(r.amount or 0), "coefficient": float(r.coefficient or 1),
        "category": r.category, "active": r.active,
        "wo_type_id": r.wo_type_id, "calc_timing": r.calc_timing,
        "trigger_status_key": r.trigger_status_key, "term_condition": r.term_condition,
        "cancel_if_deleted": r.cancel_if_deleted, "rule_level": r.rule_level,
        "product_id": r.product_id, "service_id": getattr(r, "service_id", None),
    }



async def _flagged_in_period(db, org_id: str, employee_id: str, ps, pe) -> list:
    """Decision 6: this person's time entries and shifts flagged for review on the shop's days
    ps..pe (the days an accrual's ledger sums cover, _shop_days). Any of them holds the accrual up."""
    from backend.services.dates import day_end_utc, day_start_utc, shop_tzname
    from backend.services.time_review import flagged_time
    tz = await shop_tzname(db, org_id)
    return await flagged_time(db, org_id, [employee_id], day_start_utc(ps, tz), day_end_utc(pe, tz), tz)


async def _assert_period_reviewed(db, org_id: str, employee_id: str, ps, pe) -> None:
    from backend.services.time_review import blocked_detail
    flagged = await _flagged_in_period(db, org_id, employee_id, ps, pe)
    if flagged:
        raise HTTPException(409, blocked_detail(flagged))


async def _shop_days(db, org_id: str, ps, pe) -> tuple:
    """Ledger entries made on the shop's days ps..pe (created_at is naive UTC, periods are shop days)."""
    from backend.services.dates import day_end_utc, day_start_utc, shop_tzname
    tz = await shop_tzname(db, org_id)
    return (EmployeeBalanceLedger.created_at >= day_start_utc(ps, tz),
            EmployeeBalanceLedger.created_at < day_end_utc(pe, tz))


# ── tk02: shop-wide payroll settings ─────────────────────────────────────────
class PayrollSettingsIn(BaseModel):
    task_commission_mode: Optional[str] = None   # split | each_full | first_only


async def _payroll_settings(db, org_id: str) -> dict:
    from backend.services.payroll import TASK_COMMISSION_MODES
    return {"task_commission_mode": await CommissionEngine(db, org_id).task_commission_mode(),
            "task_commission_modes": list(TASK_COMMISSION_MODES)}


@router.get("/settings")
async def get_payroll_settings(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Shop-wide payroll settings, next to the commission rules (Settings > Payroll).

    task_commission_mode  how a "task closed" commission is paid when a task has several assignees:
                          split (default: shared equally, to the cent), each_full (everyone earns
                          the full amount), first_only (only the primary owner).
    task_commission_modes the accepted values, for the picker."""
    return await _payroll_settings(db, current.org_id)


@router.put("/settings")
async def update_payroll_settings(
    data: PayrollSettingsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Change shop-wide payroll settings; send only the fields to change. Applies to tasks
    closed from now on (what was already paid stays as it is)."""
    from backend.models import Organisation
    from backend.services.payroll import TASK_COMMISSION_MODES
    payload = data.model_dump(exclude_unset=True)
    mode = payload.get("task_commission_mode")
    if "task_commission_mode" in payload:
        if mode not in TASK_COMMISSION_MODES:
            raise HTTPException(422, f"task_commission_mode must be one of {list(TASK_COMMISSION_MODES)}")
        org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
        old = await CommissionEngine(db, current.org_id).task_commission_mode()
        org.task_commission_mode = mode
        if old != mode:
            await _audit(db, current, "payroll.settings_update", "organisation", current.org_id,
                         {"task_commission_mode": [old, mode]})
        await db.commit()
    return await _payroll_settings(db, current.org_id)


@router.get("/rules")
async def list_rules(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    rows = (await db.execute(select(CommissionRule).where(
        CommissionRule.org_id == current.org_id, CommissionRule.active == True))).scalars().all()  # noqa: E712
    ids = await payroll_scope_ids(db, current)
    return {"items": [_ser_rule(r) for r in rows if r.employee_id is None or in_scope(ids, r.employee_id)],
            "events": EVENTS}


async def _refuse(db, current, detail: str, diff: dict, status: int = 403):
    """PR C1: a separation-of-duties refusal, logged (committed: nothing else is written yet) before
    it is raised."""
    await _audit(db, current, "payroll.refused", "employee", current.id, {"why": detail, **diff})
    await db.commit()
    raise HTTPException(status, detail)


async def _assert_rule_not_self(db, current, employee_id: Optional[str]) -> None:
    """PR C1 (logic F7): nobody changes a rule that pays them; rules covering everyone (them too)
    are the owner's. The owner answers to no one in their own shop."""
    from backend.services.auth import is_shop_owner
    if await is_shop_owner(db, current):
        return
    if employee_id is None:
        await _refuse(db, current, "Only the owner can change rules that cover everyone, including you.",
                      {"rule": "shop-wide"})
    if employee_id == current.id:
        await _refuse(db, current, "You can't change a commission rule that pays you. Ask the owner or another manager.",
                      {"rule": "own"})


async def _assert_rule_scope(db, current, employee_id: Optional[str]) -> None:
    """A rule for one person needs that person in scope; a shop-wide rule needs an unlimited scope."""
    if employee_id:
        await assert_payroll_scope(db, current, employee_id)
    else:
        await assert_payroll_scope_all(db, current)


class RuleIn(BaseModel):
    employee_id: Optional[str] = None
    name: str = "Commission"
    event: str
    calc_type: str = "percent"      # percent|flat
    percent_basis: str = "total"    # total|margin
    amount: float = 0
    coefficient: float = 1
    category: Optional[str] = None
    wo_type_id: Optional[str] = None
    calc_timing: str = "on_close"
    trigger_status_key: Optional[str] = None
    term_condition: str = "any"
    cancel_if_deleted: bool = True
    rule_level: str = "generic"
    product_id: Optional[str] = None
    service_id: Optional[str] = None

    # QA 2026-10-31 B: "fixed" (the discount word) used to be paid as a percentage.
    @field_validator("calc_type")
    @classmethod
    def _calc(cls, v):
        return check_commission_calc_type(v)

    @field_validator("percent_basis")
    @classmethod
    def _basis(cls, v):
        return check_commission_basis(v)

    # PR C1 (logic F7): a 5000% rule with a coefficient of 100 was accepted.
    @model_validator(mode="after")
    def _bounded(self):
        from backend.services.money import check_money
        if self.calc_type == "percent" and not 0 <= self.amount <= 100:
            raise ValueError("A percentage rule pays between 0 and 100%")
        if self.calc_type != "percent":
            check_money(self.amount)
        if not 0 <= self.coefficient <= 10:
            raise ValueError("The coefficient must be between 0 and 10")
        return self


def _apply_rule(r: CommissionRule, data: RuleIn) -> None:
    r.employee_id = data.employee_id
    r.name = data.name
    r.event = data.event
    r.calc_type = data.calc_type
    r.percent_basis = data.percent_basis
    r.amount = Decimal(str(data.amount))
    r.coefficient = Decimal(str(data.coefficient))
    r.category = data.category
    r.wo_type_id = data.wo_type_id
    r.calc_timing = data.calc_timing if data.calc_timing in TIMINGS else "on_close"
    r.trigger_status_key = data.trigger_status_key
    r.term_condition = data.term_condition if data.term_condition in TERMS else "any"
    r.cancel_if_deleted = bool(data.cancel_if_deleted)
    r.rule_level = data.rule_level if data.rule_level in LEVELS else "generic"
    r.product_id = data.product_id
    r.service_id = data.service_id


@router.post("/rules", status_code=201)
async def create_rule(
    data: RuleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    if data.event not in EVENTS:
        raise HTTPException(400, f"event must be one of {EVENTS}")
    if data.calc_timing == "on_status" and not data.trigger_status_key:
        raise HTTPException(400, "on_status timing requires trigger_status_key")
    await _assert_rule_scope(db, current, data.employee_id)
    await _assert_rule_not_self(db, current, data.employee_id)
    r = CommissionRule(org_id=current.org_id)
    _apply_rule(r, data)
    db.add(r)
    await db.flush()
    await _audit(db, current, "payroll.rule_create", "commission_rule", r.id, _ser_rule(r))
    await db.commit()
    await db.refresh(r)
    return _ser_rule(r)


@router.put("/rules/{rule_id}")
async def update_rule(
    rule_id: str, data: RuleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    r = (await db.execute(select(CommissionRule).where(
        CommissionRule.id == rule_id, CommissionRule.org_id == current.org_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Rule not found")
    await _assert_rule_scope(db, current, r.employee_id)
    await _assert_rule_scope(db, current, data.employee_id)
    await _assert_rule_not_self(db, current, r.employee_id)
    await _assert_rule_not_self(db, current, data.employee_id)
    before = _ser_rule(r)
    _apply_rule(r, data)
    after = _ser_rule(r)
    from backend.services.audit import diff_fields
    await _audit(db, current, "payroll.rule_update", "commission_rule", r.id,
                 diff_fields(before, after, list(after)))
    await db.commit()
    return _ser_rule(r)


@router.delete("/rules/{rule_id}")
async def delete_rule(
    rule_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    r = (await db.execute(select(CommissionRule).where(
        CommissionRule.id == rule_id, CommissionRule.org_id == current.org_id))).scalar_one_or_none()
    if r:
        await _assert_rule_scope(db, current, r.employee_id)
        await _assert_rule_not_self(db, current, r.employee_id)
        r.active = False
        await _audit(db, current, "payroll.rule_delete", "commission_rule", r.id, {"name": r.name})
        await db.commit()
    return {"ok": True}


@router.get("/balance/{employee_id}")
async def employee_balance(
    employee_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    # Payroll managers see anyone's balance; everyone else only their own, if their role lets them.
    manager = await has_perm(db, current, "can_manage_payroll") and await has_perm(db, current, "can_view_payroll")
    if not manager:
        if employee_id != current.id:
            await assert_perm(db, current, "can_manage_payroll")
            await assert_perm(db, current, "can_view_payroll")
        await assert_perm(db, current, "can_view_own_compensation")
    else:
        await assert_payroll_scope(db, current, employee_id)
    from backend.services.owned import get_owned_or_404
    await get_owned_or_404(db, Employee, employee_id, current.org_id, "employee")
    eng = CommissionEngine(db, current.org_id)
    bal = await eng.balance(employee_id)
    rows = (await db.execute(select(EmployeeBalanceLedger).where(
        EmployeeBalanceLedger.org_id == current.org_id,
        EmployeeBalanceLedger.employee_id == employee_id)
        .order_by(EmployeeBalanceLedger.created_at.desc()).limit(100))).scalars().all()
    return {
        "balance": float(bal),
        "ledger": [{"id": e.id, "entry_type": e.entry_type, "amount": float(e.amount or 0),
                    "event": e.event, "ref_type": e.ref_type, "ref_id": e.ref_id,
                    "note": e.note, "created_at": e.created_at.isoformat() if e.created_at else None}
                   for e in rows],
    }


# ── E1: My earnings — the caller's own pay for a period, broken down ─────────
def _accrual_status(runs: list) -> str:
    live = [r.status for r in runs if r.status != "void"]
    if not live:
        return "not_accrued"
    if all(st == "paid" for st in live):
        return "paid"
    if any(st in ("accrued", "paid") for st in live):
        return "accrued"
    return "draft"


@router.get("/me")
async def my_earnings(
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_own_payroll")),
):
    """What the signed-in person earned in a period (default: this month): base, hourly,
    commissions broken down rule → work order → line item, bonuses, penalties, and whether the
    period has been accrued or paid. Only ever the caller's own figures; the role's pay-history
    limit (payroll_visibility_days) still applies."""
    from backend.services import scoping
    # Both rights: the older "see your own pay" switch still turns it off for a role.
    await assert_perm(db, current, "can_view_own_compensation")
    today = await shop_today(db, current.org_id)
    ps = parse_date(date_from, "from") if date_from else today.replace(day=1)
    pe = parse_date(date_to, "to") if date_to else _month_bounds(today.strftime("%Y-%m"))[1]
    if pe < ps:
        raise HTTPException(400, "from must be on or before to")
    if (pe - ps).days > 366:
        raise HTTPException(400, "Pick a period of a year or less")
    cutoff = scoping.payroll_cutoff(await scoping.role_for(db, current), today)
    asked_from = ps
    if cutoff and ps < cutoff:
        ps = cutoff
    emp = (await db.execute(select(Employee).where(
        Employee.id == current.id, Employee.org_id == current.org_id))).scalar_one()
    empty = pe < ps                      # the whole period is older than the role may see
    breakdown = [] if empty else await commission_breakdown(db, current.org_id, emp.id, ps, pe)
    adj = {"bonuses": [], "penalties": []} if empty else await adjustments(db, current.org_id, emp.id, ps, pe)
    base = _money(0) if empty else expected_base(emp, ps, pe)
    hourly = _money(0) if empty else await _hourly_for_period(db, current.org_id, emp.id, ps, pe)
    commissions = _money(sum(_money(g["total"]) for g in breakdown))
    bonuses = _money(sum(_money(b["amount"]) for b in adj["bonuses"]))
    penalties = _money(sum(_money(b["amount"]) for b in adj["penalties"]))
    runs = [] if empty else (await db.execute(select(PayrollRun).where(
        PayrollRun.org_id == current.org_id, PayrollRun.employee_id == emp.id,
        PayrollRun.period_start <= pe, PayrollRun.period_end >= ps)
        .order_by(PayrollRun.period_start))).scalars().all()
    return {
        "employee_id": emp.id, "name": emp.name, "wage_type": emp.wage_type,
        "period_start": ps.isoformat(), "period_end": pe.isoformat(),
        "visible_from": cutoff.isoformat() if cutoff and asked_from < cutoff else None,
        "base_salary": float(base), "hourly_total": float(hourly),
        "commissions_total": float(commissions), "bonuses_total": float(bonuses),
        "penalties_total": float(penalties),
        "total": float(_money(base + hourly + commissions + bonuses - penalties)),
        "accrual_status": _accrual_status(runs),
        "accruals": [{"id": r.id, "period_start": r.period_start.isoformat(),
                      "period_end": r.period_end.isoformat(), "status": r.status,
                      "gross_total": float(r.gross_total or 0),
                      "paid_at": r.paid_at.isoformat() if r.paid_at else None}
                     for r in runs if r.status != "void"],
        "commissions": breakdown, "bonuses": adj["bonuses"], "penalties": adj["penalties"],
    }


async def _assert_reward_rights(db, current, bonus, penalty) -> None:
    """A bonus or penalty folded into a pay run needs the same right as adding one on its own."""
    if bonus and float(bonus) > 0:
        await assert_perm(db, current, "can_create_bonuses")
    if penalty and float(penalty) > 0:
        await assert_perm(db, current, "can_create_penalties")


class RunIn(BaseModel):
    employee_id: str
    period_start: str   # YYYY-MM-DD
    period_end: str
    base_salary: float = 0
    bonus: float = 0
    penalty: float = 0
    draft: bool = False


@router.post("/run", status_code=201)
async def create_payroll_run(
    data: RunIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Roll up base salary + ledger commissions/bonuses/penalties for a period into
    a PayrollRun, then post a single balance entry for the base/bonus/penalty parts.
    Commissions are already in the ledger from order events."""
    await assert_perm(db, current, "can_accrue_payroll")
    await _assert_reward_rights(db, current, data.bonus, data.penalty)
    if not (await db.execute(select(Employee.id).where(
            Employee.id == data.employee_id, Employee.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(404, "Employee not found")
    await assert_payroll_scope(db, current, data.employee_id)
    await assert_not_self(db, current, data.employee_id, "confirm your own pay")
    ps = parse_date(data.period_start, "period_start")
    pe = parse_date(data.period_end, "period_end")
    today = await shop_today(db, current.org_id)
    if not data.draft and (pe.year, pe.month) >= (today.year, today.month):
        raise HTTPException(400, "Can't confirm pay for the current or a future month; save as draft instead")
    if data.draft:
        if await _overlapping_run(db, current.org_id, data.employee_id, ps, pe, with_drafts=True):
            raise HTTPException(409, "A draft or confirmed pay already covers part of this period for this employee. "
                                     "Confirm or discard the draft instead of saving another.")
    else:
        await _lock_employee(db, data.employee_id)
        if await _overlapping_run(db, current.org_id, data.employee_id, ps, pe):
            raise HTTPException(409, "Pay is already confirmed for part of this period for this employee")
        await _assert_period_reviewed(db, current.org_id, data.employee_id, ps, pe)
        await _discard_stale_drafts(db, current, data.employee_id, ps, pe)
    # Same core as /run-all and accruing a draft: commissions and hourly wages already on the ledger
    # for the window, plus base/bonus/penalty, plus (for an accrual) the manual bonuses/penalties.
    run = await _accrue_one(db, current.org_id, data.employee_id, ps, pe, base_salary=data.base_salary,
                            bonus=data.bonus, penalty=data.penalty, draft=data.draft)
    await _audit(db, current, "payroll.run_create", "payroll_run", run.id, _run_audit(run))
    await db.commit()
    await db.refresh(run)
    return {
        "id": run.id, "base_salary": float(run.base_salary), "commissions_total": float(run.commissions_total),
        "hourly_total": float(run.hourly_total),
        "bonuses_total": float(run.bonuses_total), "penalties_total": float(run.penalties_total),
        "gross_total": float(run.gross_total), "status": run.status,
    }


# ── Build 103: bulk accrual — one accrual per employee, in one action ─────────
class BulkRunIn(BaseModel):
    period_start: str
    period_end: str
    employee_ids: Optional[list[str]] = None   # None = every active employee
    draft: bool = False


@router.post("/run-all", status_code=201)
async def create_payroll_runs_bulk(
    data: BulkRunIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Accrue a whole team for a period in one call.

    Month-end payroll is a batch operation — a shop with fifteen staff should not click
    fifteen times. Each employee still gets exactly one accrual (the per-employee
    duplicate guard from /run is reused), so an employee already accrued for the period
    is skipped rather than double-paid. Employees are processed independently: one failure
    does not abandon the rest, and the response reports what happened per person.
    """
    await assert_perm(db, current, "can_accrue_payroll")
    ps = parse_date(data.period_start, "period_start")
    pe = parse_date(data.period_end, "period_end")
    today = await shop_today(db, current.org_id)
    if not data.draft and (pe.year, pe.month) >= (today.year, today.month):
        raise HTTPException(400, "Can't confirm pay for the current or a future month; save as draft instead")

    scope = await payroll_scope_ids(db, current)
    if data.employee_ids:
        outside = [i for i in data.employee_ids if not in_scope(scope, i)]
        if outside:
            raise HTTPException(403, "Some of these people's payroll is outside what your role can see")
        emps = (await db.execute(select(Employee).where(
            Employee.org_id == current.org_id, Employee.id.in_(data.employee_ids)))).scalars().all()
    else:
        emps = [e for e in (await db.execute(select(Employee).where(
            Employee.org_id == current.org_id, Employee.active == True))).scalars().all()  # noqa: E712
            if in_scope(scope, e.id)]
    # Nobody accrues their own pay (the owner excepted): they're skipped, and the result says so.
    from backend.services.auth import is_shop_owner
    skip_self = not await is_shop_owner(db, current)

    accrued, skipped, results = 0, 0, []
    for emp in emps:
        emp_id, name = emp.id, emp.name
        if skip_self and emp.id == current.id:
            skipped += 1
            results.append({"employee_id": emp.id, "employee_name": name, "status": "skipped",
                            "reason": "you can't confirm your own pay; ask the owner or another manager"})
            continue
        if not data.draft:
            await _lock_employee(db, emp.id)
        # reuse the duplicate guard: skip anyone already accrued for this period, and when saving
        # drafts, anyone who already has one (running payroll twice must not pile up drafts)
        dupe = await _overlapping_run(db, current.org_id, emp.id, ps, pe, with_drafts=data.draft)
        if dupe:
            skipped += 1
            results.append({"employee_id": emp.id, "employee_name": name, "status": "skipped",
                            "reason": "already has a draft for this period" if dupe.status == "draft"
                            else "already confirmed for part of this period"})
            continue
        if not data.draft:
            # decision 6: flagged time holds this person's accrual up; the rest of the team goes on
            flagged = await _flagged_in_period(db, current.org_id, emp.id, ps, pe)
            if flagged:
                from backend.services.time_review import blocked_detail
                d = blocked_detail(flagged)
                skipped += 1
                results.append({"employee_id": emp.id, "employee_name": name, "status": "skipped", "reason": d["message"],
                                "flagged": d["flagged"]})
                continue
        try:
            # base salary applies only to fixed-wage staff, matching /calculation
            base = float(emp.wage_value or 0) if emp.wage_type == "fixed" else 0.0
            async with db.begin_nested():     # a person's run is saved whole or not at all
                run = await _accrue_one(db, current.org_id, emp.id, ps, pe,
                                        base_salary=base, draft=data.draft)
                if not data.draft:
                    await _discard_stale_drafts(db, current, emp.id, ps, pe)
                await _audit(db, current, "payroll.run_create", "payroll_run", run.id, _run_audit(run))
            accrued += 1
            results.append({"employee_id": emp.id, "employee_name": name, "status": run.status,
                            "gross_total": float(run.gross_total)})
        except Exception:                              # one bad employee must not sink the batch
            log.exception("payroll run for employee %s failed", emp_id)
            results.append({"employee_id": emp_id, "employee_name": name, "status": "error",
                            "reason": "something went wrong and nothing was saved for them; try again"})
    await db.commit()
    return {"period": [data.period_start, data.period_end], "accrued": accrued,
            "skipped": skipped, "total": len(emps), "results": results}


def _run_audit(run: PayrollRun) -> dict:
    return {"employee_id": run.employee_id, "period": [run.period_start.isoformat(), run.period_end.isoformat()],
            "status": run.status, "gross_total": float(run.gross_total or 0)}


async def _overlapping_run(db: AsyncSession, org_id: str, employee_id: str, ps, pe, *,
                           with_drafts: bool = False, exclude_id: Optional[str] = None) -> Optional[PayrollRun]:
    """A live run of this employee's that overlaps the period: accruals and paid runs, plus drafts
    when `with_drafts`. Voided runs never count, so a voided period is free again."""
    skip = ("void",) if with_drafts else _NOT_ACCRUED
    q = select(PayrollRun).where(
        PayrollRun.org_id == org_id, PayrollRun.employee_id == employee_id,
        PayrollRun.status.notin_(skip),
        PayrollRun.period_start <= pe, PayrollRun.period_end >= ps)   # any overlap
    if exclude_id:
        q = q.where(PayrollRun.id != exclude_id)
    return (await db.execute(q.order_by(PayrollRun.status))).scalars().first()


async def _lock_employee(db: AsyncSession, employee_id: str) -> None:
    """Two accruals for one person queue up here, so both can't pass the overlap check and pay a
    month twice (key-share: it doesn't block ordinary writes to other tables that point at them)."""
    await db.execute(select(Employee.id).where(Employee.id == employee_id).with_for_update(key_share=True))


async def _discard_stale_drafts(db: AsyncSession, current, employee_id: str, ps, pe) -> None:
    """Once a period is accrued, a draft left over for it can never be accrued: throw it away, the
    same as Discard does, so it doesn't sit on the list."""
    drafts = (await db.execute(select(PayrollRun).where(
        PayrollRun.org_id == current.org_id, PayrollRun.employee_id == employee_id,
        PayrollRun.status == "draft",
        PayrollRun.period_start <= pe, PayrollRun.period_end >= ps))).scalars().all()
    for d in drafts:
        await _audit(db, current, "payroll.run_discard", "payroll_run", d.id, _run_audit(d))
        await db.delete(d)


async def _rollup(db: AsyncSession, org_id: str, employee_id: str, ps, pe) -> tuple:
    """Commissions and hourly wages already on the ledger for the window, as (commissions, hourly)."""
    commissions = (await db.execute(select(func.coalesce(func.sum(EmployeeBalanceLedger.amount), 0)).where(
        EmployeeBalanceLedger.org_id == org_id,
        EmployeeBalanceLedger.employee_id == employee_id,
        EmployeeBalanceLedger.entry_type.in_(["commission", "clawback"]),
        *await _shop_days(db, org_id, ps, pe)))).scalar() or 0

    return _money(commissions), await _hourly_for_period(db, org_id, employee_id, ps, pe)


async def _post_accrual(db: AsyncSession, org_id: str, run: PayrollRun, bonus, penalty) -> None:
    """Post a run's base and its own bonus/penalty to the employee's balance. Commissions, wages and
    the manual bonuses/penalties from the calculation page are already there, so they aren't posted."""
    eng = CommissionEngine(db, org_id)
    ps, pe = run.period_start, run.period_end
    base, bon, pen = _money(run.base_salary), _money(bonus), _money(penalty)
    if base:
        await eng._post(employee_id=run.employee_id, entry_type="base", amount=base, event=None,
                        rule_id=None, ref_type="payroll_run", ref_id=run.id,
                        idempotency_key=f"base:{run.id}", note=f"Base salary {ps}–{pe}")
    if bon:
        await eng._post(employee_id=run.employee_id, entry_type="bonus", amount=bon, event=None,
                        rule_id=None, ref_type="payroll_run", ref_id=run.id,
                        idempotency_key=f"bonus:{run.id}", note="Bonus")
    if pen:
        await eng._post(employee_id=run.employee_id, entry_type="penalty", amount=-pen, event=None,
                        rule_id=None, ref_type="payroll_run", ref_id=run.id,
                        idempotency_key=f"penalty:{run.id}", note="Penalty")


async def _accrue_one(db: AsyncSession, org_id: str, employee_id: str, ps, pe,
                      *, base_salary: float = 0, bonus: float = 0, penalty: float = 0,
                      draft: bool = False) -> PayrollRun:
    """Shared accrual core: roll up commissions + hourly wages for the window, add the
    base/bonus/penalty, create the run and post the balance entries. Used by the bulk
    /run-all path and by accruing a saved draft, so they can never drift apart."""
    commissions, hourly = await _rollup(db, org_id, employee_id, ps, pe)
    base, bon, pen = _money(base_salary), _money(bonus), _money(penalty)
    # an accrual counts the manual bonuses/penalties too, as /calculation/accrue does; a draft holds
    # only its own and picks them up when it is accrued
    mb, mp = (_money(0), _money(0)) if draft else await _manual_adjust_totals(db, org_id, employee_id, ps, pe)
    gross = _money(base + commissions + hourly + bon + mb - pen - mp)
    run = PayrollRun(
        org_id=org_id, employee_id=employee_id, period_start=ps, period_end=pe,
        base_salary=base, commissions_total=commissions, hourly_total=hourly,
        bonuses_total=_money(bon + mb), penalties_total=_money(pen + mp), gross_total=gross,
        status="draft" if draft else "accrued",
        accrued_at=None if draft else now_utc())
    db.add(run)
    await db.flush()
    if not draft:
        await _post_accrual(db, org_id, run, bon, pen)
    return run


# ── Build 71: live payroll calculation preview + accrual workflow ─────────────
def _month_bounds(month: str):
    y, m = (int(x) for x in month.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    return start, end


async def _role_names(db: AsyncSession, org_id: str) -> dict:
    from backend.models import Role
    rows = (await db.execute(select(Role).where(Role.org_id == org_id))).scalars().all()
    return {r.id: r.name for r in rows}


async def _manual_adjust_totals(db, org_id, employee_id, ps, pe):
    """Sum ad-hoc penalties/bonuses (entered on the payroll-calculation page) for a
    period. Bonuses are stored positive, penalties negative; returns both positive."""
    bonus = (await db.execute(select(func.coalesce(func.sum(EmployeeBalanceLedger.amount), 0)).where(
        EmployeeBalanceLedger.org_id == org_id, EmployeeBalanceLedger.employee_id == employee_id,
        EmployeeBalanceLedger.entry_type == "bonus", EmployeeBalanceLedger.ref_type == "manual",
        *await _shop_days(db, org_id, ps, pe)))).scalar() or 0
    penalty = (await db.execute(select(func.coalesce(func.sum(EmployeeBalanceLedger.amount), 0)).where(
        EmployeeBalanceLedger.org_id == org_id, EmployeeBalanceLedger.employee_id == employee_id,
        EmployeeBalanceLedger.entry_type == "penalty", EmployeeBalanceLedger.ref_type == "manual",
        *await _shop_days(db, org_id, ps, pe)))).scalar() or 0
    return _money(bonus), _money(abs(penalty))


async def _hourly_by_employee(db, org_id, employee_ids, ps, pe) -> dict:
    """{employee id: hourly wages that belong to the period} (payroll_views.wage_in_period), for the
    run, the calculation table, its CSV and the breakdown alike."""
    L = EmployeeBalanceLedger
    out: dict = {}
    for emp_id, ref_id, created_at, amount in (await db.execute(
            select(L.employee_id, L.ref_id, L.created_at, L.amount).where(
                L.org_id == org_id, L.employee_id.in_(list(employee_ids)),
                L.entry_type == "hourly_wage"))).all():
        if wage_in_period(ref_id, created_at, ps, pe):
            out[emp_id] = out.get(emp_id, Decimal("0")) + (amount or 0)
    return out


async def _hourly_for_period(db, org_id, employee_id, ps, pe) -> Decimal:
    """Hourly wages whose approved-timesheet window overlaps the period."""
    return _money((await _hourly_by_employee(db, org_id, [employee_id], ps, pe)).get(employee_id, 0))


async def filtered_employees(db: AsyncSession, current: Employee, *, location_id: Optional[str] = None,
                             role_id: Optional[str] = None, employee_id: Optional[str] = None) -> list[Employee]:
    """E2 — active employees for a payroll view: the caller's payroll scope, then the filters
    (location, role/position, one employee). Shared by the calculation and the payroll report."""
    from backend.services.auth import check_location_access
    if location_id:
        await check_location_access(db, current, location_id)
    q = select(Employee).where(Employee.org_id == current.org_id, Employee.active == True)  # noqa: E712
    if location_id:
        # someone with no home location isn't tied to a branch, so they count in every branch
        q = q.where((Employee.location_id == location_id) | Employee.location_id.is_(None))
    if role_id:
        q = q.where(Employee.role_id == role_id)
    if employee_id:
        q = q.where(Employee.id == employee_id)
    scope = await payroll_scope_ids(db, current)
    emps = [e for e in (await db.execute(q)).scalars().all() if in_scope(scope, e.id)]
    return sorted(emps, key=lambda e: (e.name or "").lower())


@router.get("/calculation")
async def payroll_calculation(
    month: str,
    location_id: Optional[str] = None,
    role_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    """Live, non-mutating preview of the month's payroll for every employee the caller's payroll
    scope covers, optionally narrowed to a location, a role (position) or one employee."""
    try:
        ps, pe = _month_bounds(month)
    except (ValueError, IndexError):
        raise HTTPException(400, "month must be YYYY-MM")
    emps = await filtered_employees(db, current, location_id=location_id, role_id=role_id,
                                    employee_id=employee_id)
    runs = (await db.execute(select(PayrollRun).where(
        PayrollRun.org_id == current.org_id,
        PayrollRun.period_start == ps, PayrollRun.period_end == pe))).scalars().all()
    # a voided run doesn't hide the live one for the same month
    run_by_emp = {r.employee_id: r for r in sorted(runs, key=lambda r: r.status != "void")}
    roles = await _role_names(db, current.org_id)
    # One grouped query for every employee's month sums (was four queries per employee).
    # Hourly wages go by the days worked, not the day they were approved, as the run counts them.
    sums: dict = {}
    hourly_by_emp: dict = {}
    if emps:
        hourly_by_emp = await _hourly_by_employee(db, current.org_id, [e.id for e in emps], ps, pe)
        for emp_id, kind, ref_type, amount in (await db.execute(
                select(EmployeeBalanceLedger.employee_id, EmployeeBalanceLedger.entry_type,
                       EmployeeBalanceLedger.ref_type, func.sum(EmployeeBalanceLedger.amount))
                .where(EmployeeBalanceLedger.org_id == current.org_id,
                       EmployeeBalanceLedger.employee_id.in_([e.id for e in emps]),
                       EmployeeBalanceLedger.entry_type.in_(
                           ["commission", "clawback", "bonus", "penalty"]),
                       *await _shop_days(db, current.org_id, ps, pe))
                .group_by(EmployeeBalanceLedger.employee_id, EmployeeBalanceLedger.entry_type,
                          EmployeeBalanceLedger.ref_type))).all():
            if kind in ("bonus", "penalty") and ref_type != "manual":
                continue        # only the ad-hoc ones entered on this page (_manual_adjust_totals)
            key = "commission" if kind == "clawback" else kind
            per = sums.setdefault(emp_id, {})
            per[key] = per.get(key, 0) + (amount or 0)
    items = []
    for e in emps:
        per = sums.get(e.id, {})
        commissions = per.get("commission", 0)
        hourly = hourly_by_emp.get(e.id, 0)
        bonuses, penalties = _money(per.get("bonus", 0)), _money(abs(per.get("penalty", 0)))
        base = _money(e.wage_value) if e.wage_type == "fixed" else _money(0)
        run = run_by_emp.get(e.id)
        total = base + _money(commissions) + _money(hourly) + bonuses - penalties
        items.append({
            "employee_id": e.id, "name": e.name, "wage_type": e.wage_type,
            "position": roles.get(e.role_id) or "—", "role_id": e.role_id, "location_id": e.location_id,
            "base_salary": float(base), "commissions_total": float(_money(commissions)),
            "hourly_total": float(_money(hourly)),
            "bonuses_total": float(bonuses), "penalties_total": float(penalties),
            "computed_total": float(_money(total)),
            "accrual_status": run.status if run else None,
            "accrual_id": run.id if run else None,
        })
    grand = {
        "base_salary": float(_money(sum(i["base_salary"] for i in items))),
        "commissions_total": float(_money(sum(i["commissions_total"] for i in items))),
        "hourly_total": float(_money(sum(i["hourly_total"] for i in items))),
        "bonuses_total": float(_money(sum(i["bonuses_total"] for i in items))),
        "penalties_total": float(_money(sum(i["penalties_total"] for i in items))),
        "computed_total": float(_money(sum(i["computed_total"] for i in items))),
    }
    return {"month": month, "period_start": ps.isoformat(), "period_end": pe.isoformat(),
            "filters": {"location_id": location_id, "role_id": role_id, "employee_id": employee_id},
            "items": items, "totals": grand}


@router.get("/calculation/export.csv")
async def export_calculation(
    month: str,
    location_id: Optional[str] = None,
    role_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    """E2 — the payroll calculation as it is on screen (same scope and filters), as CSV."""
    import csv
    import io

    from fastapi.responses import StreamingResponse

    from backend.core.spreadsheet import safe_row
    await assert_perm(db, current, "can_export_payroll")
    data = await payroll_calculation(month, location_id, role_id, employee_id, db, current)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Employee", "Position", "Wage type", "Base", "Hourly", "Commission", "Bonuses",
                "Penalties", "Total", "Pay status"])
    for i in data["items"]:
        status = i["accrual_status"] or "not confirmed"   # the stored "accrued" reads as "confirmed"
        w.writerow(safe_row([i["name"], i["position"], i["wage_type"] or "", i["base_salary"], i["hourly_total"],
                             i["commissions_total"], i["bonuses_total"], i["penalties_total"],
                             i["computed_total"], "confirmed" if status == "accrued" else status]))
    t = data["totals"]
    w.writerow(["Total", "", "", t["base_salary"], t["hourly_total"], t["commissions_total"],
                t["bonuses_total"], t["penalties_total"], t["computed_total"], ""])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="payroll_{month}.csv"'})


# ── Build 144h: ad-hoc penalties & bonuses on the payroll-calculation page ────
class AdjustmentIn(BaseModel):
    employee_id: str
    kind: str            # penalty|bonus
    amount: float
    note: Optional[str] = None
    month: Optional[str] = None   # YYYY-MM; dates the entry mid-period (defaults to today)


@router.post("/adjustment", status_code=201)
async def add_adjustment(
    data: AdjustmentIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """A manual bonus or penalty. A retry with the same Idempotency-Key (a double Enter, a request
    that timed out after it landed) gets the first entry back instead of adding a second."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "payroll.adjustment", data.model_dump(),
                          lambda: _add_adjustment(data, db, current))


async def _add_adjustment(data: AdjustmentIn, db: AsyncSession, current: Employee):
    if data.kind not in ("penalty", "bonus"):
        raise HTTPException(400, "kind must be penalty|bonus")
    await assert_perm(db, current, "can_create_bonuses" if data.kind == "bonus" else "can_create_penalties")
    if data.amount is None or float(data.amount) <= 0:
        raise HTTPException(400, "amount must be a positive number")
    emp = (await db.execute(select(Employee).where(
        Employee.id == data.employee_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await assert_payroll_scope(db, current, emp.id)
    await assert_not_self(db, current, emp.id, "add a bonus or penalty for yourself")
    amt = _money(data.amount)
    signed = amt if data.kind == "bonus" else -amt
    # date the entry inside the chosen month so it lands in that period's calculation
    when = await _adjustment_day(db, emp, data.month) if data.month else now_utc()
    entry = EmployeeBalanceLedger(
        org_id=current.org_id, employee_id=data.employee_id, entry_type=data.kind,
        amount=signed, ref_type="manual", ref_id=f"manual:{current.id}",
        note=data.note or data.kind.capitalize(), created_at=when)
    db.add(entry)
    await db.flush()
    await _audit(db, current, f"payroll.{data.kind}_add", "employee", data.employee_id,
                 {"entry_id": entry.id, "amount": float(signed), "note": entry.note})
    await db.commit()
    await db.refresh(entry)
    return {"id": entry.id, "entry_type": entry.entry_type, "amount": float(entry.amount),
            "note": entry.note, "created_at": entry.created_at.isoformat()}


ADJUSTMENT_LOOKBACK_MONTHS = 12


async def _confirmed(db, org_id: str, employee_id: str, ps, pe) -> bool:
    """A confirmed or paid run covers some of these days, so their pay no longer changes."""
    return (await db.execute(select(PayrollRun.id).where(
        PayrollRun.org_id == org_id, PayrollRun.employee_id == employee_id,
        PayrollRun.status.notin_(("draft", "void")),
        PayrollRun.period_start <= pe, PayrollRun.period_end >= ps).limit(1))).first() is not None


async def _adjustment_day(db, emp: Employee, month: str) -> datetime:
    """PR C1 (logic F9): when a bonus or penalty for `month` is dated. Not a future month, not before
    a year ago, not a month an accrued or paid run already covers (it would never be paid,
    or would change a closed month); the owner is held to it too. A month that can't be read is
    refused (it used to fall back to today silently)."""
    try:
        ps, pe = _month_bounds(month)
    except (ValueError, IndexError, TypeError):
        raise HTTPException(422, "Pick a month like 2026-11.")
    now = now_utc()
    if (ps.year, ps.month) > (now.year, now.month):
        raise HTTPException(422, "You can't add a bonus or penalty for a future month.")
    # Not further back than a year: a person is often added to Tekly after they started, so their
    # record's date isn't a floor; a year covers every open month a run could still pick up.
    if (now.year * 12 + now.month) - (ps.year * 12 + ps.month) > ADJUSTMENT_LOOKBACK_MONTHS:
        raise HTTPException(422, f"Pick this month, or an open month in the last year for {emp.name}.")
    if await _confirmed(db, emp.org_id, emp.id, ps, pe):
        raise HTTPException(409, "That month's pay is already confirmed. Add it to this month instead.")
    return now if ps <= now.date() <= pe else datetime(ps.year, ps.month, 15, 12, 0, 0)


@router.delete("/adjustment/{entry_id}")
async def remove_adjustment(
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    e = (await db.execute(select(EmployeeBalanceLedger).where(
        EmployeeBalanceLedger.id == entry_id,
        EmployeeBalanceLedger.org_id == current.org_id))).scalar_one_or_none()
    if not e:
        raise HTTPException(404, "Adjustment not found")
    if e.ref_type != "manual" or e.entry_type not in ("penalty", "bonus"):
        raise HTTPException(400, "Only manual penalties/bonuses can be removed here")
    if is_reversal(e):
        raise HTTPException(409, "This entry reverses a removed adjustment and can't be removed")
    await assert_payroll_scope(db, current, e.employee_id)
    # PR C1 (logic F8): removing your own penalty is a bonus to yourself
    if e.employee_id == current.id:
        try:
            await assert_not_self(db, current, e.employee_id, "remove your own bonus or penalty")
        except HTTPException as refused:
            await _refuse(db, current, refused.detail, {"entry_id": e.id})
    # Audit DB-11: the ledger is append-only. The entry stays; a counter-entry of the same kind,
    # dated the same day (so it nets out in the same period), cancels it. Its idempotency key
    # (one per original) makes a second removal, or two at once, a 409 instead of a double reversal.
    key = reversal_key(e.id)
    if (await db.execute(select(EmployeeBalanceLedger.id).where(
            EmployeeBalanceLedger.org_id == e.org_id, EmployeeBalanceLedger.idempotency_key == key))).first():
        raise HTTPException(409, "This adjustment was already removed")
    from backend.services.dates import shop_tzname, utc_to_wall
    day = utc_to_wall(e.created_at, await shop_tzname(db, e.org_id)).date()
    if await _confirmed(db, e.org_id, e.employee_id, day, day):
        raise HTTPException(409, f"That month's pay is already confirmed, so this {e.entry_type} can't be removed. "
                                 "Void the payroll run first, or even it out with a new entry this month.")
    db.add(EmployeeBalanceLedger(
        org_id=e.org_id, employee_id=e.employee_id, entry_type=e.entry_type,
        amount=-(e.amount or 0), ref_type="manual", ref_id=e.id, idempotency_key=key,
        note=f"Removed: {e.note or e.entry_type}"[:500], created_at=e.created_at))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "This adjustment was already removed")
    await _audit(db, current, f"payroll.{e.entry_type}_remove", "employee", e.employee_id,
                 {"entry_id": e.id, "amount": float(e.amount or 0), "note": e.note})
    await db.commit()
    return {"ok": True}


@router.get("/calculation/detail")
async def calculation_detail(
    employee_id: str, month: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    """Per-employee breakdown for the payroll-calculation drawer: itemized
    commissions (flat, and grouped rule → document → line item), plus the manual
    penalties and bonuses for the month."""
    try:
        ps, pe = _month_bounds(month)
    except (ValueError, IndexError):
        raise HTTPException(400, "month must be YYYY-MM")
    emp = (await db.execute(select(Employee).where(
        Employee.id == employee_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await assert_payroll_scope(db, current, emp.id)
    rows = (await db.execute(select(EmployeeBalanceLedger).where(
        EmployeeBalanceLedger.org_id == current.org_id,
        EmployeeBalanceLedger.employee_id == employee_id,
        *await _shop_days(db, current.org_id, ps, pe))
        .order_by(EmployeeBalanceLedger.created_at))).scalars().all()

    def _row(e):
        return {"id": e.id, "date": e.created_at.isoformat(), "amount": float(e.amount or 0),
                "note": e.note or "", "ref_type": e.ref_type, "ref_id": e.ref_id}

    commissions = [_row(e) for e in rows if e.entry_type in ("commission", "clawback")]
    manual = live_adjustments([e for e in rows if e.ref_type == "manual"])   # removed ones net out
    penalties = [_row(e) for e in manual if e.entry_type == "penalty"]
    bonuses = [_row(e) for e in manual if e.entry_type == "bonus"]
    bonuses_total, penalties_total = await _manual_adjust_totals(db, current.org_id, employee_id, ps, pe)
    hourly = await _hourly_for_period(db, current.org_id, employee_id, ps, pe)
    base = _money(emp.wage_value) if emp.wage_type == "fixed" else _money(0)
    comm_total = _money(sum(_money(c["amount"]) for c in commissions))
    return {
        "employee_id": employee_id, "name": emp.name, "month": month,
        "base_salary": float(base),
        "commissions": commissions, "commissions_total": float(comm_total),
        "hourly_total": float(hourly),
        "penalties": penalties, "penalties_total": float(penalties_total),
        "bonuses": bonuses, "bonuses_total": float(bonuses_total),
        "computed_total": float(_money(base + comm_total + hourly + bonuses_total - penalties_total)),
        "breakdown": await commission_breakdown(db, current.org_id, employee_id, ps, pe),
    }


class AccrueIn(BaseModel):
    employee_id: str
    month: str


@router.post("/calculation/accrue", status_code=201)
async def accrue_calculation(
    data: AccrueIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Snapshot a month's calculated payroll into an accrual. Commissions, hourly
    wages and manual penalties/bonuses are already in the ledger; this records the
    per-employee PayrollRun and posts the base-salary entry (the only piece not yet
    on the ledger). Guards against the current/future month and double accrual."""
    await assert_perm(db, current, "can_accrue_payroll")
    try:
        ps, pe = _month_bounds(data.month)
    except (ValueError, IndexError):
        raise HTTPException(400, "month must be YYYY-MM")
    today = await shop_today(db, current.org_id)
    if (pe.year, pe.month) >= (today.year, today.month):
        raise HTTPException(400, "Can't confirm pay for the current or a future month")
    emp = (await db.execute(select(Employee).where(
        Employee.id == data.employee_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await assert_payroll_scope(db, current, emp.id)
    await assert_not_self(db, current, emp.id, "confirm your own pay")
    await _lock_employee(db, emp.id)
    dupe = (await db.execute(select(PayrollRun).where(
        PayrollRun.org_id == current.org_id, PayrollRun.employee_id == data.employee_id,
        PayrollRun.status.notin_(_NOT_ACCRUED),
        PayrollRun.period_start <= pe, PayrollRun.period_end >= ps))).scalars().first()   # any overlap
    if dupe:
        raise HTTPException(409, "Pay is already confirmed for part of this period for this employee")
    await _assert_period_reviewed(db, current.org_id, data.employee_id, ps, pe)
    await _discard_stale_drafts(db, current, data.employee_id, ps, pe)

    commissions = (await db.execute(select(func.coalesce(func.sum(EmployeeBalanceLedger.amount), 0)).where(
        EmployeeBalanceLedger.org_id == current.org_id, EmployeeBalanceLedger.employee_id == data.employee_id,
        EmployeeBalanceLedger.entry_type.in_(["commission", "clawback"]),
        *await _shop_days(db, current.org_id, ps, pe)))).scalar() or 0
    hourly = await _hourly_for_period(db, current.org_id, data.employee_id, ps, pe)
    bonuses, penalties = await _manual_adjust_totals(db, current.org_id, data.employee_id, ps, pe)
    base = _money(emp.wage_value) if emp.wage_type == "fixed" else _money(0)
    gross = _money(base + _money(commissions) + hourly + bonuses - penalties)

    run = PayrollRun(
        org_id=current.org_id, employee_id=data.employee_id, period_start=ps, period_end=pe,
        base_salary=base, commissions_total=_money(commissions), hourly_total=hourly,
        bonuses_total=bonuses, penalties_total=penalties, gross_total=gross,
        status="accrued", accrued_at=now_utc())
    db.add(run)
    await db.flush()
    if base:
        eng = CommissionEngine(db, current.org_id)
        await eng._post(employee_id=data.employee_id, entry_type="base", amount=base, event=None,
                        rule_id=None, ref_type="payroll_run", ref_id=run.id,
                        idempotency_key=f"base:{run.id}", note=f"Base salary {ps}–{pe}")
    await _audit(db, current, "payroll.run_create", "payroll_run", run.id, _run_audit(run))
    await db.commit()
    await db.refresh(run)
    return {"id": run.id, "status": run.status, "gross_total": float(run.gross_total),
            "base_salary": float(run.base_salary), "commissions_total": float(run.commissions_total),
            "hourly_total": float(run.hourly_total), "bonuses_total": float(run.bonuses_total),
            "penalties_total": float(run.penalties_total)}


# ── Build 144i: the second clock — pay from shop-attendance shifts ────────────
class AttendanceWagesIn(BaseModel):
    employee_id: str
    date_from: str   # YYYY-MM-DD
    date_to: str


@router.post("/attendance-wages", status_code=201)
async def post_attendance_wages(
    data: AttendanceWagesIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Post hourly wages from the **shop-attendance** clock (clock-in/out shifts)
    for a period, as opposed to the **labour-hours** clock (time on work orders,
    posted by timesheet approval). Both post an `hourly_wage` ledger entry that the
    payroll calculation sums.

    Paid per shift (LAB-02): each shift's wage has its own key (`attendance:<shift>`), so windows
    that overlap (1-15, then 1-31) never pay a shift twice. The window is the shop's days (RPT-04),
    and each shift's wage is dated to the shop day it started on."""
    await assert_perm(db, current, "can_accrue_payroll")
    from backend.models import Shift
    from backend.services.dates import day_end_utc, day_start_utc, shop_timezone, utc_to_wall
    start = parse_date(data.date_from, "date_from")
    end = parse_date(data.date_to, "date_to")
    emp = (await db.execute(select(Employee).where(
        Employee.id == data.employee_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await assert_payroll_scope(db, current, emp.id)
    if (emp.hourly_basis or "labour") != "attendance":
        # One clock pays: labour-hours staff are paid by timesheet approval, so paying their
        # shifts too would pay the same hours twice.
        from backend.services.wording import shop_labor_word
        raise HTTPException(409, f"{emp.name} is paid from {await shop_labor_word(db, current.org_id, lower=True)} "
                                 "hours (timesheet approval). "
                                 "Switch their hourly pay to shop attendance to pay from shifts.")
    await assert_not_self(db, current, emp.id, "post your own attendance wages")
    # Two postings for one person queue up here, so both can't see a shift as unpaid.
    await db.execute(select(Employee.id).where(Employee.id == emp.id).with_for_update(key_share=True))
    tz = await shop_timezone(db, emp)
    # Decision 6: a flagged shift in the window holds up the whole window until a manager corrects it.
    from backend.services.time_review import assert_nothing_flagged
    await assert_nothing_flagged(db, current.org_id, [emp.id], day_start_utc(start, tz), day_end_utc(end, tz), tz,
                                 entries=False)
    shifts = (await db.execute(select(Shift).where(
        Shift.employee_id == data.employee_id, Shift.ended_at.isnot(None),
        Shift.started_at >= day_start_utc(start, tz),
        Shift.started_at < day_end_utc(end, tz)).order_by(Shift.started_at))).scalars().all()
    L = EmployeeBalanceLedger
    keys = {s.id: L.normalize_key(f"attendance:{s.id}") for s in shifts}
    paid = set((await db.execute(select(L.accrual_key).where(
        L.org_id == current.org_id, L.accrual_key.in_(list(keys.values()))))).scalars().all()) if keys else set()
    # Windows posted before wages were kept per shift (one row per window, no accrual key, the
    # window in UTC days) paid the shifts that had started in the window AND ended by the time it
    # was posted; a shift that ended later is still unpaid. The posting time is the audit entry
    # written with the row (payroll.attendance_wages, same window). Rows older than that audit have
    # only their created_at, which the old code set to noon on the window's last day: a shift that
    # ended before then counts as paid, so an unprovable case errs towards not paying twice.
    posted_at: dict = {}
    from backend.models import AuditLog
    for when_, diff in (await db.execute(select(AuditLog.created_at, AuditLog.diff).where(
            AuditLog.org_id == current.org_id, AuditLog.action == "payroll.attendance_wages",
            AuditLog.entity_id == emp.id))).all():
        win = (diff or {}).get("window") if isinstance(diff, dict) else None
        if isinstance(win, list) and len(win) == 2:
            key = (str(win[0])[:10], str(win[1])[:10])
            posted_at[key] = min(when_, posted_at.get(key, when_))
    legacy = []
    for ref, created in (await db.execute(select(L.ref_id, L.created_at).where(
            L.org_id == current.org_id, L.employee_id == emp.id, L.entry_type == "hourly_wage",
            L.ref_type == "attendance", L.accrual_key.is_(None)))).all():
        try:
            a, b = ref.split(":")[-2], ref.split(":")[-1]
            legacy.append((date.fromisoformat(a), date.fromisoformat(b), posted_at.get((a, b), created)))
        except (AttributeError, IndexError, ValueError):
            continue
    rate = emp.hourly_cost_rate or (emp.wage_value if emp.wage_type == "hourly" else 0.0) or 0.0
    hours, wage, posted = 0.0, Decimal("0"), 0
    from backend.services.dates import today_in
    from backend.services.payroll import open_wage_day
    today = today_in(tz)
    for s in shifts:
        if keys[s.id] in paid or any(a <= s.started_at.date() <= b and s.ended_at <= at for a, b, at in legacy):
            continue
        amount = _money(q2((s.hours_worked or 0) * rate))
        if amount <= 0:
            continue
        day = utc_to_wall(s.started_at, tz).date()
        # attribute the wage to the shop day worked, not "now", so it lands in that month's payroll;
        # unless that month was already accrued: then today, so the next run picks it up (N-4)
        on = await open_wage_day(db, current.org_id, emp.id, day, today)
        db.add(L(org_id=current.org_id, employee_id=emp.id, entry_type="hourly_wage", amount=amount,
                 ref_type="attendance", ref_id=f"{s.id}:{on}:{on}", idempotency_key=keys[s.id],
                 accrual_key=keys[s.id], created_at=datetime(on.year, on.month, on.day, 12, 0, 0),
                 note=f"Shop attendance wages {day} ({q2(s.hours_worked or 0)}h)"))
        hours += float(s.hours_worked or 0)
        wage += amount
        posted += 1
    if posted:
        await _audit(db, current, "payroll.attendance_wages", "employee", emp.id,
                     {"window": [data.date_from, data.date_to], "shifts": posted,
                      "hours": float(q2(hours)), "amount": float(wage)})
    await db.commit()
    return {"ok": True, "hours": q2(hours), "rate": float(rate), "shifts_paid": posted,
            "wage_posted": float(wage), "ledger_posted": posted > 0}


@router.get("/runs")
async def list_runs(
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    """Payroll runs, newest period first. `totals` cover every live run in view, not just this page."""
    limit = _paging.clamp(limit)
    q = select(PayrollRun).where(PayrollRun.org_id == current.org_id)
    scope = await payroll_scope_ids(db, current)
    if scope is not None:
        q = q.where(PayrollRun.employee_id.in_(scope or {""}))
    rows = (await db.execute(q.order_by(PayrollRun.period_start.desc(), PayrollRun.id)
                             .offset(skip).limit(limit))).scalars().all()
    names = {e.id: e.name for e in (await db.execute(select(Employee).where(
        Employee.org_id == current.org_id))).scalars().all()}
    items = [{
        "id": r.id, "employee_id": r.employee_id, "employee_name": names.get(r.employee_id, "—"),
        "period_start": r.period_start.isoformat(), "period_end": r.period_end.isoformat(),
        "base_salary": float(r.base_salary), "commissions_total": float(r.commissions_total),
        "hourly_total": float(r.hourly_total), "bonuses_total": float(r.bonuses_total),
        "penalties_total": float(r.penalties_total), "gross_total": float(r.gross_total),
        "status": r.status,
        "accrued_at": r.accrued_at.isoformat() if r.accrued_at else None,
        "paid_at": r.paid_at.isoformat() if r.paid_at else None,
        "account_id": r.account_id,
        "voided_at": r.voided_at.isoformat() if r.voided_at else None,
        "void_reason": r.void_reason,
    } for r in rows]
    # QA low #2: a draft's gross leaves out the manual bonuses and fines from the calculation page
    # (they are added when pay is confirmed); say how much is still to come so the page can explain.
    # One grouped query for every draft instead of two per draft, then bucket each manual entry
    # into the draft whose own shop-day window (same bounds as _manual_adjust_totals/_shop_days)
    # contains it — correct even when drafts cover different periods.
    drafts = [(i, r) for i, r in zip(items, rows) if r.status == "draft"]
    if drafts:
        from backend.services.dates import day_end_utc, day_start_utc, shop_tzname
        tz = await shop_tzname(db, current.org_id)
        windows = [(day_start_utc(r.period_start, tz), day_end_utc(r.period_end, tz)) for _, r in drafts]
        entries = (await db.execute(select(
            EmployeeBalanceLedger.employee_id, EmployeeBalanceLedger.entry_type,
            EmployeeBalanceLedger.amount, EmployeeBalanceLedger.created_at).where(
            EmployeeBalanceLedger.org_id == current.org_id,
            EmployeeBalanceLedger.employee_id.in_({r.employee_id for _, r in drafts}),
            EmployeeBalanceLedger.ref_type == "manual",
            EmployeeBalanceLedger.entry_type.in_(("bonus", "penalty")),
            EmployeeBalanceLedger.created_at >= min(w[0] for w in windows),
            EmployeeBalanceLedger.created_at < max(w[1] for w in windows)))).all()
        by_emp: dict[str, list] = {}
        for e in entries:
            by_emp.setdefault(e.employee_id, []).append(e)
        for (i, r), (w0, w1) in zip(drafts, windows):
            bonus = penalty = Decimal(0)
            for e in by_emp.get(r.employee_id, ()):
                if w0 <= e.created_at < w1:
                    if e.entry_type == "bonus":
                        bonus += e.amount
                    else:
                        penalty += e.amount
            i["pending_bonuses"], i["pending_fines"] = float(_money(bonus)), float(_money(abs(penalty)))
    sub = q.subquery()
    keys = ("base_salary", "commissions_total", "hourly_total", "bonuses_total", "penalties_total", "gross_total")
    total, *sums = (await db.execute(select(func.count(), *(
        func.sum(case((sub.c.status != "void", sub.c[k]), else_=0)) for k in keys)).select_from(sub))).one()
    totals = {k: float(_money(v or 0)) for k, v in zip(keys, sums)}
    return {"items": items, "totals": totals, "total": total, "skip": skip, "limit": limit}


@router.post("/runs/{run_id}/accrue")
async def accrue_draft_run(
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Turn a saved draft into an accrual, so it can be paid. The draft's base, bonus and penalty
    stand; commissions and hourly wages are rolled up again, since more may have landed on the
    ledger since the draft was saved. The same guards as any accrual apply: the month must be
    over, nothing else may already be accrued for it, and its flagged time must be reviewed."""
    await assert_perm(db, current, "can_accrue_payroll")
    run = await _get_run(db, current.org_id, run_id)
    await assert_payroll_scope(db, current, run.employee_id)
    if run.status != "draft":
        raise HTTPException(409, "Only a draft can be accrued; this run is already " + (run.status or "accrued"))
    await assert_not_self(db, current, run.employee_id, "confirm your own pay")
    ps, pe = run.period_start, run.period_end
    today = await shop_today(db, current.org_id)
    if (pe.year, pe.month) >= (today.year, today.month):
        raise HTTPException(400, "Can't confirm pay for the current or a future month; confirm it once the month is over")
    await _lock_employee(db, run.employee_id)
    if await _overlapping_run(db, current.org_id, run.employee_id, ps, pe, exclude_id=run.id):
        raise HTTPException(409, "Pay is already confirmed for part of this period for this employee. "
                                 "Discard this draft instead.")
    await _assert_period_reviewed(db, current.org_id, run.employee_id, ps, pe)
    commissions, hourly = await _rollup(db, current.org_id, run.employee_id, ps, pe)
    # the draft holds only its own bonus/penalty; the manual ones from the calculation page count too
    own_bonus, own_penalty = _money(run.bonuses_total), _money(run.penalties_total)
    mb, mp = await _manual_adjust_totals(db, current.org_id, run.employee_id, ps, pe)
    run.commissions_total, run.hourly_total = commissions, hourly
    run.bonuses_total, run.penalties_total = _money(own_bonus + mb), _money(own_penalty + mp)
    run.gross_total = _money(_money(run.base_salary) + commissions + hourly
                             + _money(run.bonuses_total) - _money(run.penalties_total))
    run.status = "accrued"
    run.accrued_at = now_utc()
    await _post_accrual(db, current.org_id, run, own_bonus, own_penalty)
    await _audit(db, current, "payroll.run_accrue", "payroll_run", run.id, _run_audit(run))
    await db.commit()
    return {"id": run.id, "status": run.status, "gross_total": float(run.gross_total),
            "accrued_at": run.accrued_at.isoformat()}


@router.delete("/runs/{run_id}")
async def discard_draft_run(
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    """Throw away a draft. A draft posts nothing, so there is nothing to reverse; an accrued or
    paid run is voided with a reason instead, which keeps its history."""
    await assert_perm(db, current, "can_accrue_payroll")
    run = await _get_run(db, current.org_id, run_id)
    await assert_payroll_scope(db, current, run.employee_id)
    if run.status != "draft":
        raise HTTPException(409, "Only a draft can be discarded; void a confirmed or paid run instead")
    await _audit(db, current, "payroll.run_discard", "payroll_run", run.id, _run_audit(run))
    await db.delete(run)
    await db.commit()
    return {"ok": True}


class PayIn(BaseModel):
    account_id: Optional[str] = None    # the cashbox the pay comes out of
    comment: Optional[str] = None


async def _payroll_flow_item(db: AsyncSession, org_id: str) -> str:
    """The org's "Payroll" expense tag, created on first use, so payouts group in cash reports."""
    from backend.models import CashFlowItem
    item = (await db.execute(select(CashFlowItem).where(
        CashFlowItem.org_id == org_id, CashFlowItem.name == "Payroll",
        CashFlowItem.direction == "expense"))).scalars().first()
    if not item:
        item = CashFlowItem(org_id=org_id, name="Payroll", direction="expense", is_system=True)
        db.add(item)
        await db.flush()
    return item.id


async def _get_run(db, org_id, run_id) -> PayrollRun:
    run = (await db.execute(select(PayrollRun).where(
        PayrollRun.id == run_id, PayrollRun.org_id == org_id).with_for_update())).scalar_one_or_none()
    if not run:
        raise HTTPException(404, "Run not found")
    return run


@router.get("/pay-accounts")
async def pay_accounts(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(PAYS_OUT),
):
    """The accounts pay can come out of, for Mark paid. Someone who runs payroll without the finance
    right (owner 2026-12-17: Finance opens on Payroll for them) still has to pick one; they get
    names only, and balances only with the finance right that the cash pages need."""
    from backend.models import Account
    from backend.services import scoping
    from backend.routers.cash import _org_base_code
    rows = (await db.execute(select(Account).where(
        Account.org_id == current.org_id, Account.active == True,  # noqa: E712
        Account.is_virtual == False).order_by(Account.name))).scalars().all()  # noqa: E712
    # QA 17 Dec 2026 (H3): pay is in the shop's currency, so only accounts held in it are offered
    # (Orderry: a payment to someone offers only accounts in their currency, with no conversion).
    base = (await _org_base_code(db, current.org_id)).upper()
    rows = [a for a in rows if not a.currency_code or a.currency_code.upper() == base]
    allowed = scoping.allowed_accounts(await scoping.role_for(db, current))
    show_balance = await has_perm(db, current, "can_view_finance")
    items = []
    for a in rows:
        if allowed is not None and a.id not in allowed:
            continue
        item = {"id": a.id, "name": a.name, "currency_code": a.currency_code}
        if show_balance:
            item["balance"] = float(a.balance or 0)
        items.append(item)
    return {"items": items}


@router.post("/runs/{run_id}/pay")
async def mark_run_paid(
    run_id: str,
    request: Request,
    data: Optional[PayIn] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(PAYS_OUT),
):
    """Pay an accrued run: draw the employee's balance down (payout ledger entry) and take the
    money out of the chosen cashbox as a Payroll expense, which is what the P&L counts.
    A retry with the same Idempotency-Key gets the first answer back instead of a 409."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "payroll.run_pay", {"run_id": run_id, "body": data},
                          lambda: _mark_run_paid(run_id, data, db, current))


async def _mark_run_paid(run_id: str, data: Optional[PayIn], db: AsyncSession, current: Employee):
    from backend.models import Account
    from backend.routers.cash import post_transaction
    from backend.services import scoping
    run = await _get_run(db, current.org_id, run_id)
    await assert_payroll_scope(db, current, run.employee_id)
    if run.status == "draft":
        raise HTTPException(400, "Confirm pay on the draft before marking it paid")
    if run.status == "paid":
        raise HTTPException(409, "This run is already paid")
    if run.status == "void":
        raise HTTPException(409, "This run was voided")
    await assert_not_self(db, current, run.employee_id, "mark your own pay as paid")
    if not data or not data.account_id:
        raise HTTPException(400, "Choose the account the pay comes out of")
    acct = (await db.execute(select(Account).where(
        Account.id == data.account_id, Account.org_id == current.org_id,
        Account.active == True))).scalar_one_or_none()  # noqa: E712
    if not acct:
        raise HTTPException(404, "Cashbox not found")
    allowed = scoping.allowed_accounts(await scoping.role_for(db, current))
    if allowed is not None and acct.id not in allowed:
        raise HTTPException(403, "You can't pay out of this account")
    from backend.routers.cash import _org_base_code
    base = (await _org_base_code(db, current.org_id)).upper()
    if acct.currency_code and acct.currency_code.upper() != base:   # QA 17 Dec 2026 (H3)
        raise HTTPException(422, f"“{acct.name}” holds {acct.currency_code}, but pay is in {base}. "
                                 f"Pay out of a {base} account.")
    gross = _money(run.gross_total)
    eng = CommissionEngine(db, current.org_id)
    await eng._post(employee_id=run.employee_id, entry_type="payout", amount=-gross,
                    event=None, rule_id=None, ref_type="payroll_run", ref_id=run.id,
                    idempotency_key=f"payout:{run.id}", note="Payroll payout")
    txn_id = None
    if gross > 0:
        emp_name = (await db.execute(select(Employee.name).where(Employee.id == run.employee_id))).scalar()
        txn = await post_transaction(
            db, current.org_id, acct.id, "expense", -float(q2(gross)),
            cash_flow_item_id=await _payroll_flow_item(db, current.org_id),
            comment=(data.comment or f"Payroll {emp_name or ''} {run.period_start}–{run.period_end}").strip()[:500],
            ref_type="payroll_run", ref_id=run.id, employee_id=run.employee_id)
        await db.flush()
        txn_id = txn.id
    run.status = "paid"
    run.paid_at = now_utc()
    run.account_id = acct.id
    run.cash_txn_id = txn_id
    # The pay goes out even if the account can't cover it (the owner may top it up later), but the
    # answer says so: what's left in the account, and whether the pay took it below zero.
    left = _money((await db.execute(select(Account.balance).where(Account.id == acct.id))).scalar() or 0)
    overdrawn = gross > 0 and left < 0
    await _audit(db, current, "payroll.run_pay", "payroll_run", run.id,
                 {**_run_audit(run), "account_id": acct.id, "cash_txn_id": txn_id,
                  **({"overdrawn": True, "account_balance": float(left)} if overdrawn else {})})
    await db.commit()
    return {"ok": True, "status": "paid", "cash_txn_id": txn_id,
            "account_balance": float(left), "overdrawn": overdrawn}


class VoidIn(BaseModel):
    reason: str


@router.post("/runs/{run_id}/void")
async def void_run(
    run_id: str,
    data: VoidIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(PAYS_OUT),
):
    """Void an accrued or paid run. Everything it posted is reversed by new entries (the ledger
    stays append-only): the base/bonus/penalty accruals and the payout come back off the
    employee's balance, and the cash expense is voided so the money returns to the cashbox and
    leaves the P&L. The period is free to accrue again."""
    from backend.models import Account, Transaction
    from backend.services.money import add_to_column
    reason = (data.reason or "").strip()
    if not reason:
        raise HTTPException(400, "Give a reason for voiding this run")
    run = await _get_run(db, current.org_id, run_id)
    await assert_payroll_scope(db, current, run.employee_id)
    if run.status == "void":
        raise HTTPException(409, "This run is already voided")
    if run.status == "draft":
        raise HTTPException(400, "A draft posts nothing, so there is nothing to void; discard it instead")
    await assert_not_self(db, current, run.employee_id, "void your own pay run")
    # SEC-02 (re-review): voiding puts the payout back into its cashbox. Check, before anything is
    # posted or moved, that the caller may use that cashbox, with the one check every cash move uses
    # (scoping.assert_account_allowed: the role's list bound to this request's session, and no limit
    # for the shop owner), as cash.void_document_legs does.
    t = acc = None
    if run.cash_txn_id:
        from backend.services import scoping
        t = (await db.execute(select(Transaction).where(
            Transaction.id == run.cash_txn_id, Transaction.org_id == current.org_id))).scalar_one_or_none()
        if t and t.status != "deleted":
            acc = (await db.execute(select(Account).where(
                Account.id == t.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
            try:
                scoping.assert_account_allowed(db, t.account_id)
            except HTTPException:
                name = acc.name if acc else "the cashbox it was paid from"
                raise HTTPException(403, f"Your role can't use the cashbox \"{name}\" this run was paid from, "
                                         "so it can't void it.")
    posted = (await db.execute(select(EmployeeBalanceLedger).where(
        EmployeeBalanceLedger.org_id == current.org_id,
        EmployeeBalanceLedger.ref_type == "payroll_run",
        EmployeeBalanceLedger.ref_id == run.id))).scalars().all()
    eng = CommissionEngine(db, current.org_id)
    for e in posted:
        await eng._post(employee_id=e.employee_id, entry_type=e.entry_type, amount=-_money(e.amount),
                        event=None, rule_id=None, ref_type="payroll_run_void", ref_id=run.id,
                        idempotency_key=f"void:{e.id}", note=f"Void of {e.note or e.entry_type}: {reason}"[:500])
    if t is not None:
        if t.status != "deleted":
            if acc:
                await add_to_column(db, acc, "balance", -t.amount)   # the money is back in the cashbox
            t.status = "deleted"
            t.void_reason = f"Payroll run voided: {reason}"[:300]
            t.voided_by_id = current.id
    was = run.status
    run.status = "void"
    run.voided_at = now_utc()
    run.voided_by_id = current.id
    run.void_reason = reason[:300]
    await _audit(db, current, "payroll.run_void", "payroll_run", run.id,
                 {**_run_audit(run), "was": was, "reason": reason[:300]})
    await db.commit()
    return {"ok": True, "status": "void"}


# ── Build 72: per-employee coefficients ──────────────────────────────────────
def _ser_coeff(c) -> dict:
    return {"id": c.id, "employee_id": c.employee_id, "scope_type": c.scope_type,
            "scope_ref": c.scope_ref, "context": c.context, "coefficient": float(c.coefficient or 1)}


@router.get("/coefficients")
async def list_coefficients(
    employee_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(SEES_PAY),
):
    from backend.models import EmployeeCoefficient
    q = select(EmployeeCoefficient).where(EmployeeCoefficient.org_id == current.org_id)
    if employee_id:
        q = q.where(EmployeeCoefficient.employee_id == employee_id)
    scope = await payroll_scope_ids(db, current)
    rows = (await db.execute(q)).scalars().all()
    return {"items": [_ser_coeff(c) for c in rows if in_scope(scope, c.employee_id)]}


class CoeffIn(BaseModel):
    employee_id: str
    scope_type: str
    scope_ref: str
    context: str = "order"
    coefficient: float = 1


@router.post("/coefficients", status_code=201)
async def upsert_coefficient(
    data: CoeffIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    from backend.models import EmployeeCoefficient
    if data.scope_type not in ("product", "service", "product_category", "service_category"):
        raise HTTPException(400, "invalid scope_type")
    if data.context not in ("order", "sales"):
        raise HTTPException(400, "context must be order|sales")
    await assert_payroll_scope(db, current, data.employee_id)
    existing = (await db.execute(select(EmployeeCoefficient).where(
        EmployeeCoefficient.org_id == current.org_id, EmployeeCoefficient.employee_id == data.employee_id,
        EmployeeCoefficient.scope_type == data.scope_type, EmployeeCoefficient.scope_ref == data.scope_ref,
        EmployeeCoefficient.context == data.context))).scalar_one_or_none()
    if existing:
        old = float(existing.coefficient or 1)
        existing.coefficient = Decimal(str(data.coefficient))
        await _audit(db, current, "payroll.coefficient_update", "employee", data.employee_id,
                     {"id": existing.id, "scope": [data.scope_type, data.scope_ref, data.context],
                      "coefficient": [old, float(data.coefficient)]})
        await db.commit()
        return _ser_coeff(existing)
    c = EmployeeCoefficient(
        org_id=current.org_id, employee_id=data.employee_id, scope_type=data.scope_type,
        scope_ref=data.scope_ref, context=data.context, coefficient=Decimal(str(data.coefficient)))
    db.add(c)
    await db.flush()
    await _audit(db, current, "payroll.coefficient_create", "employee", data.employee_id,
                 {"id": c.id, "scope": [data.scope_type, data.scope_ref, data.context],
                  "coefficient": float(data.coefficient)})
    await db.commit()
    await db.refresh(c)
    return _ser_coeff(c)


@router.delete("/coefficients/{coeff_id}")
async def delete_coefficient(
    coeff_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_payroll")),
):
    from backend.models import EmployeeCoefficient
    c = (await db.execute(select(EmployeeCoefficient).where(
        EmployeeCoefficient.id == coeff_id, EmployeeCoefficient.org_id == current.org_id))).scalar_one_or_none()
    if c:
        await assert_payroll_scope(db, current, c.employee_id)
        await _audit(db, current, "payroll.coefficient_delete", "employee", c.employee_id,
                     {"id": c.id, "scope": [c.scope_type, c.scope_ref, c.context],
                      "coefficient": float(c.coefficient or 1)})
        await db.delete(c)
        await db.commit()
    return {"ok": True}
