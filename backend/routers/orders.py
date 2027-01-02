import logging
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import and_, case, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.core import paging as _paging
from backend.db.database import get_db
from backend.services import bin_picks, locked_codes, multi_asset
from backend.services.currency import group_amount
from backend.services.dates import parse_dt, parse_wall_dt
from backend.models import (
    Client,
    DocumentSignature,
    Employee,
    Order,
    OrderComment,
    OrderLine,
    OrderStatus,
    OrderStatusLog,
    Organisation,
    StockMovement,
)
from backend.services import industry as _ind
from backend.services.auth import assert_perm, get_current_employee, has_perm, require_perm, record_scope
from backend.services.batching import names_by_id, rows_by
from backend.services.numbering import next_number
from backend.services.valuation import cost_or_blank
from backend.services.dates import now_utc, wall_now_for
from backend.services.quick_filters import QUICK_PATTERN
from backend.services.money import Pct, Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/orders", tags=["orders"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}


async def unique_order_code(db: AsyncSession) -> str:
    """Build 144ei — a scannable code that is unique across EVERY work order in the
    whole system, not just within one org (Orderry semantics). A 12-digit numeric
    (EAN-style) generated and checked against orders.barcode globally; retried on the
    rare collision. A DB-wide unique index on orders.barcode is the hard guarantee;
    this just avoids handing the caller a value that's already taken."""
    for _ in range(25):
        # 12 digits, first digit 2 so it never starts with 0 and stays EAN-13-friendly
        code = "2" + "".join(secrets.choice("0123456789") for _ in range(11))
        # skip_tenant_filter: barcodes are unique across every shop (uq_orders_barcode).
        exists = (await db.execute(select(Order.id).where(Order.barcode == code)
                                   .execution_options(skip_tenant_filter=True))).first()
        if not exists:
            return code
    # astronomically unlikely fallback: widen to 16 digits
    return "2" + "".join(secrets.choice("0123456789") for _ in range(15))


async def unique_public_token(db: AsyncSession) -> str:
    """144cu — a track-link token unique across EVERY order in the system, so a customer's
    public link can never collide with another order's. ~128 bits from secrets.token_urlsafe;
    checked against orders.public_token and retried on the (practically impossible) collision.
    A DB-wide unique index on orders.public_token is the hard guarantee."""
    for _ in range(25):
        tok = secrets.token_urlsafe(16)  # ~22 url-safe chars, fits the 40-char column
        # skip_tenant_filter: track-link tokens are unique across every shop's orders.
        exists = (await db.execute(select(Order.id).where(Order.public_token == tok)
                                   .execution_options(skip_tenant_filter=True))).first()
        if not exists:
            return tok
    return secrets.token_urlsafe(24)  # widen on the astronomically unlikely streak


# ── Schemas ──────────────────────────────────

# Line kind as the catalog/UI names it -> billing line_type. A custom line is billed as labour.
_LINE_TYPE_FROM_KIND = {"service": "labour", "custom": "labour", "product": "part"}


class LineIn(BaseModel):
    # labour|part|fee. Optional because the web "New work order" form only sends `kind`
    # (launch QA B1) — derived from kind in _fill_line_type below.
    line_type: Optional[str] = None
    order_item_id: Optional[str] = None             # several items per job: which item (null = whole job)
    description: str
    qty: Qty = 1.0
    unit_price: float = 0.0
    cost_price: float = 0.0
    kind: Optional[str] = None  # service|product|custom
    technician_id: Optional[str] = None
    work_share: Pct = 1.0
    booked_hours: float = 0.0                       # 144av #2 — flat-rate hrs billed
    co_technicians: Optional[list] = None           # 144av #3 — [{employee_id, share}]
    discount: float = 0.0
    discount_type: str = "pct"  # pct|fixed
    discount_paid_by: str = "client"  # client|company (company-paid keeps commissions whole)
    tax_id: Optional[str] = None
    tax_rate: Pct = 0.0
    tax_mode: str = "imposed"  # included|imposed
    warranty_days: Optional[int] = None    # None = take the catalog item's warranty (G2)
    ref_id: Optional[str] = None
    save_to_catalog: bool = False          # build 126: persist a custom line as a catalog item
    catalog_kind: Optional[str] = None     # service|product (when save_to_catalog)
    bundle_group_id: Optional[str] = None  # add this line INSIDE a kit already on the job
    catalog_sku: Optional[str] = Field(None, max_length=100)      # 3: product saved to the catalog
    catalog_barcode: Optional[str] = Field(None, max_length=100)
    bin_id: Optional[str] = None           # ii144c: take this product from this bin
    bins: Optional[list[bin_picks.BinPick]] = Field(None, max_length=200)   # or from several, a quantity each
    serial_number: Optional[str] = Field(None, max_length=120)   # ii144c: use this exact unit

    # Security phase 3: negative quantities/prices/discounts and >100% discounts used to
    # create phantom stock and zero/negative totals that slipped past every guard.
    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        if v is not None and v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("unit_price", "cost_price", "discount")
    @classmethod
    def _non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("Prices, costs and discounts can't be negative")
        return v

    # B-09: work share is a fraction of the line (0–1, i.e. 0–100%) and booked hours can't be
    # negative. Pct only bounded them to ±99,999, so a technician's own token could send a 510×
    # share and multiply their commission. Guard both the create and the patch paths.
    @field_validator("work_share")
    @classmethod
    def _share_fraction(cls, v):
        if v is not None and not (0 <= v <= 1):
            raise ValueError("Work share must be between 0 and 100%")
        return v

    @field_validator("booked_hours")
    @classmethod
    def _hours_non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("Booked hours can't be negative")
        return v

    @field_validator("discount_type")
    @classmethod
    def _known_discount_type(cls, v):
        if v is not None and v not in ("pct", "fixed"):
            raise ValueError("discount_type must be 'pct' or 'fixed'")
        return v

    @model_validator(mode="after")
    def _pct_at_most_100(self):
        if (self.discount_type or "pct") == "pct" and (self.discount or 0) > 100:
            raise ValueError("A percentage discount can't exceed 100%")
        return self

    @model_validator(mode="after")
    def _co_tech_shares_valid(self):
        for c in (self.co_technicians or []):
            if isinstance(c, dict) and c.get("share") is not None:
                try:
                    s = float(c["share"])
                except (TypeError, ValueError):
                    raise ValueError("Each co-technician share must be a number between 0 and 100%")
                if not (0 <= s <= 1):
                    raise ValueError("Each co-technician share must be between 0 and 100%")
        return self

    @model_validator(mode="after")
    def _fixed_within_line(self):
        # B3: an amount off can't be more than the line itself.
        if (self.discount_type or "pct") == "fixed" and \
                (self.discount or 0) > q2((self.qty or 0) * (self.unit_price or 0)) + 0.005:
            raise ValueError("A discount can't be more than the line's price")
        return self

    @model_validator(mode="after")
    def _fill_line_type(self):
        if not self.line_type:
            self.line_type = _LINE_TYPE_FROM_KIND.get((self.kind or "").lower())
            if not self.line_type:
                raise ValueError("line_type (labour|part|fee) or kind (service|product|custom) is required")
        return self

class NewCustomerIn(BaseModel):
    """Someone new, typed on the job: added to Contacts in the same transaction as the job. Beyond
    the first three, what the full contact form sends, named and checked as in ClientIn."""
    name: str = Field(min_length=1, max_length=200)
    phone: Optional[str] = Field(None, max_length=40)
    email: Optional[str] = Field(None, max_length=254)
    client_type: str = "person"
    addr_street: Optional[str] = None
    addr_city: Optional[str] = None
    addr_region: Optional[str] = None
    addr_postcode: Optional[str] = None
    addr_country: Optional[str] = None
    source: Optional[str] = None
    loyalty_tier: str = "standard"
    discount_card: Optional[str] = None
    notes: Optional[str] = None
    custom_data: Optional[dict] = None
    currency_code: Optional[str] = None
    add_key: Optional[str] = Field(None, max_length=80)     # NewClientIn

    @field_validator("name")
    @classmethod
    def _named(cls, v):
        if not v.strip():
            raise ValueError("Enter the customer's name")
        return v.strip()


class ItemFields(BaseModel):
    """What a form says about one item: one on file (device_id), or the details of a new one."""
    device_id: Optional[str] = None
    asset_serial: Optional[str] = None
    asset_imei: Optional[str] = None
    asset_vin: Optional[str] = None
    asset_hin: Optional[str] = None
    asset_generate: bool = False         # the item has no number of its own: give it a shop number (asset_serial, when already taken)
    asset_new_owner: bool = False        # the item on file changed hands: this job's client owns it now
    asset_brand: Optional[str] = None
    asset_image: Optional[str] = None   # 144dc: photo for the inline-created asset (data URL)
    asset_model: Optional[str] = None
    asset_type: Optional[str] = None
    asset_color: Optional[str] = None
    asset_condition: Optional[str] = None
    asset_group_id: Optional[str] = None
    asset_custom_data: Optional[dict] = None
    device_passcode: Optional[str] = None   # J3: the device's unlock code, stored encrypted on the device


class OrderIn(ItemFields):
    client_id: Optional[str] = None
    new_client: Optional[NewCustomerIn] = None     # instead of client_id
    template_key: Optional[str] = None   # industry template; defaults to the org's active one
    location_id: Optional[str] = None   # Build 144df: default to the org's first location if omitted
    complaint: Optional[str] = None
    priority: int = 0
    assigned_to_id: Optional[str] = None
    manager_id: Optional[str] = None   # 144cp: WO manager/owner (Orderry parity)
    scheduled_for: Optional[str] = None
    scheduled_to: Optional[str] = None
    due_at: Optional[str] = None   # gc144g3 — promised-by date/time set at intake (drives "overdue")
    duration_min: int = 60
    resource_id: Optional[str] = None
    type_id: Optional[str] = None
    custom_data: Optional[dict] = None
    intake_photos: Optional[List[str]] = None   # 144ak: media blob ids documenting condition at check-in
    is_estimate: bool = False
    currency_code: Optional[str] = None   # Build 122: per-document currency override
    lines: List[LineIn] = []
    checklist_template_ids: List[str] = Field(default_factory=list, max_length=20)   # put on the job as it is created

class PrepaidIn(BaseModel):
    """Money the customer pays while the job is being created."""
    amount: float = Field(gt=0)
    account_id: str = Field(min_length=1, max_length=64)
    method: Literal["cash", "cashless", "card"] = "cash"

    @field_validator("amount")
    @classmethod
    def _money(cls, v):
        from backend.services.money import check_money
        v = q2(check_money(v))
        if v <= 0:
            raise ValueError("The prepayment must be more than zero")
        return v


class MoreItemIn(ItemFields):
    """Another item on the same new job (several items per job)."""
    complaint: Optional[str] = Field(None, max_length=4000)


class NewOrderIn(OrderIn):
    """The app's own create form. The public API's create takes no money, so it keeps OrderIn."""
    prepayment: Optional[PrepaidIn] = None
    item_complaint: Optional[str] = Field(None, max_length=4000)    # what's wrong with the first item
    more_items: List[MoreItemIn] = Field(default_factory=list, max_length=200)     # the items after the first


class RescheduleIn(BaseModel):
    scheduled_for: Optional[str] = None
    scheduled_to: Optional[str] = None
    duration_min: Optional[int] = None
    assigned_to_id: Optional[str] = None
    resource_id: Optional[str] = None

class StatusChange(BaseModel):
    status: str
    note: Optional[str] = None
    reason: Optional[str] = Field(None, max_length=300)   # cancellation reason when moving into a dropped status
    # B11: a status that needs a comment can take it with the change, so the drawer can meet the gate.
    comment: Optional[str] = Field(None, max_length=5000)
    # B11: finishing a job that still owes money needs this, and finance access (a manager's call).
    allow_unpaid: bool = False

class CommentIn(BaseModel):
    body: str
    visible_to_client: Optional[bool] = None   # left out: the shop's default comment visibility

# ── Helpers ──────────────────────────────────

async def job_number(db, org_id: str, is_estimate: bool) -> str:
    """The next number for a new job or estimate. Estimates count on their own sequence (E-00001,
    Settings > Numbering), so creating one never makes the work-order numbers skip (QA F1)."""
    return await next_number(db, org_id, "estimate" if is_estimate else "order")


def _order_number(org_id: str, seq: int, is_estimate: bool = False) -> str:
    return f"{'E' if is_estimate else 'WO-'}{seq:05d}"

_NOT_LOADED = object()


async def _apply_client_discount(db, org_id: str, client_id, li, client=_NOT_LOADED, *, allowed_pts):
    """Orderry contact discounts: before pricing a line, apply the client's
    discount matrix — services vs materials, each a fixed percent OR a price
    type (personal price level). Manual discounts always win (never stomped).
    `client`: the customer already loaded (or None), so pricing many lines reads it once.
    `allowed_pts`: the price levels the person adding the line may use (None = all, rp01). A
    personal level outside them isn't applied: the line keeps the price it was given."""
    if not client_id or (getattr(li, "discount", 0) or 0) > 0:
        return
    if client is _NOT_LOADED:
        client = (await db.execute(select(Client).where(Client.id == client_id))).scalar_one_or_none()
    if not client:
        return
    if li.kind == "product":
        mode, value, ptid = client.disc_materials_mode, client.disc_materials_value, client.disc_materials_price_type_id
    elif li.kind == "service" or li.line_type == "labour":
        mode, value, ptid = client.disc_services_mode, client.disc_services_value, client.disc_services_price_type_id
    else:
        return
    if mode == "percent" and (value or 0) > 0:
        li.discount = value
        li.discount_type = "pct"
    elif mode == "price_type" and ptid and (allowed_pts is None or ptid in allowed_pts):
        from backend.routers.pricing import resolve_price_for
        price = await resolve_price_for(db, org_id,
                                        kind=("product" if li.kind == "product" else "service"),
                                        ref_id=li.ref_id, price_type_id=ptid, qty=(li.qty or 1))
        if price is not None:
            li.unit_price = price


def _calc_line(line: "LineIn") -> float:
    """Orderry calc chain: base price -> discount -> tax.
    Discount can be percent or fixed. Tax can be imposed (added on top) or
    included (already in the price, so total is unchanged — extracted for reporting)."""
    base = line.qty * line.unit_price
    dtype = getattr(line, "discount_type", "pct")
    if dtype == "fixed":
        after_discount = max(base - line.discount, 0)
    else:
        # B3: clamped, so no path (old rows, imports) can turn a discount into a negative job.
        after_discount = base * (1 - min(max(line.discount or 0, 0), 100) / 100)
    mode = getattr(line, "tax_mode", "imposed")
    if mode == "included":
        # price already contains tax; customer total does not change
        return q2(after_discount)
    return q2(after_discount * (1 + line.tax_rate / 100))


async def _auto_apply_tax(db, org_id: str, data: "LineIn", location_id: str | None = None) -> None:
    """When a line has no explicit tax, apply the org's default tax stack for the
    Tickets&Sales family (honouring product/category exceptions and location-scoped
    taxes for the order's location). Stamps a single effective rate/mode onto the
    line so existing per-line math keeps working — which can't represent a stack
    that mixes included and imposed taxes, so that combination is refused."""
    if data.tax_id or (data.tax_rate or 0):
        return
    try:
        from backend.services.tax import resolve_taxes
    except Exception:
        return
    item_type = "product" if data.kind == "product" else ("service" if (data.kind == "service" or data.line_type == "labour") else None)
    res = await resolve_taxes(db, org_id, doc_family="tickets_sales", net_amount=100.0,
                              item_type=item_type, item_id=data.ref_id, location_id=location_id)
    if res.get("exempt"):
        data.tax_rate, data.tax_mode = 0.0, "imposed"
        return
    taxes = res.get("taxes") or []
    if taxes:
        modes = {t["mode"] for t in taxes}
        if len(modes) > 1:
            names = ", ".join(f"{t['name']} ({t['mode']})" for t in taxes)
            raise HTTPException(422, f"The default tax stack mixes included and imposed taxes ({names}), "
                                     f"which can't be applied to one line. Set every tax in the stack "
                                     f"to the same mode, or set the line's tax explicitly.")
        # single-rate stamp: sum rates of the resolved stack (all share one mode)
        data.tax_rate = q4(sum(t["rate"] or 0 for t in taxes))
        data.tax_mode = taxes[0]["mode"]
        data.tax_id = taxes[0]["tax_id"]


def _line_tax_amount(line: "LineIn") -> float:
    """The tax portion of a line, for the invoice totals block."""
    base = line.qty * line.unit_price
    dtype = getattr(line, "discount_type", "pct")
    after_discount = max(base - line.discount, 0) if dtype == "fixed" else base * (1 - line.discount / 100)
    rate = line.tax_rate / 100
    if getattr(line, "tax_mode", "imposed") == "included":
        # extract: tax = net - net/(1+rate)
        return q2(after_discount - after_discount / (1 + rate)) if rate else 0.0
    return q2(after_discount * rate)

def order_tax(lines) -> float:
    """Launch B4: the tax inside an order's total (imposed tax added on top plus VAT contained in
    VAT-inclusive prices), stored on Order.tax so invoices, the PDF and reports can show it."""
    from backend.services.tax import line_tax
    return q2(sum(line_tax(qty=l.qty, unit_price=l.unit_price, discount=l.discount,
                           discount_type=getattr(l, "discount_type", None), tax_rate=l.tax_rate,
                           tax_mode=getattr(l, "tax_mode", None)) for l in lines))


def _order_totals(lines: list[OrderLine]):
    labour = sum(l.total for l in lines if l.line_type == "labour")
    parts = sum(l.total for l in lines if l.line_type == "part")
    fees = sum(l.total for l in lines if l.line_type == "fee")
    return labour, parts, fees, labour + parts + fees

def _intake_photos_payload(o: Order) -> list:
    """144dg — intake photos with their marked-up copy (if any). The original id/url is always the
    check-in shot; marked_id/url is the annotated derivative. Original is never replaced."""
    mk = getattr(o, "intake_markups", None) or {}
    labels = getattr(o, "intake_photo_labels", None) or {}
    out = []
    for b in (getattr(o, "intake_photos", None) or []):
        row = {"id": b, "url": f"/api/media/{b}", "label": labels.get(b)}
        m = mk.get(b)
        if m:
            row["marked_id"] = m
            row["marked_url"] = f"/api/media/{m}"
        out.append(row)
    return out


def _serialize_order_scalars(o: Order, now_wall: Optional[datetime] = None) -> dict:
    """Every field of a work order except its lines, comments and status history. `now_wall` is
    "now" on the job's branch clock (dates.wall_now_for), the clock due_at is kept in."""
    return {
        "id": o.id,
        "order_number": o.order_number,
        "location_id": o.location_id,       # ii144c: which location's bins a product line can come from
        "status": o.status,
        "updated_at": order_version(o),   # WO-03: echo it back in If-Match on header edits
        "cancel_reason": getattr(o, "cancel_reason", None),
        # P3-06: where the customer came from (copied in, never overwritten automatically)
        "marketing": {"source": o.source or None, "campaign": o.campaign, "medium": o.medium},
        "written_off": float(getattr(o, "written_off", 0) or 0),
        "continued_from_order_id": getattr(o, "continued_from_order_id", None),
        "priority": o.priority,
        "complaint": o.complaint,
        "diagnosis": o.diagnosis,
        "tech_notes": getattr(o, "tech_notes", None),
        "conclusion": getattr(o, "conclusion", None),
        "labour_total": o.labour_total,
        "parts_total": o.parts_total,
        "total": o.total,
        "tax": float(o.tax or 0),            # B4: the tax inside/added to total, as stored
        "prepayment_total": getattr(o, "prepayment_total", 0.0) or 0.0,
        "deposit_amount": getattr(o, "deposit_amount", 0.0) or 0.0,
        "currency_code": o.currency_code,      # Build 122: display currency + snapshot rate
        "fx_rate": o.fx_rate,
        "warranty_until": o.warranty_until.isoformat() if o.warranty_until else None,
        "scheduled_for": o.scheduled_for.isoformat() if o.scheduled_for else None,
        "scheduled_to": o.scheduled_to.isoformat() if o.scheduled_to else None,
        "resource_id": o.resource_id,
        "barcode": o.barcode,
        "due_at": o.due_at.isoformat() if o.due_at else None,
        "overdue_by_date": bool(o.due_at and not o.closed_at and now_wall and o.due_at < now_wall),
        "status_entered_at": o.status_entered_at.isoformat() if o.status_entered_at else None,
        "is_estimate": o.is_estimate,
        "estimate_approved_at": o.estimate_approved_at.isoformat() if o.estimate_approved_at else None,
        # E5 — estimate terms and the customer's answer
        "estimate_valid_until": o.estimate_valid_until.isoformat() if getattr(o, "estimate_valid_until", None) else None,
        "estimate_revision": getattr(o, "estimate_revision", None) or 1,
        "estimate_shared_revision": getattr(o, "estimate_shared_revision", None),   # the version the customer was given
        "estimate_decline_reason": getattr(o, "estimate_decline_reason", None),
        "converted_order_id": o.converted_order_id,
        "converted_from_id": o.converted_from_id,
        "duration_min": o.duration_min,
        "type_id": o.type_id,
        "template_key": getattr(o, "template_key", None),
        "custom_data": o.custom_data or {},
        "intake_photos": _intake_photos_payload(o),
        "client_msg_unread": getattr(o, "client_msg_unread", 0) or 0,
        "rec_unread": getattr(o, "rec_unread", 0) or 0,
        "public_token": o.public_token,
        "signed": bool(getattr(o, "signature", None)),   # customer signature captured (Go shows it)
        "created_at": o.created_at.isoformat(),
        "closed_at": o.closed_at.isoformat() if o.closed_at else None,
        "client": {"id": o.client.id, "name": o.client.name, "phone": o.client.phone, "email": o.client.email,
                   "balance": float(getattr(o.client, "balance", 0) or 0),
                   "watch_out": getattr(o.client, "watch_out", None)} if o.client else None,
        "assigned_to": {"id": o.assigned_to.id, "name": o.assigned_to.name} if o.assigned_to else None,
        "assigned_to_id": o.assigned_to_id,
        "manager": {"id": o.manager.id, "name": o.manager.name} if getattr(o, "manager", None) else None,
        "manager_id": getattr(o, "manager_id", None),
        "device": None,
    }


def _asset_custom(cd):
    from backend.routers.assets import public_custom
    return public_custom(cd)


def _asset_has_passcode(d) -> bool:
    from backend.routers.assets import has_passcode
    return has_passcode(d)


def _serialize_order(o: Order, now_wall: Optional[datetime] = None) -> dict:
    row = _serialize_order_scalars(o, now_wall)
    row.update({
        "signature": o.signature,   # J1: the drawer shows the in-shop signature (detail view only)
        "device": {"id": o.device.id, "brand": o.device.brand, "model": o.device.model, "serial": o.device.serial, "imei": o.device.imei, "vin": o.device.vin, "hin": o.device.hin, "is_generated_serial": bool(o.device.is_generated_serial), "asset_type": o.device.asset_type, "template_key": getattr(o.device, "template_key", None), "asset_label": _ind.asset_label(getattr(o.device, "template_key", None)), "image_data": getattr(o.device, "image_data", None), "watch_out": getattr(o.device, "watch_out", None), "custom_data": _asset_custom(o.device.custom_data), "has_passcode": _asset_has_passcode(o.device), **_ind.number_note(o.device.template_key)} if o.device else None,
        "lines": [{"id": l.id, "line_type": l.line_type, "kind": l.kind, "description": l.description,
                   "qty": l.qty, "unit_price": l.unit_price, "cost_price": l.cost_price,
                   "discount": l.discount, "discount_type": l.discount_type, "discount_paid_by": l.discount_paid_by,
                   "membership_id": getattr(l, "membership_id", None),
                   "tax_rate": l.tax_rate, "tax_mode": l.tax_mode, "technician_id": l.technician_id,
                   "work_share": getattr(l, "work_share", 1.0), "booked_hours": getattr(l, "booked_hours", 0) or 0, "warranty_days": l.warranty_days or 0,
                   "co_technicians": getattr(l, "co_technicians", None) or [],
                   "pending_stock": l.pending_stock or 0, "ref_id": l.ref_id, "total": l.total,
                   "order_item_id": getattr(l, "order_item_id", None),
                   "bundle_group_id": l.bundle_group_id, "bundle_name": l.bundle_name,
                   "bundle_print_mode": l.bundle_print_mode, "bundle_price_locked": l.bundle_price_locked,
                   "bundle_qty": l.bundle_qty} for l in o.lines],
        "comments": [{"id": c.id, "body": c.body, "visible_to_client": c.visible_to_client,
                      "created_at": c.created_at.isoformat()} for c in o.comments],
        "status_logs": [{"from": s.from_status, "to": s.to_status, "at": s.changed_at.isoformat(),
                         "note": s.note} for s in o.status_logs],
    })
    return row

# ── Routes ───────────────────────────────────

# Work-order list paging. Old clients asked for limit=1000 and paginated in the browser; a
# request above the page ceiling is clamped (not 422'd) so a cached bundle keeps working, and
# `total` tells it there is more. The validation bound still rejects absurd values.
ORDER_PAGE_MAX = 200
BOARD_COLUMN_MAX = 200


def _created_edge(value: str, field: str, tz, *, end: bool):
    """RPT-07: a date-only created_from/created_to is a whole shop day, as in every report (it was
    00:00 UTC, so created_to=2026-11-03 returned nothing from the 3rd). A value with a time is
    taken as given."""
    from backend.services.dates import report_edge
    at = parse_dt(value, field)               # validates (422 on a malformed value)
    if tz is not None and len(str(value).strip()) == 10:
        return report_edge(str(value).strip(), tz, end=end)
    return at


def _apply_order_filters(q, org_id: str, *, status=None, location_id=None, search=None,
                         type_id=None, assigned_to_id=None, priority=None, priority_min=None,
                         client_id=None, brand=None, model=None, is_estimate=None,
                         created_from=None, created_to=None, include_archived=False,
                         scheduled=None, tz=None, quick=(), closed_from=None, closed_to=None):
    """The work-order list filters, shared by the list, its facet counts and the board, so a
    total always counts exactly the rows the filters select. Device/client filters use
    subqueries (not joins) so rows never duplicate and the count stays a plain count."""
    from backend.models import Device
    if quick:                                 # services/quick_filters.conditions
        q = q.where(*quick)
    if is_estimate is not None:
        q = q.where(Order.is_estimate == is_estimate)
    if not include_archived:
        q = q.where(Order.archived == False)  # noqa: E712
    if status:
        statuses = [s for s in status.split(",") if s]
        if len(statuses) == 1:
            q = q.where(Order.status == statuses[0])
        elif statuses:
            q = q.where(Order.status.in_(statuses))
    if location_id:
        q = q.where(Order.location_id == location_id)
    if type_id:
        q = q.where(Order.type_id == type_id)
    if assigned_to_id == "__none":
        q = q.where(Order.assigned_to_id.is_(None))
    elif assigned_to_id:
        q = q.where(Order.assigned_to_id == assigned_to_id)
    if priority is not None:
        q = q.where(Order.priority == priority)
    if priority_min is not None:
        q = q.where(Order.priority >= priority_min)
    if client_id == "__none":
        q = q.where(Order.client_id.is_(None))
    elif client_id:
        q = q.where(Order.client_id == client_id)
    if scheduled == "yes":
        q = q.where(Order.scheduled_for.is_not(None))
    elif scheduled == "no":
        q = q.where(Order.scheduled_for.is_(None))
    if brand or model:
        dq = select(Device.id).where(Device.org_id == org_id)
        if brand:
            dq = dq.where(Device.brand.icontains(brand))
        if model:
            dq = dq.where(Device.model.icontains(model))
        q = q.where(Order.device_id.in_(dq))
    if created_from:
        q = q.where(Order.created_at >= _created_edge(created_from, "created_from", tz, end=False))
    if created_to:
        q = q.where(Order.created_at <= _created_edge(created_to, "created_to", tz, end=True))
    if closed_from:
        q = q.where(Order.closed_at >= _created_edge(closed_from, "closed_from", tz, end=False))
    if closed_to:
        q = q.where(Order.closed_at <= _created_edge(closed_to, "closed_to", tz, end=True))
    s = " ".join((search or "").split())
    if s:
        q = q.where(_order_search_clause(s, org_id))
    return q


def _order_search_clause(s: str, org_id: str):
    """One search box: the job number (with or without its prefix, separators or zero padding),
    the client's name (every word, any order, any case — or the company they're billed to),
    the client's phone however it's typed, or the asset (brand, model, serial, IMEI, VIN, HIN).
    Every subquery is pinned to the shop, so another shop's clients or assets never match.

    Shape: `orders.id IN (<jobs by number> UNION <jobs of matching clients> UNION <jobs on
    matching assets>)`, and each client/asset set is itself a UNION of one-condition selects.
    Each branch then filters a single table on a single expression, which Postgres answers from
    the srch01 trigram indexes; the equivalent OR of IN-subqueries can't use them, so every
    search used to filter all of the shop's jobs, clients and assets row by row."""
    from sqlalchemy import union
    from sqlalchemy.orm import aliased

    from backend.models import Device
    from backend.services import search_match as sm
    # A short bare number ("12", "#3") is a job number: matching it inside serials, VINs or
    # phones too would bury the job under every asset that happens to contain those digits.
    num = sm.number_match(Order.order_number, s)
    if num is not None and re.fullmatch(r"#?\s*\d{1,3}", s.strip()):
        return num
    job = aliased(Order)       # the subqueries' own orders: never correlated with the outer query
    jobs = []
    if num is not None:
        jobs.append(select(job.id).where(job.org_id == org_id, sm.number_match(job.order_number, s)))

    named = aliased(Client)
    name_ids = select(named.id).where(named.org_id == org_id, sm.words_match(named.name, s))
    clients = [name_ids,
               # people billed to a matching company
               select(Client.id).where(Client.org_id == org_id, Client.payer_id.in_(name_ids))]
    phone = sm.phone_match(Client.phone, s)
    if phone is not None:
        clients.append(select(Client.id).where(Client.org_id == org_id, phone))
    jobs.append(select(job.id).where(job.org_id == org_id, job.client_id.in_(union(*clients))))

    # The asset: brand/model, or any of its identifiers (serial, IMEI, VIN, HIN) with spaces,
    # dashes and case ignored.
    conds = [Device.brand.icontains(s, autoescape=True), Device.model.icontains(s, autoescape=True)]
    for col in (Device.serial, Device.imei, Device.vin, Device.hin):
        code = sm.code_match(col, s)
        if code is not None:
            conds.append(code)
    from backend.db import asset_numbers
    old = asset_numbers.matches(org_id, s, old_only=True)      # numbers it used to have
    if old is not None:
        conds.append(old)
    devices = union(*[select(Device.id).where(Device.org_id == org_id, c) for c in conds])
    jobs.append(select(job.id).where(job.org_id == org_id, job.device_id.in_(devices)))
    return Order.id.in_(union(*jobs))


def _device_image_url(device_id: Optional[str], has_image: bool) -> Optional[str]:
    return f"/api/assets/{device_id}/image" if (device_id and has_image) else None


def _serialize_order_row(o: Order, has_image: bool, now_wall: Optional[datetime] = None) -> dict:
    """List-row shape: every scalar field of the detail serializer, but no lines, comments or
    status history, and the asset photo as a URL instead of inline base64. The drawer loads
    GET /orders/{id} for the full record."""
    row = _serialize_order_scalars(o, now_wall)
    if o.device:
        d = o.device
        row["device"] = {"id": d.id, "brand": d.brand, "model": d.model, "serial": d.serial,
                         "imei": d.imei, "vin": d.vin, "hin": d.hin, "asset_type": d.asset_type,
                         "asset_label": _ind.asset_label(getattr(d, "template_key", None)),
                         "image_url": _device_image_url(d.id, has_image),
                         "watch_out": getattr(d, "watch_out", None),
                         "custom_data": _asset_custom(d.custom_data)}
    return row


def _hide_client_contact(row: dict) -> dict:
    """Without "View the contact info" a job names its customer but not how to reach them or what
    they owe (the contact screen's rule, clients.HIDDEN_WITHOUT_INFO)."""
    if row.get("client"):
        row["client"] = {**row["client"], "phone": None, "email": None, "balance": None}
        row["client_info_hidden"] = True
    return row


def _hide_customer_money(row: dict) -> dict:
    """Without "View prices" a job says nothing of what its customer owes, has in credit or prepaid."""
    if row.get("client"):
        row["client"] = {**row["client"], "balance": None}
    row["prepayment_total"] = None
    return row


async def _devices_with_images(db, device_ids) -> set:
    """Which of these devices carry a photo — one query, without reading the photo bytes."""
    from backend.models import Device
    ids = [i for i in set(device_ids) if i]
    if not ids:
        return set()
    return set((await db.execute(select(Device.id).where(
        Device.id.in_(ids), Device.image_data.is_not(None), Device.image_data != ""))).scalars().all())


def _order_list_options():
    from sqlalchemy.orm import defer

    from backend.models import Device
    return (selectinload(Order.client), selectinload(Order.device).options(defer(Device.image_data)),
            selectinload(Order.assigned_to), selectinload(Order.manager))


@router.get("/quick-counts")
async def quick_counts(location_id: Optional[str] = None, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(get_current_employee)):
    """The figures on the quick filters above the list; each counts exactly what `quick=` selects."""
    from backend.services import quick_filters, scoping
    return await quick_filters.counts(db, current, await scoping.role_for(db, current), location_id)


async def _quick(db, current, quick: Optional[str]) -> list:
    from backend.services import quick_filters
    if quick == "owed" and not await quick_filters.may_see_owed(db, current):
        raise HTTPException(403, quick_filters.OWED_DENIED)
    if quick == "messages" and not await has_perm(db, current, "can_view_chats"):
        raise HTTPException(403, quick_filters.MESSAGES_DENIED)
    return await quick_filters.conditions(db, current.org_id, quick)


async def _stage_conds(db, org_id: str, group: Optional[str], finished) -> list:
    """`group=` (the stages Home counts) and, for a closing-day window, finished jobs only: work
    orders that weren't dropped, the rule of Home's Jobs finished and the Work orders closed report."""
    from backend.services import quick_filters, revenue
    groups = quick_filters.parse_groups(group)
    conds = quick_filters.in_groups(org_id, groups) if groups else []
    if finished:
        conds.append(Order.is_estimate == False)  # noqa: E712
        if "dropped" not in groups:
            conds.append(Order.status.not_in(sorted(await revenue.dropped_keys(db, org_id)) or [""]))
    return conds


@router.get("")
async def list_orders(
    status: Optional[str] = None,
    location_id: Optional[str] = None,
    search: Optional[str] = None,
    q: Optional[str] = None,                  # alias of search (global search box sends q=)
    type_id: Optional[str] = None,
    assigned_to_id: Optional[str] = None,     # "__none" = unassigned
    priority: Optional[int] = Query(None, ge=0, le=9),   # X4: a real range, not any 64-bit int
    priority_min: Optional[int] = Query(None, ge=0, le=9),   # 1 = urgent or VIP
    scheduled: Optional[str] = Query(None, pattern="^(yes|no)$"),
    client_id: Optional[str] = None,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    is_estimate: Optional[bool] = None,   # Build 144di: None = unified list (both)
    created_from: Optional[str] = None,
    created_to: Optional[str] = None,
    closed_from: Optional[str] = None,        # finished in this window: dropped jobs left out
    closed_to: Optional[str] = None,
    group: Optional[str] = Query(None, max_length=100),      # stage(s): new, in_progress, pending, ready, closed, dropped
    include_archived: bool = False,
    facets: bool = False,                     # also return status counts + assignees for the toolbar
    quick: Optional[str] = Query(None, pattern=QUICK_PATTERN),
    open_first: bool = False,                 # open jobs (closed_at unset) before closed, then newest first
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    limit = min(limit, ORDER_PAGE_MAX)
    from backend.services import scoping
    role = await scoping.role_for(db, current)
    flt = dict(location_id=location_id, search=search or q, type_id=type_id,
               assigned_to_id=assigned_to_id, priority=priority, priority_min=priority_min,
               client_id=client_id, brand=brand, model=model, is_estimate=is_estimate,
               created_from=created_from, created_to=created_to,
               include_archived=include_archived, scheduled=scheduled,
               closed_from=closed_from, closed_to=closed_to,
               quick=[*await _quick(db, current, quick),
                      *await _stage_conds(db, current.org_id, group, closed_from or closed_to)])
    if created_from or created_to or closed_from or closed_to:
        from backend.services.dates import shop_tzname
        # a branch's list is read on the branch's own clock, as its reports are
        flt["tz"] = await shop_tzname(db, current.org_id, location_id)

    def scoped(base):
        return scoping.scope_orders(base.where(Order.org_id == current.org_id), role, current)

    base = _apply_order_filters(scoped(select(Order)), current.org_id, status=status, **flt)
    # open_first: quick add's job link wants the job on the bench, not the client's closed history
    first = (case((Order.closed_at.is_(None), 0), else_=1),) if open_first else ()
    orders = (await db.execute(base.options(*_order_list_options())
                               .order_by(*first, Order.created_at.desc(), Order.id.desc())
                               .offset(skip).limit(limit))).scalars().all()
    # total = rows matching the same filters + record scope (it used to count the whole org)
    total = (await db.execute(_apply_order_filters(
        scoped(select(func.count(Order.id))), current.org_id, status=status, **flt))).scalar() or 0
    # Build 144ds — invoice status per order for the list column (batched, no N+1).
    from backend.models import Invoice as _Inv
    oids = [o.id for o in orders]
    inv_status: dict = {}
    if oids:
        for iid, ist, ipaid, itot in (await db.execute(select(
                _Inv.order_id, _Inv.status, _Inv.amount_paid, _Inv.total).where(
                _Inv.order_id.in_(oids)))).all():
            # collapse to the "most settled" status seen for the order
            cur = inv_status.get(iid)
            rank = {"paid": 3, "issued": 2, "draft": 1}
            s = "paid" if (itot and ipaid >= itot) else (ist or "draft")
            if cur is None or rank.get(s, 0) > rank.get(cur, 0):
                inv_status[iid] = s
    # 144de — checklists_pending per order for the amber list-row dot (batched, no N+1).
    pending_cl: set = set()
    if oids:
        from backend.models import OrderChecklistItem as _OCI
        for (oid,) in (await db.execute(select(_OCI.order_id).where(
                _OCI.order_id.in_(oids), _OCI.required == True, _OCI.done == False))).all():  # noqa: E712
            pending_cl.add(oid)
    with_img = await _devices_with_images(db, [o.device_id for o in orders])
    wall_now = await wall_now_for(db, current.org_id)
    show_info = await has_perm(db, current, "can_view_client_info")
    show_money = await has_perm(db, current, "can_view_item_prices")
    owed = {}
    if quick == "owed":
        from backend.services.quick_filters import owed_by_order
        owed = await owed_by_order(db, current.org_id, oids)
    items = []
    for o in orders:
        row = _serialize_order_row(o, o.device_id in with_img, wall_now(o.location_id))
        if owed:
            row["owed"] = owed.get(o.id)
        row["invoice_status"] = inv_status.get(o.id)  # None = not invoiced
        row["checklists_pending"] = o.id in pending_cl
        if not show_money:
            _hide_customer_money(row)
        items.append(row if show_info else _hide_client_contact(row))
    out = {"total": total, "items": items, "skip": skip, "limit": limit}
    if facets:
        out.update(await _order_facets(db, current, role, status, flt))
    if (search or q) and not skip:
        # Go pilot: how the counter looks jobs up — the kind of search, never its text
        from backend.services import pilot
        await pilot.record_lookup(db, current, via="search", by=pilot.classify_query(search or q),
                                  surface="orders_list" if search else "search_box",
                                  order_id=items[0]["id"] if total == 1 else None,
                                  matched=total > 0, collapse=True)
    return out


async def _order_facets(db, current, role, status, flt) -> dict:
    """Toolbar numbers for the paged list: per-status counts under every filter except status,
    the assignees present, and open work orders — all aggregates, no rows loaded."""
    from backend.services import scoping

    def scoped(base):
        return scoping.scope_orders(base.where(Order.org_id == current.org_id), role, current)

    counts = dict((await db.execute(_apply_order_filters(
        scoped(select(Order.status, func.count(Order.id))), current.org_id, **flt)
        .group_by(Order.status))).all())
    people = (await db.execute(
        scoped(select(Employee.id, Employee.name).select_from(Order)
               .join(Employee, Order.assigned_to_id == Employee.id))
        .where(Order.archived == False).distinct())).all()  # noqa: E712
    closed_keys = select(OrderStatus.key).where(
        OrderStatus.org_id == current.org_id, OrderStatus.record_type == "work_order",
        OrderStatus.status_group.in_(("closed", "dropped")))
    open_jobs = (await db.execute(scoped(select(func.count(Order.id))).where(
        Order.archived == False, Order.is_estimate == False,  # noqa: E712
        Order.status.not_in(closed_keys)))).scalar() or 0
    return {"status_counts": counts,
            "assignees": sorted(({"id": i, "name": n} for i, n in people), key=lambda a: (a["name"] or "").lower()),
            "open_jobs": open_jobs}


BulkAction = Literal["set_status", "assign", "set_priority", "create_invoice", "group_invoice", "archive", "restore"]


class BulkActionIn(BaseModel):
    order_ids: List[str] = Field(max_length=500)    # F5: the bulk cap (services/bulk_log.MAX_IDS)
    action: BulkAction     # F5: anything else is refused (422) before a job is touched
    value: Optional[str] = None
    reason: Optional[str] = None   # 144-G: archive reason; also the cancellation reason for set_status
    refund: bool = True            # 144-G: refund payments when bulk-archiving
    silent: bool = False           # P2-02: change without messaging customers, this run only
    confirm_count: Optional[int] = None   # P2-03: archiving more than 50 needs the count typed back


async def _assert_bulk_perm(db, current, action: str) -> None:
    """The rights of a bulk action: the same as doing it to one job, no new ones. Undo of a run
    checks the same rights as the run itself."""
    perm = {"assign": "can_assign_staff", "create_invoice": "can_create_invoices",
            "group_invoice": "can_create_invoices", "set_priority": "can_create_tickets"}.get(action)
    if perm:
        await assert_perm(db, current, perm)
    if action in ("archive", "restore"):
        # F2: the same right as archiving or restoring one job. The hand-rolled role check here
        # skipped anyone with no role, so a role-less invitee could bring deleted jobs back.
        await assert_perm(db, current, "can_delete_orders")
        if action == "archive":
            await assert_perm(db, current, "can_delete_tickets")


async def _bulk_value_label(db, current, data) -> Optional[str]:
    """Check the bulk action's value up front (F3) and return it in words."""
    if data.action == "set_status":
        if not data.value:
            raise HTTPException(400, "set_status requires a target status")
        # Reject arbitrary strings: the target must be a real, active status for THIS org
        # (or one of the built-in terminal keys the single path also accepts).
        from backend.models import OrderStatus as _OS
        _valid = dict((await db.execute(select(_OS.key, _OS.name).where(
            _OS.org_id == current.org_id, _OS.active == True,  # noqa: E712
            _OS.record_type.in_(("work_order", "estimate"))))).all())
        if data.value not in _valid and data.value not in ("new", "done", "closed", "delivered"):
            raise HTTPException(400, f"Unknown status '{data.value}'")
        return _valid.get(data.value) or data.value
    if data.action == "set_priority":
        if data.value not in ("0", "1", "2"):
            raise HTTPException(422, "Priority must be 0 (normal), 1 (high) or 2 (urgent, same day)")
        return PRIORITY_NAMES[int(data.value)]
    if data.action == "assign":
        await _assert_listed(db, current.org_id, data.value, "display_in_assignees", "Assignee")
        return (await db.execute(select(Employee.name).where(Employee.id == data.value))).scalar() \
            if data.value else None
    return None


def _confirm_count_error(n: int) -> HTTPException:
    return HTTPException(422, {"code": "confirm_count", "count": n,
                               "message": f"Type {n} to confirm archiving {n} work orders."})


@router.post("/bulk/preview")
async def bulk_preview(
    data: BulkActionIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """P2-02: the dry run of a bulk action. Same rights and checks as the run, nothing changes:
    how many jobs will change, which are skipped and why, and what the change sets off through
    the notification rules ("This will text 38 customers")."""
    if not data.order_ids:
        raise HTTPException(400, "No orders selected")
    ids = list(dict.fromkeys(data.order_ids))
    await _assert_bulk_perm(db, current, data.action)
    label = await _bulk_value_label(db, current, data)
    return await _dry_run(db, current, data, ids, label)


async def _dry_run(db, current, data, ids, label) -> dict:
    """The preview's checks, read-only: shared by the preview route and the run's own record.

    Each job meets the gates the run will: a status change runs _apply_status_change(check_only)
    inside a savepoint that is always rolled back (transition rights, closing rights, money owed,
    required comment, checklist, pending stock write-off…), and an archive runs _archive_checks
    (credit notes, a card-reader charge, card money to refund on the reader, payments without a
    refund). Only the jobs that pass count towards the messages it sets off."""
    from backend.services import bulk_runs as _br
    from backend.services import scoping as _scoping
    opts = [selectinload(Order.client)]
    if data.action == "set_status":
        opts += [selectinload(Order.device), selectinload(Order.assigned_to),
                 selectinload(Order.manager), selectinload(Order.lines)]
        await _seed_pipelines_first(db, current.org_id)
    loaded = {o.id: o for o in (await db.execute(
        select(Order).where(Order.id.in_(ids), Order.org_id == current.org_id).options(*opts))).scalars().all()}
    skipped, changing = [], []
    refund_total, refund_jobs = 0.0, 0
    for oid in ids:
        o = loaded.get(oid)
        if o is None or not await _scoping.can_view_order(db, current, o):
            skipped.append({"id": oid, "reason": "Order not found"})
            continue
        why = _br.already(o, data.action, data.value, label)
        if why is None and data.action in ("assign", "set_priority"):
            try:
                await _guard_editable(db, o, current)
            except HTTPException as e:
                why = _http_reason(e)
        if why is None and data.action == "set_status":
            why = "Archived: restore it first" if o.archived else await _status_refusal(db, current, o, data)
        if why is None and data.action == "archive":
            try:
                _pays, net = await _archive_checks(db, current, o, data.refund)
            except HTTPException as e:
                why = _http_reason(e)
            else:
                if data.refund and net > 0:
                    refund_total, refund_jobs = q2(refund_total + net), refund_jobs + 1
        if why is None and data.action in ("create_invoice", "group_invoice"):
            from backend.services.invoice_money import not_invoiceable
            why = await not_invoiceable(db, o)
            if why is None and data.action == "group_invoice" and not o.client_id:
                why = "No customer on this job to group by"
        if why:
            skipped.append({"id": oid, "reason": why})
        else:
            changing.append(o)
    if data.action == "set_status" and changing:
        # the rolled-back savepoints expired what they touched: read the passing jobs afresh
        fresh = {o.id: o for o in (await db.execute(
            select(Order).where(Order.id.in_([o.id for o in changing]))
            .options(selectinload(Order.client)).execution_options(populate_existing=True))).scalars().all()}
        changing = [fresh[o.id] for o in changing if o.id in fresh]
    messages = await _br.predict_messages(db, current.org_id, changing, data.action, data.value)
    if data.silent:
        messages = {**messages, "suppressed": True,
                    "text": "No customer messages will be sent." if messages["customers"] else ""}
    refund = None
    if refund_total > 0:
        # Money given back can't be taken back by undo (no undo for money), so the run says so.
        fmt = await _org_fmt(db, current.org_id)
        refund = {"amount": refund_total, "jobs": refund_jobs,
                  "text": f"This will refund {fmt(refund_total)} on {refund_jobs} "
                          f"job{'' if refund_jobs == 1 else 's'}. Undo won't reverse refunds"}
    return {"action": data.action, "label": label, "total": len(ids), "will_change": len(changing),
            "skipped": skipped, "skipped_by_reason": _br.by_reason(skipped),
            "summary": _br.summary(len(changing), skipped), "messages": messages, "refund": refund,
            "undoable": data.action in _br.UNDOABLE and refund is None,
            "needs_confirm_count": _br.needs_confirm_count(data.action, len(ids))}


class _DryRunPassed(Exception):
    """Ends a check-only savepoint by rolling it back once the gates have passed."""


async def _status_refusal(db, current, order, data) -> Optional[str]:
    """Why the run's status change would be refused on this job, or None. The check runs every
    gate of the real change in a savepoint that is always rolled back (the check bills running
    timers and takes row locks, as the real close would): nothing it touches is kept."""
    oid = order.id     # the rollback expires the order
    try:
        async with db.begin_nested():
            await _apply_status_change(db, current, order, data.value, note="Bulk update",
                                       reason=data.reason, check_only=True)
            raise _DryRunPassed()
    except _DryRunPassed:
        return None
    except HTTPException as e:
        return _http_reason(e)
    except Exception:  # noqa: BLE001 — one job that can't be checked must not sink the preview
        logging.getLogger("tekly").exception("bulk preview: order %s could not be checked", oid)
        return "Couldn't be checked, so it would be left as it is"


async def _seed_pipelines_first(db, org_id: str) -> None:
    """A shop with no work-order or estimate pipeline yet gets the default one now, as its first
    board load would: seeding commits, which must not happen inside a check's savepoint."""
    from backend.models import OrderStatus
    have = {rt for (rt,) in (await db.execute(select(OrderStatus.record_type).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type.in_(("work_order", "estimate"))).distinct()))}
    if have != {"work_order", "estimate"}:
        from backend.routers.statuses import ensure_seeded
        await ensure_seeded(db, org_id)


def _http_reason(e: HTTPException) -> str:
    return e.detail.get("message") if isinstance(e.detail, dict) else e.detail


async def _bulk_one(db, current, oid: str, skipped: list, fn, *, own_commit: bool) -> bool:
    """F5: one job of a bulk run, saved on its own, so one failure neither stops nor undoes the rest.

    own_commit: the single-job helpers behind status change, archive and restore commit inside
    themselves (which would end a savepoint), so the job is committed here and a failure rolls back
    just that job and re-loads the signed-in employee. Otherwise (invoices, assign, priority) the
    job runs in a savepoint and the run commits once, so the locks it took up front hold to the end.
    Returns whether the job was saved; a failure goes to ``skipped`` with its reason."""
    try:
        if own_commit:
            await fn()
            await db.commit()
        else:
            async with db.begin_nested():
                await fn()
        return True
    except Exception as e:  # noqa: BLE001 — one job's failure must not stop the run
        if isinstance(e, HTTPException):
            reason = _http_reason(e)
        else:
            logging.getLogger("tekly").exception("bulk action: order %s failed", oid)
            reason = "Couldn't be saved, so nothing changed on this job"
        if own_commit:
            await db.rollback()
            await db.refresh(current)
        skipped.append({"id": oid, "reason": reason})
        return False


@router.post("/bulk")
async def bulk_action(
    data: BulkActionIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    if not data.order_ids:
        raise HTTPException(400, "No orders selected")
    ids = list(dict.fromkeys(data.order_ids))     # the same job twice is one job
    # Bulk actions need the same permission as doing it to one order.
    await _assert_bulk_perm(db, current, data.action)
    label = await _bulk_value_label(db, current, data)
    from backend.services import bulk_runs as _br
    if _br.needs_confirm_count(data.action, len(ids)) and data.confirm_count != len(ids):
        raise _confirm_count_error(len(ids))
    # P2-02: a retried run (double tap, a phone timeout) with the same Idempotency-Key gets the
    # first run's answer instead of running again.
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "orders.bulk")
    if claim.replay is not None:
        return claim.replay
    try:
        with _br.silenced(data.silent), _br.budgeted() as budget:
            out = await _bulk_run(db, current, data, ids, label, budget)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, out)
    return out


async def _bulk_run(db, current, data, ids, label, budget) -> dict:
    from backend.core.middleware import request_id_var
    from backend.models import BulkRun, BulkRunRow
    from backend.services import bulk_runs as _br
    from backend.services import scoping as _scoping
    # A job that already has the value (or, for a status change, is archived) is skipped up front,
    # as the preview said, so "38 changed" means 38 jobs really changed. Only jobs this person can
    # see are judged here; the rest go on to the per-job path, which reports them "not found".
    # Every other refusal the preview found is met again, job by job, by the action itself.
    dry = await _dry_run(db, current, data, ids, label)
    preview = {k: dry[k] for k in ("summary", "will_change", "skipped_by_reason", "messages", "refund")}
    before = {o.id: o for o in (await db.execute(
        select(Order).where(Order.id.in_(ids), Order.org_id == current.org_id))).scalars().all()}
    pre_skipped, todo = [], []
    for oid in ids:
        o = before.get(oid)
        why = None
        if o is not None and await _scoping.can_view_order(db, current, o):
            why = _br.already(o, data.action, data.value, label)
            if why is None and data.action == "set_status" and o.archived:
                why = "Archived: restore it first"
        if why:
            pre_skipped.append({"id": oid, "reason": why})
        else:
            todo.append(oid)

    # The run record goes in first, "running", and each job's row is saved in that job's own
    # commit: a run that stops midway (a crash, a timeout) still leaves a record that undoes the
    # jobs it changed. Money given back (an archive's refunds) can't be undone, so such a run is
    # never undoable.
    now = now_utc()
    undoable = data.action in _br.UNDOABLE and dry["refund"] is None
    run = BulkRun(org_id=current.org_id, actor_id=current.id, kind="bulk", status="running", entity_type="order",
                  action=data.action, value=(data.value or None) and str(data.value)[:100],
                  label=(label or None) and str(label)[:200], reason=(data.reason or None) and data.reason[:500],
                  request_id=request_id_var.get(), total_count=len(ids), done_count=0, skipped_count=0,
                  preview=preview, silent=bool(data.silent), undoable=undoable,
                  undo_until=now + _br.UNDO_WINDOW if undoable else None, created_at=now)
    db.add(run)
    await db.flush()
    run_id = run.id
    await db.commit()
    new_value = _br.target_of(data.action, data.value) if data.action in _br.UNDOABLE else None
    # The undo value of each job is read inside its own step, under the job's row lock, just
    # before it changes (P2-02): a change made meanwhile is never undone over.
    old: dict = {}

    def row_done(oid):
        db.add(BulkRunRow(org_id=current.org_id, run_id=run_id, entity_id=oid, old_value=old.get(oid),
                          new_value=new_value, outcome="done"))
    refunded: dict = {}
    out = await _bulk_apply(db, current, data, todo, label, old, row_done, refunded)
    skipped = pre_skipped + out["skipped"]
    done = out.pop("_done")
    out["skipped"] = skipped
    if pre_skipped and "message" in out:
        out["message"] = out["message"].split(", skipped")[0] + f", skipped {len(skipped)}"
    out["updated"] = out["updated"] if data.action == "group_invoice" else len(done)

    # The skipped rows, the run's totals, its summary line and its one webhook, together.
    from backend.services.webhooks import emit_event
    for s_ in skipped:
        db.add(BulkRunRow(org_id=current.org_id, run_id=run_id, entity_id=str(s_["id"])[:64],
                          outcome="skipped", reason=(s_["reason"] or "")[:300]))
    run = (await db.execute(select(BulkRun).where(BulkRun.id == run_id)
                            .execution_options(populate_existing=True))).scalar_one()
    money = q2(sum(refunded.values()))
    if money > 0:     # paid between the preview and the run: still no undo for money
        run.preview = {**preview, "refunded": money}
    run.undoable = undoable and bool(done) and money <= 0
    run.undo_until = run.undo_until if run.undoable else None
    run.done_count, run.skipped_count, run.status = len(done), len(skipped), "done"
    # F1/F5: exactly one summary line per run, in its own transaction after the jobs, so it is
    # written even when some of them failed.
    from backend.services.bulk_log import record_bulk
    await record_bulk(db, org_id=current.org_id, actor_id=current.id, action=data.action, done=done,
                      skipped=skipped, value=data.value, label=label, batch_id=run_id,
                      reason=(data.reason or "Bulk delete").strip() if data.action == "archive" else data.reason)
    await emit_event(db, current.org_id, "bulk.completed", {
        "run_id": run_id, "entity_type": "order", "action": data.action, "value": data.value,
        "count": len(done), "skipped_count": len(skipped), "ids": done,
        "events_dropped": budget["dropped"]})
    undo_until = run.undo_until.isoformat() if run.undo_until else None
    final_undoable = run.undoable
    await db.commit()
    out.update(run_id=run_id, undoable=final_undoable, undo_until=undo_until)
    return out


async def _bulk_apply(db, current, data, ids, label, olds: Optional[dict] = None,
                      row_done=None, refunded: Optional[dict] = None) -> dict:
    """Carry the action out on each job (F5: one failure doesn't stop or undo the rest).

    row_done(oid) adds the job's bulk_run_rows row inside the job's own transaction, so it is
    saved (or rolled back) with the job. refunded collects what an archive gave back per job."""
    done, skipped = [], []
    if data.action in ("archive", "restore", "set_status"):
        # 144-G / 144-P5: each job goes through the single-order helper, so refunds, commission
        # reversal, transition rights, completion gates, audit and notifications all happen exactly
        # as they do for one job. Those helpers commit, so each job is its own transaction.
        reason = (data.reason or "Bulk delete").strip()

        async def one(oid):
            if olds is not None:
                from backend.services.bulk_runs import value_of
                locked = (await db.execute(select(Order).where(
                    Order.id == oid, Order.org_id == current.org_id).with_for_update()
                    .execution_options(populate_existing=True))).scalar_one_or_none()
                if locked is not None:
                    olds[oid] = value_of(locked, data.action)
            if row_done is not None:
                row_done(oid)        # committed by the helper below, with the job
            if data.action == "archive":
                res = await _archive_order(db, current, oid, reason, data.refund)
                if refunded is not None:
                    refunded[oid] = float(res.get("refunded") or 0)
            elif data.action == "restore":
                await _restore_order(db, current, oid)
            else:
                o = (await db.execute(
                    select(Order).where(Order.id == oid, Order.org_id == current.org_id)
                    .options(selectinload(Order.client), selectinload(Order.device),
                             selectinload(Order.assigned_to), selectinload(Order.manager),
                             selectinload(Order.lines))
                )).scalar_one_or_none()
                if not o:
                    raise HTTPException(404, "Order not found")
                await _apply_status_change(db, current, o, data.value, note="Bulk update", reason=data.reason)
        for oid in ids:
            if await _bulk_one(db, current, oid, skipped, lambda oid=oid: one(oid), own_commit=True):
                done.append(oid)
        n = len(done)
        if data.action == "set_status":
            msg = f"Updated {n} order{'s' if n != 1 else ''}"
        else:
            msg = f"{'Archived' if data.action == 'archive' else 'Restored'} {n} order{'s' if n != 1 else ''}"
        if skipped:
            msg += f", skipped {len(skipped)}"
        out = {"ok": True, "updated": n, "skipped": skipped, "message": msg}
    else:
        out = await _bulk_in_one_transaction(db, current, data, ids, done, skipped, olds, row_done)
    out["_done"] = done
    return out


async def _bulk_in_one_transaction(db, current, data, ids, done: list, skipped: list,
                                   olds: Optional[dict] = None, row_done=None) -> dict:
    """Assign, priority and invoices: each job in a savepoint, one commit for the run."""
    loaded = {o.id: o for o in (await db.execute(
        select(Order).where(Order.id.in_(ids), Order.org_id == current.org_id)
        .options(selectinload(Order.client), selectinload(Order.assigned_to)))).scalars().all()}
    # M3: a role limited to its own jobs can't reach colleagues' jobs through a bulk action (each
    # single-order route enforces this via _guard_order_access). Another shop's job, or one out of
    # reach, reads as not found.
    from backend.services import scoping as _scoping
    orders = []
    for oid in ids:
        o = loaded.get(oid)
        if o is None or not await _scoping.can_view_order(db, current, o):
            skipped.append({"id": oid, "reason": "Order not found"})
        else:
            orders.append(o)
    from backend.routers.feed import log_system_event

    if data.action in ("create_invoice", "group_invoice"):
        # F4: lock every selected job up front, in id order (two runs over the same jobs queue
        # instead of deadlocking), then decide what can be billed under those locks. A job that is
        # already billed (whole or any line), an estimate, archived or dropped is skipped with the
        # reason. new_invoice re-checks under its own lock, the last word against double billing.
        from backend.services.invoice_money import lock_order, new_invoice, not_invoiceable
        for o in sorted(orders, key=lambda o: o.id):
            await lock_order(db, o.id)
        billable = []
        for o in orders:
            why = await not_invoiceable(db, o)
            if why:
                skipped.append({"id": o.id, "reason": why})
            elif data.action == "group_invoice" and not o.client_id:
                skipped.append({"id": o.id, "reason": "No customer on this job to group by"})
            else:
                billable.append(o)
        if data.action == "group_invoice":
            # One invoice per client, combining all their selected orders: the "one bill for several
            # jobs" case. It links every job (a payment credits each, the invoice lists all their
            # lines) and applies their deposits.
            from collections import defaultdict
            by_client: dict = defaultdict(list)
            for o in billable:
                by_client[o.client_id].append(o)
            made = 0
            for client_id, grp in by_client.items():
                async def group(grp=grp, client_id=client_id):
                    inv = await new_invoice(db, org_id=current.org_id, orders=grp, client_id=client_id)
                    for o in grp:
                        await log_system_event(db, current.org_id, "order", o.id,
                                               f"Added to group invoice {inv.invoice_number}")
                failed = []
                if await _bulk_one(db, current, grp[0].id, failed, group, own_commit=False):
                    done.extend(o.id for o in grp)
                    made += 1
                    for o in grp:
                        if row_done is not None:
                            row_done(o.id)
                else:
                    skipped.extend({"id": o.id, "reason": failed[0]["reason"]} for o in grp)
            await db.commit()
            msg = f"Created {made} group invoice{'s' if made != 1 else ''}"
            if skipped:
                msg += f", skipped {len(skipped)}"
            return {"ok": True, "updated": made, "skipped": skipped, "message": msg}
        orders = billable

    changed = set()

    async def one(o):
        if data.action in ("assign", "set_priority"):
            if olds is not None:   # P2-02: the undo value, read under the job's row lock
                from backend.services.bulk_runs import value_of
                await db.refresh(o, with_for_update=True)
                olds[o.id] = value_of(o, data.action)
            await _guard_editable(db, o, current)    # a closed job changes as it would on its own
        if data.action == "assign":
            new = data.value or None
            if new != o.assigned_to_id:
                await _audit_assignment(db, current, o, "assigned_to_id", o.assigned_to_id, new)
                o.assigned_to_id = new
                changed.add(o.id)
        elif data.action == "set_priority":
            await _change_priority(db, current, o, int(data.value))
        else:   # create_invoice
            inv = await new_invoice(db, org_id=current.org_id, orders=[o])
            await log_system_event(db, current.org_id, "order", o.id, f"Invoice {inv.invoice_number} created (bulk)")
    for o in orders:
        if await _bulk_one(db, current, o.id, skipped, lambda o=o: one(o), own_commit=False):
            done.append(o.id)
            if row_done is not None:
                row_done(o.id)      # saved by the run's one commit below, with the jobs
    await db.commit()
    assigned = [o for o in orders if o.id in changed and o.id in done]
    if assigned and data.value and data.value != current.id:
        await _alert_assignee_of(db, current, assigned, data.value)
    return {"ok": True, "updated": len(done), "skipped": skipped}


async def _order_side_effect(db: AsyncSession, order: Order, label: str, fn, *reload) -> None:
    """Run one best-effort side effect of saving an order and commit it. On failure log it, roll
    back just that work and reload the order (and `reload` objects, e.g. the signed-in employee),
    so the next side effect starts from a clean session."""
    order_id = order.id
    try:
        await fn()
        await db.commit()
    except Exception:  # noqa: BLE001 — the order is already saved; a side effect must not undo it
        logging.getLogger("tekly").exception("order %s saved, but %s failed", order_id, label)
        await db.rollback()
        for obj in (order, *reload):
            await db.refresh(obj)


class SystemActor:
    """Stands in for an employee when the customer (not staff) causes a change, e.g. approving
    an estimate online. No id (nobody on staff did it), no role (shop-wide rules apply)."""
    id = None
    role_id = None
    location_id = None
    active = True

    def __init__(self, org_id: str, name: str = "Customer"):
        self.org_id = org_id
        self.name = name


async def _new_job_steps(db, current, order, creator_id=None, pushes=None, *, notify_assignee=None,
                         webhook_extra=None):
    """What happens once a job exists: checklists for its first status, the order.created
    webhook, the creator's commission, the assignee's alert, the "created" messages' staff pushes
    (the messages themselves were queued before the job's commit) and automations. Shared by create_order and estimate conversion (flow check E3), so a job
    made from an approved estimate gets the same treatment as one typed in at the counter.
    Each step is best-effort and commits on its own; a failure is logged and rolled back so the
    steps after it still work (R1). `current` may be a SystemActor (customer approved online, or
    the public API: pass notify_assignee=True there, nobody else has told the assignee).
    WO-05: every way of making a job ends here (create, estimate conversion, duplicate, inquiry and
    self check-in conversion, booking conversion, API v1/v2)."""
    reload = (current,) if isinstance(current, Employee) else ()

    async def checklists():
        # E4 — a new order enters its first status: attach the checklists set to attach on it.
        from backend.routers.checklists import auto_attach_for_status
        from backend.routers.feed import log_system_event as _log_ev
        for _title in await auto_attach_for_status(db, order, order.status, author_id=current.id):
            await _log_ev(db, current.org_id, "order", order.id, f"Checklist attached: {_title}")

    async def webhook():
        from backend.services.webhooks import emit_event
        await emit_event(db, current.org_id, "order.created", {
            "id": order.id, "order_number": order.order_number,
            "status": order.status, "total": order.total, **(webhook_extra or {})})

    # Payroll: order_created commissions to the creator (idempotent per job and rule). For a
    # converted estimate that's whoever wrote the estimate, not whoever converted it.
    creator_id = creator_id or current.id

    async def commissions():
        from backend.services.payroll import CommissionEngine
        await CommissionEngine(db, current.org_id).commissions_for_order_create(order, creator_id)

    async def notify_technician():
        from backend.services.push import notify
        await notify(db, org_id=current.org_id, employee_id=order.assigned_to_id,
                     kind="job.assigned", title=f"New job {order.order_number}",
                     body=(order.complaint or "")[:140], deep_link=f"/tech#/order/{order.id}")

    async def automations():
        # Build 144w: workflow automations for order-created.
        from backend.services import automation as _auto
        await _auto.run(db, current.org_id, "order_created", order=order)

    await _order_side_effect(db, order, "checklist attach", checklists, *reload)
    if not order.is_estimate:
        await _order_side_effect(db, order, "order.created webhook", webhook, *reload)
    if creator_id:
        await _order_side_effect(db, order, "creation commissions", commissions, *reload)
    # Notify the assigned technician (in-app + push) on a fresh assignment. Not when the customer
    # approved online: the assignee already got that alert (customer_messages.notify_staff_about_customer).
    if notify_assignee is None:
        notify_assignee = bool(current.id)
    if notify_assignee and order.assigned_to_id and order.assigned_to_id != current.id:
        await _order_side_effect(db, order, "technician notification", notify_technician, *reload)
    # The "created" customer/staff messages were queued in the job's own transaction
    # (_queue_created_messages, audit WO-08); their staff pushes go out now it is committed.
    if pushes:
        from backend.services.push import dispatch_deferred
        await dispatch_deferred(db, pushes)
    await _order_side_effect(db, order, "automations", automations, *reload)


# ── One pipeline for every new job (WO-05, WO-06 / Orderry Q25, Q27, CLI-02) ──
async def _default_job_status(db, org_id: str, record_type: str) -> str:
    """The shop's starting status for a new record of this type. Work orders: the status marked
    default, else the first New-group one. Estimates: the first New-group one, preferring the
    default (as create always did). Never seeds (seeding commits, and callers are mid-transaction):
    a shop with no pipeline yet gets the key the seed will create."""
    is_new = OrderStatus.status_group == "new"
    order_by = ((OrderStatus.is_default.desc(), is_new.desc()) if record_type == "work_order"
                else (is_new.desc(), OrderStatus.is_default.desc()))
    found = (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == record_type,
        OrderStatus.active == True)  # noqa: E712
        .order_by(*order_by, OrderStatus.sort_order, OrderStatus.id).limit(1))).scalars().first()
    return found or ("est_draft" if record_type == "estimate" else "new")


async def is_job_status(db, org_id: str, record_type: str, key: Optional[str]) -> bool:
    """Is `key` one of this shop's active statuses in this record type's pipeline?"""
    if not key:
        return False
    return (await db.execute(select(OrderStatus.id).where(
        OrderStatus.org_id == org_id, OrderStatus.key == key, OrderStatus.active == True,  # noqa: E712
        OrderStatus.record_type == record_type).limit(1))).first() is not None


async def initial_job_status(db, org_id: str, *, is_estimate: bool = False, type_id: Optional[str] = None,
                             preferred: Optional[str] = None) -> str:
    """WO-06 / Q25: the status a new job (or estimate) starts in, always one of the shop's own
    active statuses for its pipeline. `preferred`, else the job type's starting status (work
    orders only), is used when it is a real status; otherwise the shop's default."""
    from backend.models import WorkOrderType
    rt = "estimate" if is_estimate else "work_order"
    wanted = preferred
    if wanted is None and type_id and not is_estimate:
        wanted = (await db.execute(select(WorkOrderType.initial_status).where(
            WorkOrderType.id == type_id, WorkOrderType.org_id == org_id))).scalar_one_or_none()
    if wanted and await is_job_status(db, org_id, rt, wanted):
        return wanted
    return await _default_job_status(db, org_id, rt)


async def assert_asset_free(db, org_id: str, device_id: Optional[str], *,
                            exclude_order_id: Optional[str] = None) -> None:
    """Q27: with "one open ticket per asset" on, refuse (409) a job for an asset that is already on
    an open (non-terminal, not archived) work order. Estimates don't count: they aren't tickets. Nor does an item the customer has collected:
    it left the shop, whatever its job still waits for."""
    if not device_id:
        return
    # A shop that keeps no items has no such rule to run into (Settings › Industry › Asset tracking).
    on = (await db.execute(select(Organisation.asset_one_open_ticket).where(
        Organisation.id == org_id, Organisation.enable_asset_tracking.is_not(False)))).scalar_one_or_none()
    if not on:
        return
    from backend.models import OrderItem
    its = (OrderItem.org_id == org_id, OrderItem.asset_id == device_id)
    here = select(OrderItem.order_id).where(*its, OrderItem.collected_at.is_(None))      # any of a job's items
    gone = select(OrderItem.order_id).where(*its, OrderItem.collected_at.isnot(None))
    q = (select(Order.id).join(
            OrderStatus,
            (OrderStatus.key == Order.status) & (OrderStatus.org_id == Order.org_id)
            & (OrderStatus.record_type == "work_order"),
            isouter=True)
         .where(Order.org_id == org_id,
                or_(and_(Order.device_id == device_id, Order.id.notin_(gone)), Order.id.in_(here)),
                Order.is_estimate == False, Order.archived_at.is_(None),  # noqa: E712
                ((OrderStatus.is_terminal == False) | (OrderStatus.id.is_(None)))))  # noqa: E712
    if exclude_order_id:
        q = q.where(Order.id != exclude_order_id)
    if (await db.execute(q.limit(1))).first():
        raise HTTPException(409, "This asset is already used in an open work order")


async def assert_items_free(db, order: Order) -> None:
    """Q27 for every item of an estimate that is about to become a job."""
    from backend.models import OrderItem
    others = (await db.execute(select(OrderItem.asset_id).where(
        OrderItem.org_id == order.org_id, OrderItem.order_id == order.id, OrderItem.asset_id.isnot(None))
        .order_by(OrderItem.sort_order))).scalars().all()
    for item_id in dict.fromkeys([order.device_id, *others]):
        await assert_asset_free(db, order.org_id, item_id, exclude_order_id=order.id)


async def active_employee_id(db, org_id: str, employee_id: Optional[str]) -> Optional[str]:
    """CLI-02: `employee_id` if that person still works here (active), else None. Used for
    defaults (the client's manager, an inquiry's owner, a booking's employee, a copied job's
    assignee) so a new job never lands on someone who has left."""
    if not employee_id:
        return None
    ok = (await db.execute(select(Employee.id).where(
        Employee.id == employee_id, Employee.org_id == org_id, Employee.active == True))).first()  # noqa: E712
    return employee_id if ok else None


async def stamp_new_job(db, order: Order) -> None:
    """The ids every job has from birth: a globally unique scannable code and track link."""
    if not order.barcode:
        order.barcode = await unique_order_code(db)
    if not order.public_token:
        order.public_token = await unique_public_token(db)


async def record_job_created(db, org_id: str, actor_id: Optional[str], order: Order, **diff) -> None:
    """The `order.create` audit row, in the creating transaction (before its commit)."""
    from backend.services.audit import record as _audit
    await _audit(db, org_id=org_id, actor_id=actor_id, action="order.create", entity_type="order",
                 entity_id=order.id, diff={"order_number": order.order_number,
                                           "location_id": order.location_id, **diff})


# ── WO-03: optimistic concurrency on header edits ────────────────────────────
def order_version(order: Order) -> Optional[str]:
    """The version a client echoes back in If-Match: orders.updated_at (no version column yet)."""
    return order.updated_at.isoformat() if order.updated_at else None


def _parse_version(raw: str) -> datetime:
    v = raw.strip()
    if v.startswith("W/"):
        v = v[2:]
    v = v.strip('"').strip()
    if v.endswith("Z"):
        v = v[:-1]
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        raise HTTPException(400, "If-Match must be the order's updated_at as read")
    return d if d.tzinfo is None else d.astimezone(timezone.utc).replace(tzinfo=None)


async def _order_for_header_edit(db, current, order_id: str, if_match: Optional[str]) -> Order:
    """Load a job for a header edit (notes, schedule, assignee, fields, priority, deposit, type,
    currency) under the job's write lock, and when the client sent If-Match with the version it
    read, refuse (409 stale_order) if someone saved the job since. Without If-Match nothing is
    checked (older clients), but the lock still serialises the read-modify-write."""
    from backend.services.invoice_money import lock_order
    await lock_order(db, order_id)
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
                              .execution_options(populate_existing=True))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    if if_match and if_match.strip() != "*":
        if order.updated_at is None or _parse_version(if_match) != order.updated_at:
            raise _gate("stale_order", "Someone else saved this job since you opened it. "
                                       "Reload it and make your change again.",
                        updated_at=order_version(order))
    return order


async def _saved_version(db, order: Order) -> Optional[str]:
    """The job's version after a commit (expired by it), for the client's next If-Match."""
    await db.refresh(order, ["updated_at"])
    return order_version(order)


async def _queue_created_messages(db, current, order) -> list:
    """Queue the "order created" messages (rules for the customer and staff, else the shop's
    templates: the only path on plans without rules) in the transaction that saves the job, so
    the job and its messages commit together (audit WO-08, NTF-02). Call before that commit;
    returns the staff pushes to send after it (pass them to _new_job_steps). Estimates send none."""
    pushes: list = []
    if not order.is_estimate:
        from backend.services import notification_rules as _nr
        await _nr.queue_order_event(db, org_id=current.org_id, order_id=order.id, event="created",
                                    actor_id=current.id, legacy_trigger="order_created",
                                    push_later=pushes)
    return pushes


class PricePreviewIn(BaseModel):
    client_id: Optional[str] = None
    lines: list[LineIn] = Field(default_factory=list, max_length=200)


@router.post("/price-preview")
async def price_preview(
    data: PricePreviewIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """QA 12-18 M8: the new-job form's lines priced as creating the job will price them, before
    tax: the customer's standing discount (services vs materials, percent or price level) through
    the same helper, then the same line maths. Nothing is saved. The form shows `discount` as its
    own line so its total is the one the saved job will have. A price level above list makes
    `discount` negative (the customer pays more). Open to whoever may create a job or an estimate."""
    if not (await has_perm(db, current, "can_create_tickets") or await has_perm(db, current, "can_create_estimates")):
        await assert_perm(db, current, "can_create_tickets")      # the usual "needs the … permission" 403
    cust = None
    if data.client_id:
        cust = (await db.execute(select(Client).where(
            Client.id == data.client_id, Client.org_id == current.org_id))).scalar_one_or_none()
        if not cust:
            raise HTTPException(404, "Customer not found")
    out, subtotal, total = [], 0.0, 0.0
    from backend.services.role_limits import allowed_price_type_ids
    allowed_pts = await allowed_price_type_ids(db, current)
    for li in data.lines:
        before = q2((li.qty or 0) * (li.unit_price or 0))
        await _apply_client_discount(db, current.org_id, data.client_id, li, client=cust, allowed_pts=allowed_pts)
        after = _calc_line(li.model_copy(update={"tax_rate": 0.0, "tax_mode": "imposed"}))
        out.append({"subtotal": before, "total": after})
        subtotal += before
        total += after
    subtotal, total = q2(subtotal), q2(total)
    return {"subtotal": subtotal, "discount": q2(subtotal - total), "total": total, "lines": out}


@router.post("", status_code=201)
async def create_order(
    data: NewOrderIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    # Estimates have their own permission (it used to be listed but never checked).
    if data.is_estimate:
        await assert_perm(db, current, "can_create_estimates")
    else:
        from backend.services.billing import assert_can_add_job
        await assert_can_add_job(db, current.org_id)   # Solo: new jobs a month
    await _assert_listed(db, current.org_id, data.manager_id, "display_in_managers", "Managers")
    await _assert_listed(db, current.org_id, data.assigned_to_id, "display_in_assignees", "Assignee")
    # A retried create (double tap, phone timeout) with the same Idempotency-Key returns the
    # first job instead of raising a second one.
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "orders.create")
    if claim.replay is not None:
        return claim.replay
    try:
        with multi_asset.one_at_a_time():
            result = await _create_order(data, db, current)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def item_on_file(data: OrderIn, db: AsyncSession, current: Employee) -> None:
    """One number, one item: a typed number the shop already knows means that item, so the job goes on
    it (with its history) instead of a copy. An item brings its owner when the job has no client. A
    number that is another client's item is refused by name, unless the item was picked on purpose."""
    from backend.db import asset_numbers
    from backend.models import Device
    from backend.services import identifiers as ids
    typed = {k: v for k in ("serial", "imei", "vin", "hin") if (v := getattr(data, f"asset_{k}"))}
    if data.asset_generate and not data.device_id and (given := typed.pop("serial", None)):
        # A number from Generate is for a new item: it never means one that is on file.
        if await asset_numbers.holder(db, current.org_id, given) is not None:
            raise asset_numbers.given_taken_error(given)
    item = None
    if data.device_id:
        item = (await db.execute(select(Device).where(
            Device.id == data.device_id, Device.org_id == current.org_id))).scalar_one_or_none()
        if item is None:
            raise HTTPException(404, "Asset not found")
        if item.converted_to_part_id:
            raise HTTPException(409, "This item became a product, so it can't go on a job. Add it as a new item.")
    elif typed:
        item = await asset_numbers.holder(db, current.org_id, *(ids.normalize(k, v) for k, v in typed.items()))
    if item is None:
        return
    from backend.services import scoping
    if item.client_id:      # the item brings its owner, so it must be one this person may see
        owner_row = (await db.execute(select(Client).where(
            Client.id == item.client_id, Client.org_id == current.org_id))).scalar_one_or_none()
        if owner_row is not None and not await scoping.can_view_client(db, current, owner_row):
            raise scoping.forbid(scoping.OUT_OF_SCOPE_CLIENT)
    if data.client_id and not item.client_id and item.owner_type == "client":
        item.client_id = data.client_id        # came in with a walk-in: now it has an owner
    if data.client_id and item.client_id != data.client_id:
        if data.asset_new_owner:
            await assert_perm(db, current, "can_manage_inventory")
            from backend.routers.assets import change_owner
            await change_owner(db, current, item, data.client_id)
        elif not data.device_id:
            owner = (await db.execute(select(Client.name).where(
                Client.id == item.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if item.client_id else None
            name = " ".join(x for x in (item.brand, item.model) if x) or "an item"
            raise HTTPException(409, {
                "code": "number_taken", "asset_id": item.id,
                "message": f"That number is already on file: {name}, {f'owned by {owner}' if owner else 'a company item'}. "
                           "Pick it from the list to use it on this job."})
    data.client_id = data.client_id or item.client_id
    if item.asset_status == asset_numbers.ARCHIVED:      # it's back in the shop: in the lists again too
        from backend.routers.assets import _log_asset
        item.asset_status = "in_use"
        await _log_asset(db, current.org_id, item.id, "restored", from_zone=asset_numbers.ARCHIVED, to_zone="in_use",
                         note="Back in for a job", by=current.id)
    if not data.device_id:       # found by its number: what was typed fills in what the item is missing
        from backend.models import AssetNumber
        its = set((await db.execute(select(AssetNumber.key).where(AssetNumber.device_id == item.id))).scalars())
        for k, v in typed.items():
            has, key = getattr(item, k), ids.number_key(ids.normalize(k, v))
            if k == "serial" and item.is_generated_serial and key and key not in its:
                item.serial = v          # its real serial, at last
            elif has and key and key not in its and key != ids.number_key(has):
                raise HTTPException(409, {
                    "code": "number_mismatch", "asset_id": item.id,
                    "message": f"This item is on file with {asset_numbers.LABELS[k]} {has}, not {v}. "
                               "Check the number, or correct it on the item first."})
        for f, v in (("brand", data.asset_brand), ("model", data.asset_model), ("color", data.asset_color),
                     ("condition", data.asset_condition), *typed.items()):
            if v and not getattr(item, f):
                setattr(item, f, v)
        extra = {k: v for k, v in (data.asset_custom_data or {}).items()
                 if v not in (None, "", []) and (item.custom_data or {}).get(k) in (None, "", [])}
        if extra:
            from backend.routers.assets import absorb_custom_passcode
            item.custom_data = {**(item.custom_data or {}), **extra}
            absorb_custom_passcode(item, typed="passcode" in extra)
        if data.asset_image and not item.image_data:
            from backend.services import media as _media_svc
            item.image_data = await _media_svc.inline_photo(data.asset_image)
    await asset_numbers.ensure_number(db, item)
    data.device_id = item.id


async def new_item(db: AsyncSession, current: Employee, data: OrderIn, template_key: str,
                   type_asset_type: Optional[str] = None) -> Optional[str]:
    """The item a job form describes, saved as a new one of the job's customer. Returns its id, or None
    when the form says nothing about an item. Look it up first (item_on_file): one number is one item."""
    if not (data.asset_serial or data.asset_imei or data.asset_vin or data.asset_hin or data.asset_brand
            or data.asset_model or data.asset_image or data.asset_color or data.asset_condition or data.asset_generate):
        return None
    from backend.models import Device
    from backend.routers.assets import absorb_custom_passcode
    from backend.services import asset_catalog as _cat
    from backend.services import identifiers as _ids
    from backend.services import media as _media_svc
    item = Device(
        org_id=current.org_id,
        client_id=data.client_id, owner_type="client",
        asset_type=_ind.item_type(template_key, data.asset_type or type_asset_type),
        brand=data.asset_brand, model=data.asset_model,
        serial=data.asset_serial, imei=data.asset_imei,
        vin=data.asset_vin, hin=data.asset_hin,
        color=data.asset_color, condition=data.asset_condition,
        template_key=template_key, asset_group_id=data.asset_group_id,
        custom_data=data.asset_custom_data or {},
        image_data=await _media_svc.inline_photo(data.asset_image),   # PERF-22: 10 MB, shrunk
    )
    if data.asset_generate:
        item.given_number = data.asset_serial
    absorb_custom_passcode(item)
    _ids.tidy_device(item)
    _ind.name_item(item)
    item.brand, item.model = await _cat.canonical(db, current.org_id, template_key, item.brand, item.model)
    db.add(item)
    await db.flush()
    return item.id


async def lock_item_code(db: AsyncSession, current: Employee, data: OrderIn) -> None:
    """J3: the unlock code typed for an item after the first is kept locked on that item."""
    if not (data.device_passcode or "").strip():
        return
    from backend.models import Device
    from backend.routers.assets import typed_passcode
    item = (await db.execute(select(Device).where(
        Device.id == data.device_id, Device.org_id == current.org_id))).scalar_one()
    locked_codes.lock_new(item, {}, {}, typed_passcode(data.device_passcode))


@contextmanager
def _about_item(n: Optional[int]):
    """A refusal says which of the job's items it is about (0 = the first), so the form can open that one."""
    try:
        yield
    except HTTPException as e:
        if n is None:
            raise
        detail = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        raise HTTPException(e.status_code, {**detail, "item": n}, headers=e.headers) from e


async def _more_items(data: NewOrderIn, db: AsyncSession, current: Employee) -> list[OrderIn]:
    """The items after the first, each under the first one's rules. Nothing is saved as a new item yet."""
    from backend.db import asset_numbers
    from backend.services import identifiers as ids
    from backend.services import multi_asset as ma
    org = await ma.require_enabled(db, current.org_id)
    if len(data.more_items) + 1 > ma.MAX_ITEMS:
        raise HTTPException(422, f"A job can hold up to {ma.MAX_ITEMS} items")
    more = [OrderIn(client_id=data.client_id, **m.model_dump(exclude={"complaint"})) for m in data.more_items]
    every = [data, *more]
    seen: dict = {}
    for n, x in enumerate(every):
        with _about_item(n):
            typed = {ids.number_key(ids.normalize(k, v)) for k in asset_numbers.KINDS if (v := getattr(x, f"asset_{k}"))}
            keys = {k for k in typed if k} if not x.device_id else set()
            if not (x.device_id or keys) and _ind.own_numbers(org.industry_template):
                x.asset_generate = True      # a garment or a ring has no number: the shop's own is given
            if not (x.device_id or keys or x.asset_generate):
                raise HTTPException(422, "Enter this item's number, or tap Generate if it has none.")
            for k in keys:
                if k in seen:
                    raise HTTPException(409, {"code": "number_twice", "message":
                                              f"Item {seen[k] + 1} on this job has the same number. Each item needs its own."})
                seen[k] = n
    return more


async def _several_on_file(data: NewOrderIn, more: list[OrderIn], db: AsyncSession, current: Employee) -> None:
    """Every item that is on file is that item, each by the first one's rule: another customer's item
    picked on purpose may come in for this customer, and its owner stays the same."""
    every, on = [data, *more], {}
    for n, x in enumerate(every):
        x.client_id = data.client_id
        with _about_item(n):
            await item_on_file(x, db, current)
            if x.device_id in on:
                raise HTTPException(409, {"code": "item_twice",
                                          "message": f"This is the same item as item {on[x.device_id] + 1} on this job."})
            if x.device_id:
                on[x.device_id] = n
        if x.client_id and not data.client_id:      # this item brought the customer: the earlier ones are theirs too
            data.client_id = x.client_id
            for e in every[:n]:
                e.client_id = x.client_id
                await item_on_file(e, db, current)


async def _add_new_customer(data: OrderIn, db: AsyncSession, current: Employee) -> None:
    """The job's new customer, by the same rules as adding a contact. Not committed here: a job that
    is refused leaves no contact behind. A refusal says it is about the customer."""
    if data.client_id:
        raise HTTPException(422, "Send either client_id or new_client, not both")
    from backend.routers.clients import ClientIn, _guard_standing_discount, add_client
    await assert_perm(db, current, "can_create_clients")
    try:
        who = ClientIn(**data.new_client.model_dump(exclude_unset=True, exclude={"add_key"}))
        await _guard_standing_discount(db, current, None, who.model_dump())
        client, _ = await add_client(who, db, current, add_key=data.new_client.add_key)
    except HTTPException as e:
        detail = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        raise HTTPException(e.status_code, {**detail, "about": "customer"})
    data.client_id = client.id


async def _create_order(data: NewOrderIn, db: AsyncSession, current: Employee):
    if data.prepayment is not None:
        if data.is_estimate:
            raise HTTPException(422, "An estimate takes its deposit when the customer approves it, not now.")
        await assert_perm(db, current, "can_take_payments")
        from backend.services.stepup import assert_payment_pin
        await assert_payment_pin(db, current)
    if data.new_client is not None:
        await _add_new_customer(data, db, current)
    from backend.services import asset_tracking
    item_text = ""
    if not await asset_tracking.tracks_items(db, current.org_id):
        if not data.device_id:     # a form opened before the switch: a code has nowhere locked to go
            if (data.device_passcode or "").strip() or any(
                    v and locked_codes.is_code_key(k) for k, v in (data.asset_custom_data or {}).items()) \
                    or await locked_codes.item_codes_typed(db, current.org_id, data.type_id, data.custom_data):
                raise HTTPException(422, locked_codes.NO_ITEM)
            item_text = asset_tracking.item_text(
                data.asset_brand, data.asset_model, data.asset_serial, data.asset_imei, data.asset_vin,
                data.asset_hin, data.asset_color, data.asset_condition)
        asset_tracking.without_item(data)      # no item is made; one picked by id is still the job's
    more = await _more_items(data, db, current) if data.more_items else []
    from backend.db import asset_numbers
    await asset_numbers.take_turns(db, current.org_id, [data, *more])
    if more:
        await _several_on_file(data, more, db, current)
    else:
        await item_on_file(data, db, current)
    # Build 144df: location is optional from the client — default to the org's
    # first active location, creating a "Main" one if the org has none yet, so a
    # fresh shop can raise its first work order without a setup dead-end.
    if not data.location_id:
        from backend.models import Location
        loc = (await db.execute(
            select(Location).where(Location.org_id == current.org_id, Location.active == True)  # noqa: E712
            .order_by(Location.created_at))).scalars().first()
        if not loc:
            loc = Location(org_id=current.org_id, name="Main")
            db.add(loc)
            await db.flush()
            from backend.services.shop_setup import setup_location
            await setup_location(db, loc, first=True)
        data.location_id = loc.id

    # Item 2: role location-scope enforcement (no-op for unscoped roles/owners).
    from backend.services.auth import check_location_access
    await check_location_access(db, current, data.location_id)

    # H-64: "Only own contacts" limits which customer a job may be raised for (Orderry rule), not
    # only which contacts a role can open directly — otherwise raising a job for a customer they
    # can't see leaks that customer's name and phone on the new job. An unmanaged walk-in is still
    # allowed (the creator becomes its manager); only another person's customer is refused. No-op
    # for owners/full scope.
    if data.client_id:
        from backend.services.scoping import require_pickable_client
        await require_pickable_client(db, current, data.client_id)

    # Fields the work-order form requires at intake (Settings → Forms → Customize).
    from backend.routers.forms import missing_at_intake
    _missing = await missing_at_intake(db, current.org_id, data.type_id, data)
    if _missing == ["Customer"]:
        raise HTTPException(422, "Choose a customer first, or add a new one.")
    if _missing:
        raise HTTPException(422, f"Fill in {', '.join(_missing)} first.")
    for n, x in enumerate(more, 1):     # what the form asks of an item (its unlock code), it asks of each
        lacks = await missing_at_intake(db, current.org_id, data.type_id, data.model_copy(update=x.model_dump(include=set(ItemFields.model_fields))))
        if lacks:
            with _about_item(n):
                raise HTTPException(422, f"Fill in {', '.join(lacks)} first.")
    if (data.item_complaint or "").strip() and not more:     # one item: kept on it, or on the job when it can't be
        if not multi_asset.enabled(await multi_asset.org_of(db, current.org_id)):
            data.complaint, data.item_complaint = "\n".join(x for x in (data.complaint, data.item_complaint.strip()) if x), None
    if item_text:
        data.complaint = "\n".join(x for x in (data.complaint, item_text) if x)

    # Checklists picked on the form go on with the job (one set to attach by itself isn't added twice).
    from backend.models import ChecklistTemplate
    from backend.routers.checklists import instantiate_template
    _checklists = []
    if data.checklist_template_ids:
        await assert_perm(db, current, "can_create_checklist")
        _checklists = (await db.execute(select(ChecklistTemplate).where(
            ChecklistTemplate.org_id == current.org_id, ChecklistTemplate.active == True,  # noqa: E712
            ChecklistTemplate.id.in_(data.checklist_template_ids)).order_by(ChecklistTemplate.name))).scalars().all()
        if len(_checklists) != len(set(data.checklist_template_ids)):
            raise HTTPException(404, "One of the checklists is no longer there. Choose again.")

    # Industry template this order (and any asset auto-created with it) is stamped
    # with. Defaults to the org's active template; historical orders keep theirs.
    from backend.models import Organisation as _OrgRow
    from backend.services import industry as _ind
    _org_row = (await db.execute(select(_OrgRow).where(_OrgRow.id == current.org_id))).scalar_one_or_none()
    order_template_key = _ind.normalize_template_key(
        data.template_key or (_org_row.industry_template if _org_row else None))

    lines = []
    labour_total = 0.0
    parts_total = 0.0
    stock_writeoffs = []  # (part_id, qty, line_obj) to apply after order flush
    from backend.routers.pricing import evaluate_line_margin
    _perms_create = await _order_perms(db, current)
    _unlimited = await _no_role_limits(db, current)
    _hide_cost = not _unlimited and not _perms_create.get("can_view_purchase_price")
    _fixed_cost = not _hide_cost and not await has_perm(db, current, "can_set_cost_price")
    from backend.services.role_limits import allowed_price_type_ids
    _allowed_pts = await allowed_price_type_ids(db, current) if data.lines else None
    for li in data.lines:
        await _assert_line_rights(db, current, li)
        await _assert_line_ref(db, current.org_id, li)
        if _hide_cost or _fixed_cost:
            li.cost_price = await _catalog_cost(db, current.org_id, li.kind, li.ref_id)
        await _apply_line_price_right(db, current, li)   # H-01: edit-price right at create too
        await _apply_client_discount(db, current.org_id, data.client_id, li, allowed_pts=_allowed_pts)
        await _auto_apply_tax(db, current.org_id, li, data.location_id)   # launch B4: lines on a new job were never taxed
        await _guard_discount_approval(db, current.org_id, _perms_create, li.discount, li.discount_type, is_owner=_unlimited,
                                          base=(li.qty or 0) * (li.unit_price or 0))
        # 144ha — margin-floor guardrail on create (block a below-floor line)
        _mg = await evaluate_line_margin(
            db, current.org_id, kind=li.kind, ref_id=li.ref_id, unit_price=li.unit_price or 0,
            qty=li.qty or 0, discount=li.discount or 0, discount_type=li.discount_type or "pct",
            cost_price=li.cost_price)
        if _mg["blocked"]:
            raise HTTPException(409, f"'{li.description}': margin {_mg['margin_pct']}% is below the "
                                     f"{_mg['floor']}% floor. Lower the discount or raise the price.")
        total = _calc_line(li)
        if li.warranty_days is None:
            li.warranty_days = await _catalog_warranty(db, current.org_id, li.kind, li.ref_id)
        ol = OrderLine(line_type=li.line_type, description=li.description,
                       qty=li.qty, unit_price=li.unit_price, cost_price=li.cost_price,
                       kind=li.kind, discount=li.discount, discount_type=li.discount_type, discount_paid_by=li.discount_paid_by,
                       tax_id=li.tax_id, tax_rate=li.tax_rate, tax_mode=li.tax_mode,
                       technician_id=li.technician_id, work_share=li.work_share, warranty_days=li.warranty_days,
                       total=total, ref_id=li.ref_id)
        lines.append(ol)
        if li.line_type == "labour":
            labour_total += total
        elif li.line_type == "part":
            parts_total += total
            # Estimates never deduct stock (Orderry: estimate = order w/o stock impact)
            if li.kind == "product" and li.ref_id and not data.is_estimate:
                stock_writeoffs.append((li.ref_id, li.qty, ol, bin_picks.merged(li.bins, li.bin_id, li.qty)))
        else:  # fee and any other line types count toward labour-side total
            labour_total += total

    # The starting status: the job type's own (E3) when it is one of the shop's active statuses,
    # else the shop's default (WO-06 / Q25: a free-text type status no longer becomes the job's).
    type_asset_type = None
    if data.type_id and not data.is_estimate:
        from backend.models import WorkOrderType
        wot = (await db.execute(select(WorkOrderType).where(WorkOrderType.id == data.type_id, WorkOrderType.org_id == current.org_id))).scalar_one_or_none()
        if wot:
            type_asset_type = wot.default_asset_type
    initial_status = await initial_job_status(db, current.org_id, is_estimate=bool(data.is_estimate),
                                              type_id=data.type_id)

    # Auto-create an asset (device) if asset details given and no device_id
    device_id = data.device_id
    if not device_id:
        with _about_item(0 if more else None):
            device_id = await new_item(db, current, data, order_template_key, type_asset_type)

    # J3 — the unlock code the customer gives at intake, stored encrypted on the device. One typed in
    # a field of the shop's own goes there too, never onto the job where anyone could read it.
    _custom = data.custom_data or {}
    _codes = await locked_codes.code_fields(db, current.org_id, data.type_id) if device_id else {}
    if device_id and ((data.device_passcode or "").strip() or locked_codes.take(_custom, _codes)[1]):
        from backend.models import Device as _Dev
        from backend.routers.assets import typed_passcode
        _dev = (await db.execute(select(_Dev).where(
            _Dev.id == device_id, _Dev.org_id == current.org_id))).scalar_one_or_none()
        if _dev:
            with _about_item(0 if more else None):
                _custom = locked_codes.lock_new(_dev, _custom, _codes, typed_passcode(data.device_passcode))

    said = (data.item_complaint or "").strip()
    if said and not more and not device_id:      # there is no item to keep it on
        data.complaint, said = "\n".join(x for x in (data.complaint, said) if x), ""

    for n, x in enumerate(more, 1):
        with _about_item(n):
            x.client_id = data.client_id
            x.device_id = x.device_id or await new_item(db, current, x, order_template_key, type_asset_type)
            await lock_item_code(db, current, x)

    # Item 1 / Q27: optionally forbid an asset being on more than one open ticket.
    if not data.is_estimate:
        for n, item_id in enumerate([device_id, *(x.device_id for x in more)]):
            with _about_item(n if more else None):
                await assert_asset_free(db, current.org_id, item_id)
    # order has no one assigned yet.
    assigned_to_id = data.assigned_to_id
    manager_id = data.manager_id
    manager_is_default = False
    if (not assigned_to_id or not manager_id) and data.client_id:
        from backend.models import Client as _Client
        cl = (await db.execute(select(_Client).where(_Client.id == data.client_id, _Client.org_id == current.org_id))).scalar_one_or_none()
        # CLI-02: not if that manager has left (deactivated): the job would land on them.
        cl_manager = await active_employee_id(db, current.org_id, cl.manager_id) if cl else None
        if cl_manager:
            if not assigned_to_id:
                assigned_to_id = cl_manager
            if not manager_id:          # 144cp: default the WO manager to the client's account manager
                manager_id = cl_manager
                manager_is_default = True
    # Owner 24 Dec 2026: a creator who sees only their own work orders stays on the one they create
    # (services/creator_rule, the same rule on every create path).
    from backend.services.creator_rule import creator_on_new_order
    assigned_to_id, manager_id = await creator_on_new_order(db, current, assigned_to_id, manager_id,
                                                            manager_is_default=manager_is_default)

    # Build 122: resolve the document's display currency (override → client pref → base)
    # and snapshot the rate so later rate changes never alter this document.
    from backend.services import currency as _cur
    _cinfo = await _cur.resolve_for_client(db, current.org_id, data.client_id, data.currency_code)
    _intake = await _clean_intake_photos(db, current.org_id, data.intake_photos)

    order = Order(
        order_number=await job_number(db, current.org_id, bool(data.is_estimate)),
        barcode=await unique_order_code(db),   # 144ei — globally-unique scannable code from birth
        public_token=await unique_public_token(db),   # 144cu — globally-unique track link from birth
        org_id=current.org_id,
        client_id=data.client_id,
        device_id=device_id,
        location_id=data.location_id,
        priority=data.priority,
        complaint=data.complaint,
        assigned_to_id=assigned_to_id,
        manager_id=manager_id,
        scheduled_for=(await parse_wall_dt(db, current.org_id, data.location_id, data.scheduled_for, "scheduled_for")
                       if data.scheduled_for else None),
        scheduled_to=(await parse_wall_dt(db, current.org_id, data.location_id, data.scheduled_to, "scheduled_to")
                      if data.scheduled_to else None),
        due_at=(await parse_wall_dt(db, current.org_id, data.location_id, data.due_at, "due_at")
                if data.due_at else None),
        duration_min=data.duration_min or 60,
        resource_id=data.resource_id or None,
        type_id=data.type_id,
        template_key=order_template_key,
        custom_data=_custom,
        intake_photos=_intake,
        status=initial_status,
        is_estimate=data.is_estimate,
        labour_total=labour_total,
        parts_total=parts_total,
        # BE-4: rounded from birth, as every recalculation does (it was 99.98, then 100.00)
        total=await rounded_total(db, current.org_id, labour_total + parts_total),
        tax=order_tax(lines),
        currency_code=_cinfo["code"],
        fx_rate=_cinfo["rate"],
        lines=lines,
    )
    db.add(order)
    await db.flush()
    if more or said:
        from backend.models import OrderItem
        rows = [(device_id, said), *((x.device_id, m.complaint) for x, m in zip(more, data.more_items))]
        db.add_all([OrderItem(org_id=current.org_id, order_id=order.id, asset_id=item_id, sort_order=n,
                              complaint=(text or "").strip() or None) for n, (item_id, text) in enumerate(rows)])
    await record_job_created(db, current.org_id, current.id, order)
    log = OrderStatusLog(order_id=order.id, from_status=None, to_status=initial_status, changed_by_id=current.id)
    db.add(log)
    from backend.services import pilot as _pilot
    _pilot.record_photos(db, current, order.id, len(_intake or []), "create")
    await _media_bind(db, current.org_id, _intake, order_id=order.id)   # PR E: photos remember their job
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id, "Work order created")

    # write off stock for product lines; if insufficient, deduct what's available
    # Permission gate (Orderry): adding more than is in stock ("add without
    # deduction") requires the can_add_without_stock role permission.
    perms = await _order_perms(db, current)   # a roleless invitee gets no "add without stock"
    # write off products from stock at order creation; if not enough on hand
    # record the shortfall as pending_stock (Orderry's "add without deduction"). Same deduction as
    # adding a line later: reservation-aware, row-locked, cost layers + serials drawn, and
    # (ii144c) taken from the bin the line names first.
    from backend.services import stock_locks
    if data.prepayment is not None:      # posted last, below, but its rows are locked before the stock
        from backend.routers.cash import lock_accounts
        await lock_accounts(db, current.org_id, [data.prepayment.account_id])
        await stock_locks.hold_balances(db, client_id=order.client_id)
    await stock_locks.hold(db, [(w[0], order.location_id) for w in stock_writeoffs])
    # Lines whose bins somebody chose go first, so a prefilled line can't use those bins up.
    for part_id, qty, line_obj, line_picks in sorted(stock_writeoffs, key=lambda w: not bin_picks.is_chosen(w[3])):
        before = line_obj.pending_stock or 0
        deducted = await _maybe_deduct(db, order, line_obj, qty, perms, current, picks=line_picks)
        shortfall = (line_obj.pending_stock or 0) - before
        if deducted > 0:
            await log_system_event(db, current.org_id, "order", order.id,
                                   f"Stock written off: {deducted:g} unit(s)")
        if shortfall > 0:
            await log_system_event(db, current.org_id, "order", order.id,
                                   f"Added without deduction: {shortfall:g} unit(s) pending stock")

    for t in _checklists:
        if await instantiate_template(db, current.org_id, order.id, t, author_id=current.id):
            await log_system_event(db, current.org_id, "order", order.id, f"Checklist attached: {t.name}")

    _paid_pushes: list = []
    if data.prepayment is not None:      # last, so the job is whole, and in the same transaction
        from backend.routers.cash import prepay_new_order
        await db.flush()
        await prepay_new_order(db, current, order, data.prepayment.account_id, data.prepayment.amount,
                               data.prepayment.method, push_later=_paid_pushes)
    _pushes = await _queue_created_messages(db, current, order) + _paid_pushes   # WO-08: saved with the job
    await db.commit()
    await db.refresh(order)

    # Best-effort side effects. Each one commits on its own; a failure is logged and rolled
    # back so the hooks after it still work (R1: they used to be `except: pass`, and one DB error
    # left the session broken for every later hook).
    async def upsells():
        # 144gp Phase B — intake custom fields can auto-draft upsells (shared rule surface).
        from backend.routers.forms import sync_order_field_upsells
        await sync_order_field_upsells(db, current.org_id, order, current)

    await _order_side_effect(db, order, "upsell drafting", upsells, current)
    await _new_job_steps(db, current, order, pushes=_pushes)

    result = await db.execute(
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.client), selectinload(Order.device),
                 selectinload(Order.assigned_to), selectinload(Order.manager), selectinload(Order.lines),
                 selectinload(Order.comments), selectinload(Order.status_logs))
    )
    created = result.scalar_one()
    row = _serialize_order(created, (await wall_now_for(db, current.org_id))(created.location_id))
    if not await has_perm(db, current, "can_view_item_prices"):
        _hide_customer_money(row)
    return row if await has_perm(db, current, "can_view_client_info") else _hide_client_contact(row)

@router.get("/board")
async def board(
    is_estimate: bool = False,
    location_id: Optional[str] = None,        # build 138: scope the board to a branch
    search: Optional[str] = None,
    assigned_to_id: Optional[str] = None,     # "__none" = unassigned
    priority_min: Optional[int] = Query(None, ge=0, le=9),
    scheduled: Optional[str] = Query(None, pattern="^(yes|no)$"),
    quick: Optional[str] = Query(None, pattern=QUICK_PATTERN),
    group: Optional[str] = Query(None, max_length=100),      # as on the list
    created_from: Optional[str] = None,
    created_to: Optional[str] = None,
    closed_from: Optional[str] = None,
    closed_to: Optional[str] = None,
    per_column: int = Query(50, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Kanban board: open orders grouped by status GROUP (Orderry board view).
    Columns follow status groups in canonical order; each card carries enough
    to render + drag. Drag → PATCH /status applies transfer rules + triggers.

    Load-bounded: only open (non-archived, not closed/dropped) orders become cards, at most
    `per_column` per column (newest first); every column and status still gets its full
    count from one aggregate, and `truncated` says a column has more than it shows. Cards
    carry the asset photo as a URL, never inline.

    `quick`, `group`, the assignee and the dates mean what they mean on the list (GET /orders), so a
    link from Home opens the same jobs here. Asked for finished jobs (a closed or dropped stage, or
    closing dates), those columns show their cards too."""
    if quick == "quotes":
        is_estimate = True          # quotes waiting for an answer are estimates, on the list as well
    per_column = min(per_column, BOARD_COLUMN_MAX)
    # Make sure the org has its default statuses, so the board is never blank on
    # first visit (the statuses list endpoint does the same on-demand seeding).
    from backend.routers.statuses import ensure_seeded
    await ensure_seeded(db, current.org_id)
    statuses = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == current.org_id,
        OrderStatus.record_type == ("estimate" if is_estimate else "work_order"))
        .order_by(OrderStatus.sort_order))).scalars().all()
    grp_of = {s.key: s.status_group for s in statuses}
    # representative status key per group (first by sort order) for drop targets
    group_order = ["new", "in_progress", "pending", "ready", "closed", "dropped"]
    group_label = {"new": "New", "in_progress": "In progress", "pending": "Pending",
                   "ready": "Ready", "closed": "Done", "dropped": "Dropped"}
    statuses_by_group = {}
    for s in statuses:
        statuses_by_group.setdefault(s.status_group, []).append(
            {"key": s.key, "name": s.name, "color": s.color})

    # record-level scoping: a role scoped to "own" only sees its own board cards
    # (same rule as the list — the board must never leak others' work).
    from backend.services import scoping
    _brole = await scoping.role_for(db, current)

    quick_conds = [*await _quick(db, current, quick),
                   *await _stage_conds(db, current.org_id, group, closed_from or closed_to)]
    dates = dict(created_from=created_from, created_to=created_to, closed_from=closed_from, closed_to=closed_to)
    if any(dates.values()):
        from backend.services.dates import shop_tzname
        dates["tz"] = await shop_tzname(db, current.org_id, location_id)
    from backend.services.quick_filters import parse_groups
    ended = {"closed", "dropped"} & set(parse_groups(group)) or ({"closed"} if closed_from or closed_to else set())

    def _scoped(base):
        base = scoping.scope_orders(base.where(Order.org_id == current.org_id), _brole, current)
        return _apply_order_filters(base, current.org_id, is_estimate=is_estimate,
                                    location_id=location_id, search=search,
                                    assigned_to_id=assigned_to_id, priority_min=priority_min,
                                    scheduled=scheduled, quick=quick_conds, **dates)

    status_counts = dict((await db.execute(_scoped(select(Order.status, func.count(Order.id)))
                                           .group_by(Order.status))).all())
    group_counts: dict = {}
    for st, n in status_counts.items():
        g = grp_of.get(st, "new")
        group_counts[g] = group_counts.get(g, 0) + n

    now = now_utc()
    wall_now = await wall_now_for(db, current.org_id)
    known = list(grp_of)
    cards_by_group = {g: [] for g in group_order}
    for g in group_order:
        if (g in ("closed", "dropped") and g not in ended) or not group_counts.get(g):
            continue
        keys = [k for k, gg in grp_of.items() if gg == g]
        cond = Order.status.in_(keys) if keys else None
        if g == "new":   # an unknown status lands in New, as before
            from sqlalchemy import or_, true
            unknown = Order.status.not_in(known) if known else true()
            cond = or_(cond, unknown) if cond is not None else unknown
        if cond is None:
            continue
        rows = (await db.execute(_scoped(select(Order)).where(cond)
                                 .options(*_order_list_options())
                                 .order_by(Order.created_at.desc(), Order.id.desc())
                                 .limit(per_column))).scalars().all()
        with_img = await _devices_with_images(db, [o.device_id for o in rows])
        for o in rows:
            cards_by_group[g].append({
                "id": o.id, "order_number": o.order_number, "status": o.status,
                "priority": o.priority, "total": o.total,
                "client_name": o.client.name if o.client else None,
                "client_id": o.client_id,
                # A device may have a serial but no brand/model (checked in by serial only),
                # so guard against None — concatenating None here 500'd the whole board.
                "device": (f"{o.device.brand or ''} {o.device.model or ''}".strip() or None)
                          if o.device else None,
                "device_image_url": _device_image_url(o.device_id, o.device_id in with_img),
                "assigned_to_id": o.assigned_to_id,
                "assigned_to_name": o.assigned_to.name if o.assigned_to else None,
                "scheduled_for": o.scheduled_for.isoformat() if o.scheduled_for else None,
                # Tekly Go's Today rows: "Device · Problem", the promised time and how long it's been in
                "complaint": o.complaint or "",
                "due_at": o.due_at.isoformat() if o.due_at else None,
                "created_at": o.created_at.isoformat() if o.created_at else None,
                "age_days": (now - o.created_at).days if o.created_at else None,
                # flag: scheduled but still in New group → needs attention (Orderry)
                "needs_attention": bool(o.scheduled_for and g == "new"),
                "overdue": bool(o.due_at and o.due_at < wall_now(o.location_id)),
                "client_msg_unread": getattr(o, "client_msg_unread", 0) or 0,
                "rec_unread": getattr(o, "rec_unread", 0) or 0,
                "status_age_hours": round((now - o.status_entered_at).total_seconds() / 3600) if o.status_entered_at else None,
                "type_id": o.type_id,
            })

    all_card_ids = [c["id"] for cards in cards_by_group.values() for c in cards]
    parts_blocked_ids: set = set()
    if all_card_ids:
        from backend.models import OrderLine, Part, StockLevel
        from backend.services.stock_rows import TRACKED
        pb = await db.execute(
            select(OrderLine.order_id).where(
                OrderLine.order_id.in_(all_card_ids),
                OrderLine.line_type == "part",
                OrderLine.ref_id != None,  # noqa: E711
            ).join(Part, Part.id == OrderLine.ref_id, isouter=True)
            .where(TRACKED)
            .join(StockLevel, StockLevel.part_id == OrderLine.ref_id, isouter=True)
            .group_by(OrderLine.order_id)
            .having(func.coalesce(func.sum(StockLevel.qty_available), 0) < func.sum(OrderLine.qty))
        )
        parts_blocked_ids = {r[0] for r in pb.all()}
    for cards in cards_by_group.values():
        for c in cards:
            c["parts_blocked"] = c["id"] in parts_blocked_ids

    wip_limits = {s.key: s.wip_limit for s in statuses if s.wip_limit}
    group_wip = {}
    for key, limit in wip_limits.items():
        g = grp_of.get(key)
        if g:
            group_wip.setdefault(g, {"limit": 0, "keys": {}})
            group_wip[g]["keys"][key] = limit
            group_wip[g]["limit"] += limit

    columns = []
    for g in group_order:
        if g in statuses_by_group:
            cards = cards_by_group.get(g, [])
            col = {
                "group": g, "label": group_label.get(g, g),
                "statuses": statuses_by_group[g],
                "cards": cards,
                "count": group_counts.get(g, 0),
                "truncated": group_counts.get(g, 0) > len(cards),
            }
            if g in group_wip:
                col["wip_limit"] = group_wip[g]["limit"]
                col["wip_over"] = group_counts.get(g, 0) > group_wip[g]["limit"]
            columns.append(col)
    return {"columns": columns, "status_counts": status_counts, "per_column": per_column}


@router.get("/archived")
async def list_archived_orders(
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(100),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_orders")),
):
    """Archived (soft-deleted) work orders, with who archived them, when, and why. These never
    appear in the normal work-order lists.

    QA-8: gated like archive/restore (can_delete_orders) and scoped like the live list (own jobs,
    selected locations, hidden statuses); `total` is the real count and `skip` pages past it."""
    from backend.services import scoping
    role = await scoping.role_for(db, current)
    limit = _paging.clamp(limit)

    def scoped(base):
        return scoping.scope_orders(
            base.where(Order.org_id == current.org_id, Order.archived == True), role, current)  # noqa: E712

    total = (await db.execute(scoped(select(func.count(Order.id))))).scalar() or 0
    rows = (await db.execute(
        scoped(select(Order))
        .options(selectinload(Order.client), selectinload(Order.assigned_to))
        .order_by(Order.archived_at.desc(), Order.id.desc()).offset(skip).limit(limit))).scalars().all()
    emp_names = {}
    ids = [o.archived_by_id for o in rows if o.archived_by_id]
    if ids:
        for e in (await db.execute(select(Employee).where(Employee.id.in_(ids)))).scalars().all():
            emp_names[e.id] = e.name
    return {"total": total, "skip": skip, "limit": limit, "items": [{
        "id": o.id, "order_number": o.order_number, "status": o.status,
        "client": o.client.name if o.client else None,
        "total": o.total,
        "archive_reason": o.archive_reason,
        "archived_at": o.archived_at.isoformat() if o.archived_at else None,
        "archived_by": emp_names.get(o.archived_by_id),
    } for o in rows]}


@router.get("/{order_id}")
async def get_order(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    result = await db.execute(
        select(Order)
        .where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.client), selectinload(Order.device),
                 selectinload(Order.assigned_to), selectinload(Order.manager), selectinload(Order.lines),
                 selectinload(Order.comments), selectinload(Order.status_logs))
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    from backend.services import scoping
    if not await scoping.can_view_order(db, current, order):
        raise HTTPException(403, "You can only open work orders assigned to you")
    data = _serialize_order(order, (await wall_now_for(db, current.org_id))(order.location_id))
    if any(ln["ref_id"] and ln["kind"] == "product" for ln in data["lines"]) \
            and await bin_picks.enabled(db, current.org_id):
        taken_from = await bin_picks.taken_for_order(db, order.id)
        for ln in data["lines"]:
            ln["bins"] = taken_from.get(ln["ref_id"], []) if ln["kind"] == "product" else []
    if order.type_id:      # J6: the job type's name for the "Job type" picker
        from backend.models import WorkOrderType as _WOT
        data["type_name"] = (await db.execute(select(_WOT.name).where(
            _WOT.id == order.type_id, _WOT.org_id == current.org_id))).scalar_one_or_none()
    if not await has_perm(db, current, "can_view_item_prices"):
        for ln in data["lines"]:
            for k in LINE_PRICE_KEYS:
                ln.pop(k, None)
        _hide_customer_money(data)
    if not await has_perm(db, current, "can_view_client_info"):
        _hide_client_contact(data)
    # Comments and status notes: the same rights as the job's Activity.
    from backend.services import job_activity
    _notes = [(f"log{n}", "note", s["note"], True) for n, s in enumerate(data["status_logs"])]
    rights, seen = await job_activity.screen(db, current, order, _notes + [
        (c["id"], "staff_reply" if c["visible_to_client"] else "note", c["body"], True) for c in data["comments"]])
    data["comments"] = [c | {"body": seen[c["id"]]} for c in data["comments"] if c["id"] in seen]
    for n, s in enumerate(data["status_logs"]):
        s["note"] = seen[f"log{n}"]
    if not rights.chats:
        data["client_msg_unread"] = 0     # no badge for messages this role can't open
    from backend.services.order_money import balance_due as _job_due, net_paid as _net_paid
    see_money = await has_perm(db, current, "can_view_item_prices")
    data["job_due"] = await _job_due(db, order) if see_money and not order.is_estimate else None
    # What the customer has paid on this job, less what went back: the line under the Billing tab.
    data["job_paid"] = await _net_paid(db, order.id) if see_money else None
    # P2-13: the closed job's profit line, for people who may see profit and what it's made of
    # (parts cost is a purchase price). Anyone else never receives it.
    if (order.closed_at is not None and await has_perm(db, current, "can_see_profit")
            and await has_perm(db, current, "can_view_purchase_price")):
        from backend.services.profit import profit_line
        pl = await profit_line(db, current.org_id, order)
        if pl is not None:
            data["profit_line"] = pl
    # 144dd — checklists_pending drives the amber Checklists-tab dot: True iff a REQUIRED checklist
    # item is still undone (same definition as the completion gate). No required-undone item → no dot.
    from backend.models import OrderChecklistItem as _OCI
    data["checklists_pending"] = bool((await db.execute(select(_OCI.id).where(
        _OCI.order_id == order.id, _OCI.required == True, _OCI.done == False))).first())  # noqa: E712
    # 144dd — payment_due drives the Invoices-tab "Due" badge: an ISSUED (non-draft/cancelled)
    # invoice on this order still has a balance. No issued-unpaid invoice → no badge.
    from backend.models import Invoice as _Inv
    from sqlalchemy import case as _case
    _owed = _Inv.total - _Inv.amount_paid - _Inv.credited     # per invoice, never below 0
    _due = (await db.execute(select(func.coalesce(func.sum(_case((_owed > 0, _owed), else_=0)), 0)).where(
        _Inv.order_id == order.id,
        _Inv.status.notin_(["draft", "cancelled", "canceled"])))).scalar() or 0
    data["payment_due"] = q2(float(_due)) > 0
    # QA L6: a reopened, paid job read "Credit ₹7,328" on its client card. Closing bills the job;
    # reopening reverses the bill and keeps the payments, so that money is this job's prepayment,
    # not credit. Split the client's credit: what this job holds (its own ledger rows: the money
    # taken for it, less what was paid back, less what it was charged; 0 for a job paid from credit or billed at close),
    # and what is really free (not held for any open job, the figure "Pay from balance" spends).
    if see_money and order.client_id and float(getattr(order.client, "balance", 0) or 0) < 0:
        from backend.models import ClientLedgerEntry as _CLE, Payment as _Pay, Refund as _Ref
        from backend.services.ledger import available_credit as _free
        own = float((await db.execute(select(func.coalesce(func.sum(_CLE.amount), 0)).where(
            _CLE.client_id == order.client_id,
            ((_CLE.ref_type == "payment") & _CLE.ref_id.in_(select(_Pay.id).where(_Pay.order_id == order.id)))
            | (_CLE.ref_type.in_(("refund", "refund_void"))
               & _CLE.ref_id.in_(select(_Ref.id).where(_Ref.order_id == order.id)))
            | ((_CLE.ref_type == "order") & (_CLE.ref_id == order.id))))).scalar() or 0)
        data["client_held_here"] = q2(max(0.0, -own))
        data["client_credit_free"] = await _free(db, current.org_id, order.client_id)
    if data["payment_due"] and float(order.written_off or 0) > 0:
        # A dropped job's unpaid balance is written off: the job isn't owed, even while an issued
        # invoice keeps its balance until the shop credits it.
        from backend.services.order_money import balance_due as _bd
        data["payment_due"] = await _bd(db, order) > 0
    # QA wave 3: a dropped job whose parts all went back on the shelf and had no work on it isn't
    # a loss. Its balance is still cleared (written_off), but the job says nothing was done
    # instead of "the full bill, tax included, was written off".
    data["nothing_done"] = False
    if not order.is_estimate:
        grp = (await db.execute(select(OrderStatus.status_group).where(
            OrderStatus.org_id == current.org_id, OrderStatus.key == order.status,
            OrderStatus.record_type == "work_order"))).scalars().first()
        if grp == "dropped":
            data["nothing_done"] = all(
                (ln.kind == "product" and float(ln.pending_stock or 0) >= float(ln.qty or 0) - 1e-9)
                for ln in order.lines if ln.kind != "refund")
    # 144bj: prior-visit count for this device (repeat-repair signal on the WO card).
    if order.device_id and data.get("device"):
        vc = (await db.execute(select(func.count()).select_from(Order).where(
            Order.device_id == order.device_id, Order.org_id == current.org_id,
            Order.id != order.id))).scalar() or 0
        data["device"]["visit_count"] = int(vc)
    # Build 144be: staff-reply toggle so the WO modal can show/hide the reply box.
    from backend.models import Organisation as _Org
    _org = (await db.execute(select(_Org).where(_Org.id == current.org_id))).scalar_one_or_none()
    data["allow_staff_reply"] = getattr(_org, "oe_allow_staff_reply", True) if _org else True
    # Build 122: attach the display-currency symbol so the UI can render converted amounts.
    if order.currency_code:
        from backend.services import currency as _cur
        _ci = await _cur.rate_for_code(db, current.org_id, order.currency_code)
        data["currency_symbol"] = _ci["symbol"]
        if not order.fx_rate:
            data["fx_rate"] = _ci["rate"]
    # SLA state for the current status (OrderStatus.time_limit_min vs status_entered_at)
    if order.status_entered_at and not order.closed_at:
        st = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.key == order.status,
            OrderStatus.is_estimate == bool(order.is_estimate)))).scalars().first()
        mins = int((now_utc() - order.status_entered_at).total_seconds() // 60)
        data["minutes_in_status"] = mins
        data["status_time_limit_min"] = st.time_limit_min if st else None
        data["status_sla_overdue"] = bool(st and st.time_limit_min and mins > st.time_limit_min)
    # Resolve the linked converted order's number both ways for the UI banner.
    link_ids = [i for i in (order.converted_order_id, order.converted_from_id) if i]
    if link_ids:
        nums = dict((r.id, r.order_number) for r in (await db.execute(
            select(Order).where(Order.id.in_(link_ids)))).scalars().all())
        data["converted_order_number"] = nums.get(order.converted_order_id)
        data["converted_from_number"] = nums.get(order.converted_from_id)
    return data

@router.get("/timing/flags")
async def timing_flags(
    ids: Optional[str] = None,   # comma-separated order ids (the visible page); omitted = every open order
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Batch stall flags for open (non-terminal) orders — one shared dwell-stats
    pass, so the WO list can show a stalled badge without an N+1."""
    from backend.services.cycle_time import compute_dwell_stats, get_order_timing, load_statuses
    from backend.services import scoping  # 144ay fix: was referenced below but never imported here
    # QA-6: stats (aggregated in SQL over a trailing window) and statuses are read once per
    # request, not per order, so the query count is flat in the page size.
    stats = await compute_dwell_stats(db, current.org_id, is_estimate=False)
    statuses = await load_statuses(db, current.org_id, is_estimate=False)
    terminal_keys = {s.key for s in (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == current.org_id, OrderStatus.is_terminal == True))).scalars().all()}  # noqa: E712
    _fq = select(Order).where(
        Order.org_id == current.org_id, Order.is_estimate == False,  # noqa: E712
        Order.status.notin_(terminal_keys or {"__none__"}))
    _fq = scoping.scope_orders(_fq, await scoping.role_for(db, current), current)  # flags only for orders I can see
    if ids:
        _fq = _fq.where(Order.id.in_([i for i in ids.split(",") if i][:ORDER_PAGE_MAX]))
    else:   # QA-6: bounded like a page — the newest open orders, never the whole shop
        _fq = _fq.order_by(Order.created_at.desc()).limit(ORDER_PAGE_MAX)
    orders = (await db.execute(_fq)).scalars().all()
    flags = {}
    for o in orders:
        t = await get_order_timing(db, o, stats, statuses)
        if t["stalled"] or t["predicted_ready_at"]:
            flags[o.id] = {"stalled": t["stalled"], "predicted_ready_at": t["predicted_ready_at"],
                           "over_by_min": t["over_by_min"]}
    return {"items": flags}


@router.get("/{order_id}/timing")
async def order_timing(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Cycle-time card for one order: elapsed vs typical for its bucket, stall
    flag, and predicted ready-time (with explicit confidence)."""
    from backend.services.cycle_time import get_order_timing
    from backend.services import scoping  # 144ay fix: referenced below but never imported here
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Order not found")
    if not await scoping.can_view_order(db, current, o):
        raise HTTPException(403, "You can only open work orders assigned to you")
    return await get_order_timing(db, o)


@router.patch("/{order_id}/status")
async def change_status(
    order_id: str,
    data: StatusChange,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
    request: Request = None,
):
    """Move a job to another status. A replay with the same Idempotency-Key (the tech app's
    offline queue, re-review N1) gets the first answer instead of running again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.status",
                          {"order_id": order_id, "change": data.model_dump(mode="json")},
                          lambda: _change_status(order_id, data, db, current))


async def _change_status(order_id: str, data: StatusChange, db: AsyncSession, current: Employee):
    result = await db.execute(
        select(Order)
        .where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.client), selectinload(Order.device),
                 selectinload(Order.assigned_to), selectinload(Order.manager), selectinload(Order.lines))
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    return await _apply_status_change(db, current, order, data.status, note=data.note, reason=data.reason,
                                      comment=data.comment, allow_unpaid=data.allow_unpaid)


async def _status_group(db, org_id: str, record_type: str, key):
    from backend.models import OrderStatus
    return (await db.execute(select(OrderStatus.status_group).where(
        OrderStatus.org_id == org_id, OrderStatus.key == key,
        OrderStatus.record_type == record_type))).scalars().first()


async def _job_product_lines(db, order) -> list:
    return (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order.id, OrderLine.kind == "product", OrderLine.ref_id.isnot(None))
        .execution_options(populate_existing=True))).scalars().all()


async def _release_holds(db, order) -> None:
    """A finished or dropped job needs no more stock: what is held for it is free for other jobs again.
    Stock rows are locked before the holds, the order every draw uses."""
    from backend.models import StockReservation
    from backend.services import stock_locks, stock_rows
    q = select(StockReservation).where(
        StockReservation.org_id == order.org_id, StockReservation.order_id == order.id,
        StockReservation.released == False)  # noqa: E712
    holds = (await db.execute(q)).scalars().all()
    await stock_locks.hold(db, [(h.part_id, h.location_id) for h in holds])
    for h in (await db.execute(q.with_for_update().execution_options(populate_existing=True))).scalars().all():
        await stock_rows.reserve(db, h.part_id, h.location_id, -float(h.qty or 0),
                                 ref_type="reservation", ref_id=h.id)
        h.released = True


async def _retake_parts_on_reopen(db, current, order) -> None:
    """A dropped job taken up again uses its parts again: whatever is free now is taken off the
    shelf and the rest stays pending, exactly like adding the line. Parts held for another job stay
    pending rather than blocking the reopen."""
    perms = {**(await _order_perms(db, current)), "can_add_without_stock": True}
    lines = await _job_product_lines(db, order)
    from backend.services import stock_rows
    await stock_rows.tracked_ids(db, [line.ref_id for line in lines])
    for line in lines:
        want = line.pending_stock or 0
        if want <= 0:
            continue
        try:
            async with db.begin_nested():
                line.pending_stock = 0
                # lenient: free stock and this job's own holds only; never another job's hold,
                # even for roles that may override reservations (the rest stays pending)
                await _maybe_deduct(db, order, line, want, perms, current, lenient=True)
        except HTTPException:
            line.pending_stock = want         # reserved for another job: leave it pending


# A bare "closed" predates the configurable statuses; API clients still send it to close a job.
_LEGACY_CLOSE_KEYS = {"closed"}


async def _pipeline_status(db, org_id: str, record_type: str, key: str):
    """The org's active status ``key`` in this record type's pipeline, or None. Seeds the default
    pipelines first when the shop has none yet (a job can move before the board was ever opened).
    .first() (not scalar_one_or_none) so legacy duplicate keys can never crash a status change."""
    from backend.models import OrderStatus

    async def _find():
        return (await db.execute(
            select(OrderStatus).where(OrderStatus.org_id == org_id,
                                      OrderStatus.key == key,
                                      OrderStatus.active == True,  # noqa: E712
                                      OrderStatus.record_type == record_type)
            .order_by(OrderStatus.sort_order)
        )).scalars().first()

    found = await _find()
    if found is None and not (await db.execute(select(OrderStatus.id).where(
            OrderStatus.org_id == org_id, OrderStatus.record_type == record_type).limit(1))).first():
        from backend.routers.statuses import ensure_seeded
        await ensure_seeded(db, org_id)
        found = await _find()
    return found


@router.post("/{order_id}/status/check")
async def check_status_change(
    order_id: str,
    data: StatusChange,
    assume_paid: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """B11: would this status change go through? Runs every gate and changes nothing, so a screen
    can ask before it takes money ("Finish & take payment") or show the comment box up front.
    ``assume_paid`` skips the money-owed check, for a close that takes the payment with it."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    from backend.services.order_money import balance_due
    due_before = q2(await balance_due(db, order))
    try:
        await _apply_status_change(db, current, order, data.status, note=data.note, reason=data.reason,
                                   comment=data.comment, allow_unpaid=data.allow_unpaid,
                                   check_only=True, assume_paid=assume_paid)
        # The dry run stops (and bills) running timers as the real close would. A close that takes
        # the payment must not be offered for the old amount while a timer adds to it.
        if assume_paid:
            _timers_raise(order, due_before, q2(await balance_due(db, order)), await _org_fmt(db, current.org_id))
    except HTTPException as e:
        await db.rollback()
        d = e.detail if isinstance(e.detail, dict) else {"message": e.detail}
        return {"ok": False, "status_code": e.status_code, "code": d.get("code") or "blocked", **d}
    await db.rollback()
    return {"ok": True}


async def _org_fmt(db, org_id):
    from backend.services.currency import org_money
    return await org_money(db, org_id)


def _timers_raise(order, due_before, due_now, fmt, paying=None) -> None:
    """Running timers billed on close added to what's owed: refuse a "Finish & take" for the old
    amount (``paying``: the amount being taken; None = the check, before any amount is chosen)."""
    if due_now <= due_before + 0.009 or (paying is not None and q2(paying) >= due_now):
        return
    raise _gate("timers_running", f"A timer is still running on {order.order_number}. Stopping it bills "
                f"{fmt(due_now - due_before)} more, so {fmt(due_now)} is owed. Stop the timer first, "
                "then finish the job.", owed=due_now)


def _gate(code: str, message: str, status_code: int = 409, **extra) -> HTTPException:
    """A refused status change the screens can act on: ``code`` says which gate, ``message`` is
    the sentence to show (the API client reads ``detail.message``)."""
    return HTTPException(status_code, {"code": code, "message": message, **extra})


@dataclass(frozen=True)
class ApiActor:
    """A public API key changing an order (API v2), in place of the signed-in employee.

    PR B (owner decision 2): the key acts as its creator. ``id`` and ``role_id`` are the creator's,
    so permission checks (has_perm) and status transfer rules are the creator's role's, and a
    comment is written as them. Record scope doesn't apply: a key's creator always sees the whole
    shop (SEC-09, services/apikeys.creator_key_block). Every other gate and side effect is the
    app's, unchanged."""
    org_id: str
    api_key_id: str
    id: Optional[str] = None
    role_id: Optional[str] = None


async def _apply_status_change(db, current, order, new_status, note=None, reason=None, *,
                               comment=None, allow_unpaid=False, check_only=False, assume_paid=False):
    """Shared gate + side-effect flow for a single-step status change, used by the
    single-order PATCH endpoint, the bulk set_status path and API v2
    (POST /api/v2/orders/{id}/status, with an ApiActor as ``current``) so all of them enforce
    the same transition RBAC, completion + pending-stock-write-off gates, status_entered_at,
    audit, ledger, commissions and (best-effort) notifications. The original endpoint
    body is preserved verbatim; it is simply reached via ``data`` rebuilt from the
    arguments so both callers share one code path."""
    data = StatusChange(status=new_status, note=note, reason=reason, comment=comment, allow_unpaid=allow_unpaid)
    via_api = isinstance(current, ApiActor)
    # A key acts as its creator for rights and transfer rules (PR B), but its rows name the key, not
    # a person (PR L: db/actors.py would otherwise stamp the creator as having done it).
    _me_id = None if via_api else current.id
    if not via_api:
        await _guard_order_access(db, current, order)
    # Resolve the target status from the configurable status table, scoped to this
    # record's pipeline (first: seeding a shop's empty pipeline commits).
    from backend.models import OrderStatus
    _rt = "estimate" if order.is_estimate else "work_order"
    target = await _pipeline_status(db, current.org_id, _rt, data.status)
    # Two status changes on one job queue up: the second sees the first one's status, so a
    # double-tapped "Drop" returns the parts once (QA F1). Then re-read what the gates use.
    from backend.services.invoice_money import lock_order
    await lock_order(db, order.id)
    await db.refresh(order, ["status", "closed_at", "total"])
    if data.status == order.status:
        # WO-01: the job is already there (a double tap, a phone retry, the tech app's offline
        # replay, a board drop on its own column). Nothing moves, so nothing else may happen: no
        # second customer message, webhook or feedback request, and closed_at, the SLA clock
        # (status_entered_at) and the warranty keep their values. Read under lock_order, so the
        # second of two racing requests lands here. The commit only saves what the caller already
        # did in this request (e.g. /finish's payment on an already-finished job) and ends the lock.
        # Re-review N5: a comment or note sent with it is still the user's text: it is saved (the
        # comment on the job, the note in its history), with no status side effects.
        if check_only:
            return {"ok": True, "status": order.status, "unchanged": True, "triggers_payment": False,
                    "is_closing": False, "is_dropped": False, "converted_order_id": None}
        saved_note = False
        if (data.comment or "").strip():
            from backend.models import OrderComment as _SameOC   # (OrderComment is local further down)
            from backend.routers.feed import default_visibility
            _vis = await default_visibility(db, current.org_id, "comment") == "client"
            db.add(_SameOC(order_id=order.id, author_id=_me_id, body=data.comment.strip(),
                           visible_to_client=_vis))
            saved_note = True
        if (data.note or "").strip():
            from backend.routers.feed import log_system_event
            await log_system_event(db, current.org_id, "order", order.id,
                                   f"Note (status unchanged): {data.note.strip()}")
            saved_note = True
        await db.commit()
        return {"ok": True, "status": order.status, "unchanged": True, "triggers_payment": False,
                "is_closing": False, "is_dropped": False, "converted_order_id": None,
                "saved_note": saved_note, "updated_at": await _saved_version(db, order)}
    if target is None and data.status != order.status and data.status not in _LEGACY_CLOSE_KEYS:
        # QA F1: any text (or an invoice / PO / estimate key such as inv_paid) used to be saved and
        # could lock the job closed. Only the record's own, switched-on pipeline is accepted.
        kind = "an estimate" if order.is_estimate else "a job"
        raise HTTPException(422, f"'{data.status.replace('_', ' ')}' isn't a status for {kind}. "
                                 "Pick one from the list (Settings > Statuses).")
    # Q27: an estimate that becomes a job on entering this status brings its asset onto a job, so
    # the one-open-ticket rule is a gate here, before anything is saved.
    if order.is_estimate and target and getattr(target, "converts_to_order", False) \
            and not order.converted_order_id:
        await assert_items_free(db, order)
    is_closing = target.is_terminal if target else (data.status in ("done", "closed", "delivered"))
    # Reopening a closed job counts as editing it. Moving it on between closed statuses
    # (done -> delivered) doesn't: the desk hands the device over without "Edit the closed ticket".
    if not via_api and data.status != order.status and await _is_closed(db, current.org_id, order) \
            and not (target and target.status_group == "closed"):
        await assert_perm(db, current, "can_edit_closed_ticket")
    # Finishing a job is its own permission (closing used to need none). Bulk changes and
    # /complete come through here too.
    if is_closing:
        if not await has_perm(db, current, "can_close_tickets"):
            raise HTTPException(403, "Your role can't finish jobs. Move it to a ready status, or ask someone who can.")
    # Closing a job the customer still owes on is a money decision: it needs the right to take
    # client payments, as in Orderry's close dialog (a technician could close an unpaid job —
    # QA 31 Oct 2026). "Not collected" isn't a close.
    # A close that takes the payment with it (assume_paid) owes nothing by then; taking payments,
    # client payments and the finance manager's "move on unpaid" (B11, below) all count as the right.
    if target and target.status_group == "closed" and data.status != order.status \
            and not order.is_estimate and not assume_paid \
            and not any([await has_perm(db, current, c) for c in
                         ("can_make_client_payments", "can_take_payments", "can_view_finance")]):
        from backend.services.order_money import balance_due as _due_now
        due = await _due_now(db, order)
        if due > 0:
            from backend.services.currency import org_money
            fmt = await org_money(db, current.org_id)
            raise HTTPException(403, f"{order.order_number} still has {fmt(due)} to pay. Take the payment "
                                     "first, or ask someone who takes payments to close it.")
    # Dropped jobs (the customer never collected, refused the repair…): a reason is required,
    # the finished-work checks below are skipped and what's still owed is written off.
    is_dropping = bool(target and (target.status_group or "") == "dropped" and not order.is_estimate)

    # Phase B.7: enforce status transfer rules (allowed from->to for this role)
    from backend.routers.statuses import is_transition_allowed
    if not await is_transition_allowed(db, current.org_id, current.role_id, order.status, data.status):
        from backend.services.wording import order_status_name as _sname
        raise HTTPException(403, f"You can't move this order from '{await _sname(db, current.org_id, order.status, _rt)}' "
                                 f"to '{await _sname(db, current.org_id, data.status, _rt)}'.")
    if is_dropping and data.status != order.status and not ((data.reason or "").strip() or order.cancel_reason):
        raise HTTPException(422, "Choose a reason for dropping this job.")

    # 144gr — Smart Fields: a custom field value can block entering a status.
    if target and order.status != data.status:
        from backend.routers.forms import status_gate_block
        _block = await status_gate_block(db, current.org_id, order, data.status)
        if _block:
            raise HTTPException(409, _block)

    # J6 / B11 — nobody keeps clocking time on a finished job. Before the gates, so time billed as
    # labour is in the total the "fully paid" check sees (and on the auto-drafted invoice), as if
    # each technician pressed Stop. A cancelled job's time is stopped but not billed. A refused
    # change (or a check-only dry run, which bills them too so its money checks see the real total)
    # rolls back with the request.
    if is_closing and order.status != data.status:
        await _stop_job_timers(db, order, bill=not (target and (target.status_group or "") == "dropped"))

    # 144gj — Orderry requirement gates on ENTERING the target status.
    if target and order.status != data.status:
        from backend.models import OrderChecklistItem, OrderComment
        if target.require_comment:
            n = (await db.execute(select(func.count()).select_from(OrderComment).where(
                OrderComment.order_id == order.id))).scalar() or 0
            if not n and not (data.comment or "").strip():
                _msg = f"'{target.name}' needs a comment on the job. Add one to move it."
                raise HTTPException(409, _msg) if via_api else _gate("comment_required", _msg)
        if target.require_checklist:
            # Only required items hold a job back; optional ones are a reminder, not a gate.
            items = (await db.execute(select(OrderChecklistItem).where(
                OrderChecklistItem.order_id == order.id,
                OrderChecklistItem.required == True))).scalars().all()  # noqa: E712
            undone = [c for c in items if not c.done]
            if undone:
                raise HTTPException(409, f"'{target.name}' needs every required checklist item done ({len(undone)} left).")
        if target.require_payment and not assume_paid:
            # B11: e.g. Delivered (on by default) — the device can't leave with money owed unless a
            # manager says so, and the refusal says how much and what to do.
            from backend.services.order_money import balance_due as _due
            _owed_now = q2(await _due(db, order))   # payments, refunds and credit notes all count
            if _owed_now > 0:
                if via_api:
                    raise HTTPException(409, f"'{target.name}' requires the order to be fully paid first.")
                from backend.services.currency import org_money
                _owed = (await org_money(db, current.org_id))(_owed_now)
                if not order.client_id:
                    # Nobody to owe it: the item would leave with no name against the debt.
                    raise _gate("unpaid_no_customer", f"This job still has {_owed} to pay and no "
                                "customer. Add the customer or take the payment first.", owed=_owed_now, can_override=False)
                from backend.services.auth import has_perm as _hp
                _mgr = await _hp(db, current, "can_view_finance")
                if not data.allow_unpaid:
                    _who = ("Take the payment first, or move it on unpaid if the customer will pay later."
                            if _mgr else "Take the payment first, or ask a manager to move it on unpaid.")
                    raise _gate("unpaid", f"This job still has {_owed} to pay before '{target.name}'. {_who}",
                                owed=_owed_now, can_override=_mgr)
                if not _mgr:
                    raise _gate("unpaid", f"This job still has {_owed} to pay. Only a manager can move it "
                                          f"to '{target.name}' unpaid.", status_code=403, owed=_owed_now, can_override=False)

    # Completion gate: when closing, enforce required checklist items + (optional)
    # customer signature. Only bites when the work has required checklist items or
    # the order's type opts in, so other closes are unaffected.
    if is_closing and not is_dropping:
        from backend.models import OrderChecklistItem, WorkOrderType
        req_items = (await db.execute(select(OrderChecklistItem).where(
            OrderChecklistItem.order_id == order.id,
            OrderChecklistItem.required == True))).scalars().all()  # noqa: E712
        wtype = None
        if order.type_id:
            wtype = (await db.execute(select(WorkOrderType).where(
                WorkOrderType.id == order.type_id))).scalar_one_or_none()
        needs_checklist = bool(req_items) or bool(wtype and wtype.requires_checklist)
        undone = [c for c in req_items if not c.done]
        if needs_checklist and undone:
            raise HTTPException(409, f"Cannot complete: {len(undone)} required checklist item(s) not done.")
        if wtype and wtype.requires_signature and not order.signature:
            raise HTTPException(409, "Cannot complete: customer signature required.")
        # Fields the form marks "Before closing" (Settings → Forms → Customize).
        if order.status != data.status:
            from backend.routers.forms import missing_before_close
            _missing = await missing_before_close(db, current.org_id, order)
            if _missing:
                raise HTTPException(409, f"Fill in before closing: {', '.join(_missing)}.")

    # Parts a job took stay taken when it is dropped, as in Orderry: they may be fitted in the item.
    # Staff take unused ones off the job, which puts them back. A job dropped before this rule had
    # them returned (its lines are pending), so taking it up again takes them again.
    _drop_rt = not order.is_estimate and order.status != data.status
    _prev_group = await _status_group(db, current.org_id, _rt, order.status)
    _was_dropped = _prev_group == "dropped"
    leaving_drop = _drop_rt and _was_dropped and not (target and (target.status_group or "") == "dropped")
    if (leaving_drop or is_closing or is_dropping) and not order.is_estimate and not check_only:
        from backend.services import stock_locks
        await stock_locks.hold_balances(db, client_id=order.client_id)      # charged below, after the stock moved
    if leaving_drop:     # before the pending-stock gate: closing it straight away needs them back
        await _retake_parts_on_reopen(db, current, order)
        await db.refresh(order, ["lines"])

    # Orderry rule: cannot close an order with products not yet written off from stock
    # (a dropped job is closed as it is: what it still waits for is never taken).
    if is_closing and not is_dropping:
        pending = sum((l.pending_stock or 0) for l in order.lines)
        if pending > 0:
            raise HTTPException(
                409,
                f"Cannot close: {pending:g} unit(s) still pending stock write-off. "
                f"Receive the stock or reduce the quantity first."
            )
    if check_only:
        return {"ok": True}
    if target and target.require_comment and (data.comment or "").strip() and order.status != data.status:
        from backend.models import OrderComment as _OC
        from backend.routers.feed import default_visibility
        _vis = await default_visibility(db, current.org_id, "comment") == "client"
        db.add(_OC(order_id=order.id, author_id=_me_id, body=data.comment.strip(), visible_to_client=_vis))
    prev = order.status
    prev_terminal = (await db.execute(select(OrderStatus.is_terminal).where(
        OrderStatus.org_id == current.org_id, OrderStatus.key == prev,
        OrderStatus.record_type == _rt))).scalars().first() or False
    _prev_status = order.status
    order.status = data.status
    if target and (target.shows_accept or target.status_group in ("pending", "ready")):
        mark_shared(order)      # staff say it is with the customer: later moves don't take their answer away
    if target and (target.status_group or "") == "dropped" and (data.reason or "").strip():
        order.cancel_reason = data.reason.strip()[:120]
    if (is_closing or is_dropping) and not order.is_estimate:
        await _release_holds(db, order)
    # Write off (or, on reopen / a normal close, undo) what the customer still owes.
    from backend.services.audit import record as _audit_wo
    from backend.services.order_money import balance_due as _owed
    _was_written_off = q2(float(order.written_off or 0))
    order.written_off = 0.0
    if is_dropping:
        order.written_off = await _owed(db, order)
        # Writing off what a customer owes is a money decision, not just a status change.
        if order.written_off > _was_written_off and not await has_perm(db, current, "can_view_finance"):
            from backend.services.currency import org_money
            fmt = await org_money(db, current.org_id)
            raise HTTPException(403, f"The customer still owes {fmt(order.written_off)} on this job. Dropping it "
                                     "writes that off, so a manager with finance access has to do it.")
    if q2(float(order.written_off or 0)) != _was_written_off:
        await _audit_wo(db, org_id=current.org_id, actor_id=_me_id, action="order.write_off",
                        entity_type="order", entity_id=order.id,
                        diff={"amount": q2(float(order.written_off or 0)), "previous": _was_written_off,
                              "reason": order.cancel_reason if is_dropping else None})
    if is_dropping:   # nothing is owed now: a pay link sent earlier can't charge the customer any more
        from backend.services.order_money import cancel_open_pay_links
        await cancel_open_pay_links(db, order)
    order.status_entered_at = now_utc()
    from backend.services.audit import record as _audit_sc
    await _audit_sc(db, org_id=current.org_id, actor_id=_me_id, action="order.status_change",
                    entity_type="order", entity_id=order.id,
                    diff={"status": [_prev_status, data.status],
                          **({"via_api_key": current.api_key_id} if via_api else {})})   # for status time-limit tracking
    if is_closing and not order.is_estimate and not is_dropping:
        # Memberships: re-check every plan-covered line (a paused plan or a used-up count puts the
        # line back to full price), then count what the plan gave on this job.
        from backend.services import memberships as _mb
        _dropped = await _mb.check_order_lines(db, order)
        if _dropped:
            for _l in _dropped:
                _l.total = _calc_line(_l)
            await _recalc_order(db, order)
            from backend.routers.feed import log_system_event
            await log_system_event(db, current.org_id, "order", order.id,
                                   "Plan no longer covers: " + ", ".join(_l.description for _l in _dropped))
        await _mb.record_usage(db, order)
    if not is_closing:
        # Reopened: the job is open again, so Reports' open count, the overdue flag and the
        # closed-jobs report stop treating it as closed. The next close stamps a fresh date.
        # Revenue follows the same rule on purpose: an unbilled job that is open again is unfinished
        # work, so it earns on its next close (re-closing always moved it there), not its first.
        order.closed_at = None
    if is_closing:
        order.closed_at = now_utc()
        # Build 144dr — auto-draft an invoice on close (org opt-in). Never blocks
        # the status change if it fails. A dropped job isn't billed.
        if not order.is_estimate and not is_dropping:
            try:
                from backend.services.invoicing import auto_draft_on_close
                async with db.begin_nested():     # a failure undoes only the half-made invoice
                    await auto_draft_on_close(db, order)
            except Exception:  # noqa: BLE001
                logging.getLogger("tekly").exception("auto-draft invoice failed for order %s", order.id)
        # Phase E groundwork: activate warranty on close from the longest line warranty.
        # Not for estimates: closing one (approved → converted, or declined) repairs nothing.
        wdays = max([(getattr(l, "warranty_days", 0) or 0) for l in order.lines] or [0])
        if wdays and not order.is_estimate and not is_dropping:
            # Item 4: warranty start honors org policy (closure date vs order creation date).
            # Part of the close itself (WO-07: a failure here was swallowed and the job closed
            # with no warranty and no trace).
            _org = (await db.execute(select(Organisation).where(
                Organisation.id == current.org_id))).scalar_one_or_none()
            _from = order.closed_at
            if _org and getattr(_org, "warranty_count_from", "closure") == "created" and order.created_at:
                _from = order.created_at
            order.warranty_until = (_from + timedelta(days=wdays)).date()
    log = OrderStatusLog(order_id=order.id, from_status=prev, to_status=data.status,
                         changed_by_id=_me_id, note=data.note)
    db.add(log)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Status changed: {prev} \u2192 {data.status}")
    # E4 — checklists set to attach on this status (after the gates above, so they never block
    # entering it; the next require_checklist / close gate waits for them).
    if prev != data.status:
        from backend.routers.checklists import auto_attach_for_status
        for _title in await auto_attach_for_status(db, order, data.status, author_id=_me_id):
            await log_system_event(db, current.org_id, "order", order.id, f"Checklist attached: {_title}")

    # Phase B.7: asset auto-movement between zones driven by the status
    if target and target.moves_asset_to and order.device_id:
        from backend.models import AssetMovement, Device
        dev = (await db.execute(select(Device).where(Device.id == order.device_id))).scalar_one_or_none()
        from_zone = getattr(dev, "asset_type", None) if dev else None
        db.add(AssetMovement(org_id=current.org_id, asset_id=order.device_id,
                             from_zone=from_zone, to_zone=target.moves_asset_to,
                             order_id=order.id, status_key=data.status))
        await log_system_event(db, current.org_id, "order", order.id,
                               f"Asset moved to {target.moves_asset_to}")

    # Per-status trigger: auto-create invoice
    if target and target.triggers_invoice:
        from backend.services.invoice_money import invoices_for_order, new_invoice
        if not await invoices_for_order(db, order.id):
            _inv = await new_invoice(db, org_id=current.org_id, orders=[order])
            await log_system_event(db, current.org_id, "order", order.id, "Invoice auto-created on status change")
            # Build 144z: mirror the new invoice (and its customer) to QuickBooks if connected.
            await db.flush()
            try:
                from backend.services import qbo as _qbo
                async with db.begin_nested():   # a failure undoes only the sync's own writes
                    await _qbo.autosync(db, current.org_id,
                                        [("contact", order.client_id), ("invoice", _inv.id)])
            except Exception:  # noqa: BLE001 — the books catch up on the next sync
                logging.getLogger("tekly").exception("QuickBooks autosync failed for order %s", order.id)

    # Customer status messages come only from the notification rules engine (run after
    # commit, below). OrderStatus.triggers_notification is retired: see
    # services/legacy_status_notifs.py for how flagged statuses became rules.
    # Build 144w: workflow automations for status_changed (create task / assign /
    # tag / webhook). Order.status is already the new value here.
    try:
        from backend.services import automation as _auto
        async with db.begin_nested():   # a failure undoes only the automations' own writes
            await _auto.run(db, current.org_id, "status_changed", order=order)
    except Exception:  # noqa: BLE001 — never fails the status change, but never silent either
        logging.getLogger("tekly.automation").exception("status_changed automations failed (order %s)", order.id)
    # Build 90: the asset follows the job — check-in → "Pending repair", assignment →
    # the technician's warehouse, ready → "Ready for pickup", close → back to the client.
    try:
        from backend.services import warehouses as _wh
        async with db.begin_nested():
            await _wh.on_order_status(db, current.org_id, order, data.status, is_closing=is_closing)
    except Exception:  # noqa: BLE001
        logging.getLogger("tekly").exception("asset auto-move failed for order %s", order.id)

    # Build 124: unified contact ledger — the receivable tracks the order's closed state.
    # We reconcile the net 'charge' rows to the order total when it closes, and back to
    # zero when it leaves a terminal state. Posting only the delta makes this idempotent:
    # re-closing, reopening, or editing the total never double-bills the client. It keys
    # off is_closing (which has its own fallback) rather than prev_terminal, so it works
    # even for the built-in 'done/closed/delivered' statuses that aren't in OrderStatus.
    if not order.is_estimate and order.client_id:
        from backend.services.ledger import credit_spent_target, order_charge_net, post_contact_ledger
        _net = await order_charge_net(db, order.client_id, order.id)
        # A dropped job is charged only what wasn't written off, so it leaves no debt. A job that
        # isn't closing keeps the client credit already spent on it charged (H6): reversing that
        # handed the credit back while the job stayed paid from it, so it paid a second job.
        _target = (q2(float(order.total or 0) - float(order.written_off or 0)) if is_closing
                   else await credit_spent_target(db, order))
        _delta = q2(_target - _net)
        if _delta:
            # a drop's adjustment says so: two "ready" rows on a statement hid the write-off
            if is_dropping:
                _note = (f"Order {order.order_number} dropped: balance written off"
                         if float(order.written_off or 0) else f"Order {order.order_number} dropped")
            elif is_closing:
                _note = f"Order {order.order_number} ready"
            else:
                _note = f"Order {order.order_number} reopened"
            await post_contact_ledger(
                db, current.org_id, order.client_id, "charge", _delta,
                note=_note, ref_type="order", ref_id=order.id, created_by_id=_me_id)

    # (Preview: the dropped-job write-off above, from workstream B, is the one in charge.)

    # Customer/staff messages are queued (outbox) in THIS transaction, before the commissions
    # below commit it, so the status change and its messages are saved together or not at all
    # (audit WO-08). A rule error rolls back only the messages (savepoint) and is logged. Nothing
    # here calls Twilio/SMTP; staff web pushes go out after the commit.
    from backend.services import notification_rules as _nr
    from backend.services import push as _push
    _ev = "closed" if is_closing else "status_changed"
    _pushes: list = []
    await _nr.queue_order_event(db, org_id=current.org_id, order_id=order.id, event=_ev,
                                status_key=data.status, actor_id=_me_id, push_later=_pushes)

    # Re-review N7: the status webhooks (outbox rows, POSTed after the commit) and the feedback
    # request are saved in THIS transaction too, so a crash right after the commit can't keep the
    # status and lose them. Each runs in a savepoint: a failure undoes only its own rows, is logged,
    # and never fails the status change.
    async def webhooks():
        from backend.services.webhooks import emit_event
        await emit_event(db, current.org_id, "order.status_changed", {
            "id": order.id, "order_number": order.order_number,
            "from": prev, "to": data.status})
        if is_closing and not prev_terminal and not order.is_estimate:
            await emit_event(db, current.org_id, "order.closed", {
                "id": order.id, "order_number": order.order_number, "status": data.status,
                "total": order.total,
                "closed_at": order.closed_at.replace(microsecond=0).isoformat() + "Z" if order.closed_at else None})

    # Phase E: if this status is the configured feedback trigger, create a
    # pending Feedback row and fire a notification with the rating link.
    async def feedback():
        from backend.models import Feedback, FeedbackSettings
        fs = (await db.execute(select(FeedbackSettings).where(
            FeedbackSettings.org_id == current.org_id, FeedbackSettings.active == True,  # noqa: E712
            FeedbackSettings.trigger_status_id == target.id))).scalar_one_or_none()
        if fs:
            db.add(Feedback(org_id=current.org_id, order_id=order.id, client_id=order.client_id, system=fs.system))
            from backend.routers.feed import log_system_event
            await log_system_event(db, current.org_id, "order", order.id, "Feedback request sent to customer")

    async def _saved_with_it(label, fn):
        try:
            async with db.begin_nested():
                await fn()
        except Exception:  # noqa: BLE001 — never fails the status change, but never silent either
            logging.getLogger("tekly").exception("order %s status change kept, but %s failed", order.id, label)

    await _saved_with_it("status webhooks", webhooks)
    if target:
        await _saved_with_it("feedback request", feedback)

    # Mandate 1: payroll commissions. Accrue when the order enters a terminal
    # (closed) state; claw back when it leaves one (reopen) or is an estimate.
    # Runs before the commit below so the status, the client ledger and the commissions save
    # together: accruing after it left a closed order with no commissions if accrual failed.
    if not order.is_estimate:
        from backend.services.payroll import CommissionEngine
        eng = CommissionEngine(db, current.org_id)
        if is_closing and not prev_terminal:
            await db.refresh(order, ["lines"])
            await eng.accrue_for_order_close(order)
        elif prev_terminal and not is_closing:
            await eng.clawback_for_order_reopen(order)
            # Reopened: what the plan gave on this job is counted again at the next close.
            from sqlalchemy import delete as _sa_delete
            from backend.models import MembershipUsage
            await db.execute(_sa_delete(MembershipUsage).where(MembershipUsage.order_id == order.id))
        else:
            await db.refresh(order, ["lines"])
            await eng.accrue_on_status(order, order.status)

    try:
        await db.commit()
    except Exception:
        logging.getLogger("tekly.notifications").exception(
            "status change failed for org %s order %s (%s to %s)", current.org_id, order.id, _ev, data.status)
        raise
    await _push.dispatch_deferred(db, _pushes)

    # After the commit, each side effect runs on its own and commits on its own; a failure is
    # logged and rolled back so the next one starts clean (WO-07: these were `except: pass`, and a
    # failed webhook commit left the session broken, so the feedback step 500'd a saved change).
    reload = (current,) if isinstance(current, Employee) else ()

    # Notify the assigned technician their job's status moved (unless they did it).
    async def tech_push():
        from backend.services.push import notify
        await notify(db, org_id=current.org_id, employee_id=order.assigned_to_id,
                     kind="schedule.changed", title=f"{order.order_number} \u2192 {data.status}",
                     body="Status updated", deep_link=f"/tech#/order/{order.id}")

    if order.assigned_to_id and order.assigned_to_id != _me_id:
        await _order_side_effect(db, order, "status push to the technician", tech_push, *reload)

    # Estimate auto-conversion: entering a status flagged converts_to_order
    # turns the estimate into a work order (Orderry "Order created" status).
    converted_id = None
    if order.is_estimate and target and getattr(target, "converts_to_order", False) and not order.converted_order_id:
        converted_id = await _convert_estimate(db, current, order)

    # tell the frontend whether to open the payment window (per-status trigger)
    wants_payment = bool(target.triggers_payment) if target else is_closing
    return {"ok": True, "status": data.status, "triggers_payment": wants_payment,
            "is_closing": is_closing, "is_dropped": is_dropping, "converted_order_id": converted_id,
            # WO-03 / re-review N6: the job's new version, for the drawer's next If-Match
            "updated_at": await _saved_version(db, order)}


async def _convert_estimate(db, current, estimate):
    """Convert an estimate into a work order IN PLACE (Build 144di, Orderry-style):
    the same record flips ``is_estimate`` off, gets a fresh WO number, keeps its
    lines and history, and now deducts stock. Irreversible. Returns the id, or None when another
    request converted it first (double tap, accept + staff convert): the flip below is a
    conditional UPDATE, so only one caller wins and stock / the WO number move once."""
    from sqlalchemy import update as _update

    from backend.models import OrderLine
    # Q27: the new job takes the asset; refuse before anything changes.
    await assert_items_free(db, estimate)
    won = await db.execute(_update(Order).where(
        Order.id == estimate.id, Order.is_estimate == True)  # noqa: E712
        .values(is_estimate=False).execution_options(synchronize_session=False))
    if won.rowcount != 1:
        await db.refresh(estimate)
        return None
    old_number = estimate.order_number
    # initial work-order status: the job type's own starting status (E3) when it is a real one,
    # else the org default (WO-06)
    init = await initial_job_status(db, current.org_id, type_id=estimate.type_id)
    # renumber E -> WO and flip type on the SAME record
    estimate.order_number = await next_number(db, current.org_id, "order")
    estimate.is_estimate = False
    estimate.status = init
    estimate.status_entered_at = datetime.utcnow()
    # the estimate's own closing status ("Converted") closed it; the new job is open
    estimate.closed_at = None
    estimate.warranty_until = None
    # deduct stock now (the estimate never did) — the same deduction as adding a line: only free
    # stock (+ this job's own holds), cost layers and serials drawn, every shortfall booked as
    # pending (a line with no stock row too, so removing it later can't conjure stock).
    src_lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == estimate.id))).scalars().all()
    from backend.services import stock_rows
    await stock_rows.tracked_ids(db, [l.ref_id for l in src_lines if l.kind == "product"])
    for l in src_lines:
        if l.kind == "product" and l.ref_id:
            l.pending_stock = 0
            await _maybe_deduct(db, estimate, l, l.qty or 0, {}, current, lenient=True)
    db.add(OrderStatusLog(order_id=estimate.id, from_status=None, to_status=init,
                          changed_by_id=current.id, note=f"Converted from estimate {old_number}"))
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", estimate.id,
                           f"Converted from estimate {old_number} to work order {estimate.order_number}")
    _pushes = await _queue_created_messages(db, current, estimate)   # WO-08: saved with the job
    await db.commit()
    from backend.models import AuditLog
    creator = (await db.execute(select(AuditLog.actor_id).where(
        AuditLog.org_id == current.org_id, AuditLog.action == "order.create",
        AuditLog.entity_id == estimate.id).limit(1))).scalar_one_or_none()
    await _new_job_steps(db, current, estimate, creator_id=creator, pushes=_pushes)
    return estimate.id


@router.post("/{order_id}/convert")
async def convert_estimate_endpoint(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    """Staff convert an estimate into a work order ("Convert to work order"). Creating the
    job needs the same permission as creating one at the counter, and the record must be
    within the person's access (E1)."""
    est = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)).with_for_update(of=Order, key_share=True))).scalar_one_or_none()
    if not est:
        raise HTTPException(404, "Estimate not found")
    await _guard_order_access(db, current, est)
    # A second click (or the customer accepting at the same moment) gets the work order back
    # instead of an error: the screen just opens it. Nothing converts twice.
    if not est.is_estimate:
        return {"ok": True, "order_id": est.id, "already_converted": True}
    if est.converted_order_id:
        return {"ok": True, "order_id": est.converted_order_id, "already_converted": True}
    from backend.services.billing import assert_can_add_job
    await assert_can_add_job(db, current.org_id)
    new_id = await _convert_estimate(db, current, est)
    if new_id is None:
        return {"ok": True, "order_id": est.id, "already_converted": True}
    return {"ok": True, "order_id": new_id}


class SwitchTypeIn(BaseModel):
    type_id: str


class OrderCurrencyIn(BaseModel):
    currency_code: Optional[str] = None   # None → back to org base


class OrderCustomerIn(BaseModel):
    client_id: str
    move_items: bool = False    # the old customer's items on this job become the new customer's


@router.get("/{order_id}/customer-change")
async def check_customer_change(
    order_id: str,
    client_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """What stands in the way of changing this job's customer, what to warn about, and whether to
    ask who owns the item now. Changes nothing."""
    from backend.services import job_customer, scoping
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    new = await scoping.require_pickable_client(db, current, client_id) if client_id else None
    plan = await job_customer.plan_change(db, current, order, new)
    return {"from": {"id": plan.old.id, "name": plan.old.name} if plan.old else None,
            "to": {"id": new.id, "name": new.name} if new else None,
            "blocked": plan.blocked, "warnings": plan.warnings, "items": plan.items}


@router.post("/{order_id}/customer")
async def set_order_customer(
    order_id: str,
    data: OrderCustomerIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Add a customer to an open job, or change who it is for (services/job_customer)."""
    from backend.services import job_customer, scoping
    from backend.services.invoice_money import lock_invoices_of
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    new = await scoping.require_pickable_client(db, current, data.client_id)
    if order.client_id == new.id:
        return {"ok": True, "updated_at": order_version(order)}
    await lock_invoices_of(db, order.id)
    plan = await job_customer.plan_change(db, current, order, new)
    if plan.blocked:
        raise _gate(plan.blocked["code"], plan.blocked["message"], open=plan.blocked["open"])
    await _guard_editable(db, order, current)
    await job_customer.apply_change(db, current, order, plan, move_items=data.move_items)
    order.updated_at = datetime.utcnow()
    resend = await job_customer.synced_records(db, current.org_id, plan, order.id)
    await db.commit()
    if resend:      # off the request; logged, and never undoes the change
        from backend.core.jobs import job_runner
        from backend.services import qbo
        job_runner.enqueue(qbo.autosync_job, current.org_id, resend, retries=0, name="qbo-customer")
    return {"ok": True, "updated_at": await _saved_version(db, order)}


@router.patch("/{order_id}/currency")
async def change_order_currency(
    order_id: str,
    data: OrderCurrencyIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Change a document's display currency and re-snapshot the rate. Stored money stays in
    base; only the display currency + rate change."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # a closed job changes only with "Edit the closed ticket"
    from backend.services import currency as _cur
    info = await _cur.resolve_for_client(db, current.org_id, order.client_id, data.currency_code)
    order.currency_code = info["code"]
    order.fx_rate = info["rate"]
    await db.commit()
    return {"ok": True, "currency_code": info["code"], "fx_rate": info["rate"], "symbol": info["symbol"],
            "updated_at": await _saved_version(db, order)}


async def _guard_order_access(db, current, order):
    """403 if a record-scoped role (order_scope="own") tries to act on an order that
    isn't theirs. Mirrors the read guard on GET /{id}, closing the write-path IDOR:
    a scoped tech who knows an id still can't mutate someone else's order."""
    from backend.services import scoping as _scoping
    if not await _scoping.can_view_order(db, current, order):
        raise HTTPException(403, "You can only act on work orders assigned to you")


class DepositIn(BaseModel):
    amount: Optional[float] = None   # absolute deposit in base currency
    percent: Optional[Pct] = None  # or a % of the current total


async def _media_bind(db, org_id: str, ids, *, order_id: str) -> None:
    from backend.services.media import bind
    await bind(db, org_id, ids, order_id=order_id)


async def _clean_intake_photos(db, org_id: str, ids) -> list:
    """Keep only media blob ids that actually belong to this org (can't reference another tenant's
    blob), de-duplicated, order-preserved, capped so the list can't grow unbounded."""
    ids = [i for i in (ids or []) if i][:40]
    if not ids:
        return []
    from backend.models import MediaBlob
    owned = set((await db.execute(select(MediaBlob.id).where(
        MediaBlob.id.in_(ids), MediaBlob.org_id == org_id))).scalars().all())
    seen, out = set(), []
    for i in ids:
        if i in owned and i not in seen:
            seen.add(i); out.append(i)
    return out


class IntakePhotosIn(BaseModel):
    photos: List[str] = []   # the full desired list of media blob ids (replaces the current set)
    label: Optional[Literal["intake", "before", "after", "damage"]] = None   # gc144g3 — /add only: tag the new photos


class PhotoLabelIn(BaseModel):
    label: Optional[Literal["intake", "before", "after", "damage"]] = None   # None clears it


@router.patch("/{order_id}/intake-photos")
async def set_intake_photos(
    order_id: str,
    data: IntakePhotosIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """Replace a work order's intake (condition) photos with the given media blob ids. Used to add
    or remove photos after the order was created; the blobs are uploaded first via POST /api/media."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    before = set(order.intake_photos or [])
    order.intake_photos = await _clean_intake_photos(db, current.org_id, data.photos)
    await _media_bind(db, current.org_id, order.intake_photos, order_id=order.id)   # PR E: photos remember their job
    from backend.services import pilot
    pilot.record_photos(db, current, order.id, len([b for b in order.intake_photos if b not in before]), "intake")
    # 144dg — drop markups whose original photo is no longer on the order
    order.intake_markups = {k: v for k, v in (order.intake_markups or {}).items() if k in order.intake_photos}
    order.intake_photo_labels = {k: v for k, v in (order.intake_photo_labels or {}).items() if k in order.intake_photos}
    await db.commit()
    return {"ok": True, "intake_photos": _intake_photos_payload(order)}


@router.post("/{order_id}/intake-photos/add")
async def add_intake_photos(
    order_id: str,
    data: IntakePhotosIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """Append photos to a work order (the phone app's camera button). Unlike the PATCH, which
    replaces the whole list, this adds to whatever is there now under a row lock, so two people
    adding photos at once can't wipe each other's. Adding an id that's already there is a no-op,
    so a retry is safe. Still capped at 40."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    current_ids = list(order.intake_photos or [])
    if len(current_ids) >= 40 and any(i not in current_ids for i in data.photos):
        raise HTTPException(409, "This job already has 40 photos, the most it can hold.")
    order.intake_photos = await _clean_intake_photos(db, current.org_id, current_ids + list(data.photos))
    await _media_bind(db, current.org_id, order.intake_photos, order_id=order.id)   # PR E: photos remember their job
    from backend.services import pilot
    pilot.record_photos(db, current, order.id, len([b for b in order.intake_photos if b not in current_ids]), "intake")
    if data.label:
        labels = dict(order.intake_photo_labels or {})
        for b in data.photos:
            if b in order.intake_photos and b not in current_ids:   # only the photos this call added
                labels[b] = data.label
        order.intake_photo_labels = labels
    await db.commit()
    return {"ok": True, "intake_photos": _intake_photos_payload(order)}


@router.patch("/{order_id}/intake-photos/{blob_id}/label")
async def set_intake_photo_label(
    order_id: str,
    blob_id: str,
    data: PhotoLabelIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """gc144g3 — mark what a job photo shows (check-in, before, after, damage), or clear it."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if blob_id not in (order.intake_photos or []):
        raise HTTPException(404, "That photo isn't on this job.")
    labels = dict(order.intake_photo_labels or {})
    if data.label:
        labels[blob_id] = data.label
    else:
        labels.pop(blob_id, None)
    order.intake_photo_labels = labels
    await db.commit()
    return {"ok": True, "intake_photos": _intake_photos_payload(order)}


class MarkupIn(BaseModel):
    original_id: str   # the intake photo being marked up (stays untouched)
    marked_id: str     # the uploaded annotated copy (POST /api/media first)


@router.patch("/{order_id}/intake-markups")
async def set_intake_markup(
    order_id: str,
    data: MarkupIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """144dg — attach a marked-up copy to an intake photo, keeping the untouched original on file."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if data.original_id not in (order.intake_photos or []):
        raise HTTPException(400, "That photo isn't on this order")
    if not await _clean_intake_photos(db, current.org_id, [data.marked_id]):
        raise HTTPException(400, "Marked image not found")
    await _media_bind(db, current.org_id, [data.marked_id], order_id=order.id)
    mk = dict(order.intake_markups or {})
    mk[data.original_id] = data.marked_id
    order.intake_markups = mk
    await db.commit()
    return {"ok": True, "intake_photos": _intake_photos_payload(order)}


@router.patch("/{order_id}/deposit")
async def set_deposit(
    order_id: str,
    data: DepositIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Set the requested deposit on an order/estimate. Pass amount OR percent (of total).
    The client pays it through the normal pay-link (POST /api/payments/checkout with this amount)."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # a closed job changes only with "Edit the closed ticket"
    # QA 18 Dec 2026: what the customer is asked to pay is money on the job, like taking it.
    await assert_perm(db, current, "can_take_payments")
    if data.percent is not None:
        if data.percent < 0 or data.percent > 100:
            raise HTTPException(400, "percent must be 0–100")
        amount = q2((order.total or 0.0) * data.percent / 100.0)
    elif data.amount is not None:
        amount = q2(data.amount)
    else:
        raise HTTPException(400, "Provide amount or percent")
    if amount < 0:
        raise HTTPException(400, "deposit cannot be negative")
    if (order.total or 0) > 0 and amount > q2(order.total):   # a deposit at check-in, before any lines, is fine
        from backend.services.currency import org_money     # deposit and total are both base currency
        fmt = await org_money(db, current.org_id)
        raise HTTPException(422, f"The deposit can't be more than the job total ({fmt(order.total)}).")
    order.deposit_amount = amount
    await db.commit()
    return {"ok": True, "deposit_amount": amount, "updated_at": await _saved_version(db, order)}


@router.patch("/{order_id}/type")
async def switch_type(
    order_id: str,
    data: SwitchTypeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Switch a work order's type anytime. If the current status isn't valid for
    the new type's status set, the order is moved to that type's initial status."""
    from backend.models import WorkOrderType
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # a closed job changes only with "Edit the closed ticket"
    wot = (await db.execute(select(WorkOrderType).where(WorkOrderType.id == data.type_id, WorkOrderType.org_id == current.org_id))).scalar_one_or_none()
    if not wot:
        raise HTTPException(404, "Type not found")
    order.type_id = data.type_id
    remapped = None
    # if the type defines an initial status and the order is still in a 'new' group, align it
    # (not on an estimate: its starting status applies when it becomes a work order)
    # WO-06: only to one of the shop's active work-order statuses (a stale type status is ignored)
    if wot.initial_status and not order.is_estimate \
            and await is_job_status(db, current.org_id, "work_order", wot.initial_status):
        cur = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.key == order.status,
            OrderStatus.record_type == "work_order"))).scalars().first()
        if cur and cur.status_group == "new" and order.status != wot.initial_status:
            order.status = wot.initial_status
            order.status_entered_at = now_utc()
            remapped = wot.initial_status
            db.add(OrderStatusLog(order_id=order.id, from_status=cur.key, to_status=wot.initial_status,
                                  changed_by_id=current.id, note="Type switched"))
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id, f"Type switched to {wot.name}")
    await db.commit()
    return {"ok": True, "type_id": data.type_id, "status": order.status, "remapped_to": remapped,
            "updated_at": await _saved_version(db, order)}


class PriorityIn(BaseModel):
    priority: int = Field(ge=0, le=2)    # 0 normal · 1 high · 2 urgent, same day


PRIORITY_NAMES = {0: "Normal", 1: "High", 2: "Urgent, same day"}


async def _change_priority(db, current, order, priority: int) -> None:
    """Set a job's priority and write the feed line (single route and bulk)."""
    if order.priority != priority:
        prev = order.priority
        order.priority = priority
        from backend.routers.feed import log_system_event
        names = PRIORITY_NAMES
        await log_system_event(db, current.org_id, "order", order.id,
                               f"Priority changed: {names.get(prev, prev)} \u2192 {names[priority]}")


@router.patch("/{order_id}/priority")
async def set_priority(
    order_id: str,
    data: PriorityIn,
    db: AsyncSession = Depends(get_db),
    # D8 (F3): priority drives the queue order, so it takes "Create tickets", single and bulk
    current: Employee = Depends(require_perm("can_create_tickets")),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """J6 — change a job's priority from the job itself (Normal / High / Urgent, same day)."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)       # a closed job keeps its priority
    await _change_priority(db, current, order, data.priority)
    await db.commit()   # also ends the job's write lock when nothing changed
    return {"ok": True, "priority": order.priority, "updated_at": await _saved_version(db, order)}


class EstimateTermsIn(BaseModel):
    valid_until: Optional[date] = None


async def _open_estimate(db, current, order_id: str) -> Order:
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if not order.is_estimate or order.converted_order_id:
        raise HTTPException(409, "This is a work order now, not an estimate.")
    return order


@router.patch("/{order_id}/estimate")
async def set_estimate_terms(
    order_id: str,
    data: EstimateTermsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    """E5 — an estimate's "valid until" date. After it the customer can't approve online; send a new
    revision (or move the date) to let them. Empty clears it."""
    order = await _open_estimate(db, current, order_id)
    if "valid_until" in data.model_fields_set:
        order.estimate_valid_until = data.valid_until
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "order", order.id,
                               f"Valid until {data.valid_until:%d %b %Y}" if data.valid_until else "Valid-until date cleared")
    await db.commit()
    return {"ok": True, "estimate_valid_until": order.estimate_valid_until.isoformat() if order.estimate_valid_until else None}


class RevisionIn(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


def _ser_revision(r) -> dict:
    return {"id": r.id, "revision": r.revision, "lines": r.lines or [], "total": float(r.total or 0),
            "valid_until": r.valid_until.isoformat() if r.valid_until else None,
            "deposit_amount": float(r.deposit_amount or 0), "decision": r.decision,
            "decline_reason": r.decline_reason, "skipped": r.skipped or [], "note": r.note,
            "created_by_name": r.created_by_name,
            "created_at": r.created_at.isoformat() if r.created_at else None}


async def start_estimate_version(db, current, order: Order, note: Optional[str]) -> None:
    """Keep the estimate as it stands as history and open version N+1, unanswered. Caller commits."""
    from backend.routers.public import snapshot_revision
    await snapshot_revision(db, order, note=note, actor=current)
    order.estimate_revision = (order.estimate_revision or 1) + 1
    order.estimate_decline_reason = None
    order.estimate_approved_at = None
    # pay links made for the old version (e.g. its deposit) stop working
    from backend.models import PaymentIntent
    from backend.services.order_money import revoke_pay_link
    for _pi in (await db.execute(select(PaymentIntent).where(
            PaymentIntent.org_id == current.org_id, PaymentIntent.order_id == order.id,
            PaymentIntent.status.in_(("created", "viewed", "pending"))))).scalars().all():
        await revoke_pay_link(db, _pi)
    cur = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == current.org_id, OrderStatus.key == order.status,
        OrderStatus.record_type == "estimate"))).scalars().first()
    if cur and (cur.is_terminal or cur.status_group in ("closed", "dropped")):
        first = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.record_type == "estimate",
            OrderStatus.active == True, OrderStatus.is_terminal == False,  # noqa: E712
            OrderStatus.status_group.notin_(("closed", "dropped")))
            .order_by(OrderStatus.sort_order))).scalars().first()
        if first:
            db.add(OrderStatusLog(order_id=order.id, from_status=order.status, to_status=first.key,
                                  changed_by_id=current.id, note=f"Revision {order.estimate_revision}"))
            order.status = first.key
            order.status_entered_at = datetime.utcnow()
            order.closed_at = None
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Revision {order.estimate_revision} started" + (f": {note}" if note else ""))


@router.post("/{order_id}/estimate/revisions", status_code=201)
async def new_estimate_revision(
    order_id: str,
    data: RevisionIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    """E5 — start a new version of the estimate. The version the customer saw (and their answer) is
    kept in the history; the estimate becomes version N+1, which the customer can approve or decline
    again. A declined estimate re-opens at the first estimate status."""
    order = await _open_estimate(db, current, order_id)
    await start_estimate_version(db, current, order, data.note)
    await db.commit()
    return {"ok": True, "revision": order.estimate_revision, "status": order.status}


@router.get("/{order_id}/estimate/revisions")
async def list_estimate_revisions(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """E5 — earlier versions of an estimate, oldest first."""
    from backend.models import EstimateRevision
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    from backend.services import scoping
    if not await scoping.can_view_order(db, current, order):
        raise HTTPException(403, "You can only open work orders assigned to you")
    rows = (await db.execute(select(EstimateRevision).where(
        EstimateRevision.order_id == order.id, EstimateRevision.org_id == current.org_id)
        .order_by(EstimateRevision.created_at, EstimateRevision.revision))).scalars().all()
    items = [_ser_revision(r) for r in rows]
    if not await has_perm(db, current, "can_view_item_prices"):
        for it in items:
            it.pop("total", None)
            it.pop("deposit_amount", None)
            for ln in it["lines"]:
                ln.pop("unit_price", None)
                ln.pop("total", None)
    return {"items": items, "current": order.estimate_revision or 1}

@router.post("/{order_id}/comments", status_code=201)
async def add_comment(
    order_id: str,
    data: CommentIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Post a comment on the job (client-visible ones notify the customer). A retry with the same
    Idempotency-Key gets the first answer instead of a second comment and message (CLI-03)."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.comment",
                          {"order_id": order_id, "comment": data.model_dump(mode="json")},
                          lambda: _add_comment(order_id, data, db, current))


async def _add_comment(order_id: str, data: CommentIn, db: AsyncSession, current: Employee):
    _co = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not _co:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, _co)
    if data.visible_to_client is None:
        from backend.routers.feed import default_visibility
        data.visible_to_client = await default_visibility(db, current.org_id, "comment") == "client"
    comment = OrderComment(order_id=order_id, author_id=current.id,
                           body=data.body, visible_to_client=data.visible_to_client)
    db.add(comment)
    _pushes: list = []
    if data.visible_to_client:   # WO-08: the messages commit with the comment
        await notify_comment_added(db, current.org_id, order_id, actor_id=current.id, push_later=_pushes)
    await db.commit()
    if _pushes:
        from backend.services.push import dispatch_deferred
        await dispatch_deferred(db, _pushes)
    return {"ok": True}


_SIG_RE = __import__("re").compile(r"^data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+$")


def _check_signature(v: Optional[str]) -> Optional[str]:
    """A signature is a PNG/JPEG data URL of sane size, not any string (the job-type
    "customer must sign" close gate trusts it)."""
    if v is None or v == "":
        return v
    if len(v) > 2_000_000 or not _SIG_RE.match(v):
        raise ValueError("signature must be a PNG or JPEG image")
    return v


async def _clean_staff_signature(v: str) -> str:
    """PR A: decoded under the image limits and stored as a plain PNG (a JPEG from an API client
    is converted, not refused; a bomb is refused from its header)."""
    from backend.services import images
    try:
        return await images.clean_signature(v, staff=True)
    except images.BadSignature:
        raise HTTPException(422, images.SIGNATURE_ERROR)


async def notify_comment_added(db: AsyncSession, org_id: str, order_id: str, actor_id: Optional[str],
                               push_later: Optional[list] = None) -> None:
    """comment_added notifications for a client-visible comment (shared by the app and the API).
    144jc: rules engine first (client + staff), legacy template fallback. Queued in the caller's
    transaction: call it before committing the comment (audit WO-08), then send `push_later`."""
    from backend.services import notification_rules as _nr
    await _nr.queue_order_event(db, org_id=org_id, order_id=order_id, event="comment_added",
                                actor_id=actor_id, legacy_trigger="comment_added", push_later=push_later)


class SignatureIn(BaseModel):
    signature: str                 # data URL / base64 PNG
    note: Optional[str] = None     # e.g. "Device collected by customer"

    @field_validator("signature")
    @classmethod
    def _sig(cls, v):
        return _check_signature(v)


@router.post("/{order_id}/signature")
async def capture_signature(
    order_id: str,
    data: SignatureIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
    request: Request = None,
):
    """Capture a customer signature in-shop (e.g. on device pickup/handover).

    Stores it on the order and writes a signature item to the activity timeline. The tech app's
    offline queue replays this: the same Idempotency-Key gets the first answer, not a second item.
    """
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.signature",
                          {"order_id": order_id, "signature": data.model_dump(mode="json")},
                          lambda: _capture_signature(order_id, data, db, current))


async def _capture_signature(order_id: str, data: SignatureIn, db: AsyncSession, current: Employee):
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if not data.signature:
        raise HTTPException(422, "signature is required")
    signature = await _clean_staff_signature(data.signature)
    order.signature = signature
    from backend.models import EventFeedItem
    db.add(EventFeedItem(
        org_id=current.org_id, entity_type="order", entity_id=order.id,
        item_type="signature", media_data=signature, media_name="signature.png",
        body=data.note or "Customer signature captured", author_name=current.name,
    ))
    await db.commit()
    return {"ok": True}


@router.get("/{order_id}/incoming-po")
async def order_incoming_po(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Parts this work order is waiting on from a supplier — POs raised for it
    (source_order_id) or whose lines are reserved for it (reserved_order_id), that
    haven't fully arrived yet. Powers the 'Waiting on PO' badge on the WO. Which purchase order it
    is (id and number) goes only to people who work with them, as in part-states."""
    from sqlalchemy import or_

    from backend.models import Part, POLine, PurchaseOrder, Supplier
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    open_states = ("draft", "ordered", "partial")
    # POs raised for this WO, or with any line reserved for it — scoped to org via supplier
    # De-duplicate on the id in a subquery: SELECT DISTINCT over whole PO rows fails on Postgres
    # (purchase_orders has JSON columns, which have no equality operator).
    po_ids = (select(PurchaseOrder.id)
        .join(Supplier, PurchaseOrder.supplier_id == Supplier.id)
        .outerjoin(POLine, POLine.po_id == PurchaseOrder.id)
        .where(Supplier.org_id == current.org_id, PurchaseOrder.status.in_(open_states),
               or_(PurchaseOrder.source_order_id == order_id, POLine.reserved_order_id == order_id))
        .distinct())
    pos = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids))
                            .order_by(PurchaseOrder.po_number))).scalars().all()
    lines_by = await rows_by(db, POLine, POLine.po_id, [po.id for po in pos])
    part_names = await names_by_id(db, Part.id, Part.name,
                                   [l.part_id for ls in lines_by.values() for l in ls],
                                   org_col=Part.org_id, org_id=current.org_id)
    named = await has_perm(db, current, "can_manage_inventory")
    out = []
    for po in pos:
        lines = lines_by.get(po.id, [])
        rel = [l for l in lines if l.reserved_order_id == order_id] or lines
        out.append({**({"po_id": po.id, "po_number": po.po_number} if named else {}), "status": po.status,
                    "expected_at": po.expected_at.isoformat() if po.expected_at else None,
                    "parts": [{"part": part_names.get(l.part_id, l.part_id),
                               "outstanding": max((l.qty_ordered or 0) - (l.qty_received or 0), 0)} for l in rel]})
    return {"items": out}


@router.get("/{order_id}/part-states")
async def order_part_states(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Where each part on the job is (services/part_states), for the words under a part line.
    The purchase order is named only to people who work with purchase orders."""
    from backend.services import part_states
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    return {"items": await part_states.for_order(
        db, order, see_orders=await has_perm(db, current, "can_manage_inventory"))}


@router.get("/{order_id}/purchase-orders")
async def order_purchase_orders(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Every PO linked to this job — open and finished — line by line, for the work order's
    "Parts & purchase orders" panel (ADR-144po)."""
    from backend.models import Part, POLine, Supplier
    from backend.services.po_links import pos_for_order
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    pos = await pos_for_order(db, current.org_id, order_id)
    sup_names = {s.id: s.name for s in (await db.execute(select(Supplier).where(
        Supplier.id.in_({p.supplier_id for p in pos})))).scalars().all()} if pos else {}
    lines_by = await rows_by(db, POLine, POLine.po_id, [po.id for po in pos])
    names = await names_by_id(db, Part.id, Part.name,
                              [l.part_id for ls in lines_by.values() for l in ls],
                              org_col=Part.org_id, org_id=current.org_id)
    out = []
    for po in pos:
        lines = lines_by.get(po.id, [])
        rel = [l for l in lines if l.reserved_order_id == order_id] or lines
        out.append({
            "po_id": po.id, "po_number": po.po_number, "status": po.status,
            "workflow_status": po.workflow_status, "supplier": sup_names.get(po.supplier_id),
            "raised_here": po.source_order_id == order_id,
            "ordered_at": po.ordered_at.isoformat() if po.ordered_at else None,
            "expected_at": po.expected_at.isoformat() if po.expected_at else None,
            "received_at": po.received_at.isoformat() if po.received_at else None,
            "lines": [{"part": names.get(l.part_id, "Part"), "ordered": l.qty_ordered or 0,
                       "received": l.qty_received or 0,
                       "outstanding": max((l.qty_ordered or 0) - (l.qty_received or 0), 0)} for l in rel],
        })
    return {"items": out}


@router.get("/{order_id}/labor")
async def order_labor(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Total labor time logged against this order (from the time clock)."""
    from backend.models import TimeEntry
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    entries = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == current.org_id, TimeEntry.order_id == order_id))).scalars().all()
    # 144v: enrich with employee names + line label so the WO "Time & people" panel
    # can show who's on the job, on which line, and running vs total per person.
    emp_names = {e.id: e.name for e in (await db.execute(select(Employee).where(
        Employee.org_id == current.org_id))).scalars().all()}
    line_desc = {l.id: l.description for l in (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id))).scalars().all()}

    from backend.services.labour import clock_people, entry_seconds as _sec, load_live
    await load_live(db, entries)      # live seconds for the still-running ones

    total = sum(_sec(e) for e in entries)
    running = any(e.ended_at is None for e in entries)
    by_emp: dict = {}
    for e in entries:
        b = by_emp.setdefault(e.employee_id, {"employee_id": e.employee_id, "employee_name": emp_names.get(e.employee_id, "—"), "total_seconds": 0, "running": False})
        b["total_seconds"] += _sec(e)
        if e.ended_at is None:
            b["running"] = True
    # 144av #2 / 144ax — actual clocked seconds per line (shared defn in services.labour so the
    # inline widget and the Labour-efficiency report never drift). Running timers count live.
    from backend.services.labour import is_job_actual
    by_line: dict = {}
    for e in entries:
        lid = getattr(e, "order_line_id", None)
        if not lid or not is_job_actual(e):
            continue
        bl = by_line.setdefault(lid, {"order_line_id": lid, "total_seconds": 0, "running": False})
        bl["total_seconds"] += _sec(e)
        if e.ended_at is None:
            bl["running"] = True
    return {"order_id": order_id, "total_seconds": int(total), "running": running,
            "by_employee": list(by_emp.values()), "by_line": list(by_line.values()),
            "people": await clock_people(db, order, entries, emp_names),
            "entries": [{"id": e.id, "employee_id": e.employee_id, "employee_name": emp_names.get(e.employee_id, "—"),
                         "category": e.category, "order_line_id": getattr(e, "order_line_id", None),
                         "line_description": line_desc.get(getattr(e, "order_line_id", None)),
                         "duration_sec": _sec(e), "running": e.ended_at is None, "shared": bool(e.shared),
                         "started_at": e.started_at.isoformat() if e.started_at else None,
                         "ended_at": e.ended_at.isoformat() if e.ended_at else None} for e in entries]}


@router.get("/{order_id}/invoice-preview")
async def invoice_preview(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """A read-only preview of what the customer owes — no DB writes."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines), selectinload(Order.client))
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    # QA 2026-10-31 B: the stored line total (after its discount and tax), so lines add up.
    lines = [{"description": l.description, "qty": l.qty, "unit_price": l.unit_price,
              "discount": l.discount or 0, "discount_type": l.discount_type,
              "line_type": l.line_type,
              "total": q2(l.total if l.total is not None else (l.qty or 0) * (l.unit_price or 0))}
             for l in order.lines]
    if not await has_perm(db, current, "can_view_item_prices"):   # as the job's own lines
        for ln in lines:
            for k in LINE_PRICE_KEYS:
                ln.pop(k, None)
    from backend.services.order_money import balance_due
    balance = await balance_due(db, order)
    return {
        "order_id": order.id, "order_number": order.order_number,
        "client": order.client.name if order.client else "Walk-in",
        "lines": lines,
        "labour_total": order.labour_total, "parts_total": order.parts_total,
        "total": order.total, "prepaid": order.prepayment_total, "balance": balance,
    }


@router.post("/{order_id}/payment-link", status_code=201)
async def payment_link(
    order_id: str,
    regenerate: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_payment_links")),
):
    """Create a payment intent for the order's outstanding balance and return a
    shareable link + QR code. Uses the live gateway's checkout URL when
    configured, else a hosted public pay page (simulated gateway).

    A2: generate-once — if a live (non-paid, non-revoked) link already exists for
    this order, return it instead of minting a new URL. Pass regenerate=true to
    revoke the old one and issue a fresh link."""
    await assert_perm(db, current, "can_create_payment_links")
    from backend.services.stepup import assert_payment_pin
    await assert_payment_pin(db, current)   # PR B (L1): Teckli Go's PIN, checked by the server
    from backend.config import settings
    from backend.models import PaymentIntent
    from backend.services import payments as pay
    from backend.services.qr import qr_svg_data_uri
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    from backend.services.order_money import balance_due
    balance = await balance_due(db, order)   # net of every payment, not just prepayments
    if balance <= 0:
        raise HTTPException(400, "Nothing to collect: order balance is zero.")
    # reuse an existing live link unless regenerating
    existing = (await db.execute(select(PaymentIntent).where(
        PaymentIntent.org_id == current.org_id, PaymentIntent.order_id == order_id,
        PaymentIntent.status.in_(("created", "viewed", "pending"))
    ).order_by(PaymentIntent.created_at.desc()))).scalars().first()
    # A live link is only reused while it still asks for what's owed: after a part payment or a
    # change to the order it would charge the old amount, so it's revoked and re-issued.
    if existing and not regenerate and abs(float(existing.amount or 0) - float(balance)) < 0.005:
        base0 = (settings.PUBLIC_BASE_URL or "").rstrip("/")
        rel0 = existing.checkout_url if (existing.provider != "simulated" and existing.checkout_url) else f"/pay/{existing.id}"
        url0 = (base0 + rel0) if (base0 and rel0.startswith("/")) else rel0
        return {"intent_id": existing.id, "amount": existing.amount, "currency": existing.currency,
                "gateway": existing.provider, "url": url0, "qr_svg": qr_svg_data_uri(url0),
                "status": existing.status, "reused": True}
    if existing:
        from backend.services.order_money import revoke_pay_link
        await revoke_pay_link(db, existing)   # stale or regenerated: close it at the provider too
    try:
        intent = await pay.create_intent(db, org_id=current.org_id, order_id=order_id,
                                         amount=balance, account_id=None)   # org base currency
    except RuntimeError as e:
        raise HTTPException(502, f"Gateway error: {e}")
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    # Live gateways return their own hosted checkout URL; the simulated gateway
    # uses our public pay page.
    is_live = intent.provider != "simulated"
    rel = intent.checkout_url if (is_live and intent.checkout_url) else f"/pay/{intent.id}"
    url = (base + rel) if (base and rel.startswith("/")) else rel
    return {"intent_id": intent.id, "amount": balance, "currency": intent.currency,
            "gateway": intent.provider, "url": url, "qr_svg": qr_svg_data_uri(url),
            "status": intent.status, "reused": False}


class CompleteIn(BaseModel):
    status: Optional[str] = None       # terminal status to move to (default: first terminal)
    signature: Optional[str] = None    # optionally capture a signature first

    @field_validator("signature")
    @classmethod
    def _sig(cls, v):
        return _check_signature(v)


@router.post("/{order_id}/complete")
async def complete_order(
    order_id: str,
    data: CompleteIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    request: Request = None,
):
    """One-call completion for the mobile app: optionally capture a signature,
    then move to a terminal status. The completion gate (required checklist +
    signature) is enforced inside change_status, so this can return 409.
    The tech app's offline queue replays this: the same Idempotency-Key gets the first answer
    (not "unchanged", and no second signature item)."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.complete",
                          {"order_id": order_id, "complete": data.model_dump(mode="json")},
                          lambda: _complete_order(order_id, data, db, current))


async def _complete_order(order_id: str, data: CompleteIn, db: AsyncSession, current: Employee):
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if data.signature:
        signature = await _clean_staff_signature(data.signature)
        order.signature = signature
        from backend.models import EventFeedItem
        db.add(EventFeedItem(org_id=current.org_id, entity_type="order", entity_id=order.id,
                             item_type="signature", media_data=signature,
                             media_name="signature.png", body="Signature captured at completion",
                             author_name=current.name))
        await db.commit()
    target = data.status
    if not target:
        term = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.is_terminal == True,  # noqa: E712
            OrderStatus.record_type == "work_order").order_by(OrderStatus.sort_order))).scalars().first()
        if not term:
            raise HTTPException(409, "No terminal status configured to complete into.")
        target = term.key
    return await _change_status(order_id, StatusChange(status=target), db, current)


class FinishPaymentIn(BaseModel):
    method: str = "cash"               # cash|cashless|card
    account_id: str
    amount: float


class FinishIn(BaseModel):
    status: Optional[str] = None       # finishing status (default: the first one in the closed group)
    payment: Optional[FinishPaymentIn] = None


@router.post("/{order_id}/finish")
async def finish_order(
    order_id: str,
    data: FinishIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """B11: take the payment and finish the job in one step (Teckli Go's "Finish & take").
    Every close gate runs before any money moves, and the payment and the close save in one
    commit: if the job can't close, no money is taken; if the payment fails, the job stays open."""
    if data.payment:
        from backend.services.stepup import assert_payment_pin
        await assert_payment_pin(db, current)   # PR B (L1): Teckli Go's PIN, before the key is claimed
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "orders.finish")
    if claim.replay is not None:
        return claim.replay
    try:
        result = await _finish_order(order_id, data, db, current)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def _finish_order(order_id: str, data: FinishIn, db: AsyncSession, current: Employee):
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id).with_for_update()
        .options(selectinload(Order.client), selectinload(Order.device), selectinload(Order.assigned_to),
                 selectinload(Order.manager), selectinload(Order.lines)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    target = data.status
    if not target:
        term = (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == current.org_id, OrderStatus.is_terminal == True,  # noqa: E712
            OrderStatus.active == True, OrderStatus.status_group == "closed",  # noqa: E712
            OrderStatus.record_type == "work_order").order_by(OrderStatus.sort_order))).scalars().first()
        if not term:
            raise HTTPException(409, "No finishing status is set up for jobs.")
        target = term.key
    p = data.payment
    from backend.services.order_money import balance_due as _bd
    due_before = q2(await _bd(db, order))
    # Every gate first, with the payment counted as taken: a job that can't close takes no money.
    # (Running timers stop here and are billed, so the amount below is checked against them.)
    await _apply_status_change(db, current, order, target, check_only=True, assume_paid=bool(p))
    if p:
        _timers_raise(order, due_before, q2(await _bd(db, order)), await _org_fmt(db, current.org_id), p.amount)
    paid = None
    if p:
        from backend.services.auth import has_perm
        if not await has_perm(db, current, "can_take_payments"):
            raise HTTPException(403, "Your role can't take payments.")
        from backend.models import Account
        from backend.routers.cash import post_order_payment
        from backend.services.order_money import balance_due, reader_charge_in_flight
        if await reader_charge_in_flight(db, order.id):
            raise HTTPException(409, "A card reader charge for this job is still in progress. "
                                     "Finish or cancel it on the reader first.")
        if p.method not in ("cash", "cashless", "card"):
            raise HTTPException(400, "Pay by cash or card here.")
        remaining = q2(await balance_due(db, order))
        if not p.amount or p.amount <= 0:
            raise HTTPException(400, "Payment amount must be positive")
        if q2(p.amount) > remaining:
            raise HTTPException(400, f"That's more than is owed. The balance due is {group_amount(max(remaining, 0))}.")
        acc = (await db.execute(select(Account).where(
            Account.id == p.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
        if not acc:
            raise HTTPException(404, "Cashbox not found")
        _pay, fee = await post_order_payment(db, current.org_id, order, q2(p.amount), acc, p.method,
                                             actor_id=current.id)
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "order", order.id,
                               f"Payment {q2(p.amount)} via {p.method} to {acc.name}")
        await db.flush()
        paid = {"amount": q2(p.amount), "method": p.method, "fee": fee, "account": acc.name}
    # The payment's receipt (customer + staff) is queued in this transaction, before the close
    # commits it (WO-08: it ran after the commit, so a crash in between kept the money and lost the
    # receipt). A refused close rolls the receipt back with the payment.
    pushes: list = []
    if paid:
        from backend.services.notification_rules import queue_payment_received
        await queue_payment_received(db, current.org_id, [order.id], current.id, push_later=pushes)
    # The close commits the payment with it (a part payment that leaves money owed is refused here,
    # and rolls the payment back).
    res = await _apply_status_change(db, current, order, target)
    if pushes:
        from backend.services.push import dispatch_deferred
        await dispatch_deferred(db, pushes)
    return {"ok": True, "status": target, "payment": paid,
            "order": res if isinstance(res, dict) else None}


class NotifyIn(BaseModel):
    channel: str = "email"          # email|sms
    subject: Optional[str] = None
    body: str


@router.post("/{order_id}/notify")
async def notify_order_customer(
    order_id: str, data: NotifyIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_send_sms")),
):
    """Message button: email/SMS the customer about this order.

    Goes through the notification outbox (audit NTF-03): the message is saved on the job's history
    (trigger_event "manual"), the customer's consent and STOP are honoured, a first text carries
    the opt-out line, and it is sent straight away with the same claim, retry and record as every
    other message. The answer says what really happened: ``status`` is sent | retrying (the
    provider failed; the outbox tries again) | dead | skipped (no contact, no consent) | waiting.

    A retry with the same Idempotency-Key gets the first answer instead of a second message
    (CLI-03)."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.notify",
                          {"order_id": order_id, "message": data.model_dump(mode="json")},
                          lambda: _notify_order_customer(order_id, data, db, current))


async def _notify_order_customer(order_id: str, data: NotifyIn, db: AsyncSession, current: Employee):
    from backend.models import NotificationLog
    from backend.services import notification_rules as _nr
    from backend.services.notifications import channel_consented
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Order not found")
    if data.channel not in ("email", "sms", "whatsapp"):
        raise HTTPException(422, "channel must be email or sms")
    client = None
    if o.client_id:
        client = (await db.execute(select(Client).where(
            Client.id == o.client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    recipient = None
    if client:
        recipient = client.email if data.channel == "email" else client.phone
    if not recipient:
        from backend.services.wording import channel_contact
        raise HTTPException(422, f"No {channel_contact(data.channel)} on file for this customer")
    body = await _nr.with_opt_out(db, current.org_id, o.client_id, data.channel, data.body)
    log = NotificationLog(org_id=current.org_id, scope="client", channel=data.channel, trigger_event="manual",
                          order_id=o.id, client_id=o.client_id, recipient=recipient,
                          subject=data.subject, body=body, send_at=now_utc())
    if channel_consented(client, data.channel):
        log.status = "scheduled"
    else:
        log.status, log.error = "skipped", f"No customer consent for {data.channel}"
    db.add(log)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", o.id, f"{data.channel.upper()} message to customer")
    await db.commit()
    status = log.status if log.status == "skipped" else await _nr.deliver_now(db, org_id=current.org_id,
                                                                               log_id=log.id)
    delivery = "outbox"
    if data.channel == "email":
        from backend.config import settings as _settings
        from backend.models import EmailConnection
        if (await db.execute(select(EmailConnection.id).where(
                EmailConnection.org_id == current.org_id, EmailConnection.connected == True)  # noqa: E712
                .limit(1))).first():
            delivery = "oauth"
        else:
            delivery = "smtp" if _settings.SMTP_HOST else "simulated"
    elif data.channel in ("sms", "whatsapp"):
        delivery = "twilio"
    err = (await db.execute(select(NotificationLog.error, NotificationLog.last_error).where(
        NotificationLog.id == log.id))).first()
    out = {"ok": status == "sent", "status": status, "channel": data.channel, "recipient": recipient,
           "delivery": delivery, "message_id": log.id,
           "error": (err.error or err.last_error) if err and status != "sent" else None}
    if out["ok"]:
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, data.body, order_id=o.id)
    return out


class SendDocIn(BaseModel):
    channel: Optional[str] = None     # auto (default) | email | sms


async def _estimate_pdf(db, org_id: str, order) -> bytes:
    """The estimate as a PDF (lines, totals), for the Send estimate email."""
    from backend.routers.printing import _org_lang, _org_name
    from backend.services import printing
    lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars().all()
    rows = [[l.description or "", f"{float(l.qty or 0):g}", f"{float(l.unit_price or 0):.2f}",
             f"{float(l.total or 0):.2f}"] for l in lines]
    client = (await db.execute(select(Client).where(Client.id == order.client_id))).scalar_one_or_none() \
        if order.client_id else None
    meta = [("For", client.name if client else None),
            ("Date", order.created_at.strftime("%Y-%m-%d") if order.created_at else None)]
    return printing.render_document(
        title="Estimate", org_name=await _org_name(db, org_id), lang=await _org_lang(db, org_id),
        number=order.order_number, meta=[m for m in meta if m[1]],
        headers=["Description", "Qty", "Unit", "Total"], rows=rows,
        totals=["", "", "Total", f"{float(order.total or 0):.2f}"])


@router.post("/{order_id}/send-estimate")
async def send_estimate(
    order_id: str,
    data: SendDocIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """I6 — "Send estimate": text or email the customer the link to approve it online. Email
    also carries the estimate as a PDF. Says honestly whether it went out."""
    from backend.services.customer_messages import send_to_customer, track_link
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, o)
    if not o.is_estimate:
        raise HTTPException(400, "This is a work order, not an estimate")
    from backend.routers.public import _already_decided
    if await _already_decided(db, o):
        raise HTTPException(409, "The customer already answered this estimate, so the link can't be used again.")
    if data.channel and data.channel not in ("auto", "email", "sms"):
        raise HTTPException(422, "channel must be auto, email or sms")
    from backend.services import track_links
    if await track_links.ensure_link(db, o) is None:     # PR F: staff turned the link off
        raise HTTPException(409, track_links.TURNED_OFF_MESSAGE)
    client = (await db.execute(select(Client).where(
        Client.id == o.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if o.client_id else None
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    shop = org.name if org else "Your repair shop"
    from backend.services.currency import org_formatter
    body = (f"{shop}: your estimate {o.order_number} for {org_formatter(org)(o.total)} is ready. "
            f"Review and approve it here: {track_link(o)}")
    from backend.services.customer_messages import pick_channel
    attachment = None
    if await pick_channel(db, current.org_id, client, data.channel) == "email":
        attachment = (f"estimate-{o.order_number}.pdf", await _estimate_pdf(db, current.org_id, o), "application/pdf")
    delivery = await send_to_customer(db, org_id=current.org_id, client=client, body=body,
                                      subject=f"Estimate {o.order_number} from {shop}", channel=data.channel,
                                      order_id=o.id, trigger_event="estimate_sent", attachment=attachment,
                                      saved=False)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", o.id, f"Estimate sent to customer: {delivery['message']}")
    ok = delivery["status"] == "sent"
    await db.commit()
    if ok:
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, body)
    return {"ok": ok, "delivery": delivery}


def mark_shared(order: Order) -> None:
    """The customer has been given this version of the estimate, so they may answer it
    (public._may_answer). A new version is theirs to answer only once it is shared too."""
    if order.is_estimate:
        order.estimate_shared_revision = order.estimate_revision or 1


async def _move_to_sent(db, current, order_id: str) -> None:
    """A shared draft becomes Sent, by someone who could move it there themselves. Called through
    estimate_sharing.move_to_sent, in a session of its own: a refusal raises HTTPException."""
    from backend.routers.public import _already_decided
    if not await has_perm(db, current, "can_edit_tickets"):     # what PATCH /{order_id}/status asks for
        return
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id).options(
        selectinload(Order.client), selectinload(Order.device), selectinload(Order.assigned_to),
        selectinload(Order.manager), selectinload(Order.lines)))).scalar_one_or_none()
    if order is None or order.archived or await _already_decided(db, order):
        return
    if sent := await _sent_status(db, order):
        await _apply_status_change(db, current, order, sent)


async def _sent_status(db, order) -> Optional[str]:
    """The status an estimate moves to once the customer has it, or None when it is past a draft
    already (or the shop has no such status). With a list of statuses customers may approve in
    (Settings), only one of those, and never away from one: sending must not take the answer away."""
    raw = (await db.execute(select(Organisation.oe_approval_statuses).where(
        Organisation.id == order.org_id))).scalar_one_or_none() or ""
    allowed = {k.strip() for k in raw.split(",") if k.strip()}
    rows = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == order.org_id, OrderStatus.record_type == "estimate",
        OrderStatus.active == True).order_by(OrderStatus.sort_order))).scalars().all()  # noqa: E712
    now = next((s for s in rows if s.key == order.status), None)
    if now is not None and now.status_group not in ("new", "in_progress"):
        return None
    if now is not None and now.shows_accept and not allowed:
        return None
    waiting = [s for s in rows if s.status_group in ("pending", "ready")
               and (s.key in allowed if allowed else s.shows_accept)]
    return next((s.key for s in waiting if s.key == "est_sent"), waiting[0].key if waiting else None)


class DuplicateOrderIn(BaseModel):
    # Optional scheduling for the new copy. "Schedule from" / "Schedule to" map to
    # the order's scheduled_for / scheduled_to columns. Omit both to create an
    # unscheduled draft (the historical behaviour).
    scheduled_for: Optional[str] = None
    scheduled_to: Optional[str] = None


@router.post("/{order_id}/duplicate", status_code=201)
async def duplicate_order(
    order_id: str,
    request: Request,
    data: DuplicateOrderIn = DuplicateOrderIn(),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Clone a work order into a new editable job: same client, asset (device),
    location, priority, complaint, type, industry template and all service/product
    lines. Payments, invoices, signature and status history are NOT copied — the
    copy starts fresh so it can be re-scheduled and worked. Scheduling is optional:
    pass ``scheduled_for`` / ``scheduled_to`` to book the copy straight onto the
    calendar, or omit them for an unscheduled draft. Stock is not deducted here
    (that happens when the copy is actually worked).

    The copy is a new job like any other (WO-05): it starts in the shop's starting status for its
    type (WO-06), respects one-open-ticket-per-asset (Q27), and gets the create audit row,
    notifications, commissions, automations and checklists. A double tap with the same
    Idempotency-Key returns the first copy (CLI-03)."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.duplicate",
                          {"order_id": order_id, "data": data.model_dump(mode="json")},
                          lambda: _duplicate_order(order_id, data, db, current))


async def _duplicate_order(order_id: str, data: DuplicateOrderIn, db: AsyncSession, current: Employee):
    sched_for = await parse_wall_dt(db, current.org_id, None, data.scheduled_for, "scheduled_for") if data.scheduled_for else None
    sched_to = await parse_wall_dt(db, current.org_id, None, data.scheduled_to, "scheduled_to") if data.scheduled_to else None
    if sched_for and sched_to and sched_to < sched_for:
        raise HTTPException(400, "Schedule to must be on or after schedule from")
    src = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)))).scalar_one_or_none()
    if not src:
        raise HTTPException(404, "Order not found")
    await assert_perm(db, current, "can_create_estimates" if src.is_estimate else "can_create_tickets")
    if not src.is_estimate:
        from backend.services.billing import assert_can_add_job
        await assert_can_add_job(db, current.org_id)
    # A copy is a new job, so it needs a customer where a new job does.
    from backend.routers.forms import needs_customer
    if await needs_customer(db, current.org_id, src.type_id, src.client_id, src.device_id):
        raise HTTPException(422, f"New jobs need a customer. Add one to {src.order_number} first, then copy it.")

    number = await job_number(db, current.org_id, bool(src.is_estimate))

    new_lines = []
    labour = parts = 0.0
    import uuid as _uuid
    _groups: dict = {}   # each kit on the copy gets its own group id
    from backend.routers.engage import redemption_kind
    from backend.services.stock_rows import tracked_ids
    _tracked = await tracked_ids(db, [l.ref_id for l in src.lines if l.kind == "product"], moves=False)
    for l in src.lines:
        if l.kind == "refund":
            continue            # money given back on the old job isn't a discount on the copy
        if redemption_kind(l):
            # a gift card / coupon / points the customer spent on the old job: the copy took none
            # of it, so it gets no discount, and deleting such a line there would hand back value
            # it never took
            continue
        _owes = l.kind == "product" and l.ref_id and not src.is_estimate
        _gid = (_groups.setdefault(l.bundle_group_id, str(_uuid.uuid4())) if l.bundle_group_id else None)
        nl = OrderLine(
            bundle_group_id=_gid, bundle_name=l.bundle_name, bundle_print_mode=l.bundle_print_mode,
            bundle_price_locked=l.bundle_price_locked, bundle_qty=l.bundle_qty,
            bundle_std_price=l.bundle_std_price,
            line_type=l.line_type, ref_id=l.ref_id, description=l.description,
            qty=l.qty, unit_price=l.unit_price, cost_price=l.cost_price, kind=l.kind,
            technician_id=l.technician_id, work_share=l.work_share,
            warranty_days=l.warranty_days, discount=l.discount, discount_type=l.discount_type,
            discount_paid_by=l.discount_paid_by, tax_id=l.tax_id, tax_rate=l.tax_rate,
            tax_mode=l.tax_mode, total=l.total,
            # The copy takes no stock: its products are owed (pending) until written off, so
            # removing one later can't "return" units it never held.
            pending_stock=float(l.qty or 0) if _owes and l.ref_id in _tracked else 0.0,
            stock_draws={"untracked": float(l.qty or 0)} if _owes and l.ref_id not in _tracked else None,
            discount_by_id=l.discount_by_id)   # a copied discount stays with whoever gave it
        new_lines.append(nl)
        if l.line_type == "labour":
            labour += l.total
        elif l.line_type == "part":
            parts += l.total
        else:
            labour += l.total

    initial_status = await initial_job_status(db, current.org_id, is_estimate=bool(src.is_estimate),
                                              type_id=src.type_id)
    if not src.is_estimate:
        await assert_asset_free(db, current.org_id, src.device_id)
    # The copy keeps the technician and the manager (like split and continue; CLI-02: not someone who
    # has left), and a creator who sees only their own work orders stays on it (creator_rule).
    from backend.services.creator_rule import creator_on_new_order
    _dup_assignee, _dup_manager = await creator_on_new_order(
        db, current, await active_employee_id(db, current.org_id, src.assigned_to_id),
        await active_employee_id(db, current.org_id, src.manager_id))
    dup = Order(
        order_number=number, org_id=current.org_id,
        public_token=await unique_public_token(db),   # 144cu — fresh unique track link, never reuse the source's
        client_id=src.client_id, device_id=src.device_id, location_id=src.location_id,
        priority=src.priority, complaint=src.complaint, diagnosis=src.diagnosis,
        assigned_to_id=_dup_assignee, manager_id=_dup_manager,
        type_id=src.type_id,
        # an unlock code stays with the item, it isn't copied from job to job
        template_key=src.template_key,
        custom_data=locked_codes.without_codes(src.custom_data, await locked_codes.code_fields(
            db, current.org_id, src.type_id)),
        status=initial_status, is_estimate=src.is_estimate,
        scheduled_for=sched_for, scheduled_to=sched_to,
        labour_total=labour, parts_total=parts, total=labour + parts,
        lines=new_lines,
    )
    await stamp_new_job(db, dup)
    db.add(dup)
    await db.flush()
    db.add(OrderStatusLog(order_id=dup.id, from_status=None, to_status=initial_status, changed_by_id=current.id))
    from backend.routers.feed import log_system_event
    from backend.services.audit import record as _audit
    await record_job_created(db, current.org_id, current.id, dup, source="duplicate", from_order=src.order_number)
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.duplicate",
                 entity_type="order", entity_id=dup.id,
                 diff={"from": src.order_number, "to": dup.order_number})
    await log_system_event(db, current.org_id, "order", dup.id,
                           f"Duplicated from {src.order_number}")
    _pushes = await _queue_created_messages(db, current, dup)   # WO-08: saved with the job
    await db.commit()
    await db.refresh(dup)
    await _new_job_steps(db, current, dup, pushes=_pushes)
    return {"ok": True, "id": dup.id, "order_number": dup.order_number,
            "from_order_number": src.order_number, "line_count": len(new_lines),
            "scheduled_for": dup.scheduled_for.isoformat() if dup.scheduled_for else None,
            "scheduled_to": dup.scheduled_to.isoformat() if dup.scheduled_to else None}


@router.post("/{order_id}/public-link")
async def ensure_public_link(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """Return the public tracking link for an order, to give to the customer: for an estimate that
    is sharing it, so they may answer this version and a draft becomes Sent. Mints a cryptographically
    secure token the first time it's requested. Older or seeded orders may not
    have a token yet; this makes "Copy public link" always work. The token is
    unguessable (``secrets.token_urlsafe``) so the link can be shared with the
    customer without exposing the order id."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)   # SEC-06: a job the caller may act on
    if not order.public_token:
        was_revoked = order.public_token_revoked_at is not None
        order.public_token = await unique_public_token(db)   # 144cu — collision-checked; clears a revoke
        await _link_note(db, current, order, "order.track_link_created", was_revoked)
        await db.commit()
    out = {"token": order.public_token, "path": f"/track/{order.public_token}"}
    from backend.routers.public import _already_decided
    if order.is_estimate and not await _already_decided(db, order):
        if order.estimate_shared_revision != (order.estimate_revision or 1):
            mark_shared(order)
            from backend.routers.feed import log_system_event
            await log_system_event(db, current.org_id, "order", order.id, "Estimate link copied to share with the customer")
            await db.commit()
        from backend.services.estimate_sharing import move_to_sent
        await move_to_sent(db, current.org_id, current.id, order.id)
    return out


async def _link_note(db, current: Employee, order: Order, action: str, was_revoked: bool) -> None:
    """Activity log (PR L/F): the job's tracking link was created, rotated or turned off."""
    from backend.services.audit import record
    await record(db, org_id=current.org_id, actor_id=current.id, action=action, entity_type="order",
                 entity_id=order.id, diff={"has_link": [None, bool(order.public_token_hash)],
                                           "revoked": [was_revoked, order.public_token_revoked_at is not None]})


@router.post("/{order_id}/public-link/rotate")
async def rotate_public_link(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """C: mint a fresh public token, invalidating every previously-shared link for
    this order (improves on Orderry, whose copied links can't be revoked)."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)   # SEC-06: a job the caller may act on
    was_revoked = order.public_token_revoked_at is not None
    order.public_token = await unique_public_token(db)   # 144cu — collision-checked; clears a revoke
    await _link_note(db, current, order, "order.track_link_rotated", was_revoked)
    await db.commit()
    return {"token": order.public_token, "path": f"/track/{order.public_token}", "rotated": True}


@router.post("/{order_id}/public-link/revoke")
async def revoke_public_link(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_tickets")),
):
    """C: kill the public link entirely — the track page 404s until staff mint a new link. The
    revocation is remembered (PR F), so the public lookup and automatic sends never bring it back."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)   # SEC-06: a job the caller may act on
    from backend.services import track_links
    was_revoked = track_links.is_revoked(order)
    track_links.revoke(order)
    await _link_note(db, current, order, "order.track_link_revoked", was_revoked)
    await db.commit()
    return {"ok": True, "revoked": True}


class CreatePoIn(BaseModel):
    supplier_id: str
    auto_send: bool = False        # mark ordered + email the supplier
    only_shortfall: bool = True    # only order what's short on stock (else full line qty)


def _is_part_line(line) -> bool:
    """A physical part: a product, or a one-off line typed as a product. A one-off service is stored
    as labour, and fees, coupons and accepted "other" work as fees."""
    return line.line_type == "part" and (line.kind or "custom") in ("product", "custom")


@router.post("/{order_id}/create-po", status_code=201)
async def create_po_from_order(
    order_id: str,
    data: CreatePoIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Raise a purchase order for the parts this work order needs but doesn't have
    in stock. A part line with no catalog product is linked to the one product it plainly
    names, else becomes a new product (so stock can be tracked); the PO is linked back to
    this work order, and with auto_send it's marked ordered and emailed to the supplier.
    `delivery` says what really happened to the email. A retry with the same Idempotency-Key
    gets the first answer, so nothing is ordered or emailed twice."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.create_po",
                          {"order_id": order_id, **data.model_dump(mode="json")},
                          lambda: _create_po_from_order(order_id, data, db, current))


async def _on_order_for_job(db, org_id: str, order_id: str) -> dict:
    """{product id: units still to come} on open purchase orders raised or earmarked for this job."""
    from backend.models import POLine, PurchaseOrder
    out: dict = {}
    for part_id, ordered, received in (await db.execute(
            select(POLine.part_id, POLine.qty_ordered, POLine.qty_received)
            .join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
            .where(PurchaseOrder.org_id == org_id, PurchaseOrder.status.in_(("draft", "ordered", "partial")),
                   func.coalesce(POLine.reserved_order_id, PurchaseOrder.source_order_id) == order_id))).all():
        out[part_id] = out.get(part_id, 0.0) + max(float(ordered or 0) - float(received or 0), 0.0)
    return out


async def _held_for_job(db, org_id: str, order_id: str) -> dict:
    """{product id: units} this job holds in stock right now."""
    from backend.models import StockReservation
    out: dict = {}
    for r in (await db.execute(select(StockReservation).where(
            StockReservation.org_id == org_id, StockReservation.order_id == order_id,
            StockReservation.released == False))).scalars().all():  # noqa: E712
        if not (r.expires_at and r.expires_at < now_utc()):
            out[r.part_id] = out.get(r.part_id, 0.0) + float(r.qty or 0)
    return out


async def _link_part_lines(db, current, order) -> tuple[list, list]:
    """Give every part line without a catalog product one. Returns (created, linked) as [{id, name}]."""
    from backend.models import Part
    from backend.services import product_codes
    from backend.services.stock_consume import note_untracked
    from backend.services.stock_rows import tracked_ids
    created, linked = [], []
    todo = [ln for ln in order.lines if _is_part_line(ln) and not ln.ref_id]
    if todo and db.get_bind().dialect.name == "postgresql":
        # two jobs naming the same new part at once must end up on one product
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"job-parts:{current.org_id}"})
    for ln in todo:
        part = await product_codes.only_match(db, current.org_id, ln.description)
        if part:
            linked.append({"id": part.id, "name": part.name})
        else:
            if not await has_perm(db, current, "can_create_products"):
                raise HTTPException(403, f"“{ln.description}” isn't in the catalog yet and your role can't add "
                                         "products. Ask someone who can, then raise the purchase order.")
            part = Part(org_id=current.org_id, name=ln.description or "Part",
                        cost_price=ln.cost_price or 0.0, sell_price=ln.unit_price or 0.0)
            db.add(part)
            await db.flush()
            created.append({"id": part.id, "name": part.name})
        ln.ref_id, ln.kind = part.id, "product"     # so arrivals and later stock moves find it
    counted = await tracked_ids(db, [ln.ref_id for ln in todo], moves=False)
    if not order.is_estimate:
        for ln in todo:
            if ln.ref_id in counted:
                ln.pending_stock = ln.qty           # nothing was taken from stock for it yet
            else:
                note_untracked(ln, float(ln.qty or 0))
    return created, linked


async def _create_po_from_order(order_id: str, data: CreatePoIn, db: AsyncSession, current: Employee):
    from backend.models import Part, POLine, PurchaseOrder, Supplier
    from backend.routers.feed import log_system_event
    from backend.services import stock_rows
    from backend.services.audit import record as _audit

    if data.auto_send:      # the same right as sending it from the purchase order itself
        await assert_perm(db, current, "can_create_purchase_orders")
    # Locked, so a second click (another tab, another person) sees the first one's order.
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)).with_for_update(of=Order, key_share=True)
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    supplier = (await db.execute(select(Supplier).where(
        Supplier.id == data.supplier_id, Supplier.org_id == current.org_id))).scalar_one_or_none()
    if not supplier:
        raise HTTPException(404, "Supplier not found")

    created_parts, linked_parts = await _link_part_lines(db, current, order)

    # Units the job doesn't need to buy: coming, held for it, or free on the shelf. Used up line by line.
    covered = await _on_order_for_job(db, current.org_id, order_id) if data.only_shortfall else {}
    held = await _held_for_job(db, current.org_id, order_id) if data.only_shortfall else {}
    seen: set = set()
    needed = []          # (part_id, qty, unit_cost)
    counted = await stock_rows.tracked_ids(db, [l.ref_id for l in order.lines if _is_part_line(l)], moves=False)
    for l in order.lines:
        if not _is_part_line(l) or not l.ref_id:
            continue
        if l.ref_id not in counted:      # never short of it
            continue
        # What a job line took from stock needs no order; an estimate has taken nothing.
        want = float((l.qty if order.is_estimate else l.pending_stock) or 0)
        if data.only_shortfall:
            if want > 0 and l.ref_id not in seen:
                seen.add(l.ref_id)
                try:
                    shelf = await stock_rows.free(db, l.ref_id, order.location_id)
                except HTTPException:      # stock this person can't reach is no help to them
                    shelf = 0.0
                covered[l.ref_id] = covered.get(l.ref_id, 0.0) + max(shelf + held.get(l.ref_id, 0.0), 0.0)
            used = min(want, covered.get(l.ref_id, 0.0))
            covered[l.ref_id] = covered.get(l.ref_id, 0.0) - used
            short = want - used
        else:
            short = want or float(l.qty or 0)
        if short <= 1e-9:
            continue
        part = (await db.execute(select(Part).where(
            Part.id == l.ref_id, Part.org_id == current.org_id))).scalar_one_or_none()
        # B6: price the PO line from the PRODUCT's own known cost first (its moving average, then its
        # list cost), and only then the job line's cost — and only if that is above 0. The job line's
        # cost_price is a blend of units already drawn from stock, so it under-prices the units still
        # to buy (an average of 15 showed up as 11.67, or 5 when all were added at once); and a job
        # line cost of 0 can't be told from "never set", so it must not make the order line free. A
        # never-priced part with no job cost stays a BLANK line (received at its average on arrival),
        # never 0, so a work order can't raise a purchase order that books stock in free.
        job_cost = float(l.cost_price) if (l.cost_price or 0) > 0 else None
        needed.append((l.ref_id, short, cost_or_blank(part) or job_cost))

    if not needed:
        if not linked_parts:
            raise HTTPException(400, "Nothing to order. The parts on this job are in stock or already on order.")
        # Keep the link: the part is on the shelf, and the job can now use it from there.
        names = ", ".join(p["name"] for p in linked_parts)
        await log_system_event(db, current.org_id, "order", order.id, f"Matched to the catalog: {names}")
        await db.commit()
        return {"ok": True, "po_id": None, "po_number": None, "status": None, "supplier": supplier.name,
                "line_count": 0, "total": 0, "created_parts": [], "linked_parts": linked_parts,
                "sent": False, "delivery": None, "source_order": order.order_number}

    total = sum(qty * float(cost or 0) for _, qty, cost in needed)
    po = PurchaseOrder(
        supplier_id=supplier.id, location_id=order.location_id,
        org_id=current.org_id, po_number=await next_number(db, current.org_id, "po"),
        source_order_id=order.id, status="draft", workflow_status="po_draft",
        total=total, on_credit=True)
    db.add(po)
    await db.flush()
    lines = [POLine(po_id=po.id, part_id=part_id, qty_ordered=qty, unit_cost=cost) for part_id, qty, cost in needed]
    db.add_all(lines)

    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.create_po",
                 entity_type="order", entity_id=order.id,
                 diff={"po_number": po.po_number, "supplier": supplier.name, "lines": len(needed)})
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Purchase order {po.po_number} raised ({len(needed)} part(s)) for {supplier.name}")
    delivery = await _place_job_po(db, current, order, po, lines, supplier) if data.auto_send else None
    await db.commit()
    return {"ok": True, "po_id": po.id, "po_number": po.po_number, "status": po.status,
            "supplier": supplier.name, "line_count": len(needed), "total": total,
            "created_parts": created_parts, "linked_parts": linked_parts,
            # `sent` = placed with the supplier (kept for older clients); `delivery` is about the email
            "sent": po.status == "ordered", "delivery": delivery,
            "source_order": order.order_number}


async def _place_job_po(db, current, order, po, lines, supplier) -> dict:
    """Mark a job's new purchase order ordered, save it, then email the supplier. Over the shop's
    approval limit it stays a draft waiting for a manager, and nothing is emailed."""
    from backend.routers.feed import log_system_event
    from backend.routers.inventory import _guard_po_placement, _po_limit, _po_worth
    from backend.services.audit import record as _audit
    from backend.services.supplier_messages import email_po
    try:
        await _guard_po_placement(db, current, po, lines)
    except HTTPException as e:
        if e.status_code != 403:
            raise
        return {"status": "needs_approval", "to": None,
                "message": "It's over the approval limit, so it's a draft until a manager approves it. "
                           "Nothing was sent to the supplier."}
    po.status, po.workflow_status, po.ordered_at = "ordered", "po_ordered", now_utc()
    limit = await _po_limit(db, current.org_id)
    worth = await _po_worth(db, po, lines)
    if limit and worth > limit:
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="po.approve",
                     entity_type="purchase_order", entity_id=po.id,
                     diff={"po_number": po.po_number, "total": worth})
    await db.commit()       # before the email: a mail failure must not undo the order
    delivery = await email_po(db, po, supplier, actor_id=current.id)
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Purchase order {po.po_number}: " + (
                               "emailed to the supplier" if delivery["status"] == "sent"
                               else "marked ordered, not emailed to the supplier"))
    return delivery


# ── 144as — reserve on-hand stock for a work order (a timed hold) ───────────────
# Complements create-po: a PO covers what's *short*, a reservation earmarks what's already
# *in stock* so another job can't grab it while this one waits. Orderry/Tekmetric both let you
# reserve parts to a job; we add an auto-expiring hold so stale reservations free themselves.
class ReserveForOrderIn(BaseModel):
    hold_days: int = 7


@router.post("/{order_id}/reserve-stock", status_code=201)
async def reserve_stock_for_order(
    order_id: str,
    data: ReserveForOrderIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reserve_stock")),
):
    """Reserve the in-stock parts this work order needs, for `hold_days`. Reserves only up to
    the quantity each product line still needs that isn't already held for this job, and never
    more than is free at the order's location. Returns what was held and what was short."""
    from datetime import timedelta
    from backend.models import Part, StockReservation

    # council M7: holds past their date used to block until someone opened the reservations list.
    # First, before the job is loaded: the sweep commits, and a commit after the job's row lock
    # (#108) would drop it and let a second reserve click in.
    from backend.routers.inventory import _release_expired
    await _release_expired(db, current.org_id)

    # Lock the job first (Order FOR NO KEY UPDATE, then its stock rows sorted by product): two
    # reserve clicks at once each read "nothing held yet" and together held twice what the job
    # needs. NO KEY UPDATE, like the money paths, so rows that only reference the job by FK
    # (invoices, holds) don't queue behind it.
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .options(selectinload(Order.lines)).with_for_update(of=Order, key_share=True))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # Q20: a closed or locked job takes no new holds
    hold_days = max(1, min(int(data.hold_days or 7), 180))

    # how much is already actively held for this order, per part (don't double-reserve)
    held = await _held_for_job(db, current.org_id, order_id)
    now = now_utc()

    # roll up the quantity each catalog part is needed in, across this order's product lines
    need: dict[str, float] = {}
    # a part that isn't a catalog product has no stock to hold: named, so the screen can say so
    not_in_catalog = [l.description for l in order.lines if _is_part_line(l) and not l.ref_id]
    for l in order.lines:
        if l.line_type != "part" or l.kind != "product" or not l.ref_id:
            continue
        # what the job already took from stock needs no hold; an estimate has taken nothing
        need[l.ref_id] = need.get(l.ref_id, 0) + ((l.qty if order.is_estimate else l.pending_stock) or 0)

    reserved, short = [], []
    part_names = await names_by_id(db, Part.id, Part.name, list(need),
                                   org_col=Part.org_id, org_id=current.org_id)
    # product-id order, so two jobs needing the same products lock their stock rows the same way
    # round (a job needing [X, Y] and one needing [Y, X] deadlocked)
    from backend.services import stock_locks
    await stock_locks.hold(db, [(p, order.location_id) for p in need])
    for part_id, qty_needed in sorted(need.items()):
        want = qty_needed - held.get(part_id, 0)      # still to hold for this job
        from backend.services import stock_rows
        if want <= 0 or not await stock_rows.tracked(db, part_id):
            continue
        # lock the rows before counting (stock_consume.lock_rows order): two jobs reserving the
        # last unit at once both used to get it
        await stock_rows.rows(db, part_id, order.location_id, lock=True)
        free = await stock_rows.free(db, part_id, order.location_id)
        take = min(want, max(free, 0))
        if take <= 0:
            short.append({"part": part_names.get(part_id, part_id), "needed": want, "free": max(free, 0)})
            continue
        await stock_rows.reserve(db, part_id, order.location_id, take, ref_type="order", ref_id=order.id)
        db.add(StockReservation(org_id=current.org_id, part_id=part_id, location_id=order.location_id,
                                order_id=order_id, qty=take,
                                expires_at=now + timedelta(days=hold_days)))
        reserved.append({"part": part_names.get(part_id, part_id), "qty": take})
        if take < want:
            short.append({"part": part_names.get(part_id, part_id), "needed": want - take, "free": 0})

    if reserved:
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "order", order_id,
                               f"Reserved {sum(r['qty'] for r in reserved):g} unit(s) of stock for {hold_days} day(s)")
    await db.commit()
    return {"ok": True, "reserved": reserved, "short": short, "hold_days": hold_days,
            "not_in_catalog": not_in_catalog}


@router.get("/{order_id}/reservations")
async def order_reservations(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Active (not released, not expired) stock holds for this work order."""
    from backend.models import Part, StockReservation
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    now = now_utc()
    rows = (await db.execute(select(StockReservation).where(
        StockReservation.org_id == current.org_id, StockReservation.order_id == order_id,
        StockReservation.released == False))).scalars().all()  # noqa: E712
    part_names = await names_by_id(db, Part.id, Part.name, [r.part_id for r in rows],
                                   org_col=Part.org_id, org_id=current.org_id)
    out = []
    for r in rows:
        if r.expires_at and r.expires_at < now:
            continue
        out.append({"id": r.id, "part": part_names.get(r.part_id, r.part_id), "qty": r.qty,
                    "expires_at": r.expires_at.isoformat() if r.expires_at else None})
    return {"items": out}


async def _archive_checks(db, current, order, do_refund):
    """The refusals of archiving one job, changing nothing (the bulk preview runs them too).
    Returns (the cash/card payments to give back, the net amount refundable)."""
    from backend.models import Payment

    # Issued credit notes on this order's invoices put credit on the client's ledger; archiving
    # zeroes the order's charge, so leaving them would hand the client phantom credit. They are
    # canceled first, the same rule as deleting an invoice.
    from backend.models import CreditNote, Invoice as _Inv, InvoiceOrder as _IO
    _inv_ids = select(_Inv.id).where(_Inv.org_id == current.org_id, (_Inv.order_id == order.id) | _Inv.id.in_(
        select(_IO.invoice_id).where(_IO.order_id == order.id)))
    _notes = (await db.execute(select(CreditNote.number).where(
        CreditNote.invoice_id.in_(_inv_ids), CreditNote.status == "issued"))).scalars().all()
    if _notes:
        raise HTTPException(409, f"This order's invoice has issued credit notes ({', '.join(sorted(_notes))}). "
                                 "Cancel them first, then archive the order.")
    # Card money taken on a reader goes back on the reader (Card reader payments › Refund), not as
    # a cash refund here — booking it here too would let the reader refund it a second time.
    from backend.services.order_money import reader_charge_in_flight, unrefunded_reader_money
    if await reader_charge_in_flight(db, order.id):
        raise HTTPException(409, "A card reader charge for this order is still in progress. "
                                 "Finish or cancel it on the reader first.")
    if do_refund and await unrefunded_reader_money(db, order.id) > 0:
        raise HTTPException(409, "This order was paid on a card reader. Refund the card payment on the "
                                 "reader first (Card reader payments › Refund), then archive the order.")

    # A3: deletion dependency chain — never orphan money. Compute net unrefunded
    # payments first; if there is money on the order and the caller did not ask to
    # refund it, block with a clear message instead of silently detaching it.
    # Only real cash/card payments are refundable here — payments settled on the client's own
    # balance (method="balance") never put cash in the till, so refunding them as cash would hand
    # the customer money they never paid. (Those settle by reversing the ledger, handled elsewhere.)
    # FIN-09: gift-card money isn't refunded as cash either: it goes back to the card (below).
    _pays = (await db.execute(select(Payment).where(
        Payment.order_id == order.id, Payment.kind.in_(["payment", "prepayment"]),
        Payment.method.notin_(("balance", "gift_card"))))).scalars().all()
    _refunded_already = (await db.execute(select(func.coalesce(func.sum(Payment.amount), 0.0)).where(
        Payment.order_id == order.id, Payment.kind == "refund",
        func.coalesce(Payment.method, "").notin_(("balance", "gift_card"))))).scalar() or 0.0
    _net = q2(sum(p.amount for p in _pays) - abs(_refunded_already))
    if _net > 0:       # an overpayment that already paid something else isn't given back again
        from backend.services.ledger import overpayment_spent
        _net = q2(max(0.0, _net - await overpayment_spent(db, order)))
    if _net > 0 and not do_refund:
        raise HTTPException(409, "This order has payments on it. Delete with refund, "
                                 "or void the payments first.")
    # B-05: deleting a paid job gives the money back, so the actor must be allowed to refund — the
    # same gate as the refund endpoint (take payments, or see finance). A "delete jobs" role with
    # neither used to trigger an auto-refund it could never make by hand.
    if _net > 0 and do_refund and not (
            await has_perm(db, current, "can_make_client_payments")
            or await has_perm(db, current, "can_view_finance")):
        raise HTTPException(403, "This order has payments on it, and your role can't give money "
                                 "back to customers. Ask someone who takes payments to delete it, "
                                 "or have the payments voided first.")
    return _pays, _net


async def _archive_order(db, current, order_id, reason, do_refund):
    # Row lock (B1): two archive-with-refund requests at once both saw the same unrefunded
    # balance and refunded it twice.
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if order.archived:
        raise HTTPException(400, "Order is already archived")

    from backend.models import Account, Payment
    _pays, _net = await _archive_checks(db, current, order, do_refund)

    refunded = 0.0
    refunds_by_account: list = []
    if do_refund and _net > 0:
        # W3-C: each cashbox gives back what it took for this job (less what it already refunded),
        # never everything from the first payment's account — card money goes back to the card,
        # cash to the drawer. A drawer that no longer holds the cash is refused, never driven
        # negative.
        per: dict = {}
        for p in _pays:
            if p.account_id:
                per[p.account_id] = q2(per.get(p.account_id, 0) + float(p.amount or 0))
        for acc_id, amt in (await db.execute(select(Payment.account_id, func.sum(func.abs(Payment.amount))).where(
                Payment.order_id == order_id, Payment.kind == "refund", Payment.account_id.isnot(None))
                .group_by(Payment.account_id))).all():
            per[acc_id] = q2(per.get(acc_id, 0) - float(amt or 0))
        plan = {k: v for k, v in per.items() if v > 0}
        # money that came in without an account, or refunded from a different one: settle the
        # difference against the largest accounts so the total is exactly what's unrefunded
        gap = q2(_net - sum(plan.values()))
        for acc_id in sorted(plan, key=lambda k: -plan[k]):
            if gap >= 0:
                break
            cut = min(plan[acc_id], -gap)
            plan[acc_id], gap = q2(plan[acc_id] - cut), q2(gap + cut)
        if gap > 0:
            first = next(iter(plan), None) or (await db.execute(select(Account.id).where(
                Account.org_id == current.org_id, Account.active == True))).scalars().first()  # noqa: E712
            if first:
                plan[first] = q2(plan.get(first, 0) + gap)
        accts = {a.id: a for a in (await db.execute(select(Account).where(
            Account.org_id == current.org_id, Account.id.in_(list(plan))).with_for_update())).scalars().all()}
        from backend.models import Transaction
        for acc_id, amt in plan.items():
            acct = accts.get(acc_id)
            if acct is None or amt <= 0 or (acct.payment_option or "") != "cash" \
                    or q2(float(acct.balance or 0)) >= amt:
                continue
            # only cash this job actually put into the drawer through the till (older or imported
            # payments with no cashbox entry never moved the drawer's balance)
            took = (await db.execute(select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.org_id == current.org_id, Transaction.account_id == acc_id,
                Transaction.ref_type == "order", Transaction.ref_id == order_id,
                Transaction.txn_type == "invoice_payment", Transaction.status != "deleted"))).scalar() or 0
            if q2(float(took)) > 0:
                raise HTTPException(409, f"{group_amount(amt)} has to go back to the customer from the “{acct.name}” cashbox, "
                                         f"but it holds only {group_amount(float(acct.balance or 0))}. Put the cash back in "
                                         "the cashbox (or move it there), then delete the job.")
        # Money leaves these cashboxes as in any refund: the same right, and an open drawer.
        from backend.services import refunds
        for acc_id, amt in plan.items():
            if amt > 0 and accts.get(acc_id) is not None:
                await refunds.assert_refund_right(db, current, accts[acc_id])
                await refunds.require_drawer(db, current.org_id, accts[acc_id], order.location_id)
        from backend.routers.cash import system_posting
        from backend.routers.returns import book_refund
        for acc_id, amt in plan.items():
            acct = accts.get(acc_id)
            if acct is None or amt <= 0:
                continue
            # Each cashbox gives back what it took for this job: the system picks the account, not
            # the cashier, so a till-only role can still delete a job paid by card (re-review N4).
            with system_posting(db):
                await book_refund(db, current, order, acct, amt, reason=reason,
                                  reference=f"Archive refund: {reason}")
            refunds_by_account.append({"account_id": acct.id, "account": acct.name, "amount": amt})
            refunded = q2(refunded + amt)

    # FIN-09: what gift cards paid on the job goes back to the cards, before the invoice clean-up
    # below (an invoice whose money is all given back can then be cancelled).
    if not order.is_estimate:
        from backend.routers.engage import return_all_gift_cards
        await return_all_gift_cards(db, current.org_id, order, current.id, "job deleted")

    # What was paid from the customer's balance is credit again (the charge is zeroed below), so it
    # comes off what the job was paid too: a restored job showed as paid by credit already given back.
    from backend.services.invoice_money import refund_payments
    from backend.services.ledger import credit_paid
    from backend.services.order_money import net_paid
    _credit_back = min(await credit_paid(db, order.id), await net_paid(db, order.id))
    if _credit_back > 0:
        await refund_payments(db, order, _credit_back, method="balance", received_by_id=current.id,
                              reference="Back to the customer's balance: job deleted")

    order.archived = True
    order.archive_reason = reason
    order.archived_at = now_utc()
    order.archived_by_id = current.id
    # Zero out any outstanding charge this order posted to the client ledger — an archived order
    # must not leave a phantom receivable (mirrors the reopen path: target charge = 0).
    if not order.is_estimate and order.client_id:
        from backend.services.ledger import order_charge_net, post_contact_ledger
        _net = await order_charge_net(db, order.client_id, order.id)
        if q2(_net):
            await post_contact_ledger(
                db, current.org_id, order.client_id, "charge", q2(-_net),
                note=f"Order {order.order_number} archived", ref_type="order", ref_id=order.id,
                created_by_id=current.id)
    # W3-C: its invoices don't keep billing a deleted job. One that bills only this job, with its
    # money given back above, is cancelled; one shared with other jobs stops billing this one
    # (when none of this job's money sits on it).
    if not order.is_estimate:
        from backend.services.invoice_money import detach_order, invoices_for_order
        from backend.services.invoicing import invoice_orders
        for _inv in await invoices_for_order(db, order.id):
            _jobs = {o.id for o in await invoice_orders(db, _inv)} | ({_inv.order_id} if _inv.order_id else set())
            if _jobs <= {order.id}:
                if q2(float(_inv.amount_paid or 0)) <= 0 and q2(float(_inv.credited or 0)) <= 0:
                    _inv.status = "cancelled"
            else:
                try:
                    await detach_order(db, _inv, order.id)
                except HTTPException as kept:
                    # this job's money is on it: it stays, as the refund left it
                    logging.getLogger("tekly").info("order %s archived; invoice %s kept: %s",
                                                    order.id, _inv.id, kept.detail)
    # Re-review money N2 (FIN-03 bypass): a deleted job gives back the gift card value, coupon use
    # and points its redemption lines spent, exactly as deleting each line does (row-locked, capped
    # by what this job redeemed), and the lines go so a restore can't keep the discount for free.
    # Runs after the refund and the invoice clean-up above, so an invoice cancelled there no longer
    # holds the line. A line a sent or paid invoice still bills stays (as on line delete), but what it
    # spent goes back all the same (#226); restore spends it again (_restore_order).
    _kept_returned: list = []
    _kept_seen: set = set()
    if not order.is_estimate:
        from backend.models import OrderLine as _OL
        from backend.routers.engage import give_back_kept_line, give_back_redemption, redemption_kind
        from backend.services.invoice_money import locking_invoice, release_line
        _gone: set = set()
        _prev_total = float(order.total or 0)
        for _ln in (await db.execute(select(_OL).where(_OL.order_id == order_id)
                                     .order_by(_OL.id))).scalars().all():
            if _ln.id in _gone or not redemption_kind(_ln):
                continue
            if await locking_invoice(db, _ln.id):
                _kept_returned += await give_back_kept_line(db, current.org_id, order, _ln, _kept_seen)
                continue
            for _other in await give_back_redemption(db, current.org_id, order, _ln, current.id):
                if _other.id in _gone:
                    continue
                _gone.add(_other.id)
                await release_line(db, _other.id)
                await _audit_line(db, current, order_id, _other, "order.line_delete")
                await db.delete(_other)
        if _gone:
            await db.flush()
            await _recalc_order(db, order)
            await _log_amount_change(db, current.org_id, order, _prev_total)

    # Stock lock order: Order → StockLevel sorted by (part_id, location_id) → holds. Every stock row
    # this archive touches — what its lines drew and what it holds — is locked here, sorted, before
    # the lines are put back and the holds released below; putting a drawn Y back and then
    # releasing a held X (X < Y) took them in the reverse of a reserve needing [X, Y], and deadlocked.
    from backend.models import StockReservation
    from backend.services import stock_locks, stock_rows
    _hold_q = (select(StockReservation).where(
        StockReservation.org_id == current.org_id, StockReservation.order_id == order_id,
        StockReservation.released == False)  # noqa: E712
        .order_by(StockReservation.part_id, StockReservation.location_id))
    _holds = (await db.execute(_hold_q)).scalars().all()
    _stock_keys = {(_h.part_id, _h.location_id) for _h in _holds}
    if not order.is_estimate:
        _stock_keys |= {(p, order.location_id) for p in (await db.execute(select(OrderLine.ref_id).where(
            OrderLine.order_id == order_id, OrderLine.kind == "product"))).scalars().all()}
        _stock_keys |= {tuple(k) for k in (await db.execute(
            select(StockMovement.part_id, StockMovement.location_id).where(
                StockMovement.ref_id == order.id, StockMovement.ref_type == "order",
                StockMovement.movement_type.in_(("use", "return"))).distinct())).all()}
    await stock_locks.hold(db, _stock_keys)
    # Return consumed stock to inventory — archiving an order must not silently lose the parts it
    # deducted (reuses the same reversal the delete-line/reopen paths use). Safe against re-run:
    # archiving an already-archived order is rejected above.
    if not order.is_estimate:
        from backend.services import stock_consume
        from backend.services.job_returns import returned_on_lines
        _lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == order_id))).scalars().all()
        _back: dict = {}      # line id: units of it the customer had returned; they stay returned
        for _pid in sorted({_l.ref_id for _l in _lines if _l.kind == "product" and _l.ref_id}):
            _its = sorted((_l for _l in _lines if _l.kind == "product" and _l.ref_id == _pid), key=lambda x: x.id)
            _left = await returned_on_lines(db, order.id, _pid, _its)
            for _l in _its if _left else ():
                _back[_l.id] = max(min(_left, stock_consume.taken_qty(_l)), 0.0)
                _left -= _back[_l.id]
        for _l in _lines:
            if _l.kind == "product" and _l.ref_id:
                _ded = stock_consume.taken_qty(_l)
                if _ded > 0:
                    await _reverse_fulfillment(db, order, _l.ref_id, _ded)
                    # The parts are back on the shelf: the line no longer holds stock. Without this,
                    # restore -> archive (or delete the line) returned the same parts again.
                    _l.pending_stock = (_l.qty or 0) - stock_consume.untracked_qty(_l)
                    stock_consume.note_waiting_back(_l, _back.get(_l.id, 0.0))
    # Its stock holds go with it: an archived job must not keep its units reserved (up to 180
    # days) from every other job and transfer. Same release as the expiry sweep. Restore un-hides
    # only — reserve again by hand if the job still needs the parts.
    # The holds are locked after their stock rows (above) — the work-order draw locks the stock rows
    # and then takes units off these holds (an override), so locking the holds first deadlocked an
    # archive against a job drawing this one's units. Re-read locked: one drawn down meanwhile is
    # already released.
    _holds = (await db.execute(_hold_q.where(StockReservation.id.in_([_h.id for _h in _holds]))
                               .with_for_update().execution_options(populate_existing=True))).scalars().all()
    for _h in _holds:
        if _h.released:
            continue
        await stock_rows.reserve(db, _h.part_id, _h.location_id, -float(_h.qty or 0),
                                 ref_type="reservation", ref_id=_h.id)
        _h.released = True
    if not order.is_estimate:
        from backend.services.payroll import CommissionEngine
        await CommissionEngine(db, current.org_id).reverse_for_deletion(order)
    from backend.routers.feed import log_system_event
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.archive",
                 entity_type="order", entity_id=order.id,
                 diff={"reason": reason, "refunded": refunded,
                       # #226: what kept redemption lines gave back; restore spends exactly this again
                       **({"redemptions_returned": _kept_returned} if _kept_returned else {})})
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Order archived: {reason}" + (f" (refunded {refunded})" if refunded else ""))
    await db.commit()
    return {"ok": True, "id": order.id, "archived": True, "reason": reason, "refunded": refunded,
            "refunds": refunds_by_account}


class ArchiveIn(BaseModel):
    reason: str
    refund: bool = True


@router.post("/{order_id}/archive")
async def archive_order(
    order_id: str,
    data: ArchiveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_orders")),
):
    """Soft-delete a work order: refund any payments (with a reason) and move it to
    the archive. It stays visible to the owner in the archive with the reason, and
    is hidden from normal lists — it is never hard-deleted. (144-G: gated by
    can_delete_orders — default-allow, so only roles that explicitly deny it are blocked.)"""
    reason = (data.reason or "").strip()
    if not reason:
        raise HTTPException(422, "A reason is required to archive an order")
    return await _archive_order(db, current, order_id, reason, data.refund)


async def _restore_order(db, current, order_id):
    """144-G: reverse a soft-delete — un-hide the order and clear the archive stamp.
    Does NOT re-accrue commission reversed at archive time (a manager re-closes the
    order to re-earn it); un-deleting should never silently double-pay.
    ponytail: restore un-hides only, re-close to re-accrue commission."""
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
        .with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    if not order.archived:
        raise HTTPException(400, "Order is not archived")
    # #226: a redemption line a sent invoice kept on the deleted job gave its gift card value, coupon
    # use or points back then; the restored job keeps that discount, so it is spent again (row-locked),
    # or the restore is refused when it can't be (the card, coupon or points are gone meanwhile).
    from backend.models import AuditLog
    _arch = (await db.execute(select(AuditLog.diff).where(
        AuditLog.org_id == current.org_id, AuditLog.entity_type == "order", AuditLog.entity_id == order.id,
        AuditLog.action == "order.archive").order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1))).scalar_one_or_none() or {}
    if _arch.get("redemptions_returned"):
        from backend.routers.engage import respend_kept_redemptions
        await respend_kept_redemptions(db, current.org_id, order, _arch["redemptions_returned"])
    order.archived = False
    order.archive_reason = None
    order.archived_at = None
    order.archived_by_id = None
    if not order.is_estimate:
        from backend.services import stock_consume, stock_rows
        _lines = await _job_product_lines(db, order)
        _counted = await stock_rows.tracked_ids(db, [_l.ref_id for _l in _lines], moves=False)
        for _l in _lines:   # Track inventory switched off meanwhile: owed nothing
            if (_l.pending_stock or 0) > 0 and _l.ref_id not in _counted:
                stock_consume.note_untracked(_l, float(_l.pending_stock), back=stock_consume.waiting_back(_l))
                _l.pending_stock = 0
                stock_consume.note_waiting_back(_l)
    from backend.routers.feed import log_system_event
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.restore",
                 entity_type="order", entity_id=order.id, diff={"archived": False})
    await log_system_event(db, current.org_id, "order", order.id, "Order restored from archive")
    await db.commit()
    return {"ok": True, "id": order.id, "archived": False}


@router.post("/{order_id}/restore")
async def restore_order(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_orders")),
):
    """Bring a soft-deleted work order back into the active lists."""
    return await _restore_order(db, current, order_id)


@router.delete("/{order_id}")
async def delete_order(
    order_id: str,
    reason: Optional[str] = None,
    refund: bool = True,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_orders")),
):
    """Deleting a work order archives it (soft-delete) rather than destroying it,
    so finance/audit history is preserved and the owner can see why it was removed.
    Refunds any payments by default."""
    await assert_perm(db, current, "can_delete_tickets")
    return await _archive_order(db, current, order_id, (reason or "Deleted").strip(), refund)


@router.get("/sla/breaches")
async def sla_breaches(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Work orders that have exceeded their current status's time limit
    (OrderStatus.time_limit_min). Powers the SLA widget and is fed by the
    periodic status-sla-sweep background job."""
    from backend.services.sla import find_breaches
    items = await find_breaches(db, current.org_id)
    return {"total": len(items), "items": items}


class TransferOrderIn(BaseModel):
    location_id: str


@router.post("/{order_id}/transfer")
async def transfer_order(
    order_id: str,
    data: TransferOrderIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_transfer_tickets")),
):
    """Build 75 — move a work order to another of the org's locations."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    from backend.models import Location
    loc = (await db.execute(select(Location).where(
        Location.id == data.location_id, Location.org_id == current.org_id))).scalar_one_or_none()
    if not loc:
        raise HTTPException(404, "Target location not found")
    # SEC-03: a location-scoped role may move a job only between locations it may act on.
    await _guard_order_access(db, current, order)
    from backend.services.auth import check_location_access
    await check_location_access(db, current, data.location_id)
    prev = order.location_id
    if prev == data.location_id:
        return {"ok": True, "location_id": data.location_id, "unchanged": True}
    order.location_id = data.location_id
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Transferred to location {loc.name}")
    await db.commit()
    return {"ok": True, "location_id": data.location_id, "from_location_id": prev}


@router.get("/scheduler/free-slots")
async def scheduler_free_slots(
    date_str: str,
    duration_min: int = 60,
    employee_id: Optional[str] = None,
    resource_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 74 — first-available search. Returns open windows of at least
    ``duration_min`` on a given day for a technician and/or resource, honouring the
    employee's planned shift bounds (WorkSchedule) and existing scheduled orders.
    Falls back to business hours 09:00–17:00 when there's no planned shift."""
    try:
        day = datetime.fromisoformat(date_str).date()
    except Exception:
        raise HTTPException(400, "Invalid date")
    if duration_min <= 0:
        raise HTTPException(400, "duration_min must be positive")

    # working window from the employee's planned shift, else default business hours
    win_start, win_end = 540, 1020  # 09:00–17:00
    if employee_id:
        from backend.models import WorkSchedule
        sched = (await db.execute(select(WorkSchedule).where(
            WorkSchedule.org_id == current.org_id, WorkSchedule.employee_id == employee_id,
            WorkSchedule.day == day))).scalars().all()
        shift = next((s for s in sched if s.kind == "shift"), None)
        if any(s.kind in ("day_off", "vacation", "sick") for s in sched) and not shift:
            return {"date": date_str, "slots": [], "reason": "employee off this day"}
        if shift:
            win_start, win_end = shift.start_min, shift.end_min

    # existing scheduled orders for this employee/resource on the day → busy blocks
    start = datetime(day.year, day.month, day.day, 0, 0, 0)
    end = datetime(day.year, day.month, day.day, 23, 59, 59)
    q = select(Order).where(
        Order.org_id == current.org_id, Order.scheduled_for.isnot(None),
        Order.scheduled_for >= start, Order.scheduled_for <= end, Order.archived == False)  # noqa: E712
    if employee_id:
        q = q.where(Order.assigned_to_id == employee_id)
    if resource_id:
        q = q.where(Order.resource_id == resource_id)
    orders = (await db.execute(q)).scalars().all()

    def _mins(dt):
        return dt.hour * 60 + dt.minute

    busy = []
    for o in orders:
        s = _mins(o.scheduled_for)
        e = _mins(o.scheduled_to) if o.scheduled_to else s + (o.duration_min or 60)
        busy.append((s, min(e, 24 * 60)))

    # Build 92: appointments occupy the same people as work orders do. Leaving them out
    # meant the scheduler would happily offer a slot that an appointment already owned.
    from backend.models import Appointment as _Bk
    bq = select(_Bk).where(
        _Bk.org_id == current.org_id, _Bk.scheduled_for >= start,
        _Bk.scheduled_for <= end, _Bk.status.in_(["booked", "done"]))
    if employee_id:
        bq = bq.where(_Bk.employee_id == employee_id)
    for b in (await db.execute(bq)).scalars().all():
        s = _mins(b.scheduled_for)
        busy.append((s, min(s + (b.duration_min or 60), 24 * 60)))
    busy.sort()

    # sweep the working window, collecting gaps ≥ duration
    slots = []
    cursor = win_start
    for bs, be in busy:
        if bs > cursor and bs - cursor >= duration_min:
            slots.append((cursor, bs))
        cursor = max(cursor, be)
    if win_end - cursor >= duration_min:
        slots.append((cursor, win_end))

    def _hhmm(m):
        return f"{m // 60:02d}:{m % 60:02d}"

    return {"date": date_str, "duration_min": duration_min,
            "slots": [{"start": _hhmm(s), "end": _hhmm(e),
                       "start_iso": datetime(day.year, day.month, day.day, s // 60, s % 60).isoformat()}
                      for s, e in slots]}


@router.get("/scheduler/day")
async def scheduler_day(
    date_str: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Return scheduled orders for one day, grouped by technician."""
    try:
        day = datetime.fromisoformat(date_str).date()
    except Exception:
        raise HTTPException(400, "Invalid date")
    start = datetime(day.year, day.month, day.day, 0, 0, 0)
    end = datetime(day.year, day.month, day.day, 23, 59, 59)

    from backend.services import scoping
    _role = await scoping.role_for(db, current)
    q = scoping.scope_orders(
        select(Order).where(
            Order.org_id == current.org_id,
            Order.scheduled_for != None,  # noqa: E711
            Order.scheduled_for >= start,
            Order.scheduled_for <= end,
        ),
        _role, current,
    )
    result = await db.execute(
        q.options(selectinload(Order.client), selectinload(Order.assigned_to))
        .order_by(Order.scheduled_for)
    )
    orders = result.scalars().all()

    items = []
    for o in orders:
        items.append({
            "id": o.id,
            "order_number": o.order_number,
            "status": o.status,
            "priority": o.priority,
            "total": o.total,
            "scheduled_for": o.scheduled_for.isoformat() if o.scheduled_for else None,
            "scheduled_to": o.scheduled_to.isoformat() if o.scheduled_to else None,
            "duration_min": o.duration_min,
            "resource_id": o.resource_id,
            "client_name": o.client.name if o.client else None,
            "assigned_to_id": o.assigned_to_id,
            "assigned_to_name": o.assigned_to.name if o.assigned_to else None,
            "type_id": o.type_id,
            "kind": "order",
        })

    # Build 92: appointments share the calendar with work orders. They're returned in the
    # same list, tagged `kind`, so the scheduler shows one honest picture of the day
    # rather than two views that each omit half of it.
    from backend.models import Appointment as _Bk, Client as _Cl, Employee as _Emp
    bq = select(_Bk).where(
        _Bk.org_id == current.org_id, _Bk.scheduled_for >= start, _Bk.scheduled_for <= end,
        _Bk.status.in_(["booked", "done"]))
    appointments = (await db.execute(bq)).scalars().all()
    if appointments:
        cnames = await names_by_id(db, _Cl.id, _Cl.name, [b.client_id for b in appointments],
                                   org_col=_Cl.org_id, org_id=current.org_id)
        enames = {e.id: e.name for e in (await db.execute(select(_Emp).where(
            _Emp.org_id == current.org_id))).scalars().all()}
        for b in appointments:
            ends = b.scheduled_for + timedelta(minutes=b.duration_min or 60)
            items.append({
                "id": b.id,
                "order_number": None,
                "status": b.status,
                "priority": 0,
                "total": 0,
                "scheduled_for": b.scheduled_for.isoformat(),
                "scheduled_to": ends.isoformat(),
                "duration_min": b.duration_min,
                "resource_id": None,
                "client_name": b.client_name or cnames.get(b.client_id),
                "assigned_to_id": b.employee_id,
                "assigned_to_name": enames.get(b.employee_id),
                "kind": "appointment",
                "order_id": b.order_id,          # set once it's been converted
            })
    items.sort(key=lambda x: x["scheduled_for"] or "")
    return {"date": date_str, "items": items}


@router.get("/scheduler/range")
async def scheduler_range(
    from_str: str,
    to_str: str,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Scheduled orders between two dates (inclusive), of one branch when it is chosen. An archived
    job is in no list, so not here either."""
    try:
        d_from = datetime.fromisoformat(from_str).date()
        d_to = datetime.fromisoformat(to_str).date()
    except Exception:
        raise HTTPException(400, "Invalid date")
    start = datetime(d_from.year, d_from.month, d_from.day, 0, 0, 0)
    end = datetime(d_to.year, d_to.month, d_to.day, 23, 59, 59)

    from backend.services import scoping
    _role = await scoping.role_for(db, current)
    q = scoping.scope_orders(
        select(Order).where(
            Order.org_id == current.org_id,
            Order.scheduled_for != None,  # noqa: E711
            Order.scheduled_for >= start,
            Order.scheduled_for <= end,
            Order.archived == False,  # noqa: E712
            *([Order.location_id == location_id] if location_id else []),
        ),
        _role, current,
    )
    result = await db.execute(
        q.options(selectinload(Order.client), selectinload(Order.assigned_to))
        .order_by(Order.scheduled_for)
    )
    orders = result.scalars().all()
    items = [{
        "id": o.id, "order_number": o.order_number, "status": o.status,
        "priority": o.priority, "total": o.total,
        "scheduled_for": o.scheduled_for.isoformat() if o.scheduled_for else None,
        "scheduled_to": o.scheduled_to.isoformat() if o.scheduled_to else None,
        "duration_min": o.duration_min,
        "resource_id": o.resource_id,
        "client_name": o.client.name if o.client else None,
        "assigned_to_id": o.assigned_to_id,
        "assigned_to_name": o.assigned_to.name if o.assigned_to else None,
        "type_id": o.type_id,
    } for o in orders]
    return {"from": from_str, "to": to_str, "items": items}




@router.get("/scheduler/duration-estimate")
async def duration_estimate(
    type_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Median duration for completed orders of this WO type, excluding outliers."""
    from backend.models import WorkOrderType
    wot = (await db.execute(select(WorkOrderType).where(
        WorkOrderType.id == type_id, WorkOrderType.org_id == current.org_id))).scalar_one_or_none()
    if not wot:
        raise HTTPException(404, "Work order type not found")

    rows = (await db.execute(
        select(Order.duration_min).where(
            Order.org_id == current.org_id,
            Order.type_id == type_id,
            Order.duration_min > 5,
            Order.duration_min < 480,
            Order.status.in_(["completed", "done", "closed", "picked_up"]),
        ).limit(200)
    )).scalars().all()

    if len(rows) < 3:
        return {"estimate_min": wot.sched_default_duration, "sample_size": len(rows), "source": "default"}

    sorted_vals = sorted(rows)
    mid = len(sorted_vals) // 2
    median = sorted_vals[mid] if len(sorted_vals) % 2 else (sorted_vals[mid - 1] + sorted_vals[mid]) // 2
    return {"estimate_min": median, "sample_size": len(rows), "source": "historical"}


@router.get("/scheduler/workload")
async def scheduler_workload(
    date_str: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Per-technician workload for a given day: scheduled minutes vs daily capacity."""
    try:
        day = datetime.fromisoformat(date_str).date()
    except Exception:
        raise HTTPException(400, "Invalid date")
    start = datetime(day.year, day.month, day.day, 0, 0, 0)
    end = datetime(day.year, day.month, day.day, 23, 59, 59)

    from backend.services import scoping
    _role = await scoping.role_for(db, current)
    allowed_locs = scoping.allowed_locations(_role)

    techs_q = select(Employee).where(
        Employee.org_id == current.org_id, Employee.active == True)  # noqa: E712
    if allowed_locs is not None:
        techs_q = techs_q.where(Employee.location_id.in_(allowed_locs))
    techs = (await db.execute(techs_q)).scalars().all()

    q = scoping.scope_orders(
        select(Order.assigned_to_id, func.count(Order.id), func.coalesce(func.sum(Order.duration_min), 0))
        .where(
            Order.org_id == current.org_id,
            Order.scheduled_for >= start, Order.scheduled_for <= end,
            Order.assigned_to_id != None,  # noqa: E711
            Order.archived == False,  # noqa: E712
        ),
        _role, current,
    ).group_by(Order.assigned_to_id)
    rows = (await db.execute(q)).all()
    sched = {r[0]: {"count": r[1], "minutes": r[2]} for r in rows}

    items = []
    for t in techs:
        daily_cap = (t.weekly_hours or 40) / 5 * 60
        s = sched.get(t.id, {"count": 0, "minutes": 0})
        utilization = round(s["minutes"] / daily_cap * 100) if daily_cap else 0
        items.append({
            "employee_id": t.id,
            "name": t.name,
            "location_id": t.location_id,
            "scheduled_count": s["count"],
            "scheduled_minutes": s["minutes"],
            "daily_capacity_minutes": round(daily_cap),
            "utilization_pct": min(utilization, 999),
            "skills": t.skills or [],
        })
    items.sort(key=lambda x: x["utilization_pct"], reverse=True)
    return {"date": date_str, "technicians": items}


@router.get("/{order_id}/assignment-suggestions")
async def assignment_suggestions(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Smart-match technicians to this order based on skills, workload, and availability."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")

    from backend.services import scoping
    _role = await scoping.role_for(db, current)
    allowed_locs = scoping.allowed_locations(_role)

    techs_q = select(Employee).where(
        Employee.org_id == current.org_id, Employee.active == True)  # noqa: E712
    if allowed_locs is not None:
        techs_q = techs_q.where(Employee.location_id.in_(allowed_locs))
    techs = (await db.execute(techs_q)).scalars().all()

    required: list = []
    if order.type_id:
        from backend.models import WorkOrderType
        wot = (await db.execute(select(WorkOrderType).where(
            WorkOrderType.id == order.type_id))).scalar_one_or_none()
        if wot:
            required = wot.required_skills or []

    today = now_utc().date()
    day_start = datetime(today.year, today.month, today.day)
    day_end = datetime(today.year, today.month, today.day, 23, 59, 59)
    workload_q = (
        select(Order.assigned_to_id, func.count(Order.id), func.coalesce(func.sum(Order.duration_min), 0))
        .where(
            Order.org_id == current.org_id,
            Order.scheduled_for >= day_start, Order.scheduled_for <= day_end,
            Order.assigned_to_id != None,  # noqa: E711
        ).group_by(Order.assigned_to_id)
    )
    workload_rows = (await db.execute(workload_q)).all()
    workload = {r[0]: {"count": r[1], "minutes": r[2]} for r in workload_rows}

    suggestions = []
    for t in techs:
        tech_skills = set(t.skills or [])
        matched = set(required) & tech_skills if required else set()
        missing = set(required) - tech_skills if required else set()
        wl = workload.get(t.id, {"count": 0, "minutes": 0})
        weekly_cap = (t.weekly_hours or 40) / 5 * 60

        score = 50
        if required:
            match_pct = len(matched) / len(required) * 100 if required else 0
            score += match_pct * 0.3
        score -= min(wl["minutes"] / max(weekly_cap, 1) * 30, 30)
        if order.priority == 2:
            score += 10
        suggestions.append({
            "employee_id": t.id,
            "name": t.name,
            "skills_matched": sorted(matched),
            "skills_missing": sorted(missing),
            "today_orders": wl["count"],
            "today_minutes": wl["minutes"],
            "score": round(score),
        })

    suggestions.sort(key=lambda x: x["score"], reverse=True)
    return {"suggestions": suggestions[:10], "required_skills": required}


class OrderCodeIn(BaseModel):
    barcode: str = ""


@router.get("/code/generate")
async def generate_order_code(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 144ei — a fresh code guaranteed not to collide with any existing work
    order anywhere. Powers the Order code modal's Generate button."""
    return {"barcode": await unique_order_code(db)}


@router.patch("/{order_id}/code")
async def set_order_code(
    order_id: str,
    data: OrderCodeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 144eg/144ei — set the order's scannable code (Orderry "Order code").
    Stored on order.barcode, which drives the {Barcode}/{QR Code} print variables and
    the /by-barcode scanner lookup, so screen + print + scan all match. The code is
    GLOBALLY unique: a value already used by any other work order (in any org) is
    rejected, and clearing it regenerates a fresh unique code rather than leaving the
    order without one."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)   # SEC-06: a job the caller may act on,
    await _guard_editable(db, order, current)          # and one still open to edits
    want = (data.barcode or "").strip().upper()     # a scan is looked up in capitals
    if not want:
        order.barcode = await unique_order_code(db)   # never leave a WO codeless
    else:
        if len(want) > 40 or not (want.isascii() and want.isprintable()):
            raise HTTPException(422, "Use up to 40 plain letters, digits and symbols, so the code can be scanned")
        if (await db.execute(select(Order.id).where(Order.org_id == current.org_id, Order.order_number == want,
                                                    Order.id != order.id))).first():
            raise HTTPException(409, "That is another work order's number")
        # skip_tenant_filter: barcodes are unique across every shop (uq_orders_barcode); only the
        # fact of a clash is read, never the other order.
        clash = (await db.execute(select(Order.id).where(
            Order.barcode == want, Order.id != order.id).execution_options(skip_tenant_filter=True))).first()
        if clash:
            raise HTTPException(409, "That code is already used by another work order")
        order.barcode = want
    await db.commit()
    return {"ok": True, "barcode": order.barcode, "order_number": order.order_number}


class CustomDataIn(BaseModel):
    custom_data: dict = {}


@router.patch("/{order_id}/custom-data")
async def save_custom_data(
    order_id: str,
    data: CustomDataIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Edit the work order's own form fields (Passcode, Accessories…) after intake — the job
    card is where "Before closing" fields get filled. Only this type's fields are kept; fields
    locked after create keep their first value. The merge reads the saved fields under the job's
    write lock (WO-03), so two people saving different fields at once both keep theirs."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # a closed job changes only with "Edit the closed ticket"
    from backend.models import CustomField
    fields = (await db.execute(select(CustomField).where(
        CustomField.org_id == current.org_id, CustomField.type_id == order.type_id,
        CustomField.entity_type == "order"))).scalars().all() if order.type_id else []
    was = order.custom_data or {}
    cur = dict(was)
    code_fields = await locked_codes.code_fields(db, current.org_id, order.type_id)
    dev = None
    if order.device_id and any(k in data.custom_data for k in code_fields):
        from backend.models import Device
        dev = (await db.execute(select(Device).where(
            Device.id == order.device_id, Device.org_id == current.org_id).with_for_update(key_share=True)
            .execution_options(populate_existing=True))).scalar_one_or_none()
    on_item = locked_codes.has_code(dev)       # a passcode field is filled in by the item's code
    for f in fields:
        if f.field_type == "header" or f.field_key not in data.custom_data:
            continue
        if f.lock_after_create and (cur.get(f.field_key) not in (None, "", []) or (on_item and f.field_key in code_fields)):
            continue
        cur[f.field_key] = data.custom_data[f.field_key]
    # Only a code typed now goes to the item: the form sends every field back, and an old code it
    # merely carries along must never replace the one the item has. The daily sweep moves that one.
    codes = {k: cur[k] for k in code_fields if k in cur and cur[k] != was.get(k)}
    if codes and not order.device_id and await locked_codes.item_codes_typed(db, current.org_id, order.type_id, codes):
        from backend.services.asset_tracking import tracks_items
        if not await tracks_items(db, current.org_id):
            raise HTTPException(422, locked_codes.NO_ITEM)
    if codes and dev is not None:
        kept = locked_codes.lock_new(dev, codes, code_fields, job=order.order_number)
        cur = {k: v for k, v in cur.items() if k not in codes or k in kept}
    order.custom_data = cur
    from backend.routers.forms import sync_order_field_upsells
    await sync_order_field_upsells(db, current.org_id, order, actor=current)
    await db.commit()
    return {"ok": True, "custom_data": cur, "updated_at": await _saved_version(db, order)}


class NotesIn(BaseModel):
    tech_notes: Optional[str] = None
    conclusion: Optional[str] = None


@router.patch("/{order_id}/notes")
async def save_notes(
    order_id: str,
    data: NotesIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """144bj — technician's working notes + conclusion / client recommendations. A closed job's
    conclusion changes only with "Edit the closed ticket" and never in a locking status (WO-04 /
    Q20), and every change is audited."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)
    changes = {}
    for k, v in data.model_dump(exclude_unset=True).items():
        if getattr(order, k) != v:
            changes[k] = {"from": (getattr(order, k) or "")[:500], "to": (v or "")[:500]}
            setattr(order, k, v)
    if changes:
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.notes",
                     entity_type="order", entity_id=order.id, diff=changes)
    await db.commit()
    return {"ok": True, "updated_at": await _saved_version(db, order)}


@router.patch("/{order_id}/schedule")
async def reschedule(
    order_id: str,
    data: RescheduleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """Move a job on the scheduler (time, length, resource) and, from the board's drag and drop,
    hand it to someone else. Handing it over takes the same rights as the Assign picker
    (can_assign_staff, the Assignee list), is audited and alerts the new assignee (WO-04); a
    closed or locked job doesn't move (Q20)."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)
    new_assignee = (data.assigned_to_id or None) if data.assigned_to_id is not None else order.assigned_to_id
    reassigned = new_assignee != order.assigned_to_id
    if reassigned:
        await assert_perm(db, current, "can_assign_staff")
        await _assert_listed(db, current.org_id, new_assignee, "display_in_assignees", "Assignee")
    # Build 144ai: distinguish "field omitted" from "field explicitly null" so the
    # reschedule dialog can clear a schedule by sending scheduled_for: null.
    sent = data.model_fields_set
    was_from, was_to = order.scheduled_for, order.scheduled_to
    if "scheduled_for" in sent:
        order.scheduled_for = (await parse_wall_dt(db, current.org_id, order.location_id, data.scheduled_for, "scheduled_for")
                               if data.scheduled_for else None)
    elif data.scheduled_for is not None:
        order.scheduled_for = await parse_wall_dt(db, current.org_id, order.location_id, data.scheduled_for, "scheduled_for")
    if "scheduled_to" in sent:
        order.scheduled_to = (await parse_wall_dt(db, current.org_id, order.location_id, data.scheduled_to, "scheduled_to")
                              if data.scheduled_to else None)
    elif data.scheduled_to is not None:
        order.scheduled_to = await parse_wall_dt(db, current.org_id, order.location_id, data.scheduled_to, "scheduled_to")
    if data.duration_min is not None:
        order.duration_min = data.duration_min
    if was_to and "scheduled_to" not in sent:
        # An end time follows the start and the length, or the job would still end where it was.
        if not order.scheduled_for:
            if "scheduled_for" in sent:
                order.scheduled_to = None
        elif data.duration_min is not None:
            order.scheduled_to = order.scheduled_for + timedelta(minutes=data.duration_min)
        elif order.scheduled_for != was_from:
            # An end that was before its start (or had none) says nothing: start again from the length.
            span = was_to - was_from if was_from and was_to > was_from else timedelta(minutes=order.duration_min or 60)
            order.scheduled_to = order.scheduled_for + span
    prev_assignee = order.assigned_to_id
    if reassigned:
        order.assigned_to_id = new_assignee
        await _audit_assignment(db, current, order, "assigned_to_id", prev_assignee, new_assignee)
    if data.resource_id is not None:
        order.resource_id = data.resource_id or None
    await db.commit()
    if reassigned and new_assignee and new_assignee != current.id:
        await _alert_new_assignee(db, current, order, new_assignee)
    return {"ok": True, "updated_at": await _saved_version(db, order)}


class AssignIn(BaseModel):
    assigned_to_id: Optional[str] = None
    manager_id: Optional[str] = None


@router.patch("/{order_id}/assign")
async def assign_people(
    order_id: str,
    data: AssignIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_assign_staff")),
    if_match: Optional[str] = Header(None, alias="If-Match"),   # WO-03: the updated_at the client read
):
    """144cp — set the WO manager and/or assigned specialist. Only the fields
    present in the request are changed; empty string clears the field."""
    order = await _order_for_header_edit(db, current, order_id, if_match)
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)   # a closed job changes only with "Edit the closed ticket"
    sent = data.model_fields_set
    if "manager_id" in sent:
        await _assert_listed(db, current.org_id, data.manager_id, "display_in_managers", "Managers")
    if "assigned_to_id" in sent:
        await _assert_listed(db, current.org_id, data.assigned_to_id, "display_in_assignees", "Assignee")
    notify_id = None
    if "assigned_to_id" in sent:
        new_assignee = data.assigned_to_id or None
        if new_assignee != order.assigned_to_id:
            notify_id = new_assignee
            await _audit_assignment(db, current, order, "assigned_to_id", order.assigned_to_id, new_assignee)
        order.assigned_to_id = new_assignee
    if "manager_id" in sent:
        new_manager = data.manager_id or None
        if new_manager != order.manager_id:
            await _audit_assignment(db, current, order, "manager_id", order.manager_id, new_manager)
        order.manager_id = new_manager
    await db.commit()
    if notify_id and notify_id != current.id:
        await _alert_new_assignee(db, current, order, notify_id)
    return {"ok": True, "updated_at": await _saved_version(db, order)}


async def _audit_assignment(db, current, order, field: str, before, after) -> None:
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.assign",
                 entity_type="order", entity_id=order.id, diff={field: {"from": before, "to": after}})


async def _alert_assignee_of(db, current, orders: list, employee_id: str) -> None:
    """Bulk assign: one alert for the whole handover, not one per job."""
    if len(orders) == 1:
        return await _alert_new_assignee(db, current, orders[0], employee_id)
    numbers = ", ".join(o.order_number or "" for o in orders[:10]) + (" …" if len(orders) > 10 else "")

    async def alert():
        from backend.services.push import notify
        await notify(db, org_id=current.org_id, employee_id=employee_id, kind="job.assigned",
                     title=f"{len(orders)} new jobs", body=f"You were assigned {numbers}", deep_link="/tech")
    await _order_side_effect(db, orders[0], "assignee alert", alert, current)


async def _alert_new_assignee(db, current, order, employee_id: str) -> None:
    """Tell the person a job was just handed to (bell + push). Best effort, after the commit."""
    async def alert():
        from backend.services.push import notify   # was never imported: assignees got no alert
        await notify(db, org_id=current.org_id, employee_id=employee_id,
                     kind="job.assigned", title=f"New job {order.order_number}",
                     body=f"You were assigned to {order.order_number}",
                     deep_link=f"/tech#/order/{order.id}")
    await _order_side_effect(db, order, "assignee alert", alert, current)


@router.post("/{order_id}/lines/{line_id}/receive-stock")
async def receive_pending_stock(
    order_id: str,
    line_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Write off the pending (not-yet-deducted) stock for a product line,
    once it is available. Deducts whatever it can and reduces pending."""
    # The job row is locked first: two presses at once (or a press while the line is removed) each
    # read the same pending quantity and took the parts twice.
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.org_id == current.org_id)
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _lock_for_lines(db, order)
    line = (await db.execute(
        select(OrderLine).where(OrderLine.id == line_id, OrderLine.order_id == order_id)
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not line:
        raise HTTPException(404, "Line not found")
    if order.archived:
        raise HTTPException(409, "This job is archived. Restore it before writing off stock.")
    await _guard_order_access(db, current, order)
    await _guard_editable(db, order, current)
    if (await _order_perms(db, current)).get("can_add_products") is False:
        raise HTTPException(403, "You don't have permission to add products")
    if order.is_estimate or line.kind != "product" or not line.ref_id:
        raise HTTPException(400, "Only a product line on a work order holds stock")
    if (line.pending_stock or 0) <= 0:
        return {"ok": True, "pending": 0}

    # Same deduction as adding the line: free stock (+ this job's holds) only, row-locked, cost
    # layers and serials drawn. What still can't be taken stays pending.
    pend = line.pending_stock or 0
    line.pending_stock = 0
    deduct = await _maybe_deduct(db, order, line, pend, {}, current, lenient=True)
    if deduct <= 0 and (line.pending_stock or 0) > 0:
        raise HTTPException(409, "No stock available to write off yet")
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Pending stock written off: {deduct:g} unit(s)")
    await db.commit()
    return {"ok": True, "pending": line.pending_stock}


# ── Line management on an existing order (Orderry: add/edit/delete until closed) ──

async def _log_amount_change(db, org_id, order, prev_total):
    """144bi — record an amount-changed event (before → after) on the activity feed,
    so staff see totals move like Orderry's rail. No-op when the total is unchanged."""
    new_total = q2(float(order.total or 0))
    prev_total = q2(float(prev_total or 0))
    if new_total == prev_total:
        return
    from backend.routers.feed import log_system_event
    await log_system_event(db, org_id, "order", order.id,
                           f"Amount changed: {group_amount(prev_total)} → {group_amount(new_total)}")


async def _stop_job_timers(db, order, bill: bool = True) -> None:
    """Stop every timer still running on this job, the same way the Stop button does (and bill it
    as labour where the shop bills tracked time, unless `bill` is off — a cancelled job)."""
    from backend.models import TimeEntry
    from backend.routers.timeclock import _apply_labour_billing, _maybe_emit_stop, stop_clipped
    running = (await db.execute(select(TimeEntry).where(
        TimeEntry.org_id == order.org_id, TimeEntry.order_id == order.id,
        TimeEntry.state == "running", TimeEntry.ended_at.is_(None)))).scalars().all()
    # N-10, as the Stop button does: stop_clipped takes the person's lock, then stops the timer where
    # their next logged entry begins if one was entered inside the time it ran (not "now": both
    # were paid), flagged for review. One person at a time, in id order, so two closes can't
    # deadlock. It doesn't emit or bill: that stays here.
    # Nobody can resume a job that is closed.
    await db.execute(update(TimeEntry).where(
        TimeEntry.org_id == order.org_id, TimeEntry.order_id == order.id,
        TimeEntry.paused == True).values(paused=False))  # noqa: E712
    for e in sorted(running, key=lambda x: (x.employee_id, x.id)):
        await stop_clipped(db, e)
        e.note = ((e.note + " · ") if e.note else "") + "Stopped when the job closed"
        await _maybe_emit_stop(db, e)
        if bill:
            await _apply_labour_billing(db, e)
    if running:
        await db.refresh(order, ["lines"])      # billed time may have added a labour line
        from backend.routers.feed import log_system_event
        await log_system_event(db, order.org_id, "order", order.id,
                               f"{len(running)} running timer{'s' if len(running) != 1 else ''} stopped (job closed)")


ROUNDING_STEP = 0.05


async def rounded_total(db, org_id: str, total):
    """Item 3: optional whole-document rounding (nearest ROUNDING_STEP). Off by default. The one
    rule for a job's total: creation, every recalculation and the gift-card cap (BE-4) use it."""
    on = (await db.execute(select(Organisation.rounding_enabled).where(
        Organisation.id == org_id))).scalar_one_or_none()
    return round_to_step(total, ROUNDING_STEP) if on else total


async def _recalc_order(db, order):
    """Recompute an order's labour/parts/total from its lines, and its unsent invoices with it."""
    prev_total, prev_tax = float(order.total or 0), float(order.tax or 0)
    lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars().all()
    labour = msum(l.total for l in lines if l.line_type == "labour")
    parts = msum(l.total for l in lines if l.line_type == "part")
    fees = msum(l.total for l in lines if l.line_type == "fee")
    order.labour_total = msum([labour, fees])
    order.parts_total = parts
    total = msum([labour, parts, fees])
    if total < 0:
        # Discounts left behind after the work they paid for was removed: the job is worth 0, and
        # labour + parts still add up to it (discount lines sit in labour_total).
        order.labour_total = msum([labour, fees, -total])
    total = await rounded_total(db, order.org_id, total)
    # Never below zero: discount lines (gift card, coupon, loyalty) left behind after the lines
    # they paid for were removed made the total negative, which then read as an "overpayment" and
    # could be refunded in cash (audit 2026-10-29, H5).
    order.total = max(total, 0)   # (rounding can't push a 0 below zero; kept for clarity)
    order.tax = order_tax(lines)
    from backend.services.invoice_money import sync_order_invoices
    await sync_order_invoices(db, order, prev_total, prev_tax)


def _all_codes():
    from backend.services.permissions import ALL_CODES
    return ALL_CODES


async def _order_perms(db, current):
    """The role's effective permissions ({code: bool} for every catalogue code); {} = owner."""
    perms = {}
    if not current.role_id:
        from backend.services.auth import is_shop_owner
        if not await is_shop_owner(db, current):
            return {c: False for c in _all_codes()}   # roleless, not the owner: nothing
    else:
        from backend.models import Role
        from backend.services.permissions import effective_permissions
        role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()
        perms = effective_permissions(role) if role else {c: False for c in _all_codes()}
    return perms


async def _no_role_limits(db, current) -> bool:
    """No role limits apply: the shop owner without a role, or an API v2 key. A roleless
    invitee is not that (launch B10), so `not current.role_id` alone must never stand for it."""
    if getattr(current, "api_key_id", None):
        return True
    if current.role_id:
        return False
    from backend.services.auth import is_shop_owner
    return await is_shop_owner(db, current)


async def _guard_discount_approval(db, org_id, perms, discount, discount_type, is_owner=False,
                                   base: float | None = None):
    """144hd — a discount above the org threshold needs approval rights.
    Default-allow (matching the app's RBAC): blocked only when a role explicitly
    sets can_approve_discount to False. Owners (no role) always pass. A fixed-amount
    discount is judged as its percentage of the line (base = qty x unit price): skipping
    fixed discounts let any role give a 100% discount without approval."""
    if is_owner or (discount or 0) <= 0:
        return
    if (discount_type or "pct") == "fixed":
        discount = 100.0 if not base or base <= 0 else min(100.0, float(discount) / float(base) * 100)
    if perms.get("can_approve_discount") is not False:
        return
    # Giving the whole line away is always an approval, threshold or not (with no threshold set,
    # a role denied approval could still make a job free — QA 31 Oct 2026).
    if (discount or 0) >= 100:
        raise HTTPException(403, "A 100% discount needs manager approval.")
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    thr = float(getattr(org, "discount_approval_pct", 0) or 0)
    if thr <= 0 or (discount or 0) <= thr:
        return
    raise HTTPException(403, f"Discounts over {thr:g}% need manager approval.")


async def _guard_editable(db, order, current):
    """Block edits if the order's current status locks edits (e.g. closed). A closed order
    that doesn't lock edits can still only be changed by roles with "Edit the closed ticket"."""
    await assert_perm(db, current, "can_edit_tickets")   # owner 24 Dec 2026: reading a job isn't changing it
    await _guard_not_closed(db, order, current)


async def _guard_not_closed(db, order, current):
    """The closed-job half of _guard_editable, for parts of a job that have their own edit right
    (checklists) and don't need "Edit work orders"."""
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == current.org_id, OrderStatus.key == order.status,
        OrderStatus.record_type == ("estimate" if order.is_estimate else "work_order")))).scalars().first()
    if st and st.locks_edits:
        raise HTTPException(409, "This order is closed/locked and can't be edited. Reopen it to make changes.")
    if await _is_closed(db, current.org_id, order):
        await assert_perm(db, current, "can_edit_closed_ticket")


async def _is_closed(db, org_id, order) -> bool:
    """Is the order sitting in a closed (terminal) status right now?"""
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.key == order.status,
        OrderStatus.is_estimate == bool(order.is_estimate)))).scalars().first()
    if st:
        return st.status_group == "closed" or bool(st.is_terminal)
    return bool(order.closed_at)


async def _assert_listed(db, org_id, employee_id, code, list_name) -> None:
    """Only people whose role shows them in the Managers / Assignee list can be picked there."""
    if not employee_id:
        return
    emp = (await db.execute(select(Employee).where(
        Employee.id == employee_id, Employee.org_id == org_id))).scalar_one_or_none()
    if emp is None:
        # F3: another shop's person (or a made-up id) is never pickable. Refused up front with the
        # tenancy guard's own 404 (db/tenancy.py), so ids can't be probed.
        raise HTTPException(404, "Referenced record not found")
    # CLI-02: someone who has left (deactivated) can't be given jobs.
    if not emp.active:
        raise HTTPException(422, f"{emp.name} is no longer active and can't be picked.")
    # Being listed is a display setting, not access: someone with no role is listed, as in the
    # Team screen's pickers (staff._picker_lists), even though they have no permissions.
    if emp.role_id and not await has_perm(db, emp, code):
        raise HTTPException(422, f"{emp.name} isn't in the {list_name} list.")


async def _assert_line_rights(db, current, li) -> None:
    """Rights a new line needs on top of adding it: an item from outside the catalog, and a
    discount type other than the default percentage."""
    if not li.ref_id and li.line_type != "fee" and li.kind != "bundle":
        product = li.line_type == "part" or li.kind == "product" or li.catalog_kind == "product"
        await assert_perm(db, current, "can_add_custom_product" if product else "can_add_custom_service")
    if (li.discount or 0) > 0 and (li.discount_type or "pct") != "pct":
        await assert_perm(db, current, "can_set_discount_type")


async def _assert_line_ref(db, org_id, li) -> None:
    """A picked line points at one of this shop's products or services, as at the till. An id
    that is nobody's, or isn't that kind of item (a client's id sent as a product), used to make a
    line pointing at nothing (QA wave 3). A product counted in whole pieces takes a whole quantity,
    as at the till."""
    if not li.ref_id or li.kind not in ("product", "service"):
        return
    from backend.models import Part, Service as _Svc
    model = Part if li.kind == "product" else _Svc
    found = (await db.execute(select(model).where(model.id == li.ref_id, model.org_id == org_id))).scalar_one_or_none()
    if not found:
        raise HTTPException(404, "That product isn't in your catalog" if li.kind == "product"
                            else "That service isn't in your catalog")
    if li.kind == "product":
        from backend.services import stock_rows
        stock_rows.check_whole(found, li.qty)


# What "View prices of labors, services, products" hides on a work order's lines.
LINE_PRICE_KEYS = ("unit_price", "total", "discount", "discount_type")


async def _validate_line_assignment(db, org_id, *, technician_id=None, co_technicians=None):
    """144aw — guard per-line labour attribution before it reaches the payroll engine:
    every technician id (primary + split) must belong to THIS org, and split shares must
    sum to ~100%. Prevents over/under-paying commission and orphan/foreign ledger rows."""
    ids = set()
    if technician_id:
        ids.add(technician_id)
    if co_technicians:
        cleaned = [c for c in co_technicians if isinstance(c, dict) and c.get("employee_id")]
        total = sum(float(c.get("share") or 0) for c in cleaned)
        if cleaned and abs(total - 1.0) > 0.001:
            raise HTTPException(422, f"Split shares must add up to 100% (they total {round(total * 100)}%).")
        ids.update(c["employee_id"] for c in cleaned)
    if ids:
        found = set((await db.execute(select(Employee.id).where(
            Employee.org_id == org_id, Employee.id.in_(ids)))).scalars().all())
        if ids - found:
            raise HTTPException(422, "A selected technician doesn't belong to this organization.")



async def _catalog_cost(db, org_id, kind, ref_id) -> float:
    """The catalog cost of the service/product a line points at (0 when it points at nothing)."""
    if not ref_id or kind not in ("service", "product"):
        return 0.0
    from backend.models import Part, Service as _Svc
    model = _Svc if kind == "service" else Part
    row = (await db.execute(select(model.cost_price).where(model.id == ref_id, model.org_id == org_id))).scalar_one_or_none()
    return float(row or 0)

async def _catalog_price(db, org_id, kind, ref_id) -> float:
    """What the catalog charges for a service/product on a work order."""
    from backend.models import Part, Service as _Svc
    if kind == "service":
        row = (await db.execute(select(_Svc.price).where(_Svc.id == ref_id, _Svc.org_id == org_id))).scalar_one_or_none()
        return float(row or 0)
    p = (await db.execute(select(Part).where(Part.id == ref_id, Part.org_id == org_id))).scalar_one_or_none()
    return float(((p.repair_price or 0) or p.sell_price or 0) if p else 0)

async def _apply_line_price_right(db, current, li) -> None:
    """H-01 (Orderry parity): pricing a catalog product/service line away from its catalog price
    needs the 'edit sale price' right — when the line is ADDED, not only when it is edited
    (update_line enforces the same right). Without it a technician could sell an 1,800 part for 1.

    The owner and roles holding the right set any price. A line left at its catalog price (the
    default the drawer shows) always goes through. A role that can SEE prices but can't edit them
    is refused, as on edit; one that can't even see prices never typed a price, so it silently
    takes the catalog price (as the no-view branch already does elsewhere)."""
    if not li.ref_id or li.kind not in ("service", "product"):
        return
    if not await has_perm(db, current, "can_view_item_prices"):
        # picked without seeing a price (the catalog sends them none): billed at the catalog's
        li.unit_price = await _catalog_price(db, current.org_id, li.kind, li.ref_id)
        return
    if await has_perm(db, current, "can_edit_sale_price_no_approval"):
        return
    cat = await _catalog_price(db, current.org_id, li.kind, li.ref_id)
    if abs(float(li.unit_price or 0) - cat) <= 0.005:
        return
    from backend.services.auth import permission_refused
    raise permission_refused("can_edit_sale_price_no_approval")


async def _catalog_warranty(db, org_id, kind, ref_id) -> int:
    """G2 — a picked product/service carries its catalog warranty onto the job line, so the
    warranty starts when the job closes. Custom lines have none unless typed in."""
    if not ref_id or kind not in ("service", "product"):
        return 0
    from backend.models import Part, Service as _Svc
    model = _Svc if kind == "service" else Part
    row = (await db.execute(select(model.warranty_days).where(
        model.id == ref_id, model.org_id == org_id))).scalar_one_or_none()
    return int(row or 0)


# Hardening council M16: every line change on a job leaves an audit row ("who changed the price?").
_LINE_AUDIT_KEYS = ["qty", "unit_price", "discount", "cost_price", "description"]


def _line_snapshot(line) -> dict:
    out = {}
    for k in _LINE_AUDIT_KEYS:
        v = getattr(line, k, None)
        out[k] = v if k == "description" else (float(v) if v is not None else None)
    return out


async def _audit_line(db, actor, order_id: str, line, action: str, before: Optional[dict] = None) -> None:
    """order.line_add / order.line_update / order.line_delete on the order, in the caller's
    transaction (audit.record only add+flushes). An update that changed none of the tracked
    fields writes nothing."""
    from backend.services.audit import diff_fields, record as _audit
    after = _line_snapshot(line)
    if before is not None:
        diff = diff_fields(before, after, _LINE_AUDIT_KEYS)
        if not diff:
            return
    else:
        diff = dict(after)
    diff = {"line_id": line.id, "kind": line.kind, "line_type": line.line_type, **diff}
    await _audit(db, org_id=actor.org_id, actor_id=actor.id, action=action,
                 entity_type="order", entity_id=order_id, diff=diff)


@router.post("/{order_id}/lines", status_code=201)
async def add_line(
    order_id: str,
    data: LineIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    request: Request = None,   # last and optional: in-process callers keep add_line(oid, data, db, emp)
):
    """Add a service/product/fee to an existing order (Orderry Services & Products tab).

    Council M13: a retried add (double tap, a phone timeout that did reach the server, Teckli Go's
    queue replay) with the same Idempotency-Key gets the first answer back instead of adding the
    line again and taking stock twice, the same way orders.create and orders.finish work."""
    from backend.services.idempotency import run_once
    if request is None:
        return await _add_line(order_id, data, db, current)
    # Bound to what was asked (#99): the same key for another line or another job is a 422, and the
    # key is never released once the line (and its stock draw) committed.
    return await run_once(db, current.org_id, request, "orders.add_line",
                          {"order_id": order_id, "line": data.model_dump(mode="json")},
                          lambda: _add_line(order_id, data, db, current))


async def _add_line(order_id: str, data: LineIn, db: AsyncSession, current: Employee):
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _lock_for_lines(db, order)
    await _guard_editable(db, order, current)
    if (data.discount or 0) > 0:      # PR C1: "Yes"; "Needs approval" is for the till's PIN only
        await assert_perm(db, current, "can_discount_no_approval")
    await _assert_line_rights(db, current, data)
    await _assert_line_ref(db, current.org_id, data)
    await _validate_line_assignment(db, current.org_id, technician_id=data.technician_id, co_technicians=data.co_technicians)
    data.order_item_id = data.order_item_id or None      # "" = the whole job
    if data.order_item_id:
        from backend.services import multi_asset as _ma
        await _ma.require_enabled(db, current.org_id)
        await _ma.item_for_order(db, current.org_id, order.id, data.order_item_id)
    # 144ax G1 — snapshot the catalog service's standard duration as the line's booked hours
    # (minutes → hours), so booked-vs-actual has a baseline without the tech hand-typing it.
    # Snapshot, not a live link: editing the catalog service later won't rewrite this line.
    if not data.booked_hours and data.kind == "service" and data.ref_id:
        from backend.models import Service as _Svc
        svc = (await db.execute(select(_Svc).where(
            _Svc.id == data.ref_id, _Svc.org_id == current.org_id))).scalar_one_or_none()
        if svc and svc.duration_min:
            data.booked_hours = q2((svc.duration_min / 60.0) * (data.qty or 1))
            # 144ax G3 — flat-rate labour: bill booked hours × rate. We sync qty to the booked
            # hours and let the existing qty×unit_price math price it — the money engine is
            # untouched, so non-flat-rate lines (the default) are byte-identical to before.
            if svc.flat_rate and data.booked_hours > 0:
                data.qty = data.booked_hours

    perms = await _order_perms(db, current)
    # Someone who can't see costs never saw the catalog cost, so whatever they sent is ignored
    # and the line takes the catalog's cost (0 for a custom line).
    if not await _no_role_limits(db, current) and not perms.get("can_view_purchase_price"):
        data.cost_price = await _catalog_cost(db, current.org_id, data.kind, data.ref_id)
    elif not await has_perm(db, current, "can_set_cost_price"):
        data.cost_price = await _catalog_cost(db, current.org_id, data.kind, data.ref_id)   # not theirs to set
    # H-01: setting the price away from the catalog needs the edit-price right, at add time too.
    await _apply_line_price_right(db, current, data)

    # Build 126 (Orderry parity): a custom line can be saved to the catalog as a reusable
    # service or product, or kept as a one-off for this order only. When saving, we create
    # the catalog record and re-point this line at it so it behaves like a picked item.
    if data.save_to_catalog and (data.kind in (None, "custom", "fee") or data.line_type == "fee"):
        ckind = data.catalog_kind or "service"
        # Adding a line to a job doesn't by itself let someone grow the shop's catalog.
        await assert_perm(db, current, "can_create_products" if ckind == "product" else "can_edit_labors")
        if ckind == "product":
            from backend.models import Part
            sku = (data.catalog_sku or "").strip() or None
            if sku:
                dup = (await db.execute(select(Part.name, Part.sku).where(
                    Part.org_id == current.org_id, Part.active == True,  # noqa: E712
                    func.lower(Part.sku) == sku.lower()).limit(1))).first()
                if dup:
                    raise HTTPException(409, f"“{dup[0]}” already uses SKU {dup[1]}. Pick it from the catalog instead.")
            part = Part(org_id=current.org_id, name=data.description,
                        sell_price=data.unit_price or 0, cost_price=data.cost_price or 0,
                        warranty_days=data.warranty_days or 0, sku=sku,
                        barcode=(data.catalog_barcode or "").strip() or None)
            db.add(part)
            await db.flush()
            data.kind, data.line_type, data.ref_id = "product", "part", part.id
        else:
            from backend.models import Service as _Svc
            svc = _Svc(org_id=current.org_id, name=data.description,
                       price=data.unit_price or 0, cost_price=data.cost_price or 0,
                       warranty_days=data.warranty_days or 0)
            db.add(svc)
            await db.flush()
            data.kind, data.line_type, data.ref_id = "service", "labour", svc.id

    if data.kind == "service" and perms.get("can_add_services") is False:
        raise HTTPException(403, "You don't have permission to add services")
    if data.kind == "product" and perms.get("can_add_products") is False:
        raise HTTPException(403, "You don't have permission to add products")

    # ── Bundle: one pick explodes into component lines (Orderry Bundles).
    #    Fixed-price bundles scale each component proportionally so the sum
    #    lands on the bundle price; component products deduct stock as usual. ──
    if data.kind == "bundle" and data.ref_id:
        from backend.models import Bundle, BundleComponent, Part
        from backend.models import Service as _Svc
        bundle = (await db.execute(select(Bundle).where(
            Bundle.id == data.ref_id, Bundle.org_id == current.org_id,
            Bundle.active == True))).scalar_one_or_none()  # noqa: E712  (INV-09: not an archived kit)
        if not bundle:
            raise HTTPException(404, "Bundle not found")
        comps = (await db.execute(select(BundleComponent).where(
            BundleComponent.bundle_id == bundle.id))).scalars().all()
        if not comps:
            raise HTTPException(400, "This bundle has no components")
        if any(not (c.qty or 0) > 0 for c in comps):     # INV-09: saved before quantities were checked
            raise HTTPException(409, f"Kit “{bundle.name}” has a component with no quantity — fix the kit first")
        # 144db — resolve device-variant product slots against the WO's device (once)
        _kit_device = None
        if order.device_id:
            from backend.models import Device as _Dev
            _kit_device = (await db.execute(select(_Dev).where(
                _Dev.id == order.device_id, _Dev.org_id == current.org_id))).scalar_one_or_none()
        # standard price per component. each entry: (comp, eff_ref_id, name, price, ltype, kind)
        std = []
        for c in comps:
            if c.ref_type == "product":
                item = (await db.execute(select(Part).where(Part.id == c.ref_id, Part.org_id == current.org_id)
                        .options(selectinload(Part.stock_levels)))).scalar_one_or_none()
                if getattr(c, "device_variant", False) and item is not None and _kit_device is not None:
                    item = await _resolve_variant_part(db, current.org_id, item, _kit_device)
                std.append((c, item.id if item else c.ref_id, item.name if item else "Product",
                            item.sell_price if item else 0, "part", "product"))
            else:
                item = (await db.execute(select(_Svc).where(_Svc.id == c.ref_id, _Svc.org_id == current.org_id))).scalar_one_or_none()
                std.append((c, c.ref_id, item.name if item else "Service", item.price if item else 0, "labour", "service"))
        # Every line from this kit is tagged with one group id (kit1p01) so customer documents can
        # print the kit as one line. A fixed-price kit locks its total for the group and spreads it
        # across the lines with the rounding remainder on one of them, so it adds up exactly.
        import uuid as _uuid

        from backend.services import kit_print
        group_id = str(_uuid.uuid4())
        locked = q2((bundle.price or 0) * data.qty) if bundle.price_mode == "fixed" else None
        if locked is not None and not kit_print.price_ok(locked):
            raise HTTPException(400, "That many kits comes to more than one job can hold")
        made = []
        from backend.services import stock_locks
        await stock_locks.hold(db, [(s[1], order.location_id) for s in std if s[5] == "product"])
        for c, eff_ref_id, name, price, ltype, kind in std:
            li = LineIn(line_type=ltype, kind=kind, ref_id=eff_ref_id,
                        description=f"{name} ({bundle.name})",
                        qty=c.qty * data.qty, unit_price=q2(price))
            await _auto_apply_tax(db, current.org_id, li, order.location_id)
            t = _calc_line(li)
            # The part's catalog cost, like any picked line, so profit reports see the kit's cost.
            nl = OrderLine(order_id=order_id, line_type=li.line_type, kind=li.kind, ref_id=li.ref_id,
                           description=li.description, qty=li.qty, unit_price=li.unit_price,
                           cost_price=await _catalog_cost(db, current.org_id, kind, eff_ref_id),
                           warranty_days=await _catalog_warranty(db, current.org_id, kind, eff_ref_id),   # G2
                           tax_id=li.tax_id, tax_rate=li.tax_rate, tax_mode=li.tax_mode,
                           technician_id=data.technician_id, order_item_id=data.order_item_id, total=t,
                           bundle_group_id=group_id, bundle_name=bundle.name,
                           bundle_print_mode=kit_print.norm_mode(bundle.print_mode),
                           bundle_price_locked=locked, bundle_qty=data.qty, bundle_std_price=q2(price))
            db.add(nl)
            await db.flush()
            if kind == "product" and not order.is_estimate:
                await _maybe_deduct(db, order, nl, li.qty, perms, current)
            await _audit_line(db, current, order_id, nl, "order.line_add")
            made.append(nl.id)
        await _respread_kit(db, order_id, group_id)
        await _recalc_order(db, order)
        await db.commit()
        return {"ok": True, "bundle": bundle.name, "lines_created": len(made), "bundle_group_id": group_id}

    # A line added INSIDE a kit already on this job joins its group: it prints with the kit, and a
    # fixed kit price is re-spread so the customer's price for the kit doesn't change.
    kit_group = None
    if data.bundle_group_id:
        kit_group = (await db.execute(select(OrderLine).where(
            OrderLine.order_id == order_id, OrderLine.bundle_group_id == data.bundle_group_id)
            .limit(1))).scalars().first()
        if not kit_group:
            raise HTTPException(404, "That kit isn't on this job")
        if data.kind not in ("service", "product") or not data.ref_id:
            raise HTTPException(400, "Only catalog services and products can go inside a kit. Add anything else as an extra.")
        await _guard_kit_change(db, current, order_id, kit_group.bundle_group_id, adds_value=True)
        # A line inside a kit takes the kit's item, and its weight is the catalog price, never a
        # price the client sent (it decides how the kit's locked total is shared out).
        data.order_item_id = kit_group.order_item_id

    # Merge: the same line added again (a double click) just bumps qty (Orderry). Only an
    # identical line: the same product at the same price with the same description, for the same
    # item of the job (or the whole job): each item keeps its own parts. A second
    # line for the product with its own description ("stick R" next to "stick L") stays its own
    # line (QA wave 3).
    if data.kind == "product" and data.ref_id:
        # A kit's lines are never merged into: an extra must stay a line of its own.
        same = (await db.execute(select(OrderLine).where(
            OrderLine.order_id == order_id, OrderLine.ref_id == data.ref_id, OrderLine.kind == "product",
            OrderLine.bundle_group_id.is_(None), OrderLine.description == data.description,
            OrderLine.order_item_id == data.order_item_id)
            .execution_options(populate_existing=True))).scalars().all()
        existing = next((ln for ln in same if abs(float(ln.unit_price or 0) - float(data.unit_price or 0)) < 0.005), None)
        if existing and not kit_group:
            _before = _line_snapshot(existing)
            existing.qty += data.qty
            existing.total = q2(existing.qty * existing.unit_price *
                                   (1 - (existing.discount or 0)/100 if existing.discount_type != "fixed" else 1))
            # re-run proper calc
            tmp = LineIn(line_type=existing.line_type, description=existing.description, qty=existing.qty,
                         unit_price=existing.unit_price, cost_price=existing.cost_price or 0,
                         discount=existing.discount or 0, discount_type=existing.discount_type or "pct",
                         tax_rate=existing.tax_rate or 0, tax_mode=existing.tax_mode or "imposed")
            existing.total = _calc_line(tmp)
            if not order.is_estimate:      # estimates never deduct
                await _maybe_deduct(db, order, existing, data.qty, perms, current,
                                    picks=bin_picks.merged(data.bins, data.bin_id, data.qty),
                                    serial_number=data.serial_number)
            await _audit_line(db, current, order_id, existing, "order.line_update", before=_before)
            await _recalc_order(db, order)
            await db.commit()
            return {"ok": True, "line_id": existing.id, "merged": True,
                    "updated_at": await _saved_version(db, order)}   # N6: the drawer's next If-Match

    from backend.services.role_limits import allowed_price_type_ids
    await _apply_client_discount(db, current.org_id, order.client_id, data,
                                 allowed_pts=await allowed_price_type_ids(db, current))
    await _auto_apply_tax(db, current.org_id, data, order.location_id)
    await _guard_discount_approval(db, current.org_id, perms, data.discount, data.discount_type, is_owner=await _no_role_limits(db, current),
                                   base=(data.qty or 0) * (data.unit_price or 0))
    # 144gy — margin-floor guardrail: block a line discounted below the org's minimum.
    from backend.routers.pricing import evaluate_line_margin
    _mg = await evaluate_line_margin(
        db, current.org_id, kind=data.kind, ref_id=data.ref_id, unit_price=data.unit_price,
        qty=data.qty, discount=data.discount or 0, discount_type=data.discount_type or "pct",
        cost_price=data.cost_price)
    if _mg["blocked"]:
        raise HTTPException(409, f"Margin {_mg['margin_pct']}% is below the {_mg['floor']}% floor. "
                                 f"Lower the discount or raise the price.")
    total = _calc_line(data)
    if data.warranty_days is None:
        data.warranty_days = await _catalog_warranty(db, current.org_id, data.kind, data.ref_id)
    line = OrderLine(
        order_id=order_id, line_type=data.line_type, kind=data.kind, ref_id=data.ref_id,
        description=data.description, qty=data.qty, unit_price=data.unit_price,
        cost_price=data.cost_price, discount=data.discount, discount_type=data.discount_type, discount_paid_by=data.discount_paid_by,
        tax_id=data.tax_id, tax_rate=data.tax_rate, tax_mode=data.tax_mode,
        technician_id=data.technician_id, work_share=data.work_share, warranty_days=data.warranty_days,
        booked_hours=data.booked_hours or 0, co_technicians=data.co_technicians or [], total=total,
        order_item_id=data.order_item_id,
    )
    if kit_group:
        line.bundle_group_id, line.bundle_name = kit_group.bundle_group_id, kit_group.bundle_name
        line.bundle_print_mode, line.bundle_qty = kit_group.bundle_print_mode, kit_group.bundle_qty
        line.bundle_price_locked = kit_group.bundle_price_locked
        line.bundle_std_price = q2(await _catalog_price(db, current.org_id, data.kind, data.ref_id))
        line.tax_id, line.tax_rate, line.tax_mode = kit_group.tax_id, kit_group.tax_rate, kit_group.tax_mode
    db.add(line)
    await db.flush()
    # deduct stock for products (estimates never deduct)
    if data.kind == "product" and data.ref_id and not order.is_estimate:
        await _maybe_deduct(db, order, line, data.qty, perms, current,
                            picks=bin_picks.merged(data.bins, data.bin_id, data.qty),
                            serial_number=data.serial_number)
    # Memberships: a line the asset's plan includes goes to $0 (or gets the plan discount)
    # straight away, for staff allowed to apply plan benefits (docs/SPEC_memberships.md §7.4).
    if not order.is_estimate and not (data.discount or 0) \
            and await has_perm(db, current, "can_apply_membership_benefits"):
        from backend.services import memberships as _mb
        _hit = await _mb.coverage_for_line(db, await _mb.memberships_for_line(db, order, line), line)
        if _hit:
            await _mb.cover(db, order, line, *_hit)
            line.total = _calc_line(line)
            await db.flush()
    _prev_total = float(order.total or 0)
    if kit_group:
        line.total = _calc_line(_line_as_in(line))
        await _respread_kit(db, order_id, kit_group.bundle_group_id, actor=current,
                            change=f"Added {data.description}")
    await _audit_line(db, current, order_id, line, "order.line_add")
    await _recalc_order(db, order)
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id, f"Added {data.kind or data.line_type}: {data.description}")
    await _log_amount_change(db, current.org_id, order, _prev_total)
    await db.commit()
    resp = {"ok": True, "line_id": line.id,
            "updated_at": await _saved_version(db, order)}   # N6: the drawer's next If-Match
    if _mg["below_floor"] and _mg["guard"] == "warn":   # 144gy warn: allow but flag
        resp["margin_warning"] = f"Low margin: {_mg['margin_pct']}% (floor {_mg['floor']}%)."
    return resp


async def _take_off(db, order, line, qty, had) -> None:
    """`qty` of the `had` units the job took for `line` come off it (services/job_returns.take_off)."""
    from backend.services.job_returns import take_off
    if qty > 0:
        await _reverse_fulfillment(db, order, line.ref_id, await take_off(db, order.id, line, float(qty), float(had)))


async def _reverse_fulfillment(db, order, part_id, qty, *, ref_type="order", ref_id=None, units=None,
                               capped=True, to_bin=None):
    """Unwind a fulfillment: return qty to warehouse stock, release serialized
    units allocated to this order, and restore FIFO cost layers (newest first,
    capped at each layer's received qty). Mirrors _maybe_deduct.
    W3-C: never more than the job still holds — units the customer already brought back on a goods
    return (services/job_returns) aren't restocked a second time. A goods return calls this with its
    own movement ref, the units it named, capped=False (it checked the cap itself) and `to_bin`, the
    bin the person chose to put it in. `qty` are units that left a shelf (stock_consume.taken_qty).
    Track inventory off by now: they are off the job but on no shelf, written down as a return and
    an "untracked" movement that cancel out. Returns the qty put back."""
    from backend.services import stock_rows
    if not part_id or qty <= 0:
        return 0.0
    counts = await stock_rows.tracked(db, part_id)
    if capped:
        from backend.services.job_returns import returned_qty, still_held
        if await returned_qty(db, order.id, part_id) > 1e-9:
            qty = min(qty, await still_held(db, order.id, part_id))
            if qty <= 1e-9:
                return 0.0
    # Return stock to the location it was actually deducted from (recorded on the "use"
    # movement), not order.location_id — those differ after a work order is transferred to
    # another location, and returning to the new location would corrupt per-location on-hand.
    # ii144c: what the job still holds per (location, bin) — its "use" rows minus what it gave back —
    # so each bin gets back what was taken from it (latest-taken first), while the bin is in use.
    # Goods returns against the job (ref_type "client_return") gave some back already: they count too.
    # Units a goods return names go back to their own bins; a deleted bin's stock to the default bin.
    from backend.models import ClientReturn
    # Stock in no bin goes back to the warehouse it left, when that isn't the location's default one.
    held: dict = {}
    job_returns = select(ClientReturn.id).where(ClientReturn.order_id == order.id)
    for m_loc, m_bin, m_wh, m_qty in (await db.execute(select(
            StockMovement.location_id, StockMovement.bin_id, StockMovement.warehouse_id, StockMovement.qty).where(
            or_(and_(StockMovement.ref_id == order.id, StockMovement.ref_type == "order"),
                and_(StockMovement.ref_id.in_(job_returns), StockMovement.ref_type == "client_return")),
            StockMovement.part_id == part_id,
            StockMovement.movement_type.in_(("use", "return"))).order_by(StockMovement.created_at))).all():
        at = (m_loc, m_bin, None if m_bin else await stock_rows.elsewhere(db, m_loc, m_wh))
        held[at] = held.pop(at, 0) - float(m_qty or 0)   # latest-touched last
    parts, left = stock_rows.pick_back(held, qty, first=[(u.location_id, u.bin_id, None) for u in units or ()])
    if left > 1e-9:
        parts.append(((parts[0][0][0] if parts else None, None, None), left))
    if not counts:
        from backend.services import stock_consume
        for (m_loc, m_bin, _wh), q in parts:
            loc_id = m_loc or order.location_id
            for kind, n in (("return", q), ("untracked", -q)):
                db.add(StockMovement(part_id=part_id, location_id=loc_id, bin_id=m_bin,
                                     movement_type=kind, qty=n, ref_type=ref_type, ref_id=ref_id or order.id))
            await stock_consume.forget_draws(db, order.id, part_id, loc_id, q)
        return 0.0
    to_bin = await bin_picks.put_in(db, order.org_id, to_bin)
    plan = []         # (location, the bin it left, the bin it goes back to, qty, the warehouse when in no bin)
    for (m_loc, m_bin, m_wh), q in parts:
        loc_id = m_loc or order.location_id
        if to_bin:
            await stock_rows.check_bin(db, order.org_id, loc_id, to_bin)
            plan.append((loc_id, m_bin, to_bin, q, None))
            continue
        plan.append((loc_id, m_bin, await stock_rows.landing_bin(db, order.org_id, loc_id, m_bin)
                     if m_bin else None, q, m_wh))
    for loc_id, _from, back_bin, q, m_wh in plan:
        try:
            row = await stock_rows.add(db, part_id, loc_id, q, bin_id=back_bin, warehouse_id=m_wh)
        except HTTPException as e:
            if e.status_code != 403:
                raise
            raise await _unwind_out_of_reach(db, order, part_id, loc_id) from e
        db.add(StockMovement(part_id=part_id, location_id=loc_id, bin_id=back_bin, warehouse_id=row.warehouse_id,
                             movement_type="return", qty=q, ref_type=ref_type, ref_id=ref_id or order.id))
    from backend.models import SerializedItem
    # Release serialized units: the ones named, else the newest allocated that came from the bins the
    # stock goes back to. Each lands in the bin its stock did.
    pool = list(units) if units is not None else list((await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == order.org_id, SerializedItem.part_id == part_id,
        SerializedItem.order_id == order.id, SerializedItem.status == "allocated_to_order")
        .order_by(SerializedItem.created_at.desc()))).scalars().all())
    slots = [(loc_id, src, to) for loc_id, src, to, q, _wh in plan for _ in range(int(q + 1e-9))]
    released, open_slots = [], []
    for slot in slots:
        s = next((u for u in pool if (u.location_id, u.bin_id) == slot[:2]), None)
        if s is None:
            open_slots.append(slot)
        else:
            pool.remove(s)
            released.append((s, slot))
    released += zip(pool, open_slots)
    from backend.services import serial_log
    for s, (loc_id, _from, to) in released:
        s.status = "in_stock"
        s.order_id = None
        if units is not None or s.location_id != loc_id:
            s.warehouse_id = None
        s.location_id, s.bin_id = loc_id, to
        if units is None:      # a goods return writes its own passport line
            serial_log.record(db, s, "returned", ref_type="order", ref_id=order.id,
                              label=f"Taken off {order.order_number}")
    # Restore cost layers at the location each unit goes back to (audit INV-02: per location and
    # locked, like sales and write-offs — newest layer first, never above what a layer received).
    from backend.services import stock_consume
    for loc_id, _from, _to, q, _wh in plan:
        await stock_consume.restore_layers(db, order.org_id, part_id, loc_id, q, order_id=order.id)
    return float(qty)


async def _unwind_out_of_reach(db, order, part_id, location_id) -> HTTPException:
    """The 403 when a job's part goes back to a shelf the person can't reach, saying which job,
    which part and which branch (E1 follow-up: the generic stock-reach 403 named only the branch,
    so it read as unrelated to the line being removed)."""
    from backend.models import Location, Part
    part = (await db.execute(select(Part.name).where(Part.id == part_id))).scalar_one_or_none() or "This part"
    where = (await db.execute(select(Location.name).where(Location.id == location_id))).scalar_one_or_none() \
        if location_id else None
    where = where or "the branch it came from"
    return HTTPException(403, f"{part} on {order.order_number} goes back to {where}, where it was taken "
                              f"from, and you don't have access to stock there. Ask a manager, or someone "
                              f"who works at {where}, to do this.")


async def _resolve_variant_part(db, org_id, configured, device):
    """144db — device-aware job-kit slot. Given the configured fallback part and the WO's device,
    return the in-category part that FITS the device, preferring one with stock. No device, no
    category, or no fit → the configured part (the safe default)."""
    from backend.models import Part
    from backend.services.compatibility import part_fits
    if not configured or not device or not getattr(configured, "category_id", None):
        return configured
    if not (device.brand or device.model):
        return configured
    pool = (await db.execute(select(Part).where(
        Part.org_id == org_id, Part.category_id == configured.category_id,
        Part.active == True).options(selectinload(Part.stock_levels)))).scalars().all()  # noqa: E712
    fits = [p for p in pool if part_fits(p.compatibility_json, device.brand, device.model)]
    if not fits:
        return configured
    # prefer a fitting part that has stock, else the first fitting one (stable by name)
    fits.sort(key=lambda p: p.name or "")
    from backend.services.stock_rows import is_tracked
    with_stock = [p for p in fits if not is_tracked(p) or sum((sl.qty_available or 0) for sl in (p.stock_levels or [])) > 0]
    return (with_stock or fits)[0]


async def _maybe_deduct(db, order, line, qty, perms, current, *, picks=None, serial_number=None,
                        lenient: bool = False):
    """Deduct qty of a product line from stock; mark true shortfall as pending. Returns the units
    actually drawn. The one way a job takes stock (create, add, merge, qty up, convert, receive
    pending): estimates never move stock.
    144at — reservation-aware: a job may take only FREE stock + its own reservation. Units
    reserved for a *different* job are blocked (409) unless the actor can override, in which case
    they're drawn from those holds FIFO and audited.
    `lenient` (convert, receive pending — nobody picked these units by hand): never override another
    job's hold and never refuse; whatever can't be taken freely stays pending.
    ii144c — `picks` ([(bin, qty), …], services/bin_picks) are the bins the person chose: exactly those,
    or 409. Only what the location doesn't hold at all may stay pending. `serial_number` is the exact
    unit used, from its own bin. Each bin drawn gets its own "use" movement.
    A product with Track inventory off is only noted on the line (stock_consume.note_untracked)."""
    if order.is_estimate or not line.ref_id or qty <= 0:
        return 0.0
    from backend.services import stock_rows
    if not await stock_rows.tracked(db, line.ref_id):     # used freely: no shelf, no pending, no bins
        from backend.services.stock_consume import note_untracked, settle_waiting_back
        note_untracked(line, qty, back=settle_waiting_back(line))
        if not line.cost_price:      # no deliveries to cost it from: the product's own cost price
            line.cost_price = await _catalog_cost(db, order.org_id, "product", line.ref_id)
        return 0.0
    bin_id = None
    if picks:
        from backend.models import Part
        part = (await db.execute(select(Part).where(Part.id == line.ref_id))).scalar_one()
        picks = await bin_picks.settle(db, order.org_id, part, picks, order.location_id, qty, exact=False)
    prefilled = isinstance(picks, bin_picks.Prefilled)
    if serial_number and prefilled:
        picks = None
    if picks:
        for b, _q in picks:
            if b:
                await stock_rows.check_bin(db, order.org_id, order.location_id, b)
        if bin_picks.total(picks) > qty + 1e-6:
            bin_picks.check_total(picks, qty, line.description)
    if serial_number:     # the named unit must be in stock here before anything moves
        from backend.models import SerializedItem
        from backend.services.serial_intake import matches as _sn_matches
        named = (await db.execute(select(SerializedItem).where(
                SerializedItem.org_id == order.org_id, SerializedItem.part_id == line.ref_id,
                SerializedItem.location_id == order.location_id, SerializedItem.status == "in_stock",
                _sn_matches(SerializedItem.serial_number, serial_number)))).scalars().first()
        if not named:
            raise HTTPException(409, f"Serial {serial_number} isn't in stock here for this product")
        if picks and named.bin_id not in [b for b, _q in picks]:
            raise HTTPException(409, f"Serial {serial_number} isn't in that bin")
        bin_id = named.bin_id      # the unit's own bin is where its stock comes from
    from backend.services import reservations as _rsv
    from backend.services import stock_consume
    # Lock the stock rows first so the availability we plan on is the availability we draw from.
    await stock_consume.lock_rows(db, line.ref_id, order.location_id)
    if picks:
        picks = await _picks_on_hand(db, order, line, qty, picks)
    want = qty
    if lenient:
        allow_override = False
        p = await _rsv.plan_consumption(db, part_id=line.ref_id, location_id=order.location_id,
                                        order_id=order.id, qty=qty)
        want = max(min(qty, max(p["free"], 0) + p["own"]), 0)
    else:
        # H-11: the owner can always take reserved goods (Orderry). has_perm is owner-aware
        # (auth.is_shop_owner), so an owner carrying an explicit role is no longer refused the way
        # the role-map-only check refused them; roles still need can_override_reservation ticked.
        # A non-employee actor (the public recommendation-approve path passes a customer shim with
        # no org_id) never overrides a hold — and must not reach the org-scoped has_perm lookup.
        allow_override = bool(getattr(current, "org_id", None)) \
            and await has_perm(db, current, "can_override_reservation")
    g = {"take": 0, "pending": 0, "blocked": 0}
    if want > 0:
        g = await _rsv.guard_and_draw(
            db, org_id=order.org_id, part_id=line.ref_id, location_id=order.location_id,
            order_id=order.id, qty=want, actor_id=current.id, allow_override=allow_override,
            taken_label=order.order_number)
    if g["blocked"] > 0:
        raise HTTPException(409, f"{g['blocked']:g} unit(s) of this part are reserved for another job. "
                                 f"A manager with override permission must approve using them.")
    shortfall = g["pending"] + (qty - want)
    if shortfall > 0 and not lenient and perms.get("can_add_without_stock") is False:
        raise HTTPException(403, "Not enough free stock and you can't add without deduction.")
    if prefilled and picks and abs(bin_picks.total(picks) - g["take"]) > 1e-6:
        picks = None
    if picks and bin_picks.total(picks) > g["take"] + 1e-6:
        raise HTTPException(409, f"Stock of “{line.description}” just changed. Check the bins and add it again.")
    taken = await _consume_from_bins(db, order, line, g["take"], current,
                                     bin_id=bin_id, serial_number=serial_number, picks=picks)
    shortfall += g["take"] - taken          # lost the last unit to a concurrent job → pending
    line.pending_stock = (line.pending_stock or 0) + shortfall
    stock_consume.note_waiting_back(line)
    return taken


async def _picks_on_hand(db, order, line, qty: float, picks: list) -> list:
    """The chosen bins, cut to what can leave the shelf now. One bin chosen for more than the whole
    location holds gives what is there (the rest is pending, as without a choice); a choice that leaves
    out stock the location does have is refused, so nothing is taken from a bin nobody picked."""
    from backend.services import stock_rows
    have, _held = await stock_rows.totals(db, line.ref_id, order.location_id)
    can = min(float(qty), max(have, 0.0))
    if len(picks) == 1 and picks[0][1] > can:
        picks = [(picks[0][0], can)] if can > 1e-9 else []
    if bin_picks.total(picks) + 1e-6 < can:
        bin_picks.check_total(picks, can, line.description)
    return picks


async def _consume_from_bins(db, order, line, qty, current, *, bin_id=None, serial_number=None,
                             picks=None) -> float:
    """stock_consume.consume_for_line, bin-aware (ii144c): draws only what is on the shelf (never
    below zero, so two jobs racing for the last unit can't both take it), the chosen bin first;
    one "use" movement per bin it came from; FIFO cost layers folded into the line's unit cost;
    serial units allocated from the bins the stock came from (the named unit first), each with a
    passport line. Returns the units actually drawn; the caller books the rest as pending."""
    from backend.services import stock_consume
    part_id = line.ref_id
    if not part_id or qty <= 1e-9:
        return 0.0
    if picks:
        from backend.models import Part
        part = (await db.execute(select(Part).where(Part.id == part_id))).scalar_one()
        drawn = await bin_picks.draw(db, order.org_id, part, order.location_id, picks)
    else:
        drawn = await stock_consume._draw_what_is_there(db, part_id, order.location_id, qty, bin_id)
    taken = sum(t_qty for _b, t_qty in drawn)
    if taken <= 1e-9:
        return 0.0
    for t in drawn:    # one movement per bin it came from
        db.add(StockMovement(part_id=part_id, location_id=order.location_id, bin_id=t[0], warehouse_id=t.warehouse_id,
                             movement_type="use", qty=-t[1], ref_type="order", ref_id=order.id,
                             created_by_id=current.id))
    # FIFO cost layers for the drawn units; the line's other units keep their cost.
    layered, layer_cost = await stock_consume._consume_layers(db, order.org_id, part_id, taken, order.location_id,
                                                              journal=line)
    if layered > 1e-9:
        old_cost = float(line.cost_price or 0)
        new_unit = (layer_cost + (taken - layered) * old_cost) / taken
        total_units = float(line.qty or 0)
        if total_units > 1e-9:
            line.cost_price = round((old_cost * max(total_units - taken, 0) + new_unit * taken)
                                    / max(total_units, taken), 4)
        else:
            line.cost_price = round(new_unit, 4)
    # Serialized units: the named unit first, then units from the bins the stock came from.
    from backend.services import serial_log
    serial_log.record_many(db, await stock_consume.allocate_serials(
        db, org_id=order.org_id, part_id=part_id, order_id=order.id, location_id=order.location_id,
        drawn=drawn, bin_id=bin_id, serial_number=serial_number),
        "used", ref_type="order", ref_id=order.id, label=f"Used on {order.order_number}", actor_id=current.id)
    from backend.services import inventory_alerts as _alerts  # 144bo: low-stock alert
    await _alerts.maybe_low_stock_by_id(db, order.org_id, part_id)
    return taken


async def _lock_for_lines(db, order) -> None:
    """Every change to a job's lines (add, edit, remove, merge) takes the job's lock first and
    re-reads it, so two people on one job queue up: neither loses the other's edit, stock moves
    for what is saved now (not a stale qty), a line removed twice returns its stock once, and the
    order total is recomputed from every line. Lines are read after this with populate_existing."""
    from backend.services.invoice_money import lock_order
    await lock_order(db, order.id)
    await db.refresh(order)


def _line_as_in(line) -> "LineIn":
    return LineIn(line_type=line.line_type, description=line.description or "", qty=line.qty,
                  unit_price=line.unit_price or 0, cost_price=line.cost_price or 0,
                  discount=line.discount or 0, discount_type=line.discount_type or "pct",
                  tax_rate=line.tax_rate or 0, tax_mode=line.tax_mode or "imposed")


async def _respread_kit(db, order_id, group_id, *, actor=None, change: str = ""):
    """Fixed-price kit: the customer's price for the kit stays put. Re-divide the locked total
    across the lines still in the kit, in proportion to their standard price (kit_print.spread).
    A kit priced as the sum of its parts has no lock and is left alone. When a person's change
    caused it (actor), the old and new line prices are audited."""
    from backend.services import kit_print
    members = (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id, OrderLine.bundle_group_id == group_id)
        .order_by(OrderLine.id))).scalars().all()
    locked = next((m.bundle_price_locked for m in members if m.bundle_price_locked is not None), None)
    if locked is None:
        return
    moved = {}
    for m, unit, adjust in kit_print.spread(locked, list(members)):
        before = float(m.unit_price or 0)
        m.unit_price = unit
        m.bundle_price_locked = locked
        m.total = q2(_calc_line(_line_as_in(m)) + adjust)
        if before != unit:
            moved[m.description or m.id] = [before, unit]
    if actor is not None and moved:
        from backend.services.audit import record as _audit
        await _audit(db, org_id=actor.org_id, actor_id=actor.id, action="order.kit_respread",
                     entity_type="order", entity_id=order_id,
                     diff={"kit": members[0].bundle_name if members else None, "group_id": group_id,
                           "change": change[:300], "kit_price": locked, "unit_prices": moved})


async def _kit_invoice_statuses(db, order_id, members) -> list[str]:
    """Statuses of the live (not cancelled) invoices that bill this kit's lines: a partial invoice
    listing one of them, or an invoice for the whole job (one that lists no job lines of its own)."""
    from backend.models import Invoice, InvoiceLine, InvoiceOrder
    from backend.services.invoicing import VOID_STATUSES
    ids = [m.id for m in members]
    out = list((await db.execute(select(Invoice.status).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id).where(
        InvoiceLine.order_line_id.in_(ids), Invoice.status.notin_(VOID_STATUSES)))).scalars().all())
    linked = select(InvoiceOrder.invoice_id).where(InvoiceOrder.order_id == order_id)
    partial = select(InvoiceLine.invoice_id).where(InvoiceLine.order_line_id.isnot(None))
    out += list((await db.execute(select(Invoice.status).where(
        (Invoice.order_id == order_id) | Invoice.id.in_(linked),
        Invoice.id.notin_(partial), Invoice.status.notin_(VOID_STATUSES)))).scalars().all())
    return [x or "draft" for x in out]


async def _guard_kit_change(db, current, order_id, group_id, *, adds_value: bool):
    """What may change inside a kit on a job, before anything is written.
    - Lines billed on a live partial invoice are frozen: re-sharing the kit price would rewrite them.
    - In a fixed-price kit, more parts (or more of a part) at the same price is a giveaway:
      it needs the kit-price permission. Fewer parts keeps the customer's price; anyone may.
    - In a kit priced as the sum of its parts that prints as one line, adding a line puts a charge
      under the kit's name: it needs the kit print permission."""
    from backend.services import kit_print
    members = (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id, OrderLine.bundle_group_id == group_id))).scalars().all()
    if not members:
        return
    if await _kit_invoice_statuses(db, order_id, members):
        raise HTTPException(409, "Part of this kit is already on an invoice. Cancel that invoice to change the kit.")
    locked = any(m.bundle_price_locked is not None for m in members)
    if adds_value and locked and not await has_perm(db, current, "can_change_kit_price"):
        raise HTTPException(403, "This kit has a fixed price, so adding to it gives parts away. "
                                 "Add it as an extra, or ask a manager to change the kit.")
    if (adds_value and not locked and kit_print.norm_mode(members[0].bundle_print_mode) != kit_print.ITEMIZED
            and not await has_perm(db, current, "can_change_kit_print")):
        raise HTTPException(403, "This kit prints as one line, so the customer wouldn't see this charge. "
                                 "Add it as an extra, or ask a manager.")


class KitUpdate(BaseModel):
    print_mode: Optional[str] = None     # itemized | one_line | one_line_includes (this job only)
    price: Optional[float] = None        # a new fixed total for this kit on this job
    reason: Optional[str] = None         # required with price; kept in the audit log



@router.patch("/{order_id}/kits/{group_id}")
async def update_kit(
    order_id: str,
    group_id: str,
    data: KitUpdate,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """One kit on one job: how it prints for the customer, and (manager) its locked price.
    Both changes are audited; money stays on the kit's real lines."""
    from backend.services import kit_print
    from backend.services.audit import record as _audit
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_editable(db, order, current)
    members = (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id, OrderLine.bundle_group_id == group_id))).scalars().all()
    if not members:
        raise HTTPException(404, "That kit isn't on this job")
    name = members[0].bundle_name
    if data.print_mode is not None:
        await assert_perm(db, current, "can_change_kit_print")
        if data.print_mode not in kit_print.PRINT_MODES:
            raise HTTPException(400, "Choose One line, One line and what's included, or Item by item")
        before = kit_print.norm_mode(members[0].bundle_print_mode)
        if before != data.print_mode and any(
                st != "draft" for st in await _kit_invoice_statuses(db, order_id, members)):
            raise HTTPException(409, "This kit is on an invoice the customer already has, so it keeps printing "
                                     "the same way. Print an itemised copy instead.")
        if before != data.print_mode:
            for m in members:
                m.bundle_print_mode = data.print_mode
            await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.kit_print_mode",
                         entity_type="order", entity_id=order.id,
                         diff={"kit": name, "group_id": group_id, "print_mode": [before, data.print_mode]})
    if data.price is not None:
        await assert_perm(db, current, "can_change_kit_price")
        if not kit_print.price_ok(data.price):     # checked here: a NaN can't be echoed in a 422
            raise HTTPException(400, "Enter a kit price of 0 or more")
        reason = (data.reason or "").strip()
        if len(reason) < 3:
            raise HTTPException(400, "Say why the kit price is changing")
        await _guard_kit_change(db, current, order_id, group_id, adds_value=False)
        before = members[0].bundle_price_locked
        if before is None:
            before = q2(sum(float(m.qty or 0) * float(m.unit_price or 0) for m in members))
        new = q2(data.price)
        for m in members:
            m.bundle_price_locked = new
        _prev_total = float(order.total or 0)
        await db.flush()
        await _respread_kit(db, order_id, group_id)
        await _recalc_order(db, order)
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.kit_price_override",
                     entity_type="order", entity_id=order.id,
                     diff={"kit": name, "group_id": group_id, "price": [before, new], "reason": reason[:500]})
        await _log_amount_change(db, current.org_id, order, _prev_total)
    await db.commit()
    return {"ok": True, "order_total": order.total, "print_mode": kit_print.norm_mode(members[0].bundle_print_mode),
            "price": members[0].bundle_price_locked}


class LineUpdate(BaseModel):
    order_item_id: Optional[str] = None              # several items per job ("" / null = whole job)
    qty: Optional[Qty] = None
    unit_price: Optional[float] = None
    cost_price: Optional[float] = None
    discount: Optional[float] = None
    discount_type: Optional[str] = None
    description: Optional[str] = None
    technician_id: Optional[str] = None
    work_share: Optional[Pct] = None               # 144av #3
    booked_hours: Optional[float] = None             # 144av #2
    co_technicians: Optional[list] = None            # 144av #3


    # Security phase 3: negative quantities/prices/discounts and >100% discounts used to
    # create phantom stock and zero/negative totals that slipped past every guard.
    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        if v is not None and v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("unit_price", "cost_price", "discount")
    @classmethod
    def _non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("Prices, costs and discounts can't be negative")
        return v

    # B-09: same bounds as the create path — a share is a fraction (0–1) and hours can't be negative.
    @field_validator("work_share")
    @classmethod
    def _share_fraction(cls, v):
        if v is not None and not (0 <= v <= 1):
            raise ValueError("Work share must be between 0 and 100%")
        return v

    @field_validator("booked_hours")
    @classmethod
    def _hours_non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("Booked hours can't be negative")
        return v

    @field_validator("discount_type")
    @classmethod
    def _known_discount_type(cls, v):
        if v is not None and v not in ("pct", "fixed"):
            raise ValueError("discount_type must be 'pct' or 'fixed'")
        return v

    @model_validator(mode="after")
    def _pct_at_most_100(self):
        if (self.discount_type or "pct") == "pct" and (self.discount or 0) > 100:
            raise ValueError("A percentage discount can't exceed 100%")
        return self

    @model_validator(mode="after")
    def _co_tech_shares_valid(self):
        for c in (self.co_technicians or []):
            if isinstance(c, dict) and c.get("share") is not None:
                try:
                    s = float(c["share"])
                except (TypeError, ValueError):
                    raise ValueError("Each co-technician share must be a number between 0 and 100%")
                if not (0 <= s <= 1):
                    raise ValueError("Each co-technician share must be between 0 and 100%")
        return self

@router.patch("/{order_id}/lines/{line_id}")
async def update_line(
    order_id: str,
    line_id: str,
    data: LineUpdate,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Edit qty/price/cost/discount of a line; totals auto-recalc (Orderry)."""
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _lock_for_lines(db, order)
    await _guard_editable(db, order, current)
    line = (await db.execute(select(OrderLine).where(OrderLine.id == line_id, OrderLine.order_id == order_id)
                             .execution_options(populate_existing=True))).scalar_one_or_none()
    if not line:
        raise HTTPException(404, "Line not found")
    if line.kind == "refund":
        raise HTTPException(409, "This line is a refund. Delete the refund (Finance > Refunds) to undo it.")
    if line.kind == "membership":
        # The plan's own price: removing it would make the plan free. Cancel the membership instead.
        raise HTTPException(409, "This is a membership plan. Cancel it from the customer's membership instead.")
    from backend.routers.engage import refuse_redemption_edit
    refuse_redemption_edit(line)   # audit FIN-03: a gift card/coupon/points line matches its ledger
    payload = data.model_dump(exclude_unset=True)
    # A qty change can cut the bill as surely as deleting the line, so it needs the same right.
    if "qty" in payload and float(payload["qty"] or 0) != float(line.qty or 0):
        need = "can_add_products" if line.kind == "product" else "can_add_services"
        if (await _order_perms(db, current)).get(need) is False:
            raise HTTPException(403, "You don't have permission to change quantities on this job")
        if line.kind == "product" and line.ref_id:
            from backend.models import Part
            from backend.services import stock_rows
            part = (await db.execute(select(Part).where(Part.id == line.ref_id))).scalar_one_or_none()
            if part is not None:
                stock_rows.check_whole(part, payload["qty"])
    if payload.keys() & {"qty", "unit_price", "discount", "discount_type", "tax_rate", "tax_mode"}:
        from backend.services.invoice_money import assert_line_editable
        await assert_line_editable(db, line.id)   # not under a sent or paid invoice
    # A cost change from someone who may not set costs is refused, not silently dropped (a 200
    # that changed nothing — QA 31 Oct 2026). The editor only sends cost when it showed it.
    if "cost_price" in payload and float(payload["cost_price"] or 0) != float(line.cost_price or 0):
        await assert_perm(db, current, "can_set_cost_price")
    if not await _no_role_limits(db, current) and not (await _order_perms(db, current)).get("can_view_purchase_price"):
        payload.pop("cost_price", None)
    if "discount_type" in payload and (payload["discount_type"] or "pct") != (line.discount_type or "pct"):
        await assert_perm(db, current, "can_set_discount_type")
    # Changing what the customer pays needs the matching right (a technician can't zero a job).
    if "discount" in payload and (payload["discount"] or 0) != (line.discount or 0):
        await assert_perm(db, current, "can_discount_no_approval")   # PR C1: the "Yes" level
    if "unit_price" in payload and payload["unit_price"] is not None and float(payload["unit_price"]) != float(line.unit_price or 0):
        if line.bundle_group_id and line.bundle_price_locked is not None:
            raise HTTPException(409, "This line is part of a fixed-price kit. Change the kit's price instead.")
        await assert_perm(db, current, "can_edit_sale_price_no_approval")   # PR C1: the "Yes" level
    if "order_item_id" in payload:
        payload["order_item_id"] = payload["order_item_id"] or None
        if payload["order_item_id"]:
            from backend.services import multi_asset as _ma
            await _ma.require_enabled(db, current.org_id)
            await _ma.item_for_order(db, current.org_id, order.id, payload["order_item_id"])
    # 144aw — validate labour attribution against the org + 100% split before persisting.
    if "co_technicians" in payload or "technician_id" in payload:
        await _validate_line_assignment(
            db, current.org_id,
            technician_id=payload.get("technician_id", line.technician_id),
            co_technicians=payload.get("co_technicians", line.co_technicians))
    old_qty = line.qty or 0
    if line.bundle_group_id and "qty" in payload and (payload["qty"] or 0) != old_qty:
        await _guard_kit_change(db, current, order_id, line.bundle_group_id,
                                adds_value=(payload["qty"] or 0) > old_qty)
    if line.bundle_group_id and "order_item_id" in payload and payload["order_item_id"] != line.order_item_id:
        raise HTTPException(409, "A kit's lines stay with the kit. Move the whole kit, or remove this line and add it again.")
    _before = _line_snapshot(line)
    for k, v in payload.items():
        setattr(line, k, v)
    # Stock follows the qty change for product lines on real orders (Orderry).
    if (line.kind == "product" and line.ref_id and not order.is_estimate
            and "qty" in payload and (line.qty or 0) != old_qty):
        delta = (line.qty or 0) - old_qty
        if delta > 0:
            await _maybe_deduct(db, order, line, delta, await _order_perms(db, current), current)
        else:
            dec = -delta
            from_pending = min(dec, line.pending_stock or 0)
            line.pending_stock = (line.pending_stock or 0) - from_pending
            from backend.services import stock_consume
            stock_consume.note_waiting_back(line)
            await _take_off(db, order, line, dec - from_pending, old_qty - from_pending - (line.pending_stock or 0))
    # 144hd — discount-approval gate on edit
    await _guard_discount_approval(db, current.org_id, await _order_perms(db, current),
                                   line.discount, line.discount_type, is_owner=await _no_role_limits(db, current),
                                   base=(line.qty or 0) * (line.unit_price or 0))
    # 144ha — margin-floor guardrail also on edit (can't cheap-add then discount here)
    from backend.routers.pricing import evaluate_line_margin
    _mg = await evaluate_line_margin(
        db, current.org_id, kind=line.kind, ref_id=line.ref_id, unit_price=line.unit_price or 0,
        qty=line.qty or 0, discount=line.discount or 0, discount_type=line.discount_type or "pct",
        cost_price=line.cost_price)
    if _mg["blocked"]:
        raise HTTPException(409, f"Margin {_mg['margin_pct']}% is below the {_mg['floor']}% floor. "
                                 f"Lower the discount or raise the price.")
    if (line.discount_type or "pct") == "fixed" and \
            (line.discount or 0) > q2((line.qty or 0) * (line.unit_price or 0)) + 0.005:
        raise HTTPException(422, "A discount can't be more than the line's price")
    if (line.discount_type or "pct") == "pct" and (line.discount or 0) > 100:
        raise HTTPException(422, "A percentage discount can't exceed 100%")
    tmp = LineIn(line_type=line.line_type, description=line.description or "", qty=line.qty,
                 unit_price=line.unit_price, cost_price=line.cost_price or 0,
                 discount=line.discount or 0, discount_type=line.discount_type or "pct",
                 tax_rate=line.tax_rate or 0, tax_mode=line.tax_mode or "imposed")
    line.total = _calc_line(tmp)
    if line.bundle_group_id and line.bundle_price_locked is not None:
        # Any edit re-shares the locked price, so its last-cent correction isn't lost.
        change = (f"{line.description}: qty {old_qty:g} → {line.qty:g}" if (line.qty or 0) != old_qty
                  else f"{line.description} edited")
        await _respread_kit(db, order_id, line.bundle_group_id, actor=current, change=change)
    await _audit_line(db, current, order_id, line, "order.line_update", before=_before)
    from backend.routers.engage import recap_redemptions
    await recap_redemptions(db, current.org_id, order, current.id)   # FIN-03: no redemption the job doesn't need
    await _recalc_order(db, order)
    await db.commit()
    resp = {"ok": True, "total": line.total, "order_total": order.total,
            "updated_at": await _saved_version(db, order)}   # N6: the drawer's next If-Match
    if _mg["below_floor"] and _mg["guard"] == "warn":
        resp["margin_warning"] = f"Low margin: {_mg['margin_pct']}% (floor {_mg['floor']}%)."
    return resp


@router.delete("/{order_id}/lines/{line_id}")
async def delete_line(
    order_id: str,
    line_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Remove a line; return any deducted stock (Orderry)."""
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _lock_for_lines(db, order)
    await _guard_editable(db, order, current)
    line = (await db.execute(select(OrderLine).where(OrderLine.id == line_id, OrderLine.order_id == order_id)
                             .execution_options(populate_existing=True))).scalar_one_or_none()
    if not line:
        raise HTTPException(404, "Line not found")
    if line.kind == "refund":
        raise HTTPException(409, "This line is a refund. Delete the refund (Finance > Refunds) to undo it.")
    # Removing a line takes the same right as adding one (this had no check at all).
    perms = await _order_perms(db, current)
    need = "can_add_products" if line.kind == "product" else "can_add_services"
    if perms.get(need) is False:
        raise HTTPException(403, "You don't have permission to remove lines from this job")
    if line.kind == "membership":
        # The plan's own price: removing it would make the plan free. Cancel the membership instead.
        raise HTTPException(409, "This is a membership plan. Cancel it from the customer's membership instead.")
    if line.bundle_group_id:
        await _guard_kit_change(db, current, order_id, line.bundle_group_id, adds_value=False)
    # return previously-deducted stock for product lines (incl. serials + cost layers)
    if line.kind == "product" and line.ref_id and not order.is_estimate:
        had = (line.qty or 0) - (line.pending_stock or 0)
        await _take_off(db, order, line, had, had)
    _prev_total = float(order.total or 0)
    _kit = line.bundle_group_id
    from backend.services.invoice_money import release_line
    await release_line(db, line.id)   # refused on a sent/paid invoice; off any draft that lists it
    # Audit FIN-03: a gift card / coupon / points line gives back what it spent (row-locked); a
    # coupon split over tax groups goes as a whole.
    from backend.routers.engage import give_back_redemption
    for other in await give_back_redemption(db, current.org_id, order, line, current.id):
        if other.id != line.id:
            await release_line(db, other.id)
            await db.delete(other)
    await _audit_line(db, current, order_id, line, "order.line_delete")
    # H2: time billed onto (or attributed to) this line points at it (TimeEntry.order_line_id, a FK
    # with no ON DELETE): clear it first, so the delete works and the time can be billed again.
    from sqlalchemy import update as _update

    from backend.models import TimeEntry as _TE
    await db.execute(_update(_TE).where(_TE.order_line_id == line.id).values(order_line_id=None)
                     .execution_options(synchronize_session=False))
    await db.delete(line)
    await db.flush()
    if _kit:
        await _respread_kit(db, order_id, _kit, actor=current, change=f"Removed {line.description}")
    from backend.routers.engage import recap_redemptions
    await recap_redemptions(db, current.org_id, order, current.id)   # FIN-03: no redemption the job doesn't need
    await _recalc_order(db, order)
    await _log_amount_change(db, current.org_id, order, _prev_total)
    await db.commit()
    return {"ok": True, "order_total": order.total}


@router.delete("/{order_id}/kits/{group_id}")
async def delete_kit(
    order_id: str,
    group_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Remove a whole kit from a job in one go: every line goes, or none does (a kit is never left
    half removed with its price re-spread over what's left). Stock taken for its parts goes back."""
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    # Audit INV-10: the job's lock and a fresh read, as delete_line — two removals of one kit queue
    # up and the second finds nothing, instead of both giving the stock back.
    await _lock_for_lines(db, order)
    await _guard_editable(db, order, current)
    lines = (await db.execute(select(OrderLine).where(
        OrderLine.order_id == order_id, OrderLine.bundle_group_id == group_id)
        .execution_options(populate_existing=True))).scalars().all()
    if not lines:
        raise HTTPException(404, "Kit not found on this job")
    perms = await _order_perms(db, current)
    for line in lines:
        need = "can_add_products" if line.kind == "product" else "can_add_services"
        if perms.get(need) is False:
            raise HTTPException(403, "You don't have permission to remove this kit from the job")
    await _guard_kit_change(db, current, order_id, group_id, adds_value=False)
    _prev_total = float(order.total or 0)
    from backend.services import stock_rows
    await stock_rows.tracked_ids(db, [ln.ref_id for ln in lines if ln.kind == "product"])
    for line in lines:
        if line.kind == "product" and line.ref_id and not order.is_estimate:
            had = (line.qty or 0) - (line.pending_stock or 0)
            await _take_off(db, order, line, had, had)
        await _audit_line(db, current, order_id, line, "order.line_delete")     # INV-10
    # H2: as delete_line, free the time billed onto these lines before they go.
    from sqlalchemy import update as _update

    from backend.models import TimeEntry as _TE
    await db.execute(_update(_TE).where(_TE.order_line_id.in_([line.id for line in lines]))
                     .values(order_line_id=None).execution_options(synchronize_session=False))
    for line in lines:
        await db.delete(line)
    await db.flush()
    from backend.routers.engage import recap_redemptions
    await recap_redemptions(db, current.org_id, order, current.id)   # FIN-03: no redemption the job doesn't need
    await _recalc_order(db, order)
    await _log_amount_change(db, current.org_id, order, _prev_total)
    await db.commit()
    return {"ok": True, "removed": len(lines), "order_total": order.total}
from sqlalchemy import or_ as _or

from backend.models import SavedFilter
from backend.services.money import msum, q2, q4, round_to_step


class SavedFilterIn(BaseModel):
    name: str
    params: dict
    is_shared: bool = False

@router.get("/filters/saved")
async def list_saved_filters(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(
        select(SavedFilter).where(
            SavedFilter.org_id == current.org_id,
            _or(SavedFilter.employee_id == current.id, SavedFilter.is_shared == True),  # noqa: E712
        ).order_by(SavedFilter.name)
    )).scalars().all()
    return {"items": [
        {"id": f.id, "name": f.name, "params": f.params, "is_shared": f.is_shared,
         "mine": f.employee_id == current.id}
        for f in rows
    ]}

@router.post("/filters/saved", status_code=201)
async def create_saved_filter(
    data: SavedFilterIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    if data.is_shared:
        await assert_perm(db, current, "can_manage_shared_filters")
    f = SavedFilter(org_id=current.org_id, employee_id=current.id,
                    name=data.name, params=data.params, is_shared=data.is_shared)
    db.add(f)
    await db.commit()
    await db.refresh(f)
    return {"id": f.id, "name": f.name, "params": f.params, "is_shared": f.is_shared, "mine": True}

@router.delete("/filters/saved/{filter_id}")
async def delete_saved_filter(
    filter_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    f = (await db.execute(select(SavedFilter).where(
        SavedFilter.id == filter_id, SavedFilter.org_id == current.org_id))).scalar_one_or_none()
    if not f:
        raise HTTPException(404, "Filter not found")
    if f.employee_id != current.id and not f.is_shared:
        raise HTTPException(403, "Not allowed")
    if f.is_shared:
        await assert_perm(db, current, "can_manage_shared_filters")
    await db.delete(f)
    await db.commit()
    return {"ok": True}


# ── 144ig — client e-signature certificates (staff side) ─────────────────────
@router.get("/{order_id}/signatures")
async def list_order_signatures(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Signed-approval records for this order (estimate + work order), newest first."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    rows = (await db.execute(select(DocumentSignature).where(
        DocumentSignature.order_id == order_id).order_by(DocumentSignature.signed_at.desc()))).scalars().all()
    return {"items": [{
        "id": s.id, "doc_type": s.doc_type, "decision": s.decision, "signer_name": s.signer_name,
        "signed_at": s.signed_at.isoformat() if s.signed_at else None,
        "doc_total": s.doc_total, "currency_code": s.currency_code,
        "signer_ip": s.signer_ip, "doc_hash": s.doc_hash,
        "has_drawn": bool(s.signature_png),
    } for s in rows]}


@router.get("/{order_id}/certificate.pdf")
async def order_certificate(
    order_id: str,
    signature_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Download the signed-approval certificate PDF (latest signature, or a specific one)."""
    from fastapi import Response
    from backend.services import signcert
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    q = select(DocumentSignature).where(DocumentSignature.order_id == order_id)
    if signature_id:
        q = q.where(DocumentSignature.id == signature_id)
    sig = (await db.execute(q.order_by(DocumentSignature.signed_at.desc()))).scalars().first()
    if not sig:
        raise HTTPException(404, "No signed document for this order")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    pdf = await signcert.certificate_pdf(sig, order, org)   # PR A: off the event loop, built once
    fname = f"approval-{order.order_number or order_id[:8]}.pdf"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/{order_id}/comeback")
async def comeback_check(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_comeback_alerts")),
):
    """Comeback Shield (144bl), first slice: is this device back soon after a prior visit? Flags a
    likely comeback so the shop double-checks before promising. Window = 45 days before this order."""
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    if not order.device_id:
        return {"is_comeback": False, "count": 0}
    ref = order.created_at or now_utc()
    window_start = ref - timedelta(days=45)
    priors = (await db.execute(
        select(Order).where(
            Order.org_id == current.org_id, Order.device_id == order.device_id,
            Order.id != order.id, Order.created_at <= ref, Order.created_at >= window_start)
        .order_by(Order.created_at.desc()))).scalars().all()
    if not priors:
        return {"is_comeback": False, "count": 0}
    last = priors[0]
    days = (ref - last.created_at).days if last.created_at else None
    from backend.services import scoping
    # The earlier job is a link only for someone who may open it; its number is said either way.
    opens = await scoping.can_view_order(db, current, last)
    return {"is_comeback": True, "count": len(priors), "days_since": days,
            "prior_order_id": last.id if opens else None, "prior_order_number": last.order_number}


class ThreadMsgIn(BaseModel):
    body: str
    channel: Optional[str] = None   # auto (default) | email | sms
    client_id: Optional[str] = None  # the customer the sender saw: refused (409) if the job is for someone else now


@router.get("/{order_id}/thread")
async def order_thread(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """144cq — the customer conversation for a work order: staff client-visible messages merged with
    the customer's replies, chronologically. Reading it clears the unread badge."""
    from backend.models import OrderComment, EventFeedItem
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    comments = (await db.execute(select(OrderComment).where(
        OrderComment.order_id == order.id, OrderComment.visible_to_client == True))).scalars().all()  # noqa: E712
    names = {}
    ids = {c.author_id for c in comments if c.author_id}
    if ids:
        for e in (await db.execute(select(Employee).where(Employee.id.in_(ids)))).scalars().all():
            names[e.id] = e.name
    msgs = [{"id": c.id, "from": "staff", "who": names.get(c.author_id, "Staff"),
             "body": c.body, "at": c.created_at.isoformat()} for c in comments]
    # client_message = the customer's replies; staff_reply = older replies from the activity box
    evs = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.org_id == current.org_id, EventFeedItem.entity_type == "order",
        EventFeedItem.entity_id == order.id,
        EventFeedItem.item_type.in_(["client_message", "staff_reply"])))).scalars().all()
    msgs += [{"id": e.id, "from": "customer" if e.item_type == "client_message" else "staff",
              "who": e.author_name or ("Customer" if e.item_type == "client_message" else "Staff"),
              "body": e.body, "at": e.created_at.isoformat()} for e in evs]
    msgs.sort(key=lambda m: m["at"])
    # Same rights as the job's Activity: a role that can't see customer messages gets none, and
    # opening this doesn't mark them read.
    from backend.services import job_activity
    rights, seen = await job_activity.screen(db, current, order, [
        (m["id"], "client_message" if m["from"] == "customer" else "staff_reply", m["body"], True) for m in msgs])
    if rights.chats and order.client_msg_unread:
        order.client_msg_unread = 0
        await db.commit()
    return {"items": [m | {"body": seen[m["id"]]} for m in msgs if m["id"] in seen]}


@router.post("/{order_id}/thread", status_code=201)
async def order_thread_post(
    order_id: str,
    data: ThreadMsgIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Staff messages the customer from the job (the conversation box). A retry with the same
    Idempotency-Key gets the first answer and sends nothing again."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "orders.thread", {"order_id": order_id, "body": data},
                          lambda: post_customer_message(db, current, order_id, data.body, data.channel, data.client_id))


@router.get("/{order_id}/activity")
async def order_activity(
    order_id: str,
    limit: int = Query(30, ge=1, le=100),
    cursor: Optional[str] = Query(None, max_length=400),
    only: Optional[str] = Query(None, max_length=20),   # messages | notes | status | payments | files
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Everything that happened on a job as one list, newest first, for whoever may open the job.
    Each entry is checked against the caller's rights (services/job_activity). Reading changes
    nothing: the unread customer-message count is cleared by POST .../activity/read."""
    from backend.services import job_activity, scoping
    order = await scoping.require_order(db, current, order_id)
    return await job_activity.read(db, current, order, limit=limit, cursor=cursor, group=only)


class ActivityReadIn(BaseModel):
    up_to: Optional[datetime] = None    # the newest customer message that was on screen


@router.post("/{order_id}/activity/read")
async def order_activity_read(
    order_id: str,
    data: Optional[ActivityReadIn] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_chats")),
):
    """The caller has looked at the customer's messages on this job: clear its unread count. With
    ``up_to``, a message that came in after it stays unread."""
    from backend.services import scoping
    order = await scoping.require_order(db, current, order_id)
    unread, left = int(order.client_msg_unread or 0), 0
    if unread and data and data.up_to:
        from backend.models import EventFeedItem
        seen = data.up_to
        if seen.tzinfo is not None:
            seen = seen.astimezone(timezone.utc).replace(tzinfo=None)
        left = min(unread, (await db.execute(select(func.count(EventFeedItem.id)).where(
            EventFeedItem.org_id == current.org_id, EventFeedItem.entity_type == "order",
            EventFeedItem.entity_id == order.id, EventFeedItem.item_type == "client_message",
            EventFeedItem.created_at > seen))).scalar() or 0)
    cleared = unread - left
    if cleared:
        # Only the count: `updated_at` is the job's save version and must not move here.
        await db.execute(update(Order).where(Order.id == order.id, Order.org_id == current.org_id)
                         .values(client_msg_unread=left, updated_at=Order.updated_at))
        await db.commit()
    return {"ok": True, "cleared": cleared}


async def post_customer_message(db, current, order_id: str, body: str, channel: Optional[str] = None,
                                client_id: Optional[str] = None) -> dict:
    """The one "message the customer" path (flow check G3), used by the job's conversation box
    (/thread) and the activity reply box (/customer-reply). Saves the message where the
    customer's page and the job thread both read it (a client-visible comment), sends it by
    text or email as the customer prefers, and says honestly whether it went out.
    ``client_id`` is who the sender wrote to: nothing is saved or sent if the job's customer is
    someone else by now."""
    from backend.services.customer_messages import send_to_customer
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id)
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _guard_order_access(db, current, order)
    # The one customer this message is for, read once: checked here and written to below. A change
    # of customer that lands after this read can't redirect it.
    to_id = order.client_id
    if client_id and client_id != to_id:
        raise HTTPException(409, "This job is for a different customer now, so your message wasn't sent." if to_id
                            else "This job has no customer now, so your message wasn't sent.")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if org is not None and getattr(org, "oe_allow_staff_reply", True) is False:
        raise HTTPException(403, "Replying to customers is turned off for this shop")
    if channel and channel not in ("auto", "email", "sms"):
        raise HTTPException(422, "channel must be auto, email or sms")
    body = (body or "").strip()[:2000]
    if not body:
        raise HTTPException(400, "Message is empty")
    c = OrderComment(order_id=order.id, author_id=current.id, body=body, visible_to_client=True)
    db.add(c)
    await db.flush()
    client = (await db.execute(select(Client).where(
        Client.id == to_id, Client.org_id == current.org_id))).scalar_one_or_none() if to_id else None
    shop = org.name if org else "the shop"
    text = f"{body}\n\n{shop} · {order.order_number}"
    delivery = await send_to_customer(db, org_id=current.org_id, client=client, body=text,
                                      subject=f"Message about {order.order_number}", channel=channel,
                                      order_id=order.id, trigger_event="comment_added")
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Message to customer: {delivery['message']}")
    # Internal workflows on "comment added" (assignee / manager), as for any customer-visible
    # comment. Saved in THIS transaction (wave 4, after WO-08): they ran after the commit, so a
    # crash in between kept the message and lost the alerts. They run in a savepoint: a rule error
    # undoes only the alerts and is logged, never the message, which may already be on its way to
    # the customer (send_to_customer above can't be taken back, so failing the request would only
    # invite a second send). Staff web pushes go out after the commit.
    from backend.services import notification_rules as _nr
    pushes: list = []
    try:
        async with db.begin_nested():
            await _nr.notify_staff_order(db, org_id=current.org_id, order_id=order.id,
                                         event="comment_added", actor_id=current.id, commit=False,
                                         push_later=pushes)
    except Exception:  # noqa: BLE001 — staff alerts never undo the message to the customer
        pushes.clear()
        logging.getLogger("tekly").exception("comment_added staff rules failed for order %s", order.id)
    await db.commit()
    if pushes:
        from backend.services.push import dispatch_deferred
        await dispatch_deferred(db, pushes)
    out = {"id": c.id, "from": "staff", "who": current.name, "body": c.body,
           "at": c.created_at.isoformat(), "delivery": delivery}
    if delivery["status"] == "sent":
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, body, order_id=order.id)
    return out


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
