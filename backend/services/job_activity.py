"""A job's activity: one newest-first list, merged at read time from the tables that already
record what happened on it (timeline items, comments, team notes, status history, payments,
sent messages, assignments). Nothing is written here: reading never clears the unread count.

What a role may not see is left out on the server. Customer messages need "See customer chats",
payments need the Invoices and payments tab, and text is cleaned of amounts without "View prices"
and of phone numbers and emails without "View the contact info".
"""
import base64
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, case, desc, or_, select
from sqlalchemy.orm import defer

from backend.models import (
    AuditLog,
    ChatMessage,
    ChatThread,
    Client,
    Employee,
    EventFeedItem,
    NotificationLog,
    Order,
    OrderComment,
    OrderLine,
    OrderStatus,
    OrderStatusLog,
    Organisation,
    Payment,
    Refund,
)
from backend.services.auth import has_perm
from backend.services.dates import utc_iso
from backend.services.wording import humanize

PAGE_DEFAULT = 30
PAGE_MAX = 100
# Rows read per table for one job. A job past this shows its newest rows of each kind.
SOURCE_CAP = 1000

GROUPS = ("messages", "notes", "status", "payments", "files")
_GROUP_OF = {"message_in": "messages", "message_out": "messages", "notification": "messages",
             "note": "notes", "status": "status", "payment": "payments", "refund": "payments"}

# Two rows written by one action land within this many seconds of each other.
_SAME_ACTION = timedelta(seconds=15)
_SAME_SEND = timedelta(seconds=30)
# A photo added right after a note by the same person belongs to that note.
_SAME_NOTE = timedelta(seconds=120)

_PAYMENT_LINES = ("Payment ", "Prepayment ", "Paid from customer credit", "Card reader payment",
                  "Card reader refund", "Refund ", "Deposit refund ", "Overpayment refund ",
                  "Paid on a cancelled payment link")
_GIFT_CARD_BACK = re.compile(r"^Gift card .+ given back$")
# These say more than the payment row does, so they are never folded into it.
_PAYMENT_WARNINGS = ("Paid on a cancelled payment link", " deleted", "sale was deleted")
_PRICE_LINES = ("Amount changed:", "Job total changed by")
_SEND_LINE = re.compile(r"^(Notification sent \(|(SMS|EMAIL|WHATSAPP) message to customer|"
                        r"Estimate sent to customer|Invoice \S+ sent|Feedback request sent to customer)")
_HANDOFF_LINE = re.compile(r" sent a (SMS|WhatsApp) from their phone to ")
# System lines that carry a message's own words after the colon.
_CARRIES_WORDS = re.compile(rf"{_SEND_LINE.pattern}|^Message to customer:|^Customer left feedback:|{_HANDOFF_LINE.pattern}")
_SENT_STATES = {"sent": "sent", "failed": "failed", "dead": "failed", "skipped": "skipped"}

_CURRENCY = (r"[$€£¥₹₽₺₩₪₫₴₦₱฿]|Rs\.?|\b(?:USD|EUR|GBP|INR|AED|AUD|CAD|SGD|NZD|ZAR|PKR|BDT|LKR|NPR)\b")
_NUMBER = r"\d(?:[\d,.]*\d)?"
_GROUPED_AMOUNT = r"(?<![\w.])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?!\w)"
_LARGE_DECIMAL = r"(?<![\w.])\d{3,}\.\d{2}(?!\w|\.\d)"
_ANY_DECIMAL = r"(?<![\w.])\d+\.\d{1,2}(?!\w|\.\d)"
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w-])\(?\+?\d[\d\s().-]{6,}\d(?!\w)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}[.-]\d{1,2}[.-]\d{4}")
_REFUNDED_NOTE = re.compile(r"\s*\(refunded [^)]*\)")

AMOUNT_HIDDEN = "(amount hidden)"
NUMBER_HIDDEN = "(number hidden)"
EMAIL_HIDDEN = "(email hidden)"


@dataclass(frozen=True)
class Rights:
    chats: bool      # customer messages and what was sent to them
    contact: bool    # phone numbers and email addresses
    prices: bool     # amounts inside text, price changes
    money: bool      # payments and refunds
    reply: bool      # may message the customer


