import asyncio
import re
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import case, select, func
from sqlalchemy.orm import defer, selectinload
from backend.db.database import get_db
from backend.models import Order, Client, Invoice, Part, StockLevel, Task, Employee
from backend.services.auth import get_current_employee, require_perm
from backend.services.role_limits import report_allowed
from backend.services.dates import (
    day_start_utc, now_utc, range_edge, report_edge, shop_today, shop_tzname, today_in, utc_iso, utc_to_wall,
)
# The money figures and low stock are defined once, in services/revenue (read its docstring).
from backend.services import revenue as money_rules, stock_rows
from backend.services.currency import home_rates, to_home
from backend.services.home import NO_LOCATIONS, at_places, last_moment, low_stock_for, places_for
from backend.services.revenue import low_stock_query, line_net
from backend.services.sales_mix import item_rows
from backend.services.task_visibility import assigned_sql, visibility_conds

# Product photos (parts.image_data, up to 400 KB each) are never needed to print a report row
# (PERF-03): every report that reads Part rows defers the column.
_NO_PHOTO = defer(Part.image_data)

router = APIRouter(prefix="/api/reports", tags=["reports"])

# Short per-org cache for the dashboard tiles: every reports visit (and every tab) used to
# re-run all of these aggregates. Shop-wide numbers, the same for everyone allowed to see
# them, so a few seconds of staleness is harmless. Recording money drops the shop's entries
# (bust_dash, QA low #5), so Home and Reports show a payment at once instead of up to
# _DASH_TTL_S later.
# With REDIS_URL set the entry lives in Redis (`dash:{org_id}`), shared by every worker;
# without Redis, or while it is unreachable, the bounded in-process dict below is used and
# the request never fails because of the cache.
_DASH_TTL_S = 30
_dash_cache: dict = {}   # org_id -> (expires_at, payload)


def _dash_org(key) -> Optional[str]:
    """The shop an in-process entry belongs to: the org id, or the 2nd item of a tuple key."""
    return key if isinstance(key, str) else (key[1] if isinstance(key, tuple) and len(key) > 1 else None)


async def _dash_gen_key(r, oid: str, redis_key: str) -> str:
    """The Redis key under the shop's current generation: bust_dash bumps `dashgen:{oid}`, so
    every older entry of the shop is never read again (and expires on its own)."""
    gen = await r.get(f"dashgen:{oid}")
    if isinstance(gen, bytes):
        gen = gen.decode()
    return f"{redis_key}:g{gen}" if gen else redis_key


async def bust_dash(oid: str) -> None:
    """Drop a shop's cached dashboard figures (Reports tiles, Home): called when money is
    recorded. Never fails the caller."""
    for k in [k for k in list(_dash_cache) if _dash_org(k) == oid]:
        _dash_cache.pop(k, None)
    from backend.services import ratelimit
    r = await ratelimit.get_aredis()
    if r is not None:
        try:
            await r.incr(f"dashgen:{oid}")
        except Exception:   # noqa: BLE001 — Redis down: its entries lapse within _DASH_TTL_S
            ratelimit.aredis_failed()


def bust_dash_after_commit(db, oid: str) -> None:
    """Clear the shop's figures again once this session commits: a dashboard read between the
    money being posted and the commit would otherwise store the old figures for the whole TTL."""
    from sqlalchemy import event
    s = db.sync_session
    pending = s.info.setdefault("dash_bust", set())
    if not pending:
        def _after_commit(sess):
            oids = sess.info.pop("dash_bust", set())
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            for o in oids:
                for k in [k for k in list(_dash_cache) if _dash_org(k) == o]:
                    _dash_cache.pop(k, None)
                if loop is not None:
                    loop.create_task(bust_dash(o))      # Redis: bump the shop's generation
        event.listen(s, "after_commit", _after_commit, once=True)
    pending.add(oid)


async def _dash_get(oid: str, *, key=None, redis_key=None):
    import json
    import time

    from backend.services import ratelimit
    r = await ratelimit.get_aredis()
    if r is not None:
        try:
            raw = await r.get(await _dash_gen_key(r, oid, redis_key or f"dash:{oid}"))
            return json.loads(raw) if raw else None
        except Exception:   # noqa: BLE001 — Redis down or bad entry: fall back in-process
            ratelimit.aredis_failed()
    hit = _dash_cache.get(key or oid)
    return hit[1] if hit and hit[0] > time.monotonic() else None


async def _dash_put(oid: str, out: dict, *, key=None, redis_key=None, ttl: int = _DASH_TTL_S) -> None:
    import time

    from backend.services import ratelimit
    from backend.services.money import json_dumps
    r = await ratelimit.get_aredis()
    if r is not None:
        try:
            await r.set(await _dash_gen_key(r, oid, redis_key or f"dash:{oid}"), json_dumps(out), ex=ttl)
            return
        except Exception:   # noqa: BLE001 — fall back in-process
            ratelimit.aredis_failed()
    if len(_dash_cache) > 5000:
        _dash_cache.clear()
    _dash_cache[key or oid] = (time.monotonic() + ttl, out)


# ── SEC-04: what part of the shop a caller's numbers may cover ─────────────────────────────────
# A role limited to some locations (location_scope="selected") or some warehouses (warehouse_scope)
# sees only those places' figures on every dashboard and report. "Selected" with no location
# ticked means no location at all, never "all of them" (the role editor refuses to save one).


async def _caller_role(db, current):
    """The caller's role when it can limit them (None for the owner or a person with no role)."""
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    if not current.role_id or await is_shop_owner(db, current):
        return None
    return (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()


async def _allowed_for(db, current) -> Optional[set]:
    """The locations the caller's figures may cover: None = every location, else the set (an
    empty set = none)."""
    return _allowed_location_ids(await _caller_role(db, current))


def _require_some(allow: Optional[set]) -> None:
    from fastapi import HTTPException
    if allow is not None and not allow:
        raise HTTPException(403, NO_LOCATIONS)


def _in_allowed(col, allow: Optional[set]) -> list:
    """[col IN allow] for a limited caller, [] for everyone else."""
    return [] if allow is None else [col.in_(sorted(allow) or [""])]


def _stock_conds(model, location_ids: Optional[set] = None, reach=None) -> list:
    """Conditions keeping stock rows / movements / batches (`model`) to the given locations and to
    the warehouses the caller reaches (services/warehouses.reach)."""
    from backend.services import warehouses
    conds = _in_allowed(model.location_id, location_ids)
    c = warehouses.reach_clause(reach, model)
    if c is not None:
        conds.append(c)
    return conds


def _low_stock(oid: str, conds: list):
    """services/revenue.low_stock_query counted over the caller's stock rows only (`conds`)."""
    return low_stock_query(oid, conds)


@router.get("/dashboard", dependencies=[Depends(report_allowed("summary"))])
async def dashboard(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_reports")),
):
    from backend.services import scoping, warehouses
    allow = await _allowed_for(db, current)
    _require_some(allow)
    reach = await warehouses.reach(db, current)
    # B-06: a role that sees only its own jobs/contacts counts only its own work orders and
    # customers, and the shop-money tiles are not its to see (computed per person, never shared).
    scope = await scoping.scope_for(db, current)
    own = scope if _scope_limited(scope) else None
    if allow is None and reach is None and own is None:
        out = await _dash_get(current.org_id)
        if out is None:
            out = await _dashboard(db, current.org_id)
            await _dash_put(current.org_id, out)
    else:
        # SEC-04 / B-06: a limited caller's tiles cover their own places and own jobs (cached per person)
        key, rkey = ("dash", current.org_id, current.id), f"dash:{current.org_id}:{current.id}"
        out = await _dash_get(current.org_id, key=key, redis_key=rkey)
        if out is None:
            out = await _dashboard(db, current.org_id, allow=allow, reach=reach, scope=own)
            await _dash_put(current.org_id, out, key=key, redis_key=rkey)
    # tk02: the cached tile counts the whole shop's tasks; someone who only sees their own tasks
    # gets their own count (computed per request, never cached).
    vis = await visibility_conds(db, current)
    if vis:
        mine = (await db.execute(select(func.count()).select_from(Task).where(
            Task.org_id == current.org_id, Task.status.notin_(("done", "cancelled")),
            Task.archived_at.is_(None), *vis))).scalar() or 0
        out = {**out, "stats": {**out["stats"], "pending_tasks": mine}}
    return out


async def _dashboard(db, oid: str, *, allow: Optional[set] = None, reach=None, scope=None) -> dict:
    """The Reports tiles for the whole shop, or (allow / reach) for the caller's places only.
    B-06: `scope` limited to its own jobs/contacts counts only those (and the shop-money tiles,
    which aren't per-person, are left at zero)."""
    from backend.services import scoping
    own = scoping.order_conds(scope) if scope is not None else []
    in_scope = [Order.org_id == oid, *_in_allowed(Order.location_id, allow), *own]

    total_orders = (await db.execute(
        select(func.count()).select_from(Order).where(*in_scope)
    )).scalar() or 0

    open_orders = (await db.execute(
        select(func.count()).select_from(Order)
        .where(*in_scope, Order.closed_at == None)  # noqa: E711
    )).scalar() or 0

    client_conds = scoping.client_conds(scope) if scope is not None else []
    total_clients = (await db.execute(
        select(func.count()).select_from(Client).where(Client.org_id == oid, *client_conds)
    )).scalar() or 0

    # net sales to date and what customers still owe (services/revenue), per allowed branch.
    # B-06: shop money can't be attributed to one person, so a scoped role's tiles stay at zero.
    if scope is not None:
        revenue = outstanding = 0.0
    elif allow is None:
        revenue = (await money_rules.net_sales(db, oid))["revenue"]
        outstanding = await money_rules.receivables(db, oid)
    else:
        dropped = await money_rules.dropped_keys(db, oid)
        revenue = outstanding = 0.0
        for loc in sorted(allow):
            revenue += (await money_rules.net_sales(db, oid, None, None, loc, dropped=dropped))["revenue"]
            outstanding += await money_rules.receivables(db, oid, loc, dropped=dropped)

    pending_tasks = (await db.execute(
        select(func.count()).select_from(Task)
        .where(Task.org_id == oid, Task.status.notin_(("done", "cancelled")), Task.archived_at.is_(None))
    )).scalar() or 0

    # Recent orders
    recent_result = await db.execute(
        select(Order).where(*in_scope)
        .order_by(Order.created_at.desc()).limit(10)
    )
    recent_orders = recent_result.scalars().all()

    # Orders by status
    status_result = await db.execute(
        select(Order.status, func.count())
        .where(*in_scope)
        .group_by(Order.status)
    )
    by_status = {row[0]: row[1] for row in status_result.all()}

    low_q = _low_stock(oid, _stock_conds(StockLevel, allow, reach))
    low_stock_count = (await db.execute(select(func.count()).select_from(low_q.subquery()))).scalar() or 0

    return {
        "stats": {
            "total_orders": total_orders,
            "open_orders": open_orders,
            "total_clients": total_clients,
            "revenue": q2(revenue),
            "outstanding": q2(outstanding),
            "pending_tasks": pending_tasks,
            "low_stock_parts": low_stock_count,
        },
        "orders_by_status": by_status,
        "recent_orders": [
            {
                "id": o.id,
                "order_number": o.order_number,
                "status": o.status,
                "priority": o.priority,
                "total": o.total,
                "created_at": o.created_at.isoformat(),
            }
            for o in recent_orders
        ],
    }

@router.get("/orders/by-status")
async def orders_by_status(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.services import scoping
    allow = await _allowed_for(db, current)
    _require_some(allow)
    # B-06: a role that sees only its own work orders (or not every status) counts only those,
    # exactly as its work-order list and the dashboard's by-status tile do.
    scope = await scoping.scope_for(db, current)
    result = await db.execute(
        select(Order.status, func.count())
        .where(Order.org_id == current.org_id, *_in_allowed(Order.location_id, allow),
               *scoping.order_conds(scope))
        .group_by(Order.status)
    )
    return {row[0]: row[1] for row in result.all()}

@router.get("/inventory/low-stock")
async def low_stock_report(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    # The same rule the dashboard and home feed count: active items with a minimum, at or under it,
    # over the stock the caller may see (SEC-04).
    from backend.services import warehouses
    allow = await _allowed_for(db, current)
    _require_some(allow)
    conds = _stock_conds(StockLevel, allow, await warehouses.reach(db, current))
    rows = (await db.execute(_low_stock(current.org_id, conds).order_by(Part.name))).all()
    low = [{"id": pid, "name": name, "qty": qty, "min_stock": min_stock}
           for pid, name, min_stock, qty in rows]
    return {"count": len(low), "items": low}


# ════════════════════════════════════════════════════
# Phase C — Reporting, Accounting & Excel
# 20+ reports across 7 tabs. Each report is a parameterised aggregation
# returning {columns, rows}. The same builder feeds the Excel export.
# Gross profit = Price - Discount - Cost ; Markup % = GrossProfit / Cost * 100
# Sold/Provided reports count only Ready + Closed status groups.
# ════════════════════════════════════════════════════
from datetime import timedelta
from fastapi import Query
from fastapi.responses import StreamingResponse
import io
from backend.models import (
    OrderLine, OrderStatus, Transaction, Account, CashFlowItem,
    StockMovement, Supplier, Payment, EventFeedItem,
)
from backend.services.money import q2
from backend.core.spreadsheet import safe_row


# One end of a report window: services/dates.range_edge, shared with the P&L, the accountant
# export and custom reports so they all read a date-only range as the shop's day (council M12: a
# Kiritimati shop asking for its own today got rows=[]).
_range_edge = range_edge


def _parse_range(date_from, date_to, tz: str | None = None):
    df = report_edge(date_from, tz, end=False) if date_from else now_utc() - timedelta(days=30)
    dt = report_edge(date_to, tz, end=True) if date_to else now_utc() + timedelta(days=1)
    return df, dt


# PERF-12: a report reads, builds and exports every row of its window in one request; the window
# is capped like total-profit's, so one run can't pull a shop's whole history into a worker.
MAX_REPORT_DAYS = 731


def _report_window(date_from, date_to, tz: str | None):
    """The window of a built-in report: date-only values are whole shop days, and a date-only
    "To" now runs to the very end of that day (RPT-06: it stopped a second early, so a row stamped
    in the last second of the day was in neither that day nor the next)."""
    from fastapi import HTTPException
    try:
        df, dt = _parse_range(date_from, date_to, tz)
    except ValueError:
        raise HTTPException(422, "Use dates like 2026-10-24")
    # the span is history read: an open "To" far in the future (…&date_to=2100-01-01) reads no
    # more than up to now, so it is measured to tomorrow; the window itself is left as asked
    if min(dt, now_utc() + timedelta(days=1)) - df > timedelta(days=MAX_REPORT_DAYS):
        raise HTTPException(422, "Pick a period of two years or less")
    return df, dt


def _local(ts, kw, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """A stored instant (naive UTC) printed on the shop's clock (RPT-05: report cells printed UTC
    as if it were local)."""
    if ts is None:
        return "—"
    return utc_to_wall(ts, kw.get("tz")).strftime(fmt)


async def _closed_ready_keys(db, org_id):
    """Status keys in the Ready or Closed groups — the only ones counted in
    Sold/Provided reports (Orderry rule)."""
    rows = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.status_group.in_(["ready", "closed"])))).scalars().all()
    return {s.key for s in rows}


# ── The report builders. Each returns (columns, rows). ──

def _order_scope_conds(kw) -> list:
    """B-06: the record-level scope (own jobs only / hidden statuses / branches) the work-order
    LIST uses, so an order-based report shows a scoped role only its own jobs instead of the whole
    shop's. `scope` is None (or full) for the owner and API keys, where it adds nothing."""
    from backend.services.scoping import order_conds
    scope = kw.get("scope")
    return order_conds(scope) if scope is not None else []


def _scope_limited(scope) -> bool:
    """B-06: a role that can see only its own work orders or its own contacts. The order-based
    reports and the dashboard are narrowed to that person's own jobs; the shop-wide money /
    customer reports (lead sources, total profit, job profitability) aren't theirs to run.
    Single source of truth in services/scoping so the analytics/insights routers agree."""
    from backend.services.scoping import scope_limited
    return scope_limited(scope)


# Shop-wide money / customer reports a scoped role may not run: there is no per-person version of
# them (whole-shop lead-source marketing, total profit and job profitability with every customer),
# so a role limited to its own jobs/contacts is refused rather than shown the whole shop (B-06).
SHOPWIDE_REFUSED = ("This report covers the whole shop's money and customers. Your role only sees "
                    "its own work, so it can't open it. Ask the owner for broader access.")
SHOPWIDE_LIMITED_REPORTS = {"lead_sources", "payments_received"}
SHOPWIDE_LIMITED_PAGES = {"total_profit", "wo_profitability"}


async def _assert_not_shopwide_limited(db, current) -> None:
    """403 when a scoped role asks for one of the shop-wide money/customer reports (B-06)."""
    from backend.services import scoping
    if _scope_limited(await scoping.scope_for(db, current)):
        from fastapi import HTTPException
        raise HTTPException(403, SHOPWIDE_REFUSED)


def _loc_filter(q, kw):
    """Build 141: order-based reports honour ?location_id=. B-06: and the caller's own-job scope."""
    lid = kw.get("location_id")
    if lid:
        q = q.where(Order.location_id == lid)
    conds = _order_scope_conds(kw)
    return q.where(*conds) if conds else q


async def _rep_work_orders_created(db, org, df, dt, **kw):
    # jobs only, as Home's New jobs and the work-order list count them: no estimates, no deleted jobs
    _q = _loc_filter(select(Order).where(
        Order.org_id == org, Order.is_estimate == False, Order.archived == False,  # noqa: E712
        Order.created_at >= df, Order.created_at <= dt), kw)
    rows = (await db.execute(_q
        .options(selectinload(Order.client), selectinload(Order.assigned_to))
        .order_by(Order.created_at.desc()))).scalars().all()
    cols = ["Order #", "Created", "Customer", "Status", "Technician", "Total"]
    data = [[o.order_number, _local(o.created_at, kw),
             o.client.name if o.client else "—", o.status,
             o.assigned_to.name if o.assigned_to else "—", q2(o.total or 0)] for o in rows]
    return cols, data


async def _rep_work_orders_closed(db, org, df, dt, **kw):
    # finished jobs, as Home counts them: dropped ones have their own report, and estimates and
    # deleted jobs were never finished work
    dropped = await money_rules.dropped_keys(db, org)
    _q = _loc_filter(select(Order).where(
        Order.org_id == org, Order.is_estimate == False, Order.archived == False,  # noqa: E712
        Order.status.notin_(sorted(dropped) or [""]), Order.closed_at >= df, Order.closed_at <= dt), kw)
    if kw.get("hide_zero"):
        _q = _q.where(func.coalesce(Order.total, 0) != 0)
    rows = (await db.execute(_q
        .options(selectinload(Order.client), selectinload(Order.assigned_to))
        .order_by(Order.closed_at.desc()))).scalars().all()
    cols = ["Order #", "Closed", "Customer", "Technician", "Total"]
    data = [[o.order_number, _local(o.closed_at, kw),
             o.client.name if o.client else "—",
             o.assigned_to.name if o.assigned_to else "—", q2(o.total or 0)] for o in rows]
    return cols, data


async def _rep_lead_source_revenue(db, org, df, dt, **kw):
    """Which lead sources bring paying customers: new clients, orders and money received in the
    period, grouped by the client's lead source (Settings → Directories → Lead sources). "Paid" is
    money in less money handed back (refunds) in the period."""
    src = func.coalesce(func.nullif(Client.source, ""), "Not recorded")
    new_clients = dict((await db.execute(select(src, func.count()).where(
        Client.org_id == org, Client.created_at >= df, Client.created_at <= dt).group_by(src))).all())
    oq = _loc_filter(select(src, func.count(Order.id), func.coalesce(func.sum(Order.total), 0))
        .join(Client, Client.id == Order.client_id).where(
        Order.org_id == org, Order.is_estimate == False,  # noqa: E712
        Order.created_at >= df, Order.created_at <= dt), kw).group_by(src)
    orders = {k: (n, t) for k, n, t in (await db.execute(oq)).all()}
    # A payment names its client directly or only through its order — attribute either way.
    is_refund = func.coalesce(Payment.kind, "payment") == "refund"
    pq = (select(src, func.coalesce(func.sum(case((is_refund, -func.abs(Payment.amount)), else_=Payment.amount)), 0))
          .select_from(Payment).outerjoin(Order, Order.id == Payment.order_id)
          .join(Client, Client.id == func.coalesce(Payment.client_id, Order.client_id))
          # BE-7: new money only — a gift card or the client's balance was counted when it came in
          .where(Client.org_id == org, Payment.paid_at >= df, Payment.paid_at <= dt,
                 money_rules.money_in_payment()).group_by(src))
    paid = dict((await db.execute(pq)).all())
    keys = sorted(set(new_clients) | set(orders) | set(paid), key=lambda k: -float(paid.get(k, 0) or 0))
    cols = ["Lead source", "New customers", "Work orders", "Order value", "Paid", "Avg paid / new customer"]
    data = []
    for k in keys:
        n_new = new_clients.get(k, 0)
        n_ord, val = orders.get(k, (0, 0))
        p = float(paid.get(k, 0) or 0)
        data.append([k, n_new, n_ord, q2(val), q2(p), q2(p / n_new) if n_new else "—"])
    return cols, data


async def _rep_cancellations(db, org, df, dt, **kw):
    """Why jobs get cancelled: work orders that entered a dropped status in the period, by the
    reason captured at cancellation (Settings → Directories → Cancellation reasons)."""
    from backend.models import OrderStatus
    dropped = [k for (k,) in (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == org, OrderStatus.status_group == "dropped"))).all()]
    cols = ["Reason", "Work orders", "Share", "Lost value", "Written off"]
    if not dropped:
        return cols, []
    reason = func.coalesce(func.nullif(Order.cancel_reason, ""), "No reason given")
    q = _loc_filter(select(reason, func.count(), func.coalesce(func.sum(Order.total), 0),
                           func.coalesce(func.sum(Order.written_off), 0)).where(
        Order.org_id == org, Order.status.in_(dropped), Order.is_estimate == False,  # noqa: E712
        func.coalesce(Order.closed_at, Order.created_at) >= df,
        func.coalesce(Order.closed_at, Order.created_at) <= dt), kw).group_by(reason)
    rows = sorted((await db.execute(q)).all(), key=lambda r: -r[1])
    total = sum(r[1] for r in rows) or 1
    return cols, [[r, n, f"{round(n * 100 / total)}%", q2(v), q2(w)] for r, n, v, w in rows]


