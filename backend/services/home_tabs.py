"""The four tabs of Home: Overview, Business, Team and a person's own page.

`reader_for` works out once what the person may see, as plain values. Every figure then comes from the
rule of the list or report it opens (services/revenue, sales_mix, quick_filters, home_series,
home_quality). Each block is worked out on its own: one that fails is {"error": true} and the rest of
the page still shows. What the person has no right to is left out, never 0."""
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased, selectinload

from backend.models import (
    DocumentSignature, Employee, Invoice, InvoiceOrder, NotificationLog, Order, OrderStatus, OrderStatusLog, TimeEntry,
    WorkOrderType,
)
from backend.services import home_quality as quality
from backend.services import quick_filters, revenue
from backend.services import home_series as trend
from backend.services.dates import now_utc, utc_iso, wall_now_for
from backend.services.home import account_balances, at_places, open_work, places_for
from backend.services.money import q2
from backend.services.sales_mix import by_technician, sales_mix

log = logging.getLogger("tekly.home")
MONEY_REFUSED = "This page shows the shop's money. Ask the owner for access to finance and reports."
TEAM_REFUSED = "This page shows the team's figures. Ask the owner for access to reports."
ERROR = {"error": True}


@dataclass
class Reader:
    """Who is looking: the branches and jobs their figures cover, and the rights they hold."""
    org_id: str
    me: str
    places: Any                      # services/home.places_for
    covers: str                      # shop | branch | branches | own
    tz: str
    job_conds: list = field(repr=False, default_factory=list)
    own: bool = False                # only their own work orders
    sales: bool = False              # net sales, the sentence in money
    profit: bool = False             # needs the cost right too: profit beside sales gives costs away
    owed: bool = False               # what customers owe, as the jobs' "to collect" list shows it
    prices: bool = False             # what a job or a quote comes to
    balances: bool = False
    hours: bool = False              # others' hours; everyone sees their own
    payroll_ids: Optional[set] = None
    team: bool = False
    drafts: bool = False
    draft_conds: list = field(repr=False, default_factory=list)    # the drafts they may send
    invoice_conds: list = field(repr=False, default_factory=list)  # the invoices they may see
    owner: bool = False
    reports: Optional[set] = None    # the role's Reports list (None = all)
    at: Any = None                   # dates.wall_now_for
    statuses: dict = field(repr=False, default_factory=dict)      # home_quality.status_groups

    @property
    def dropped(self) -> set:
        """The shop's dropped statuses (revenue.dropped_keys), read once for the page."""
        return {k for k, (group, _) in self.statuses.items() if group == "dropped"}

    @property
    def whole_shop(self) -> bool:
        return self.covers == "shop"

    @property
    def here(self) -> list:
        """Conditions on Order: the jobs this person's figures count."""
        return [*at_places(Order.location_id, self.places), *self.job_conds]

    all_branches: bool = True        # the role isn't limited to some branches
    does_jobs: bool = False          # has work of their own to show (works_on_jobs)

    def key(self) -> tuple:
        """What the cache must tell apart beside the branches and scope (reports._home_key)."""
        return (self.covers, self.sales, self.profit, self.owed, self.prices, self.balances, self.hours, self.team, self.drafts,
                self.owner, self.does_jobs, None if self.payroll_ids is None else sorted(self.payroll_ids),
                None if self.reports is None else sorted(self.reports))

    def tabs(self) -> list:
        return ["overview", *(["business"] if self.sales else []), *(["team"] if self.team else []),
                *(["mine"] if self.own or self.does_jobs else [])]


WORKED_DAYS = 90


async def works_on_jobs(db, r: Reader) -> bool:
    """Whether the person's own page has anything to say: an open job of theirs, or one finished or time
    clocked in the last WORKED_DAYS, in any branch."""
    since = now_utc() - timedelta(days=WORKED_DAYS)
    theirs = [Order.org_id == r.org_id, Order.assigned_to_id == r.me, Order.archived == False]  # noqa: E712
    return bool((await db.execute(select(or_(
        select(Order.id).where(*theirs, quick_filters.open_job(r.org_id)).exists(),
        select(Order.id).where(*trend.finished_conds(r.org_id, r.dropped), *theirs, Order.closed_at >= since).exists(),
        select(TimeEntry.id).where(TimeEntry.org_id == r.org_id, TimeEntry.employee_id == r.me,
                                   TimeEntry.state != "void", TimeEntry.started_at >= since).exists())))).scalar())