async def rights_for(db, viewer) -> Rights:
    return Rights(
        chats=await has_perm(db, viewer, "can_view_chats"),
        contact=await has_perm(db, viewer, "can_view_client_info"),
        prices=await has_perm(db, viewer, "can_view_item_prices"),
        money=(await has_perm(db, viewer, "can_view_invoices_tab")
               and await has_perm(db, viewer, "can_view_invoices")),
        reply=await has_perm(db, viewer, "can_reply_customer"),
    )


def money_masker(currency: Optional[str], known: list):
    """Replaces amounts in free text: anything next to a currency mark, anything written like an
    amount (1,200 or 450.50), and this job's own amounts. A small bare number is left alone in what
    people write ("iPhone 15", "back in 10 minutes"); ``system`` text, which we wrote ourselves,
    also loses every two-decimal number."""
    marks = _CURRENCY
    if currency and currency.strip():
        marks = f"{re.escape(currency.strip())}|{marks}"
    amount = rf"(?:{marks})\s?{_NUMBER}|{_NUMBER}\s?(?:{marks})|{_GROUPED_AMOUNT}"
    written, ours = re.compile(rf"{amount}|{_LARGE_DECIMAL}"), re.compile(rf"{amount}|{_ANY_DECIMAL}")
    words = set()
    for value in known:
        try:
            v = float(value or 0)
        except (TypeError, ValueError):
            continue
        if v <= 0:
            continue
        words.update({f"{v:.2f}", f"{v:,.2f}", f"{v:.1f}"})
        # A whole number only when it can't be a model, a size, minutes or a year.
        if v == int(v) and v >= 1000 and not 1900 <= v <= 2099:
            words.add(str(int(v)))
    exact = (re.compile(r"(?<![\w.,-])(?:" + "|".join(sorted(map(re.escape, words), key=len, reverse=True))
                        + r")(?![\w,]|\.\d)") if words else None)

    def mask(text: Optional[str], system: bool = False) -> Optional[str]:
        if not text:
            return text
        text = (ours if system else written).sub(AMOUNT_HIDDEN, text)
        return exact.sub(AMOUNT_HIDDEN, text) if exact else text
    return mask


