"""144if / 144js — in-house e-invoicing (region-aware).

Generates a standards-based UBL 2.1 Invoice XML from a Teckli invoice. For EU
orgs the output targets **EN 16931 / Peppol BIS Billing 3.0** (the profile the EU
e-invoicing mandates build on): correct CustomizationID + ProfileID, party country
codes and legal entity, a real TaxTotal→TaxSubtotal with category + percent, and a
ClassifiedTaxCategory on every line. Non-EU orgs get the EN 16931 base customization
without the Peppol profile.

Fully deterministic and dependency-free — no third-party service. We do NOT submit
to any tax authority: live clearance (Peppol Access Point, or national systems like
Italy's SdI) needs certified credentials; status beyond "issued" is recorded via the
status endpoint. This produces the compliant document the shop hands to its Access
Point / accountant / customer.

The XML assembly (`render_ubl`) is a pure function over a plain dict so it can be
unit-tested without a database.
"""
import math
from xml.sax.saxutils import escape

from fastapi import HTTPException
from sqlalchemy import select

from backend.models import Client, Invoice, LegalEntity, Organisation, Tax
from backend.services import regions
from backend.services.invoicing import display_lines, invoice_orders
from backend.services.money import q2
from backend.services.dates import now_utc


# A tax authority can't take tax on nothing, or a total its own amounts don't come to.
_NO_BASE = ("This invoice has more taken off than the work comes to, so an e-invoice can't be made for it. "
            "Check its discounts and coupons.")


def _d(dt) -> str:
    return (dt or now_utc()).strftime("%Y-%m-%d")


def _money(n) -> str:
    return f"{float(n or 0):.2f}"


def _plain(n: float, places: int) -> str:
    """A number in full (never 1e+06), without needless zeros."""
    return f"{n:.{places}f}".rstrip("0").rstrip(".")


def _price(net: float, qty: float) -> str:
    """The unit price: two decimals, more when it takes more for quantity x price to be the line."""
    places = next((d for d in range(2, 10) if q2(round(net / qty, d) * qty) == q2(net)), 10)
    return f"{net / qty:.{places}f}"


def _e(v) -> str:
    return escape(str(v)) if v not in (None, "") else ""


PEPPOL_CUSTOMIZATION = "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0"
PEPPOL_PROFILE = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
EN16931_BASE = "urn:cen.eu:en16931:2017"


def _party_xml(tag: str, p: dict, currency: str) -> str:
    country = f"<cac:Country><cbc:IdentificationCode>{_e(p['country'])}</cbc:IdentificationCode></cac:Country>" if p.get("country") else ""
    tax_scheme = (f"<cac:PartyTaxScheme><cbc:CompanyID>{_e(p['tax_id'])}</cbc:CompanyID>"
                  f"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>") if p.get("tax_id") else ""
    return f"""  <cac:{tag}><cac:Party>
    <cac:PartyName><cbc:Name>{_e(p['name'])}</cbc:Name></cac:PartyName>
    <cac:PostalAddress><cbc:StreetName>{_e(p.get('address'))}</cbc:StreetName>{country}</cac:PostalAddress>
    {tax_scheme}
    <cac:PartyLegalEntity><cbc:RegistrationName>{_e(p['name'])}</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:{tag}>"""


