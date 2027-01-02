import math
from fastapi import APIRouter, Depends, HTTPException, Query, Body, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Optional
from datetime import date, datetime, timedelta
from backend.db.database import get_db
from backend.models import Invoice, Payment, CashShift, CashDrawerMovement, Expense, Order, Employee, Location
from backend.services.auth import assert_perm, get_current_employee, require_perm, record_scope
from backend.services import scoping
from backend.core import paging as _paging
from backend.services.currency import group_amount
from backend.services.money import MAX_MONEY, check_money, d2, dec, msum, q2, q4  # noqa: F401 — money quantizers used module-wide
from backend.core.spreadsheet import safe_row
from backend.services.invoicing import DISPLAY_MODES, balance_due as _balance_due
from backend.services.dates import day_end_utc, day_start_utc, now_utc, report_edge, shop_today, shop_tzname, today_in, utc_to_wall, wall_now_for
from backend.services.money import Pct, Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/finance", tags=["finance"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}

class InvoiceLineIn(BaseModel):
    kind: str = "custom"                            # service|product|labor|custom
    source_id: Optional[str] = None                 # catalog ref (null for hand-typed)
    description: str = ""
    qty: Qty = 1.0
    unit_price: float = 0.0

    # B3: a 0 or negative quantity or price made negative invoices.
    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        if v is None or v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("unit_price")
    @classmethod
    def _price_non_negative(cls, v):
        if v is None or v < 0:
            raise ValueError("Prices can't be negative")
        return v

class InvoiceIn(BaseModel):
    order_id: Optional[str] = None
    order_ids: list[str] = []                       # 144ed: bill several orders at create
    client_id: Optional[str] = None
    payer_client_id: Optional[str] = None          # 144dr: bill a different party
    display_mode: Optional[str] = None              # 144dr: detailed|simplified|one_line (None → org default)
    bundle_display: Optional[str] = None           # grouped|ungrouped
    subtotal: float = 0.0
    # Invoices store discount and tax as amounts. A manual invoice sets them as percentages:
    # discount_pct / tax_pct (tax on the discounted subtotal). Older clients send the
    # percentages in discount / tax, which are read the same way when the _pct fields are absent.
    discount_pct: Optional[Pct] = None
    tax_pct: Optional[Pct] = None
    discount: float = 0.0
    tax: float = 0.0
    comment: str = ""                               # 144ed
    issued_at: Optional[str] = None                 # 144ed: ISO date
    due_at: Optional[str] = None                    # 144ed: ISO date
    lines: list[InvoiceLineIn] = []                 # 144ed: free-form catalog/manual lines

    # B3: a 150% discount saved an invoice at −50. Percentages are 0–100; money is never negative.
    @field_validator("discount", "tax")
    @classmethod
    def _percent_range(cls, v):
        if v is None or v < 0 or v > 100:
            raise ValueError("Discount and tax are percentages between 0 and 100")
        return v

    @field_validator("subtotal")
    @classmethod
    def _subtotal_non_negative(cls, v):
        if v is None or v < 0:
            raise ValueError("The subtotal can't be negative")
        return v

# BE-2: Record payment takes only the methods its screen offers (cash, card, bank transfer, client
# balance; cashless is the cashbox option of the same name). gift_card, refund and anything else
# are refused: those values change how the money is counted and refunded.
_RECORD_METHODS = ("cash", "card", "cashless", "transfer", "balance")


class PaymentIn(BaseModel):
    method: str  # cash|card|cashless|transfer|balance
    amount: float
    reference: Optional[str] = None
    shift_id: Optional[str] = None
    account_id: Optional[str] = None   # 144av: cashbox the money lands in (non-balance methods)
    paid_at: Optional[str] = None      # opb: ISO date the money was received (earlier needs can_retroactive_cash)
    # opb (B3): what to do with money above the balance — keep it as client credit, or hand it back.
    # Without a choice an amount above the balance is refused, as before.
    overpay: Optional[str] = None      # keep_balance | refund

    @field_validator("amount")
    @classmethod
    def _amount(cls, v):   # audit FIN-11: finite and below the cap (> 0 is a clear 400 below)
        return check_money(v, allow_negative=True)

    @field_validator("method")
    @classmethod
    def _method(cls, v):
        v = (v or "").strip().lower()
        if v not in _RECORD_METHODS:
            raise ValueError(f"Payment method must be one of: {', '.join(_RECORD_METHODS)}")
        return v


# Audit FIN-11: a negative opening float or counted cash, or a negative expense (which raised the
# P&L's profit), was accepted. Money typed into these forms is finite, not negative, 2 dp.
def _non_negative(v):
    return None if v is None else q2(check_money(v))


class ShiftOpen(BaseModel):
    location_id: str
    opening_float: float = 0.0
    denoms: Optional[dict] = None          # 144bc: optional {"100": 2, "20": 5, ...} count

    _float = field_validator("opening_float")(classmethod(lambda cls, v: _non_negative(v)))


class DrawerMoveIn(BaseModel):
    direction: str                          # in | out
    amount: float
    note: str

    @field_validator("amount")
    @classmethod
    def _amount(cls, v):
        return check_money(v, allow_negative=True)   # sign checked with a clear 422 below


class ShiftCloseIn(BaseModel):
    closing_float: Optional[float] = None   # or derive from denoms
    denoms: Optional[dict] = None

    _float = field_validator("closing_float")(classmethod(lambda cls, v: _non_negative(v)))

class InlineFileIn(BaseModel):
    """P2-09: a file sent with the request itself (data URL or base64). Never an existing blob id."""
    model_config = ConfigDict(extra="forbid")
    data: str
    name: Optional[str] = Field(None, max_length=300)
    mime: Optional[str] = Field(None, max_length=100)


class ExpenseIn(BaseModel):
    description: str
    amount: float
    category: Optional[str] = None
    location_id: Optional[str] = None
    expense_date: Optional[str] = None
    status: Optional[str] = None
    receipt: Optional[InlineFileIn] = None     # P2-10: Teckli Go's Receipt button, photo and expense in one step

    @field_validator("amount")
    @classmethod
    def _amount(cls, v):
        v = _non_negative(v)
        if not v:
            raise ValueError("An expense must be more than zero")
        return v


class ExpenseEdit(BaseModel):
    """Only what is sent changes, under the same names as when it was recorded."""
    model_config = ConfigDict(extra="forbid")
    description: Optional[str] = Field(None, max_length=500)
    amount: Optional[float] = None
    category: Optional[str] = Field(None, max_length=100)
    location_id: Optional[str] = None
    expense_date: Optional[date] = None
    status: Optional[str] = None

    _amount = field_validator("amount")(classmethod(lambda cls, v: ExpenseIn._amount(v)))


def _bundle_display(value) -> str:
    if value not in (None, "", "grouped", "ungrouped"):
        raise HTTPException(422, "bundle_display must be grouped or ungrouped")
    return value or "grouped"


def _ser_invoice(inv: Invoice) -> dict:
    return {
        "id": inv.id, "invoice_number": inv.invoice_number,
        "status": inv.status, "subtotal": inv.subtotal,
        "discount": inv.discount, "tax": inv.tax, "total": inv.total,
        "amount_paid": inv.amount_paid,
        "credited": getattr(inv, "credited", 0) or 0.0,          # opb: issued credit notes
        "balance_due": _balance_due(inv),
        "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
        "due_at": inv.due_at.isoformat() if getattr(inv, "due_at", None) else None,
        "comment": getattr(inv, "comment", "") or "",
        "order_id": inv.order_id, "client_id": inv.client_id,
        "payer_client_id": getattr(inv, "payer_client_id", None),
        "display_mode": getattr(inv, "display_mode", "detailed"),
        "bundle_display": getattr(inv, "bundle_display", "grouped"),
        "auto_drafted": getattr(inv, "auto_drafted", False),
        # 144if — e-invoicing status (XML fetched via the einvoice.xml endpoint, not inlined)
        "einvoice_status": getattr(inv, "einvoice_status", "none") or "none",
        "einvoice_number": getattr(inv, "einvoice_number", None),
        "einvoice_format": getattr(inv, "einvoice_format", None),
        "einvoice_issued_at": inv.einvoice_issued_at.isoformat() if getattr(inv, "einvoice_issued_at", None) else None,
        "payments": [{"id": p.id, "method": p.method, "kind": p.kind or "payment", "amount": p.amount,
                      "reference": p.reference,
                      "paid_at": p.paid_at.isoformat()} for p in inv.payments],
    }

async def _invoice_detail(db, inv) -> dict:
    """Build 144dt/144du — invoice header + resolved display lines + the work
    orders it bills."""
    from backend.models import Client
    from backend.services.invoicing import display_lines, has_folded_kits, invoice_orders
    from backend.services.revenue import days_late
    out = _ser_invoice(inv)
    out["days_late"] = (await days_late(db, inv.org_id, [inv.id])).get(inv.id, 0)
    out["lines"] = await display_lines(db, inv)
    out["has_folded_kits"] = await has_folded_kits(db, inv)     # the kit choice is offered only when it matters
    out["orders"] = [{"id": o.id, "order_number": o.order_number,
                      "complaint": getattr(o, "complaint", None),
                      "total": float(o.total or 0)} for o in await invoice_orders(db, inv)]
    # B2: the pay dialog preselects the till at the job's location.
    out["location_id"] = (await db.execute(select(Order.location_id).where(
        Order.id == inv.order_id))).scalar_one_or_none() if inv.order_id else None
    # 144dw — resolve payer + customer names so the UI can show "Bill to"
    for key, cid in (("payer", getattr(inv, "payer_client_id", None)), ("customer", inv.client_id)):
        if cid:
            c = (await db.execute(select(Client).where(Client.id == cid))).scalar_one_or_none()
            out[key] = {"id": c.id, "name": c.name, "email": c.email} if c else None
        else:
            out[key] = None
    # opb — credit notes raised against this invoice (drafts too, so the desk sees work in progress)
    from backend.models import CreditNote
    cns = (await db.execute(select(CreditNote).where(CreditNote.invoice_id == inv.id)
                            .order_by(CreditNote.created_at))).scalars().all()
    out["credit_notes"] = [{"id": c.id, "number": c.number, "status": c.status, "total": c.total,
                            "issued_at": c.issued_at.isoformat() if c.issued_at else None} for c in cns]
    return out

