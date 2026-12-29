"""What a work order has actually been paid — one definition for every money path.

Before this, "balance due" was computed four different ways (total − prepayment_total in pay
links / tech / engage; Payment sums in pay_order; Payment sums ignoring Refund rows in the refund
cap), so an in-store payment didn't reduce the pay-link balance (customers charged twice) and
refunds made through /returns/refunds were invisible to the cap (repeatable refunds).

Conventions every writer follows:
- Money in for an order is a Payment with order_id set and kind "payment" or "prepayment".
- Money back is a Payment with kind "refund" and a positive amount (the Refund row is the
  document; the Payment is what the balance math counts).
"""
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Invoice, Order, Payment, PaymentIntent
from backend.services.money import q2


def refuse_archived(order) -> None:
    """A deleted (archived) job takes no money and gets no invoice: what it had taken was given
    back when it was archived, so a new payment would be cash in the till against nothing and
    phantom credit on the client. Restoring the job reopens it."""
    if order is not None and getattr(order, "archived", False):
        from fastapi import HTTPException
        raise HTTPException(409, "This job was deleted. Restore it first.")


async def paid_and_refunded(db: AsyncSession, order_id: str) -> tuple[float, float]:
    rows = (await db.execute(
        select(Payment.kind, func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.order_id == order_id).group_by(Payment.kind))).all()
    by_kind = {k: float(v or 0) for k, v in rows}
    paid = by_kind.get("payment", 0.0) + by_kind.get("prepayment", 0.0)
    refunded = abs(by_kind.get("refund", 0.0))
    return q2(paid), q2(refunded)


async def net_paid(db: AsyncSession, order_id: str) -> float:
    paid, refunded = await paid_and_refunded(db, order_id)
    return q2(paid - refunded)


async def credited(db: AsyncSession, order_id: str) -> float:
    """Issued credit notes on the (non-cancelled) invoices billing this order — they lower what's
    owed. An invoice billing several orders shares its credit between them by order total."""
    from backend.models import InvoiceOrder
    linked = select(InvoiceOrder.invoice_id).where(InvoiceOrder.order_id == order_id)
    invs = (await db.execute(select(Invoice).where(
        (Invoice.order_id == order_id) | Invoice.id.in_(linked), Invoice.credited > 0,
        Invoice.status.notin_(("void", "voided", "cancelled", "canceled"))))).scalars().all()
    total = 0.0
    for inv in invs:
        # Every order the invoice bills: its links plus the primary order_id (invoices created by a
        # payment had no link row for it, so attaching a second order left the primary unlinked).
        oids = set((await db.execute(select(InvoiceOrder.order_id).where(
            InvoiceOrder.invoice_id == inv.id))).scalars().all()) | ({inv.order_id} if inv.order_id else set())
        if len(oids) <= 1:
            total += float(inv.credited or 0)
            continue
        amounts = dict((await db.execute(select(Order.id, Order.total).where(Order.id.in_(oids)))).all())
        whole = sum(float(v or 0) for v in amounts.values())
        share = float(amounts.get(order_id) or 0) / whole if whole else 1 / len(oids)
        total += float(inv.credited or 0) * share
    return q2(total)


async def balance_due(db: AsyncSession, order: Order) -> float:
    """Amount still owed on the order (never negative), net of payments, credit notes and what
    was written off when the job was dropped."""
    return q2(max(0.0, float(order.total or 0) - float(getattr(order, "written_off", 0) or 0)
                  - await net_paid(db, order.id) - await credited(db, order.id)))


async def resync_write_off(db: AsyncSession, order: Order, actor_id: str | None = None) -> None:
    """A dropped job's write-off follows the money the shop actually kept: when money comes back
    to the customer (a refund) after the job was dropped, the written-off part grows by the same
    amount and the customer's ledger charge shrinks with it — so a refund never revives a debt.
    No-op for any job that isn't in a dropped status. Caller commits."""
    from backend.models import OrderStatus
    grp = (await db.execute(select(OrderStatus.status_group).where(
        OrderStatus.org_id == order.org_id, OrderStatus.key == order.status,
        OrderStatus.record_type == "work_order"))).scalars().first()
    if grp != "dropped" or order.is_estimate:
        return
    order.written_off = q2(max(0.0, float(order.total or 0) - await credited(db, order.id)
                               - await net_paid(db, order.id)))
    if order.client_id:
        from backend.services.ledger import order_charge_net, post_contact_ledger
        delta = q2(float(order.total or 0) - float(order.written_off) - await order_charge_net(db, order.client_id, order.id))
        if delta:
            await post_contact_ledger(db, order.org_id, order.client_id, "charge", delta,
                                      note=f"Order {order.order_number} dropped: write-off updated",
                                      ref_type="order", ref_id=order.id, created_by_id=actor_id)


