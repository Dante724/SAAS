"""Money back to customers: one cap, rights per payment type, cash only against cash taken, and an
open drawer (security fix wave, PR C1; audit H4 / logic F2, F5, F10).

- `refund_room`: what can still go back on a job is what it was paid less what credit notes already
  gave back. A credit note plus a refund used to pay the same money twice.
- `assert_refund_right`: a refund needs the right for the payment type it goes out in (owner call
  C6, on/off): cash, bank/transfer ("cashless") or card reader.
- `check_tender`: cash goes out of a till only up to the cash the job (or sale) took. More than that
  is a refund to a different payment type: it needs a manager's PIN (owner call C5), the owner
  included, who confirms with their own PIN. A card-paid job was refunded in cash and the drawer
  still balanced.
- `require_drawer`: a cash refund needs an open drawer, but only where that location has ever used
  drawers (owner call C4): a shop that never opened one is not refused.

These checks sit in the refund endpoints (/returns/refunds, /cash/orders/{id}/refund, sale
returns). Deleting a paid job gives each cashbox back what it took (the system picks the account,
returns.book_refund), so there is no other payment type to check there."""
from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from backend.services.currency import group_amount
from backend.services.money import q2

RIGHTS = {"cash": "can_refund_cash", "cashless": "can_refund_cashless", "card": "can_refund_card_payments"}
NO_RIGHT = {
    "cash": "Your role can't refund in cash. Refund to the card, or ask a manager.",
    "cashless": "Your role can't refund by bank or transfer. Refund in cash or to the card, or ask a manager.",
    "card": "Your role can't refund card payments. Refund in cash, or ask a manager.",
}
TENDER_WORD = {"card": "by card", "cashless": "by bank or transfer", "mixed": "partly by card or transfer",
               "credit": "from store credit or a gift card"}


def tender_of(acc) -> str:
    opt = (getattr(acc, "payment_option", None) or "cash").lower()
    return opt if opt in RIGHTS else "cashless"


def refund_right(acc) -> str:
    return RIGHTS[tender_of(acc)]


async def assert_refund_right(db, current, acc) -> None:
    from backend.services.auth import has_perm
    t = tender_of(acc)
    if not await has_perm(db, current, RIGHTS[t]):
        raise HTTPException(403, NO_RIGHT[t])


async def refund_room(db, order) -> float:
    """What can still go back on this job: paid (net of refunds) less what credit notes gave back."""
    from backend.services.order_money import credited, net_paid
    return q2(max(0.0, await net_paid(db, order.id) - await credited(db, order.id)))


async def refund_cap_error(db, order, amount: float) -> str | None:
    from backend.services.order_money import credited, net_paid
    paid, cred = await net_paid(db, order.id), await credited(db, order.id)
    room = q2(max(0.0, paid - cred))
    if amount <= room + 1e-6:
        return await _credit_not_money(db, order, amount, room)
    if cred > 0:
        return (f"{cred:g} of this job was already given back as a credit note, so at most {room:g} "
                f"can be refunded now.")
    return f"Cannot refund more than was paid ({paid:g})"


async def payout_room(db, order) -> tuple[float, float]:
    """(the most that can be paid out on this job, how much of that leaves its total alone): the
    same limits /returns/refunds enforces, for the Payout window to show before anyone types."""
    from backend.routers.engage import gift_card_paid
    from backend.routers.returns import refundable_without_discount
    from backend.services.ledger import hand_credit, overpayment_spent
    from backend.services.order_money import net_paid
    from backend.services.revenue import dropped_keys
    room = await refund_room(db, order)
    if order.client_id and room > 0:
        hand = (await hand_credit(db, order.org_id, order.client_id))[1].get(order.id, 0.0)
        room = q2(max(0.0, room - max(hand, await overpayment_spent(db, order), 0.0)))
    # What a gift card paid goes back to the card, never out of an account (refund_payments).
    by_card = await gift_card_paid(db, order.id)
    if by_card > 0:
        room = q2(max(0.0, min(room, await net_paid(db, order.id) - by_card)))
    if order.status in await dropped_keys(db, order.org_id):
        return room, room       # a dropped job keeps its bill
    return room, q2(min(room, await refundable_without_discount(db, order)))