async def _rep_dropped_jobs(db, org, df, dt, **kw):
    """Dropped jobs: one row per job dropped in the period — what was paid, what was
    written off, and the profit after costs, tax and commission (services/profit)."""
    from backend.services.profit import closed_jobs_query, dropped_keys, job_figures
    cols = ["Job #", "Dropped", "Customer", "Technician", "Type", "Status", "Reason", "Job total",
            "Paid and kept (incl. tax)", "Written off", "Tax", "Parts cost", "Labour cost", "Commission", "Profit"]
    dropped = await dropped_keys(db, org)
    if kw.get("status"):
        dropped &= {kw["status"]}
    if not dropped:
        return cols, []
    q = closed_jobs_query(org, df, dt, location_id=kw.get("location_id")).where(Order.status.in_(dropped))
    q = q.where(*_order_scope_conds(kw))      # B-06: a scoped role sees only its own jobs here too
    if kw.get("type_id"):
        q = q.where(Order.type_id == kw["type_id"])
    orders = (await db.execute(q.options(selectinload(Order.client), selectinload(Order.assigned_to))
                               .order_by(Order.closed_at.desc()))).scalars().all()
    figs = await job_figures(db, org, q.with_only_columns(Order.id), dropped)   # sums in SQL, no id list
    from backend.models import WorkOrderType
    tids = {o.type_id for o in orders if o.type_id}
    tname = dict((await db.execute(select(WorkOrderType.id, WorkOrderType.name).where(
        WorkOrderType.id.in_(tids), WorkOrderType.org_id == org))).all()) if tids else {}
    sname = dict((await db.execute(select(OrderStatus.key, OrderStatus.name).where(
        OrderStatus.org_id == org, OrderStatus.key.in_(dropped)))).all())
    data = []
    for o in orders:
        f = figs[o.id]
        data.append([o.order_number, _local(o.closed_at, kw, "%Y-%m-%d"), o.client.name if o.client else "—",
                     o.assigned_to.name if o.assigned_to else "—", tname.get(o.type_id, "—"),
                     sname.get(o.status, o.status), o.cancel_reason or "No reason given", f["total"],
                     f["charged"], f["written_off"], f["tax"], f["cogs"], f["labour_cost"],
                     f["commission"], f["profit"]])
    return cols, data


async def _earned_with_profit(db, org, df, dt, kw):
    """P2-13: the jobs earned in the period (closed, or first billed: the date rule every revenue
    report uses; dropped jobs left out) with their services/profit.job_figures. Same jobs and
    figures as Job profitability."""
    from backend.services.profit import job_figures
    # the columns these reports print (whole Order rows cost ~10x as much to load)
    q = await money_rules.earned_jobs_query(db, org, df, dt, kw.get("location_id"), cols=(
        Order.id, Order.order_number, Order.closed_at, Order.client_id, Order.type_id))
    q = q.where(*_order_scope_conds(kw))      # B-06: a scoped role sees only its own jobs here too
    orders = (await db.execute(q)).all()
    if not orders:
        return [], {}
    return orders, await job_figures(db, org, q.with_only_columns(Order.id))


async def _rep_lost_money_jobs(db, org, df, dt, **kw):
    """Jobs that lost money: earned in the period, profit below zero, biggest loss first."""
    from backend.models import WorkOrderType
    cols = ["Order #", "Closed", "Customer", "Type", "Price", "Parts cost", "Labour cost", "Commission", "Profit"]
    orders, figs = await _earned_with_profit(db, org, df, dt, kw)
    losers = [o for o in orders if figs[o.id]["profit"] < 0]
    if not losers:
        return cols, []
    tids = {o.type_id for o in losers if o.type_id}
    tname = dict((await db.execute(select(WorkOrderType.id, WorkOrderType.name).where(
        WorkOrderType.id.in_(tids), WorkOrderType.org_id == org))).all()) if tids else {}
    cids = {o.client_id for o in losers if o.client_id}
    cname = dict((await db.execute(select(Client.id, Client.name).where(
        Client.id.in_(cids), Client.org_id == org))).all()) if cids else {}
    data = []
    for o in sorted(losers, key=lambda o: figs[o.id]["profit"]):
        f = figs[o.id]
        data.append([o.order_number, _local(o.closed_at, kw, "%Y-%m-%d") if o.closed_at else "—",
                     cname.get(o.client_id, "—"), tname.get(o.type_id, "—"), f["revenue"], f["cogs"],
                     f["labour_cost"], f["commission"], f["profit"]])
    return cols, data


async def _rep_profit_by_type(db, org, df, dt, **kw):
    """Most profitable repair types: jobs earned in the period grouped by job type, by total profit."""
    from backend.models import WorkOrderType
    from backend.services.money import d2, dsum
    cols = ["Repair type", "Jobs", "Price", "Parts cost", "Labour cost", "Commission", "Profit",
            "Avg profit per job", "Lost money"]
    orders, figs = await _earned_with_profit(db, org, df, dt, kw)
    groups: dict = {}
    for o in orders:
        groups.setdefault(o.type_id, []).append(figs[o.id])
    tids = {t for t in groups if t}
    tname = dict((await db.execute(select(WorkOrderType.id, WorkOrderType.name).where(
        WorkOrderType.id.in_(tids), WorkOrderType.org_id == org))).all()) if tids else {}
    data = []
    for tid, fs in groups.items():
        total = dsum(f["profit"] for f in fs)
        data.append([tname.get(tid, "No type"), len(fs), float(dsum(f["revenue"] for f in fs)),
                     float(dsum(f["cogs"] for f in fs)), float(dsum(f["labour_cost"] for f in fs)),
                     float(dsum(f["commission"] for f in fs)), float(total),
                     float(d2(total / len(fs))), sum(1 for f in fs if f["profit"] < 0)])
    data.sort(key=lambda r: r[6], reverse=True)
    return cols, data


async def _rep_wo_profit(db, org, df, dt, **kw):
    """Per work order created in the period (open ones are estimated): revenue after tax, cost
    (parts + labour + commission), profit, markup %. Same maths as every profit screen
    (services/profit.job_figures)."""
    from backend.services.profit import job_figures
    # Dropped jobs earned nothing to profit from: they're listed on the Dropped jobs report, and
    # what they kept counts in Total profit (main 28989ec6; test_dropped_jobs).
    dropped = await money_rules.dropped_keys(db, org)
    _q = _loc_filter(select(Order.id, Order.order_number).where(
        Order.org_id == org, Order.is_estimate == False, Order.archived == False,  # noqa: E712
        Order.created_at >= df, Order.created_at <= dt,
        *([Order.status.notin_(dropped)] if dropped else [])), kw)
    orders = (await db.execute(_q.order_by(Order.created_at.desc()))).all()
    figs = await job_figures(db, org, _q.with_only_columns(Order.id))   # sums in SQL, no id list
    cols = ["Order #", "Revenue", "Cost", "Gross profit", "Markup %"]
    data = []
    for o in orders:
        f = figs[o.id]
        cost = q2(f["cogs"] + f["labour_cost"] + f["commission"])
        markup = round(f["profit"] / cost * 100, 1) if cost else 0
        data.append([o.order_number, f["revenue"], cost, f["profit"], markup])
    return cols, data


async def _rep_technicians(db, org, df, dt, **kw):
    """Per-technician: orders worked, revenue (ex tax) and line-level profit, credited by the SAME
    split rule payroll uses (144aw: co_technicians → the line's technician × work_share → the
    order's assignee), so this report reconciles with the commission ledger.

    PERF-12: the lines with no co_technicians split (nearly all of them) are added up in the
    database, grouped by technician; only lines that carry a split are read, and split in Python
    by payroll's own `_line_splits`. A dropped job earned only the money it kept
    (services/revenue), not its lines."""
    if kw.get("basis") == "earned":
        from backend.services.sales_mix import by_technician
        agg = (await by_technician(db, org, [(df, dt)], kw.get("location_id"), _order_scope_conds(kw)))[0]
        emp = dict((await db.execute(select(Employee.id, Employee.name).where(Employee.org_id == org))).all())
        data = [["Unassigned" if tid is None else emp.get(tid, "—"), a["jobs"], q2(a["revenue"]),
                 q2(a["revenue"] - a["cost"])] for tid, a in agg.items()]
        return ["Technician", "Orders", "Revenue", "Profit"], sorted(data, key=lambda r: (-r[2], str(r[0])))
    from sqlalchemy import String, cast, distinct, not_, or_
    from backend.services.payroll import _line_splits
    dropped = await money_rules.dropped_keys(db, org)
    conds = [Order.org_id == org, Order.created_at >= df, Order.created_at <= dt,
             Order.is_estimate == False, Order.archived == False,     # noqa: E712
             *([Order.status.notin_(dropped)] if dropped else []),
             *([Order.location_id == kw["location_id"]] if kw.get("location_id") else []),
             *_order_scope_conds(kw)]      # B-06: a scoped tech sees only its own jobs' credit
    # "no split": NULL, JSON null or an empty list (anything else goes through _line_splits)
    plain = or_(OrderLine.co_technicians.is_(None),
                cast(OrderLine.co_technicians, String).in_(("[]", "null")))
    tech = func.coalesce(func.nullif(OrderLine.technician_id, ""), Order.assigned_to_id)
    share = func.coalesce(func.nullif(OrderLine.work_share, 0), 1.0)
    rate = func.coalesce(OrderLine.tax_rate, 0)
    total = func.coalesce(OrderLine.total, 0)
    net = case((rate != 0, total / (1 + rate / 100.0)), else_=total)        # revenue.line_net

    def joined(*cols):
        return select(*cols).select_from(OrderLine).join(Order, OrderLine.order_id == Order.id)
    agg: dict = {}
    for tid, rev, cost, n in (await db.execute(joined(
            tech, func.sum(net * share), func.sum(func.coalesce(OrderLine.cost_price, 0)
                                                  * func.coalesce(OrderLine.qty, 0) * share),
            func.count(distinct(Order.id)))
            .where(*conds, plain, tech.isnot(None)).group_by(tech))).all():
        agg[tid] = {"rev": float(rev or 0), "cost": float(cost or 0), "n": int(n or 0), "seen": set()}

    split = not_(plain)
    pairs: dict = {}
    for line in (await db.execute(joined(
            OrderLine.order_id, OrderLine.co_technicians, OrderLine.technician_id, OrderLine.work_share,
            OrderLine.total, OrderLine.tax_rate, OrderLine.cost_price, OrderLine.qty,
            Order.assigned_to_id).where(*conds, split))).all():
        for tid, sh in _line_splits(line, fallback=line.assigned_to_id):
            a = agg.setdefault(tid, {"rev": 0.0, "cost": 0.0, "n": 0, "seen": set()})
            a["rev"] += line_net(line.total, line.tax_rate) * sh
            a["cost"] += float(line.cost_price or 0) * float(line.qty or 0) * sh
            pairs.setdefault(tid, set()).add(line.order_id)
    if pairs:
        # an order already counted for a technician through its plain lines isn't counted twice
        split_orders = joined(OrderLine.order_id).where(*conds, split)
        for tid, oid in (await db.execute(joined(tech, Order.id).distinct().where(
                *conds, plain, tech.isnot(None), Order.id.in_(split_orders)))).all():
            if tid in pairs:
                agg[tid]["seen"].add(oid)
        for tid, oids in pairs.items():
            agg[tid]["n"] += len(oids - agg[tid]["seen"])
    emp = dict((await db.execute(select(Employee.id, Employee.name).where(Employee.org_id == org))).all())
    cols = ["Technician", "Orders", "Revenue", "Profit"]
    data = [[emp.get(tid, "—"), v["n"], q2(v["rev"]), q2(v["rev"] - v["cost"])] for tid, v in agg.items()]
    data.sort(key=lambda r: (-r[2], str(r[0])))
    return cols, data