async def reader_for(db, current, location_id: Optional[str]) -> tuple:
    """(Reader, the record scope)."""
    from backend.routers.reports import _home_scope, _perm_set, _scope_limited
    from backend.services.auth import is_shop_owner
    from backend.services.scoping import draft_conds, invoice_conds
    from backend.services.role_limits import allowed_report_keys
    places = await places_for(db, current, location_id)
    scope, job_conds = await _home_scope(db, current)
    may = await _perm_set(db, current, (
        "can_view_finance", "can_view_reports", "can_view_invoices", "can_view_balance", "can_see_profit",
        "can_view_purchase_price", "can_view_payroll", "can_approve_agent_sends", "can_view_item_prices"))
    money = may["can_view_finance"] and not _scope_limited(scope)
    sales = money and may["can_view_reports"]
    hours = may["can_view_payroll"] and not scope.own_orders
    allowed = await allowed_report_keys(db, current) if may["can_view_reports"] else set()
    payroll_ids = None
    if hours:
        from backend.services.payroll_views import payroll_scope_ids
        payroll_ids = await payroll_scope_ids(db, current)
    at = await wall_now_for(db, current.org_id)
    return Reader(
        org_id=current.org_id, me=current.id, places=places, tz=at.zone(places) if isinstance(places, str) else at.shop_tz,
        covers="own" if scope.own_orders else "branches" if isinstance(places, list) else "branch" if places else "shop",
        job_conds=list(job_conds), own=bool(scope.own_orders), sales=sales,
        profit=sales and may["can_see_profit"] and may["can_view_purchase_price"],
        owed=money and may["can_view_invoices"] and may["can_view_item_prices"],      # quick_filters.may_see_owed
        prices=may["can_view_item_prices"], balances=money and may["can_view_balance"],
        hours=hours, payroll_ids=payroll_ids,
        team=may["can_view_reports"] and (allowed is None or "technicians" in allowed),
        drafts=may["can_approve_agent_sends"], draft_conds=draft_conds(scope, current.org_id), owner=await is_shop_owner(db, current), reports=allowed, at=at,
        all_branches=scope.locations is None, invoice_conds=invoice_conds(scope, current.org_id),
        statuses=await quality.status_groups(db, current.org_id)), scope


def checked_at() -> str:
    return utc_iso(now_utc())


class Blocks:
    """Works out the blocks of a page one by one. `once` keeps what several of them share."""

    def __init__(self, db):
        self.db, self.out, self.shared = db, {}, {}

    async def add(self, name: str, work, into: Optional[dict] = None) -> None:
        out = self.out if into is None else into
        try:
            out[name] = await work()
        except Exception:  # noqa: BLE001 — one figure never takes the page with it
            log.exception("home: %s could not be worked out", name)
            await self.db.rollback()
            out[name] = dict(ERROR)

    async def once(self, name: str, work):
        if name not in self.shared:
            self.shared[name] = await work()
        return self.shared[name]


def failed(value) -> bool:
    """Something in this answer is {"error": true}: it isn't kept in the cache."""
    if isinstance(value, dict):
        return value == ERROR or any(failed(v) for v in value.values())
    return False


# ── what customers owe ─────────────────────────────────────────────────────────
AGES = ("not_due", "1_7", "8_14", "15_30", "30_plus")


