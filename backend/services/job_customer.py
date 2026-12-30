"""Putting a customer on an open job, or changing who it is for.

Adding (the job has nobody): allowed whatever has been paid. Money taken before there was a customer
is on nobody's balance, so the job, its payments and its invoices move to the customer together and
the missing ledger rows are written; otherwise closing the job would bill them for work already paid.

Changing (someone else is on it): only while no money and no issued document ties the job to them.
What was theirs stays theirs: their approval, messages and signature are kept for the shop, and
the new customer's pages start at the change (:func:`changed_at`).

The change is one feed entry of type :data:`FEED_ITEM`. It keeps who, by id ("old>new"), never by
name, so erasing a contact leaves no copy of their name in the job's history.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    Appointment, Client, ClientReturn, CreditNote, Device, DocumentSignature, EventFeedItem,
    Feedback, Membership, MembershipUsage, NotificationLog, Order, OrderItem, OrderLine, OrderStatus, Payment,
    PaymentIntent, Refund, Task,
)
from backend.services.money import q2

FEED_ITEM = "customer"
CHANGED = "The job's customer changed before this was sent"
HISTORY_KEY = "EventFeedItem.media_name"      # where a contact merge keeps the refs it rewrote


# ── History ──────────────────────────────────────────────────────────────────
def _ref(old: Optional[str], new: Optional[str]) -> str:
    return f"{old or ''}>{new or ''}"


async def feed_texts(db: AsyncSession, org_id: str, items) -> dict[str, str]:
    """{feed item id: sentence} for the customer changes among ``items``, with today's names."""
    pairs = {i.id: (i.media_name or ">").split(">", 1) for i in items if i.item_type == FEED_ITEM}
    ids = {c for p in pairs.values() for c in p if c}
    names = dict((await db.execute(select(Client.id, Client.name).where(
        Client.org_id == org_id, Client.id.in_(ids)))).all()) if ids else {}
    gone = "a deleted contact"
    return {k: (f"Customer changed from {names.get(old, gone)} to {names.get(new, gone)}" if old
                else f"Customer added: {names.get(new, gone)}")
            for k, (old, new) in pairs.items()}


async def changed_at(db: AsyncSession, order_id: str) -> Optional[datetime]:
    """When this job last went from one customer to another. What was shared before then was shared
    with somebody else. Adding the first customer doesn't count."""
    return (await db.execute(select(func.max(EventFeedItem.created_at)).where(
        EventFeedItem.entity_type == "order", EventFeedItem.entity_id == order_id,
        EventFeedItem.item_type == FEED_ITEM, EventFeedItem.media_name.notlike(">%")))).scalar()


async def past_customer_periods(db: AsyncSession, org_id: str, client_id: str) -> list[tuple]:
    """(order_id, from or None, until) for each stretch in which this contact was a job's customer
    and later was not. Erasing them must reach what they left on those jobs."""
    mine = select(EventFeedItem.entity_id).where(
        EventFeedItem.org_id == org_id, EventFeedItem.item_type == FEED_ITEM,
        EventFeedItem.media_name.like(f"{client_id}>%"))
    rows = (await db.execute(select(EventFeedItem.entity_id, EventFeedItem.media_name, EventFeedItem.created_at)
                             .where(EventFeedItem.org_id == org_id, EventFeedItem.item_type == FEED_ITEM,
                                    EventFeedItem.entity_id.in_(mine))
                             .order_by(EventFeedItem.entity_id, EventFeedItem.created_at))).all()
    out, since = [], {}
    for oid, ref, at in rows:
        old, _, _new = (ref or ">").partition(">")
        if old == client_id:
            out.append((oid, since.get(oid), at))
        if old:     # the first customer's stretch starts with the job, not with being added
            since[oid] = at
    return out


