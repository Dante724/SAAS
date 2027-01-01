"""Build 144dr — the invoice loop.

The differentiator over Orderry: instead of making staff hand-build an invoice
after every job, Teckli can auto-draft one the moment a work order closes
(org opt-in), pre-linked to the order and carrying its totals + the org's default
display mode. Combined with the existing order payment-link + gateway webhook,
a shop can go from "close job" to "client paid" with no document-building step.
"""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Invoice, Order, Organisation
from backend.services.money import d2
from backend.services.dates import now_utc

VOID_STATUSES = ("cancelled", "canceled", "void", "voided")
DISPLAY_MODES = ("detailed", "simplified", "one_line")


def balance_due(inv: "Invoice") -> float:
    """What the client still owes on an invoice: total − paid − issued credit notes, never below 0."""
    owed = d2(inv.total or 0) - d2(inv.amount_paid or 0) - d2(getattr(inv, "credited", 0) or 0)
    return float(max(owed, d2(0)))


def invoice_total_rows(inv: "Invoice", taxes: dict) -> list[tuple[str, float]]:
    """The printed totals block for an invoice, as (label, amount) pairs in Orderry's order so the
    column always reconciles: Subtotal (gross, before discount) − Discount + imposed Tax = Total.
    Issued credit notes and payments sit on their own lines (a credit note is never a payment —
    H-61) and the balance is net of both. ``inc`` tax rows are shown for information only (the tax
    is already inside the line prices), so they are excluded from the running sum."""
    total = float(inv.total or 0)
    imposed = float(taxes.get("imposed") or 0)
    disc = float(inv.discount or 0)
    # Derive the gross subtotal from the authoritative total so the printed column reconciles
    # exactly (Subtotal − Discount + imposed Tax == Total), whatever rounding the lines carry.
    rows: list[tuple[str, float]] = [("Subtotal", round(total - imposed + disc, 2))]
    if disc:
        rows.append(("Discount", -disc))              # a subtraction, shown before the tax
    for t in taxes.get("rows", []):
        label = t["name"] + (f" {t['rate']:g}%" if t["rate"] is not None else "")
        if t["mode"] == "included":
            label += " (included)"
        rows.append((label, float(t["amount"])))
    rows.append(("Total", total))
    paid = float(inv.amount_paid or 0)
    credit = float(getattr(inv, "credited", 0) or 0)
    if paid:
        rows.append(("Paid", paid))
    if credit:
        rows.append(("Credit", credit))
    if paid or credit:
        rows.append(("Balance due", balance_due(inv)))
    return rows


def settle_status(inv: "Invoice") -> None:
    """Set paid / partial from what's covered (payments + credit notes). An invoice whose payments
    and credits were all reversed goes back to issued if it was sent, else draft; a cancelled
    invoice is never touched."""
    if (inv.status or "") in VOID_STATUSES:
        return
    total = d2(inv.total or 0)
    covered = d2(inv.amount_paid or 0) + d2(getattr(inv, "credited", 0) or 0)
    if total > 0 and covered >= total:
        inv.status = "paid"
    elif covered > 0:
        inv.status = "partial"
    elif inv.status in ("paid", "partial"):
        inv.status = "issued" if getattr(inv, "sent_at", None) else "draft"


async def invoice_orders(db: AsyncSession, inv: "Invoice") -> list["Order"]:
    """Build 144du — every work order an invoice bills, in sort order. Reads the
    invoice_orders link table; falls back to the primary order_id when there are
    no links (older single-order invoices)."""
    from backend.models import InvoiceOrder, Order
    links = (await db.execute(select(InvoiceOrder).where(
        InvoiceOrder.invoice_id == inv.id).order_by(InvoiceOrder.sort_order))).scalars().all()
    oids = [l.order_id for l in links]
    if inv.order_id and inv.order_id not in oids:     # older invoices had no link for their primary job
        oids.insert(0, inv.order_id)
    if not oids:
        return []
    rows = (await db.execute(select(Order).where(Order.id.in_(oids)))).scalars().all()
    by_id = {o.id: o for o in rows}
    return [by_id[oid] for oid in oids if oid in by_id]


def _order_amount(order) -> float:
    return float(order.subtotal if getattr(order, "subtotal", None) else (order.total or 0))


