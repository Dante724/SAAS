"""Marketing source (P3-06): where a customer came from, on inquiries, clients, jobs and sales.

A source is three values: `source` (a value from the shop's "Lead sources" list), `campaign` (from
its "Campaigns" list) and `medium` (cpc, email... from tracked links; shown only when the shop turns
it on). They travel together.

Rules (owner decision D21):
- Copied forward at each step: inquiry -> client -> job -> sale (`carry`). A new job or sale takes
  its client's source automatically (db/marketing_carry); converting an inquiry gives the client and
  the job the inquiry's source (services/leads.convert_lead, F23).
- NEVER overwritten automatically once recorded: `carry` only fills an empty source. The one top-up
  is a campaign/medium for the SAME source that had none.
- Staff can correct it (`correct`): needs the "Create tickets" right, and every correction is written
  to the activity log (action "marketing_source.corrected", before and after).
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

KEYS = ("source", "campaign", "medium")
_LIMITS = {"source": 100, "campaign": 120, "medium": 60}

# The inquiry / chat CHANNEL that also says where the customer came from. The rest (call, phone,
# walk-in, text, email, API, appointment...) say how they reached the shop, not how they heard of
# it: those go to Client.created_from and never into a source, where they would lock out the real
# one (a source is never overwritten).
CHANNEL_SOURCE = {"instagram": "Instagram", "facebook": "Facebook", "web": "Website"}
# Channel codes older versions wrote into clients.source (mk01 moves them to created_from).
CHANNEL_CODES = ("call", "appointment", "phone", "walk_in", "whatsapp", "sms", "email", "api", "other",
                 "telegram", "instagram", "facebook", "web")

ENTITY = {"client": "Client", "lead": "Lead", "order": "Order", "sale": "Sale"}


def columns(obj) -> tuple[str, str, str]:
    """The (source, campaign, medium) attribute names on this record. An inquiry's `source` is its
    channel, so its marketing source has its own column."""
    from backend.models import Lead
    return ("marketing_source", "campaign", "medium") if isinstance(obj, Lead) else KEYS


def read(obj) -> dict:
    """{source, campaign, medium} of a record (None when empty)."""
    if obj is None:
        return {k: None for k in KEYS}
    return {k: (getattr(obj, c, None) or None) for k, c in zip(KEYS, columns(obj))}


def clean(values: Optional[dict]) -> dict:
    out = {}
    for k in KEYS:
        v = (values or {}).get(k)
        v = v.strip() if isinstance(v, str) else None
        out[k] = v[:_LIMITS[k]] if v else None
    if not out["source"]:   # a campaign or medium without a source says nothing about where from
        out["campaign"] = out["medium"] = None
    return out


def carry(values, target) -> bool:
    """Copy a source onto `target` without overwriting. `values` is a record or a dict. Returns
    True when something was written.

    - target has no source: it takes all three values;
    - target has the SAME source: an empty campaign / medium is filled in;
    - otherwise nothing changes (the first recorded source stays)."""
    vals = clean(values if isinstance(values, dict) else read(values))
    if not vals["source"] or target is None:
        return False
    cur = read(target)
    names = dict(zip(KEYS, columns(target)))
    changed = False
    if not cur["source"]:
        for k in KEYS:
            if vals[k]:
                setattr(target, names[k], vals[k])
                changed = True
        return changed
    if cur["source"].strip().lower() != vals["source"].lower():
        return False
    for k in ("campaign", "medium"):
        if not cur[k] and vals[k]:
            setattr(target, names[k], vals[k])
            changed = True
    return changed


def for_channel(channel: Optional[str]) -> Optional[str]:
    return CHANNEL_SOURCE.get(channel or "")


def describe(values: dict) -> str:
    v = clean(values)
    return " · ".join(x for x in (v["source"], v["campaign"]) if x) or "Not recorded"


async def correct(db: AsyncSession, actor, target, entity: str, values: dict, *, reason: Optional[str] = None) -> dict:
    """A person changes the source on purpose. Checks the "Create tickets" right, writes the new
    values and one activity-log row with before and after. The caller commits. Returns the new values."""
    from backend.services.audit import record
    from backend.services.auth import assert_perm
    await assert_perm(db, actor, "can_create_tickets")
    new = clean(values)
    before = read(target)
    if new == before:
        return before
    for k, c in zip(KEYS, columns(target)):
        setattr(target, c, new[k])
    await record(db, org_id=actor.org_id, actor_id=actor.id, action="marketing_source.corrected",
                 entity_type=entity, entity_id=target.id,
                 diff={"before": before, "after": new,
                       "summary": f"Source changed from {describe(before)} to {describe(new)}"},
                 reason=reason)
    return new


def bad_entity(entity: str) -> HTTPException:
    return HTTPException(404, f"Unknown record type: {entity}")
