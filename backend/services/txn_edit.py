"""P2-07: what may be edited on a transaction after it is posted, and the record of every edit.

Only the category, the comment and the tags. Amount, date and account are the money itself and
never change here (a wrong amount is corrected with a signed delta row, routers/cash).

- Right: "Correct account transactions" (can_correct_transactions), as for corrections.
- A category keeps the transaction's direction: money in takes an income category, money out an
  expense one. So income from a sale payment can only move to another income category; that move
  is logged under its own action (SALE_RECAT) and the P&L footnotes it (services/finance_pnl).
- Once the transaction has been sent to QuickBooks or Xero, nothing changes any more: the books
  over there would no longer match. `accounting_locks` says which ones and where they went.
- History: one audit row per edit that changed something, with each field's before and after.
  Written in the same database transaction as the edit, and checked: an edit is never saved
  without its history row.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from backend.models import AuditLog, CashFlowItem, IntegrationMapping, Payment, Refund, Tag, Taggable, Transaction

EDITED = "cash.transaction_edited"
SALE_RECAT = "cash.sale_income_recategorised"
HISTORY_ACTIONS = (EDITED, SALE_RECAT)
TAG_ENTITY = "transaction"

ACCOUNTING_NAMES = {"qbo": "QuickBooks", "xero": "Xero"}
# Money in from selling: a job's payment, an invoice payment, a counter sale.
SALE_LEGS = ("order", "invoice", "sale")

NEEDS_RIGHT = 'Needs the "Correct account transactions" right'
DELETED = "This transaction was deleted"


def sent_reason(integration: str) -> str:
    return f"Already sent to {ACCOUNTING_NAMES.get(integration, integration)}"


def direction(t: Transaction) -> Optional[str]:
    """income | expense by the money's sign; None for a transfer leg (it has no category)."""
    if (t.txn_type or "") == "transfer" or t.transfer_pair_id:
        return None
    return "income" if Decimal(str(t.amount or 0)) > 0 else "expense"


def is_sale_income(t: Transaction) -> bool:
    return t.ref_type in SALE_LEGS and Decimal(str(t.amount or 0)) > 0


async def accounting_locks(db, org_id: str, txns: Iterable[Transaction]) -> dict[str, str]:
    """{transaction id: "Already sent to QuickBooks"} for those already in an accounting system.

    Sent means a mapping exists for the transaction itself, for the invoice it pays, or for a payment
    recorded on the job or invoice it is the cash side of (the payment is what QuickBooks receives),
    or for the refund Payment behind a refund."""
    txns = list(txns)
    if not txns:
        return {}
    ids = {t.id for t in txns}
    refs = {t.ref_id for t in txns if t.ref_type in ("order", "invoice") and t.ref_id}
    pay_by_ref: dict[str, set[str]] = {}
    if refs:
        for pid, oid, iid in (await db.execute(select(Payment.id, Payment.order_id, Payment.invoice_id).where(
                Payment.org_id == org_id,
                or_(Payment.order_id.in_(sorted(refs)), Payment.invoice_id.in_(sorted(refs)))))).all():
            for ref in (oid, iid):
                if ref in refs:
                    pay_by_ref.setdefault(ref, set()).add(pid)
    # a refund's cash leg names the Refund; QuickBooks receives the refund Payment it made
    refund_refs = {t.ref_id for t in txns if t.ref_type == "refund" and t.ref_id}
    if refund_refs:
        for rid, pid in (await db.execute(select(Refund.id, Refund.payment_id).where(
                Refund.org_id == org_id, Refund.id.in_(sorted(refund_refs)),
                Refund.payment_id.is_not(None)))).all():
            pay_by_ref.setdefault(rid, set()).add(pid)
    pay_ids = set().union(*pay_by_ref.values()) if pay_by_ref else set()
    conds = [and_(IntegrationMapping.entity_type == "transaction", IntegrationMapping.local_id.in_(sorted(ids)))]
    if pay_ids:
        conds.append(and_(IntegrationMapping.entity_type == "payment", IntegrationMapping.local_id.in_(sorted(pay_ids))))
    inv_refs = {t.ref_id for t in txns if t.ref_type == "invoice" and t.ref_id}
    if inv_refs:
        conds.append(and_(IntegrationMapping.entity_type == "invoice", IntegrationMapping.local_id.in_(sorted(inv_refs))))
    mapped: dict[tuple[str, str], str] = {}
    for integ, etype, local in (await db.execute(select(
            IntegrationMapping.integration, IntegrationMapping.entity_type, IntegrationMapping.local_id).where(
            IntegrationMapping.org_id == org_id, IntegrationMapping.integration.in_(tuple(ACCOUNTING_NAMES)),
            or_(*conds)).order_by(IntegrationMapping.created_at))).all():
        mapped.setdefault((etype, local), integ)
    out: dict[str, str] = {}
    for t in txns:
        hit = mapped.get(("transaction", t.id))
        if not hit and t.ref_type == "invoice":
            hit = mapped.get(("invoice", t.ref_id))
        if not hit:
            for pid in sorted(pay_by_ref.get(t.ref_id, ())) if t.ref_type in ("order", "invoice", "refund") else ():
                hit = mapped.get(("payment", pid))
                if hit:
                    break
        if hit:
            out[t.id] = sent_reason(hit)
    return out