async def free_lines(db: AsyncSession, inv: "Invoice") -> list[dict]:
    """Build 144ed — the invoice's own hand-added catalog/manual lines
    (order_line_id is null), in sort order. Independent of any work order."""
    from backend.models import InvoiceLine
    rows = (await db.execute(select(InvoiceLine).where(
        InvoiceLine.invoice_id == inv.id, InvoiceLine.order_line_id.is_(None))
        .order_by(InvoiceLine.sort_order))).scalars().all()
    return [{"description": l.description, "qty": l.qty, "unit_price": l.unit_price,
             "total": float(l.total or (l.qty or 0) * (l.unit_price or 0))} for l in rows]


async def has_folded_kits(db: AsyncSession, inv: "Invoice") -> bool:
    """Whether this invoice bills a kit that prints as one line (so its kit choice changes something)."""
    from backend.models import InvoiceLine, OrderLine
    from backend.services.kit_print import ITEMIZED
    oids = [o.id for o in await invoice_orders(db, inv)]
    if not oids:
        return False
    q = select(OrderLine.id).where(OrderLine.order_id.in_(oids), OrderLine.bundle_group_id.is_not(None),
                                   OrderLine.bundle_print_mode.is_not(None), OrderLine.bundle_print_mode != ITEMIZED)
    billed = select(InvoiceLine.order_line_id).where(InvoiceLine.invoice_id == inv.id,
                                                     InvoiceLine.order_line_id.is_not(None))
    if (await db.execute(billed.limit(1))).first():
        q = q.where(OrderLine.id.in_(billed))
    return (await db.execute(q.limit(1))).first() is not None


def _imposed_tax(line) -> float:
    """The tax added on top of one printed line. A folded kit carries the tax of every line inside it."""
    from backend.services.tax import line_tax
    return sum(line_tax(qty=m.qty, unit_price=m.unit_price, discount=m.discount, discount_type=m.discount_type,
                        tax_rate=m.tax_rate, tax_mode=m.tax_mode)
               for m in (line.members if getattr(line, "is_kit", False) else [line])
               if (m.tax_mode or "imposed") != "included")


async def display_lines(db: AsyncSession, inv: "Invoice", *, itemised: bool = False,
                        with_tax: bool = False) -> list[dict]:
    """Build 144dr/144dt/144du/144ed — resolve an invoice's lines according to its
    display_mode (the Orderry "Order display" feature), fanning out across EVERY
    work order the invoice bills AND its own free-form lines. detailed = every order
    line + every free line; simplified = one line per source order + each free line;
    one_line = a single line for the whole invoice. Computed on the fly so changing
    the mode never rewrites stored data.

    Detailed rows go through kit_print.customer_lines: a kit set to print as one line is folded
    (only over the lines this invoice bills), unless the invoice's own bundle_display is "ungrouped".
    itemised=True is the "Print itemised copy" path. with_tax adds each job line's "imposed_tax"
    (for the PDF, which shows amounts before tax) and the "job_lines" behind it (for the e-invoice).
    Never sent to a browser."""
    from backend.models import InvoiceLine, OrderLine
    mode = "detailed" if itemised else (getattr(inv, "display_mode", "detailed") or "detailed")
    orders = await invoice_orders(db, inv)
    free = await free_lines(db, inv)
    # An invoice that bills only SOME of a job's lines (per-line sub-invoice, or several items
    # per job "Collect & invoice") lists exactly those lines — never the whole job again.
    billed_pos = {lid: pos for lid, pos in (await db.execute(select(InvoiceLine.order_line_id, InvoiceLine.sort_order).where(
        InvoiceLine.invoice_id == inv.id, InvoiceLine.order_line_id.isnot(None)))).all()}
    billed = set(billed_pos)

    if mode == "one_line":
        first = orders[0] if orders else None
        label = (first.order_number if first else "Services & products")
        extra = (len(orders) - 1 if orders else 0) + (len(free) if not orders else len(free))
        if extra > 0:
            label += f" +{extra} more"
        amt = float(inv.subtotal or (sum(_order_amount(o) for o in orders)
                    + sum(l["total"] for l in free)) or 0)
        return [{"description": label, "qty": 1, "unit_price": amt, "total": amt}]

    if mode == "simplified":
        # one line per source order, then each free line as its own row
        out = []
        sums: dict = {}
        if billed:
            for oid, tot in (await db.execute(select(OrderLine.order_id, OrderLine.total).where(
                    OrderLine.id.in_(billed)))).all():
                sums[oid] = sums.get(oid, 0.0) + float(tot or 0)
        for o in orders:
            amt = round(sums.get(o.id, 0.0), 2) if billed else _order_amount(o)
            desc = f"{o.order_number}" + (f" — {o.complaint}" if getattr(o, "complaint", None) else "")
            out.append({"description": desc, "qty": 1, "unit_price": amt, "total": amt, "order_id": o.id})
        return out + free

    # detailed (default): every order line across all orders, then free lines
    out = []
    if orders:
        oids = [o.id for o in orders]
        q = select(OrderLine).where(OrderLine.order_id.in_(oids))
        if billed:
            q = q.where(OrderLine.id.in_(billed))
        lines = list((await db.execute(q)).scalars().all())
        if billed:
            lines.sort(key=lambda l: billed_pos.get(l.id) or 0)   # the order they were billed in
        order_pos = {oid: i for i, oid in enumerate(oids)}
        # Several items per job: lines carry their item, grouped item by item, whole-job last.
        from backend.services.multi_asset import item_names
        names = await item_names(db, inv.org_id, [getattr(l, "order_item_id", None) for l in lines])

        def _k(l):
            n = names.get(getattr(l, "order_item_id", None))
            return (order_pos.get(l.order_id, 0), 0 if n else 1, n[1] if n else 0, n[0] if n else "")
        lines = sorted(lines, key=_k)
        from backend.services import kit_print
        every_item = itemised or getattr(inv, "bundle_display", None) == "ungrouped"
        for l in kit_print.customer_lines(lines, itemised=every_item):
            row = kit_print.row(l)
            row["order_id"] = getattr(l, "order_id", None)   # the PDF nets tax per source order
            if with_tax:
                row["imposed_tax"] = _imposed_tax(l)
                row["job_lines"] = l.members if getattr(l, "is_kit", False) else [l]
            if names:
                n = names.get(getattr(l, "order_item_id", None))
                row["item_id"] = l.order_item_id if n else None
                row["item"] = n[0] if n else None
            out.append(row)
    return out + free


