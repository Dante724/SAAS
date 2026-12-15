"""The money code as it was before the big-shop speed work, kept as the reference the faster code
must match exactly (test_g4_speed). `use_reference(monkeypatch)` swaps it in:

- `_job_figures`: the job SELECT inside every statement, the restocked-returns cost read from every
  part line of the jobs, and the credit-note shares of every invoice of the shop;
- `_billed_on` with UNION; `invoice_job_shares` with no `only` filter;
- no reuse of figures already worked out (net_sales `earned=`, job ids read once).

Only the parts that changed are here; what they call is the live module's (unchanged) code.
"""
from typing import Optional

from sqlalchemy import Select, case, func, select, union

from backend.models import (ClientReturn, ClientReturnLine, CreditNote, Invoice, InvoiceOrder, Order,
                            OrderLine, Payment)
from backend.services import order_money, revenue
from backend.services.invoicing import VOID_STATUSES
from backend.services.revenue import MONEY_IN, _dropped_keys, _finish, _ids_cond


def invoice_job_shares(org_id: Optional[str] = None, only=None):
    links = select(InvoiceOrder.invoice_id.label("invoice_id"), InvoiceOrder.order_id.label("order_id"))
    primary = (select(Invoice.id.label("invoice_id"), Invoice.order_id.label("order_id"))
               .where(Invoice.order_id.isnot(None)))
    if org_id is not None:
        links = links.join(Invoice, Invoice.id == InvoiceOrder.invoice_id).where(Invoice.org_id == org_id)
        primary = primary.where(Invoice.org_id == org_id)
    inv_jobs = union(links, primary).subquery()
    whole = (select(inv_jobs.c.invoice_id, func.sum(func.coalesce(Order.total, 0)).label("whole"),
                    func.count().label("n"))
             .join(Order, Order.id == inv_jobs.c.order_id).group_by(inv_jobs.c.invoice_id).subquery())
    share = case((whole.c.n <= 1, 1.0),
                 (whole.c.whole != 0, func.coalesce(Order.total, 0) * 1.0 / whole.c.whole),
                 else_=1.0 / whole.c.n)
    return (select(inv_jobs.c.invoice_id, inv_jobs.c.order_id, share.label("share"))
            .join(whole, whole.c.invoice_id == inv_jobs.c.invoice_id)
            .join(Order, Order.id == inv_jobs.c.order_id).subquery())


def _billed_on(org_id):
    live = [Invoice.org_id == org_id, Invoice.sent_at.isnot(None), Invoice.status.notin_(VOID_STATUSES)]
    jobs = union(
        select(Invoice.order_id.label("order_id"), Invoice.sent_at.label("at"))
        .where(*live, Invoice.order_id.isnot(None)),
        select(InvoiceOrder.order_id.label("order_id"), Invoice.sent_at.label("at"))
        .join(Invoice, Invoice.id == InvoiceOrder.invoice_id).where(*live)).subquery()
    return select(jobs.c.order_id, func.min(jobs.c.at).label("billed_at")).group_by(jobs.c.order_id).subquery()