async def owed_now(db, r: Reader) -> dict:
    """To collect (services/revenue.receivables) split by how late it is. What a job still owes goes
    on its unpaid invoices, the longest due first and never more than is left on them; the rest of it
    is on no invoice yet. So the ages and `not_invoiced` always add up to To collect."""
    from backend.services.order_money import balances_due
    org = r.org_id
    dropped = r.dropped
    due = balances_due(org)
    jobs = {i: float(v) for i, v in (await db.execute(
        select(due.c.order_id, due.c.owed).join(Order, Order.id == due.c.order_id).where(
            Order.org_id == org, Order.is_estimate == False, Order.archived == False,  # noqa: E712
            Order.status.notin_(sorted(dropped) or [""]), due.c.owed > 0, *r.here))).all()}
    no_job = q2(0 if r.places else await revenue.owed_without_job(db, org))
    total = q2(sum(jobs.values()) + no_job)

    unpaid = [*revenue.unpaid_invoice_conds(org, dropped), *revenue.invoice_at(r.places), *r.invoice_conds]
    branch = aliased(Order)
    rows = (await db.execute(select(
        Invoice.id, Invoice.order_id, branch.location_id, Invoice.due_at, revenue.invoice_owed())
        .outerjoin(branch, branch.id == Invoice.order_id).where(*unpaid))).all()
    linked = defaultdict(set)
    if rows:
        link = aliased(InvoiceOrder)      # its own name: the conditions read InvoiceOrder themselves
        for inv, oid in (await db.execute(select(link.invoice_id, link.order_id).join(
                Invoice, Invoice.id == link.invoice_id).where(*unpaid))).all():
            linked[inv].add(oid)
    ages = {k: {"key": k, "amount": 0.0, "invoices": 0} for k in AGES}
    left = dict(jobs)

    for late, inv, oid, owed in sorted(((revenue.days_over(r.at, x[2], x[3]), x[0], x[1], x[4]) for x in rows),
                                       key=lambda x: (-x[0], x[1])):
        age = ages["not_due" if late <= 0 else "1_7" if late <= 7 else "8_14" if late <= 14
                   else "15_30" if late <= 30 else "30_plus"]
        age["invoices"] += 1
        bills = linked[inv] | ({oid} if oid else set())
        room = float(owed or 0)
        if not bills:
            age["amount"] += room
        for job in sorted(bills):
            take = min(room, left.get(job, 0.0))
            age["amount"] += take
            room -= take
            left[job] = left.get(job, 0.0) - take
    for a in ages.values():
        a["amount"] = q2(a["amount"])
    rest = q2(total - sum(a["amount"] for a in ages.values()))
    late = [ages[k] for k in AGES[1:]]
    return {"total": total, "overdue": q2(sum(a["amount"] for a in late)), "invoices": len(rows),
            "overdue_invoices": sum(a["invoices"] for a in late), "buckets": list(ages.values()),
            "not_invoiced": {"amount": rest, "jobs": sum(1 for v in left.values() if v >= quick_filters.A_CENT)},
            # the jobs that owe it; that page's own "To collect" holds the invoices without a job too
            "to": "/orders?quick=owed", "jobs": sum(1 for v in jobs.values() if v >= quick_filters.A_CENT),
            "without_job": no_job}


# ── estimates ──────────────────────────────────────────────────────────────────
async def estimates(db, r: Reader, windows: list) -> dict:
    """What became of the estimates made in the period: approved (by the customer, or made into a job by
    staff), declined, or still waiting. One nobody sent and nobody answered counts nowhere."""
    groups = dict((await db.execute(select(OrderStatus.key, OrderStatus.status_group).where(
        OrderStatus.org_id == r.org_id, OrderStatus.record_type == "estimate"))).all())
    converted = select(OrderStatusLog.id).where(      # written by orders._convert_estimate
        OrderStatusLog.order_id == Order.id, OrderStatusLog.from_status.is_(None),
        OrderStatusLog.note.like("Converted from estimate %")).exists()
    was = Order.estimate_approved_at.isnot(None) | Order.estimate_shared_revision.isnot(None) | converted
    sign = (select(func.max(DocumentSignature.decision)).where(
        DocumentSignature.order_id == Order.id, DocumentSignature.doc_type == "estimate",
        DocumentSignature.revision == func.coalesce(Order.estimate_revision, 1)).correlate(Order).scalar_subquery())
    lo, hi = min(w[0] for w in windows), max(w[1] for w in windows)
    n = [dict.fromkeys(("approved", "waiting", "declined"), 0) for _ in windows]
    for made, is_estimate, status, closed, approved, job, answer, sent in (await db.execute(select(
            Order.created_at, Order.is_estimate, Order.status, Order.closed_at, Order.estimate_approved_at,
            Order.converted_order_id, sign, case((quick_filters.quote_sent(), 1), else_=0)).where(
            Order.org_id == r.org_id, Order.archived == False, Order.created_at >= lo,  # noqa: E712
            Order.created_at <= hi, (Order.is_estimate == True) | was, *r.here))).all():  # noqa: E712
        group = groups.get(status) if is_estimate else None
        if not is_estimate or approved or job or answer == "accept" or group == "closed":
            what = "approved"
        elif answer == "decline" or (sent and group == "dropped"):
            what = "declined"
        elif sent and closed is None and group != "dropped":
            what = "waiting"
        else:
            continue
        for i, (df, dt) in enumerate(windows):
            n[i][what] += df <= made <= dt
    (now, before) = ({**x, "counted": sum(x.values())} for x in n)
    return {**now, "approved_pct": quality.pct(now["approved"], now["counted"]),
            "previous_pct": quality.pct(before["approved"], before["counted"])}


