"""opb — credit notes: totals, issue and cancel, with their ledger and invoice postings.

A credit note is money the shop gives back to a client as a document instead of cash.

    draft     editable, no number, moves no money
    issued    numbered (numbering doc_type "credit_note") and locked
    canceled  terminal; canceling an issued note reverses everything issuing did

Issuing posts one ``credit_note`` movement of −total to the client's ledger (we owe them that
much more / they owe us that much less). When the note is linked to an invoice it also raises
``Invoice.credited``, which lowers that invoice's balance due; a standalone note is pure client
credit. Canceling posts ``credit_note_void`` (+total) and lowers ``Invoice.credited`` again.

QA H3: a note is worth its total exactly once. An invoice's own lines (an invoice that bills no
job) are billed to the client ledger only as they are paid, so on such an invoice the note first
lowers what is still due and only the part of the credit that covers money already paid becomes
client credit (:func:`_jobless_credit_target`). An invoice that bills a job keeps the full posting:
the job itself is billed to the ledger when it closes.

All arithmetic is Decimal (services/money.d2); values are stored in the Numeric money columns.
"""
from __future__ import annotations

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import CreditNote, CreditNoteLine, Invoice
from backend.services.invoicing import VOID_STATUSES, settle_status
from backend.services.money import d2
from backend.services.dates import now_utc

STATUSES = ("draft", "issued", "canceled")
_HUNDRED = Decimal(100)


def drop_lines(cn: CreditNote) -> None:
    """Delete a DRAFT's lines (issued notes are never edited or deleted)."""
    from sqlalchemy.orm import object_session
    sess = object_session(cn)
    for line in list(cn.lines):
        if sess is not None and line in sess:
            sess.delete(line)
    cn.lines.clear()


def line_amounts(qty, unit_price, tax_rate) -> tuple[Decimal, Decimal, Decimal]:
    """(net, tax, total) for one line, each rounded half-up to the cent."""
    net = d2(Decimal(str(qty or 0)) * Decimal(str(unit_price or 0)))
    tax = d2(net * Decimal(str(tax_rate or 0)) / _HUNDRED)
    return net, tax, net + tax


def build_lines(cn: CreditNote, lines: list[dict]) -> None:
    """Replace a draft's lines and recompute its totals. The old lines are deleted explicitly:
    CreditNote.lines has no delete-orphan cascade (audit DB-12)."""
    drop_lines(cn)
    sub = tax_total = Decimal(0)
    for i, l in enumerate(lines):
        net, tax, total = line_amounts(l.get("qty"), l.get("unit_price"), l.get("tax_rate"))
        cn.lines.append(CreditNoteLine(
            sort_order=i, description=(l.get("description") or "").strip()[:500],
            qty=float(Decimal(str(l.get("qty") or 0))), unit_price=float(d2(l.get("unit_price") or 0)),
            tax_rate=float(Decimal(str(l.get("tax_rate") or 0))),
            net=float(net), tax=float(tax), total=float(total)))
        sub += net
        tax_total += tax
    cn.subtotal, cn.tax_total, cn.total = float(sub), float(tax_total), float(sub + tax_total)


async def lock_invoice(db: AsyncSession, org_id: str, invoice_id: str) -> Invoice:
    inv = (await db.execute(select(Invoice).where(
        Invoice.id == invoice_id, Invoice.org_id == org_id).with_for_update())).scalar_one_or_none()
    if not inv:
        raise HTTPException(404, "Invoice not found")
    return inv


def creditable(inv: Invoice) -> Decimal:
    """How much more can still be credited against an invoice (its total less issued credits)."""
    return d2(inv.total or 0) - d2(inv.credited or 0)