def render_ubl(data: dict) -> str:
    """Pure: build the UBL XML from a plain data dict.

    data = {standard, currency, doc_id, issue_date, due_date, supplier{}, customer{},
            subtotal, discount, tax, total, rounding, lines[{description, qty, net, rate}],
            taxes[{rate, taxable, tax, discount}]}
    Amounts are before tax, and add up: the lines to subtotal, the taxes' taxable to subtotal less
    discount, and that plus tax (and rounding) to total. A line's quantity carries its sign.
    """
    cur = data["currency"]
    is_eu = data.get("standard") == "en16931"
    customization = PEPPOL_CUSTOMIZATION if is_eu else EN16931_BASE
    profile = f"  <cbc:ProfileID>{PEPPOL_PROFILE}</cbc:ProfileID>\n" if is_eu else ""

    def category(tag: str, rate: float) -> str:
        return (f'<cac:{tag}><cbc:ID>{"S" if rate else "Z"}</cbc:ID><cbc:Percent>{_plain(rate, 6)}</cbc:Percent>'
                f'<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:{tag}>')

    line_xml = [f"""  <cac:InvoiceLine>
    <cbc:ID>{i}</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">{_plain(l['qty'], 4)}</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="{cur}">{_money(l['net'])}</cbc:LineExtensionAmount>
    <cac:Item><cbc:Name>{_e(l.get('description') or 'Item')}</cbc:Name>
      {category("ClassifiedTaxCategory", l['rate'])}
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="{cur}">{_price(l['net'], l['qty'])}</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>""" for i, l in enumerate(data["lines"], start=1)]
    allowance_xml = "".join(f"""  <cac:AllowanceCharge>
    <cbc:ChargeIndicator>false</cbc:ChargeIndicator>
    <cbc:AllowanceChargeReason>Discount</cbc:AllowanceChargeReason>
    <cbc:Amount currencyID="{cur}">{_money(t['discount'])}</cbc:Amount>
    {category("TaxCategory", t['rate'])}
  </cac:AllowanceCharge>
""" for t in data["taxes"] if t["discount"])
    tax_xml = "".join(f"""
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="{cur}">{_money(t['taxable'])}</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="{cur}">{_money(t['tax'])}</cbc:TaxAmount>
      {category("TaxCategory", t['rate'])}
    </cac:TaxSubtotal>""" for t in data["taxes"])
    discount, rounding = data["discount"], data["rounding"]
    allowed = f'\n    <cbc:AllowanceTotalAmount currencyID="{cur}">{_money(discount)}</cbc:AllowanceTotalAmount>' if discount else ""
    rounded = f'\n    <cbc:PayableRoundingAmount currencyID="{cur}">{_money(rounding)}</cbc:PayableRoundingAmount>' if rounding else ""
    subtotal, tax, total = data["subtotal"], data["tax"], data["total"]
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:CustomizationID>{customization}</cbc:CustomizationID>
{profile}  <cbc:ID>{_e(data['doc_id'])}</cbc:ID>
  <cbc:IssueDate>{data['issue_date']}</cbc:IssueDate>
  <cbc:DueDate>{data['due_date']}</cbc:DueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>{cur}</cbc:DocumentCurrencyCode>
{_party_xml("AccountingSupplierParty", data["supplier"], cur)}
{_party_xml("AccountingCustomerParty", data["customer"], cur)}
{allowance_xml}  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="{cur}">{_money(tax)}</cbc:TaxAmount>{tax_xml}
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="{cur}">{_money(subtotal)}</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="{cur}">{_money(subtotal - discount)}</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="{cur}">{_money(total - rounding)}</cbc:TaxInclusiveAmount>{allowed}{rounded}
    <cbc:PayableAmount currencyID="{cur}">{_money(total)}</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
{chr(10).join(line_xml)}
</Invoice>
"""


def _spread(total: float, weights: list[float]) -> list[float]:
    """A total shared out by weight, to the cent; the largest share takes what rounding leaves."""
    whole = sum(weights)
    out = [q2(total * w / whole) if whole else 0.0 for w in weights]
    if out:
        big = max(range(len(out)), key=lambda i: abs(weights[i]))
        out[big] = q2(out[big] + total - sum(out))
    return out


def _whole_rate(base: float, tax: float, known: list[float]) -> float:
    """The rate for an invoice whose tax is one amount: a rate the shop uses when it gives that tax
    to the cent, else the simplest one that does."""
    raw = tax / base * 100
    exact = [k for k in known if k and q2(base * k / 100) == tax]
    if exact:
        return min(exact, key=lambda k: abs(k - raw))
    return next((round(raw, d) for d in range(6) if round(raw, d) and q2(base * round(raw, d) / 100) == tax),
                round(raw, 6) or 0.000001)


async def _amounts(db, inv: Invoice) -> dict:
    """The invoice's lines before tax, and its tax by rate, adding up to its own stored totals.

    A line's tax is inside its stored total (added on top, or VAT in the price); it comes off here. A
    row over several rates (a kit, or a whole job on one line) is listed once per rate. When the lines
    don't explain the invoice (an amount typed by hand, or a job changed after it was sent), it is one
    line for the whole subtotal."""
    from backend.services.tax import line_tax
    discount, tax, total = q2(inv.discount or 0), q2(inv.tax or 0), q2(inv.total or 0)
    subtotal = q2(inv.subtotal or total + discount - tax)
    detailed = (inv.display_mode or "detailed") == "detailed"
    rows = await display_lines(db, inv, with_tax=True)
    every = rows if detailed else await display_lines(db, inv, itemised=True, with_tax=True)
    jobs = [m for r in every for m in r.get("job_lines", ())]

    def by_rate(lines, gross: float) -> dict:
        if not lines:
            return {0.0: gross}
        out: dict = {}
        for m in lines:
            t = line_tax(qty=m.qty, unit_price=m.unit_price, discount=m.discount,
                         discount_type=m.discount_type, tax_rate=m.tax_rate, tax_mode=m.tax_mode)
            rate = float(m.tax_rate or 0)
            out[rate] = out.get(rate, 0.0) + float(m.total or 0) - t
        return out

    lines = []
    for r in rows:
        if detailed or not r.get("order_id"):
            behind = r.get("job_lines", ())
        else:
            behind = [m for m in jobs if m.order_id == r["order_id"]]
        if inv.display_mode == "one_line":      # everything the invoice bills, on one line
            split = by_rate(jobs, 0.0)
            split[0.0] = split.get(0.0, 0.0) + sum(float(e["total"] or 0) for e in every if "job_lines" not in e)
        else:
            split = by_rate(behind, float(r["total"] or 0))
        split = {k: q2(v) for k, v in split.items() if q2(v)} or {max(split): 0.0}     # free: at its own rate
        for rate, net in split.items():
            qty = abs(float(r["qty"] or 0)) or 1.0
            lines.append({"description": r["description"], "qty": -qty if net < 0 else qty, "net": net, "rate": rate})

    # What rounding the job's total (Settings) added or took off is on no line: it is shown as rounding.
    rounding, cents = 0.0, 0.01 * max(len(jobs), 1)
    off = q2(subtotal - sum(l["net"] for l in lines))
    if off and jobs:
        orders = {o.id: float(o.total or 0) for o in await invoice_orders(db, inv)}
        step = q2(sum(orders.values()) - sum(float(m.total or 0) for m in jobs))
        if abs(step) <= 0.03 * len(orders) and abs(off - step) <= cents and abs(off - step) < abs(off):
            rounding, subtotal, off = step, q2(subtotal - step), q2(off - step)
    if off and lines and abs(off) <= cents:     # each line's tax was rounded on its own
        big = max(lines, key=lambda l: abs(l["net"]))
        big["net"] = q2(big["net"] + off)
    elif off or not lines:
        if lines and not tax and q2(sum(float(r["total"] or 0) for r in rows)) == subtotal:
            # stored without tax, at the lines' own totals
            lines = [{"description": r["description"], "net": q2(r["total"] or 0), "rate": 0.0,
                      "qty": math.copysign(abs(float(r["qty"] or 0)) or 1.0, float(r["total"] or 0))} for r in rows]
        else:
            lines = [{"description": " ".join(filter(None, ["Services & products", inv.invoice_number])),
                      "qty": -1.0 if subtotal < 0 else 1.0, "net": subtotal, "rate": 0.0}]

    # The discount was given on the work: money refunded later, which is a line of its own, has no share of it.
    sold = by_rate([m for m in jobs if m.kind != "refund"], 0.0)
    sold[0.0] = sold.get(0.0, 0.0) + sum(float(e["total"] or 0) for e in every if "job_lines" not in e)

    def grouped() -> list[dict]:
        nets: dict = {}
        for l in lines:
            nets[l["rate"]] = q2(nets.get(l["rate"], 0.0) + l["net"])
        refunded = any(m.kind == "refund" for m in jobs) and sum(sold.get(k, 0.0) for k in nets)
        offs = _spread(discount, [sold.get(k, 0.0) for k in nets] if refunded else list(nets.values()))
        return [{"rate": k, "taxable": q2(v - d), "discount": d, "tax": q2((v - d) * k / 100)}
                for (k, v), d in zip(nets.items(), offs)]
    taxes = grouped()
    gap = q2(tax - sum(t["tax"] for t in taxes))
    if abs(gap) > cents or (gap and not any(t["rate"] for t in taxes)):
        # The invoice's tax isn't its lines' own (typed on the invoice, or a discount taken after
        # tax): one rate for the whole invoice, what the tax comes to.
        base = q2(subtotal - discount)
        if tax and (not base or not 0 < tax / base <= 1):
            raise HTTPException(422, _NO_BASE)
        known = [float(m.tax_rate or 0) for m in jobs] + [float(k) for k in (await db.execute(select(Tax.rate).where(
            Tax.org_id == inv.org_id, Tax.active.is_(True)))).scalars()]
        rate = _whole_rate(base, tax, known) if tax else 0.0
        for l in lines:
            l["rate"] = rate
        taxes = grouped()
        gap = q2(tax - sum(t["tax"] for t in taxes))
    if gap:
        big = max((t for t in taxes if t["rate"]), key=lambda t: abs(t["taxable"]))
        big["tax"] = q2(big["tax"] + gap)
    if q2(subtotal - discount + tax + rounding) != total:
        raise HTTPException(422, _NO_BASE)     # held at zero: more taken off than the work came to
    return {"subtotal": subtotal, "discount": discount, "tax": tax, "total": total, "rounding": rounding,
            "lines": lines, "taxes": taxes}


async def build_ubl(db, org_id: str, inv: Invoice) -> str:
    """Gather invoice data from the DB and render region-aware UBL."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    client = (await db.execute(select(Client).where(Client.id == inv.client_id))).scalar_one_or_none() if inv.client_id else None
    legal = None
    if inv.legal_entity_id:
        legal = (await db.execute(select(LegalEntity).where(LegalEntity.id == inv.legal_entity_id))).scalar_one_or_none()
    if legal is None:
        legal = (await db.execute(select(LegalEntity).where(
            LegalEntity.org_id == org_id, LegalEntity.is_default == True))).scalars().first()  # noqa: E712

    pack = regions.pack_for(getattr(org, "country", None), getattr(org, "region", None),
                            getattr(org, "currency_code", None), getattr(org, "currency", None))
    currency = pack["currency_code"] or "USD"
    org_country = (getattr(org, "country", "") or "").upper() or None

    amounts = await _amounts(db, inv)

    data = {
        "standard": pack["einvoice"]["standard"],
        "currency": currency,
        "doc_id": inv.einvoice_number or inv.invoice_number or inv.id,
        "issue_date": _d(inv.einvoice_issued_at or inv.issued_at or inv.created_at),
        "due_date": _d(getattr(inv, "due_at", None)),
        "supplier": {
            "name": (legal.name if legal else (org.name if org else "")) or "Supplier",
            "tax_id": (getattr(legal, "tax_id", "") if legal else "") or (getattr(legal, "vat_no", "") if legal else ""),
            "address": (getattr(legal, "address", "") if legal else "") or (getattr(org, "company_address", "") if org else ""),
            "country": org_country,
        },
        "customer": {
            "name": (client.name if client else "") or "Customer",
            "tax_id": (getattr(client, "tax_id", "") if client else ""),
            "address": (getattr(client, "address", "") if client else ""),
            "country": (getattr(client, "country", "") if client else "") or org_country,
        },
        **amounts,
    }
    return render_ubl(data)
