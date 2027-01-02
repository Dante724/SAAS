"""
Public order tracking — no authentication.

A customer opens /track/{token}. We expose only safe, client-facing data:
order number, status + a friendly stage, device, total, the status timeline,
and event-feed items explicitly marked client-visible. The customer can also
accept or decline an estimate, which is recorded back into the event feed.
"""
import hashlib
import hmac
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from pydantic import BaseModel, Field
from typing import Annotated, Optional
from datetime import datetime as _dt
from backend.db.database import get_db
from backend.db.tenancy import set_tenant
from backend.models import (
    Order, Client, Device, Organisation, Location,
    OrderStatus, OrderStatusLog, EventFeedItem, DocumentSignature,
    Feedback, FeedbackSettings,
)
from backend.services.dates import now_utc, shop_today

router = APIRouter(prefix="/api/public", tags=["public"])

# Friendly customer-facing stage labels + ordered pipeline
STAGE_FLOW = ["new", "diagnosed", "waiting_parts", "in_repair", "done", "delivered"]
STAGE_LABEL = {
    "new": "Received",
    "diagnosed": "Diagnosed",
    "waiting_parts": "Waiting for parts",
    "in_repair": "In repair",
    "done": "Ready for pickup",
    "delivered": "Completed",
}

# An estimate's own steps for the customer (it is never "In repair"), placed by status group.
EST_STAGES = [{"key": "prepared", "label": "Being prepared"},
              {"key": "sent", "label": "Waiting for your approval"},
              {"key": "accepted", "label": "Approved"}]
EST_STAGE_BY_GROUP = {"new": 0, "in_progress": 0, "pending": 1, "ready": 1, "closed": 2}


class AcceptIn(BaseModel):
    decision: str          # accept | decline
    signature: Optional[str] = Field(None, max_length=280_000)   # PNG data URL (services/images.clean_signature)
    name: Optional[str] = Field(None, max_length=200)
    reason: Optional[str] = Field(default=None, max_length=1000)   # E5: why they declined
    skip_line_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=200)   # E5: lines left out on accept


async def _load(db: AsyncSession, token: str, *, action: bool = False) -> Order:
    """The order behind a tracking link. ``action``: the customer is doing something (approving,
    messaging, paying a deposit, asking for new work), which a suspended or lapsed shop doesn't
    take. Just looking stays open for a lapsed shop (the customer's device may still be in the
    shop); an ADMIN-suspended shop's page is off (owner call F5, services/org_live)."""
    if not token:
        raise HTTPException(404, "Not found")
    # SEC-12: compares the token's SHA-256 (services/track_links), never a stored plaintext
    row = await db.execute(select(Order).where(Order.public_token == token))
    order = row.scalar_one_or_none()
    # QA-7: a deleted (archived) job is gone for the customer too (it may have been opened on the
    # wrong customer); restoring it brings the link back.
    if not order or order.archived:
        raise HTTPException(404, "Order not found")
    set_tenant(db, order.org_id)   # the rest of this request only sees this order's shop
    from backend.services.org_live import assert_public_view_open
    await assert_public_view_open(db, order.org_id, order.location_id)
    # Owner decision 8: 90 days after the job closed the link stops: a 410 with the shop's contact
    # (the page's "this link has expired" state), never the job. Photos and PDFs come through here too.
    from backend.services.track_links import TrackLinkExpired, link_expired, shop_contact
    if await link_expired(db, order):
        raise TrackLinkExpired(await shop_contact(db, order))
    if action:
        from backend.services.org_live import assert_public_live
        await assert_public_live(db, order.org_id)
    return order


