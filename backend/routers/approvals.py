"""A manager's PIN approval (security fix wave, PR C1).

When a sale goes over the cashier's discount limit (or changes a price their role may only change
with approval), or a refund goes out in a different payment type than the money came in, a manager
standing at the till enters their own PIN. That makes a one-time approval for that exact cart or
refund, valid five minutes, which the sale or refund then uses (`approval_id`).

- GET  /api/manager-approvals/approvers?action=&pct=  who may approve it here: [{id, name}]
- POST /api/manager-approvals {action, approver_id, pin, reason, body} → {approval_id, expires_at}

The server re-works the request from `body` (never trusting a client's percentage). The approver
must be someone else in the shop (the owner may confirm their own refund), active, with a PIN, in
location scope, holding the right outright with a limit that covers it. Wrong PINs are limited per
approver (5 in 15 minutes) and never sign the approver out; the PIN is never logged or stored."""
import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, ManagerApproval
from backend.services import ratelimit
from backend.services.auth import get_current_employee, has_perm, is_shop_owner, verify_password
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/manager-approvals", tags=["approvals"])

ACTIONS = ("sale.discount", "sale.price", "refund.other_tender")
PIN_FAIL_LIMIT, PIN_WINDOW = 5, 900
REQ_LIMIT = 20


class ApprovalIn(BaseModel):
    action: str
    approver_id: str
    pin: str = Field(..., max_length=12)
    reason: str = Field(..., min_length=1, max_length=300)
    body: dict


async def _may_request(db, current) -> None:
    for code in ("can_create_sales", "can_create_returns", "can_refund_cash", "can_refund_cashless",
                 "can_refund_card_payments"):
        if await has_perm(db, current, code):
            return
    raise HTTPException(403, "Your role can't ask for a manager's approval.")


async def _location(db, current, wanted: Optional[str] = None) -> Optional[str]:
    from backend.routers.sales import _sale_location
    try:
        return await _sale_location(db, current, wanted)
    except HTTPException:
        return None


async def covers(db, approver, requester_id: str, action: str, pct: Optional[float], acc=None) -> bool:
    """May this person approve this request? The owner always may (their own refund included).
    Anyone else: not their own request, and the right outright with a limit that covers it."""
    from backend.services.rights import can_approve, discount_decision, perm_level
    from backend.services.till_rights import _limit
    if await is_shop_owner(db, approver):
        return True
    if approver.id == requester_id or not approver.active or not approver.role_id:
        return False
    if action == "sale.price":
        return await can_approve(db, approver, "sale_price", requester_id)
    if action == "sale.discount":
        if not await can_approve(db, approver, "sale_discount", requester_id):
            return False
        cap, approve_any = await _limit(db, approver)
        lvl = await perm_level(db, approver, "sale_discount")
        return discount_decision(lvl, cap, pct or 0, approve_any) == "allow"
    # refund.other_tender: someone who approves discounts and may refund this way themself
    from backend.services.refunds import refund_right
    return await has_perm(db, approver, "can_approve_discount") and (
        acc is None or await has_perm(db, approver, refund_right(acc)))


async def _in_scope(db, approver, location_id) -> bool:
    from backend.models import Role
    from backend.services.permissions import in_location_scope
    if not approver.role_id or not location_id:
        return True
    role = (await db.execute(select(Role).where(Role.id == approver.role_id))).scalar_one_or_none()
    return in_location_scope(role, location_id)


@router.get("/approvers")
async def approvers(
    action: str = Query(...),
    pct: float = Query(0, ge=0, le=100, allow_inf_nan=False),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """People who can approve this here, by name only: active, not the caller, with a PIN, in scope,
    whose rights cover it. The owner is always listed (when they have a PIN)."""
    if action not in ACTIONS:
        raise HTTPException(422, f"action must be one of {list(ACTIONS)}")
    await _may_request(db, current)
    loc = await _location(db, current)
    people = (await db.execute(select(Employee).where(
        Employee.org_id == current.org_id, Employee.active == True,   # noqa: E712
        Employee.pin_hash.isnot(None), Employee.id != current.id).order_by(Employee.name))).scalars().all()
    out = []
    for p in people:
        if await covers(db, p, current.id, action, pct) and await _in_scope(db, p, loc):
            out.append({"id": p.id, "name": p.name})
    return {"items": out}


async def _what(db, current, data: ApprovalIn) -> tuple[str, str, Optional[float], Optional[float], object]:
    """(action, fingerprint, requested %, amount, refund account) worked out by the server."""
    if data.action in ("sale.discount", "sale.price"):
        from backend.routers.sales import SaleIn
        from backend.services import till_rights
        try:
            sale = SaleIn.model_validate(data.body)
        except Exception:
            raise HTTPException(422, "That sale can't be read. Check the cart and try again.")
        chk = await till_rights.check_sale(db, current, sale, await _location(db, current, sale.location_id))
        if not chk.needs:
            raise HTTPException(409, "This sale is within your limit. No approval is needed.")
        return chk.action, chk.fingerprint, chk.requested_pct, None, None
    from backend.services import refunds
    fp, amount, acc = await refunds.approval_subject(db, current, data.body)
    return data.action, fp, None, amount, acc


@router.post("", status_code=201)
async def create_approval(
    data: ApprovalIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    if data.action not in ACTIONS:
        raise HTTPException(422, f"action must be one of {list(ACTIONS)}")
    await _may_request(db, current)
    await ratelimit.aenforce("approve_req", current.id, REQ_LIMIT, PIN_WINDOW)
    approver = (await db.execute(select(Employee).where(
        Employee.id == data.approver_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if approver is None or not approver.active:
        raise HTTPException(404, "That manager isn't in this shop.")
    if approver.id == current.id and not await is_shop_owner(db, approver):
        raise HTTPException(403, "You can't approve your own request. Ask another manager.")
    action, fp, pct, amount, acc = await _what(db, current, data)
    loc = await _location(db, current, str(data.body.get("location_id") or "") or None)
    if not await covers(db, approver, current.id, action, pct, acc) or not await _in_scope(db, approver, loc):
        raise HTTPException(403, f"{approver.name} can't approve this. Ask another manager.")
    if not approver.pin_hash:
        raise HTTPException(409, f"{approver.name} hasn't set a PIN yet. They can set one in their profile.")
    # the lock is checked before the PIN, so a locked approver can't be guessed further
    if await ratelimit.apeek("approve_pin_fail", approver.id, PIN_FAIL_LIMIT, PIN_WINDOW):
        raise HTTPException(429, f"Too many wrong PINs for {approver.name}. Wait 15 minutes or ask another manager.")
    from backend.routers.auth import _pin_secret
    pin = (data.pin or "").strip()
    ok = pin.isdigit() and await asyncio.to_thread(verify_password, _pin_secret(approver.id, pin), approver.pin_hash)
    if not ok:
        try:
            await ratelimit.aenforce("approve_pin_fail", approver.id, PIN_FAIL_LIMIT, PIN_WINDOW)
        except HTTPException:
            pass
        raise HTTPException(403, f"That PIN didn't match. Check with {approver.name} and try again.")
    from backend.services.till_rights import APPROVAL_TTL
    now = now_utc()
    row = ManagerApproval(org_id=current.org_id, location_id=loc, action=action, requester_id=current.id,
                          approver_id=approver.id, reason=data.reason.strip(), fingerprint=fp,
                          requested_pct=pct, amount=amount, created_at=now, expires_at=now + APPROVAL_TTL)
    db.add(row)
    await db.commit()
    return {"approval_id": row.id, "expires_at": row.expires_at.isoformat(), "action": action}