async def _line_sales(db, org, df, dt, kind: str, location_id: Optional[str] = None, scope=None) -> dict:
    """Per item: qty, revenue (ex tax) and cost of the `kind` lines on Ready+Closed jobs created
    in the period, less goods returned to the shelf, plus the same items sold at the counter: ex
    tax, each sale's whole-sale discount shared over its lines, less what came back to the till
    (deleted sales left out). A till line with no name is its own row, never merged with another.
    `location_id`: one branch's jobs and counter sales only. B-06: `scope` limited to its own jobs
    counts only those jobs' lines, and no counter sales (a till sale is nobody's work order)."""
    from backend.models import ClientReturn, ClientReturnLine, Sale, SaleLine
    from backend.services.scoping import order_conds
    keys = await _closed_ready_keys(db, org)
    at_loc = [Order.location_id == location_id] if location_id else []
    own = order_conds(scope) if scope is not None else []
    sale_loc = [Sale.location_id == location_id] if location_id else []
    rows = (await db.execute(
        select(OrderLine, Order).join(Order, OrderLine.order_id == Order.id)
        .where(Order.org_id == org, Order.created_at >= df, Order.created_at <= dt,
               Order.is_estimate == False, Order.archived == False,  # noqa: E712
               OrderLine.kind == kind, *at_loc, *own))).all()
    agg = {}
    by_part = {}
    for line, order in rows:
        if order.status not in keys:
            continue
        a = agg.setdefault(line.description, {"qty": 0, "rev": 0, "cost": 0})
        a["qty"] += line.qty
        a["rev"] += line_net(line.total, line.tax_rate)
        a["cost"] += (line.cost_price or 0) * line.qty
        if line.ref_id and line.qty:
            by_part.setdefault((order.id, line.ref_id), (line, a))
    if kind == "product" and by_part:
        back = (await db.execute(
            select(ClientReturn.order_id, ClientReturnLine.part_id, func.sum(ClientReturnLine.qty))
            .join(ClientReturnLine, ClientReturnLine.return_id == ClientReturn.id)
            .where(ClientReturn.order_id.in_(select(Order.id).where(
                       Order.org_id == org, Order.created_at >= df, Order.created_at <= dt, *at_loc)),
                   ClientReturnLine.restock == True)  # noqa: E712
            .group_by(ClientReturn.order_id, ClientReturnLine.part_id))).all()
        for oid, part_id, qty in back:
            hit = by_part.get((oid, part_id))
            if not hit:
                continue
            line, a = hit
            n = min(float(qty or 0), float(line.qty))
            a["qty"] -= n
            a["rev"] -= line_net(line.total, line.tax_rate) / line.qty * n
            a["cost"] -= (line.cost_price or 0) * n
    # B-06: counter sales aren't anyone's work order, so a role limited to its own jobs sees none.
    sales = [] if _scope_limited(scope) else (await db.execute(select(Sale).where(
        Sale.org_id == org, Sale.voided_at.is_(None), Sale.created_at >= df, Sale.created_at <= dt,
        *sale_loc))).scalars().all()
    if sales:
        # the period's sales as a SELECT, not a Python list (PERF-15: asyncpg takes ≤ 32,767 binds)
        slines = (await db.execute(select(SaleLine).where(SaleLine.sale_id.in_(select(Sale.id).where(
            Sale.org_id == org, Sale.voided_at.is_(None), Sale.created_at >= df, Sale.created_at <= dt,
            *sale_loc))))).scalars().all()
        gross = {}
        for sl in slines:
            gross[sl.sale_id] = gross.get(sl.sale_id, 0) + float(sl.total or 0)
        # what the customer paid ex tax (Sale.tax holds the tax, added on top or inside the price)
        net = {x.id: float(x.total or 0) - float(getattr(x, "tax", 0) or 0) for x in sales}
        numbers = {x.id: x.sale_number for x in sales}
        for sl in slines:
            if sl.kind != kind or not sl.qty:
                continue
            share = net[sl.sale_id] / gross[sl.sale_id] if gross.get(sl.sale_id) else 0
            # units brought back to the till (sales.return_sale_items) were not sold
            kept = max(0.0, float(sl.qty) - float((sl.stock_draws or {}).get("returned") or 0))
            name = (sl.description or "").strip()
            key = name or ("unnamed", sl.id)
            a = agg.setdefault(key, {"qty": 0, "rev": 0, "cost": 0,
                                     "name": name or f"Unnamed item ({numbers[sl.sale_id] or 'counter sale'})"})
            a["qty"] += kept
            a["rev"] += float(sl.total or 0) * share * kept / float(sl.qty)
            a["cost"] += float(sl.cost_price or 0) * kept
    return agg


def _profit_rows(agg):
    data = []
    for name, v in agg.items():
        gp = v["rev"] - v["cost"]
        data.append([v.get("name", name), q2(v["qty"]), q2(v["rev"]), q2(v["cost"]),
                     q2(gp), round(gp / v["cost"] * 100, 1) if v["cost"] else 0])
    return data


async def _rep_provided_services(db, org, df, dt, **kw):
    """Services on Ready+Closed orders and at the counter. Ex tax. Gross profit + markup."""
    cols = ["Service", "Qty", "Revenue", "Cost", "Gross profit", "Markup %"]
    if kw.get("basis") == "earned":
        return cols, _profit_rows(await item_rows(db, org, df, dt, "labour", kw.get("location_id"), _order_scope_conds(kw)))
    return cols, _profit_rows(await _line_sales(db, org, df, dt, "service", kw.get("location_id"), kw.get("scope")))


async def _rep_sold_products(db, org, df, dt, **kw):
    """Products on Ready+Closed orders (less returns) and at the counter. Ex tax."""
    cols = ["Product", "Qty sold", "Revenue", "Cost", "Gross profit", "Markup %"]
    if kw.get("basis") == "earned":
        return cols, _profit_rows(await item_rows(db, org, df, dt, "parts", kw.get("location_id"), _order_scope_conds(kw)))
    return cols, _profit_rows(await _line_sales(db, org, df, dt, "product", kw.get("location_id"), kw.get("scope")))


def _no_rate(amount, code: str) -> str:
    """A foreign amount that can't be converted, as text so a report never sums it."""
    return f"{(code or '').upper()} {q2(amount):,.2f} (no exchange rate)"


async def _rep_cash_flow(db, org, df, dt, **kw):
    """Cash flow statement — income vs expense by cash-flow item. A deleted transaction (a voided
    sale's takings, a deleted refund's payout) is struck through and left out, as in the account.
    PERF-12: summed in the database per (item, type, reference kind), a few dozen groups at most,
    and named here; money handed back to a customer is a refund, even where it was posted as an
    expense."""
    from backend.services.scoping import scope_accounts
    # SEC-02 (re-review N3): a cashbox-restricted role sees only its own cashboxes' movements
    # QA 12-13 bug 22: grouped by the account's currency too. A foreign till's movements are
    # converted with the stored rate; with no rate they get their own row, the amount as text in
    # its own currency, so the report's total never adds them in 1:1.
    groups = (await db.execute(scope_accounts(
        select(Transaction.cash_flow_item_id, Transaction.txn_type, Transaction.ref_type,
               Account.currency_code, func.sum(Transaction.amount))
        .join(Account, Account.id == Transaction.account_id).where(
            Transaction.org_id == org, func.coalesce(Transaction.status, "active") != "deleted",
            Transaction.actual_date >= df, Transaction.actual_date <= dt)
        .group_by(Transaction.cash_flow_item_id, Transaction.txn_type, Transaction.ref_type,
                  Account.currency_code),
        db, Transaction.account_id))).all()
    items = dict((await db.execute(select(CashFlowItem.id, CashFlowItem.name).where(
        CashFlowItem.org_id == org))).all())
    base, rates = await home_rates(db, org)
    agg, apart, converted = {}, {}, False
    for item_id, txn_type, ref_type, code, amount in groups:
        kind = "refund" if txn_type == "expense" and ref_type in money_rules.CUSTOMER_REF_TYPES else txn_type
        name = items.get(item_id, kind)
        home = to_home(amount, code, base, rates)
        if home is None:
            k = (name, (code or "").upper())
            apart[k] = apart.get(k, 0) + float(amount or 0)
        else:
            agg[name] = agg.get(name, 0) + float(home)
            converted = converted or bool(code and code.upper() != base)
    data = [[k, q2(v)] for k, v in sorted(agg.items(), key=lambda x: -x[1])]
    cols = ["Cash flow item", "Net amount"]
    if apart:
        cols = cols + ["Not converted"]
        data = [r + [""] for r in data]
        data += [[name, "", _no_rate(v, code)] for (name, code), v in sorted(apart.items())]
    if converted:
        # the stored rate is today's: a past movement isn't at the rate of its own day
        data.append(["Note: amounts in other currencies use the current exchange rate"] + [""] * (len(cols) - 1))
    return cols, data


async def _rep_payments_received(db, org, df, dt, **kw):
    """Every payment that brought money in during the period: on jobs and invoices, and paid counter
    sales. The amounts add up to Home's Paid (services/revenue.cash_collected): paying from a
    customer's balance or a gift card brings in nothing new and isn't listed, and refunds are not
    taken off."""
    from sqlalchemy.orm import aliased

    from backend.models import Sale
    lid = kw.get("location_id")
    by, billed, paid_by = aliased(Client), aliased(Client), aliased(Client)
    rows = [[at, number or inv or "—", "Invoice" if inv and not number else "Work order" if number else "Payment",
             who or job_who or inv_who or "—", (method or "—").replace("_", " ").capitalize(), q2(amount)]
            for at, number, inv, who, job_who, inv_who, method, amount in (await db.execute(
                select(Payment.paid_at, Order.order_number, Invoice.invoice_number, paid_by.name, by.name,
                       billed.name, Payment.method, Payment.amount)
                .outerjoin(Order, Order.id == Payment.order_id).outerjoin(by, by.id == Order.client_id)
                .outerjoin(Invoice, Invoice.id == Payment.invoice_id).outerjoin(billed, billed.id == Invoice.client_id)
                .outerjoin(paid_by, paid_by.id == Payment.client_id)
                .where(money_rules.shop_payments(org, lid), money_rules.money_in_payment(),
                       func.coalesce(Payment.kind, "payment") != "refund",
                       Payment.paid_at >= df, Payment.paid_at <= dt))).all()]
    rows += [[at, number, "Counter sale", who or "—", till or "—", q2(total)]
             for at, number, who, till, total in (await db.execute(
                 select(Sale.created_at, Sale.sale_number, Client.name, Account.name, Sale.total)
                 .outerjoin(Client, Client.id == Sale.client_id).outerjoin(Account, Account.id == Sale.account_id)
                 .where(Sale.org_id == org, Sale.paid == True, Sale.voided_at.is_(None),  # noqa: E712
                        Sale.created_at >= df, Sale.created_at <= dt,
                        *([Sale.location_id == lid] if lid else []))))]
    rows.sort(key=lambda r: r[0], reverse=True)
    return (["Date", "Number", "From", "Customer", "Paid with", "Amount"],
            [[_local(r[0], kw), *r[1:]] for r in rows])


async def _rep_total_money(db, org, df, dt, **kw):
    """Account balances snapshot."""
    from backend.services.scoping import scope_accounts
    accts = (await db.execute(scope_accounts(select(Account).where(
        Account.org_id == org, Account.active == True), db, Account.id))).scalars().all()  # noqa: E712
    # QA 12-13 bug 22: Balance is home money, so the report's total adds like with like. A foreign
    # till is converted with its stored rate and also shown in its own currency (as text); with no
    # rate its Balance is left blank and it is named apart, never summed 1:1.
    base, rates = await home_rates(db, org)
    cols = ["Account", "Type", "Balance", "In its own currency"]
    data = []
    for a in accts:
        code = (a.currency_code or "").upper()
        home = to_home(a.balance, code, base, rates)
        own = "" if not code or code == base else (
            _no_rate(a.balance, code) if home is None else f"{code} {q2(a.balance):,.2f}")
        data.append([a.name, a.payment_option, "" if home is None else q2(home), own])
    return cols, data


# "return" movements that undo a use: parts back from a job, a deleted sale, a customer's return
_USE_UNDONE_BY = ("order", "sale_void", "client_return")


def _unit_cost(p) -> float:
    """The one cost basis for stock value (moving average, else list cost), as on the product card."""
    from backend.services.valuation import unit_cost
    return unit_cost(p)


async def _value_costs(db, org, part_ids, kw) -> dict:
    """{part_id: unit cost} at the batch-ledger basis for the stock-value reports (Stock valuation,
    Stock levels, Assortment), scoped to the report's branch/warehouses. A part absent here has no
    live cost layer — value it at `_unit_cost(p)`. Keeps the three reports on one basis and reconciles
    the Stock valuation total with the batch ledger (blocker B-01)."""
    from backend.models import StockItemBatch
    from backend.services.valuation import ledger_unit_costs
    return await ledger_unit_costs(db, org, part_ids, conds=_kw_stock(StockItemBatch, kw))


def _kw_stock(model, kw) -> list:
    """SEC-04: an inventory report covers the report's branch (?location_id=, or the only branch of
    a location-limited role) and the warehouses the caller reaches."""
    lid = kw.get("location_id")
    return _stock_conds(model, {lid} if lid else None, kw.get("reach"))


async def _levels(db, org, kw) -> dict:
    """{part id: [its stock rows]} for active parts, only the rows the report may show (_kw_stock)."""
    out: dict = {}
    for sl in (await db.execute(select(StockLevel).join(Part, StockLevel.part_id == Part.id).where(
            Part.org_id == org, Part.active == True, *_kw_stock(StockLevel, kw)))).scalars().all():  # noqa: E712
        out.setdefault(sl.part_id, []).append(sl)
    return out


async def _rep_product_turnover(db, org, df, dt, **kw):
    """Goods written off to orders/sales (movement_type=use), less what came back in the period:
    a line removed from a job, a deleted sale, goods returned by the customer. `movement`: "with"
    (default) lists products used in the period; "without" lists active products with no use in
    it; "all" both."""
    movement = kw.get("movement") or "with"
    rows = (await db.execute(
        select(StockMovement, Part).options(_NO_PHOTO).join(Part, StockMovement.part_id == Part.id)
        .where(Part.org_id == org, StockMovement.movement_type.in_(("use", "return")),
               StockMovement.created_at >= df, StockMovement.created_at <= dt,
               *_kw_stock(StockMovement, kw)))).all()
    agg: dict = {}
    for mv, part in rows:
        if mv.movement_type == "return" and mv.ref_type not in _USE_UNDONE_BY:
            continue
        a = agg.setdefault(part.id, [part.name, part.sku or "—", 0.0])
        a[2] += abs(mv.qty or 0) if mv.movement_type == "use" else -abs(mv.qty or 0)
    agg = {k: v for k, v in agg.items() if v[2] > 1e-9}
    cols = ["Product", "SKU", "Qty used (orders/sales)"]
    data = [[n, sku, q2(v)] for n, sku, v in agg.values()] if movement in ("with", "all") else []
    if movement in ("without", "all"):
        idle = (await db.execute(select(Part.name, Part.sku).where(
            Part.org_id == org, Part.active == True, stock_rows.TRACKED,  # noqa: E712
            Part.id.notin_(list(agg) or [""])).order_by(Part.name))).all()
        data += [[n, sku or "—", 0] for n, sku in idle]
    return cols, data


async def _rep_inventory_writeoffs(db, org, df, dt, **kw):
    """Manual write-offs (movement_type=writeoff) — separate report from turnover."""
    rows = (await db.execute(
        select(StockMovement, Part).options(_NO_PHOTO).join(Part, StockMovement.part_id == Part.id)
        .where(Part.org_id == org, StockMovement.movement_type == "writeoff",
               StockMovement.created_at >= df, StockMovement.created_at <= dt,
               *_kw_stock(StockMovement, kw)))).all()
    cols = ["Product", "Qty", "Date"]
    data = [[part.name, abs(mv.qty), _local(mv.created_at, kw, "%Y-%m-%d")] for mv, part in rows]
    return cols, data


