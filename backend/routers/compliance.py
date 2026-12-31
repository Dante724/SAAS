"""B2 — audit trail read API + GDPR data export & erasure."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import (
    Client,
    ConsentLog,
    Device,
    Employee,
    Order,
    Organisation,
)
from backend.services.audit import record as audit_record
from backend.services import whole_export
from backend.services.auth import get_current_employee, require_perm, record_scope
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/compliance", tags=["compliance"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}


# ── Audit log ────────────────────────────────────────────────────────────────
@router.get("/audit")
async def list_audit(
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    action: Optional[str] = None,
    actor_id: Optional[str] = None,
    source: Optional[str] = None,
    location_id: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    q: Optional[str] = Query(None, max_length=60),
    cursor: Optional[str] = Query(None, max_length=200),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """The activity log, newest first (services/activity_view): rows of the viewer's locations
    only, pay values hidden without can_view_pay_in_activity_log, each with a plain sentence."""
    from backend.services.activity_view import list_activity
    return await list_activity(db, current, entity_type=entity_type, entity_id=entity_id, action=action,
                               actor_id=actor_id, source=source, location_id=location_id, since=since,
                               until=until, q=q, cursor=cursor, limit=limit)


# ── GDPR: subject data export ────────────────────────────────────────────────
@router.get("/gdpr/client/{client_id}/export")
async def gdpr_export(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Portable copy of everything held about a data subject (the client): their
    profile, assets, and order history — GDPR Art. 15/20."""
    cl = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not cl:
        raise HTTPException(404, "Contact not found")
    from backend.models import (Appointment, Call, ChatMessage, ChatThread, Feedback, InboxMessage,
                                InboxThread, Invoice, Lead, LoyaltyLedger, NotificationLog, Payment)
    devices = (await db.execute(select(Device).where(Device.client_id == client_id))).scalars().all()
    orders = (await db.execute(select(Order).where(
        Order.org_id == current.org_id, Order.client_id == client_id))).scalars().all()

    async def rows(model, *conds, order=None):
        # an export is every row held about them: voided payments included (DB-11, flagged below)
        q = select(model).where(*conds).execution_options(include_voided=True)
        return (await db.execute(q.order_by(order) if order is not None else q)).scalars().all()

    def iso(v):
        return v.isoformat() if v else None

    invoices = await rows(Invoice, Invoice.org_id == current.org_id, Invoice.client_id == client_id)
    payments = await rows(Payment, Payment.client_id == client_id,
                          Payment.invoice_id.in_([i.id for i in invoices] or ["_"]) |
                          Payment.order_id.in_([o.id for o in orders] or ["_"]))
    messages = await rows(NotificationLog, NotificationLog.org_id == current.org_id,
                          NotificationLog.client_id == client_id, order=NotificationLog.created_at)
    consents = await rows(ConsentLog, ConsentLog.org_id == current.org_id,
                          ConsentLog.client_id == client_id, order=ConsentLog.created_at)
    appts = await rows(Appointment, Appointment.org_id == current.org_id, Appointment.client_id == client_id)
    feedback = await rows(Feedback, Feedback.org_id == current.org_id, Feedback.client_id == client_id)
    loyalty = await rows(LoyaltyLedger, LoyaltyLedger.org_id == current.org_id, LoyaltyLedger.client_id == client_id)
    chat_ids = [t.id for t in await rows(ChatThread, ChatThread.org_id == current.org_id,
                                          ChatThread.client_id == client_id)]
    inbox_ids = [t.id for t in await rows(InboxThread, InboxThread.org_id == current.org_id,
                                           InboxThread.client_id == client_id)]
    calls = await rows(Call, Call.org_id == current.org_id, Call.client_id == client_id)
    leads = await rows(Lead, Lead.org_id == current.org_id, Lead.client_id == client_id)
    chats = await rows(ChatMessage, ChatMessage.thread_id.in_(chat_ids or ["_"]), ChatMessage.kind == "message",
                       order=ChatMessage.created_at)
    # P2-11 (D12): team notes are data held about the customer, so they are in the export, marked
    # internal: on the customer, or on one of their jobs.
    notes = await rows(ChatMessage, ChatMessage.org_id == current.org_id, ChatMessage.kind == "note",
                       or_(ChatMessage.client_id == client_id,
                           ChatMessage.order_id.in_([o.id for o in orders] or ["_"])),
                       order=ChatMessage.created_at)
    from backend.services.batching import names_by_id
    authors = await names_by_id(db, Employee.id, Employee.name, [n.author_id for n in notes],
                                org_col=Employee.org_id, org_id=current.org_id)
    job_numbers = {o.id: o.order_number for o in orders}
    inbox = await rows(InboxMessage, InboxMessage.thread_id.in_(inbox_ids or ["_"]), order=InboxMessage.created_at)

    await audit_record(db, org_id=current.org_id, actor_id=current.id,
                       action="gdpr.export", entity_type="client", entity_id=client_id)
    await db.commit()
    from backend.services import locked_codes
    code_keys = await locked_codes.code_keys(db, current.org_id, "client")
    from backend.models import DeliveryAddress
    addresses = await rows(DeliveryAddress, DeliveryAddress.org_id == current.org_id,
                           DeliveryAddress.client_id == client_id, order=DeliveryAddress.created_at)
    return {
        "exported_at": now_utc().isoformat(),
        "delivery_addresses": [{"label": a.label, "street": a.street, "city": a.city, "region": a.region,
                                "postcode": a.postcode, "country": a.country} for a in addresses],
        "client": {"id": cl.id, "name": cl.name,
                   "phone": getattr(cl, "phone", None), "email": getattr(cl, "email", None),
                   "address": getattr(cl, "address", None), "client_type": cl.client_type},
        "assets": [{"id": d.id, "type": d.asset_type, "brand": d.brand, "model": d.model,
                    "serial": d.serial, "vin": d.vin, "hin": d.hin, "imei": d.imei} for d in devices],
        "orders": [{"id": o.id, "order_number": o.order_number, "status": o.status,
                    "total": o.total, "created_at": o.created_at.isoformat() if o.created_at else None}
                   for o in orders],
        # Art. 15 covers everything held about the subject, not just the profile.
        "profile_extra": {"billing_address": cl.billing_address, "birthday": iso(cl.birthday),
                          "tax_id": cl.tax_id, "discount_card": cl.discount_card,
                          "custom_data": locked_codes.without_codes(cl.custom_data, code_keys), "consent_email": cl.consent_email,
                          "consent_phone": cl.consent_phone},
        "invoices": [{"number": i.invoice_number, "status": i.status, "total": i.total,
                      "amount_paid": i.amount_paid, "issued_at": iso(i.issued_at)} for i in invoices],
        "payments": [{"amount": p.amount, "method": p.method, "kind": p.kind, "paid_at": iso(p.paid_at),
                      "voided_at": iso(p.voided_at)}
                     for p in payments],
        "messages_sent": [{"channel": m.channel, "recipient": m.recipient, "subject": m.subject,
                           "body": m.body, "status": m.status, "created_at": iso(m.created_at)} for m in messages],
        "conversations": [{"direction": m.direction, "body": m.body, "created_at": iso(m.created_at)}
                          for m in [*chats, *inbox]],
        "team_notes": [{"internal": True, "body": n.body, "author": authors.get(n.author_id),
                        "job": job_numbers.get(n.order_id), "created_at": iso(n.created_at)} for n in notes],
        "consent_history": [{"channel": c.channel, "granted": c.granted, "source": c.source,
                             "created_at": iso(c.created_at)} for c in consents],
        "appointments": [{"scheduled_for": iso(a.scheduled_for), "status": a.status, "note": a.note}
                         for a in appts],
        "feedback": [{"rating": f.rating, "comment": f.comment, "submitted_at": iso(f.submitted_at)}
                     for f in feedback],
        "loyalty": [{"points": x.points, "note": x.note, "created_at": iso(x.created_at)} for x in loyalty],
        "calls": [{"direction": c.direction, "from": c.from_number, "to": c.to_number, "status": c.status,
                   "duration_s": c.duration_s, "transcript": c.transcript, "summary": c.summary,
                   "recording_url": c.recording_url, "created_at": iso(getattr(c, "created_at", None))}
                  for c in calls],
        "inquiries": [{"name": x.name, "phone": x.phone, "email": x.email, "source": x.source,
                       "inquiry": x.inquiry, "status": x.status, "created_at": iso(x.created_at)} for x in leads],
    }


