"""The shop's money figures, defined once. Every report, dashboard and export reads them here.

Before this, the same day's revenue came out three ways (paid invoices only, payments received,
job totals with tax inside), receivables four ways, and an order refund showed up as an expense.

**Revenue (net sales)**: what the shop earned, ex tax, after returns and refunds.
  + earned work orders: the ex-tax value of their lines, on the day the job was closed or first
    billed on an invoice staff issued (sent to the customer), whichever came first. A payment on
    an open job doesn't earn it: the invoice a payment makes for itself was never issued. A line's
    total always carries its tax (added on top or already in the price), so its net is
    total / (1 + rate). Estimates and deleted jobs never count, nor do refunds of a deleted job's
    money (deleting it hands the money back). Job profitability uses this date too.
  + dropped jobs: only the money the shop kept (paid less refunds, capped at the bill), ex tax,
    on the day the job was dropped. What was written off when it was dropped is never revenue.
  + counter sales (POS), on the day of the sale. Deleted (voided) sales never count.
  + invoices that bill no work order (manual invoices): subtotal − discount, on their issue date.
  − credit notes, ex tax, on the day they are issued.
  − refunds of job money, ex tax at the job's own tax share, on the day they are paid. A refund
    that only hands back an overpayment (more paid than billed) was never revenue and doesn't count.
  − card refunds of counter sales, and refunds for goods returned to the counter (no job).

**Tax collected**: the tax on those same lines, less the tax share of refunds and credit notes.

**Cost of goods (COGS)**: cost of the parts on those jobs (returned, restocked parts excluded), the
counter sales' cost, and the costed lines of manual invoices.

**Cash collected** is a different figure, labelled "Paid": money in (job payments, deposits, paid
counter sales) minus money handed back, on the day it moved. Paying from a client's balance
moves no new money and isn't counted. Money back includes the till's: cash refunds for goods
returned to the counter and card refunds of counter sales. Deleted sales and refunds never count.

**Receivables (owed to you)**: what customers still owe on work orders, by the job screen's own
rule (order_money.balance_due: total − written off − money paid net of refunds − credit notes, never below 0;
estimates, dropped and deleted jobs excluded), plus the balance of issued manual invoices. Client balances (`ar`) come from the contact ledger: a different measure.

**Operating expenses**: expense records plus expense cash transactions. A refund to a customer
is never an expense, even where a path posts it as one against an order, invoice or sale.

**Low stock**: active items with a minimum set (min_stock > 0) and on hand at or below it.
"""
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import accumulate
from typing import Optional

from sqlalchemy import Numeric, Select, case, func, literal_column, select, type_coerce, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.exact import ExactNumeric
from backend.models import (
    ClientReturn,
    ClientReturnLine,
    CreditNote,
    Expense,
    Invoice,
    InvoiceLine,
    InvoiceOrder,
    Order,
    OrderLine,
    OrderStatus,
    Part,
    Payment,
    Refund,
    Sale,
    StockLevel,
    Transaction,
)
from backend.services.invoicing import VOID_STATUSES
from backend.services.money import q2
from backend.services.stock_rows import TRACKED

MONEY_IN = ("payment", "prepayment")
# Some refund paths post the money going back as an `expense` against the document it repays.
CUSTOMER_REF_TYPES = ("order", "invoice", "sale")
# Money out that is no running cost: an item bought from a customer is stock (a cost when it is sold),
# and a customer's own advance handed back was never the shop's.
NOT_SPENDING = CUSTOMER_REF_TYPES + ("buyback", "client")
_NOT_ISSUED = VOID_STATUSES + ("draft",)


def line_net(total, tax_rate) -> float:
    """Ex-tax value of a job line (its total always includes its tax)."""
    rate = float(tax_rate or 0)
    return float(total or 0) / (1 + rate / 100) if rate else float(total or 0)


def is_customer_refund():
    """SQL condition: a cash transaction that hands money back to a customer."""
    return (Transaction.txn_type == "refund") | (
        (Transaction.txn_type == "expense") & func.coalesce(Transaction.ref_type, "").in_(CUSTOMER_REF_TYPES))


async def dropped_keys(db: AsyncSession, org_id: str) -> set:
    """The shop's work-order statuses in the dropped group (the one definition of a dropped job)."""
    return set((await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == org_id, OrderStatus.status_group == "dropped",
        OrderStatus.record_type == "work_order"))).scalars().all())


_dropped_keys = dropped_keys


def _in(col, df, dt):
    conds = []
    if df is not None:
        conds.append(col >= df)
    if dt is not None:
        conds.append(col <= dt)
    return conds


class IdArray(list):
    """Job ids sent to Postgres as ONE array parameter (`col = ANY(:ids)`): no parameter limit."""


def _at(col, location_id):
    """SQL condition: `col` is the branch `location_id`, or one of them when it is a list (several
    branches summed as one, e.g. a role limited to some branches: the same statements, not one
    set per branch)."""
    if isinstance(location_id, (list, tuple, set, frozenset)):
        return col.in_(sorted(location_id))
    return col == location_id


def _ids_cond(col, orders):
    """`col IN (...)` for a list of orders/ids or an id SELECT (kept in SQL, so no parameter limit),
    or `col = ANY(:ids)` for an IdArray."""
    if isinstance(orders, Select):
        return col.in_(orders)
    if isinstance(orders, IdArray):
        from sqlalchemy import String, any_, bindparam
        from sqlalchemy.dialects.postgresql import ARRAY
        return col == any_(bindparam("job_ids", list(orders), type_=ARRAY(String), unique=True))
    return col.in_([getattr(o, "id", o) for o in orders])


def resolved_ids(db, orders, ids):
    """What the statements after the first should filter on, once a job SELECT (`orders`) has been
    read into `ids`. The SELECT carries the earned-date rule (a CASE over two dates), which the
    database would work out again inside every statement, and which Postgres can't estimate: it
    planned for one job and re-checked the rule per row (~80 ms a statement at 10k jobs). On Postgres
    the ids are the same jobs, as one array parameter. SQLite keeps the SELECT: an id list there
    would be a parameter per job (test_launch_b8_scale). A list given by the caller is kept as is."""
    if not isinstance(orders, Select):
        return orders
    bind = getattr(db, "bind", None)
    if bind is not None and bind.dialect.name == "postgresql":
        return IdArray(ids)
    return orders


# asyncpg refuses a statement with more than 32,767 bind parameters (PERF-15). A Python id list is
# sent in chunks well under that; an id SELECT stays in SQL and needs none.
IN_CHUNK = 5000


def chunks(ids, size: int = IN_CHUNK):
    ids = list(ids)
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