def _own_number(phone: str) -> Optional[str]:
    """A pattern for one phone number however its digits are spaced. A placeholder like "-" or
    "0" is not a number."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 7:
        return None
    return r"(?<!\d)\(?\+?" + r"[\s().-]*".join(digits) + r"(?!\d)"


def _looks_like_phone(found: str) -> bool:
    count = sum(ch.isdigit() for ch in found)
    if found[0] in "+(":
        return 8 <= count <= 15
    if found.startswith("0") and count in (10, 11):
        return bool(re.match(r"\d{3}", found))      # not a date or opening hours
    return bool(re.fullmatch(r"\d{10}|\d{3}[ .-]\d{3}[ .-]\d{4}|\d{5} \d{5}", found))


def contact_masker(known: list):
    """Replaces the customer's own phone and email, then anything else shaped like one. Serial
    numbers, IMEIs, tracking numbers and dates stay in what people write; ``system`` text loses
    any long number."""
    values = [k.strip() for k in known if k and k.strip()]
    emails = [v for v in values if "@" in v]
    own = [p for p in (_own_number(v) for v in values if "@" not in v) if p]
    numbers = re.compile("|".join(own)) if own else None

    def mask(text: Optional[str], system: bool = False) -> Optional[str]:
        if not text:
            return text
        for value in emails:
            text = text.replace(value, EMAIL_HIDDEN)
        if numbers:
            text = numbers.sub(NUMBER_HIDDEN, text)

        def phone(m: re.Match) -> str:
            found = m.group(0)
            long = system and sum(ch.isdigit() for ch in found) >= 8 and not _DATE.match(found)
            return NUMBER_HIDDEN if long or _looks_like_phone(found) else found
        return _PHONE.sub(phone, _EMAIL.sub(EMAIL_HIDDEN, text))
    return mask


def as_taken(payments) -> list[tuple[Payment, float]]:
    """Each payment as it was taken, with its amount. Putting money on an invoice can split one
    payment into rows on different invoices, which then share a split_id; to staff it is still the
    one payment. Rows are never joined by looking alike: two real payments can match in everything."""
    at: dict = {}
    out: list = []
    for p in payments:
        together = p.refund_id if p.kind == "refund" else p.split_id     # one payout can come off two invoices too
        key = (together, p.order_id, p.voided_at is not None) if together else None
        if key in at:
            first, sofar = out[at[key]]
            out[at[key]] = (first, round(sofar + float(p.amount or 0), 2))
            continue
        if key:
            at[key] = len(out)
        out.append((p, float(p.amount or 0)))
    return out


def payment_note(p: Payment, reasons: dict) -> Optional[str]:
    """What staff wrote with the money: a payout's reason, or the comment on a prepayment they took
    (one paid online keeps the provider's reference there instead)."""
    if p.kind == "refund":
        return reasons.get(p.refund_id)
    if p.kind == "prepayment" and p.received_by_id and p.reference != "Prepayment":
        return p.reference
    return None


def encode_cursor(at: datetime, entry_id: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([at.isoformat(), entry_id]).encode()).decode()


def decode_cursor(cursor: str) -> tuple:
    try:
        at, entry_id = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        at = datetime.fromisoformat(str(at))
        if at.tzinfo is not None:       # ours never carry a zone
            raise ValueError
        return at, str(entry_id)
    except Exception:  # noqa: BLE001 - any malformed cursor is the same answer
        raise HTTPException(422, "That page link is no longer valid. Reload the activity.")


def _entry(source: str, row_id: str, kind: str, at: datetime, **fields) -> dict:
    out = {"id": f"{source}:{row_id}", "kind": kind, "at": utc_iso(at), "who": None, "by": "auto",
           "text": None, "_at": at}
    out.update(fields)
    return out


def _attachment(item: EventFeedItem, inline: bool) -> Optional[dict]:
    from backend.routers.feed import _media_url
    url = _media_url(item, inline)
    if not url:
        return None
    mime = item.media_mime or ""
    return {"url": url, "name": item.media_name, "mime": item.media_mime or None,
            "image": item.item_type in ("photo", "signature") or mime.startswith("image/")}


def _near(a: datetime, b: datetime, within: timedelta) -> bool:
    return abs(a - b) <= within


def _amounts_in(text: str) -> list:
    return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]


def _is_payment_line(body: str) -> bool:
    return body.startswith(_PAYMENT_LINES) or bool(_GIFT_CARD_BACK.match(body))


def _paid_row(paid: list, body: str, at: datetime):
    """The payment a system sentence repeats: same kind, same moment, same amount if one has it."""
    refund = "refund" in body.lower() or bool(_GIFT_CARD_BACK.match(body))
    near = [(p, taken) for p, taken in paid
            if (p.kind == "refund") == refund and _near(p.paid_at, at, _SAME_ACTION)]
    said = _amounts_in(body)
    return next((p for p in near if any(abs(p[1] - n) < 0.005 for n in said)),
                near[0] if near else None)


def _before_colon(text: str) -> str:
    return text.split(":", 1)[0].strip()


def _first_name(name: Optional[str]) -> Optional[str]:
    parts = (name or "").split()
    return parts[0] if parts else None