async def _rep_stock_levels(db, org, df, dt, **kw):
    parts = (await db.execute(select(Part).where(
        Part.org_id == org, Part.active == True, stock_rows.TRACKED)  # noqa: E712
        .options(_NO_PHOTO))).scalars().all()
    levels = await _levels(db, org, kw)
    costs = await _value_costs(db, org, [p.id for p in parts], kw)
    cols = ["Product", "SKU", "Available", "Reserved", "Min", "Value (cost)"]
    data = []
    for p in parts:
        sls = levels.get(p.id, [])
        avail = sum(s.qty_available for s in sls)
        res = sum(s.qty_reserved for s in sls)
        # valued like stock_valuation / assortment: what is on hand, at the one cost basis
        cost = costs[p.id] if p.id in costs else _unit_cost(p)
        value = sum(max(s.qty_available or 0, 0) for s in sls) * cost
        data.append([p.name, p.sku or "—", q2(avail), q2(res), p.min_stock, q2(value)])
    return cols, data


def _activity_conds(org, kw) -> list:
    """Re-check 24 Dec 2026: the activity log shows only what its reader may open (the jobs of their
    branches and of their own work, their contacts, and inquiries only with "See inquiries")."""
    from sqlalchemy import and_, or_

    from backend.models import Client, Lead
    from backend.services import scoping
    scope, may_leads = kw.get("access"), kw.get("may_leads", True)
    if scope is None or scope.full:
        return [] if may_leads else [EventFeedItem.entity_type != "lead"]
    E = EventFeedItem
    allowed = [and_(E.entity_type == "order", E.entity_id.in_(scoping.visible_orders_subq(scope, org))),
               and_(E.entity_type == "client", E.entity_id.in_(
                   select(Client.id).where(Client.org_id == org, *scoping.client_conds(scope))))]
    if may_leads:
        allowed.append(and_(E.entity_type == "lead", E.entity_id.in_(
            select(Lead.id).where(Lead.org_id == org, *scoping.lead_conds(scope)))))
    return [or_(*allowed)]


# M-96: the Activity log must also show role, staff, settings and money changes. Those never reach
# the feed (EventFeedItem is work orders, customers and stock); they are in the audit log. Pull
# exactly those from AuditLog and merge, so the feed's human sentences (and their record scope) are
# untouched. Everything else in the audit log is a feed event under another name, so it is left out
# to avoid showing each change twice.
_AUDIT_SURFACE_ENTITIES = frozenset({
    "role", "roles", "employee", "employees", "invite", "invites",
    "organisation", "organisations", "account", "accounts",
    "transaction", "transactions", "payment", "payments",
    "cash_shift", "cash_shifts", "tax", "taxes", "currency", "currencies",
    "terminal", "terminals", "price_type", "price_types",
    "membership_plan", "membership_plans", "webhook", "webhooks",
    "sso_config", "sso_configs", "email_connection", "email_connections",
})
_AUDIT_SURFACE_PREFIXES = (
    "role.", "staff.", "employee.", "settings.", "org.", "organisation.",
    "integration.", "webhook.", "sso.", "email.", "account.", "transaction.",
    "currency.", "tax.", "payroll.", "terminal.", "mfa.", "membership",
)


async def _rep_activity_log(db, org, df, dt, **kw):
    # Text only: the row's photo or file never leaves the database for this report (PERF-05).
    from sqlalchemy import and_, or_

    from backend.models import ApiKey, AuditLog, Organisation
    from backend.services import activity_text
    from backend.services.activity_view import (
        PAY_RIGHT, SCOPED_VIEWERS_SEE_SHOP_WIDE, viewer_locations)
    from backend.services.auth import has_perm

    viewer = kw.get("viewer")
    lid = kw.get("location_id")

    # 1) the feed rows (work orders, customers, stock) — kept exactly as before.
    feed_conds = [EventFeedItem.org_id == org, EventFeedItem.created_at >= df,
                  EventFeedItem.created_at <= dt, *_activity_conds(org, kw),
                  EventFeedItem.deleted_at.is_(None)]
    # An internal task comment is for its author and the people on the task, as in the task itself.
    if viewer is None:
        feed_conds.append(EventFeedItem.is_private == False)      # noqa: E712
    else:
        from backend.models import Task
        from backend.services.task_visibility import involves_sql
        feed_conds.append(or_(
            EventFeedItem.is_private == False, EventFeedItem.author_id == viewer.id,      # noqa: E712
            and_(EventFeedItem.entity_type == "task", EventFeedItem.entity_id.in_(
                select(Task.id).where(Task.org_id == org, involves_sql(viewer.id))))))
    if lid:   # M-96: the branch filter actually narrows the list now (order-based rows at that branch)
        feed_conds.append(EventFeedItem.entity_id.in_(
            select(Order.id).where(Order.org_id == org, Order.location_id == lid)))
    feed = (await db.execute(select(
        EventFeedItem.created_at, EventFeedItem.entity_type, EventFeedItem.body).where(*feed_conds)
        .order_by(EventFeedItem.created_at.desc()).limit(500))).all()

    # 2) role / staff / settings / money changes from the audit log, same location scope and pay
    #    redaction as the Activity API (services/activity_view).
    can_pay = await has_perm(db, viewer, PAY_RIGHT) if viewer is not None else True
    aq = select(AuditLog).where(
        AuditLog.org_id == org, AuditLog.created_at >= df, AuditLog.created_at <= dt,
        or_(AuditLog.entity_type.in_(_AUDIT_SURFACE_ENTITIES),
            *[AuditLog.action.like(p + "%") for p in _AUDIT_SURFACE_PREFIXES]))
    locs = await viewer_locations(db, viewer) if viewer is not None else None
    if locs is not None:
        shop_wide = AuditLog.location_id.is_(None)
        if not SCOPED_VIEWERS_SEE_SHOP_WIDE:
            shop_wide = and_(shop_wide, AuditLog.actor_id == viewer.id)
        aq = aq.where(or_(AuditLog.location_id.in_(locs or [""]), shop_wide))
    if lid:
        aq = aq.where(AuditLog.location_id == lid)
    arows = (await db.execute(aq.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                              .limit(500))).scalars().all()

    people = {i for r in arows for i in (r.actor_id, r.approver_id) if i}
    names = dict((await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == org, Employee.id.in_(sorted(people))))).all()) if people else {}
    key_ids = {r.api_key_id for r in arows if r.api_key_id}
    key_names = dict((await db.execute(select(ApiKey.id, ApiKey.name).where(
        ApiKey.org_id == org, ApiKey.id.in_(sorted(key_ids))))).all()) if key_ids else {}
    currency = (await db.execute(select(Organisation.currency_code).where(
        Organisation.id == org))).scalar_one_or_none() if arows else None

    merged = [(r.created_at, r.entity_type or "—", r.body or "") for r in feed]
    for r in arows:
        pay_keys = r.pay_keys or []
        hidden = bool(pay_keys) and not can_pay
        merged.append((r.created_at, activity_text.entity_label(r.entity_type),
                       activity_text.render(r, names, can_pay, currency, key_names, pay_hidden=hidden)))
    merged.sort(key=lambda x: (x[0] is not None, x[0]), reverse=True)
    cols = ["When", "Entity", "Event"]
    data = [[_local(c, kw), e, b] for c, e, b in merged[:500]]
    return cols, data


def _te_at_branch(org, kw) -> list:
    """(?location_id=) time clocked at that branch; an entry with no branch of its own counts at its
    job's branch."""
    from sqlalchemy import and_, or_

    from backend.models import TimeEntry
    lid = kw.get("location_id")
    if not lid:
        return []
    return [or_(TimeEntry.location_id == lid, and_(
        TimeEntry.location_id.is_(None),
        TimeEntry.order_id.in_(select(Order.id).where(Order.org_id == org, Order.location_id == lid))))]


def _te_conds(org, df, dt, kw, *extra) -> list:
    """The time entries a labour report reads: not void, started in [df, dt), at the branch."""
    from backend.models import TimeEntry
    return [TimeEntry.org_id == org, TimeEntry.state != "void",
            TimeEntry.started_at >= df, TimeEntry.started_at < dt, *extra, *_te_at_branch(org, kw)]


def _in_scope(emp_id, kw) -> bool:
    scope = kw.get("payroll_ids")          # E3: labour cost reveals pay rates
    return scope is None or emp_id in scope


def _te_sums():
    """(seconds, billable seconds, job seconds, seconds × cost rate, billable seconds × bill rate)."""
    from backend.models import TimeEntry
    sec = func.coalesce(TimeEntry.duration_sec, 0)
    billable = TimeEntry.billable == True  # noqa: E712
    return (func.sum(sec), func.sum(case((billable, sec), else_=0)),
            func.sum(case((TimeEntry.order_id.isnot(None), sec), else_=0)),
            func.sum(sec * func.coalesce(TimeEntry.cost_rate, 0)),
            func.sum(case((billable, sec * func.coalesce(TimeEntry.billable_rate, 0)), else_=0)))


async def _rep_labor_utilization(db, org, df, dt, **kw):
    """Per-technician clocked vs billable hours and utilization in the window (PERF-12: summed in
    the database per person; the payroll scope then keeps the people the caller may see)."""
    from backend.models import TimeEntry
    rows = (await db.execute(select(TimeEntry.employee_id, *_te_sums()).where(
        *_te_conds(org, df, dt, kw)).group_by(TimeEntry.employee_id))).all()
    emps = dict((await db.execute(select(Employee.id, Employee.name).where(Employee.org_id == org))).all())
    cols = ["Technician", "Clocked h", "Billable h", "Job h", "Utilization %", "Labor cost"]
    out = []
    for eid, clocked, billable, job, cost_sec, _bill in rows:
        if not _in_scope(eid, kw):
            continue
        clocked, billable, job = int(clocked or 0), int(billable or 0), int(job or 0)
        util = round(billable / clocked * 100, 1) if clocked else 0
        out.append([emps.get(eid, eid), q2(clocked / 3600), q2(billable / 3600),
                    q2(job / 3600), util, q2(float(cost_sec or 0) / 3600)])
    out.sort(key=lambda r: -r[1])
    return cols, out


async def _rep_labor_by_job(db, org, df, dt, **kw):
    """Tracked labor per work order: scheduled vs tracked vs billed (PERF-12: summed in the
    database per order and person; the payroll scope keeps the people the caller may see)."""
    from backend.models import TimeEntry
    rows = (await db.execute(select(TimeEntry.order_id, TimeEntry.employee_id, *_te_sums()).where(
        *_te_conds(org, df, dt, kw, TimeEntry.order_id.is_not(None)))
        .group_by(TimeEntry.order_id, TimeEntry.employee_id))).all()
    by_order = {}
    for oid, eid, sec, _billable, _job, cost_sec, bill_sec in rows:
        if not _in_scope(eid, kw):
            continue
        a = by_order.setdefault(oid, {"sec": 0, "cost": 0.0, "bill": 0.0})
        a["sec"] += int(sec or 0)
        a["cost"] += float(cost_sec or 0)
        a["bill"] += float(bill_sec or 0)
    order_rows = [o for part in money_rules.chunks(by_order) for o in (await db.execute(
        select(Order.id, Order.order_number, Order.duration_min, Order.labour_total).where(
            Order.org_id == org, Order.id.in_(part)))).all()]      # PERF-15: chunked
    onum = {o.id: (o.order_number, o.duration_min or 0, o.labour_total or 0) for o in order_rows}
    cols = ["Order", "Scheduled min", "Tracked h", "Labor cost", "Billable value", "Billed labor"]
    out = []
    for oid, a in by_order.items():
        num, sched, billed = onum.get(oid, (oid, 0, 0))
        out.append([num, sched, q2(a["sec"] / 3600), q2(a["cost"] / 3600),
                    q2(a["bill"] / 3600), q2(billed)])
    out.sort(key=lambda r: -r[2])
    return cols, out


async def _rep_labor_efficiency(db, org, df, dt, **kw):
    """144ax — per-technician BOOKED vs ACTUAL hours and efficiency. Booked = each line's
    booked_hours credited by the same split rule payroll uses; Actual = measured JOB clocked
    hours by the employee who worked (not allocated). Efficiency = booked ÷ actual × 100;
    over 100% means the tech beat the estimate. This is the aggregate behind the inline delta."""
    from backend.models import TimeEntry
    from backend.services.payroll import _line_splits
    from backend.services.labour import entry_seconds, is_job_actual, load_live
    emps = {e.id: e.name for e in (await db.execute(
        select(Employee).where(Employee.org_id == org))).scalars().all()}
    # Booked hours credited per technician (co_technicians → single tech → order assignee).
    lines = (await db.execute(_loc_filter(
        select(OrderLine, Order).join(Order, OrderLine.order_id == Order.id)
        .where(Order.org_id == org, Order.created_at >= df, Order.created_at < dt), kw))).all()
    booked: dict = {}
    for line, order in lines:
        bh = float(getattr(line, "booked_hours", 0) or 0)
        if bh <= 0:
            continue
        for tid, share in _line_splits(line, fallback=order.assigned_to_id):
            booked[tid] = booked.get(tid, 0.0) + bh * share
    # Actual measured hours per technician (who actually clocked the job time).
    te = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == org, TimeEntry.started_at >= df, TimeEntry.started_at < dt,
        *_te_at_branch(org, kw)))).scalars().all()
    await load_live(db, te)
    actual: dict = {}
    for e in te:
        if is_job_actual(e):
            actual[e.employee_id] = actual.get(e.employee_id, 0.0) + entry_seconds(e) / 3600
    cols = ["Technician", "Booked h", "Actual h", "Variance h", "Efficiency %"]
    out = []
    for tid in set(list(booked.keys()) + list(actual.keys())):
        b, a = q2(booked.get(tid, 0.0)), q2(actual.get(tid, 0.0))
        eff = round(b / a * 100) if a else 0
        out.append([emps.get(tid, "—"), b, a, q2(b - a), eff])
    out.sort(key=lambda r: -r[1])
    return cols, out


async def _rep_labor_cost(db, org, df, dt, **kw):
    """Org-level labor totals + overtime in the window. PERF-12: the totals are summed in the
    database per person; overtime (per person per shop day) reads four columns of each entry."""
    from backend.models import TimeEntry
    total = billable = 0
    cost = bill = 0.0
    for eid, sec, bsec, _job, cost_sec, bill_sec in (await db.execute(
            select(TimeEntry.employee_id, *_te_sums()).where(*_te_conds(org, df, dt, kw))
            .group_by(TimeEntry.employee_id))).all():
        if not _in_scope(eid, kw):          # E3: only the people the caller's payroll scope covers
            continue
        total += int(sec or 0)
        billable += int(bsec or 0)
        cost += float(cost_sec or 0) / 3600
        bill += float(bill_sec or 0) / 3600
    # Overtime is per person per shop day (RPT-01), the same rule the timesheet pays by, on the same
    # clock payroll counts each person's days on: their branch's zone, else the shop's (N-11; this
    # used the report location's zone for everyone).
    from backend.routers.timeclock import _overtime_split
    per_emp: dict = {}
    for e in (await db.execute(select(TimeEntry.employee_id, TimeEntry.started_at, TimeEntry.duration_sec,
                                      TimeEntry.state).where(*_te_conds(org, df, dt, kw)))).all():
        if _in_scope(e.employee_id, kw):
            per_emp.setdefault(e.employee_id, []).append(e)
    homes = dict((await db.execute(select(Employee.id, Employee.location_id).where(
        Employee.org_id == org, Employee.id.in_(list(per_emp))))).all()) if per_emp else {}
    zones: dict = {}
    for loc in set(homes.values()) | {None}:
        zones[loc] = await shop_tzname(db, org, loc)
    ot = sum(_overtime_split(es, zones[homes.get(emp_id)])[1] for emp_id, es in per_emp.items())
    cols = ["Metric", "Value"]
    out = [["Total hours", q2(total / 3600)], ["Billable hours", q2(billable / 3600)],
           ["Overtime hours (>8h/day)", q2(ot)], ["Labor cost", q2(cost)],
           ["Billable value", q2(bill)],
           ["Utilization %", round(billable / total * 100, 1) if total else 0]]
    return cols, out


# Report registry: key -> (tab, title, builder)