class _Plain(Numeric):
    """A figure read as the float of what ExactNumeric reads, to the same place: a database without exact
    numbers of its own (SQLite) has each one rounded to its column's scale, Postgres gives it as it is."""
    cache_ok = True

    def __init__(self, scale=2):
        super().__init__(scale=scale, asdecimal=False)

    def result_processor(self, dialect, coltype):
        form = f"%.{self.scale}f"
        return lambda v: None if v is None else float(form % v)


def plain(*cols) -> list:
    """These figures as plain floats. Where every row's are turned into floats anyway, making an exact
    number of each first took a good part of the time of a year's figures."""
    return [type_coerce(c, _Plain(c.type.impl_instance._effective_decimal_return_scale))
            if isinstance(c.type, ExactNumeric) else c for c in cols]


async def job_figures(db: AsyncSession, orders, dropped: Optional[set] = None) -> dict:
    """See _job_figures. A long id list is worked in chunks (each job's figures only read its own
    rows, so the chunks are independent)."""
    if isinstance(orders, Select) or len(orders) <= IN_CHUNK:
        return await _job_figures(db, orders, dropped)
    out: dict = {}
    for part in chunks(orders):
        out.update(await _job_figures(db, part, dropped))
    return out


async def _job_figures(db: AsyncSession, orders, dropped: Optional[set] = None) -> dict:
    """Per job: gross, net and tax of its lines; parts cost (less returned, restocked parts); what
    credit notes and revenue refunds took off it; and what it earned (all time):
    `charged` (with tax), `revenue` (ex tax) and `tax`. A dropped job earns only the money the
    shop kept (paid less refunds, capped at the bill); what was written off is never revenue.
    `orders` is a list of orders or a SELECT of order ids; the sums run in the database, one row
    per job comes back. `dropped` = the shop's dropped status keys (looked up when not given)."""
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
            select(Order.id, Order.status, Order.org_id, *plain(Order.total, Order.written_off))
            .where(_ids_cond(Order.id, orders)))).all():
        f = fig(oid)
        f["status"], f["total"], f["written_off"] = status, float(total or 0), float(wo or 0)
        org_of = org_of or org
    if org_of is None:          # none of these jobs exists: nothing more to read
        return _finish(out, dropped or set())
    if dropped is None:
        dropped = await _dropped_keys(db, org_of)
    orders = resolved_ids(db, orders, list(out))     # the same jobs, without re-running the SELECT

    is_part = (OrderLine.line_type == "part") | (OrderLine.kind == "product")
    rate = func.coalesce(OrderLine.tax_rate, 0)
    for oid, gross, net, cost in (await db.execute(
            select(OrderLine.order_id, *plain(
                func.sum(OrderLine.total), func.sum(OrderLine.total / (1 + rate / 100.0)),
                func.sum(case((is_part, func.coalesce(OrderLine.cost_price, 0) * OrderLine.qty), else_=0))))
            .where(_ids_cond(OrderLine.order_id, orders),
                   # A refund's own line (returns.REFUND_LINE_KIND) lowers what the customer owes on
                   # the job screen; for revenue the job keeps its sold value and the refund comes
                   # off below, once, on the day it was paid.
                   func.coalesce(OrderLine.kind, "") != "refund")
            .group_by(OrderLine.order_id))).all():
        f = fig(oid)
        f["gross"], f["net"], f["parts_cost"] = float(gross or 0), float(net or 0), float(cost or 0)
    # goods that came back to the shelf are no longer a cost of the job (at the job's cost for that item)
    # Only the jobs with a restocked return (a few) have their part lines' costs read, not every
    # line of every job: the join below needs a return for the job either way.
    returned = (select(ClientReturn.order_id).join(ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id)
                .where(ClientReturnLine.restock == True, _ids_cond(ClientReturn.order_id, orders)))  # noqa: E712
    unit = (select(OrderLine.order_id, OrderLine.ref_id, func.min(OrderLine.cost_price).label("cost"))
            .where(is_part, OrderLine.ref_id.isnot(None), OrderLine.order_id.in_(returned))
            .group_by(OrderLine.order_id, OrderLine.ref_id).subquery())
    for oid, back in (await db.execute(
            select(ClientReturn.order_id, func.sum(func.coalesce(unit.c.cost, 0) * ClientReturnLine.qty))
            .join(ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id)
            .join(unit, (unit.c.order_id == ClientReturn.order_id) & (unit.c.ref_id == ClientReturnLine.part_id))
            .where(ClientReturnLine.restock == True)  # noqa: E712
            .group_by(ClientReturn.order_id))).all():
        f = fig(oid)       # never below nothing: lines removed after their goods came back cost no more
        f["parts_cost"] = max(0.0, f["parts_cost"] - float(back or 0))
    # What a dropped job never took (still pending, or given back when jobs returned their parts on a
    # drop) isn't a cost of the job either. The parts it did take are.
    if dropped and any(f["status"] in dropped for f in out.values()):
        for oid, back in (await db.execute(
                select(OrderLine.order_id,
                       func.sum(func.coalesce(OrderLine.cost_price, 0) * func.coalesce(OrderLine.pending_stock, 0)))
                .join(Order, Order.id == OrderLine.order_id)
                .where(is_part, _ids_cond(OrderLine.order_id, orders), Order.status.in_(list(dropped)))
                .group_by(OrderLine.order_id))).all():
            f = fig(oid)
            f["parts_cost"] = max(0.0, f["parts_cost"] - float(back or 0))
    # credit notes on the invoices billing the job, ex tax and with tax — an invoice billing several
    # jobs shares them out by job total, the same split the job screen uses (order_money)
    from backend.services.order_money import invoice_job_shares, with_credit_note
    sh = invoice_job_shares(org_id=org_of, only=with_credit_note(org_of))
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
            select(Payment.order_id, *plain(
                func.sum(case((Payment.kind.in_(MONEY_IN), Payment.amount), else_=0)),
                func.sum(case((Payment.kind == "refund", func.abs(Payment.amount)), else_=0))))
            .where(_ids_cond(Payment.order_id, orders)).group_by(Payment.order_id))).all():
        f = fig(oid)
        f["paid"], f["refunded"] = float(paid or 0), float(back or 0)
    return _finish(out, dropped)


def _finish(out: dict, dropped: set) -> dict:
    """What each job earned, from its summed figures (see job_figures)."""
    for f in out.values():
        billed = f["gross"] - f["credited_gross"]
        overpaid = max(0.0, f["paid"] - max(billed, 0.0))
        f["refund_gross"] = max(0.0, f["refunded"] - overpaid)
        f["refund_net"] = f["refund_gross"] * (f["net"] / f["gross"]) if f["gross"] else f["refund_gross"]
        f["revenue"] = f["net"] - f["credit_net"] - f["refund_net"]
        f["charged"] = billed - f["refund_gross"]
        f["dropped"] = f["status"] in dropped
        if f["dropped"]:
            # the money kept, ex tax at the job's own tax share
            f["charged"] = min(max(f["paid"] - f["refunded"], 0.0), max(billed, 0.0))
            f["revenue"] = f["charged"] * (f["net"] / f["gross"]) if f["gross"] else f["charged"]
        else:
            f["written_off"] = 0.0
        f["tax"] = f["charged"] - f["revenue"]
    return out