async def _job_figures(db, orders, dropped: Optional[set] = None) -> dict:
    blank = {"gross": 0.0, "net": 0.0, "parts_cost": 0.0, "credit_net": 0.0, "refund_gross": 0.0,
             "refund_net": 0.0, "credited_gross": 0.0, "paid": 0.0, "refunded": 0.0,
             "dropped": False, "written_off": 0.0, "status": None, "total": 0.0}
    out: dict = {} if isinstance(orders, Select) else {getattr(o, "id", o): dict(blank) for o in orders}
    if not isinstance(orders, Select) and not out:
        return out

    def fig(oid):
        return out.setdefault(oid, dict(blank))

    org_of = None
    for oid, status, org, total, wo in (await db.execute(
            select(Order.id, Order.status, Order.org_id, Order.total, Order.written_off)
            .where(_ids_cond(Order.id, orders)))).all():
        f = fig(oid)
        f["status"], f["total"], f["written_off"] = status, float(total or 0), float(wo or 0)
        org_of = org_of or org
    if org_of is None:
        return _finish(out, dropped or set())
    if dropped is None:
        dropped = await _dropped_keys(db, org_of)

    is_part = (OrderLine.line_type == "part") | (OrderLine.kind == "product")
    rate = func.coalesce(OrderLine.tax_rate, 0)
    for oid, gross, net, cost in (await db.execute(
            select(OrderLine.order_id, func.sum(OrderLine.total),
                   func.sum(OrderLine.total / (1 + rate / 100.0)),
                   func.sum(case((is_part, func.coalesce(OrderLine.cost_price, 0) * OrderLine.qty), else_=0)))
            .where(_ids_cond(OrderLine.order_id, orders), func.coalesce(OrderLine.kind, "") != "refund")
            .group_by(OrderLine.order_id))).all():
        f = fig(oid)
        f["gross"], f["net"], f["parts_cost"] = float(gross or 0), float(net or 0), float(cost or 0)
    unit = (select(OrderLine.order_id, OrderLine.ref_id, func.min(OrderLine.cost_price).label("cost"))
            .where(is_part, OrderLine.ref_id.isnot(None), _ids_cond(OrderLine.order_id, orders))
            .group_by(OrderLine.order_id, OrderLine.ref_id).subquery())
    for oid, back in (await db.execute(
            select(ClientReturn.order_id, func.sum(func.coalesce(unit.c.cost, 0) * ClientReturnLine.qty))
            .join(ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id)
            .join(unit, (unit.c.order_id == ClientReturn.order_id) & (unit.c.ref_id == ClientReturnLine.part_id))
            .where(ClientReturnLine.restock == True)  # noqa: E712
            .group_by(ClientReturn.order_id))).all():
        fig(oid)["parts_cost"] -= float(back or 0)
    if dropped and any(f["status"] in dropped for f in out.values()):
        for oid, back in (await db.execute(
                select(OrderLine.order_id,
                       func.sum(func.coalesce(OrderLine.cost_price, 0) * func.coalesce(OrderLine.pending_stock, 0)))
                .join(Order, Order.id == OrderLine.order_id)
                .where(is_part, _ids_cond(OrderLine.order_id, orders), Order.status.in_(list(dropped)))
                .group_by(OrderLine.order_id))).all():
            f = fig(oid)
            f["parts_cost"] = max(0.0, f["parts_cost"] - float(back or 0))
    sh = invoice_job_shares(org_id=org_of)
    for oid, sub, tot in (await db.execute(
            select(sh.c.order_id, func.sum(CreditNote.subtotal * sh.c.share), func.sum(CreditNote.total * sh.c.share))
            .join(Invoice, Invoice.id == sh.c.invoice_id)
            .join(CreditNote, CreditNote.invoice_id == Invoice.id)
            .where(_ids_cond(sh.c.order_id, orders), CreditNote.status == "issued",
                   Invoice.status.notin_(VOID_STATUSES))
            .group_by(sh.c.order_id))).all():
        f = fig(oid)
        f["credit_net"], f["credited_gross"] = float(sub or 0), float(tot or 0)
    for oid, paid, back in (await db.execute(
            select(Payment.order_id,
                   func.sum(case((Payment.kind.in_(MONEY_IN), Payment.amount), else_=0)),
                   func.sum(case((Payment.kind == "refund", func.abs(Payment.amount)), else_=0)))
            .where(_ids_cond(Payment.order_id, orders)).group_by(Payment.order_id))).all():
        f = fig(oid)
        f["paid"], f["refunded"] = float(paid or 0), float(back or 0)
    return _finish(out, dropped)


def use_reference(monkeypatch) -> None:
    live_net_sales = revenue.net_sales

    async def net_sales(*a, earned=None, **k):        # always work the earned jobs out afresh
        return await live_net_sales(*a, **k)

    monkeypatch.setattr(revenue, "_job_figures", _job_figures)
    monkeypatch.setattr(revenue, "_billed_on", _billed_on)
    monkeypatch.setattr(revenue, "net_sales", net_sales)
    monkeypatch.setattr(revenue, "resolved_ids", lambda db, orders, ids: orders)
    monkeypatch.setattr(order_money, "invoice_job_shares", invoice_job_shares)