# ── GDPR: right to erasure (anonymize, preserve financial integrity) ─────────
@router.post("/gdpr/client/{client_id}/erase")
async def gdpr_erase(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """GDPR Art. 17 erasure. Financial/audit records must be retained, so we
    *anonymize* the subject's PII rather than hard-deleting rows: name becomes a
    tombstone, contact fields cleared, asset identifiers scrubbed. Orders keep
    their totals for accounting."""
    from backend.services import recently_deleted
    cl = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not cl:
        # P2-14: a deleted contact may still have a copy in "Recently deleted". Erasure purges it
        # (another shop's copy, like another shop's contact, is "not found").
        if not await recently_deleted.has_copy(db, current.org_id, client_id):
            raise HTTPException(404, "Contact not found")
        await recently_deleted.purge_for(db, current.org_id, client_id)
        # its tags still name the deleted contact: they go too (nothing else is left to erase)
        from sqlalchemy import delete as _delete

        from backend.models import Taggable
        await db.execute(_delete(Taggable).where(
            Taggable.org_id == current.org_id, Taggable.entity_type == "contact", Taggable.entity_id == client_id)
            .execution_options(synchronize_session=False))
        await audit_record(db, org_id=current.org_id, actor_id=current.id,
                           action="gdpr.erase", entity_type="client", entity_id=client_id,
                           diff={"recently_deleted_copy_purged": True})
        await db.commit()
        return {"ok": True, "client_id": client_id, "asset_fields_scrubbed": 0,
                "note": "The deleted contact's kept copy was purged."}
    # Erasure never keeps a copy, and purges any copy already kept.
    await recently_deleted.purge_for(db, current.org_id, client_id)

    cl.name = f"[erased {client_id[:8]}]"
    for f in ("phone", "email", "address", "notes", "billing_address", "birthday", "tax_id",
              "reg_no", "discount_card", "watch_out"):
        if hasattr(cl, f):
            setattr(cl, f, None)
    cl.custom_data = {}
    from backend.services import portal_links
    await portal_links.revoke_all(db, cl.id)   # old portal links must stop showing their history
    await _erase_related(db, current.org_id, client_id)
    from sqlalchemy import delete as _delete

    from backend.db import asset_numbers
    from backend.models import AssetMovement
    from backend.services import asset_merge
    scrubbed = 0
    items = (await db.execute(select(Device).where(
        Device.client_id == client_id, Device.org_id == current.org_id))).scalars().all()
    erased = [d.id for d in items]
    # The numbers go first: each item is then given a fresh one, which says nothing about the person.
    await asset_numbers.forget(db, items)
    for d in items:
        for f in ("serial", "vin", "hin", "imei", "passcode_enc", "passcode_earlier_enc", "color", "watch_out"):
            if getattr(d, f):
                setattr(d, f, None)
                scrubbed += 1
    await db.flush()
    if erased:
        await db.execute(_delete(AssetMovement).where(
            AssetMovement.asset_id.in_(erased), AssetMovement.event_type.in_(("number", "merge", "owner")))
            .execution_options(synchronize_session=False))
    await asset_merge.forget(db, current.org_id, client_id)
    # Build 144cs: an erasure implicitly withdraws all consent — log it.
    for ch in ("email", "phone", "marketing"):
        db.add(ConsentLog(org_id=current.org_id, client_id=client_id, channel=ch,
                          granted=False, source="erasure", actor_id=current.id))
    if hasattr(cl, "consent_email"):
        cl.consent_email = False
    if hasattr(cl, "consent_phone"):
        cl.consent_phone = False
    await audit_record(db, org_id=current.org_id, actor_id=current.id,
                       action="gdpr.erase", entity_type="client", entity_id=client_id,
                       diff={"pii_cleared": True, "asset_fields_scrubbed": scrubbed})
    await db.commit()
    return {"ok": True, "client_id": client_id, "asset_fields_scrubbed": scrubbed,
            "note": "PII anonymized; financial records retained for accounting."}


async def _erase_related(db, org_id: str, client_id: str) -> None:
    """Personal data about the subject outside the client row: message history, call
    recordings/transcripts, chat and inbox conversations, booking contact details, survey
    comments and the order signature image. Amounts, dates and statuses stay for accounting."""
    from backend.models import (Appointment, Call, ChatMessage, ChatThread, Feedback, InboxMessage,
                                InboxThread, Lead, NotificationLog)
    gone = "[erased]"
    await db.execute(update(NotificationLog).where(
        NotificationLog.org_id == org_id, NotificationLog.client_id == client_id)
        .values(recipient=None, subject=None, body=gone))
    # texts / WhatsApps staff sent from their own phones (Tekly Go)
    from backend.models import MessageHandoff
    await db.execute(update(MessageHandoff).where(
        MessageHandoff.org_id == org_id, MessageHandoff.client_id == client_id)
        .values(to_number=None, body=gone))
    await db.execute(update(Call).where(Call.org_id == org_id, Call.client_id == client_id)
                     .values(from_number=None, to_number=None, recording_url=None,
                             transcript=None, summary=None))
    chat_ids = select(ChatThread.id).where(ChatThread.org_id == org_id, ChatThread.client_id == client_id)
    await db.execute(update(ChatMessage).where(ChatMessage.thread_id.in_(chat_ids)).values(body=gone))
    # P2-11: team notes on the customer or on their jobs say things about them too
    await db.execute(update(ChatMessage).where(
        ChatMessage.org_id == org_id, ChatMessage.kind == "note",
        or_(ChatMessage.client_id == client_id, ChatMessage.order_id.in_(
            select(Order.id).where(Order.org_id == org_id, Order.client_id == client_id))))
        .values(body=gone))
    await db.execute(update(ChatThread).where(ChatThread.org_id == org_id, ChatThread.client_id == client_id)
                     .values(contact_phone=None, contact_name=None))
    inbox_ids = select(InboxThread.id).where(InboxThread.org_id == org_id, InboxThread.client_id == client_id)
    await db.execute(update(InboxMessage).where(InboxMessage.thread_id.in_(inbox_ids))
                     .values(body=gone, media_url=None))
    await db.execute(update(InboxThread).where(InboxThread.org_id == org_id, InboxThread.client_id == client_id)
                     .values(handle=None, subject=None))
    await db.execute(update(Appointment).where(Appointment.org_id == org_id, Appointment.client_id == client_id)
                     .values(client_name=None, client_phone=None, note=None))
    await db.execute(update(Lead).where(Lead.org_id == org_id, Lead.client_id == client_id)
                     .values(name=gone, phone=None, email=None, inquiry=None))
    await db.execute(update(Feedback).where(Feedback.org_id == org_id, Feedback.client_id == client_id)
                     .values(comment=None))
    await db.execute(update(Order).where(Order.org_id == org_id, Order.client_id == client_id)
                     .values(signature=None))
    from backend.models import DeliveryAddress
    await db.execute(delete(DeliveryAddress).where(
        DeliveryAddress.org_id == org_id, DeliveryAddress.client_id == client_id))
    await _erase_media(db, org_id, client_id)


async def _erase_media(db, org_id: str, client_id: str) -> None:
    """Photos, signatures and files about the subject (P9): intake photos and markups, the
    e-signature images and signer details, photos/files on their jobs' and their own feed,
    recommendation photos and asset pictures. The stored bytes are destroyed, not just
    unlinked. Signature hashes, totals and dates stay as the record that something was signed.
    Documents (PDFs) are generated on request and never stored, so there is nothing to erase."""
    from backend.models import DocumentSignature, EventFeedItem, MediaBlob, Recommendation
    from backend.services import media as media_svc
    orders = (await db.execute(select(Order).where(
        Order.org_id == org_id, Order.client_id == client_id))).scalars().all()
    order_ids = [o.id for o in orders]
    blob_ids: set[str] = set()
    for o in orders:
        blob_ids.update(i for i in (o.intake_photos or []) if i)
        blob_ids.update(v for v in (o.intake_markups or {}).values() if v)
        if o.signature_blob_id:
            blob_ids.add(o.signature_blob_id)
        o.intake_photos, o.intake_markups, o.signature_blob_id = [], {}, None
    feed = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.org_id == org_id,
        EventFeedItem.item_type.in_(("photo", "signature", "file")),
        ((EventFeedItem.entity_type == "order") & EventFeedItem.entity_id.in_(order_ids or ["_"]))
        | ((EventFeedItem.entity_type == "client") & (EventFeedItem.entity_id == client_id))))).scalars().all()
    for f in feed:
        if f.media_blob_id:
            blob_ids.add(f.media_blob_id)
        f.media_data, f.media_blob_id, f.media_name = None, None, None
        f.body = "[erased]"
    # A job that has since gone to another customer: only what dates from this person's time on it.
    from backend.services.job_customer import past_customer_periods
    for oid, since, until in await past_customer_periods(db, org_id, client_id):
        theirs = (await db.execute(select(EventFeedItem).where(
            EventFeedItem.org_id == org_id, EventFeedItem.entity_type == "order", EventFeedItem.entity_id == oid,
            EventFeedItem.item_type.in_(("photo", "signature", "file", "client_message")),
            EventFeedItem.created_at <= until, *([EventFeedItem.created_at > since] if since else [])))).scalars().all()
        for f in theirs:
            if f.media_blob_id:
                blob_ids.add(f.media_blob_id)
            f.media_data, f.media_blob_id, f.media_name, f.author_name = None, None, None, None
            f.body = "[erased]"
        await db.execute(update(DocumentSignature).where(
            DocumentSignature.org_id == org_id, DocumentSignature.order_id == oid,
            DocumentSignature.signed_at <= until, *([DocumentSignature.signed_at > since] if since else []))
            .values(signature_png=None, signer_name=None, signer_ip=None, user_agent=None))
    if order_ids:
        # An earlier customer's signed approval on the same job is theirs, not this person's.
        from backend.services.job_customer import FEED_ITEM
        changed = (select(func.max(EventFeedItem.created_at)).where(
            EventFeedItem.entity_type == "order", EventFeedItem.entity_id == DocumentSignature.order_id,
            EventFeedItem.item_type == FEED_ITEM, EventFeedItem.media_name.notlike(">%"))
            .correlate(DocumentSignature).scalar_subquery())
        await db.execute(update(DocumentSignature).where(
            DocumentSignature.org_id == org_id, DocumentSignature.order_id.in_(order_ids),
            or_(changed.is_(None), DocumentSignature.signed_at > changed))
            .values(signature_png=None, signer_name=None, signer_ip=None, user_agent=None)
            .execution_options(synchronize_session=False))
        # PERF-06: a recommendation photo is a "media:<id>" reference to a stored blob
        refs = (await db.execute(select(Recommendation.media_data).where(
            Recommendation.org_id == org_id, Recommendation.order_id.in_(order_ids),
            Recommendation.media_data.startswith(media_svc.REF_PREFIX)))).scalars().all()
        blob_ids.update(b for b in (media_svc.ref_id(v) for v in refs) if b)
        await db.execute(update(Recommendation).where(
            Recommendation.org_id == org_id, Recommendation.order_id.in_(order_ids))
            .values(media_data=None))
    await db.execute(update(Device).where(Device.client_id == client_id).values(image_data=None))
    await db.flush()
    if blob_ids:
        blobs = (await db.execute(select(MediaBlob).where(
            MediaBlob.org_id == org_id, MediaBlob.id.in_(blob_ids)))).scalars().all()
        await media_svc.erase(db, blobs)