async def _order_invoice(db: AsyncSession, order: "Order"):
    """144if — the invoice billing this order, if any (direct link or the multi-order link
    table). Newest first. Used to surface the invoice + e-invoice on the public track page."""
    from backend.models import Invoice, InvoiceOrder
    inv_id = (await db.execute(select(InvoiceOrder.invoice_id).where(
        InvoiceOrder.order_id == order.id))).scalars().first()
    if inv_id:
        return (await db.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one_or_none()
    return (await db.execute(select(Invoice).where(Invoice.order_id == order.id)
            .order_by(Invoice.created_at.desc()))).scalars().first()


def _public_invoice_block(inv, fx) -> dict:
    """Client-safe invoice summary for the track page."""
    total = float(inv.total or 0)
    paid = float(inv.amount_paid or 0)
    credited = float(getattr(inv, "credited", 0) or 0)   # issued credit notes lower what's owed
    return {
        "invoice_number": inv.invoice_number,
        "status": inv.status,
        "total": total,
        "total_converted": q2(total * fx) if fx else total,
        "amount_paid": paid,
        "balance_due": q2(max(total - paid - credited, 0)),
        "einvoice_status": getattr(inv, "einvoice_status", "none") or "none",
        "einvoice_number": getattr(inv, "einvoice_number", None),
        # download path is served by the track-scoped endpoint below (no auth, token-gated)
        "einvoice_available": bool(getattr(inv, "einvoice_xml", None)),
    }


async def _record_signature(db, order, decision, signature, who, request):
    """144ig — persist a tamper-evident signed-approval record for an estimate or work
    order: typed name, drawn image, timestamp, signer IP + user agent, and a SHA-256
    hash of the exact document snapshot (number, total, status) the customer approved."""
    ip = request.client.host if (request and request.client) else None
    ua = request.headers.get("user-agent") if request else None
    doc_type = "estimate" if order.is_estimate else "work_order"
    total = float(order.total or 0)
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    ccy = (getattr(org, "currency_code", None) if org else None) or None
    snapshot = f"{doc_type}|{order.order_number}|{order.id}|{total:.2f}|{order.status}|{decision}|{who or ''}"
    doc_hash = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    sig = DocumentSignature(
        org_id=order.org_id, order_id=order.id, doc_type=doc_type, decision=decision,
        revision=_revision(order),
        signer_name=who, signature_png=signature, doc_hash=doc_hash, doc_total=total,
        currency_code=ccy, signer_ip=ip, user_agent=(ua[:300] if ua else None))
    db.add(sig)
    return sig


async def _configured_target_key(db: AsyncSession, order: "Order", decision: str) -> Optional[str]:
    """144ii — the status the shop configured to move to on accept/decline, per doc type."""
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    if not org:
        return None
    if order.is_estimate:
        key = org.oe_estimate_accept_status if decision == "accept" else org.oe_estimate_decline_status
    else:
        key = org.oe_wo_accept_status if decision == "accept" else org.oe_wo_decline_status
    return (key or "").strip() or None


async def _signature_required(db: AsyncSession, order: "Order") -> bool:
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    if not org:
        return False
    return bool(getattr(org, "oe_estimate_require_signature" if order.is_estimate else "oe_wo_require_signature", False))


def _revision(order: "Order") -> int:
    return int(getattr(order, "estimate_revision", None) or 1)


async def _expired(db: AsyncSession, order: "Order") -> bool:
    """E5 — an estimate past its "valid until" date can't be approved online any more. The date
    is the shop's: it lasts to the end of that day in the shop's time zone."""
    vu = getattr(order, "estimate_valid_until", None)
    if not (order.is_estimate and vu):
        return False
    from backend.services.dates import shop_today   # an unknown zone name falls back to UTC
    return vu < await shop_today(db, order.org_id, order.location_id)


async def _already_decided(db: AsyncSession, order: "Order") -> bool:
    """E2 — the customer has already approved or declined this document (estimate, or work
    order when work-order approval is on). One decision each; after that, staff take over.
    E5 — one decision per version: a new estimate revision can be decided again."""
    doc_type = "estimate" if order.is_estimate else "work_order"
    return (await db.execute(select(DocumentSignature.id).where(
        DocumentSignature.order_id == order.id, DocumentSignature.doc_type == doc_type,
        DocumentSignature.revision == _revision(order)).limit(1))).first() is not None


async def _claim_estimate_decision(db: AsyncSession, order: "Order") -> None:
    """A double tap on Accept, or Accept while staff press Convert, must not convert twice. Both
    requests pass _already_decided before either has written, so claim the row with a conditional
    UPDATE on the status this request read (row lock on Postgres, write lock on SQLite). If someone
    moved or converted it meanwhile, nothing matches and this answer is refused."""
    from sqlalchemy import update as _update
    won = await db.execute(_update(Order).where(
        Order.id == order.id, Order.is_estimate == True, Order.status == order.status)  # noqa: E712
        .values(status=order.status).execution_options(synchronize_session=False))
    if won.rowcount != 1:
        raise HTTPException(409, "This estimate has already been answered")


async def _decide_estimate(db: AsyncSession, order: "Order", decision: str,
                           signature: Optional[str], who: str,
                           request: Optional[Request] = None, reason: Optional[str] = None) -> Optional[str]:
    """Apply a customer's accept/decline to an estimate (or a work order, when the shop lets
    customers approve those). Shared by the public track page and the customer portal. Returns
    the converted work-order id (or None).

    Records a client-visible feed event (+ optional signature) and a signed certificate, tells
    the shop (G1), then moves the document through the normal status change (E3) so status
    rules, notifications, webhooks and auto-conversion with the new-job steps all run.
    """
    verb = "accepted" if decision == "accept" else "declined"
    if order.is_estimate:
        await _claim_estimate_decision(db, order)
    doc = "estimate" if order.is_estimate else "work order"
    reason = ((reason or "").strip()[:1000] or None) if decision == "decline" else None
    order.estimate_decline_reason = reason      # E5: shown to staff on the job
    db.add(EventFeedItem(
        org_id=order.org_id, entity_type="order", entity_id=order.id,
        item_type="comment", body=f"Customer {verb} the {doc}" + (f": {reason}" if reason else ""),
        visibility="client", author_name=who,
    ))
    if signature:
        order.signature = signature
        db.add(EventFeedItem(
            org_id=order.org_id, entity_type="order", entity_id=order.id,
            item_type="signature", media_data=signature, media_name="customer_signature.png",
            media_mime="image/png", visibility="client", author_name=who,
            body=f"Signature on {verb} {doc}",
        ))

    # 144ig — always record a tamper-evident signed-approval certificate (estimate OR work order)
    await _record_signature(db, order, decision, signature, who, request)
    if decision == "accept" and order.is_estimate:
        # Build 75: record WHEN the customer approved, so the approval is auditable
        # independently of the status the estimate happens to land in.
        order.estimate_approved_at = now_utc()
        try:
            from backend.services.webhooks import emit_event   # WS-C: was registered but never fired
            await emit_event(db, order.org_id, "estimate.accepted", {
                "id": order.id, "number": order.order_number, "total": order.total})
        except Exception:  # noqa: BLE001 — webhooks never block the customer's decision
            pass

    # G1 — the shop hears about it: owner, the job's manager and its assignee.
    from backend.services.customer_messages import notify_staff_about_customer
    approved = decision == "accept"
    await notify_staff_about_customer(
        db, order, kind="estimate.approved" if approved else "estimate.declined",
        title=f"{doc.capitalize()} {'approved' if approved else 'declined'} · {order.order_number}",
        body=f"{who or 'The customer'} {'approved' if approved else 'declined'} the {doc} online."
             + (f" Reason: {reason}" if reason else "")
             + (f" Left out: {', '.join(order._skipped_lines)}." if getattr(order, "_skipped_lines", None) else ""))

    if approved and order.is_estimate:
        try:   # Build 144w: workflow automations for estimate_approved (best-effort).
            from backend.services import automation as _auto
            await _auto.run(db, order.org_id, "estimate_approved", order=order)
        except Exception:  # noqa: BLE001
            pass

    target = await _decision_target(db, order, decision)
    if not target or target.key == order.status:
        return None
    return await _move_for_customer(db, order, target, f"{verb.capitalize()} by customer", who)


async def _decision_target(db: AsyncSession, order: "Order", decision: str):
    """Where the document goes: the status the shop configured for this decision (144ii), else
    the built-in default for estimates (accept → the "converts to order" status, or a closed
    one; decline → a dropped one). Work orders without a configured status stay put."""
    from backend.models import OrderStatus
    cfg_key = await _configured_target_key(db, order, decision)
    if cfg_key:
        return (await db.execute(select(OrderStatus).where(
            OrderStatus.org_id == order.org_id, OrderStatus.key == cfg_key,
            OrderStatus.record_type == ("estimate" if order.is_estimate else "work_order"),
            OrderStatus.active == True))).scalars().first()  # noqa: E712
    if not order.is_estimate:
        return None
    est = (OrderStatus.org_id == order.org_id, OrderStatus.is_estimate == True,  # noqa: E712
           OrderStatus.active == True)  # noqa: E712
    if decision == "accept":
        return ((await db.execute(select(OrderStatus).where(
            *est, OrderStatus.converts_to_order == True))).scalars().first()  # noqa: E712
            or (await db.execute(select(OrderStatus).where(
                *est, OrderStatus.status_group == "closed"))).scalars().first())
    return (await db.execute(select(OrderStatus).where(
        *est, OrderStatus.status_group == "dropped"))).scalars().first()


async def _move_for_customer(db: AsyncSession, order: "Order", target, note: str, who: str) -> Optional[str]:
    """E3 — run the customer's decision through the same status change staff use. A shop gate
    meant for staff (e.g. "needs a comment first") must not undo what the customer decided, so
    when one refuses, the status is set directly and the job says why."""
    from backend.models import OrderStatusLog
    from backend.routers.feed import log_system_event
    from backend.routers.orders import SystemActor, _apply_status_change, _convert_estimate
    actor = SystemActor(order.org_id, name=who or "Customer")
    await db.refresh(order, ["lines"])
    try:
        res = await _apply_status_change(db, actor, order, target.key, note=note)
        return res.get("converted_order_id")
    except HTTPException as exc:
        if not order.is_estimate:
            # A work order's gates (payment, checklist, stock, signature) hold even for the customer.
            await log_system_event(db, order.org_id, "order", order.id,
                                   f"Customer {note.split(' ')[0].lower()}; status not changed: {exc.detail}")
            return None
        prev = order.status
        order.status = target.key
        order.status_entered_at = _dt.utcnow()
        db.add(OrderStatusLog(order_id=order.id, from_status=prev, to_status=target.key, note=note))
        await log_system_event(db, order.org_id, "order", order.id,
                               f"Moved to '{target.name}' for the customer without the usual check: {exc.detail}")
        await db.flush()
        if getattr(target, "converts_to_order", False) and order.is_estimate and not order.converted_order_id:
            try:
                return await _convert_estimate(db, actor, order)
            except HTTPException as conv:
                # Q27: e.g. the asset is still on an open job. The customer's decision stands; the
                # shop converts it once the other job is closed.
                await log_system_event(db, order.org_id, "order", order.id,
                                       f"Accepted, but not converted to a work order: {conv.detail}")
                await db.flush()
                return None
        return None


@router.get("/track/{token}")
async def track(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    order = await _load(db, token)
    return _etagged(request, await _track_payload(db, order, f"/api/media/track/{token}"))


# A busy job's updates are capped like the staff timeline (feed.py): newest first.
TRACK_UPDATES_LIMIT = 200
_MEDIA_ITEMS = ("photo", "signature", "file")


def _etagged(request: Request, payload: dict) -> Response:
    """The page polls every 20 s (PERF-01): answer 304 while nothing it shows has changed.
    `no-cache` lets the browser keep the copy but revalidate every poll; never a shared cache."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    resp = JSONResponse(jsonable_encoder(payload))
    etag = '"' + hashlib.sha256(resp.body).hexdigest()[:32] + '"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer"}
    inm = request.headers.get("if-none-match") or ""
    if etag in [t.strip().removeprefix("W/") for t in inm.split(",")]:
        return Response(status_code=304, headers=headers)
    resp.headers.update(headers)
    return resp


async def _track_payload(db: AsyncSession, order: "Order", media_base: str) -> dict:
    """Everything the customer sees for one job. The track page and the customer portal's job
    view both show this, so the two pages never drift apart. Photos and files are URLs under
    ``media_base`` (the link's own token, routers/media.py), never inline base64 (PERF-01)."""
    client = (await db.execute(select(Client).where(Client.id == order.client_id))).scalar_one_or_none() if order.client_id else None
    device = (await db.execute(select(Device).where(Device.id == order.device_id))).scalar_one_or_none() if order.device_id else None
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    loc = (await db.execute(select(Location).where(Location.id == order.location_id))).scalar_one_or_none() if order.location_id else None

    # status timeline (public-safe)
    logs = (await db.execute(
        select(OrderStatusLog).where(OrderStatusLog.order_id == order.id).order_by(OrderStatusLog.changed_at)
    )).scalars().all()

    # Shared before the job changed customer = shared with somebody else.
    from backend.services.job_customer import changed_at
    since = await changed_at(db, order.id)

    # only client-visible feed items; the attachment itself stays in the DB / storage
    feed = (await db.execute(
        select(EventFeedItem.id, EventFeedItem.item_type, EventFeedItem.body,
               EventFeedItem.media_name, EventFeedItem.media_mime, EventFeedItem.created_at,
               (EventFeedItem.media_data.isnot(None) | EventFeedItem.media_blob_id.isnot(None)).label("has_media"))
        .where(
            EventFeedItem.org_id == order.org_id,
            EventFeedItem.entity_type == "order",
            EventFeedItem.entity_id == order.id,
            EventFeedItem.visibility == "client",
            *([EventFeedItem.created_at > since] if since else []),
        ).order_by(desc(EventFeedItem.created_at)).limit(TRACK_UPDATES_LIMIT)
    )).all()

    # 144ct — staff replies to the customer are client-visible OrderComments (the work-order
    # ConversationPanel posts them). Surface them here so the customer actually sees the reply,
    # not just their own outgoing message. Merged into `updates` below, newest-first.
    from backend.models import OrderComment
    staff_msgs = (await db.execute(
        select(OrderComment).where(
            OrderComment.order_id == order.id,
            OrderComment.visible_to_client == True,  # noqa: E712
            *([OrderComment.created_at > since] if since else []),
        ).order_by(desc(OrderComment.created_at))
    )).scalars().all()

    # The shop's own status names; any status outside the six-step flow is placed by its group,
    # and a dropped job ("Not collected", "Cancelled") stops the progress bar instead of
    # pretending it's back at "Received".
    from backend.models import OrderStatus as _OS
    _sts = {s.key: s for s in (await db.execute(select(_OS).where(
        _OS.org_id == order.org_id,
        _OS.record_type == ("estimate" if getattr(order, "is_estimate", False) else "work_order")))).scalars().all()}
    _cur_st = _sts.get(order.status)
    _group = getattr(_cur_st, "status_group", None)
    stopped = _group == "dropped"
    if getattr(order, "is_estimate", False):
        stages = EST_STAGES
        stage_index = EST_STAGE_BY_GROUP.get(_group or "", 0)
    else:
        stages = [{"key": s, "label": STAGE_LABEL[s]} for s in STAGE_FLOW]
        try:
            stage_index = STAGE_FLOW.index(order.status)
        except ValueError:
            stage_index = {"new": 0, "pending": 2, "in_progress": 3, "ready": 4, "closed": 5}.get(_group or "", 0)

    def _label(key):
        return STAGE_LABEL.get(key) or (_sts[key].name if key in _sts else (key or "").replace("_", " ").capitalize())

    # Display currency for the public page: order snapshot → client pref → base.
    from backend.services import currency as _cur
    from backend.services import industry as _ind
    _ci = await _cur.resolve_for_client(db, order.org_id, order.client_id, order.currency_code)
    _fx = order.fx_rate or _ci["rate"]

    # 144ir — client-safe itemised lines for the estimate/DVI view (no cost data)
    from backend.models import OrderLine as _OL
    _lines = (await db.execute(select(_OL).where(_OL.order_id == order.id))).scalars().all()
    def _line_amt(l):
        base = (l.unit_price or 0) * (l.qty or 1)
        disc = base * (l.discount or 0) / 100 if (l.discount_type or "pct") == "pct" else (l.discount or 0)
        return q2((base - disc) * (_fx or 1))
    # Several items per job: each line says which item it's for; item by item, whole job last.
    from backend.services import multi_asset as _ma
    _inames = await _ma.item_names(db, order.org_id, [l.order_item_id for l in _lines])
    if _inames:
        _lines = _ma.sort_by_item(_lines, _inames, key=lambda l: l.order_item_id)
    # A kit set to print as one line is one row here too (kit_print is the only way customer
    # pages get lines); its amount is the sum of its real lines.
    from backend.services import kit_print as _kp
    def _amt(l):
        return q2(sum(_line_amt(m) for m in l.members)) if getattr(l, "is_kit", False) else _line_amt(l)
    lines_pub = [{"id": _row_id(l),
                  # E5 — what leaving this row out takes off the total (tax included), and its kit:
                  # a kit is approved or left out as a whole
                  "total": q2(sum(float(m.total or 0) for m in _row_members(l)) * (_fx or 1)),
                  "group": getattr(_row_members(l)[0], "bundle_group_id", None),
                  "label": l.description or (l.kind or l.line_type or "Item").title(),
                  "qty": l.qty or 1, "kind": l.kind or l.line_type,
                  "amount": _amt(l),
                  **({"includes": list(l.includes)} if getattr(l, "includes", None) else {}),
                  **({"item": (_inames.get(l.order_item_id) or (None,))[0]} if _inames else {})}
                 for l in _kp.customer_lines(_lines)]

    # 144ix — customer review capture: expose active feedback settings + whether this
    # order already has a submitted rating. Actual submit is token-gated below.
    feedback_block = None
    fset = (await db.execute(select(FeedbackSettings).where(
        FeedbackSettings.org_id == order.org_id))).scalar_one_or_none()
    if fset and fset.active:
        from backend.routers.feedback import of_current_customer
        fb_existing = (await db.execute(select(Feedback).where(
            Feedback.order_id == order.id, *await of_current_customer(db, order.id)).order_by(Feedback.created_at.desc()))).scalars().first()
        feedback_block = {
            "system": fset.system,
            "heading": fset.heading,
            "subheading": fset.subheading,
            "question": fset.question,
            "clarify_question": fset.clarify_question,
            "bands": fset.bands or {},
            "google_review_url": getattr(fset, "google_review_url", None),
            "submitted": bool(fb_existing and fb_existing.submitted_at),
            "rating": fb_existing.rating if (fb_existing and fb_existing.submitted_at) else None,
        }

    # 144ix — shop branding + pickup details for the public page (white-label + logistics)
    _show_logo = getattr(org, "page_show_logo", True) or getattr(org, "oe_show_logo", True)
    brand_color = (getattr(org, "page_color", None) or getattr(org, "brand_primary_color", None)) if org else None
    shop_address = (loc.address if (loc and getattr(loc, "address", None)) else getattr(org, "company_address", None))
    shop_phone = (loc.phone if (loc and getattr(loc, "phone", None)) else getattr(org, "company_phone", None))

    # Forms → Customize → "Shows on: Customer portal" — only fields the shop ticked, never the rest.
    from backend.routers.forms import shown_values
    custom_fields = await shown_values(db, order.org_id, "show_in_portal", order=order, device=device, client=client)

    return {
        "lines": lines_pub,
        "custom_fields": custom_fields,
        "logo_data": (org.logo_data if (org and _show_logo) else None),
        "brand_color": brand_color,
        "website": getattr(org, "website", None) if org else None,
        "shop_address": shop_address,
        "shop_hours": (loc.working_hours if (loc and getattr(loc, "working_hours", None)) else None),
        "location_name": (loc.name if loc else None),
        "feedback": feedback_block,
        "order_number": order.order_number,
        "currency_code": _ci["code"],
        "currency_symbol": _ci["symbol"],
        "fx_rate": _fx,
        "total_converted": q2((order.total or 0) * _fx) if _fx else order.total,
        "status": order.status,
        "is_estimate": bool(getattr(order, "is_estimate", False)),
        "stage_label": _label(order.status),
        "stage_index": stage_index,
        "stopped": stopped,
        "stages": stages,
        "shop_name": org.name if org else "Repair shop",
        "shop_phone": shop_phone,
        "client_name": client.name if client else None,
        "device": ((" ".join(p for p in [device.brand, device.model] if p) or None) if device else None),
        # 144hc — customer-facing asset noun (Vessel / Vehicle / Unit / Device…)
        "asset_label": _ind.asset_label(getattr(device, "template_key", None)) if device else None,
        "complaint": order.complaint,
        "total": order.total,
        # What the customer has paid and still owes, in their currency — so a settled job
        # says "Paid" instead of a bare "Total" the customer might think they still owe.
        **(await _paid_fields(db, order, _fx)),
        "created_at": order.created_at.isoformat() if order.created_at else None,
        # 144dr — only expose the scheduled date when the org opted in.
        "scheduled_for": (order.scheduled_for.isoformat() if order.scheduled_for else None) if getattr(org, "oe_show_scheduled", False) else None,
        "scheduled_to": (order.scheduled_to.isoformat() if getattr(order, "scheduled_to", None) else None) if getattr(org, "oe_show_scheduled", False) else None,
        "awaiting_approval": (awaiting := await _can_sign(db, order)),
        # E5 — estimate terms: valid until, which version, picking lines, the deposit at approval
        "valid_until": order.estimate_valid_until.isoformat() if (order.is_estimate and order.estimate_valid_until) else None,
        "expired": await _expired(db, order),
        "revision": _revision(order) if order.is_estimate else None,
        "can_choose_lines": bool(awaiting and order.is_estimate and len(lines_pub) > 1
                                 and getattr(org, "oe_estimate_line_choice", True)),
        "deposit": await _deposit_block(db, order, _fx),
        # Per-status messaging rule (services/messaging_rule): box hidden client-side, enforced
        # server-side. When it's closed for this order, the page offers "Start a new request".
        **(await _message_fields(db, order, org)),
        "allow_recommend": getattr(org, "oe_allow_recommend", True),
        "recommendations": await _public_recommendations(db, order, media_base),
        "checklist": await _public_checklist(db, order),
        "invoice": (lambda i: _public_invoice_block(i, _fx) if i else None)(await _order_invoice(db, order)),
        "has_signature": bool((await db.execute(select(DocumentSignature.id).where(
            DocumentSignature.order_id == order.id,
            *([DocumentSignature.signed_at > since] if since else [])).limit(1))).first()),
        "timeline": [
            {"to": l.to_status, "label": _label(l.to_status),
             "at": l.changed_at.isoformat() if l.changed_at else None}
            for l in logs
        ],
        "updates": sorted(
            [
                {"type": f.item_type, "body": f.body,
                 # a URL now (PERF-01); the field keeps its name so older pages still show it
                 "media_data": (_url := (f"{media_base}/feed/{f.id}"
                                         if f.item_type in _MEDIA_ITEMS and f.has_media else None)),
                 "media_url": _url,
                 "media_name": f.media_name, "media_mime": f.media_mime,
                 "at": f.created_at.isoformat() if f.created_at else None}
                for f in feed
            ] + [
                # 144ct — staff reply shown to the customer as a shop message
                {"type": "shop_message", "body": c.body, "media_data": None, "media_url": None,
                 "media_name": None, "media_mime": None,
                 "at": c.created_at.isoformat() if c.created_at else None}
                for c in staff_msgs
            ],
            key=lambda u: u["at"] or "", reverse=True,
        ),
    }


@router.post("/track/{token}/respond")
async def respond(token: str, data: AcceptIn, request: Request, db: AsyncSession = Depends(get_db)):
    order = await _load(db, token, action=True)
    # E2 — lock the row so two clicks (or two tabs) can't both decide
    order = (await db.execute(select(Order).where(Order.id == order.id).with_for_update())).scalar_one()
    who = data.name or (
        (await db.execute(select(Client).where(Client.id == order.client_id))).scalar_one_or_none().name
        if order.client_id else "Customer"
    )
    converted_id = await _respond(db, order, data, who, request)
    await db.commit()
    return {"ok": True, "decision": data.decision, "converted_order_id": converted_id}


async def _respond(db: AsyncSession, order: "Order", data: AcceptIn, who: str, request: Request) -> Optional[str]:
    """The checks and the decision shared by the track page and the customer portal."""
    if await _already_decided(db, order):
        raise HTTPException(409, "You've already responded to this. Contact the shop to change your answer.")
    if data.decision not in ("accept", "decline"):
        raise HTTPException(400, "Invalid decision")
    if await _expired(db, order):
        raise HTTPException(410, f"This estimate expired on {order.estimate_valid_until:%d %b %Y}. "
                                 "Contact the shop for an up-to-date one.")
    if not await _can_sign(db, order):
        raise HTTPException(403, "Online approval is not available for this document right now")
    if data.decision == "accept" and not data.signature and await _signature_required(db, order):
        raise HTTPException(422, "A signature is required to accept this document")
    if data.decision == "accept" and data.skip_line_ids:
        if not await _line_choice(db, order):
            raise HTTPException(403, "This shop asks you to approve the whole estimate. Contact them to change it.")
        await _skip_lines(db, order, data.skip_line_ids, who)
    signature = data.signature
    if signature:
        # PR A: a PNG of sane size, checked from its header before decoding (a bomb never decodes)
        from backend.services import images
        try:
            signature = await images.clean_signature(signature)
        except images.BadSignature:
            raise HTTPException(422, images.SIGNATURE_ERROR)
    return await _decide_estimate(db, order, data.decision, signature, who, request, reason=data.reason)


async def _line_choice(db: AsyncSession, order: "Order") -> bool:
    """E5 — the shop lets customers untick estimate lines (Settings → Customer pages)."""
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    return bool(org and getattr(org, "oe_estimate_line_choice", True))


async def _public_rows(db: AsyncSession, order: "Order") -> list:
    """The estimate's lines as the customer sees them (a kit printed as one line is one row)."""
    from backend.models import OrderLine as _OL
    from backend.services import kit_print as _kp
    from backend.services import multi_asset as _ma
    lines = (await db.execute(select(_OL).where(_OL.order_id == order.id))).scalars().all()
    names = await _ma.item_names(db, order.org_id, [ln.order_item_id for ln in lines])
    if names:
        lines = _ma.sort_by_item(lines, names, key=lambda ln: ln.order_item_id)
    return _kp.customer_lines(lines)


def _row_id(row) -> str:
    """A customer row's id is its first real line's id; the row stands for all of its lines."""
    return row.members[0].id if getattr(row, "is_kit", False) else row.id


def _row_members(row) -> list:
    return list(row.members) if getattr(row, "is_kit", False) else [row]


async def _skip_lines(db: AsyncSession, order: "Order", skip_ids: list[str], who: str) -> None:
    """E5 — line-by-line approval: the customer accepts the estimate without some of its lines.
    What was offered is kept as a revision (with what they left out); the lines they skipped come
    off the estimate before it becomes the job. Lines of one kit go together."""
    if not order.is_estimate:
        raise HTTPException(400, "Lines can only be left out of an estimate")
    from backend.models import OrderLine as _OL
    from backend.models import TimeEntry as _TE
    from backend.routers.orders import _recalc_order
    rows = await _public_rows(db, order)
    by_id = {_row_id(r): r for r in rows}
    skip = list(dict.fromkeys(skip_ids))
    if any(i not in by_id for i in skip):
        raise HTTPException(400, "That line isn't on this estimate. Reload the page and try again.")
    drop = {m.id for i in skip for m in _row_members(by_id[i])}
    kits = {m.bundle_group_id for r in rows for m in _row_members(r) if m.id in drop and m.bundle_group_id}
    if kits:     # a kit is all-or-nothing, even when it prints item by item
        drop |= {m.id for r in rows for m in _row_members(r) if m.bundle_group_id in kits}
    if all(m.id in drop for r in rows for m in _row_members(r)):
        raise HTTPException(400, "Keep at least one line, or decline the estimate instead.")
    skipped = [r.description for r in rows if any(m.id in drop for m in _row_members(r))]
    await snapshot_revision(db, order, decision="approved", skipped=skipped)   # what was offered
    from backend.services.invoice_money import release_line
    for lid in drop:
        await release_line(db, lid)
    await db.execute(_TE.__table__.update().where(_TE.order_line_id.in_(drop)).values(order_line_id=None))
    from backend.models import Recommendation as _R      # an approved extra whose line is left out
    await db.execute(_R.__table__.update().where(_R.order_id == order.id, _R.order_line_id.in_(drop)).values(
        order_line_id=None, status="declined", decline_reason="not_needed", decided_at=_dt.utcnow()))
    await db.execute(_OL.__table__.delete().where(_OL.order_id == order.id, _OL.id.in_(drop)))
    await db.flush()
    db.expire(order, ["lines"])
    await _recalc_order(db, order)
    if float(order.deposit_amount or 0) > float(order.total or 0):
        order.deposit_amount = q2(float(order.total or 0))   # a deposit never asks for more than the job
    db.add(EventFeedItem(org_id=order.org_id, entity_type="order", entity_id=order.id, item_type="status",
                         visibility="internal", body=f"{who or 'The customer'} left out: {', '.join(skipped)}"))
    order._skipped_lines = skipped     # read by the staff alert in _decide_estimate


async def snapshot_revision(db: AsyncSession, order: "Order", *, decision: Optional[str] = None,
                            skipped: Optional[list] = None, note: Optional[str] = None, actor=None):
    """E5 — keep the estimate as it stands now (lines, total, terms, the customer's answer) as history."""
    from backend.models import EstimateRevision
    from backend.models import OrderLine as _OL
    lines = (await db.execute(select(_OL).where(_OL.order_id == order.id))).scalars().all()
    if decision is None:
        last = (await db.execute(select(DocumentSignature.decision).where(
            DocumentSignature.order_id == order.id, DocumentSignature.doc_type == "estimate",
            DocumentSignature.revision == _revision(order)).order_by(DocumentSignature.signed_at.desc())
        )).scalars().first()
        decision = {"accept": "approved", "decline": "declined"}.get(last or "")
    rev = EstimateRevision(
        org_id=order.org_id, order_id=order.id, revision=_revision(order),
        lines=[{"description": ln.description, "qty": float(ln.qty or 0), "unit_price": float(ln.unit_price or 0),
                "total": float(ln.total or 0), "kind": ln.kind or ln.line_type} for ln in lines],
        total=float(order.total or 0), valid_until=order.estimate_valid_until,
        deposit_amount=float(order.deposit_amount or 0), decision=decision,
        decline_reason=order.estimate_decline_reason if decision == "declined" else None,
        skipped=list(skipped or []), note=(note or "")[:500] or None,
        created_by_id=getattr(actor, "id", None), created_by_name=getattr(actor, "name", None))
    db.add(rev)
    await db.flush()
    return rev


async def _paid_toward_deposit(db: AsyncSession, order: "Order") -> float:
    """Money that counts toward the deposit: for a deposit asked at an estimate's approval, what
    was paid since the approval (an earlier diagnostic fee doesn't count); otherwise all of it."""
    from sqlalchemy import func

    from backend.models import Payment
    from backend.services.order_money import net_paid
    since = getattr(order, "estimate_approved_at", None)
    if not since:
        return await net_paid(db, order.id)
    rows = dict((await db.execute(select(Payment.kind, func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.order_id == order.id, Payment.paid_at >= since).group_by(Payment.kind))).all())
    return q2(float(rows.get("payment", 0) or 0) + float(rows.get("prepayment", 0) or 0)
              - abs(float(rows.get("refund", 0) or 0)))


async def _deposit_block(db: AsyncSession, order: "Order", fx) -> Optional[dict]:
    """E5 — the deposit the shop asks for at approval: how much, what's paid, and whether the
    customer can pay it online now (once they've approved, while the job is open and before it's
    invoiced; after that the invoice is what they pay)."""
    amount = q2(float(order.deposit_amount or 0))
    if amount <= 0:
        return None
    from backend.models import OrderStatus as _OS
    st = (await db.execute(select(_OS).where(
        _OS.org_id == order.org_id, _OS.key == order.status,
        _OS.record_type == ("estimate" if order.is_estimate else "work_order")))).scalars().first()
    stopped = bool(order.closed_at or (st and (st.is_terminal or st.status_group in ("closed", "dropped"))))
    if not stopped:
        from backend.services.invoice_money import invoices_for_order
        stopped = bool(await invoices_for_order(db, order.id))
    paid = q2(min(max(0.0, await _paid_toward_deposit(db, order)), amount))
    due = q2(amount - paid)
    approved = (not order.is_estimate) or bool(order.estimate_approved_at)
    rate = fx or 1
    return {"amount": q2(amount * rate), "paid": q2(paid * rate), "due": q2(due * rate),
            "can_pay": bool(due > 0 and approved and not stopped)}


@router.post("/track/{token}/deposit", status_code=201)
async def track_deposit_link(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    """E5 — the customer pays the deposit the shop asked for: a pay link for what's still due on it
    (the same link again while it still asks for that amount)."""
    from backend.services.ratelimit import aenforce as _rate, client_ip as _ip
    await _rate("track_deposit", f"{_ip(request)}:{token}", limit=10, window_sec=600)
    order = await _load(db, token, action=True)
    order = (await db.execute(select(Order).where(Order.id == order.id).with_for_update())).scalar_one()
    block = await _deposit_block(db, order, 1)
    if not block or not block["can_pay"]:
        raise HTTPException(409, "There's no deposit to pay on this right now.")
    from backend.config import settings
    from backend.models import PaymentIntent
    from backend.services import payments as pay
    existing = (await db.execute(select(PaymentIntent).where(
        PaymentIntent.org_id == order.org_id, PaymentIntent.order_id == order.id,
        PaymentIntent.status.in_(("created", "viewed", "pending"))
    ).order_by(PaymentIntent.created_at.desc()))).scalars().first()
    if existing and abs(float(existing.amount or 0) - block["due"]) < 0.005:
        intent = existing
    else:
        if existing:      # one live link per job: a stale one is closed at the provider first
            from backend.services.order_money import revoke_pay_link
            await revoke_pay_link(db, existing)
        try:
            intent = await pay.create_intent(db, org_id=order.org_id, order_id=order.id,
                                             amount=block["due"], account_id=None)
        except RuntimeError:
            raise HTTPException(502, "Online payment isn't available right now. Please contact the shop.")
        await db.commit()
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    rel = intent.checkout_url if (intent.provider != "simulated" and intent.checkout_url) else f"/pay/{intent.id}"
    url = (base + rel) if (base and rel.startswith("/")) else rel
    return {"intent_id": intent.id, "amount": float(intent.amount), "currency": intent.currency, "url": url}


@router.get("/track/{token}/certificate.pdf")
async def track_certificate(token: str, db: AsyncSession = Depends(get_db)):
    """144ig — token-gated download of the signed-approval certificate for this order's
    latest client signature (estimate or work order). No auth: the track token is the
    customer's capability to their own document."""
    from fastapi.responses import Response
    from backend.services import signcert
    from backend.services.ratelimit import aenforce
    order = await _load(db, token)
    await aenforce("track_cert", order.id, 20, 600)   # PR A: a customer re-opening it is fine, a loop is not
    from backend.services.job_customer import changed_at
    since = await changed_at(db, order.id)     # an earlier customer's approval isn't this one's to download
    sig = (await db.execute(select(DocumentSignature).where(
        DocumentSignature.order_id == order.id,
        *([DocumentSignature.signed_at > since] if since else [])).order_by(DocumentSignature.signed_at.desc()))).scalars().first()
    if not sig:
        raise HTTPException(404, "No signed document for this order")
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    pdf = await signcert.certificate_pdf(sig, order, org)   # off the event loop, built once
    fname = f"approval-{order.order_number or order.id[:8]}.pdf"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{fname}"'})


@router.get("/track/{token}/einvoice.xml")
async def track_einvoice(token: str, db: AsyncSession = Depends(get_db)):
    """144if — token-gated public download of the order's issued e-invoice (UBL 2.1 XML).
    No auth: the track token is the customer's capability to see their own document."""
    from fastapi.responses import Response
    order = await _load(db, token)
    inv = await _order_invoice(db, order)
    if not inv or not getattr(inv, "einvoice_xml", None):
        raise HTTPException(404, "No e-invoice available")
    fname = f"einvoice-{inv.einvoice_number or inv.invoice_number or 'document'}.xml"
    return Response(content=inv.einvoice_xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ════════════════════════════════════════════════════════════
#  Customer portal — durable per-client magic link (no auth).
#  /portal/{token} lets a customer see ALL their work orders &
#  estimates, drill into one, and approve/decline estimates.
# ════════════════════════════════════════════════════════════
async def _paid_fields(db: AsyncSession, order: "Order", fx) -> dict:
    """amount_paid / balance_due (customer currency) and paid_in_full for one job."""
    from backend.services.order_money import balance_due, net_paid
    total = float(order.total or 0)
    paid = max(0.0, await net_paid(db, order.id))
    due = await balance_due(db, order)          # net of payments, refunds and credit notes
    return _paid_dict(total, paid, due, fx)


def _paid_dict(total: float, paid: float, due: float, fx) -> dict:
    rate = fx or 1
    return {
        "amount_paid": q2(paid * rate),
        "balance_due": q2(due * rate),
        "paid_in_full": total > 0 and due <= 0,
    }


_VOID_INVOICE = ("void", "voided", "cancelled", "canceled")


async def _paid_fields_many(db: AsyncSession, orders: list, fx_by_id: dict) -> dict:
    """QA-7: _paid_fields for a page of jobs in a fixed number of queries. Same rule as
    services/order_money (net_paid, credited, balance_due); test_fr_x1_access checks they agree."""
    from sqlalchemy import func as _f, or_ as _or
    from backend.models import Invoice, InvoiceOrder, Payment
    if not orders:
        return {}
    ids = [o.id for o in orders]
    by_kind: dict = {}
    for oid, kind, amt in (await db.execute(
            select(Payment.order_id, Payment.kind, _f.coalesce(_f.sum(Payment.amount), 0))
            .where(Payment.order_id.in_(ids)).group_by(Payment.order_id, Payment.kind))).all():
        by_kind.setdefault(oid, {})[kind] = float(amt or 0)
    # Credit notes: every non-void invoice with credit that bills one of these jobs, directly or
    # through the link table, shared by order total when it bills several.
    linked = select(InvoiceOrder.invoice_id).where(InvoiceOrder.order_id.in_(ids))
    invs = (await db.execute(select(Invoice.id, Invoice.order_id, Invoice.credited).where(
        _or(Invoice.order_id.in_(ids), Invoice.id.in_(linked)), Invoice.credited > 0,
        Invoice.status.notin_(_VOID_INVOICE)))).all()
    billed: dict = {iid: ({primary} if primary else set()) for iid, primary, _c in invs}
    if invs:
        for iid, oid in (await db.execute(select(InvoiceOrder.invoice_id, InvoiceOrder.order_id).where(
                InvoiceOrder.invoice_id.in_(list(billed))))).all():
            billed[iid].add(oid)
    shared = {oid for oids in billed.values() if len(oids) > 1 for oid in oids}
    totals = dict((await db.execute(select(Order.id, Order.total).where(Order.id.in_(shared)))).all()) if shared else {}
    credit: dict = {}
    for iid, _primary, cred in invs:
        oids = billed[iid]
        whole = sum(float(totals.get(o) or 0) for o in oids) if len(oids) > 1 else 0
        for oid in oids:
            if len(oids) <= 1:
                share = 1.0
            else:
                share = float(totals.get(oid) or 0) / whole if whole else 1 / len(oids)
            credit[oid] = credit.get(oid, 0.0) + float(cred or 0) * share
    out = {}
    for o in orders:
        k = by_kind.get(o.id, {})
        net = q2(q2(k.get("payment", 0.0) + k.get("prepayment", 0.0)) - q2(abs(k.get("refund", 0.0))))
        due = q2(max(0.0, float(o.total or 0) - float(getattr(o, "written_off", 0) or 0)
                     - net - q2(credit.get(o.id, 0.0))))
        out[o.id] = _paid_dict(float(o.total or 0), max(0.0, net), due, fx_by_id.get(o.id))
    return out


async def _can_sign_many(db: AsyncSession, org, orders: list, statuses: dict) -> dict:
    """QA-7: _can_sign for a page of jobs without per-job queries. `statuses` maps
    (record_type, key) to the shop's OrderStatus row."""
    if not orders or org is None:
        return {o.id: False for o in orders}
    decided = set((await db.execute(select(
        DocumentSignature.order_id, DocumentSignature.doc_type, DocumentSignature.revision).where(
        DocumentSignature.order_id.in_([o.id for o in orders])))).all())
    today_at: dict = {}
    out = {}
    for o in orders:
        doc_type = "estimate" if o.is_estimate else "work_order"
        if (o.id, doc_type, _revision(o)) in decided or _newer_than_shared(o):
            out[o.id] = False
            continue
        vu = getattr(o, "estimate_valid_until", None)
        if o.is_estimate and vu:
            if o.location_id not in today_at:
                today_at[o.location_id] = await shop_today(db, o.org_id, o.location_id)
            if vu < today_at[o.location_id]:
                out[o.id] = False
                continue
        if o.is_estimate:
            on, raw = getattr(org, "oe_allow_approval", True), getattr(org, "oe_approval_statuses", "") or ""
        else:
            on, raw = getattr(org, "oe_wo_allow_approval", False), getattr(org, "oe_wo_approval_statuses", "") or ""
        if not on:
            out[o.id] = False
            continue
        allowed = [s.strip() for s in raw.split(",") if s.strip()]
        if allowed:
            out[o.id] = o.status in allowed
        else:
            st = statuses.get((doc_type, o.status))
            out[o.id] = _open_to_answer(st, o)
    return out


def _newer_than_shared(order: "Order") -> bool:
    """An estimate the customer was given, changed into a new version they haven't been given."""
    return bool(order.is_estimate and order.estimate_shared_revision is not None
                and order.estimate_shared_revision < _revision(order))


def _open_to_answer(st, order: "Order") -> bool:
    """With no list of statuses chosen in Settings: any open one, except that an estimate the shop
    is still writing (a New or In progress status) can't be approved until it has been shared (sent,
    or its link copied), or its status is one marked "Let the customer accept or decline"."""
    if st is None:
        return True
    if st.is_terminal or st.status_group in ("closed", "dropped"):
        return False
    draft = order.is_estimate and st.status_group in ("new", "in_progress")
    return bool(not draft or st.shows_accept or order.estimate_shared_revision is not None)


async def _client_by_portal(db: AsyncSession, token: str, *, action: bool = False) -> Client:
    """The customer behind a portal link; ``action`` as in _load (reading stays open)."""
    if not token:
        raise HTTPException(404, "Not found")
    from backend.services import portal_links
    client = await portal_links.client_for(db, token)
    if not client:
        raise HTTPException(404, "Portal not found")
    set_tenant(db, client.org_id)   # the rest of this request only sees this client's shop
    from backend.services.org_live import assert_public_view_open
    await assert_public_view_open(db, client.org_id)    # owner call F5: off while admin-suspended
    if action:
        from backend.services.org_live import assert_public_live
        await assert_public_live(db, client.org_id)
    return client


def _order_card(o: "Order") -> dict:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "is_estimate": bool(o.is_estimate),
        "status": o.status,
        "stage_label": STAGE_LABEL.get(o.status, o.status.replace("_", " ").title()),
        "total": o.total,
        "complaint": o.complaint,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "warranty_until": o.warranty_until.isoformat() if o.warranty_until else None,
        "scheduled_for": o.scheduled_for.isoformat() if o.scheduled_for else None,
    }


PORTAL_PAGE_DEFAULT = 50
PORTAL_PAGE_MAX = 100


@router.get("/portal/{token}")
async def portal_home(token: str, db: AsyncSession = Depends(get_db),
                      limit: int = Query(PORTAL_PAGE_DEFAULT, ge=1, le=PORTAL_PAGE_MAX),
                      skip: int = Query(0, ge=0)):
    """The customer's jobs and estimates, newest first. QA-7: deleted (archived) jobs are left
    out, the list is paged (`limit`/`skip`, `has_more`; `counts` are the full totals), and a
    page costs the same handful of queries however many jobs it holds."""
    from sqlalchemy import func as _f
    client = await _client_by_portal(db, token)
    org = (await db.execute(select(Organisation).where(Organisation.id == client.org_id))).scalar_one_or_none()
    live = (Order.client_id == client.id, Order.archived.is_not(True))
    rows = (await db.execute(
        select(Order).where(*live).order_by(desc(Order.created_at), desc(Order.id)).offset(skip).limit(limit + 1)
    )).scalars().all()
    has_more = len(rows) > limit
    orders = rows[:limit]
    totals = {bool(est): (n, w) for est, n, w in (await db.execute(
        select(Order.is_estimate, _f.count(Order.id), _f.count(Order.warranty_until))
        .where(*live).group_by(Order.is_estimate))).all()}

    # What the job list shows beside each card: the item, the total in the customer's currency,
    # and whether the customer has something to do (approve, or choose recommended work).
    from backend.models import Recommendation as _R
    from backend.services import currency as _cur
    dev_ids = {o.device_id for o in orders if o.device_id}
    devices = {d.id: d for d in (await db.execute(select(Device).where(Device.id.in_(dev_ids)))).scalars().all()} if dev_ids else {}
    open_recs: dict = {}
    if orders and getattr(org, "oe_allow_recommend", True):
        for oid in (await db.execute(select(_R.order_id).where(
                _R.order_id.in_([o.id for o in orders]), _R.status == "sent"))).scalars().all():
            open_recs[oid] = open_recs.get(oid, 0) + 1
    ci = await _cur.resolve_for_client(db, client.org_id, client.id, None)
    # The shop's own status names, as the job page shows them.
    statuses: dict = {}
    for s in (await db.execute(select(OrderStatus).where(OrderStatus.org_id == client.org_id))).scalars().all():
        statuses.setdefault((s.record_type, s.key), s)
    # Same currency rule as the job page: the order's own currency wins over the client's
    # (one lookup per currency, not per job).
    by_code = {ci["code"]: ci}
    for code in {o.currency_code for o in orders if o.currency_code} - set(by_code):
        by_code[code] = await _cur.resolve_for_client(db, client.org_id, client.id, code)
    cur_of = {o.id: by_code[o.currency_code] if o.currency_code else ci for o in orders}
    fx = {o.id: o.fx_rate or cur_of[o.id]["rate"] or 1 for o in orders}
    can_sign = await _can_sign_many(db, org, orders, statuses)
    paid = await _paid_fields_many(db, orders, fx)

    def card(o: "Order") -> dict:
        c = _order_card(o)
        kind = "estimate" if o.is_estimate else "work_order"
        st = statuses.get((kind, o.status))
        c["stage_label"] = STAGE_LABEL.get(o.status) or (st.name if st else None) or c["stage_label"]
        d = devices.get(o.device_id)
        c.update({
            "device": (" ".join(p for p in [d.brand, d.model] if p) or None) if d else None,
            "total_converted": q2((o.total or 0) * fx[o.id]),
            "currency_symbol": cur_of[o.id]["symbol"],
            "awaiting_approval": can_sign[o.id],
            **paid[o.id],
            "open_recommendations": open_recs.get(o.id, 0),
        })
        return c

    work_orders = [card(o) for o in orders if not o.is_estimate]
    estimates = [card(o) for o in orders if o.is_estimate]
    _show_logo = getattr(org, "page_show_logo", True) or getattr(org, "oe_show_logo", True)
    return {
        "shop_name": org.name if org else "Repair shop",
        "client_name": client.name,
        "logo_data": (org.logo_data if (org and _show_logo) else None),
        "brand_color": (getattr(org, "page_color", None) or getattr(org, "brand_primary_color", None)) if org else None,
        "currency_symbol": ci["symbol"],
        "work_orders": work_orders,
        "estimates": estimates,
        "has_more": has_more,
        "skip": skip,
        "limit": limit,
        "counts": {
            "work_orders": totals.get(False, (0, 0))[0],
            "estimates": totals.get(True, (0, 0))[0],
            "under_warranty": sum(w for _n, w in totals.values()),
        },
    }


@router.get("/portal/{token}/order/{order_id}")
async def portal_order(token: str, order_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """One job in the portal: the same payload as the track page, plus the portal's own fields.
    `public_token` lets the portal reach the per-job extras (rating, new request, signed PDF,
    e-invoice) — the portal holder is the job's own customer, who already gets that link."""
    client = await _client_by_portal(db, token)
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.client_id == client.id, Order.archived.is_not(True))
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    payload = await _track_payload(db, order, f"/api/media/portal/{token}/{order.id}")
    from backend.services.track_links import link_expired
    payload.update({
        "id": order.id,
        # An expired track link (owner decision 8) is not handed out: the portal hides the parts
        # that need it instead of offering buttons that answer 410.
        "public_token": None if await link_expired(db, order) else order.public_token,
        "warranty_until": order.warranty_until.isoformat() if order.warranty_until else None,
        "can_approve": payload["awaiting_approval"],
    })
    return _etagged(request, payload)


@router.post("/portal/{token}/order/{order_id}/respond")
async def portal_respond(token: str, order_id: str, data: AcceptIn, request: Request, db: AsyncSession = Depends(get_db)):
    client = await _client_by_portal(db, token, action=True)
    if data.decision not in ("accept", "decline"):
        raise HTTPException(400, "Invalid decision")
    order = (await db.execute(
        select(Order).where(Order.id == order_id, Order.client_id == client.id, Order.archived.is_not(True)).with_for_update()
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    converted_id = await _respond(db, order, data, data.name or client.name, request)
    await db.commit()
    return {"ok": True, "decision": data.decision, "converted_order_id": converted_id}


# ── Customer → shop messages (land in the work-order feed) — 144ba ──
class MessageIn(BaseModel):
    body: str = Field(max_length=20_000)   # kept to 2000 when posted, as before; past this is abuse
    name: Optional[str] = Field(None, max_length=120)


async def _can_sign(db: AsyncSession, order: "Order") -> bool:
    """144ih — may the customer accept/decline+sign this document now? Estimates use
    oe_allow_approval; work orders are opt-in (oe_wo_allow_approval). Each has an
    optional comma-separated status allow-list; empty = any status (Orderry parity)."""
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    if not org or _newer_than_shared(order) or await _expired(db, order) or await _already_decided(db, order):
        return False
    if order.is_estimate:
        if not getattr(org, "oe_allow_approval", True):
            return False
        raw = getattr(org, "oe_approval_statuses", "") or ""
    else:
        if not getattr(org, "oe_wo_allow_approval", False):
            return False
        raw = getattr(org, "oe_wo_approval_statuses", "") or ""
    allowed = [s.strip() for s in raw.split(",") if s.strip()]
    if not allowed:
        # "any status" still means an open one: a closed or dropped job can't be approved again
        from backend.models import OrderStatus as _OS
        st = (await db.execute(select(_OS).where(
            _OS.org_id == order.org_id, _OS.key == order.status,
            _OS.record_type == ("estimate" if order.is_estimate else "work_order")))).scalars().first()
        return _open_to_answer(st, order)
    return order.status in allowed


async def _recommend_enabled(db: AsyncSession, org_id: str) -> bool:
    from backend.models import Organisation as _O
    org = (await db.execute(select(_O).where(_O.id == org_id))).scalar_one_or_none()
    return getattr(org, "oe_allow_recommend", True) if org else True


def _public_answer(value) -> Optional[str | list[str]]:
    """A checklist answer in words only: a picked part or service is just its name."""
    if isinstance(value, dict):
        value = value.get("name")
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, (str, int, float))]
    return str(value) if isinstance(value, (str, int, float)) and value != "" else None


async def _public_checklist(db: AsyncSession, order: "Order") -> list[dict]:
    """The checks the shop marked "Customer sees it", once answered. Label, kind and answer only:
    who ticked it, the template's titles and attached files stay with the shop."""
    import json as _json
    from backend.models import OrderChecklist, OrderChecklistItem
    rows = (await db.execute(select(OrderChecklistItem)
        .outerjoin(OrderChecklist, OrderChecklist.id == OrderChecklistItem.checklist_id)
        .where(OrderChecklistItem.order_id == order.id,
               OrderChecklistItem.org_id == order.org_id,
               OrderChecklistItem.client_visible == True,  # noqa: E712
               OrderChecklistItem.done == True)  # noqa: E712
        .order_by(OrderChecklist.created_at, OrderChecklist.id, OrderChecklistItem.sort_order))).scalars().all()
    out = []
    for c in rows:
        try:
            v = _json.loads(c.value) if c.value else None
        except Exception:
            v = None
        out.append({"label": c.label, "field_kind": c.field_kind,
                    "value": None if c.field_kind == "file" else _public_answer(v)})
    return out


async def _public_recommendations(db: AsyncSession, order: "Order", media_base: str) -> list[dict]:
    """Recommendations the customer should see: everything published (sent) or
    already decided. Drafts stay hidden. Public-safe fields only; the photo is a URL."""
    from sqlalchemy.orm import defer
    from backend.models import Recommendation as _R
    if not await _recommend_enabled(db, order.org_id):
        return []
    has_media = _R.media_data.isnot(None).label("has_media")
    rows = (await db.execute(select(_R, has_media).options(defer(_R.media_data)).where(
        _R.order_id == order.id, _R.status.in_(("sent", "approved", "declined")))
        .order_by(_R.created_at))).all()
    media = {r.id for r, m in rows if m}
    rows = [r for r, _m in rows]
    # Several items per job: say which item each one is for, so the customer decides per item.
    from backend.services.multi_asset import item_names
    names = await item_names(db, order.org_id, [r.order_item_id for r in rows])
    # An earlier customer's answer isn't this one's: "not now" is open again, and work they added
    # stays on the job without saying who added it.
    from backend.services.job_customer import changed_at
    since = await changed_at(db, order.id)
    theirs = {r.id for r in rows if since and r.decided_at and r.decided_at <= since}
    return [{
        "id": r.id, "title": r.title, "note": r.note,
        "qty": r.qty, "unit_price": r.unit_price,
        "line_total": q2((r.qty or 0) * (r.unit_price or 0)),
        "media_data": f"{media_base}/rec/{r.id}" if r.id in media else None,
        "status": "sent" if r.id in theirs and r.status == "declined" else r.status,
        "kind": r.kind, "urgency": r.urgency,
        "decline_reason": None if r.id in theirs else r.decline_reason,
        "decided_by_name": None if r.id in theirs else r.decided_by_name,
        "decided_at": r.decided_at.isoformat() if r.decided_at and r.id not in theirs else None,
        "item": (names[r.order_item_id][0] if r.order_item_id in names else None),
        "item_order": (names[r.order_item_id][1] if r.order_item_id in names else None),
    } for r in rows]


class RecDecideIn(BaseModel):
    approve_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=200)
    decline_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=200)  # older pages: "Decline all"
    later_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=200)    # "Not now": saved for later
    name: Optional[str] = Field(None, max_length=200)   # the name the customer typed when confirming


REMIND_AFTER_DAYS = 90


async def _decide_recommendations(db: AsyncSession, order: "Order", data: "RecDecideIn",
                                  request: Optional[Request] = None) -> dict:
    """The customer chooses which recommended items to add. Only what they tick is approved;
    anything they don't touch stays open (nothing is declined silently). "Not now" saves an
    item for later (declined + not_now + a reminder date). An item saved for later can still be
    added while the job is open. Approved items become order lines through the shared money
    seam; the rows are locked so a double tap can't add the same work twice."""
    if not await _recommend_enabled(db, order.org_id):
        raise HTTPException(403, "Recommendations are turned off for this shop")
    from backend.routers.orders import _is_closed
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == order.org_id, OrderStatus.key == order.status))).scalars().first()
    if (st and st.locks_edits) or await _is_closed(db, order.org_id, order):
        raise HTTPException(409, "This job is closed. Contact the shop to add more work.")
    from datetime import timedelta as _td

    from backend.models import Recommendation as _R
    from backend.routers.recommendations import approve_recommendation
    approve = list(dict.fromkeys(data.approve_ids or []))
    later = list(dict.fromkeys((data.later_ids or []) + (data.decline_ids or [])))
    # Declining is stored as "not now" too, but the reply counts what the customer chose: one
    # "later" and one "decline" used to come back as 2 and 2 (QA wave 3).
    declined_ids = set(data.decline_ids or []) - set(data.later_ids or [])
    if set(approve) & set(later):
        raise HTTPException(400, "An item can't be both added and saved for later")
    ids = approve + later
    if not ids:
        raise HTTPException(400, "Nothing selected")
    name = (data.name or "").strip()[:200] or None
    # The job's lock before any line goes in: two approvals at once (two taps, or the customer and
    # staff) queue up, so the job total is recomputed over every line and neither is lost.
    from backend.services.invoice_money import lock_order
    await lock_order(db, order.id)
    await db.refresh(order)
    rows = {r.id: r for r in (await db.execute(select(_R).where(
        _R.order_id == order.id, _R.org_id == order.org_id, _R.id.in_(ids))
        .with_for_update().execution_options(populate_existing=True))).scalars().all()}
    approved = later_n = declined_n = 0
    new_lines: list[str] = []
    skipped: list[str] = []
    for rid in approve:
        r = rows.get(rid)
        # Open items, and items saved for later (the customer changed their mind) can be added.
        if not r or r.status not in ("sent", "declined"):
            skipped.append(rid)
            continue
        line = await approve_recommendation(db, r)
        if line is None:                 # a parallel tap approved it first
            skipped.append(rid)
            continue
        r.decline_reason = None
        r.remind_after = None
        r.decided_by_name = name
        new_lines.append(line.id)
        approved += 1
    remind_on = await shop_today(db, order.org_id) + _td(days=REMIND_AFTER_DAYS) if later else None
    for rid in later:
        r = rows.get(rid)
        if not r or r.status != "sent":
            skipped.append(rid)
            continue
        r.status = "declined"
        r.decline_reason = "not_now"
        r.decided_at = now_utc()
        r.remind_after = remind_on
        r.decided_by_name = name
        later_n += 1
        declined_n += rid in declined_ids
    decided = approved + later_n
    if decided:
        order.rec_unread = (order.rec_unread or 0) + decided
        # Add the chosen work to the job's total (a job priced at check-in may have no lines
        # yet, so recomputing from lines would wipe its quoted price).
        from backend.routers.recommendations import add_approved_to_total
        await add_approved_to_total(db, order, new_lines)
        parts = []
        if approved:
            parts.append(f"added {approved} recommended item{'s' if approved != 1 else ''}")
        if later_n:
            parts.append(f"saved {later_n} for later")
        db.add(EventFeedItem(org_id=order.org_id, entity_type="order", entity_id=order.id,
                             item_type="status", visibility="internal",
                             body=f"{name or 'The customer'} {' and '.join(parts)}."))
        if approved:
            await customer_approved_work(db, order, name or "Customer")
        # Who confirmed and when is kept on each item (decided_by_name / decided_at); the signed
        # estimate/work-order record is left alone, so adding an extra never reads as "signed".
    return {"approved": approved, "saved_for_later": later_n - declined_n, "declined": declined_n, "skipped": skipped,
            "total": q2(float(order.total or 0))}