async def repoint_history(db: AsyncSession, org_id: str, old_id: str, new_id: str) -> dict[str, str]:
    """A contact merged into another: their past jobs' history follows. Returns {item id: ref before}."""
    rows = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.org_id == org_id, EventFeedItem.item_type == FEED_ITEM,
        or_(EventFeedItem.media_name.like(f"{old_id}>%"), EventFeedItem.media_name.like(f"%>{old_id}"))))).scalars().all()
    before = {}
    for i in rows:
        before[i.id] = i.media_name
        i.media_name = ">".join(new_id if c == old_id else c for c in i.media_name.split(">", 1))
    return before


async def restore_history(db: AsyncSession, org_id: str, target_id: str, before: dict[str, str]) -> None:
    """Undo of :func:`repoint_history`, for the entries that still name the merge's target."""
    if not before:
        return
    for i in (await db.execute(select(EventFeedItem).where(
            EventFeedItem.org_id == org_id, EventFeedItem.item_type == FEED_ITEM,
            EventFeedItem.id.in_(list(before))))).scalars().all():
        if target_id in (i.media_name or "").split(">", 1):
            i.media_name = before[i.id]


# ── What stands in the way ───────────────────────────────────────────────────
@dataclass
class Plan:
    old: Optional[Client]
    new: Optional[Client]
    blocked: Optional[dict] = None
    warnings: list = field(default_factory=list)
    devices: list = field(default_factory=list)     # the old customer's items that could go along
    invoices: list = field(default_factory=list)

    @property
    def items(self) -> Optional[dict]:
        if not self.devices:
            return None
        d = self.devices[0]
        label = " ".join(x for x in (d.brand, d.model) if x) or d.asset_type or "item"
        return {"label": label, "count": len(self.devices)}


def _short(c: Optional[Client]) -> str:
    """How the screens speak of a person: the first name. A business keeps its whole name."""
    name = (c.name or "").strip() if c else ""
    if not name:
        return "The customer"
    return name if (c.client_type or "person") != "person" else name.split()[0]


def _block(code: str, message: str, open_: Optional[str] = None) -> dict:
    return {"code": code, "message": message, "open": open_}


async def _finished(db: AsyncSession, order: Order) -> bool:
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == order.org_id, OrderStatus.key == order.status,
        OrderStatus.record_type == ("estimate" if order.is_estimate else "work_order")))).scalars().first()
    if st is None:
        return bool(order.closed_at)
    return bool(st.is_terminal or st.status_group in ("closed", "dropped"))


def _payments(order: Order, invoices: list):
    """The job's payments, with what was paid on its invoices for no job in particular."""
    ids = [i.id for i in invoices]
    return or_(Payment.order_id == order.id,
               Payment.order_id.is_(None) & Payment.invoice_id.in_(ids or ["_"]))


async def _paid(db: AsyncSession, order: Order, invoices: list) -> float:
    rows = (await db.execute(select(Payment.kind, func.coalesce(func.sum(Payment.amount), 0)).where(
        _payments(order, invoices)).group_by(Payment.kind))).all()
    return q2(sum(-abs(float(v)) if k == "refund" else float(v) for k, v in rows))


async def _approved(db: AsyncSession, order: Order) -> bool:
    """Did the customer who is on the job now approve it (online, or recorded by staff)?"""
    since = await changed_at(db, order.id)
    if order.estimate_approved_at and (since is None or order.estimate_approved_at >= since):
        return True
    q = select(DocumentSignature.decision).where(DocumentSignature.order_id == order.id)
    if since is not None:
        q = q.where(DocumentSignature.signed_at >= since)
    return (await db.execute(q.order_by(DocumentSignature.signed_at.desc()).limit(1))).scalar() == "accept"


async def _money_refunds(db: AsyncSession, order: Order) -> list[Refund]:
    """Refunds that lowered the job's total without goods coming back. The old customer had their
    money back; the work is still to be paid, by whoever the job is for now."""
    from backend.routers.returns import REFUND_LINE_KIND
    return list((await db.execute(select(Refund).where(
        Refund.org_id == order.org_id, Refund.order_id == order.id, Refund.return_id.is_(None),
        Refund.voided_at.is_(None), Refund.id.in_(select(OrderLine.ref_id).where(
            OrderLine.order_id == order.id, OrderLine.kind == REFUND_LINE_KIND)))
        .order_by(Refund.created_at))).scalars().all())


