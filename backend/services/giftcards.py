"""Gift-card codes (security fix wave, PR C1; logic F6).

A code is a bearer token: whoever holds it can spend the card. So it is never stored in plain:

- `code_hash`: sha256 of "<org_id>:<canonical code>", the one indexed column a till looks a card up
  by. Redeeming is the same single lookup as before, so it isn't slower. Postgres computes the same
  hash in SQL (the fill_line_role trigger, migration c1a3).
- `code_last4`: what staff see, as "GC-…1A2B".
- `code_enc`: an encrypted copy (services/crypto, TOKEN_ENCRYPTION_KEY) for the owner's export.

New codes are "GC-XXXX-XXXX-XXXX-XXXX" in Crockford base32: 80 random bits. Old 6-hex codes keep
working (owner call C8: replacing them comes later). A customer may type a code in any case, with or
without dashes or spaces.

Guessing is slowed down: a lookup that misses with a full-format code counts towards a limit per
person and per shop. A half-typed code never counts, so typing into the till's field can't trip it.
"""
from __future__ import annotations

import hashlib
import re
import secrets

from fastapi import HTTPException
from sqlalchemy import select

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_NEW = re.compile(r"^GC[0-9A-HJKMNP-TV-Z]{16}$")
_LEGACY = re.compile(r"^GC-?[0-9A-F]{6}$")     # as printed: no dash inside (so a new code half-typed isn't one)
MISS_LIMIT, MISS_ORG_LIMIT, MISS_WINDOW = 10, 30, 600
MISS_MESSAGE = "That gift card code isn't right. Check it, or wait 10 minutes after too many tries."


def canon(code: str | None) -> str:
    """The code as the hash sees it: upper case, no spaces or dashes."""
    return re.sub(r"[\s-]", "", (code or "").upper())


def well_formed(code: str | None) -> bool:
    """A complete code (new or legacy format): only these count towards the guessing limit."""
    c = canon(code)
    return bool(_NEW.match(c) or _LEGACY.match(re.sub(r"\s", "", (code or "").upper())))


def code_hash(org_id: str, code: str) -> str:
    return hashlib.sha256(f"{org_id}:{canon(code)}".encode()).hexdigest()


def masked_code(last4: str | None) -> str:
    return "GC-…" + (last4 or "????")


def masked(g) -> str:
    return masked_code(getattr(g, "code_last4", None))


def new_code() -> str:
    """GC-XXXX-XXXX-XXXX-XXXX: 80 random bits in Crockford base32."""
    n = int.from_bytes(secrets.token_bytes(10), "big")
    chars = "".join(CROCKFORD[(n >> (5 * i)) & 31] for i in range(16))
    return "GC-" + "-".join(chars[i:i + 4] for i in range(0, 16, 4))


def seal(g, code: str) -> None:
    """Store a plain code on a card as hash + last 4 + encrypted copy, and forget it."""
    from backend.services import crypto
    c = canon(code)
    g.code_hash = code_hash(g.org_id, c)
    g.code_last4 = c[-4:]
    g.code_enc = crypto.encrypt(code.strip().upper())
    g.code = None


async def _limited(bucket: str, key: str, limit: int) -> bool:
    """Is (bucket, key) already at its limit? Reads without counting."""
    from backend.services import ratelimit
    return await ratelimit.apeek(bucket, key, limit, MISS_WINDOW)


async def find(db, org_id: str, code: str | None, *, actor_id: str | None = None, lock: bool = False):
    """The card for a code a person typed, or None. One indexed lookup by hash. A miss with a
    full-format code counts towards the guessing limit (per person and per shop); once over it,
    every full-format lookup is refused with 429 for 10 minutes. Partial input never counts."""
    from backend.models import GiftCard
    from backend.services import ratelimit
    full = well_formed(code)
    who = actor_id or "anon"
    if full and (await _limited("gc_miss", who, MISS_LIMIT) or await _limited("gc_miss_org", org_id, MISS_ORG_LIMIT)):
        raise HTTPException(429, MISS_MESSAGE)
    if not canon(code):
        return None
    q = select(GiftCard).where(GiftCard.org_id == org_id, GiftCard.code_hash == code_hash(org_id, code))
    g = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if g is None and full:
        try:
            await ratelimit.aenforce("gc_miss", who, MISS_LIMIT, MISS_WINDOW)
            await ratelimit.aenforce("gc_miss_org", org_id, MISS_ORG_LIMIT, MISS_WINDOW)
        except HTTPException:
            raise HTTPException(429, MISS_MESSAGE)
    return g


def ser(g) -> dict:
    """A card as staff see it: the code masked."""
    return {"id": g.id, "code": masked(g), "code_last4": g.code_last4, "initial_value": g.initial_value,
            "balance": g.balance, "client_id": g.client_id, "active": g.active,
            "expires_at": g.expires_at.isoformat() if g.expires_at else None}