async def issue(db: AsyncSession, cn: CreditNote, actor_id: str | None) -> None:
    """Number, lock and post a draft. Caller commits."""
    from backend.services.ledger import post_contact_ledger
    from backend.services.numbering import next_number
    if cn.status != "draft":
        raise HTTPException(409, "Only a draft credit note can be issued")
    total = d2(cn.total or 0)
    if not cn.lines or total <= 0:
        raise HTTPException(422, "Add at least one line with an amount before issuing")
    inv = None
    if cn.invoice_id:
        # PR C1 (H4): the invoice's jobs are locked first, Order -> Invoice, the order refunds take,
        # so a refund and a credit note on the same job can't both pay the same money back.
        from backend.services.invoice_money import lock_order
        peek = (await db.execute(select(Invoice).where(
            Invoice.id == cn.invoice_id, Invoice.org_id == cn.org_id))).scalar_one_or_none()
        oids = sorted(await invoice_order_ids(db, peek)) if peek is not None else []
        for oid in oids:
            await lock_order(db, oid)
        inv = await lock_invoice(db, cn.org_id, cn.invoice_id)
        if (inv.status or "") in VOID_STATUSES:
            raise HTTPException(409, "That invoice was cancelled, so it can't be credited")
        if await reader_busy(db, inv):
            raise HTTPException(409, "A card reader charge for this invoice is still in progress. "
                                     "Finish or cancel it on the reader before issuing a credit note.")
        room = creditable(inv)
        if total > room:
            raise HTTPException(422, f"This credit note is more than the invoice still allows ({room})")
        if oids:
            left = await _left_on_jobs(db, oids)
            if total > left:
                raise HTTPException(422, f"This would credit more than the customer still has on this job "
                                         f"({left}). Part of it was already refunded.")
    elif not cn.client_id:
        raise HTTPException(422, "A credit note needs a client or an invoice")
    cn.number = await next_number(db, cn.org_id, "credit_note")
    cn.status = "issued"
    cn.issued_at = now_utc()
    cn.issued_by_id = actor_id
    if inv is not None:
        inv.credited = float(d2(inv.credited or 0) + total)
        settle_status(inv)
        from backend.services.order_money import revoke_links_above_balance
        await db.flush()
        await revoke_links_above_balance(db, inv)     # a link for the old amount would overcharge
    what = f"invoice {inv.invoice_number}" if inv is not None else "client credit"
    to_ledger = total
    if inv is not None and not oids:
        # QA H3: only the part of the credit that covers money already paid is client credit.
        to_ledger = min(total, max(d2(0), await _jobless_credit_target(db, inv) - await _jobless_credit_posted(db, inv)))
    await post_contact_ledger(db, cn.org_id, cn.client_id, "credit_note", float(-to_ledger),
                              note=f"Credit note {cn.number} ({what})", ref_type="credit_note",
                              ref_id=cn.id, created_by_id=actor_id)


async def _jobless_credit_target(db: AsyncSession, inv: Invoice) -> Decimal:
    """How much of a job-less invoice's issued credit is client credit (QA H3): the credit beyond
    what is still unbilled, i.e. beyond its total less what was billed to the client ledger for it.
    E.g. total 99.99, 50 billed (paid), credited 60: 49.99 is unbilled, so 10.01 is client credit.

    "Billed" is read from the ledger, not from amount_paid: an online payment over the invoice adds
    the excess to amount_paid, but that excess was never billed (it is client credit already)."""
    from sqlalchemy import func, or_

    from backend.models import ClientLedgerEntry, Payment
    L = ClientLedgerEntry
    billed = (await db.execute(select(func.coalesce(func.sum(L.amount), 0)).where(
        L.org_id == inv.org_id, L.entry_type == "charge",
        or_((L.ref_type == "invoice_payment") & L.ref_id.in_(select(Payment.id).where(Payment.invoice_id == inv.id)),
            (L.ref_type == "invoice") & (L.ref_id == inv.id))))).scalar() or 0
    return max(d2(0), d2(inv.credited or 0) + d2(billed) - d2(inv.total or 0))


async def _jobless_credit_posted(db: AsyncSession, inv: Invoice) -> Decimal:
    """What the credit notes on this invoice have put on the client ledger so far (+ = credit)."""
    from sqlalchemy import func

    from backend.models import ClientLedgerEntry
    notes = select(CreditNote.id).where(CreditNote.org_id == inv.org_id, CreditNote.invoice_id == inv.id)
    posted = (await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
        ClientLedgerEntry.org_id == inv.org_id, ClientLedgerEntry.ref_type == "credit_note",
        ClientLedgerEntry.ref_id.in_(notes)))).scalar() or 0
    return -d2(posted)


async def _left_on_jobs(db: AsyncSession, order_ids: list) -> Decimal:
    """What a credit note can still give back on these jobs: each job's total (a refund that gave
    money back already lowered it) less what was written off and what was already credited."""
    from backend.models import Order
    from backend.services.order_money import credited
    left = Decimal("0")
    for o in (await db.execute(select(Order).where(Order.id.in_(order_ids)))).scalars():
        left += max(Decimal("0"), d2(o.total or 0) - d2(getattr(o, "written_off", 0) or 0)
                    - d2(await credited(db, o.id)))
    return d2(left)