async def _was_sent(db: AsyncSession, order: Order) -> bool:
    """Has its customer been sent anything about this job? Every job has a link from the start, so
    having one says nothing."""
    return (await db.execute(select(NotificationLog.id).where(
        NotificationLog.org_id == order.org_id, NotificationLog.order_id == order.id,
        NotificationLog.scope == "client", NotificationLog.client_id == order.client_id,
        NotificationLog.status == "sent").limit(1))).first() is not None


async def _job_devices(db: AsyncSession, order: Order) -> list[Device]:
    on_items = select(OrderItem.asset_id).where(OrderItem.order_id == order.id)
    return list((await db.execute(select(Device).where(
        Device.org_id == order.org_id, or_(Device.id == order.device_id, Device.id.in_(on_items)))
        .order_by(Device.created_at, Device.id))).scalars().all())


async def plan_change(db: AsyncSession, current, order: Order, new: Optional[Client] = None) -> Plan:
    """What changing this job's customer (to ``new``, when already picked) would run into."""
    from backend.services.auth import has_perm
    from backend.services.invoice_money import invoices_for_order
    old = (await db.execute(select(Client).where(
        Client.id == order.client_id, Client.org_id == order.org_id))).scalar_one_or_none() if order.client_id else None
    plan = Plan(old=old, new=new, invoices=await invoices_for_order(db, order.id))
    if order.converted_order_id:
        plan.blocked = _block("converted", "This estimate became a work order. Change the customer there.")
    elif getattr(order, "archived", False):
        plan.blocked = _block("deleted", "This job was deleted. Restore it first.")
    elif await _finished(db, order):
        plan.blocked = _block("closed", "This job is closed. Reopen it first, then "
                              + ("change" if old else "add") + " the customer.")
    else:
        plan.blocked = await (_change_block(db, current, order, plan) if old else _add_block(db, plan))
    if plan.blocked or old is None:
        return plan

    old_name, new_name = _short(old), _short(new) if new else "The new customer"
    if await _approved(db, order):
        plan.warnings.append({"code": "approved", "message":
                              f"{old_name} approved this work. {new_name} has not, so ask them before you go on."})
    elif order.is_estimate and await _was_sent(db, order):
        plan.warnings.append({"code": "estimate_sent", "message":
                              f"The estimate link sent to {old_name} stops working. "
                              f"Send {new_name if new else 'the new customer'} the new version."})
    if await _money_refunds(db, order):
        plan.warnings.append({"code": "refund_owed", "message":
                              f"The money refunded to {old_name} is owed again, by {new_name if new else 'the new customer'}."})
    covered = (await db.execute(select(OrderLine.id).where(
        OrderLine.order_id == order.id, OrderLine.membership_id.isnot(None)).limit(1))).first()
    if covered:
        plan.warnings.append({"code": "plan_cover", "message":
                              f"Work covered by {old_name}'s plan goes back to full price."})
    for inv in plan.invoices:
        plan.warnings.append({"code": "draft_invoice", "message":
                              f"Draft invoice {inv.invoice_number} moves to {new_name if new else 'the new customer'} too."})
    # Whose item it is can only be changed with the right to manage items; a plan sold for the
    # item stays with the person who pays for it, and so does the item.
    if await has_perm(db, current, "can_manage_inventory"):
        from backend.services.memberships import live_on_device
        for d in await _job_devices(db, order):
            if d.client_id == old.id and not await live_on_device(db, order.org_id, d.id):
                plan.devices.append(d)
    return plan


async def _add_block(db: AsyncSession, plan: Plan) -> Optional[dict]:
    from backend.services.invoicing import invoice_orders
    for inv in plan.invoices:
        if inv.client_id:
            if plan.new is not None and inv.client_id != plan.new.id:
                return _block("invoice_other_customer", f"Invoice {inv.invoice_number} for this job is made out to "
                              "someone else. Pick that customer, or cancel the invoice first.", "billing")
        elif len(await invoice_orders(db, inv)) > 1:
            return _block("invoice_shared", f"Invoice {inv.invoice_number} covers several jobs. "
                          "Cancel it first, then add the customer.", "billing")
    return None


