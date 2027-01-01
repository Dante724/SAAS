"""The quick filters above the work orders (open, urgent, late, to collect) and the ones Home opens
(due today, unread messages, stuck, quotes waiting, a stage). The number on a filter and the rows it
selects come from the same conditions, so they can't disagree."""
from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, case, func, or_, select

from backend.models import DocumentSignature, Employee, Order, OrderStatus

A_CENT = 0.005   # a credit note shared between jobs can leave a remainder smaller than a cent
OWED_DENIED = "Your role can't see what customers owe."
MESSAGES_DENIED = "Your role can't see customer chats."
QUICK = ("open", "urgent", "late", "owed", "due_today", "messages", "stuck", "quotes")
QUICK_PATTERN = f"^({'|'.join(QUICK)})$"
OPEN_GROUPS = ("new", "in_progress", "pending", "ready")     # the stages of an open job, in order
GROUPS = OPEN_GROUPS + ("closed", "dropped")
STUCK_DAYS = 5            # a job sitting in one status this long is worth a look
QUOTE_WAIT_DAYS = 2       # a quote unanswered this long is worth a nudge
QUOTE_MAX_DAYS = 60       # ...and older than this it has gone cold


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
    return and_(_job(), Order.closed_at.is_(None), Order.status.not_in(_keys(org_id, "closed", "dropped")))


open_job = _open      # a work order still being worked on, as the list's "open"


def in_groups(org_id: str, groups) -> list:
    """Work orders (never estimates) whose status is in one of these groups. An open job whose status
    the shop no longer has is in New, as on the board."""
    mine = Order.status.in_(_keys(org_id, *groups))
    if "new" in groups:
        mine = or_(mine, Order.status.not_in(_keys(org_id, *GROUPS)))
    if not set(groups) & {"closed", "dropped"}:
        return [_open(org_id), mine]
    return [_job(), mine]


def parse_groups(value: Optional[str]) -> list:
    """`group=` as sent: one stage or a comma list; an unknown one is a 422."""
    groups = [g for g in (value or "").split(",") if g]
    if any(g not in GROUPS for g in groups):
        from fastapi import HTTPException
        raise HTTPException(422, f"group must be one of {', '.join(GROUPS)}")
    return groups


def quote_sent():
    """The customer was given this version of the estimate: emailed, texted, printed, its link copied
    or opened from a message, or staff moved it to a status that says so (services/estimate_sharing)."""
    return Order.estimate_shared_revision >= func.coalesce(Order.estimate_revision, 1)


def quote_answered():
    """The customer approved or declined this version, wherever the shop's statuses put it after."""
    return or_(Order.estimate_approved_at.isnot(None), select(DocumentSignature.id).where(
        DocumentSignature.order_id == Order.id, DocumentSignature.doc_type == "estimate",
        DocumentSignature.revision == func.coalesce(Order.estimate_revision, 1)).exists())


def quote_open(org_id: str) -> list:
    """A quote that is with the customer and hasn't been answered: sent, not approved or declined, not
    made into a job, not closed or cancelled, not deleted. One nobody sent is never waiting for an
    answer, and its customer is never chased about it."""
    done = select(OrderStatus.key).where(OrderStatus.org_id == org_id, OrderStatus.record_type == "estimate",
                                         OrderStatus.status_group.in_(("closed", "dropped")))
    return [Order.is_estimate == True, Order.archived == False,  # noqa: E712
            quote_sent(), ~quote_answered(), Order.converted_order_id.is_(None),
            Order.closed_at.is_(None), Order.status.not_in(done)]


def quote_waiting(org_id: str, now, wait_days: int = QUOTE_WAIT_DAYS, max_days: int = QUOTE_MAX_DAYS) -> list:
    """An open quote made `wait_days` to `max_days` ago, and in its status as long: a draft sent this
    morning became Sent then. The brief, the list and the follow-up messages all ask this."""
    since = now - timedelta(days=wait_days)
    return [*quote_open(org_id), Order.created_at <= since,
            or_(Order.status_entered_at.is_(None), Order.status_entered_at <= since),
            Order.created_at >= now - timedelta(days=max_days)]