async def customer_approved_work(db: AsyncSession, order: "Order", who: str) -> None:
    """The customer said yes to recommended work (online, or by phone through staff). When the shop
    set a status for "customer accepts" on work orders, the job moves there through the normal
    status change, so status rules, notifications, webhooks and the job's own gates all apply."""
    if order.is_estimate:
        return
    from backend.models import OrderStatus as _OS
    cur = (await db.execute(select(_OS).where(
        _OS.org_id == order.org_id, _OS.key == order.status, _OS.record_type == "work_order"))).scalars().first()
    if cur and (cur.is_terminal or cur.status_group in ("closed", "dropped")):
        return      # a finished job stays where it is
    target = await _decision_target(db, order, "accept")
    if cur and target and (target.sort_order or 0) < (cur.sort_order or 0):
        return      # never backwards: a job already past that status stays where it is
    if target and target.key != order.status:
        await _move_for_customer(db, order, target, "Approved by customer", who)


async def _org(db: AsyncSession, org_id: str):
    return (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()


async def _message_fields(db: AsyncSession, order: "Order", org) -> dict:
    from backend.services.messaging_rule import messaging_state
    st = await messaging_state(db, order, org)
    return {"allow_messages": st["open"], "messages_until": st["until"],
            # closed for this order (not switched off shop-wide) → offer a new request instead
            "can_new_request": st["reason"] in ("status", "expired")}


async def _post_client_message(db: AsyncSession, order: "Order", body: str, who: str):
    from backend.services.messaging_rule import messaging_state
    st = await messaging_state(db, order, await _org(db, order.org_id))
    if st["reason"] == "off":
        raise HTTPException(403, "Messaging is turned off for this shop")
    if not st["open"]:
        raise HTTPException(403, "This order is closed — messaging is no longer available.")
    body = (body or "").strip()
    if not body:
        raise HTTPException(400, "Message is empty")
    if len(body) > 2000:
        body = body[:2000]
    db.add(EventFeedItem(
        org_id=order.org_id, entity_type="order", entity_id=order.id,
        item_type="client_message", body=body, author_name=who or "Customer", visibility="client"))
    order.client_msg_unread = (order.client_msg_unread or 0) + 1
    # G1 — tell the shop, once per burst: no new alert while the last one for this job is unread
    # and under 10 minutes old, so a chatty (or hostile) page can't flood staff phones.
    from datetime import timedelta as _td

    from backend.models import StaffNotification
    from backend.services.customer_messages import notify_staff_about_customer
    recent = (await db.execute(select(StaffNotification.id).where(
        StaffNotification.org_id == order.org_id, StaffNotification.kind == "client.message",
        StaffNotification.deep_link == f"/tech#/order/{order.id}", StaffNotification.read_at.is_(None),
        StaffNotification.created_at >= _dt.utcnow() - _td(minutes=10)).limit(1))).first()
    if not recent:
        name = "".join(ch for ch in (who or "the customer") if ch.isprintable())[:60] or "the customer"
        await notify_staff_about_customer(db, order, kind="client.message",
                                          title=f"Message from {name} · {order.order_number}",
                                          body=body[:300])


@router.post("/track/{token}/message")
async def track_message(token: str, data: MessageIn, request: Request,
                        db: AsyncSession = Depends(get_db)):
    from backend.core.webhook_security import client_ip
    from backend.services.ratelimit import aenforce
    from backend.services.ratelimit import client_ip as _ip
    await aenforce("track_msg", f"{_ip(request)}:{token}", limit=10, window_sec=600)
    await aenforce("track_msg_ip", client_ip(request), 30, 600)
    order = await _load(db, token, action=True)
    await aenforce("track_msg", order.id, 10, 600)   # no flooding a shop's inbox from one link
    who = data.name
    if not who and order.client_id:
        c = (await db.execute(select(Client).where(
            Client.id == order.client_id, Client.org_id == order.org_id))).scalar_one_or_none()
        who = c.name if c else None
    who = who or "Customer"
    await _post_client_message(db, order, data.body, who)
    await db.commit()
    return {"ok": True}


class NewRequestIn(BaseModel):
    body: str = Field(max_length=20_000)


@router.post("/track/{token}/new-request", status_code=201)
async def track_new_request(token: str, data: NewRequestIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Messaging closed on a finished order → the customer files a new request instead. It
    lands as an inquiry linked to the same customer and naming the same device, so staff can
    turn it into a work order in one click."""
    from datetime import timedelta as _td

    from backend.models import Lead
    from backend.routers.feed import log_system_event
    from backend.services.messaging_rule import messaging_state
    from backend.services.ratelimit import client_ip as _ip
    from backend.services.ratelimit import aenforce as _rate
    await _rate("track_new_req", f"{_ip(request)}:{token}", limit=3, window_sec=3600)
    order = await _load(db, token, action=True)
    st = await messaging_state(db, order, await _org(db, order.org_id))
    if st["reason"] not in ("status", "expired"):
        raise HTTPException(409, "Send a message on this order instead")
    body = (data.body or "").strip()[:2000]
    if not body:
        raise HTTPException(400, "Tell the shop what you need")
    client = (await db.execute(select(Client).where(Client.id == order.client_id))).scalar_one_or_none() if order.client_id else None
    device = (await db.execute(select(Device).where(Device.id == order.device_id))).scalar_one_or_none() if order.device_id else None
    dev = " ".join(p for p in [getattr(device, "brand", None), getattr(device, "model", None)] if p)
    ref = f"Follow-up to {order.order_number or 'a previous order'}" + (f" ({dev})" if dev else "")
    lead = Lead(org_id=order.org_id, location_id=order.location_id,
                name=(client.name if client else "Customer")[:200],
                phone=(client.phone if client else None), email=(client.email if client else None),
                client_id=client.id if client else None, source="web",
                inquiry=f"{ref}: {body}"[:2000], sla_due_at=now_utc() + _td(minutes=60))
    db.add(lead)
    await db.flush()
    await log_system_event(db, order.org_id, "lead", lead.id, f"New request from the track page — {ref}")
    await db.commit()
    return {"ok": True}


# ── 144ix — customer review capture on the track page (no auth; track token gated) ──
class TrackFeedbackIn(BaseModel):
    rating: int = Field(ge=-1, le=10)          # per rating system: routers/feedback.check_rating
    comment: Optional[str] = Field(None, max_length=2000)


@router.post("/track/{token}/feedback")
async def track_submit_feedback(token: str, data: TrackFeedbackIn, db: AsyncSession = Depends(get_db)):
    """Submit a rating for this order straight from the track page. Finds the
    order's feedback row (created by the status trigger) or creates one on the fly
    so the review ask works even without a configured trigger. Returns the band
    message + the shop's public-review link. F22: the link goes to every rater, whatever
    the score; never gate it on the rating (Google review policy, FTC review rule)."""
    order = await _load(db, token, action=True)
    fset = (await db.execute(select(FeedbackSettings).where(
        FeedbackSettings.org_id == order.org_id))).scalar_one_or_none()
    if not fset or not fset.active:
        raise HTTPException(403, "Feedback is not enabled for this shop")
    from backend.routers.feedback import already_rated, check_rating, lock_feedback, of_current_customer
    check_rating(fset.system, data.rating)
    await lock_feedback(db, order.org_id)   # PR A: two posts at once can't both rate the job
    if await already_rated(db, order.id):
        raise HTTPException(409, "Feedback already submitted")
    fb = (await db.execute(select(Feedback).where(
        Feedback.order_id == order.id, *await of_current_customer(db, order.id)).order_by(Feedback.created_at.desc()))).scalars().first()
    if not fb:
        fb = Feedback(org_id=order.org_id, order_id=order.id,
                      client_id=order.client_id, system=fset.system)
        db.add(fb)
    fb.system = fset.system
    fb.rating = data.rating
    fb.comment = (data.comment or None)
    fb.submitted_at = now_utc()
    from backend.routers.feed import log_system_event
    await log_system_event(db, order.org_id, "order", order.id,
                           f"Customer left feedback: {data.rating}{' — ' + data.comment if data.comment else ''}")
    await db.commit()
    from backend.routers.feedback import _band_message
    return {"ok": True,
            "message": _band_message(fset.system, data.rating, (fset.bands or {})),
            "google_review_url": getattr(fset, "google_review_url", None)}


@router.post("/portal/{token}/order/{order_id}/message")
async def portal_message(token: str, order_id: str, data: MessageIn, request: Request,
                         db: AsyncSession = Depends(get_db)):
    from backend.services.ratelimit import aenforce as _rate, client_ip as _ip
    await _rate("track_msg", f"{_ip(request)}:{token}", limit=10, window_sec=600)
    client = await _client_by_portal(db, token, action=True)
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.client_id == client.id, Order.archived.is_not(True)))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    await _post_client_message(db, order, data.body, data.name or client.name)
    await db.commit()
    return {"ok": True}


@router.post("/track/{token}/recommendations/decide")
async def track_decide_recs(token: str, data: RecDecideIn, request: Request, db: AsyncSession = Depends(get_db)):
    order = await _load(db, token, action=True)
    # lock the job: the decision may move its status, which must not race a second tap
    order = (await db.execute(select(Order).where(Order.id == order.id).with_for_update())).scalar_one()
    result = await _decide_recommendations(db, order, data, request)
    await db.commit()
    return {"ok": True, **result}


@router.post("/portal/{token}/order/{order_id}/recommendations/decide")
async def portal_decide_recs(token: str, order_id: str, data: RecDecideIn, request: Request,
                             db: AsyncSession = Depends(get_db)):
    client = await _client_by_portal(db, token, action=True)
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.client_id == client.id, Order.archived.is_not(True)).with_for_update())).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    result = await _decide_recommendations(db, order, data, request)
    await db.commit()
    return {"ok": True, **result}


# ════════════════════════════════════════════════════════════
#  Public online appointment (Orderry "Public pages → Online appointment")
#  No auth. A client opens /book/{slug}, picks a service + slot,
#  enters contact details, and the appointment lands in the schedule.
# ════════════════════════════════════════════════════════════
from datetime import datetime, timedelta
from backend.models import Organisation as _Org, Service, Employee, Appointment, Client, Order
from backend.services.public_name import public_staff_name
from backend.services.money import q2


async def _org_for_slug(db: AsyncSession, slug: Optional[str]) -> Optional[_Org]:
    """The shop a public link names: its org id, else its subdomain.
    SEC-01 (final review): the id is tried FIRST. A shop's link is /book/<org id> until it picks a
    subdomain, and a subdomain set to another shop's id (refused since, staff.change_subdomain,
    but possibly already saved) used to win and take that shop's page and bookings."""
    if not slug:
        return None
    org = (await db.execute(select(_Org).where(_Org.id == slug))).scalar_one_or_none()
    if org is None:
        org = (await db.execute(select(_Org).where(_Org.subdomain == slug.lower()))).scalar_one_or_none()
    return org


async def _org_by_slug(db: AsyncSession, slug: str) -> _Org:
    org = await _org_for_slug(db, slug)
    if not org:
        raise HTTPException(404, "Appointment page not found")
    set_tenant(db, org.id)   # the rest of this request only sees this shop
    from backend.services.org_live import PUBLIC_OFF_MESSAGE, org_is_live
    if not org_is_live(org):     # suspended: no online booking (services/org_live)
        raise HTTPException(403, PUBLIC_OFF_MESSAGE)
    return org


# ── Build 144bo: availability engine helpers ──────────────────────────────
# The engine lives in services/booking_slots.py so API v2 gives the same answer; the old
# private names stay importable from here.
from backend.services.booking_slots import (  # noqa: E402
    WEEKDAY_KEYS as _WEEKDAY_KEYS,  # noqa: F401
    busy_windows as _busy_windows,
    day_slots as _day_slots,
    day_window as _day_window,
    local_now as _local_now,
    parse_hhmm as _parse_hhmm,  # noqa: F401
    resolve_location as _resolve_location,
    service_duration as _service_duration,
    slot_is_free as _slot_is_free,  # noqa: F401
    slots_for_day as _slots_for_day,
)
from backend.services import booking_slots as _bs  # noqa: E402
from backend.services.dates import location_tz as _location_tz  # noqa: E402


# ── Back-compat (144dx): old /api/public/booking/* → /api/public/appointment/* ──
# The customer-facing page URL (/book/{slug}) is unchanged by the rename; this alias
# only covers direct calls to the pre-144dx API path (stale cached bundles, any
# third-party integration). 308 preserves the method and body for the POST flow.
@router.api_route("/booking/{rest:path}", methods=["GET", "POST"], include_in_schema=False)
async def _booking_api_compat(rest: str, request: Request):
    q = ("?" + request.url.query) if request.url.query else ""
    return RedirectResponse(url=f"/api/public/appointment/{rest}{q}", status_code=308)


@router.get("/appointment/{slug}")
async def appointment_config(slug: str, response: Response, db: AsyncSession = Depends(get_db)):
    """Public appointment page bootstrap: branding + bookable services + staff."""
    org = await _org_by_slug(db, slug)
    if not org.appointment_enabled:
        raise HTTPException(404, "Online appointment is disabled")
    # Public, anonymous, keyed only by the shop slug. Branding/services change
    # rarely, so a browser/CDN may serve a ≤60s-stale copy and skip 4 DB queries.
    response.headers["Cache-Control"] = "public, max-age=60"
    # 144ee — only services the org marked bookable appear on the public page.
    services = (await db.execute(select(Service).where(
        Service.org_id == org.id, Service.active == True,
        Service.bookable == True))).scalars().all()  # noqa: E712
    from backend.models import Category as _Cat
    _svc_cats = {c.id: c.name for c in (await db.execute(select(_Cat).where(
        _Cat.org_id == org.id, _Cat.entity_type == "service"))).scalars().all()}
    staff = (await db.execute(select(Employee).where(
        Employee.org_id == org.id, Employee.active == True))).scalars().all()  # noqa: E712
    locs = (await db.execute(select(Location).where(
        Location.org_id == org.id, Location.active == True))).scalars().all()  # noqa: E712
    return {
        "shop_name": org.name,
        "currency": getattr(org, "currency", None) or "$",
        # The item the customer brings, in the shop's industry wording, and the ID to ask for.
        **_booking_asset(org),
        "logo_data": org.logo_data if org.page_show_logo else None,
        "color": org.page_color, "radius": org.page_radius,
        "show_language": org.page_show_language,
        "allow_multiple": org.appointment_allow_multiple,
        "time_slot": org.appointment_time_slot,
        "lead_min": org.appointment_lead_min,
        "window_days": org.appointment_window_days,
        "theme": org.appointment_theme,
        "show_employee_step": getattr(org, "book_show_employee_step", True),  # 144dr
        # 144ek — employee_ids lets the wizard's staff step filter to those who can
        # perform the picked service (server also enforces it on submit).
        # ponytail: required_resource_types is stored + returned but not yet gated in
        # the slot engine (no resource-availability model). upgrade: add resource
        # appointments to _day_slots when shops actually book by resource.
        "services": [{"id": s.id, "name": s.name, "price": s.price,
                      "duration_min": s.duration_min or org.appointment_time_slot,
                      "category_id": s.category_id,
                      "employee_ids": getattr(s, "allowed_employee_ids", None) or [],
                      "category": (_svc_cats.get(s.category_id) if s.category_id else None) or s.category}
                     for s in services],
        # Customers see the name the shop chose (Settings › Public pages): full, first,
        # first + initial, or custom.
        "staff": [{"id": e.id, "name": public_staff_name(e, getattr(org, "public_employee_name", None))}
                  for e in staff],
        "locations": [{"id": l.id, "name": l.name,
                       "address": l.address, "phone": l.phone,
                       "working_hours": l.working_hours or {}} for l in locs],
    }


# Booking asks for the one ID a customer can find on their item: VIN for vehicles, HIN for
# boats, a serial number for everything else.
_BOOKING_ID = {
    "vin": ("VIN", "17 characters. On the dashboard by the windshield, or the driver's door frame."),
    "hin": ("HIN (hull ID)", "12 characters. Usually on the back of the hull, top right of the transom."),
    "serial": ("Serial number", "Usually on a label underneath or on the back, or in the settings."),
}


def _booking_id_kind(org) -> str:
    from backend.services import industry as _ind
    primary = (_ind.identifier_rule(_ind.normalize_template_key(getattr(org, "industry_template", None))) or {}).get("primary")
    return primary if primary in ("vin", "hin") else "serial"


def _booking_asset(org) -> dict:
    from backend.services import asset_tracking
    from backend.services import industry as _ind
    if not asset_tracking.on(org):
        return {"asset_label": None, "identifier": None}      # the shop keeps no items: nothing to ask
    d = _ind.describe(getattr(org, "industry_template", None))
    form = d["item_form"]
    example = {"example": form["examples"]["reported"]} if form else {}
    if _ind.own_numbers(d["key"]):        # a garment or a ring has no number to ask for
        return {"asset_label": d["asset_label"], "identifier": None, **example}
    kind = _booking_id_kind(org)
    label, hint = _BOOKING_ID[kind]
    return {"asset_label": d.get("asset_label") or "Item", "identifier": {"kind": kind, "label": label, "hint": hint}, **example}


def _booking_id_note(org, raw: Optional[str]) -> Optional[str]:
    """'VIN: 1HGCM82633A004352' for the appointment note, tidied the same way assets are."""
    from backend.services import asset_tracking
    from backend.services.identifiers import normalize
    from backend.services.industry import own_numbers
    if not asset_tracking.on(org) or own_numbers(getattr(org, "industry_template", None)):
        return None
    kind = _booking_id_kind(org)
    v = normalize(kind, (raw or "")[:40])
    return f"{_BOOKING_ID[kind][0].split(' (')[0]}: {v}" if v else None


async def _require_bookable_person(db, org, employee_id: Optional[str]) -> None:
    """A chosen person must be one of this shop's active staff (the ones the booking page lists)."""
    if employee_id and employee_id not in await _bs.bookable_staff(db, org):
        raise HTTPException(422, "That staff member can't take bookings here. Please pick another")


@router.get("/appointment/{slug}/slots")
async def appointment_slots(slug: str, date: str, response: Response, employee_id: Optional[str] = None,
                        location_id: Optional[str] = None, service_id: Optional[str] = None,
                        db: AsyncSession = Depends(get_db)):
    """Open start times for a day, computed by the availability engine:
    the location's working hours for that weekday, stepped by the org slot size,
    minus taken windows (appointments + optionally scheduled orders), honouring the
    appointment lead time and capacity (single vs. double-appointment)."""
    org = await _org_by_slug(db, slug)
    if not org.appointment_enabled:
        raise HTTPException(404, "Online appointment is disabled")
    # Availability reflects the WHOLE shop's appointments — any appointment anywhere
    # mutates it — so it must always be live, never served stale to other
    # visitors. Cheap indexed read after the 144dh indexes. No shared cache.
    response.headers["Cache-Control"] = "no-store"
    try:
        day = datetime.fromisoformat(date).date()
    except ValueError:
        raise HTTPException(400, "Bad date")
    await _require_bookable_person(db, org, employee_id)

    ans = await _slots_for_day(db, org, day, location_id=location_id, employee_id=employee_id,
                               service_id=service_id, pick_staff=True)
    if ans["reason"]:
        return {"date": date, "step": ans["step"], "slots": [], "reason": ans["reason"]}
    location = ans["location"]
    return {"date": date, "step": ans["step"], "slots": ans["slots"],
            "location_id": location.id if location else None}


@router.get("/appointment/{slug}/days")
async def appointment_days(slug: str, response: Response, start: Optional[str] = None, days: int = 14,
                       location_id: Optional[str] = None, service_id: Optional[str] = None,
                       employee_id: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """Which dates in a range are bookable — powers the client's calendar so
    they can jump to tomorrow, next week or next month without doomscrolling.
    Returns one entry per day with open=true/false and the free-slot count."""
    org = await _org_by_slug(db, slug)
    if not org.appointment_enabled:
        raise HTTPException(404, "Online appointment is disabled")
    # Same rationale as /slots: the calendar reflects the whole shop's live
    # appointments, so it is never cached/shared. Indexed reads keep it cheap.
    response.headers["Cache-Control"] = "no-store"
    await _require_bookable_person(db, org, employee_id)
    location = await _resolve_location(db, org, location_id)
    now = _local_now(_location_tz(location, org))
    try:
        first = datetime.fromisoformat(start).date() if start else now.date()
    except ValueError:
        raise HTTPException(400, "Bad start date")
    window_days = org.appointment_window_days or 30
    horizon = now.date() + timedelta(days=window_days)
    days = max(1, min(days, 62))
    dur = await _service_duration(db, org, service_id)

    pool = await _bs.bookable_staff(db, org, service_id)   # once, not per day
    out = []
    for i in range(days):
        d = first + timedelta(days=i)
        if d < now.date() or d > horizon:
            out.append({"date": d.isoformat(), "open": False, "free": 0})
            continue
        busy = await _busy_windows(db, org, location, d, None)
        staff_busy = await _bs.auto_pick_busy(db, org, d, employee_id, service_id, pool)
        s = _day_slots(org, location, d, busy, dur, now, staff_busy)
        out.append({"date": d.isoformat(), "open": bool(s), "free": len(s or [])})
    return {"days": out, "window_days": window_days,
            "location_id": location.id if location else None}


class PublicAppointmentIn(BaseModel):
    name: str = Field(max_length=200)
    phone: Optional[str] = Field(None, max_length=40)
    email: Optional[str] = Field(None, max_length=200)
    service_id: Optional[str] = Field(None, max_length=64)
    employee_id: Optional[str] = Field(None, max_length=64)
    location_id: Optional[str] = Field(None, max_length=64)
    date: str = Field(max_length=32)          # YYYY-MM-DD
    time: str = Field(max_length=16)          # HH:MM
    note: Optional[str] = Field(None, max_length=2000)
    identifier: Optional[str] = Field(None, max_length=100)   # VIN / HIN / serial, per the shop's industry
    # P3-07: campaign tags on the booking link (?utm_source=google&utm_campaign=...), captured so
    # nobody has to type where the customer came from
    utm_source: Optional[str] = Field(None, max_length=100)
    utm_medium: Optional[str] = Field(None, max_length=60)
    utm_campaign: Optional[str] = Field(None, max_length=120)


@router.post("/appointment/{slug}", status_code=201)
async def create_public_appointment(slug: str, data: PublicAppointmentIn, request: Request,
                                db: AsyncSession = Depends(get_db)):
    from backend.services.ratelimit import aenforce as _rate, client_ip as _ip
    await _rate("book", f"{_ip(request)}:{slug}", limit=8, window_sec=300)   # Build 144bz: anti-spam
    org = await _org_by_slug(db, slug)
    if not org.appointment_enabled:
        raise HTTPException(404, "Online appointment is disabled")
    if not data.name.strip():
        raise HTTPException(400, "Name is required")
    await _require_bookable_person(db, org, data.employee_id)
    try:
        start = datetime.fromisoformat(f"{data.date}T{data.time}")
    except ValueError:
        raise HTTPException(400, "Bad date/time")

    # the location taking the appointment + its working hours for that weekday
    loc = await _resolve_location(db, org, data.location_id)
    now = _local_now(_location_tz(loc, org))
    # lead time + appointment window (server re-validates; never trust the client)
    if start < now + timedelta(minutes=org.appointment_lead_min or 0):
        raise HTTPException(409, "That time is too soon to book — please pick a later slot")
    if start.date() > now.date() + timedelta(days=org.appointment_window_days or 30):
        raise HTTPException(409, "That date is beyond the appointment window")

    # resolve duration from the chosen service, else the org slot size
    dur = await _service_duration(db, org, data.service_id)
    end = start + timedelta(minutes=dur)

    win = _day_window(loc, start.date())
    if win is None:
        raise HTTPException(409, "The shop is closed that day — please pick another")
    open_min, close_min = win
    start_min = start.hour * 60 + start.minute
    if start_min < open_min or (start_min + dur) > close_min:
        raise HTTPException(409, "That time is outside opening hours — please pick another")

    # One online booking per shop at a time from here to the commit, so two visitors booking the same
    # time at once can't both pass the free-staff and double-book checks for the same person.
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy import text as _text
        await db.execute(_text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"public-booking:{org.id}"})

    # pick an employee: the requested one, else the first active staff.
    # 144dr — when the org hides the employee step, leave the appointment UNASSIGNED
    # (a request to distribute later) instead of forcing a default assignee.
    # Tester bug 10: the first staff member who is free for the whole time, not simply the first
    # one (who may already hold it while a colleague is free).
    emp_id = data.employee_id
    if not emp_id and getattr(org, "book_show_employee_step", True):
        pool = await _bs.bookable_staff(db, org, data.service_id)
        if not pool:
            raise HTTPException(409, "No staff available to take the appointment")
        for cand in pool:
            if not await _bs.employee_clash(db, org.id, cand, start, end):
                emp_id = cand
                break
        if not emp_id:
            raise HTTPException(409, "That time slot was just taken — please pick another")

    # 144ek — only staff allowed to perform this service may take its appointment.
    if emp_id and data.service_id:
        svc = (await db.execute(select(Service).where(Service.id == data.service_id))).scalar_one_or_none()
        allowed = (getattr(svc, "allowed_employee_ids", None) or []) if svc else []
        if allowed and emp_id not in allowed:
            raise HTTPException(409, "That employee can't perform this service — please pick another")

    # an employee is never double-booked, even when the org allows multiple
    # concurrent appointments across different staff/resources. (Unassigned
    # appointments are only bounded by location capacity, checked below.)
    # Same rule as the slot list (booking_slots.employee_busy): any location, booked or confirmed.
    if emp_id and await _bs.employee_clash(db, org.id, emp_id, start, end):
        raise HTTPException(409, "That time slot was just taken — please pick another")

    # location-level capacity: when double-appointment is off, the location itself
    # can only hold one appointment per overlapping window
    if not org.appointment_allow_multiple:
        loc_busy = await _busy_windows(db, org, loc, start.date(), None)
        for bs, be in loc_busy:
            if start < be and bs < end:
                raise HTTPException(409, "That time slot was just taken — please pick another")

    # link to an existing client by phone, else record the name on the appointment
    client_id = None
    if data.phone:
        existing = (await db.execute(select(Client).where(
            Client.org_id == org.id, Client.phone == data.phone))).scalars().first()
        if existing:
            client_id = existing.id

    from backend.services import marketing_source as mk
    # Kept on the booking only: a public form never writes to a client matched by phone. Staff
    # converting the booking to a job carry it to the client (appointments._appointment_to_order).
    tags = await mk.from_utm(db, org.id, data.utm_source, data.utm_campaign, data.utm_medium)
    b = Appointment(org_id=org.id, location_id=loc.id if loc else None,
                source=tags["source"], campaign=tags["campaign"], medium=tags["medium"],
                client_id=client_id, client_name=data.name.strip(),
                # H-50: keep the typed phone + email structured so the job made from this booking
                # can create/link a client with both (not lose them inside `note`).
                client_phone=(data.phone or "").strip()[:40] or None,
                client_email=(data.email or "").strip()[:200] or None,
                service_id=data.service_id, employee_id=emp_id,
                scheduled_for=start, duration_min=dur,
                note=" | ".join(p for p in [data.note or None, _booking_id_note(org, data.identifier),
                                            f"contact: {data.phone or data.email or ''}".rstrip()] if p))
    db.add(b)
    from backend.routers.feed import log_system_event
    from sqlalchemy.exc import IntegrityError
    try:
        await db.flush()
        await log_system_event(db, org.id, "appointment", b.id,
                               f"Online appointment from {data.name} at {start.strftime('%d %b %H:%M')}")
        await db.commit()
    except IntegrityError:   # Build 144bz: lost the race for this exact slot
        await db.rollback()
        raise HTTPException(409, "That time slot was just taken — please pick another")
    # Build 144bs: fire appointment confirmation rules (module="appointment", event="created")
    try:
        from backend.services import notification_rules as _nr
        await _nr.evaluate_appointment(db, org_id=org.id, appointment_id=b.id, event="created")
    except Exception:
        pass
    return {"ok": True, "appointment_id": b.id, "when": start.strftime("%d %b %Y, %H:%M"),
            "shop_name": org.name}


# ── 144iy — Appointment 2.0 helpers ─────────────────────────────────────────────
class AppointmentRequestIn(BaseModel):
    """No-dead-end fallback: when nothing fits (no slots, no matching service),
    the visitor leaves a request instead of bouncing. Lands as a web Lead in the
    Inquiries board with the shop's SLA clock running."""
    name: str = Field(max_length=200)
    phone: Optional[str] = Field(None, max_length=40)
    email: Optional[str] = Field(None, max_length=200)
    issue: Optional[str] = Field(None, max_length=2000)
    service_name: Optional[str] = Field(None, max_length=200)
    identifier: Optional[str] = Field(None, max_length=100)
    # P3-07: campaign tags on the booking link (?utm_source=google&utm_campaign=...), captured so
    # nobody has to type where the customer came from
    utm_source: Optional[str] = Field(None, max_length=100)
    utm_medium: Optional[str] = Field(None, max_length=60)
    utm_campaign: Optional[str] = Field(None, max_length=120)


@router.post("/appointment/{slug}/request", status_code=201)
async def appointment_request(slug: str, data: AppointmentRequestIn, request: Request,
                          db: AsyncSession = Depends(get_db)):
    from backend.services.ratelimit import aenforce as _rate, client_ip as _ip
    await _rate("book_req", f"{_ip(request)}:{slug}", limit=6, window_sec=300)
    org = await _org_by_slug(db, slug)
    if not org.appointment_enabled:
        raise HTTPException(404, "Online appointment is disabled")
    if not data.name.strip():
        raise HTTPException(400, "Name is required")
    if not (data.phone or data.email):
        raise HTTPException(400, "A phone or email is required so the shop can reach you")
    from backend.models import Lead
    from datetime import timedelta as _td
    inquiry = " · ".join(p for p in [
        (f"Service: {data.service_name.strip()}" if data.service_name else None),
        (data.issue or "").strip() or None, _booking_id_note(org, data.identifier)] if p) or "Online appointment request"
    from backend.services import marketing_source as mk
    tags = await mk.from_utm(db, org.id, data.utm_source, data.utm_campaign, data.utm_medium)
    if not tags["source"]:
        tags = mk.clean({"source": mk.for_channel("web")})
    lead = Lead(org_id=org.id, name=data.name.strip()[:200],
                phone=(data.phone or "")[:40] or None, email=(data.email or "")[:200] or None,
                source="web", inquiry=inquiry[:2000], marketing_source=tags["source"],
                campaign=tags["campaign"], medium=tags["medium"],
                sla_due_at=now_utc() + _td(minutes=60))
    db.add(lead)
    await db.flush()
    from backend.routers.feed import log_system_event
    await log_system_event(db, org.id, "lead", lead.id,
                           f"Web appointment request from {lead.name}")
    await db.commit()
    return {"ok": True, "lead_id": lead.id}


class HelloIn(BaseModel):
    phone: str = Field(max_length=32)


@router.post("/appointment/{slug}/hello")
async def appointment_hello(slug: str, data: HelloIn, request: Request,
                        db: AsyncSession = Depends(get_db)):
    """Returning-customer recognition: last-10-digit phone match within this org.
    Returns only whether the number is known (never a name or contact data) and is rate-limited to
    keep it from being an enumeration oracle."""
    from backend.core.webhook_security import client_ip
    from backend.services.ratelimit import aenforce
    org = await _org_by_slug(db, slug)
    await aenforce("appt_hello", f"{org.id}:{client_ip(request)}", 10, 60)
    from backend.services.call_contacts import digits, find_client   # same rule as calls/chats
    if len(digits(data.phone)) < 7:
        return {"known": False}
    c = await find_client(db, org.id, data.phone)
    if c:
        # Known, but no name: a phone number must not reveal who it belongs to.
        return {"known": True}
    return {"known": False}


# ── Public payment page support (no auth; the link itself is the credential) ──
@router.get("/pay/{intent_id}")
async def public_pay_info(intent_id: str, db: AsyncSession = Depends(get_db)):
    """Minimal info for the hosted pay page. The link holder can see the amount
    and pay; they cannot enumerate other orders."""
    from backend.models import Invoice, Order, PaymentIntent
    i = (await db.execute(select(PaymentIntent).where(PaymentIntent.id == intent_id))).scalar_one_or_none()
    if not i:
        raise HTTPException(404, "Payment not found")
    set_tenant(db, i.org_id)   # the rest of this request only sees this payment's shop
    order_no, o = None, None
    if i.order_id:
        o = (await db.execute(select(Order).where(Order.id == i.order_id))).scalar_one_or_none()
        order_no = o.order_number if o else None
    # The customer must see who is asking for money: the shop's own name, logo and address,
    # never ours. A pay page branded "Tekly" reads as phishing to someone who's never heard of us.
    org = (await db.execute(select(Organisation).where(Organisation.id == i.org_id))).scalar_one_or_none()
    loc = None
    if o is not None and o.location_id:
        loc = (await db.execute(select(Location).where(Location.id == o.location_id))).scalar_one_or_none()
    _show_logo = getattr(org, "page_show_logo", True) or getattr(org, "oe_show_logo", True)
    shop = {
        "shop_name": org.name if org else "Repair shop",
        "logo_data": (org.logo_data if (org and _show_logo) else None),
        "shop_address": (loc.address if (loc and loc.address) else getattr(org, "company_address", None)),
        "shop_phone": (loc.phone if (loc and loc.phone) else getattr(org, "company_phone", None)),
    }
    from backend.services.order_money import PAYABLE_LINK
    # A cancelled request, or one for nothing, must never show a live Pay button.
    payable = i.status in PAYABLE_LINK and (i.amount or 0) > 0
    # A link sent before the shop was suspended takes no money while it is (services/org_live):
    # no Pay button and no provider checkout link, only a neutral line on whom to contact.
    # Resuming the shop makes the same link payable again. A paid link still reads as paid.
    from backend.services.org_live import PAY_OFF_MESSAGE, org_is_live
    message, checkout_url = None, i.checkout_url
    if not org_is_live(org) and i.status != "succeeded":
        payable, checkout_url, message = False, None, PAY_OFF_MESSAGE
    # Build 144dv — when the intent bills an invoice, show its line items exactly as
    # the invoice's Order-display mode resolves them, so the client sees the same
    # breakdown (per-line, per-ticket, or a single line) as the printed document.
    lines, display_mode, invoice_number = None, None, None
    if getattr(i, "invoice_id", None):
        inv = (await db.execute(select(Invoice).where(Invoice.id == i.invoice_id))).scalar_one_or_none()
        if inv:
            from backend.services.invoicing import display_lines
            lines = [{k: v for k, v in ln.items() if k != "order_id"} for ln in await display_lines(db, inv)]
            display_mode = inv.display_mode
            invoice_number = inv.invoice_number
    return {"intent_id": i.id, "amount": i.amount, "currency": i.currency,
            "status": i.status, "order_number": order_no,
            "invoice_number": invoice_number, "display_mode": display_mode, "lines": lines,
            "provider": i.provider, "checkout_url": checkout_url,
            "payable": payable, "message": message, **shop}


# ══ Build 109: public status lookup + embeddable widget ══════════════════════
# Audit SEC-10: lookups per customer phone per hour, whoever asks (on top of the per-caller limits).
# Someone who knows a customer's phone could otherwise walk order numbers across every shop from
# many addresses. A real customer types their number a few times at most.
LOOKUP_PER_PHONE = 10


class LookupIn(BaseModel):
    order_number: str = Field(max_length=40)
    phone: str = Field(max_length=32)
    shop: Optional[str] = Field(None, max_length=64)   # org subdomain/slug (or id) — scopes the lookup to one tenant


@router.post("/lookup")
async def lookup_order(data: LookupIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Find an order from its number plus the customer's phone — the two things a
    customer actually has to hand. Both must match: the order number alone is guessable,
    so pairing it with the phone on file is what keeps this from leaking one customer's
    repair to another. Returns the public token, which the widget then renders through
    the existing /track view — no new rendering path, no new way to get status wrong.
    """
    from backend.core.webhook_security import client_ip
    from backend.services.ratelimit import aenforce
    # Throttle per caller, and per caller per order number, shared across workers (Redis when
    # configured). Guessing the phone that pairs with an order is a 10-digit search, so the
    # per-caller bucket is what matters; there is deliberately no bucket shared by everyone,
    # because order numbers repeat between shops and a shared one let anyone lock every
    # shop's "#1001" customers out with a handful of requests.
    ip = client_ip(request)
    await aenforce("lookup_ip", ip, 20, 60)
    num = data.order_number.strip().lstrip("#")
    phone = "".join(ch for ch in data.phone if ch.isdigit())[-10:]  # last 10 digits, format-agnostic
    if not num or not phone:
        raise HTTPException(422, "Order number and phone are both required")
    # SEC-10: per phone, across every caller (the per-IP buckets don't stop a spread-out walk).
    await aenforce("lookup_phone", phone, LOOKUP_PER_PHONE, 3600)

    # Security: order numbers are unique only WITHIN an org, so a bare
    # ``order_number == num`` with .first() resolves an *arbitrary* tenant's order and
    # can hand back its public_token. We must scope to one org. Prefer explicit
    # resolution via the shop slug (exactly like the /appointment/{slug} routes); when no
    # shop is supplied we fall back to scoping by the client whose phone actually
    # matches, so we still never return an order the caller can't prove is theirs.
    # Until the phone pins one shop this may span shops, so it reads columns only (ids, shop ids,
    # phone digits): no other shop's order or client is loaded into the session (tenancy rule).
    # QA-7: a deleted (archived) job isn't the customer's to look up any more.
    q = select(Order.id, Order.org_id, Order.client_id).where(
        Order.order_number == num, Order.archived == False)  # noqa: E712
    if data.shop:
        org = await _org_for_slug(db, data.shop)   # SEC-01: id first, then subdomain
        if not org:
            # same opaque 404 — don't confirm whether the shop/number/phone exists
            raise HTTPException(404, "No matching order — check the number and phone")
        q = q.where(Order.org_id == org.id)
        set_tenant(db, org.id)   # shop named: only its orders and clients are read from here on
    await aenforce("lookup_num", f"{org.id if data.shop else '*'}:{ip}:{num}", 5, 3600)

    candidates = (await db.execute(q)).all()
    # SEC-10: one read for every candidate's phone, so the time taken doesn't depend on how far
    # down the list the match is (or how many shops share the number).
    cids = {c for _i, _o, c in candidates if c}
    phones = {(cid, org): p for cid, org, p in (await db.execute(select(Client.id, Client.org_id, Client.phone).where(
        Client.id.in_(cids or [""])))).all()} if cids else {}
    match = None
    for cand_id, cand_org, cand_client in candidates:
        if not cand_client:
            continue
        on_file = "".join(ch for ch in (phones.get((cand_client, cand_org)) or "") if ch.isdigit())[-10:]
        if on_file and match is None and hmac.compare_digest(on_file, phone):
            match = (cand_id, cand_org)   # the phone match pins the tenant when no slug was given
    if not match:
        # same 404 whether the shop, number or phone is wrong — don't confirm a number exists
        raise HTTPException(404, "No matching order — check the number and phone")
    set_tenant(db, match[1])
    order = (await db.execute(select(Order).where(Order.id == match[0]))).scalar_one()

    # PR F (audit public.md F4, owner call F4): a link staff turned off stays off. The answer comes
    # only after the number and phone matched, so it tells the caller nothing new.
    from backend.services import track_links
    if track_links.is_revoked(order):
        await _lookup_note(db, order, "revoked")
        await db.commit()
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=410, content={"detail": track_links.REVOKED_MESSAGE, "revoked": True},
                            headers={"Cache-Control": "no-store"})
    result = "existing"
    if not order.public_token:          # a job that never had a link (legacy rows): mint one
        await track_links.ensure_link(db, order)
        result = "issued"
    await _lookup_note(db, order, result)
    await db.commit()
    return {"token": order.public_token, "track_path": f"/track/{order.public_token}"}


async def _lookup_note(db: AsyncSession, order: Order, result: str) -> None:
    """Activity log: a customer looked the job up (no contact details)."""
    from backend.services.audit import record
    await record(db, org_id=order.org_id, actor_id=None, action="order.track_link_lookup",
                 entity_type="order", entity_id=order.id, diff={"result": result})


@router.get("/widget.js")
async def status_widget_js():
    """A self-contained embeddable status checker. A shop drops one <script> tag on their
    site and gets a "check your repair status" box that talks to /lookup then /track —
    no iframe, no build step, no dependency. Served as JS so it can be cached at the edge.
    """
    from fastapi.responses import Response

    js = r"""(function(){
  var API = (document.currentScript && document.currentScript.dataset.api) || '';
  var SHOP = (document.currentScript && document.currentScript.dataset.shop) || '';
  var mount = document.getElementById('tekly-status') || document.getElementById('repairos-status') ||
    (function(){var d=document.createElement('div');
      (document.currentScript||document.body).parentNode.insertBefore(d,document.currentScript);return d;})();
  mount.innerHTML =
    '<div style="font-family:system-ui,sans-serif;max-width:420px;border:1px solid #dce0e8;'
    + 'border-radius:12px;padding:18px;box-shadow:0 1px 4px rgba(0,0,0,.06)">'
    + '<div style="font-weight:700;font-size:16px;margin-bottom:10px">Check your repair status</div>'
    + '<input id="ros-num" placeholder="Order number" style="width:100%;box-sizing:border-box;'
    + 'padding:9px;margin-bottom:8px;border:1px solid #cfd4dd;border-radius:8px">'
    + '<input id="ros-phone" placeholder="Phone number" style="width:100%;box-sizing:border-box;'
    + 'padding:9px;margin-bottom:10px;border:1px solid #cfd4dd;border-radius:8px">'
    + '<button id="ros-go" style="width:100%;padding:10px;border:0;border-radius:8px;'
    + 'background:#2f6bff;color:#fff;font-weight:600;cursor:pointer">Check status</button>'
    + '<div id="ros-out" style="margin-top:12px;font-size:14px"></div></div>';
  function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  mount.querySelector('#ros-go').onclick = function(){
    var num=mount.querySelector('#ros-num').value, ph=mount.querySelector('#ros-phone').value;
    var out=mount.querySelector('#ros-out'); out.textContent='Checking…';
    fetch(API+'/api/public/lookup',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({order_number:num,phone:ph,shop:SHOP||undefined})})
      .then(function(r){if(r.status===410)return r.json().then(function(j){throw new Error(j.detail||'off');});
        if(!r.ok)throw new Error('not found');return r.json();})
      .then(function(d){return fetch(API+'/api/public/track/'+d.token);})
      .then(function(r){return r.json();})
      .then(function(s){
        var pct=Math.round(((s.stage_index+1)/s.stages.length)*100);
        out.innerHTML='<div style="font-weight:600;margin-bottom:6px">'+esc(s.stage_label)+'</div>'
          +'<div style="height:8px;background:#eef1f6;border-radius:99px;overflow:hidden">'
          +'<div style="height:100%;width:'+pct+'%;background:#2f6bff"></div></div>'
          +'<div style="color:#667085;margin-top:8px">'+esc(s.device||'')
          +(s.scheduled_for?(' · ready '+new Date(s.scheduled_for).toLocaleDateString()):'')+'</div>';
      })
      .catch(function(e){var off=e&&e.message&&e.message!=='not found'&&e.message.indexOf('turned off')>=0;
        out.innerHTML='<span style="color:#c0392b">'+(off?esc(e.message):'No matching order — check the number and phone.')+'</span>';});
  };
})();"""
    return Response(content=js, media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=3600"})


# ── Tekly Sense: one-click unsubscribe from a shop's automatic emails ─────────────
_UNSUB_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Unsubscribe</title><style>body{{font-family:-apple-system,system-ui,sans-serif;max-width:420px;margin:12vh auto;padding:0 20px;color:#14213f}}
button{{background:#1e40af;color:#fff;border:0;border-radius:10px;padding:12px 18px;font-size:15px;cursor:pointer}}</style></head>
<body>{body}</body></html>"""


@router.get("/unsubscribe/{token}")
async def unsubscribe_page(token: str, request: Request):
    """Shows a confirm button. Opening the link changes nothing (mail scanners open links)."""
    from backend.core.webhook_security import client_ip
    from backend.services.ratelimit import aenforce
    from backend.services.sense_agents import read_unsubscribe_token
    await aenforce("unsub_ip", client_ip(request), 30, 600)
    if not read_unsubscribe_token(token[:300]):
        raise HTTPException(404, "This link isn't valid")
    return _unsub_html(
        "<h2>Stop emails from this shop?</h2><p>You won't get emails from this shop any more, "
        "including reminders, offers and job updates.</p>"
        '<form method="post"><button type="submit">Unsubscribe</button></form>')


@router.post("/unsubscribe/{token}")
async def unsubscribe_confirm(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    from backend.core.webhook_security import client_ip
    from backend.services.ratelimit import aenforce
    from backend.services.sense_agents import read_unsubscribe_token, unsubscribe
    await aenforce("unsub_ip", client_ip(request), 30, 600)
    ids = read_unsubscribe_token(token[:300])
    if not ids or not await unsubscribe(db, *ids):
        raise HTTPException(404, "This link isn't valid")
    await db.commit()
    return _unsub_html("<h2>You're unsubscribed.</h2><p>You won't get emails from this shop any more.</p>")


def _unsub_html(body: str):
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_UNSUB_PAGE.format(body=body), headers={
        "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