async def expense_locks(db, org_id: str, ids: Iterable[str]) -> dict[str, str]:
    """{expense id: "Already sent to QuickBooks"} for expense records an accounting system already has."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    return {local: sent_reason(integ) for integ, local in (await db.execute(select(
        IntegrationMapping.integration, IntegrationMapping.local_id).where(
        IntegrationMapping.org_id == org_id, IntegrationMapping.integration.in_(tuple(ACCOUNTING_NAMES)),
        IntegrationMapping.entity_type == "expense", IntegrationMapping.local_id.in_(ids)))).all()}


async def tags_for(db, org_id: str, txn_ids: Iterable[str]) -> dict[str, list[dict]]:
    ids = sorted(set(txn_ids))
    if not ids:
        return {}
    out: dict[str, list[dict]] = {}
    for eid, tid, name, color in (await db.execute(select(
            Taggable.entity_id, Tag.id, Tag.name, Tag.color).join(Tag, Tag.id == Taggable.tag_id).where(
            Taggable.org_id == org_id, Taggable.entity_type == TAG_ENTITY, Taggable.entity_id.in_(ids))
            .order_by(Tag.name))).all():
        out.setdefault(eid, []).append({"id": tid, "name": name, "color": color})
    return out


async def recategorised_ids(db, org_id: str, txn_ids: Iterable[str]) -> set[str]:
    ids = sorted(set(txn_ids))
    if not ids:
        return set()
    return set((await db.execute(select(AuditLog.entity_id).where(
        AuditLog.org_id == org_id, AuditLog.action == SALE_RECAT, AuditLog.entity_type == "transaction",
        AuditLog.entity_id.in_(ids)))).scalars().all())


async def _category(db, org_id: str, cid: Optional[str]) -> Optional[CashFlowItem]:
    if not cid:
        return None
    c = (await db.execute(select(CashFlowItem).where(
        CashFlowItem.id == cid, CashFlowItem.org_id == org_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Category not found")
    return c


async def apply_edit(db, current, t: Transaction, fields: dict) -> bool:
    """Apply {cash_flow_item_id?, comment?, tag_ids?} to `t` and write its history row.
    The caller has checked the right, the account scope and the accounting lock, and commits.
    Returns True when the sale income was moved to another category."""
    org = current.org_id
    changes: dict[str, dict] = {}
    recat = False

    if "cash_flow_item_id" in fields:
        new_id = fields["cash_flow_item_id"] or None
        if new_id != t.cash_flow_item_id:
            new = await _category(db, org, new_id)
            way = direction(t)
            if new is not None:
                if way is None:
                    raise HTTPException(422, "A transfer has no category.")
                if new.active is False:
                    raise HTTPException(422, f"{new.name} is switched off. Pick a category in use, "
                                             "or switch it back on in Settings.")
                if (new.direction or "income") != way:
                    raise HTTPException(422, f"This is money {'in' if way == 'income' else 'out'}, so it needs "
                                             f"an {way} category.")
            old = await _category(db, org, t.cash_flow_item_id) if t.cash_flow_item_id else None
            changes["category"] = {"from": old.name if old else None, "to": new.name if new else None}
            changes["cash_flow_item_id"] = {"from": t.cash_flow_item_id, "to": new_id}
            recat = is_sale_income(t)
            t.cash_flow_item_id = new_id

    if "comment" in fields:
        new_c = (fields["comment"] or "").strip() or None
        if new_c != (t.comment or None):
            changes["comment"] = {"from": t.comment, "to": new_c}
            t.comment = new_c

    if "tag_ids" in fields:
        want = sorted({i for i in (fields["tag_ids"] or []) if i})
        tags = (await db.execute(select(Tag).where(Tag.org_id == org, Tag.id.in_(want)))).scalars().all() if want else []
        if len(tags) != len(want):
            raise HTTPException(404, "Tag not found")
        if any(getattr(tg, "system", False) for tg in tags):
            raise HTTPException(409, "This tag is managed automatically by memberships")
        rows = (await db.execute(select(Taggable).where(
            Taggable.org_id == org, Taggable.entity_type == TAG_ENTITY, Taggable.entity_id == t.id))).scalars().all()
        have = {r.tag_id: r for r in rows}
        if set(have) != set(want):
            names = {tg.id: tg.name for tg in tags}
            old_names = (await tags_for(db, org, [t.id])).get(t.id, [])
            for tid, row in have.items():
                if tid not in want:
                    await db.delete(row)
            for tid in want:
                if tid not in have:
                    db.add(Taggable(org_id=org, tag_id=tid, entity_type=TAG_ENTITY, entity_id=t.id))
            changes["tags"] = {"from": [x["name"] for x in old_names], "to": sorted(names[i] for i in want)}

    if not changes:
        return False
    from sqlalchemy import func

    from backend.services import audit
    action = SALE_RECAT if recat else EDITED
    count = select(func.count()).select_from(AuditLog).where(
        AuditLog.org_id == org, AuditLog.action == action, AuditLog.entity_type == "transaction",
        AuditLog.entity_id == t.id)
    before = (await db.execute(count)).scalar_one()
    await audit.record(db, org_id=org, actor_id=current.id, action=action, entity_type="transaction",
                       entity_id=t.id, diff={"changes": changes, "sale_income_recategorised": recat})
    if (await db.execute(count)).scalar_one() != before + 1:      # the history is part of the edit
        raise HTTPException(500, "The change couldn't be recorded in the history, so it wasn't saved. Try again.")
    return recat


async def history(db, org_id: str, txn_id: str) -> list[dict]:
    from backend.models import Employee
    rows = (await db.execute(select(AuditLog, Employee.name).outerjoin(Employee, Employee.id == AuditLog.actor_id).where(
        AuditLog.org_id == org_id, AuditLog.entity_type == "transaction", AuditLog.entity_id == txn_id,
        AuditLog.action.in_(HISTORY_ACTIONS)).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()))).all()
    out = []
    for a, who in rows:
        d = a.diff or {}
        out.append({"id": a.id, "at": a.created_at.isoformat() if a.created_at else None, "by": who,
                    "changes": {k: v for k, v in (d.get("changes") or {}).items() if k != "cash_flow_item_id"},
                    "sale_income_recategorised": a.action == SALE_RECAT})
    return out
