"""Build 124 — the unified contact settlement ledger.

Since build 114 a supplier *is* a contact (``Supplier.client_id`` points back at the
unified ``Client`` row), so there is exactly **one** ledger per contact and one honest
balance, whether that contact is a customer, a vendor, or both. Every mutual movement of
goods, services and cash appends a row here and moves the contact's running balance in
lockstep, so the Balance tab can show a full, audited statement the way Orderry does
instead of a bare number.

Sign convention (single source of truth):

    +amount  → the contact owes us      (accounts receivable)
    -amount  → we owe the contact       (store credit / accounts payable)

Rows are written through :func:`post_contact_ledger` only, so the ledger and the
``Client.balance`` mirror can never silently disagree.

Entry types used across the app:
    charge          a completed work order's total is billed to the client   (+)
                    (ref_type "invoice_payment": invoice money paid for no job)
    income          a payment received against an order                      (-)
    prepayment      money taken before the work is billed                    (-)
    refund          an over-payment handed back to the client                (+)
    advance         manual: client pays money in                             (-)
    payout          manual: we return money to the client                    (+)
    adjustment      manual: signed correction                                (±)
    write_off       unpaid balance of a dropped job written off (reversed on reopen) (±)
    posting         goods received from a supplier on credit                 (-)
    purchase_return goods returned to a supplier on credit                   (+)
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Client, ClientLedgerEntry
from backend.services.currency import group_amount
from backend.services.money import q2


async def post_contact_ledger(
    db: AsyncSession,
    org_id: str,
    client_id: Optional[str],
    entry_type: str,
    amount: float,
    *,
    note: Optional[str] = None,
    ref_type: Optional[str] = None,
    ref_id: Optional[str] = None,
    created_by_id: Optional[str] = None,
) -> Optional[ClientLedgerEntry]:
    """Append one movement to a contact's ledger and move its balance by ``amount``.

    Returns the created entry, or ``None`` when there is no contact to post against or
    the amount rounds to zero (so callers can fire unconditionally). Does not commit —
    the caller owns the transaction boundary.
    """
    if not client_id:
        return None
    amt = q2(float(amount or 0))
    if amt == 0:
        return None
    entry = ClientLedgerEntry(
        org_id=org_id, client_id=client_id, entry_type=entry_type, amount=amt,
        note=note, ref_type=ref_type, ref_id=ref_id, created_by_id=created_by_id,
    )
    db.add(entry)
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == org_id))).scalar_one_or_none()
    if c is not None:
        from backend.services.money import add_to_column
        await add_to_column(db, c, "balance", amt)
    return entry


async def adjust_supplier_ap(
    db: AsyncSession,
    org_id: str,
    supplier,
    delta: float,
    *,
    entry_type: str = "posting",
    note: Optional[str] = None,
    ref_type: Optional[str] = None,
    ref_id: Optional[str] = None,
    created_by_id: Optional[str] = None,
) -> float:
    """The single write-path for a supplier's AP balance (build 144ax).

    ``Supplier.balance`` (a running column, + = we owe them) and the linked contact ledger
    (- = we owe them) are two views of the same debt. Previously every receipt/return/posting
    site updated both by hand, which let them drift — e.g. the column took a raw float while the
    ledger took a quantized one, or a delete reversed the column without the ledger. This routes
    both through one function so they move by the SAME quantized amount, every time.

    ``delta`` is the supplier-side change (+delta = we owe more). The column moves by +delta and
    the contact ledger by -delta. A supplier with no linked contact just moves the column. Does
    not commit — the caller owns the transaction.
    """
    d = q2(delta)
    from backend.services.money import add_to_column
    await add_to_column(db, supplier, "balance", d)
    await post_contact_ledger(db, org_id, getattr(supplier, "client_id", None), entry_type, -d,
                              note=note, ref_type=ref_type, ref_id=ref_id, created_by_id=created_by_id)
    return supplier.balance


async def order_charge_net(db: AsyncSession, client_id: Optional[str], order_id: str) -> float:
    """Net of every ``charge`` row already posted for one order.

    Used to make close/reopen idempotent and to absorb total edits: on close we post the
    *difference* needed to reach the order total; on reopen we post the negative of the
    running net. Repeated closes therefore never double-bill.
    """
    if not client_id:
        return 0.0
    total = (await db.execute(
        select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
            ClientLedgerEntry.client_id == client_id,
            ClientLedgerEntry.ref_type == "order",
            ClientLedgerEntry.ref_id == order_id,
            ClientLedgerEntry.entry_type == "charge",
        )
    )).scalar() or 0
    return q2(float(total))


async def credit_paid(db: AsyncSession, order_id: Optional[str]) -> float:
    """What has been paid on one job out of client credit ("pay from balance"), net of any
    refund booked against the balance."""
    if not order_id:
        return 0.0
    from sqlalchemy import case

    from backend.models import Payment
    amt = func.abs(func.coalesce(Payment.amount, 0))
    return q2(float((await db.execute(select(func.coalesce(func.sum(
        case((Payment.kind == "refund", -amt), else_=amt)), 0)).where(
        Payment.order_id == order_id, Payment.method == "balance"))).scalar() or 0))


async def credit_spent_target(db: AsyncSession, order) -> float:
    """The charge a job that isn't closed carries on the ledger: the client credit already spent
    on it (never more than the job is worth). A job paid from credit keeps that credit spent while
    it moves between open statuses or is reopened, so the credit can't pay a second job (H6). An
    archived job carries nothing: archiving gives that credit back."""
    if getattr(order, "archived", False):
        return 0.0
    worth = float(order.total or 0) - float(getattr(order, "written_off", 0) or 0)
    return q2(max(0.0, min(worth, await credit_paid(db, order.id))))


def _open_jobs(org_id: str, client_id: str):
    """The client's jobs whose money is still held for them: not archived and not closed (an
    estimate, or a work order in a status that isn't terminal, as the status change decides it,
    with the same built-in fallback)."""
    from sqlalchemy import or_

    from backend.models import Order, OrderStatus
    active = select(OrderStatus.key).where(OrderStatus.org_id == org_id, OrderStatus.active == True,  # noqa: E712
                                           OrderStatus.record_type == "work_order")
    terminal = active.where(OrderStatus.is_terminal == True)  # noqa: E712
    status = func.coalesce(Order.status, "")
    return select(Order.id).where(
        Order.org_id == org_id, Order.client_id == client_id,
        func.coalesce(Order.archived, False) == False,  # noqa: E712
        or_(Order.is_estimate == True,  # noqa: E712
            ~status.in_(terminal) & (status.in_(active) | ~status.in_(("done", "closed", "delivered")))))


async def _held_rows(db: AsyncSession, org_id: str, client_id: str, order_id: Optional[str]) -> float:
    """Net of the ledger rows that aren't free credit when paying for ``order_id``: that job's own
    rows (its charges and the money taken for it), the money taken for every other open job of
    the client (held for that job until it is billed; its credit-spend charge still counts), and
    a credit note on another open job's invoice up to what that job still owes (it lowers that
    job's bill, so it isn't money to pay a different job with: B3 recheck review). The part of a
    credit note beyond what its job still owes is real credit (a job already paid in full)."""
    from sqlalchemy import or_

    from backend.models import Payment
    open_jobs = _open_jobs(org_id, client_id)
    held = Payment.order_id.in_(open_jobs)
    if order_id:
        held = or_(held, Payment.order_id == order_id)
    conds = (ClientLedgerEntry.ref_type == "payment") & ClientLedgerEntry.ref_id.in_(
        select(Payment.id).where(held))
    if order_id:
        conds = conds | ((ClientLedgerEntry.ref_type == "order") & (ClientLedgerEntry.ref_id == order_id))
    total = float((await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
        ClientLedgerEntry.client_id == client_id, conds))).scalar() or 0)
    return total + await _held_credit_notes(db, org_id, client_id, order_id, open_jobs) \
        + await _owed_as_supplier(db, org_id, client_id)


async def _owed_as_supplier(db: AsyncSession, org_id: str, client_id: str) -> float:
    """What the shop owes this contact for goods they supplied (negative), which is in the same
    ledger. It is paid from Suppliers: read as customer credit, it paid their repair bill and was
    then paid to them again."""
    from backend.services.reconcile import SUPPLIER_LEDGER_REFS
    return min(0.0, float((await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
        ClientLedgerEntry.org_id == org_id, ClientLedgerEntry.client_id == client_id,
        ClientLedgerEntry.ref_type.in_(SUPPLIER_LEDGER_REFS)))).scalar() or 0))


async def _held_credit_notes(db: AsyncSession, org_id: str, client_id: str, order_id: Optional[str],
                             open_jobs) -> float:
    """The (negative) part of credit notes on the client's other open jobs that is still held for
    them: per invoice, at most what its open jobs still owe (their totals less the money taken)."""
    from backend.models import CreditNote, Invoice, InvoiceOrder, Order, Payment
    other_open = open_jobs.where(Order.id != order_id) if order_id else open_jobs
    noted = (await db.execute(
        select(CreditNote.invoice_id, func.coalesce(func.sum(ClientLedgerEntry.amount), 0))
        .join(CreditNote, CreditNote.id == ClientLedgerEntry.ref_id)
        .where(ClientLedgerEntry.client_id == client_id, ClientLedgerEntry.ref_type == "credit_note",
               CreditNote.org_id == org_id, CreditNote.invoice_id.isnot(None))
        .group_by(CreditNote.invoice_id))).all()
    if not noted:
        return 0.0
    open_ids = set((await db.execute(other_open)).scalars().all())
    held = 0.0
    for invoice_id, amount in noted:
        noted_amount = -float(amount or 0)          # a credit note's ledger row is negative
        if noted_amount <= 0:
            continue
        jobs = set((await db.execute(select(Invoice.order_id).where(Invoice.id == invoice_id))).scalars().all())
        jobs |= set((await db.execute(select(InvoiceOrder.order_id).where(
            InvoiceOrder.invoice_id == invoice_id))).scalars().all())
        jobs = {j for j in jobs if j in open_ids}
        if not jobs:
            continue
        cost = float((await db.execute(select(func.coalesce(func.sum(Order.total), 0)).where(
            Order.id.in_(jobs)))).scalar() or 0)
        taken = -float((await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
            ClientLedgerEntry.client_id == client_id, ClientLedgerEntry.ref_type == "payment",
            ClientLedgerEntry.ref_id.in_(select(Payment.id).where(Payment.order_id.in_(jobs)))))).scalar() or 0)
        held -= min(noted_amount, max(0.0, cost - taken))
    return held


async def available_credit(db: AsyncSession, org_id: str, client_id: Optional[str],
                           order_id: Optional[str] = None) -> float:
    """Client money the shop already holds that can pay for something (B3, H6).

    It is the balance without the rows of :func:`_held_rows` (this job's charge and the money
    taken for it, and money held on the client's other open jobs), less what this job has already
    been paid from credit: that part is earmarked against its charge. A "pay from balance" moves
    no money: it marks the job paid out of that credit and spends it through
    :func:`spend_credit`. Money for an invoice's own (job-less) lines paid by other methods is
    billed as it is paid (:func:`charge_jobless_invoice_money`), so it never reads as credit."""
    if not client_id:
        return 0.0
    # No row lock here: two balance-pays at once are serialised by spend_credit's guarded UPDATE.
    bal = (await db.execute(select(Client.balance).where(
        Client.id == client_id, Client.org_id == org_id))).scalar() or 0
    held = await _held_rows(db, org_id, client_id, order_id)
    return q2(max(0.0, -(float(bal) - held) - await credit_paid(db, order_id)))


# How a movement made by hand on the Balance tab is marked: with the cashbox its money went through,
# or as credit no money came in for. Older rows carry neither (see `_was_paid_in`).
CASHBOX, NO_CASH = "cashbox", "no_cash"


async def _was_paid_in(db: AsyncSession, org_id: str, rows) -> set[str]:
    """Which older, unmarked advances put money in a cashbox: the ones with their own cash row,
    written in the same save. Each cash row vouches for one advance."""
    from datetime import timedelta

    from backend.models import Transaction
    old = [r for r in rows if r.entry_type == "advance" and r.ref_type is None and r.amount < 0]
    if not old:
        return set()
    near = timedelta(seconds=5)
    # not by customer: a merge moves the ledger rows but leaves the cash row's ref_id behind
    cash = list((await db.execute(select(Transaction.amount, Transaction.created_at).where(
        Transaction.org_id == org_id, Transaction.ref_type == "client", Transaction.txn_type == "income",
        Transaction.status != "deleted",
        Transaction.created_at >= old[0].created_at - near,
        Transaction.created_at <= old[-1].created_at + near))).all())
    paid = set()
    for r in old:
        hit = next((c for c in cash if q2(c.amount) == q2(-r.amount) and abs(c.created_at - r.created_at) <= near), None)
        if hit:
            cash.remove(hit)
            paid.add(r.id)
    return paid


class _Groups:
    """Which documents settle each other: a job with its payments and refunds, and every job and
    invoice billed together. Read apart, a payment written after its job's charge looked like new
    money, and hand-added credit of the same amount came out as cash."""

    def __init__(self):
        self.up: dict = {}

    def root(self, k):
        while self.up.get(k, k) != k:
            k = self.up[k]
        return k

    def join(self, a, b):
        self.up[self.root(a)] = self.root(b)


def _bill(order_id, invoice_id):
    return ("order", order_id) if order_id else ("invoice", invoice_id) if invoice_id else None


async def hand_credit(db: AsyncSession, org_id: str, client_id: str) -> tuple[float, dict[str, float]]:
    """The customer's credit that no money came in for (owner rule, 28 Dec 2026): it can be spent in
    the shop, never handed out. Returns (what is left of it, {job id: how much of it paid that job}).

    It comes from credit added by hand and from credit notes beyond the money taken on what they
    credit. The ledger is read in time order, each job as the net of its own rows, so closing,
    paying and undoing in any order give the same answer. "Pay from balance" uses hand-added
    credit before the customer's own money. What the shop owes the contact as a supplier is left out."""
    from backend.models import CreditNote, Invoice, InvoiceOrder, Payment, Refund
    from backend.services.reconcile import SUPPLIER_LEDGER_REFS
    rows = [r for r in (await db.execute(select(
        ClientLedgerEntry.id, ClientLedgerEntry.entry_type, ClientLedgerEntry.amount, ClientLedgerEntry.ref_type,
        ClientLedgerEntry.ref_id, ClientLedgerEntry.created_at).where(
        ClientLedgerEntry.org_id == org_id, ClientLedgerEntry.client_id == client_id)
        .order_by(ClientLedgerEntry.created_at, ClientLedgerEntry.id))).all()
        if r.ref_type not in SUPPLIER_LEDGER_REFS]

    def ids(*kinds):
        return [r.ref_id for r in rows if r.ref_type in kinds and r.ref_id]

    pays = {p.id: p for p in (await db.execute(select(
        Payment.id, Payment.order_id, Payment.invoice_id, Payment.kind, Payment.method, Payment.amount,
        Payment.paid_at, Payment.voided_at).where(
        (Payment.client_id == client_id) | Payment.id.in_(ids("payment", "invoice_payment")))
        .execution_options(include_voided=True))).all()}
    refund_job = dict((await db.execute(select(Refund.id, Refund.order_id).where(
        Refund.id.in_(ids("refund", "refund_void"))))).all())
    note_inv = dict((await db.execute(select(CreditNote.id, CreditNote.invoice_id).where(
        CreditNote.id.in_(ids("credit_note"))))).all())
    jobs = {r.ref_id for r in rows if r.ref_type == "order"} | {p.order_id for p in pays.values() if p.order_id}
    invs = {p.invoice_id for p in pays.values() if p.invoice_id} | {i for i in note_inv.values() if i}
    groups = _Groups()
    for q in (select(Invoice.id, Invoice.order_id).where(
                  Invoice.org_id == org_id, Invoice.order_id.isnot(None), Invoice.order_id.in_(jobs) | Invoice.id.in_(invs)),
              select(InvoiceOrder.invoice_id, InvoiceOrder.order_id).where(
                  InvoiceOrder.order_id.in_(jobs) | InvoiceOrder.invoice_id.in_(invs))):
        for iid, oid in (await db.execute(q)).all():
            groups.join(("order", oid), ("invoice", iid))

    def key(r):
        if r.ref_type in ("order", "invoice"):
            k = (r.ref_type, r.ref_id)
        elif r.ref_type in ("payment", "invoice_payment") and r.ref_id in pays:
            k = _bill(pays[r.ref_id].order_id, pays[r.ref_id].invoice_id)
        else:
            k = _bill(refund_job.get(r.ref_id), None) if r.ref_type in ("refund", "refund_void") else None
        return groups.root(k) if k else None

    paid_in = await _was_paid_in(db, org_id, rows)
    bills: dict = {}                                   # group -> [last change, net of all its rows, charged]
    notes: dict = {}
    events: list = []                                  # (when, kind, amount, what)
    for r in rows:
        k = key(r)
        if k:
            _, net, charged = bills.get(k, (None, q2(0), q2(0)))
            bills[k] = (r.created_at, q2(net + r.amount), q2(charged + (r.amount if r.ref_type in ("order", "invoice") else 0)))
        elif r.ref_type == "credit_note":
            notes[r.ref_id] = [notes.get(r.ref_id, [r.created_at])[0], q2(notes.get(r.ref_id, [0, 0])[1] + r.amount)]
        elif r.entry_type in ("advance", "adjustment") and r.ref_type in (None, NO_CASH) and r.id not in paid_in:
            events.append((r.created_at, "hand", r.amount, None))
        else:
            events.append((r.created_at, "money", r.amount, None))
    events += [(when, "note", amt, note_inv.get(n)) for n, (when, amt) in notes.items()]

    # A job or invoice paid from the balance: the payments that still count are what it is charged
    # at most (a deleted job keeps its payment rows, but its credit went back).
    spent: dict = {}
    money: dict = {}                                   # group -> money taken on it, not from the balance
    for p in sorted((p for p in pays.values() if p.voided_at is None), key=lambda p: (p.paid_at, p.id)):
        k, amt = _bill(p.order_id, p.invoice_id), abs(q2(p.amount or 0)) * (-1 if p.kind == "refund" else 1)
        if k and p.method == "balance":
            spent.setdefault(groups.root(k), []).append([p.paid_at, amt, p.order_id])
        elif k and p.method != "gift_card":
            money[groups.root(k)] = q2(money.get(groups.root(k), 0) + amt)
    for k, (when, net, charged) in bills.items():
        room = max(q2(0), min(charged, q2(sum(s[1] for s in spent.get(k, [])))))
        for at, amt, oid in spent.get(k, []):
            take = min(room, max(q2(0), amt))
            room = q2(room - take)
            net = q2(net - take)
            events.append((at, "spend", take, (k, oid)))
        events.append((when, "money", net, None))

    balance = left = taken = q2(0)                     # taken: own money a hand-made charge took back
    used: dict = {}
    for _, kind, amount, what in sorted(events, key=lambda e: e[0]):
        before, balance = max(q2(0), -balance), q2(balance + amount)
        more = q2(max(q2(0), -balance) - before)       # credit gained (or, below 0, used)
        if kind == "hand" and more > 0:                # puts back what an earlier correction took first
            back = min(taken, more)
            taken, left = q2(taken - back), q2(left + more - back)
        elif kind == "hand":
            gone = min(left, -more)
            left, taken = q2(left - gone), q2(taken - more - gone)
        elif kind == "note" and more > 0:
            k = groups.root(("invoice", what)) if what else None
            real = min(more, max(q2(0), money.get(k, q2(0)))) if k else q2(0)
            if k:
                money[k] = q2(money.get(k, 0) - real)
            left = q2(left + more - real)
        elif kind == "spend":
            k, oid = what
            hand = min(left, amount)
            left = q2(left - hand)
            money[k] = q2(money.get(k, 0) + amount - hand)     # the customer's own money, by way of credit
            if oid:
                used[oid] = q2(used.get(oid, 0) + hand)
        left = min(left, max(q2(0), -balance))
    return float(q2(left)), {k: float(v) for k, v in used.items() if v > 0}


async def overpayment_spent(db: AsyncSession, order) -> float:
    """How much of a closed job's overpayment is gone: it became the customer's credit and paid
    something else ("pay from balance"), so refunding or deleting the job can't pay it back again."""
    from backend.models import Order, Payment
    from backend.services.order_money import credited, net_paid
    if not order.client_id or (await db.execute(
            _open_jobs(order.org_id, order.client_id).where(Order.id == order.id))).first():
        return 0.0
    worth = float(order.total or 0) - float(getattr(order, "written_off", 0) or 0)
    over = q2(await net_paid(db, order.id) - await credited(db, order.id) - max(0.0, worth))
    if over <= 0:
        return 0.0
    elsewhere = float((await db.execute(select(func.coalesce(func.sum(func.abs(Payment.amount)), 0)).where(
        Payment.client_id == order.client_id, Payment.method == "balance", Payment.kind != "refund",
        func.coalesce(Payment.order_id, "") != order.id))).scalar() or 0)
    free = await available_credit(db, order.org_id, order.client_id)
    return q2(max(0.0, min(elsewhere, float(over) - float(free))))


async def charge_jobless_invoice_money(db: AsyncSession, org_id: str, inv, payments,
                                       created_by_id: str | None = None) -> None:
    """Bill the part of an invoice payment that belongs to no job (B3 recheck).

    A job is billed to the ledger when it closes; an invoice's own lines (a standalone invoice, or
    free lines beside its jobs) never are. So money taken for them read as client credit, and a
    "pay from balance" for them never used any credit up. Each job-less payment is billed as it
    is paid (cash nets to zero against its income row; a balance payment is charged by
    :func:`spend_credit` instead), and
    change handed back (a job-less refund row) takes its share off again. Caller commits."""
    for p in payments:
        if p is None or p.order_id or not inv.client_id:
            continue
        if p.method == "balance":
            continue        # spend_credit charges a job-less balance share to the invoice itself
        amt = -abs(float(p.amount or 0)) if p.kind == "refund" else float(p.amount or 0)
        await post_contact_ledger(db, org_id, inv.client_id, "charge", amt,
                                  note=f"Invoice {inv.invoice_number or ''}".strip(), ref_type="invoice_payment",
                                  ref_id=p.id, created_by_id=created_by_id)


async def spend_credit(db: AsyncSession, org_id: str, client_id: str, amount: float, *,
                       order_id: Optional[str], parts, invoice_id: Optional[str] = None,
                       label: str = "", created_by_id: Optional[str] = None) -> None:
    """A job or invoice paid from client credit spends that credit now, not at the job's close.

    Call it after the balance payment rows are added. Marking the job paid without a ledger row
    left the credit on the balance, so the same 100 of credit paid any number of open jobs. Each
    job's share is charged to the ledger up front: its charge is raised to
    :func:`credit_spent_target`, which the status change also keeps an open job at (so moving it
    on or reopening it never hands the credit back) and which the close then tops up to the
    total, so the job is never billed twice; a share with no job is charged to the invoice itself.
    The balance moves by one guarded UPDATE that only goes through while the credit (the check
    available_credit makes, taken on the row) still covers ``amount``, so two balance-pays at once
    can't both spend it. ``parts`` are (order_id | None, amount) pairs, as
    apply_payment_to_invoice splits the payment."""
    from fastapi import HTTPException
    from sqlalchemy import update

    from backend.models import Order
    await db.flush()
    rows: list[tuple[str, str, float, str]] = []
    share = 0.0
    for oid, amt in parts:
        amt = q2(float(amt or 0))
        if amt <= 0:
            continue
        if oid and oid == order_id:
            share = q2(share + amt)
        if oid:
            o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one_or_none()
            target = await credit_spent_target(db, o) if o else 0.0
            early = q2(min(amt, max(0.0, target - await order_charge_net(db, client_id, oid))))
            if early > 0:
                rows.append(("order", oid, early, f"Paid from customer credit: {o.order_number}"))
        elif invoice_id:
            rows.append(("invoice", invoice_id, amt, f"Paid from customer credit: invoice {label}"))
    held = await _held_rows(db, org_id, client_id, order_id)
    earmarked = q2(await credit_paid(db, order_id) - share)        # paid from credit before this one
    delta = q2(sum(r[2] for r in rows))
    res = await db.execute(update(Client).where(
        Client.id == client_id, Client.org_id == org_id,
        func.coalesce(Client.balance, 0) <= q2(held - earmarked - float(amount)) + 0.005)
        .values(balance=func.coalesce(Client.balance, 0) + delta)
        .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        credit = q2(max(0.0, -(float((await db.execute(select(Client.balance).where(
            Client.id == client_id))).scalar() or 0) - held) - earmarked))
        raise HTTPException(400, f"This customer has only {group_amount(credit)} of credit to pay from. "
                                 "Take the rest in cash or by card.")
    for ref_type, ref_id, amt, note in rows:
        db.add(ClientLedgerEntry(org_id=org_id, client_id=client_id, entry_type="charge", amount=amt,
                                 note=note, ref_type=ref_type, ref_id=ref_id, created_by_id=created_by_id))
    c = (await db.execute(select(Client).where(Client.id == client_id))).scalar_one_or_none()
    if c is not None:
        await db.refresh(c, attribute_names=["balance"])


async def _has_ref(db: AsyncSession, client_id: str, ref_type: str, ref_id: str) -> bool:
    n = (await db.execute(
        select(func.count()).select_from(ClientLedgerEntry).where(
            ClientLedgerEntry.client_id == client_id,
            ClientLedgerEntry.ref_type == ref_type,
            ClientLedgerEntry.ref_id == ref_id,
        )
    )).scalar() or 0
    return n > 0


async def rebuild_org_ledger(db: AsyncSession, org_id: str, created_by_id: str | None = None) -> dict:
    """Build 125 — reconstruct the unified ledger from source documents, idempotently.

    Historical work (before the ledger auto-posted) leaves the Balance tab blank even
    though the orders, payments, postings and returns all exist. This walks those source
    records and synthesises the ledger rows that would exist had the app always posted
    them, keyed by source id so re-running never duplicates. It then sets each touched
    contact's balance to the sum of its ledger, so any pre-ledger drift is superseded by a
    fully derived number.

    Safe to run repeatedly; intended to be run once when adopting the unified ledger.
    Returns a summary of what was (re)built.
    """
    from backend.models import Client, Order, Payment, Posting, PurchaseReturn, Supplier
    summary = {"orders_charged": 0, "payments_posted": 0, "postings_posted": 0,
               "returns_posted": 0, "contacts_rebalanced": 0}
    affected: set[str] = set()

    # 1) Charge for every closed (non-estimate) order, reconciled to its total.
    orders = (await db.execute(select(Order).where(
        Order.org_id == org_id, Order.is_estimate == False,          # noqa: E712
        Order.closed_at.isnot(None), Order.client_id.isnot(None)))).scalars().all()
    for o in orders:
        net = await order_charge_net(db, o.client_id, o.id)
        delta = q2(float(o.total or 0) - net)
        if delta:
            await post_contact_ledger(db, org_id, o.client_id, "charge", delta,
                                      note=f"Order {o.order_number} ready", ref_type="order",
                                      ref_id=o.id, created_by_id=created_by_id)
            summary["orders_charged"] += 1
            affected.add(o.client_id)

    # 2) One row per payment (income / prepayment / refund), keyed by payment id.
    client_ids = [cid for (cid,) in (await db.execute(
        select(Client.id).where(Client.org_id == org_id))).all()]
    if client_ids:
        pays = (await db.execute(select(Payment).where(
            Payment.client_id.in_(client_ids)))).scalars().all()
        for p in pays:
            if not p.client_id or p.method == "balance" or await _has_ref(db, p.client_id, "payment", p.id):
                continue   # paid from credit the ledger already holds: no movement of its own
            if p.kind == "refund":
                et, amt = "refund", abs(float(p.amount or 0))
            elif p.kind == "prepayment":
                et, amt = "prepayment", -abs(float(p.amount or 0))
            else:
                et, amt = "income", -abs(float(p.amount or 0))
            onum = None
            if p.order_id:
                onum = (await db.execute(select(Order.order_number).where(
                    Order.id == p.order_id))).scalar()
            note = f"{et.capitalize()} for {onum}" if onum else et.capitalize()
            await post_contact_ledger(db, org_id, p.client_id, et, amt, note=note,
                                      ref_type="payment", ref_id=p.id, created_by_id=created_by_id)
            summary["payments_posted"] += 1
            affected.add(p.client_id)

    # 3) Supplier postings settled on balance (we owe them → negative).
    postings = (await db.execute(select(Posting).where(
        Posting.org_id == org_id, Posting.status == "posted",
        Posting.settlement == "balance", Posting.supplier_id.isnot(None)))).scalars().all()
    for doc in postings:
        sup = (await db.execute(select(Supplier).where(Supplier.id == doc.supplier_id))).scalar_one_or_none()
        if not sup or not sup.client_id or await _has_ref(db, sup.client_id, "posting", doc.id):
            continue
        await post_contact_ledger(db, org_id, sup.client_id, "posting", -float(doc.total or 0),
                                  note=f"Posting {doc.number or ''}".strip(), ref_type="posting",
                                  ref_id=doc.id, created_by_id=created_by_id)
        summary["postings_posted"] += 1
        affected.add(sup.client_id)

    # 4) Purchase returns settled on balance (we owe them less → positive).
    returns = (await db.execute(select(PurchaseReturn).where(
        PurchaseReturn.org_id == org_id, PurchaseReturn.status == "posted",
        PurchaseReturn.settlement == "balance", PurchaseReturn.supplier_id.isnot(None)))).scalars().all()
    for doc in returns:
        sup = (await db.execute(select(Supplier).where(Supplier.id == doc.supplier_id))).scalar_one_or_none()
        if not sup or not sup.client_id or await _has_ref(db, sup.client_id, "purchase_return", doc.id):
            continue
        await post_contact_ledger(db, org_id, sup.client_id, "purchase_return", float(doc.total or 0),
                                  note=f"Return {doc.number or ''}".strip(), ref_type="purchase_return",
                                  ref_id=doc.id, created_by_id=created_by_id)
        summary["returns_posted"] += 1
        affected.add(sup.client_id)

    # 5) Make each touched contact's balance a fully-derived sum of its ledger.
    await db.flush()
    for cid in affected:
        total = (await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0))
                 .where(ClientLedgerEntry.client_id == cid))).scalar() or 0
        c = (await db.execute(select(Client).where(Client.id == cid))).scalar_one_or_none()
        if c is not None:
            c.balance = q2(float(total))
            summary["contacts_rebalanced"] += 1
    await db.commit()
    return summary
