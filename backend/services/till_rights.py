"""Discounts and prices at the till (security fix wave, PR C1; audit H3 / logic F1).

The POS checked neither "Give discounts" nor "Change prices": a cashier sold a 30 product for 0.01,
at 100% off, or with a flat discount of the whole sale. Now every cart is judged against its list
price, the way jobs already are:

- A line's real discount is how far below its list price it sells, line discount included. A price
  below list IS a discount. The whole sale's discount is how far the cart's total (after the flat
  sale discount) is below the list total. The larger of the two is what is asked for. Coupons and
  loyalty points don't count: they are the shop's own offers.
- The list price is the catalog price, or the sales price list's (location, shop or default) — a
  price list is never a discount. A hand-typed line with no catalog item has no list price (owner
  call C3): only its own line discount counts.
- A price above list is a price change: it needs "Change prices".
- Within the role's limit nothing changes: no new step, no extra call. Over it, /quote reports
  `approval` and /sales answers 403 `needs_approval` until a manager approves this exact cart with
  their PIN (routers/approvals). A role at "No" gets 403 `discount_denied` / `price_denied`.
- The limit is the role's max discount %, else the shop's discount approval %, else 25% (owner call
  C1). "Approve discounts" roles and the owner have no limit.

Cost: one Part query and one Service query per cart, plus the price list only when the shop has one.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy import update as sa_update

DEFAULT_MAX_PCT = Decimal("25")
APPROVAL_TTL = timedelta(minutes=5)
# The three-way rights the till reads (services/permissions.LEVELS): the base code ("No" when off)
# and the "Yes" half ("Needs approval" when off).
BASE_CODE = {"sale_discount": "can_set_discount", "sale_price": "can_edit_sale_price"}
YES_CODE = {"sale_discount": "can_discount_no_approval", "sale_price": "can_edit_sale_price_no_approval"}

# Names the same right as the till's greyed discount boxes. A price edit below list lands here too.
DISCOUNT_DENIED = ("A discount needs the “Give discounts (jobs, the till, coupons)” permission, and a price "
                   "below the list price is a discount. Ask a manager to ring up this sale.")
PRICE_DENIED = "Your role can't change prices. Use the list price or ask a manager."
USED_OR_EXPIRED = ("That manager approval was already used, has expired, or was for a different cart. "
                   "Ask the manager to approve it again.")


@dataclass
class TillCheck:
    needs: list = field(default_factory=list)   # [{"kind": "discount"|"price", "line": i|None, "pct": x}]
    requested_pct: float = 0.0                   # the worst real discount %, line or whole sale
    max_pct: float | None = None              # the limit it was judged against (None: no limit)
    price_raised: bool = False
    fingerprint: str = ""
    level: str = "allow"                         # the role's discount level

    @property
    def action(self) -> str | None:
        if not self.needs:
            return None
        return "sale.discount" if any(n["kind"] == "discount" for n in self.needs) else "sale.price"

    @property
    def message(self) -> str | None:
        if not self.needs:
            return None
        pct = f"{self.requested_pct:g}"
        if self.action == "sale.price":
            return "This price is above the list price. Ask a manager to enter their PIN."
        if self.level == "approval":
            return f"Your role needs a manager's OK for discounts ({pct}%). Ask a manager to enter their PIN."
        if self.max_pct is None or self.requested_pct >= 100:
            return f"A {pct}% discount needs a manager's OK. Ask a manager to enter their PIN."
        return f"This discount ({pct}%) is over your {self.max_pct:g}% limit. Ask a manager to enter their PIN."

    def detail(self) -> dict:
        return {"code": "needs_approval", "message": self.message, "action": self.action,
                "kind": "discount" if self.action == "sale.discount" else "price",
                "requested_pct": self.requested_pct, "max_pct": self.max_pct, "fingerprint": self.fingerprint}


def fingerprint(data, location_id) -> str:
    """What a manager approves: the branch that sells, the customer, the flat discount and each line's item, quantity,
    price and discount. The tender (cashbox, cash handed over, gift card, points) and serials are
    left out, so switching cash/card or scanning a serial after approval keeps it valid."""
    lines = [[li.kind, li.ref_id or "", (li.description or "") if not li.ref_id else "", float(li.qty),
              round(float(li.unit_price), 4), round(float(li.discount or 0), 4)] for li in data.lines]
    body = {"location_id": location_id or "", "client_id": data.client_id or "", "discount": round(float(data.discount or 0), 4), "lines": lines}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


async def list_prices(db, org_id: str, lines, location_id) -> list:
    """Per line, (lowest, highest) acceptable list price, or None for a hand-typed line."""
    from backend.models import Part, Service
    from backend.routers.pricing import default_price_type_id, resolve_price_for
    pids = list({li.ref_id for li in lines if li.kind == "product" and li.ref_id})
    sids = list({li.ref_id for li in lines if li.kind == "service" and li.ref_id})
    std: dict = {}
    if pids:
        std.update({("product", i): p for i, p in (await db.execute(select(Part.id, Part.sell_price).where(
            Part.org_id == org_id, Part.id.in_(pids)))).all()})
    if sids:
        std.update({("service", i): p for i, p in (await db.execute(select(Service.id, Service.price).where(
            Service.org_id == org_id, Service.id.in_(sids)))).all()})
    ptid = await default_price_type_id(db, org_id, doc_type="sales", location_id=location_id) if std else None
    out = []
    for li in lines:
        if not li.ref_id or (li.kind, li.ref_id) not in std:
            out.append(None)
            continue
        cands = [float(std[(li.kind, li.ref_id)] or 0)]
        if ptid:
            pl = await resolve_price_for(db, org_id, kind=li.kind, ref_id=li.ref_id, price_type_id=ptid,
                                         qty=float(li.qty))
            if pl is not None:
                cands.append(float(pl))
        cands = [c for c in cands if c > 0]
        out.append((min(cands), max(cands)) if cands else None)
    return out


async def _limit(db, current) -> tuple[Decimal | None, bool]:
    """(the max discount % this person may give without approval or None for none, can approve?)"""
    from backend.models import Organisation
    from backend.services.auth import has_perm
    from backend.services.rights import perm_value
    if await has_perm(db, current, "can_approve_discount"):
        return None, True
    cap = await perm_value(db, current, "max_discount_pct")
    if cap is None:
        thr = (await db.execute(select(Organisation.discount_approval_pct).where(
            Organisation.id == current.org_id))).scalar()
        cap = Decimal(str(thr)) if thr and float(thr) > 0 else DEFAULT_MAX_PCT
    return cap, False


def _pct(x: float) -> float:
    return round(max(0.0, min(100.0, x)), 2)


async def check_sale(db, current, data, location_id) -> TillCheck:
    """Judge a cart against its list prices and this person's rights. Raises 403 discount_denied /
    price_denied for a role at "No"; otherwise returns what (if anything) needs approval."""
    from backend.services.rights import discount_decision, perm_level
    chk = TillCheck(fingerprint=fingerprint(data, location_id))
    prices = await list_prices(db, current.org_id, data.lines, location_id)
    line_pcts, list_gross, net_total = [], 0.0, 0.0
    for _i, (li, lp) in enumerate(zip(data.lines, prices)):
        d = float(li.discount or 0)
        unit = float(li.unit_price)
        net = unit * float(li.qty) * (1 - d / 100)
        net_total += net
        if lp is None:                                   # hand-typed line: only its own discount
            line_pcts.append(_pct(d))
            list_gross += unit * float(li.qty)
            continue
        low, high = lp
        if unit > high + 0.005:
            chk.price_raised = True
        line_pcts.append(_pct((1 - unit * (1 - d / 100) / low) * 100))
        list_gross += max(low, unit) * float(li.qty)     # a raised price never makes room for a discount
    after = net_total - min(float(data.discount or 0), net_total)
    whole = _pct((1 - after / list_gross) * 100) if list_gross > 0 else 0.0
    chk.requested_pct = max([whole, *line_pcts]) if line_pcts else whole

    if chk.price_raised:
        lvl = await perm_level(db, current, "sale_price")
        if lvl == "deny":
            raise HTTPException(403, {"code": "price_denied", "message": PRICE_DENIED,
                                      "right": BASE_CODE["sale_price"]})
        if lvl == "approval":
            chk.needs.append({"kind": "price", "line": None, "pct": None})
    if chk.requested_pct > 0.005:
        lvl = await perm_level(db, current, "sale_discount")
        chk.level = lvl
        if lvl == "deny":
            raise HTTPException(403, {"code": "discount_denied", "message": DISCOUNT_DENIED,
                                      "right": BASE_CODE["sale_discount"]})
        cap, approver = await _limit(db, current)
        chk.max_pct = float(cap) if cap is not None and lvl == "allow" else (0.0 if lvl == "approval" else None)
        if discount_decision(lvl, cap, chk.requested_pct, approver) != "allow":
            chk.needs.append({"kind": "discount", "line": None, "pct": chk.requested_pct})
    return chk


def needs_approval(chk: TillCheck) -> HTTPException:
    return HTTPException(403, chk.detail())


async def consume(db, current, *, approval_id: str | None, fingerprint_: str, actions: tuple,
                  refuse: HTTPException):
    """Use a manager's approval for this exact request, once. No approval id: `refuse`. An id that
    is used, expired, someone else's, or for a different request: 409. Returns the approval row."""
    from backend.models import ManagerApproval
    from backend.services.dates import now_utc
    if not approval_id:
        raise refuse
    now = now_utc()
    res = await db.execute(sa_update(ManagerApproval).where(
        ManagerApproval.id == approval_id, ManagerApproval.org_id == current.org_id,
        ManagerApproval.requester_id == current.id, ManagerApproval.used_at.is_(None),
        ManagerApproval.expires_at > now, ManagerApproval.fingerprint == fingerprint_,
        ManagerApproval.action.in_(actions)).values(used_at=now).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise HTTPException(409, USED_OR_EXPIRED)
    return (await db.execute(select(ManagerApproval).where(ManagerApproval.id == approval_id))).scalar_one()


async def link(db, row, ref_type: str, ref_id: str, *, actor_id: str, action: str, after: dict) -> None:
    """Tie a used approval to what it allowed, and log it with both people and the reason."""
    from backend.services import audit
    await db.execute(sa_update(type(row)).where(type(row).id == row.id)
                     .values(used_ref_type=ref_type, used_ref_id=ref_id)
                     .execution_options(synchronize_session=False))
    await audit.record(db, org_id=row.org_id, actor_id=actor_id, action=action, entity_type=ref_type,
                       entity_id=ref_id, diff={**after, "approval_id": row.id}, reason=row.reason,
                       approver_id=row.approver_id)