async def _credit_not_money(db, order, amount: float, room: float) -> str | None:
    """The part of what was paid that can't go out as money, whatever the account: credit added by
    hand (it goes back as credit), and an overpayment that already paid something else."""
    from backend.services.ledger import hand_credit, overpayment_spent
    if not order.client_id:
        return None
    hand = (await hand_credit(db, order.org_id, order.client_id))[1].get(order.id, 0.0)
    if hand > 0 and amount > q2(max(0.0, room - hand)) + 0.005:
        return (f"{group_amount(hand)} of this job was paid with credit that was added without money coming in, so at "
                f"most {group_amount(q2(max(0.0, room - hand)))} can be refunded. Give the rest back with a credit note.")
    gone = await overpayment_spent(db, order)
    if gone > 0 and amount > q2(max(0.0, room - gone)) + 0.005:
        return (f"{group_amount(gone)} of what was overpaid on this job already paid for something else, so at most "
                f"{group_amount(q2(max(0.0, room - gone)))} can be refunded.")
    return None


async def cash_room(db, order_id: str) -> float:
    """Cash this job took into tills (payments and prepayments) less cash already handed back."""
    from backend.models import Account, Payment
    is_cash = or_(Account.payment_option == "cash", (Payment.account_id.is_(None)) & (Payment.method == "cash"))
    rows = (await db.execute(
        select(Payment.kind, func.coalesce(func.sum(func.abs(Payment.amount)), 0))
        .select_from(Payment).outerjoin(Account, Account.id == Payment.account_id)
        .where(Payment.order_id == order_id, is_cash).group_by(Payment.kind))).all()
    by = {k: float(v or 0) for k, v in rows}
    return q2(by.get("payment", 0.0) + by.get("prepayment", 0.0) - by.get("refund", 0.0))


async def _paid_by(db, order_id: str) -> str:
    """How a job was paid, other than cash, in words for the refusal."""
    from backend.models import Account, Payment
    opts = {o for (o,) in (await db.execute(
        select(Account.payment_option).select_from(Payment).join(Account, Account.id == Payment.account_id)
        .where(Payment.order_id == order_id, Payment.kind.in_(("payment", "prepayment")),
               Account.payment_option != "cash"))).all()}
    if opts == {"card"}:
        return "card"
    if opts == {"cashless"}:
        return "cashless"
    return "mixed" if opts else "credit"


def fingerprint(**what) -> str:
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()


def order_fp(order_id: str, account_id: str, amount: float) -> str:
    return fingerprint(kind="order", order_id=order_id, account_id=account_id, amount=f"{q2(amount):.2f}")


def sale_fp(sale_id: str, account_id: str, lines) -> str:
    return fingerprint(kind="sale", sale_id=sale_id, account_id=account_id,
                       lines=sorted([str(ln["line_id"]), f"{float(ln['qty']):g}"] for ln in lines))


def other_tender(message: str, amount: float, room: float) -> HTTPException:
    return HTTPException(409, {"code": "needs_approval", "action": "refund.other_tender", "message": message,
                               "amount": q2(amount), "cash_room": q2(room)})


