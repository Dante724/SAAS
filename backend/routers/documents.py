"""Phase F — Documents, Templates & Barcodes.
Branded HTML/PDF documents auto-filled from order data via {variables}.
Also: order barcode lookup for scanner search.

Build 144s — full Orderry-parity variable catalog: grouped variables
(Company, Legal entity, Client, Payer, Ticket, Device, Tables, Employees,
Finance, Date, Other), per-row product variables that repeat inside a
products table, pre-built table blocks ({Products Table} etc.), and
Orderry-exact default Estimate + Price-tag templates seeded for new orgs.
"""
import asyncio
import functools
import html as _html_mod
import logging
import re
import json
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from typing import Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from backend.services import locked_codes
from backend.services.html_clean import clean_template_html
from backend.db.database import get_db
from backend.models import (
    DocumentTemplate, GeneratedDocument, Order, OrderLine, Client,
    Employee, Organisation, Invoice, LegalEntity, Location, Part,
    CustomField, WorkOrderType, Device,
)
from backend.services.auth import assert_perm, get_current_employee, has_perm, require_perm, record_scope
from backend.services.codes import (
    barcode_svg, code128_svg, label_barcode, qr_svg, unprintable_message, validate_barcode_options,
)
from backend.config import settings
from backend.services.dates import now_utc
from backend.services.money import d2

log = logging.getLogger(__name__)


class _Html(str):
    """A variable value that is deliberate, already-safe markup (tables, logo, QR/barcode
    SVG, buttons). Every other value is HTML-escaped when substituted into a document, so
    client names, complaints, notes etc. can never inject script into a printed page."""


def _esc(v) -> str:
    return _html_mod.escape(str(v), quote=True)


def _sub(v) -> str:
    return v if isinstance(v, _Html) else _esc(v)

router = APIRouter(prefix="/api/documents", tags=["documents"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}

# ── Variable catalog (Orderry-style), grouped for the editor side-panel. ──────
# Every code here is resolved in _resolve() (document-level) or _row_vars()
# (per line, inside a products/services table). A new code just needs a value.
VARIABLE_GROUPS = [
    ("Company", ["{Company Name}", "{Company Address}", "{Company Phone}",
                 "{Company Email}", "{Company Website}", "{Company Logo}", "{Brand Color}",
                 "{Company Details}", "{Company Note}"]),
    ("Legal entity", ["{Legal Entity Name}", "{Legal Entity Tax ID}",
                      "{Legal Entity Address}", "{Legal Entity Details}",
                      "{Legal Entity Registration No}", "{Legal Entity VAT}",
                      "{Legal Entity Bank Name}", "{Legal Entity Bank Account}",
                      "{Legal Entity Phone}", "{Legal Entity Email}", "{Legal Entity Director}",
                      # Orderry-exact names (alias same data where present, else blank for parity)
                      "{Legal Entity Registration Number}", "{Legal Entity TIN}",
                      "{Legal Entity Phone Number}", "{Legal Entity IBAN}",
                      "{Legal Entity Additional Info}", "{Legal Entity Country}",
                      "{Legal Entity State}", "{Legal Entity City}",
                      "{Legal Entity Address Line 1}", "{Legal Entity Address Line 2}",
                      "{Legal Entity Postal Code}", "{Legal Entity Bank Address}",
                      "{Legal Entity SWIFT}", "{Legal Entity Additional Payment Info}"]),
    # 144hk — interactive blocks: print-safe CTAs that link to the live public page
    # (approve / pay / sign already work there); on paper they degrade to link + QR.
    ("Interactive", ["{Approve Button}", "{Pay Now Button}", "{Sign Here}",
                     "{Customer Signature}", "{Signer Name}", "{Verify Badge}", "{Work Summary}"]),
    ("Customer", ["{Client Name}", "{Client First Name}", "{Client Last Name}",
                "{Client Phone}", "{Client Email}", "{Client Address}", "{Client Billing Address}",
                "{Client Tax ID}", "{Client Registration No}",
                # Orderry-exact names
                "{Client Tax Identification Number}", "{Client Business Registration Number}",
                "{Client Phone Type}", "{Client Birthday}", "{Client Age}", "{Client Middle Name}",
                "{Client Billing Address Line 1}", "{Client Billing Address Line 2}",
                "{Client Billing Address City}", "{Client Billing Address State}",
                "{Client Billing Address Postal Code}", "{Client Billing Address Country}",
                "{Client Billing Address Comment}"]),
    ("Payer", ["{Payer Name}", "{Payer First Name}", "{Payer Last Name}",
               "{Payer Phone}", "{Payer Email}", "{Payer Address}", "{Payer Billing Address}",
               "{Payer Tax Identification Number}", "{Payer Business Registration Number}",
               "{Payer Phone Type}", "{Payer Birthday}", "{Payer Age}"]),
    ("Ticket", ["{Order Number}", "{Order Status}", "{Today Date}", "{Order Created Date}",
                "{Order Done Date}", "{Order Due Date}", "{Order Scheduled Date}", "{Order Complaint}",
                "{Order Conclusion}", "{Order Manager Notes}", "{Order Technician Notes}",
                "{Order Urgent}", "{Ad Campaign}", "{Location}", "{Location Address}",
                # Orderry-exact names
                "{Order Malfunction}", "{Order Comment}", "{Order Address}", "{Order Duration}",
                "{Order Resource}", "{Order Scheduled For}", "{Order Scheduled To}",
                "{Urgent}", "{Order Type}", "{Custom Fields}", "{Estimate Valid Until}"]),
    ("Device", ["{Asset Owner}", "{Asset Warehouse}", "{Asset Type}", "{Asset Brand}",
                "{Asset Model}", "{Asset Modification}", "{Asset Color}", "{Asset Year}",
                "{Asset Cost}", "{Asset Serial Number}", "{Asset Description}",
                "{Asset Address}", "{Asset State}", "{Asset IMEI}", "{Asset VIN}", "{Vehicle Number Plate}"]),
    ("Tables", [
        # table blocks — expand to a full <table>
        "{All Items By Technicians}", "{All Items Table}", "{Products Table}",
        "{Products Table By Technicians}", "{Services Table}", "{Services Table By Technicians}",
        # per-row product variables — repeat inside a products table row
        "{Row Number}", "{Product Name}", "{Product Qty}", "{Product UoM}",
        "{Product Code}", "{Product SKU}", "{Product MPN}", "{Product Barcode}", "{Product Serial Number}", "{Product Description}",
        "{Product Code Barcode}", "{Product SKU Barcode}", "{Product MPN Barcode}",
        "{Product Comment}", "{Product Color}", "{Product Bin Location}", "{Product Warehouse}",
        "{Product Default Supplier Name}", "{Product Client Warranty}", "{Product Expiration Date}",
        "{Product Length}", "{Product Width}", "{Product Height}", "{Product DimensionsUnit}",
        "{Product GrossWeight}", "{Product WeightUnit}",
        "{Product Price}", "{Product Price Without Discount}",
        "{Product Price Without Taxes}", "{Product Price Without Discount And Without Taxes}",
        "{Product Amount}", "{Product Amount Without Discount}",
        "{Product Amount Without Taxes}", "{Product Amount Without Discount And Without Taxes}",
        "{Product Tax Amount}", "{Product Discount Pct}", "{Product Discount Sum}",
        "{Technician Name}", "{Technician Phone}", "{Technician Job Title}",
        # document-level totals
        "{Subtotal}", "{Tax Name}", "{Tax Rate}", "{Tax Summary}", "{Tax Value}", "{Tax Value Spelled Out}",
        "{Total Amount}", "{Total Amount Without Discount}",
        "{Total Amount Without Discount And Without Taxes}",
        "{Total Discount}", "{Total Discount Without Taxes}", "{Total Discount Sum}", "{Total Qty}"]),
    ("Employees", ["{Current User}", "{Order Assignee Name}", "{Order Assignee Phone}",
                   "{Order Assignee Position}", "{Order Closed By}", "{Order Created By}",
                   "{Order Manager Name}", "{Order Manager Phone}", "{Order Manager Notes}",
                   "{Order Technician Notes}"]),
    ("Finance", ["{Order Total}", "{Order Paid}", "{Order Balance Due}", "{Order Prepayment}",
                 "{Order Warranty Expiration Date}", "{Currency}",
                 "{Total Amount Spelled Out}", "{Order Paid Spelled Out}", "{Balance Due Spelled Out}",
                 "{Order Payment URL}",
                 # Orderry-exact names
                 "{Estimated Price}", "{Estimated Price Spelled Out}", "{Paid Spelled Out}",
                 "{Order sum}", "{Balance Due}", "{Total Paid Amount}", "{Total Paid Tax Amount}",
                 "{Total Paid Amount Without Taxes}", "{Total Amount Without Taxes}",
                 "{Total Discount Pct}", "{Paid}"]),
    # Invoice-document variables (resolved by the invoice renderer)
    ("Invoice", ["{Invoice Number}", "{Invoice Date}", "{Invoice Due Date}", "{Invoice Status}",
                 "{Invoice Comment}", "{Invoice Subtotal}", "{Invoice Tax}", "{Invoice Total}",
                 "{Invoice Paid}", "{Invoice Balance Due}", "{Invoice Table}", "{Invoice Payment URL}",
                 "{Invoice Credited}", "{Invoice Total Amount}", "{Invoice Created By}", "{Invoice Manager Name}",
                 "{Payment Method}", "{Comment}",
                 # the job the invoice bills (the first one, when it bills several)
                 "{Order Number}", "{Order Malfunction}", "{Order Complaint}", "{Order Technician Notes}",
                 "{Order Conclusion}", "{Order Created Date}", "{Order Done Date}", "{Order Assignee Name}",
                 "{Order Custom Fields}",
                 # per row: the job that row belongs to (invoices billing several jobs)
                 "{Row Order Number}", "{Row Order Fault}", "{Row Order Technician Notes}"]),
    # opb — credit-note documents (resolved by _resolve_credit_note)
    ("Credit note", ["{Credit Note Number}", "{Credit Note Date}", "{Credit Note Status}",
                     "{Credit Note Reason}", "{Credit Note Invoice}", "{Credit Note Subtotal}",
                     "{Credit Note Tax}", "{Credit Note Total}", "{Credit Note Total Spelled Out}",
                     "{Credit Note Table}"]),
    # QA 21 Dec 2026: a till receipt's own variables (the editor listed none of them). Orderry's sales
    # group has no payment method, tender or barcode; these do.
    ("Sale", ["{Sale Number}", "{Sale Date}", "{Seller Name}", "{Payment Status}", "{Payments}",
              "{Payment Methods}", "{Paid Amount}", "{Refunded Amount}", "{Gift Card}",
              "{Sale Discount}", "{Invoice Total Items}", "{Total Amount Without Taxes}", "{Manager Name}"]),
    ("Date", ["{Today Date}", "{Current Date}", "{Today Datetime}",
              "{Order Closed Date}", "{Order Due Date Time}"]),
    ("Links", ["{Tracking URL}", "{Client Feedback URL}", "{Public Order URL}",
               # Orderry-exact names + QR variants
               "{Public Page URL}", "{Order URL}", "{Public Page QR Code}",
               "{Client Feedback QR Code}", "{Order Payment QR}"]),
    ("Other", ["{Barcode}", "{QR Code}", "{Product Title}", "{Product Article}", "{Price}"]),
]

# Flat list kept for backward compatibility with older callers.
AVAILABLE_VARIABLES = [v for _g, items in VARIABLE_GROUPS for v in items]
# Document-level names (row variables are filled or stripped by the table code).
_KNOWN_DOC_VARS = frozenset(v for v in AVAILABLE_VARIABLES
                            if not re.match(r"\{(?:Product |Row |Technician (?:Name|Phone|Job Title)\})", v))

# ── 144ho: org custom fields → document variables ────────────────────────────
_CF_PREFIX = {"order": "Order", "client": "Client", "device": "Asset"}


async def _custom_field_defs(db, org_id):
    """Every org custom field that maps to an order/client/asset document variable."""
    return (await db.execute(select(CustomField).where(
        CustomField.org_id == org_id,
        CustomField.entity_type.in_(("order", "client", "device")),
        CustomField.field_type != "header"))).scalars().all()


def _cf_value(f, rec):
    """This field's value for a document. An unlock code is never printed, whatever the template asks."""
    if rec is None or locked_codes.is_code_field(f.field_label, f.field_type):
        return None
    return (getattr(rec, "custom_data", None) or {}).get(f.field_key)


def _cf_varname(f) -> str:
    return "{%s %s}" % (_CF_PREFIX.get(f.entity_type, "Order"), f.field_label)


async def _custom_fields_block(db, org_id, order=None, device=None, client=None):
    """{Custom Fields} — every custom field set to show on the printed receipt (Settings → Forms →
    Customize → Shows on), as a label/value table. Empty when none apply."""
    from backend.routers.forms import shown_values
    rows = await shown_values(db, org_id, "show_on_print", order=order, device=device, client=client)
    if not rows:
        return ""
    return _Html("<table style='width:100%;border-collapse:collapse;margin:6px 0'><tbody>" + "".join(
        f"<tr><td style='padding:3px 8px 3px 0;color:#555;white-space:nowrap;vertical-align:top'>{_esc(r['label'])}</td>"
        f"<td style='padding:3px 0;font-weight:600'>{_esc(r['value'])}</td></tr>" for r in rows) + "</tbody></table>")


def _fmt_cf(val) -> str:
    if val is None or val == "":
        return "—"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, list):
        return ", ".join(str(x) for x in val) or "—"
    return str(val)

# doc_types that are physical labels / price tags — printed from inventory against a
# product (not an order), so they're excluded from the order Print dialog.
LABEL_DOC_TYPES = {"label", "price_tag", "product_label", "vehicle_label"}
PRINTED_LINK = "Estimate printed with its link, so the customer can answer it"

# When a template prints by itself: a job is created, a job is closed, a POS sale is made.
# A template can be on for several (stored comma-joined in auto_print_on, e.g. "create,close");
# none means it only prints when someone presses Print.
AUTO_PRINT_EVENTS = ("create", "close", "sale")
SALE_DOC_TYPES = ("receipt", "other")       # rendered against a sale, not a job


def auto_events(t) -> list[str]:
    """The events this template prints on by itself, in a fixed order."""
    on = set((getattr(t, "auto_print_on", None) or "").split(","))
    return [e for e in AUTO_PRINT_EVENTS if e in on]


def allowed_events(doc_type: Optional[str], body: Optional[str] = None) -> tuple[str, ...]:
    """Which events a template of this type can print on: an asset label (a label using {Asset …}
    variables) prints for a job, a receipt also for a sale; product price tags, credit notes and
    blocks never print by themselves."""
    if doc_type in ("component", "credit_note") or (doc_type in LABEL_DOC_TYPES and doc_type != "label"):
        return ()
    if doc_type == "label" and body is not None and "{Asset " not in body:
        return ()                            # a product price tag: printed from inventory
    if doc_type in SALE_DOC_TYPES:
        return AUTO_PRINT_EVENTS
    return ("create", "close")


def _events_value(events, doc_type: Optional[str], body: Optional[str] = None) -> Optional[str]:
    """Normalise a list of events into the stored value; 422 on one this template can't use."""
    want = {e for e in (events or []) if e and e != "none"}
    unknown = want - set(AUTO_PRINT_EVENTS)
    if unknown:
        raise HTTPException(422, f"Unknown print event: {', '.join(sorted(unknown))}")
    bad = want - set(allowed_events(doc_type, body))
    if bad:
        raise HTTPException(422, f"This document can't print automatically on: {', '.join(sorted(bad))}")
    return ",".join(e for e in AUTO_PRINT_EVENTS if e in want) or None

# Row-level markers: a <tbody> containing any of these is treated as a repeating
# product row. {Technician *} are resolved both at row and document level.
_ROW_MARKER_RE = re.compile(r"\{Product [^}]+\}|\{Row Number\}|\{Row Order [^}]+\}")
_ROW_VAR_RE = re.compile(r"\{Product [^}]+\}|\{Row Number\}|\{Row Order [^}]+\}|\{Technician (?:Name|Phone|Job Title)\}")
_TBODY_RE = re.compile(r"(<tbody[^>]*>)(.*?)(</tbody>)", re.S | re.I)

# 144id — Smart-doc conditionals: {#if Var}…{#else}…{/if} and {#unless Var}…{/unless}.
# B-08: a single left-to-right scan over the condition markers. The old implementation used a
# tempered-dot regex (quadratic) inside a "re-substitute until stable" loop — on a crafted body
# that was superlinear and, because Python's re holds the GIL, it froze the whole event loop
# (and so every tenant) for seconds, which no thread offload or wall-clock timeout could
# interrupt. This scanner is O(n): each marker is visited once, the lookahead is a plain [^}]
# class (no backtracking), and there is no outer loop. In-house, no template engine.
_COND_TOKEN_RE = re.compile(r"\{#(if|unless)\s+([^}]+?)\}|\{#else\}|\{/(?:if|unless)\}", re.S)
_EMPTYISH = {"", "—", "-", "0", "0.00", "none", "false", "n/a", "no"}
_COND_MAX_DEPTH = 100   # B-08: deepest {#if}/{#unless} nesting one render will resolve


def _truthy(doc: dict, name: str) -> bool:
    """A smart-doc condition is true when its variable resolved to real content —
    not blank, the em-dash placeholder, a zero amount, or a falsey word."""
    v = doc.get("{" + name.strip() + "}")
    if v is None:
        return False
    s = str(v).strip()
    if s.lower() in _EMPTYISH:
        return False
    # money like "0.00" / "0.00 USD" / "$0.00" counts as empty
    digits = re.sub(r"\D", "", s)
    if digits and set(digits) == {"0"} and not re.search(r"[A-Za-z]", re.sub(r"[A-Za-z]{3}$", "", s)):
        return False
    return True


def _conditionals(body: str, doc: dict) -> str:
    """Resolve {#if Var}…{#else}…{/if} and {#unless Var}…{/unless} in one linear pass.

    Text is emitted only while every enclosing block is on its live branch. Nesting is tracked
    on a stack regardless of whether we are emitting, so {/if} always restores the right outer
    state. A stray {#else}/{/if} (no open block) and a stray {#else} are passed through as
    literal text, matching the old "leave it untouched" behaviour for malformed templates."""
    if "{#" not in body:
        return body
    out: list[str] = []
    stack: list[tuple[bool, bool]] = []   # (outer_emit, cond) per open block
    emit = True
    pos = 0
    for m in _COND_TOKEN_RE.finditer(body):
        if emit and m.start() > pos:
            out.append(body[pos:m.start()])
        pos = m.end()
        tok = m.group(0)
        if m.group(1):                     # {#if Var} / {#unless Var}
            if len(stack) >= _COND_MAX_DEPTH:
                raise DocumentTooBig()     # absurdly deep nesting — refuse rather than recurse
            cond = _truthy(doc, m.group(2))
            if m.group(1) == "unless":
                cond = not cond
            stack.append((emit, cond))
            emit = emit and cond
        elif tok == "{#else}":
            if not stack:                  # stray else → literal
                if emit:
                    out.append(tok)
                continue
            outer, cond = stack[-1]
            emit = outer and not cond
        else:                              # {/if} / {/unless}
            if not stack:                  # stray close → literal
                if emit:
                    out.append(tok)
                continue
            outer, _ = stack.pop()
            emit = outer
    if emit and pos < len(body):
        out.append(body[pos:])
    return "".join(out)