async def average_job_revenue(db: AsyncSession, org_id: str, orders: Select) -> float:
    """The average of job_figures' `revenue` over a SELECT of order ids, as one SQL aggregate.
    Home shows it on every open: building job_figures for every closed job a shop ever had cost
    seconds and tens of MB at 33k jobs. Same rules: lines ex tax less credit notes and the ex-tax
    share of refunds that weren't an overpayment; a dropped job counts only the money kept."""
    dropped = await _dropped_keys(db, org_id)
    rate = func.coalesce(OrderLine.tax_rate, 0)
    ln = (select(OrderLine.order_id.label("oid"), func.sum(OrderLine.total).label("gross"),
                 func.sum(OrderLine.total / (1 + rate / 100.0)).label("net"))
          .where(OrderLine.order_id.in_(orders), func.coalesce(OrderLine.kind, "") != "refund")
          .group_by(OrderLine.order_id).subquery())
    from backend.services.order_money import invoice_job_shares, with_credit_note
    sh = invoice_job_shares(only=with_credit_note(org_id))
    cn = (select(sh.c.order_id.label("oid"), func.sum(CreditNote.subtotal * sh.c.share).label("net"),
                 func.sum(CreditNote.total * sh.c.share).label("gross"))
          .join(Invoice, Invoice.id == sh.c.invoice_id)
          .join(CreditNote, CreditNote.invoice_id == Invoice.id)
          .where(sh.c.order_id.in_(orders), CreditNote.status == "issued",
                 Invoice.status.notin_(VOID_STATUSES))
          .group_by(sh.c.order_id).subquery())
    pay = (select(Payment.order_id.label("oid"),
                  func.sum(case((Payment.kind.in_(MONEY_IN), Payment.amount), else_=0)).label("paid"),
                  func.sum(case((Payment.kind == "refund", func.abs(Payment.amount)), else_=0)).label("back"))
           .where(Payment.order_id.in_(orders)).group_by(Payment.order_id).subquery())

    zero, one = literal_column("0"), literal_column("1.0")       # inline: a fixed handful of binds

    def pos(x):
        return case((x > zero, x), else_=zero)

    gross, net = func.coalesce(ln.c.gross, zero), func.coalesce(ln.c.net, zero)
    paid, back = func.coalesce(pay.c.paid, zero), func.coalesce(pay.c.back, zero)
    billed = gross - func.coalesce(cn.c.gross, zero)
    share = case((gross != zero, net * one / gross), else_=one)    # the job's ex-tax share
    refund = pos(back - pos(paid - pos(billed)))                  # less any overpayment handed back
    revenue = net - func.coalesce(cn.c.net, zero) - refund * share
    if dropped:
        kept = pos(paid - back)
        kept = case((kept < pos(billed), kept), else_=pos(billed))
        revenue = case((Order.status.in_(list(dropped)), kept * share), else_=revenue)
    avg = (await db.execute(
        select(func.avg(revenue)).select_from(Order)
        .outerjoin(ln, ln.c.oid == Order.id).outerjoin(cn, cn.c.oid == Order.id)
        .outerjoin(pay, pay.c.oid == Order.id)
        .where(Order.id.in_(orders)))).scalar()
    return float(avg or 0)


def _billed_on(org_id):
    """Each job's first invoice staff actually issued (sent to the customer, not cancelled), as
    primary or linked job: (order_id, billed_at). The invoice a payment makes on its own is a
    draft that only turns partial/paid; it was never issued, so it doesn't bill the job."""
    live = [Invoice.org_id == org_id, Invoice.sent_at.isnot(None), Invoice.status.notin_(VOID_STATUSES)]
    # UNION ALL: only the earliest date per job is kept below, so duplicates change nothing and
    # aren't worth a sort to remove
    jobs = union_all(
        select(Invoice.order_id.label("order_id"), Invoice.sent_at.label("at"))
        .where(*live, Invoice.order_id.isnot(None)),
        select(InvoiceOrder.order_id.label("order_id"), Invoice.sent_at.label("at"))
        .join(Invoice, Invoice.id == InvoiceOrder.invoice_id).where(*live)).subquery()
    return select(jobs.c.order_id, func.min(jobs.c.at).label("billed_at")).group_by(jobs.c.order_id).subquery()


async def earned_jobs_query(db, org_id, df=None, dt=None, location_id=None, cols=None, *,
                            include_dropped: bool = False, technician_id: Optional[str] = None,
                            allowed_locations=None, with_date: bool = False,
                            dropped: Optional[set] = None):
    """SELECT of the work orders earned in the period — closed, or first billed on an issued
    invoice, whichever came first — with the date filter applied in the database. The one date
    rule for every report that counts a job's revenue. Estimates and deleted (archived) jobs never
    count; dropped jobs only with include_dropped (they earn the money they kept, see job_figures).
    with_date=True returns (Order, earned_at) rows, or `cols` + earned_at when cols are given."""
    billed = _billed_on(org_id)
    if dropped is None:
        dropped = await _dropped_keys(db, org_id)
    earned_at = case((Order.closed_at.is_(None), billed.c.billed_at),
                     (billed.c.billed_at.is_(None), Order.closed_at),
                     *([(Order.status.in_(dropped), Order.closed_at)] if dropped else []),   # the day it was dropped
                     (billed.c.billed_at < Order.closed_at, billed.c.billed_at),
                     else_=Order.closed_at)
    if cols is None:
        cols = (Order, earned_at.label("earned_at")) if with_date else (Order,)
    elif with_date:
        cols = (*cols, earned_at.label("earned_at"))
    q = (select(*cols).select_from(Order)
         .outerjoin(billed, billed.c.order_id == Order.id)
         .where(Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
                Order.closed_at.isnot(None) | billed.c.billed_at.isnot(None), *_in(earned_at, df, dt)))
    if not include_dropped and dropped:
        q = q.where(Order.status.notin_(dropped))
    if location_id:
        q = q.where(_at(Order.location_id, location_id))
    if allowed_locations is not None:
        q = q.where(Order.location_id.in_(list(allowed_locations) or [""]))
    if technician_id:
        q = q.where(Order.assigned_to_id == technician_id)
    return q


async def earned_jobs(db, org_id, df=None, dt=None, location_id=None) -> list:
    """Work orders earned in the period (see earned_jobs_query)."""
    return list((await db.execute(await earned_jobs_query(db, org_id, df, dt, location_id))).scalars().all())


def _manual_invoice():
    """SQL condition: an invoice that bills no work order."""
    # correlated, so it reads only this invoice's links (PERF-08: `NOT IN (SELECT … FROM
    # invoice_orders)` read every shop's links)
    from sqlalchemy import exists
    return Invoice.order_id.is_(None) & ~exists().where(InvoiceOrder.invoice_id == Invoice.id)