@router.get("/invoices")
async def list_invoices(
    status: Optional[str] = None,     # a stored status, or "unpaid" / "overdue" (Home's counts)
    location_id: Optional[str] = None,
    search: Optional[str] = None,     # invoice number, order number or customer name
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(50),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_invoices")),
):
    from backend.models import Order
    from backend.services import revenue as money_rules
    limit = _paging.clamp(limit)
    q = (select(Invoice).where(Invoice.org_id == current.org_id)
         .options(selectinload(Invoice.payments))
         .order_by(Invoice.created_at.desc()))
    cq = select(func.count()).select_from(Invoice).where(Invoice.org_id == current.org_id)
    # PR E (isolation M1): only invoices for jobs the caller may see (any one of them), and
    # job-less invoices by contact scope. The search below is ANDed with it.
    scope = await scoping.scope_for(db, current)
    scope_cond = scoping.invoice_conds(scope, current.org_id)
    q, cq = q.where(*scope_cond), cq.where(*scope_cond)
    if status in ("unpaid", "overdue"):
        owing = money_rules.unpaid_invoice_conds(
            current.org_id, await money_rules.dropped_keys(db, current.org_id),
            overdue_at=await wall_now_for(db, current.org_id) if status == "overdue" else None)
        if not location_id:         # a role's own branches, as Home's counts (revenue.invoice_at)
            owing += money_rules.invoice_at(scope.places())
        q, cq = q.where(*owing), cq.where(*owing)
    elif status:
        q = q.where(Invoice.status == status)
        cq = cq.where(Invoice.status == status)
    if location_id:
        await scoping.assert_location(db, current, location_id)
        # build 139: scope invoices by the location of the jobs they bill
        here = money_rules.invoice_at(location_id)
        q, cq = q.where(*here), cq.where(*here)
    if (search or "").strip():
        from sqlalchemy import or_

        from backend.models import Client as _C
        s = search.strip()
        cond = or_(Invoice.invoice_number.icontains(s),
                   Invoice.order_id.in_(select(Order.id).where(Order.org_id == current.org_id,
                                                               Order.order_number.icontains(s))),
                   Invoice.client_id.in_(select(_C.id).where(_C.org_id == current.org_id,
                                                             _C.name.icontains(s))))
        q, cq = q.where(cond), cq.where(cond)
    result = await db.execute(q.offset(skip).limit(limit))
    invs = result.scalars().all()
    total = (await db.execute(cq)).scalar()
    # Build 144dz — resolve each invoice's primary order number (batched, no N+1) so
    # the list shows WO-00001 instead of a raw UUID.
    oids = [i.order_id for i in invs if i.order_id]
    numbers = {}
    if oids:
        rows = (await db.execute(select(Order.id, Order.order_number).where(Order.id.in_(oids)))).all()
        numbers = {oid: num for oid, num in rows}
    # Customer name and date for each row (this shop's clients only), so the list tells
    # invoices apart without opening them.
    from backend.models import Client
    cids = {i.client_id for i in invs if i.client_id}
    names = dict((await db.execute(select(Client.id, Client.name).where(
        Client.org_id == current.org_id, Client.id.in_(cids)))).all()) if cids else {}
    late = await money_rules.days_late(db, current.org_id, [i.id for i in invs])
    items = []
    for i in invs:
        d = _ser_invoice(i)
        d["days_late"] = late.get(i.id, 0)
        d["order_number"] = numbers.get(i.order_id)
        d["client_name"] = names.get(i.client_id)
        d["created_at"] = i.created_at.isoformat() if getattr(i, "created_at", None) else None
        items.append(d)
    return {"total": total, "items": items, "skip": skip, "limit": limit}

@router.get("/invoices/{invoice_id}")
async def get_invoice(
    invoice_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_invoices")),
):
    """Build 144dt — single invoice with its lines resolved through the
    Order-display mode (detailed / simplified / one_line). Lines are computed
    on the fly so switching the mode never rewrites stored data."""
    inv = await scoping.require_invoice(db, current, invoice_id, options=[selectinload(Invoice.payments)])
    return await _invoice_detail(db, inv)

# ── 144if — e-invoicing (in-house UBL 2.1) ──────────────────────────────────
_EINV_STATUSES = {"cleared", "rejected", "cancelled", "issued"}


def _ser_einvoice(inv: Invoice) -> dict:
    """Minimal e-invoice status payload — avoids touching the lazy payments relationship
    after a commit (which would trigger sync IO in the async session)."""
    return {
        "id": inv.id, "invoice_number": inv.invoice_number,
        "einvoice_status": inv.einvoice_status or "none",
        "einvoice_number": inv.einvoice_number,
        "einvoice_format": inv.einvoice_format,
        "einvoice_issued_at": inv.einvoice_issued_at.isoformat() if inv.einvoice_issued_at else None,
    }


async def _load_invoice(db, invoice_id, current, *, write: bool = False) -> Invoice:
    return await scoping.require_invoice(db, current, invoice_id, write=write)


async def _next_einvoice_number(db, org_id: str) -> str:
    """Sequential fiscal number per org: EINV-00001, 00002, …"""
    n = (await db.execute(select(func.count()).select_from(Invoice).where(
        Invoice.org_id == org_id, Invoice.einvoice_status != "none"))).scalar() or 0
    return f"EINV-{n + 1:05d}"


@router.post("/invoices/{invoice_id}/einvoice")
async def issue_einvoice(
    invoice_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_invoices")),
):
    """Generate the UBL 2.1 e-invoice, assign a fiscal number, store the XML, mark issued.
    Idempotent-ish: re-issuing regenerates the XML but keeps the existing fiscal number."""
    from backend.services.einvoice import build_ubl
    inv = await _load_invoice(db, invoice_id, current, write=True)
    if not inv.einvoice_number:
        inv.einvoice_number = await _next_einvoice_number(db, current.org_id)
    inv.einvoice_issued_at = now_utc()
    inv.einvoice_format = "ubl2.1"
    inv.einvoice_xml = await build_ubl(db, current.org_id, inv)
    inv.einvoice_status = "issued"
    await db.commit()
    return _ser_einvoice(inv)


class EInvoiceStatusIn(BaseModel):
    status: str                      # cleared | rejected | cancelled | issued
    reference: Optional[str] = None  # external clearance ref, when the authority returns one


@router.patch("/invoices/{invoice_id}/einvoice")
async def set_einvoice_status(
    invoice_id: str,
    data: EInvoiceStatusIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_invoices")),
):
    """Record the clearance outcome manually (no live authority connection in-house)."""
    if data.status not in _EINV_STATUSES:
        raise HTTPException(422, "Invalid e-invoice status")
    inv = await _load_invoice(db, invoice_id, current, write=True)
    if inv.einvoice_status == "none":
        raise HTTPException(409, "Issue the e-invoice before setting a clearance status")
    inv.einvoice_status = data.status
    if data.reference:
        inv.einvoice_number = data.reference
    await db.commit()
    return _ser_einvoice(inv)


@router.get("/invoices/{invoice_id}/einvoice.xml")
async def download_einvoice(
    invoice_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_invoices")),
):
    from fastapi import Response
    inv = await _load_invoice(db, invoice_id, current)
    if not inv.einvoice_xml:
        raise HTTPException(404, "No e-invoice issued yet")
    fname = f"einvoice-{inv.einvoice_number or inv.invoice_number or invoice_id[:8]}.xml"
    return Response(content=inv.einvoice_xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


async def _assert_invoice_editable(db, current, inv) -> None:
    """A draft is anyone's to edit (with Edit invoices); once issued it needs "Edit issued invoices"."""
    if (inv.status or "draft") != "draft":
        await assert_perm(db, current, "can_edit_issued_invoices")


@router.delete("/invoices/{invoice_id}")
async def delete_invoice(
    invoice_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_invoices")),
):
    """Cancel an invoice nothing has been paid on. The row stays (numbering has no gaps, the
    audit trail keeps it) but it no longer counts as owed anywhere."""
    inv = await scoping.require_invoice(db, current, invoice_id, write=True)
    if inv.status in ("cancelled", "canceled"):
        return {"ok": True, "status": inv.status}
    if float(getattr(inv, "credited", 0) or 0) > 0:
        raise HTTPException(409, "This invoice has issued credit notes. Cancel them first, then delete it.")
    await _assert_invoice_editable(db, current, inv)
    if float(inv.amount_paid or 0) > 0:
        # Money taken for its jobs (a deposit, a till payment) goes back to being held on the job
        # and lands on the job's next invoice. Money with no job can't, so it must be refunded.
        from backend.services.invoice_money import release_payments
        await release_payments(db, inv, float(inv.amount_paid))
        if float(inv.amount_paid or 0) > 0:
            raise HTTPException(409, "This invoice has payments on it. Refund them first, then delete it.")
    inv.status = "cancelled"
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="invoice.delete",
                       entity_type="invoice", entity_id=inv.id, diff={"invoice_number": inv.invoice_number})
    await db.commit()
    return {"ok": True, "status": inv.status}


@router.patch("/invoices/{invoice_id}")
async def update_invoice(
    invoice_id: str, data: dict,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_invoices")),
):
    """Build 144dt/144dw — change an invoice's Order-display mode and/or its payer
    (bill-to). Lines re-resolve on the next GET; stored line data is never rewritten."""
    from backend.models import Client
    inv = await scoping.require_invoice(db, current, invoice_id, write=True,
                                        options=[selectinload(Invoice.payments)])
    await _assert_invoice_editable(db, current, inv)
    mode = data.get("display_mode")
    if mode is not None:
        if mode not in DISPLAY_MODES:
            raise HTTPException(422, "display_mode must be detailed, simplified or one_line")
        inv.display_mode = mode
    bd = data.get("bundle_display")
    if bd is not None and _bundle_display(bd) != (inv.bundle_display or "grouped"):
        await assert_perm(db, current, "can_change_kit_print")      # the same right as on the job
        from backend.services.audit import record as _audit
        await _audit(db, org_id=current.org_id, actor_id=current.id, action="invoice.kit_display",
                     entity_type="invoice", entity_id=inv.id,
                     diff={"bundle_display": [inv.bundle_display or "grouped", _bundle_display(bd)]})
        inv.bundle_display = _bundle_display(bd)
    # 144dw — set/clear the payer (must be a client in this org). "" or null clears it.
    if "payer_client_id" in data:
        pid = data.get("payer_client_id") or None
        if pid:
            ok = (await db.execute(select(Client.id).where(
                Client.id == pid, Client.org_id == current.org_id))).scalar_one_or_none()
            if not ok:
                raise HTTPException(404, "Payer contact not found")
        inv.payer_client_id = pid
    await db.commit()
    await db.refresh(inv)
    return await _invoice_detail(db, inv)

@router.post("/invoices", status_code=201)
async def create_invoice(
    data: InvoiceIn,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_invoices")),
):
    from backend.models import OrderLine

    # 144ed — the order list: explicit order_ids, with the legacy single order_id
    # folded in first and de-duped while preserving order.
    order_ids: list[str] = []
    for oid in ([data.order_id] if data.order_id else []) + list(data.order_ids or []):
        if oid and oid not in order_ids:
            order_ids.append(oid)
    # this shop's jobs only (unknown ids are dropped, as before), and each within the caller's
    # access: a job id in the body billed another branch's job (PR E, isolation M2)
    by_id = await scoping.require_orders(db, current, order_ids)
    order_ids = [o for o in order_ids if o in by_id]

    # None when the caller sent no percentage: new_invoice then keeps the tax the jobs already
    # carry instead of treating "no percentage" as "0% tax" (which billed a taxed job with tax 0).
    discount_pct = data.discount_pct if data.discount_pct is not None else (data.discount or None)
    tax_pct = data.tax_pct if data.tax_pct is not None else (data.tax or None)
    if not (0 <= (discount_pct or 0) <= 100) or (tax_pct or 0) < 0:
        raise HTTPException(422, "Discount must be 0–100% and tax can't be negative")

    def _pdate(s):
        if not s:
            return None
        try:
            return datetime.fromisoformat(s.replace("Z", "").split("T")[0])
        except Exception:
            return None

    if _bundle_display(data.bundle_display) == "ungrouped":
        await assert_perm(db, current, "can_change_kit_print")
    mode = data.display_mode
    if mode is None:
        from backend.models import Organisation
        mode = (await db.execute(select(Organisation.default_invoice_display).where(
            Organisation.id == current.org_id))).scalar_one_or_none() or "detailed"
    from backend.models import Client
    for cid in {data.client_id, data.payer_client_id} - {None, ""}:
        if not (await db.execute(select(Client.id).where(
                Client.id == cid, Client.org_id == current.org_id))).scalar_one_or_none():
            raise HTTPException(404, "Contact not found")
    from backend.services.order_money import refuse_archived
    for o in by_id.values():
        refuse_archived(o)
    # A job is billed once. A second click on "Create invoice" gets the job's invoice back (200)
    # while that invoice still follows the job; once it has been sent or paid it froze the lines it
    # bills, and a new invoice bills only the lines added since.
    from backend.services.invoice_money import billed_on, lock_order
    rest: list = []
    for oid in order_ids:
        await lock_order(db, oid)
    if len(order_ids) == 1 and not data.lines and not data.subtotal:
        whole, billed = await billed_on(db, order_ids[0])
        if whole or billed:
            rest = [] if whole else [l for l in (await db.execute(select(OrderLine).where(
                OrderLine.order_id == order_ids[0]).order_by(OrderLine.id))).scalars().all() if l.id not in billed]
            if not rest:
                inv = whole or max(set(billed.values()), key=lambda i: (i.created_at, i.invoice_number))
                response.status_code = 200
                return {"id": inv.id, "invoice_number": inv.invoice_number, "total": inv.total, "existing": True}
    else:
        for oid in order_ids:
            whole, billed = await billed_on(db, oid)
            if whole or billed:
                inv = whole or next(iter(billed.values()))
                raise HTTPException(409, f"{by_id[oid].order_number} is already billed on invoice "
                                         f"{inv.invoice_number}. Open that invoice instead.")
    # One way to make an invoice (services/invoice_money): links every job, subtotal from what it
    # bills (an explicit subtotal still wins), discount/tax stored as amounts, deposits applied.
    # Audit FIN-06: a typed date is held to the "prevent backdating" rule like every other invoice.
    from backend.routers.cash import _check_backdating
    await _check_backdating(db, current.org_id, _pdate(data.issued_at))
    from backend.services.invoice_money import new_invoice
    inv = await new_invoice(
        db, org_id=current.org_id, orders=[by_id[o] for o in order_ids], lines=rest,
        client_id=data.client_id, free_lines=[l.model_dump() for l in (data.lines or [])],
        subtotal=data.subtotal or None, discount_pct=discount_pct, tax_pct=tax_pct,
        display_mode=mode if mode in DISPLAY_MODES else "detailed",
        bundle_display=_bundle_display(data.bundle_display),
        issued_at=_pdate(data.issued_at), due_at=_pdate(data.due_at),
        payer_client_id=data.payer_client_id, comment=(data.comment or "")[:1000])
    await db.commit()
    await db.refresh(inv)
    return {"id": inv.id, "invoice_number": inv.invoice_number, "total": inv.total}