async def _change_block(db: AsyncSession, current, order: Order, plan: Plan) -> Optional[dict]:
    from backend.routers.engage import redemption_kind
    from backend.services.auth import has_perm
    from backend.services.currency import org_money
    from backend.services.invoice_money import is_locked
    from backend.services.invoicing import invoice_orders
    from backend.services.order_money import PAYABLE_LINK, reader_charge_in_flight
    who = (plan.old.name or "").strip() or "The customer"
    if await reader_charge_in_flight(db, order.id):
        return _block("card_in_progress", "A card payment for this job is in progress. Finish or cancel it first.", "billing")
    paid = await _paid(db, order, plan.invoices)
    if paid > 0:
        amount = f" {(await org_money(db, order.org_id))(paid)}" if await has_perm(db, current, "can_view_item_prices") else ""
        return _block("paid", f"{who} already paid{amount} on this job. Refund it, change the customer, "
                      "then take the payment again.", "billing")
    inv_ids = [i.id for i in plan.invoices]
    if (await db.execute(select(PaymentIntent.id).where(
            PaymentIntent.org_id == order.org_id, PaymentIntent.status.in_((*PAYABLE_LINK, "processing")),
            or_(PaymentIntent.order_id == order.id, PaymentIntent.invoice_id.in_(inv_ids or ["_"])))
            .limit(1))).first():
        return _block("pay_link_open", f"A payment link sent to {who} is still open. "
                      "Cancel the link first, then change the customer.", "billing")
    lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars().all()
    used = {redemption_kind(ln) for ln in lines} - {None}
    if used:
        what = {"giftcard": "gift card", "coupon": "coupon", "loyalty": "loyalty points"}[sorted(used)[0]]
        return _block("redemption", f"{who}'s {what} is used on this job. Take it off first, then change the customer.", "work")
    if any(ln.kind == "membership" for ln in lines):
        return _block("plan_sold", f"This job sells a plan to {who}. Take the plan off first, then change the customer.", "work")
    for inv in plan.invoices:
        if len(await invoice_orders(db, inv)) > 1:
            return _block("invoice_shared", f"Invoice {inv.invoice_number} covers several jobs. "
                          "Cancel it first, then change the customer.", "billing")
        if is_locked(inv) or float(inv.credited or 0) > 0:
            return _block("invoice_sent", f"Invoice {inv.invoice_number} was already issued to {who}. "
                          "Cancel it first, then change the customer.", "billing")
    return None


# ── Doing it ─────────────────────────────────────────────────────────────────
async def apply_change(db: AsyncSession, current, order: Order, plan: Plan, *, move_items: bool) -> None:
    """Carry out an unblocked plan. The caller holds the job's lock and commits."""
    old, new = plan.old, plan.new
    if old is not None:
        await _leave(db, current, order, plan)
    order.client_id = new.id
    if old is None:
        await _bring_money(db, order, plan, new.id, current.id)
    for inv in plan.invoices:
        if inv.client_id != new.id:
            inv.client_id = new.id
        if old is not None and inv.payer_client_id == old.id:
            inv.payer_client_id = None      # a payer picked on purpose (an insurer, say) stays
    await _move_records(db, order, old.id if old else None, new)
    await _give_items(db, current, order, plan, move_items)
    db.add(EventFeedItem(org_id=order.org_id, entity_type="order", entity_id=order.id, item_type=FEED_ITEM,
                         body="Customer changed" if old else "Customer added",
                         media_name=_ref(old.id if old else None, new.id), visibility="private",
                         author_name=current.name))
    await db.flush()
    from backend.services.audit import record
    await record(db, org_id=order.org_id, actor_id=current.id, action="order.customer_change",
                 entity_type="order", entity_id=order.id,
                 diff={"client_id": [old.id if old else None, new.id], "items_moved": len(plan.devices) if move_items else 0})
    if old is not None:
        await _drop_plan_cover(db, order)


