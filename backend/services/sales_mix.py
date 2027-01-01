"""What the net sales of a period were made of: labour, parts, the counter, and what fits none of them.

Every amount is a share of services/revenue's net sales, on the day the sale was earned (the job was
closed or first billed, whichever came first). A job's lines carry what the job earned: its discounts,
and the refunds and credit notes of the period, are spread over its lines by value, the way revenue
works out their tax. So the types and `other` add up exactly to net sales, and a service's amount
here, on Home and in the report with dates "earned" is one number.

`other` holds fees, plans and lines typed by hand, invoices that bill no job, and credits or refunds
with no job line behind them."""
from typing import Optional

from sqlalchemy import case, func, select

from backend.models import ClientReturn, ClientReturnLine, CreditNote, Invoice, Order, OrderLine, ORDER_LINE_ROLES
from backend.services import revenue
from backend.services.money import q2

TYPES = ("labour", "parts", "counter", "other")
_REDEEMED = tuple(r for r in ORDER_LINE_ROLES if r != "item")     # coupon, loyalty, gift card: a discount

_part = (OrderLine.line_type == "part") | (OrderLine.kind == "product")
_labour = (OrderLine.line_type == "labour") | (OrderLine.kind == "service")
_discount = func.coalesce(OrderLine.line_role, "item").in_(_REDEEMED) | (
    (OrderLine.line_type == "fee") & (OrderLine.total < 0))


async def _credits(db, org_id: str, windows: list, places, dropped: set) -> dict:
    """{order id: [ex-tax credit notes issued in each window]}, an invoice's shared between its jobs.
    A dropped job's are already inside what it kept."""
    from sqlalchemy.orm import aliased

    from backend.services.order_money import invoice_job_shares, with_credit_note
    sh = invoice_job_shares(org_id=org_id, only=with_credit_note(org_id))
    q = (select(sh.c.order_id, *revenue._per_window(windows, CreditNote.issued_at, CreditNote.subtotal * sh.c.share))
         .select_from(CreditNote).join(sh, sh.c.invoice_id == CreditNote.invoice_id)
         .join(Order, Order.id == sh.c.order_id)
         .where(CreditNote.org_id == org_id, CreditNote.status == "issued",
                *revenue._in(CreditNote.issued_at, *revenue._span(windows)),
                *([Order.status.notin_(sorted(dropped))] if dropped else []))
         .group_by(sh.c.order_id))
    if places:       # as net sales: a branch's credit notes are those on its own jobs' invoices
        first = aliased(Order)
        q = (q.join(Invoice, Invoice.id == CreditNote.invoice_id).join(first, first.id == Invoice.order_id)
             .where(revenue._at(first.location_id, places)))
    return {r[0]: [float(a or 0) for a in r[1:]] for r in (await db.execute(q)).all()}


async def sales_mix(db, org_id: str, windows: list, places=None, *, dropped: Optional[set] = None,
                    extra: list = (), only: Optional[set] = None) -> list:
    """Per (df, dt) window: {"net": net_sales' figures, "types": {type: amount}, "cost": {"parts",
    "counter"}, "jobs": job_figures of the jobs earned, "items": {"labour"|"parts": {name: {"amount",
    "jobs", "qty", "cost"}}}}. `extra`: more windows, whose net sales alone are wanted; they come
    last, as {"net"} (Home's month beside another period). `only`: the items come from these jobs alone
    (the net sales and types stay the shop's)."""
    if dropped is None:
        dropped = await revenue.dropped_keys(db, org_id)
    every = [*windows, *extra]
    jobs: list = [{} for _ in every]
    back: list = [{} for _ in every]
    nets = await revenue.net_sales_windows(db, org_id, every, places, dropped=dropped, jobs=jobs, refunds=back)
    credit = await _credits(db, org_id, windows, places, dropped) if any(n["credit_notes"] for n in nets) else {}
    values = []
    for i in range(len(windows)):
        v = {oid: f["revenue"] if f["dropped"] else f["net"] for oid, f in jobs[i].items()}
        for oid, amount in back[i].items():
            v[oid] = v.get(oid, 0.0) - amount
        for oid, amounts in credit.items():
            if amounts[i]:
                v[oid] = v.get(oid, 0.0) - amounts[i]
        values.append(v if only is None else {oid: x for oid, x in v.items() if oid in only})

    lines = await _lines(db, {oid for v in values for oid in v})
    out = []
    for i, v in enumerate(values):
        items: dict = {"labour": {}, "parts": {}}
        for oid, value in v.items():
            mine = [x for x in lines.get(oid, ()) if x[0] != "discount"]
            whole = sum(x[3] for x in mine)
            earned = jobs[i].get(oid)
            costs = sum(x[4] for x in mine if x[0] == "parts")
            for kind, name, qty, net, cost in mine:
                if kind == "other":
                    continue
                row = items[kind].setdefault(name, {"amount": 0.0, "jobs": set(), "qty": 0.0, "cost": 0.0})
                row["amount"] += value * net / whole if whole else 0.0
                if earned is not None:
                    row["jobs"].add(oid)
                    row["qty"] += qty
                    # a job's parts cost leaves out what went back to the shelf
                    row["cost"] += (cost if kind == "labour" else
                                    earned["parts_cost"] * cost / costs if costs else 0.0)
        net = nets[i]
        types = {k: q2(sum(r["amount"] for r in items[k].values())) for k in ("labour", "parts")}
        types["counter"] = net["counter_net"]
        rest = q2(net["revenue"] - sum(types.values()))
        if rest and abs(rest) <= 0.02:          # cents lost in rounding, not a sale of its own
            big = max(types, key=lambda k: abs(types[k]))
            types[big], rest = q2(types[big] + rest), 0.0
        types["other"] = rest
        out.append({"net": net, "types": types, "jobs": jobs[i], "items": items,
                    "cost": {"parts": q2(sum(f["parts_cost"] for f in jobs[i].values())),
                             "counter": net["counter_cogs"]}})
    return [*out, *({"net": n} for n in nets[len(windows):])]