async def _load(db, order: Order) -> dict:
    org, oid = order.org_id, order.id
    has_inline = EventFeedItem.media_data.is_not(None)
    feed = (await db.execute(
        select(EventFeedItem, has_inline).options(defer(EventFeedItem.media_data))
        .where(EventFeedItem.org_id == org, EventFeedItem.entity_type == "order",
               EventFeedItem.entity_id == oid)
        .order_by(desc(EventFeedItem.created_at)).limit(SOURCE_CAP))).all()
    comments = (await db.execute(
        select(OrderComment).where(OrderComment.order_id == oid)
        .order_by(desc(OrderComment.created_at)).limit(SOURCE_CAP))).scalars().all()
    notes = (await db.execute(
        select(ChatMessage).where(ChatMessage.org_id == org, ChatMessage.kind == "note",
                                  ChatMessage.order_id == oid)
        .order_by(desc(ChatMessage.created_at)).limit(SOURCE_CAP))).scalars().all()
    chats = await _chat_messages(db, order)
    logs = (await db.execute(
        select(OrderStatusLog).where(OrderStatusLog.order_id == oid)
        .order_by(desc(OrderStatusLog.changed_at)).limit(SOURCE_CAP))).scalars().all()
    payments = (await db.execute(
        select(Payment).where(Payment.org_id == org, Payment.order_id == oid)
        .order_by(desc(Payment.paid_at)).limit(SOURCE_CAP))).scalars().all()
    sent = (await db.execute(
        # An HTML email shows its subject, so its body (often large) stays in the database.
        select(NotificationLog, case((NotificationLog.is_html.is_(True), None), else_=NotificationLog.body))
        .options(defer(NotificationLog.body)).where(
            NotificationLog.org_id == org, NotificationLog.order_id == oid,
            NotificationLog.scope == "client", NotificationLog.status.in_(list(_SENT_STATES)))
        .order_by(desc(NotificationLog.created_at)).limit(SOURCE_CAP))).all()
    audit = (await db.execute(
        select(AuditLog).where(AuditLog.org_id == org, AuditLog.entity_type == "order",
                               AuditLog.entity_id == oid,
                               AuditLog.action.in_(["order.assign", "order.create"]))
        .order_by(desc(AuditLog.created_at)).limit(SOURCE_CAP))).scalars().all()
    refund_ids = {p.refund_id for p in payments if p.refund_id}
    reasons = {} if not refund_ids else {i: (reason or "").strip() or None for i, reason in (await db.execute(
        select(Refund.id, Refund.reason).where(Refund.org_id == org, Refund.id.in_(refund_ids)))).all()}
    return {"feed": feed, "comments": comments, "notes": notes, "logs": logs, "payments": payments,
            "reasons": reasons,
            "sent": sent, "audit": audit, "chats": chats}


async def _chat_messages(db, order: Order) -> list:
    """(message, channel) for texts in Chats that belong to this job: everything since the job was
    made in a chat linked to it, and a customer's reply in an unlinked chat when the last text or
    WhatsApp they had from the shop was about this job."""
    if not order.client_id:
        return []
    rows = (await db.execute(
        select(ChatMessage, ChatThread.channel, ChatThread.order_id)
        .join(ChatThread, ChatThread.id == ChatMessage.thread_id)
        .where(ChatThread.org_id == order.org_id, ChatMessage.kind == "message",
               ChatMessage.direction.in_(["in", "out"]), ChatMessage.status != "system",
               ChatMessage.created_at >= order.created_at, ChatThread.is_spam.is_(False),
               or_(ChatThread.client_id == order.client_id,
                   and_(ChatThread.client_id.is_(None), ChatThread.order_id == order.id)),
               or_(ChatThread.order_id == order.id, ChatThread.order_id.is_(None)))
        .order_by(desc(ChatMessage.created_at)).limit(SOURCE_CAP))).all()
    loose = [m for m, _channel, linked in rows if linked is None]
    about: list = []
    if loose:
        about = (await db.execute(
            select(NotificationLog.created_at, NotificationLog.order_id, NotificationLog.channel).where(
                NotificationLog.org_id == order.org_id, NotificationLog.client_id == order.client_id,
                NotificationLog.scope == "client", NotificationLog.status == "sent",
                NotificationLog.channel.in_(["sms", "whatsapp"]),
                NotificationLog.created_at >= order.created_at)
            .order_by(desc(NotificationLog.created_at)).limit(SOURCE_CAP))).all()
    out = []
    for m, channel, linked in rows:
        if linked is None:
            last = next((job for at, job, sent_by in about if sent_by == channel and at <= m.created_at), None)
            if m.direction != "in" or last != order.id:
                continue
        out.append((m, channel))
    return out


async def _names(db, org_id: str, rows: dict) -> dict:
    ids = {c.author_id for c in rows["comments"]} | {n.author_id for n in rows["notes"]}
    ids |= {m.author_id for m, _channel in rows["chats"]}
    ids |= {s.changed_by_id for s in rows["logs"]} | {p.received_by_id for p in rows["payments"]}
    for a in rows["audit"]:
        ids.add(a.actor_id)
        for change in (a.diff or {}).values():
            if isinstance(change, dict):
                ids.update(v for v in (change.get("from"), change.get("to")) if isinstance(v, str))
    ids.discard(None)
    if not ids:
        return {}
    found = await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == org_id, Employee.id.in_(ids)))
    return {i: n for i, n in found.all()}