async def net_sales(db: AsyncSession, org_id: str, df: Optional[datetime] = None,
                    dt: Optional[datetime] = None, location_id: Optional[str] = None, *,
                    dropped: Optional[set] = None, jobs: Optional[dict] = None,
                    earned: Optional[dict] = None) -> dict:
    """Revenue, tax and COGS for a period (None = open-ended), per the definition above.
    `dropped`: the shop's dropped keys when the caller already has them. `jobs`: a dict the
    figures of the jobs earned in the period are put in (the Home dashboard's average job).
    `earned`: those figures when the caller already has them (job_figures of
    earned_jobs_query(df, dt, location_id, include_dropped=True)), so they aren't worked out twice."""
    return (await net_sales_windows(db, org_id, [(df, dt)], location_id, dropped=dropped,
                                    jobs=None if jobs is None else [jobs], earned=earned))[0]


def _within(col, df, dt):
    """`col` in the window, as one SQL condition (None when the window is open at both ends)."""
    conds = _in(col, df, dt)
    return conds[0] if len(conds) == 1 else (conds[0] & conds[1]) if conds else None


def _per_window(windows: list, col, value, extra=None) -> list:
    """SUM(value) once per (df, dt) window on `col`, as columns of one statement (None = no rows)."""
    cols = []
    for df, dt in windows:
        cond = _within(col, df, dt)
        if extra is not None:
            cond = extra if cond is None else (cond & extra)
        cols.append(func.sum(value if cond is None else case((cond, value))))
    return cols


def _span(windows: list) -> tuple:
    """The earliest start and the latest end of the windows (None = open)."""
    starts, ends = [df for df, _ in windows], [dt for _, dt in windows]
    return (None if any(x is None for x in starts) else min(starts),
            None if any(x is None for x in ends) else max(ends))


_WHOLE = 1 << 60


def _running(values: list) -> list:
    """Running totals, from 0, in whole 1/2**60ths: nothing is lost in adding or taking away, so a
    window's total is the same to the cent whichever others are read with it."""
    return [0, *accumulate(int(v * _WHOLE) for v in values)]