def _pdf_money(org):
    """Money for the PDF with the shop's currency. The built-in PDF fonts have no glyph for some
    symbols (₹, ₺, ₦, …), so those print as the ISO code instead: "INR 1,200.00"."""
    from backend.services.currency import _base, format_money
    base = _base(org)
    sym, code = base["symbol"] or "", base["code"] or ""
    try:
        sym.encode("cp1252")
    except UnicodeEncodeError:
        sym = code
    return lambda v: format_money(float(v or 0), sym, code)


async def _seller(db: AsyncSession, org, inv) -> tuple[list[str], list[tuple]]:
    """Who issues the invoice: the invoice's legal entity, else the location's, else the shop's
    default one, else the company details from Settings. Returns (header lines, meta rows)."""
    from backend.models import LegalEntity, Location
    le_id = getattr(inv, "legal_entity_id", None)
    if not le_id and inv.order_id:
        le_id = (await db.execute(select(Location.legal_entity_id).join(Order, Order.location_id == Location.id)
                                  .where(Order.id == inv.order_id))).scalar()
    q = select(LegalEntity).where(LegalEntity.org_id == inv.org_id, LegalEntity.active == True)  # noqa: E712
    le = None
    if le_id:
        le = (await db.execute(q.where(LegalEntity.id == le_id))).scalar_one_or_none()
    if le is None:
        le = (await db.execute(q.where(LegalEntity.is_default == True))).scalars().first()  # noqa: E712
    if le is not None:
        lines = [le.name, le.address, le.phone, le.email]
        meta = [("VAT no.", le.vat_no), ("Tax ID", le.tax_id if le.tax_id != le.vat_no else None),
                ("Company no.", le.registration_no)]
    else:
        lines = [org.company_address if org else None, org.company_phone if org else None,
                 org.company_email if org else None, org.company_details if org else None]
        meta = []
    return [str(x) for x in lines if x], [m for m in meta if m[1]]


