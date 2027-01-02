"""Sales (over-the-counter POS) + Stocktake (count → variance → adjust)."""
import logging
import math
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import paging as _paging
from backend.db.database import get_db
from backend.models import (
    Employee,
    Part,
    Sale,
    SaleLine,
    StockItemBatch,
    StockLevel,
    StockMovement,
    Stocktake,
    StocktakeLine,
)
from backend.services import bin_picks, till
from backend.services.auth import assert_perm, get_current_employee, require_perm
from backend.services import product_codes, stock_layers, stock_locks, stock_places, stock_rows, valuation
from backend.services.currency import group_amount
from backend.services.numbering import next_number
from backend.services.money import MAX_MONEY, add_to_column, d2, dec, q2, q4
from backend.core.spreadsheet import MAX_IMPORT_ROWS, safe_row
from backend.services.dates import now_utc
from backend.services.money import Points, Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/sales", tags=["sales"])
st_router = APIRouter(prefix="/api/stocktake", tags=["stocktake"])
log = logging.getLogger("tekly.sales")


async def _can_override_reservation(db, current) -> bool:
    """144at — opt-in (default-deny) override: owner, or a role with can_override_reservation
    explicitly on, may consume stock reserved for a job. H-11: routed through has_perm so an owner
    carrying an explicit role (which never ticks this opt-in right) can still always take reserved
    goods, as Orderry allows."""
    from backend.services.auth import has_perm
    return await has_perm(db, current, "can_override_reservation")


# ─────────────────────────────── SALES ───────────────────────────────
class SaleLineIn(BaseModel):
    kind: Literal["product", "service", "custom"]
    ref_id: Optional[str] = None
    description: str = ""
    qty: Qty = 1
    unit_price: float = 0
    discount: float = 0  # pct
    serials: Optional[list[str]] = Field(None, max_length=500)   # ii144c: which units are sold
    bins: Optional[list[bin_picks.BinPick]] = Field(None, max_length=200)   # the bins the till showed; exactly these

    # Security phase 3: negative qty passed both stock guards and ADDED stock; negative prices
    # zeroed sales; >100% discounts made totals negative.
    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, v):
        if v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("unit_price")
    @classmethod
    def _price_non_negative(cls, v):
        if v < 0:
            raise ValueError("Price can't be negative")
        return v

    @field_validator("discount")
    @classmethod
    def _pct_range(cls, v):
        if not 0 <= v <= 100:
            raise ValueError("Discount must be between 0 and 100%")
        return v


class SalePaymentIn(BaseModel):
    """One part of a split payment: this much into this cashbox. A cash part may carry the cash
    handed over (more than the part gives change, from the cash part only)."""
    account_id: str = Field(min_length=1, max_length=64)
    amount: float = Field(gt=0, le=MAX_MONEY)
    cash_tendered: Optional[float] = Field(None, ge=0, le=MAX_MONEY)


class SaleIn(BaseModel):
    client_id: Optional[str] = None
    account_id: Optional[str] = None  # cashbox to take payment into
    payments: Optional[list[SalePaymentIn]] = Field(None, max_length=10)   # split payment: instead of account_id
    discount: float = 0               # whole-sale flat amount
    lines: list[SaleLineIn] = []
    coupon_code: Optional[str] = None     # 144bb — POS rewards
    gift_card_code: Optional[str] = None  # B5: a tender, not a discount
    redeem_points: Points = 0
    cash_tendered: Optional[float] = None   # B5: cash the customer handed over → change due
    expected_due: Optional[float] = None    # B5: what the Charge button showed; a different charge is refused
    approval_id: Optional[str] = Field(None, max_length=64)   # PR C1: a manager's PIN approval (POST /api/manager-approvals)
    location_id: Optional[str] = Field(None, max_length=64)   # the branch that sells; None = the seller's own

    @field_validator("discount", "redeem_points")
    @classmethod
    def _not_negative(cls, v):
        if v < 0:
            raise ValueError("Can't be negative")
        return v


async def _check_coupon(db, org_id, code, client_id, spend):
    """The coupon, or (status, message) saying why it can't be used. Reads only."""
    from backend.models import Coupon
    c = (await db.execute(select(Coupon).where(
        Coupon.org_id == org_id, Coupon.code == code.strip().upper()))).scalar_one_or_none()
    now = now_utc()
    if not c or not c.active:
        return None, (404, "Coupon not found or inactive")
    if c.client_id and c.client_id != client_id:
        return None, (403, "This coupon was issued to a different customer")
    if (c.starts_at and now < c.starts_at) or (c.ends_at and now > c.ends_at):
        return None, (400, "Coupon is not valid at this time")
    if c.max_uses and c.uses >= c.max_uses:
        return None, (400, "Coupon usage limit reached")
    if spend < c.min_total:
        return None, (400, f"Order total below coupon minimum ({group_amount(c.min_total)})")
    return c, None


async def _check_gift_card(db, org_id, code, actor_id=None):
    """PR C1: one indexed lookup by the code's hash; misses with a full code are rate limited."""
    from backend.services import giftcards
    g = await giftcards.find(db, org_id, code, actor_id=actor_id)
    if not g or not g.active:
        return None, (404, "Gift card not found or inactive")
    if g.expires_at and g.expires_at < now_utc():
        return None, (400, "Gift card has expired")
    return g, None


async def _price_sale(db, org_id, data: SaleIn, *, location_id, sale: Optional[Sale] = None,
                      actor_id: Optional[str] = None) -> dict:
    """B5 — the one way a counter sale is priced, shared by the quote and the charge so the Charge
    button always shows what is saved. Order: line discounts → whole-sale discount → coupon →
    loyalty points → line tax on what is left (the tax engine, doc family tickets_sales) → the
    gift card pays part of the total, like cash would.

    sale=None is the quote: a dry run that writes nothing and reports a bad code in `problems`
    (priced without it). With a sale it is the charge: a bad code is refused, and the coupon use,
    gift-card spend and loyalty points are taken (guarded, ref_type='sale')."""
    from backend.models import Coupon, GiftCard, GiftCardLedger, LoyaltyLedger, Organisation, Service
    from backend.services.tax import resolve_taxes
    rnd = await till.rounder(db, org_id)      # whole units in a currency without cents
    problems: dict = {}
    status: dict = {}
    gift_card_row = None

    def refuse(field, err):
        if sale is not None:
            raise HTTPException(*err)
        problems[field], status[field] = err[1], err[0]

    nets = [rnd(li.unit_price * li.qty * (1 - (li.discount or 0) / 100)) for li in data.lines]
    gross = rnd(sum(nets))
    discount = rnd(min(data.discount or 0, gross))
    remaining = gross - discount

    coupon = 0.0
    if data.coupon_code and data.coupon_code.strip():
        # The coupon applies after the sale discount, so its minimum spend is checked on that amount.
        c, err = await _check_coupon(db, org_id, data.coupon_code, data.client_id, remaining)
        if err:
            refuse("coupon", err)
        else:
            # QA 2026-10-31 B: the percentage is of what's left after the sale discount.
            from backend.services.coupons import coupon_amount
            coupon = rnd(coupon_amount(c.kind, c.value, remaining))
            if sale is not None:
                # guarded atomic increment: refuse if a concurrent redemption hit max_uses meanwhile
                res = await db.execute(sa_update(Coupon)
                    .where(Coupon.id == c.id, or_(Coupon.max_uses.is_(None), Coupon.max_uses == 0,   # 0 = unlimited
                                               Coupon.uses < Coupon.max_uses))
                    .values(uses=Coupon.uses + 1))
                if res.rowcount == 0:
                    raise HTTPException(400, "Coupon usage limit reached")
                sale.coupon_id = c.id
            remaining -= coupon

    loyalty = 0.0
    if data.redeem_points and data.redeem_points > 0:
        org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one()
        if not data.client_id:
            refuse("loyalty", (400, "Select a customer to redeem points"))
        elif org.loyalty_point_value <= 0:
            refuse("loyalty", (400, "Loyalty redemption is not configured"))
        else:
            # (the charge holds the customer's row by now, so two sales can't both spend the same points)
            bal = float((await db.execute(select(func.coalesce(func.sum(LoyaltyLedger.points), 0.0)).where(
                LoyaltyLedger.org_id == org_id, LoyaltyLedger.client_id == data.client_id))).scalar_one())
            if data.redeem_points > bal:
                refuse("loyalty", (400, f"Customer has only {bal:.0f} points"))
            else:
                # 144bc — cap the value at what's still owed so points past the bill aren't burned.
                loyalty = rnd(data.redeem_points * org.loyalty_point_value)
                used_points = data.redeem_points
                if loyalty > remaining:
                    loyalty = rnd(max(remaining, 0))
                    used_points = q2(loyalty / org.loyalty_point_value)
                if sale is not None and used_points > 0:
                    db.add(LoyaltyLedger(org_id=org_id, client_id=data.client_id, points=-used_points,
                                         ref_type="sale", ref_id=sale.id, note=f"Redeemed on {sale.sale_number}"))
                remaining -= loyalty

    # Line tax on each line's share of what is left after the discounts.
    after = rnd(max(remaining, 0))
    share = after / gross if gross else 0.0
    cats: dict = {}
    pids = [li.ref_id for li in data.lines if li.kind == "product" and li.ref_id]
    sids = [li.ref_id for li in data.lines if li.kind == "service" and li.ref_id]
    if pids:
        cats.update(dict((await db.execute(select(Part.id, Part.category_id).where(
            Part.org_id == org_id, Part.id.in_(pids)))).all()))
    if sids:
        cats.update(dict((await db.execute(select(Service.id, Service.category_id).where(
            Service.org_id == org_id, Service.id.in_(sids)))).all()))
    taxes: dict = {}
    added = included = 0.0
    for li, net in zip(data.lines, nets):
        res = await resolve_taxes(db, org_id, doc_family="tickets_sales", net_amount=q2(net * share),
                                  item_type=li.kind, item_id=li.ref_id, category_id=cats.get(li.ref_id),
                                  location_id=location_id)
        for t in res["taxes"]:
            t["amount"] = rnd(t["amount"])
            row = taxes.setdefault((t["name"], t["rate"], t["mode"]),
                                   {"name": t["name"], "rate": t["rate"], "mode": t["mode"], "amount": 0.0})
            row["amount"] = q2(row["amount"] + t["amount"])
            if t["mode"] == "included":
                included += t["amount"]
            else:
                added += t["amount"]
    total = rnd(after + added)

    gift = 0.0
    if data.gift_card_code and data.gift_card_code.strip():
        g, err = await _check_gift_card(db, org_id, data.gift_card_code, actor_id)
        if err:
            refuse("gift_card", err)
        else:
            gift_card_row = g
            # Decimal: compared/written against the (Numeric) balance, reported as a float.
            gift_amt = d2(min(dec(g.balance or 0), max(dec(total), dec(0))))
            gift = float(gift_amt)
            if sale is not None and gift_amt > 0:
                # 144bc — guarded atomic decrement: never drive the balance negative.
                res = await db.execute(sa_update(GiftCard)
                    .where(GiftCard.id == g.id, GiftCard.balance >= gift_amt)
                    .values(balance=GiftCard.balance - gift_amt)
                    .execution_options(synchronize_session=False))
                if res.rowcount == 0:
                    raise HTTPException(409, "Gift card balance changed — please retry")
                db.add(GiftCardLedger(org_id=org_id, gift_card_id=g.id, amount=-gift_amt,
                                      ref_type="sale", ref_id=sale.id, note=f"Paid on {sale.sale_number}"))
    due = q2(total - gift)
    tendered = data.cash_tendered
    return {
        "subtotal": gross, "discount": discount, "coupon": coupon, "loyalty": loyalty,
        "discount_total": q2(discount + coupon + loyalty),
        "taxes": list(taxes.values()), "tax_total": q2(added), "tax_included": q2(included),
        "total": total, "gift_card": gift, "due": due,
        "cash_tendered": tendered, "change_due": q2(max(tendered - due, 0)) if tendered is not None else None,
        "problems": problems, "_status": status, "_gift_card": gift_card_row,
    }


async def sale_gift_card_paid(db, sale_id: str) -> float:
    """What gift cards paid towards a sale (their 'sale' ledger legs)."""
    from backend.models import GiftCardLedger
    return q2(-float((await db.execute(select(func.coalesce(func.sum(GiftCardLedger.amount), 0.0)).where(
        GiftCardLedger.ref_type == "sale", GiftCardLedger.ref_id == sale_id))).scalar_one()))


async def sale_amount_due(db, sale: Sale) -> float:
    """What is still to collect on a sale: nothing once paid, else the total less the gift card."""
    if sale.paid or sale.voided_at:
        return 0.0
    return q2(max(float(sale.total or 0) - await sale_gift_card_paid(db, sale.id), 0))


async def sale_payments(db, sale: Sale) -> list[dict]:
    """How a sale was paid, one row per cashbox in the order taken (its takings legs), with what
    has gone back to that cashbox since (till returns and card reader refunds) and what still can.
    A single-method sale has one row; a split payment one per method."""
    from backend.models import Account, ClientReturn, Refund, Transaction
    legs = (await db.execute(
        select(Transaction.account_id, Transaction.txn_type, Transaction.amount, Account.name, Account.payment_option, Account.active)
        .join(Account, Account.id == Transaction.account_id)
        .where(Transaction.org_id == sale.org_id, Transaction.ref_type == "sale", Transaction.ref_id == sale.id,
               Transaction.txn_type.in_(("income", "expense")),
               func.coalesce(Transaction.status, "active") != "deleted")
        .order_by(Transaction.created_at, Transaction.id))).all()
    out: dict[str, dict] = {}
    for aid, kind, amount, name, opt, active in legs:
        row = out.setdefault(aid, {"account_id": aid, "account_name": name, "payment_option": opt or "cash",
                                   "amount": 0.0, "refunded": 0.0, "closed": not active})
        if kind == "income":
            row["amount"] += float(amount or 0)
        else:                                    # a card reader refund of this sale
            row["refunded"] += abs(float(amount or 0))
    instead = 0.0                                # given back out of a cashbox that stood in for a closed one
    for aid, back in (await db.execute(
            select(Refund.account_id, func.coalesce(func.sum(Refund.amount), 0.0))
            .join(ClientReturn, Refund.return_id == ClientReturn.id)
            .where(ClientReturn.sale_id == sale.id, Refund.voided_at.is_(None))
            .group_by(Refund.account_id))).all():
        if aid in out:
            out[aid]["refunded"] += float(back or 0)
        else:
            instead += float(back or 0)
    rows = [r for r in out.values() if r["amount"] > 0]
    if len(rows) > 1:
        for r in rows:
            over = max(r["refunded"] - r["amount"], 0)
            r["refunded"] -= over
            instead += over
        for r in sorted(rows, key=lambda r: not r["closed"]):
            part = min(instead, max(r["amount"] - r["refunded"], 0))
            r["refunded"] += part
            instead -= part
    for r in rows:
        r["amount"], r["refunded"] = q2(r["amount"]), q2(r["refunded"])
        r["room"] = q2(max(r["amount"] - r["refunded"], 0))
    return rows


async def _cash_tender_only(db: AsyncSession, org_id: str, account_id: str) -> None:
    """Cash received (and the change worked out from it) belongs to a cash payment only.

    QA L17: the split path refused "Cash received" on a card line, but one card cashbox took it and
    told the cashier to hand back change the card terminal never gave."""
    from backend.models import Account
    from backend.services import refunds
    acc = (await db.execute(select(Account).where(
        Account.id == account_id, Account.org_id == org_id))).scalar_one_or_none()
    if acc is not None and refunds.tender_of(acc) != "cash":
        raise HTTPException(400, f"Cash received can only be entered on a cash payment, not on “{acc.name}”.")