async def net_sales_windows(db: AsyncSession, org_id: str, windows: list, location_id=None, *,
                            dropped: Optional[set] = None, jobs: Optional[list] = None,
                            earned: Optional[dict] = None, refunds: Optional[list] = None) -> list:
    """net_sales for several (df, dt) windows in one pass: every table is read once and each sum is
    taken per window (Home's today and this month, or a period and the one before it, cost the
    statements of one). `jobs`: a list with one dict per window, filled as net_sales fills its own.
    `earned`: see net_sales (one window only). `refunds`: a list with one dict per window, given the
    ex-tax refunds taken off each job in it ({order id: amount}, services/sales_mix). Both lists may be
    shorter than `windows`: the first ones alone are filled.

    The jobs are put in date order once and each window is read off running totals, so a year drawn by
    the week (over a hundred windows) costs about what one window does."""
    n = len(windows)
    lo, hi = _span(windows)
    if dropped is None:
        dropped = await _dropped_keys(db, org_id)

    def sums(row, i, k):
        """The k figures of window i, from a row holding every window of one figure, then the next."""
        return [float(row[j * n + i] or 0) for j in range(k)]

    # refunds paid in the period, on any job (closed or not): their revenue share, ex tax
    rq = (select(Payment.order_id, *_per_window(windows, Payment.paid_at, Payment.amount))
          .join(Order, Order.id == Payment.order_id)
          .where(Order.org_id == org_id, Payment.kind == "refund", *_in(Payment.paid_at, lo, hi),
                 Order.archived == False,  # noqa: E712  (a deleted job is out of revenue, its refund too)
                 *([Order.status.notin_(dropped)] if dropped else []))
          .group_by(Payment.order_id))
    if location_id:
        rq = rq.where(_at(Order.location_id, location_id))
    refunded = {r[0]: [abs(float(a or 0)) for a in r[1:]] for r in (await db.execute(rq)).all()}
    refunded_ids = rq.with_only_columns(Payment.order_id).group_by(None)

    # the jobs earned in any window, by date, and where in them each window starts and ends
    if earned is not None:
        mine, cuts = list(earned.items()), [(0, len(earned))]
        figs = await job_figures(db, refunded_ids.distinct(), dropped) if refunded else {}
    else:
        eq = await earned_jobs_query(db, org_id, lo, hi, location_id, cols=(Order.id,),
                                     include_dropped=True, dropped=dropped, with_date=True)
        ids_q = eq.with_only_columns(Order.id)
        if n == 1 and not refunded:
            figs = await job_figures(db, ids_q, dropped)
            mine, cuts = list(figs.items()), [(0, len(figs))]
        else:
            dates = dict((r[0], r[1]) for r in (await db.execute(eq)).all())
            if refunded:      # the refunded jobs' figures come with the earned jobs', in the same pass
                both = union_all(ids_q, refunded_ids).subquery()
                ids_q = select(both.c[0]).distinct()
            figs = await job_figures(db, ids_q, dropped)
            by_date = sorted((at, i) for i, at in dates.items() if at is not None and i in figs)
            mine, days = [(i, figs[i]) for _, i in by_date], [at for at, _ in by_date]
            cuts = [(0 if df is None else bisect_left(days, df), len(days) if dt is None else bisect_right(days, dt))
                    for df, dt in windows]
    # a dropped job adds what it kept (net of its refunds and credit notes already)
    so_far = [_running([f["revenue"] if f["dropped"] else f["net"] for _, f in mine]),
              _running([f["tax"] if f["dropped"] else f["gross"] - f["net"] for _, f in mine]),
              _running([f["parts_cost"] for _, f in mine])]

    # credit notes issued in the period (a branch sees only those on its own jobs' invoices)
    cq = select(*_per_window(windows, CreditNote.issued_at, CreditNote.subtotal),
                *_per_window(windows, CreditNote.issued_at, CreditNote.tax_total)) \
        .where(CreditNote.org_id == org_id, CreditNote.status == "issued", *_in(CreditNote.issued_at, lo, hi))
    if location_id:
        cq = cq.join(Invoice, Invoice.id == CreditNote.invoice_id).join(Order, Order.id == Invoice.order_id) \
            .where(_at(Order.location_id, location_id))
    cn_row = (await db.execute(cq)).one()
    cd_row = [0] * (2 * n)
    if dropped:   # a dropped job's share of its invoices' credit notes is already inside what it kept
        from backend.services.order_money import invoice_job_shares, with_credit_note
        sh = invoice_job_shares(org_id=org_id, only=with_credit_note(org_id))
        dq = (select(*_per_window(windows, CreditNote.issued_at, CreditNote.subtotal * sh.c.share),
                     *_per_window(windows, CreditNote.issued_at, CreditNote.tax_total * sh.c.share))
              .select_from(CreditNote).join(sh, sh.c.invoice_id == CreditNote.invoice_id)
              .join(Order, Order.id == sh.c.order_id)
              .where(CreditNote.org_id == org_id, CreditNote.status == "issued", Order.status.in_(dropped),
                     *_in(CreditNote.issued_at, lo, hi)))
        if location_id:
            dq = dq.where(_at(Order.location_id, location_id))
        cd_row = (await db.execute(dq)).one()

    # counter sales and their card refunds (a sale's tax, where the till stores it, isn't revenue)
    sale_tax = getattr(Sale, "tax", None)
    sq = select(*_per_window(windows, Sale.created_at, Sale.total),
                *_per_window(windows, Sale.created_at, Sale.total_cost),
                *_per_window(windows, Sale.created_at, sale_tax if sale_tax is not None else literal_column("0"))) \
        .where(Sale.org_id == org_id, Sale.voided_at.is_(None), *_in(Sale.created_at, lo, hi))
    if location_id:
        sq = sq.where(_at(Sale.location_id, location_id))
    sale_row = (await db.execute(sq)).one()
    # goods brought back to the counter and refunded: a refund tied to no job. A till return
    # (ClientReturn.sale_id, ret01) knows what came back (cash and gift card, tax inside it, cost),
    # so it comes off revenue ex tax, tax and cost of goods; an older one only has its cash refund.
    cr = select(*_per_window(windows, Refund.created_at, Refund.amount)).outerjoin(
        ClientReturn, ClientReturn.id == Refund.return_id).where(
        Refund.org_id == org_id, Refund.order_id.is_(None), Refund.voided_at.is_(None),
        ClientReturn.sale_id.is_(None), *_in(Refund.created_at, lo, hi))
    if location_id:
        cr = cr.where(_at(ClientReturn.location_id, location_id))
    back_row = (await db.execute(cr)).one()
    tq = select(*_per_window(windows, ClientReturn.created_at, ClientReturn.amount),
                *_per_window(windows, ClientReturn.created_at, ClientReturn.tax),
                *_per_window(windows, ClientReturn.created_at, ClientReturn.cost)).where(
        ClientReturn.org_id == org_id, ClientReturn.sale_id.isnot(None), *_in(ClientReturn.created_at, lo, hi))
    if location_id:
        tq = tq.where(_at(ClientReturn.location_id, location_id))
    till_row = (await db.execute(tq)).one()
    srq = select(*_per_window(windows, Transaction.actual_date, func.abs(Transaction.amount))).where(
        Transaction.org_id == org_id, Transaction.status != "deleted", Transaction.ref_type == "sale",
        Transaction.txn_type.in_(("expense", "refund")), *_in(Transaction.actual_date, lo, hi))
    if location_id:
        srq = srq.where(Transaction.ref_id.in_(select(Sale.id).where(_at(Sale.location_id, location_id))))
    card_row = (await db.execute(srq)).one()

    # invoices that bill no job (none for a single branch: they carry no location)
    man_row, cost_row = [0] * (2 * n), [0] * n
    if not location_id:
        inv_date = func.coalesce(Invoice.issued_at, Invoice.created_at)
        mconds = [Invoice.org_id == org_id, Invoice.status.notin_(_NOT_ISSUED), _manual_invoice(),
                  *_in(inv_date, lo, hi)]
        man_row = (await db.execute(select(
            *_per_window(windows, inv_date, Invoice.subtotal - Invoice.discount),
            *_per_window(windows, inv_date, Invoice.tax)).where(*mconds))).one()
        cost_row = (await db.execute(
            select(*_per_window(windows, inv_date, InvoiceLine.qty * OrderLine.cost_price))
            .select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .join(OrderLine, OrderLine.id == InvoiceLine.order_line_id)
            .where(*mconds, InvoiceLine.kind == "product"))).one()

    out = []
    for i, (first, last) in enumerate(cuts):
        last = max(first, last)
        if jobs is not None and i < len(jobs):
            jobs[i].update(mine[first:last])
        job_net, job_tax, job_cost = ((run[last] - run[first]) / _WHOLE for run in so_far)
        refund_net = refund_tax = 0.0
        for oid, paid_back in refunded.items():
            f = figs.get(oid)
            if not paid_back[i] or not f or not f["refunded"]:
                continue
            share = paid_back[i] / f["refunded"]
            refund_net += f["refund_net"] * share
            if refunds is not None and i < len(refunds):
                refunds[i][oid] = f["refund_net"] * share
            refund_tax += (f["refund_gross"] - f["refund_net"]) * share
        cn_net, cn_tax = sums(cn_row, i, 2)
        d_net, d_tax = sums(cd_row, i, 2)
        cn_net, cn_tax = cn_net - d_net, cn_tax - d_tax
        sales, sales_cost, sales_tax = sums(sale_row, i, 3)
        sales -= sales_tax
        till_back, till_back_tax, till_back_cost = sums(till_row, i, 3)
        counter_returns = float(back_row[i] or 0) + till_back - till_back_tax
        sales_tax -= till_back_tax
        sales_cost -= till_back_cost
        sale_refunds = float(card_row[i] or 0)
        man_net, man_tax = sums(man_row, i, 2)
        man_cost = float(cost_row[i] or 0)
        revenue = job_net + sales + man_net - cn_net - refund_net - sale_refunds - counter_returns
        tax = job_tax + sales_tax + man_tax - cn_tax - refund_tax
        out.append({
            "revenue": q2(revenue), "tax": q2(tax), "gross": q2(revenue + tax),
            "jobs": q2(job_net), "counter_sales": q2(sales), "manual_invoices": q2(man_net),
            "credit_notes": q2(cn_net), "refunds": q2(refund_net + sale_refunds + counter_returns),
            "cogs": q2(job_cost + sales_cost + man_cost), "jobs_count": last - first,
            # the till by itself, after what came back to it
            "counter_net": q2(sales - sale_refunds - counter_returns), "counter_cogs": q2(sales_cost),
        })
    return out