async def _status_names(db, order: Order) -> dict:
    kind = "estimate" if getattr(order, "is_estimate", False) else "work_order"
    rows = (await db.execute(select(OrderStatus.key, OrderStatus.name, OrderStatus.record_type).where(
        OrderStatus.org_id == order.org_id))).all()
    names: dict = {}
    for key, name, record_type in rows:
        if record_type == kind or key not in names:
            names[key] = name
    return names


def _message_of(messages: list, at: datetime) -> Optional[dict]:
    """The message a delivery line is about: the newest one written just before it, used once."""
    found = max((m for m in messages if "_lined" not in m and timedelta(0) <= at - m["_at"] <= _SAME_ACTION),
                key=lambda m: m["_at"], default=None)
    if found is not None:
        found["_lined"] = True
    return found


def _build(order: Order, rows: dict, names: dict, status_names: dict, changes_of_customer: dict,
           customer: Optional[str] = None) -> list:
    """Every entry, with duplicates of one action folded into the row that holds its details."""
    from backend.routers.chats import MOVED_NOTE_LABEL, MOVED_NOTE_PREFIX
    entries: list = []

    def status(key: Optional[str]) -> Optional[str]:
        return (status_names.get(key) or humanize(key).capitalize()) if key else None

    messages_out: list = []
    for c in rows["comments"]:
        who = names.get(c.author_id)
        if c.visible_to_client:
            e = _entry("comment", c.id, "message_out", c.created_at, who=who, by="staff", text=c.body,
                       channel=None, delivery=None)
            messages_out.append(e)
        else:
            e = _entry("comment", c.id, "note", c.created_at, who=who, by="staff", text=c.body,
                       audience="team")
        entries.append(e)

    for n in rows["notes"]:
        moved = not n.author_id and n.id.startswith(MOVED_NOTE_PREFIX)
        entries.append(_entry("note", n.id, "note", n.created_at,
                              who=names.get(n.author_id) or (MOVED_NOTE_LABEL if moved else None),
                              by="staff", text=n.body, audience="team"))

    for m, channel in rows["chats"]:
        if m.direction == "in":
            entries.append(_entry("chat", m.id, "message_in", m.created_at, who=customer,
                                  by="customer", text=m.body, channel=channel))
        else:
            failed = m.status == "failed"
            entries.append(_entry("chat", m.id, "message_out", m.created_at, who=names.get(m.author_id),
                                  by="staff" if m.author_id else "auto", text=m.body, channel=channel,
                                  delivery={"status": "failed" if failed else "sent", "reason": None}))

    opening = None
    changes: list = []
    for s in rows["logs"]:
        if s.from_status is None:
            if opening is None or s.changed_at < opening.changed_at:
                opening = s
            continue
        changes.append(s)
        entries.append(_entry("status", s.id, "status", s.changed_at, who=names.get(s.changed_by_id),
                              by="staff" if s.changed_by_id else "auto", text=(s.note or "").strip() or None,
                              status={"from": s.from_status, "from_name": status(s.from_status),
                                      "to": s.to_status, "to_name": status(s.to_status)}))

    paid: list = []
    for p, taken in as_taken(rows["payments"]):
        paid.append((p, abs(taken)))
        entries.append(_entry("payment", p.id, "refund" if p.kind == "refund" else "payment", p.paid_at,
                              who=names.get(p.received_by_id), by="staff" if p.received_by_id else "auto",
                              text=payment_note(p, rows["reasons"]),
                              amount=abs(taken), method=p.method,
                              prepayment=p.kind == "prepayment", voided=p.voided_at is not None))

    creator = None
    for a in rows["audit"]:
        if a.action == "order.create":
            creator = names.get(a.actor_id) or creator
            continue
        for field, change in (a.diff or {}).items():
            if field not in ("assigned_to_id", "manager_id") or not isinstance(change, dict):
                continue
            entries.append(_entry("audit", f"{a.id}:{field}", "assignment", a.created_at,
                                  who=names.get(a.actor_id), by="staff" if a.actor_id else "auto",
                                  role="technician" if field == "assigned_to_id" else "manager",
                                  person=names.get(change.get("to")),
                                  previous=names.get(change.get("from"))))
    if opening is not None:
        creator = names.get(opening.changed_by_id) or creator

    sends: list = []
    for log, log_body in rows["sent"]:
        delivery = {"status": _SENT_STATES[log.status], "reason": log.error if log.status != "sent" else None}
        match = None
        if log.trigger_event == "comment_added":
            match = next((m for m in messages_out if m["delivery"] is None
                          and timedelta(0) <= log.created_at - m["_at"] <= _SAME_SEND
                          and (log_body or "").startswith(m["text"] or "\0")), None)
        if match is not None:
            match["channel"], match["delivery"] = log.channel, delivery
            continue
        e = _entry("sent", log.id, "notification", log.created_at,
                   text=(log.subject if log.is_html else log_body) or log.subject,
                   label=humanize(log.trigger_event).capitalize() or None,
                   channel=log.channel, delivery=delivery, to=log.recipient)
        sends.append(e)
        entries.append(e)

    created_line = False
    last_note = None
    for item, inline in sorted(rows["feed"], key=lambda r: r[0].created_at):
        at, kind = item.created_at, item.item_type
        body = changes_of_customer.get(item.id) or (item.body or "").strip()
        author = item.author_name if item.author_name and item.author_name != "System" else None
        if kind == "client_message":
            entries.append(_entry("feed", item.id, "message_in", at, who=item.author_name or "Customer",
                                  by="customer", text=body, channel="online"))
        elif kind == "staff_reply":
            entries.append(_entry("feed", item.id, "message_out", at, who=author, by="staff", text=body,
                                  channel=None, delivery=None))
        elif kind == "comment":
            if item.author_id:
                last_note = _entry("feed", item.id, "note", at, who=author, by="staff", text=body,
                                   audience="customer" if item.visibility == "client" else "team",
                                   attachments=[], _author=item.author_id)
                entries.append(last_note)
            else:   # written by the customer's page: an estimate accepted or declined
                entries.append(_entry("feed", item.id, "event", at, who=author, by="customer", text=body))
        elif kind in ("photo", "file", "signature"):
            att = _attachment(item, bool(inline))
            if (kind != "signature" and not body and att and last_note is not None
                    and last_note["_author"] == item.author_id
                    and last_note["audience"] == ("customer" if item.visibility == "client" else "team")
                    and timedelta(0) <= at - last_note["_at"] <= _SAME_NOTE):
                last_note["attachments"].append(att)
                continue
            entries.append(_entry("feed", item.id, "signature" if kind == "signature" else "file", at,
                                  who=author, by="staff" if item.author_id else "auto", text=body or None,
                                  audience="customer" if item.visibility == "client" else "team",
                                  attachments=[att] if att else []))
        else:
            e = _entry("feed", item.id, "event", at, who=author, by="staff" if author else "auto", text=body)
            if body.startswith("Status changed:") and any(_near(s.changed_at, at, _SAME_ACTION) for s in changes):
                continue
            if body == "Work order created":
                created_line = True
                e.update(kind="created", who=creator or author, by="staff" if (creator or author) else "auto")
            elif body.startswith("Message to customer:"):
                msg = _message_of(messages_out, at)
                if msg is not None:
                    if msg["delivery"] is None:
                        note = body.split(":", 1)[1].strip()
                        msg["delivery"] = {"status": "sent" if note.startswith("Sent by") else "not_sent",
                                           "reason": None if note.startswith("Sent by") else note}
                    e["_covered_by"] = msg["id"]
            elif _HANDOFF_LINE.search(body):
                msg = _message_of(messages_out, at)
                if msg is not None:
                    msg["channel"] = "whatsapp" if "WhatsApp" in body else "sms"
                    msg["delivery"] = {"status": "sent", "reason": None, "from_staff_phone": True}
                    e["_covered_by"] = msg["id"]
            elif _SEND_LINE.match(body):
                send = next((s for s in sends if "_labelled" not in s and _near(s["_at"], at, _SAME_SEND)), None)
                if send is not None:
                    send["label"], send["_labelled"] = _before_colon(body), True
                    e["_covered_by"] = send["id"]
            elif _is_payment_line(body):
                row = None if any(w in body for w in _PAYMENT_WARNINGS) else _paid_row(paid, body, at)
                if row is not None:
                    paid.remove(row)        # one sentence per payment
                    continue
                e.update(kind="payment", amount=None, method=None, prepayment=False, voided=False)
            elif body.startswith(_PRICE_LINES):
                e["_needs_prices"] = True
            entries.append(e)

    if not created_line and opening is not None:
        entries.append(_entry("status", opening.id, "created", opening.changed_at, who=creator,
                              by="staff" if creator else "auto", text="Work order created"))
    return entries


