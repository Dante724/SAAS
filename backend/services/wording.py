"""Plain words for text people read (owner rules): no raw keys such as `credit_note` or
`in_transit`, "work order" not "ticket", "Labor" for US shops and "Labour" everywhere else."""
from datetime import datetime
from typing import Optional


def labor_word(country: Optional[str], lower: bool = False) -> str:
    """"Labor" for a US shop, "Labour" everywhere else (shop country = Organisation.country)."""
    word = "Labor" if (country or "").upper() == "US" else "Labour"
    return word.lower() if lower else word


async def shop_labor_word(db, org_id: str, lower: bool = False) -> str:
    """labor_word for this shop's country."""
    from sqlalchemy import select

    from backend.models import Organisation
    country = (await db.execute(select(Organisation.country).where(Organisation.id == org_id))).scalar_one_or_none()
    return labor_word(country, lower=lower)


def humanize(key: Optional[str]) -> str:
    """A raw key as words: "in_transit" -> "in transit"."""
    return (key or "").replace("_", " ").strip()


DOC_NAMES = {
    "order": "work order", "estimate": "estimate", "invoice": "invoice", "inquiry": "inquiry",
    "sale": "sale", "po": "purchase order", "transfer": "transfer", "credit_note": "credit note",
    "purchase_return": "purchase return", "write_off": "write-off", "posting": "posting",
}


def doc_name(doc_type: Optional[str]) -> str:
    """The plain name of a numbered document type: "po" -> "purchase order"."""
    return DOC_NAMES.get(doc_type or "", humanize(doc_type))


CHANNEL_CONTACT = {"email": "email address", "sms": "phone number", "whatsapp": "WhatsApp number"}


def channel_contact(channel: Optional[str]) -> str:
    """What a customer needs on file for a channel: "sms" -> "phone number"."""
    return CHANNEL_CONTACT.get(channel or "", humanize(channel))


async def order_status_name(db, org_id: str, key: Optional[str], record_type: Optional[str] = None) -> str:
    """The shop's display name for an order status key, or the key as words when there is none."""
    if not key:
        return ""
    from sqlalchemy import select

    from backend.models import OrderStatus
    q = select(OrderStatus.name).where(OrderStatus.org_id == org_id, OrderStatus.key == key)
    if record_type:
        q = q.where(OrderStatus.record_type == record_type)
    name = (await db.execute(q.order_by(OrderStatus.active.desc(), OrderStatus.sort_order).limit(1))).scalar()
    return name or humanize(key)


# ── time-entry history (GET /timeclock/entries/{id}/audit) ───────────────────────────────────────
_FIELD_WORDS = {"started_at": "start", "ended_at": "end", "category": "type", "billable": "billable",
                "note": "note"}
_ACTION_WORDS = {"void": "Voided", "approve": "Approved", "reopen": "Reopened", "unapprove": "Approval undone",
                 "resolve_dispute": "Dispute resolved", "confirm": "Confirmed"}


def _when(value: str) -> Optional[str]:
    try:
        dt = datetime.fromisoformat(value.strip())
    except (TypeError, ValueError):
        return None
    return f"{dt.day} {dt.strftime('%b')}, {dt.strftime('%H:%M')}"


def _value(value: Optional[str]) -> str:
    if value is None or value == "":
        return "nothing"
    if value in ("True", "False"):
        return "yes" if value == "True" else "no"
    when = _when(value)
    if when:
        return when
    return humanize(value) if "_" in value and " " not in value else value   # a key, not a note


def time_entry_audit_text(action: Optional[str], field: Optional[str], old: Optional[str],
                          new: Optional[str]) -> str:
    """One plain line for a time-entry history row: "Confirmed", "Changed start from 1 Sep, 09:00
    to 1 Sep, 09:30"… The stored values are str() of what changed (bools, datetimes, keys)."""
    if field == "needs_review":
        return "Marked for review" if new == "True" else "Confirmed"
    if field == "duration_sec":
        mins = [round(int(v or 0) / 60) for v in (old, new)]
        return f"Shared time changed from {mins[0]} min to {mins[1]} min"
    if action == "create":
        if new and "→" in new:
            start, end = (_when(p) or p for p in new.split("→", 1))
            return f"Added ({start} to {end})"
        return "Added"
    if action == "dispute":
        note = (new or "").strip()
        return f"Disputed: {note}" if note and note not in ("disputed", "True") else "Disputed"
    if action in _ACTION_WORDS:
        return _ACTION_WORDS[action]
    if field in _FIELD_WORDS:
        label = _FIELD_WORDS[field]
        if old in (None, ""):
            return f"Set {label} to {_value(new)}"
        if new in (None, ""):
            return f"Cleared {label}"
        return f"Changed {label} from {_value(old)} to {_value(new)}"
    words = humanize(action) or "Changed"
    return words[:1].upper() + words[1:]
