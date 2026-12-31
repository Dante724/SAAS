"""Chats — a unified inbox. Threads auto-link to CRM clients by phone (most recent record
wins, Orderry's rule). Outbound goes through the shop's provider (Twilio / WhatsApp Cloud /
Meta) and is simulated when no keys exist. A thread can convert into a Lead or a work order.

C3: every thread carries a status (new / reply_needed / replied / completed) that follows
the messages (services/chat_status.py), plus a Spam folder that notifies nobody.
C4: provider webhooks (Twilio, Meta, and the generic normalised hook) all land here; the old
/api/inbox/webhook URLs forward to these handlers.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import ChatMessage, ChatThread, Employee, Lead
from backend.services import chat_status as cs
from backend.services import marketing_source as mk
from backend.services.auth import get_current_employee, require_perm
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/chats", tags=["chats"])


OPT_OUT_WORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "OPTOUT", "OPT OUT"}
OPT_IN_WORDS = {"START", "UNSTOP", "YES", "OPTIN", "OPT IN"}
FOLDERS = ("inbox", "spam")


def _iso(d):
    return d.isoformat() if d else None


def _ser_thread(t: ChatThread, client_name=None, last_body=None) -> dict:
    return {"id": t.id, "channel": t.channel, "contact_phone": t.contact_phone,
            "contact_name": t.contact_name, "client_id": t.client_id,
            "client_name": client_name, "lead_id": t.lead_id, "order_id": t.order_id,
            "last_body": last_body, "last_message_at": _iso(t.last_message_at),
            "status": t.status or "new", "is_spam": bool(t.is_spam), "spam_at": _iso(t.spam_at),
            "last_inbound_at": _iso(t.last_inbound_at), "last_outbound_at": _iso(t.last_outbound_at)}


async def _load(db: AsyncSession, current: Employee, tid: str) -> ChatThread:
    """The thread (this shop's), within the caller's access (PR E, isolation ML3): a chat follows
    its job, else its customer, else its inquiry; unknown numbers stay with branch desks."""
    from backend.services.scoping import require_thread
    return await require_thread(db, current, tid)


@router.get("/threads")
async def list_threads(
    status: str = Query("all", description="all | new | reply_needed | replied | completed"),
    folder: str = Query("inbox", description="inbox | spam"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_chats")),
):
    if status != "all" and status not in cs.STATUSES:
        raise HTTPException(422, f"status must be all or one of {list(cs.STATUSES)}")
    if folder not in FOLDERS:
        raise HTTPException(422, "folder must be inbox or spam")
    from backend.models import Client
    from backend.services import scoping
    seen = scoping.thread_conds(await scoping.scope_for(db, current), current.org_id)
    q = select(ChatThread).where(ChatThread.org_id == current.org_id,
                                 ChatThread.is_spam == (folder == "spam"), *seen)
    if status != "all" and folder == "inbox":
        q = q.where(ChatThread.status == status)
    rows = (await db.execute(q.order_by(ChatThread.last_message_at.desc().nullslast())
                             .limit(200))).scalars().all()
    tids = [t.id for t in rows]
    cids = {t.client_id for t in rows if t.client_id}
    # batch the client names and the per-thread last message (was 2 queries per thread)
    names = dict((await db.execute(select(Client.id, Client.name).where(
        Client.id.in_(cids)))).all()) if cids else {}
    last_by: dict = {}
    if tids:
        sub = (select(ChatMessage.thread_id, func.max(ChatMessage.created_at).label("mx"))
               .where(ChatMessage.thread_id.in_(tids), ChatMessage.kind == cs.MESSAGE)
               .group_by(ChatMessage.thread_id)).subquery()
        lm = (await db.execute(select(ChatMessage).join(sub, and_(
            ChatMessage.thread_id == sub.c.thread_id, ChatMessage.created_at == sub.c.mx)))).scalars().all()
        for m in lm:
            last_by.setdefault(m.thread_id, m)
    out = [_ser_thread(t, names.get(t.client_id),
                       (last_by[t.id].body[:80] if last_by.get(t.id) and last_by[t.id].body else None))
           for t in rows]
    # Tab counts: one grouped query over the whole inbox, plus the spam folder size.
    counts = {s: 0 for s in cs.STATUSES}
    for s, n in (await db.execute(select(ChatThread.status, func.count()).where(
            ChatThread.org_id == current.org_id, ChatThread.is_spam == False, *seen)  # noqa: E712
            .group_by(ChatThread.status))).all():
        if s in counts:
            counts[s] = n
    counts["all"] = sum(counts[s] for s in cs.STATUSES)
    counts["spam"] = (await db.execute(select(func.count()).select_from(ChatThread).where(
        ChatThread.org_id == current.org_id, ChatThread.is_spam == True, *seen))).scalar() or 0  # noqa: E712
    return {"items": out, "counts": counts}


@router.get("/threads/{tid}/messages")
async def thread_messages(
    tid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_chats")),
):
    t = await _load(db, current, tid)
    msgs = list((await db.execute(select(ChatMessage).where(
        ChatMessage.thread_id == tid, ChatMessage.kind == cs.MESSAGE).order_by(ChatMessage.created_at))).scalars().all())
    # P2-11 (D12): the job's and the customer's team notes sit in the timeline as internal entries.
    # They are read here for display only; nothing on this router sends a stored row anywhere.
    links = []
    if t.order_id:
        links.append(ChatMessage.order_id == t.order_id)
    if t.client_id:
        links.append(_customer_notes(current.org_id, t.client_id))
    if links:
        # the newest TIMELINE_NOTES only: a customer with many jobs can't load thousands
        notes = (await db.execute(select(ChatMessage).where(
            ChatMessage.org_id == current.org_id, ChatMessage.kind == cs.NOTE, or_(*links),
            *(await _note_scope(db, current))).order_by(ChatMessage.created_at.desc())
            .limit(TIMELINE_NOTES))).scalars().all()
        if notes:   # merged by time; the messages keep their own order (sort is stable)
            msgs = sorted([*msgs, *notes], key=lambda m: m.created_at)
    names = await _author_names(db, current, msgs)
    return {"items": [_ser_message(m, names) for m in msgs]}


TIMELINE_NOTES = 100
# Owner decision 2026-12-11: migration ch02 copied each job's manager note into a team note with
# this id prefix and no author; it shows as "Team note · From manager notes".
MOVED_NOTE_PREFIX = "mgrnote-"
MOVED_NOTE_LABEL = "From manager notes"


def _ser_message(m: ChatMessage, names: dict, can_delete: Optional[bool] = None) -> dict:
    note = m.kind == cs.NOTE
    out = {"id": m.id, "kind": cs.NOTE if note else cs.MESSAGE, "internal": note,
           "direction": m.direction, "body": m.body, "status": m.status,
           "author": names.get(m.author_id) or (MOVED_NOTE_LABEL if note and not m.author_id
                                                 and m.id.startswith(MOVED_NOTE_PREFIX) else None),
           "order_id": m.order_id if note else None,
           "created_at": _iso(m.created_at)}
    if can_delete is not None:          # the note box only (the timeline has no delete control)
        out["can_delete"] = can_delete
    return out


async def _may_delete_any_note(db: AsyncSession, current: Employee) -> bool:
    """Removing someone else's note: the same right as removing someone else's job post."""
    from backend.services.auth import has_perm
    return await has_perm(db, current, "can_delete_orders")


async def _author_names(db: AsyncSession, current: Employee, msgs) -> dict:
    from backend.services.batching import names_by_id
    return await names_by_id(db, Employee.id, Employee.name, [m.author_id for m in msgs if m.author_id],
                             org_col=Employee.org_id, org_id=current.org_id)


def _customer_notes(org_id: str, client_id: str):
    """A customer's notes: written on them, or on one of their jobs (a job note follows its job, so
    moving the job to another customer moves its notes too)."""
    from backend.models import Order
    return or_(ChatMessage.client_id == client_id, ChatMessage.order_id.in_(
        select(Order.id).where(Order.org_id == org_id, Order.client_id == client_id)))


async def _note_scope(db: AsyncSession, current: Employee) -> list:
    """A job's note is seen only by people who can see that job (a customer's timeline must not
    show notes from jobs outside the reader's scope)."""
    from backend.services import scoping
    scope = await scoping.scope_for(db, current)
    if scope.full:
        return []
    return [or_(ChatMessage.order_id.is_(None),
                ChatMessage.order_id.in_(scoping.visible_orders_subq(scope, current.org_id)))]