def _allowed(entries: list, rights: Rights, mask_money, mask_contact) -> list:
    out = []
    for e in entries:
        kind = e["kind"]
        if kind in ("message_in", "message_out", "notification") and not rights.chats:
            continue
        if kind in ("payment", "refund") and not rights.money:
            continue
        if e.get("_needs_prices") and not rights.prices:
            continue
        out.append(e)
    kept = {e["id"] for e in out}
    shown = []
    for e in out:
        covered = e.get("_covered_by")
        if covered and covered in kept:
            continue
        if not rights.chats and e["by"] != "customer" and _CARRIES_WORDS.search(e.get("text") or ""):
            # The message itself is hidden from this role: say that something was sent, no more.
            e["text"] = _before_colon(e["text"])
        system = e["kind"] == "event" or bool(covered)      # our own sentence, not somebody's words
        for key in ("text", "label"):
            value = e.get(key)
            if value and not rights.money:
                value = _REFUNDED_NOTE.sub("", value)
            if value and not rights.prices:
                value = mask_money(value, system)
            if value and not rights.contact:
                value = mask_contact(value, system)
            if key in e:
                e[key] = value
        if not rights.contact:
            e.pop("to", None)
            delivery = e.get("delivery")
            if delivery and delivery.get("reason"):
                delivery["reason"] = mask_contact(delivery["reason"], True)
        shown.append(e)
    return shown