# ── GDPR: consent record (proof-of-consent, Art. 7) ──────────────────────────
class ConsentIn(BaseModel):
    channel: str          # email|phone|marketing
    granted: bool
    source: str = "staff"


@router.post("/gdpr/client/{client_id}/consent")
async def set_consent(
    client_id: str, data: ConsentIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    if data.channel not in ("email", "phone", "marketing"):
        raise HTTPException(400, "channel must be email|phone|marketing")
    cl = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not cl:
        raise HTTPException(404, "Contact not found")
    # keep the live flag and the permanent log in sync
    if data.channel == "email" and hasattr(cl, "consent_email"):
        cl.consent_email = data.granted
    elif data.channel == "phone" and hasattr(cl, "consent_phone"):
        cl.consent_phone = data.granted
    db.add(ConsentLog(org_id=current.org_id, client_id=client_id, channel=data.channel,
                      granted=data.granted, source=data.source, actor_id=current.id))
    await db.commit()
    return {"ok": True, "channel": data.channel, "granted": data.granted}


@router.get("/gdpr/client/{client_id}/consent")
async def consent_history(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.services.owned import get_owned_or_404
    await get_owned_or_404(db, Client, client_id, current.org_id, "client")
    rows = (await db.execute(select(ConsentLog).where(
        ConsentLog.org_id == current.org_id, ConsentLog.client_id == client_id).order_by(
        ConsentLog.created_at.desc()))).scalars().all()
    return {"items": [{"channel": r.channel, "granted": r.granted, "source": r.source,
                       "actor_id": r.actor_id,
                       "at": r.created_at.isoformat() if r.created_at else None} for r in rows]}


# ── GDPR: full-tenant data export (controller portability) ───────────────────
@router.get("/gdpr/export-org", dependencies=whole_export.gate())
async def export_org(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """A portable JSON bundle of the tenant's own records — clients, assets and
    orders. Audited. PR E (isolation M4): "Export all shop data" plus one "confirm it's you"
    (X-Step-Up); the exporter's branches and contacts only; the owner is told."""
    from backend.services import scoping
    org = (await db.execute(select(Organisation).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    scope = await scoping.scope_for(db, current)
    oid = current.org_id
    clients = (await db.execute(select(Client).where(
        Client.org_id == oid, *whole_export.client_filter(scope, oid)))).scalars().all()
    devices = (await db.execute(select(Device).where(
        Device.org_id == oid, *whole_export.device_filter(scope, oid)))).scalars().all()
    orders = (await db.execute(select(Order).where(
        Order.org_id == oid, *scoping.order_conds(scope)))).scalars().all()
    await audit_record(db, org_id=current.org_id, actor_id=current.id,
                       action="gdpr.export_org", entity_type="organisation", entity_id=current.org_id)
    counts = {"clients": len(clients), "assets": len(devices), "orders": len(orders)}
    await whole_export.after_export(db, current, what="gdpr.export_org", counts=counts,
                                    entity_type="organisation", entity_id=current.org_id)
    await db.commit()
    await whole_export.notify_owner_by_email(db, current, counts)
    return {
        "exported_at": now_utc().isoformat(),
        "organisation": {"id": current.org_id, "name": getattr(org, "name", None),
                         "country": getattr(org, "country", None)},
        "counts": {"clients": len(clients), "assets": len(devices), "orders": len(orders)},
        "clients": [{"id": c.id, "name": c.name, "email": getattr(c, "email", None),
                     "phone": getattr(c, "phone", None), "consent_email": getattr(c, "consent_email", None),
                     "consent_phone": getattr(c, "consent_phone", None)} for c in clients],
        "orders": [{"id": o.id, "order_number": o.order_number, "client_id": o.client_id,
                    "status": o.status, "total": o.total} for o in orders],
    }


# ── Data retention ───────────────────────────────────────────────────────────
class RetentionIn(BaseModel):
    days: dict[str, Optional[int]] = {}     # {kind: days}; null or missing = keep for good


def _retention_out(org) -> dict:
    from backend.services import retention
    kept = retention.clean(org.retention_days)
    return {"kinds": [{"key": k, "label": label, "days": kept.get(k)} for k, label in retention.KINDS.items()],
            "min_days": retention.MIN_DAYS, "max_days": retention.MAX_DAYS}


@router.get("/retention")
async def get_retention(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """How long this shop keeps old records of each kind (none set = keep for good)."""
    org = await db.get(Organisation, current.org_id)
    return _retention_out(org)


@router.put("/retention")
async def set_retention(
    data: RetentionIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.services import retention
    org = await db.get(Organisation, current.org_id)
    before = retention.clean(org.retention_days)
    org.retention_days = retention.clean(data.days) or None
    await audit_record(db, org_id=current.org_id, actor_id=current.id, action="settings.retention",
                       entity_type="organisation", entity_id=org.id,
                       diff={"before": before, "after": org.retention_days or {}})
    await db.commit()
    return _retention_out(org)