async def tax_summary(db: AsyncSession, inv: "Invoice") -> dict:
    """The invoice's tax, from the lines it bills: one row per tax (name, rate, mode, amount),
    the imposed tax per source order, and the total. Invoices with no taxed lines fall back to
    the stored Invoice.tax as one "Tax" row."""
    from backend.models import InvoiceLine, OrderLine, Tax
    from backend.services.tax import line_tax
    orders = await invoice_orders(db, inv)
    rows: dict = {}
    imposed_by_order: dict = {}
    if orders:
        billed = set((await db.execute(select(InvoiceLine.order_line_id).where(
            InvoiceLine.invoice_id == inv.id, InvoiceLine.order_line_id.isnot(None)))).scalars().all())
        q = select(OrderLine).where(OrderLine.order_id.in_([o.id for o in orders]))
        if billed:
            q = q.where(OrderLine.id.in_(billed))
        lines = (await db.execute(q)).scalars().all()
        names = {}
        tids = {l.tax_id for l in lines if l.tax_id}
        if tids:
            names = {t.id: (t.name_for_document or t.name) for t in (await db.execute(
                select(Tax).where(Tax.id.in_(tids)))).scalars().all()}
        for l in lines:
            amt = line_tax(qty=l.qty, unit_price=l.unit_price, discount=l.discount,
                           discount_type=l.discount_type, tax_rate=l.tax_rate, tax_mode=l.tax_mode)
            if not amt:
                continue
            mode = l.tax_mode or "imposed"
            key = (names.get(l.tax_id) or "Tax", float(l.tax_rate or 0), mode)
            rows[key] = rows.get(key, 0.0) + amt
            if mode != "included":
                imposed_by_order[l.order_id] = imposed_by_order.get(l.order_id, 0.0) + amt
    out = [{"name": k[0], "rate": k[1], "mode": k[2], "amount": round(v, 2)} for k, v in rows.items()]
    if not out and float(inv.tax or 0):
        out = [{"name": "Tax", "rate": None, "mode": "imposed", "amount": float(inv.tax)}]
        imposed_by_order = {None: float(inv.tax)}
    total = round(sum(r["amount"] for r in out), 2)
    imposed = round(sum(r["amount"] for r in out if r["mode"] != "included"), 2)
    return {"rows": out, "total": total, "imposed": imposed, "imposed_by_order": imposed_by_order}


async def build_invoice_pdf(db: AsyncSession, inv: "Invoice", *, org_name: str, lang: str = "en",
                            itemised: bool = False) -> bytes:
    """Build 144dw — render an invoice to PDF with its lines resolved through the
    Order-display mode across every linked order. Shared by the print endpoint and
    the send-by-email action so both produce an identical document.

    Launch B4: a usable tax invoice — the shop's currency, who issues it (address and VAT number),
    amounts before tax, one line per tax, and dates on the shop's clock."""
    from backend.models import Client
    from backend.services import printing
    from backend.services.dates import shop_tzname, utc_to_wall
    org = (await db.execute(select(Organisation).where(Organisation.id == inv.org_id))).scalar_one_or_none()
    money = _pdf_money(org)
    tz = await shop_tzname(db, inv.org_id)
    lines = await display_lines(db, inv, itemised=itemised, with_tax=True)
    orders = await invoice_orders(db, inv)
    taxes = await tax_summary(db, inv)

    # Line amounts are shown before imposed tax (the tax is listed once, under the subtotal).
    # VAT-inclusive prices stay as they are: the VAT is inside them.
    def _net(r) -> float:
        total = float(r.get("total") or 0)
        mode = "detailed" if itemised else (inv.display_mode or "detailed")
        if mode == "detailed":
            return total - r.get("imposed_tax", 0.0)
        if mode == "simplified" and r.get("order_id"):
            return total - taxes["imposed_by_order"].get(r["order_id"], 0.0)
        if mode == "one_line":
            return total - taxes["imposed"]
        return total

    from backend.services.multi_asset import group_rows
    rows = []
    for r in group_rows(lines):
        if r["row"] == "group":
            rows.append([r["item"], "", "", ""])
        elif r["row"] == "subtotal":
            rows.append(["", "", f"{r['item']} subtotal", money(r["total"])])
        else:
            net = _net(r)
            qty = float(r["qty"] or 0)
            unit = (net / qty) if qty else float(r["unit_price"] or 0)
            rows.append([("   " if "item" in r else "") + (r["description"] or ""),
                         f"{qty:g}", money(unit), money(net)])
    payer_id = getattr(inv, "payer_client_id", None) or inv.client_id
    payer = None
    if payer_id:
        payer = (await db.execute(select(Client).where(Client.id == payer_id))).scalar_one_or_none()
    seller_lines, seller_meta = await _seller(db, org, inv)
    mode_label = "Itemised copy" if itemised else {"detailed": "Detailed", "simplified": "Simplified (per order)",
                  "one_line": "Single line"}.get(inv.display_mode or "detailed", "Detailed")

    def _day(dt):
        # A date picked on a manual invoice is stored as plain midnight (finance._pdate): it is
        # that calendar day, not a UTC instant (moved to the shop's clock it printed a day early
        # west of UTC). Made-by-the-app dates are instants (utcnow, with microseconds).
        if not dt:
            return None
        return (dt if dt.time() == dt.min.time() else utc_to_wall(dt, tz)).strftime("%Y-%m-%d")
    from backend.models import Employee
    tech_ids = {o.assigned_to_id for o in orders if o.assigned_to_id}
    techs = {e.id: e.name for e in (await db.execute(select(Employee).where(
        Employee.id.in_(tech_ids), Employee.org_id == inv.org_id))).scalars().all()} if tech_ids else {}
    meta = seller_meta + [
            ("Bill to", payer.name if payer else None),
            ("Address", (getattr(payer, "billing_address", None) or getattr(payer, "address", None)) if payer else None),
            ("Customer tax ID", getattr(payer, "tax_id", None) if payer else None),
            ("Work orders", ", ".join(o.order_number for o in orders) or None),
            # QA 21 Dec 2026 (L2): who did the work (each job's assigned technician, once each)
            ("Technician", ", ".join(dict.fromkeys(techs[o.assigned_to_id] for o in orders
                                                   if o.assigned_to_id in techs)) or None),
            # H-32: "Display" is an internal rendering mode, not for the customer — show it only on
            # the itemised copy (where it reads "Itemised copy"), never a bare "Detailed".
            ("Display", mode_label if itemised else None),
            ("Issued", _day(inv.issued_at)),
            ("Due", _day(inv.due_at)),
            ("Status", (inv.status or "draft").title())]
    totals = [["", "", lbl, money(amt)] for lbl, amt in invoice_total_rows(inv, taxes)]
    # H-32: carry the shop's logo and brand colour onto the PDF so it matches the shop's other
    # documents instead of a fixed plain layout. Brand colour is opt-in (doc_brand_color_on).
    _logo = getattr(org, "logo_data", None) if org else None
    _brand = (getattr(org, "brand_primary_color", None)
              if org and getattr(org, "doc_brand_color_on", False) else None)
    return printing.render_document(
        title="Invoice", org_name=org_name, lang=lang, number=inv.invoice_number,
        meta=[m for m in meta if m[1]], header_lines=seller_lines,
        headers=["Description", "Qty", "Unit", "Total"], rows=rows,
        totals=totals, tz=tz, logo=_logo, brand_color=_brand)