@router.post("/invoices/{invoice_id}/orders")
async def attach_order(
    invoice_id: str, data: dict,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_invoices")),
):
    """Build 144du — bill another work order on this invoice (Orderry parity)."""
    from backend.models import InvoiceOrder
    inv = await scoping.require_invoice(db, current, invoice_id, write=True)
    await _assert_invoice_editable(db, current, inv)
    order_id = data.get("order_id")
    order = await scoping.require_order(db, current, order_id, label="Order")
    from backend.services.order_money import refuse_archived
    refuse_archived(order)
    from backend.services import invoice_money
    if invoice_money.is_locked(inv):
        raise HTTPException(409, "This invoice has been sent or paid. Bill this job on a new invoice.")
    exists = (await db.execute(select(InvoiceOrder).where(
        InvoiceOrder.invoice_id == invoice_id, InvoiceOrder.order_id == order_id))).scalar_one_or_none()
    if not exists and inv.order_id != order_id:
        await invoice_money.lock_order(db, order_id)
        whole, billed = await invoice_money.billed_on(db, order_id, exclude_invoice_id=invoice_id)
        if whole or billed:
            other = whole or next(iter(billed.values()))
            raise HTTPException(409, f"{order.order_number} is already billed on invoice {other.invoice_number}.")
        await invoice_money.attach_order(db, inv, order)   # adds its total, applies its deposits
        await db.commit()
    inv = (await db.execute(select(Invoice).where(Invoice.id == invoice_id)
           .options(selectinload(Invoice.payments)))).scalar_one()
    return await _invoice_detail(db, inv)


@router.delete("/invoices/{invoice_id}/orders/{order_id}")
async def detach_order(
    invoice_id: str, order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_edit_invoices")),
):
    """Build 144du — stop billing a work order on this invoice."""
    inv = await scoping.require_invoice(db, current, invoice_id, write=True)
    await _assert_invoice_editable(db, current, inv)
    from backend.services import invoice_money
    if invoice_money.is_locked(inv):
        raise HTTPException(409, "This invoice has been sent or paid, so its jobs can't change.")
    if await invoice_money.detach_order(db, inv, order_id):   # takes its total off
        await db.commit()
    return {"ok": True}

class SendInvoiceIn(BaseModel):
    to: Optional[str] = None       # override recipient; defaults to payer/client email or phone
    subject: Optional[str] = None
    message: Optional[str] = None
    channel: Optional[str] = None  # email (default) | sms

