"""opb — credit notes: totals, issue and cancel, with their ledger and invoice postings.

A credit note is money the shop gives back to a client as a document instead of cash.

    draft     editable, no number, moves no money
    issued    numbered (numbering doc_type "credit_note") and locked
    canceled  terminal; canceling an issued note reverses everything issuing did

Issuing posts one ``credit_note`` movement of −total to the client's ledger (we owe them that
much more / they owe us that much less). When the note is linked to an invoice it also raises
``Invoice.credited``, which lowers that invoice's balance due; a standalone note is pure client
credit. Canceling posts ``credit_note_void`` (+total) and lowers ``Invoice.credited`` again.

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
    """The invoice, locked, as committed now. populate_existing: this session may already hold the
    row (issue() reads it before taking the job locks), and without it the lock would wait for
    another credit note and then hand back the copy from before it, so both pass the cap."""
    inv = (await db.execute(select(Invoice).where(
        Invoice.id == invoice_id, Invoice.org_id == org_id).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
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
        # The job's own cap first: a refund lowers the invoice as well as the job, and "already
        # refunded" is then the reason worth giving.
        if oids:
            left = await _left_on_jobs(db, oids)
            if total > left:
                raise HTTPException(422, f"This would credit more than the customer still has on this job "
                                         f"({left}). Part of it was already refunded.")
        room = creditable(inv)
        if total > room:
            raise HTTPException(422, f"This credit note is more than the invoice still allows ({room})")
    elif not cn.client_id:
        raise HTTPException(422, "A credit note needs a customer or an invoice")
    cn.number = await next_number(db, cn.org_id, "credit_note")
    cn.status = "issued"
    cn.issued_at = now_utc()
    cn.issued_by_id = actor_id
    to_ledger = total
    if inv is not None:
        if not oids:
            # An invoice billing no job reaches the customer's ledger only as it is paid
            # (ledger.charge_jobless_invoice_money). The part of the note that lowers what it still
            # owes is never charged, so it isn't credit as well: only the rest, money already paid
            # for what is credited, goes to the customer's balance.
            unpaid = max(d2(inv.total or 0) - d2(inv.amount_paid or 0) - d2(inv.credited or 0), d2(0))
            to_ledger = max(total - unpaid, d2(0))
        inv.credited = float(d2(inv.credited or 0) + total)
        settle_status(inv)
        from backend.services.order_money import revoke_links_above_balance
        await db.flush()
        await revoke_links_above_balance(db, inv)     # a link for the old amount would overcharge
        # Cancel-on-pay (dunning): a credit note that clears the balance settles the invoice too.
        from backend.services.invoice_reminders import on_invoice_settled
        await on_invoice_settled(db, inv)
    what = f"invoice {inv.invoice_number}" if inv is not None else "customer credit"
    if to_ledger > 0:
        await post_contact_ledger(db, cn.org_id, cn.client_id, "credit_note", float(-to_ledger),
                                  note=f"Credit note {cn.number} ({what})", ref_type="credit_note",
                                  ref_id=cn.id, created_by_id=actor_id)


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
    if cn.invoice_id:
        inv = await lock_invoice(db, cn.org_id, cn.invoice_id)
        inv.credited = float(max(d2(inv.credited or 0) - total, d2(0)))
        settle_status(inv)
    # what issuing put on the customer's ledger (less than the total on a job-less invoice that
    # still owed money, see issue()), not the note's total
    from sqlalchemy import func

    from backend.models import ClientLedgerEntry
    gave = -d2((await db.execute(select(func.coalesce(func.sum(ClientLedgerEntry.amount), 0)).where(
        ClientLedgerEntry.org_id == cn.org_id, ClientLedgerEntry.ref_type == "credit_note",
        ClientLedgerEntry.ref_id == cn.id, ClientLedgerEntry.entry_type == "credit_note"))).scalar() or 0)
    if gave > 0:
        await post_contact_ledger(db, cn.org_id, cn.client_id, "credit_note_void", float(gave),
                                  note=f"Credit note {cn.number} canceled", ref_type="credit_note",
                                  ref_id=cn.id, created_by_id=actor_id)


async def build_credit_note_pdf(db: AsyncSession, cn: CreditNote, *, org_name: str, lang: str = "en") -> bytes:
    """A plain PDF of the credit note (the /print endpoint), in the same layout as invoices."""
    from backend.models import Client, Organisation
    from backend.services import printing
    from backend.services.dates import shop_tzname, utc_to_wall
    org = (await db.execute(select(Organisation).where(Organisation.id == cn.org_id))).scalar_one_or_none()
    currency = (org.currency_code if org else None)
    client = (await db.execute(select(Client).where(Client.id == cn.client_id))).scalar_one_or_none() \
        if cn.client_id else None
    inv = (await db.execute(select(Invoice).where(Invoice.id == cn.invoice_id))).scalar_one_or_none() \
        if cn.invoice_id else None
    tz = await shop_tzname(db, cn.org_id)
    # H-32: the credit note carries the same shop address / GSTIN, logo and brand colour as the
    # invoice — before it had none of these and looked like a different document.
    if inv is not None:
        from backend.services.invoicing import _seller
        header_lines, seller_meta = await _seller(db, org, inv)
    else:
        header_lines = [str(x) for x in (getattr(org, "company_address", None), getattr(org, "company_phone", None),
                        getattr(org, "company_email", None), getattr(org, "company_details", None)) if x]
        seller_meta = []
    rows = [[l.description or "", f"{float(l.qty or 0):g}", f"{d2(l.unit_price or 0)}",
             f"{float(l.tax_rate or 0):g}%", f"{d2(l.total or 0)}"] for l in cn.lines]
    rows.append(["", "", "", "Subtotal", f"{d2(cn.subtotal or 0)}"])
    rows.append(["", "", "", "Tax", f"{d2(cn.tax_total or 0)}"])

    def _day(dt):
        if not dt:
            return None
        return (dt if dt.time() == dt.min.time() else utc_to_wall(dt, tz)).strftime("%Y-%m-%d")
    meta = seller_meta + [("Customer", client.name if client else None),
            ("Credits invoice", inv.invoice_number if inv else None),
            ("Issued", _day(cn.issued_at)),
            ("Status", (cn.status or "draft").title()),
            ("Currency", currency),
            ("Reason", cn.reason or None)]
    _logo = getattr(org, "logo_data", None) if org else None
    _brand = (getattr(org, "brand_primary_color", None)
              if org and getattr(org, "doc_brand_color_on", False) else None)
    return printing.render_document(
        title="Credit note", org_name=org_name, lang=lang, number=cn.number or "Draft",
        meta=[m for m in meta if m[1]], header_lines=header_lines,
        headers=["Description", "Qty", "Unit", "Tax", "Total"], rows=rows,
        totals=["", "", "", "Total", f"{d2(cn.total or 0)}"], tz=tz, logo=_logo, brand_color=_brand)