async def net_sales_by_location(db: AsyncSession, org_id: str, df: Optional[datetime] = None,
                                dt: Optional[datetime] = None, *, jobs: Optional[dict] = None) -> dict:
    """{location_id: revenue} for every branch at once, each equal to
    net_sales(..., location_id)["revenue"]: the same terms, grouped by location in the database
    instead of one net_sales per branch (PERF-11: ~12 statements per location). Revenue tied to no
    branch (manual invoices, a sale with no location) is not in any row; callers show it apart.
    `jobs`: a dict the earned jobs' figures are put in (net_sales(..., earned=) of the same period
    reuses them)."""
    from collections import defaultdict
    rev: dict = defaultdict(float)
    dropped = await _dropped_keys(db, org_id)

    # earned jobs, each in its own branch
    earned = await earned_jobs_query(db, org_id, df, dt, cols=(Order.id,), include_dropped=True, dropped=dropped)
    loc_of = dict((await db.execute(select(Order.id, Order.location_id).where(
        Order.id.in_(earned)))).all())
    jf = await job_figures(db, earned, dropped)
    if jobs is not None:
        jobs.update(jf)
    for oid, f in jf.items():
        rev[loc_of.get(oid)] += f["revenue"] if f["dropped"] else f["net"]

    # refunds paid in the period on any (not dropped, not deleted) job: their revenue share
    rq = (select(Payment.order_id, Order.location_id, func.sum(Payment.amount))
          .join(Order, Order.id == Payment.order_id)
          .where(Order.org_id == org_id, Payment.kind == "refund", *_in(Payment.paid_at, df, dt),
                 Order.archived == False,  # noqa: E712
                 *([Order.status.notin_(dropped)] if dropped else []))
          .group_by(Payment.order_id, Order.location_id))
    in_period = {oid: (lid, abs(float(a or 0))) for oid, lid, a in (await db.execute(rq)).all()}
    if in_period:
        figs = await job_figures(db, rq.with_only_columns(Payment.order_id).group_by(None).distinct(), dropped)
        for oid, (lid, amount) in in_period.items():
            f = figs.get(oid)
            if f and f["refunded"]:
                rev[lid] -= f["refund_net"] * amount / f["refunded"]

    # credit notes on a branch's jobs' invoices (primary job), less a dropped job's share
    for lid, net in (await db.execute(
            select(Order.location_id, func.coalesce(func.sum(CreditNote.subtotal), 0))
            .select_from(CreditNote).join(Invoice, Invoice.id == CreditNote.invoice_id)
            .join(Order, Order.id == Invoice.order_id)
            .where(CreditNote.org_id == org_id, CreditNote.status == "issued", *_in(CreditNote.issued_at, df, dt))
            .group_by(Order.location_id))).all():
        rev[lid] -= float(net or 0)
    if dropped:
        from backend.services.order_money import invoice_job_shares, with_credit_note
        sh = invoice_job_shares(org_id=org_id, only=with_credit_note(org_id))
        for lid, net in (await db.execute(
                select(Order.location_id, func.coalesce(func.sum(CreditNote.subtotal * sh.c.share), 0))
                .select_from(CreditNote).join(sh, sh.c.invoice_id == CreditNote.invoice_id)
                .join(Order, Order.id == sh.c.order_id)
                .where(CreditNote.org_id == org_id, CreditNote.status == "issued", Order.status.in_(dropped),
                       *_in(CreditNote.issued_at, df, dt))
                .group_by(Order.location_id))).all():
            rev[lid] += float(net or 0)

    # counter sales ex tax, and what came back to the till
    sale_tax_col = getattr(Sale, "tax", None)
    sale_tax = func.coalesce(func.sum(sale_tax_col), 0) if sale_tax_col is not None else func.sum(0)
    for lid, total, tax in (await db.execute(
            select(Sale.location_id, func.coalesce(func.sum(Sale.total), 0), sale_tax)
            .where(Sale.org_id == org_id, Sale.voided_at.is_(None), *_in(Sale.created_at, df, dt))
            .group_by(Sale.location_id))).all():
        rev[lid] += float(total or 0) - float(tax or 0)
    for lid, amount in (await db.execute(
            select(ClientReturn.location_id, func.coalesce(func.sum(Refund.amount), 0))
            .select_from(Refund).outerjoin(ClientReturn, ClientReturn.id == Refund.return_id)
            .where(Refund.org_id == org_id, Refund.order_id.is_(None), Refund.voided_at.is_(None),
                   ClientReturn.sale_id.is_(None), *_in(Refund.created_at, df, dt))
            .group_by(ClientReturn.location_id))).all():
        rev[lid] -= float(amount or 0)
    for lid, amount, tax in (await db.execute(
            select(ClientReturn.location_id, func.coalesce(func.sum(ClientReturn.amount), 0),
                   func.coalesce(func.sum(ClientReturn.tax), 0))
            .where(ClientReturn.org_id == org_id, ClientReturn.sale_id.isnot(None),
                   *_in(ClientReturn.created_at, df, dt))
            .group_by(ClientReturn.location_id))).all():
        rev[lid] -= float(amount or 0) - float(tax or 0)
    for lid, amount in (await db.execute(
            select(Sale.location_id, func.coalesce(func.sum(func.abs(Transaction.amount)), 0))
            .select_from(Transaction).join(Sale, Sale.id == Transaction.ref_id)
            .where(Transaction.org_id == org_id, Transaction.status != "deleted", Transaction.ref_type == "sale",
                   Transaction.txn_type.in_(("expense", "refund")), *_in(Transaction.actual_date, df, dt))
            .group_by(Sale.location_id))).all():
        rev[lid] -= float(amount or 0)
    return {lid: q2(v) for lid, v in rev.items() if lid is not None}


def shop_payments(org_id: str, location_id: Optional[str] = None):
    """SQL condition: a payment of this shop (of this branch). Every payment carries its shop
    (audit DB-01: filled from its job, invoice, cash box, client or drawer shift when written);
    a branch's are its jobs'."""
    if location_id:
        return (Payment.org_id == org_id) & Payment.order_id.in_(select(Order.id).where(
            Order.org_id == org_id, _at(Order.location_id, location_id)))
    return Payment.org_id == org_id


def money_in_payment():
    """SQL condition: a payment that brought new money in. Paying from a client's balance doesn't,
    nor does a gift card (FIN-09: its money came in when the card was sold)."""
    return func.coalesce(Payment.method, "").notin_(("balance", "gift_card"))


async def cash_collected(db: AsyncSession, org_id: str, df: Optional[datetime] = None,
                         dt: Optional[datetime] = None, location_id: Optional[str] = None) -> dict:
    """Money in and money handed back in a period: {"in", "refunds", "net"}."""
    return (await cash_collected_windows(db, org_id, [(df, dt)], location_id))[0]


