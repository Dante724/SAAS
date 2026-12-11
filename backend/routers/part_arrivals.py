"""P3-05 — "Your part has arrived" on the job (services/part_arrivals finds them).

GET  /api/part-arrivals/flags?ids=…        the flag text for the jobs on screen (work orders list)
GET  /api/part-arrivals/order/{order_id}   the job's live alert + the ready-made customer text
POST /api/part-arrivals/{id}/dismiss       "Got it": the alert goes away
POST /api/part-arrivals/{id}/text          a person taps Send: the text goes to the customer

The text is sent only from here, by a person, and only by text message. When texting isn't
possible the offer says why, and the screen greys the button with that reason.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Client, Employee, Order, Organisation, PartArrival
from backend.services import part_arrivals as svc
from backend.services.auth import get_current_employee, has_perm
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/part-arrivals", tags=["part-arrivals"])


async def _order(db, current: Employee, order_id: str) -> Order:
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
    o = await _order(db, current, a.order_id)
    if a.cleared_at is not None or a.status != o.status:
        raise HTTPException(409, "This has already been dealt with")
    return a, o


def _device(o: Order) -> Optional[str]:
    d = o.device
    if d is None:
        return None
    return " ".join(x for x in (d.brand, d.model) if x).strip() or None


async def why_cant_text(db, current: Employee, o: Order) -> Optional[str]:
    """Why this person can't text this job's customer now, or None when they can."""
    from backend.services.customer_messages import provider_ready
    from backend.services.notifications import channel_consented
    if not await has_perm(db, current, "can_reply_customer"):
        return "You don't have permission to message customers."
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if org is not None and getattr(org, "oe_allow_staff_reply", True) is False:
        return "Replying to customers is turned off for this shop."
    if not await provider_ready(db, current.org_id, "sms"):
        return "Texting isn't set up. Connect it in Settings → Integrations."
    client = (await db.execute(select(Client).where(
        Client.id == o.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if o.client_id else None
    if not client or not (client.phone or "").strip():
        return "The customer has no mobile number."
    if not channel_consented(client, "sms"):
        return "The customer asked not to get texts."
    return None


@router.get("/flags")
async def flags(ids: Optional[str] = None, db: AsyncSession = Depends(get_db),
                current: Employee = Depends(get_current_employee)):
    """{items: {order_id: "iPhone 13 screen"}} for the given jobs (at most 200)."""
    order_ids = [i for i in (ids or "").split(",") if i][:200]
    alerts = await svc.open_alerts(db, current.org_id, order_ids)
    return {"items": {oid: a.parts for oid, a in alerts.items()}}


@router.get("/order/{order_id}")
async def for_order(order_id: str, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(get_current_employee)):
    o = await _order(db, current, order_id)
    a = (await svc.open_alerts(db, current.org_id, [o.id])).get(o.id)
    if not a:
        return {"alert": None}
    await db.refresh(o, attribute_names=["device"])
    reason = await why_cant_text(db, current, o)
    return {"alert": {"id": a.id, "parts": a.parts, "created_at": a.created_at.isoformat() if a.created_at else None},
            "offer": {"text": svc.customer_text(_device(o)), "can_send": reason is None, "reason": reason}}


@router.post("/{arrival_id}/dismiss")
async def dismiss(arrival_id: str, db: AsyncSession = Depends(get_db),
                  current: Employee = Depends(get_current_employee)):
    a, _o = await _live(db, current, arrival_id)
    a.cleared_at, a.cleared_by_id, a.cleared_how = now_utc(), current.id, "dismissed"
    await db.commit()
    return {"ok": True}


@router.post("/{arrival_id}/text")
async def send_text(arrival_id: str, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(get_current_employee)):
    """One tap: the ready-made text goes to the customer's number on file, saved on the job like
    any message to the customer. Refused (with the reason) when texting isn't possible."""
    a, o = await _live(db, current, arrival_id)
    await db.refresh(o, attribute_names=["device"])
    reason = await why_cant_text(db, current, o)
    if reason:
        raise HTTPException(403 if "permission" in reason else 409, reason)
    text = svc.customer_text(_device(o))
    from backend.routers.orders import post_customer_message
    res = await post_customer_message(db, current, o.id, text, "sms")
    if (res.get("delivery") or {}).get("status") == "sent":
        a.cleared_at, a.cleared_by_id, a.cleared_how = now_utc(), current.id, "texted"
        await db.commit()
    return res