# ── the sentence ───────────────────────────────────────────────────────────────
MIN_EVENTS = 5             # fewer jobs than this over both periods say nothing about a trend
SAME_PCT = 2               # a smaller change than this is "about the same"
MOST = (0.5, 1.5)          # a driver explains at least half of the change, and isn't mostly undone by others
LABELS = {"labour": "Labour", "parts": "Parts", "counter": "Counter sales"}


def compare(measure: str, now: float, before: float, events: int, services: dict, types: dict) -> dict:
    """What moved and why. `services` and `types`: {name: (now, before)}; the one that explains most of
    the change is named, a service before a type, and nobody when none does."""
    out = {"measure": measure, "direction": None, "change_pct": None, "change": q2(now - before),
           "previous_exists": before > 0, "driver": None}
    if events < MIN_EVENTS:
        return out
    out["change_pct"] = round((now - before) / before * 100) if before > 0 else None
    change = now - before
    if not change or (before > 0 and abs(change) / before * 100 < SAME_PCT):
        return {**out, "direction": "same"}
    out["direction"] = "up" if change > 0 else "down"
    if before > 0:
        for kind, rows in (("service", services), ("type", types)):
            name, moved = max(((k, a - b) for k, (a, b) in rows.items()), key=lambda x: x[1] / change, default=(None, 0))
            if name and MOST[0] <= moved / change <= MOST[1]:
                out["driver"] = {"kind": kind, "name": LABELS.get(name, name) if kind == "type" else name,
                                 **({"key": name} if name in LABELS and kind == "type" else {})}
                break
    return out


async def next_step(db, r: Reader, jobs: dict, owed: Optional[dict], direction: Optional[str]) -> Optional[dict]:
    """One thing to do now. Less work than before: win some back (quotes, then jobs to hand over).
    Otherwise what is late comes first."""
    quotes, amount = (await db.execute(select(func.count(Order.id), func.coalesce(func.sum(Order.total), 0)).where(
        Order.org_id == r.org_id, *quick_filters.quote_waiting(r.org_id, now_utc()), *r.here))).one()
    found = {"quotes": (quotes, "/orders?quick=quotes"), "late": (jobs["overdue"], "/orders?quick=late"),
             "ready": (jobs["ready"], "/orders?group=ready"),
             "part_waiting": (jobs["waiting"], "/orders?group=pending"),
             "overdue": ((owed or {}).get("overdue_invoices", 0), "/invoices?status=overdue")}
    order = (("quotes", "ready", "late", "overdue", "part_waiting") if direction == "down"
             else ("late", "overdue", "quotes", "ready", "part_waiting"))
    kind = next((k for k in order if found[k][0]), None)
    if kind is None:
        return None
    count, to = found[kind]
    out = {"kind": kind, "count": int(count), "to": to}
    if r.sales and r.prices and kind == "quotes":
        out["amount"] = q2(float(amount or 0))
    if kind == "overdue":
        out["amount"] = owed["overdue"]
    if count == 1 and kind != "overdue":
        conds = {"quotes": lambda: quick_filters.quote_waiting(r.org_id, now_utc()),
                 "late": lambda: [quick_filters.open_job(r.org_id), quick_filters.is_late(r.at)],
                 "ready": lambda: quick_filters.in_groups(r.org_id, ["ready"]),
                 "part_waiting": lambda: quick_filters.in_groups(r.org_id, ["pending"])}[kind]()
        one = (await db.execute(select(Order.id, Order.order_number).where(
            Order.org_id == r.org_id, Order.archived == False, *conds, *r.here).limit(1))).first()  # noqa: E712
        if one:
            out.update(order_id=one.id, label=one.order_number)
    return out


# ── the tabs ───────────────────────────────────────────────────────────────────
async def _finished(db, r: Reader, windows: list):
    return await quality.finished_jobs(db, r.org_id, windows, r.here, r.at, groups=r.statuses)