async def synced_records(db: AsyncSession, org_id: str, plan: Plan, order_id: str) -> list[tuple]:
    """The new customer, then this job's invoices and payments that QuickBooks already has: they
    name the customer there too, so they are sent again."""
    from backend.models import IntegrationMapping
    pays = (await db.execute(select(Payment.id).where(
        Payment.order_id == order_id, Payment.client_id == plan.new.id))).scalars().all()
    ids = {i.id: "invoice" for i in plan.invoices} | {p: "payment" for p in pays}
    known = set((await db.execute(select(IntegrationMapping.local_id).where(
        IntegrationMapping.org_id == org_id, IntegrationMapping.integration == "qbo",
        IntegrationMapping.entity_type.in_(("invoice", "payment")),
        IntegrationMapping.local_id.in_(list(ids))))).scalars()) if ids else set()
    return [("contact", plan.new.id), *((kind, i) for i, kind in ids.items() if i in known)] if known else []


async def _leave(db: AsyncSession, current, order: Order, plan: Plan) -> None:
    """The old customer's side: their links, waiting messages and approval stop applying here."""
    from backend.routers.orders import start_estimate_version
    from backend.routers.returns import _put_back_on_job
    from backend.services.ledger import order_charge_net, post_contact_ledger
    for refund in await _money_refunds(db, order):
        await _put_back_on_job(db, current, order, refund)
    decided = (await db.execute(select(DocumentSignature.id).where(
        DocumentSignature.order_id == order.id, DocumentSignature.revision == (order.estimate_revision or 1))
        .limit(1))).first()
    shared = order.estimate_shared_revision == (order.estimate_revision or 1)
    if order.is_estimate and (decided or shared or order.estimate_approved_at or await _was_sent(db, order)):
        await start_estimate_version(db, current, order, "Customer changed")
    elif decided:
        order.estimate_revision = (order.estimate_revision or 1) + 1    # one answer per version, one per customer
    order.public_token = None           # not "turned off by the shop": the next send makes a new link
    order.signature = None              # theirs; the signed record itself is kept
    order.signature_blob_id = None
    await db.execute(update(NotificationLog).where(
        NotificationLog.org_id == order.org_id, NotificationLog.order_id == order.id,
        NotificationLog.scope == "client", NotificationLog.status.in_(("scheduled", "queued", "draft")))
        .values(status="skipped", error=CHANGED, claimed_at=None).execution_options(synchronize_session=False))
    # A rating asked of them and not given; what they did rate is kept, as theirs.
    await db.execute(delete(Feedback).where(Feedback.order_id == order.id, Feedback.submitted_at.is_(None))
                     .execution_options(synchronize_session=False))
    # Nothing is paid, so nothing may stay charged to them for this job either.
    left = await order_charge_net(db, plan.old.id, order.id)
    if left:
        await post_contact_ledger(db, order.org_id, plan.old.id, "charge", -left,
                                  note=f"Order {order.order_number} moved to another customer", ref_type="order",
                                  ref_id=order.id, created_by_id=current.id)