# ── Build 96: warehouse reports ──────────────────────────────────────────────
async def _rep_assortment(db, org, df, dt, **kw):
    """What we stock, where it sits, and what it's worth — the warehouse-by-warehouse
    view that "stock levels" flattens away. Valued at batch-ledger cost (what the live FIFO cost
    layers hold), the same basis as Stock levels and Stock valuation."""
    from backend.models import Warehouse
    whs = {w.id: w for w in (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org, Warehouse.kind == "product",
        Warehouse.deleted_at.is_(None)))).scalars().all()}
    rows = (await db.execute(select(StockLevel, Part).options(_NO_PHOTO)
        .join(Part, StockLevel.part_id == Part.id)
        .where(Part.org_id == org, Part.active == True, *_kw_stock(StockLevel, kw)))).all()  # noqa: E712
    costs = await _value_costs(db, org, [p.id for _sl, p in rows], kw)

    cols = ["Warehouse", "Product", "SKU", "Category", "Available", "Reserved",
            "Unit cost", "Value"]
    data = []
    for sl, p in rows:
        avail = sl.qty_available or 0
        if not avail and not (sl.qty_reserved or 0):
            continue
        w = whs.get(sl.warehouse_id)
        cost = costs[p.id] if p.id in costs else _unit_cost(p)
        data.append([w.name if w else "—", p.name, p.sku or "—", p.category or "—",
                     q2(avail), q2(sl.qty_reserved or 0),
                     q2(cost), q2(max(avail, 0) * cost)])
    data.sort(key=lambda r: (r[0], -r[7]))
    return cols, data


async def _on_order(db, org, location_id: Optional[str] = None) -> dict:
    """{part id: units still to arrive} over the shop's open purchase orders, in one grouped
    query (PERF-11: it used to be one query per open PO). Only lines with something still
    outstanding count, as before. `location_id`: orders delivering to that branch only."""
    from backend.models import POLine, PurchaseOrder
    out = func.coalesce(POLine.qty_ordered, 0) - func.coalesce(POLine.qty_received, 0)
    open_pos = (select(PurchaseOrder.id)
                .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
                .where(Supplier.org_id == org,
                       PurchaseOrder.status.notin_(["received", "canceled", "cancelled"]),
                       *([PurchaseOrder.location_id == location_id] if location_id else [])))
    return {pid: float(q or 0) for pid, q in (await db.execute(
        select(POLine.part_id, func.sum(out))
        .where(POLine.po_id.in_(open_pos), out > 0)
        .group_by(POLine.part_id))).all()}


async def _rep_purchase_list(db, org, df, dt, **kw):
    """What to buy. A product is short when what's on the shelf, minus what's already
    promised to a customer, falls below its minimum — reserved stock isn't really yours
    to sell. Anything already on order is netted off, so the same part isn't ordered
    twice while the first delivery is still in transit."""

    parts = (await db.execute(select(Part).where(
        Part.org_id == org, Part.active == True, stock_rows.TRACKED)  # noqa: E712
        .options(_NO_PHOTO))).scalars().all()
    levels = await _levels(db, org, kw)

    # what's already coming
    incoming = await _on_order(db, org, kw.get("location_id"))

    cols = ["Product", "SKU", "Available", "Reserved", "Free", "Min", "On order",
            "Suggest order", "Est. cost"]
    data = []
    for p in parts:
        avail = sum(s.qty_available or 0 for s in levels.get(p.id, []))
        res = sum(s.qty_reserved or 0 for s in levels.get(p.id, []))
        free = avail - res
        min_stock = p.min_stock or 0
        on_order = incoming.get(p.id, 0)
        shortfall = min_stock - free - on_order
        if shortfall <= 0:
            continue
        cost = _unit_cost(p)
        data.append([p.name, p.sku or "—", q2(avail), q2(res), q2(free), min_stock, q2(on_order),
                     q2(shortfall), q2(shortfall * cost)])
    data.sort(key=lambda r: -r[8])
    return cols, data


async def _rep_expiration(db, org, df, dt, **kw):
    """Batches by how close they are to expiring. Anything already past its date is
    reported as a negative day count rather than hidden — expired stock sitting on a
    shelf is exactly the thing this report exists to surface."""

    from backend.models import StockItemBatch, Warehouse
    whs = {w.id: w.name for w in (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org))).scalars().all()}
    rows = (await db.execute(select(StockItemBatch, Part).options(_NO_PHOTO)
        .join(Part, StockItemBatch.part_id == Part.id)
        .where(StockItemBatch.org_id == org,
               StockItemBatch.expiry_date.isnot(None),
               StockItemBatch.qty_remaining > 0, *_kw_stock(StockItemBatch, kw)))).all()

    today = await shop_today(db, org)
    cols = ["Product", "SKU", "Warehouse", "Qty left", "Expires", "Days left", "Status",
            "Value at risk"]
    data = []
    for b, p in rows:
        exp = b.expiry_date.date() if hasattr(b.expiry_date, "date") else b.expiry_date
        days = (exp - today).days
        status = "expired" if days < 0 else "expiring soon" if days <= 30 else "ok"
        cost = float(b.unit_cost or p.avg_cost or p.cost_price or 0)
        data.append([p.name, p.sku or "—", whs.get(b.warehouse_id, "—"),
                     q2(b.qty_remaining or 0), exp.isoformat(), days, status,
                     q2(float(b.qty_remaining or 0) * cost)])
    data.sort(key=lambda r: r[5])     # soonest (and most overdue) first
    return cols, data


async def _rep_payroll(db, org, df, dt, **kw):
    """Per-employee compensation earned in the window, straight from the payroll
    ledger: commissions, hourly wages (both the labour-hours and shop-attendance
    clocks post here), manual bonuses/penalties, and accrued base salary.
    E2: narrowed by location, role (position) and employee; `payroll_ids` is the caller's
    payroll scope (None = everyone)."""
    from backend.models import EmployeeBalanceLedger, PayrollRun, Role
    from backend.services.payroll_views import wage_in_period
    q = select(Employee).where(Employee.org_id == org, Employee.active == True)  # noqa: E712
    if kw.get("location_id"):
        # no home location = not tied to a branch, so they count in every branch's report
        q = q.where((Employee.location_id == kw["location_id"]) | Employee.location_id.is_(None))
    if kw.get("role_id"):
        q = q.where(Employee.role_id == kw["role_id"])
    if kw.get("employee_id"):
        q = q.where(Employee.id == kw["employee_id"])
    scope = kw.get("payroll_ids")
    emps = [e for e in (await db.execute(q)).scalars().all() if scope is None or e.id in scope]
    roles = {r.id: r.name for r in (await db.execute(
        select(Role).where(Role.org_id == org))).scalars().all()}
    # Pay goes in the period it was earned, as in Finance > Payroll and on the payslip, however late it
    # was approved: hourly wages by the days worked, a payroll run's lines by the run's last day.
    L = EmployeeBalanceLedger
    ps, pe = utc_to_wall(df, kw.get("tz")).date(), utc_to_wall(dt - timedelta(microseconds=1), kw.get("tz")).date()
    hourly, from_run = L.entry_type == "hourly_wage", func.coalesce(L.ref_type, "").in_(("payroll_run", "payroll_run_void"))
    led = list((await db.execute(select(L).where(
        L.org_id == org, ~hourly, ~from_run, L.created_at >= df, L.created_at < dt))).scalars())
    led += (await db.execute(select(L).where(L.org_id == org, from_run, L.ref_id.in_(
        select(PayrollRun.id).where(PayrollRun.org_id == org, PayrollRun.period_end >= ps,
                                    PayrollRun.period_end <= pe))))).scalars()
    led += [e for e in (await db.execute(select(L).where(L.org_id == org, hourly, ~from_run))).scalars()
            if wage_in_period(e.ref_id, utc_to_wall(e.created_at, kw.get("tz")), ps, pe)]
    agg = {}
    for e in led:
        a = agg.setdefault(e.employee_id, {"commission": 0.0, "hourly_wage": 0.0,
                                           "bonus": 0.0, "penalty": 0.0, "base": 0.0})
        amt = float(e.amount or 0)
        if e.entry_type in ("commission", "clawback"):
            a["commission"] += amt
        elif e.entry_type == "hourly_wage":
            a["hourly_wage"] += amt
        elif e.entry_type == "bonus":
            a["bonus"] += amt
        elif e.entry_type == "penalty":
            a["penalty"] += amt          # stored negative
        elif e.entry_type == "base":
            a["base"] += amt
    cols = ["Employee", "Position", "Commission", "Hourly", "Bonuses", "Penalties", "Base", "Total"]
    out = []
    for e in sorted(emps, key=lambda x: (x.name or "").lower()):
        a = agg.get(e.id, {"commission": 0.0, "hourly_wage": 0.0, "bonus": 0.0, "penalty": 0.0, "base": 0.0})
        penalty = abs(a["penalty"])
        total = a["commission"] + a["hourly_wage"] + a["bonus"] - penalty + a["base"]
        out.append([e.name, roles.get(e.role_id) or "—",
                    q2(a["commission"]), q2(a["hourly_wage"]),
                    q2(a["bonus"]), q2(penalty), q2(a["base"]), q2(total)])
    return cols, out


async def _rep_stock_valuation(db, org, df, dt, **kw):
    """The accountant's number: total on-hand stock value at batch-ledger cost (what the live FIFO
    cost layers hold — the same cost sales and write-offs draw), subtotalled per warehouse with a
    grand total that reconciles with the batch ledger. `assortment` lists every line; this rolls it
    up to what the whole inventory is worth right now."""
    from backend.models import Warehouse
    whs = {w.id: w.name for w in (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org, Warehouse.kind == "product",
        Warehouse.deleted_at.is_(None)))).scalars().all()}
    rows = (await db.execute(select(StockLevel, Part).options(_NO_PHOTO)
        .join(Part, StockLevel.part_id == Part.id)
        .where(Part.org_id == org, Part.active == True, *_kw_stock(StockLevel, kw)))).all()  # noqa: E712
    costs = await _value_costs(db, org, [p.id for _sl, p in rows], kw)
    agg = {}
    for sl, p in rows:
        avail = sl.qty_available or 0
        if avail <= 0:
            continue
        cost = costs[p.id] if p.id in costs else _unit_cost(p)
        a = agg.setdefault(sl.warehouse_id, {"skus": set(), "units": 0.0, "value": 0.0})
        a["skus"].add(p.id)
        a["units"] += avail
        a["value"] += avail * cost
    cols = ["Warehouse", "Distinct SKUs", "Units on hand", "Stock value (cost)"]
    data = [[whs.get(wid, "—"), len(a["skus"]), q2(a["units"]), q2(a["value"])] for wid, a in agg.items()]
    data.sort(key=lambda r: -r[3])
    if data:
        data.append(["TOTAL", sum(r[1] for r in data), q2(sum(r[2] for r in data)),
                     q2(sum(r[3] for r in data))])
    return cols, data


async def _rep_dead_stock(db, org, df, dt, **kw):
    """Money sitting still. On-hand parts with no sale/use in 90+ days (or never sold) —
    the tied-up cash you could free by clearing them. The inverse of the reorder list."""
    parts = (await db.execute(select(Part).where(
        Part.org_id == org, Part.active == True, stock_rows.TRACKED)  # noqa: E712
        .options(_NO_PHOTO))).scalars().all()
    levels = await _levels(db, org, kw)
    last = {}
    mv_rows = (await db.execute(
        select(StockMovement.part_id, func.max(StockMovement.created_at))
        .join(Part, StockMovement.part_id == Part.id)
        .where(Part.org_id == org, StockMovement.movement_type == "use", *_kw_stock(StockMovement, kw))
        .group_by(StockMovement.part_id))).all()
    for pid, ts in mv_rows:
        last[pid] = ts
    now = now_utc()
    cols = ["Product", "SKU", "On hand", "Unit cost", "Tied-up cash", "Last sold", "Days idle"]
    data = []
    for p in parts:
        avail = sum(s.qty_available or 0 for s in levels.get(p.id, []))
        if avail <= 0:
            continue
        ts = last.get(p.id)
        days = (now - ts).days if ts else None
        if days is not None and days < 90:
            continue
        cost = _unit_cost(p)
        data.append([p.name, p.sku or "—", q2(avail), q2(cost), q2(avail * cost), _local(ts, kw, "%Y-%m-%d") if ts else "never",
                     days if days is not None else "—"])
    data.sort(key=lambda r: -r[4])
    return cols, data


async def _rep_reorder_forecast(db, org, df, dt, **kw):
    """Velocity-based reordering. From 28-day sales/use, projects each moving part's
    days-of-cover and stockout date, then suggests an order quantity that covers the
    supplier's lead time plus a 14-day buffer — netting off what's already on order.
    Unlike the min-stock purchase list, this reacts to how fast things actually move."""
    WINDOW, COVER = 28, 14
    since = now_utc() - timedelta(days=WINDOW)
    vel = {pid: float(q or 0) for pid, q in (await db.execute(
        select(StockMovement.part_id, func.sum(func.abs(StockMovement.qty)))
        .join(Part, StockMovement.part_id == Part.id)
        .where(Part.org_id == org, StockMovement.movement_type == "use",
               StockMovement.created_at >= since, *_kw_stock(StockMovement, kw))
        .group_by(StockMovement.part_id))).all()}
    incoming = await _on_order(db, org, kw.get("location_id"))
    lead = {s.id: (s.lead_days or 0) for s in (await db.execute(
        select(Supplier).where(Supplier.org_id == org))).scalars().all()}
    parts = (await db.execute(select(Part).where(
        Part.org_id == org, Part.active == True, stock_rows.TRACKED)  # noqa: E712
        .options(_NO_PHOTO))).scalars().all()
    levels = await _levels(db, org, kw)
    cols = ["Product", "SKU", "Free", "Daily use", "Days left", "Stockout ~", "Lead days",
            "On order", "Suggest order", "Est. cost"]
    data = []
    for p in parts:
        daily = vel.get(p.id, 0) / WINDOW
        if daily <= 0:
            continue
        avail = sum(s.qty_available or 0 for s in levels.get(p.id, []))
        res = sum(s.qty_reserved or 0 for s in levels.get(p.id, []))
        free = avail - res
        ld = lead.get(p.default_supplier_id, 0)
        days_left = free / daily
        suggest = daily * (ld + COVER) - free - incoming.get(p.id, 0)
        if suggest <= 0:
            continue
        cost = _unit_cost(p)
        stockout = (now_utc() + timedelta(days=days_left)).strftime("%Y-%m-%d")
        data.append([p.name, p.sku or "—", q2(free), q2(daily), round(days_left, 1), stockout, ld, q2(incoming.get(p.id, 0)),
                     stock_rows.order_qty(p, suggest), q2(stock_rows.order_qty(p, suggest) * cost)])
    data.sort(key=lambda r: r[4])
    return cols, data


# Reports exposing sensitive figures need the matching permission on top of can_view_reports.
REPORT_PERMS = {
    "payroll": "can_view_payroll", "labor_cost": "can_view_payroll",
    "labor_utilization": "can_view_payroll", "labor_by_job": "can_view_payroll",   # labour cost = pay rates
    "wo_profit": ("can_see_profit", "can_view_purchase_price"),   # plain table: its cost column can't be hidden
    # A plain table can't have its cost columns removed per viewer, so it needs both rights.
    "dropped_jobs": ("can_see_profit", "can_view_purchase_price"),
    # P2-13: profit per job and per type; parts cost is a purchase price
    "lost_money_jobs": ("can_see_profit", "can_view_purchase_price"),
    "profit_by_type": ("can_see_profit", "can_view_purchase_price"),
    "cash_flow": "can_view_cashflow", "total_money": "can_view_balance",
    "payments_received": "can_view_finance",       # Home's Paid, payment by payment
    "stock_valuation": "can_view_purchase_price",
}


# Downloading these as a file needs its own right on top of seeing them.
EXPORT_PERMS = {
    "sold_products": "can_export_sales", "provided_services": "can_export_sales",
    "payroll": "can_export_payroll", "labor_cost": "can_export_payroll",
    "labor_utilization": "can_export_payroll", "labor_by_job": "can_export_payroll",
}


async def _assert_report_access(db, current, report_key: str, export: bool = False) -> None:
    from backend.services.auth import assert_perm
    await assert_perm(db, current, "can_view_reports")
    need = REPORT_PERMS.get(report_key) or ()
    for perm in ((need,) if isinstance(need, str) else need):
        await assert_perm(db, current, perm)
    if export and report_key in EXPORT_PERMS:
        await assert_perm(db, current, EXPORT_PERMS[report_key])
    if report_key in SHOPWIDE_LIMITED_REPORTS:    # B-06: no per-person version → refuse a scoped role
        await _assert_not_shopwide_limited(db, current)
    # rp01: a role can be limited to some reports (the role's Reports list). Reports kept off the
    # list (NOT_IN_CATALOG, the activity log) follow their own rights instead.
    if report_key in REPORTS and report_key not in NOT_IN_CATALOG:
        from backend.services.role_limits import REPORT_REFUSED, allowed_report_keys
        allowed = await allowed_report_keys(db, current)
        if allowed is not None and report_key not in allowed:
            from fastapi import HTTPException
            raise HTTPException(403, REPORT_REFUSED)