# ── P2-11: team notes (owner decision D12) ────────────────────────────────────
# Written from the job / customer note box, shown in the chat timeline as internal entries.
# A note must never reach the customer: this route stores a row and nothing else. It never calls
# _transport, never touches the thread (status, last_outbound_at, last_message_at), and a note has
# no thread, so no send path, AI draft or status rule (all thread-based) can ever pick it up.

class NoteIn(BaseModel):
    body: str = Field(max_length=4000)
    order_id: Optional[str] = Field(None, max_length=64)
    client_id: Optional[str] = Field(None, max_length=64)


async def _guard_note_target(db: AsyncSession, current: Employee, order_id, client_id):
    """(order, client_id) for a note, each checked against the caller's scope. A job's note is
    the job's alone (client_id None): its customer is read through the job."""
    from backend.services.scoping import require_client, require_order
    if not order_id and not client_id:
        raise HTTPException(422, "A team note needs a job or a customer")
    order = None
    if order_id:
        order = await require_order(db, current, order_id)
        if client_id and client_id != order.client_id:
            raise HTTPException(422, "That job belongs to another customer")
        client_id = None
    elif client_id:
        await require_client(db, current, client_id)
    return order, client_id


@router.post("/notes", status_code=201)
async def add_team_note(
    data: NoteIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Add an internal team note to a job (it is the job's customer's too) or to a customer."""
    body = (data.body or "").strip()
    if not body:
        raise HTTPException(400, "The note is empty")
    order, client_id = await _guard_note_target(db, current, data.order_id, data.client_id)
    m = ChatMessage(org_id=current.org_id, thread_id=None, kind=cs.NOTE, direction="note",
                    status="note", body=body, author_id=current.id,
                    order_id=order.id if order else None, client_id=client_id)
    db.add(m)
    await db.flush()
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="team_note.add",
                       entity_type="order" if order else "client", entity_id=order.id if order else client_id,
                       diff={"note_id": m.id})
    await db.commit()
    return _ser_message(m, {current.id: current.name}, can_delete=True)


@router.delete("/notes/{note_id}")
async def delete_team_note(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Remove a mistaken team note: its author, or someone who may delete jobs. Logged."""
    m = (await db.execute(select(ChatMessage).where(
        ChatMessage.id == note_id, ChatMessage.org_id == current.org_id,
        ChatMessage.kind == cs.NOTE))).scalar_one_or_none()
    if m is None:
        raise HTTPException(404, "Note not found")
    await _guard_note_target(db, current, m.order_id, m.client_id)          # the job / customer is in scope
    if m.author_id != current.id and not await _may_delete_any_note(db, current):
        raise HTTPException(403, "You can only delete your own notes")
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="team_note.delete",
                       entity_type="order" if m.order_id else "client", entity_id=m.order_id or m.client_id,
                       diff={"note_id": m.id, "author_id": m.author_id})
    await db.delete(m)
    await db.commit()
    return {"ok": True}