async def check_order_tender(db, current, order, acc, amount: float, approval_id: str | None):
    """Cash out only up to the cash this job took. Returns the used approval (to link) or None."""
    if tender_of(acc) != "cash":
        return None
    room = await cash_room(db, order.id)
    if amount <= room + 0.005:
        return None
    how = await _paid_by(db, order.id)
    if how == "card":
        msg = ("This job was paid by card. Refund it to the card account, or ask a manager to approve a "
               "cash refund with their PIN.")
    else:
        msg = (f"This job was paid {TENDER_WORD[how]}, so only {room:g} can go back in cash. Refund the rest "
               "the way it was paid, or ask a manager to approve a cash refund with their PIN.")
    from backend.services import till_rights
    return await till_rights.consume(db, current, approval_id=approval_id,
                                     fingerprint_=order_fp(order.id, acc.id, amount),
                                     actions=("refund.other_tender",), refuse=other_tender(msg, amount, room))


async def check_sale_tender(db, current, sale, acc, amount: float, lines, approval_id: str | None,
                            paid_by: str | None = None):
    """A sale's cash goes back in cash; a sale paid another way needs a manager to refund in cash.
    `paid_by`: how the part given back was paid, when that isn't the whole sale (a split payment)."""
    from backend.models import Account
    if tender_of(acc) != "cash" or amount <= 0:
        return None
    if paid_by is None and sale.account_id:
        paid_into = (await db.execute(select(Account).where(Account.id == sale.account_id))).scalar_one_or_none()
        paid_by = tender_of(paid_into) if paid_into else None
    if paid_by in (None, "cash"):
        return None
    msg = (f"This sale was paid {TENDER_WORD.get(paid_by, 'another way')}. Refund it the same way, "
           "or ask a manager to approve a cash refund with their PIN.")
    from backend.services import till_rights
    return await till_rights.consume(db, current, approval_id=approval_id,
                                     fingerprint_=sale_fp(sale.id, acc.id, lines),
                                     actions=("refund.other_tender",), refuse=other_tender(msg, amount, 0.0))


async def require_drawer(db, org_id: str, acc, location_id: str | None) -> None:
    """A cash refund needs an open drawer where that location has ever used drawers (owner call C4)."""
    from backend.models import CashShift, Location
    if tender_of(acc) != "cash":
        return
    loc = getattr(acc, "location_id", None) or location_id
    q = select(CashShift.id).join(Location, CashShift.location_id == Location.id).where(Location.org_id == org_id)
    if loc:
        q = q.where(CashShift.location_id == loc)
    if (await db.execute(q.limit(1))).first() is None:
        return                                    # never used a drawer here
    if (await db.execute(q.where(CashShift.closed_at.is_(None)).limit(1))).first() is None:
        raise HTTPException(409, "Open the cash drawer first, then refund.")


async def approval_subject(db, current, body: dict) -> tuple[str, float | None, object]:
    """For POST /approvals action refund.other_tender: (fingerprint, amount, account) of the refund
    the manager is asked to approve, read from the same body the refund will be sent with."""
    from backend.models import Account, Order, Sale
    acc = (await db.execute(select(Account).where(Account.id == str(body.get("account_id") or ""),
                                                  Account.org_id == current.org_id))).scalar_one_or_none()
    if acc is None:
        raise HTTPException(404, "Cashbox not found")
    if body.get("sale_id"):
        sale = (await db.execute(select(Sale.id).where(Sale.id == str(body["sale_id"]),
                                                       Sale.org_id == current.org_id))).scalar_one_or_none()
        if sale is None:
            raise HTTPException(404, "Sale not found")
        try:
            lines = [{"line_id": ln["line_id"], "qty": float(ln["qty"])} for ln in body.get("lines") or []]
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "Say which items come back")
        return sale_fp(sale, acc.id, lines), None, acc
    oid = str(body.get("order_id") or "")
    if not (await db.execute(select(Order.id).where(Order.id == oid, Order.org_id == current.org_id))).first():
        raise HTTPException(404, "Order not found")
    try:
        amount = float(body.get("amount"))
    except (TypeError, ValueError):
        raise HTTPException(422, "Say how much goes back")
    if not amount > 0:
        raise HTTPException(422, "Say how much goes back")
    return order_fp(oid, acc.id, amount), q2(amount), acc
