"""P3-05 — "Your part has arrived" on the job (services/part_arrivals finds them).

GET  /api/part-arrivals/flags?ids=…        the flag text for the jobs on screen (work orders list)
GET  /api/part-arrivals/order/{order_id}   the job's live alert + the ready-made customer text
POST /api/part-arrivals/{id}/dismiss       "Got it": the alert goes away
POST /api/part-arrivals/{id}/text          a person taps Send: the text goes to the customer

The message is sent only from here, by a person: by text, or by email when texting can't reach the
customer, and never on a channel the customer said no to. When neither works (no integration, no
contact details, no consent, no permission) the offer says why and the screen greys the button.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Client, Employee, Order, Organisation, PartArrival
from backend.services import part_arrivals as svc
from backend.services.auth import get_current_employee, has_perm, require_perm
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/part-arrivals", tags=["part-arrivals"])


async def _guard_order_access(db, current: Employee, order_id: str) -> Order:
    from backend.services import scoping
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Order not found")
    if not await scoping.can_view_order(db, current, o):
        raise HTTPException(403, "You can only open work orders assigned to you")
    return o


async def _live(db, current: Employee, arrival_id: str) -> tuple[PartArrival, Order]:
    a = (await db.execute(select(PartArrival).where(
        PartArrival.id == arrival_id, PartArrival.org_id == current.org_id))).scalar_one_or_none()
    if not a:
        raise HTTPException(404, "Not found")
    o = await _guard_order_access(db, current, a.order_id)
    if a.cleared_at is not None or a.status != o.status:
        raise HTTPException(409, "This has already been dealt with")
    return a, o


def _device(o: Order) -> Optional[str]:
    d = o.device
    if d is None:
        return None
    return " ".join(x for x in (d.brand, d.model) if x).strip() or None


async def pick_channel(db, current: Employee, o: Order) -> tuple[Optional[str], Optional[str]]:
    """(channel, None) when this person can send the message now, by text or else by email;
    (None, why) when they can't. A channel is used only when the shop has it set up, the customer
    has a number / address for it, and the customer hasn't said no to it (the same consent rule
    as every other message to a customer)."""
    from backend.services.customer_messages import provider_ready
    from backend.services.notifications import channel_consented
    if not await has_perm(db, current, "can_reply_customer"):
        return None, "You don't have permission to message customers."
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if org is not None and getattr(org, "oe_allow_staff_reply", True) is False:
        return None, "Replying to customers is turned off for this shop."
    ready = [ch for ch in ("sms", "email") if await provider_ready(db, current.org_id, ch)]
    if not ready:
        return None, "Texts and emails aren't set up. Connect one in Settings → Integrations."
    client = (await db.execute(select(Client).where(
        Client.id == o.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if o.client_id else None
    contact = {"sms": (client.phone or "").strip() if client else "",
               "email": (client.email or "").strip() if client else ""}
    for ch in ready:
        if contact[ch] and channel_consented(client, ch):
            return ch, None
    word = {"sms": "texts", "email": "emails"}
    have = [ch for ch in ready if contact[ch]]
    if have:     # reachable, but they said no
        return None, f"The customer doesn't want {' or '.join(word[c] for c in have)}."
    what = " or ".join({"sms": "mobile number", "email": "email address"}[c] for c in ready)
    return None, f"The customer has no {what}."


@router.get("/flags")
async def flags(ids: Optional[str] = None, db: AsyncSession = Depends(get_db),
                current: Employee = Depends(get_current_employee)):
    """{items: {order_id: "iPhone 13 screen"}} for the given jobs (at most 200) this person may see."""
    from backend.services import scoping
    order_ids = [i for i in (ids or "").split(",") if i][:200]
    if order_ids:
        q = select(Order.id).where(Order.org_id == current.org_id, Order.id.in_(order_ids))
        order_ids = list((await db.execute(
            scoping.scope_orders(q, await scoping.role_for(db, current), current))).scalars().all())
    alerts = await svc.open_alerts(db, current.org_id, order_ids)
    return {"items": {oid: a.parts for oid, a in alerts.items()}}


@router.get("/order/{order_id}")
async def for_order(order_id: str, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(get_current_employee)):
    o = await _guard_order_access(db, current, order_id)
    a = (await svc.open_alerts(db, current.org_id, [o.id])).get(o.id)
    if not a:
        return {"alert": None}
    await db.refresh(o, attribute_names=["device"])
    channel, reason = await pick_channel(db, current, o)
    return {"alert": {"id": a.id, "parts": a.parts, "created_at": a.created_at.isoformat() if a.created_at else None},
            "offer": {"text": svc.customer_text(_device(o)), "can_send": reason is None, "channel": channel,
                      "reason": reason}}


@router.post("/{arrival_id}/dismiss")
async def dismiss(arrival_id: str, db: AsyncSession = Depends(get_db),
                  current: Employee = Depends(get_current_employee)):
    a, _o = await _live(db, current, arrival_id)
    a.cleared_at, a.cleared_by_id, a.cleared_how = now_utc(), current.id, "dismissed"
    await db.commit()
    return {"ok": True}


@router.post("/{arrival_id}/text")
async def send_text(arrival_id: str, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(require_perm("can_reply_customer"))):
    """One tap: the ready-made message goes to the customer by text (or by email when texting
    can't reach them), saved on the job like any message to the customer. Refused, with the
    reason, when neither is possible."""
    a, o = await _live(db, current, arrival_id)
    await db.refresh(o, attribute_names=["device"])
    channel, reason = await pick_channel(db, current, o)
    if reason:
        raise HTTPException(403 if "permission" in reason else 409, reason)
    text, order_id = svc.customer_text(_device(o)), o.id
    # Claimed before anything is sent, so a double tap, a second person or a retry after a slow
    # answer is refused instead of messaging the customer twice.
    claimed = await db.execute(update(PartArrival).where(
        PartArrival.id == arrival_id, PartArrival.cleared_at.is_(None))
        .values(cleared_at=now_utc(), cleared_by_id=current.id, cleared_how="sent")
        .execution_options(synchronize_session=False))
    await db.commit()
    if claimed.rowcount != 1:
        raise HTTPException(409, "This has already been dealt with")

    async def give_back():
        await db.execute(update(PartArrival).where(PartArrival.id == arrival_id)
                         .values(cleared_at=None, cleared_by_id=None, cleared_how=None)
                         .execution_options(synchronize_session=False))
        await db.commit()

    from backend.routers.orders import post_customer_message
    try:
        res = await post_customer_message(db, current, order_id, text, channel)
    except HTTPException:             # refused before anything went out: it can be tried again
        await db.rollback()
        await give_back()
        raise
    if (res.get("delivery") or {}).get("status") != "sent":
        await give_back()
    return res