def _group(e: dict) -> Optional[str]:
    return _GROUP_OF.get(e["kind"])


def _in_group(e: dict, group: str) -> bool:
    if group == "files":
        return bool(e.get("attachments"))
    return _group(e) == group


def _waiting(entries: list, since: Optional[datetime]) -> Optional[dict]:
    """Who the last word is with: the newest message to or from the customer decides. Messages from
    before ``since`` were with the customer this job had earlier."""
    last = next((e for e in entries if e["kind"] in ("message_in", "message_out")
                 and (since is None or e["_at"] > since)), None)
    if last is None:
        return None
    delivery = last.get("delivery") or {}
    undelivered = last["kind"] == "message_out" and delivery.get("status") in ("failed", "skipped", "not_sent")
    return {"on": "us" if last["kind"] == "message_in" or undelivered else "customer",
            "since": last["at"], "text": last["text"], "who": last["who"],
            "direction": "in" if last["kind"] == "message_in" else "out",
            "channel": last.get("channel"), "delivered": not undelivered if last["kind"] == "message_out" else None}


def _public(e: dict) -> dict:
    return {k: v for k, v in e.items() if not k.startswith("_")}


async def _maskers(db, order: Order, rights: Rights, org, client, payments) -> tuple:
    """How this job's text is cleaned for a role: its own amounts, and its customer's own contacts."""
    amounts = [order.total, order.labour_total, order.parts_total, getattr(order, "prepayment_total", 0),
               getattr(order, "deposit_amount", 0), *(p.amount for p in payments)]
    if not rights.prices:
        for unit_price, total, discount in (await db.execute(select(
                OrderLine.unit_price, OrderLine.total, OrderLine.discount).where(OrderLine.order_id == order.id))).all():
            amounts += [unit_price, total, discount]
    return (money_masker(org.currency if org else None, amounts),
            contact_masker([client.phone, client.email] if client else []))


_ROW_KIND = {"client_message": "message_in", "staff_reply": "message_out"}