async def overview(db, r: Reader, p: trend.Period) -> dict:
    b, windows = Blocks(db), [p.now, p.before]
    want_target = r.sales and r.whole_shop

    async def work(): return (await open_work(db, r.org_id, r.places, r.job_conds, r.at))[2]

    async def jobs_finished():
        done = await b.once("finished", finished)
        return {"value": len(done.within(p.now)), "previous": len(done.within(p.before)), "to": finished_link(p)}
    async def finished(): return await _finished(db, r, windows)
    async def owed(): return await owed_now(db, r)
    async def target_amount(): return await trend.get_target(db, r.org_id)

    async def mix():
        month = trend.make_period("month", p.tz).now
        more = want_target and month != p.now and await b.once("target", target_amount)
        return await sales_mix(db, r.org_id, windows, r.places, extra=[month] if more else [],
                               dropped=r.dropped)

    async def sentence():
        if r.sales:
            now, before, *_ = await b.once("mix", mix)
            pair = {k: ((now["items"]["labour"].get(k) or {}).get("amount", 0.0),
                        (before["items"]["labour"].get(k) or {}).get("amount", 0.0))
                    for k in {*now["items"]["labour"], *before["items"]["labour"]}}
            a, c = now["net"]["revenue"], before["net"]["revenue"]
            events = now["net"]["jobs_count"] + before["net"]["jobs_count"] + (
                MIN_EVENTS if now["types"]["counter"] and before["types"]["counter"] else 0)
            out = compare("sales", a, c, events, pair,
                          {k: (now["types"][k], before["types"][k]) for k in LABELS})
        else:
            jobs = await b.once("finished", finished)
            a, c = (jobs.within(w) for w in windows)
            kinds = {o.type_id for o in [*a, *c]} - {None}
            names = dict((await db.execute(select(WorkOrderType.id, WorkOrderType.name).where(
                WorkOrderType.org_id == r.org_id, WorkOrderType.id.in_(sorted(kinds))))).all()) if kinds else {}
            by = {n: (sum(o.type_id == i for o in a), sum(o.type_id == i for o in c)) for i, n in names.items()}
            out = compare("jobs", len(a), len(c), len(a) + len(c), {}, by)
            out["change"] = int(out["change"])
        out["next"] = await next_step(db, r, await b.once("work", work),
                                      await b.once("owed", owed) if r.owed else None, out["direction"])
        return out if out["direction"] or out["next"] else None

    async def jobs():
        w = await b.once("work", work)
        return {"open": w["open"], "waiting_to_start": w["new"], "in_progress": w["in_progress"], "ready": w["ready"],
                "urgent": w["urgent"], "late": w["overdue"], "waiting_label": w["waiting_label"],
                "stages": [{"group": g, "count": w["waiting" if g == "pending" else g], "to": f"/orders?group={g}"}
                           for g in quick_filters.OPEN_GROUPS]}

    async def to_collect():
        o = await b.once("owed", owed)
        return {"amount": o["total"], "invoices": o["invoices"], "overdue_amount": o["overdue"],
                "overdue_invoices": o["overdue_invoices"],
                **{k: o[k] for k in ("to", "jobs", "without_job", "not_invoiced")}}

    async def accounts():
        cash, bank, apart, _ = await account_balances(db, r.org_id)
        return {"total": q2(cash + bank), "cash": q2(cash), "bank": q2(bank), "unconverted": apart}

    async def target():
        amount = await b.once("target", target_amount)
        if not amount:
            return None
        got = (await b.once("mix", mix))
        reached = got[2 if len(got) > 2 else 0]["net"]["revenue"]
        return {"pct": quality.pct(reached, amount), "reached": reached, "target": amount,
                "to_go": q2(max(0.0, amount - reached))}

    async def on_time(): return quality.on_time(await b.once("finished", finished), windows)

    async def first_time():
        done = await b.once("finished", finished)
        return quality.first_time(done, await quality.comebacks(db, r.org_id, done), windows, now_utc())

    async def hours_billed():
        ids = r.payroll_ids if r.hours else {r.me}
        return quality.hours_billed(await quality.hours(db, r.org_id, windows, r.places, ids))

    async def approved():
        e = await estimates(db, r, windows)
        return {"value": e["approved_pct"], "previous": e["previous_pct"], "approved": e["approved"],
                "counted": e["counted"]}

    async def flags():
        from backend.services import sense
        if not await sense.is_on(db, r.org_id, "watchdog"):
            return 0
        return len((await sense.watchdog(db, r.org_id, with_scorecard=False))["flags"])

    async def drafts():
        return int((await db.execute(select(func.count(NotificationLog.id)).where(
            NotificationLog.org_id == r.org_id, NotificationLog.status == "draft",
            NotificationLog.trigger_event.like("agent.%"), *r.draft_conds))).scalar() or 0)

    await b.add("sentence", sentence)
    b.out["measures"] = [*(["sales"] if r.sales else []), *(["profit"] if r.profit else []), "jobs_finished"]
    b.out["tabs"] = r.tabs()
    await b.add("jobs", jobs)
    await b.add("jobs_finished", jobs_finished)
    if r.owed:
        await b.add("to_collect", to_collect)
    if r.balances:
        await b.add("accounts", accounts)
    rings: dict = {}
    if want_target:
        await b.add("target", target, rings)
    await b.add("on_time", on_time, rings)
    if r.hours or r.own:
        await b.add("hours_billed", hours_billed, rings)
    await b.add("estimates", approved, rings)
    await b.add("first_time", first_time, rings)
    b.out["performance"] = rings
    if r.owner:
        await b.add("watchdog_count", flags)
    if r.drafts:
        await b.add("drafts_count", drafts)
    if r.own:
        await b.add("my_jobs", lambda: my_jobs(db, r))
    return b.out