# ── Default templates (Orderry-exact) ────────────────────────────────────────
# The estimate every shop was seeded with; an untouched copy is upgraded to the one below.
_ESTIMATE_V1 = """<style>
 .b-table > thead {background: #f0f0f0; border-left: 0; border-right: 0; border-bottom: 1px solid;}
 .b-table > thead > th { border-width: 0px; border-style: none;}
 .b-table >tbody> tr:nth-child(2n) { background: #f0f0f0;}
 .b-table >tfoot>tr > td.right:nth-child(n+1) { background: #f0f0f0;}
 .b-table >tbody { border-left: 0; border-right: 0; border-bottom: 1px solid;}
 .right > * {text-align: right !important; margin-right: 0 !important; margin-left: auto !important; padding:0 !important; border:0 !important;}
</style>
<table style="border-collapse: collapse; width: 99.9839%;" border="0"><tbody>
<tr><td style="width: 50%;"><span style="font-size: 18pt;"><strong>ESTIMATE</strong></span></td>
<td style="width: 50%; text-align: right;"><p>{Company Name}</p><p>{Company Email}</p><p>{Company Address}</p></td></tr>
</tbody></table>
<p>&nbsp;</p>
<table style="border-collapse: collapse; width: 99.9839%;" border="0"><tbody>
<tr><td style="width: 15.77%;"><strong>Customer</strong></td><td style="width: 31.66%;">{Client Name}</td><td style="width: 8.37%;">&nbsp;</td><td style="width: 9.85%;"><strong>Email</strong></td><td style="width: 34.25%;">{Client Email}</td></tr>
<tr><td><strong>Number</strong></td><td>{Order Number}</td><td>&nbsp;</td><td><strong>Phone</strong></td><td>{Client Phone}</td></tr>
<tr><td><strong>Date</strong></td><td>{Today Date}</td><td>&nbsp;</td><td><strong>Address</strong></td><td>{Client Address}</td></tr>
<tr><td><strong>Valid until</strong></td><td>{Order Due Date}</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td></tr>
</tbody></table>
<p>&nbsp;</p>
<table class="Products b-table b-table_style_simple" style="border-collapse: collapse; width: 100%; border-style: none;" border="0" cellspacing="0" cellpadding="0">
<thead><tr><th style="width: 9.34%;">#</th><th style="width: 47.35%;">Description</th><th style="width: 9.34%;">Qty</th><th style="width: 10.57%;">Unit Price</th><th style="width: 11.19%;">Tax</th><th style="width: 12.17%;">Amount</th></tr></thead>
<tbody>
<tr><td class="center" style="text-align:center;">{Row Number}</td><td>{Product Name}</td><td class="center" style="text-align:center;">{Product Qty}</td><td style="text-align:center;">{Product Price Without Taxes}</td><td class="right" style="text-align:right;">{Product Tax Amount}</td><td class="right" style="text-align:right;">{Product Amount}</td></tr>
</tbody>
<tfoot>
<tr><td style="text-align: right;" colspan="5"><strong>Subtotal:</strong></td><td class="right" style="font-weight:bold; text-align:right;">{Subtotal}</td></tr>
<tr><td style="text-align: right;" colspan="5"><strong>Total taxes {Tax Name} {Tax Rate}</strong></td><td class="right" style="text-align:right;"><strong>{Tax Value}</strong></td></tr>
<tr><td style="text-align: right;" colspan="5"><strong>Total:</strong></td><td class="right" style="font-weight:bold; text-align:right;">{Total Amount}</td></tr>
</tfoot>
</table>
<p>&nbsp;</p>
<p style="text-align: justify;">Estimates provided are an approximation of charges to you for the services requested. They are based on the anticipated work to be done. Unexpected complications may cause some deviation from the original quote. By signing, you authorize the repair work described in this estimate to be done and procuring the necessary material(s), including permission to operate testing or inspection. If any additional repairs are required, we will prepare a revised work order providing the cost of additional parts and labor and the total revised cost. All parts are new unless specified otherwise.</p>
<p><strong>TERMS &amp; CONDITIONS</strong></p>
<p>Discount applies to invoices paid on or before the due date.</p>
<p><strong>PAYMENT TERMS:</strong> Payment due within 14 days of invoice.</p>"""
# QA 22 Dec 2026: Orderry's estimate plus what it lacks: the shop's logo, phone and tax ID, the
# estimate's own valid-until date, the device, figures aligned right, online approval (link + QR)
# and a signature line under "By signing…".
DEFAULT_ESTIMATE_HTML = """<style>
 .b-table > thead {background: #f0f0f0; border-left: 0; border-right: 0; border-bottom: 1px solid;}
 .b-table > thead > th { border-width: 0px; border-style: none;}
 .b-table >tbody> tr:nth-child(2n) { background: #f0f0f0;}
 .b-table >tfoot>tr > td.right:nth-child(n+1) { background: #f0f0f0;}
 .b-table >tbody { border-left: 0; border-right: 0; border-bottom: 1px solid;}
 .right > * {text-align: right !important; margin-right: 0 !important; margin-left: auto !important; padding:0 !important; border:0 !important;}
</style>
<table style="border-collapse: collapse; width: 100%;" border="0"><tbody>
<tr><td style="width: 50%; vertical-align: top;">{Company Logo}<br><span style="font-size: 18pt;"><strong>ESTIMATE</strong></span></td>
<td style="width: 50%; text-align: right; vertical-align: top;"><strong>{Company Name}</strong><br>{Company Address}<br>{Company Phone}<br>{Company Email}{#if Legal Entity Tax ID}<br>Tax ID {Legal Entity Tax ID}{/if}</td></tr>
</tbody></table>
<p>&nbsp;</p>
<table style="border-collapse: collapse; width: 100%;" border="0"><tbody>
<tr><td style="width: 15.77%;"><strong>Customer</strong></td><td style="width: 31.66%;">{Client Name}</td><td style="width: 8.37%;">&nbsp;</td><td style="width: 9.85%;"><strong>Email</strong></td><td style="width: 34.25%;">{Client Email}</td></tr>
<tr><td><strong>Number</strong></td><td>{Order Number}</td><td>&nbsp;</td><td><strong>Phone</strong></td><td>{Client Phone}</td></tr>
<tr><td><strong>Date</strong></td><td>{Today Date}</td><td>&nbsp;</td><td><strong>Address</strong></td><td>{Client Address}</td></tr>
<tr><td><strong>Valid until</strong></td><td>{Estimate Valid Until}</td><td>&nbsp;</td><td><strong>Device</strong></td><td>{Asset Brand} {Asset Model}</td></tr>
</tbody></table>
<p>&nbsp;</p>
<table class="Products b-table b-table_style_simple" style="border-collapse: collapse; width: 100%; border-style: none;" border="0" cellspacing="0" cellpadding="0">
<thead><tr><th style="width: 6%; text-align: center;">#</th><th style="width: 46%; text-align: left;">Description</th><th style="width: 8%; text-align: right;">Qty</th><th style="width: 14%; text-align: right;">Unit Price</th><th style="width: 12%; text-align: right;">Tax</th><th style="width: 14%; text-align: right;">Amount</th></tr></thead>
<tbody>
<tr><td class="center" style="text-align:center; vertical-align: top;">{Row Number}</td><td style="vertical-align: top;">{Product Name}</td><td class="right" style="text-align:right; vertical-align: top;">{Product Qty}</td><td class="right" style="text-align:right; vertical-align: top; white-space: nowrap;">{Product Price Without Taxes}</td><td class="right" style="text-align:right; vertical-align: top; white-space: nowrap;">{Product Tax Amount}</td><td class="right" style="text-align:right; vertical-align: top; white-space: nowrap;">{Product Amount}</td></tr>
</tbody>
<tfoot>
<tr><td style="text-align: right;" colspan="5"><strong>Subtotal:</strong></td><td class="right" style="font-weight:bold; text-align:right;">{Subtotal}</td></tr>
<tr><td style="text-align: right;" colspan="5"><strong>Total taxes {Tax Name} {Tax Rate}</strong></td><td class="right" style="text-align:right;"><strong>{Tax Value}</strong></td></tr>
<tr><td style="text-align: right;" colspan="5"><strong>Total:</strong></td><td class="right" style="font-weight:bold; text-align:right;">{Total Amount}</td></tr>
</tfoot>
</table>
<p>&nbsp;</p>
<p style="text-align: justify;">Estimates provided are an approximation of charges to you for the services requested. They are based on the anticipated work to be done. Unexpected complications may cause some deviation from the original quote. By signing, you authorize the repair work described in this estimate to be done and procuring the necessary material(s), including permission to operate testing or inspection. If any additional repairs are required, we will prepare a revised work order providing the cost of additional parts and labor and the total revised cost. All parts are new unless specified otherwise.</p>
<p><strong>TERMS &amp; CONDITIONS</strong></p>
<p>Discount applies to invoices paid on or before the due date.</p>
<p><strong>PAYMENT TERMS:</strong> Payment due within 14 days of invoice.</p>
<table style="border-collapse: collapse; width: 100%;" border="0"><tbody>
<tr><td style="width: 50%; vertical-align: bottom;">{Sign Here}</td><td style="width: 50%; vertical-align: bottom;">{Approve Button}</td></tr>
</tbody></table>"""

LABEL_MM = (50.0, 30.0)      # the size our own label templates are made for

# ii144c — shelf labels for bins and stickers for serialized units (render-bin-labels / render-serial-labels)
DEFAULT_BIN_LABEL_HTML = """<div style="text-align:center;padding:2mm">
<div style="font-size:16pt;font-weight:bold">{Bin Name}</div>
<div style="font-size:8pt">{Warehouse Name} {Bin Zone} {Bin Shelf}</div>
<div>{Barcode}</div>
</div>"""
DEFAULT_SERIAL_LABEL_HTML = """<div style="text-align:center;padding:2mm">
<div style="font-size:9pt;font-weight:bold">{Product Name}</div>
<div>{Barcode}</div>
</div>"""

DEFAULT_PRICETAG_HTML = """<style>.code svg {max-height: 13mm;}</style>
<div style="text-align:center;padding:1mm 2mm;line-height:1.15">
<div style="font-size:8pt;font-weight:bold;max-height:2.3em;overflow:hidden">{Product Title}</div>
<div style="font-size:12pt;font-weight:bold">{Price} {Currency}</div>
{#if Product Article}<div style="font-size:7pt">{Product Article}</div>{/if}
<div class="code">{Barcode}</div>
</div>"""

# The price tag every shop got before 24 Dec 2026. Its table is wider than a label, which cut the
# barcode off; a copy nobody changed is upgraded to the one above.
_PRICETAG_V1 = """<style>
  body {margin: 2em;}
  tr, td {height: 2em;}
</style>
<table style="border-collapse: collapse; width: 15em; height: 11em;" border="1"><tbody>
<tr><td style="width: 50%;">{Company Name}</td><td style="width: 50%;">{Today Date}</td></tr>
<tr><td style="height: 3em; text-align: center;" colspan="2">{Product Title}</td></tr>
<tr><td style="text-align: center;" colspan="2"><span style="font-size: 14pt;"><strong>{Price} {Currency}</strong></span></td></tr>
<tr><td style="width: 50%;">{Product Code}</td><td style="width: 50%;">{Product Article}</td></tr>
<tr><td style="text-align: center;" colspan="2">{Barcode}</td></tr>
</tbody></table>"""

# The POS receipt, 80mm thermal. Filled from the sale (see _resolve_sale).
DEFAULT_SALE_RECEIPT_HTML = """<div style="padding: 4mm 3mm; font-size: 12px;">
<p style="text-align: center; margin: 0 0 6px;">{Company Logo}<br><strong style="font-size: 15px;">{Company Name}</strong><br>{Company Address}<br>{Company Phone}<br>Tax ID {Legal Entity Tax ID}</p>
<p style="margin: 0 0 8px;">Receipt {Sale Number}<br>{Sale Date}<br>Served by {Seller Name}</p>
{#if Client Name}<p style="margin: 0 0 8px;">Customer: {Client Name}</p>{/if}
<table style="width: 100%;"><tbody>
<tr><td>{Product Qty} &times; {Product Name}{Product Note}</td><td style="text-align: right; vertical-align: top;">{Product Amount}</td></tr>
</tbody></table>
<table style="width: 100%; margin-top: 6px; border-top: 1px dashed #999;"><tbody>
{#if Total Discount}<tr><td>Discount</td><td style="text-align: right;">&minus;{Total Discount}</td></tr>{/if}
{#if Tax Value}<tr><td>Tax {Tax Rate}</td><td style="text-align: right;">{Tax Value}</td></tr>{/if}
<tr><td><strong>Total</strong></td><td style="text-align: right;"><strong>{Total Amount}</strong></td></tr>
{#if Gift Card}<tr><td>Gift card</td><td style="text-align: right;">&minus;{Gift Card}</td></tr>{/if}
</tbody></table>
{#if Payments}<div style="margin-top: 6px; border-top: 1px dashed #999; padding-top: 4px;">{Payments}</div>{/if}
<p style="text-align: center; margin: 10px 0 4px;">{Payment Status} &middot; Thank you!</p>
<div style="text-align: center;">{Barcode}</div>
</div>"""

# The receipt every shop got before 22 Dec 2026: a copy nobody changed is upgraded to the one above.
_SALE_RECEIPT_V1 = """<div style="padding: 4mm 3mm; font-size: 12px;">
<p style="text-align: center; margin: 0 0 6px;"><strong style="font-size: 15px;">{Company Name}</strong><br>{Company Address}<br>{Company Phone}</p>
<p style="margin: 0 0 8px;">Receipt {Sale Number}<br>{Sale Date}</p>
{#if Client Name}<p style="margin: 0 0 8px;">Customer: {Client Name}</p>{/if}
<table style="width: 100%;"><tbody>
<tr><td>{Product Qty} &times; {Product Name}</td><td style="text-align: right;">{Product Amount}</td></tr>
</tbody></table>
<table style="width: 100%; margin-top: 6px; border-top: 1px dashed #999;"><tbody>
{#if Total Discount}<tr><td>Discount</td><td style="text-align: right;">&minus;{Total Discount}</td></tr>{/if}
{#if Tax Value}<tr><td>Tax</td><td style="text-align: right;">{Tax Value}</td></tr>{/if}
<tr><td><strong>Total</strong></td><td style="text-align: right;"><strong>{Currency}{Total Amount}</strong></td></tr>
{#if Gift Card}<tr><td>Gift card</td><td style="text-align: right;">&minus;{Gift Card}</td></tr>{/if}
</tbody></table>
<p style="text-align: center; margin: 10px 0 0;">{Payment Status} &middot; Thank you!</p>
</div>"""


def _parse_statuses(raw):
    try:
        v = json.loads(raw) if raw else []
        return [str(x) for x in v] if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def _ser_tpl(t: DocumentTemplate) -> dict:
    return {"id": t.id, "name": t.name, "doc_type": t.doc_type, "body_html": t.body_html,
            "auto_print_on": t.auto_print_on, "auto_print_events": auto_events(t),
            "auto_print_allowed": list(allowed_events(t.doc_type, t.body_html or "")),
            "is_default": t.is_default, "active": t.active,
            "page_size": getattr(t, "page_size", "a4") or "a4",
            "page_w_mm": getattr(t, "page_w_mm", None), "page_h_mm": getattr(t, "page_h_mm", None),
            "margin_mm": getattr(t, "margin_mm", None),
            "font_family": getattr(t, "font_family", "Sans-Serif") or "Sans-Serif",
            "print_statuses": _parse_statuses(getattr(t, "print_statuses", None)),
            "barcode_field": t.barcode_field,   # opa: null = first filled of barcode/sku/code
            "barcode_types": t.barcode_types if isinstance(t.barcode_types, dict) else {}}


_INVOICE_LEAD_V1 = '<h2 style="margin:8px 0 0">Invoice</h2><p>Work order {Order Number} · {Today Date}</p>'
# QA 21 Dec 2026 (L2): the job's Invoice print had no invoice number and no technician.
_INVOICE_LEAD = ('<h2 style="margin:8px 0 0">{#if Invoice Number}Invoice {Invoice Number}{#else}Invoice{/if}</h2>'
                 '<p>{#if Invoice Number}Issued {Invoice Date} · Due {Invoice Due Date}<br/>{/if}'
                 'Work order {Order Number} · {Today Date}<br/>Technician: {Order Assignee Name}</p>')


async def _ensure_defaults(db: AsyncSession, org_id: str):
    """Backfill the Orderry-style Estimate + Price tag templates.

    Idempotent by name: each default is added once per org (including existing
    orgs that already have their own templates) and never duplicated on repeat.
    Checks all rows (incl. soft-deleted) so a user who removes a default isn't re-seeded.
    """
    rows = (await db.execute(select(DocumentTemplate).where(DocumentTemplate.org_id == org_id))).scalars().all()
    existing = {(t.name or "").lower() for t in rows}
    types = {t.doc_type for t in rows}
    added = False
    # A job's Print menu needs a Work order and an Invoice; a shop that already has its own layout of
    # that kind (any name, even removed) gets nothing more. Both are job layouts (doc_type
    # "work_order"): an "invoice"-type layout is also offered on the Invoices page, where only
    # {Invoice ...} variables are filled, so a job-based one would print raw {Order ...} text there.
    from backend.services.ai import DOC_PRESETS, _assemble
    job_line = ('<p><strong>Work order {Order Number}</strong> · {Order Created Date}<br/>'
                'Problem: {Order Complaint}</p>')
    seeds = []
    if "work_order" not in types and "work order" not in existing:
        seeds.append(("Work order", "work_order_full", job_line))
    if "invoice" not in types and "invoice" not in existing:
        seeds.append(("Invoice", "invoice_detailed", _INVOICE_LEAD))

    def job_body(preset, lead):
        # The shop's own header; the invoice's number and dates only once the job has an invoice.
        blocks = ["header"] + [b for b in DOC_PRESETS[preset]["blocks"] if b not in ("header", "invoice_header")]
        return _assemble(blocks[:1]) + lead + _assemble(blocks[1:])
    for name, preset, lead in seeds:
        db.add(DocumentTemplate(org_id=org_id, name=name, doc_type="work_order",
                                body_html=job_body(preset, lead), page_size="a4"))
        added = True
    # QA 21 Dec 2026 (L2, L4): a default nobody changed gets the better layout. One a shop edited
    # (any change at all) is theirs and stays as it is.
    from backend.services.ai import _ITEMS_HTML, ITEMS_HTML_V1

    def v1(body):     # the same layout with the items table it was seeded with
        return body.replace(_ITEMS_HTML, ITEMS_HTML_V1)
    upgrades = {("invoice", "work_order"): ({v1(job_body("invoice_detailed", _INVOICE_LEAD_V1)),
                                             v1(job_body("invoice_detailed", _INVOICE_LEAD))},
                                            job_body("invoice_detailed", _INVOICE_LEAD)),
                ("work order", "work_order"): ({v1(job_body("work_order_full", job_line))},
                                               job_body("work_order_full", job_line)),
                ("sales receipt", "receipt"): ({_SALE_RECEIPT_V1}, DEFAULT_SALE_RECEIPT_HTML),
                ("estimate", "estimate"): ({_ESTIMATE_V1}, DEFAULT_ESTIMATE_HTML),
                ("price tag", "label"): ({_PRICETAG_V1}, DEFAULT_PRICETAG_HTML)}
    ours = {DEFAULT_PRICETAG_HTML, _PRICETAG_V1, DEFAULT_BIN_LABEL_HTML, DEFAULT_SERIAL_LABEL_HTML}
    for t in rows:
        # our own labels were seeded without a size, so each printed on a whole A4 page
        if t.page_size == "label" and not t.page_w_mm and not t.page_h_mm and (t.body_html or "") in ours:
            t.page_w_mm, t.page_h_mm = LABEL_MM
            added = True
        old_new = upgrades.get(((t.name or "").lower(), t.doc_type))
        if old_new and (t.body_html or "") in old_new[0]:
            t.body_html = old_new[1]
            added = True
    if "estimate" not in existing:
        db.add(DocumentTemplate(org_id=org_id, name="Estimate", doc_type="estimate",
                                body_html=DEFAULT_ESTIMATE_HTML, is_default=True, page_size="a4"))
        added = True
    if "credit note" not in existing:     # opb
        db.add(DocumentTemplate(org_id=org_id, name="Credit note", doc_type="credit_note",
                                body_html=DEFAULT_CREDIT_NOTE_HTML, page_size="a4"))
        added = True
    # H-31: label templates ship with a real physical size (mm) so each tag prints at label size
    # on a label/thermal printer instead of falling back to one label per A4 page. No page margin:
    # the templates have their own padding, and a margin pushes the barcode onto a second label.
    if "price tag" not in existing:
        db.add(DocumentTemplate(org_id=org_id, name="Price tag", doc_type="label",
                                body_html=DEFAULT_PRICETAG_HTML, page_size="label",
                                page_w_mm=LABEL_MM[0], page_h_mm=LABEL_MM[1]))
        added = True
    for name, body in (("Bin label", DEFAULT_BIN_LABEL_HTML), ("Serial label", DEFAULT_SERIAL_LABEL_HTML)):
        if name.lower() not in existing:      # ii144c
            db.add(DocumentTemplate(org_id=org_id, name=name, doc_type="label", body_html=body, page_size="label",
                                    page_w_mm=LABEL_MM[0], page_h_mm=LABEL_MM[1]))
            added = True
    if "sales receipt" not in existing:   # the POS receipt; prints by itself only once switched on
        db.add(DocumentTemplate(org_id=org_id, name="Sales receipt", doc_type="receipt",
                                body_html=DEFAULT_SALE_RECEIPT_HTML, page_size="receipt80"))
        added = True
    if added:
        await db.commit()