async def _check_payments(db, current, payments: list, due: float, location_id: str | None = None) -> tuple[list, float]:
    """Split payment, checked before anything is written: each part's cashbox is this shop's, one
    this role may use, in this branch (or company-wide) and held in the shop's currency; cash
    handed over only on a cash part (its change comes from that part alone); and the parts add up
    to exactly what is due. Returns [(account, amount)] and the change to give."""
    from backend.models import Account
    from backend.routers.cash import _org_base_code, assert_account_in_location
    from backend.services import refunds, scoping
    base = (await _org_base_code(db, current.org_id)).upper()
    parts, change = [], 0.0
    seen: set[str] = set()
    for p in payments:
        # QA L8: one line per cashbox. Two lines on the same one would post two takings legs and,
        # with cash, two separate change sums for one drawer.
        if p.account_id in seen:
            raise HTTPException(400, "The same cashbox is chosen twice. Put that amount on one line.")
        seen.add(p.account_id)
        acc = (await db.execute(select(Account).where(
            Account.id == p.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
        if acc is None:
            raise HTTPException(404, "Cashbox not found")
        scoping.assert_account_allowed(db, acc.id)
        assert_account_in_location(acc, location_id)      # H-56: this branch's (or a shared) cashbox
        if acc.currency_code and acc.currency_code.upper() != base:
            raise HTTPException(422, f"“{acc.name}” holds {acc.currency_code}, but this sale is in {base}. "
                                     f"Take the payment into a {base} account.")
        amount = q2(p.amount)
        if p.cash_tendered is not None:
            if refunds.tender_of(acc) != "cash":
                raise HTTPException(400, f"Cash received can only be entered on a cash payment, not on “{acc.name}”.")
            if p.cash_tendered + 0.005 < amount:
                raise HTTPException(400, f"Cash received ({group_amount(p.cash_tendered)}) is less than the "
                                         f"{group_amount(amount)} paid in cash.")
            change += p.cash_tendered - amount
        parts.append((acc, amount))
    total = q2(sum(a for _, a in parts))
    if abs(total - due) > 0.005:
        raise HTTPException(400, f"The payments add up to {group_amount(total)}, but {group_amount(due)} is due. Make them match.")
    return parts, q2(change)


async def _post_payments(db, current, sale: Sale, parts: list) -> None:
    """Each part of a split payment into its own cashbox (signed ledger legs linked to the sale)."""
    from backend.routers.cash import post_processing_fee, post_transaction
    for acc, amount in parts:
        await post_transaction(db, current.org_id, acc.id, "income", amount, comment=f"Sale {sale.sale_number}",
                               ref_type="sale", ref_id=sale.id, employee_id=current.id)
        # QA M4: a card's processing fee, as job payments and card readers already book it
        await post_processing_fee(db, current.org_id, acc, amount, ref_type="sale", ref_id=sale.id,
                                  number=sale.sale_number, actor_id=current.id)
    sale.account_id = parts[0][0].id      # the first part stands for the sale where one account is shown


def _paid_by_words(pays: list) -> str:
    return ", ".join(f"{p['account_name']} {group_amount(p['amount'])}" for p in pays)


async def _sale_location(db, current, wanted: Optional[str] = None) -> str:
    """The branch a sale is made in (sales.location_id is NOT NULL): services/till.selling_branch."""
    return await till.selling_branch(db, current, wanted)


async def _check_sold(db, org_id: str, data: SaleIn) -> None:
    """The customer and every catalog item are this shop's, and still sold. Checked before anything is
    written: a made-up id ended in a server error, or in a line nobody can trace."""
    from backend.models import Client, Service
    if data.client_id and (await db.execute(select(Client.id).where(
            Client.id == data.client_id, Client.org_id == org_id))).scalar_one_or_none() is None:
        raise HTTPException(404, "Customer not found")
    if any(li.kind == "custom" and li.ref_id for li in data.lines):
        raise HTTPException(422, "A line written by hand can't point at a catalog item.")
    for kind, model in (("product", Part), ("service", Service)):
        ids = {li.ref_id for li in data.lines if li.kind == kind and li.ref_id}
        known = {i: (name, active) for i, name, active in (await db.execute(select(
            model.id, model.name, model.active).where(model.org_id == org_id, model.id.in_(ids)))).all()} if ids else {}
        for li in data.lines:
            if li.kind != kind or not li.ref_id:
                continue
            if li.ref_id not in known:
                raise HTTPException(404, f"{kind.capitalize()} not found: {li.description}")
            if known[li.ref_id][1] is False:
                raise HTTPException(409, f"“{known[li.ref_id][0]}” is archived and no longer sold. Take it off the sale.")


@router.get("/till")
async def open_till(
    location_id: Optional[str] = None,
    today_at: Optional[str] = Query(None, max_length=64),   # the branch the page's lists are on; "" = all
    for_sale: Optional[str] = Query(None, max_length=64),   # the payment of a saved sale: its own branch, open or not
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """What the counter needs to start: the branch that sells, the cashboxes it may take money into
    (the first one is the one to offer), and for those who may see it, what was sold today."""
    from backend.services.auth import has_perm
    places = await till.branches(db, current)
    wanted = location_id if location_id in {x.id for x in places} else None     # a branch picked long ago may be gone
    loc = (await _load_sale(db, current, for_sale)).location_id if for_sale else await _sale_location(db, current, wanted)
    pay = await has_perm(db, current, "can_take_payments")
    boxes = await till.cashboxes(db, current, loc) if pay else []
    return {"location": {"id": loc, "name": next((x.name for x in places if x.id == loc), "")},
            "branches": [{"id": x.id, "name": x.name} for x in places],
            "not_here": None if for_sale else await till.cant_sell_at(db, current, location_id, places),
            "accounts": boxes, "account_id": boxes[0]["id"] if boxes else None, "take_payments": pay,
            "services": await has_perm(db, current, "can_sell_services"),
            "today": await till.today(db, current, (today_at or None) if today_at is not None else location_id)}


@router.get("/items")
async def till_items(
    q: str = Query("", max_length=200),
    kind: Optional[Literal["product", "service"]] = None,
    category_id: Optional[str] = None,
    ids: Optional[str] = Query(None, max_length=8000),
    location_id: Optional[str] = None,
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(24),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """Products (each variant by itself) and services to ring up, at the till's price and with the
    stock of the branch that sells."""
    loc = await _sale_location(db, current, location_id)
    return await till.items(db, current, loc, kind=kind, q=q, category_id=category_id, skip=skip,
                            ids=[x for x in ids.split(",") if x][:200] if ids is not None else None, limit=_paging.clamp(limit))


@router.get("/items/photos")
async def item_photos(
    ids: str = Query(max_length=8000),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """The photos of a page of tiles, sharper than the list's own; asked for after the list is shown."""
    return {"photos": await till.tile_photos(db, current.org_id, [x for x in ids.split(",") if x][:100])}


@router.get("/items/{item_id}/photo")
async def item_photo(
    item_id: str = Path(max_length=64),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """A product's whole photo, for the picture card: the list only carries a small one."""
    photo = (await db.execute(select(Part.image_data).where(
        Part.id == item_id, Part.org_id == current.org_id))).scalar_one_or_none()
    if not photo:
        raise HTTPException(404, "This product has no photo")
    return {"image_data": photo}


@router.post("/sent/{key}")
async def sale_sent(
    key: str = Path(max_length=80),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """After a lost reply: did this person's sale with this Idempotency-Key go through? If it didn't, it
    never will: the key is given up, so the cart can safely be charged again with another one."""
    return await till.sent(db, current, key)


@router.post("/quote")
async def quote_sale(
    data: SaleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """B5 — price the cart exactly as a charge would save it, without saving anything. The POS
    calls this on every cart or tender change and shows its `due` on the Charge button."""
    loc = await _sale_location(db, current, data.location_id)
    out = await _price_sale(db, current.org_id, data, location_id=loc, actor_id=current.id)
    out["list_prices"] = await till.line_prices(db, current.org_id, loc, data.lines)
    out.pop("_status")
    out.pop("_gift_card")
    # PR C1: over the seller's limit the quote says so (it never refuses: it is a dry run), so the
    # till can ask for a manager's PIN when Charge is pressed. Within the limit: no `approval` key.
    from backend.services import till_rights
    try:
        chk = await till_rights.check_sale(db, current, data, loc)
    except HTTPException as e:
        out["approval"] = {"needed": True, "denied": True, **(e.detail if isinstance(e.detail, dict) else {})}
    else:
        if chk.needs:
            out["approval"] = {"needed": True, "message": chk.message, "action": chk.action,
                               "requested_pct": chk.requested_pct, "max_pct": chk.max_pct,
                               "fingerprint": chk.fingerprint}
    await db.rollback()
    return out


@router.get("/lookup")
async def lookup_code(
    code: str,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """F1 scan-to-cart: every active product whose SKU, barcode, internal code or MPN equals the
    scanned code (case-insensitive), else the product a serial number belongs to. One match goes
    straight into the cart; several let the cashier pick."""
    from backend.services import scan_codes
    raw = (code or "").strip()
    scan = scan_codes.parse(raw)        # ii144b: AIM prefix stripped, GS1 label read
    code = scan.text
    if not code:
        raise HTTPException(422, "Scan or type a code")
    low = code.lower()
    fields = {"sku": Part.sku, "barcode": Part.barcode, "code": Part.code}
    mpn_col = getattr(Part, "mpn", None)          # A3 adds Part.mpn; match it once it exists
    if mpn_col is not None:
        fields["mpn"] = mpn_col
    base = select(Part).where(Part.org_id == current.org_id, Part.active == True)  # noqa: E712
    extra = product_codes.barcode_part_ids(current.org_id, raw)      # extra barcodes, any GTIN form
    parts = (await db.execute(base.where(or_(*[func.lower(c) == low for c in fields.values()], Part.id.in_(extra)))
                              .order_by(Part.name).limit(20))).scalars().all()
    matched = {p.id: next((k for k in fields if (getattr(p, k, None) or "").lower() == low), "barcode") for p in parts}
    unit_serial = None
    if not parts:
        from backend.models import SerializedItem
        from backend.services.serial_intake import matches as _sn_matches
        si = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == current.org_id,
            or_(*[_sn_matches(SerializedItem.serial_number, t) for t in (scan.serial, scan.clean) if t])
        ))).scalars().first()      # the GS1 (21) serial, or the code exactly as scanned
        if si:
            parts = (await db.execute(base.where(Part.id == si.part_id))).scalars().all()
            matched = {p.id: "serial" for p in parts}
            unit_serial = si.serial_number
    loc_id = await _sale_location(db, current, location_id)
    items = [{**row, "matched_on": matched.get(row["id"]),
              # QA F2: a serialized product needs its unit's serial at the till; a scanned IMEI already says which
              "serial": unit_serial if matched.get(row["id"]) == "serial" else None}
             for row in await till.product_rows(db, current.org_id, list(parts), loc_id)]
    sale = None
    if not items:
        from backend.services import scoping
        from backend.services.auth import has_perm
        from backend.models import Service
        if await has_perm(db, current, "can_sell_services"):
            found = (await db.execute(select(Service).where(
                Service.org_id == current.org_id, Service.active == True,  # noqa: E712
                func.lower(Service.barcode) == low).order_by(Service.name).limit(20))).scalars().all()
            items = [{**r, "matched_on": "barcode"} for r in await till.service_rows(db, current.org_id, list(found), loc_id)]
        if not items:       # the code printed on a receipt: open that sale
            q = scoping.scope_sales(select(Sale).where(
                Sale.org_id == current.org_id, or_(func.lower(Sale.sale_number) == low, Sale.id == code)),
                await scoping.role_for(db, current))
            hit = (await db.execute(q)).scalars().first()
            sale = {"id": hit.id, "sale_number": hit.sale_number} if hit else None
    return {"code": code, "items": items, "sale": sale}


@router.get("")
async def list_sales(
    location_id: Optional[str] = None,        # build 138: scope sales to a branch
    q: str = Query("", max_length=200),
    date_from: Optional[str] = None,          # YYYY-MM-DD on the shop's clock
    date_to: Optional[str] = None,
    status: Optional[Literal["live", "paid", "unpaid", "refunded", "deleted"]] = None,
    seller_id: Optional[str] = None,
    account_id: Optional[str] = None,
    client_id: Optional[str] = None,
    skip: int = _paging.skip_query(),
    limit: int = _paging.limit_query(50),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """Sales, newest first. `summary` counts the same filters without the status, so the numbers over
    the list hold still while one of them is picked. SEC-06: only the role's branches."""
    limit = _paging.clamp(limit)
    every = await till.sales_query(db, current, location_id=location_id, q=q, date_from=date_from, date_to=date_to,
                                   seller_id=seller_id, account_id=account_id, client_id=client_id)
    sel = every.where(till.status_cond(status, current.org_id)) if status else every
    total = (await db.execute(select(func.count()).select_from(sel.subquery()))).scalar() or 0
    rows = (await db.execute(sel.order_by(Sale.created_at.desc(), Sale.id).offset(skip).limit(limit))).scalars().all()
    from backend.services import scoping
    mine = scoping.scope_sales(select(Sale.seller_id).where(Sale.org_id == current.org_id), await scoping.role_for(db, current))
    people = (await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == current.org_id, Employee.id.in_(mine)).order_by(Employee.name, Employee.id))).all()
    return {"items": await till.sale_rows(db, current, list(rows)), "total": total, "skip": skip, "limit": limit,
            "summary": await till.summary(db, current, every), "sellers": [{"id": i, "name": n} for i, n in people]}


async def _refunded_by_sale(db, sale_ids: list) -> dict:
    """Per sale, what has gone back to the customer (services/till.money_back)."""
    return await till.money_back(db, sale_ids) if sale_ids else {}


async def _lock_sale_accounts(db, sale, *chosen) -> None:
    """Lock the cashboxes this sale was paid into, and the ones chosen now, before anything else of it
    moves (the order: cash.lock_accounts)."""
    from backend.models import Transaction
    from backend.routers.cash import lock_accounts
    paid = (await db.execute(select(Transaction.account_id).where(
        Transaction.org_id == sale.org_id, Transaction.ref_type == "sale", Transaction.ref_id == sale.id))).scalars().all()
    await lock_accounts(db, sale.org_id, [*paid, *chosen])


async def _sale_takings(db, current, sale) -> list:
    """Deleting a paid sale hands its money back, so it takes what a refund takes: the right for each
    cashbox it was paid into, and an open drawer for cash. Returns [(open drawer, amount)] for cash
    an earlier drawer took: that drawer is counted and closed, so the cash comes out of today's
    (or its count would read short). A drawer that took it itself just loses the sale's row."""
    from backend.models import Account, Transaction
    from backend.routers.cash import open_drawer_shift
    from backend.services import refunds
    per: dict = {}
    for t in (await db.execute(select(Transaction).where(
            Transaction.org_id == current.org_id, Transaction.ref_type == "sale", Transaction.ref_id == sale.id,
            func.coalesce(Transaction.status, "active") != "deleted"))).scalars().all():
        per.setdefault(t.account_id, []).append((t.shift_id, float(t.amount or 0)))
    out = []
    for acc in (await db.execute(select(Account).where(
            Account.org_id == current.org_id, Account.id.in_(list(per))).order_by(Account.id))).scalars().all():
        if q2(sum(a for _, a in per[acc.id])) <= 0:
            continue
        await refunds.assert_refund_right(db, current, acc)
        await refunds.require_drawer(db, current.org_id, acc, sale.location_id)
        shift = await open_drawer_shift(db, current.org_id, acc)
        earlier = q2(sum(a for s, a in per[acc.id] if s != shift))
        if shift and earlier > 0:
            out.append((shift, earlier))
    return out


@router.delete("/{sale_id}")
async def delete_sale(
    sale_id: str,
    reason: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_sales")),
):
    """Void a counter sale. The sale stays on record (struck through) and everything it did is
    put back: products return to the shelf and to the FIFO cost layers they came from, holds
    taken from other jobs are restored, the coupon use / gift-card spend / loyalty points come
    back, and the takings leave the cashbox."""
    from backend.models import CashDrawerMovement, Coupon, GiftCard, GiftCardLedger, LoyaltyLedger, StockReservation
    sale = (await db.execute(select(Sale).where(
        Sale.id == sale_id, Sale.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not sale:
        raise HTTPException(404, "Sale not found")
    await _assert_sale_location(db, current, sale)
    if sale.voided_at:
        raise HTTPException(409, "This sale was already deleted")
    # F2: voiding only reverses the books; money taken on a card reader must go back to the card first.
    from backend.services.terminal import open_sale_charge, unrefunded_sale_card_payment
    if await open_sale_charge(db, sale.id):   # review M6
        raise HTTPException(409, "A card reader is still waiting for this sale's payment. "
                                 "Cancel that charge first, then delete the sale.")
    if await unrefunded_sale_card_payment(db, sale.id) > 0:
        raise HTTPException(409, "This sale was paid on a card reader. Refund the card payment first "
                                 "(Recent sales › Card reader payments), then delete the sale.")
    reason = (reason or "Deleted").strip()[:300]
    # QA F2: claim the void before anything moves. A double click read the sale as not voided in
    # both requests (FOR UPDATE is a no-op on SQLite; the session's copy can be stale on Postgres)
    # and put the stock and the takings back twice.
    won = await db.execute(sa_update(Sale).where(Sale.id == sale.id, Sale.voided_at.is_(None))
                           .values(voided_at=now_utc()).execution_options(synchronize_session=False))
    if won.rowcount != 1:
        raise HTTPException(409, "This sale was already deleted")
    await _lock_sale_accounts(db, sale)                   # before the stock goes back
    takings = await _sale_takings(db, current, sale)      # read after the claim: a payment taken just before counts

    lines = (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale.id))).scalars().all()
    if any(_returned(ln) > 0 for ln in lines):   # B5: the return already put stock and money back
        raise HTTPException(409, "Items from this sale were returned, so it can't be deleted.")
    await stock_locks.hold(db, [(ln.ref_id, sale.location_id) for ln in lines if ln.kind == "product"])
    for ln in lines:
        if ln.kind != "product" or not ln.ref_id or not await shelf_took(db, ln):
            continue
        draws = ln.stock_draws or {}
        # ii144c: back into the bins it came from (a deleted bin's goes to the default bin)
        landed = await stock_rows.landing(db, current.org_id, sale.location_id,
                                          stock_rows.at_places(stock_rows.places_out(draws).items())
                                          or [(None, ln.qty)])
        for t in landed:
            b, q = t
            row = await stock_rows.add(db, ln.ref_id, sale.location_id, q, bin_id=b, warehouse_id=t.warehouse_id)
            db.add(StockMovement(part_id=ln.ref_id, location_id=sale.location_id, bin_id=b, movement_type="return",
                                 warehouse_id=row.warehouse_id,
                                 qty=q, unit_cost=ln.cost_price or 0, ref_type="sale_void", ref_id=sale.id,
                                 created_by_id=current.id))
        # ii144c: the units this line sold go back in stock, with a passport line
        await _unsell_serials(db, current.org_id, draws.get("serials") or [], landed,
                              ref_type="sale_void", ref_id=sale.id, actor_id=current.id,
                              label=f"Sale {sale.sale_number or ''} deleted".replace("  ", " "))
        await _restore_layers(db, current.org_id, draws.get("layers") or [])
        for d in draws.get("holds") or []:
            hold = (await db.execute(select(StockReservation).where(
                StockReservation.id == d["hold_id"], StockReservation.org_id == current.org_id))).scalar_one_or_none()
            if hold:
                hold.qty = (hold.qty or 0) + d["qty"]
                hold.released = False
                await stock_rows.reserve(db, ln.ref_id, sale.location_id, d["qty"],
                                         ref_type="sale_void", ref_id=sale.id)

    if sale.coupon_id:
        await db.execute(sa_update(Coupon).where(Coupon.id == sale.coupon_id, Coupon.uses > 0)
                         .values(uses=Coupon.uses - 1))
    for g in (await db.execute(select(GiftCardLedger).where(
            GiftCardLedger.org_id == current.org_id, GiftCardLedger.ref_type == "sale",
            GiftCardLedger.ref_id == sale.id))).scalars().all():
        back = q2(-(g.amount or 0))
        if back > 0:
            await db.execute(sa_update(GiftCard).where(GiftCard.id == g.gift_card_id)
                             .values(balance=GiftCard.balance + d2(back))
                             .execution_options(synchronize_session=False))
            db.add(GiftCardLedger(org_id=current.org_id, gift_card_id=g.gift_card_id, amount=back,
                                  ref_type="sale_void", ref_id=sale.id, note=f"Sale {sale.sale_number} deleted"))
    for pts in (await db.execute(select(LoyaltyLedger).where(
            LoyaltyLedger.org_id == current.org_id, LoyaltyLedger.ref_type == "sale",
            LoyaltyLedger.ref_id == sale.id))).scalars().all():
        if (pts.points or 0) != 0:
            db.add(LoyaltyLedger(org_id=current.org_id, client_id=pts.client_id, points=-pts.points,
                                 ref_type="sale_void", ref_id=sale.id, note=f"Sale {sale.sale_number} deleted"))

    from backend.routers.cash import void_document_legs
    await void_document_legs(db, current.org_id, "sale", sale.id, reason, current.id)
    for shift_id, amount in takings:
        db.add(CashDrawerMovement(org_id=current.org_id, shift_id=shift_id, direction="out", amount=amount,
                                  note=f"Sale {sale.sale_number or ''} deleted".replace("  ", " "), created_by_id=current.id))
    sale.voided_at = now_utc()
    sale.voided_by_id = current.id
    sale.void_reason = reason
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="sale.delete",
                       entity_type="sale", entity_id=sale.id,
                       diff={"sale_number": sale.sale_number, "total": float(sale.total or 0), "reason": reason})
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "sale", sale.id, f"Sale {sale.sale_number} deleted: {reason}")
    # H-22 — a voided sale claws back the commission it paid the seller.
    from backend.services.payroll import CommissionEngine
    await CommissionEngine(db, current.org_id).reverse_for_sale(sale)
    await db.commit()
    return {"ok": True, "id": sale.id, "voided_at": sale.voided_at.isoformat()}


@router.post("", status_code=201)
async def create_sale(
    data: SaleIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """One warehouse per sale (the seller's location). Products deduct stock via
    the guarded UPDATE + FIFO cost layers, so COGS — and therefore the estimated
    profit (total − cost) — is exact. A double click on Charge with the same
    Idempotency-Key makes one sale and gets the first answer back."""
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "sales.create")
    if claim.replay is not None:
        return claim.replay
    try:
        result = await _create_sale(data, db, current)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def _create_sale(data: SaleIn, db: AsyncSession, current: Employee):
    if not data.lines:
        raise HTTPException(400, "A sale needs at least one line")
    if any(ln.kind == "service" for ln in data.lines):
        await assert_perm(db, current, "can_sell_services")
    loc_id = await _sale_location(db, current, data.location_id)
    await _check_sold(db, current.org_id, data)
    rnd = await till.rounder(db, current.org_id)
    # PR C1 (H3): discounts and prices against the list price and the seller's rights, before
    # anything is written. Within the limit nothing happens here; over it, a manager's approval for
    # this exact cart is used (once), else 403 needs_approval.
    from backend.services import till_rights
    chk = await till_rights.check_sale(db, current, data, loc_id)
    approval = None
    if chk.needs:
        approval = await till_rights.consume(db, current, approval_id=data.approval_id, fingerprint_=chk.fingerprint,
                                             actions=("sale.discount", "sale.price"),
                                             refuse=till_rights.needs_approval(chk))
    # B5: price it first, before anything is written: a bad code, a total that isn't the one on the
    # cashier's screen, or too little cash is refused with nothing saved.
    pre = await _price_sale(db, current.org_id, data, location_id=loc_id, actor_id=current.id)
    if pre["problems"]:
        field = next(iter(pre["problems"]))
        raise HTTPException(pre["_status"][field], pre["problems"][field])
    if data.expected_due is not None and abs(pre["due"] - data.expected_due) > 0.005:
        raise HTTPException(409, f"The total changed to {group_amount(pre['due'])}. Check the sale and charge again.")
    if data.account_id or data.payments:
        # QA 17 Dec 2026 (H2): putting money into a cashbox is "Take payments", not "create sales":
        # a role that only rings sales up could post a paid sale into any till through the API.
        await assert_perm(db, current, "can_take_payments")
    parts, split_change = None, None
    if data.payments:
        if data.account_id or data.cash_tendered is not None:
            raise HTTPException(422, "Send one account or a list of payments, not both.")
        parts, split_change = await _check_payments(db, current, data.payments, pre["due"], loc_id)
    if data.account_id and data.cash_tendered is not None:
        await _cash_tender_only(db, current.org_id, data.account_id)
    if data.account_id and data.cash_tendered is not None and data.cash_tendered + 0.005 < pre["due"]:
        raise HTTPException(400, f"Cash received ({group_amount(data.cash_tendered)}) is less than the "
                                 f"{group_amount(pre['due'])} due.")
    # Cashboxes, then the customer, then stock: see cash.lock_accounts. A job payment takes the cashbox
    # and then the customer's balance; the other way round here, the two waited for each other.
    from backend.routers.cash import lock_accounts
    await lock_accounts(db, current.org_id, [data.account_id, *(acc.id for acc, _ in parts or [])])
    if data.redeem_points and data.client_id:
        from backend.models import Client
        await db.execute(select(Client.id).where(Client.id == data.client_id, Client.org_id == current.org_id)
                         .with_for_update(key_share=True))
    sale = Sale(org_id=current.org_id, location_id=loc_id,
                sale_number=await next_number(db, current.org_id, "sale"), client_id=data.client_id,
                seller_id=current.id, account_id=data.account_id, discount=data.discount)
    db.add(sale)
    await db.flush()

    total = 0.0
    total_cost = 0.0
    from backend.services.tax import pos_line_tax
    sale_lines = []
    await stock_locks.hold(db, [(li.ref_id, loc_id) for li in data.lines if li.kind == "product"])
    for at, li in enumerate(data.lines):
        line_total = rnd(li.unit_price * li.qty * (1 - (li.discount or 0) / 100))
        cost = 0.0
        draws = None
        if li.kind == "product" and li.ref_id:
            part = (await db.execute(select(Part).where(
                Part.id == li.ref_id, Part.org_id == current.org_id))).scalar_one_or_none()
            if not part:
                raise HTTPException(404, f"Product not found: {li.description}")
            stock_rows.check_whole(part, li.qty)
        if li.kind == "product" and li.ref_id and not await stock_rows.tracked(db, part.id):
            draws = {"untracked": True}        # no quantity: nothing to check, draw or hand back later
            cost = q4(valuation.unit_cost(part) * li.qty)
        elif li.kind == "product" and li.ref_id:
            have, _held = await stock_rows.totals(db, li.ref_id, loc_id)
            if have < li.qty:
                raise HTTPException(409, f"Only {have:g} of '{part.name}' in this warehouse")
            # 144at — reservation lock: a counter sale can't take stock reserved for a job
            # unless the seller can override. order_id=None → no own holds; only free stock is sellable.
            from backend.services import reservations as _rsv
            _allow_ov = await _can_override_reservation(db, current)
            _g = await _rsv.guard_and_draw(
                db, org_id=current.org_id, part_id=li.ref_id, location_id=loc_id,
                order_id=None, qty=li.qty, actor_id=current.id, allow_override=_allow_ov,
                taken_label=f"sale {sale.sale_number or ''}".strip())
            if _g["blocked"] > 0:
                raise HTTPException(409, f"{_g['blocked']:g} of '{part.name}' are reserved for a job. "
                                         f"A manager with override permission must approve selling them.")
            draws = {"layers": [], "holds": [{"hold_id": o["hold_id"], "qty": o["qty"]}
                                             for o in _g["overrides"] if o.get("hold_id")]}
            # ii144c: the units sold (serialized products) come out of their own bins
            units = await _sell_units(db, current, sale, part, loc_id, li)
            per_bin: dict = {}
            for u in units:
                per_bin[u.bin_id] = per_bin.get(u.bin_id, 0) + 1
            taken = []
            try:      # guarded per-bin decrements: no bin goes negative under concurrency
                for b_id, n in per_bin.items():
                    taken += await stock_rows.draw(db, li.ref_id, loc_id, n, bin_id=b_id)
                rest = li.qty - len(units)
                picks = None if units else await bin_picks.settle(
                    db, current.org_id, part, bin_picks.merged(li.bins, None, li.qty), loc_id, li.qty,
                    spare=bin_picks.chosen_in(data.lines[at + 1:], part.id))
                if picks:
                    taken += await bin_picks.draw(db, current.org_id, part, loc_id, picks)
                elif rest > 1e-9:
                    taken += await stock_rows.draw(db, li.ref_id, loc_id, rest)
            except stock_rows.NotEnoughStock:
                raise HTTPException(409, "Stock changed during the sale — please retry")
            await stock_rows.note_places(db, draws, loc_id, taken)
            if units:
                draws["serials"] = [u.id for u in units]
            # QA F2: cost from this location's layers (each sold unit's own layer first); units no layer
            # covers are valued at the average. The old org-wide draw emptied another branch's layers,
            # and when the layers fell short it had already drawn them before giving up (COGS at average).
            from backend.services.stock_writeoff import consume_layers
            taken_layers: list = []
            spent = 0.0
            for u in units:
                spent += await consume_layers(db, part=part, location_id=loc_id, qty=1,
                                              batch_id=u.batch_id, taken=taken_layers)
            if li.qty - len(units) > 1e-9:
                spent += await consume_layers(db, part=part, location_id=loc_id,
                                              qty=li.qty - len(units), taken=taken_layers)
            draws["layers"] = taken_layers
            unit_cost = q4(spent / li.qty) if li.qty else 0
            cost = q4(unit_cost * li.qty)
            for t in stock_rows.per_bin(taken):      # one movement per bin it came from
                b_id, n = t
                db.add(StockMovement(part_id=li.ref_id, location_id=loc_id, bin_id=b_id, warehouse_id=t.warehouse_id,
                                     movement_type="use", qty=-n, unit_cost=unit_cost,
                                     ref_type="sale", ref_id=sale.id))
            from backend.services import inventory_alerts as _alerts  # 144bo: low-stock alert
            await _alerts.maybe_low_stock_by_id(db, current.org_id, li.ref_id)
        ln = SaleLine(sale_id=sale.id, kind=li.kind, ref_id=li.ref_id,
                      description=li.description, qty=li.qty, unit_price=li.unit_price,
                      cost_price=cost / li.qty if li.qty else 0, discount=li.discount,
                      total=line_total, stock_draws=draws)
        db.add(ln)
        sale_lines.append(ln)
        total += line_total
        total_cost += cost

    # B5 — the same pricing as the quote, now taking the coupon, points and gift card. The gift
    # card is a tender: it pays part of the total; the rest is due in the cashbox.
    priced = await _price_sale(db, current.org_id, data, location_id=loc_id, sale=sale, actor_id=current.id)
    card = priced.get("_gift_card")
    if card is not None and card.client_id and priced["gift_card"]:
        if not sale.client_id:
            sale.client_id = card.client_id          # PR C1: a sale paid by a card is that customer's
        elif sale.client_id != card.client_id:
            # owner call C7: a card given to someone else may be used by them; it is logged
            from backend.models import Client
            from backend.services import audit, giftcards
            names = dict((await db.execute(select(Client.id, Client.name).where(
                Client.id.in_([card.client_id, sale.client_id])))).all())
            await audit.record(db, org_id=current.org_id, actor_id=current.id, action="giftcard.used_by_other",
                               entity_type="sale", entity_id=sale.id,
                               diff={"gift_card_id": card.id, "card_client_id": card.client_id,
                                     "sale_client_id": sale.client_id, "code": giftcards.masked(card)},
                               reason=f"Card of {names.get(card.client_id, 'another customer')} used for "
                                      f"{names.get(sale.client_id, 'this customer')}")
    if approval is not None:
        await till_rights.link(db, approval, "sale", sale.id, actor_id=current.id,
                               action="sale.discount_approved" if approval.action == "sale.discount"
                               else "sale.price_approved",
                               after={"requested_pct": chk.requested_pct, "max_pct": chk.max_pct,
                                      "sale_number": sale.sale_number})
    sale.discount = priced["discount_total"]
    sale.total = priced["total"]
    # Launch B4: store the tax charged — on the sale (tax added on top + VAT inside the price) and on
    # each line (its rate, and its tax on its share of what is left after the discounts).
    sale.tax = q2(priced["tax_total"] + priced["tax_included"])
    gross = priced["subtotal"]
    share = (gross - priced["discount_total"]) / gross if gross else 0.0
    for ln in sale_lines:
        tx = await pos_line_tax(db, current.org_id, kind=ln.kind, ref_id=ln.ref_id,
                                net_amount=q2(float(ln.total or 0) * share), location_id=loc_id)
        ln.tax_rate, ln.tax_mode, ln.tax = tx["rate"], tx["mode"], rnd(tx["amount"])
    sale.total_cost = q2(total_cost)

    # Payment straight into a cashbox (signed ledger entry linked to the sale), or one per part of
    # a split payment.
    if parts:
        if abs(sum(a for _, a in parts) - priced["due"]) > 0.005:   # priced the same as above; never posts a different sum
            raise HTTPException(409, f"The total changed to {group_amount(priced['due'])}. Check the sale and charge again.")
        await _post_payments(db, current, sale, parts)
    elif data.account_id and priced["due"] > 0:
        from backend.models import Account
        from backend.routers.cash import assert_account_in_location, post_processing_fee, post_transaction
        pay_acc = (await db.execute(select(Account).where(
            Account.id == data.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
        if pay_acc is None:
            raise HTTPException(404, "Cashbox not found")
        assert_account_in_location(pay_acc, sale.location_id)   # H-56: this branch's (or a shared) cashbox
        await post_transaction(db, current.org_id, data.account_id, "income", priced["due"],
                               comment=f"Sale {sale.sale_number}", ref_type="sale",
                               ref_id=sale.id, employee_id=current.id)
        await post_processing_fee(db, current.org_id, pay_acc, priced["due"], ref_type="sale",
                                  ref_id=sale.id, number=sale.sale_number, actor_id=current.id)
    sale.paid = bool(data.account_id) or bool(parts) or priced["due"] <= 0

    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "sale", sale.id,
                           f"Sale {sale.sale_number}: {len(data.lines)} line{'' if len(data.lines) == 1 else 's'}, total {group_amount(sale.total)}")
    redeemed = {k: priced[k] for k in ("coupon", "gift_card", "loyalty") if priced[k]}
    out = {"id": sale.id, "sale_number": sale.sale_number, "total": sale.total, "tax": sale.tax,
           "paid": sale.paid, "redeemed": redeemed, "due": priced["due"], "gift_card": priced["gift_card"],
           "tax_total": priced["tax_total"],
           "change_due": split_change if parts else (priced["change_due"] if sale.paid else None)}
    if await till.may_see_profit(db, current):        # tax is owed on, not earned
        out |= {"total_cost": sale.total_cost, "profit": q2(sale.total - (sale.tax or 0) - sale.total_cost)}
    number = sale.sale_number
    await db.commit()
    # H-22 — pay the seller commission on this counter sale (product_sold rules), like a work order.
    # The sale is saved and its money is in: a fault in the pay rules is logged, it must not tell the
    # till that the sale failed (the cashier would ring it up again).
    from backend.services.payroll import CommissionEngine
    try:
        await CommissionEngine(db, current.org_id).accrue_for_sale(sale)
    except Exception:
        await db.rollback()
        log.exception("sale %s: the seller's commission was not added", number)
    return out


@router.get("/{sale_id}")
async def get_sale(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """One sale with its lines and how many of each can still be returned."""
    sale = await _load_sale(db, current, sale_id)
    lines = (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale.id))).scalars().all()
    out = await _line_serials(db, current.org_id, lines, still_sold=True)
    sold = await _line_serials(db, current.org_id, lines)
    from backend.models import StorageBin
    bins_on = await bin_picks.enabled(db, current.org_id)
    sold_bins = {b for ln in lines for b, _q in (ln.stock_draws or {}).get("bins") or [] if b} if bins_on else set()
    bin_names = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(sold_bins), StorageBin.org_id == current.org_id,
        StorageBin.active == True))).all()) if sold_bins else {}  # noqa: E712
    from backend.services.dates import utc_iso
    row = (await till.sale_rows(db, current, [sale]))[0]
    tax_lines = await receipt_taxes(db, await _org(db, current.org_id), lines)
    pays = await sale_payments(db, sale)
    return {
        **row, "location_id": sale.location_id, "account_id": sale.account_id,
        "discount": sale.discount, "tax": sale_tax_added(sale, lines), "tax_lines": tax_lines,
        "subtotal": q2(sum(float(ln.total or 0) for ln in lines)),
        "marketing": {"source": sale.source or None, "campaign": sale.campaign, "medium": sale.medium},   # P3-06
        "gift_card": await sale_gift_card_paid(db, sale.id), "due": await sale_amount_due(db, sale),
        "payments": pays, "refund_anywhere": await _refund_anywhere(db, sale, pays),     # one per method (split payment)
        "returns": await _sale_returns(db, sale), "left": await _left_to_return(db, sale),
        "whole_units": await till.rounder(db, current.org_id) is not q2, "voided_by": await _name(db, sale.voided_by_id),
        "created_at": utc_iso(sale.created_at),
        "lines": [{"id": ln.id, "kind": ln.kind, "ref_id": ln.ref_id, "description": ln.description,
                   "qty": ln.qty, "unit_price": ln.unit_price, "discount": ln.discount, "total": ln.total,
                   "returned": _returned(ln), "returnable": q4(max((ln.qty or 0) - _returned(ln), 0)),
                   # QA F2: the serials / IMEIs of this line's units not yet back, so the return
                   # screen can ask which ones are coming back.
                   "serials_out": out.get(ln.id, []), "serials": sold.get(ln.id, []),
                   # where these units came from, so the return screen can say where they go back
                   "sold_from": [bin_names[b] for b, _q in (ln.stock_draws or {}).get("bins") or []
                                 if b in bin_names],
                   "sold_loose": bins_on and any(b is None for b, _q in (ln.stock_draws or {}).get("bins") or []),
                   } for ln in lines],
    }


async def _org(db, org_id: str):
    from backend.models import Organisation
    return (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()


async def _name(db, employee_id: Optional[str]) -> Optional[str]:
    return (await db.execute(select(Employee.name).where(
        Employee.id == employee_id))).scalar_one_or_none() if employee_id else None


async def _sale_returns(db, sale: Sale) -> list[dict]:
    """What came back on a sale, oldest first: when, who took it, how much, and where the money went."""
    from backend.models import Account, ClientReturn, Refund
    from backend.services.dates import utc_iso
    rets = (await db.execute(select(ClientReturn, Employee.name).outerjoin(
        Employee, Employee.id == ClientReturn.created_by_id).where(ClientReturn.sale_id == sale.id)
        .order_by(ClientReturn.created_at, ClientReturn.id))).all()
    if not rets:
        return []
    legs: dict = {}
    for r, name in (await db.execute(select(Refund, Account.name).join(Account, Account.id == Refund.account_id).where(
            Refund.return_id.in_([x.id for x, _n in rets])).order_by(Refund.created_at, Refund.id))).all():
        legs.setdefault(r.return_id, []).append({"id": r.id, "amount": r.amount, "account_name": name,
                                                 "voided": r.voided_at is not None})
    owed, pays = await return_to_pay(db, sale), await sale_payments(db, sale)
    return [{"id": x.id, "created_at": utc_iso(x.created_at), "by": name, "amount": x.amount,
             "reason": (x.reason or "").removeprefix(f"Sale {sale.sale_number}").removeprefix(": ") or None,
             "refunds": legs.get(x.id, []), "to_pay": q2(sum(owed.get(x.id, {}).values())),
             "to_pay_by": [{"account_id": p["account_id"], "account_name": p["account_name"], "amount": owed[x.id][p["account_id"]],
                            "room": p["room"], "closed": p["closed"]} for p in pays if owed.get(x.id, {}).get(p["account_id"])]}
            for x, name in rets]


async def _left_to_return(db, sale: Sale) -> dict:
    """What returns of this sale can still give back: its worth, and of that the gift card's and the money's part."""
    from backend.models import ClientReturn
    from backend.services.terminal import sale_money_kept
    given = float((await db.execute(select(func.coalesce(func.sum(ClientReturn.amount), 0)).where(
        ClientReturn.sale_id == sale.id))).scalar() or 0)
    gift = await sale_gift_card_paid(db, sale.id) - await _gift_card_returned(db, sale.id)
    return {"value": q2(max(float(sale.total or 0) - given, 0)), "gift_card": q2(max(gift, 0)),
            "money": await sale_money_kept(db, sale)}


async def _open_place(db, sale: Sale) -> Optional[str]:
    """The name of the sale's branch, or None when it is closed (or the sale has none)."""
    from backend.models import Location
    return (await db.execute(select(Location.name).where(
        Location.id == sale.location_id, Location.org_id == sale.org_id, Location.active == True))).scalar_one_or_none()  # noqa: E712


async def _refund_anywhere(db, sale: Sale, pays: list) -> bool:
    """A closed branch or cashbox must not keep a customer's money: any open cashbox may give it back."""
    return any(p["closed"] for p in pays) or await _open_place(db, sale) is None


async def _assert_refund_box(db, sale: Sale, acc, pays: list) -> None:
    """Money goes back out of the sale's own branch, a cashbox every branch shares, or the one that
    took it. Out of another branch's drawer, that drawer would close short."""
    from backend.services import scoping
    if not acc.active:
        raise HTTPException(422, f"“{acc.name}” is closed. Choose an open cashbox.")
    scoping.assert_account_allowed(db, acc.id)
    if acc.location_id and acc.location_id != sale.location_id and acc.id not in {p["account_id"] for p in pays} \
            and not await _refund_anywhere(db, sale, pays):
        raise HTTPException(422, f"“{acc.name}” belongs to another branch. Refund from a cashbox of "
                                 f"{await _open_place(db, sale)} or a company-wide one.")


def _closed_part(pays: list, acc, amount: float) -> tuple[float, Optional[str]]:
    """The most this cashbox may give back of a split sale: what it took and, in place of the closed
    ones, what they took. And how the closed part was paid, when it would now go back in cash."""
    from backend.services.refunds import tender_of
    own = next((p["room"] for p in pays if p["account_id"] == acc.id), 0.0)
    closed = [p for p in pays if p["closed"] and p["account_id"] != acc.id]
    most = q2(own + sum(p["room"] for p in closed))
    others = [p["payment_option"] for p in closed if p["payment_option"] != "cash" and p["room"] > 0]
    cash = sum(p["room"] for p in closed if p["payment_option"] == "cash")
    return most, others[0] if others and tender_of(acc) == "cash" and amount > own + cash + 0.005 else None


async def _load_sale(db, current, sale_id, lock=False) -> Sale:
    q = select(Sale).where(Sale.id == sale_id, Sale.org_id == current.org_id)
    sale = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if not sale:
        raise HTTPException(404, "Sale not found")
    await _assert_sale_location(db, current, sale)
    return sale


async def _assert_sale_location(db, current, sale: Sale) -> None:
    """SEC-06: a role limited to some locations can't open, pay, return or void another
    branch's sale (the stock and cash it would move belong to that branch)."""
    from backend.services import scoping
    if not scoping.may_use_location(await scoping.role_for(db, current), sale.location_id):
        raise HTTPException(403, "Your role is not allowed to act on this location")


async def shelf_took(db, ln) -> bool:
    """Do this sale line's goods go back on a shelf? Not when they were sold with Track inventory
    off (they never left one), nor while it is off now (there is no quantity to add to)."""
    return not (ln.stock_draws or {}).get("untracked") and await stock_rows.tracked(db, ln.ref_id)


async def shelve_returned(db, org_id: str, sale, ln, draws: dict, qty: float, units: list, *,
                          return_id: str, actor_id: str, to_bin: Optional[str] = None) -> list:
    """Goods of a sale line coming back: each into the bin it was sold from while that is in use (a
    unit into its own, else the last bin drawn first), else the location's default bin, else unbinned,
    with one `return` movement per bin. `to_bin` is the bin the person chose instead. `draws["bins"]`
    keeps what is still out. Returns [(bin, qty)]."""
    held = stock_rows.places_out(draws)
    parts, rest = stock_rows.pick_back(held, qty, first=[(u.bin_id, None) for u in units])
    stock_rows.keep_places(draws, held)
    to_bin = await bin_picks.put_in(db, org_id, to_bin)
    if to_bin:
        await stock_rows.check_bin(db, org_id, sale.location_id, to_bin)
        landed = [stock_rows.Take((to_bin, float(qty)))]
    else:
        landed = await stock_rows.landing(db, org_id, sale.location_id,
                                          [*stock_rows.at_places(parts), (None, rest)], loose_to_default=True)
    for t in landed:
        b, q = t
        row = await stock_rows.add(db, ln.ref_id, sale.location_id, q, bin_id=b, warehouse_id=t.warehouse_id)
        db.add(StockMovement(part_id=ln.ref_id, location_id=sale.location_id, bin_id=b, movement_type="return",
                             warehouse_id=row.warehouse_id,
                             qty=q, unit_cost=ln.cost_price or 0, ref_type="client_return",
                             ref_id=return_id, created_by_id=actor_id))
    return landed


async def _unsell_serials(db, org_id: str, ids: list, landed: list, *, ref_type: Optional[str] = None,
                          ref_id: Optional[str] = None, label: Optional[str] = None,
                          actor_id: Optional[str] = None) -> None:
    """Put sold serialized units back in stock (sale voided / items returned), in the bins their stock
    went to (`landed`). With a ref, each unit's passport gets a "returned" line (ii144c)."""
    if not ids:
        return
    from backend.models import SerializedItem
    items = (await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == org_id, SerializedItem.id.in_(list(ids)),
        SerializedItem.status == "sold"))).scalars().all()
    from backend.services import serial_log
    stock_rows.place_units(items, landed)
    for it in items:
        it.status = "in_stock"
        if ref_type:
            serial_log.record(db, it, "returned", ref_type=ref_type, ref_id=ref_id,
                              label=label, actor_id=actor_id)


def _returned(ln: SaleLine) -> float:
    """How much of a line has come back (kept beside its stock draws)."""
    return float((ln.stock_draws or {}).get("returned") or 0)


class SalePayIn(BaseModel):
    account_id: Optional[str] = None
    cash_tendered: Optional[float] = None
    payments: Optional[list[SalePaymentIn]] = Field(None, max_length=10)   # split payment: instead of account_id


@router.post("/{sale_id}/pay")
async def pay_sale(
    sale_id: str, data: SalePayIn, request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """B5 — take payment for a parked sale, or one whose card was declined: what is still due
    (the total less any gift card) goes into the chosen cashbox. A retry with the same
    Idempotency-Key gets the first answer back (the sale lock already stops a second payment)."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "sales.pay", {"sale_id": sale_id, "body": data},
                          lambda: _pay_sale(sale_id, data, db, current))


async def _pay_sale(sale_id: str, data: SalePayIn, db: AsyncSession, current: Employee):
    from backend.models import Account
    await assert_perm(db, current, "can_take_payments")     # QA 17 Dec 2026 (H2): money in needs the right
    sale = await _load_sale(db, current, sale_id, lock=True)
    if sale.voided_at:
        raise HTTPException(409, "This sale was deleted")
    if sale.paid:
        raise HTTPException(409, "This sale is already paid")
    from backend.services.terminal import open_sale_charge
    if await open_sale_charge(db, sale.id):
        raise HTTPException(409, "A card reader is still waiting for this sale's payment. Cancel that charge first.")
    # Two tills taking the same payment at once: the second waits here, then finds it paid.
    claimed = await db.execute(sa_update(Sale).where(Sale.id == sale.id, Sale.paid == False,  # noqa: E712
                                                     Sale.voided_at.is_(None))
                               .values(paid=True).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise HTTPException(409, "This sale is already paid")
    if data.payments:
        if data.account_id or data.cash_tendered is not None:
            raise HTTPException(422, "Send one account or a list of payments, not both.")
        due = await sale_amount_due(db, sale)
        parts, change = await _check_payments(db, current, data.payments, due, sale.location_id)
        from backend.routers.cash import lock_accounts
        await lock_accounts(db, current.org_id, [acc.id for acc, _ in parts])      # in one order, whatever was sent
        await _post_payments(db, current, sale, parts)
        sale.paid = True
        from backend.routers.feed import log_system_event
        await log_system_event(db, current.org_id, "sale", sale.id, f"Sale {sale.sale_number} paid {group_amount(due)}: "
                               + ", ".join(f"{group_amount(a)} into {acc.name}" for acc, a in parts))
        await db.commit()
        return {"id": sale.id, "paid": True, "due": due, "change_due": change}
    if not data.account_id:
        raise HTTPException(422, "Choose the cashbox the payment goes into")
    acc = (await db.execute(select(Account).where(
        Account.id == data.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
    if not acc:
        raise HTTPException(404, "Cashbox not found")
    from backend.routers.cash import assert_account_in_location
    assert_account_in_location(acc, sale.location_id)      # H-56: this branch's (or a shared) cashbox
    if data.cash_tendered is not None:
        await _cash_tender_only(db, current.org_id, acc.id)
    due = await sale_amount_due(db, sale)
    if data.cash_tendered is not None and data.cash_tendered + 0.005 < due:
        raise HTTPException(400, f"Cash received ({group_amount(data.cash_tendered)}) is less than the {group_amount(due)} due.")
    if due > 0:
        from backend.routers.cash import post_processing_fee, post_transaction
        await post_transaction(db, current.org_id, acc.id, "income", due, comment=f"Sale {sale.sale_number}",
                               ref_type="sale", ref_id=sale.id, employee_id=current.id)
        await post_processing_fee(db, current.org_id, acc, due, ref_type="sale", ref_id=sale.id,
                                  number=sale.sale_number, actor_id=current.id)
    sale.paid = True
    sale.account_id = acc.id
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "sale", sale.id, f"Sale {sale.sale_number} paid {group_amount(due)} into {acc.name}")
    await db.commit()
    change = q2(max(data.cash_tendered - due, 0)) if data.cash_tendered is not None else None
    return {"id": sale.id, "paid": True, "due": due, "change_due": change}


class SaleReturnLineIn(BaseModel):
    line_id: str
    qty: Qty = Field(gt=0)
    serials: Optional[list[str]] = Field(None, max_length=500)   # QA F2: which sold units came back
    bin_id: Optional[str] = None      # the bin it goes back into; None = the bin it was sold from


class SaleRefundPartIn(BaseModel):
    account_id: str = Field(min_length=1, max_length=64)
    amount: float = Field(gt=0, le=MAX_MONEY)


class SaleReturnIn(BaseModel):
    lines: list[SaleReturnLineIn]
    account_id: Optional[str] = None   # the cashbox the money goes back out of
    # A sale paid by several methods: how much goes back to each (only cashboxes the sale was paid
    # into, never more than each took). Left out on a split sale, each gets back its share.
    refunds: Optional[list[SaleRefundPartIn]] = Field(None, max_length=10)
    reason: Optional[str] = Field(default=None, max_length=300)
    approval_id: Optional[str] = Field(None, max_length=64)   # PR C1: cash back for a sale paid another way


@router.post("/{sale_id}/returns", status_code=201)
async def return_sale_items(
    sale_id: str, data: SaleReturnIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
    request: Request = None,
):
    """A double tap with the same Idempotency-Key makes one return and gets the first answer back
    (the sale lock below stops a second full return; the key also covers a partial one)."""
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "sales.return") if request is not None else None
    if claim is not None and claim.replay is not None:
        return claim.replay
    keyed = bool(request is not None and (request.headers.get("Idempotency-Key") or "").strip())
    try:
        result = await _return_sale_items(sale_id, data, db, current, keyed=keyed)
    except BaseException:
        if claim is not None:
            await claim.release(db)
        raise
    if claim is not None:
        await claim.finish(db, result)
    return result


# Two identical returns of a sale this close together, without an Idempotency-Key, are one click
# sent twice (QA final gate F-3): the second is refused. A deliberate second return a moment later
# comes from the return screen with its own key, so it goes through.
_DOUBLE_CLICK_S = 10


async def _return_sale_items(sale_id: str, data: SaleReturnIn, db: AsyncSession, current: Employee,
                             *, keyed: bool = False):
    """B5 — the customer brings items back. Products go back on the shelf (a client return), and
    the customer gets the items' share of what they paid: discounts and tax included, the cash part
    as a refund out of the chosen cashbox and any gift-card part back onto the card."""
    from backend.models import Account, ClientReturn, ClientReturnLine, GiftCard, GiftCardLedger, Refund
    await assert_perm(db, current, "can_create_returns")
    if not data.lines:
        raise HTTPException(400, "Pick at least one item to return")
    if len({r.line_id for r in data.lines}) != len(data.lines):
        raise HTTPException(422, "Each item can only be listed once in a return")
    sale = await _load_sale(db, current, sale_id, lock=True)
    # QA F2: a double-clicked return refunded and restocked twice. FOR UPDATE is a no-op on SQLite,
    # so a write on the sale takes the lock on both databases (the second click waits for the first
    # to commit), and the lines are then read fresh: the second click sees what is already back.
    # A void racing a return waits on the same row: whichever commits second sees the other (the
    # void claims voided_at and refuses a sale with returns; the return refuses a voided sale).
    await db.execute(sa_update(Sale).where(Sale.id == sale.id).values(paid=Sale.paid)
                     .execution_options(synchronize_session=False))
    await db.refresh(sale)
    if sale.voided_at:
        raise HTTPException(409, "This sale was deleted")
    if not sale.paid:
        raise HTTPException(409, "This sale isn't paid. Take payment or delete it instead.")
    await _lock_sale_accounts(db, sale, data.account_id, *(p.account_id for p in data.refunds or []))
    lines = {ln.id: ln for ln in (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale.id)
                                                   .execution_options(populate_existing=True))).scalars()}
    await stock_locks.hold(db, [(ln.ref_id, sale.location_id) for ln in lines.values() if ln.kind == "product"])
    base = q2(sum(float(ln.total or 0) for ln in lines.values()))
    now = now_utc()
    value = 0.0
    cost_back = 0.0
    for r in data.lines:
        ln = lines.get(r.line_id)
        if not ln:
            raise HTTPException(404, "That item isn't on this sale")
        left = (ln.qty or 0) - _returned(ln)
        if r.qty > left + 1e-9:
            raise HTTPException(400, f"Only {left:g} of '{ln.description}' can still be returned")
        await _units_coming_back(db, current.org_id, ln, r)
        value += float(ln.total or 0) * r.qty / ln.qty
        if ln.kind == "product" and ln.ref_id:
            cost_back += float(ln.cost_price or 0) * r.qty
    # (after the checks above: a click on a line with nothing left gets their 400 first)
    if not keyed:
        def _same_just_now(ln, qty):
            for rec in (ln.stock_draws or {}).get("returns") or []:
                try:
                    at = datetime.fromisoformat(rec.get("at") or "")
                except ValueError:
                    continue
                if abs(float(rec.get("qty") or 0) - qty) < 1e-9 and abs((now - at).total_seconds()) < _DOUBLE_CLICK_S:
                    return True
            return False
        if data.lines and all(lines.get(r.line_id) is not None and _same_just_now(lines[r.line_id], r.qty)
                              for r in data.lines):
            raise HTTPException(409, "These items were just returned. If more came back, return them again "
                                     "in a moment.")
    rnd = await till.rounder(db, current.org_id)
    value = rnd(value * float(sale.total or 0) / base) if base else 0.0
    gift_paid = await sale_gift_card_paid(db, sale.id)
    gift_back = rnd(value * gift_paid / float(sale.total)) if sale.total else 0.0
    tax_back = rnd(value * float(sale.tax or 0) / float(sale.total)) if sale.total else 0.0
    # Never more than is left of the sale and of its gift card: ten items for 6 yen each gave 1 back.
    # The last items back take all that is left, so returns made one by one add up to the sale exactly
    # (10.00 for three came back as 3.33 three times, and a cent stayed in the till).
    gift_back = min(gift_back, q2(max(gift_paid - await _gift_card_returned(db, sale.id), 0)))
    before = (await db.execute(select(ClientReturn.amount, ClientReturn.tax, ClientReturn.cost).where(
        ClientReturn.sale_id == sale.id))).all()
    if all(x is not None for row in before for x in row):
        left = [q2(max(float(of or 0) - sum(float(x[i]) for x in before), 0))
                for i, of in enumerate((sale.total, sale.tax, sale.total_cost))]
        coming = {r.line_id: float(r.qty) for r in data.lines}
        if all(float(ln.qty or 0) - _returned(ln) - coming.get(ln.id, 0.0) <= 1e-9 for ln in lines.values()):
            value, tax_back, cost_back = left
            gift_back = q2(max(gift_paid - await _gift_card_returned(db, sale.id), 0))
        value, tax_back, cost_back = min(value, left[0]), min(tax_back, left[1]), min(cost_back, left[2])
    gift_back = min(gift_back, value)
    money_back = q2(value - gift_back)
    # B3 recheck: a card reader refund may already have given this money back (and a till return
    # must not give it back a second time). The items still come back; the money stops at what is
    # left. The sale row is held above, and a reader refund takes the same row.
    from backend.services.terminal import sale_money_kept
    kept = await sale_money_kept(db, sale)
    capped = money_back > kept + 0.005
    if capped:
        money_back = kept
    acc = None
    tender_ok = None
    legs: list = []        # [(account, amount)]: where the money goes back
    pays = await sale_payments(db, sale)
    if data.refunds and data.account_id:
        raise HTTPException(422, "Send one account or a list of refunds, not both.")
    if money_back > 0 and (len(pays) > 1 or data.refunds):
        # Split payment: each method gets back what it paid (card back to card), never more than
        # that method took and hasn't given back yet.
        legs, in_cash = await _refund_parts(db, current, sale, pays, money_back, data)
        from backend.services import refunds
        for leg_acc, _amt in legs:
            await refunds.assert_refund_right(db, current, leg_acc)
            await refunds.require_drawer(db, current.org_id, leg_acc, await _drawer_place(db, sale))
        if in_cash:
            tender_ok = await refunds.check_sale_tender(db, current, sale, in_cash[0], money_back,
                                                        [{"line_id": r.line_id, "qty": r.qty} for r in data.lines],
                                                        data.approval_id, paid_by=in_cash[1])
    elif money_back > 0:
        if not data.account_id:
            raise HTTPException(422, "Choose the cashbox the refund comes out of")
        acc = (await db.execute(select(Account).where(
            Account.id == data.account_id, Account.org_id == current.org_id))).scalar_one_or_none()
        if not acc:
            raise HTTPException(404, "Cashbox not found")
        await _assert_refund_box(db, sale, acc, pays)
        # PR C1: the right for this payment type, cash back only for a cash sale (else a manager's
        # PIN), and an open drawer where this location uses drawers.
        from backend.services import refunds
        await refunds.assert_refund_right(db, current, acc)
        await refunds.require_drawer(db, current.org_id, acc, await _drawer_place(db, sale))
        tender_ok = await refunds.check_sale_tender(db, current, sale, acc, money_back,
                                                    [{"line_id": r.line_id, "qty": r.qty} for r in data.lines],
                                                    data.approval_id)
        legs = [(acc, money_back)]
    reason = (data.reason or "").strip()

    # C-6: what came back, so net sales takes it off revenue, tax and cost of goods (revenue.py)
    ret = ClientReturn(org_id=current.org_id, client_id=sale.client_id, location_id=sale.location_id,
                       reason=f"Sale {sale.sale_number}" + (f": {reason}" if reason else ""), created_by_id=current.id,
                       sale_id=sale.id, amount=value, tax=tax_back, cost=q2(cost_back))
    db.add(ret)
    await db.flush()
    for r in data.lines:
        ln = lines[r.line_id]
        draws = dict(ln.stock_draws or {})
        units = await _units_coming_back(db, current.org_id, ln, r)
        back_ids = {u.id for u in units}
        draws["returned"] = q4(_returned(ln) + r.qty)
        draws["returns"] = [*(draws.get("returns") or [])[-9:], {"qty": r.qty, "at": now.isoformat()}]
        draws["serials"] = [u for u in (draws.get("serials") or []) if u not in back_ids]
        if ln.kind == "product" and ln.ref_id and not await shelf_took(db, ln):
            db.add(ClientReturnLine(return_id=ret.id, part_id=ln.ref_id, qty=r.qty, restock=False))
        elif ln.kind == "product" and ln.ref_id:
            # QA F2 / fix D: the units go back in stock with a passport line, and into the cost layers
            # they were sold from, so the layers keep holding exactly what is on hand.
            landed = await shelve_returned(db, current.org_id, sale, ln, draws, r.qty, units,
                                           return_id=ret.id, actor_id=current.id, to_bin=r.bin_id)
            await _unsell_serials(db, current.org_id, list(back_ids), landed, ref_type="client_return", ref_id=ret.id,
                                  label=f"Returned from sale {sale.sale_number or ''}".strip(),
                                  actor_id=current.id)
            draws["layers"] = await _restore_layers(db, current.org_id, draws.get("layers") or [], r.qty,
                                                    first=[u.batch_id for u in units if u.batch_id])
            db.add(ClientReturnLine(return_id=ret.id, part_id=ln.ref_id, qty=r.qty, restock=True))
        ln.stock_draws = draws
    refund = None
    made = []
    for leg_acc, amt in legs:
        r_ = Refund(org_id=current.org_id, return_id=ret.id, account_id=leg_acc.id, amount=amt,
                    reason=ret.reason, created_by_id=current.id)
        db.add(r_)
        await db.flush()
        refund = refund or r_
        made.append({"refund_id": r_.id, "account_id": leg_acc.id, "amount": amt})
        from backend.routers.cash import open_drawer_shift, post_transaction
        txn = await post_transaction(db, current.org_id, leg_acc.id, "refund", -amt,
                                     comment=f"Refund for sale {sale.sale_number}", ref_type="refund",
                                     ref_id=r_.id, employee_id=current.id)
        # Cash handed back from a till comes out of its open drawer, like the sale's money went in
        # (post_transaction links income/expense only): without the link every close after a cash
        # return read short by the refund (B3 recheck / M9).
        txn.shift_id = await open_drawer_shift(db, current.org_id, leg_acc)
    if refund is not None and tender_ok is not None:
        from backend.services import till_rights
        await till_rights.link(db, tender_ok, "refund", refund.id, actor_id=current.id,
                               action="refund.other_tender_approved",
                               after={"amount": money_back, "sale_number": sale.sale_number})
    if gift_back > 0:
        leg = (await db.execute(select(GiftCardLedger).where(
            GiftCardLedger.ref_type == "sale", GiftCardLedger.ref_id == sale.id))).scalars().first()
        await db.execute(sa_update(GiftCard).where(GiftCard.id == leg.gift_card_id)
                         .values(balance=GiftCard.balance + gift_back))
        db.add(GiftCardLedger(org_id=current.org_id, gift_card_id=leg.gift_card_id, amount=gift_back,
                              ref_type="sale_return", ref_id=sale.id, note=f"Items returned from {sale.sale_number}"))
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "sale", sale.id,
                           f"Items returned from sale {sale.sale_number}: refunded {group_amount(money_back)}"
                           + (f", {group_amount(gift_back)} back on the gift card" if gift_back else "")
                           + (" (the rest was already refunded to the card)" if capped else ""))
    await db.commit()
    return {"return_id": ret.id, "refund_id": refund.id if refund else None,
            "refunded": money_back, "gift_card": gift_back, "refunds": made}


async def _gift_card_returned(db, sale_id: str) -> float:
    """What a sale's returns already put back on its gift card."""
    from backend.models import GiftCardLedger
    return q2(float((await db.execute(select(func.coalesce(func.sum(GiftCardLedger.amount), 0.0)).where(
        GiftCardLedger.ref_type == "sale_return", GiftCardLedger.ref_id == sale_id))).scalar_one() or 0))


async def return_to_pay(db, sale: Sale) -> dict:
    """Per return of a sale, the money it owes the customer because its refund was deleted: {return:
    {cashbox: amount}}. What was refunded when the items came back is what is owed, not that share worked
    out again (which a currency without decimals rounds another way), less what was paid again since.
    Never more than what the shop still holds of the sale, across all its returns."""
    from backend.models import ClientReturn, Refund
    from backend.services.terminal import sale_money_kept
    if sale.voided_at or not sale.paid:
        return {}
    rows: dict = {}
    for r in (await db.execute(select(Refund).join(ClientReturn, Refund.return_id == ClientReturn.id).where(
            ClientReturn.sale_id == sale.id).order_by(ClientReturn.created_at, ClientReturn.id, Refund.created_at,
                                                      Refund.id))).scalars().all():
        rows.setdefault(r.return_id, []).append(r)
    left, room, out = await sale_money_kept(db, sale), None, {}
    for rid, refunds in rows.items():
        gone = [r.voided_at for r in refunds if r.voided_at]
        if not gone:
            continue
        # the return's own refunds: nothing is paid again before the first of them was deleted
        own = [r for r in refunds if r.created_at <= min(gone)]
        live: dict = {}
        for r in refunds:
            if not r.voided_at:
                live[r.account_id] = live.get(r.account_id, 0.0) + float(r.amount or 0)
        owed = q2(min(max(sum(float(r.amount or 0) for r in own) - sum(live.values()), 0), left))
        if owed <= 0:
            continue
        left = q2(left - owed)
        if room is None:
            room = {p["account_id"]: p["room"] for p in sorted(await sale_payments(db, sale), key=lambda p: not p["closed"])}
        want: dict = {}                       # each way of paying what it still owes, then wherever there is room
        for r in own:
            want[r.account_id] = want.get(r.account_id, 0.0) + float(r.amount or 0)
        out[rid] = {}
        for most in ([(a, v - live.get(a, 0.0)) for a, v in want.items()], list(room.items())):
            for a, m in most:
                part = q2(min(max(m, 0), owed, room.get(a, owed if len(room) < 2 else 0.0)))
                if part > 0:
                    out[rid][a] = q2(out[rid].get(a, 0.0) + part)
                    owed = q2(owed - part)
                    if a in room:
                        room[a] = q2(room[a] - part)
        if owed > 0:                          # no cashbox of the sale has room for it: still owed, out of any
            a = next(iter(want))
            out[rid][a] = q2(out[rid].get(a, 0.0) + owed)
    return out


async def refund_sale_return(db, current, ret, acc, amount: float, *, reason: str,
                             approval_id: Optional[str] = None) -> dict:
    """Pay out a till return whose refund was deleted (POST /api/returns/refunds with its return_id):
    the same rights, drawer and payment type rules as the return itself."""
    from backend.models import Refund
    from backend.routers.cash import open_drawer_shift, post_transaction
    from backend.services import refunds, till_rights
    sale = await _load_sale(db, current, ret.sale_id, lock=True)
    await db.execute(sa_update(Sale).where(Sale.id == sale.id).values(paid=Sale.paid)     # two refunds queue up here
                     .execution_options(synchronize_session=False))
    await db.refresh(sale)
    owed = q2(sum((await return_to_pay(db, sale)).get(ret.id, {}).values()))
    if amount > owed + 0.005:
        raise HTTPException(400, f"At most {group_amount(owed)} of this return is still to be paid back." if owed
                            else "This return is already paid back.")
    pays = await sale_payments(db, sale)
    await _assert_refund_box(db, sale, acc, pays)
    await refunds.require_drawer(db, current.org_id, acc, await _drawer_place(db, sale))
    approval = None
    if len(pays) > 1:
        most, paid_by = _closed_part(pays, acc, amount)
        if amount > most + 0.005:
            raise HTTPException(400, "This sale was paid " + _paid_by_words(pays) + ". Refund each part to where it was paid.")
        if paid_by:
            approval = await refunds.check_sale_tender(db, current, sale, acc, amount,
                                                       [{"line_id": ret.id, "qty": 1}], approval_id, paid_by=paid_by)
    else:
        approval = await refunds.check_sale_tender(db, current, sale, acc, amount,
                                                   [{"line_id": ret.id, "qty": 1}], approval_id)
    r = Refund(org_id=current.org_id, return_id=ret.id, account_id=acc.id, amount=q2(amount),
               reason=f"Sale {sale.sale_number}: {reason}", created_by_id=current.id)
    db.add(r)
    await db.flush()
    txn = await post_transaction(db, current.org_id, acc.id, "refund", -q2(amount),
                                 comment=f"Refund for sale {sale.sale_number}", ref_type="refund", ref_id=r.id,
                                 employee_id=current.id)
    txn.shift_id = await open_drawer_shift(db, current.org_id, acc)
    if approval is not None:
        await till_rights.link(db, approval, "refund", r.id, actor_id=current.id,
                               action="refund.other_tender_approved",
                               after={"amount": q2(amount), "sale_number": sale.sale_number})
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "sale", sale.id,
                           f"Sale {sale.sale_number}: refunded {group_amount(amount)} from {acc.name}")
    await db.commit()
    return {"id": r.id, "amount": q2(amount)}


async def _drawer_place(db, sale: Sale) -> Optional[str]:
    """Where a cash drawer has to be open for a shared cashbox: nobody can open one in a closed branch."""
    return sale.location_id if await _open_place(db, sale) is not None else None


async def _refund_parts(db, current, sale: Sale, pays: list, money_back: float, data: "SaleReturnIn") -> tuple:
    """Where a split sale's money goes back: the cashier's parts when sent (an old one-account body
    is one part), else each method its share of what it can still give back. Only cashboxes the
    sale was paid into, never more than each took and hasn't given back, adding up to the refund. A
    closed cashbox's part comes out of the open one chosen (account_id). Also returned: that cashbox
    and how the part was paid, when it would go back in cash instead."""
    from backend.models import Account
    room = {p["account_id"]: p for p in pays}
    closed = [p for p in pays if p["closed"] and p["room"] > 0]
    if data.refunds:
        want = [(r.account_id, q2(r.amount)) for r in data.refunds]
    elif data.account_id and not closed:
        want = [(data.account_id, money_back)]
    else:
        total = sum(p["room"] for p in pays)
        rnd = await till.rounder(db, current.org_id)
        amts = [min(rnd(money_back * p["room"] / total), p["room"]) if total else 0.0 for p in pays]
        diff = q2(money_back - sum(amts))
        for i in reversed(range(len(pays))):     # rounding pennies onto a method that still has room
            give = max(min(diff, pays[i]["room"] - amts[i]), -amts[i])
            amts[i] = q2(amts[i] + give)
            diff = q2(diff - give)
        for p, a in zip(pays, amts):
            if p["closed"] and a > 0 and not data.account_id:
                raise HTTPException(422, f"{p['account_name']} is closed. Choose an open cashbox for its part of the refund.")
        want = [(data.account_id if p["closed"] else p["account_id"], a) for p, a in zip(pays, amts) if a > 0]
    got = q2(sum(a for _, a in want))
    if abs(got - money_back) > 0.005:
        raise HTTPException(400, f"The refund parts add up to {group_amount(got)}, but {group_amount(money_back)} goes back. "
                                 "Make them match.")
    per: dict[str, float] = {}
    for aid, a in want:
        per[aid] = q2(per.get(aid, 0) + a)
    accs = {a.id: a for a in (await db.execute(select(Account).where(
        Account.id.in_(list(per)), Account.org_id == current.org_id))).scalars().all()}
    if closed:
        over = []                            # the cashbox that gives back more than it took
        for aid, a in per.items():
            acc = accs.get(aid)
            if acc is None:
                raise HTTPException(404, "Cashbox not found")
            await _assert_refund_box(db, sale, acc, pays)
            most, paid_by = _closed_part(pays, acc, a)
            if a > most + 0.005:
                raise HTTPException(400, f"At most {group_amount(most)} can go back from {acc.name}.")
            if a > (room[aid]["room"] if aid in room else 0) + 0.005:
                over.append((acc, paid_by))
        if len(over) > 1:
            raise HTTPException(400, "Put what the closed cashbox took on one open cashbox.")
        return [(accs[aid], a) for aid, a in per.items()], over[0] if over and over[0][1] else None
    for aid, a in per.items():
        p = room.get(aid)
        if p is None:
            raise HTTPException(400, "This sale was paid " + _paid_by_words(pays) + ". Refund each part "
                                     "to where it was paid.")
        if a > p["room"] + 0.005:
            raise HTTPException(400, f"Only {group_amount(p['room'])} can go back to {p['account_name']}: that's what it "
                                     f"took and hasn't given back yet. Put the rest on the other payment.")
    return [(accs[aid], a) for aid, a in want if aid in accs], None


async def _units_coming_back(db, org_id: str, ln: SaleLine, r: SaleReturnLineIn) -> list:
    """QA F2 — the serialized units a return line brings back: the ones named (each must be a unit
    this line sold and that hasn't come back yet), or every unit still out when the return covers
    them all. A line that sold no units brings none back."""
    sold = list((ln.stock_draws or {}).get("serials") or [])
    if ln.kind != "product" or not sold:
        return []
    from backend.models import SerializedItem
    from backend.services.serial_intake import matches as _sn_matches
    base = select(SerializedItem).where(SerializedItem.org_id == org_id, SerializedItem.id.in_(sold),
                                        SerializedItem.status == "sold")
    named = list(dict.fromkeys(x.strip() for x in (r.serials or []) if x and x.strip()))
    if not named:
        units = list((await db.execute(base)).scalars().all())
        if abs(r.qty - len(units)) > 1e-9:
            raise HTTPException(422, f"Scan the IMEI / serial of each '{ln.description}' coming back "
                                     f"(0 of {r.qty:g} entered)")
        return units
    units = []
    for sn in named:
        u = (await db.execute(base.where(_sn_matches(SerializedItem.serial_number, sn)))).scalars().first()
        if u is None or u in units:
            raise HTTPException(409, f"Serial {sn} wasn't sold on this line, or is already back")
        units.append(u)
    if abs(r.qty - len(units)) > 1e-9:
        raise HTTPException(422, f"Scan the IMEI / serial of each '{ln.description}' coming back "
                                 f"({len(units)} of {r.qty:g} entered)")
    return units


async def _restore_layers(db, org_id: str, layers: list, qty: Optional[float] = None, *,
                          first: Optional[list] = None) -> list:
    """Put sold units back into the FIFO cost layers they were drawn from (a sale's
    stock_draws["layers"]): all of them (qty=None, a void) or `qty` units, the named batches
    (returned serialized units' own layers) first, then the most recently drawn. A layer never holds
    more than it received: what doesn't fit goes on another one at the same cost. Returns what is still drawn, to keep on the line."""
    left = [dict(d) for d in layers]
    want = sum(float(d["qty"]) for d in left) if qty is None else float(qty)
    order = sorted(range(len(left)), key=lambda i: (left[i]["batch_id"] not in (first or []), -i))
    for i in order:
        if want <= 1e-9:
            break
        take = min(float(left[i]["qty"]), want)
        if take <= 1e-9:
            continue
        batch = (await db.execute(select(StockItemBatch).where(
            StockItemBatch.id == left[i]["batch_id"], StockItemBatch.org_id == org_id)
            .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
        if batch:
            await stock_layers.give_back(db, batch, take)
        left[i]["qty"] = float(left[i]["qty"]) - take
        want -= take
    return [d for d in left if float(d["qty"]) > 1e-9]


async def _sell_units(db, current, sale, part, loc_id, li) -> list:
    """ii144c — a serialized product sold at the counter: the units named on the line, each in stock
    here and one per unit sold (QA F2: no longer the oldest units when none are named). They become
    `sold` with a passport line; returns the units, whose bins the stock is drawn from."""
    from backend.models import SerializedItem
    from backend.services import serial_log
    from backend.services.serial_intake import matches as _sn_matches
    base = select(SerializedItem).where(
        SerializedItem.org_id == current.org_id, SerializedItem.part_id == part.id,
        SerializedItem.status == "in_stock", SerializedItem.location_id == loc_id)
    if not part.serialized and not li.serials:
        # units recorded for a product without the serial flag still leave as sold (release B-line
        # behaviour); with none in stock this is a plain product
        if (await db.execute(base.with_only_columns(SerializedItem.id).limit(1))).scalar_one_or_none() is None:
            return []
    n = int(li.qty)
    units = []
    for sn in dict.fromkeys(x.strip() for x in (li.serials or []) if x and x.strip()):
        u = (await db.execute(base.where(_sn_matches(SerializedItem.serial_number, sn))
                              .with_for_update())).scalars().first()
        if u is None or u in units:
            raise HTTPException(409, f"Serial {sn} of '{part.name}' isn't in stock here")
        units.append(u)
    from backend.models import StorageBin
    from backend.services import warehouses
    reach = await warehouses.reach(db)
    for u in units if reach is not None else ():      # a unit in a warehouse this person can't use isn't theirs to sell
        at = (await db.execute(select(StorageBin.warehouse_id).where(StorageBin.id == u.bin_id))).scalar() if u.bin_id else None
        at = at or u.warehouse_id
        if at and not warehouses.reachable(reach, loc_id, at):
            raise HTTPException(409, f"Serial {u.serial_number} of '{part.name}' isn't in stock here")
    if len(units) > n:
        raise HTTPException(422, f"{len(units)} serials named for {n:g} of '{part.name}'")
    if part.serialized and (len(units) < n or abs(li.qty - n) > 1e-9):
        # QA F2: the till records which phone left — picking the oldest unit put the wrong IMEI on
        # the sale (warranty, theft checks). The serial is asked for wherever a serialized unit moves.
        raise HTTPException(422, f"Scan the IMEI / serial of each '{part.name}' sold "
                                 f"({len(units)} of {li.qty:g} entered)")
    for u in units:
        u.status = "sold"
        serial_log.record(db, u, "sold", ref_type="sale", ref_id=sale.id,
                          label=f"Sold on {sale.sale_number or 'a counter sale'}", actor_id=current.id)
    return units


# ───────────────────────────── RECEIPT ─────────────────────────────
class ReceiptEmailIn(BaseModel):
    email: Optional[str] = Field(default=None, max_length=254)   # blank → the sale's client's email


def sale_tax_added(sale: Sale, lines: list) -> float:
    """Tax added on top of the lines: the total less the lines after the discount (B5)."""
    tax = q2(float(sale.total or 0) - (sum(float(ln.total or 0) for ln in lines) - float(sale.discount or 0)))
    return tax if tax > 0.005 else 0.0


async def receipt_taxes(db, org, lines: list) -> list[dict]:
    """The tax on a receipt, one row per tax: name, rate, amount and whether it is inside the
    prices. A GST / VAT price-included sale used to print no tax at all (QA wave 3), and a tax
    invoice must show it. A line keeps its rate and mode; the name is the shop's tax at that rate."""
    from backend.models import Tax
    from backend.services.regions import COUNTRY_TAX
    rows: dict = {}
    for ln in lines:
        amt = float(ln.tax or 0)
        if abs(amt) < 0.005 or not ln.tax_rate:
            continue
        key = (round(float(ln.tax_rate), 4), (ln.tax_mode or "imposed") == "included")
        rows[key] = rows.get(key, 0.0) + amt
    if not rows:
        return []
    taxes = (await db.execute(select(Tax).where(Tax.org_id == org.id).order_by(
        Tax.is_default.desc(), Tax.active.desc()))).scalars().all() if org else []
    fallback = COUNTRY_TAX.get((getattr(org, "country", None) or "").upper(), ("Tax",))[0]

    def name(rate):
        return next((t.name for t in taxes if abs(float(t.rate or 0) - rate) < 1e-6), None) or fallback
    return [{"name": name(rate), "rate": rate, "amount": q2(amt), "included": inc}
            for (rate, inc), amt in sorted(rows.items(), key=lambda kv: (not kv[0][1], -kv[0][0]))]


async def shop_tax_id(db, org) -> Optional[dict]:
    """The shop's own tax number for receipts ({label, value}), from its default legal entity;
    None when it hasn't set one. Australia calls it the ABN."""
    if not org:
        return None
    from backend.models import LegalEntity
    le = (await db.execute(select(LegalEntity).where(
        LegalEntity.org_id == org.id, LegalEntity.active == True).order_by(  # noqa: E712
        LegalEntity.is_default.desc(), LegalEntity.created_at))).scalars().first()
    value = ((le.vat_no or le.tax_id) if le else None) or None
    if not value:
        return None
    country = (getattr(org, "country", None) or "").upper()
    if country == "AU":
        label = "ABN"
    else:
        from backend.services.regions import COUNTRY_TAX
        label = f"{COUNTRY_TAX.get(country, ('Tax',))[0]} no." if country in COUNTRY_TAX else "Tax no."
    return {"label": label, "value": value.strip()}


def receipt_text(org_name: str, sale: Sale, lines: list, sym: str, tz: Optional[str] = None,
                 serials: Optional[dict] = None, gift_card: float = 0,
                 taxes: Optional[list] = None, tax_id: Optional[dict] = None,
                 payments: Optional[list] = None) -> str:
    """The customer's receipt in plain words — what was bought and what was paid. Never cost
    or profit (that's the shop's business, not the customer's)."""
    def m(v):
        v = float(v or 0)
        return f"{sym}{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{sym}{v:,.2f}"
    when = ""
    if sale.created_at:   # stored as naive UTC; the customer reads it in the shop's time
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo
        at = sale.created_at.replace(tzinfo=_tz.utc)
        try:
            at = at.astimezone(ZoneInfo(tz)) if tz else at
        except Exception:
            pass
        when = at.strftime("%d %b %Y, %H:%M")
    out = [org_name] + ([f"{tax_id['label']} {tax_id['value']}"] if tax_id else []) \
        + [f"Receipt {sale.sale_number}" + (f" · {when}" if when else ""), ""]
    for ln in lines:
        qty = ln.qty or 1
        qty_s = f"{qty:g} × " if qty != 1 else ""
        out.append(f"{qty_s}{ln.description or ln.kind}  {m(ln.total)}")
        for sn in (serials or {}).get(ln.id, []):
            out.append(f"  IMEI / SN {sn}")
    if float(sale.discount or 0):
        out.append(f"Discount  −{m(sale.discount)}")
    tax = sale_tax_added(sale, lines)
    if tax:
        out.append(f"Tax  {m(tax)}")
    out += ["", f"Total  {m(sale.total)}"]
    for t in taxes or []:
        if t["included"]:
            out.append(f"Includes {t['name']} {t['rate']:g}%  {m(t['amount'])}")
    if gift_card:
        out.append(f"Gift card  −{m(gift_card)}")
    if payments and len(payments) > 1:        # split payment: each method and what it paid
        for p in payments:
            out.append(f"Paid by {p['account_name']}  {m(p['amount'])}")
    out += ["Paid" if sale.paid else "Not paid yet", "", "Thank you!"]
    return "\n".join(out)


@router.get("/{sale_id}/receipt")
async def sale_receipt(
    sale_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """The receipt for the after-sale Print / Email / WhatsApp choices."""
    from backend.models import Client, Organisation
    sale = await _load_sale(db, current, sale_id)
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    lines = (await db.execute(select(SaleLine).where(SaleLine.sale_id == sale.id))).scalars().all()
    client = (await db.execute(select(Client).where(
        Client.id == sale.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if sale.client_id else None
    from backend.services.currency import _base
    from backend.services.auth import has_perm
    from backend.services.dates import utc_iso
    contact = await has_perm(db, current, "can_view_client_info")
    sym = _base(org)["symbol"]
    serials = await _line_serials(db, current.org_id, lines)
    gift = await sale_gift_card_paid(db, sale.id)
    taxes = await receipt_taxes(db, org, lines)
    tax_id = await shop_tax_id(db, org)
    pays = [{"account_name": p["account_name"], "payment_option": p["payment_option"], "amount": p["amount"]}
            for p in await sale_payments(db, sale)]
    return {
        "payments": pays,
        "sale_number": sale.sale_number, "shop_name": org.name if org else "",
        "total": sale.total, "discount": sale.discount, "paid": sale.paid,
        # QA 21 Dec 2026 (M6): what went back, so a refunded sale's receipt doesn't say "Paid"
        "refunded": (await _refunded_by_sale(db, [sale.id])).get(sale.id, 0.0) if sale.paid else 0.0,
        "tax": sale_tax_added(sale, lines), "gift_card": gift,
        "tax_lines": taxes, "shop_tax_id": tax_id,     # QA wave 3: GST / VAT inside the prices, ABN / VAT no.
        "created_at": utc_iso(sale.created_at),   # launch B6: "Z" so the browser reads UTC
        "lines": [{"description": ln.description, "qty": ln.qty, "total": ln.total, "tax": ln.tax,
                   "serials": serials.get(ln.id, [])} for ln in lines],
        # how to reach the customer needs its right; the email can still be sent without showing it
        "client_email": client.email if client and contact else None,
        "client_phone": client.phone if client and contact else None,
        "has_client_email": bool(client and client.email),
        "text": receipt_text(org.name if org else "", sale, lines, sym, getattr(org, "timezone", None),
                             serials=serials, gift_card=gift, taxes=taxes, tax_id=tax_id, payments=pays),
    }


async def _line_serials(db, org_id: str, lines: list, still_sold: bool = False) -> dict:
    """QA F2: line id → the serials / IMEIs that line sold, for the receipt (warranty claims).
    still_sold: only the units not returned yet."""
    from backend.models import SerializedItem
    ids = {ln.id: list((ln.stock_draws or {}).get("serials") or []) for ln in lines}
    wanted = {u for v in ids.values() for u in v}
    if not wanted:
        return {}
    q = select(SerializedItem.id, SerializedItem.serial_number).where(
        SerializedItem.org_id == org_id, SerializedItem.id.in_(wanted))
    if still_sold:
        q = q.where(SerializedItem.status == "sold")
    sn = dict((await db.execute(q)).all())
    return {lid: [sn[u] for u in us if u in sn] for lid, us in ids.items() if us}


@router.post("/{sale_id}/receipt/email")
async def email_sale_receipt(
    sale_id: str, data: ReceiptEmailIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_sales")),
):
    """Email the receipt (connected Gmail/Outlook first, then SMTP, else the simulated adapter)."""
    rc = await sale_receipt(sale_id, db, current)
    from backend.models import Client
    known = (await db.execute(select(Client.email).join(Sale, Sale.client_id == Client.id).where(
        Sale.id == sale_id, Sale.org_id == current.org_id))).scalar() if not (data.email or "").strip() else None
    to = (data.email or known or "").strip()
    if not to or "@" not in to:
        raise HTTPException(422, "Add an email address for the receipt")
    from backend.services.notifications import _adapter_for, notif_creds, try_oauth_email
    subject = f"Your receipt {rc['sale_number']}" + (f" from {rc['shop_name']}" if rc["shop_name"] else "")
    result = await try_oauth_email(db, current.org_id, recipient=to, subject=subject, body=rc["text"])
    if result is None:
        try:
            await _adapter_for("email", await notif_creds(db, current.org_id, "email")).send(
                recipient=to, subject=subject, body=rc["text"], html=False)
        except Exception:
            raise HTTPException(502, "Couldn't send the email. Check the shop's email settings and try again.")
    from backend.services.auth import has_perm
    shown = bool((data.email or "").strip()) or await has_perm(db, current, "can_view_client_info")
    return {"ok": True, "recipient": to if shown else "the customer"}


# ───────────────────────────── STOCKTAKE ─────────────────────────────
# ii144c (council 2026-10-25 item 11): a count can cover a warehouse, one bin, one category or every
# bin line by line (by_bin); blind counts hide book quantities from the counter; a scanned serial
# counts once (stocktake_serials); scans and imports match SKU, code, barcode, MPN or a unit serial;
# a bin label scanned mid-count says which bin the next scans are in; uncounted lines are kept or
# set to zero on posting; an unposted count is a draft that can be resumed or discarded.

async def _st_rows(db, part_id, st) -> list:
    """The product's rows a count is about: its own warehouse's, never another one's at the address."""
    return await stock_rows.of_warehouse(db, await stock_rows.rows(db, part_id, st.location_id), st.location_id,
                                         st.warehouse_id)


async def _st_stock_row(db, part_id, st, bin_id=None, *, unbinned=False):
    """144bh — the system quantity a count is compared with, or None when the place holds no row
    for the product. ii144a: stock is one row per bin — a bin count reads that bin, any other count
    the sum of the warehouse's rows (`_st_rows`).
    ii144c: `unbinned` (a by-bin count's no-bin line) reads only the unbinned ones."""
    if bin_id:
        row = await stock_rows.row_for(db, part_id, st.location_id, bin_id)
        return None if row is None else float(row.qty_available or 0)
    if unbinned:
        found = [r for r in await _st_rows(db, part_id, st) if r.bin_id is None]
        return float(sum(r.qty_available or 0 for r in found)) if found else None
    found = await _st_rows(db, part_id, st)
    return float(sum(r.qty_available or 0 for r in found)) if found else None


async def _mark_counted(db, st, line) -> None:
    """W3-D: a line's book quantity is read when it is counted, and its variance is the count
    minus that book. Posting applies the variance to the book as it is then, so stock that moves
    after the count (a job taking 2) isn't put back, and stock that moved before it isn't taken twice."""
    line_bin = line.bin_id or st.bin_id
    book = await _st_stock_row(db, line.part_id, st, line_bin, unbinned=bool(st.by_bin and not line_bin))
    line.system_qty = book or 0
    line.variance = round((line.counted_qty or 0) - line.system_qty, 3)


class StocktakeIn(BaseModel):
    location_id: Optional[str] = None
    warehouse_id: Optional[str] = None      # Build 91: warehouses are the real address
    bin_id: Optional[str] = None
    note: Optional[str] = None
    kind: str = "full"                      # full|partial
    category_id: Optional[str] = None       # ii144c: count one category only
    blind: bool = False                     # ii144c: the counter doesn't see book quantities
    by_bin: bool = False                    # ii144c: one line per product per bin


@st_router.post("", status_code=201)
async def start_stocktake(
    data: StocktakeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Snapshot system quantities for the warehouse (or one bin) into count lines.

    Build 91: a *partial* count only seeds the lines you actually intend to count, so an
    uncounted line in a partial stocktake is not treated as "zero on the shelf" when it
    posts. A *full* count seeds everything the warehouse holds.
    """
    from backend.models import Category
    from backend.services import warehouses as _wh
    w = await _wh.guard_action(db, current, "stocktake",
                               warehouse_id=data.warehouse_id, location_id=data.location_id)
    if not w:
        raise HTTPException(422, "Pick a location to count")
    if data.bin_id and not data.warehouse_id:      # a bin is counted in its own warehouse
        w = await _wh.guard_action(db, current, "stocktake", warehouse_id=await stock_rows.warehouse_for(
            db, w.location_id, (await stock_rows.check_bin(db, current.org_id, w.location_id, data.bin_id)).id))
    await stock_places.require(db, current, w.location_id, w.id)
    if data.kind not in ("full", "partial"):
        raise HTTPException(422, "kind must be full|partial")
    if data.bin_id:      # ii144a: this shop's bin, at this warehouse's location
        await stock_rows.check_bin(db, current.org_id, w.location_id, data.bin_id)
    if data.category_id and not (await db.execute(select(Category.id).where(
            Category.id == data.category_id, Category.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(404, "Category not found")

    st = Stocktake(org_id=current.org_id, location_id=w.location_id, warehouse_id=w.id,
                   bin_id=data.bin_id, note=data.note, kind=data.kind, category_id=data.category_id,
                   blind=data.blind, by_bin=data.by_bin and not data.bin_id,
                   created_by_id=current.id)
    db.add(st)
    await db.flush()
    seeded = 0
    if data.kind == "full":
        if data.bin_id:
            # ii144a: one bin — its own rows (bin rows aren't warehouse-tagged)
            rows = (await db.execute(select(StockLevel).where(StockLevel.bin_id == data.bin_id))).scalars().all()
        else:
            # every row at the address that is in this warehouse, also older ones that don't say so
            rows = await stock_rows.of_warehouse(db, (await db.execute(select(StockLevel).where(
                StockLevel.location_id == w.location_id))).scalars().all(), w.location_id, w.id)
        # products with no quantity (Track inventory off) aren't counted
        counted = await stock_rows.tracked_ids(db, {r.part_id for r in rows if r.part_id}, lock=False)
        rows = [r for r in rows if r.part_id in counted]
        if data.category_id and rows:
            in_cat = set((await db.execute(select(Part.id).where(
                Part.id.in_({r.part_id for r in rows}), Part.category_id == data.category_id))).scalars().all())
            rows = [r for r in rows if r.part_id in in_cat]
        # ii144a: a warehouse count has one line per product (all its bins together); a bin count
        # one line per product in that bin — so a scan always lands on the one line it means.
        # ii144c: a by-bin count has one line per product per bin (plus its unbinned stock).
        per_line: dict = {}
        # an archived or merged-away product is listed only while some of it is still here
        here: dict = {}
        for sl in rows:
            here[sl.part_id] = here.get(sl.part_id, 0) + abs(sl.qty_available or 0)
        gone = set((await db.execute(select(Part.id).where(
            Part.id.in_([p for p, n in here.items() if not n]), Part.active.is_(False)))).scalars().all())
        for sl in rows:
            if sl.part_id in gone:
                continue
            key = (sl.part_id, sl.bin_id if st.by_bin else data.bin_id)
            per_line[key] = per_line.get(key, 0) + (sl.qty_available or 0)
        for (pid, bin_id), qty in per_line.items():
            if st.by_bin and not qty:
                continue          # an empty bin row isn't something to count
            db.add(StocktakeLine(stocktake_id=st.id, part_id=pid, bin_id=bin_id, system_qty=qty))
            seeded += 1
    await db.commit()
    return {"id": st.id, "kind": st.kind, "warehouse_id": w.id, "lines": seeded, "blind": st.blind,
            "by_bin": st.by_bin}


def _hide_book(st: Stocktake, reveal: bool = False) -> bool:
    """A blind count hides book quantities (and so variances) until someone reviews or posts it."""
    return bool(st.blind) and st.status != "posted" and not reveal


async def _may_reveal(db, current, reveal: bool) -> bool:
    """Only someone who can post counts may see a blind count's book quantities before posting."""
    if not reveal:
        return False
    from backend.services.auth import has_perm
    return await has_perm(db, current, "can_manage_inventory")


@st_router.get("/{st_id}")
async def get_stocktake(
    st_id: str,
    reveal: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id))).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    lines = (await db.execute(select(StocktakeLine, Part.name)
        .join(Part, StocktakeLine.part_id == Part.id)
        .where(StocktakeLine.stocktake_id == st_id))).all()
    hide = _hide_book(st, await _may_reveal(db, current, reveal))
    return {"id": st.id, "status": st.status, "location_id": st.location_id, "bin_id": st.bin_id,
            "kind": st.kind, "blind": st.blind, "by_bin": st.by_bin, "category_id": st.category_id,
            "lines": [{"id": l.id, "part_id": l.part_id, "part_name": name, "bin_id": l.bin_id,
                       "system_qty": None if hide else l.system_qty, "counted_qty": l.counted_qty,
                       "variance": None if hide else l.variance} for l, name in lines]}


class CountIn(BaseModel):
    counted_qty: Optional[Qty]      # null = not counted after all


@st_router.patch("/{st_id}/lines/{line_id}")
async def set_count(
    st_id: str, line_id: str, data: CountIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    # verify the parent stocktake belongs to the caller's org (StocktakeLine has no org_id)
    st = await _load_open_stocktake(db, current, st_id)
    line = (await db.execute(select(StocktakeLine).where(
        StocktakeLine.id == line_id, StocktakeLine.stocktake_id == st_id))).scalar_one_or_none()
    if not line:
        raise HTTPException(404, "Count line not found")
    if data.counted_qty is None:
        line.counted_qty, line.variance = None, 0
        await db.commit()
        return {"ok": True, "variance": None}
    if data.counted_qty < 0:
        raise HTTPException(422, "A count can't be negative")
    part = (await db.execute(select(Part).where(Part.id == line.part_id))).scalar_one_or_none()
    if part:
        stock_rows.check_whole(part, data.counted_qty)
    line.counted_qty = data.counted_qty
    await _mark_counted(db, st, line)
    await db.commit()
    return {"ok": True, "variance": None if _hide_book(st) else line.variance}


class PostIn(BaseModel):
    uncounted: str = "keep"     # ii144c: keep = leave book qty | zero = nothing on the shelf


@st_router.post("/{st_id}/post")
async def post_stocktake(
    st_id: str,
    data: Optional[PostIn] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Post every counted variance as one signed adjustment per line. ii144c: `uncounted="zero"`
    counts every line nobody counted as 0 first (a full count where unlisted means not there)."""
    data = data or PostIn()
    if data.uncounted not in ("keep", "zero"):
        raise HTTPException(422, "uncounted must be keep|zero")
    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    if st.status == "posted":
        raise HTTPException(409, "Stocktake is already posted")
    # Claim the post first: a second click sent while the first is in flight applies nothing.
    won = await db.execute(sa_update(Stocktake).where(
        Stocktake.id == st.id, Stocktake.status != "posted")
        .values(status="posted").execution_options(synchronize_session=False))
    if won.rowcount != 1:
        raise HTTPException(409, "Stocktake is already posted")
    if data.uncounted == "zero":
        for l in (await db.execute(select(StocktakeLine).where(
                StocktakeLine.stocktake_id == st_id, StocktakeLine.counted_qty.is_(None)))).scalars().all():
            l.counted_qty = 0
            await _mark_counted(db, st, l)      # counted as nothing now, against the book now
    lines = (await db.execute(select(StocktakeLine).where(
        StocktakeLine.stocktake_id == st_id,
        StocktakeLine.counted_qty.is_not(None)))).scalars().all()
    # QA F2 / W3-D: each line's variance was taken against the book when it was counted
    # (_mark_counted), and is applied to the book as it is now. The product's rows are locked
    # first so a sale can't land between reading and adjusting.
    await stock_locks.hold(db, [(l.part_id, st.location_id) for l in lines])
    held = {pid: await stock_rows.of_warehouse(db, await stock_rows.rows(db, pid, st.location_id, lock=True),
                                               st.location_id, st.warehouse_id)
            for pid in sorted({l.part_id for l in lines})}

    def _on_shelf(l) -> float:
        line_bin = l.bin_id or st.bin_id
        if line_bin:
            target = [r for r in held[l.part_id] if r.bin_id == line_bin]
        elif st.by_bin:
            target = [r for r in held[l.part_id] if r.bin_id is None]
        else:
            target = held[l.part_id]
        return sum(max(float(r.qty_available or 0), 0) for r in target)

    # H-09: re-base against the current book any line that ANOTHER stock take has re-stated since
    # this one began. A sale or write-off between count and post is a real movement the variance
    # (count − book-at-count) correctly absorbs; but another count doesn't move stock, it RESTATES
    # the book, so applying this count's variance on top double-counts — two counts of 20 against a
    # book of 25 dropped stock to 15 instead of 20. For those lines we set the shelf to the counted
    # number (Orderry's rule), which is also idempotent: re-posting changes nothing.
    rival_parts: set = set()
    if lines:
        rival_parts = set((await db.execute(select(StockMovement.part_id).where(
            StockMovement.org_id == current.org_id, StockMovement.location_id == st.location_id,
            StockMovement.ref_type == "stocktake", StockMovement.ref_id != st.id,
            or_(StockMovement.warehouse_id == st.warehouse_id, StockMovement.warehouse_id.is_(None),
                st.warehouse_id is None),
            StockMovement.created_at >= st.created_at,
            StockMovement.part_id.in_({l.part_id for l in lines})))).scalars().all())
    for l in lines:
        if l.part_id in rival_parts and l.counted_qty is not None:
            l.variance = round((l.counted_qty or 0) - _on_shelf(l), 3)

    # Audit INV-01: a shortage is applied to the book as it is now, so stock that left after the
    # count can leave less on the shelf than the count says is missing (counted 3 of 5, then 4
    # written off: −2 against 1). That count no longer describes the shelf — taking it would drive
    # stock negative and skew the next receipt's moving average — so nothing posts until those
    # lines are recounted (a recount reads the book again).
    stale = []
    for l in lines:
        if not l.variance or l.variance > 0:
            continue
        on_shelf = _on_shelf(l)
        if -l.variance > on_shelf + 1e-9:
            stale.append((l, on_shelf))
    if stale:
        names = dict((await db.execute(select(Part.id, Part.name).where(
            Part.id.in_({l.part_id for l, _ in stale}), Part.org_id == current.org_id))).all())
        what = "; ".join(f"{names.get(l.part_id, 'a product')} (counted {l.counted_qty:g}, "
                         f"{on_shelf:g} left in stock now)" for l, on_shelf in stale)
        await db.rollback()
        raise HTTPException(409, f"Stock left after these were counted, so the count no longer fits "
                                 f"what's in stock: {what}. Recount them, then post.")
    adjusted = 0
    scanned = await _scanned_units(db, current, st)
    parts = {p.id: p for p in (await db.execute(select(Part).where(
        Part.id.in_({l.part_id for l in lines}), Part.org_id == current.org_id))).scalars().all()}
    for l in lines:
        line_bin = l.bin_id or st.bin_id
        part = parts.get(l.part_id)
        # a plain count (not bin by bin, not one bin) of a serialized product: its units say which bins
        by_unit = bool(part is not None and part.serialized and not line_bin and not st.by_bin)
        if not l.variance and not by_unit:
            continue
        # Build 91: a product found on the shelf that the system had no row for gets one — posting
        # the count is what brings registered unknowns into stock. ii144a: a bin's line adjusts that
        # bin's row; a shortage on a location count is drawn across its bins (never below zero).
        # ii144c: a by-bin count's no-bin line is the unbinned stock only. `moves` = [(bin, ±qty)].
        if line_bin:
            await stock_rows.check_bin(db, current.org_id, st.location_id, line_bin)
        unit_cost = float((part.avg_cost or part.cost_price or 0) if part else 0)
        if by_unit:
            moves = await _post_by_unit(db, current, st, l, scanned.get(l.id, []))
        elif line_bin or l.variance > 0:
            # a surplus with no bin named goes to the default bin; a by-bin count's no-bin line said unbinned
            to = line_bin or (None if st.by_bin else await stock_rows.landing_bin(
                db, current.org_id, st.location_id, warehouse_id=st.warehouse_id))
            await stock_rows.add(db, l.part_id, st.location_id, l.variance, bin_id=to,
                                 warehouse_id=None if to else await stock_rows.elsewhere(db, st.location_id, st.warehouse_id))
            moves = [(to, l.variance)]
        elif st.by_bin:      # the no-bin line of a by-bin count: only the unbinned rows, none below zero (checked above)
            loose = [r for r in await _st_rows(db, l.part_id, st) if r.bin_id is None]
            moves = [(b, -q) for b, q in stock_rows.per_bin(
                await stock_rows.draw(db, l.part_id, st.location_id, -l.variance, only=loose))]
        else:
            moves = [(b, -q) for b, q in stock_rows.per_bin(
                await stock_rows.draw(db, l.part_id, st.location_id, -l.variance, only=await _st_rows(db, l.part_id, st)))]
        moved = round(sum(q for _b, q in moves), 6)
        # council M3: the cost layers follow the shelf. A shortage drains layers the way a write-off
        # does (FIFO / FEFO, locked); a surplus gets its own layer at the average cost. Before this
        # the layers kept units the count said were gone, and the next sale drew COGS from them.
        if part is not None and moved < 0:
            from backend.services.stock_writeoff import consume_layers
            cost = await consume_layers(db, part=part, location_id=st.location_id, qty=-moved,
                                        warehouse_id=st.warehouse_id)
            unit_cost = cost / -moved if moved else unit_cost
        elif part is not None and moved > 0:
            into = next(b for b, q in moves if q > 0)
            from decimal import Decimal as _D

            from backend.models import StockItemBatch
            db.add(StockItemBatch(org_id=current.org_id, part_id=l.part_id, location_id=st.location_id,
                                  warehouse_id=st.warehouse_id or await stock_rows.warehouse_for(db, st.location_id, into),
                                  bin_id=into, unit_cost=_D(str(unit_cost)),
                                  qty_received=_D(str(moved)), qty_remaining=_D(str(moved))))
        for b, q in moves:
            db.add(StockMovement(part_id=l.part_id, location_id=st.location_id,
                                 warehouse_id=st.warehouse_id, bin_id=b,
                                 movement_type="adjust", qty=q,
                                 unit_cost=unit_cost,
                                 ref_type="stocktake", ref_id=st.id, created_by_id=current.id))
        adjusted += 1 if l.variance else 0
    await _settle_counted_units(db, current, st, lines, parts, scanned)
    warnings = await _fit_holds_to_shelf(db, current, st,
                                         sorted({l.part_id for l in lines if l.variance and l.variance < 0}))
    st.status = "posted"
    st.posted_at = now_utc()
    from backend.routers.feed import log_system_event
    await log_system_event(db, current.org_id, "stocktake", st.id,
                           f"Stock take posted: {adjusted} adjustment{'' if adjusted == 1 else 's'}"
                           + (f". {' '.join(warnings)}" if warnings else ""))
    await db.commit()
    out = {"ok": True, "adjustments": adjusted}
    if warnings:
        out["warnings"] = warnings
    return out


async def _fit_holds_to_shelf(db, current, st: Stocktake, part_ids: list) -> list[str]:
    """Follow-up of #207: a count that finds fewer units than are reserved used to leave
    `qty_reserved` above on-hand, so the shelf showed negative free stock and every hold looked
    covered while some of them could never be picked.

    The count is not refused: it is what is physically on the shelf, and refusing it would leave the
    book wrong with no way to correct it. Reservations already work this way — a hold can only be
    placed on free stock (inventory.reserve), a transfer can't box held units, and a job can't take
    another job's hold without override — so after a count the holds are trimmed to what is there,
    the newest hold first (expired holds before live ones): the job that asked first keeps its
    units. The trimmed amount is released with an `unreserve` movement naming the stocktake, and
    the poster gets one sentence per product saying which jobs lost how many units (also on the
    stocktake's feed event). Returns those sentences."""
    from backend.models import Order, StockLevel, StockReservation
    out: list[str] = []
    now = now_utc()
    for pid in part_ids:
        avail, held = (await db.execute(select(
            func.coalesce(func.sum(StockLevel.qty_available), 0),
            func.coalesce(func.sum(StockLevel.qty_reserved), 0)).where(
            StockLevel.part_id == pid, StockLevel.location_id == st.location_id))).one()
        avail, held = max(float(avail or 0), 0.0), float(held or 0)
        excess = held - avail
        if excess <= 1e-9:
            continue
        holds = (await db.execute(select(StockReservation).where(
            StockReservation.org_id == current.org_id, StockReservation.part_id == pid,
            StockReservation.location_id == st.location_id, StockReservation.released == False)  # noqa: E712
            .with_for_update().execution_options(populate_existing=True))).scalars().all()
        holds = sorted(holds, key=lambda h: (not (h.expires_at and h.expires_at < now),
                                             -(h.created_at or datetime.min).timestamp(), h.id))
        left, cut = excess, []
        for h in holds:
            if left <= 1e-9:
                break
            take = min(float(h.qty or 0), left)
            if take <= 1e-9:
                continue
            h.qty = q4(float(h.qty or 0) - take)
            if float(h.qty) <= 1e-9:
                h.released = True
            left -= take
            cut.append((h.order_id, take, float(h.qty)))
        # the whole excess comes off the location's reserved (also any that no hold row explains)
        await stock_rows.reserve(db, pid, st.location_id, -excess, ref_type="stocktake", ref_id=st.id)
        name = (await db.execute(select(Part.name).where(Part.id == pid))).scalar_one_or_none() or "a product"
        nums = dict((await db.execute(select(Order.id, Order.order_number).where(
            Order.id.in_([o for o, _t, _k in cut if o] or [""])))).all())
        who = ", ".join((f"job {nums.get(o) or '?'}" if o else "a hold with no job") + f" lost {t:g}"
                        + (f" (keeps {k:g})" if k > 1e-9 else "") for o, t, k in cut) or "no hold named them"
        out.append(f"Only {avail:g} of “{name}” counted but {held:g} were reserved, so {excess:g} "
                   f"reserved {'unit was' if excess == 1 else 'units were'} released: {who}.")
    return out


async def _scanned_units(db, current, st: Stocktake) -> dict:
    """{line id: [(unit, newer), …]} for the serials scanned in this count. `newer`: the unit was
    sold, used or moved after it was scanned, so its books are more recent than the count of it."""
    from backend.models import SerialEvent, SerializedItem, StocktakeSerial
    rows = (await db.execute(select(StocktakeSerial, SerializedItem)
        .join(SerializedItem, SerializedItem.id == StocktakeSerial.serialized_item_id)
        .where(StocktakeSerial.stocktake_id == st.id, SerializedItem.org_id == current.org_id)
        .order_by(StocktakeSerial.created_at)
        .with_for_update(of=SerializedItem).execution_options(populate_existing=True))).all()
    last = dict((await db.execute(select(SerialEvent.item_id, func.max(SerialEvent.created_at)).where(
        SerialEvent.item_id.in_([u.id for _ss, u in rows]), SerialEvent.kind != "counted")
        .group_by(SerialEvent.item_id))).all()) if rows else {}
    out: dict = {}
    for ss, unit in rows:
        out.setdefault(ss.line_id, []).append((unit, bool(last.get(unit.id) and last[unit.id] > ss.created_at)))
    return out


def _restore_found(db, current, st: Stocktake, found: list, room: float, bin_id: Optional[str]) -> list:
    """Scanned units the books had as sold or written off are back in stock in `bin_id`: as many as
    the counted quantity has `room` for. Returns them."""
    from backend.services import serial_log
    back = [u for u, newer in found if u.status in ("sold", "written_off") and not newer]
    back = back[:max(int(room + 1e-6), 0)]
    for u in back:
        u.status = "in_stock"
        u.location_id, u.bin_id = st.location_id, bin_id
        serial_log.record(db, u, "restored", ref_type="stocktake", ref_id=st.id,
                          label="Found in a stock take", actor_id=current.id)
    return back


def _write_off_missing(db, current, st: Stocktake, units: list, seen: set, qty: float) -> list:
    """`units` in stock but only `qty` counted: write off the difference, unscanned units first, newest
    first. Returns the units that are left."""
    from backend.services import serial_log
    order = sorted(units, key=lambda u: u.created_at, reverse=True)
    order.sort(key=lambda u: u.id in seen)
    n = max(int(round(len(units) - qty)), 0)
    for u in order[:n]:
        u.status = "written_off"
        serial_log.record(db, u, "written_off", ref_type="stocktake", ref_id=st.id,
                          label="Not found in a stock take", actor_id=current.id)
    return order[n:]


async def _post_by_unit(db, current, st: Stocktake, line, found: list) -> list:
    """Post a plain count (the whole warehouse, no bins) of a serialized product. The count says how
    many there are, not where, so each unit keeps the bin its passport names and the bins' quantities
    follow the units: a found unit goes to the default bin, a missing one comes out of its own bin.
    Stock no serial explains (from before serials were turned on) stays where it is, and a surplus of it
    goes to the default bin. Returns the changes made, [(bin, ±qty), …], which add up to the variance."""
    from backend.models import SerializedItem, StorageBin
    loc = st.location_id
    rows = await _st_rows(db, line.part_id, st)      # the same rows the count was compared with
    own_only = bool(st.warehouse_id) and len(await stock_rows.product_warehouses(db, loc)) > 1
    units = list((await db.execute(select(SerializedItem).where(
        SerializedItem.org_id == current.org_id, SerializedItem.part_id == line.part_id,
        SerializedItem.location_id == loc, SerializedItem.status == "in_stock")
        .with_for_update())).scalars().all())
    bins = {b.id: b for b in (await db.execute(select(StorageBin).where(
        StorageBin.id.in_({u.bin_id for u in units if u.bin_id}), StorageBin.org_id == current.org_id,
        StorageBin.location_id == loc, StorageBin.active == True))).scalars().all()}  # noqa: E712
    if own_only:
        base = await stock_rows.warehouse_for(db, loc)
        units = [u for u in units if st.warehouse_id == (
            (bins[u.bin_id].warehouse_id if u.bin_id in bins else u.warehouse_id) or base)]
    to = await stock_rows.landing_bin(db, current.org_id, loc, warehouse_id=st.warehouse_id)
    for u in units:
        if u.bin_id and u.bin_id not in bins:      # a bin deleted since
            u.bin_id = to
    held: dict = {}
    for r in rows:
        held[r.bin_id] = held.get(r.bin_id, 0.0) + float(r.qty_available or 0)
    total = sum(held.values()) + float(line.variance or 0)
    seen = {u.id for u, _newer in found}
    units += _restore_found(db, current, st, found, total - sum(u.id in seen for u in units), to)
    units = _write_off_missing(db, current, st, units, seen, total)

    want: dict = {}
    for u in units:
        want[u.bin_id] = want.get(u.bin_id, 0.0) + 1
    spare = max(total - len(units), 0.0)           # stock without a serial
    for b, q in reversed(list(held.items())):
        keep = min(max(q - want.get(b, 0.0), 0.0), spare)
        want[b] = want.get(b, 0.0) + keep
        spare -= keep
    if spare > 1e-9:
        want[to] = want.get(to, 0.0) + spare
    moves = [(b, round(want.get(b, 0.0) - held.get(b, 0.0), 6)) for b in dict.fromkeys([*held, *want])]
    moves = [(b, q) for b, q in moves if abs(q) > 1e-6]
    for b, q in moves:
        if q < 0:
            await stock_rows.draw(db, line.part_id, loc, -q, only=[r for r in rows if r.bin_id == b])
        else:
            await stock_rows.add(db, line.part_id, loc, q, bin_id=b,
                                 warehouse_id=None if b else await stock_rows.elsewhere(db, loc, st.warehouse_id))
    return moves


async def _settle_counted_units(db, current, st: Stocktake, lines: list, parts: dict, scanned: dict) -> None:
    """ii144c — keep the units in step with the posted quantities, so per-bin stock equals the units
    in each bin. For a line that names a bin (one bin, or bin by bin; the no-bin line of a by-bin count
    is the unbinned stock):
    - a scanned unit that the books had in another bin of this location moves to the counted bin; if
      its old bin wasn't counted in this stocktake, one is taken off that bin too (otherwise that
      bin's own count already shows it missing);
    - a scanned unit the books had as sold or written off is back in stock (the count added it);
    - a serialized product's units beyond the counted quantity are written off: unscanned, newest first.
    A plain count's serialized products were settled with their quantity (`_post_by_unit`); any other
    line names no bin, so its units stay where they are. Every unit scanned gets a line in its passport."""
    from backend.models import SerializedItem
    from backend.services import serial_log
    counted_bins = {(l.part_id, l.bin_id) for l in lines}
    seen = {u.id for found in scanned.values() for u, _newer in found}
    placed = [l for l in lines if l.bin_id or st.bin_id or st.by_bin]
    for line in placed:
        where = line.bin_id or st.bin_id
        for unit, newer in scanned.get(line.id, []):
            old = unit.bin_id
            if newer or unit.status != "in_stock" or unit.location_id != st.location_id or old == where:
                continue
            if (unit.part_id, old) not in counted_bins:
                try:
                    taken = await stock_rows.draw(db, unit.part_id, st.location_id, 1, bin_id=old,
                                                  only=[r for r in await stock_rows.rows(db, unit.part_id, st.location_id)
                                                        if r.bin_id == old])
                except stock_rows.NotEnoughStock:
                    taken = []
                for t_bin, t_qty in taken:
                    db.add(StockMovement(part_id=unit.part_id, location_id=st.location_id, bin_id=t_bin,
                                         movement_type="adjust", qty=-t_qty, ref_type="stocktake", ref_id=st.id,
                                         created_by_id=current.id))
            unit.bin_id = where
            serial_log.record(db, unit, "moved", ref_type="stocktake", ref_id=st.id,
                              label="Found in another bin in a stock take", actor_id=current.id)
    restored: set = set()
    for line in lines:
        part, found = parts.get(line.part_id), scanned.get(line.id, [])
        if part is None:
            continue
        if not part.serialized:      # units kept for a product without the serial flag
            if found and (line.variance or 0) > 0:
                to = line.bin_id or st.bin_id or (None if st.by_bin else await stock_rows.landing_bin(
                    db, current.org_id, st.location_id, warehouse_id=st.warehouse_id))
                restored |= {u.id for u in _restore_found(db, current, st, found, line.variance, to)}
        elif line in placed:
            where = line.bin_id or st.bin_id
            qty = sum(float(r.qty_available or 0) for r in await _st_rows(db, line.part_id, st)
                      if r.bin_id == where)
            units = list((await db.execute(select(SerializedItem).where(
                SerializedItem.org_id == current.org_id, SerializedItem.part_id == line.part_id,
                SerializedItem.location_id == st.location_id, SerializedItem.status == "in_stock",
                SerializedItem.bin_id == where if where else SerializedItem.bin_id.is_(None))
                .with_for_update())).scalars().all())
            back = _restore_found(db, current, st, found, qty - sum(u.id in seen for u in units), where)
            restored |= {u.id for u in back}
            _write_off_missing(db, current, st, units + back, seen, qty)
    for found in scanned.values():
        for unit, _newer in found:
            if unit.id not in restored:
                serial_log.record(db, unit, "counted", ref_type="stocktake", ref_id=st.id, actor_id=current.id)


@st_router.delete("/{st_id}")
async def discard_stocktake(
    st_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """ii144c — throw away a draft count. Nothing was adjusted, so nothing needs undoing."""
    from sqlalchemy import delete as sa_delete

    from backend.models import StocktakeSerial
    st = await _load_open_stocktake(db, current, st_id)
    await db.execute(sa_delete(StocktakeSerial).where(StocktakeSerial.stocktake_id == st.id))
    await db.execute(sa_delete(StocktakeLine).where(StocktakeLine.stocktake_id == st.id))
    await db.delete(st)
    await db.commit()
    return {"ok": True}


@st_router.get("")
async def list_stocktakes(
    search: Optional[str] = Query(None, max_length=200),     # the location, category, bin or note
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(100),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import Category, Location, StorageBin
    places = await stock_places.places_for(db, current)
    q = select(Stocktake).where(
        Stocktake.org_id == current.org_id, *places.conds(Stocktake.location_id, Stocktake.warehouse_id))
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(Stocktake.note.ilike(like),
                        Stocktake.location_id.in_(select(Location.id).where(Location.name.ilike(like))),
                        Stocktake.category_id.in_(select(Category.id).where(Category.name.ilike(like))),
                        Stocktake.bin_id.in_(select(StorageBin.id).where(StorageBin.name.ilike(like)))))
    total = (await db.execute(select(func.count()).select_from(q.with_only_columns(Stocktake.id).subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(Stocktake.created_at.desc(), Stocktake.id.desc())
                             .offset(skip).limit(_paging.clamp(limit)))).scalars().all()
    # Batch the lookups instead of 4 queries per stocktake (was up to 400 round-trips): resolve all
    # location + bin names in one query each, and both line counts in one grouped query.
    loc_ids = {s.location_id for s in rows if s.location_id}
    bin_ids = {s.bin_id for s in rows if s.bin_id}
    cat_ids = {s.category_id for s in rows if s.category_id}
    st_ids = [s.id for s in rows]
    loc_names = dict((await db.execute(select(Location.id, Location.name)
        .where(Location.id.in_(loc_ids)))).all()) if loc_ids else {}
    bin_names = dict((await db.execute(select(StorageBin.id, StorageBin.name)
        .where(StorageBin.id.in_(bin_ids)))).all()) if bin_ids else {}
    cat_names = dict((await db.execute(select(Category.id, Category.name)
        .where(Category.id.in_(cat_ids), Category.org_id == current.org_id))).all()) if cat_ids else {}
    counts: dict[str, tuple[int, int]] = {}
    if st_ids:
        for sid, n, counted in (await db.execute(
            select(StocktakeLine.stocktake_id, func.count(),
                   func.count(StocktakeLine.counted_qty))
            .where(StocktakeLine.stocktake_id.in_(st_ids))
            .group_by(StocktakeLine.stocktake_id))).all():
            counts[sid] = (n, counted)
    out = []
    for s in rows:
        n, counted = counts.get(s.id, (0, 0))
        out.append({"id": s.id, "status": s.status, "location_name": loc_names.get(s.location_id),
                    "bin_code": bin_names.get(s.bin_id) if s.bin_id else None,
                    "category_name": cat_names.get(s.category_id) if s.category_id else None,
                    "kind": s.kind, "blind": bool(s.blind), "by_bin": bool(s.by_bin),
                    "note": s.note, "lines": n, "counted": counted,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                    "posted_at": s.posted_at.isoformat() if s.posted_at else None})
    return {"items": out, "total": total}


# ── Build 91: stocktake depth ────────────────────────────────────────────────
class ScanIn(BaseModel):
    code: str = Field(max_length=500)   # barcode, SKU, MPN, a unit serial — or a bin label
    qty: Qty = 1                  # each scan adds this much (a blind count always adds one)
    bin_id: Optional[str] = None
    register_unknown: bool = False  # create a product for a code we don't recognise


async def _find_for_count(db, org_id: str, code: str):
    """(part, unit) a counted code means: a unit's serial first (it says exactly which unit), then
    the product's SKU, code, barcode or MPN. (None, None) when nothing matches."""
    from backend.models import SerializedItem
    from backend.services import scan_codes
    from backend.services.serial_intake import matches as _sn_matches
    scan = scan_codes.parse(code)    # ii144b: AIM prefix stripped; a GS1 label's (21) is the unit
    unit_codes = [t for t in (scan.serial, scan.clean) if t]
    unit = None
    if unit_codes:
        units = (await db.execute(select(SerializedItem).where(
            SerializedItem.org_id == org_id,
            or_(*[_sn_matches(SerializedItem.serial_number, t) for t in unit_codes]))
            .order_by(SerializedItem.created_at.desc()))).scalars().all()
        # a serial sold and later bought back has two rows: the live one is the one on the shelf
        unit = next((u for u in units if u.status in ("in_stock", "allocated_to_order")), units[0] if units else None)
    if unit:
        part = (await db.execute(select(Part).where(Part.id == unit.part_id, Part.org_id == org_id))).scalar_one_or_none()
        return part, unit
    part = (await db.execute(select(Part).where(
        Part.org_id == org_id, product_codes.matches_code(org_id, code, include_mpn=True))
        .order_by(Part.active.desc()))).scalars().first()   # ii144a: extra barcodes; ii144c: MPN
    return part, None


async def _count_line(db, st: Stocktake, part: Part, bin_id: Optional[str], *, is_unknown=False):
    """The one line a count of `part` in `bin_id` lands on, created (with the book quantity) when the
    count wasn't seeded with it."""
    line_bin = bin_id or st.bin_id
    line = (await db.execute(select(StocktakeLine).where(
        StocktakeLine.stocktake_id == st.id, StocktakeLine.part_id == part.id,
        StocktakeLine.bin_id == line_bin if line_bin else StocktakeLine.bin_id.is_(None)))).scalars().first()
    if line:
        return line
    await stock_rows.require_tracked(db, part, doing="there is nothing to count", moves=False)
    if line_bin and line_bin != st.bin_id:
        await stock_rows.check_bin(db, st.org_id, st.location_id, line_bin)
    if bin_id and not st.by_bin and not st.bin_id and await _can_go_by_bin(db, st):
        st.by_bin = True      # a partial count whose first scan is in a bin is counted bin by bin
    if bin_id and not st.by_bin and not st.bin_id:
        # a warehouse count has one line per product: a bin scanned on the way lands there too
        line = (await db.execute(select(StocktakeLine).where(
            StocktakeLine.stocktake_id == st.id, StocktakeLine.part_id == part.id))).scalars().first()
        if line:
            return line
        line_bin = None
    sl = await _st_stock_row(db, part.id, st, line_bin, unbinned=st.by_bin and not line_bin)
    line = StocktakeLine(stocktake_id=st.id, part_id=part.id, bin_id=line_bin, system_qty=sl or 0,
                         counted_qty=0, is_unknown=is_unknown or sl is None)
    db.add(line)
    await db.flush()
    return line


async def _can_go_by_bin(db, st: Stocktake) -> bool:
    """A partial count with nothing on it yet can still become a bin-by-bin count."""
    return st.kind == "partial" and not (await db.execute(select(StocktakeLine.id).where(
        StocktakeLine.stocktake_id == st.id).limit(1))).scalar_one_or_none()


async def _counted_once(db, st: Stocktake, line, unit) -> bool:
    """Remember that `unit` was counted in this stocktake. False when it already was (counts once)."""
    from backend.models import StocktakeSerial
    from backend.services.serial_intake import normalize as _sn_norm
    key = (_sn_norm(unit.serial_number)[0] or unit.serial_number)[:120]
    from backend.db.database import insert_ignore
    from backend.models import _uuid
    # insert-or-ignore on (stocktake, serial): two scanners on the same unit at once still count it once
    return await insert_ignore(db, StocktakeSerial, id=_uuid(), stocktake_id=st.id, line_id=line.id,
                               serial_key=key, serialized_item_id=unit.id, created_at=now_utc())


async def _uses_bins(db, st: Stocktake) -> bool:
    """Bins mean something to this count: the shop's setting is on, or it was started by bin."""
    from backend.services import bin_picks
    return bool(st.by_bin or st.bin_id or await bin_picks.enabled(db, st.org_id))


async def _bin_by_name(db, st: Stocktake, name: str):
    from backend.routers.bins import find_by_name
    return await find_by_name(db, st.org_id, name, location_id=st.location_id, warehouse_id=st.warehouse_id)


def _in_scope(st: Stocktake, part: Part) -> bool:
    return not st.category_id or part.category_id == st.category_id


@st_router.post("/{st_id}/scan")
async def scan_count(
    st_id: str, data: ScanIn, request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """One scan (`_scan_count`). Sent again with its Idempotency-Key, because the answer got lost, it
    still counts once."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "stocktake.scan", data,
                          lambda: _scan_count(st_id, data, db, current))


async def _scan_count(st_id: str, data: ScanIn, db: AsyncSession, current: Employee):
    """Count by scanning. Each scan *increments* the counted quantity rather than
    setting it, because that's how counting with a scanner actually works — you point
    it at each item as you pick it up.

    A code the system doesn't know is either rejected (so a typo can't silently invent
    stock) or, with `register_unknown`, registered as a new product and flagged on the
    count sheet so someone reviews it before posting.

    ii144c: a bin label, or a bin's typed name, answers {"bin": {...}}: the screen counts the next
    scans in that bin. A unit's serial counts once however often it is scanned; a blind count adds
    one per scan.
    """
    st = await _load_open_stocktake(db, current, st_id)
    code = data.code.strip()
    if not code:
        raise HTTPException(422, "Scan or type a code")

    from backend.routers.bins import find_by_code as _bin_by_code
    uses_bins = await _uses_bins(db, st)
    b = await _bin_by_code(db, current.org_id, code, names=False)
    if b and not uses_bins:
        raise HTTPException(409, f"“{code}” isn't a product code")   # setting off: never a new product either
    part = unit = None
    if not b:
        part, unit = await _find_for_count(db, current.org_id, code)
        if not part and uses_bins:
            b = await _bin_by_name(db, st, code)      # a product's own code wins over a bin's name
    if b:
        if b.location_id != st.location_id:
            raise HTTPException(409, f"Bin '{b.name}' is at another location")
        if st.bin_id and b.id != st.bin_id:
            raise HTTPException(409, f"This count is for one bin only, and '{b.name}' is another")
        if not st.by_bin and not st.bin_id and await _can_go_by_bin(db, st):
            st.by_bin = True
            await db.commit()
        return {"ok": True, "bin": {"id": b.id, "name": b.name}, "by_bin": bool(st.by_bin)}

    is_unknown = False
    if not part:
        if not data.register_unknown:
            raise HTTPException(404, f"Nothing matches “{code}”. Tick “register unknown” "
                                     f"to add it as a new product.")
        from backend.services import scan_codes
        _scan = scan_codes.parse(code)
        # a GS1 label registers its product number, not the unit's whole label (serial, batch…)
        code = ((_scan.gtin[1:] if _scan.gtin[0] == "0" else _scan.gtin) if _scan.gtin else _scan.clean) or code
        part = Part(org_id=current.org_id, name=f"Unknown item {code}", sku=code,
                    barcode=code, cost_price=0, sell_price=0, category_id=st.category_id)
        db.add(part)
        await db.flush()
        is_unknown = True
    if not _in_scope(st, part):
        raise HTTPException(409, f"“{part.name}” isn't in the category this count covers")

    scan_bin = data.bin_id
    if not scan_bin and unit and st.by_bin and unit.location_id == st.location_id and unit.bin_id:
        scan_bin = unit.bin_id      # a bin-by-bin count with no bin scanned yet: the unit's own bin
    if scan_bin:
        await stock_rows.check_bin(db, current.org_id, st.location_id, scan_bin)
    line = await _count_line(db, st, part, scan_bin, is_unknown=is_unknown)
    if line.counted_qty is None:
        line.counted_qty = 0
    duplicate = False
    if unit:
        duplicate = not await _counted_once(db, st, line, unit)
    if not duplicate:
        step = 1 if (st.blind or unit) else data.qty
        if step <= 0:
            raise HTTPException(422, "Quantity must be positive")
        stock_rows.check_whole(part, step)
        line.counted_qty = (line.counted_qty or 0) + step
    await _mark_counted(db, st, line)

    # a serialized unit that the system thinks lives somewhere else is worth flagging
    if unit:
        line.serialized_item_id = unit.id
        if st.warehouse_id and unit.warehouse_id and unit.warehouse_id != st.warehouse_id:
            line.serial_mismatch = True
            line.note = "System has this serial in a different warehouse"
        elif unit.status != "in_stock":
            line.serial_mismatch = True
            line.note = "System has this serial as not in stock"

    await db.commit()
    hide = _hide_book(st)
    return {"ok": True, "part_id": part.id, "part_name": part.name, "line_id": line.id,
            "counted_qty": line.counted_qty, "variance": None if hide else line.variance,
            "duplicate": duplicate, "serial": unit.serial_number if unit else None,
            "is_unknown": line.is_unknown, "serial_mismatch": line.serial_mismatch}


@st_router.get("/{st_id}/lines")
async def stocktake_lines(
    st_id: str,
    diff: Optional[str] = None,     # surplus|shortage|match|uncounted
    reveal: bool = False,           # ii144c: a blind count's review step shows book quantities
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Count lines, filterable by *what kind of difference* they show — which is the
    question you're actually asking when reviewing a count."""
    from backend.models import StorageBin
    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id))).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    hide = _hide_book(st, await _may_reveal(db, current, reveal))
    rows = (await db.execute(select(StocktakeLine, Part.name, Part.sku)
        .join(Part, StocktakeLine.part_id == Part.id)
        .where(StocktakeLine.stocktake_id == st_id).order_by(Part.name))).all()
    bin_ids = {ln.bin_id for ln, _n, _s in rows if ln.bin_id}
    bins = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(bin_ids), StorageBin.org_id == current.org_id))).all()) if bin_ids else {}

    def keep(ln):
        if diff == "uncounted":
            return ln.counted_qty is None
        if ln.counted_qty is None:
            return diff is None
        if hide and diff:
            return True
        v = ln.variance or 0
        if diff == "surplus":
            return v > 0
        if diff == "shortage":
            return v < 0
        if diff == "match":
            return v == 0
        return True

    items = [{
        "id": ln.id, "part_id": ln.part_id, "part_name": name, "sku": sku,
        "system_qty": None if hide else ln.system_qty, "counted_qty": ln.counted_qty,
        "variance": None if hide else ln.variance, "bin_id": ln.bin_id, "bin": bins.get(ln.bin_id),
        "is_unknown": ln.is_unknown, "serial_mismatch": ln.serial_mismatch,
        "note": ln.note,
    } for ln, name, sku in rows if keep(ln)]

    counted = [ln for ln, _, _ in rows if ln.counted_qty is not None]
    summary = {
        "total": len(rows),
        "counted": len(counted),
        "uncounted": len(rows) - len(counted),
        "surplus": sum(1 for ln in counted if (ln.variance or 0) > 0),
        "shortage": sum(1 for ln in counted if (ln.variance or 0) < 0),
        "unknown": sum(1 for ln, _, _ in rows if ln.is_unknown),
        "serial_mismatch": sum(1 for ln, _, _ in rows if ln.serial_mismatch),
    }
    if hide:
        summary["surplus"] = summary["shortage"] = None
    return {
        "id": st.id, "status": st.status, "kind": st.kind, "blind": st.blind, "by_bin": st.by_bin,
        "warehouse_id": st.warehouse_id, "bin_id": st.bin_id, "location_id": st.location_id,
        "category_id": st.category_id, "note": st.note, "items": items, "summary": summary,
    }


class CountImportIn(BaseModel):
    rows: list[dict] = Field(max_length=MAX_IMPORT_ROWS)  # [{code, counted_qty}, ...]
    code_field: str = "code"
    qty_field: str = "counted_qty"
    bin_field: Optional[str] = None   # ii144c: a column naming the bin (its name or label code)
    register_unknown: bool = False


@st_router.post("/{st_id}/import")
async def import_counts(
    st_id: str, data: CountImportIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    """Import counts from a file (the count sheet came back from the shelf on paper or
    from a handheld). Unlike scanning, an imported quantity is the **total** count —
    it's what the counter wrote down, not one more of something.

    ii144c: codes match SKU, code, barcode, MPN or a unit's serial. A serial row counts that unit
    once (however many times it is listed); a row with an empty count is skipped, so a sheet with
    only some lines filled in is a partial count. A `bin_field` column puts each row in its bin."""
    from backend.routers.bins import find_by_code as _bin_by_code
    st = await _load_open_stocktake(db, current, st_id)
    uses_bins = await _uses_bins(db, st)
    applied = 0
    errors: list[dict] = []
    seen_lines: set = set()

    for i, raw in enumerate(data.rows):
        if not isinstance(raw, dict):
            errors.append({"row": i + 1, "error": "Not a row"})
            continue
        code = str(raw.get(data.code_field, "") or "").strip()
        if not code:
            errors.append({"row": i + 1, "error": "Missing code"})
            continue
        q_raw = raw.get(data.qty_field)
        if q_raw is None or str(q_raw).strip() == "":
            continue                                   # not counted: leave the line alone
        try:
            qty = float(str(q_raw).strip().replace(",", "."))
        except (TypeError, ValueError):
            qty = math.nan
        if not math.isfinite(qty):          # "nan" / "inf" parse as floats (B9)
            errors.append({"row": i + 1, "error": "Quantity isn't a number"})
            continue
        if qty < 0:
            errors.append({"row": i + 1, "error": "A count can't be negative"})
            continue

        bin_id = None
        if data.bin_field and str(raw.get(data.bin_field) or "").strip():
            b = await _bin_by_code(db, current.org_id, str(raw.get(data.bin_field)).strip())
            if not b or b.location_id != st.location_id:
                errors.append({"row": i + 1, "error": f"Unknown bin “{raw.get(data.bin_field)}”"})
                continue
            bin_id = b.id

        part, unit = await _find_for_count(db, current.org_id, code)
        created = False
        if not part:
            if await _bin_by_code(db, current.org_id, code, names=False) or (uses_bins and await _bin_by_name(db, st, code)):
                errors.append({"row": i + 1, "error": f"“{code}” is a bin, not a product" if uses_bins
                               else f"“{code}” isn't a product code"})
                continue
            if not data.register_unknown:
                errors.append({"row": i + 1, "error": f"Unknown code “{code}”"})
                continue
            created = True
            part = Part(org_id=current.org_id, name=f"Unknown item {code}", sku=code,
                        barcode=code, cost_price=0, sell_price=0, category_id=st.category_id)
            db.add(part)
            await db.flush()
        if not _in_scope(st, part):
            errors.append({"row": i + 1, "error": f"“{part.name}” isn't in this count's category"})
            continue
        try:
            stock_rows.check_whole(part, qty)
        except HTTPException as e:
            errors.append({"row": i + 1, "error": e.detail})
            continue
        if not bin_id and unit and st.by_bin and unit.location_id == st.location_id:
            bin_id = unit.bin_id
        if not await stock_rows.tracked(db, part.id, moves=False):
            errors.append({"row": i + 1, "error": f"“{part.name}” isn't tracked in stock, so there is nothing to count"})
            continue
        line = await _count_line(db, st, part, bin_id, is_unknown=created)
        if unit:
            if line.id not in seen_lines and line.counted_qty is None:
                line.counted_qty = 0
            if qty > 0 and await _counted_once(db, st, line, unit):
                line.counted_qty = (line.counted_qty or 0) + 1
            seen_lines.add(line.id)
        else:
            line.counted_qty = qty                       # the sheet is authoritative
            seen_lines.add(line.id)
        await _mark_counted(db, st, line)
        applied += 1

    await db.commit()
    return {"ok": True, "applied": applied, "errors": errors}


@st_router.get("/{st_id}/export/csv")
async def export_count_sheet(
    st_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The blank count sheet: what the system thinks is there, with an empty column to
    write the real number into. Feed it back through /import (with bin_field="bin").
    A blind count leaves the book quantity out."""
    import csv
    import io

    from fastapi.responses import StreamingResponse

    from backend.models import StorageBin

    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id))).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    rows = (await db.execute(select(StocktakeLine, Part)
        .join(Part, StocktakeLine.part_id == Part.id)
        .where(StocktakeLine.stocktake_id == st_id).order_by(Part.name))).all()
    bin_ids = {ln.bin_id for ln, _p in rows if ln.bin_id}
    bins = dict((await db.execute(select(StorageBin.id, StorageBin.name).where(
        StorageBin.id.in_(bin_ids), StorageBin.org_id == current.org_id))).all()) if bin_ids else {}
    hide = _hide_book(st)

    buf = io.StringIO()
    w = csv.writer(buf)
    from backend.services import bin_picks
    # setting off: no bin column, except on a count already going bin by bin, which can't be read without it
    show_bin = bool(st.by_bin or st.bin_id) or await bin_picks.enabled(db, current.org_id)
    w.writerow(["code", "barcode", "mpn", "name", *(["bin"] if show_bin else []), "system_qty", "counted_qty"])
    for ln, p in rows:
        w.writerow(safe_row([p.sku or p.code or p.barcode or "", p.barcode or "", p.mpn or "", p.name,
                             *([bins.get(ln.bin_id, "")] if show_bin else []), "" if hide else (ln.system_qty or 0),
                             "" if ln.counted_qty is None else ln.counted_qty]))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=count-{st_id[:8]}.csv"})


@st_router.get("/{st_id}/settlement")
async def settlement_act(
    st_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The settlement act — the document you sign off on: every discrepancy, valued at
    cost, with the totals that say what the count actually cost the business."""
    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id))).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    rows = (await db.execute(select(StocktakeLine, Part)
        .join(Part, StocktakeLine.part_id == Part.id)
        .where(StocktakeLine.stocktake_id == st_id,
               StocktakeLine.counted_qty.is_not(None)))).all()

    lines, surplus_val, shortage_val = [], 0.0, 0.0
    for ln, part in rows:
        v = ln.variance or 0
        if not v:
            continue
        cost = float(part.avg_cost or part.cost_price or 0)
        value = q2(v * cost)
        if v > 0:
            surplus_val += value
        else:
            shortage_val += value
        lines.append({
            "part_name": part.name, "sku": part.sku,
            "system_qty": ln.system_qty, "counted_qty": ln.counted_qty,
            "variance": v, "unit_cost": cost, "value": value,
            "is_unknown": ln.is_unknown, "serial_mismatch": ln.serial_mismatch,
        })

    # The whole act is a cost valuation, so a role without the purchase-price right keeps the counts
    # and variances but not the money: per-line unit cost and value, and the surplus/shortage/net totals.
    from backend.services.redact import can_see_costs
    show_cost = await can_see_costs(db, current)
    if not show_cost:
        for ln in lines:
            ln.pop("unit_cost", None)
            ln.pop("value", None)
    out = {
        "stocktake_id": st.id, "status": st.status, "kind": st.kind,
        "warehouse_id": st.warehouse_id,
        "created_at": st.created_at.isoformat() if st.created_at else None,
        "posted_at": st.posted_at.isoformat() if st.posted_at else None,
        "lines": lines,
    }
    if show_cost:
        out["surplus_value"] = q2(surplus_val)
        out["shortage_value"] = q2(shortage_val)
        out["net_value"] = q2(surplus_val + shortage_val)
    return out


async def _load_open_stocktake(db: AsyncSession, current: Employee, st_id: str) -> Stocktake:
    # locked: a scan, import or discard can't interleave with posting the same count
    st = (await db.execute(select(Stocktake).where(
        Stocktake.id == st_id, Stocktake.org_id == current.org_id).with_for_update())).scalar_one_or_none()
    if not st:
        raise HTTPException(404, "Stocktake not found")
    await stock_places.require(db, current, st.location_id, st.warehouse_id)
    if st.status == "posted":
        raise HTTPException(409, "This stocktake is posted, so counts can't change now")
    return st


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