async def deletion_marks(db: AsyncSession, org_id: str, rows) -> dict[str, dict]:
    """How a payment list shows a job that was deleted (as Orderry crosses its payments out):
    {payment id: {"cancelled", "job_deleted"}}. ``cancelled``: taken before the job was deleted, so
    it was given back and no longer counts, also after a restore. ``job_deleted``: the refund that
    gave it back. The figures never read these."""
    from backend.models import AuditLog
    ids = {p.order_id for p in rows if p.order_id}
    if not ids:
        return {}
    deleted = dict((await db.execute(select(AuditLog.entity_id, func.max(AuditLog.created_at)).where(
        AuditLog.org_id == org_id, AuditLog.entity_type == "order", AuditLog.entity_id.in_(ids),
        AuditLog.action == "order.archive").group_by(AuditLog.entity_id))).all())
    now = set((await db.execute(select(Order.id).where(
        Order.org_id == org_id, Order.id.in_(ids), Order.archived == True))).scalars())  # noqa: E712
    out = {}
    for p in rows:
        at, ref = deleted.get(p.order_id), p.reference or ""       # as orders._archive_order writes it
        back = p.kind == "refund"
        out[p.id] = {
            "cancelled": not back and (p.order_id in now or bool(at and p.paid_at and p.paid_at <= at)),
            "job_deleted": back and (ref.startswith("Archive refund:")
                                     or ref == "Back to the customer's balance: job deleted")}
    return out


def invoice_job_shares(org_id: Optional[str] = None, only=None):
    """Subquery of (invoice_id, order_id, share): each job an invoice bills (its links plus the
    primary order_id) and its share of that invoice — by job total, equal shares when the totals
    are 0, the whole invoice for a single job. The one rule for splitting an invoice's credit
    notes between its jobs (`credited`, `balances_due`, and the reports in services/revenue).
    `org_id` keeps both branches to that shop's invoices (PERF-08: `invoice_orders` has no
    org_id, and the unscoped link branch read every shop's links on every revenue query).
    `only`: an SQL condition on Invoice keeping just the invoices the caller needs (those with a
    credit note, say). An invoice's shares depend only on its own jobs, so they are the same with or
    without it; it spares splitting every invoice the shop ever wrote when a handful are needed."""
    from sqlalchemy import case, union
    from backend.models import InvoiceOrder
    links = select(InvoiceOrder.invoice_id.label("invoice_id"), InvoiceOrder.order_id.label("order_id"))
    primary = (select(Invoice.id.label("invoice_id"), Invoice.order_id.label("order_id"))
               .where(Invoice.order_id.isnot(None)))
    if org_id is not None or only is not None:
        links = links.join(Invoice, Invoice.id == InvoiceOrder.invoice_id)
    if org_id is not None:
        links = links.where(Invoice.org_id == org_id)
        primary = primary.where(Invoice.org_id == org_id)
    if only is not None:
        links, primary = links.where(only), primary.where(only)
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


def with_credit_note(org_id: str):
    """SQL condition on Invoice: it has an issued credit note of this shop (the only invoices whose
    shares the revenue figures read). The shop's notes are read once per statement (a correlated
    EXISTS made SQLite read them all again for every invoice)."""
    from backend.models import CreditNote
    return Invoice.id.in_(select(CreditNote.invoice_id).where(
        CreditNote.org_id == org_id, CreditNote.status == "issued", CreditNote.invoice_id.isnot(None)))


def balances_due(org_id: str):
    """`balance_due` for every order of a shop in one query: a subquery of (order_id, owed). Same
    rules (total − what was written off when the job was dropped − payments net of refunds −
    credit notes, an invoice billing several orders sharing its credit by order total, never
    below 0), so reports agree with the job screen."""
    from sqlalchemy import case, literal_column
    void = ("void", "voided", "cancelled", "canceled")
    # only the invoices with something credited are split (the status check is below); inline 0, so
    # the shares add no bound parameter (test_launch_b8_scale)
    sh = invoice_job_shares(org_id=org_id, only=Invoice.credited > literal_column("0"))
    credit = (select(sh.c.order_id, func.sum(Invoice.credited * sh.c.share).label("credited"))
              .join(Invoice, Invoice.id == sh.c.invoice_id)
              .where(Invoice.org_id == org_id, Invoice.credited > 0, Invoice.status.notin_(void))
              .group_by(sh.c.order_id).subquery())
    paid = (select(Payment.order_id,
                   func.sum(case((Payment.kind.in_(("payment", "prepayment")), Payment.amount),
                                 (Payment.kind == "refund", -func.abs(Payment.amount)), else_=0)).label("net"))
            .join(Order, Order.id == Payment.order_id).where(Order.org_id == org_id)
            .group_by(Payment.order_id).subquery())
    owed = (func.coalesce(Order.total, 0) - func.coalesce(Order.written_off, 0)
            - func.coalesce(paid.c.net, 0) - func.coalesce(credit.c.credited, 0))
    return (select(Order.id.label("order_id"), case((owed > 0, owed), else_=0).label("owed"))
            .outerjoin(paid, paid.c.order_id == Order.id)
            .outerjoin(credit, credit.c.order_id == Order.id)
            .where(Order.org_id == org_id).subquery())