def quote_rested(org_id: str, since):
    """Nobody gave the customer this quote again after `since`: it didn't move to its status then, and no
    message about it went out. Asking about a quote they got this morning would only annoy them."""
    from backend.models import NotificationLog
    return and_(or_(Order.status_entered_at.is_(None), Order.status_entered_at <= since),
                ~select(NotificationLog.id).where(
                    NotificationLog.org_id == org_id, NotificationLog.order_id == Order.id,
                    NotificationLog.scope == "client", NotificationLog.status == "sent",
                    func.coalesce(NotificationLog.trigger_event, "").notlike("agent.%"),
                    or_(NotificationLog.created_at > since, NotificationLog.send_at > since)).exists())


def _by_branch_clock(at, make, branch=Order.location_id):
    """`make(now)` for every job (or whatever `branch` is the branch column of) on its own branch's
    clock (due and booked times are shop wall-clock); `at` is dates.wall_now_for's answer."""
    main, others = at(None), {}
    for lid in at.branches:
        if at(lid) != main:
            others.setdefault(at(lid), []).append(lid)
    if not others:
        return make(main)
    special = [lid for ids in others.values() for lid in ids]
    return or_(and_(or_(branch.is_(None), branch.not_in(special)), make(main)),
               *[and_(branch.in_(ids), make(now)) for now, ids in others.items()])


def booked_today(at):
    """Appointments of today, each on its branch's clock, cancelled ones left out."""
    from backend.models import Appointment

    def today(now):
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return and_(Appointment.scheduled_for >= day, Appointment.scheduled_for < day + timedelta(days=1))
    return and_(Appointment.status.notin_(("canceled", "cancelled")), _by_branch_clock(at, today, Appointment.location_id))


def is_late(at):
    """Past its due time; `at` is dates.wall_now_for's answer. Home counts late jobs with this too."""
    return _by_branch_clock(at, lambda now: Order.due_at < now)


def is_due_today(at):
    """Due later today on its branch's clock. What is already past its time is late, not due."""
    return _by_branch_clock(at, lambda now: and_(
        Order.due_at >= now, Order.due_at < now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)))


def is_stuck(now):
    return Order.status_entered_at < now - timedelta(days=STUCK_DAYS)


async def conditions(db, org_id: str, quick: Optional[str]) -> list:
    if not quick:
        return []
    if quick == "open":
        return [_open(org_id)]
    if quick == "urgent":
        return [_open(org_id), Order.priority >= 1]
    if quick == "late":
        from backend.services.dates import wall_now_for
        return [_open(org_id), is_late(await wall_now_for(db, org_id))]
    if quick == "due_today":
        from backend.services.dates import wall_now_for
        return [_open(org_id), is_due_today(await wall_now_for(db, org_id))]
    if quick == "messages":
        return [_open(org_id), Order.client_msg_unread > 0]
    if quick in ("stuck", "quotes"):
        from backend.services.dates import now_utc
        now = now_utc()
        return quote_waiting(org_id, now) if quick == "quotes" else [_open(org_id), is_stuck(now)]
    from backend.services.order_money import balances_due
    due = balances_due(org_id)
    return [_job(), Order.status.not_in(_keys(org_id, "dropped")),
            Order.id.in_(select(due.c.order_id).where(due.c.owed >= A_CENT))]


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

    at = await wall_now_for(db, org_id)
    late = is_late(at)
    late_week = _by_branch_clock(at, lambda now: Order.due_at < now - timedelta(days=7))
    today = is_due_today(at)
    row = (await db.execute(scoped(select(
        func.count(Order.id), n_if(Order.assigned_to_id.is_(None)), n_if(Order.priority >= 1),
        n_if(Order.priority >= 2), n_if(late), n_if(late_week), n_if(today),
        func.min(case((late, Order.due_at))))).where(_open(org_id)))).one()
    out = dict(zip(("open", "unassigned", "urgent", "same_day", "late", "late_week", "due_today"), (int(v) for v in row)))
    shop_now = at(location_id)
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
            .where(*[_job(), Order.status.not_in(_keys(org_id, "dropped")), due.c.owed >= A_CENT])))).one()
        on_jobs = round(float(total or 0), 2)
        # the whole shop's figure also holds invoices made without a job, as on Home
        whole = not location_id and (await scoping.scope_for(db, current)).locations is None
        out.update(owed=round(on_jobs + (await revenue.owed_without_job(db, org_id) if whole else 0), 2),
                   owed_jobs=int(n), owed_on_jobs=on_jobs, owed_finished=round(float(done or 0), 2))
    return out