PAYROLL_REPORTS = {"payroll", "labor_cost", "labor_utilization", "labor_by_job"}


# Final review SEC-04: report rows are plain lists, so the cost-redaction middleware (which strips
# fields by name) never sees them and the XLSX/CSV exports skip it altogether. Instead each report
# names its cost- and profit-bearing columns here, and _redact_columns drops the ones the viewer may
# not see before the screen, the XLSX or the CSV is built: one rule for all three.
_COST = ("can_view_purchase_price",)
_PROFIT = ("can_see_profit",)
_MARKUP = ("can_see_profit", "can_view_purchase_price")      # profit ÷ cost: reveals the cost
COLUMN_PERMS: dict[str, dict[str, tuple]] = {
    "technicians":       {"Profit": _PROFIT},
    "provided_services": {"Cost": _COST, "Gross profit": _PROFIT, "Markup %": _MARKUP},
    "sold_products":     {"Cost": _COST, "Gross profit": _PROFIT, "Markup %": _MARKUP},
    "stock_levels":      {"Value (cost)": _COST},
    "assortment":        {"Unit cost": _COST, "Value": _COST},
    "purchase_list":     {"Est. cost": _COST},
    "reorder_forecast":  {"Est. cost": _COST},
    "dead_stock":        {"Unit cost": _COST, "Tied-up cash": _COST},
    "expiration":        {"Value at risk": _COST},
    # gated as a whole by REPORT_PERMS, listed so a later loosening can't leak them
    "wo_profit":         {"Cost": _COST, "Gross profit": _PROFIT, "Markup %": _MARKUP},
    "dropped_jobs":      {"Parts cost": _COST, "Labour cost": _COST, "Commission": _COST, "Profit": _PROFIT},
    "stock_valuation":   {"Stock value (cost)": _COST},
    "lost_money_jobs":   {"Parts cost": _COST, "Labour cost": _COST, "Commission": _COST, "Profit": _PROFIT},
    "profit_by_type":    {"Parts cost": _COST, "Labour cost": _COST, "Commission": _COST, "Profit": _PROFIT,
                          "Avg profit per job": _PROFIT, "Lost money": _PROFIT},
}


async def _redact_columns(db, current, report_key: str, cols: list, rows: list) -> tuple[list, list]:
    """Drop the columns of `report_key` that need a permission the caller lacks."""
    need = COLUMN_PERMS.get(report_key)
    if not need:
        return cols, rows
    from backend.services.auth import has_perm
    held: dict[str, bool] = {}
    drop = set()
    for i, col in enumerate(cols):
        for perm in need.get(col, ()):
            if perm not in held:
                held[perm] = await has_perm(db, current, perm)
            if not held[perm]:
                drop.add(i)
    if not drop:
        return cols, rows
    keep = [i for i in range(len(cols)) if i not in drop]
    return ([cols[i] for i in keep],
            [[r[i] for i in keep if i < len(r)] if isinstance(r, (list, tuple)) else r for r in rows])


async def _build_report(db, current, report_key: str, location_id, role_id, employee_id,
                        filters, date_from, date_to):
    """Run a report for the screen or an export: scope, shop day, builder, column redaction."""
    _tab, _title, builder = REPORTS[report_key]
    location_id = await _scoped_location(db, current, location_id)
    tz = await shop_tzname(db, current.org_id, location_id)
    df, dt = _report_window(date_from, date_to, tz)
    df = await _report_from(db, current, report_key, df)
    cols, rows = await builder(db, current.org_id, df, dt, tz=tz,
                               **await _builder_kw(db, current, report_key, location_id, role_id, employee_id, filters))
    cols, rows = await _redact_columns(db, current, report_key, cols, rows)
    return df, dt, cols, rows


class ReportFilters:
    """Optional report filters; each builder reads only the ones it understands, unknown values
    are dropped. movement: product turnover (with | without | all); hide_zero: closed jobs;
    type_id / status: unsuccessful jobs; basis: BASIS_REPORTS, which day puts a job in the period."""
    def __init__(self, basis: Optional[str] = Query(None, pattern="^(created|earned)$"),
                 movement: Optional[str] = Query(None), hide_zero: Optional[str] = Query(None, max_length=10),
                 type_id: Optional[str] = Query(None, max_length=64),
                 status: Optional[str] = Query(None, max_length=60)):
        self.kw = {k: v for k, v in {
            "movement": movement if movement in ("with", "without", "all") else None,
            "hide_zero": (hide_zero or "").lower() in ("1", "true", "yes", "on"),
            "type_id": type_id, "status": status, "basis": basis}.items() if v}


# Reports that can go by the day a job was earned instead of the day it came in, so a figure on Home
# opens a report that adds up to it. What the period means is returned with the rows and printed
# under an export's title.
BASIS_REPORTS = {
    "provided_services": ("Work orders taken in during these dates that are ready or closed, and counter sales.",
                          "Work orders closed or first billed in these dates, whichever came first, after refunds "
                          "and credit notes. Counter sales are not included."),
    "technicians": ("Work orders taken in during these dates, credited line by line to whoever did the work.",
                    "Work orders closed or first billed in these dates, whichever came first, under the person "
                    "each one is assigned to."),
}
BASIS_REPORTS["sold_products"] = BASIS_REPORTS["provided_services"]


def _basis(report_key: str, filters) -> dict:
    """{"basis", "basis_note"} of a report that has a choice, else nothing."""
    if report_key not in BASIS_REPORTS:
        return {}
    basis = filters.kw.get("basis", "created")
    return {"basis": basis, "basis_note": BASIS_REPORTS[report_key][basis == "earned"]}


async def _builder_kw(db, current, report_key: str, location_id, role_id, employee_id,
                      filters: Optional[ReportFilters] = None) -> dict:
    """Extra builder arguments: the branch, plus (payroll reports) the role/employee filters and
    the caller's payroll scope, so the screen, the run and every export show the same rows."""
    from backend.services import scoping, warehouses
    # SEC-04: inventory reports cover only the warehouses the caller reaches.
    # B-06: order-based reports cover only the jobs/contacts the caller's role may see.
    kw = {"location_id": location_id, "reach": await warehouses.reach(db, current),
          "scope": await scoping.scope_for(db, current),
          **(filters.kw if filters else {})}
    if report_key == "activity_log":
        from backend.services import scoping
        from backend.services.auth import has_perm
        kw.update(access=await scoping.scope_for(db, current),
                  may_leads=await has_perm(db, current, "can_view_leads"),
                  viewer=current)   # M-96: audit-log location scope + pay redaction need the viewer
    if report_key in PAYROLL_REPORTS:
        from backend.services.payroll_views import assert_payroll_scope, payroll_scope_ids
        if employee_id:
            await assert_payroll_scope(db, current, employee_id)
        kw.update(role_id=role_id, employee_id=employee_id,
                  payroll_ids=await payroll_scope_ids(db, current))
    return kw


async def _report_from(db, current, report_key: str, df):
    """The cash flow starts no earlier than today for a role without "any period"."""
    if report_key != "cash_flow":
        return df
    from backend.routers.cash import cash_flow_floor
    since = await cash_flow_floor(db, current)
    return max(df, since) if since else df


REPORTS = {
    "payroll":          ("Finance", "Payroll summary", _rep_payroll),
    "wo_created":       ("Work orders", "Work orders created", _rep_work_orders_created),
    "labor_utilization":("Labor", "Technician utilization", _rep_labor_utilization),
    "labor_efficiency": ("Labor", "Labor efficiency (booked vs actual)", _rep_labor_efficiency),
    "labor_by_job":     ("Labor", "Labor by work order", _rep_labor_by_job),
    "labor_cost":       ("Labor", "Labor cost summary", _rep_labor_cost),
    "wo_closed":        ("Work orders", "Work orders closed", _rep_work_orders_closed),
    "wo_profit":        ("Finance", "Work orders profit", _rep_wo_profit),
    "lead_sources":     ("Customers", "Revenue by lead source", _rep_lead_source_revenue),
    "cancellations":    ("Work orders", "Cancellations by reason", _rep_cancellations),
    "dropped_jobs":     ("Finance", "Dropped work orders", _rep_dropped_jobs),
    "lost_money_jobs":  ("Finance", "Work orders that lost money", _rep_lost_money_jobs),
    "profit_by_type":   ("Finance", "Most profitable repair types", _rep_profit_by_type),
    "technicians":      ("Work orders", "Technician performance", _rep_technicians),
    "provided_services":("Assortment", "Services provided", _rep_provided_services),
    "sold_products":    ("Assortment", "Products sold", _rep_sold_products),
    "cash_flow":        ("Finance", "Cash flow statement", _rep_cash_flow),
    "total_money":      ("Finance", "Total money (accounts)", _rep_total_money),
    "payments_received":("Finance", "Payments received", _rep_payments_received),
    "product_turnover": ("Inventory", "Product turnover", _rep_product_turnover),
    "inventory_writeoffs":("Inventory", "Inventory write-offs", _rep_inventory_writeoffs),
    "stock_levels":     ("Inventory", "Stock levels", _rep_stock_levels),
    "stock_valuation":  ("Inventory", "Stock valuation (by warehouse)", _rep_stock_valuation),
    "assortment":       ("Inventory", "Assortment by warehouse", _rep_assortment),
    "purchase_list":    ("Inventory", "Purchase list (what to buy)", _rep_purchase_list),
    "reorder_forecast": ("Inventory", "Reorder forecast (velocity)", _rep_reorder_forecast),
    "dead_stock":       ("Inventory", "Dead and slow stock", _rep_dead_stock),
    "expiration":       ("Inventory", "Expiring stock", _rep_expiration),
    "activity_log":     ("Activity log", "Activity log", _rep_activity_log),
}


# Reports that still run and export (their links keep working) but live on another screen, not in
# the Reports list: the activity log is the "All changes" part of the menu's Activity log page.
NOT_IN_CATALOG = {"activity_log"}


# rp01: the other pages on Reports (its tabs beside the report list). Each has its own key on a
# role's Reports list, so a role limited to some reports can be given them or not, one by one.
# Checked on their routes with role_limits.assert_report_allowed / report_allowed.
REPORT_PAGES_GROUP = "More on Reports"
REPORT_PAGES: dict[str, str] = {
    "summary":            "Summary figures",          # the tiles at the top (/reports/dashboard)
    "total_profit":       "Total profit",             # /reports/total-profit (+ .csv)
    "wo_profitability":   "Work order profitability", # /reports/job-profitability
    "custom_reports":     "Custom reports",           # /custom-reports/*
    "business_analytics": "Business and analytics",   # /analytics/*
    "marketing":          "Marketing",                # /marketing/report
    "insights":           "Insights",                 # /reports/insights/*
    "feedback":           "Feedback",                 # /feedback/list
}


def catalog_keys() -> list[str]:
    """Every key a role's Reports list can hold: the catalog reports, then the report pages."""
    return [k for k in REPORTS if k not in NOT_IN_CATALOG] + list(REPORT_PAGES)


async def _can_run(db, current, key: str) -> bool:
    """The rights a catalog report needs on top of being on the role's list (REPORT_PERMS)."""
    from backend.services.auth import has_perm
    need = REPORT_PERMS.get(key) or ()
    for perm in ((need,) if isinstance(need, str) else need):
        if not await has_perm(db, current, perm):
            return False
    return True


@router.get("/catalog")
async def report_catalog(db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(get_current_employee)):
    """The Reports screen and the role editor's Reports list.

    - tabs: the reports the caller can open, grouped by tab: on their role's list (rp01) and with
      the rights each needs (REPORT_PERMS), so the screen never opens on one it can't run.
    - pages: the report pages (REPORT_PAGES) on the caller's role's list.
    - choices: what the caller may put on a role's Reports list (the role editor), grouped like
      the screen with the report pages last: every report on their own list, whatever rights each
      report also needs (those rights are given separately)."""
    from backend.services import scoping
    from backend.services.role_limits import allowed_report_keys
    allowed = await allowed_report_keys(db, current)
    # B-06: a role that sees only its own jobs/contacts can't open the shop-wide money/customer
    # reports, so the screen never offers them (the role editor's `choices` still lists them).
    limited = _scope_limited(await scoping.scope_for(db, current))

    def on_list(key):
        return allowed is None or key in allowed
    tabs, choices = {}, {}
    for key, (tab, title, _) in REPORTS.items():
        if key in NOT_IN_CATALOG or not on_list(key):
            continue
        choices.setdefault(tab, []).append({"key": key, "title": title})
        if (limited and key in SHOPWIDE_LIMITED_REPORTS) or not await _can_run(db, current, key):
            continue
        tabs.setdefault(tab, []).append({"key": key, "title": title})
    pages = [k for k in REPORT_PAGES if on_list(k) and not (limited and k in SHOPWIDE_LIMITED_PAGES)]
    if pages:
        choices[REPORT_PAGES_GROUP] = [{"key": k, "title": REPORT_PAGES[k]} for k in pages]
    return {"tabs": [{"name": t, "reports": r} for t, r in tabs.items()],
            "pages": pages,
            "choices": [{"name": t, "reports": r} for t, r in choices.items()]}


@router.get("/run/{report_key}")
async def run_report(
    report_key: str,
    date_from: str = Query(None),
    date_to: str = Query(None),
    location_id: str = Query(None),           # build 141: scope order-based reports to a branch
    role_id: str = Query(None),               # E2: payroll reports — one role (position)
    employee_id: str = Query(None),           # E2: payroll reports — one employee
    filters: ReportFilters = Depends(),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _assert_report_access(db, current, report_key)
    if report_key not in REPORTS:
        from fastapi import HTTPException
        raise HTTPException(404, "Unknown report")
    tab, title, _builder = REPORTS[report_key]
    _df, _dt, cols, rows = await _build_report(db, current, report_key, location_id, role_id, employee_id,
                                               filters, date_from, date_to)
    return {"key": report_key, "title": title, "tab": tab,
            "columns": cols, "rows": rows, "row_count": len(rows), **_basis(report_key, filters),
            **({"total": q2(sum(r[-1] for r in rows))} if report_key == "payments_received" else {})}


@router.get("/export/{report_key}")
async def export_report(
    report_key: str,
    date_from: str = Query(None),
    date_to: str = Query(None),
    location_id: str = Query(None),
    role_id: str = Query(None),
    employee_id: str = Query(None),
    filters: ReportFilters = Depends(),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Stream the report as a styled .xlsx (Orderry: export carries the full data)."""
    await _assert_report_access(db, current, report_key, export=True)
    if report_key not in REPORTS:
        from fastapi import HTTPException
        raise HTTPException(404, "Unknown report")
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    tab, title, _builder = REPORTS[report_key]
    df, dt, cols, rows = await _build_report(db, current, report_key, location_id, role_id, employee_id,
                                             filters, date_from, date_to)

    def _write():
        """PERF-12: a write-only workbook streams each row to disk as it is appended (a normal one
        keeps a cell object per value), and the file is a spooled temp file, not a BytesIO."""
        import tempfile

        from openpyxl.cell import WriteOnlyCell
        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet(title[:31])
        for i, col in enumerate(cols, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(14, len(str(col)) + 4)
        head_fill = PatternFill("solid", fgColor="4F8EF7")
        head_font = Font(bold=True, color="FFFFFF")
        top = WriteOnlyCell(ws, value=title)
        top.font = Font(bold=True, size=14)
        ws.append([top])
        ws.append([f"{df.strftime('%Y-%m-%d')} → {dt.strftime('%Y-%m-%d')}"])
        ws.append([_basis(report_key, filters)["basis_note"]] if filters.kw.get("basis") == "earned"
                  and report_key in BASIS_REPORTS else [])
        head = []
        for col in cols:
            cell = WriteOnlyCell(ws, value=col)
            cell.fill, cell.font, cell.alignment = head_fill, head_font, Alignment(horizontal="center")
            head.append(cell)
        ws.append(head)
        for r in rows:
            ws.append(safe_row(r))
        out = tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024)
        wb.save(out)
        out.seek(0)
        return out

    out = await asyncio.to_thread(_write)
    fname = f"{report_key}_{df.strftime('%Y%m%d')}_{dt.strftime('%Y%m%d')}.xlsx"
    return StreamingResponse(
        _file_chunks(out), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})


def _file_chunks(f, size: int = 64 * 1024):
    """Hand a file to the client in pieces, closing (and so deleting) it at the end."""
    try:
        while True:
            chunk = f.read(size)
            if not chunk:
                break
            yield chunk
    finally:
        f.close()


def _csv_chunks(cols, rows, every: int = 500):
    """CSV text in pieces of `every` rows (PERF-12: never the whole file as one string)."""
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for i, r in enumerate(rows, 1):
        w.writerow(safe_row(r))
        if i % every == 0:
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
    yield buf.getvalue()


@router.get("/export-csv/{report_key}")
async def export_report_csv(
    report_key: str,
    date_from: str = Query(None),
    date_to: str = Query(None),
    location_id: str = Query(None),
    role_id: str = Query(None),
    employee_id: str = Query(None),
    filters: ReportFilters = Depends(),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Stream any registered report as CSV (BI-friendly, opens anywhere)."""
    await _assert_report_access(db, current, report_key, export=True)
    if report_key not in REPORTS:
        from fastapi import HTTPException
        raise HTTPException(404, "Unknown report")
    df, dt, cols, rows = await _build_report(db, current, report_key, location_id, role_id, employee_id,
                                             filters, date_from, date_to)
    fname = f"{report_key}_{df.strftime('%Y%m%d')}_{dt.strftime('%Y%m%d')}.csv"
    return StreamingResponse(_csv_chunks(cols, rows), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})


def _home_key(db, name: str, oid: str, places, scope, *extra) -> tuple:
    """(in-process key, Redis key) for a Home payload. Everything that changes the figures is in it:
    the branches (services/home.places_for), whose jobs the role sees and which statuses are hidden from it, and the cashboxes
    it may use (balances are summed over those). Two callers share an entry only when all of them
    are the same; what money each may see is decided after the cache."""
    import hashlib
    import json

    from backend.services.scoping import session_allowed_accounts
    accounts = session_allowed_accounts(db)
    parts = [places, scope.employee_id if (scope.own_orders or scope.own_contacts) else None,
             scope.own_orders, scope.own_contacts, sorted(scope.hidden_statuses),
             None if scope.locations is None else sorted(scope.locations),
             None if accounts is None else sorted(accounts), *extra]
    tag = hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:24]
    return (name, oid, tag), f"{name}:{oid}:{tag}"