async def screen(db, viewer, order: Order, rows: list) -> tuple[Rights, dict]:
    """The older job endpoints (timeline, conversation, the job's comments) follow the same rights
    as the activity list. ``rows`` is (id, item type, text, written by a person); the answer keeps
    the ids this role may see, each with its cleaned text."""
    rights = await rights_for(db, viewer)
    if rights.chats and rights.contact and rights.prices and rights.money:
        return rights, {row_id: text for row_id, _kind, text, _person in rows}
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    client = (await db.execute(select(Client).where(
        Client.id == order.client_id, Client.org_id == order.org_id))).scalar_one_or_none() if order.client_id else None
    payments = (await db.execute(select(Payment).where(
        Payment.org_id == order.org_id, Payment.order_id == order.id))).scalars().all()
    entries = []
    for row_id, kind, text, person in rows:
        body = (text or "").strip()
        as_kind = _ROW_KIND.get(kind) or ("note" if person or kind not in ("system", "status") else "event")
        extra = {}
        if as_kind == "event" and _is_payment_line(body):
            as_kind = "payment"
        elif as_kind == "event" and body.startswith(_PRICE_LINES):
            extra["_needs_prices"] = True
        entries.append(_entry("row", row_id, as_kind, order.created_at, text=text, _row=row_id,
                              by="staff" if person else "auto", **extra))
    shown = _allowed(entries, rights, *await _maskers(db, order, rights, org, client, payments))
    return rights, {e["_row"]: e["text"] for e in shown}


async def read(db, viewer, order: Order, *, limit: int = PAGE_DEFAULT, cursor: Optional[str] = None,
               group: Optional[str] = None) -> dict:
    from backend.services.job_customer import _finished, changed_at, feed_texts
    if group and group not in GROUPS:
        raise HTTPException(422, "Unknown activity filter")
    after = decode_cursor(cursor) if cursor else None
    rights = await rights_for(db, viewer)
    rows = await _load(db, order)
    names = await _names(db, order.org_id, rows)
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one_or_none()
    client = None
    if order.client_id:
        client = (await db.execute(select(Client).where(
            Client.id == order.client_id, Client.org_id == order.org_id))).scalar_one_or_none()
    entries = _build(order, rows, names, await _status_names(db, order),
                     await feed_texts(db, order.org_id, [item for item, _ in rows["feed"]]),
                     client.name if client else None)
    entries = _allowed(entries, rights, *await _maskers(db, order, rights, org, client, rows["payments"]))
    entries.sort(key=lambda e: (e["_at"], e["id"]), reverse=True)

    counts = {g: sum(1 for e in entries if _in_group(e, g)) for g in GROUPS}
    waiting = _waiting(entries, await changed_at(db, order.id)) if rights.chats else None
    if waiting:     # nobody waits on a finished job: a last "thank you" needs no answer
        waiting["finished"] = await _finished(db, order)
    listed = [e for e in entries if _in_group(e, group)] if group else entries
    if after is not None:
        listed = [e for e in listed if (e["_at"], e["id"]) < after]
    limit = max(1, min(int(limit), PAGE_MAX))
    page, more = listed[:limit], len(listed) > limit

    channel, channels = None, []
    if client is not None:
        from backend.services.customer_messages import pick_channel, reachable_on
        ways = reachable_on(client)
        # Opted out of both, or nothing on file: no text or email is offered, only the job page.
        channel = await pick_channel(db, order.org_id, client) if ways else None
        channels = [{"channel": ch, "address": to if rights.contact else None} for ch, to in ways]
    return {
        "items": [_public(e) for e in page],
        "next_cursor": encode_cursor(page[-1]["_at"], page[-1]["id"]) if more else None,
        "total": len(entries),
        "counts": counts,
        "waiting": waiting,
        "unread": int(order.client_msg_unread or 0) if rights.chats else 0,
        "customer": None if client is None else {
            "id": client.id, "name": client.name, "first_name": _first_name(client.name), "channel": channel,
            "address": ((client.email if channel == "email" else client.phone) or None)
            if (rights.contact and channel) else None,
            "opted_out": not channels and bool((client.phone or "").strip() or (client.email or "").strip()),
            "channels": channels},      # the ways a message can be sent, for staff who choose one
        "can": {
            "see_messages": rights.chats,
            "message": bool(client is not None and rights.reply
                            and getattr(org, "oe_allow_staff_reply", True) is not False),
            "note": True,
            "mark_read": rights.chats,
        },
    }
