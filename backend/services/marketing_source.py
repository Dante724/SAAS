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

import unicodedata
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

ENTITY = {"client": "Contact", "lead": "Lead", "order": "Order", "sale": "Sale"}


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


def _printable(v: str) -> str:
    """Text without control or format characters (a tag pasted into a link can carry them)."""
    return "".join(ch for ch in v if not unicodedata.category(ch).startswith("C")) if v else v


def clean(values: Optional[dict]) -> dict:
    out = {}
    for k in KEYS:
        v = (values or {}).get(k)
        v = " ".join(_printable(v).split()) if isinstance(v, str) else None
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


# ── P3-07: automatic capture, nobody typing ──────────────────────────────────
# The shop's capture settings, kept in automation_settings under this key (no column needed):
#   show_medium       medium (cpc, email...) is shown on screens only when the shop turns it on
#   kiosk_sources     the four buttons on the self check-in ("How did you hear about us?");
#                     None = the first four of the shop's Lead sources (not Walk-in or Other)
#   tracking_numbers  [{number, source, campaign}]: a call to that number came from that source
SETTINGS_KEY = "marketing"
KIOSK_BUTTONS = 4
MAX_TRACKING_NUMBERS = 50
_NOT_A_BUTTON = {"walkin", "other"}

# Common utm_source spellings -> the starter list's names (routers/directories.DEFAULT_ITEMS).
UTM_ALIASES = {
    "google": "Google search", "googlesearch": "Google search", "googleads": "Google search", "adwords": "Google search",
    "gmb": "Google Maps", "gbp": "Google Maps", "googlemaps": "Google Maps", "maps": "Google Maps",
    "googlebusiness": "Google Maps", "googlebusinessprofile": "Google Maps",
    "fb": "Facebook", "facebook": "Facebook", "meta": "Facebook",
    "ig": "Instagram", "instagram": "Instagram",
    "yelp": "Yelp", "referral": "Referral", "website": "Website", "site": "Website",
}


def _norm(v: Optional[str]) -> str:
    return "".join(ch for ch in (v or "").lower() if ch.isalnum())


async def list_values(db: AsyncSession, org_id: str, key: str) -> list[str]:
    """The shop's active values of a list (lead_source, campaign), in their order."""
    from sqlalchemy import select

    from backend.models import Directory, DirectoryItem
    return list((await db.execute(
        select(DirectoryItem.value).join(Directory, Directory.id == DirectoryItem.directory_id)
        .where(Directory.org_id == org_id, Directory.key == key, DirectoryItem.active == True)  # noqa: E712
        .order_by(DirectoryItem.sort_order, DirectoryItem.value))).scalars().all())


async def settings(db: AsyncSession, org_id: str) -> dict:
    from sqlalchemy import select

    from backend.models import AutomationSetting
    row = (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == SETTINGS_KEY))).scalar_one_or_none()
    cfg = (row.config if row and isinstance(row.config, dict) else {}) or {}
    nums = [n for n in (cfg.get("tracking_numbers") or []) if isinstance(n, dict) and n.get("number")]
    ks = cfg.get("kiosk_sources")
    return {"show_medium": bool(cfg.get("show_medium")),
            "kiosk_sources": [str(x) for x in ks][:KIOSK_BUTTONS] if isinstance(ks, list) else None,
            "tracking_numbers": nums[:MAX_TRACKING_NUMBERS]}


async def rename_in_settings(db: AsyncSession, org_id: str, key: str, old: str, new: str) -> None:
    """A lead source or campaign was renamed (or merged into another): the capture settings follow,
    or new customers would keep getting the old name. The caller commits."""
    from sqlalchemy import select

    from backend.models import AutomationSetting
    row = (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == SETTINGS_KEY))).scalar_one_or_none()
    if row is None or not isinstance(row.config, dict):
        return
    cfg = dict(row.config)
    if key == "lead_source" and isinstance(cfg.get("kiosk_sources"), list):
        cfg["kiosk_sources"] = list(dict.fromkeys(new if v == old else v for v in cfg["kiosk_sources"]))
    field = "source" if key == "lead_source" else "campaign"
    if isinstance(cfg.get("tracking_numbers"), list):
        cfg["tracking_numbers"] = [{**n, field: new} if isinstance(n, dict) and n.get(field) == old else n
                                   for n in cfg["tracking_numbers"]]
    if cfg != row.config:
        row.config = cfg


async def kiosk_options(db: AsyncSession, org_id: str) -> list[str]:
    """The four "How did you hear about us?" buttons: the shop's pick, else the first four of its
    Lead sources other than Walk-in and Other (being at the kiosk already says walk-in)."""
    cfg = await settings(db, org_id)
    if cfg["kiosk_sources"] is not None:
        return cfg["kiosk_sources"]
    from backend.routers.directories import DEFAULT_ITEMS
    values = await list_values(db, org_id, "lead_source") or DEFAULT_ITEMS["lead_source"]   # list not set up yet
    return [v for v in values if _norm(v) not in _NOT_A_BUTTON][:KIOSK_BUTTONS]


def _match(value: str, options: list[str]) -> Optional[str]:
    n = _norm(value)
    return next((o for o in options if _norm(o) == n), None)


async def from_utm(db: AsyncSession, org_id: str, utm_source: Optional[str] = None,
                   utm_campaign: Optional[str] = None, utm_medium: Optional[str] = None) -> dict:
    """utm tags from a booking link or web form -> {source, campaign, medium} in the shop's words.
    "google" / "gmb" / "fb" become the list's "Google search" / "Google Maps" / "Facebook". A source
    neither the list nor the aliases know becomes "Other": anyone can type a link, and the source
    is never overwritten, so a made-up value must not be what sticks. A campaign the shop's Campaigns
    list doesn't have is dropped for the same reason."""
    src = _printable((utm_source or "").strip())
    if not src:
        return clean({})
    sources = await list_values(db, org_id, "lead_source")
    alias = UTM_ALIASES.get(_norm(src))
    source = _match(src, sources) or (alias and (_match(alias, sources) or alias)) or _match("Other", sources) or "Other"
    camp = (utm_campaign or "").strip()
    # a campaign is kept only when it is one of the shop's Campaigns (spelled the list's way)
    campaign = _match(camp, await list_values(db, org_id, "campaign")) if camp else None
    return clean({"source": source, "campaign": campaign, "medium": (utm_medium or "").strip().lower() or None})


async def from_call(db: AsyncSession, org_id: str, to_number: Optional[str]) -> dict:
    """A call to one of the shop's tracking numbers -> that number's source and campaign."""
    from backend.services.call_contacts import same_number
    if not (to_number or "").strip():
        return clean({})
    for n in (await settings(db, org_id))["tracking_numbers"]:
        if same_number(n.get("number"), to_number):
            return clean({"source": n.get("source"), "campaign": n.get("campaign"), "medium": "phone"})
    return clean({})