MY_JOBS = 12


async def my_jobs(db, r: Reader) -> list:
    """Their open jobs: late first, then urgent, then by due time."""
    late = quick_filters.is_late(r.at)
    rows = (await db.execute(select(Order, late.label("late")).options(
        selectinload(Order.client), selectinload(Order.device)).where(
        Order.org_id == r.org_id, Order.archived == False, quick_filters.open_job(r.org_id), *r.here)  # noqa: E712
        .order_by(case((late, 0), else_=1), Order.priority.desc(), Order.due_at.is_(None), Order.due_at,
                  Order.created_at).limit(MY_JOBS))).all()
    out = []
    for o, is_late in rows:
        group, name = r.statuses.get(o.status, ("new", o.status))
        item = " ".join(x for x in (getattr(o.device, "brand", None), getattr(o.device, "model", None)) if x)
        out.append({"id": o.id, "number": o.order_number, "item": item or None, "work": o.complaint,
                    "customer": o.client.name if o.client else None, "stage": group, "stage_label": name,
                    "due_at": o.due_at.isoformat() if o.due_at else None, "late": bool(is_late),
                    "urgent": (o.priority or 0) >= 1})
    return out


def finished_link(p: trend.Period, who: Optional[str] = None) -> str:
    """The jobs a "finished" count on Home is made of: closed on these days, dropped ones left out."""
    return f"/orders?closed_from={p.start}&closed_to={p.end}" + (f"&assignee={who}" if who else "")


def profit_link(p: trend.Period) -> str:
    """Finance › Profit & loss for these days: net sales less parts, wages and running costs, the same
    sum as Home's profit. (Total profit is before wages and running costs.)"""
    return f"/finance?tab=pnl&from={p.start}&to={p.end}"


async def shop_costs(db, r: Reader, p: trend.Period) -> dict:
    """With one branch picked: the period's spending that belongs to no branch, which no branch's profit
    holds. For people who may see the whole shop's."""
    if r.whole_shop or not r.all_branches:
        return {}
    running, fees, _ = await revenue.spending(db, r.org_id, *p.now, p.tz, revenue.NO_BRANCH)
    return {"shop_costs_left_out": q2(running + fees)}


def _report(r: Reader, key: str, p: trend.Period) -> dict:
    """{"to"} of the report a figure opens, when it is on this person's list."""
    if r.reports is not None and key not in r.reports:
        return {}
    return {"to": f"/reports?report={key}&from={p.start}&to={p.end}&basis=earned"}