@router.post("/invoices/{invoice_id}/send")
async def send_invoice_email(
    invoice_id: str, data: SendInvoiceIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Build 144dw / I6 — "Send invoice": email the invoice PDF, or text the link, to the client
    (Orderry's envelope button). Both carry the link to the customer's page, where they can pay.
    Sends through the shop's connected email, SMTP or Twilio (services/customer_messages) and
    says honestly whether it went out. A record is written to the client's inbox thread."""
    from backend.models import Client, Order
    from backend.routers.printing import _org_lang, _org_name
    from backend.services.customer_messages import send_to_customer, track_link
    from backend.services.invoicing import build_invoice_pdf

    inv = await scoping.require_invoice(db, current, invoice_id)   # reading the invoice is enough to send it
    channel = (data.channel or "email").lower()
    if channel not in ("email", "sms"):
        raise HTTPException(422, "channel must be email or sms")

    bill_to_id = getattr(inv, "payer_client_id", None) or inv.client_id
    client = None
    order = None
    if inv.order_id:
        order = (await db.execute(select(Order).where(
            Order.id == inv.order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    bill_to_id = bill_to_id or (order.client_id if order else None)
    if bill_to_id:
        client = (await db.execute(select(Client).where(
            Client.id == bill_to_id, Client.org_id == current.org_id))).scalar_one_or_none()
    link = None
    if order:
        from backend.services import track_links
        # PR F: a link staff turned off isn't brought back; the invoice goes without it.
        if await track_links.ensure_link(db, order):
            link = track_link(order)
    org_name = await _org_name(db, current.org_id)
    subject = data.subject or f"Invoice {inv.invoice_number}"
    from backend.services.currency import org_money
    amount = (await org_money(db, current.org_id))(inv.total)
    attachment = None
    fname = f"invoice-{inv.invoice_number or invoice_id[:8]}.pdf"
    if channel == "email":
        pdf = await build_invoice_pdf(db, inv, org_name=org_name, lang=await _org_lang(db, current.org_id))
        attachment = (fname, pdf, "application/pdf")
        body = data.message or (f"Please find attached invoice {inv.invoice_number} for {amount}. "
                                + (f"You can view and pay it here: {link} " if link else "") + "Thank you.")
    else:
        body = data.message or (f"{org_name}: invoice {inv.invoice_number} for {amount}."
                                + (f" View and pay: {link}" if link else ""))
    delivery = await send_to_customer(db, org_id=current.org_id, client=client, body=body, subject=subject,
                                      channel=channel, to=data.to, order_id=inv.order_id,
                                      trigger_event="invoice_sent", attachment=attachment, saved=False)
    recipient = (data.to or "").strip() or (
        (client.email if channel == "email" else client.phone) if client else None)
    if delivery["status"] == "no_contact" and not recipient:
        raise HTTPException(422, "No email address or mobile number for this customer. Add one or type it in.")

    # log to the client's inbox thread so there's a record of it
    if client:
        from backend.models import InboxMessage, InboxThread
        thread = (await db.execute(select(InboxThread).where(
            InboxThread.org_id == current.org_id, InboxThread.client_id == client.id,
            InboxThread.channel == channel).order_by(InboxThread.last_message_at.desc()))).scalars().first()
        if not thread:
            thread = InboxThread(org_id=current.org_id, channel=channel, client_id=client.id,
                                 handle=recipient, status="open", unread=False,
                                 last_message_at=now_utc())
            db.add(thread)
            await db.flush()
        db.add(InboxMessage(org_id=current.org_id, thread_id=thread.id, direction="outbound",
                            body=f"{subject}\n\n{body}" + (f" (attached {fname})" if attachment else ""),
                            author_id=current.id, delivered=delivery["status"] == "sent"))
        thread.last_message_at = now_utc()
    if order:
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "order", order.id,
                               f"Invoice {inv.invoice_number} sent: {delivery['message']}")
    if delivery["status"] in ("sent", "not_set_up"):
        from backend.services.invoice_money import mark_sent
        await mark_sent(db, inv)    # draft → issued; it stops following the job
    await db.commit()

    raw = {"sent": "sent", "not_set_up": "simulated"}.get(delivery["status"], delivery["status"])
    # ok = handled (sent, or simulated because nothing is set up); `delivery` says which.
    return {"ok": delivery["status"] in ("sent", "not_set_up"), "status": raw,
            "error": None if delivery["status"] == "sent" else delivery["message"],
            "recipient": recipient, "delivery": delivery}

@router.post("/invoices/{invoice_id}/pay")
async def record_payment(
    invoice_id: str, data: PaymentIn, request: Request,
    db: AsyncSession = Depends(get_db),
    # F10 (PR C1): money in needs "Take payments", like the job's /pay (gc144g1 copied it from finance)
    current: Employee = Depends(require_perm("can_take_payments")),
):
    """Record money received against an invoice. Partial payments are fine. An amount above the
    balance needs ``overpay``: ``keep_balance`` books the excess as client credit (a client
    advance on the contact ledger), ``refund`` records it as handed straight back (needs Create
    returns). Either way the invoice itself is never paid beyond its total. A retry with the
    same Idempotency-Key gets the first answer back instead of posting twice."""
    # PR C1 (F10): "Take payments" (the route's gate) AND finance, as before: a stricter gate, never
    # a looser one; both rights are checked before anything about the invoice or the body.
    await assert_perm(db, current, "can_view_finance")
    await scoping.require_invoice(db, current, invoice_id)   # PR E: any one billed job in scope
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "finance.invoice_pay")
    if claim.replay is not None:
        return claim.replay
    try:
        result = await _record_payment(invoice_id, data, db, current)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def _record_payment(invoice_id: str, data: "PaymentIn", db: AsyncSession, current: Employee):
    from decimal import Decimal

    from backend.models import Account, InvoiceOrder
    from backend.services.money import d2
    # Audit FIN-07: lock every job the invoice bills BEFORE the invoice (Order -> Invoice, the order
    # every money-in path takes). Take payment on the job locks the job and reads its balance from
    # payments; locking only the invoice here let both see the same 100 owing and both collect it.
    head = (await db.execute(select(Invoice.order_id).where(
        Invoice.id == invoice_id, Invoice.org_id == current.org_id))).first()
    if head is None:
        raise HTTPException(404, "Invoice not found")
    job_ids = set((await db.execute(select(InvoiceOrder.order_id).where(
        InvoiceOrder.invoice_id == invoice_id))).scalars().all()) | ({head[0]} if head[0] else set())
    from backend.services.invoice_money import lock_order
    for oid in sorted(job_ids):
        await lock_order(db, oid)
    # Then the invoice row, read fresh under the job locks, so concurrent payments serialize.
    result = await db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current.org_id)
        .options(selectinload(Invoice.payments)).with_for_update(of=Invoice)
        .execution_options(populate_existing=True)
    )
    inv = result.scalar_one_or_none()
    if not inv:
        raise HTTPException(404, "Invoice not found")
    if inv.status in ("cancelled", "canceled"):
        raise HTTPException(409, "This invoice was deleted and can't take payments")
    # Archiving cancels a job's own invoice unless money sits on it; one left that bills only
    # deleted jobs takes no more. (A shared invoice with a live job still does.)
    from backend.services.invoicing import invoice_orders
    from backend.services.order_money import refuse_archived
    jobs = await invoice_orders(db, inv)
    if jobs and all(getattr(j, "archived", False) for j in jobs):
        refuse_archived(jobs[0])
    from backend.services.credit_notes import reader_busy
    if await reader_busy(db, inv):          # the card on the reader would collect it a second time
        raise HTTPException(409, "A card reader charge for this invoice is still in progress. "
                                 "Finish or cancel it on the reader first.")
    # Negative amounts used to post +|amount| into the cashbox while reducing amount_paid.
    if data.amount is None or data.amount <= 0:
        raise HTTPException(400, "Payment amount must be positive")
    if data.overpay not in (None, "keep_balance", "refund"):
        raise HTTPException(422, "overpay must be keep_balance or refund")
    amount = d2(data.amount)
    remaining = d2(_balance_due(inv))
    excess = max(amount - remaining, Decimal(0))
    applied = amount - excess
    if excess > 0:
        if remaining <= 0:
            raise HTTPException(409, "This invoice is already settled")
        if not data.overpay:
            raise HTTPException(400, f"Payment exceeds the invoice balance ({remaining}). "
                                     "Keep the difference as customer balance or refund it.")
        if data.method == "balance":
            raise HTTPException(422, "A payment from customer balance can't be more than the invoice balance")
        if data.overpay == "keep_balance" and not inv.client_id:
            raise HTTPException(422, "This invoice has no customer to keep the difference for. Refund it instead.")
        if data.overpay == "refund":
            await assert_perm(db, current, "can_create_returns")    # paying money back out
    if data.method == "balance":
        # Paid out of credit the client already holds: no money moves (without credit it used to
        # erase debt, B3). The credit is spent below (spend_credit) so it can't pay twice.
        from backend.services.ledger import available_credit
        credit = await available_credit(db, current.org_id, inv.client_id, inv.order_id)
        if float(applied) > credit + 0.005:
            raise HTTPException(400, f"This customer has only {group_amount(credit)} of credit to pay from. "
                                     "Take the rest in cash or by card.")
    # When the money came in: today by default; an earlier day is a retroactive cash entry.
    paid_at, retro = now_utc(), False
    if data.paid_at:
        # BE-3: a date-only paid_at is that day on the shop's clock, not UTC midnight.
        from backend.services.dates import parse_money_moment
        when, day = await parse_money_moment(db, current.org_id, data.paid_at, "paid_at")
        today = await shop_today(db, current.org_id)
        if day > today:
            raise HTTPException(422, "The payment date can't be in the future")
        if day < today:
            await assert_perm(db, current, "can_retroactive_cash")
            paid_at, retro = when, True
    acc = None
    # Audit FIN-04: money that changes hands lands in a cashbox, as on Take payment. A cash
    # payment with no account wrote no till leg, so the invoice showed paid while no drawer or cash
    # report ever saw the money. Only a payment from client balance moves no money.
    if data.method != "balance" and not data.account_id:
        raise HTTPException(400, "Select the cashbox the money goes into")
    if data.account_id:
        acc = (await db.execute(select(Account).where(
            Account.id == data.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
        if not acc:
            raise HTTPException(404, "Cashbox not found")
        from backend.services import scoping
        scoping.assert_account_allowed(db, acc.id)
    # B10: cash taken against an invoice belongs to the open drawer shift, like order payments,
    # or the till close never counts it. A shift sent by the client must be this shop's.
    shift_id = data.shift_id
    if shift_id:
        sh = await _shift_or_404(db, current.org_id, shift_id)
        if sh.closed_at is not None:
            # FIN-04: its expected cash was frozen at close, so the money would be counted nowhere.
            raise HTTPException(409, "That drawer shift is closed. Record the payment on the open drawer.")
    elif data.method == "cash" and acc is not None:
        from backend.routers.cash import open_drawer_shift
        shift_id = await open_drawer_shift(db, current.org_id, acc)
    label = inv.invoice_number or invoice_id
    moves_cash = acc is not None and data.method != "balance"

    def _pay(amt, **kw) -> Payment:
        p = Payment(client_id=inv.client_id, method=data.method, amount=float(amt), shift_id=shift_id,
                    account_id=data.account_id, received_by_id=current.id, paid_at=paid_at, **kw)
        db.add(p)
        return p

    from backend.routers.cash import post_transaction
    from backend.services.ledger import post_contact_ledger
    # The invoice payment. With a refund it carries everything handed over and a refund row below
    # gives the change back, so the drawer, the order and the ledger all net to what was applied.
    received = amount if data.overpay == "refund" and excess > 0 else applied
    # Split across every job the invoice bills (F3), each up to its balance, so every job's paid
    # math sees its share. Money handed straight back is booked in and out on the primary job.
    from backend.services.invoice_money import apply_payment_to_invoice
    parts = await apply_payment_to_invoice(
        db, inv, float(applied), method=data.method, shift_id=shift_id, account_id=data.account_id,
        received_by_id=current.id, paid_at=paid_at, reference=data.reference) if applied > 0 else []
    change_from = None
    if data.overpay == "refund" and excess > 0:
        # Everything handed over sits on one payment row; the refund row below gives the change back.
        change_from = next((p for p in parts if p.order_id == inv.order_id), parts[0])
        change_from.amount = float(d2(change_from.amount) + excess)
    payment = parts[0]
    await db.flush()   # need payment.id for the ledger ref
    # Money for the invoice's own lines (no job to bill it on close) is billed as it is paid, so
    # it never reads as client credit and a payment from balance uses the credit up (B3 recheck).
    from backend.services.ledger import charge_jobless_invoice_money
    await charge_jobless_invoice_money(db, current.org_id, inv, parts, created_by_id=current.id)
    # 144av: real money (cash/card/transfer) must land in a cashbox account, not just move the
    # client's balance. 'balance' settles on account (no cash moves) → no Transaction.
    if moves_cash:
        await post_transaction(db, current.org_id, acc.id, "invoice_payment", float(received),
                               comment=f"Payment for invoice {label}", ref_type="invoice", ref_id=invoice_id,
                               employee_id=current.id, is_retroactive=retro, actual_date=paid_at)
    if data.method != "balance":
        await post_contact_ledger(db, current.org_id, inv.client_id, "income", -float(received),
                                  note=f"Payment for invoice {label}", ref_type="payment",
                                  ref_id=payment.id, created_by_id=current.id)
    else:
        from backend.services.ledger import spend_credit
        await spend_credit(db, current.org_id, inv.client_id, float(applied), order_id=inv.order_id,
                           parts=[(p.order_id, p.amount) for p in parts], invoice_id=inv.id, label=label,
                           created_by_id=current.id)
    kept = refunded = Decimal(0)
    if excess > 0 and data.overpay == "keep_balance":
        kept = excess
        credit = _pay(excess, invoice_id=None, order_id=None, kind="prepayment",
                      reference=f"Overpayment on invoice {label} kept as customer balance")
        await db.flush()
        if moves_cash:
            await post_transaction(db, current.org_id, acc.id, "invoice_payment", float(excess),
                                   comment=f"Overpayment on invoice {label} (customer balance)", ref_type="client",
                                   ref_id=inv.client_id, employee_id=current.id, is_retroactive=retro,
                                   actual_date=paid_at)
        await post_contact_ledger(db, current.org_id, inv.client_id, "advance", -float(excess),
                                  note=f"Overpayment on invoice {label} kept as balance", ref_type="payment",
                                  ref_id=credit.id, created_by_id=current.id)
    elif excess > 0:
        refunded = excess
        back = _pay(excess, invoice_id=invoice_id, order_id=change_from.order_id, kind="refund",
                    reference=f"Overpayment on invoice {label} refunded")
        await db.flush()
        await charge_jobless_invoice_money(db, current.org_id, inv, [back], created_by_id=current.id)
        if moves_cash:
            change = await post_transaction(db, current.org_id, acc.id, "expense", -float(excess),
                                            comment=f"Refund overpayment on invoice {label}", ref_type="invoice",
                                            ref_id=invoice_id, employee_id=current.id, is_retroactive=retro,
                                            actual_date=paid_at)
            # The drawer counts the change once, through the refund payment above. Linking this
            # leg to the shift as "manual cash" too made every close read "over" (B3).
            change.shift_id = None
        await post_contact_ledger(db, current.org_id, inv.client_id, "refund", float(excess),
                                  note=f"Overpayment on invoice {label} refunded", ref_type="payment",
                                  ref_id=back.id, created_by_id=current.id)
    from backend.services.order_money import cancel_open_pay_links
    job_ids = [p.order_id for p in parts if p.order_id]
    for order in (await db.execute(select(Order).where(Order.id.in_(job_ids)))).scalars().all() if job_ids else []:
        await db.flush()
        await cancel_open_pay_links(db, order)
    from backend.services.notification_rules import queue_payment_received
    from backend.services.push import dispatch_deferred
    _pushes: list = []
    await queue_payment_received(db, current.org_id, job_ids, current.id, push_later=_pushes)   # WO-08
    await db.commit()
    await dispatch_deferred(db, _pushes)
    return {"ok": True, "amount_paid": inv.amount_paid, "status": inv.status,
            "balance_due": _balance_due(inv), "applied": float(applied),
            "kept_as_balance": float(kept), "refunded": float(refunded)}


def _denoms_total(d: Optional[dict]) -> float:
    """Sum a {denomination: count} map, e.g. {"100": 2, "20": 5} → 300.0. Ignores junk keys."""
    if not d:
        return 0.0
    total = 0.0
    for k, n in d.items():
        try:
            total += float(k) * float(n)
        except (TypeError, ValueError):
            continue
    if not math.isfinite(total):    # {"nan": 1} or {"20": "inf"}: refused, not saved as NaN (B9)
        raise HTTPException(422, "Denominations and counts must be real numbers")
    return q2(total)


async def _drawer_cash_account(db, org_id, shift: CashShift):
    """The cashbox a shift's drawer physically is (H-17), when it is unambiguous: the location's
    own single cash account, else the shop's single company-wide cash account. When a location has
    more than one cash account we can't tell which drawer this is, so the books leg is skipped (the
    manual pay-in/out still feeds the shift's expected-cash count either way)."""
    from backend.models import Account
    local = (await db.execute(select(Account).where(
        Account.org_id == org_id, Account.active == True, Account.payment_option == "cash",  # noqa: E712
        Account.location_id == shift.location_id))).scalars().all()
    if len(local) == 1:
        return local[0]
    if local:
        return None            # several cash drawers at this location — can't attribute
    company = (await db.execute(select(Account).where(
        Account.org_id == org_id, Account.active == True, Account.payment_option == "cash",  # noqa: E712
        Account.location_id.is_(None)))).scalars().all()
    return company[0] if len(company) == 1 else None


async def _shift_or_404(db, org_id, shift_id) -> CashShift:
    shift = (await db.execute(select(CashShift).join(Location, CashShift.location_id == Location.id)
             .where(CashShift.id == shift_id, Location.org_id == org_id))).scalar_one_or_none()
    if not shift:
        raise HTTPException(404, "Shift not found")
    return shift


async def _expected_cash(db, shift: CashShift) -> dict:
    """Breakdown of what should physically be in the drawer: opening float + cash payments −
    cash refunds + manual pay-ins − pay-outs, all on this shift. Returns the parts so the close
    can explain a discrepancy."""
    cash_in = (await db.execute(select(func.coalesce(func.sum(Payment.amount), 0.0)).where(
        Payment.shift_id == shift.id, Payment.method == "cash", Payment.kind != "refund"))).scalar() or 0.0
    # Refunds paid out of this drawer: cash refunds, and archive refunds (method "refund"),
    # which carry the shift only when they went back through a cash till (B10).
    cash_refunds = (await db.execute(select(func.coalesce(func.sum(Payment.amount), 0.0)).where(
        Payment.shift_id == shift.id, Payment.method.in_(("cash", "refund")),
        Payment.kind == "refund"))).scalar() or 0.0
    from backend.models import Transaction
    pay_in = (await db.execute(select(func.coalesce(func.sum(CashDrawerMovement.amount), 0.0)).where(
        CashDrawerMovement.shift_id == shift.id, CashDrawerMovement.voided_at.is_(None),
        CashDrawerMovement.direction == "in"))).scalar() or 0.0
    pay_out = (await db.execute(select(func.coalesce(func.sum(CashDrawerMovement.amount), 0.0)).where(
        CashDrawerMovement.shift_id == shift.id, CashDrawerMovement.voided_at.is_(None),
        CashDrawerMovement.direction == "out"))).scalar() or 0.0
    # Cash moved to or from another cashbox (a drop into the safe) is linked the same way.
    # 144bh: manual cash income/expense booked on this location's till during the shift (signed:
    # income +, expense −). Linked at post time via Transaction.shift_id.
    manual_cash = (await db.execute(select(func.coalesce(func.sum(Transaction.amount), 0.0)).where(
        Transaction.shift_id == shift.id, Transaction.status != "deleted",
        Transaction.txn_type.in_(("income", "expense", "transfer"))))).scalar() or 0.0
    # M9 / B3 recheck: a counter-sale return's cash leg is a "refund" Transaction on the till (sales
    # have no Payment row), linked to the shift when the return is made (sales._return_sale_items);
    # job refunds carry the shift on their Payment above, so only ref_type "refund" counts here.
    pos_refunds = (await db.execute(select(func.coalesce(func.sum(Transaction.amount), 0.0)).where(
        Transaction.shift_id == shift.id, Transaction.status == "active",
        Transaction.txn_type == "refund", Transaction.ref_type == "refund"))).scalar() or 0.0
    cash_refunds = abs(dec(cash_refunds)) + abs(dec(pos_refunds))
    # Decimal throughout: opening_float and the drawer movements read back as Decimal (audit R4).
    expected = d2(dec(shift.opening_float) + dec(cash_in) - abs(dec(cash_refunds))
                  + dec(pay_in) - dec(pay_out) + dec(manual_cash))
    return {"opening_float": q2(shift.opening_float or 0.0), "cash_in": q2(cash_in),
            "cash_refunds": q2(abs(cash_refunds)), "pay_in": q2(pay_in), "pay_out": q2(pay_out),
            "manual_cash": q2(manual_cash), "expected_cash": expected}


def _ser_shift(s: CashShift) -> dict:
    return {"id": s.id, "location_id": s.location_id, "opening_float": s.opening_float,
            "closing_float": s.closing_float, "expected_cash": s.expected_cash,
            "opened_at": s.opened_at.isoformat() if s.opened_at else None,
            "closed_at": s.closed_at.isoformat() if s.closed_at else None,
            "open": s.closed_at is None,
            "opened_by": (s.opened_by.name if getattr(s, "opened_by", None) else None),
            "reviewed_at": s.reviewed_at.isoformat() if s.reviewed_at else None, "review_note": s.review_note,
            "discrepancy": (q2((s.closing_float or 0) - s.expected_cash) if s.closed_at and s.expected_cash is not None else None)}


@router.get("/reconciliation")
async def reconciliation(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """144be — exception-based finance: scan the books for the money problems an owner would
    otherwise never catch (double-paid invoices, unbalanced drawers, supplier balances that have
    drifted from their ledger) and return them as a short 'needs your eyes' queue. The point is
    that the owner approves exceptions instead of reconciling by hand."""
    from backend.models import Supplier, Client, Account, ProcessorPayout, Transaction
    from backend.routers.reports import _allowed_for, _in_allowed
    from backend.services.currency import org_money
    org = current.org_id
    money = await org_money(db, org)
    items: list[dict] = []

    # 1) Invoices paid more than their total (double-click / double-post).
    dbl = (await db.execute(select(Invoice).where(
        Invoice.org_id == org, Invoice.status.notin_(("void", "cancelled", "canceled")),
        Invoice.amount_paid > Invoice.total + 0.01))).scalars().all()
    for inv in dbl:
        over = q2((inv.amount_paid or 0) - (inv.total or 0))
        items.append({"type": "double_paid", "severity": "high",
                      "title": f"Invoice {inv.invoice_number or inv.id[:8]} overpaid by {money(over)}",
                      "detail": f"Paid {money(inv.amount_paid or 0)} on a {money(inv.total or 0)} invoice.",
                      "ref_type": "invoice", "ref_id": inv.id, "amount": over})

    # 2) Closed drawers that didn't balance, until someone marks them as looked at
    #    (POST /shifts/{id}/review). A branch-limited role gets the drawers it may review.
    allow = await _allowed_for(db, current)
    shifts = (await db.execute(select(CashShift, Location.name).join(Location, CashShift.location_id == Location.id)
              .where(Location.org_id == org, CashShift.closed_at.isnot(None), CashShift.reviewed_at.is_(None),
                     func.abs(func.coalesce(CashShift.closing_float, 0) - CashShift.expected_cash) >= 0.01,
                     *_in_allowed(CashShift.location_id, allow))
              .order_by(CashShift.closed_at.desc()).limit(100))).all()
    clocks: dict = {}
    for s, place in shifts:
        d = q2((s.closing_float or 0) - s.expected_cash)
        if abs(d) >= 0.01:
            if s.location_id not in clocks:
                clocks[s.location_id] = await shop_tzname(db, org, s.location_id)
            day = utc_to_wall(s.closed_at, clocks[s.location_id])
            items.append({"type": "drawer_unbalanced", "severity": "high" if abs(d) >= 5 else "medium",
                          "title": f"Drawer {money(abs(d))} {'over' if d > 0 else 'short'}",
                          "detail": f"{place}, closed {day.day} {day:%b %Y}. Expected {money(s.expected_cash)}, "
                                    f"counted {money(s.closing_float or 0)}.",
                          "ref_type": "shift", "ref_id": s.id, "amount": d})

    # 3) Supplier balance drifted from its linked contact ledger (the two should sum to ~0).
    sups = (await db.execute(select(Supplier).where(
        Supplier.org_id == org, Supplier.client_id.isnot(None)))).scalars().all()
    if sups:
        cids = {s.client_id for s in sups}
        cbal = dict((c.id, float(c.balance or 0)) for c in (await db.execute(
            select(Client).where(Client.id.in_(cids)))).scalars().all())
        for s in sups:
            drift = q2(float(s.balance or 0) + cbal.get(s.client_id, 0.0))
            if abs(drift) >= 0.01:
                items.append({"type": "supplier_drift", "severity": "medium",
                              "title": f"{s.name}: balance differs from their account history by {money(abs(drift))}",
                              "detail": "What you owe them and the entries behind it don't add up to the same amount.",
                              "ref_type": "supplier", "ref_id": s.id, "amount": drift})

    # 4) Third leg — card/online deposits vs. what the processor actually paid out. Only checked
    #    once payouts exist (a connector or manual entry). Expected deposit = everything customers paid
    #    into the card/cashless accounts (jobs, invoices, counter sales, advances, gift cards), less the
    #    refunds and the processing fees taken there; compare to recorded payout net. Moving the payout
    #    on to the bank (a transfer) or paying a bill from the account is no customer money.
    payouts = (await db.execute(select(ProcessorPayout).where(
        ProcessorPayout.org_id == org, ProcessorPayout.deleted_at.is_(None)))).scalars().all()
    if payouts:
        payouts_net = q2(sum(float(p.net_amount or 0) for p in payouts))
        expected = q2((await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0))
            .join(Account, Transaction.account_id == Account.id)
            .where(Transaction.org_id == org, Transaction.status != "deleted",
                   Transaction.txn_type != "transfer",
                   Transaction.txn_type.in_(("invoice_payment", "refund", "fee"))
                   | func.coalesce(Transaction.ref_type, "").in_(_CUSTOMER_MONEY),
                   Account.payment_option.in_(("card", "cashless"))))).scalar() or 0)
        gap = q2(expected - payouts_net)
        if abs(gap) >= 1.0:
            items.append({"type": "payout_gap", "severity": "high" if abs(gap) >= 20 else "medium",
                          "title": f"Card deposits and payouts differ by {money(abs(gap))}",
                          "detail": (f"Card payments less refunds and fees come to {money(expected)}. "
                                     f"The payouts you recorded come to {money(payouts_net)}."),
                          "ref_type": "payout", "ref_id": None, "amount": gap})

    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda x: order.get(x["severity"], 3))
    return {"items": items, "count": len(items)}


# ref_type of the card money a processor pays out: what customers paid and what went back to them
_CUSTOMER_MONEY = ("order", "invoice", "sale", "client", "gift_card", "refund", "client_return")


class PayoutIn(BaseModel):
    provider: str = Field("manual", max_length=20)
    payout_date: Optional[str] = None
    gross_amount: float
    fee_amount: float = 0.0
    net_amount: Optional[float] = None
    reference: Optional[str] = Field(None, max_length=120)
    note: Optional[str] = Field(None, max_length=300)

    @field_validator("payout_date")
    @classmethod
    def _day(cls, v):
        if v:
            date.fromisoformat(v)      # a ValueError here is a 422, not a 500 later
        return v

    @field_validator("gross_amount")
    @classmethod
    def _gross(cls, v):
        v = _non_negative(v)
        if not v:
            raise ValueError("The payout must be more than zero")
        return v

    _rest = field_validator("fee_amount", "net_amount")(classmethod(lambda cls, v: _non_negative(v)))

    @model_validator(mode="after")
    def _fee_within_gross(self):
        if self.fee_amount > self.gross_amount:
            raise ValueError("The fee can't be more than the payout")
        return self


@router.post("/payouts", status_code=201)
async def record_payout(
    data: PayoutIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Record a processor deposit (manual for now; a Stripe/Square/SumUp connector will fill these
    into the same table later). net defaults to gross − fee. A retry with the same
    Idempotency-Key gets the first answer back instead of recording it twice."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "finance.payout", data,
                          lambda: _record_payout(data, db, current))


async def _record_payout(data: PayoutIn, db: AsyncSession, current: Employee):
    from backend.models import ProcessorPayout
    net = data.net_amount if data.net_amount is not None else (data.gross_amount - data.fee_amount)
    p = ProcessorPayout(
        org_id=current.org_id, provider=data.provider or "manual",
        payout_date=date.fromisoformat(data.payout_date) if data.payout_date else await shop_today(db, current.org_id),
        gross_amount=q2(data.gross_amount), fee_amount=q2(data.fee_amount), net_amount=q2(net),
        reference=data.reference, note=data.note, created_by_id=current.id)
    db.add(p)
    await db.commit()
    return {"ok": True, "id": p.id, "net_amount": p.net_amount}


@router.get("/payouts")
async def list_payouts(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    from backend.models import ProcessorPayout
    rows = (await db.execute(select(ProcessorPayout).where(
        ProcessorPayout.org_id == current.org_id, ProcessorPayout.deleted_at.is_(None))
            .order_by(ProcessorPayout.payout_date.desc(), ProcessorPayout.created_at.desc()).limit(limit))).scalars().all()
    return {"items": [{"id": p.id, "provider": p.provider,
                       "payout_date": p.payout_date.isoformat() if p.payout_date else None,
                       "gross_amount": p.gross_amount, "fee_amount": p.fee_amount, "net_amount": p.net_amount,
                       "reference": p.reference, "note": p.note} for p in rows]}


async def _soft_delete(db, current: Employee, row, action: str, reason: Optional[str], diff: dict) -> None:
    """Take a money record out of every list and total, keeping it with who, when and why. The
    caller has checked the rights and commits. Claimed in one UPDATE, so a double click gets a 409."""
    from sqlalchemy import update as _update
    from backend.services import audit
    m = type(row)
    reason = (reason or "").strip()[:300] or None
    won = await db.execute(_update(m).where(m.id == row.id, m.org_id == current.org_id, m.deleted_at.is_(None))
                           .values(deleted_at=now_utc(), deleted_by_id=current.id, delete_reason=reason)
                           .execution_options(synchronize_session=False))
    if won.rowcount != 1:
        raise HTTPException(409, "This was already deleted")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action=action,
                       entity_type="expense" if m is Expense else "processor_payout", entity_id=row.id,
                       diff={**diff, "reason": reason})


@router.delete("/payouts/{payout_id}")
async def delete_payout(
    payout_id: str,
    reason: Optional[str] = Query(None, max_length=300),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Delete a payout recorded by mistake. It stays on record, out of the list and the payout check."""
    from backend.models import ProcessorPayout
    await assert_perm(db, current, "can_delete_transactions")
    p = (await db.execute(select(ProcessorPayout).where(
        ProcessorPayout.id == payout_id, ProcessorPayout.org_id == current.org_id,
        ProcessorPayout.deleted_at.is_(None)))).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Payout not found")
    await _soft_delete(db, current, p, "finance.payout_deleted", reason, {
        "provider": p.provider, "payout_date": p.payout_date.isoformat(), "net_amount": float(p.net_amount or 0)})
    await db.commit()
    return {"ok": True}


@router.post("/shifts/open")
async def open_shift(
    data: ShiftOpen,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_cashbox")),
):
    # M10: the Location row is the per-location mutex for the check-then-insert below — three
    # concurrent opens all passed the "already open" check and three drawers went live (no unique
    # index on open shifts). FOR UPDATE is a no-op on SQLite, which serializes writes anyway.
    loc = (await db.execute(select(Location).where(
        Location.id == data.location_id, Location.org_id == current.org_id)
        .with_for_update())).scalar_one_or_none()
    if not loc:
        raise HTTPException(404, "Location not found")
    # one open drawer per location — you can't open a second while one's live.
    existing = (await db.execute(select(CashShift).where(
        CashShift.location_id == data.location_id, CashShift.closed_at.is_(None)))).scalars().first()
    if existing:
        raise HTTPException(409, "A cash drawer is already open at this location — close it first.")
    opening = _denoms_total(data.denoms) if data.denoms else data.opening_float
    shift = CashShift(location_id=data.location_id, opened_by_id=current.id,
                      opening_float=opening, open_denoms=data.denoms)
    db.add(shift)
    await db.commit()
    await db.refresh(shift)
    return {"id": shift.id, "opened_at": shift.opened_at.isoformat(), "opening_float": shift.opening_float}


@router.get("/shifts/current")
async def current_shift(
    location_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The open drawer at a location (or null). Lets the UI show open/closed state + take cash."""
    loc = (await db.execute(select(Location).where(
        Location.id == location_id, Location.org_id == current.org_id))).scalar_one_or_none()
    if not loc:
        raise HTTPException(404, "Location not found")
    # Newest open drawer: shops that doubled a drawer before the open lock (M10) still have two
    # open rows, and scalar_one_or_none answered 500 until both were closed by hand.
    shift = (await db.execute(select(CashShift).options(selectinload(CashShift.opened_by)).where(
        CashShift.location_id == location_id, CashShift.closed_at.is_(None))
        .order_by(CashShift.opened_at.desc()))).scalars().first()
    if not shift:
        return {"open": False}
    moves = (await db.execute(select(CashDrawerMovement).where(
        CashDrawerMovement.shift_id == shift.id, CashDrawerMovement.voided_at.is_(None)).order_by(CashDrawerMovement.created_at))).scalars().all()
    out = _ser_shift(shift)
    out["movements"] = [{"id": m.id, "direction": m.direction, "amount": m.amount, "note": m.note,
                         "created_at": m.created_at.isoformat() if m.created_at else None} for m in moves]
    return out


@router.get("/shifts")
async def list_shifts(
    location_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Drawer history / reconciliation list — closed shifts with balanced/unbalanced status."""
    q = (select(CashShift).options(selectinload(CashShift.opened_by))
         .join(Location, CashShift.location_id == Location.id)
         .where(Location.org_id == current.org_id).order_by(CashShift.opened_at.desc()).limit(limit))
    if location_id:
        q = q.where(CashShift.location_id == location_id)
    rows = (await db.execute(q)).scalars().all()
    return {"items": [_ser_shift(s) for s in rows]}


class ShiftReviewIn(BaseModel):
    note: Optional[str] = Field(None, max_length=300)


@router.post("/shifts/{shift_id}/review")
async def review_shift(
    shift_id: str,
    data: Optional[ShiftReviewIn] = Body(None),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Mark a closed drawer that didn't balance as looked at: it leaves the reconciliation list. The
    count itself doesn't change. The first review stands; a repeat answers with it."""
    from sqlalchemy import update as _update
    from backend.services.auth import check_location_access
    shift = await _shift_or_404(db, current.org_id, shift_id)
    await check_location_access(db, current, shift.location_id)
    if shift.closed_at is None:
        raise HTTPException(409, "This drawer is still open. Close it first.")
    note = ((data.note if data else None) or "").strip() or None
    await db.execute(_update(CashShift).where(CashShift.id == shift.id, CashShift.reviewed_at.is_(None))
                     .values(reviewed_at=now_utc(), reviewed_by_id=current.id, review_note=note)
                     .execution_options(synchronize_session=False))
    await db.commit()
    await db.refresh(shift)
    who = (await db.execute(select(Employee.name).where(Employee.id == shift.reviewed_by_id))).scalar_one_or_none()
    return {"ok": True, "id": shift.id, "reviewed_at": shift.reviewed_at.isoformat(),
            "reviewed_by": who, "review_note": shift.review_note}


@router.post("/shifts/{shift_id}/movement", status_code=201)
async def drawer_movement(
    shift_id: str, data: DrawerMoveIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_cashbox")),
):
    """Record a manual cash pay-in / pay-out on the open drawer (note required)."""
    shift = await _shift_or_404(db, current.org_id, shift_id)
    # Audit FIN-12: take the shift row's lock (a write on SQLite) and re-read it, so a close running
    # now either counts this movement or has already closed the drawer and refuses it here.
    from sqlalchemy import update as _update
    await db.execute(_update(CashShift).where(CashShift.id == shift.id)
                     .values(closed_at=CashShift.closed_at).execution_options(synchronize_session=False))
    await db.refresh(shift, attribute_names=["closed_at"])
    if shift.closed_at is not None:
        raise HTTPException(409, "This drawer is closed")
    if data.direction not in ("in", "out"):
        raise HTTPException(422, "direction must be in|out")
    if data.direction == "out":
        # Cash leaving the till is an expense: the same rights as recording one in Cash.
        # "View the cash drawer" alone let a Specialist pay money out.
        await assert_perm(db, current, "can_view_finance")
        await assert_perm(db, current, "can_create_expenses")
    amt = q2(data.amount)
    if amt <= 0:
        raise HTTPException(422, "Amount must be positive")
    if not (data.note or "").strip():
        raise HTTPException(422, "A note is required for every pay-in / pay-out")
    mv = CashDrawerMovement(org_id=current.org_id, shift_id=shift.id, direction=data.direction,
                            amount=amt, note=data.note.strip(), created_by_id=current.id)
    db.add(mv)
    await db.flush()
    # H-17: Orderry books a drawer pay-in/out as a cashbox transaction. Move the till's cashbox
    # balance and post it to the books (income for a pay-in, expense for a pay-out). link_shift is
    # off so the shift's expected-cash count (which already folds in this CashDrawerMovement) does
    # not count the books leg a second time.
    acc = await _drawer_cash_account(db, current.org_id, shift)
    if acc is not None:
        from backend.routers.cash import post_transaction
        signed = amt if data.direction == "in" else -amt
        await post_transaction(db, current.org_id, acc.id,
                               "income" if data.direction == "in" else "expense", signed,
                               comment=data.note.strip()[:500], ref_type="drawer_movement",
                               ref_id=mv.id, employee_id=current.id, link_shift=False)
    await db.commit()
    return {"ok": True, "id": mv.id}


@router.post("/shifts/{shift_id}/close")
async def close_shift(
    shift_id: str,
    # back-compat; or send a body with denoms. B9: ?closing_float=nan saved NaN and broke the shifts list
    closing_float: Optional[float] = Query(None, allow_inf_nan=False),
    data: Optional[ShiftCloseIn] = Body(None),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_cashbox")),
):
    shift = await _shift_or_404(db, current.org_id, shift_id)
    if shift.closed_at is not None:
        raise HTTPException(409, "This drawer is already closed")
    # counted total: from denominations if given, else the plain closing_float (query or body)
    denoms = data.denoms if data else None
    counted = _denoms_total(denoms) if denoms else (
        (data.closing_float if data and data.closing_float is not None else closing_float) or 0.0)
    counted = q2(counted)
    if counted < 0 or abs(counted) >= MAX_MONEY:
        raise HTTPException(422, "The counted cash can't be negative")

    # Audit FIN-12: claim the close first (UPDATE … WHERE closed_at IS NULL). A second close finds
    # it taken and changes nothing (it used to overwrite the count and the expected snapshot), and
    # a drawer movement waits on this row, then sees the drawer closed.
    from backend.services.money import claim_status
    if not await claim_status(db, shift, None, now_utc(), attr="closed_at"):
        await db.rollback()
        raise HTTPException(409, "This drawer is already closed")
    parts = await _expected_cash(db, shift)
    shift.expected_cash = parts["expected_cash"]
    shift.closing_float = counted
    shift.close_denoms = denoms
    await db.commit()

    discrepancy = q2(dec(counted) - dec(shift.expected_cash))
    # 144bb blind count: only a finance-permitted user is shown expected + discrepancy.
    show_expected = True
    if current.role_id:
        from backend.models import Role
        from backend.services.permissions import role_allows
        role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()
        show_expected = role_allows(role, "can_view_finance")
    else:
        from backend.services.auth import is_shop_owner
        show_expected = await is_shop_owner(db, current)   # no role isn't the owner (launch B10)
    resp = {"ok": True, "counted": counted}
    if show_expected:
        resp["expected_cash"] = shift.expected_cash
        resp["discrepancy"] = discrepancy
        resp["breakdown"] = parts
        # 144bc — explain a non-trivial variance instead of just stating it.
        if abs(discrepancy) >= 0.01:
            moves = (await db.execute(select(CashDrawerMovement).where(
                CashDrawerMovement.shift_id == shift.id, CashDrawerMovement.voided_at.is_(None)))).scalars().all()
            causes = []
            if moves:
                causes.append(f"{len(moves)} manual pay-in/out(s) this shift (pay-in {parts['pay_in']}, "
                              f"pay-out {parts['pay_out']}) — check their notes")
            causes.append("over" if discrepancy > 0 else "short")
            resp["explanation"] = {
                "direction": "over" if discrepancy > 0 else "short",
                "amount": abs(discrepancy),
                "checklist": causes,
                "movements": [{"direction": m.direction, "amount": m.amount, "note": m.note} for m in moves],
            }
    return resp

@router.post("/expenses", status_code=201)
async def add_expense(
    data: ExpenseIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_expenses")),
):
    """Record an expense. A retry with the same Idempotency-Key gets the first answer back
    instead of recording the expense twice."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "finance.expense", data,
                          lambda: _add_expense(data, db, current))


async def _add_expense(data: ExpenseIn, db: AsyncSession, current: Employee):
    from backend.models import EXPENSE_STATUSES
    if data.status and data.status not in EXPENSE_STATUSES:
        raise HTTPException(422, f"status must be one of {list(EXPENSE_STATUSES)}")
    expense = Expense(
        org_id=current.org_id,
        location_id=data.location_id,
        category=data.category,
        recorded_by_id=current.id,
        description=data.description,
        amount=data.amount, status=data.status or "draft",
        expense_date=date.fromisoformat(data.expense_date) if data.expense_date else await shop_today(db, current.org_id),
    )
    if data.location_id:
        from backend.services.auth import check_location_access
        await check_location_access(db, current, data.location_id)
    db.add(expense)
    await db.flush()
    out = {"ok": True, "id": expense.id}
    if data.receipt is not None:
        from backend.services import record_attachments as ra
        row = await ra.add(db, current, "expense", expense, data.receipt.data,
                           name=data.receipt.name, mime=data.receipt.mime)
        out["attachment_id"] = row.id
    await db.commit()
    return out


# ── P2-09 / P2-10: files on money records, expenses, missing receipts ──────────────────────

def _ser_expense(e: Expense, files: int, who: Optional[str] = None, locked: Optional[str] = None) -> dict:
    return {"id": e.id, "description": e.description, "category": e.category, "amount": e.amount,
            "status": e.status,
            "expense_date": e.expense_date.isoformat() if e.expense_date else None,
            "location_id": e.location_id, "recorded_by": who, "attachment_count": files,
            "locked_reason": locked}        # why it can't be changed or deleted, or null


async def _expense_scope(db, current, q):
    """A location-limited role sees expenses of its locations (and shop-wide ones)."""
    from backend.services.scoping import scope_for
    scope = await scope_for(db, current)
    allowed = scope.locations
    if allowed is None:
        return q
    return q.where((Expense.location_id.is_(None)) | (Expense.location_id.in_(sorted(allowed) or [""])))


@router.get("/expenses")
async def list_expenses(
    missing_receipt: bool = False,
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(50),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Expense records, newest first, each with how many files are attached."""
    from backend.services import record_attachments as ra
    limit = _paging.clamp(limit)
    q = await _expense_scope(db, current, select(Expense).where(
        Expense.org_id == current.org_id, Expense.deleted_at.is_(None)))
    if missing_receipt:
        q = q.where(~ra.has_attachment("expense", Expense.id))
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(Expense.expense_date.desc(), Expense.created_at.desc(), Expense.id)
                             .offset(skip).limit(limit))).scalars().all()
    files = await ra.counts(db, current.org_id, "expense", [e.id for e in rows])
    emps = {i: n for i, n in (await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == current.org_id, Employee.id.in_(sorted({e.recorded_by_id for e in rows if e.recorded_by_id}) or [""])))).all()}
    locks = await _expense_locks(db, current, rows)
    return {"items": [_ser_expense(e, files.get(e.id, 0), emps.get(e.recorded_by_id), locks.get(e.id)) for e in rows],
            "total": total, "skip": skip, "limit": limit}