async def invoice_order_ids(db: AsyncSession, inv: Invoice) -> set:
    """Every work order an invoice bills: its link rows plus the primary order_id."""
    from backend.models import InvoiceOrder
    return set((await db.execute(select(InvoiceOrder.order_id).where(
        InvoiceOrder.invoice_id == inv.id))).scalars().all()) | ({inv.order_id} if inv.order_id else set())


async def reader_busy(db: AsyncSession, inv: Invoice) -> bool:
    from backend.services.order_money import reader_charge_in_flight
    for oid in await invoice_order_ids(db, inv):
        if await reader_charge_in_flight(db, oid):
            return True
    return False


async def cancel(db: AsyncSession, cn: CreditNote, actor_id: str | None) -> None:
    """Cancel a draft (nothing to undo) or reverse an issued note. Caller commits."""
    from backend.services.ledger import post_contact_ledger
    if cn.status == "canceled":
        raise HTTPException(409, "This credit note is already canceled")
    was_issued = cn.status == "issued"
    cn.status = "canceled"
    cn.canceled_at = now_utc()
    cn.canceled_by_id = actor_id
    if not was_issued:
        return
    total = d2(cn.total or 0)
    back = total
    if cn.invoice_id:
        inv = await lock_invoice(db, cn.org_id, cn.invoice_id)
        inv.credited = float(max(d2(inv.credited or 0) - total, d2(0)))
        settle_status(inv)
        if not await invoice_order_ids(db, inv):
            # QA H3: take back only the client credit that the remaining credit no longer covers.
            # This is settled per invoice, deliberately not capped at what this note itself posted:
            # with 50 paid on 99.99, note A (30) posts nothing and note B (30) posts 10.01; canceling
            # A leaves 30 credited and 19.99 due again, so B's 10.01 is no longer backed and must come
            # back now, though A posted none of it. It is still capped at this note's total. An
            # invoice's jobs can't change while it has issued notes (invoice_money.assert_no_credit),
            # so the job-less test here gives the same answer as when the notes were issued.
            back = min(total, max(d2(0), await _jobless_credit_posted(db, inv) - await _jobless_credit_target(db, inv)))
    await post_contact_ledger(db, cn.org_id, cn.client_id, "credit_note_void", float(back),
                              note=f"Credit note {cn.number} canceled", ref_type="credit_note",
                              ref_id=cn.id, created_by_id=actor_id)


async def build_credit_note_pdf(db: AsyncSession, cn: CreditNote, *, org_name: str, lang: str = "en") -> bytes:
    """A plain PDF of the credit note (the /print endpoint), in the same layout as invoices."""
    from backend.models import Client, Organisation
    from backend.services import printing
    currency = (await db.execute(select(Organisation.currency_code).where(
        Organisation.id == cn.org_id))).scalar_one_or_none()
    client = (await db.execute(select(Client).where(Client.id == cn.client_id))).scalar_one_or_none() \
        if cn.client_id else None
    inv = (await db.execute(select(Invoice).where(Invoice.id == cn.invoice_id))).scalar_one_or_none() \
        if cn.invoice_id else None
    rows = [[l.description or "", f"{float(l.qty or 0):g}", f"{d2(l.unit_price or 0)}",
             f"{float(l.tax_rate or 0):g}%", f"{d2(l.total or 0)}"] for l in cn.lines]
    rows.append(["", "", "", "Subtotal", f"{d2(cn.subtotal or 0)}"])
    rows.append(["", "", "", "Tax", f"{d2(cn.tax_total or 0)}"])
    meta = [("Client", client.name if client else None),
            ("Credits invoice", inv.invoice_number if inv else None),
            ("Issued", cn.issued_at.strftime("%Y-%m-%d") if cn.issued_at else None),
            ("Status", (cn.status or "draft").title()),
            ("Currency", currency),
            ("Reason", cn.reason or None)]
    return printing.render_document(
        title="Credit note", org_name=org_name, lang=lang, number=cn.number or "Draft",
        meta=[m for m in meta if m[1]],
        headers=["Description", "Qty", "Unit", "Tax", "Total"], rows=rows,
        totals=["", "", "", "Total", f"{d2(cn.total or 0)}"])