async def _home_scope(db, current):
    """(scope, conditions on Order) of the jobs Home counts for this caller: exactly the ones its
    work-order list shows, which goes by the role even for an owner who was given one."""
    from backend.services import scoping
    scope = scoping.scope_of_role(await scoping.role_for(db, current), current.id)
    return scope, scoping.order_conds(scope)


async def _home_cached(db, oid: str, keys: tuple, build):
    """A Home payload from the short cache, or `await build()` put in it."""
    from backend.config import settings
    ttl = int(getattr(settings, "HOME_DASHBOARD_CACHE_S", 0) or 0)
    ckey, rkey = keys
    out = await _dash_get(oid, key=ckey, redis_key=rkey) if ttl > 0 else None
    if out is None:
        out = {**await build(), "checked_at": utc_iso(now_utc())}
        if ttl > 0:
            await _dash_put(oid, out, key=ckey, redis_key=rkey, ttl=ttl)
    return out


@router.get("/company-dashboard")
async def company_dashboard(
    location_id: Optional[str] = None,        # build 137: scope the dashboard to one branch
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Rich 'My company' dashboard matching Orderry: today metrics, status mix,
    orders-by-assignee, account balances, and monthly KPIs. Optionally scoped to a
    single location via ?location_id=.

    PERF-07: the figures are the same for everyone with the same reach who opens Home in this shop,
    so they are kept for HOME_DASHBOARD_CACHE_S seconds (Redis when set, so every worker shares
    them); what money a caller may see is decided per request, after the cache."""
    oid = current.org_id
    places = await places_for(db, current, location_id)
    # QA 21 Dec 2026 (M3): a role that sees only its own jobs (or not every status) counts only the
    # jobs its work-order list shows, and its workload holds no one else's.
    scope, job_conds = await _home_scope(db, current)
    out = await _home_cached(db, oid, _home_key(db, "home", oid, places, scope),
                             lambda: _company_figures(db, oid, places, job_conds))

    # Money on Home follows the role: balances need "see balance", takings and amounts owed
    # need finance access. Counts stay visible to everyone (the work-order list has no right).
    # Owner 2026-12-18: a tile's figure is also sent only to someone who may open the page the
    # tile links to — Sales today opens Reports (can_view_reports), To collect opens Invoices
    # (can_view_invoices), In your accounts opens Finance (can_view_finance).
    may = await _perm_set(db, current, ("can_view_finance", "can_view_balance", "can_view_reports",
                                        "can_view_invoices"))
    # B-06: shop-wide money (sales today, to-collect, account balances, monthly revenue) can't be
    # attributed to one person, so a role that sees only its own work gets none of it even when it
    # holds finance perms — its job counts above are already its own. (The dedicated Finance/P&L
    # pages are a separate surface, governed by finance perms, and are left alone.)
    see_fin = may["can_view_finance"] and not _scope_limited(scope)
    see_bal = see_fin and may["can_view_balance"]
    see_sales = see_fin and may["can_view_reports"]
    see_owed = see_fin and may["can_view_invoices"]
    # contact balances belong to no branch: they are the whole shop's, not a branch-limited role's
    see_books = see_fin and scope.locations is None
    hide = {"today": (("paid", "refunds", "cash_collected") if not see_fin else ())
                     + (("revenue", "net_sales") if not see_sales else ()),
            "kpis": (("ar", "ap") if not see_books else ())
                    + (("receivables", "outstanding") if not see_owed else ())
                    + (("total_money", "cash", "cashless", "unconverted") if not see_bal else ()),
            "monthly": ("revenue", "paid", "cash_collected", "net_sales", "avg_work_order") if not see_fin else ()}
    out = {k: ({f: (None if f in hide.get(k, ()) else v) for f, v in val.items()} if isinstance(val, dict) else val)
           for k, val in out.items()}
    out["covers"] = ("own" if scope.own_orders else "branches" if isinstance(places, list)
                     else "branch" if places else "shop")
    out["reports"] = await _home_reports(db, current, may, _scope_limited(scope))
    return out


async def _home_reports(db, current, may: dict, limited: bool) -> list:
    """The reports Home's numbers open, as far as this person may open them: the reports right, the
    report's own right, the role's Reports list and, for shop-wide ones, a role that isn't limited
    to its own work. The plan isn't looked at (the app knows it)."""
    if not may["can_view_reports"]:
        return []
    from backend.services.role_limits import allowed_report_keys
    allowed = await allowed_report_keys(db, current)
    ok = {"wo_created": True, "wo_closed": True,
          "payments_received": may["can_view_finance"] and not limited,
          "total_money": may["can_view_balance"], "total_profit": not limited,
          "business_analytics": not limited, "feedback": True}
    return [k for k, yes in ok.items() if yes and (allowed is None or k in allowed)]


async def _perm_set(db, current: Employee, codes: tuple) -> dict:
    """has_perm for several codes at once: the owner check and the role are read once, not per
    code (Home's statement budget, PERF-07). Same rule as services/auth.has_perm."""
    from backend.services.auth import is_shop_owner
    if getattr(current, "api_key_id", None) and not getattr(current, "id", None):
        return dict.fromkeys(codes, False)
    if await is_shop_owner(db, current):
        return dict.fromkeys(codes, True)
    if not current.role_id:
        return dict.fromkeys(codes, False)
    from backend.models import Role
    from backend.services.permissions import role_allows
    role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()
    return {c: bool(role) and role_allows(role, c) for c in codes}


async def _company_figures(db, oid: str, places=None, job_conds: list = ()) -> dict:
    """Home's figures for the whole shop, one branch (`places` an id) or several (a list), before any
    role hides money. `job_conds` narrows the jobs to those the caller's role may see
    (scoping.order_conds)."""
    from backend.models import Account, Appointment, OrderStatus
    from backend.services.dates import wall_now_for
    from backend.services.quick_filters import OPEN_GROUPS, booked_today, is_due_today, is_late
    at = await wall_now_for(db, oid)
    # today and this month start on the branch's clock when one is chosen, else the shop's: the same
    # days as that branch's (or the shop's) reports
    tz = await shop_tzname(db, oid, places) if isinstance(places, str) else at.shop_tz
    today = today_in(tz)
    today0, tonight = day_start_utc(today, tz), last_moment(today, tz)
    month0 = day_start_utc(today.replace(day=1), tz)

    # Everything below is aggregated in the database, per person and status (a shop has a handful):
    # Home used to load every work order the shop ever had, and ten opens on a 30k-order shop took
    # both workers to 4.8 GB. The status groups are applied to those few rows in Python. An archived
    # job is in no list, so no figure counts it.
    scope = [Order.org_id == oid, Order.is_estimate == False, Order.archived == False,  # noqa: E712
             *at_places(Order.location_id, places), *job_conds]
    statuses = (await db.execute(select(OrderStatus.key, OrderStatus.status_group, OrderStatus.name).where(
        OrderStatus.org_id == oid, OrderStatus.record_type == "work_order"))).all()
    grp = {s.key: s.status_group for s in statuses}
    # the shop's dropped keys (revenue.dropped_keys), read once here for every figure below
    dropped = {k for k, g in grp.items() if g == "dropped"}

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    # open = as on the work orders page (quick_filters): an open stage and no closing day
    live = Order.closed_at.is_(None)
    in_month = (Order.closed_at >= month0) & (Order.closed_at <= tonight)
    rows = (await db.execute(select(
        Order.assigned_to_id, Employee.name.label("who"), Order.status,
        n_if(live).label("open"),
        n_if(live & (Order.priority >= 1)).label("urgent"),
        n_if(live & is_late(at)).label("late"),      # late on each branch's own clock, as the Late filter
        n_if(live & is_due_today(at)).label("due"),
        n_if((Order.created_at >= today0) & (Order.created_at <= tonight)).label("made_today"),
        n_if((Order.created_at >= month0) & (Order.created_at <= tonight)).label("made_month"),
        n_if(in_month).label("closed_month"),
    ).select_from(Order).outerjoin(Employee, Employee.id == Order.assigned_to_id)
        .where(*scope).group_by(Order.assigned_to_id, Employee.name, Order.status))).all()

    wo_today = sum(r.made_today for r in rows)
    wo_month = sum(r.made_month for r in rows)
    # finished this month: by the day the job closed, whenever it came in; a dropped job isn't finished
    dropped_month = sum(r.closed_month for r in rows if r.status in dropped)
    won_month = sum(r.closed_month for r in rows) - dropped_month

    blank = {"open": 0, **dict.fromkeys(OPEN_GROUPS, 0), "overdue": 0, "due_today": 0}
    jobs = {**blank, "urgent": 0, "unassigned": 0}
    load: dict = {}
    for r in rows:
        g = grp.get(r.status, "new")           # a status the shop no longer has shows in New
        if g not in OPEN_GROUPS or not r.open:
            continue
        mine = load.setdefault(r.assigned_to_id, {
            "employee_id": r.assigned_to_id, "name": r.who or "Unassigned", **blank})
        for box in (jobs, mine):
            box["open"] += r.open
            box[g] += r.open
            box["overdue"] += r.late
            box["due_today"] += r.due
        jobs["urgent"] += r.urgent
        if r.assigned_to_id is None:
            jobs["unassigned"] += r.open
    workload = sorted(load.values(), key=lambda w: (-w["open"], w["employee_id"] is None, w["name"]))
    for box in (jobs, *workload):
        box["waiting"] = box.pop("pending")
    waiting = [s.name for s in statuses if s.status_group == "pending"]
    jobs["waiting_label"] = waiting[0] if len(waiting) == 1 else "Waiting"

    # Two different measures, both labelled (services/revenue): "revenue" is net sales (ex tax,
    # after returns — the same figure as the dashboard, finance summary and P&L); "paid" is the
    # money that came in ("Paid today"), with refunds and cash_collected beside it. Today and this
    # month are read in one pass.
    windows = [(today0, tonight), (month0, tonight)]
    cash_today, cash_month = await money_rules.cash_collected_windows(db, oid, windows, places)
    month_jobs: dict = {}
    sales_today, sales_month = (w["revenue"] for w in await money_rules.net_sales_windows(
        db, oid, windows, places, dropped=dropped, jobs=[{}, month_jobs]))
    receivables = await money_rules.receivables(db, oid, places, dropped=dropped, job_conds=job_conds)

    booked = (await db.execute(select(func.count()).select_from(Appointment).where(
        Appointment.org_id == oid, booked_today(at),
        *at_places(Appointment.location_id, places, or_none=True)))).scalar() or 0

    # accounts (cash vs cashless), and Build 124's true A/R and A/P from the unified ledger's
    # running balances (ar = what clients owe us, the positive contact balances; ap = what we owe
    # suppliers), summed in the database in one statement
    from backend.models import Client, Supplier
    acct = [Account.org_id == oid, Account.active == True]  # noqa: E712
    from backend.services.scoping import session_allowed_accounts
    _allowed = session_allowed_accounts(db)   # SEC-02 (re-review N3): only this role's cashboxes
    if _allowed is not None:
        acct.append(Account.id.in_(sorted(_allowed)))
    ar_q = select(func.coalesce(func.sum(Client.balance), 0)).where(
        Client.org_id == oid, Client.balance > 0).scalar_subquery()
    ap_q = select(func.coalesce(func.sum(Supplier.balance), 0)).where(
        Supplier.org_id == oid, Supplier.balance > 0).scalar_subquery()
    # QA 12-13 bug 22: tills summed per currency in the database (A/R and A/P ride along in the same
    # statement), then each foreign currency converted with its stored rate; one with no rate is
    # listed apart (`unconverted`), never added 1:1. The registry is read only if a till has a
    # currency of its own.
    groups = (await db.execute(
        select(Account.payment_option, Account.currency_code,
               func.coalesce(func.sum(Account.balance), 0), ar_q, ap_q).where(*acct)
        .group_by(Account.payment_option, Account.currency_code))).all()
    if groups:
        ar, ap = float(groups[0][3] or 0), float(groups[0][4] or 0)
    else:
        ar, ap = (float(x or 0) for x in (await db.execute(select(ar_q, ap_q))).one())
    base, rates = (await home_rates(db, oid)) if any(g[1] for g in groups) else ("", {})
    cash_bal = cashless_bal = 0.0
    unconverted: dict = {}
    for option, code, total, _ar, _ap in groups:
        home = to_home(total, code, base, rates)
        if home is None:
            unconverted[code.upper()] = unconverted.get(code.upper(), 0.0) + float(total or 0)
        elif option == "cash":
            cash_bal += float(home)
        else:
            cashless_bal += float(home)

    # RPT-08: the average job finished THIS MONTH (it averaged every closed job ever): the jobs
    # earned this month, ex tax after refunds and credit notes, dropped jobs left out — the same
    # jobs and figures as this month's revenue above (services/revenue)
    finished = [f["revenue"] for f in month_jobs.values() if not f["dropped"]]
    avg_wo = q2(sum(finished) / len(finished)) if finished else 0
    ended = won_month + dropped_month
    conversion = round(won_month / ended * 100, 0) if ended else None

    return {
        "today": {
            "work_orders": wo_today,
            "revenue": sales_today,                     # net sales, ex tax
            "paid": cash_today["in"],                   # money in ("Paid today")
            "refunds": cash_today["refunds"],
            "cash_collected": cash_today["net"],        # in − refunds
            "net_sales": sales_today,                   # revenue, ex tax
        },
        "kpis": {
            "new": jobs["new"], "urgent": jobs["urgent"], "overdue": jobs["overdue"],
            "receivables": receivables,
            "outstanding": receivables,                 # same figure as Reports/Finance
            # client balances from the contact ledger — a different measure from receivables
            "ar": q2(float(ar)), "ap": q2(float(ap)),
            "total_money": q2(cash_bal + cashless_bal),
            "cash": q2(cash_bal), "cashless": q2(cashless_bal),
            # foreign tills with no exchange rate, in their own currency, left out of the figures above
            "unconverted": [{"code": c, "amount": q2(v)} for c, v in sorted(unconverted.items())],
        },
        "jobs": jobs,
        "workload": workload,
        "appointments": {"today": booked},
        # the same stages and people in their older shapes
        "status_mix": [{"group": g, "count": n} for g in OPEN_GROUPS
                       if (n := jobs["waiting" if g == "pending" else g])],
        "by_assignee": [{"name": w["name"], "new": w["new"], "in_progress": w["open"] - w["new"],
                         "total": w["open"]} for w in workload][:8],
        "monthly": {
            "work_orders_created": wo_month,
            "work_orders_won": won_month,
            "revenue": sales_month,                     # net sales, ex tax
            "paid": cash_month["in"],                   # money in ("Paid")
            "cash_collected": cash_month["net"],
            "net_sales": sales_month,
            "conversion": conversion,
            "avg_work_order": avg_wo,
        },
    }


# ══════════════════════════════════════════════════════════════════════════
#  Build 144bf — Job Profitability report (Reports only; read-only).
#  Margin per closed work order = revenue − parts cost (FIFO/avg, already
#  stamped on the line) − labour cost (Σ TimeEntry duration × snapshot rate,
#  timer AND manual). Rolled up per location. No schema, no WO-page changes.
# ══════════════════════════════════════════════════════════════════════════


async def _scoped_location(db, current, location_id):
    """The branch a report or dashboard may cover for this caller. A role limited to some
    locations can only ask for one of them, and with no choice gets its only branch (or is
    told to pick one) instead of the whole shop's figures."""
    from fastapi import HTTPException

    from backend.services.auth import check_location_access
    role = await _caller_role(db, current)
    if role is None:
        return location_id
    allow = _allowed_location_ids(role)
    _require_some(allow)            # "selected" with none ticked: no location, never all of them
    if location_id:
        await check_location_access(db, current, location_id)
        return location_id
    if allow is None:
        return None
    if len(allow) == 1:
        return next(iter(allow))
    raise HTTPException(403, "Choose one of your locations to see this report")


def _allowed_location_ids(role):
    """The location-id allowlist of a scoped role, or None = all. "Selected" with none ticked (or
    an unreadable list) is an EMPTY set: no location, never "all" (callers use _require_some)."""
    if not role or (getattr(role, "location_scope", None) or "all") != "selected":
        return None
    import json as _j
    try:
        ids = _j.loads(role.location_ids or "[]")
    except Exception:
        return set()
    return {i for i in ids if isinstance(i, str) and i} if isinstance(ids, list) else set()


def job_number_key(number):
    """Sort key for job numbers: digit runs compared as numbers, so WO-9 comes before WO-10 when a
    numbering pattern isn't zero-padded."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", number or "")]


@router.get("/job-profitability", dependencies=[Depends(report_allowed("wo_profitability"))])
async def job_profitability(
    from_: Optional[str] = None,
    to: Optional[str] = None,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_cashflow")),
):
    """Profit per successful job closed in the period (dropped jobs are left out — see Total
    profit). The figures come from services/profit.job_figures, the same as every profit screen."""
    from backend.models import Location, Role
    from backend.services.profit import job_figures
    oid = current.org_id
    await _assert_not_shopwide_limited(db, current)   # B-06: shop-wide profit with every customer

    # date window (default: trailing 30 days), on the day each job was earned
    # Same window rules as every report: a date-only "to" covers that whole day.
    _tz = await shop_tzname(db, oid, location_id)
    end = _parse_range(None, to, _tz)[1] if to else now_utc()
    start = _parse_range(from_, None, _tz)[0] if from_ else (end - timedelta(days=30))

    # honour a location-scoped role
    role = None
    if current.role_id:
        role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()
    allow = _allowed_location_ids(role)
    _require_some(allow)
    if location_id:
        from backend.services.auth import check_location_access
        await check_location_access(db, current, location_id)

    # jobs earned in the window — closed, or first billed on an invoice staff sent: the date rule
    # net sales uses (services/revenue). Dropped jobs are left out here (see Total profit).
    # only the columns the rows print (whole Order rows cost ~10x as much to load)
    earned = await money_rules.earned_jobs_query(
        db, oid, start, end, location_id, allowed_locations=allow,
        cols=(Order.id, Order.order_number, Order.client_id, Order.location_id))
    orders = (await db.execute(earned)).all()
    if not orders:
        return {"rows": [], "by_location": [], "totals": {
            "revenue": 0, "tax": 0, "parts_cost": 0, "labour_cost": 0, "commission": 0, "margin": 0,
            "margin_pct": 0, "jobs": 0}, "range": {"from": start.isoformat(), "to": end.isoformat()}}
    figs = await job_figures(db, oid, earned.with_only_columns(Order.id))   # sums in SQL, no id list

    # client + location names
    cids = {o.client_id for o in orders if o.client_id}
    lids = {o.location_id for o in orders if o.location_id}
    cname = dict((await db.execute(
        select(Client.id, Client.name).where(Client.id.in_(cids), Client.org_id == oid))).all()) if cids else {}
    lname = dict((await db.execute(
        select(Location.id, Location.name).where(Location.id.in_(lids), Location.org_id == oid))).all()) if lids else {}

    keys = ("revenue", "tax", "parts_cost", "labour_cost", "commission", "margin")
    rows = []
    loc_agg: dict = {}
    tot = {k: 0.0 for k in keys}
    for o in orders:
        f = figs[o.id]
        vals = {"revenue": f["revenue"], "tax": f["tax"], "parts_cost": f["cogs"], "labour_cost": f["labour_cost"],
                "commission": f["commission"], "margin": f["profit"]}
        rows.append({
            "order_id": o.id, "order_number": o.order_number,
            "client_name": cname.get(o.client_id), "location_id": o.location_id,
            "location_name": lname.get(o.location_id), **vals,
            "margin_pct": round(f["profit"] / f["revenue"] * 100, 1) if f["revenue"] else 0.0,
            "clocked_minutes": f["clocked_minutes"], "has_labour": f["clocked_minutes"] > 0,
        })
        la = loc_agg.setdefault(o.location_id, {
            "location_id": o.location_id, "name": lname.get(o.location_id) or "—", "jobs": 0,
            **{k: 0.0 for k in keys}})
        la["jobs"] += 1
        for k in keys:
            tot[k] = q2(tot[k] + vals[k])
            la[k] = q2(la[k] + vals[k])

    # equal margins (or revenues, below) in job-number order: the jobs come from SQL in no set order
    rows.sort(key=lambda r: (job_number_key(r["order_number"]), r["order_id"]))
    rows.sort(key=lambda r: r["margin"], reverse=True)
    by_location = [{**la, "margin_pct": round(la["margin"] / la["revenue"] * 100, 1) if la["revenue"] else 0.0}
                   for la in loc_agg.values()]
    by_location.sort(key=lambda r: r["margin"], reverse=True)
    from backend.services.redact import can_see_costs
    if not await can_see_costs(db, current):
        rows.sort(key=lambda r: r["revenue"], reverse=True)
        return _hide_profit_figures({"rows": rows, "by_location": by_location, "totals": {**tot, "jobs": len(rows)},
                                     "range": {"from": start.isoformat(), "to": end.isoformat()}})
    return {
        "rows": rows,
        "by_location": by_location,
        "totals": {**tot, "margin_pct": round(tot["margin"] / tot["revenue"] * 100, 1) if tot["revenue"] else 0.0,
                   "jobs": len(rows)},
        "range": {"from": start.isoformat(), "to": end.isoformat()},
    }


@router.get("/total-profit", dependencies=[Depends(report_allowed("total_profit"))])
async def total_profit_report(
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    location_id: Optional[str] = Query(None),
    technician_id: Optional[str] = Query(None, max_length=64),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_see_profit")),
):
    """Total profit: successful jobs + dropped jobs + counter sales for the period, after tax and
    commissions, with the previous period of the same length, by location and technician, and
    the rows behind every number. Cost and profit fields are removed for roles that can't see
    purchase prices (core/cost_redaction)."""
    return await _total_profit_for(db, current, date_from, date_to, location_id, technician_id)


@router.get("/total-profit.csv", dependencies=[Depends(report_allowed("total_profit"))])
async def total_profit_csv(
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    location_id: Optional[str] = Query(None),
    technician_id: Optional[str] = Query(None, max_length=64),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_see_profit")),
):
    """Total profit's rows as CSV, for the accountant (the same rows and figures as the page)."""
    import csv

    from backend.services.auth import assert_perm
    await assert_perm(db, current, "can_export_sales")
    out = await _total_profit_for(db, current, date_from, date_to, location_id, technician_id)
    kinds = {"job": "Job", "dropped": "Dropped job", "sale": "Counter sale", "other": "Refunds and other"}
    fields = [("Sales", "revenue"), ("Tax", "tax"), ("Parts cost", "cogs"),
              ("Labour cost", "labour_cost"), ("Commission", "commission"), ("Profit", "profit"),
              ("Written off", "written_off")]
    # The JSON route leans on the cost-redaction middleware to drop cogs/profit; CSV isn't JSON, so the
    # middleware never runs. Drop the cost and profit columns here for a role without the price right.
    from backend.services.redact import can_see_costs
    if not await can_see_costs(db, current):
        cost_cols = {"cogs", "labour_cost", "commission", "profit", "written_off"}
        fields = [(label, key) for label, key in fields if key not in cost_cols]
    fields = [(label, key) for label, key in fields if any(key in r for r in out["rows"]) or not out["rows"]]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Type", "Number", "Date", "Location", "Technician", "Customer", "Reason", *[f[0] for f in fields]])
    for r in out["rows"]:
        w.writerow(safe_row([kinds.get(r["kind"], r["kind"]), r.get("number") or "", (r.get("date") or "")[:10],
                             r.get("location_name") or "", r.get("employee_name") or "", r.get("client_name") or "",
                             r.get("reason") or "", *[r.get(key, "") for _, key in fields]]))
    t = out["totals"]
    w.writerow(safe_row(["Total", "", "", "", "", "", "", *[t.get(key, "") for _, key in fields]]))
    rng = out["range"]
    fname = f"total_profit_{rng['from'][:10].replace('-', '')}_{rng['to'][:10].replace('-', '')}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})


async def _total_profit_for(db, current, date_from, date_to, location_id, technician_id) -> dict:
    from fastapi import HTTPException

    from backend.models import Role
    from backend.services.auth import assert_perm
    from backend.services.profit import total_profit
    from backend.services.redact import can_see_costs
    await assert_perm(db, current, "can_view_reports")
    await _assert_not_shopwide_limited(db, current)   # B-06: shop-wide money + every customer
    location_id = await _scoped_location(db, current, location_id)
    try:
        df, dt = _parse_range(date_from, date_to, await shop_tzname(db, current.org_id, location_id))
    except ValueError:
        raise HTTPException(422, "Use dates like 2026-10-24")
    if dt - df > timedelta(days=731):
        raise HTTPException(422, "Pick a period of two years or less")
    role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none() \
        if current.role_id else None
    out = await total_profit(db, current.org_id, df, dt, location_id=location_id,
                             technician_id=technician_id, allowed_locations=_allowed_location_ids(role))
    if not await can_see_costs(db, current):
        _hide_profit_figures(out)
    return out


# Cost-like figures the shared redaction list doesn't name (they're fine elsewhere, e.g. payroll).
_PROFIT_ONLY_KEYS = ("labour_cost", "commission", "parts_cost", "profit_pct", "margin")


def _hide_profit_figures(obj):
    """For a viewer who can't see purchase prices: drop every cost/profit figure from a profit
    report (the middleware drops cogs/profit/margin_pct) and stop sorting by profit, since the
    order alone would give the ranking away."""
    if isinstance(obj, dict):
        for k in _PROFIT_ONLY_KEYS:
            obj.pop(k, None)
        for k, v in obj.items():
            if isinstance(v, list) and v and isinstance(v[0], dict) and "revenue" in v[0] and k != "rows":
                v.sort(key=lambda r: r.get("revenue") or 0, reverse=True)
            _hide_profit_figures(v)
    elif isinstance(obj, list):
        for v in obj:
            _hide_profit_figures(v)
    return obj


@router.get("/home-feed")
async def home_feed(
    location_id: Optional[str] = None,        # the branch picker: jobs, invoices and inquiries of one branch
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The Home 'needs you' feed — real, org-scoped signals assembled from existing data.
    Each item is a group with a count and a deep link to the filtered list behind it; the count is
    the number of rows that list shows this person. Deterministic (no AI); the order is roughly by
    urgency. Returns ok=True when the shop is all caught up.

    Every line is returned, also the ones this person put away (prefs, listview:home), marked
    `snoozed`: hidden until the moment they chose, or until the count passes what it was then.

    Low stock and tasks don't follow the picker: a minimum is set for the whole shop, and a task
    belongs to people, not to a branch."""
    from backend.models import Lead
    from backend.services import scoping
    from backend.services.auth import check_location_access
    from backend.services.dates import wall_now_for
    from backend.services.quick_filters import OPEN_GROUPS, in_groups, is_late
    from backend.services.rights import actor_role
    oid = current.org_id
    if location_id:
        await check_location_access(db, current, location_id)

    # Role shapes the feed: the same jobs, invoices and inquiries its lists show (scoping), and
    # home_feed_sources (owner-set, in the roles section) limits which signals show at all.
    # Null/empty source list = show all.
    role = await scoping.role_for(db, current)   # a roleless invitee gets the narrowest scope (launch B10)
    scope = await scoping.scope_for(db, current)
    jobs, job_conds = await _home_scope(db, current)
    sources = set(role.home_feed_sources) if role and role.home_feed_sources else None
    here = [Order.location_id == location_id] if location_id else []

    statuses = (await db.execute(select(OrderStatus.key, OrderStatus.status_group).where(
        OrderStatus.org_id == oid, OrderStatus.record_type == "work_order"))).all()
    ready_keys = [k for k, g in statuses if g == "ready"]
    dropped = {k for k, g in statuses if g == "dropped"}

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    # open as on the work orders page: no estimates, no archived jobs, no status hidden from the role
    overdue, unread, urgent, ready = (await db.execute(select(
        n_if(is_late(await wall_now_for(db, oid))), n_if(Order.client_msg_unread > 0),
        n_if(Order.priority >= 1), n_if(Order.status.in_(ready_keys or [""]))).where(
        Order.org_id == oid, Order.archived == False, *in_groups(oid, OPEN_GROUPS),  # noqa: E712
        *job_conds, *here))).one()

    # issued, not fully paid, and not only for dropped jobs (their balance was written off)
    unpaid_n = (await db.execute(select(func.count()).select_from(Invoice).where(
        *money_rules.unpaid_invoice_conds(oid, dropped), *scoping.invoice_conds(scope, oid),
        *([Invoice.order_id.in_(select(Order.id).where(Order.org_id == oid, *here))] if here else [])))).scalar() or 0

    # the same rule as the dashboard tile and the low-stock report (services/revenue)
    low = (await db.execute(select(func.count()).select_from(
        (await low_stock_for(db, current)).subquery()))).scalar() or 0

    # tk02: staff who don't assign work count only the tasks they can see
    may_see = [assigned_sql(current.id)] if jobs.own_orders else await visibility_conds(db, current)
    open_tasks = (await db.execute(select(func.count()).select_from(Task).where(
        Task.org_id == oid, Task.status.notin_(("done", "cancelled")), Task.archived_at.is_(None),
        *may_see))).scalar() or 0
    inquiries = (await db.execute(select(func.count()).select_from(Lead).where(
        Lead.org_id == oid, Lead.status.in_(["new", "in_progress"]), *scoping.lead_conds(scope),
        *([Lead.location_id.is_(None) | (Lead.location_id == location_id)] if location_id else [])))
    ).scalar() or 0

    items = []
    from backend.routers.prefs import home_snoozes
    put_away = await home_snoozes(db, current.id)
    # Re-check 24 Dec 2026: an item links to a page; someone who can't open that page doesn't get it
    # (a payroll-only role was sent to Inquiries). Same rights as the menu (frontend NAV_PERM).
    from backend.services.permissions import role_allows
    need = {"unpaid": "can_view_invoices", "inquiries": "can_view_leads", "messages": "can_view_chats"}
    _, owner = await actor_role(db, current)
    denied = set() if owner or role is None else {c for c in need.values() if not role_allows(role, c)}

    def add(key, kind, icon, n, title, to):
        if sources is not None and key not in sources:
            return  # owner turned this signal off for this role
        if need.get(key) in denied:
            return
        if n and n > 0:
            away = put_away.get(key)
            items.append({"key": key, "kind": kind, "icon": icon, "count": int(n), "title": title, "to": to,
                          "snoozed": bool(away and (away.get("never") or int(n) <= away["count"]))})

    add("overdue", "danger", "warning", overdue, f"{overdue} work order{'s' if overdue != 1 else ''} overdue", "/orders?quick=late")
    add("messages", "danger", "chat", unread, f"{unread} job{'s' if unread != 1 else ''} with unread customer messages", "/orders?quick=messages")
    add("ready", "success", "local_shipping", ready, f"{ready} order{'s' if ready != 1 else ''} ready for pickup", "/orders?group=ready")
    add("urgent", "warning", "priority_high", urgent, f"{urgent} urgent order{'s' if urgent != 1 else ''} open", "/orders?quick=urgent")
    add("unpaid", "info", "request_quote", unpaid_n, f"{unpaid_n} unpaid invoice{'s' if unpaid_n != 1 else ''}", "/invoices?status=unpaid")
    add("lowstock", "warning", "inventory_2", low, f"{low} item{'s' if low != 1 else ''} low or out of stock", "/inventory?avail=low")
    add("tasks", "info", "task_alt", open_tasks, f"{open_tasks} open task{'s' if open_tasks != 1 else ''}",
        "/tasks" if may_see else "/tasks?assignee=all")
    add("inquiries", "info", "mail", inquiries, f"{inquiries} inquir{'ies' if inquiries != 1 else 'y'} awaiting response", "/inquiries")

    return {"items": items, "ok": len(items) == 0, "snoozed": put_away, "checked_at": utc_iso(now_utc())}