async def overpaid(db: AsyncSession, order: Order) -> float:
    """Amount received beyond the order total (refundable as overpayment)."""
    # A negative total (older data, before the floor in _recalc_order) never counts as money owed back.
    return q2(max(0.0, await net_paid(db, order.id) - max(float(order.total or 0), 0.0)))


async def apply_deposits(db: AsyncSession, inv: Invoice, order: Order) -> float:
    """Put the job's deposits on its invoice (B3). A prepayment is taken before any invoice exists,
    so it was never counted on the invoice: a fully paid job's invoice stayed Partial and Home
    offered to "Remind" the customer. Links each loose prepayment to ``inv``, raises amount_paid
    (never beyond the total) and settles the status. Idempotent. Returns the amount applied.
    Caller commits."""
    from backend.services.invoicing import settle_status
    loose = (await db.execute(select(Payment).where(
        Payment.order_id == order.id, Payment.kind == "prepayment",
        Payment.invoice_id.is_(None)))).scalars().all()
    applied = 0.0
    for p in loose:
        room = q2(float(inv.total or 0) - float(inv.amount_paid or 0))
        if room <= 0:
            break
        p.invoice_id = inv.id
        add = min(float(p.amount or 0), room)
        from backend.services.money import add_to_column
        await add_to_column(db, inv, "amount_paid", add)         # atomic, like _credit
        applied = q2(applied + add)
    if applied:
        settle_status(inv)
    return applied


async def open_receivables(db: AsyncSession, order_ids: list[str]) -> float:
    """"To collect": what the given jobs (all of one shop) still owe, by `balances_due` (totals
    less write-offs, money taken net of refunds and credit notes), summed in the database."""
    if not order_ids:
        return 0.0
    org_id = (await db.execute(select(Order.org_id).where(Order.id == order_ids[0]))).scalar()
    if not org_id:
        return 0.0
    due = balances_due(org_id)
    return q2(float((await db.execute(select(func.coalesce(func.sum(due.c.owed), 0))
                                      .where(due.c.order_id.in_(order_ids)))).scalar() or 0))


async def primary_invoice(db: AsyncSession, order_id: str):
    """The invoice money for this order should land on: the newest one still open, else the
    newest. Orders can carry several invoices (sub-invoices, invoices attached later), and the
    old scalar_one_or_none() lookups 500'd with MultipleResultsFound once they did."""
    invs = (await db.execute(select(Invoice).where(Invoice.order_id == order_id)
                             .order_by(Invoice.created_at.desc()))).scalars().all()
    open_ = [i for i in invs if (i.status or "") not in ("paid", "void", "voided", "cancelled", "canceled")]
    return (open_ or invs or [None])[0]


async def cancel_open_pay_links(db: AsyncSession, order: Order) -> int:
    """Once nothing is owed, kill unpaid pay links so a stale link can't charge the customer
    again. Caller commits."""
    if await balance_due(db, order) > 0:
        return 0
    open_ = (await db.execute(select(PaymentIntent).where(
        PaymentIntent.order_id == order.id,
        PaymentIntent.status.in_(["created", "viewed", "pending"])))).scalars().all()
    for i in open_:
        await revoke_pay_link(db, i)
    return len(open_)