async def business(db, r: Reader, p: trend.Period, extras: set) -> dict:
    b, windows = Blocks(db), [p.now, p.before]

    async def sales():
        """The period's sales by type, then net sales for each step of the profit line, in one pass."""
        return await sales_mix(db, r.org_id, [p.now], r.places, dropped=r.dropped,
                               extra=trend.line_windows(p) if r.profit else [])

    async def mix(): return (await b.once("sales", sales))[0]

    async def profit():
        nets = [x["net"] for x in (await b.once("sales", sales))[1:]]
        s = await trend.series(db, r.org_id, "profit", p, r.places, r.job_conds, dropped=r.dropped, nets=nets)
        return {"value": s["total"], "previous": s["previous_to_date"], "unit": s["unit"], "points": s["points"],
                "previous_points": s["previous_points"], "unconverted": s["unconverted"],
                "to": profit_link(p), **await shop_costs(db, r, p)}

    async def labour_cost(ids) -> float:
        """Clocked time on these jobs at each person's rate (services/profit)."""
        total = 0.0
        for part in revenue.chunks(sorted(ids)):
            total += float((await db.execute(select(func.sum(
                func.coalesce(TimeEntry.duration_sec, 0) / 3600.0 * func.coalesce(TimeEntry.cost_rate, 0))).where(
                TimeEntry.order_id.in_(part), TimeEntry.ended_at.isnot(None),
                TimeEntry.state.in_(("stopped", "approved"))))).scalar() or 0)
        return total

    async def types():
        m = await mix()
        total = m["net"]["revenue"]
        cost = {k: float(v) for k, v in m["cost"].items()}
        if r.hours and r.payroll_ids is None and r.profit:
            clocked = await labour_cost(m["jobs"])
            if clocked:      # with no time clocked nobody knows what the labour cost
                cost["labour"] = clocked + sum(x["cost"] for x in m["items"]["labour"].values())
        rows = []
        for key in ("labour", "parts", "counter", "other"):
            amount = m["types"][key]
            if key == "other" and not amount:
                continue
            row = {"key": key, "amount": amount, "share_pct": quality.pct(amount, total) if total > 0 else None}
            if key == "other":
                row["label"] = "Fees, plans and invoices without a job"
            elif r.profit and (key != "labour" or r.hours):
                row["margin_pct"] = quality.pct(amount - cost[key], amount) if key in cost and amount > 0 else None
            report = {"labour": "provided_services", "parts": "sold_products"}.get(key)
            rows.append({**row, **(_report(r, report, p) if report else {})})
        return {"total": total, "rows": rows}

    async def services():
        rows = (await mix())["items"]["labour"]
        top = sorted(rows.items(), key=lambda x: (-x[1]["amount"], x[0]))[:5]
        return [{"name": n, "amount": q2(x["amount"]), "jobs": len(x["jobs"])} for n, x in top]

    async def weeks():
        return {"weeks": await trend.weeks(db, r.org_id, r.places, r.job_conds, p.tz)}

    if r.profit:
        await b.add("profit", profit)
    await b.add("sales_types", types)
    if r.owed:
        await b.add("owed", lambda: owed_now(db, r))
    await b.add("estimates", lambda: estimates(db, r, windows))
    if "top_services" in extras:
        await b.add("top_services", services)
    if "jobs" in extras:
        await b.add("jobs", weeks)
    return b.out


def _turnaround(jobs: list) -> Optional[float]:
    """Hours from taken in to closed, on average."""
    took = [(o.closed_at - o.created_at).total_seconds() / 3600 for o in jobs]
    return round(sum(took) / len(took), 1) if took else None