@router.get("/expenses/{expense_id}")
async def get_expense(
    expense_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    from backend.services import record_attachments as ra
    e = await ra.load_parent(db, current, "expense", expense_id)
    return await _expense_detail(db, current, e)


SHOP_WIDE_EXPENSE = "This expense belongs to the whole shop, so someone limited to some branches can't change it"


async def _expense_locks(db, current: Employee, rows: list) -> dict[str, str]:
    """{expense id: why this person can't change or delete it}."""
    from backend.services.scoping import scope_for
    from backend.services.txn_edit import expense_locks
    locks = {}
    if (await scope_for(db, current)).locations is not None:
        locks = {e.id: SHOP_WIDE_EXPENSE for e in rows if not e.location_id}
    # the freight share a purchase order booked by itself: its PO counts that freight as handled
    locks.update({e.id: "Added by a purchase order's freight" for e in rows
                  if e.category == "Cost of goods sold" and (e.description or "").startswith("Freight on PO ")})
    return {**locks, **await expense_locks(db, current.org_id, [e.id for e in rows])}


async def _expense_detail(db, current: Employee, e: Expense) -> dict:
    from backend.services import record_attachments as ra
    files = await ra.serialize_for(db, current, "expense", e.id)
    who = (await db.execute(select(Employee.name).where(Employee.id == e.recorded_by_id))).scalar_one_or_none()
    locked = (await _expense_locks(db, current, [e])).get(e.id)
    return {**_ser_expense(e, len(files), who, locked), "attachments": files,
            "remove_blocked_reason": await ra.removal_blocked(db, current, "expense", e)}


async def _changeable_expense(db, current: Employee, expense_id: str) -> Expense:
    """The expense, within the caller's branches, unless an accounting system already has it."""
    from backend.services import record_attachments as ra
    e = await ra.load_parent(db, current, "expense", expense_id)
    locked = (await _expense_locks(db, current, [e])).get(e.id)
    if locked == SHOP_WIDE_EXPENSE:
        raise HTTPException(403, locked)
    if locked:
        raise HTTPException(409, f"{locked}, so it can't be changed here.")
    return e


@router.patch("/expenses/{expense_id}")
async def edit_expense(
    expense_id: str,
    data: ExpenseEdit,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_expenses")),
):
    """Put a recorded expense right. Only the fields sent change; what they were is kept in the log."""
    from backend.models import EXPENSE_STATUSES
    from backend.services import audit
    from backend.services.auth import check_location_access
    e = await _changeable_expense(db, current, expense_id)
    fields = {k: getattr(data, k) for k in data.model_fields_set}
    if "description" in fields:
        fields["description"] = (fields["description"] or "").strip()
    for k, name in (("description", "a description"), ("amount", "an amount"), ("expense_date", "a date"),
                    ("status", "a status")):
        if k in fields and not fields[k]:
            raise HTTPException(422, f"An expense needs {name}")
    if "status" in fields and fields["status"] not in EXPENSE_STATUSES:
        raise HTTPException(422, f"status must be one of {list(EXPENSE_STATUSES)}")
    if fields.get("location_id"):
        await check_location_access(db, current, fields["location_id"])
        if not (await db.execute(select(Location.id).where(
                Location.id == fields["location_id"], Location.org_id == current.org_id))).scalar_one_or_none():
            raise HTTPException(404, "Location not found")
    elif "location_id" in fields and e.location_id:
        # out of its branch is out of that branch's books: not for someone limited to some branches
        from backend.services.scoping import OUT_OF_SCOPE_LOCATION, scope_for
        if (await scope_for(db, current)).locations is not None:
            raise HTTPException(403, OUT_OF_SCOPE_LOCATION)

    def plain(v):
        return v.isoformat() if isinstance(v, date) else float(v) if k == "amount" else v
    changes = {}
    for k, v in fields.items():
        v = v or None
        old = getattr(e, k)
        if (d2(old) != d2(v)) if k == "amount" else (old != v):
            changes[k] = {"from": plain(old), "to": plain(v)}
            setattr(e, k, v)
    if changes:
        await audit.record(db, org_id=current.org_id, actor_id=current.id, action="finance.expense_edited",
                           entity_type="expense", entity_id=e.id, diff={"changes": changes})
        await db.commit()
        await db.refresh(e)
    return await _expense_detail(db, current, e)


@router.delete("/expenses/{expense_id}")
async def delete_expense(
    expense_id: str,
    reason: Optional[str] = Query(None, max_length=300),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_expenses")),
):
    """Delete an expense recorded by mistake. It stays on record with who, when and why, out of every
    list and total."""
    e = await _changeable_expense(db, current, expense_id)
    await _soft_delete(db, current, e, "finance.expense_deleted", reason, {
        "description": e.description, "amount": float(e.amount or 0), "category": e.category,
        "expense_date": e.expense_date.isoformat() if e.expense_date else None})
    await db.commit()
    return {"ok": True}


@router.get("/missing-receipts")
async def missing_receipts(
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(50),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Money paid out with no receipt attached: expense records and expense transactions (live, not
    a correction row), newest first. Paged in SQL: one UNION of (kind, id, when) picks the page,
    then only that page's rows are loaded."""
    from sqlalchemy import DateTime as _DT
    from sqlalchemy import cast, literal, type_coerce, union_all

    from backend.models import Account, Transaction
    from backend.routers.cash import cash_flow_floor
    from backend.services import record_attachments as ra
    limit = _paging.clamp(limit)
    # a date and a datetime in one sortable column: a real cast on Postgres; SQLite keeps both as
    # ISO text, which already sorts right (and CAST would turn it into a number there)
    as_dt = (lambda c: type_coerce(c, _DT)) if db.get_bind().dialect.name == "sqlite" else (lambda c: cast(c, _DT))
    eq = await _expense_scope(db, current, select(
        literal("expense").label("kind"), Expense.id.label("id"), as_dt(Expense.expense_date).label("at")).where(
        Expense.org_id == current.org_id, Expense.deleted_at.is_(None),
        ~ra.has_attachment("expense", Expense.id)))
    tq = scoping.scope_accounts(select(
        literal("transaction").label("kind"), Transaction.id.label("id"), Transaction.actual_date.label("at")).where(
        Transaction.org_id == current.org_id, Transaction.txn_type == "expense",
        Transaction.status != "deleted", Transaction.reverses_txn_id.is_(None),
        ~ra.has_attachment("transaction", Transaction.id)), db, Transaction.account_id)
    floor = await cash_flow_floor(db, current)
    if floor:
        tq = tq.where(Transaction.actual_date >= floor)
    both = union_all(eq, tq).subquery()
    total = (await db.execute(select(func.count()).select_from(both))).scalar_one()
    page = (await db.execute(select(both.c.kind, both.c.id).order_by(
        both.c.at.desc(), both.c.id.desc()).offset(skip).limit(limit))).all()
    e_ids = [i for k, i in page if k == "expense"]
    t_ids = [i for k, i in page if k == "transaction"]
    exps = {e.id: e for e in (await db.execute(select(Expense).where(
        Expense.org_id == current.org_id, Expense.id.in_(e_ids)))).scalars()} if e_ids else {}
    txns = {t.id: t for t in (await db.execute(select(Transaction).where(
        Transaction.org_id == current.org_id, Transaction.id.in_(t_ids)))).scalars()} if t_ids else {}
    acct_ids = {t.account_id for t in txns.values()}
    accts = {i: (n, (code or "").upper()) for i, n, code in (await db.execute(select(
        Account.id, Account.name, Account.currency_code).where(
        Account.org_id == current.org_id, Account.id.in_(acct_ids))))} if acct_ids else {}
    tz = await shop_tzname(db, current.org_id) if txns else None
    # the sign of a cashbox held in another currency; null = the shop's own money
    symbols = await _foreign_symbols(db, current.org_id, {code for _n, code in accts.values()})
    items = []
    for kind, rid in page:
        if kind == "expense" and rid in exps:
            e = exps[rid]
            items.append({"kind": "expense", "id": e.id, "description": e.description, "category": e.category,
                          "amount": d2(e.amount), "date": e.expense_date.isoformat() if e.expense_date else None,
                          "account": None, "currency_symbol": None})
        elif rid in txns:
            t = txns[rid]
            items.append({"kind": "transaction", "id": t.id, "description": t.comment, "category": None,
                          "amount": d2(abs(dec(t.amount))),
                          "date": utc_to_wall(t.actual_date, tz).date().isoformat() if t.actual_date else None,
                          "account": accts.get(t.account_id, (None, ""))[0], "account_id": t.account_id,
                          "currency_symbol": symbols.get(accts.get(t.account_id, (None, ""))[1])})
    return {"items": items, "total": total, "skip": skip, "limit": limit}


async def _foreign_symbols(db, org_id: str, codes: set) -> dict:
    """{code: symbol} for the currencies among `codes` that aren't the shop's own."""
    from backend.models import Currency
    from backend.routers.cash import _org_base_code
    from backend.services.currency import symbol_for
    codes = {c for c in codes if c}
    if not codes:
        return {}
    codes.discard((await _org_base_code(db, org_id) or "").upper())
    own = dict((await db.execute(select(Currency.code, Currency.symbol).where(
        Currency.org_id == org_id, Currency.code.in_(sorted(codes)), Currency.active == True))).all())  # noqa: E712
    return {c: own.get(c) or symbol_for(c) for c in codes}


_FILE_RIGHTS = {"transaction": "can_view_finance", "expense": "can_create_expenses"}


@router.get("/attachments/{record_type}/{record_id}")
async def list_record_attachments(
    record_type: str,
    record_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    from backend.services import record_attachments as ra
    rec = await ra.load_parent(db, current, record_type, record_id)
    return {"items": await ra.serialize_for(db, current, record_type, rec.id), "max_files": ra.MAX_FILES,
            "max_bytes": ra.MAX_FILE_BYTES,
            "remove_blocked_reason": await ra.removal_blocked(db, current, record_type, rec)}


@router.post("/attachments/{record_type}/{record_id}", status_code=201)
async def attach_to_record(
    record_type: str,
    record_id: str,
    data: InlineFileIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    """Attach a file (sent inline) to a transaction or an expense: at most 10, 10 MB each."""
    from backend.services import record_attachments as ra
    ra.model_for(record_type)
    await assert_perm(db, current, _FILE_RIGHTS[record_type])
    rec = await ra.load_parent(db, current, record_type, record_id)
    row = await ra.add(db, current, record_type, rec, data.data, name=data.name, mime=data.mime)
    await db.commit()
    files = await ra.serialize_for(db, current, record_type, rec.id)
    return {"id": row.id, "items": files}


@router.delete("/attachments/{attachment_id}")
async def remove_record_attachment(
    attachment_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    from backend.services import record_attachments as ra
    row = await ra.get(db, current, attachment_id)
    await assert_perm(db, current, _FILE_RIGHTS[row.record_type])
    rec = await ra.load_parent(db, current, row.record_type, row.record_id)
    blocked = await ra.removal_blocked(db, current, row.record_type, rec)
    if blocked:
        raise HTTPException(403 if blocked == ra.NEEDS_RIGHT else 409, blocked)
    gone = await ra.remove(db, current, row)
    await db.commit()
    await ra.erase_bytes(db, gone)     # only once the removal is committed
    return {"ok": True}

@router.get("/pnl")
async def profit_and_loss(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_see_profit")),
):
    """Owner P&L: net revenue − parts COGS − operating expenses, org-scoped. A role limited to
    some branches sees only theirs: with no location_id, those branches together (the same
    figures as its Finance › Overview); another branch is refused (403, as check_location_access
    refuses everywhere)."""
    from backend.routers.reports import _allowed_for, _require_some
    from backend.services.auth import check_location_access
    from backend.services.finance_pnl import compute_pnl
    allow = await _allowed_for(db, current)
    _require_some(allow)
    await check_location_access(db, current, location_id)
    scope = location_id or (None if allow is None else sorted(allow))
    out = await compute_pnl(db, current.org_id, date_from, date_to, scope)
    return {**out, "location_name": await _branch_names(db, current.org_id, scope)}


async def _branch_names(db, org_id: str, scope) -> Optional[str]:
    """The branch (or branches) figures are narrowed to, by name; None for the whole shop."""
    if not scope:
        return None
    ids = [scope] if isinstance(scope, str) else list(scope)
    return ", ".join((await db.execute(select(Location.name).where(
        Location.org_id == org_id, Location.id.in_(ids)).order_by(Location.name))).scalars()) or None


@router.get("/reports/summary")
async def finance_summary(
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),
):
    # Revenue, what's owed and expenses as every report defines them (services/revenue)
    from backend.routers.reports import _allowed_for, _require_some
    from backend.services import revenue as money_rules
    oid = current.org_id
    # SEC-04: a location-limited role sees its own branches' figures only ("selected" with no
    # branch ticked = none, a 403)
    allow = await _allowed_for(db, current)
    _require_some(allow)
    # one set of statements whatever the number of branches: the revenue helpers take a list of
    # branches and sum them in the database (it was ~30 statements per branch)
    # one branch on request, as on /pnl (another branch than the role's own is a 403)
    from backend.services.auth import check_location_access
    await check_location_access(db, current, location_id)
    locs = [location_id] if location_id else None if allow is None else sorted(allow)
    dropped = await money_rules.dropped_keys(db, oid)
    every_job: dict = {}      # each earned job's figures (all time per job): this month's reuse them
    total_revenue = (await money_rules.net_sales(db, oid, None, None, locs, dropped=dropped,
                                                 jobs=every_job))["revenue"]
    total_outstanding = await money_rules.receivables(db, oid, locs, dropped=dropped)
    total_expenses, _fees, unconverted = await money_rules.spending(db, oid, locations=locs)
    iq = select(func.count()).select_from(Invoice).where(Invoice.org_id == oid)
    if locs is not None:
        iq = iq.where(Invoice.order_id.in_(select(Order.id).where(Order.org_id == oid, Order.location_id.in_(locs))))
    invoice_count = (await db.execute(iq)).scalar() or 0
    # QA 12-13 bug 21: profit is the Profit & loss figure (net revenue − cost of parts − operating
    # expenses − processing fees) for a stated period, this month so far on the shop's calendar,
    # not all-time sales minus all-time expenses with no cost of parts.
    profit, period = await _month_profit(db, oid, locs, dropped, every_job)
    out = {
        "total_revenue": q2(total_revenue),
        "total_outstanding": q2(total_outstanding),
        "total_expenses": q2(total_expenses),
        "invoice_count": invoice_count,
        # spending from a cashbox in a currency with no exchange rate, left out of the figures
        "unconverted": unconverted,
        "location_name": await _branch_names(db, oid, locs),
    }
    # Profit = revenue − cost − expenses, so it gives the cost of parts away: a finance role without
    # the "see profit" right gets the revenue/owed/expense lines but not the profit figure.
    from backend.services.auth import has_perm
    if await has_perm(db, current, "can_see_profit"):
        out["profit_before_tax"] = profit
        out["profit_period"] = period
        out["gross_profit"] = profit     # the old key, kept for older screens: the same P&L figure
    return out


async def _month_profit(db, oid: str, locs: Optional[list], dropped: set, every_job: dict) -> tuple:
    """(profit before tax, {date_from, date_to}) for this month so far: the P&L's money lines
    (services/finance_pnl.pnl_core, the same function /pnl uses), without the P&L's extras.
    A role limited to branches gets those branches' P&L: their sales and cost of parts less the
    expenses and fees that belong to them. The clock is the one /pnl reads for the same request:
    one branch's own clock (as /pnl?location_id=), else the shop's. `every_job`: the figures of
    every job earned so far (net_sales(jobs=) of all time); a job's figures don't depend on the
    period, so this month's jobs are picked from them instead of being worked out again."""
    from backend.services.finance_pnl import pnl_core
    from backend.services.revenue import earned_jobs_query
    tz = await shop_tzname(db, oid, locs[0] if locs and len(locs) == 1 else None)
    today = today_in(tz)
    d0, d1 = today.replace(day=1).isoformat(), today.isoformat()
    df, dt = report_edge(d0, tz, end=False), report_edge(d1, tz, end=True)
    month = (await db.execute(await earned_jobs_query(db, oid, df, dt, locs, cols=(Order.id,),
                                                      include_dropped=True, dropped=dropped))).scalars().all()
    earned = {j: every_job[j] for j in month if j in every_job}
    if len(earned) != len(month):      # a job earned between the two reads: work them all out afresh
        earned = None
    core = await pnl_core(db, oid, df, dt, tz, locs, dropped=dropped, earned=earned)
    return q2(core["net_profit"]), {"date_from": d0, "date_to": d1}


# ── 144bk: accountant export ──────────────────────────────────────────
@router.get("/export/accountant.csv")
async def accountant_export(
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_export_accountant")),
):
    """A clean CSV of the period's cash transactions (active only), so the owner hands the CPA one
    file instead of re-keying into QuickBooks. Default period = current month to today. Times are the
    shop's, and every amount is in the currency its row names."""
    import csv, io
    from backend.models import Transaction, Account, CashFlowItem
    from backend.routers.cash import _org_base_code, _sees_everything, account_actions
    base = await _org_base_code(db, current.org_id)
    everything = await _sees_everything(db, current)
    tz = await shop_tzname(db, current.org_id)
    today = today_in(tz)
    # The period is days on the shop's calendar (default: this month to today), as naive-UTC
    # instants for actual_date — the same rule as the P&L and every report, so the CPA's file for a
    # month holds exactly what those screens counted for it. expense_date is already a shop day.
    try:
        df = report_edge(date_from, tz, end=False) if date_from else day_start_utc(today.replace(day=1), tz)
        dt = report_edge(date_to, tz, end=True) if date_to else day_end_utc(today, tz) - timedelta(microseconds=1)
    except ValueError:
        raise HTTPException(400, "Invalid date range: expected YYYY-MM-DD")
    exp_from = date.fromisoformat(date_from[:10]) if date_from else today.replace(day=1)
    exp_to = date.fromisoformat(date_to[:10]) if date_to else today
    from backend.services import scoping
    rows = (await db.execute(scoping.scope_accounts(   # SEC-02 (re-review N3): only usable cashboxes
        select(Transaction, Account, CashFlowItem.name)
        .join(Account, Transaction.account_id == Account.id)
        .outerjoin(CashFlowItem, Transaction.cash_flow_item_id == CashFlowItem.id)
        .where(Transaction.org_id == current.org_id, Transaction.status != "deleted",
               Transaction.actual_date >= df, Transaction.actual_date <= dt)
        .order_by(Transaction.actual_date), db, Transaction.account_id))).all()
    # Combine cashbox transactions with business expenses (Expense model — rent/utilities that never
    # hit a cashbox but belong in the accountant pack), sorted by date.
    lines: list[tuple] = []
    for txn, acc, cat_name in rows:
        amt = float(txn.amount or 0)
        d0 = utc_to_wall(txn.actual_date, tz) if txn.actual_date else None
        # the Access tab: a balance hidden from this person isn't in their file either
        shown = txn.balance_after is not None and (everything or "balance" in account_actions(acc))
        lines.append((d0, [d0.strftime("%Y-%m-%d %H:%M") if d0 else "", acc.name or "", txn.txn_type or "",
                           cat_name or "", txn.comment or "", f"{amt:.2f}" if amt > 0 else "",
                           f"{abs(amt):.2f}" if amt < 0 else "",
                           f"{float(txn.balance_after):.2f}" if shown else "",
                           (acc.currency_code or base).upper()]))
    exps = (await db.execute(await _expense_scope(db, current, select(Expense).where(
        Expense.org_id == current.org_id, Expense.deleted_at.is_(None),
        Expense.expense_date >= exp_from, Expense.expense_date <= exp_to)))).scalars().all()
    for e in exps:
        ed = datetime.combine(e.expense_date, datetime.min.time()) if e.expense_date else None
        lines.append((ed, [e.expense_date.strftime("%Y-%m-%d") if e.expense_date else "", "(business expense)",
                           "expense", e.category or "", e.description or "", "", f"{float(e.amount or 0):.2f}", "", base.upper()]))
    lines.sort(key=lambda t: (t[0] is None, t[0]))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Account", "Type", "Category", "Comment", "Income", "Expense", "Balance after", "Currency"])
    for _d, cells in lines:
        w.writerow(safe_row(cells))
    buf.seek(0)
    from fastapi.responses import StreamingResponse
    fname = f"accountant_{exp_from.strftime('%Y%m%d')}_{exp_to.strftime('%Y%m%d')}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})