async def _bring_money(db: AsyncSession, order: Order, plan: Plan, client_id: str, actor_id: str) -> None:
    """Payments, refunds and credit notes from before there was a customer reach their balance now,
    written as each would have been at the time."""
    from backend.services.ledger import charge_jobless_invoice_money, post_contact_ledger
    rows = (await db.execute(select(Payment).where(
        _payments(order, plan.invoices), Payment.client_id.is_(None)).order_by(Payment.paid_at, Payment.id))).scalars().all()
    refunds: dict[str, float] = {}
    for p in rows:
        p.client_id = client_id
        amount = abs(float(p.amount or 0))
        if p.kind == "refund" and p.refund_id:      # one row per refund: deleting it later reverses by refund
            refunds[p.refund_id] = q2(refunds.get(p.refund_id, 0.0) + amount)
            continue
        kind, sign, what = {"refund": ("refund", 1, "Refund"), "prepayment": ("prepayment", -1, "Prepayment")}.get(
            p.kind, ("income", -1, "Payment"))
        await post_contact_ledger(db, order.org_id, client_id, kind, sign * amount,
                                  note=f"{what} for {order.order_number}", ref_type="payment", ref_id=p.id,
                                  created_by_id=actor_id)
    for rid, amount in refunds.items():
        await post_contact_ledger(db, order.org_id, client_id, "refund", amount,
                                  note=f"Refund for {order.order_number}", ref_type="refund", ref_id=rid,
                                  created_by_id=actor_id)
    for inv in plan.invoices:
        if inv.client_id:
            continue
        inv.client_id = client_id
        await charge_jobless_invoice_money(db, order.org_id, inv, [p for p in rows if p.invoice_id == inv.id], actor_id)
        for cn in (await db.execute(select(CreditNote).where(
                CreditNote.org_id == order.org_id, CreditNote.invoice_id == inv.id,
                CreditNote.client_id.is_(None)))).scalars().all():
            cn.client_id = client_id
            if cn.status == "issued":
                await post_contact_ledger(db, order.org_id, client_id, "credit_note", -abs(float(cn.total or 0)),
                                          note=f"Credit note {cn.number} (invoice {inv.invoice_number})",
                                          ref_type="credit_note", ref_id=cn.id, created_by_id=actor_id)


async def _move_records(db: AsyncSession, order: Order, old_id: Optional[str], new: Client) -> None:
    """The job's booking, tasks and (from a job with nobody on it) goods returns and ratings follow."""
    def was(col):
        return col == old_id if old_id else col.is_(None)
    await db.execute(update(Appointment).where(
        Appointment.org_id == order.org_id, Appointment.order_id == order.id, was(Appointment.client_id))
        .values(client_id=new.id, client_name=new.name, client_phone=new.phone, client_email=new.email)
        .execution_options(synchronize_session=False))
    for model in ((Task,) if old_id else (Task, ClientReturn, Feedback)):
        await db.execute(update(model).where(
            model.org_id == order.org_id, model.order_id == order.id, was(model.client_id))
            .values(client_id=new.id).execution_options(synchronize_session=False))


async def _give_items(db: AsyncSession, current, order: Order, plan: Plan, move_items: bool) -> None:
    from backend.routers.assets import _log_asset, _owner_ref, change_owner
    moving = {d.id for d in plan.devices} if move_items else set()
    for d in await _job_devices(db, order):
        if d.id in moving:
            await change_owner(db, current, d, plan.new.id, note=f"With {order.order_number}")
        elif d.client_id is None and d.owner_type == "client":     # came in with nobody: now it has an owner
            before = _owner_ref(d)
            d.client_id = plan.new.id
            await _log_asset(db, order.org_id, d.id, "owner", from_zone=before, to_zone=_owner_ref(d),
                             note=f"With {order.order_number}", by=current.id)


async def _drop_plan_cover(db: AsyncSession, order: Order) -> None:
    from backend.routers.feed import log_system_event
    from backend.routers.orders import _calc_line, _recalc_order
    from backend.services.memberships import check_order_lines
    covered = (await db.execute(select(OrderLine.id).join(Membership, Membership.id == OrderLine.membership_id).where(
        OrderLine.order_id == order.id, Membership.client_id != order.client_id))).scalars().all()
    if not covered:
        return
    # Counted at an earlier close of this job: the visit isn't theirs any more, so it goes back.
    await db.execute(delete(MembershipUsage).where(MembershipUsage.order_line_id.in_(covered))
                     .execution_options(synchronize_session=False))
    dropped = await check_order_lines(db, order)
    for ln in dropped:
        ln.total = _calc_line(ln)
    await _recalc_order(db, order)
    if dropped:
        await log_system_event(db, order.org_id, "order", order.id,
                               "Plan no longer covers: " + ", ".join(ln.description for ln in dropped))