async def _lines(db, ids: set) -> dict:
    """{order id: [(kind, name, qty, net, cost)]} of these jobs, one row per name. A refund's own line
    is left out: the refund itself comes off on the day it was paid (services/revenue)."""
    kind = case((_discount, "discount"), (_part, "parts"), (_labour, "labour"), else_="other")
    rate = func.coalesce(OrderLine.tax_rate, 0)
    out: dict = {}
    for part in revenue.chunks(sorted(ids)):
        one = (select(OrderLine.order_id.label("oid"), kind.label("kind"), OrderLine.description.label("name"),
                      OrderLine.qty.label("qty"), (OrderLine.total / (1 + rate / 100.0)).label("net"),
                      (func.coalesce(OrderLine.cost_price, 0) * OrderLine.qty).label("cost"))
               .where(OrderLine.order_id.in_(part), func.coalesce(OrderLine.kind, "") != "refund").subquery())
        for oid, k, name, qty, net, cost in (await db.execute(
                select(one.c.oid, one.c.kind, one.c.name, func.sum(one.c.qty), func.sum(one.c.net),
                       func.sum(one.c.cost)).group_by(one.c.oid, one.c.kind, one.c.name))).all():
            out.setdefault(oid, []).append((k, (name or "").strip() or "Unnamed", float(qty or 0),
                                            float(net or 0), float(cost or 0)))
    return out


async def _returned(db, ids: set) -> dict:
    """{part name: units put back on the shelf} from these jobs, under the name on the job's line."""
    out: dict = {}
    for part in revenue.chunks(sorted(ids)):
        back = (select(ClientReturn.order_id, ClientReturnLine.part_id, func.sum(ClientReturnLine.qty).label("qty"))
                .join(ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id)
                .where(ClientReturn.order_id.in_(part), ClientReturnLine.restock == True)  # noqa: E712
                .group_by(ClientReturn.order_id, ClientReturnLine.part_id).subquery())
        name = func.min(OrderLine.description)
        for n, qty in (await db.execute(
                select(name, back.c.qty).join(back, (back.c.order_id == OrderLine.order_id)
                                              & (back.c.part_id == OrderLine.ref_id))
                .where(_part).group_by(back.c.order_id, back.c.part_id, back.c.qty))).all():
            key = (n or "").strip() or "Unnamed"
            out[key] = out.get(key, 0.0) + float(qty or 0)
    return out


async def item_rows(db, org_id: str, df, dt, kind: str, places=None, job_conds: list = ()) -> dict:
    """Services ("labour") or products ("parts") of the jobs earned in the period, as the reports list
    them: {name: {"qty", "rev", "cost"}}. They add up to that type on Home. `job_conds`: only the
    jobs the reader may see."""
    only = None if not job_conds else set((await db.execute(select(Order.id).where(
        Order.org_id == org_id, *job_conds))).scalars())
    mix = (await sales_mix(db, org_id, [(df, dt)], places, only=only))[0]
    rows = {n: {"qty": r["qty"], "rev": r["amount"], "cost": r["cost"]} for n, r in mix["items"][kind].items()}
    ids = {oid for oid in mix["jobs"] if only is None or oid in only}
    if kind == "parts" and ids:
        for name, qty in (await _returned(db, ids)).items():
            if name in rows:
                rows[name]["qty"] = max(0.0, rows[name]["qty"] - qty)
    return rows


async def by_technician(db, org_id: str, windows: list, places=None, job_conds: list = (), *,
                        dropped: Optional[set] = None, money: bool = True) -> list:
    """Per window, {employee id (None = nobody): {"jobs", "revenue", "cost", "hours", "at"}} of the jobs
    earned in it, each under the person it is assigned to: how many, what they earned ex tax, their
    parts' cost (both 0 without `money`), how long each took door to door and when it was earned. The
    Team tab, Business and analytics and the Technician performance report with dates "earned" all read this."""
    lo, hi = revenue._span(windows)
    earned = (await revenue.earned_jobs_query(
        db, org_id, lo, hi, places, cols=(Order.id, Order.assigned_to_id, Order.created_at, Order.closed_at),
        with_date=True, dropped=dropped)).where(*job_conds)
    rows = (await db.execute(earned)).all()
    figs = await revenue.job_figures(db, earned.with_only_columns(Order.id), dropped) if rows and money else {}
    out: list = [{} for _ in windows]
    for oid, who, created, closed, at in rows:
        for i, (df, dt) in enumerate(windows):
            if (df is not None and at < df) or (dt is not None and at > dt):
                continue
            a = out[i].setdefault(who, {"jobs": 0, "revenue": 0.0, "cost": 0.0, "hours": [], "at": []})
            a["jobs"] += 1
            a["at"].append(at)
            if money:
                a["revenue"] += figs[oid]["revenue"]
                a["cost"] += figs[oid]["parts_cost"]
            if created and closed:
                a["hours"].append((closed - created).total_seconds() / 3600.0)
    return out