@router.get("/notes")
async def list_team_notes(
    order_id: Optional[str] = None,
    client_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """The note box: a job's notes, or a customer's (their own plus their jobs'), newest first."""
    order, client_id = await _guard_note_target(db, current, order_id, None if order_id else client_id)
    cond = (ChatMessage.order_id == order.id) if order else _customer_notes(current.org_id, client_id)
    rows = (await db.execute(select(ChatMessage).where(
        ChatMessage.org_id == current.org_id, ChatMessage.kind == cs.NOTE, cond,
        *(await _note_scope(db, current))).order_by(ChatMessage.created_at.desc()).limit(200))).scalars().all()
    names = await _author_names(db, current, rows)
    any_note = await _may_delete_any_note(db, current)
    return {"items": [_ser_message(m, names, can_delete=any_note or m.author_id == current.id) for m in rows]}


class ThreadPatch(BaseModel):
    status: Optional[str] = None      # new | reply_needed | replied | completed
    is_spam: Optional[bool] = None    # true = move to Spam, false = restore to the inbox


@router.patch("/threads/{tid}")
async def update_thread(
    tid: str, data: ThreadPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_chats")),
):
    """Set a thread's status by hand, or move it to / out of the Spam folder."""
    t = await _load(db, current, tid)
    if data.status is not None:
        if data.status not in cs.STATUSES:
            raise HTTPException(422, f"status must be one of {list(cs.STATUSES)}")
        t.status = data.status
    if data.is_spam is not None and bool(t.is_spam) != data.is_spam:
        t.is_spam = data.is_spam
        t.spam_at = now_utc() if data.is_spam else None
    await db.commit()
    return _ser_thread(t)


class ThreadIn(BaseModel):
    channel: str = "whatsapp"
    contact_phone: str
    contact_name: Optional[str] = None
    first_message: Optional[str] = None  # optional inbound opener (demo/manual log)


@router.post("/threads", status_code=201)
async def create_thread(
    data: ThreadIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Open a conversation, or return the one this shop already has with that number on that
    channel. Phone numbers are stored in E.164 (the shop's country for local numbers), the form
    provider webhooks post, so the customer's reply lands in this thread and not a second one."""
    handle = (data.contact_phone or "").strip()
    if data.channel in cs.PHONE_CHANNELS:
        from backend.models import Organisation
        from backend.services.phones import to_e164
        country = (await db.execute(select(Organisation.country).where(
            Organisation.id == current.org_id))).scalar()
        handle = to_e164(handle, country) or handle
    handle = handle[:160]
    t = (await db.execute(select(ChatThread).where(
        ChatThread.org_id == current.org_id, ChatThread.channel == data.channel,
        ChatThread.contact_phone == handle).order_by(ChatThread.created_at.desc()))).scalars().first()
    client = None
    if t is None:
        client = await cs.link_client(db, current.org_id, handle)
        t = ChatThread(org_id=current.org_id, channel=data.channel,
                       contact_phone=handle,
                       contact_name=data.contact_name or (client.name if client else None),
                       client_id=client.id if client else None, status="new", is_spam=False,
                       last_message_at=now_utc())
        db.add(t)
        await db.flush()
    elif t.client_id:
        from backend.models import Client
        client = await db.get(Client, t.client_id)
    if data.first_message:
        db.add(ChatMessage(thread_id=t.id, direction="in", body=data.first_message,
                           status="received"))
        cs.mark_inbound(t)
    await db.commit()
    return _ser_thread(t, client.name if client else None)


class SendIn(BaseModel):
    body: str


async def _transport(db: AsyncSession, org_id: str, t: ChatThread, body: str) -> tuple[dict, bool]:
    """Send through the shop's provider for this channel. Returns (result, simulated)."""
    if t.channel in ("facebook", "instagram"):
        from backend.services import messaging
        res = await messaging.send(t.channel, t.contact_phone or "", body,
                                   await messaging.creds_for(db, org_id))
        simulated = res.get("status") == "simulated"
        return ({"status": "sent" if simulated else res.get("status"), "error": res.get("error")}, simulated)
    from backend.services.notifications import SimulatedAdapter, _adapter_for, notif_creds
    channel = t.channel if t.channel in ("sms", "whatsapp", "email") else "sms"
    adapter = _adapter_for(channel, await notif_creds(db, org_id, channel))
    res = await adapter.send(recipient=t.contact_phone or "", subject=None, body=body)
    return res, isinstance(adapter, SimulatedAdapter)


@router.post("/threads/{tid}/send", status_code=201)
async def send_message(
    tid: str, data: SendIn, request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """QA 12-13 bug 18: the composer sends one Idempotency-Key per message, so a double-click or a
    retried request gets the first answer back instead of texting the customer twice."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, f"chats.send:{tid}", data.model_dump(),
                          lambda: _send_message(tid, data, db, current))


async def _send_message(tid: str, data: SendIn, db: AsyncSession, current: Employee):
    t = await _load(db, current, tid)
    if not data.body.strip():
        raise HTTPException(400, "Message is empty")
    result, simulated = await _transport(db, current.org_id, t, data.body)
    if result.get("capped"):   # daily cap on the operator's shared Twilio account: refuse, record nothing
        raise HTTPException(429, result.get("error"))
    status = result.get("status") or "sent"
    if simulated and status == "sent":
        # QA 12-13 bug 18: no provider is set up for this channel, so nothing left the shop.
        # Say so on the message instead of "sent".
        status = "not_delivered"
    m = ChatMessage(thread_id=tid, direction="out", body=data.body,
                    author_id=current.id, status=status)
    db.add(m)
    if m.status in cs.UNDELIVERED:   # nothing reached the customer: not a reply
        t.last_message_at = now_utc()
    else:
        cs.mark_outbound(t)
    await db.commit()
    out = {"id": m.id, "status": m.status, "simulated": simulated, "error": result.get("error"),
           "thread_status": t.status}
    if m.status not in cs.UNDELIVERED:
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, data.body)
    return out


@router.post("/threads/{tid}/inbound", status_code=201)
async def receive_inbound(
    tid: str, data: SendIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Log an inbound message by hand (a customer replied on another device, a demo)."""
    t = await _load(db, current, tid)
    db.add(ChatMessage(thread_id=tid, direction="in", body=data.body, status="received"))
    cs.mark_inbound(t)
    await db.commit()
    await cs.notify_inbound(db, current.org_id, t, data.body)
    return {"ok": True, "thread_status": t.status}


# ── Provider webhooks ─────────────────────────────────────────────────────────

def _digits(n: str) -> str:
    return "".join(ch for ch in (n or "").replace("whatsapp:", "") if ch.isdigit())


async def _check_twilio_tenant(db, org_id, form, presented, urls, params) -> None:
    """B12: a post signed with the shop's own auth token is that shop's. One signed only with the
    operator-wide token (shared by every shop) must also come from the operator's account and be
    addressed to a number this shop registered — like the voice webhook — so ?org_id= can't
    file a text under another shop."""
    from backend.config import settings as _settings
    from backend.services import org_creds
    from backend.services.twilio_voice import signature_ok
    own = await org_creds.effective(db, org_id, "twilio", read_only=True, own_only=True)
    if own.get("auth_token") and signature_ok(own["auth_token"], presented, urls, params):
        if own.get("account_sid") and form.get("AccountSid") and form.get("AccountSid") != own["account_sid"]:
            raise HTTPException(403, "This message belongs to a different Twilio account")
        return
    if _settings.TWILIO_ACCOUNT_SID and form.get("AccountSid") != _settings.TWILIO_ACCOUNT_SID:
        raise HTTPException(403, "This message belongs to a different Twilio account")
    numbers = {_digits(own.get(k) or "") for k in ("from", "whatsapp_from")} - {""}
    if not numbers or _digits(form.get("To") or "") not in numbers:
        raise HTTPException(403, "This number isn't registered to this shop")


@router.post("/webhook/twilio")
async def twilio_inbound(request: Request, db: AsyncSession = Depends(get_db),
                         org_id: str = Query(..., description="target org for this Twilio number")):
    """Live inbound webhook for Twilio SMS/WhatsApp. Twilio POSTs form-encoded
    fields (From, To, Body, ProfileName, MessageSid). We resolve/create the thread, link the
    CRM client by phone, and store the inbound message once per MessageSid. Returns empty TwiML."""
    form = await request.form()
    # Verify Twilio's X-Twilio-Signature (HMAC-SHA1 over the request URL + sorted form
    # params, base64) with this shop's auth token, else the operator-wide one. With no
    # token at all, unsigned posts are accepted only in development/test.
    from backend.config import settings as _settings
    from backend.core.webhook_security import provider_secrets, require_signature
    from backend.services.twilio_voice import request_urls, signature_ok
    secrets = await provider_secrets(db, org_id, "twilio", "auth_token", _settings.TWILIO_AUTH_TOKEN)
    params = [(k, str(v)) for k, v in form.multi_items()]
    presented = request.headers.get("X-Twilio-Signature", "")
    urls = request_urls(request)       # S4: also the public URL Twilio signed behind a proxy
    verified = any(signature_ok(s, presented, urls, params) for s in secrets)
    require_signature(secrets, verified, "Twilio", status=403)
    if secrets:
        await _check_twilio_tenant(db, org_id, form, presented, urls, params)
    db.sync_session.info["tenant_org"] = org_id   # verified for this shop: scope the rest of the request
    twiml = Response(content="<?xml version='1.0' encoding='UTF-8'?><Response></Response>",
                     media_type="application/xml")
    raw_from = (form.get("From") or "").strip()
    body = (form.get("Body") or "").strip()
    profile = (form.get("ProfileName") or "").strip() or None
    channel = "whatsapp" if raw_from.startswith("whatsapp:") else "sms"
    phone = raw_from.replace("whatsapp:", "")
    if not phone:
        raise HTTPException(400, "Missing sender")

    thread, msg = await cs.ingest_inbound(db, org_id, channel=channel, handle=phone, body=body,
                                          name=profile, external_id=(form.get("MessageSid") or None))
    if msg is None:                    # Twilio retry of a message we already stored
        return twiml
    # Carrier keywords: STOP turns automatic texts off for this customer, START turns them back on.
    kw = body.strip().upper().rstrip(".!")
    if kw in OPT_OUT_WORDS or kw in OPT_IN_WORDS:
        c = await cs.link_client(db, org_id, phone)
        if c:
            c.consent_phone = kw in OPT_IN_WORDS
            db.add(ChatMessage(thread_id=thread.id, direction="out", status="system",
                               body="Texts turned off by the customer (STOP)." if kw in OPT_OUT_WORDS
                               else "Texts turned back on by the customer (START)."))
    await db.commit()
    await cs.notify_inbound(db, org_id, thread, body)
    return twiml


@router.get("/webhook/meta/{org_id}", include_in_schema=False)
async def meta_verify(org_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Meta subscription handshake: echo hub.challenge when the verify token matches THIS
    shop's own token. The operator-wide token only counts for a shop without its own."""
    from fastapi.responses import PlainTextResponse

    from backend.config import settings
    from backend.services import org_creds
    from backend.services.messaging import verify_subscription
    own = (await org_creds.own(db, org_id, "meta")).get("verify_token")
    q = request.query_params
    challenge = verify_subscription(q.get("hub.mode"), q.get("hub.verify_token"), q.get("hub.challenge"),
                                    [own] if own else [settings.META_VERIFY_TOKEN])
    if challenge is None:
        raise HTTPException(403, "verification failed")
    return PlainTextResponse(challenge)


@router.post("/webhook/meta/{org_id}", status_code=201)
async def meta_inbound(org_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Inbound Messenger / Instagram / WhatsApp Cloud events → chat threads, de-duped by
    provider message id. Authenticated via X-Hub-Signature-256.

    S2 — the URL names the org, so the signature alone can't prove the tenant: one Meta app
    (the operator's) signs events for every shop it serves. So:
      * the shop's own app secret is always accepted; the operator-wide META_APP_SECRET only
        for a shop that registered its Page / Instagram / WhatsApp ids;
      * when ids are registered, only events addressed to them are ingested, so a delivery
        signed for one shop and replayed at another shop's URL stores nothing.
    With no secret at all, unsigned posts are accepted only in development/test."""
    import hashlib
    import hmac
    import json

    from backend.config import settings
    from backend.core.webhook_security import require_signature
    from backend.services import org_creds
    from backend.services.messaging import meta_account_ids, parse_meta_webhook

    raw = await request.body()       # needed for both the signature and parsing
    own = await org_creds.own(db, org_id, "meta")
    ids = meta_account_ids(own)
    secrets = [s for s in dict.fromkeys([own.get("app_secret"),
                                         settings.META_APP_SECRET if ids else None]) if s]
    presented = request.headers.get("X-Hub-Signature-256", "")
    verified = bool(presented) and any(hmac.compare_digest(
        presented, "sha256=" + hmac.new(s.encode(), raw, hashlib.sha256).hexdigest()) for s in secrets)
    if not secrets and settings.META_APP_SECRET:
        # The operator app is configured but this shop never registered its ids: refuse rather
        # than trust a delivery that could belong to any shop.
        raise HTTPException(403, "Register this shop's Meta Page / Instagram / WhatsApp ids first")
    require_signature(secrets, verified, "Meta", status=403)
    db.sync_session.info["tenant_org"] = org_id   # verified for this shop: scope the rest of the request
    try:
        payload = json.loads(raw.decode() or "{}")
    except Exception:  # noqa: BLE001 — a malformed body ingests nothing
        payload = {}
    stored = []
    for m in parse_meta_webhook(payload):
        if ids and m.get("account_id") not in ids:
            continue                   # addressed to another shop's Page / number
        thread, msg = await cs.ingest_inbound(db, org_id, channel=m["channel"], handle=m["handle"],
                                              body=m.get("body") or "",
                                              external_id=m.get("external_message_id"))
        if msg is not None:
            stored.append((thread, m.get("body") or ""))
    await db.commit()
    for thread, body in stored:
        await cs.notify_inbound(db, org_id, thread, body)
    return {"ingested": len(stored)}


class InboundIn(BaseModel):
    channel: str = Field(max_length=20)
    handle: str = Field(max_length=160)          # sender phone / email / social handle
    body: Optional[str] = None
    name: Optional[str] = Field(None, max_length=200)
    external_message_id: Optional[str] = Field(None, max_length=160)


@router.post("/webhook/{org_id}", status_code=201)
async def generic_inbound(org_id: str, data: InboundIn, request: Request,
                          db: AsyncSession = Depends(get_db)):
    """Provider-agnostic inbound for anything without its own adapter: post a normalised
    message with the org's X-Webhook-Token. De-duped by external_message_id when given."""
    from backend.core.webhook_security import verify_org_webhook
    await verify_org_webhook(db, org_id, request)
    if data.channel not in cs.CHANNELS:
        raise HTTPException(422, f"Unknown channel “{data.channel}”")
    if not (data.handle or "").strip():
        raise HTTPException(422, "handle is required")
    thread, msg = await cs.ingest_inbound(db, org_id, channel=data.channel, handle=data.handle.strip(),
                                          body=data.body or "", name=data.name,
                                          external_id=data.external_message_id)
    if msg is None:
        # A duplicate is looked up only by a real provider id, normalised as ingest_inbound stores it.
        # With no id, `external_id == None` matched (IS NULL) any id-less message of the shop and
        # handed its thread and message ids to the caller (#235 follow-up).
        ext = (data.external_message_id or "")[:160] or None
        if not ext:
            return {"thread_id": None, "message_id": None, "duplicate": False, "stored": False}
        dup = (await db.execute(select(ChatMessage).join(ChatThread, ChatThread.id == ChatMessage.thread_id)
                                .where(ChatThread.org_id == org_id, ChatMessage.kind == cs.MESSAGE,
                                       ChatMessage.external_id == ext))).scalars().first()
        return {"thread_id": dup.thread_id if dup else None, "message_id": dup.id if dup else None,
                "duplicate": True}
    await db.commit()
    await cs.notify_inbound(db, org_id, thread, data.body or "")
    return {"thread_id": thread.id, "message_id": msg.id}


@router.post("/threads/{tid}/to-lead", status_code=201)
async def thread_to_lead(
    tid: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_tickets")),
):
    """Convert the conversation into an Inquiry on the leads board (Orderry)."""
    t = await _load(db, current, tid)
    if t.lead_id:
        raise HTTPException(409, "This chat already has a lead")
    first_in = (await db.execute(select(ChatMessage).where(
        ChatMessage.thread_id == tid, ChatMessage.direction == "in", ChatMessage.kind == cs.MESSAGE)
        .order_by(ChatMessage.created_at).limit(1))).scalars().first()
    from datetime import timedelta
    lead = Lead(org_id=current.org_id, location_id=current.location_id,
                name=t.contact_name or t.contact_phone or "Chat contact",
                phone=t.contact_phone, source=t.channel,
                inquiry=(first_in.body if first_in else None),
                client_id=t.client_id, manager_id=current.id,
                sla_due_at=now_utc() + timedelta(minutes=60))
    db.add(lead)
    await db.flush()
    t.lead_id = lead.id
    await db.commit()
    return {"lead_id": lead.id}


@router.post("/threads/{tid}/to-order", status_code=201)
async def thread_to_order(
    tid: str,
    is_estimate: bool = False,   # additive: win the chat as an estimate instead of a work order
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
    request: Request = None,
):
    """Build 81 — turn a conversation straight into a work order.

    Creates the client from the chat contact if there isn't one yet, seeds the
    complaint from the customer's first inbound message, and links the thread to the
    order so the conversation stays attached to the job.

    A double tap makes one job (wave 4, after #228): the thread is locked while it converts, so the
    second request waits and then sees it linked (409), and a retry with the same Idempotency-Key
    gets the first answer back.
    """
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "chats.to_order",
                          {"thread_id": tid, "is_estimate": is_estimate},
                          lambda: _thread_to_order(tid, is_estimate, db, current))


async def _lock_thread(db: AsyncSession, org_id: str, tid: str) -> None:
    """Serialise conversions of one thread. Postgres: a row lock. SQLite ignores FOR UPDATE, so a
    no-op UPDATE takes the write lock now (as appointments._lock_appointment does)."""
    from sqlalchemy import update
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(ChatThread).where(ChatThread.id == tid, ChatThread.org_id == org_id)
                         .values(order_id=ChatThread.order_id).execution_options(synchronize_session=False))
    else:
        await db.execute(select(ChatThread.id).where(ChatThread.id == tid, ChatThread.org_id == org_id)
                         .with_for_update())


async def _thread_to_order(tid: str, is_estimate: bool, db: AsyncSession, current: Employee):
    from backend.models import Client, Order
    from backend.routers.orders import initial_job_status, job_number
    from backend.services import new_job

    await _lock_thread(db, current.org_id, tid)
    from backend.services.scoping import require_thread
    t = await require_thread(db, current, tid)   # after the lock: a fresh read (populate_existing)
    if t.order_id:
        raise HTTPException(409, "This chat already has a work order")
    # Audit SEC-06: the same right as creating that record from the job screen.
    from backend.services.auth import assert_perm
    await assert_perm(db, current, "can_create_estimates" if is_estimate else "can_create_tickets")
    if not is_estimate:
        from backend.services.billing import assert_can_add_job
        await assert_can_add_job(db, current.org_id)

    # reuse the linked client, else create one from the chat contact
    client_id = t.client_id
    if not client_id:
        existing = None
        if t.contact_phone:
            existing = await cs.link_client(db, current.org_id, t.contact_phone)
        if existing:
            client_id = existing.id
        else:
            c = Client(org_id=current.org_id,
                       name=t.contact_name or t.contact_phone or "Chat contact",
                       phone=t.contact_phone, created_from=t.channel,
                       source=mk.for_channel(t.channel))   # P3-06: Instagram / Facebook say where from
            db.add(c)
            await db.flush()
            client_id = c.id
        t.client_id = client_id

    first_in = (await db.execute(select(ChatMessage).where(
        ChatMessage.thread_id == tid, ChatMessage.direction == "in", ChatMessage.kind == cs.MESSAGE)
        .order_by(ChatMessage.created_at).limit(1))).scalars().first()

    # Re-review N2 (WO-05/06): the shared create pipeline. A starting status from the record's own
    # pipeline (an estimate no longer gets the work-order key "new"), its own number sequence, the
    # barcode and track link, the audit row and "created" messages, then the post-create steps.
    order = Order(
        org_id=current.org_id, location_id=current.location_id,
        order_number=await job_number(db, current.org_id, is_estimate),
        client_id=client_id, assigned_to_id=current.id, is_estimate=is_estimate,
        status=await initial_job_status(db, current.org_id, is_estimate=is_estimate),
        complaint=(first_in.body if first_in else None) or f"From {t.channel} chat",
    )
    await new_job.begin_new_job(db, current, order, note=f"Created from {t.channel} chat")
    t.order_id = order.id
    pushes = await new_job.seal_new_job(db, current, order, source="chat")
    await db.commit()
    result = {"order_id": order.id, "order_number": order.order_number, "client_id": client_id}
    await new_job.after_new_job(db, current, order, pushes)
    return result