async def auto_draft_on_close(db: AsyncSession, order: Order) -> Invoice | None:
    """When the org opted in, create a draft invoice for a just-closed order.
    Idempotent: never creates a second invoice for the same order. Returns the
    invoice (new or existing) or None when the feature is off."""
    org = (await db.execute(select(Organisation).where(
        Organisation.id == order.org_id))).scalar_one_or_none()
    if not org or not getattr(org, "auto_draft_invoice_on_close", False):
        return None
    # already invoiced (on its own or a shared invoice)? don't duplicate. A cancelled one doesn't count.
    from backend.services.invoice_money import invoices_for_order
    existing = next(iter(await invoices_for_order(db, order.id)), None)
    if existing:
        return await _draft_remainder(db, org, order) or existing

    from backend.services.invoice_money import new_invoice
    due_days = getattr(org, "default_due_days", None) or 30
    return await new_invoice(db, org_id=order.org_id, orders=[order],
                             display_mode=getattr(org, "default_invoice_display", "detailed"),
                             auto_drafted=True, due_at=now_utc() + timedelta(days=due_days))


async def _draft_remainder(db: AsyncSession, org, order: Order):
    """Several items per job: items collected earlier were billed line by line ("Collect &
    invoice"). On close, draft the lines nobody billed yet — unless a whole-job invoice exists."""
    from backend.models import InvoiceLine, OrderLine
    from backend.services import multi_asset as ma
    billed = await ma.invoiced_line_ids(db, order.org_id, order.id)
    if not billed:
        return None
    from backend.models import InvoiceOrder
    partial = select(InvoiceLine.invoice_id).where(InvoiceLine.order_line_id.isnot(None))
    linked = select(InvoiceOrder.invoice_id).where(InvoiceOrder.order_id == order.id)
    whole = (await db.execute(select(Invoice.id).where(
        Invoice.org_id == order.org_id, (Invoice.order_id == order.id) | Invoice.id.in_(linked),
        Invoice.status.notin_(ma.VOID_INVOICE), Invoice.id.notin_(partial)))).scalars().first()
    if whole:
        return None
    rest = [l for l in (await db.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars().all()
            if l.id not in billed]
    if not rest:
        return None
    inv = await ma.bill_lines(db, order, rest, display_mode=getattr(org, "default_invoice_display", "detailed") or "detailed")
    inv.auto_drafted = True
    return inv
