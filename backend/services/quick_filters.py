"""The four quick filters above the work orders: open, urgent, late and to collect. The number on a
filter and the rows it selects come from the same conditions, so they can't disagree."""
from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, case, func, or_, select

from backend.models import Employee, Location, Order, OrderStatus

QUICK = ("open", "urgent", "late", "owed")
OWED_DENIED = "Your role can't see what customers owe."


async def may_see_owed(db, current: Employee) -> bool:
    """What customers owe is shop money: the same rights as Home's To collect, and prices."""
    from backend.services import scoping
    from backend.services.auth import has_perm
    if scoping.scope_limited(await scoping.scope_for(db, current)):
        return False
    for code in ("can_view_finance", "can_view_invoices", "can_view_item_prices"):
        if not await has_perm(db, current, code):
            return False
    return True


def _keys(org_id: str, *groups: str):
    return select(OrderStatus.key).where(OrderStatus.org_id == org_id, OrderStatus.record_type == "work_order",
                                         OrderStatus.status_group.in_(groups))


def _job():
    return Order.is_estimate == False  # noqa: E712


def _open(org_id: str):
    return and_(_job(), Order.status.not_in(_keys(org_id, "closed", "dropped")))


async def _by_branch_clock(db, org_id: str, make):
    """`make(now)` for every job on its own branch's clock (due times are shop wall-clock)."""
    from backend.services.dates import wall_now_for
    at = await wall_now_for(db, org_id)
    main, others = at(None), {}
    for lid in (await db.execute(select(Location.id).where(Location.org_id == org_id))).scalars():
        if at(lid) != main:
            others.setdefault(at(lid), []).append(lid)
    if not others:
        return make(main)
    special = [lid for ids in others.values() for lid in ids]
    return or_(and_(or_(Order.location_id.is_(None), Order.location_id.not_in(special)), make(main)),
               *[and_(Order.location_id.in_(ids), make(now)) for now, ids in others.items()])


async def conditions(db, org_id: str, quick: Optional[str]) -> list:
    if not quick:
        return []
    if quick == "open":
        return [_open(org_id)]
    if quick == "urgent":
        return [_open(org_id), Order.priority >= 1]
    if quick == "late":
        return [_open(org_id), await _by_branch_clock(db, org_id, lambda now: Order.due_at < now)]
    from backend.services.order_money import balances_due
    due = balances_due(org_id)
    return [_job(), Order.status.not_in(_keys(org_id, "dropped")),
            Order.id.in_(select(due.c.order_id).where(due.c.owed > 0))]


async def owed_by_order(db, org_id: str, ids: list) -> dict:
    from backend.services.order_money import balances_due
    if not ids:
        return {}
    due = balances_due(org_id)
    return {i: round(float(v or 0), 2) for i, v in (await db.execute(
        select(due.c.order_id, due.c.owed).where(due.c.order_id.in_(ids)))).all()}


async def counts(db, current: Employee, role, location_id: Optional[str]) -> dict:
    """The figures on the filters, for the jobs this person may see (and one branch, when chosen)."""
    from backend.services import revenue, scoping
    from backend.services.dates import wall_now_for
    from backend.services.order_money import balances_due
    org_id = current.org_id

    def scoped(q):
        q = q.where(Order.org_id == org_id, Order.archived == False)  # noqa: E712
        return scoping.scope_orders(q.where(Order.location_id == location_id) if location_id else q, role, current)

    def n_if(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    late = await _by_branch_clock(db, org_id, lambda now: Order.due_at < now)
    late_week = await _by_branch_clock(db, org_id, lambda now: Order.due_at < now - timedelta(days=7))
    today = await _by_branch_clock(db, org_id, lambda now: and_(
        Order.due_at >= now, Order.due_at < now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)))
    row = (await db.execute(scoped(select(
        func.count(Order.id), n_if(Order.assigned_to_id.is_(None)), n_if(Order.priority >= 1),
        n_if(Order.priority >= 2), n_if(late), n_if(late_week), n_if(today),
        func.min(case((late, Order.due_at))))).where(_open(org_id)))).one()
    out = dict(zip(("open", "unassigned", "urgent", "same_day", "late", "late_week", "due_today"), (int(v) for v in row)))
    shop_now = (await wall_now_for(db, org_id))(location_id)
    out["oldest_late_days"] = max(0, (shop_now.date() - row[-1].date()).days) if row[-1] else None
    # open jobs per status, for the bar under Open jobs (the page draws it in the statuses' colours)
    out["open_statuses"] = {k: int(n) for k, n in (await db.execute(scoped(
        select(Order.status, func.count(Order.id))).where(_open(org_id)).group_by(Order.status))).all()}
    out.update(owed=None, owed_jobs=None, owed_on_jobs=None, owed_finished=None)
    if await may_see_owed(db, current):
        due = balances_due(org_id)
        finished = Order.status.in_(_keys(org_id, "ready", "closed"))
        n, total, done = (await db.execute(scoped(
            select(func.count(Order.id), func.coalesce(func.sum(due.c.owed), 0),
                   func.coalesce(func.sum(case((finished, due.c.owed), else_=0)), 0))
            .select_from(Order).join(due, due.c.order_id == Order.id)
            .where(*[_job(), Order.status.not_in(_keys(org_id, "dropped")), due.c.owed > 0])))).one()
        on_jobs = round(float(total or 0), 2)
        # the whole shop's figure also holds invoices made without a job, as on Home
        whole = not location_id and (await scoping.scope_for(db, current)).locations is None
        out.update(owed=float(await revenue.receivables(db, org_id)) if whole else on_jobs,
                   owed_jobs=int(n), owed_on_jobs=on_jobs, owed_finished=round(float(done or 0), 2))
    return out