async def cash_collected_windows(db: AsyncSession, org_id: str, windows: list,
                                 location_id: Optional[str] = None) -> list:
    """cash_collected for several (df, dt) windows at once: each sum is taken per window in the
    same statement (the Home dashboard's today and this month: 4 statements instead of 8)."""
    def per_window(col, value, extra=None):
        return _per_window(windows, col, value, extra)

    def bound(col):
        """The outer filter: from the earliest start to the latest end (None = open)."""
        return _in(col, *_span(windows))

    n = len(windows)
    is_refund = func.coalesce(Payment.kind, "payment") == "refund"
    prow = (await db.execute(select(
        *per_window(Payment.paid_at, Payment.amount, ~is_refund),
        *per_window(Payment.paid_at, Payment.amount, is_refund))
        .where(shop_payments(org_id, location_id), money_in_payment(), *bound(Payment.paid_at)))).one()
    sq = select(*per_window(Sale.created_at, Sale.total)).where(
        Sale.org_id == org_id, Sale.paid == True, Sale.voided_at.is_(None), *bound(Sale.created_at))  # noqa: E712
    if location_id:
        sq = sq.where(_at(Sale.location_id, location_id))
    srow = (await db.execute(sq)).one()
    # Money handed back at the till moves no Payment: a till return's cash refund (a Refund with no
    # payment of its own; deleted ones put the cash back) and card refunds of counter sales.
    tq = select(*per_window(Refund.created_at, Refund.amount)).outerjoin(
        ClientReturn, ClientReturn.id == Refund.return_id).where(
        Refund.org_id == org_id, Refund.payment_id.is_(None), Refund.voided_at.is_(None),
        *bound(Refund.created_at))
    if location_id:
        tq = tq.where(_at(ClientReturn.location_id, location_id))
    trow = (await db.execute(tq)).one()
    srq = select(*per_window(Transaction.actual_date, func.abs(Transaction.amount))).where(
        Transaction.org_id == org_id, Transaction.status != "deleted", Transaction.ref_type == "sale",
        Transaction.txn_type.in_(("expense", "refund")), *bound(Transaction.actual_date))
    if location_id:
        srq = srq.where(Transaction.ref_id.in_(select(Sale.id).where(_at(Sale.location_id, location_id))))
    xrow = (await db.execute(srq)).one()
    out = []
    for i in range(n):
        money_in = float(prow[i] or 0) + float(srow[i] or 0)
        back = abs(float(prow[n + i] or 0)) + float(trow[i] or 0) + float(xrow[i] or 0)
        out.append({"in": q2(money_in), "refunds": q2(back), "net": q2(money_in - back)})
    return out


async def receivables(db: AsyncSession, org_id: str, location_id: Optional[str] = None,
                      open_only: bool = False, *, dropped: Optional[set] = None,
                      job_conds: list = ()) -> float:
    """What customers still owe (see the definition above), summed in the database. `job_conds`:
    only jobs the caller's role may see (scoping.order_conds)."""
    from backend.services.order_money import balances_due
    if dropped is None:
        dropped = await _dropped_keys(db, org_id)
    due = balances_due(org_id)
    q = select(func.coalesce(func.sum(due.c.owed), 0)).select_from(due).join(Order, Order.id == due.c.order_id).where(
        Order.org_id == org_id, Order.is_estimate == False, Order.archived == False, *job_conds)  # noqa: E712
    if dropped:
        q = q.where(Order.status.notin_(dropped))
    if location_id:
        q = q.where(_at(Order.location_id, location_id))
    if open_only:
        q = q.where(Order.closed_at.is_(None))
    owed = float((await db.execute(q)).scalar() or 0)
    if not location_id and not open_only:
        owed += await owed_without_job(db, org_id)
    return q2(owed)


async def owed_without_job(db: AsyncSession, org_id: str) -> float:
    """Left to pay on invoices made without a job (they belong to no branch)."""
    return float((await db.execute(select(func.coalesce(func.sum(
        Invoice.total - Invoice.amount_paid - Invoice.credited), 0)).where(
        Invoice.org_id == org_id, Invoice.status.notin_(_NOT_ISSUED + ("paid",)), _manual_invoice(),
        (Invoice.total - Invoice.amount_paid - Invoice.credited) > 0))).scalar() or 0)


def invoice_owed():
    """What is left to pay on an invoice: total less payments less credit notes."""
    return (Invoice.total - func.coalesce(Invoice.amount_paid, 0) - func.coalesce(Invoice.credited, 0))


def _bills(job, where):
    """SQL condition: the invoice bills a job (an alias of Order) that is `where`, as its first job or
    a linked one."""
    from sqlalchemy import exists, or_
    return or_(exists(select(job.id).where(job.id == Invoice.order_id, where)),
               exists(select(InvoiceOrder.invoice_id).join(job, job.id == InvoiceOrder.order_id)
                      .where(InvoiceOrder.invoice_id == Invoice.id, where)))


def invoice_at(places) -> list:
    """The invoices of these branches (services/home.places_for's answer; None = the whole shop, every
    invoice): those billing at least one job there. One that bills no job belongs to the shop, so no
    branch counts it, as with its sales. To collect, the Invoices list, "needs you" and the brief ask this."""
    from sqlalchemy.orm import aliased
    if places is None:
        return []
    job = aliased(Order)
    return [_bills(job, _at(job.location_id, places))]


def invoice_overdue(at, days: int = 0):
    """SQL condition: the invoice's last day to pay is over, and by more than `days` days. Days are its
    branch's (the shop's for one without a job); `at` is dates.wall_now_for's answer. A date somebody
    picked is stored as its midnight, one worked out by the app as a UTC moment (dates.calendar_day)."""
    from sqlalchemy import and_, or_
    from sqlalchemy.orm import aliased

    from backend.services.dates import wall_to_utc

    def on(zone, location_id):
        day = at(location_id).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days)
        # the shop day starts within 14 hours of `day` itself, the only picked date that can lie between
        return and_(Invoice.due_at < wall_to_utc(day, zone), Invoice.due_at != day)

    others: dict = {}
    for lid in at.branches:
        if at.zone(lid) != at.shop_tz:
            others.setdefault(at.zone(lid), []).append(lid)
    if not others:
        return on(at.shop_tz, None)
    job = aliased(Order)
    branch = select(job.location_id).where(job.id == Invoice.order_id).scalar_subquery()
    special = [lid for ids in others.values() for lid in ids]
    return or_(and_(or_(branch.is_(None), branch.not_in(special)), on(at.shop_tz, None)),
               *[and_(branch.in_(ids), on(zone, ids[0])) for zone, ids in others.items()])


def days_over(at, location_id, due_at) -> int:
    """Whole days since an invoice's last day to pay, on its branch's calendar: over 0 when
    invoice_overdue says so."""
    from backend.services.dates import calendar_day
    return 0 if due_at is None else (at(location_id).date() - calendar_day(due_at, at.zone(location_id))).days


async def days_late(db: AsyncSession, org_id: str, ids: list) -> dict:
    """{invoice id: days} of the ones in `ids` a customer is late paying, as the Invoices list's "overdue"
    picks them."""
    from sqlalchemy.orm import aliased

    from backend.services.dates import wall_now_for
    if not ids:
        return {}
    at, job = await wall_now_for(db, org_id), aliased(Order)
    return {i: days_over(at, place, due) for i, place, due in (await db.execute(
        select(Invoice.id, job.location_id, Invoice.due_at).outerjoin(job, job.id == Invoice.order_id).where(
            Invoice.id.in_(ids), *unpaid_invoice_conds(org_id, await dropped_keys(db, org_id), overdue_at=at)))).all()}


