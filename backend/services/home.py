"""What Home shares with the pages it opens: which branches a caller's numbers add up, the open
jobs by stage and person, and what the cashboxes hold. The tabs themselves are in services/home_tabs.

A number here is worked out by the same rule as the list or report it links to (services/revenue,
services/quick_filters), so the two are equal; test_home_numbers_match pins each pair.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import case, func, select

from backend.models import Account, Employee, Feedback, Order, OrderStatus, StockLevel
from backend.services import revenue as money_rules
from backend.services.dates import day_start_utc, shop_tzname
from backend.services.money import q2

NO_LOCATIONS = "Your role has no locations. Ask the owner to give it at least one."


async def places_for(db, current, location_id: Optional[str]):
    """What part of the shop a figure adds up for this caller: one branch (the one picked, or a role's
    only one), None for the whole shop, or a list for a role with several branches and none picked
    (its own branches together, never another's). A branch outside the role is refused."""
    from fastapi import HTTPException

    from backend.services import scoping
    from backend.services.auth import check_location_access
    from backend.services.rights import actor_role
    if location_id:
        await check_location_access(db, current, location_id)
        return location_id
    role, _owner = await actor_role(db, current)
    allowed = scoping.allowed_locations(role)
    if allowed is None:
        return None
    if not allowed:
        raise HTTPException(403, NO_LOCATIONS)
    ids = sorted(set(allowed))
    return ids[0] if len(ids) == 1 else ids


def at_places(col, places, *, or_none: bool = False) -> list:
    """SQL condition keeping `col` to places_for's answer ([] for the whole shop). `or_none`: rows
    tied to no branch count too."""
    if places is None:
        return []
    cond = col == places if isinstance(places, str) else col.in_(places)
    return [cond | col.is_(None)] if or_none else [cond]


async def clock(db, org_id: str, places) -> str:
    """The zone a figure's days are counted in: the branch's for one branch, else the shop's. The
    reports use the same one."""
    return await shop_tzname(db, org_id, places if isinstance(places, str) else None)


def last_moment(day: date, tz) -> datetime:
    """The last instant of a shop day, where a report's date-only "To" ends (dates.report_edge)."""
    return day_start_utc(day + timedelta(days=1), tz) - timedelta(microseconds=1)


async def low_stock_for(db, current):
    """SELECT of the low or out-of-stock items over the stock this person reaches: Home's count and
    the Inventory list's "low" are both this."""
    from backend.services import scoping, warehouses
    conds = [] if (locs := (await scoping.scope_for(db, current)).locations) is None \
        else [StockLevel.location_id.in_(sorted(locs) or [""])]
    reach = warehouses.reach_clause(await warehouses.reach(db, current), StockLevel)
    return money_rules.low_stock_query(current.org_id, conds if reach is None else [*conds, reach])


async def rating(db, org_id: str, conds: list, df: Optional[datetime], dt: Optional[datetime]) -> Optional[dict]:
    """Customer ratings sent in the window (Reports › Feedback with the same dates): the average of the
    five-point ones, the NPS, and how many. None when nobody has rated."""
    when = [] if df is None else [Feedback.submitted_at >= df]
    if dt is not None:
        when.append(Feedback.submitted_at <= dt)
    five, nps = Feedback.system == "five_point", Feedback.system == "nps"

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    count, avg, n_nps, up, down = (await db.execute(select(
        func.count(), func.avg(case((five, Feedback.rating * 1.0))), n_if(nps),
        n_if(nps & (Feedback.rating >= 9)), n_if(nps & (Feedback.rating <= 6))).where(
        Feedback.org_id == org_id, Feedback.submitted_at.isnot(None), Feedback.rating.isnot(None),
        *when, *conds))).one()
    if not count:
        return None
    return {"average": None if avg is None else q2(avg),
            "nps": round((up - down) / n_nps * 100) if n_nps else None, "count": int(count)}


def feedback_conds(scope, org_id: str, places=None) -> list:
    """Ratings of the jobs this person may see (and of the branches asked for)."""
    from backend.services.scoping import order_conds
    mine = [*order_conds(scope), *at_places(Order.location_id, places)]
    return [Feedback.order_id.in_(select(Order.id).where(Order.org_id == org_id, *mine))] if mine else []


async def open_work(db, org_id: str, places, job_conds: list, at, also: Optional[dict] = None) -> tuple:
    """The open jobs by stage and by person, as the work-order list counts them: (rows, {status key:
    group}, jobs, workload). `at`: dates.wall_now_for's answer. `also`: {label: condition} of more
    counts to read in the same pass, one column each on `rows` (per person and status).

    Aggregated in the database, per person and status (a shop has a handful): Home used to load every
    work order the shop ever had, and ten opens on a 30k-order shop took both workers to 4.8 GB. An
    archived job is in no list, so no figure counts it."""
    from backend.services.quick_filters import OPEN_GROUPS, is_due_today, is_late
    statuses = (await db.execute(select(OrderStatus.key, OrderStatus.status_group, OrderStatus.name).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == "work_order"))).all()
    grp = {s.key: s.status_group for s in statuses}

    def n_if(cond): return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    # open = as on the work orders page (quick_filters): an open stage and no closing day
    live = Order.closed_at.is_(None)
    rows = (await db.execute(select(
        Order.assigned_to_id, Employee.name.label("who"), Order.status,
        n_if(live).label("open"),
        n_if(live & (Order.priority >= 1)).label("urgent"),
        n_if(live & is_late(at)).label("late"),      # late on each branch's own clock, as the Late filter
        n_if(live & is_due_today(at)).label("due"),
        *(n_if(cond).label(name) for name, cond in (also or {}).items()),
    ).select_from(Order).outerjoin(Employee, Employee.id == Order.assigned_to_id)
        .where(Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
               *([] if also else [live]), *at_places(Order.location_id, places), *job_conds)
        .group_by(Order.assigned_to_id, Employee.name, Order.status))).all()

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
    return rows, grp, jobs, workload


async def account_balances(db, org_id: str, beside: tuple = ()) -> tuple:
    """(cash, cashless, unconverted, `beside`) of the cashboxes this person may use. `beside`: scalar
    subqueries read in the same statement (None when the shop has no cashbox).

    QA 12-13 bug 22: tills summed per currency in the database, then each foreign currency converted
    with its stored rate; one with no rate is listed apart (`unconverted`), never added 1:1. The
    registry is read only if a till has a currency of its own."""
    from backend.services.currency import home_rates, to_home
    from backend.services.scoping import session_allowed_accounts
    acct = [Account.org_id == org_id, Account.active == True]  # noqa: E712
    allowed = session_allowed_accounts(db)   # SEC-02 (re-review N3): only this role's cashboxes
    if allowed is not None:
        acct.append(Account.id.in_(sorted(allowed)))
    groups = (await db.execute(
        select(Account.payment_option, Account.currency_code, func.coalesce(func.sum(Account.balance), 0), *beside)
        .where(*acct).group_by(Account.payment_option, Account.currency_code))).all()
    base, rates = (await home_rates(db, org_id)) if any(g[1] for g in groups) else ("", {})
    cash = cashless = 0.0
    apart: dict = {}
    for option, code, total, *_ in groups:
        home = to_home(total, code, base, rates)
        if home is None:
            apart[code.upper()] = apart.get(code.upper(), 0.0) + float(total or 0)
        elif option == "cash":
            cash += float(home)
        else:
            cashless += float(home)
    return cash, cashless, [{"code": c, "amount": q2(v)} for c, v in sorted(apart.items())], (
        tuple(groups[0][3:]) if groups else None)