async def revoke_links_above_balance(db: AsyncSession, inv: Invoice) -> int:
    """After a credit note lowers what's owed, a pay link sent for the old amount would charge
    the customer too much: revoke every open link (on the invoice or the orders it bills) for more
    than the new balance. Staff can send a fresh link for the right amount. Caller commits."""
    from backend.models import InvoiceOrder
    from backend.services.invoicing import balance_due as invoice_due
    oids = set((await db.execute(select(InvoiceOrder.order_id).where(
        InvoiceOrder.invoice_id == inv.id))).scalars().all()) | ({inv.order_id} if inv.order_id else set())
    due = {None: invoice_due(inv)}
    for o in (await db.execute(select(Order).where(Order.id.in_(oids)))).scalars().all() if oids else []:
        due[o.id] = await balance_due(db, o)
    cond = PaymentIntent.invoice_id == inv.id
    if oids:
        cond = cond | PaymentIntent.order_id.in_(oids)
    open_ = (await db.execute(select(PaymentIntent).where(
        cond, PaymentIntent.status.in_(["created", "viewed", "pending"])))).scalars().all()
    n = 0
    for i in open_:
        limit = due.get(i.order_id, due[None]) if i.order_id else due[None]
        if q2(float(i.amount or 0)) > q2(limit):
            await revoke_pay_link(db, i)
            n += 1
    return n


async def revoke_pay_link(db: AsyncSession, intent: PaymentIntent) -> None:
    """Cancel an unpaid link here AND close it at the provider. Cancelling only our row left the
    Stripe/Square checkout payable, so a customer holding an old link could still pay it.
    Caller commits."""
    intent.status = "canceled"
    if intent.provider == "stripe" and intent.provider_ref:
        await _expire_stripe_checkout(db, intent)
    elif intent.provider == "square" and intent.provider_link_id:
        await _delete_square_link(db, intent)


async def _expire_stripe_checkout(db: AsyncSession, intent: PaymentIntent) -> bool:
    """Close the Stripe-hosted checkout too, so a customer holding the old link can't pay on
    Stripe's page after the order is settled (B3). Best effort: if Stripe can't be reached the
    link is still cancelled here, and a late payment is still recorded (as an overpayment)
    rather than lost."""
    import logging

    import httpx

    from backend.services import org_creds
    from backend.services.payment_guard import LivePaymentsRefused
    try:
        key = (await org_creds.effective(db, intent.org_id, "stripe", own_only=True)).get("secret_key")
    except LivePaymentsRefused:
        return False   # F4: live keys refused on this server; the link is still cancelled here
    if not key:
        return False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"https://api.stripe.com/v1/checkout/sessions/{intent.provider_ref}/expire",
                                  auth=(key, ""))
        return r.status_code == 200
    except httpx.HTTPError:
        logging.getLogger("tekly.payments").warning("could not expire Stripe checkout for intent %s", intent.id)
        return False


async def _delete_square_link(db: AsyncSession, intent: PaymentIntent) -> bool:
    """Delete the Square payment link so the customer can't pay on Square's page after the
    order is settled (B3). Best effort, like the Stripe expiry. Links created before the link
    id was stored (migration dp144q1) can't be closed this way."""
    import logging

    import httpx

    from backend.services import org_creds
    from backend.services.payment_guard import LivePaymentsRefused
    from backend.services.payments import SquareGateway
    try:
        c = await org_creds.effective(db, intent.org_id, "square", own_only=True)
    except LivePaymentsRefused:
        return False   # F4: live keys refused on this server; the link is still cancelled here
    token = c.get("access_token")
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.delete(
                f"{SquareGateway.base_url(c.get('env'))}/v2/online-checkout/payment-links/{intent.provider_link_id}",
                headers={"Authorization": f"Bearer {token}", "Square-Version": "2024-06-04"})
        return r.status_code == 200
    except httpx.HTTPError:
        logging.getLogger("tekly.payments").warning("could not delete Square link for intent %s", intent.id)
        return False


# Reader charges still in flight: "pending" waits for the card, "processing" is approved but not
# yet posted. While one exists, recording other money (or changing the balance) collects twice.
READER_IN_FLIGHT = ("pending", "processing")


async def reader_charge_in_flight(db: AsyncSession, order_id: str | None) -> bool:
    if not order_id:
        return False
    from backend.models import TerminalCharge
    return (await db.execute(select(TerminalCharge.id).where(
        TerminalCharge.order_id == order_id, TerminalCharge.status.in_(READER_IN_FLIGHT))
        .limit(1))).scalar_one_or_none() is not None


async def unrefunded_reader_money(db: AsyncSession, order_id: str) -> float:
    """Card money taken on a reader for this order and not yet given back on the reader."""
    from backend.models import TerminalCharge
    rows = (await db.execute(select(TerminalCharge.amount, TerminalCharge.refunded_amount).where(
        TerminalCharge.order_id == order_id, TerminalCharge.status == "succeeded"))).all()
    return q2(sum(float(a or 0) - float(r or 0) for a, r in rows))