def unpaid_invoice_conds(org_id: str, dropped=(), *, overdue_at=None, every_job_live: bool = False) -> list:
    """An invoice a customer still has to pay: issued (never a draft or a cancelled one), with money
    left after payments and credit notes, and billing no job or at least one job that is neither
    dropped (its balance was written off) nor deleted. Home's count, the Invoices filter and the
    morning brief share it. `overdue_at` (dates.wall_now_for's answer): and overdue (invoice_overdue). `every_job_live`:
    leave out an invoice with any dropped or deleted job (what a customer is asked to pay must not
    hold a part that was written off)."""
    from sqlalchemy import and_, or_
    from sqlalchemy.orm import aliased
    job = aliased(Order)          # its own name: never mixed up with a job the caller's query reads
    gone = or_(job.archived == True, job.status.in_(sorted(dropped) or [""]))  # noqa: E712

    conds = [Invoice.org_id == org_id, Invoice.status.notin_(_NOT_ISSUED + ("paid",)), invoice_owed() > 0]
    conds.append(~_bills(job, gone) if every_job_live else
                 or_(_manual_invoice(), _bills(job, and_(job.org_id == org_id, ~gone))))
    if overdue_at is not None:
        conds.append(invoice_overdue(overdue_at))
    return conds


async def operating_expenses(db: AsyncSession, org_id: str, df: Optional[datetime] = None,
                             dt: Optional[datetime] = None, tzname: Optional[str] = None,
                             locations: Optional[list] = None) -> float:
    """Expense records plus expense cash transactions, never a refund to a customer. df/dt are
    naive-UTC instants; an expense record's date is a shop calendar day, so the window is turned
    into the shop's dates (tzname) before it is compared with it. `locations`: only those
    branches' (see spending)."""
    return (await spending(db, org_id, df, dt, tzname, locations))[0]


NO_BRANCH = ("",)          # `locations` of spending: only what belongs to no branch


async def spending(db: AsyncSession, org_id: str, df: Optional[datetime] = None,
                   dt: Optional[datetime] = None, tzname: Optional[str] = None,
                   locations: Optional[list] = None) -> tuple:
    """spending_windows for one period."""
    return (await spending_windows(db, org_id, [(df, dt)], tzname, locations))[0]


async def spending_windows(db: AsyncSession, org_id: str, windows: list, tzname: Optional[str] = None,
                           locations: Optional[list] = None) -> list:
    """Per (df, dt) window: (operating expenses, processing fees, unconverted), in two statements (two more when a cashbox
    holds another currency). Operating expenses: see operating_expenses. Processing fees: the card and
    online `fee` transactions. Amounts are signed, so a reversed or corrected expense nets out. A
    foreign cashbox's spending is converted with its stored rate; with no rate it is left out and named
    in `unconverted` ([{code, symbol, amount}], as in /cash/summary), never counted as home money.
    `locations` (a list of branch ids) limits both to those branches: expense records tagged to
    one of them, and transactions on their branches' cashboxes. A shop-wide expense (no branch)
    or a cashbox with no branch belongs to no branch, as a manual invoice's revenue does; `NO_BRANCH`
    asks for just those."""
    from backend.models import Account
    from backend.services.currency import home_rates, symbol_for, to_home
    from backend.services.dates import zone

    def shop_date(instant: datetime):
        if not tzname:
            return instant.date()
        return instant.replace(tzinfo=timezone.utc).astimezone(zone(tzname)).date()
    txn_date = func.coalesce(Transaction.actual_date, Transaction.created_at)
    # the ledger's sign: money out is negative, a reversal (money back in) positive
    opex = case(((Transaction.txn_type == "expense")
                 & func.coalesce(Transaction.ref_type, "").notin_(NOT_SPENDING), -Transaction.amount), else_=0)
    fee = case((Transaction.txn_type == "fee", -Transaction.amount), else_=0)
    n, (lo, hi) = len(windows), _span(windows)
    tq = select(Account.currency_code, *_per_window(windows, txn_date, opex), *_per_window(windows, txn_date, fee)).join(
        Account, Account.id == Transaction.account_id).where(
        Transaction.org_id == org_id, Transaction.txn_type.in_(("expense", "fee")),
        Transaction.status != "deleted", *_in(txn_date, lo, hi)).group_by(Account.currency_code)
    econds = [Expense.org_id == org_id, Expense.deleted_at.is_(None)]
    if locations is not None:
        def at(col): return col.is_(None) if locations is NO_BRANCH else col.in_(sorted(locations) or [""])
        tq = tq.where(at(Account.location_id))
        econds.append(at(Expense.location_id))
    groups = (await db.execute(tq)).all()
    base, rates = (await home_rates(db, org_id)) if any(code for code, *_ in groups) else ("", {})
    days = [(None if df is None else shop_date(df), None if dt is None else shop_date(dt)) for df, dt in windows]
    recs = (await db.execute(select(*_per_window(days, Expense.expense_date, Expense.amount)).where(
        *econds, *_in(Expense.expense_date, *_span(days))))).one()
    out = []
    for i in range(n):
        txns = fees = Decimal(0)
        apart: dict = {}
        for code, *sums in groups:
            spent, charged = sums[i] or 0, sums[n + i] or 0
            home = to_home(spent, code, base, rates)
            if home is None:
                apart[code.upper()] = apart.get(code.upper(), Decimal(0)) + Decimal(str(spent)) + Decimal(str(charged))
                continue
            txns += home
            fees += to_home(charged, code, base, rates)
        out.append((q2(txns + Decimal(str(recs[i] or 0))), q2(fees),
                    [{"code": c, "symbol": symbol_for(c, c), "amount": q2(v)} for c, v in sorted(apart.items()) if v]))
    return out


def low_stock_query(org_id: str, conds: list = ()):
    """Active items with a minimum set, on hand at or under it: (id, name, min_stock, qty) rows,
    counted in the database. `conds` on StockLevel keep it to the stock the caller may see (a branch,
    their warehouses); a part with none of its stock there counts as having none."""
    on_hand = (select(StockLevel.part_id, func.sum(StockLevel.qty_available).label("qty"))
               .join(Part, Part.id == StockLevel.part_id).where(Part.org_id == org_id, *conds)
               .group_by(StockLevel.part_id).subquery())
    qty = func.coalesce(on_hand.c.qty, 0)
    return (select(Part.id, Part.name, Part.min_stock, qty.label("qty"))
            .outerjoin(on_hand, on_hand.c.part_id == Part.id)
            .where(Part.org_id == org_id, Part.active == True, TRACKED,  # noqa: E712
                   func.coalesce(Part.min_stock, 0) > 0, qty <= Part.min_stock))


def low_stock_count_query(org_id: str):
    return select(func.count()).select_from(low_stock_query(org_id).subquery())