@router.get("/templates")
async def list_templates(
    order_id: Optional[str] = None,   # build 144o: filter to docs printable for this order's status
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _ensure_defaults(db, current.org_id)
    rows = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == current.org_id, DocumentTemplate.active == True))).scalars().all()  # noqa: E712
    items = [_ser_tpl(t) for t in rows]
    from backend.services import bin_picks
    bins_on = await bin_picks.enabled(db, current.org_id)
    if not bins_on:      # the shop's bin labels stay saved, just not listed
        items = [i for i in items if not (i["doc_type"] == "label" and "{Bin " in (i["body_html"] or ""))]
    if order_id:
        order = (await db.execute(select(Order).where(
            Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
        status = order.status if order else None
        # label/price-tag docs are inventory artifacts — never offered for order printing;
        # remaining docs are gated by their allowed print statuses (empty = any status).
        items = [i for i in items if i["doc_type"] not in LABEL_DOC_TYPES
                 and i["doc_type"] not in ("component", "credit_note")   # 144id blocks; opb credit notes print from finance
                 and (not i["print_statuses"] or (status in i["print_statuses"]))]
    hidden = set() if bins_on else {"{Product Bin Location}"}
    from backend.services.asset_tracking import tracks_items
    items_on = await tracks_items(db, current.org_id)
    if not items_on:
        hidden |= set(dict(VARIABLE_GROUPS)["Device"])
    groups = [{"group": g, "items": left} for g, items_ in VARIABLE_GROUPS if (left := [v for v in items_ if v not in hidden])]
    flat = [v for v in AVAILABLE_VARIABLES if v not in hidden]
    # 144ho — surface the org's own custom fields as pickable {…} variables.
    cf_names = sorted({_cf_varname(f) for f in await _custom_field_defs(db, current.org_id)
                       if not locked_codes.is_code_field(f.field_label, f.field_type)
                       and (items_on or f.entity_type != "device")})
    from backend.models import Organisation
    trade = (await db.execute(select(Organisation.industry_template).where(
        Organisation.id == current.org_id))).scalar_one_or_none() if items_on else None
    own = list(dict.fromkeys(v for f in _trade_fields(trade) if (v := "{Asset %s}" % f["label"]) not in flat))
    if own:
        next(g for g in groups if g["group"] == "Device")["items"] += own
        flat += own
    if cf_names:
        groups.append({"group": "Custom fields", "items": cf_names})
        flat += [v for v in cf_names if v not in flat]
    return {"items": items, "variables": flat, "variable_groups": groups}


class TemplateIn(BaseModel):
    name: str = Field(max_length=200)
    doc_type: str = "work_order"
    body_html: str = Field("", max_length=settings.TEMPLATE_BODY_MAX_CHARS)
    auto_print_on: Optional[str] = None      # older form: one event, or several comma-joined
    auto_print_events: Optional[list[str]] = None   # create | close | sale; [] = never by itself
    is_default: bool = False
    page_size: str = "a4"
    page_w_mm: Optional[float] = None
    page_h_mm: Optional[float] = None
    margin_mm: Optional[float] = None
    font_family: str = "Sans-Serif"
    print_statuses: list[str] = []
    barcode_field: Optional[str] = None      # opa: label {Barcode} source — barcode|sku|code|mpn
    barcode_types: dict[str, str] = {}       # opa: symbology per field — code128|ean13|upca|qr

    @field_validator("auto_print_on")
    @classmethod
    def _known_auto_print(cls, v: Optional[str]) -> Optional[str]:
        parts = [p.strip() for p in (v or "").split(",") if p.strip() and p.strip() != "none"]
        if any(p not in AUTO_PRINT_EVENTS for p in parts):
            raise ValueError("auto_print_on must be one of: none, create, close, sale")
        return ",".join(parts) or None

    def events_value(self) -> Optional[str]:
        """The auto-print value to store; the event list wins over the older single field."""
        events = (self.auto_print_events if self.auto_print_events is not None
                  else (self.auto_print_on or "").split(","))
        return _events_value(events, self.doc_type, self.body_html)

    def sets_events(self) -> bool:
        return bool({"auto_print_on", "auto_print_events"} & self.model_fields_set)

    @field_validator("page_size")
    @classmethod
    def _known_page_size(cls, v: Optional[str]) -> str:
        # 144eo: persisted page_size must be one we can render (and fit the column on Postgres).
        # Empty keeps the historic "fall back to a4" behaviour; anything unknown is a 422.
        v = (v or "").strip()
        if not v:
            return "a4"
        if v not in VALID_PAGE_SIZES:
            raise ValueError(f"page_size must be one of: {', '.join(sorted(VALID_PAGE_SIZES))}")
        return v


def _check_barcode_options(data) -> None:
    try:
        validate_barcode_options(data.barcode_field, data.barcode_types, None)
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/templates", status_code=201)
async def create_template(
    data: TemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    await _refuse_component_cycle(db, current.org_id, None, data)
    t = DocumentTemplate(org_id=current.org_id, name=data.name, doc_type=data.doc_type,
                         body_html=clean_template_html(data.body_html), auto_print_on=data.events_value(),
                         is_default=data.is_default,
                         page_size=data.page_size or "a4",
                         page_w_mm=data.page_w_mm, page_h_mm=data.page_h_mm, margin_mm=data.margin_mm,
                         font_family=data.font_family or "Sans-Serif",
                         print_statuses=json.dumps(data.print_statuses) if data.print_statuses else None)
    _check_barcode_options(data)
    t.barcode_field, t.barcode_types = data.barcode_field, (data.barcode_types or None)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return {"id": t.id}


@router.put("/templates/{tid}")
async def update_template(
    tid: str,
    data: TemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    t = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == tid, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not t:
        raise HTTPException(404, "Template not found")
    await _refuse_component_cycle(db, current.org_id, t.id, data)
    t.name = data.name
    t.doc_type = data.doc_type
    t.body_html = clean_template_html(data.body_html)
    # The template editor doesn't send the auto-print settings; saving it used to wipe them.
    if data.sets_events():
        t.auto_print_on = data.events_value()
    else:   # a changed type keeps only the events it can still print on
        keep = set(allowed_events(t.doc_type, t.body_html))
        t.auto_print_on = ",".join(e for e in auto_events(t) if e in keep) or None
    t.is_default = data.is_default
    t.page_size = data.page_size or "a4"
    t.page_w_mm = data.page_w_mm; t.page_h_mm = data.page_h_mm; t.margin_mm = data.margin_mm
    t.font_family = data.font_family or "Sans-Serif"
    if "print_statuses" in data.model_fields_set:
        t.print_statuses = json.dumps(data.print_statuses) if data.print_statuses else None
    _check_barcode_options(data)
    if "barcode_field" in data.model_fields_set:      # opa: older editors don't send these
        t.barcode_field = data.barcode_field
    if "barcode_types" in data.model_fields_set:
        t.barcode_types = data.barcode_types or None
    await db.commit()
    return {"ok": True}


class AutoPrintIn(BaseModel):
    events: list[str] = []     # create | close | sale; empty = this document never prints by itself


@router.put("/templates/{tid}/auto-print")
async def set_auto_print(
    tid: str,
    data: AutoPrintIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Switch a document's automatic printing on or off per event — the checkboxes on the new-job,
    close-job and POS screens. Shop-wide: the next job or sale prints what's ticked."""
    t = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == tid, DocumentTemplate.org_id == current.org_id,
        DocumentTemplate.active == True))).scalar_one_or_none()  # noqa: E712
    if not t:
        raise HTTPException(404, "Template not found")
    t.auto_print_on = _events_value(data.events, t.doc_type, t.body_html)
    await db.commit()
    return _ser_tpl(t)


@router.delete("/templates/{tid}")
async def delete_template(
    tid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.services.owned import get_owned_or_404
    t = await get_owned_or_404(db, DocumentTemplate, tid, current.org_id, "template")
    t.active = False
    await db.commit()
    return {"ok": True}


# ── Rendering ────────────────────────────────────────────────────────────────
def _fmt_date(dt):
    return dt.strftime("%d %B %Y") if dt else "—"


def _money(n):
    from backend.services.currency import group_amount
    return group_amount(n)   # 1,200 / 12.50, as on the app screens


_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
         "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
         "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _spell_int(n: int) -> str:
    if n < 0:
        return "minus " + _spell_int(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (("-" + _ONES[n % 10]) if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ((" " + _spell_int(n % 100)) if n % 100 else "")
    for div, word in ((1_000_000_000, "billion"), (1_000_000, "million"), (1000, "thousand")):
        if n >= div:
            return _spell_int(n // div) + " " + word + ((" " + _spell_int(n % div)) if n % div else "")
    return str(n)


def _spell_money(amount) -> str:
    amount = d2(amount)
    whole = int(amount)
    cents = int((amount - whole) * 100)
    words = _spell_int(whole).capitalize()
    if cents:
        words += f" and {cents:02d}/100"
    return words


def _line_numbers(line: OrderLine) -> dict:
    """Compute the per-line money values used by row + total variables.

    Honours tax_mode: when the stored unit_price already includes tax
    ("inclusive"), the pre-tax figures are derived by dividing out the rate,
    so {Product Price Without Taxes} and the ex-tax totals stay correct.

    A folded kit (kit_print.KitLine) is the sum of its real lines, so document totals and tax
    are identical however the kit prints.
    """
    if getattr(line, "is_kit", False):
        ns = [_line_numbers(m) for m in line.members]
        qty = float(line.qty or 0) or 1.0
        s = {k: sum(n[k] for n in ns) for k in ("disc", "base", "base_no_disc", "tax", "amount")}
        rates = {n["rate"] for n in ns}
        rate = rates.pop() if len(rates) == 1 else ((s["tax"] / s["base"]) if s["base"] else 0.0)
        return {"qty": qty, "unit_ex": s["base_no_disc"] / qty,
                "unit_inc": s["base_no_disc"] * (1 + rate) / qty, "rate": rate, **s}
    qty = float(line.qty or 0)
    unit = float(line.unit_price or 0)
    rate = float(line.tax_rate or 0) / 100.0
    inclusive = (line.tax_mode or "").lower() in ("inclusive", "incl", "included", "gross")
    unit_ex = (unit / (1 + rate)) if (inclusive and rate) else unit   # pre-tax unit price
    unit_inc = unit_ex * (1 + rate)                                   # tax-inclusive unit price
    gross_no_disc = unit_ex * qty                                    # ex-tax, before discount
    if (line.discount_type or "") in ("percent", "pct", "%"):
        disc = gross_no_disc * float(line.discount or 0) / 100.0
    else:
        disc = float(line.discount or 0)
    # taxable base, after discount; a coupon line is negative and takes its tax back off
    base = (gross_no_disc - disc) if gross_no_disc < 0 else max(gross_no_disc - disc, 0)
    tax = base * rate
    amount = float(line.total) if line.total is not None else base + tax
    return {"qty": qty, "unit_ex": unit_ex, "unit_inc": unit_inc, "rate": rate, "disc": disc,
            "base": base, "base_no_disc": gross_no_disc, "tax": tax, "amount": amount}


_NO_PRICE = "—"
_LINE_PRICE_WORDS = ("Price", "Amount", "Discount")


def _hide_line_prices(row: dict) -> dict:
    """Blank every money value in a line's row map (prices, amounts, tax, discounts)."""
    return {k: (_NO_PRICE if any(w in k for w in _LINE_PRICE_WORDS) else v) for k, v in row.items()}


async def _hides_prices(db, current) -> bool:
    return not await has_perm(db, current, "can_view_item_prices")


async def _guard_order(db, current, order) -> None:
    """Record scope for routes that take the job in the body or via an invoice."""
    from backend.services import scoping
    if order is not None and not await scoping.can_view_order(db, current, order):
        raise HTTPException(403, "You can only act on work orders within your access")


async def _guard_invoices(db, current) -> None:
    if not await has_perm(db, current, "can_view_invoices"):
        raise HTTPException(403, "You don't have permission to view invoices")


def _code_svg(value):
    """A small Code 128 of a line's code for item tables; blank when there is no code."""
    return _Html(code128_svg(str(value), height=28)) if value else ""


async def _attach_supplier_names(db, org_id, parts) -> None:
    """Puts each part's default supplier name on it, for {Product Default Supplier Name}."""
    from backend.models import Supplier
    ids = {p.default_supplier_id for p in parts if getattr(p, "default_supplier_id", None)}
    names = {s.id: s.name for s in (await db.execute(select(Supplier).where(
        Supplier.id.in_(ids), Supplier.org_id == org_id))).scalars().all()} if ids else {}
    for p in parts:
        p._supplier_name = names.get(getattr(p, "default_supplier_id", None), "")


def _name_parts(name: str) -> tuple[str, str, str]:
    """First, middle and last name ("Ravi Kumar Singh" → Ravi / Kumar / Singh)."""
    bits = (name or "").split()
    if not bits:
        return "", "", ""
    return bits[0], " ".join(bits[1:-1]), (bits[-1] if len(bits) > 1 else "")


def _billing_parts(client) -> dict:
    """Orderry's billing address pieces. A separate billing address is one text, so it fills
    Line 1 (and Line 2 from its second line); otherwise the client's own address fields do."""
    if client is None:
        return {k: "" for k in _BILLING_KEYS}
    bill = (getattr(client, "billing_address", None) or "").strip()
    if bill:
        lines = [x.strip() for x in bill.replace("\r", "").split("\n") if x.strip()]
        return {**{k: "" for k in _BILLING_KEYS}, "{Client Billing Address Line 1}": lines[0] if lines else "",
                "{Client Billing Address Line 2}": ", ".join(lines[1:])}
    g = lambda k: (getattr(client, k, None) or "")   # noqa: E731
    return {"{Client Billing Address Line 1}": g("addr_street") or g("address"),
            "{Client Billing Address Line 2}": "",
            "{Client Billing Address City}": g("addr_city"), "{Client Billing Address State}": g("addr_region"),
            "{Client Billing Address Postal Code}": g("addr_postcode"),
            "{Client Billing Address Country}": _country_label(g("addr_country")),
            "{Client Billing Address Comment}": ""}


def _country_label(code: str) -> str:
    """A stored ISO country code as its name where Teckli knows it ("IN" → India), else the code."""
    from backend.services.shop_setup import COUNTRIES
    return (COUNTRIES.get((code or "").upper()) or {}).get("label") or (code or "")


_BILLING_KEYS = ("{Client Billing Address Line 1}", "{Client Billing Address Line 2}", "{Client Billing Address City}",
                 "{Client Billing Address State}", "{Client Billing Address Postal Code}",
                 "{Client Billing Address Country}", "{Client Billing Address Comment}")


def _trade_fields(template_key) -> list[dict]:
    """The item fields a trade brings of its own (fabric, ring size…), each printable as {Asset <label>}."""
    from backend.services import industry
    form = industry.item_form(template_key)
    return form["fields"] if form else []


def _asset_extra(dev, key_names) -> str:
    cd = (getattr(dev, "custom_data", None) or {}) if dev else {}
    if not isinstance(cd, dict):
        return ""
    for k in key_names:
        v = cd.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


def _row_vars(i: int, line: OrderLine, part, tech, serials: str = "", bins: str = "", money=None) -> dict:
    _money = money or globals()["_money"]      # the document's own currency formatter, when given
    n = _line_numbers(line)
    return {
        "{Row Number}": i,
        "{Product Name}": line.description or (part.name if part else "") or "—",
        "{Product Qty}": f"{n['qty']:g}",
        "{Product UoM}": (getattr(part, "uom", None) if part else "") or "",
        "{Product Code}": (getattr(part, "code", None) if part else "") or "",
        "{Product SKU}": (getattr(part, "sku", None) if part else "") or "",
        "{Product MPN}": (getattr(part, "mpn", None) if part else "") or "",
        "{Product Barcode}": (getattr(part, "barcode", None) if part else "") or "",
        # Orderry's scannable codes: a Code 128 of the part's code, SKU or MPN, blank when it has none
        "{Product Code Barcode}": _code_svg(getattr(part, "code", None) if part else None),
        "{Product SKU Barcode}": _code_svg(getattr(part, "sku", None) if part else None),
        "{Product MPN Barcode}": _code_svg(getattr(part, "mpn", None) if part else None),
        "{Product Serial Number}": serials,          # ii144c: the units this job used
        "{Product Description}": (getattr(part, "category", None) if part else "") or (line.description or ""),
        "{Product Comment}": "",
        "{Product Color}": "",
        "{Product Bin Location}": bins,              # ii144c: the bin(s) it was taken from
        "{Product Warehouse}": "",
        # QA 22 Dec 2026: the part's default supplier (was its brand); see _attach_supplier_names
        "{Product Default Supplier Name}": (getattr(part, "_supplier_name", None) if part else "") or "",
        "{Product Client Warranty}": (f"{part.warranty_days} days" if part and getattr(part, "warranty_days", None) else ""),
        "{Product Expiration Date}": "",
        "{Product Length}": "", "{Product Width}": "", "{Product Height}": "",
        "{Product DimensionsUnit}": "",
        "{Product GrossWeight}": (str(getattr(part, "weight", "")) if part and getattr(part, "weight", None) else ""),
        "{Product WeightUnit}": "",
        "{Product Price}": _money(n["unit_inc"]),
        "{Product Price Without Discount}": _money(n["unit_inc"]),
        "{Product Price Without Taxes}": _money(n["unit_ex"]),
        "{Product Price Without Discount And Without Taxes}": _money(n["unit_ex"]),
        "{Product Amount}": _money(n["amount"]),
        "{Product Amount Without Discount}": _money(n["base_no_disc"] + n["base_no_disc"] * n["rate"]),
        "{Product Amount Without Taxes}": _money(n["base"]),
        "{Product Amount Without Discount And Without Taxes}": _money(n["base_no_disc"]),
        "{Product Tax Amount}": _money(n["tax"]),
        "{Product Discount Pct}": (f"{float(line.discount or 0):g}%"
                                   if (line.discount_type or "") in ("percent", "pct", "%") else ""),
        "{Product Discount Sum}": _money(n["disc"]),
        "{Technician Name}": (tech.name if tech else "") or "",
        "{Technician Phone}": (getattr(tech, "phone", None) if tech else "") or "",
        "{Technician Job Title}": (getattr(tech, "position", None) if tech else "") or "",
    }


_NUM_COLS = {"qty", "quantity", "price", "unit price", "tax", "tax %", "tax rate", "taxable", "amount",
             "total", "discount", "subtotal", "sum"}


def _table_block(headers, rows, title=None):
    """Rows are lists of cells; several items per job adds two kinds of dict row:
    {"group": name} (an item heading) and {"subtotal": name, "amount": "1.00"}."""
    n = len(headers)
    # QA 22 Dec 2026: figures sit on the right so they line up digit for digit (and never wrap
    # mid-amount); words stay on the left. "#" is as narrow as its numbers.
    num = [(h or "").strip().lower() in _NUM_COLS for h in headers]

    def _al(i):
        if num[i]:
            return "text-align:right;white-space:nowrap;"
        return "width:1%;white-space:nowrap;" if (headers[i] or "").strip() == "#" else "text-align:left;"
    head = "".join(f"<th style='{_al(i)}padding:6px;border-bottom:1px solid #ccc'>{_esc(h)}</th>"
                   for i, h in enumerate(headers))

    def _tr(r):
        if isinstance(r, dict) and "group" in r:
            return (f"<tr><td colspan='{n}' style='padding:10px 6px 4px;font-weight:700;"
                    f"border-bottom:1px solid #ccc'>{_esc(r['group'])}</td></tr>")
        if isinstance(r, dict) and "subtotal" in r:
            return (f"<tr><td colspan='{n - 1}' style='padding:4px 6px 8px;text-align:right;color:#555'>"
                    f"{_esc(r['subtotal'])} subtotal</td><td style='padding:4px 6px 8px;font-weight:700;text-align:right;white-space:nowrap'>"
                    f"{_esc(r['amount'])}</td></tr>")
        return "<tr>" + "".join(f"<td style='{_al(i) if i < n else ''}padding:6px;border-bottom:1px solid #eee;"
                                f"vertical-align:top'>{_esc(c)}</td>" for i, c in enumerate(r)) + "</tr>"
    body = "".join(_tr(r) for r in rows) or f"<tr><td colspan='{n}' style='padding:6px;color:#999'>No items</td></tr>"
    cap = f"<caption style='text-align:left;font-weight:bold;padding:4px 0'>{_esc(title)}</caption>" if title else ""
    return _Html(f"<table style='width:100%;border-collapse:collapse'>{cap}"
                 f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")


def _track_url(order: Order, suffix: str = "") -> str:
    """Client-facing tracking link for an order (Orderry's {Tracking URL})."""
    token = getattr(order, "public_token", None)
    if not token:
        return "—"
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    return f"{base}/track/{token}{suffix}"


async def _status_name(db, org_id, order: Order) -> str:
    """The shop's name for the order's status ("Waiting parts"), never the internal key."""
    from backend.models import OrderStatus
    rt = "estimate" if order.is_estimate else "work_order"
    name = (await db.execute(select(OrderStatus.name).where(
        OrderStatus.org_id == org_id, OrderStatus.key == order.status,
        OrderStatus.record_type == rt))).scalars().first()
    return name or (order.status or "").replace("_", " ").capitalize()


async def _order_units_and_bins(db, org_id: str, order_id: str, part_ids: list) -> tuple[dict, dict]:
    """ii144c — per product on the job: its serial numbers ("A, B") and the bins its stock was taken
    from (net of anything given back), for {Product Serial Number} / {Product Bin Location}."""
    if not part_ids:
        return {}, {}
    from backend.models import SerializedItem, StockMovement, StorageBin
    serials: dict = {}
    for pid, sn in (await db.execute(select(SerializedItem.part_id, SerializedItem.serial_number).where(
            SerializedItem.org_id == org_id, SerializedItem.order_id == order_id,
            SerializedItem.part_id.in_(part_ids)).order_by(SerializedItem.serial_number))).all():
        serials.setdefault(pid, []).append(sn)
    net: dict = {}
    for pid, bin_name, qty in (await db.execute(
            select(StockMovement.part_id, StorageBin.name, StockMovement.qty)
            .join(StorageBin, StorageBin.id == StockMovement.bin_id).where(
                StockMovement.ref_type == "order", StockMovement.ref_id == order_id,
                StockMovement.movement_type.in_(("use", "return")), StockMovement.part_id.in_(part_ids),
                StorageBin.org_id == org_id).order_by(StockMovement.created_at))).all():
        d = net.setdefault(pid, {})
        d[bin_name] = d.get(bin_name, 0) - (qty or 0)
    from backend.services import bin_picks
    if not await bin_picks.enabled(db, org_id):
        net = {}
    bins = {pid: ", ".join(b for b, q in d.items() if q > 1e-9) for pid, d in net.items()}
    return {pid: ", ".join(v) for pid, v in serials.items()}, bins


async def _resolve(db, org_id, order: Order, current=None, *, itemised: bool = False, hide_prices: bool = False):
    """Return (doc_map, rows) — document-level variables and per-line row maps.

    Lines come from kit_print.customer_lines: a kit set to print as one line is one row here
    (itemised=True prints every line, for the customer's itemised copy).
    hide_prices blanks LINE prices (staff without "View prices"), as the order API does;
    document totals stay, matching what the order screen shows them."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    client = order.client
    dev = order.device
    tech = order.assigned_to

    # H-29: printed dates follow the shop's clock, as the sales receipt and the stock-document PDFs
    # already do. Instants (created/closed/now, stored naive-UTC) are moved to the shop's zone; a
    # date-only value stored at midnight (a manual due / valid-until) is a calendar day and is left
    # as entered so it never slips a day across zones. These local formatters shadow the UTC
    # module-level ones for everything this document renders.
    from backend.services.dates import shop_tzname as _shop_tz, utc_to_wall as _to_wall
    _doc_tz = await _shop_tz(db, org_id, getattr(order, "location_id", None))

    def _wall(dt):
        if not dt:
            return dt
        return dt if dt.time() == dt.min.time() else _to_wall(dt, _doc_tz)

    def _fmt_date(dt):   # noqa: F811 — tz-aware shadow of the module-level formatter
        return _wall(dt).strftime("%d %B %Y") if dt else "—"
    lines = list(order.lines or [])
    # Several items per job: print item by item (job's item order), whole-job lines last.
    from backend.services import multi_asset as _ma
    _inames = await _ma.item_names(db, org_id, [getattr(l, "order_item_id", None) for l in lines])
    if _inames:
        lines = _ma.sort_by_item(lines, _inames, key=lambda l: getattr(l, "order_item_id", None))
    from backend.services import kit_print as _kp
    real_lines = lines
    lines = _kp.customer_lines(real_lines, itemised=itemised)

    def _is_part(l):
        return (l.line_type or "") == "part" or (getattr(l, "is_kit", False) and l.is_parts_only)

    # Multi-currency: resolve the document's display currency (order snapshot → client → base).
    # Shadow `_money` locally so every amount in this document renders in the display currency.
    from backend.services import currency as _cur
    _ci = await _cur.resolve_for_client(db, org_id, order.client_id, order.currency_code)
    _fx = order.fx_rate or _ci["rate"] or 1.0          # display units per 1 base unit
    _disp_sym = _ci["symbol"]
    _disp_code = _ci["code"]
    _base_code = (org.currency_code if org else "") or ""
    _is_foreign = bool(_disp_code and _base_code and _disp_code != _base_code and _fx)

    def _money(n):                                       # noqa: F811 — intentional doc-currency shadow
        # The shop's money format with its currency ("₹1,234.50"), as everywhere else in the app.
        return _cur.format_money(float(n or 0) * _fx, _disp_sym, _disp_code)

    # resolve referenced catalog parts (for product-row attributes) & line techs
    # Tekly line types: "part" (product), "labour"/"fee" (service).
    part_ids = [l.ref_id for l in lines if l.ref_id and (l.line_type or "") == "part"]
    parts = {}
    if part_ids:
        for p in (await db.execute(select(Part).where(Part.id.in_(part_ids)))).scalars().all():
            parts[p.id] = p
        await _attach_supplier_names(db, org_id, parts.values())
    # 144ax G7 — resolve primary AND co-technician names so split lines print both.
    tech_ids = set(l.technician_id for l in lines if l.technician_id)
    for l in lines:
        for c in (getattr(l, "co_technicians", None) or []):
            if isinstance(c, dict) and c.get("employee_id"):
                tech_ids.add(c["employee_id"])
    line_techs = {}
    if tech_ids:
        for e in (await db.execute(select(Employee).where(Employee.id.in_(list(tech_ids))))).scalars().all():
            line_techs[e.id] = e

    # ii144c: the serial units on this job and the bins its stock came from, per product
    line_serials, line_bins = await _order_units_and_bins(db, org_id, order.id, part_ids)

    # per-line row maps + running totals
    rows, prod_rows, serv_rows = [], [], []
    subtotal = tax_total = total = total_qty = total_disc = base_no_disc_total = 0.0
    for i, l in enumerate(lines, start=1):
        p = parts.get(l.ref_id)
        lt = line_techs.get(l.technician_id) or tech
        # 144ax G7 — a split line prints all its technicians, e.g. "James D. + Rosa M.".
        _co = getattr(l, "co_technicians", None) or []
        if len(_co) > 1:
            import types as _types
            names = [line_techs[c["employee_id"]].name for c in _co
                     if isinstance(c, dict) and c.get("employee_id") in line_techs]
            if names:
                lt = _types.SimpleNamespace(name=" + ".join(names),
                                            phone=getattr(lt, "phone", ""), position=getattr(lt, "position", ""))
        row = _row_vars(i, l, p, lt, line_serials.get(l.ref_id, ""), line_bins.get(l.ref_id, ""), money=_money)
        rows.append(_hide_line_prices(row) if hide_prices else row)
        n = _line_numbers(l)
        subtotal += n["base"]; tax_total += n["tax"]; total += n["amount"]
        total_qty += n["qty"]; total_disc += n["disc"]; base_no_disc_total += n["base_no_disc"]
        entry = [i, l.description or "", f"{n['qty']:g}", _money(n["unit_ex"]), _money(n["tax"]), _money(n["amount"])]
        if hide_prices:
            entry[3:] = [_NO_PRICE] * 3
        (prod_rows if _is_part(l) else serv_rows).append(entry)

    hdr = ["#", "Description", "Qty", "Unit Price", "Tax", "Amount"]
    products_table = _table_block(hdr, prod_rows)
    services_table = _table_block(hdr, serv_rows)
    all_items_table = _table_block(hdr, prod_rows + serv_rows)
    if _inames:
        _grouped, _rowno = [], {id(l): n for n, l in enumerate(lines, start=1)}
        for g in _ma.group_rows([{"item": (_inames.get(getattr(l, "order_item_id", None)) or (None,))[0],
                                  "total": _line_numbers(l)["amount"], "_l": l} for l in lines]):
            if g["row"] == "group":
                _grouped.append({"group": g["item"]})
            elif g["row"] == "subtotal":
                _grouped.append({"subtotal": g["item"], "amount": _NO_PRICE if hide_prices else _money(g["total"])})
            else:
                l, n = g["_l"], _line_numbers(g["_l"])
                _grouped.append([_rowno[id(l)], l.description or "", f"{n['qty']:g}"]
                                + ([_NO_PRICE] * 3 if hide_prices else
                                   [_money(n["unit_ex"]), _money(n["tax"]), _money(n["amount"])]))
        all_items_table = _table_block(hdr, _grouped)

    # Tax split by rate, from the real lines (a folded kit never merges rates).
    _tax_rows = _kp.tax_by_rate(real_lines, _line_numbers)
    tax_summary = _table_block(["Tax rate", "Taxable", "Tax"],
                               [[f"{r['rate']:g}%", _money(r["base"]), _money(r["tax"])] for r in _tax_rows]) \
        if _tax_rows else ""

    # dominant tax (name/rate) for the document-level total line
    tax_name = tax_rate = ""
    for l in real_lines:
        if l.tax_rate:
            tax_rate = f"{float(l.tax_rate):g}%"
            tax_name = "Tax"
            break

    # warranty / paid / balance
    warranty = _fmt_date(order.warranty_until) if order.warranty_until else "No warranty"
    # H-61: the printed Paid / Balance match what the app shows for the job — deposits and other
    # payments taken on the job, refunds and issued credit notes, and multi-job invoices — not just
    # a sum of this order's own invoice payments (which ignored a job deposit → "Paid 0").
    from backend.services.order_money import balance_due as _order_balance, net_paid as _order_net_paid
    paid = await _order_net_paid(db, order.id)
    balance = await _order_balance(db, order)

    # real, scannable vector codes from the order's barcode value
    code = order.barcode or order.order_number
    barcode_svg = _Html(code128_svg(code))
    qr_code_svg = _Html(qr_svg(code))

    # Payer: client's designated payer, else the client.
    payer = client
    if client and getattr(client, "payer_id", None):
        payer = (await db.execute(select(Client).where(Client.id == client.payer_id))).scalar_one_or_none() or client

    # Manager: the client's account manager if set.
    manager = None
    if client and getattr(client, "manager_id", None):
        manager = (await db.execute(select(Employee).where(Employee.id == client.manager_id))).scalar_one_or_none()

    # Legal entity: order location's entity, else org default.
    legal = None
    if order.location_id:
        loc = (await db.execute(select(Location).where(Location.id == order.location_id))).scalar_one_or_none()
        if loc and getattr(loc, "legal_entity_id", None):
            legal = (await db.execute(select(LegalEntity).where(LegalEntity.id == loc.legal_entity_id))).scalar_one_or_none()
    if legal is None:
        legal = (await db.execute(select(LegalEntity).where(
            LegalEntity.org_id == org_id, LegalEntity.is_default == True))).scalars().first()  # noqa: E712

    def g(obj, attr):
        return (getattr(obj, attr, None) if obj else "") or "—"

    # ── 144hk: branding, interactive CTAs, work summary ──────────────────────
    _logo = (getattr(org, "logo_data", None) if org else None) or ""
    logo_html = _Html(f'<img src="{_esc(_logo)}" alt="{_esc(org.name if org else "")}" '
                      f'style="max-height:64px;max-width:min(220px,100%);object-fit:contain;" />') if _logo else ""
    accent = (getattr(org, "brand_primary_color", None) if org else None) or "#2563eb"
    track = _track_url(order)
    track_qr = _Html(qr_svg(track))

    def _cta(title: str, sub: str) -> str:
        return _Html(f'<table style="border-collapse:collapse;margin:8px 0;"><tr>'
                f'<td style="border:1.5px solid {_esc(accent)};border-radius:8px;padding:10px 14px;">'
                f'<div style="font-weight:700;color:{_esc(accent)};font-size:13px;">{title}</div>'
                f'<div style="font-size:11px;color:#444;margin-top:2px;">{sub}</div>'
                f'<div style="font-size:11px;margin-top:2px;">{_esc(track)}</div></td>'
                f'<td style="width:76px;padding-left:10px;vertical-align:middle;">'
                f'<div style="width:72px;height:72px;">{track_qr}</div></td></tr></table>')

    # Deterministic plain-English work summary from the order's own fields (no LLM,
    # so nothing is invented) — the prose techs hate writing, assembled for them.
    _svcs = [l.description for l in lines if not _is_part(l) and l.description]
    _prts = [l.description for l in lines if _is_part(l) and l.description]
    _ws = []
    if order.complaint:
        _ws.append(f"Reported: {order.complaint}.")
    if _svcs:
        _ws.append("Work performed: " + ", ".join(_svcs) + ".")
    if _prts:
        _ws.append("Parts used: " + ", ".join(_prts) + ".")
    if order.diagnosis:
        _ws.append(f"Outcome: {order.diagnosis}.")
    work_summary = " ".join(_ws) or "—"

    # order location (name + address) for {Location} variables
    _loc = None
    if order.location_id:
        _loc = (await db.execute(select(Location).where(Location.id == order.location_id))).scalar_one_or_none()
    _cname = (client.name if client else "") or ""
    _first, _middle, _last = _name_parts(_cname)
    _pname = (payer.name if payer else "") or ""
    _pfirst, _, _plast = _pname.partition(" ")

    # order type name (Orderry {Order Type})
    _otype = ""
    if getattr(order, "type_id", None):
        _wt = (await db.execute(select(WorkOrderType).where(
            WorkOrderType.id == order.type_id))).scalar_one_or_none()
        _otype = (_wt.name if _wt else "") or ""

    def _fmt_dt(d):   # H-29: datetimes on the shop's clock too
        return _wall(d).strftime("%Y-%m-%d %H:%M") if d else "—"

    # H-36: an OPTIONAL {Customer Signature} variable that prints the customer's captured
    # e-signature (from the online approve/decline flow) with the signer's name and date. It is
    # off by default and appears only where a shop deliberately adds the variable to a template:
    # Orderry's documented e-signature is on the public page / event feed, not a printed-template
    # variable, so this is a Tekly opt-in feature, not verified parity. {Sign Here} stays the blank
    # hand-signing line it always was.
    from backend.models import DocumentSignature as _DocSig
    from backend.services import images as _images
    _sig = (await db.execute(select(_DocSig).where(_DocSig.org_id == org_id, _DocSig.order_id == order.id)
            .order_by(_DocSig.signed_at.desc()))).scalars().first()
    _sig_png = (_sig.signature_png if _sig and _sig.signature_png
                and _images.signature_is_safe(_sig.signature_png) else None)
    _sig_name = (_sig.signer_name if _sig else "") or ""
    if _sig_png:
        _sig_when = _fmt_date(_sig.signed_at)
        captured_sig = _Html(
            '<div style="margin-top:24px;">'
            f'<img src="{_esc(_sig_png)}" alt="Customer signature" '
            'style="max-height:72px;max-width:260px;object-fit:contain;display:block;" />'
            '<div style="border-bottom:1px solid #333;width:260px;margin-top:2px;"></div>'
            f'<div style="font-size:11px;color:#555;margin-top:3px;">'
            f'{_esc(_sig_name) or "Signed"} · {_esc(_sig_when)}</div></div>')
    else:
        captured_sig = ""
    # {Sign Here}: the blank hand-signing line, unchanged (never auto-filled with the e-signature —
    # that is the opt-in {Customer Signature} variable above).
    sign_here = _Html(
                 '<div style="margin-top:24px;">'
                 '<div style="border-bottom:1px solid #333;width:260px;height:28px;"></div>'
                 '<div style="font-size:11px;color:#555;margin-top:3px;">Signature / Date</div></div>')
    verify_badge = _Html(f'<table style="border-collapse:collapse;"><tr>'
                    f'<td style="width:64px;"><div style="width:60px;height:60px;">{track_qr}</div></td>'
                    f'<td style="font-size:10px;color:#555;padding-left:6px;vertical-align:middle;">'
                    f'Scan to verify this<br/>document is genuine</td></tr></table>')

    doc = {
        # Company
        "{Company Name}": org.name if org else "Teckli",
        "{Company Address}": g(org, "company_address"),
        "{Company Phone}": g(org, "company_phone"),
        "{Company Email}": g(org, "company_email"),
        "{Company Website}": g(org, "website"),
        "{Company Logo}": logo_html,
        "{Brand Color}": accent,
        # Legal entity
        "{Legal Entity Name}": (legal.name if legal else (org.name if org else "")) or "—",
        "{Legal Entity Tax ID}": (getattr(legal, "tax_id", None) if legal
                                  else (getattr(org, "company_details", None) if org else "")) or "—",
        "{Legal Entity Address}": (getattr(legal, "address", None) if legal
                                   else (getattr(org, "company_address", None) if org else "")) or "—",
        "{Legal Entity Details}": (getattr(legal, "details", None) if legal
                                   else (getattr(org, "company_details", None) if org else "")) or "—",
        "{Legal Entity Registration No}": g(legal, "registration_no"),
        "{Legal Entity VAT}": g(legal, "vat_no"),
        "{Legal Entity Bank Name}": g(legal, "bank_name"),
        "{Legal Entity Bank Account}": g(legal, "bank_account"),
        "{Legal Entity Phone}": g(legal, "phone"),
        "{Legal Entity Email}": g(legal, "email"),
        "{Legal Entity Director}": g(legal, "director"),
        # Interactive (144hk)
        "{Approve Button}": _cta("Approve online", "Review &amp; approve this estimate"),
        "{Pay Now Button}": _cta("Pay online", f"Balance due {_money(balance)}"),
        "{Sign Here}": sign_here,
        "{Customer Signature}": captured_sig,     # H-36: the captured e-signature, or blank
        "{Signer Name}": _sig_name or "—",
        "{Verify Badge}": verify_badge,
        "{Work Summary}": work_summary,
        # Client
        "{Client Name}": g(client, "name"),
        "{Client First Name}": _first or "—",
        "{Client Last Name}": _last or "—",
        "{Client Middle Name}": _middle,
        **_billing_parts(client),
        "{Client Phone}": g(client, "phone"),
        "{Client Email}": g(client, "email"),
        "{Client Address}": g(client, "address"),
        "{Client Billing Address}": (getattr(client, "billing_address", None) if client else None)
                                    or g(client, "address"),
        "{Client Tax ID}": g(client, "tax_id"),
        "{Client Registration No}": g(client, "reg_no"),
        # Payer
        "{Payer Name}": g(payer, "name"),
        "{Payer Phone}": g(payer, "phone"),
        "{Payer Email}": g(payer, "email"),
        "{Payer Address}": g(payer, "address"),
        # Ticket
        "{Order Number}": order.order_number,
        "{Order Status}": await _status_name(db, org_id, order),
        "{Order Created Date}": _fmt_date(order.created_at),
        "{Order Done Date}": _fmt_date(order.closed_at),
        "{Order Due Date}": _fmt_date(order.due_at),
        # the estimate's own expiry (Settings → estimates validity), else the job's due date
        "{Estimate Valid Until}": _fmt_date(getattr(order, "estimate_valid_until", None) or order.due_at),
        "{Order Complaint}": order.complaint or "—",
        "{Order Conclusion}": order.diagnosis or "—",
        "{Order Manager Notes}": order.internal_notes or "—",
        "{Order Technician Notes}": order.diagnosis or "—",
        "{Order Scheduled Date}": _fmt_date(order.scheduled_to or order.scheduled_for) if (order.scheduled_to or order.scheduled_for) else "—",
        "{Order Urgent}": "Urgent" if (order.priority or 0) >= 1 else "",
        "{Ad Campaign}": g(client, "source"),
        "{Location}": g(_loc, "name"),
        "{Location Address}": g(_loc, "address"),
        # Device / asset
        "{Asset Owner}": g(client, "name"),
        "{Asset Warehouse}": "—",
        "{Asset Type}": g(dev, "asset_type"),
        "{Asset Brand}": g(dev, "brand"),
        "{Asset Model}": g(dev, "model"),
        "{Asset Modification}": g(dev, "condition"),
        "{Asset Color}": g(dev, "color"),
        "{Asset Year}": _asset_extra(dev, ("year", "model_year")) or "—",
        "{Vehicle Number Plate}": _asset_extra(dev, ("plate", "number_plate", "plate_registration", "registration")),
        "{Asset Cost}": _money(getattr(dev, "purchase_price", 0) if dev else 0),
        "{Asset Serial Number}": g(dev, "serial"),
        "{Asset Description}": g(dev, "asset_type"),
        "{Asset Address}": g(client, "address"),
        "{Asset State}": g(dev, "asset_status"),
        "{Asset IMEI}": g(dev, "imei"),
        "{Asset VIN}": g(dev, "vin"),
        # Tables — blocks
        "{Products Table}": products_table,
        "{Products Table By Technicians}": products_table,
        "{Services Table}": services_table,
        "{Services Table By Technicians}": services_table,
        "{All Items Table}": all_items_table,
        "{All Items By Technicians}": all_items_table,
        # Totals
        "{Subtotal}": _money(subtotal),
        "{Tax Name}": tax_name,
        "{Tax Rate}": tax_rate,
        "{Tax Summary}": tax_summary,
        "{Tax Value}": _money(tax_total),
        "{Tax Value Spelled Out}": _spell_money(tax_total * _fx),
        "{Total Amount}": _money(total),
        "{Total Amount Without Discount}": _money(base_no_disc_total + tax_total),
        "{Total Amount Without Discount And Without Taxes}": _money(base_no_disc_total),
        "{Total Discount}": _money(total_disc),
        "{Total Discount Sum}": _money(total_disc),
        "{Total Discount Without Taxes}": _money(total_disc),
        "{Total Qty}": f"{total_qty:g}",
        # Employees
        "{Current User}": (current.name if current else "") or (tech.name if tech else "—"),
        "{Order Assignee Name}": g(tech, "name"),
        "{Order Assignee Phone}": g(tech, "phone"),
        "{Order Assignee Position}": g(tech, "position"),
        "{Order Closed By}": (tech.name if (tech and order.closed_at) else "—"),
        "{Order Created By}": g(tech, "name"),
        "{Order Manager Name}": g(manager or tech, "name"),
        "{Order Manager Phone}": g(manager or tech, "phone"),
        "{Technician Name}": g(tech, "name"),
        "{Technician Phone}": g(tech, "phone"),
        "{Technician Job Title}": g(tech, "position"),
        # Finance
        "{Order Total}": _money(order.total),
        "{Order Paid}": _money(paid),
        "{Paid}": _money(paid),
        "{Order Balance Due}": _money(balance),
        "{Order Prepayment}": _money(getattr(order, "prepayment_total", 0)),
        "{Order Warranty Expiration Date}": warranty,
        "{Total Amount Spelled Out}": _spell_money((order.total or 0) * _fx),
        "{Order Paid Spelled Out}": _spell_money(paid * _fx),
        "{Balance Due Spelled Out}": _spell_money(balance * _fx),
        "{Order Payment URL}": track,
        "{Currency}": _disp_sym,
        "{Currency Code}": _disp_code,
        "{FX Rate}": (f"1 {_disp_code} = {(1.0 / _fx):,.4f} {_base_code}" if _is_foreign else ""),
        "{FX Note}": (f"Amounts shown in {_disp_code}. {_fmt_date(order.created_at)} rate: 1 {_disp_code} = {(1.0 / _fx):,.4f} {_base_code}." if _is_foreign else ""),
        # Date
        "{Today Date}": _fmt_date(now_utc()),
        "{Current Date}": _fmt_date(now_utc()),
        # Links — client-facing URLs (Orderry parity). Base is the org's public URL;
        # falls back to a relative path when PUBLIC_BASE_URL isn't configured.
        "{Tracking URL}": _track_url(order),
        "{Client Feedback URL}": _track_url(order, suffix="#feedback"),
        "{Public Order URL}": _track_url(order),
        # Other
        "{Barcode}": barcode_svg,
        "{QR Code}": qr_code_svg,
        "{Product Title}": (lines[0].description if lines else "") or (org.name if org else ""),
        "{Product Article}": (parts.get(lines[0].ref_id).sku if lines and parts.get(lines[0].ref_id) else "") or "",
        "{Price}": _money(lines[0].unit_price if lines else 0),
    }

    # ── 144ho: Orderry-exact variable names ──────────────────────────────────
    # Existing Tekly names are kept; these resolve to the SAME values so a
    # template authored against Orderry's catalog prints without leftover tokens.
    _feedback = _track_url(order, suffix="#feedback")
    _disc_pct = (f"{(total_disc / base_no_disc_total * 100):g}%" if base_no_disc_total else "")
    doc.update({
        # Company
        "{Company Details}": g(org, "company_details"),
        "{Company Note}": g(org, "company_note"),
        # Legal entity — exact names; real data where we store it, blank ("—") for parity otherwise
        "{Legal Entity Registration Number}": doc["{Legal Entity Registration No}"],
        "{Legal Entity TIN}": doc["{Legal Entity Tax ID}"],
        "{Legal Entity Phone Number}": doc["{Legal Entity Phone}"],
        "{Legal Entity IBAN}": doc["{Legal Entity Bank Account}"],
        "{Legal Entity Additional Info}": doc["{Legal Entity Details}"],
        "{Legal Entity Country}": "—", "{Legal Entity State}": "—", "{Legal Entity City}": "—",
        "{Legal Entity Address Line 1}": doc["{Legal Entity Address}"],
        "{Legal Entity Address Line 2}": "—", "{Legal Entity Postal Code}": "—",
        "{Legal Entity Bank Address}": "—", "{Legal Entity SWIFT}": "—",
        "{Legal Entity Additional Payment Info}": "—",
        # Client — exact names
        "{Client Tax Identification Number}": doc["{Client Tax ID}"],
        "{Client Business Registration Number}": doc["{Client Registration No}"],
        "{Client Phone Type}": "—", "{Client Birthday}": "—", "{Client Age}": "—",
        # Payer — full group (payer is a Client, so structured fields resolve)
        "{Payer First Name}": _pfirst or "—", "{Payer Last Name}": _plast or "—",
        "{Payer Tax Identification Number}": g(payer, "tax_id"),
        "{Payer Business Registration Number}": g(payer, "reg_no"),
        "{Payer Billing Address}": (getattr(payer, "billing_address", None) if payer else None)
                                   or g(payer, "address"),
        "{Payer Phone Type}": "—", "{Payer Birthday}": "—", "{Payer Age}": "—",
        # Ticket / Job — exact names
        "{Order Malfunction}": doc["{Order Complaint}"],
        "{Order Comment}": doc["{Order Manager Notes}"],
        "{Order Address}": doc["{Client Address}"],
        "{Order Duration}": (f"{order.duration_min} min" if getattr(order, "duration_min", None) else "—"),
        "{Order Resource}": "—",
        "{Order Scheduled For}": (_fmt_dt(order.scheduled_for) if order.scheduled_for else "—"),
        "{Order Scheduled To}": (_fmt_dt(order.scheduled_to) if order.scheduled_to else "—"),
        "{Urgent}": doc["{Order Urgent}"],
        "{Order Type}": _otype or "—",
        # Finance — exact names
        "{Estimated Price}": doc["{Order Total}"],
        "{Estimated Price Spelled Out}": doc["{Total Amount Spelled Out}"],
        "{Paid Spelled Out}": doc["{Order Paid Spelled Out}"],
        "{Order sum}": doc["{Order Total}"],
        "{Balance Due}": doc["{Order Balance Due}"],
        "{Total Paid Amount}": _money(paid),
        "{Total Paid Tax Amount}": "—",
        "{Total Paid Amount Without Taxes}": "—",
        "{Total Amount Without Taxes}": _money(subtotal),
        "{Total Discount Pct}": _disc_pct,
        # Date — exact names
        "{Today Datetime}": _fmt_dt(now_utc()),
        "{Order Closed Date}": doc["{Order Done Date}"],
        "{Order Due Date Time}": (_fmt_dt(order.due_at) if order.due_at else "—"),
        # Links — exact names + QR variants
        "{Public Page URL}": track,
        "{Order URL}": track,
        "{Public Page QR Code}": track_qr,
        "{Client Feedback QR Code}": _Html(qr_svg(_feedback)),
        "{Order Payment QR}": track_qr,
    })

    # ── 144ho: org custom fields become {Order/Client/Asset <label>} variables.
    # setdefault so a custom field labelled like a built-in never clobbers it.
    for f in await _custom_field_defs(db, org_id):
        src = {"order": order, "client": client, "device": dev}.get(f.entity_type)
        val = _cf_value(f, src)
        doc.setdefault(_cf_varname(f), _fmt_cf(val))
    for f in _trade_fields(getattr(dev, "template_key", None)) + _trade_fields(getattr(org, "industry_template", None)):
        doc.setdefault("{Asset %s}" % f["label"], _asset_extra(dev, [f["key"]]))
    doc["{Custom Fields}"] = await _custom_fields_block(db, org_id, order=order, device=dev, client=client)
    # QA 21 Dec 2026 (L2): the job's newest invoice (not cancelled), so a job layout can print its
    # number and dates; blank while the job has none.
    from backend.models import InvoiceOrder
    from backend.services.invoicing import VOID_STATUSES as _VOID_INVOICE
    billed = (await db.execute(select(Invoice).where(
        Invoice.org_id == org_id, Invoice.status.notin_(_VOID_INVOICE),
        (Invoice.order_id == order.id) | Invoice.id.in_(
            select(InvoiceOrder.invoice_id).where(InvoiceOrder.order_id == order.id)))
        .order_by(Invoice.created_at.desc(), Invoice.id.desc()).limit(1))).scalar_one_or_none()
    for k, v in {"{Invoice Number}": billed.invoice_number if billed else "",
                 "{Invoice Date}": _fmt_date(billed.issued_at or billed.created_at) if billed else "",
                 "{Invoice Due Date}": _fmt_date(billed.due_at) if billed and billed.due_at else "",
                 "{Invoice Status}": billed.status if billed else ""}.items():
        doc.setdefault(k, v or "")
    if hide_prices:
        doc["{Price}"] = _NO_PRICE          # the first line's unit price
        doc["{Asset Cost}"] = _NO_PRICE     # what the device cost, never shown to price-blind staff

    from backend.services import asset_tracking
    if dev is None and not asset_tracking.on(org):      # the shop keeps no items: nothing about one is printed
        doc.update({k: "" for k in doc if k.startswith("{Asset ")})
        doc[_NO_ITEM_KEY] = True
    doc[_BRAND_KEY] = _brand_color(org)
    return doc, rows


# Simple document setup: the shop's brand colour styles every printed document — headings, the
# table header rule and dividers. Injected at render time (preview and print both come through
# _render), scoped to a wrapper so it never touches the page around a preview, and only when the
# shop has set a colour, so a shop that hasn't prints exactly as before. Resolvers put the colour
# under _BRAND_KEY (not a {placeholder}, so it is never substituted into the body).
_BRAND_KEY = "__brand_color__"
# A preview with no record behind it: the layout's {placeholders} stay visible, as the designer wrote them.
_NO_RECORD_KEY = "__no_record__"
# A job without an item in a shop that keeps none (Settings › Industry › Asset tracking off).
_NO_ITEM_KEY = "__no_item__"
_HEX = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?")


def _brand_color(org) -> Optional[str]:
    # Opt-in: only when the shop switched its colour on for documents (Settings › Documents), so a
    # colour set for the white-label portal alone leaves every printed page exactly as before.
    if not (org and getattr(org, "doc_brand_color_on", False)):
        return None
    c = (getattr(org, "brand_primary_color", None) or "").strip()
    return c if _HEX.fullmatch(c) else None


def _brand_wrap(html: str, color: Optional[str]) -> str:
    if not color or not _HEX.fullmatch(color):
        return html
    css = (f".tk-branded h1,.tk-branded h2,.tk-branded h3{{color:{color}}}"
           f".tk-branded thead th{{border-bottom:2px solid {color}}}"
           f".tk-branded hr{{border:0;border-top:1px solid {color}}}")
    return f'<style>{css}</style><div class="tk-branded">{html}</div>'


async def _no_record_doc(db, org_id: str) -> dict:
    """The variable map for a shop with no record of this kind yet: nothing filled in, but the
    brand still applies, so the preview looks like the shop's documents from day one."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    return {_BRAND_KEY: _brand_color(org), _NO_RECORD_KEY: True}


# QA Dec 2026: a blank field used to print as "—" ("Device: — — · SN —" on a job with no device).
# Now a line whose fields are all blank is left out (its label too), and a blank field in a line
# that stays takes its separator and short label with it ("Apple iPhone · SN —" -> "Apple iPhone").
_BLANK_VALUES = {"", "—"}
_LEAF_TAGS = r"p|li|div|h[1-6]"
_LEAF_RE = re.compile(rf"<({_LEAF_TAGS})\b([^>]*)>((?:(?!<(?:{_LEAF_TAGS})\b)(?!</(?:{_LEAF_TAGS})>).)*?)</\1>", re.S | re.I)
_BR_RE = re.compile(r"(<br\s*/?>)", re.I)
_VAR_RE = re.compile(r"\{[A-Za-z][^{}]*\}")
_TAG_RE = re.compile(r"<[^>]*>")
_SEP = r"[·•|,/–—-]"


def _drop_blank(body: str, doc: dict) -> str:
    """Leave blank fields (and lines made only of them) out of a document, before substitution."""
    blank = {k for k, v in doc.items() if not k.startswith("__") and str(v).strip() in _BLANK_VALUES}
    if not blank:
        return body

    def segment(s: str):
        found = [v for v in _VAR_RE.findall(s) if v in doc]
        if not found:
            return s
        if all(v in blank for v in found):
            text = _VAR_RE.sub("", _TAG_RE.sub("", s))
            # Only a bare label line ("Device:", "SN") goes; a sentence or the shop's own words
            # (a signature line "____", "Warranty covers ...") stay, without the blank field.
            if not re.search(r"[.!?_]", text) and len(text.split()) <= 3:
                return None
        for v in dict.fromkeys(v for v in found if v in blank):
            ev = re.escape(v)
            s, n = re.subn(rf"\s*{_SEP}\s*(?:[A-Za-z]{{1,6}}:?\s+)?{ev}", "", s)
            if not n:
                s = re.sub(rf"{ev}\s*{_SEP}\s*", "", s)
            s = s.replace(v, "")
        return s

    def leaf(m):
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        parts = _BR_RE.split(inner)
        segs, brs = parts[0::2], parts[1::2]
        kept = [r for r in (segment(x) for x in segs) if r is not None]
        if not kept or (len(kept) < len(segs) and not any(_TAG_RE.sub("", k).strip() for k in kept)):
            return ""
        return f"<{tag}{attrs}>" + (brs[0] if brs else "").join(kept) + f"</{tag}>"

    body = _LEAF_RE.sub(leaf, body)
    for v in blank:                     # anywhere else (a table cell…): print nothing, not a dash
        body = body.replace(v, "")
    return body


_ROW_RE = re.compile(r"<tr\b[^>]*>(?:(?!<tr\b).)*?</tr>", re.S | re.I)
_CELL_RE = re.compile(r"(<t([dh])\b[^>]*>)((?:(?!</?t[dh]\b).)*)(</t\2>)", re.S | re.I)


# What a label for the item is made of. Any other text beside it may be the shop's own.
_ITEM_WORDS = frozenset("""asset assets device devices item equipment vehicle machine tool phone type category brand make
    manufacturer model modification color colour year serial sn s n imei vin hin plate condition state status description
    details cost warehouse no number id and name""".split())
_PLAIN_TAG_RE = re.compile(r"</?(?:b|strong|em|i|u|span|font|small|p|div)\b[^>]*>|&nbsp;", re.I)


def _item_label(html: str) -> bool:
    """Nothing but a short plain label for the item ("Device", "Serial number:"), or blank."""
    text = _PLAIN_TAG_RE.sub(" ", html)
    if "<" in text or "{" in text or "&" in text:       # a line break, an image, a link, another field
        return False
    words = re.findall(r"\w+", text.lower())
    return len(words) <= 4 and set(words) <= _ITEM_WORDS and not re.search(r"[^\w\s:/.,#()·•|–—-]", text)


def _drop_item_cells(body: str) -> str:
    """Empty the table cells that only name the item, and the label beside them ("Device"); a row of
    nothing else goes. A cell with anything more in it is left as it is."""
    def row(m):
        cells = list(_CELL_RE.finditer(m.group(0)))
        empty = set()
        for n, c in enumerate(cells):
            found = _VAR_RE.findall(c.group(3))
            if found and all(v.startswith("{Asset ") for v in found) \
                    and _item_label(re.sub(r"<br\s*/?>", " ", _VAR_RE.sub(" ", c.group(3)))):
                empty.add(n)
                if n and re.search(r"\w", _TAG_RE.sub("", cells[n - 1].group(3)).replace("&nbsp;", "")) and _item_label(cells[n - 1].group(3)):
                    empty.add(n - 1)
        if not empty:
            return m.group(0)
        if len(empty) == len(re.findall(r"<t[dh]\b", m.group(0), re.I)):
            return ""
        out, at = [], 0
        for n in sorted(empty):
            out += [m.group(0)[at:cells[n].start(3)], "&nbsp;"]
            at = cells[n].end(3)
        return "".join(out) + m.group(0)[at:]
    return _ROW_RE.sub(row, body)


_CUR_BEFORE_RE = re.compile(r"\{Currency(?: Code)?\}\s?(\{[^{}]+\})")
_CUR_AFTER_RE = re.compile(r"(\{[^{}]+\})\s?\{Currency(?: Code)?\}")


def _one_currency(body: str, doc: dict) -> str:
    """Amounts now carry the currency themselves: a template written as "{Currency}{Order Total}"
    (from when they didn't) prints it once, not "₹₹1,000.00"."""
    sym = str(doc.get("{Currency}") or "").strip()
    if not sym:
        return body

    def keep_amount(m):
        v = doc.get(m.group(1))
        return m.group(1) if isinstance(v, str) and v.startswith(sym) else m.group(0)
    body = re.sub(r"\{Currency(?: Code)?\}\s?(?=" + re.escape(_esc(sym)) + ")", "", body)   # table rows, already filled
    return _CUR_AFTER_RE.sub(keep_amount, _CUR_BEFORE_RE.sub(keep_amount, body))


# Short names older templates (and the old editor chip) used; they print as the full ones.
_ALIASES = {"{Items Table}": "{All Items Table}", "{Technician}": "{Technician Name}",
            # Orderry's own spellings, so a layout copied from Orderry prints as it did there
            "{Product Default supplier Name}": "{Product Default Supplier Name}",
            "{Product Price Without Discount and without Taxes}": "{Product Price Without Discount And Without Taxes}",
            "{Order Scheduled for}": "{Order Scheduled For}",
            "{Client Feedback QR \u0421ode}": "{Client Feedback QR Code}",   # Orderry's help spells it with a Cyrillic С
            "{Invoice Table Grouped}": "{Invoice Table}"}


def _render(body: str, doc: dict, rows: list, *, single_record: bool = False) -> str:
    """Expand repeating product rows, then substitute document-level variables.

    single_record (labels / price tags): the whole template describes ONE record, so there are no
    repeating rows — ``{Product …}`` etc. are document-level values in ``doc``. The row-repeat and
    row-var stripping are skipped so those tokens survive to be filled (H-30: the default price tag
    sits in a <tbody>, which the row machinery otherwise cleared, blanking the name and code)."""
    # Every print / preview / PDF goes through here, so templates saved before server-side
    # cleaning existed (and bodies sent straight to /preview) are cleaned too (H5).
    body = clean_template_html(body)
    for short, full in _ALIASES.items():
        body = body.replace(short, full)
    def repeat(m):
        open_tag, inner, close_tag = m.group(1), m.group(2), m.group(3)
        if not _ROW_MARKER_RE.search(inner):
            return m.group(0)
        # Safety: a row template must not itself contain a nested table — the flat
        # <tbody> regex can't pair nested open/close tags, so repeating would corrupt
        # the markup. Leave such a block untouched (row vars are stripped afterwards).
        if "<table" in inner.lower():
            return m.group(0)
        chunks = []
        size = 0
        for r in rows:
            c = inner
            for k, v in r.items():
                c = c.replace(k, _sub(v))
            chunks.append(c)
            size += len(c)
            if size > settings.DOC_RENDER_MAX_BYTES * 4:   # PR A: a huge row x many lines
                raise DocumentTooBig()
        if not rows:
            chunks.append(_ROW_VAR_RE.sub("", inner))
        return open_tag + "".join(chunks) + close_tag

    # QA 21 Dec 2026 (L3): a layout made for one kind of document, printed against another (a job
    # layout on an invoice, a receipt field on a job), left "{Asset Brand}" on the page. A known
    # variable this document has no value for is blank instead, so its label line goes with it.
    missing = set() if doc.get(_NO_RECORD_KEY) else {v for v in _KNOWN_DOC_VARS if v in body and v not in doc}
    if missing:
        doc = {**{v: "" for v in missing}, **doc}
    body = _conditionals(body, doc)    # 144id — resolve {#if}/{#unless} before expansion
    if not single_record:
        body = _TBODY_RE.sub(repeat, body)
    if doc.get(_NO_ITEM_KEY):
        body = _drop_item_cells(body)
    body = _drop_blank(_one_currency(body, doc), doc)
    for k, v in doc.items():
        if not k.startswith("__"):     # _BRAND_KEY, _NO_RECORD_KEY: settings, never text
            body = body.replace(k, _sub(v))
    if not single_record:
        body = _ROW_VAR_RE.sub("", body)   # strip any row vars used outside a table
    return _brand_wrap(body, doc.get(_BRAND_KEY))


_COMPONENT_RE = re.compile(r"\{\{\s*component\s*:\s*([^}]+?)\s*\}\}", re.I)


_COMPONENT_DEPTH = 6        # nested blocks resolved (as before: the body plus 5 more levels)
_COMPONENT_MAX_USES = 5000  # block insertions in one document; real templates use a handful
TOO_BIG = "This document is too big to print. Remove some repeated blocks and try again."


class DocumentTooBig(HTTPException):
    """PR A: the {{component: …}} blocks (or repeated rows) expand past DOC_RENDER_MAX_BYTES."""

    def __init__(self):
        super().__init__(422, TOO_BIG)


# ── B-08: render off the event loop, with a hard wall-clock bound ────────────────────────────
# Template rendering (_render / _print_doc) is pure, CPU-bound regex work on shop-supplied HTML.
# Run every document render in a *small, dedicated* thread pool — never the shared default pool
# that auth/password hashing uses — so a pathological template keeps the asyncio event loop free
# to serve every other request (and every other shop). asyncio.wait_for caps how long the request
# waits; the input cap (TEMPLATE_BODY_MAX_CHARS) and the expansion caps keep the actual work
# bounded so timed-out threads drain quickly rather than piling up.
_RENDER_POOL = ThreadPoolExecutor(max_workers=settings.DOC_RENDER_WORKERS, thread_name_prefix="doc-render")

RENDER_TIMEOUT_MSG = ("This document took too long to render. Simplify the template — fewer repeated "
                      "blocks or conditionals — and try again.")


class DocumentRenderTimeout(HTTPException):
    """B-08: one render exceeded DOC_RENDER_TIMEOUT_S. 503 (transient/overload), clear guidance."""

    def __init__(self):
        super().__init__(503, RENDER_TIMEOUT_MSG)


async def _render_offloop(fn, *args, **kwargs):
    """Run a CPU-bound render helper (_render / _print_doc) off the event loop, bounded by
    settings.DOC_RENDER_TIMEOUT_S. Any HTTPException the helper raises (e.g. DocumentTooBig)
    propagates unchanged; exceeding the bound raises DocumentRenderTimeout.

    Uses asyncio.wait (not wait_for): a running thread can't be cancelled, and wait_for would
    block on it anyway, defeating the bound. On timeout we return at once and leave the orphaned
    render to finish on its own and be discarded — the event loop (every other shop) stays free."""
    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(_RENDER_POOL, functools.partial(fn, *args, **kwargs))
    done, _pending = await asyncio.wait({fut}, timeout=settings.DOC_RENDER_TIMEOUT_S)
    if not done:
        raise DocumentRenderTimeout()
    return fut.result()


def _component_name(raw: str) -> str:
    return raw.strip().lower()


async def _expand_components(db, org_id, body: str, _depth: int = 0) -> str:
    """144id — inline reusable blocks. A template marked doc_type='component' can be
    embedded anywhere with {{component: Name}} so branding (header/footer) is authored
    once and reused. Nested components resolve up to 5 levels; unknown names drop out.

    PR A: one load and one pass. A block that (directly or through others) includes itself drops
    out there instead of repeating, a block nested deeper than the limit drops out too, and the
    whole expansion stops at DOC_RENDER_MAX_BYTES (DocumentTooBig, a plain 422)."""
    if not body or "{{" not in body or not _COMPONENT_RE.search(body):
        return body
    comps = (await db.execute(select(DocumentTemplate.name, DocumentTemplate.body_html).where(
        DocumentTemplate.org_id == org_id,
        DocumentTemplate.doc_type == "component"))).all()
    by_name: dict = {}
    for name, html in comps:
        by_name[_component_name(name or "")] = html or ""   # a repeated name: the last one, as before
    budget = [int(settings.DOC_RENDER_MAX_BYTES), _COMPONENT_MAX_USES]

    def resolve(text: str, stack: tuple) -> str:
        def sub(m):
            n = _component_name(m.group(1))
            if n in stack or len(stack) >= _COMPONENT_DEPTH or n not in by_name:
                return ""
            out = resolve(by_name[n], stack + (n,))
            budget[0] -= len(out)
            budget[1] -= 1
            if budget[0] < 0 or budget[1] < 0:
                raise DocumentTooBig()
            return out
        if "{{" not in text:
            return text
        return _COMPONENT_RE.sub(sub, text)
    return resolve(body, ())


def _component_refs(body: str) -> set:
    return {_component_name(m.group(1)) for m in _COMPONENT_RE.finditer(body or "")}


def _find_cycle(graph: dict, start: str) -> Optional[list]:
    """The loop back to ``start`` through the {{component: …}} references, as names, or None."""
    seen: set = set()
    path: list = [start]

    def walk(node: str) -> bool:
        for nxt in sorted(graph.get(node, ())):
            if nxt == start:
                path.append(nxt)
                return True
            if nxt in seen or nxt not in graph:
                continue
            seen.add(nxt)
            path.append(nxt)
            if walk(nxt):
                return True
            path.pop()
        return False
    return path if walk(start) else None


async def _refuse_component_cycle(db, org_id: str, tid: Optional[str], data) -> None:
    """PR A: a block can't include itself, directly or through other blocks (A → B → A). Checked
    on save with the saved version substituted, from one query of the shop's blocks."""
    if data.doc_type != "component":
        return
    name = _component_name(data.name or "")
    rows = (await db.execute(select(DocumentTemplate.id, DocumentTemplate.name, DocumentTemplate.body_html).where(
        DocumentTemplate.org_id == org_id, DocumentTemplate.doc_type == "component"))).all()
    graph: dict = {}
    label: dict = {}
    for rid, rname, rbody in rows:
        if rid == tid:
            continue   # replaced by the version being saved
        n = _component_name(rname or "")
        graph.setdefault(n, set()).update(_component_refs(rbody))
        label.setdefault(n, (rname or "").strip())
    graph[name] = _component_refs(data.body_html)
    label[name] = (data.name or "").strip()
    loop = _find_cycle(graph, name)
    if loop:
        names = " → ".join(label.get(n, n) for n in loop)
        raise HTTPException(422, f'The block "{label[name]}" includes itself ({names}). '
                                 "Remove one of the {{component: …}} lines and save again.")


def _apply(body: str, vars: dict) -> str:  # kept for backward compatibility
    out = body
    for k, v in vars.items():
        out = out.replace(k, str(v))
    return out


def _estimate_link(order, doc: dict, html: str) -> str:
    """The estimate's link when this printed page carries it, as text or as a QR code; else ""."""
    link = _track_url(order) if order is not None and order.is_estimate and order.public_token else ""
    codes = [doc.get(k) for k in ("{Public Page QR Code}", "{Client Feedback QR Code}")]
    return link if link and (link in html or any(c and str(c) in html for c in codes)) else ""


@router.get("/render/{order_id}/{template_id}")
async def render_document(
    order_id: str,
    template_id: str,
    itemised: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Print one of the shop's documents for a job (the Print menu). Every call is a real print: it is
    kept in the job's documents and named in its activity, and an estimate printed with its approve
    button or link is then the customer's to answer. A preview is POST /preview."""
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines), selectinload(Order.client),
                 selectinload(Order.device), selectinload(Order.assigned_to)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if itemised:
        await assert_perm(db, current, "can_print_itemised_copy")
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.itemised_copy",
                     entity_type="order", entity_id=order.id, diff={"template": tpl.name})
    doc, rows = await _resolve(db, current.org_id, order, current, itemised=itemised, hide_prices=await _hides_prices(db, current))
    body = await _expand_components(db, current.org_id, tpl.body_html)
    # Exact physical size (receipt, label, A4…) so it prints true-to-size from the job's Print menu.
    html = await _render_offloop(_print_doc, body, doc, rows, font=tpl.font_family or "Inter",
                                 page_size=tpl.page_size or "a4",
                                 w=tpl.page_w_mm, h=tpl.page_h_mm, margin=tpl.margin_mm)
    db.add(GeneratedDocument(org_id=current.org_id, order_id=order.id, template_id=tpl.id,
                             name=tpl.name, rendered_html=html))
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id, f"Document generated: {tpl.name}")
    out = {"html": html, "name": tpl.name}
    link = "" if tpl.doc_type in LABEL_DOC_TYPES else _estimate_link(order, doc, html)    # a label stays on the item
    await db.commit()
    if link:
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, link, how=PRINTED_LINK)
    return out


class PreviewIn(BaseModel):
    body_html: str = Field("", max_length=settings.TEMPLATE_BODY_MAX_CHARS)
    doc_type: str = "work_order"
    order_id: Optional[str] = None
    barcode_field: Optional[str] = None      # opa: label preview shows the chosen barcode source
    barcode_types: dict[str, str] = {}


# Previews fill a template with the shop's newest real invoice / credit note, so they need the
# same permission as opening one.
_SAMPLE_PERMS = {"invoice": "can_view_invoices", "credit_note": "can_view_credit_notes"}


async def _assert_sample_perm(db, current, doc_type):
    perm = _SAMPLE_PERMS.get(doc_type or "")
    if perm:
        await assert_perm(db, current, perm)



async def _seen_invoices(db, current) -> list:
    """PR E: a sample invoice is one the person may see (their branches / jobs)."""
    from backend.services import scoping
    return scoping.invoice_conds(await scoping.scope_for(db, current), current.org_id)


async def _seen_orders(db, current) -> list:
    """PR E: a sample job is one the person may see."""
    from backend.services import scoping
    return scoping.order_conds(await scoping.scope_for(db, current))

@router.post("/preview")
async def preview_template(
    data: PreviewIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144hp — render an UNSAVED template body against a real sample record so the
    editor can show a live, data-filled preview. Invoices use the newest invoice;
    everything else uses the chosen order (or the newest order). Falls back to an
    empty resolve (variables render as their placeholders) when the org has no data
    yet, so the preview never errors on a fresh account."""
    await _assert_sample_perm(db, current, data.doc_type)   # samples are real invoices / credit notes
    if (data.doc_type or "") == "invoice":
        await _guard_invoices(db, current)
        inv = (await db.execute(select(Invoice).where(Invoice.org_id == current.org_id, *await _seen_invoices(db, current))
            .order_by(Invoice.created_at.desc()))).scalars().first()
        body = await _expand_components(db, current.org_id, data.body_html)
        if inv:
            doc, rows = await _resolve_invoice(db, current.org_id, inv, hide_prices=await _hides_prices(db, current), current=current)
            return {"html": await _render_offloop(_render, body, doc, rows), "sample": inv.invoice_number}
        return {"html": await _render_offloop(_render, body, await _no_record_doc(db, current.org_id), []), "sample": None}
    if (data.doc_type or "") == "credit_note":
        cn = await _sample_credit_note(db, current.org_id)
        body = await _expand_components(db, current.org_id, data.body_html)
        if cn:
            doc, rows = await _resolve_credit_note(db, current.org_id, cn)
            return {"html": await _render_offloop(_render, body, doc, rows), "sample": cn.number or "Draft"}
        return {"html": await _render_offloop(_render, body, await _no_record_doc(db, current.org_id), []), "sample": None}
    if (data.doc_type or "") == "receipt":
        # Receipts print against a sale (render-sale), so they preview against the newest sale;
        # a shop with no sales yet falls through to the newest job, as before.
        # Only for someone who may see sales (the same right render-sale needs).
        from backend.models import Sale
        try:
            await assert_perm(db, current, "can_create_sales")
            sale = (await db.execute(select(Sale).where(Sale.org_id == current.org_id)
                                     .order_by(Sale.created_at.desc()))).scalars().first()
        except HTTPException:
            sale = None
        if sale:
            body = await _expand_components(db, current.org_id, data.body_html)
            doc, rows = await _resolve_sale(db, current.org_id, sale, current)
            return {"html": await _render_offloop(_render, body, doc, rows), "sample": sale.sale_number or "Sale"}

    _check_barcode_options(data)
    if (data.doc_type or "") in (LABEL_DOC_TYPES - {"vehicle_label"}) and "{Asset " not in (data.body_html or ""):
        # opa: a product label previews against the newest product, with the template's
        # (unsaved) barcode source, so the editor shows what will actually print. Asset/vehicle
        # labels keep the order-based preview, which fills the {Asset …} variables.
        part = (await db.execute(select(Part).where(Part.org_id == current.org_id, Part.active == True)  # noqa: E712
                                 .order_by(Part.created_at.desc()))).scalars().first()
        if part:
            import types as _types
            org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
            body = await _expand_components(db, current.org_id, data.body_html)
            tpl = _types.SimpleNamespace(barcode_field=data.barcode_field, barcode_types=data.barcode_types)
            try:
                varmap = await _resolve_part(org, part, part.sell_price, tpl, net_price=await _net_of_included_tax(
                    db, current.org_id, part, part.sell_price))
            except ValueError as e:
                return {"html": f"<p style='color:#b91c1c'>{_esc(unprintable_message([f'{part.name} ({e})']))}</p>",
                        "sample": part.name}
            return {"html": await _render_offloop(_render, body, varmap, [], single_record=True), "sample": part.name}

    q = select(Order).where(Order.id == data.order_id, Order.org_id == current.org_id) if data.order_id \
        else select(Order).where(Order.org_id == current.org_id, *await _seen_orders(db, current)).order_by(Order.created_at.desc())
    order = (await db.execute(q.options(
        selectinload(Order.lines), selectinload(Order.client),
        selectinload(Order.device), selectinload(Order.assigned_to)))).scalars().first()
    if data.order_id:
        await _guard_order(db, current, order)
    body = await _expand_components(db, current.org_id, data.body_html)
    if not order:
        return {"html": await _render_offloop(_render, body, await _no_record_doc(db, current.org_id), []), "sample": None}
    doc, rows = await _resolve(db, current.org_id, order, current, hide_prices=await _hides_prices(db, current))
    return {"html": await _render_offloop(_render, body, doc, rows), "sample": order.order_number}


class AiGenIn(BaseModel):
    prompt: str = Field("", max_length=4000)   # offline builder, but bound the keyword scan
    doc_type: str = Field("estimate", max_length=40)
    preset: str = Field("", max_length=80)


@router.get("/smart-presets")
async def smart_presets(current: Employee = Depends(get_current_employee)):
    """144ht — Teckli's own document presets (offline, no third-party service)."""
    from backend.services import ai as _ai
    return {"items": [{"key": k, "label": v["label"], "doc_type": v["doc_type"]}
                      for k, v in _ai.DOC_PRESETS.items()]}


@router.post("/ai-generate")
async def ai_generate_template(
    data: AiGenIn,
    current: Employee = Depends(get_current_employee),
):
    """144ht — Teckli's built-in document builder. Fully in-house and deterministic:
    expands a named preset, or maps a plain-English description to the block library.
    No external API is ever called."""
    if not data.preset and not (data.prompt or "").strip():
        raise HTTPException(400, "Pick a preset or describe the document you want")
    from backend.services import ai as _ai
    return _ai.generate_document_template(prompt=data.prompt, doc_type=data.doc_type, preset=data.preset)


# 144ia — exact physical sizes (mm). None height = continuous roll (thermal receipts).
PAGE_PRESETS = {
    "a4": (210.0, 297.0), "letter": (215.9, 279.4),
    "receipt80": (80.0, None), "receipt58": (58.0, None),
}
# Every page_size a template may be saved with: the presets + "label" (custom width x height).
VALID_PAGE_SIZES = frozenset(PAGE_PRESETS) | {"label"}


def _page_dims(page_size: str, w, h):
    if page_size == "label" and w and h:
        return (float(w), float(h))
    if page_size in PAGE_PRESETS:
        return PAGE_PRESETS[page_size]
    if w and h:
        return (float(w), float(h))
    return PAGE_PRESETS["a4"]


_SAFE_FONT = re.compile(r"[A-Za-z0-9 ,'\"_-]{1,64}")


def _print_doc(body_html, doc, rows, *, font="Inter", page_size="a4", w=None, h=None, margin=None) -> str:
    """A standalone, print-ready HTML document that prints at the EXACT physical size on
    any printer — the @page rule sets the real page dimensions, so a 40x30mm label or an
    80mm receipt comes out true-to-size instead of being scaled onto A4 (Orderry's gap)."""
    rendered = _render(body_html, doc, rows)
    # The font name is shop-entered text placed inside <style>: allow plain names only, so it
    # can't close the style block and inject markup into a printed document.
    font = font if isinstance(font, str) and _SAFE_FONT.fullmatch(font) else "Inter"
    pw, ph = _page_dims(page_size, w, h)
    size_css = (f"{pw:g}mm {ph:g}mm" if ph else f"{pw:g}mm auto")
    m = margin if margin is not None else (0 if page_size in ("label", "receipt80", "receipt58") else 10)
    css = (f"@page{{size:{size_css};margin:{m:g}mm}}"
           "html,body{margin:0;padding:0}"
           f"body{{font-family:{font},Arial,sans-serif;color:#111;font-size:13px;line-height:1.5;width:{pw:g}mm}}"
           "table{border-collapse:collapse} img,svg{max-width:100%} svg{height:auto} *{box-sizing:border-box}")
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            f"<style>{css}</style></head><body>{rendered}</body></html>")


class PrintViewIn(BaseModel):
    body_html: str = Field("", max_length=settings.TEMPLATE_BODY_MAX_CHARS)
    doc_type: str = "estimate"
    order_id: Optional[str] = None
    page_size: str = "a4"
    page_w_mm: Optional[float] = None
    page_h_mm: Optional[float] = None
    margin_mm: Optional[float] = None
    font_family: str = "Inter"
    itemised: bool = False              # the customer's itemised copy: kits print item by item
    printed: bool = False               # a real print for this job (Teckli Go), not the template editor's test


@router.post("/print-view")
async def print_view(
    data: PrintViewIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144ia — return a print-ready HTML document, resolved against a real sample record and
    wrapped in an exact-size @page rule so it prints true-to-size on any printer."""
    order = None
    await _assert_sample_perm(db, current, data.doc_type)   # samples are real invoices / credit notes
    if data.itemised:
        await assert_perm(db, current, "can_print_itemised_copy")
    if (data.doc_type or "") == "invoice":
        await _guard_invoices(db, current)
        inv = (await db.execute(select(Invoice).where(Invoice.org_id == current.org_id, *await _seen_invoices(db, current))
            .order_by(Invoice.created_at.desc()))).scalars().first()
        doc, rows = (await _resolve_invoice(db, current.org_id, inv, itemised=data.itemised, hide_prices=await _hides_prices(db, current), current=current)) if inv else (await _no_record_doc(db, current.org_id), [])
    elif (data.doc_type or "") == "credit_note":
        cn = await _sample_credit_note(db, current.org_id)
        doc, rows = (await _resolve_credit_note(db, current.org_id, cn)) if cn else (await _no_record_doc(db, current.org_id), [])
    else:
        q = select(Order).where(Order.id == data.order_id, Order.org_id == current.org_id) if data.order_id \
            else select(Order).where(Order.org_id == current.org_id, *await _seen_orders(db, current)).order_by(Order.created_at.desc())
        order = (await db.execute(q.options(
            selectinload(Order.lines), selectinload(Order.client),
            selectinload(Order.device), selectinload(Order.assigned_to)))).scalars().first()
        if data.order_id:
            await _guard_order(db, current, order)
        doc, rows = (await _resolve(db, current.org_id, order, current, itemised=data.itemised,
                                    hide_prices=await _hides_prices(db, current))) if order else (await _no_record_doc(db, current.org_id), [])
    body = await _expand_components(db, current.org_id, data.body_html)
    html = await _render_offloop(_print_doc, body, doc, rows, font=data.font_family or "Inter",
                                 page_size=data.page_size, w=data.page_w_mm, h=data.page_h_mm, margin=data.margin_mm)
    if data.printed and data.order_id and (link := _estimate_link(order, doc, html)):
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, link, how=PRINTED_LINK)
    return {"html": html}


async def _invoice_people_and_payments(db, org_id, inv, client, job, m) -> dict:
    """Orderry's invoice fields Teckli lacked: who made it, its manager, how it was paid, its comment,
    and the client's name and billing address in parts."""
    from backend.models import Account, AuditLog, Payment
    made = (await db.execute(select(AuditLog.actor_id).where(
        AuditLog.org_id == org_id, AuditLog.entity_type.in_(("invoices", "invoice")),
        AuditLog.entity_id == inv.id, AuditLog.action.in_(("invoice.created", "invoice.create")),
        AuditLog.actor_id.isnot(None)).order_by(AuditLog.created_at).limit(1))).scalar_one_or_none()
    mgr_id = (getattr(job, "manager_id", None) if job else None) or (getattr(client, "manager_id", None) if client else None)
    ids = {x for x in (made, mgr_id) if x}
    names = {e.id: e.name for e in (await db.execute(select(Employee).where(
        Employee.id.in_(ids), Employee.org_id == org_id))).scalars().all()} if ids else {}
    pays = (await db.execute(select(Payment).where(
        Payment.org_id == org_id, Payment.invoice_id == inv.id, Payment.voided_at.is_(None),
        Payment.amount > 0).order_by(Payment.paid_at))).scalars().all()
    acc_ids = {p.account_id for p in pays if p.account_id}
    accs = {a.id: a.name for a in (await db.execute(select(Account).where(
        Account.id.in_(acc_ids), Account.org_id == org_id))).scalars().all()} if acc_ids else {}
    methods = list(dict.fromkeys(accs.get(p.account_id) or (p.method or "").replace("_", " ").capitalize()
                                 for p in pays))
    first, middle, last = _name_parts((client.name if client else "") or "")
    return {"{Invoice Created By}": names.get(made, ""), "{Invoice Manager Name}": names.get(mgr_id, ""),
            "{Payment Method}": ", ".join(x for x in methods if x), "{Comment}": inv.comment or "",
            "{Paid}": m(inv.amount_paid or 0), "{Total Paid Amount}": m(inv.amount_paid or 0),
            "{Client First Name}": first, "{Client Middle Name}": middle, "{Client Last Name}": last,
            **_billing_parts(client)}


async def _resolve_invoice(db, org_id, inv: Invoice, *, itemised: bool = False, hide_prices: bool = False,
                           current=None):
    """Variable map + repeating rows for an INVOICE document — lets an invoice be
    designed in the customizable template editor (doc_type='invoice'), the same way
    work orders are. Line rows come from the invoice's display_mode (detailed /
    simplified / one_line) via the shared invoicing service."""
    from backend.services.invoicing import display_lines as _inv_display
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    # H-29: invoice dates on the shop's clock, same rule as the work-order document and the PDF —
    # an instant is moved to the shop's zone, a midnight-stored calendar day is left as entered.
    from backend.services.dates import shop_tzname as _shop_tz, utc_to_wall as _to_wall
    _doc_tz = await _shop_tz(db, org_id)

    def _fmt_date(dt):   # noqa: F811 — tz-aware shadow of the module-level formatter
        if not dt:
            return "—"
        return (dt if dt.time() == dt.min.time() else _to_wall(dt, _doc_tz)).strftime("%d %B %Y")

    client = (await db.execute(select(Client).where(Client.id == inv.client_id))).scalar_one_or_none() if inv.client_id else None
    legal = None
    if inv.legal_entity_id:
        legal = (await db.execute(select(LegalEntity).where(LegalEntity.id == inv.legal_entity_id))).scalar_one_or_none()
    if legal is None:
        legal = (await db.execute(select(LegalEntity).where(
            LegalEntity.org_id == org_id, LegalEntity.is_default == True))).scalars().first()  # noqa: E712

    from backend.services import currency as _cur
    _code = (org.currency_code if org else "") or ""
    _sym = (org.currency if org else None) or _cur.symbol_for(_code, "")

    def m(n):                     # the shop's money format with its currency, as on job documents
        return _cur.format_money(n, _sym, _code)

    def g(o, a):
        return (getattr(o, a, None) if o else "") or "—"

    from backend.services.invoicing import invoice_orders
    from backend.services.multi_asset import group_rows
    dl = await _inv_display(db, inv, itemised=itemised)
    inv_orders = {o.id: o for o in await invoice_orders(db, inv) if o.org_id == org_id}
    hdr = ["#", "Description", "Qty", "Unit Price", "Amount"]
    rows, table_rows = [], []
    i = 0
    for l in group_rows(dl):      # several items per job: item headings + subtotals, whole job last
        if l["row"] == "group":
            table_rows.append({"group": l["item"]})
            continue
        if l["row"] == "subtotal":
            table_rows.append({"subtotal": l["item"], "amount": _NO_PRICE if hide_prices else m(l["total"])})
            continue
        i += 1
        ro = inv_orders.get(l.get("order_id"))
        unit, amt = (_NO_PRICE, _NO_PRICE) if hide_prices else (m(l["unit_price"]), m(l["total"]))
        rows.append({"{Row Number}": i, "{Product Name}": l["description"] or "—",
                     "{Product Qty}": f"{float(l.get('qty') or 0):g}",
                     "{Product Price}": unit, "{Product Amount}": amt,
                     "{Row Order Number}": (ro.order_number if ro else "") or "",
                     "{Row Order Fault}": (ro.complaint if ro else "") or "",
                     "{Row Order Technician Notes}": (getattr(ro, "tech_notes", None) if ro else "") or ""})
        table_rows.append([i, l["description"] or "", f"{float(l.get('qty') or 0):g}", unit, amt])
    paid = inv.amount_paid or 0
    from backend.services.invoicing import balance_due as _inv_balance
    bal = _inv_balance(inv)          # net of payments and issued credit notes
    logo = (getattr(org, "logo_data", None) if org else None) or ""
    logo_html = _Html(f'<img src="{_esc(logo)}" style="max-height:64px;max-width:min(220px,100%);object-fit:contain;" />') if logo else ""
    order = (await db.execute(select(Order).where(Order.id == inv.order_id))).scalar_one_or_none() if inv.order_id else None
    pay_url = _track_url(order) if order else ""
    doc = {
        "{Company Name}": org.name if org else "Teckli", "{Company Logo}": logo_html,
        "{Company Address}": g(org, "company_address"), "{Company Phone}": g(org, "company_phone"),
        "{Company Email}": g(org, "company_email"), "{Company Website}": g(org, "website"),
        "{Brand Color}": (getattr(org, "brand_primary_color", None) if org else None) or "#2563eb",
        "{Legal Entity Name}": (legal.name if legal else (org.name if org else "")) or "—",
        "{Legal Entity Tax ID}": g(legal, "tax_id"), "{Legal Entity Address}": g(legal, "address"),
        "{Legal Entity Details}": g(legal, "details"), "{Legal Entity Registration No}": g(legal, "registration_no"),
        "{Legal Entity VAT}": g(legal, "vat_no"), "{Legal Entity Bank Name}": g(legal, "bank_name"),
        "{Legal Entity Bank Account}": g(legal, "bank_account"), "{Legal Entity Phone}": g(legal, "phone"),
        "{Legal Entity Email}": g(legal, "email"), "{Legal Entity Director}": g(legal, "director"),
        "{Client Name}": g(client, "name"), "{Client Phone}": g(client, "phone"),
        "{Client Email}": g(client, "email"), "{Client Address}": g(client, "address"),
        "{Client Billing Address}": (getattr(client, "billing_address", None) if client else None) or g(client, "address"),
        "{Client Tax ID}": g(client, "tax_id"), "{Client Registration No}": g(client, "reg_no"),
        "{Invoice Number}": inv.invoice_number or "—", "{Invoice Status}": inv.status or "—",
        "{Invoice Date}": _fmt_date(inv.issued_at or inv.created_at),
        "{Invoice Due Date}": _fmt_date(inv.due_at) if inv.due_at else "—",
        "{Invoice Comment}": inv.comment or "—",
        "{Invoice Subtotal}": m(inv.subtotal), "{Invoice Tax}": m(inv.tax), "{Invoice Total}": m(inv.total),
        "{Invoice Paid}": m(paid), "{Invoice Balance Due}": m(bal), "{Invoice Credited}": m(inv.credited),
        "{Invoice Table}": _table_block(hdr, table_rows), "{Invoice Payment URL}": pay_url,
        "{Today Date}": _fmt_date(now_utc()), "{Current Date}": _fmt_date(now_utc()),
        "{Today Datetime}": _to_wall(now_utc(), _doc_tz).strftime("%Y-%m-%d %H:%M"),
        "{Currency}": (org.currency_code if org else "") or "",
    }
    # 144ho — Orderry-exact aliases + company/client parity on the shared catalog
    doc.update({
        "{Company Details}": g(org, "company_details"), "{Company Note}": g(org, "company_note"),
        "{Client Tax Identification Number}": doc["{Client Tax ID}"],
        "{Client Business Registration Number}": doc["{Client Registration No}"],
        "{Legal Entity Registration Number}": doc["{Legal Entity Registration No}"],
        "{Legal Entity TIN}": doc["{Legal Entity Tax ID}"],
        "{Legal Entity Phone Number}": doc["{Legal Entity Phone}"],
        "{Legal Entity IBAN}": doc["{Legal Entity Bank Account}"],
        "{Legal Entity Additional Info}": doc["{Legal Entity Details}"],
    })
    # client custom fields as {Client <label>}
    for f in await _custom_field_defs(db, org_id):
        if f.entity_type != "client":
            continue
        val = _cf_value(f, client)
        doc.setdefault(_cf_varname(f), _fmt_cf(val))
    _first = inv.order_id or next(iter(inv_orders), None)
    _inv_order = (await db.execute(select(Order).where(Order.id == _first, Order.org_id == org_id)
                                   .options(selectinload(Order.device), selectinload(Order.assigned_to)))
                  ).scalar_one_or_none() if _first else None
    doc["{Custom Fields}"] = await _custom_fields_block(db, org_id, order=_inv_order,
                                                      device=_inv_order.device if _inv_order else None, client=client)
    # Job fields: the job this invoice bills (the first, when it bills several).
    jo = _inv_order
    doc.update({
        "{Order Number}": g(jo, "order_number"), "{Order Malfunction}": g(jo, "complaint"),
        "{Order Complaint}": g(jo, "complaint"), "{Order Technician Notes}": g(jo, "tech_notes"),
        "{Order Conclusion}": g(jo, "conclusion"),
        "{Order Created Date}": _fmt_date(jo.created_at) if jo and jo.created_at else "—",
        "{Order Done Date}": _fmt_date(jo.closed_at) if jo and jo.closed_at else "—",
        "{Order Assignee Name}": (jo.assigned_to.name if jo and jo.assigned_to else "—"),
        "{Order Custom Fields}": doc["{Custom Fields}"],
    })
    for f in await _custom_field_defs(db, org_id):    # {Order <label>} for every job custom field
        if f.entity_type == "order":
            doc.setdefault(_cf_varname(f), _fmt_cf(_cf_value(f, jo)))
    # QA 21 Dec 2026 (L3): a job layout printed against an invoice left {Order Status}, {Asset Brand},
    # {Barcode}… on the page. An invoice that bills one job fills every job field from it (Orderry
    # does the same); the invoice's own figures and lines win, and its table stands for the job's.
    _INV_ALIASES = (("{Subtotal}", "{Invoice Subtotal}"), ("{Tax Value}", "{Invoice Tax}"),
                    ("{Order Total}", "{Invoice Total}"), ("{Total Amount}", "{Invoice Total}"),
                    ("{Order Paid}", "{Invoice Paid}"), ("{Order Balance Due}", "{Invoice Balance Due}"),
                    ("{Balance Due}", "{Invoice Balance Due}"), ("{Invoice Total Amount}", "{Invoice Total}"))
    for alias, src in _INV_ALIASES:     # the invoice's figures first: the job's must not win
        doc.setdefault(alias, doc[src])
    doc.update(await _invoice_people_and_payments(db, org_id, inv, client, _inv_order, m))
    doc.setdefault("{Current User}", (current.name if current else "") or "")   # who prints, never the job's tech
    if len(inv_orders) <= 1 and _inv_order is not None:
        job = (await db.execute(select(Order).where(Order.id == _inv_order.id).options(
            selectinload(Order.lines), selectinload(Order.client), selectinload(Order.device),
            selectinload(Order.assigned_to)))).scalar_one()
        job_doc, _ = await _resolve(db, org_id, job, current, hide_prices=hide_prices)
        for k in ("{All Items Table}", "{Products Table}", "{Services Table}",
                  "{All Items By Technicians}", "{Products Table By Technicians}", "{Services Table By Technicians}"):
            job_doc.pop(k, None)
        doc.setdefault("{All Items Table}", doc["{Invoice Table}"])
        for k, v in job_doc.items():
            if not k.startswith("__"):
                doc.setdefault(k, v)
    # The job-style totals the standard layouts use ({Subtotal}, {Order Total}, …) mean the same on an
    # invoice: fill them from the invoice instead of leaving the placeholder on the page.
    for alias, src in (("{Subtotal}", "{Invoice Subtotal}"), ("{Tax Value}", "{Invoice Tax}"), ("{Order Total}", "{Invoice Total}"),
                       ("{Total Amount}", "{Invoice Total}"), ("{Order Paid}", "{Invoice Paid}"),
                       ("{Order Balance Due}", "{Invoice Balance Due}"), ("{Balance Due}", "{Invoice Balance Due}")):
        doc.setdefault(alias, doc[src])
    doc[_BRAND_KEY] = _brand_color(org)
    return doc, rows


@router.get("/render-invoice/{invoice_id}/{template_id}")
async def render_invoice_document(
    invoice_id: str, template_id: str,
    itemised: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Render an invoice through a customizable document template (doc_type='invoice')."""
    await _guard_invoices(db, current)   # it carries job notes and custom fields too
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    from backend.services import scoping
    inv = await scoping.require_invoice(db, current, invoice_id)    # PR E: any one billed job in scope
    job = None
    if inv.order_id:   # it shows the job's notes and fields: a role limited to its own jobs sees only those
        job = (await db.execute(select(Order).where(Order.id == inv.order_id, Order.org_id == current.org_id))).scalar_one_or_none()
        if job and not await scoping.can_view_order(db, current, job):
            raise HTTPException(403, "You can only print invoices for work orders assigned to you")
    if itemised:
        await assert_perm(db, current, "can_print_itemised_copy")
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="invoice.itemised_copy",
                     entity_type="invoice", entity_id=inv.id, diff={"template": tpl.name})
        await db.commit()
    doc, rows = await _resolve_invoice(db, current.org_id, inv, itemised=itemised, hide_prices=await _hides_prices(db, current), current=current)
    body = await _expand_components(db, current.org_id, tpl.body_html)
    html = await _render_offloop(_print_doc, body, doc, rows, font=tpl.font_family or "Inter",
                                 page_size=tpl.page_size or "a4",
                                 w=tpl.page_w_mm, h=tpl.page_h_mm, margin=tpl.margin_mm)
    out = {"html": html, "name": tpl.name}
    if link := _estimate_link(job, doc, html):      # an estimate can be invoiced, and its pay link opens it
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, link, how=PRINTED_LINK)
    return out


async def _net_of_included_tax(db, org_id: str, part: Part, price) -> float:
    """The shelf price without the taxes it already contains (the counter-sale tax stack, with
    the product's / category's exceptions). An added-on-top tax leaves the price as it is."""
    from backend.services.tax import resolve_taxes
    price = float(price or 0)
    res = await resolve_taxes(db, org_id, doc_family="tickets_sales", net_amount=price, item_type="product",
                              item_id=part.id, category_id=part.category_id)
    inside = sum(t["amount"] for t in res.get("taxes", []) if t.get("mode") == "included")
    return round(price - inside, 2)


async def _resolve_part(org, part: Part, price, tpl=None, net_price=None) -> dict:
    """Variable map for a label/price-tag rendered against a single product. A template with a
    barcode_field (opa) encodes that field with its chosen symbology in {Barcode}; EAN-13/UPC-A
    raise ValueError for a value that isn't a valid code. Without one, {Barcode} prints the
    product's barcode in its own symbology (an EAN-13 as EAN-13), else its SKU / code as Code 128.
    {QR Code} encodes the same scannable code — never the product name, which no scan finds."""
    scan_val = (part.barcode or "").strip() or (part.sku or "").strip() or (part.code or "").strip()
    bc_field = getattr(tpl, "barcode_field", None)
    if bc_field:
        bc_val, bc_kind = label_barcode(part, bc_field, getattr(tpl, "barcode_types", None))
        bc_html = barcode_svg(bc_val, bc_kind) if bc_val else ""
    elif (part.barcode or "").strip():
        try:
            bc_html = barcode_svg(part.barcode.strip(), part.barcode_type or "code128")
        except ValueError:          # an older code its type can't hold: still print it, as Code 128
            bc_html = code128_svg(part.barcode.strip())
    else:
        bc_html = code128_svg(scan_val) if scan_val else ""
    cur = (org.currency if org else "") or ""
    return {
        "{Product Title}": part.name or "—",
        "{Product Name}": part.name or "—",
        "{Product Code}": part.code or part.sku or "",
        "{Product SKU}": part.sku or "",
        "{Product MPN}": part.mpn or "",
        "{Product Article}": part.sku or part.code or "",
        "{Product Description}": part.description or "",
        "{Product UoM}": part.uom or "",
        "{Product Brand}": getattr(part, "brand", "") or "",
        "{Price}": _money(price),
        "{Product Price}": _money(price),
        "{Product Price Without Taxes}": _money(price if net_price is None else net_price),
        "{Currency}": cur,
        "{Company Name}": org.name if org else "Teckli",
        "{Today Date}": _fmt_date(now_utc()),
        "{Current Date}": _fmt_date(now_utc()),
        "{Barcode}": _Html(bc_html),
        "{QR Code}": _Html(qr_svg(scan_val) if scan_val else ""),
    }


MAX_LABELS = 2000      # one sheet; bigger runs print in batches


class LabelRenderIn(BaseModel):
    template_id: str
    part_ids: list[str] = Field(default_factory=list, max_length=500)
    copies: int = 1


@router.post("/render-labels")
async def render_labels(
    data: LabelRenderIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Render a label/price-tag DocumentTemplate once per product×copy into a
    single, print-ready HTML sheet (the unified replacement for the old
    mm-based PDF label system — same rich template editor, real barcodes/QR)."""
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == data.template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if not data.part_ids:
        raise HTTPException(422, "Pick at least one product")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    parts = (await db.execute(select(Part).where(
        Part.id.in_(data.part_ids), Part.org_id == current.org_id))).scalars().all()
    if not parts:
        raise HTTPException(404, "No matching products")
    copies = max(1, min(int(data.copies or 1), 500))
    if len(parts) * copies > MAX_LABELS:
        raise HTTPException(422, f"At most {MAX_LABELS} labels per sheet — print in batches")

    tiles, bad = [], []
    for p in parts:
        try:
            varmap = await _resolve_part(org, p, p.sell_price, tpl,
                                         net_price=await _net_of_included_tax(db, current.org_id, p, p.sell_price))
        except ValueError as e:              # opa: EAN-13/UPC-A value that isn't a valid code
            bad.append(f"{p.name} ({e})")
            continue
        body = _render(tpl.body_html, varmap, [], single_record=True)
        tiles.extend([f"<div class='lbl'>{body}</div>"] * copies)
    if bad:
        raise HTTPException(422, unprintable_message(bad))
    if len(tiles) > MAX_LABELS:
        raise HTTPException(422, f"At most {MAX_LABELS} labels per sheet — print in batches")

    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}


def _labels_html(tpl, tiles: list[str]) -> str:
    """144ib/144ic — exact-size bulk print: one label per physical page at the template's
    true size, so a label/thermal printer feeds each tag correctly (no A4 tiling/scaling)."""
    pw, ph = _page_dims(tpl.page_size, getattr(tpl, "page_w_mm", None), getattr(tpl, "page_h_mm", None))
    size_css = (f"{pw:g}mm {ph:g}mm" if ph else f"{pw:g}mm auto")
    mv = getattr(tpl, "margin_mm", None)
    m = mv if mv is not None else (0 if tpl.page_size in ("label", "receipt80", "receipt58") else 8)
    font = getattr(tpl, "font_family", None) or "Sans-Serif"
    css = (f"@page{{size:{size_css};margin:{m:g}mm}}"
           "html,body{margin:0;padding:0}"
           f"body{{font-family:{font},Arial,sans-serif;color:#111}}"
           f".lbl{{width:{pw:g}mm;box-sizing:border-box;page-break-after:always;break-after:page;overflow:hidden}}"
           ".lbl:last-child{page-break-after:auto;break-after:auto}"
           "table{border-collapse:collapse} img,svg{max-width:100%} svg{height:auto} *{box-sizing:border-box}")
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head>"
            f"<body>{''.join(tiles)}</body></html>")


async def _resolve_asset(db, org, asset: Device) -> dict:
    """144ic — variable map for an asset/vehicle label rendered against one asset."""
    code_val = (asset.serial or asset.imei or asset.vin or asset.hin or asset.id or "0")
    client = None
    if asset.client_id:
        client = (await db.execute(select(Client).where(Client.id == asset.client_id))).scalar_one_or_none()

    def g(o, a):
        return (getattr(o, a, None) if o else "") or "—"
    return {
        "{Asset Owner}": g(client, "name"), "{Asset Type}": g(asset, "asset_type"),
        "{Asset Brand}": g(asset, "brand"), "{Asset Model}": g(asset, "model"),
        "{Asset Serial Number}": g(asset, "serial"), "{Asset IMEI}": g(asset, "imei"),
        "{Asset VIN}": g(asset, "vin"), "{Asset Color}": g(asset, "color"),
        "{Asset Modification}": g(asset, "condition"), "{Asset State}": g(asset, "asset_status"),
        "{Asset Cost}": _money(getattr(asset, "purchase_price", 0)),
        "{Asset Description}": g(asset, "asset_type"), "{Asset Address}": g(client, "address"),
        "{Client Name}": g(client, "name"), "{Client Phone}": g(client, "phone"),
        "{Company Name}": org.name if org else "Teckli",
        "{Today Date}": _fmt_date(now_utc()), "{Current Date}": _fmt_date(now_utc()),
        "{Barcode}": _Html(code128_svg(code_val)), "{QR Code}": _Html(qr_svg(code_val)),
    }


class AssetLabelIn(BaseModel):
    template_id: str
    asset_ids: list[str] = Field(default_factory=list, max_length=500)
    copies: int = 1


@router.post("/render-asset-labels")
async def render_asset_labels(
    data: AssetLabelIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_asset_info")),
):
    """144ic — print anything: render a label template against selected ASSETS, one label
    per physical page at exact size (the asset equivalent of product price-tag bulk print)."""
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == data.template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if not data.asset_ids:
        raise HTTPException(422, "Pick at least one asset")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    assets = (await db.execute(select(Device).where(
        Device.id.in_(data.asset_ids), Device.org_id == current.org_id))).scalars().all()
    if not assets:
        raise HTTPException(404, "No matching assets")
    copies = max(1, min(int(data.copies or 1), 500))
    tiles = []
    from backend.db import asset_numbers
    for a in assets:
        if not (a.serial or a.imei or a.vin or a.hin):      # an old item: its label must scan too
            await asset_numbers.ensure_number(db, a)
    await db.commit()
    for a in assets:
        varmap = await _resolve_asset(db, org, a)
        body = _render(tpl.body_html, varmap, [], single_record=True)
        tiles.extend([f"<div class='lbl'>{body}</div>"] * copies)
    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}


class BinLabelIn(BaseModel):
    template_id: str
    bin_ids: list[str] = Field(default_factory=list, max_length=500)
    copies: int = 1
    barcode_type: Optional[str] = None      # one type for the whole sheet (default: each bin's own)


async def _label_template(db, org_id: str, template_id: str):
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == template_id, DocumentTemplate.org_id == org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    return tpl


@router.post("/render-bin-labels")
async def render_bin_labels(
    data: BinLabelIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """ii144c — shelf labels for bins: a label template rendered once per bin×copy, the bin's code
    drawn in the bin's barcode type (or one type for the whole sheet). {Bin Name}, {Bin Code},
    {Bin Zone}, {Bin Shelf}, {Bin Number}, {Warehouse Name}, {Barcode}, {QR Code}."""
    from backend.models import StorageBin, Warehouse
    from backend.services import barcode_types
    tpl = await _label_template(db, current.org_id, data.template_id)
    if not data.bin_ids:
        raise HTTPException(422, "Pick at least one bin")
    if data.barcode_type and data.barcode_type not in barcode_types.TYPES:
        raise HTTPException(422, "Unknown barcode type")
    bins = (await db.execute(select(StorageBin).where(
        StorageBin.id.in_(data.bin_ids), StorageBin.org_id == current.org_id,
        StorageBin.active == True))).scalars().all()  # noqa: E712
    if not bins:
        raise HTTPException(404, "No matching bins")
    order = {b: i for i, b in enumerate(data.bin_ids)}
    bins = sorted(bins, key=lambda b: order.get(b.id, 0))
    wh_ids = {b.warehouse_id for b in bins if b.warehouse_id}
    whs = dict((await db.execute(select(Warehouse.id, Warehouse.name).where(
        Warehouse.id.in_(wh_ids), Warehouse.org_id == current.org_id))).all()) if wh_ids else {}
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    copies = max(1, min(int(data.copies or 1), 500))
    if len(bins) * copies > MAX_LABELS:
        raise HTTPException(422, f"At most {MAX_LABELS} labels per sheet — print in batches")
    tiles, bad = [], []
    for b in bins:
        code = b.barcode or b.name
        kind = data.barcode_type or b.barcode_type or "code128"
        try:
            value = barcode_types.normalize(kind, code)
            bc = barcode_svg(value, kind)
        except ValueError as e:
            bad.append(f"{b.name} ({e})")
            continue
        varmap = {
            "{Bin Name}": b.name, "{Bin Code}": value, "{Bin Zone}": b.zone or "", "{Bin Shelf}": b.shelf or "",
            "{Bin Number}": b.bin_number or "", "{Warehouse Name}": whs.get(b.warehouse_id, ""),
            "{Company Name}": org.name if org else "Teckli",
            "{Today Date}": _fmt_date(now_utc()), "{Current Date}": _fmt_date(now_utc()),
            "{Barcode}": _Html(bc), "{QR Code}": _Html(qr_svg(value)),
        }
        tiles.extend([f"<div class='lbl'>{_render(tpl.body_html, varmap, [], single_record=True)}</div>"] * copies)
    if bad:
        more = f" and {len(bad) - 5} more" if len(bad) > 5 else ""
        raise HTTPException(422, "These bins can't be printed with this barcode type: " + "; ".join(bad[:5]) + more)
    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}


class SerialLabelIn(BaseModel):
    template_id: str
    serial_ids: list[str] = Field(default_factory=list, max_length=500)
    copies: int = 1
    barcode_type: str = "code128"


@router.post("/render-serial-labels")
async def render_serial_labels(
    data: SerialLabelIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """ii144c — a label per serialized unit (serial / IMEI stickers). The product's label variables
    plus {Serial Number} (also {Product Serial Number} and {IMEI}); {Barcode} encodes the serial."""
    from backend.routers.serials import units_for_labels
    from backend.services import barcode_types
    tpl = await _label_template(db, current.org_id, data.template_id)
    if not data.serial_ids:
        raise HTTPException(422, "Pick at least one unit")
    if data.barcode_type not in barcode_types.TYPES:
        raise HTTPException(422, "Unknown barcode type")
    rows = await units_for_labels(db, current.org_id, data.serial_ids)
    if not rows:
        raise HTTPException(404, "No matching units")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    copies = max(1, min(int(data.copies or 1), 50))
    if len(rows) * copies > MAX_LABELS:
        raise HTTPException(422, f"At most {MAX_LABELS} labels per sheet — print in batches")
    tiles, bad = [], []
    for unit, part in rows:
        try:
            value = barcode_types.normalize(data.barcode_type, unit.serial_number)
            if data.barcode_type in ("ean13", "ean8", "upca", "upce", "itf14") and value != unit.serial_number.strip():
                raise ValueError("this type adds a check digit, so it would scan as another number")
            bc = barcode_svg(value, data.barcode_type)
        except ValueError as e:
            bad.append(f"{unit.serial_number} ({e})")
            continue
        varmap = {**(await _resolve_part(org, part, part.sell_price)),
                  "{Serial Number}": unit.serial_number, "{Product Serial Number}": unit.serial_number,
                  "{IMEI}": unit.serial_number, "{Barcode}": _Html(bc), "{QR Code}": _Html(qr_svg(value))}
        tiles.extend([f"<div class='lbl'>{_render(tpl.body_html, varmap, [], single_record=True)}</div>"] * copies)
    if bad:
        more = f" and {len(bad) - 5} more" if len(bad) > 5 else ""
        raise HTTPException(422, "These serials can't be printed with this barcode type: " + "; ".join(bad[:5]) + more)
    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}


async def _resolve_client(db, org, client: Client) -> dict:
    """144ie — variable map for a CLIENT record (contact card / loyalty tag / mailing label)."""
    code_val = (client.phone or client.id or "0")

    def g(o, a):
        return (getattr(o, a, None) if o else "") or "—"
    return {
        "{Client Name}": g(client, "name"), "{Client Phone}": g(client, "phone"),
        "{Client Email}": g(client, "email"), "{Client Address}": g(client, "address"),
        "{Client Billing Address}": (getattr(client, "billing_address", None) or None) or g(client, "address"),
        "{Client Tax ID}": g(client, "tax_id"), "{Client Registration No}": g(client, "reg_no"),
        "{Client Tax Identification Number}": g(client, "tax_id"),
        "{Company Name}": org.name if org else "Teckli",
        "{Today Date}": _fmt_date(now_utc()), "{Current Date}": _fmt_date(now_utc()),
        "{Barcode}": _Html(code128_svg(code_val)), "{QR Code}": _Html(qr_svg(code_val)),
    }


class ClientLabelIn(BaseModel):
    template_id: str
    client_ids: list[str] = []
    copies: int = 1


# Label templates that print against the job's asset(s) when auto-printed.
ASSET_LABEL_TYPES = ("label",)


@router.post("/auto-print/{order_id}")
async def auto_print(
    order_id: str,
    event: str = "create",
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Templates switched on to print automatically on `event` (create | close), rendered for
    this job. The new-job form, inquiry convert and the status changes that close a job call it
    and print each document returned. An asset label prints one label per item on the job, at
    the template's exact size; with no item on the job it prints one against the job. Every
    other document comes back at its exact page size too (receipt, A4…)."""
    if event not in ("create", "close"):
        raise HTTPException(422, "event must be create or close")
    # The job first: another shop's id is a 404 even when this shop prints nothing automatically.
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines), selectinload(Order.client),
                 selectinload(Order.device), selectinload(Order.assigned_to)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    tpls = await _auto_templates(db, current.org_id, event)
    # Print only what this person may see: an invoice needs "View invoices" (as when printing by
    # hand), and line prices are blanked for staff without "View prices".
    allowed = []
    for t in tpls:
        perm = _SAMPLE_PERMS.get(t.doc_type or "")
        if not perm or await has_perm(db, current, perm):
            allowed.append(t)
    tpls = allowed
    if not tpls:
        return {"docs": []}
    from backend.models import OrderItem
    asset_ids = [order.device_id] if order.device_id else []
    for (aid,) in (await db.execute(select(OrderItem.asset_id).where(
            OrderItem.order_id == order.id, OrderItem.asset_id.isnot(None)))).all():
        if aid not in asset_ids:
            asset_ids.append(aid)
    assets = []
    if asset_ids:
        by_id = {a.id: a for a in (await db.execute(select(Device).where(
            Device.id.in_(asset_ids), Device.org_id == current.org_id))).scalars().all()}
        assets = [by_id[i] for i in asset_ids if i in by_id]
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    doc, rows = await _resolve(db, current.org_id, order, current, hide_prices=await _hides_prices(db, current))
    out = []
    from backend.routers.feed import log_system_event
    for tpl in tpls:
        try:
            body = await _expand_components(db, current.org_id, tpl.body_html)
        except DocumentTooBig:   # PR A: one oversized document never stops the others printing
            log.warning("auto-print skipped template %s: too big", tpl.id)
            continue
        if tpl.doc_type in ASSET_LABEL_TYPES:
            if not assets and doc.get(_NO_ITEM_KEY):     # no items kept, none on the job: nothing to stick it on
                continue
            tiles = []
            for a in assets or [None]:
                varmap = {**{k: v for k, v in doc.items() if k != _BRAND_KEY},   # labels stay unbranded
                          **(await _resolve_asset(db, org, a) if a is not None else {})}
                tiles.append(f"<div class='lbl'>{_render(body, varmap, rows)}</div>")
            html = _labels_html(tpl, tiles)
        else:
            html = _print_doc(body, doc, rows, font=tpl.font_family or "Inter", page_size=tpl.page_size or "a4",
                              w=tpl.page_w_mm, h=tpl.page_h_mm, margin=tpl.margin_mm)
        db.add(GeneratedDocument(org_id=current.org_id, order_id=order.id, template_id=tpl.id,
                                 name=tpl.name, rendered_html=html))
        await log_system_event(db, current.org_id, "order", order.id, f"Printed automatically: {tpl.name}")
        if tpl.doc_type not in LABEL_DOC_TYPES and (link := _estimate_link(order, doc, html)):
            from backend.services.estimate_sharing import given
            await given(db, current.org_id, link, how=PRINTED_LINK)
        out.append({"template_id": tpl.id, "name": tpl.name, "doc_type": tpl.doc_type, "html": html})
    await db.commit()
    return {"docs": out}


async def _auto_templates(db, org_id: str, event: str) -> list:
    """Active templates switched on for `event` that can still print on it."""
    rows = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == org_id, DocumentTemplate.auto_print_on.isnot(None),
        DocumentTemplate.active == True).order_by(DocumentTemplate.name))).scalars().all()  # noqa: E712
    return [t for t in rows if event in auto_events(t) and event in allowed_events(t.doc_type, t.body_html or "")]


# ── POS sales: receipts and other sale documents ────────────────────────────────
def _legal_vars(legal, org) -> dict:
    """The legal entity a document is issued under (Orderry's names and Teckli's)."""
    def g(a):
        return (getattr(legal, a, None) if legal else None) or ""
    tax_id = g("tax_id")
    return {
        "{Legal Entity Name}": (legal.name if legal else (org.name if org else "")) or "",
        "{Legal Entity Tax ID}": tax_id, "{Legal Entity TIN}": tax_id,
        "{Legal Entity VAT}": g("vat_no"), "{Legal Entity Address}": g("address"),
        "{Legal Entity Registration No}": g("registration_no"),
        "{Legal Entity Registration Number}": g("registration_no"),
        "{Legal Entity Phone}": g("phone"), "{Legal Entity Phone Number}": g("phone"),
        "{Legal Entity Email}": g("email"), "{Legal Entity Details}": g("details"),
        "{Legal Entity Additional Info}": g("details"),
        "{Legal Entity Bank Name}": g("bank_name"), "{Legal Entity Bank Account}": g("bank_account"),
        "{Legal Entity IBAN}": g("bank_account"), "{Legal Entity Director}": g("director"),
    }


async def _location_legal(db, org_id: str, location_id: Optional[str]):
    """The legal entity of a location, else the shop's default one."""
    legal = None
    if location_id:
        loc = (await db.execute(select(Location).where(
            Location.id == location_id, Location.org_id == org_id))).scalar_one_or_none()
        if loc and getattr(loc, "legal_entity_id", None):
            legal = (await db.execute(select(LegalEntity).where(
                LegalEntity.id == loc.legal_entity_id))).scalar_one_or_none()
    if legal is None:
        legal = (await db.execute(select(LegalEntity).where(
            LegalEntity.org_id == org_id, LegalEntity.is_default == True))).scalars().first()  # noqa: E712
    return legal


class _SaleLineView:
    """A till sale line seen as a job line, so the job's line maths and line variables serve both
    (the till's discount is always a percentage)."""
    def __init__(self, ln):
        self.qty, self.unit_price, self.total = ln.qty, ln.unit_price, ln.total
        self.tax_rate, self.tax_mode = ln.tax_rate, ln.tax_mode
        self.discount = ln.discount
        self.discount_type = "percent" if float(ln.discount or 0) else ""   # no "−0%" on an undiscounted line
        self.description = ln.description or ln.kind or "—"
        self.is_kit = False


async def _resolve_sale(db, org_id: str, sale, current=None) -> tuple[dict, list]:
    """Variable map for a document printed against a POS sale. Uses the same names as a job's
    documents where they mean the same thing ({Company Name}, {Client Name}, {Product Name},
    {Total Amount}…), plus {Sale Number}, {Sale Date}, {Payment Status} and {Gift Card}."""
    from backend.models import Client, SaleLine
    from backend.routers.sales import (_line_serials, _refunded_by_sale, sale_gift_card_paid,
                                       sale_payments, sale_tax_added)
    from backend.services.currency import _base, format_money
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    lines = (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale.id))).scalars().all()
    client = (await db.execute(select(Client).where(
        Client.id == sale.client_id, Client.org_id == org_id))).scalar_one_or_none() if sale.client_id else None
    sym = _base(org)["symbol"] if org else ""
    code_cur = (org.currency_code if org else "") or ""
    seller = (await db.execute(select(Employee).where(
        Employee.id == sale.seller_id, Employee.org_id == org_id))).scalar_one_or_none() if sale.seller_id else None
    seller_name = (seller.name if seller else "") or ""

    when = "—"
    if sale.created_at:   # stored as naive UTC; printed in the shop's time
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo
        at = sale.created_at.replace(tzinfo=_tz.utc)
        try:
            at = at.astimezone(ZoneInfo(org.timezone)) if org and getattr(org, "timezone", None) else at
        except Exception:  # noqa: BLE001 — an unknown zone prints UTC
            pass
        when = at.strftime("%d %b %Y, %H:%M")

    # QA 21 Dec 2026 (L4): line amounts printed without the currency ("6,500.00") and a split
    # payment didn't say how it was paid. Every amount now carries the shop's money format, as job
    # documents do, and a sale line has the same line variables a job line has (code, SKU,
    # warranty, price before discount, discount, tax…), so one receipt layout serves both.
    def money(n):
        return format_money(float(n or 0), sym, code_cur)

    parts = {}
    part_ids = [ln.ref_id for ln in lines if ln.kind == "product" and ln.ref_id]
    if part_ids:
        parts = {p.id: p for p in (await db.execute(select(Part).where(
            Part.org_id == org_id, Part.id.in_(part_ids)))).scalars().all()}
        await _attach_supplier_names(db, org_id, parts.values())
    sold_sn = await _line_serials(db, org_id, lines)     # the units each line sold (warranty claims)
    rows = []
    sums = {"qty": 0.0, "base_no_disc": 0.0, "disc": 0.0, "base": 0.0, "tax": 0.0, "amount": 0.0, "gross": 0.0}
    for i, ln in enumerate(lines, start=1):
        as_line = _SaleLineView(ln)
        n = _line_numbers(as_line)
        for k in ("qty", "base_no_disc", "disc", "base", "tax", "amount"):
            sums[k] += n[k]
        sums["gross"] += n["base_no_disc"] * (1 + n["rate"])
        row = _row_vars(i, as_line, parts.get(ln.ref_id), None, ", ".join(sold_sn.get(ln.id, [])), money=money)
        row["{Product Title}"] = row["{Product Name}"]
        # Qty x Price = Amount on a receipt: the unit price after the line's discount (as before);
        # the list price stays in {Product Price Without Discount}.
        row["{Product Price}"] = money(n["amount"] / n["qty"] if n["qty"] else n["amount"])
        row["{Technician Name}"] = seller_name
        # one short line under the item on a receipt: "−10% · 90 days warranty"
        note = [f"−{row['{Product Discount Pct}']}" if row["{Product Discount Pct}"] else "",
                f"{row['{Product Client Warranty}']} warranty" if row["{Product Client Warranty}"] else "",
                f"SN {row['{Product Serial Number}']}" if row["{Product Serial Number}"] else ""]
        note = " · ".join(x for x in note if x)
        row["{Product Note}"] = _Html(f'<br><span style="font-size:11px;color:#555">{_esc(note)}</span>') if note else ""
        rows.append(row)
    tax = sale_tax_added(sale, lines)
    gift = await sale_gift_card_paid(db, sale.id)
    pays = await sale_payments(db, sale) if sale.paid else []
    back = (await _refunded_by_sale(db, [sale.id])).get(sale.id, 0.0) if sale.paid else 0.0
    # QA 21 Dec 2026 (M6): a refunded sale printed "Paid · Thank you!". It says what went back, in
    # the words the till's Recent sales uses (same figure: till returns, gift card, card reader).
    status = "Paid" if sale.paid else "Not paid yet"
    if back > 0:
        status = (f"Refunded {money(back)}" if back >= float(sale.total or 0) - 0.005
                  else f"Partly refunded · {money(back)}")
    table = _table_block(
        ["#", "Item", "Qty", "Price", "Amount"],
        [[r["{Row Number}"],
          r["{Product Name}"] + (f" (−{r['{Product Discount Pct}']})" if r["{Product Discount Pct}"] else ""),
          r["{Product Qty}"], r["{Product Price}"], r["{Product Amount}"]] for r in rows])
    pay_rows = [[p["account_name"], money(p["amount"])] for p in pays]
    if gift > 0:
        pay_rows.append(["Gift card", money(gift)])
    # A receipt's payment lines: no header, the amount on the right (fits a 58 mm roll too)
    payments = _Html("<table style='width:100%;border-collapse:collapse'><tbody>" + "".join(
        f"<tr><td style='padding:1px 0'>{_esc(n)}</td><td style='padding:1px 0;text-align:right'>{_esc(a)}</td></tr>"
        for n, a in pay_rows) + "</tbody></table>") if pay_rows else ""
    rates = {float(ln.tax_rate or 0) for ln in lines if float(ln.tax or 0)}
    paid_amount = sum(p["amount"] for p in pays) + gift
    cname = (client.name if client else "") or ""
    code = sale.sale_number or sale.id
    doc = {
        "{Company Name}": org.name if org else "Teckli",
        "{Company Address}": (getattr(org, "company_address", None) if org else None) or "",
        "{Company Phone}": (getattr(org, "company_phone", None) if org else None) or "",
        "{Company Email}": (getattr(org, "company_email", None) if org else None) or "",
        "{Company Website}": (getattr(org, "website", None) if org else None) or "",
        "{Sale Number}": sale.sale_number or "", "{Order Number}": sale.sale_number or "",
        "{Sale Date}": when, "{Today Date}": _fmt_date(now_utc()),
        "{Current Date}": _fmt_date(now_utc()),
        "{Client Name}": cname, "{Client First Name}": _name_parts(cname)[0],
        "{Client Middle Name}": _name_parts(cname)[1], "{Client Last Name}": _name_parts(cname)[2],
        **_billing_parts(client),
        "{Client Phone}": (client.phone if client else "") or "",
        "{Client Email}": (client.email if client else "") or "",
        "{Products Table}": table, "{All Items Table}": table,
        "{Subtotal}": money(sums["amount"]), "{Tax Value}": money(tax),
        "{Total Qty}": f"{sums['qty']:g}", "{Invoice Total Items}": str(len(rows)),
        "{Total Amount Without Discount}": money(sums["gross"]),
        "{Total Amount Without Taxes}": money(sums["base"]),
        # The lines already print after their own discount: {Total Discount} is what came off the
        # whole sale (as before), {Total Discount Sum} everything (Orderry's name).
        "{Total Discount}": money(sale.discount or 0),
        "{Total Discount Sum}": money(sums["disc"] + float(sale.discount or 0)),
        "{Sale Discount}": money(sale.discount or 0),
        "{Total Amount}": money(sale.total or 0), "{Order Total}": money(sale.total or 0),
        "{Invoice Total Amount}": money(sale.total or 0),
        "{Total Amount Spelled Out}": _spell_money(sale.total or 0),
        "{Gift Card}": money(gift),
        "{Payments}": payments, "{Payments Table}": payments,
        "{Payment Methods}": ", ".join(r[0] for r in pay_rows),
        "{Paid Amount}": money(paid_amount), "{Order Paid}": money(paid_amount), "{Paid}": money(paid_amount),
        "{Refunded Amount}": money(back),
        "{Payment Status}": status,
        "{Seller Name}": seller_name, "{Manager Name}": seller_name, "{Order Manager Name}": seller_name,
        "{Tax Rate}": f"{rates.pop():g}%" if len(rates) == 1 else "",
        "{Company Note}": (getattr(org, "company_note", None) if org else None) or "",
        # fields the standard receipt layout shares with job documents
        "{Company Logo}": _Html(f'<img src="{_esc(org.logo_data)}" alt="{_esc(org.name)}" style="max-height:64px;max-width:min(220px,100%);object-fit:contain;" />') if org and getattr(org, "logo_data", None) else "",
        "{Client Address}": (getattr(client, "address", None) if client else None) or "",
        "{Order Balance Due}": money(0 if sale.paid else (sale.total or 0)),
        "{Currency}": sym, "{Currency Code}": code_cur,
        "{Current User}": (current.name if current else "") or "",
        "{Barcode}": _Html(code128_svg(code)), "{QR Code}": _Html(qr_svg(code)),
    }
    doc.update(_legal_vars(await _location_legal(db, org_id, sale.location_id), org))
    doc[_BRAND_KEY] = _brand_color(org)
    return doc, rows


async def _sale_or_404(db, current, sale_id: str):
    from backend.models import Sale
    from backend.routers.sales import _assert_sale_location
    sale = (await db.execute(select(Sale).where(Sale.id == sale_id, Sale.org_id == current.org_id))).scalar_one_or_none()
    if not sale:
        raise HTTPException(404, "Sale not found")
    await _assert_sale_location(db, current, sale)      # the sale's own branch rule
    return sale


def _sale_html(tpl, body: str, doc: dict, rows: list) -> str:
    return _print_doc(body, doc, rows, font=tpl.font_family or "Inter", page_size=tpl.page_size or "receipt80",
                      w=tpl.page_w_mm, h=tpl.page_h_mm, margin=tpl.margin_mm)


@router.get("/render-sale/{sale_id}")
async def render_sale(
    sale_id: str,
    template_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """A sale printed through a receipt template — the POS Print button. Without template_id it
    uses the shop's default receipt (else its first one); `html` is null when the shop has none."""
    sale = await _sale_or_404(db, current, sale_id)
    q = select(DocumentTemplate).where(DocumentTemplate.org_id == current.org_id,
                                       DocumentTemplate.active == True)  # noqa: E712
    if template_id:
        q = q.where(DocumentTemplate.id == template_id, DocumentTemplate.doc_type.in_(SALE_DOC_TYPES))
    else:
        await _ensure_defaults(db, current.org_id)
        q = q.where(DocumentTemplate.doc_type == "receipt").order_by(
            DocumentTemplate.is_default.desc(), DocumentTemplate.name)
    tpl = (await db.execute(q)).scalars().first()
    if not tpl:
        if template_id:
            raise HTTPException(404, "Template not found")
        return {"html": None, "name": None}
    doc, rows = await _resolve_sale(db, current.org_id, sale, current)
    body = await _expand_components(db, current.org_id, tpl.body_html)
    return {"html": await _render_offloop(_sale_html, tpl, body, doc, rows), "name": tpl.name}


@router.post("/auto-print-sale/{sale_id}")
async def auto_print_sale(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """Documents switched on to print by themselves when a sale is made, rendered for this sale.
    The POS calls it right after the sale goes through; nothing comes back when none are on."""
    sale = await _sale_or_404(db, current, sale_id)
    tpls = await _auto_templates(db, current.org_id, "sale")
    if not tpls:
        return {"docs": []}
    doc, rows = await _resolve_sale(db, current.org_id, sale, current)
    out = []
    for tpl in tpls:
        try:
            body = await _expand_components(db, current.org_id, tpl.body_html)
        except DocumentTooBig:   # PR A: one oversized document never stops the others printing
            log.warning("auto-print skipped template %s: too big", tpl.id)
            continue
        out.append({"template_id": tpl.id, "name": tpl.name, "doc_type": tpl.doc_type,
                    "html": await _render_offloop(_sale_html, tpl, body, doc, rows)})
    return {"docs": out}


@router.post("/render-client-labels")
async def render_client_labels(
    data: ClientLabelIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_client_info")),
):
    """144ie — print anything: render a template against selected CLIENTS, one per physical
    page at exact size (contact cards, loyalty tags, mailing labels)."""
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == data.template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if not data.client_ids:
        raise HTTPException(422, "Pick at least one contact")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    clients = (await db.execute(select(Client).where(
        Client.id.in_(data.client_ids), Client.org_id == current.org_id))).scalars().all()
    if not clients:
        raise HTTPException(404, "No matching contacts")
    copies = max(1, min(int(data.copies or 1), 500))
    body_tpl = await _expand_components(db, current.org_id, tpl.body_html)
    tiles = []
    for c in clients:
        varmap = await _resolve_client(db, org, c)
        body = _render(body_tpl, varmap, [], single_record=True)
        tiles.extend([f"<div class='lbl'>{body}</div>"] * copies)
    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}


class InvoiceBatchIn(BaseModel):
    template_id: str
    invoice_ids: list[str] = []


@router.post("/render-invoice-batch")
async def render_invoice_batch(
    data: InvoiceBatchIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_invoices")),
):
    """144ie — print anything: render a full invoice template against many INVOICES at once,
    one invoice per physical page. Unlike labels these are full documents with line rows —
    each is resolved through _resolve_invoice, so batch statements print in a single job."""
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == data.template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if not data.invoice_ids:
        raise HTTPException(422, "Pick at least one invoice")
    invoices = (await db.execute(select(Invoice).where(
        Invoice.id.in_(data.invoice_ids), Invoice.org_id == current.org_id))).scalars().all()
    if not invoices:
        raise HTTPException(404, "No matching invoices")
    body_tpl = await _expand_components(db, current.org_id, tpl.body_html)
    tiles, links = [], []
    hide = await _hides_prices(db, current)
    for inv in invoices:
        job = (await db.execute(select(Order).where(
            Order.id == inv.order_id, Order.org_id == current.org_id))).scalar_one_or_none() if inv.order_id else None
        await _guard_order(db, current, job)
        doc, rows = await _resolve_invoice(db, current.org_id, inv, hide_prices=hide, current=current)
        page = _render(body_tpl, doc, rows)
        links.append(_estimate_link(job, doc, page))
        tiles.append(f"<div class='lbl'>{page}</div>")
    out = {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}
    if any(links):
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, " ".join(links), how=PRINTED_LINK)
    return out


@router.get("/order-barcode/{order_id}")
async def order_barcode(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The job's scannable code for its bench sticker: the same value and Code128 drawing its
    documents print as {Barcode}, so scanning the sticker opens the job (/by-barcode)."""
    o = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Work order not found")
    await _guard_order(db, current, o)
    code = o.barcode or o.order_number
    return {"code": code, "svg": code128_svg(code, height=40)}


@router.get("/by-barcode/{code}")
async def order_by_barcode(
    code: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Scanner search: resolve a barcode (or order number) to an order id."""
    from backend.services import scoping
    o = (await db.execute(select(Order).where(
        Order.org_id == current.org_id, *scoping.order_conds(await scoping.scope_for(db, current)),
        Order.barcode.in_({code, code.upper()}) | Order.order_number.in_({code, code.upper()}))
        .order_by(Order.order_number.in_({code, code.upper()}).desc()))).scalars().first()
    if not o:
        raise HTTPException(404, "No order for that code")
    return {"id": o.id, "order_number": o.order_number, "status": o.status}


# ── opb: credit notes ─────────────────────────────────────────────────────────
DEFAULT_CREDIT_NOTE_HTML = """<table style="border-collapse: collapse; width: 100%;" border="0"><tbody>
<tr><td style="width: 50%;">{Company Logo}<br><span style="font-size: 18pt;"><strong>CREDIT NOTE</strong></span></td>
<td style="width: 50%; text-align: right;"><p>{Company Name}</p><p>{Company Email}</p><p>{Company Address}</p></td></tr>
</tbody></table>
<p>&nbsp;</p>
<table style="border-collapse: collapse; width: 100%;" border="0"><tbody>
<tr><td style="width: 18%;"><strong>Customer</strong></td><td style="width: 32%;">{Client Name}</td><td style="width: 18%;"><strong>Number</strong></td><td style="width: 32%;">{Credit Note Number}</td></tr>
<tr><td><strong>Email</strong></td><td>{Client Email}</td><td><strong>Date</strong></td><td>{Credit Note Date}</td></tr>
<tr><td><strong>Phone</strong></td><td>{Client Phone}</td><td><strong>Credits invoice</strong></td><td>{Credit Note Invoice}</td></tr>
</tbody></table>
<p><strong>Reason:</strong> {Credit Note Reason}</p>
{Credit Note Table}
<table style="border-collapse: collapse; width: 100%; margin-top: 8px;" border="0"><tbody>
<tr><td style="text-align: right; width: 80%;">Subtotal</td><td style="text-align: right;">{Credit Note Subtotal}</td></tr>
<tr><td style="text-align: right;">Tax</td><td style="text-align: right;">{Credit Note Tax}</td></tr>
<tr><td style="text-align: right;"><strong>Total credited ({Currency})</strong></td><td style="text-align: right;"><strong>{Credit Note Total}</strong></td></tr>
</tbody></table>
<p>{Credit Note Total Spelled Out}</p>"""


async def _sample_credit_note(db, org_id):
    from backend.models import CreditNote
    return (await db.execute(select(CreditNote).where(CreditNote.org_id == org_id)
                             .options(selectinload(CreditNote.lines))
                             .order_by(CreditNote.created_at.desc()))).scalars().first()


async def _resolve_credit_note(db, org_id, cn):
    """Variable map + repeating rows for a CREDIT NOTE document (doc_type='credit_note')."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    client = (await db.execute(select(Client).where(Client.id == cn.client_id, Client.org_id == org_id))).scalar_one_or_none() \
        if cn.client_id else None
    inv = (await db.execute(select(Invoice).where(Invoice.id == cn.invoice_id, Invoice.org_id == org_id))).scalar_one_or_none() \
        if cn.invoice_id else None

    def g(o, a):
        return (getattr(o, a, None) if o else "") or "—"

    hdr = ["#", "Description", "Qty", "Unit Price", "Tax %", "Amount"]
    rows, table_rows = [], []
    for i, l in enumerate(cn.lines, 1):
        rows.append({"{Row Number}": i, "{Product Name}": l.description or "—",
                     "{Product Qty}": f"{float(l.qty or 0):g}", "{Product Price}": _money(l.unit_price),
                     "{Product Tax Amount}": _money(l.tax), "{Product Amount}": _money(l.total)})
        table_rows.append([i, l.description or "", f"{float(l.qty or 0):g}", _money(l.unit_price),
                           f"{float(l.tax_rate or 0):g}", _money(l.total)])
    logo = (getattr(org, "logo_data", None) if org else None) or ""
    doc = {
        "{Company Name}": org.name if org else "Teckli",
        "{Company Logo}": _Html(f'<img src="{_esc(logo)}" style="max-height:64px;max-width:min(220px,100%);object-fit:contain;" />') if logo else "",
        "{Company Address}": g(org, "company_address"), "{Company Phone}": g(org, "company_phone"),
        "{Company Email}": g(org, "company_email"), "{Company Website}": g(org, "website"),
        "{Company Details}": g(org, "company_details"),
        "{Brand Color}": (getattr(org, "brand_primary_color", None) if org else None) or "#2563eb",
        "{Client Name}": g(client, "name"), "{Client Phone}": g(client, "phone"),
        "{Client Email}": g(client, "email"), "{Client Address}": g(client, "address"),
        "{Client Tax ID}": g(client, "tax_id"),
        "{Credit Note Number}": cn.number or "Draft", "{Credit Note Status}": (cn.status or "draft").title(),
        "{Credit Note Date}": _fmt_date(cn.issued_at or cn.created_at),
        "{Credit Note Reason}": cn.reason or "—",
        "{Credit Note Invoice}": inv.invoice_number if inv else "—",
        "{Credit Note Subtotal}": _money(cn.subtotal), "{Credit Note Tax}": _money(cn.tax_total),
        "{Credit Note Total}": _money(cn.total), "{Credit Note Total Spelled Out}": _spell_money(cn.total or 0),
        "{Credit Note Table}": _table_block(hdr, table_rows),
        "{Today Date}": _fmt_date(now_utc()), "{Current Date}": _fmt_date(now_utc()),
        "{Currency}": (org.currency_code if org else "") or "",
    }
    doc[_BRAND_KEY] = _brand_color(org)
    return doc, rows


@router.get("/render-credit-note/{cn_id}/{template_id}")
async def render_credit_note_document(
    cn_id: str, template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_credit_notes")),
):
    """Render a credit note through a customizable document template (doc_type='credit_note')."""
    from backend.models import CreditNote
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    cn = (await db.execute(select(CreditNote).where(CreditNote.id == cn_id, CreditNote.org_id == current.org_id)
                           .options(selectinload(CreditNote.lines)))).scalar_one_or_none()
    if not cn:
        raise HTTPException(404, "Credit note not found")
    doc, rows = await _resolve_credit_note(db, current.org_id, cn)
    body = await _expand_components(db, current.org_id, tpl.body_html)
    return {"html": await _render_offloop(_render, body, doc, rows), "name": tpl.name}


class CreditNoteBatchIn(BaseModel):
    template_id: str
    credit_note_ids: list[str] = []


@router.post("/render-credit-note-batch")
async def render_credit_note_batch(
    data: CreditNoteBatchIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_credit_notes")),
):
    """Print one or many credit notes through a template, one per page (same as invoices)."""
    from backend.models import CreditNote
    tpl = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.id == data.template_id, DocumentTemplate.org_id == current.org_id))).scalar_one_or_none()
    if not tpl:
        raise HTTPException(404, "Template not found")
    if not data.credit_note_ids:
        raise HTTPException(422, "Pick at least one credit note")
    notes = (await db.execute(select(CreditNote).where(
        CreditNote.id.in_(data.credit_note_ids), CreditNote.org_id == current.org_id)
        .options(selectinload(CreditNote.lines)))).scalars().all()
    if not notes:
        raise HTTPException(404, "No matching credit notes")
    body_tpl = await _expand_components(db, current.org_id, tpl.body_html)
    tiles = []
    for cn in notes:
        doc, rows = await _resolve_credit_note(db, current.org_id, cn)
        tiles.append(f"<div class='lbl'>{_render(body_tpl, doc, rows)}</div>")
    return {"html": _labels_html(tpl, tiles), "name": tpl.name, "count": len(tiles)}