async def team(db, r: Reader, p: trend.Period, extras: set = frozenset()) -> dict:
    b, windows = Blocks(db), [p.now, p.before]

    async def finished(): return await _finished(db, r, windows)

    async def people():
        load = {w["employee_id"]: w for w in (await open_work(db, r.org_id, r.places, r.job_conds, r.at))[3]}
        earned = (await by_technician(db, r.org_id, [p.now], r.places, r.job_conds, dropped=r.dropped))[0]
        done = await b.once("finished", finished)
        back = await quality.comebacks(db, r.org_id, done)
        returned, closed = defaultdict(int), defaultdict(list)
        for o in done.within(p.now):
            closed[o.assigned_to_id].append(o)
            if o.id in back.when:
                returned[back.who(o)] += 1
        ids = r.payroll_ids if r.hours else {r.me}
        clocked = (await quality.hours(db, r.org_id, [p.now], r.places, ids))[0]
        who = {*load, *earned, *closed, *returned, *clocked} - {None}
        if r.own:
            who &= {r.me}
        names = dict((await db.execute(select(Employee.id, Employee.name).where(
            Employee.org_id == r.org_id, Employee.id.in_(sorted(who))))).all()) if who else {}
        rows = []
        for i in who:
            w = load.get(i, {"open": 0, "overdue": 0})
            row = {"id": i, "name": names.get(i, "—"), "open": w["open"], "late": w["overdue"], "finished": len(closed[i]),
                   "turnaround_hours": _turnaround(closed[i]), "came_back": returned.get(i, 0),
                   "to": f"/orders?assignee={i}&quick=open", "finished_to": finished_link(p, i)}
            if ids is None or i in ids:
                billed, all_ = clocked.get(i, (0, 0))
                row.update(billed_hours=round(billed / 3600, 2), clocked_hours=round(all_ / 3600, 2))
            if r.sales:
                row["sales"] = q2(earned[i]["revenue"] if i in earned else 0)
            rows.append(row)
        rows.sort(key=lambda x: (-x["finished"], -x["open"], x["name"]))
        nobody = load.get(None, {"open": 0, "overdue": 0})
        rest = {"open": nobody["open"], "late": nobody["overdue"], "finished": len(closed[None]),
                **({"sales": q2(earned[None]["revenue"] if None in earned else 0)} if r.sales else {}),
                "to": "/orders?assignee=__none&quick=open", "finished_to": finished_link(p, "__none")}
        return rows, rest

    def most(rows: list, key: str, least: int) -> Optional[dict]:
        """The one person with the most; nobody when two share it."""
        top = sorted(rows, key=lambda x: -x[key])[:2]
        if not top or top[0][key] < least or (len(top) > 1 and top[1][key] == top[0][key]):
            return None
        return {"id": top[0]["id"], "name": top[0]["name"], "count": top[0][key]}

    async def sentence():
        rows, _ = await b.once("people", people)
        return {"most_finished": most(rows, "finished", 1), "came_back": most(rows, "came_back", 2)}

    async def table(): return (await b.once("people", people))[0]
    async def unassigned(): return (await b.once("people", people))[1]

    async def repair_time():
        return await quality.repair_time(db, r.org_id, windows, r.here, p.tz, r.dropped)

    async def held_up(): return quality.held_up(await b.once("finished", finished), p.now)

    async def hours_weeks():
        parts = trend.last_weeks(p.tz)
        got = await quality.hours(db, r.org_id, [(a, z) for _, a, z in parts], r.places, r.payroll_ids)
        return [{"from": label["date"], "billed": round(sum(x[0] for x in w.values()) / 3600, 2),
                 "clocked": round(sum(x[1] for x in w.values()) / 3600, 2)} for (label, _, _), w in zip(parts, got)]

    await b.add("sentence", sentence)
    await b.add("people", table)
    await b.add("unassigned", unassigned)
    await b.add("repair_time", repair_time)
    await b.add("held_up", held_up)
    if "hours_weeks" in extras and r.hours:
        await b.add("hours_weeks", hours_weeks)
    if report := _report(r, "technicians", p):
        b.out["report_to"] = report["to"]
    return b.out


async def mine(db, org_id: str, me: str, p: trend.Period, at) -> dict:
    """One person's own work in every branch: the jobs assigned to them, and their own hours. What is
    finished is their row on the Team tab."""
    b, windows = Blocks(db), [p.now, p.before]

    async def jobs():
        # a reopened job can be somebody else's by now and still have come back to them
        groups = await quality.status_groups(db, org_id)
        return await quality.finished_jobs(db, org_id, [*windows, p.before_full], [
            (Order.assigned_to_id == me) | Order.id.in_(quality.ever_reopened(org_id, groups))], at, groups=groups)

    async def closed(window) -> list:
        return [o for o in (await b.once("jobs", jobs)).within(window) if o.assigned_to_id == me]

    async def finished():
        return {"value": len(await closed(p.now)), "previous": len(await closed(p.before)), "to": finished_link(p, me)}

    async def turnaround():
        return {"value": _turnaround(await closed(p.now)), "previous": _turnaround(await closed(p.before))}

    def line(parts, window):
        async def work():
            days = [o.closed_at for o in await closed(window)]
            return [{**label, "value": sum(a <= d <= z for d in days)} for label, a, z in parts]
        return work

    async def first():
        done = await b.once("jobs", jobs)
        return quality.first_time(done, await quality.comebacks(db, org_id, done), windows, now_utc(), me)

    async def first_time(): return await b.once("first", first)

    async def came_back():
        f = await b.once("first", first)
        return {"value": f["came_back"], "previous": f["previous_came_back"]}

    async def on_time(): return quality.on_time(await b.once("jobs", jobs), windows, me)
    async def hours(): return quality.hours_billed(await quality.hours(db, org_id, windows, None, {me}))

    b.out["unit"], now, before = trend.buckets(p)
    await b.add("finished", finished)
    await b.add("points", line(now, p.now))
    await b.add("previous_points", line(before, p.before_full))
    await b.add("turnaround_hours", turnaround)
    await b.add("on_time", on_time)
    await b.add("hours_billed", hours)
    await b.add("came_back", came_back)
    await b.add("first_time", first_time)
    return b.out
