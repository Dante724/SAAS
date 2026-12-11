"""P2-14 — "Recently deleted" contacts.

Deleting a contact keeps an encrypted copy of its full row for KEEP_DAYS (models.DeletedRecord):
staff can restore it (Undo on the delete message, or Clients → Recently deleted) and it comes back
with its original id, so whatever still names that id (tags, …) is attached again.

- The copy is JSON encrypted with TOKEN_ENCRYPTION_KEY (services/crypto; dev and tests without a
  key store it as is, the same rule as every other secret at rest).
- The daily retention job (services/retention.purge_all) deletes expired copies.
- A GDPR erase never keeps a copy, and purges any copy of that contact already kept (purge_for).
- Every read and write is pinned to the caller's shop.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.services import crypto

KEEP_DAYS = 30
CLIENT = "client"


def _now() -> datetime:
    return datetime.utcnow()


def _seal(snapshot: dict) -> str:
    return crypto.encrypt(json.dumps(snapshot, default=str))


def _open(payload: str | None) -> dict:
    if not payload:
        return {}
    raw = crypto.decrypt(payload)
    if crypto.is_encrypted(raw):          # no key can open it (rotated away): nothing to show
        return {}
    try:
        out = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def days_left(expires_at: datetime | None, now: datetime | None = None) -> int:
    """Whole days until the copy goes, rounded up (a copy made just now has KEEP_DAYS)."""
    if not expires_at:
        return 0
    secs = (expires_at - (now or _now())).total_seconds()
    return max(0, int(-(-secs // 86400)))


async def keep(db: AsyncSession, *, org_id: str, entity_id: str, snapshot: dict,
               actor_id: str | None, entity_type: str = CLIENT):
    """Keep an encrypted copy of a row about to be deleted. Caller commits, with the delete."""
    from backend.models import DeletedRecord
    now = _now()
    # one copy per record: a newer delete of the same id replaces an older copy
    await purge_for(db, org_id, entity_id, entity_type=entity_type)
    row = DeletedRecord(org_id=org_id, entity_type=entity_type, entity_id=entity_id,
                        payload_enc=_seal(snapshot), deleted_by_id=actor_id,
                        deleted_at=now, expires_at=now + timedelta(days=KEEP_DAYS))
    db.add(row)
    return row


async def live(db: AsyncSession, org_id: str, entity_type: str = CLIENT) -> list:
    """This shop's unexpired copies, newest first (as rows; the payload is still sealed)."""
    from backend.models import DeletedRecord
    return list((await db.execute(select(DeletedRecord).where(
        DeletedRecord.org_id == org_id, DeletedRecord.entity_type == entity_type,
        DeletedRecord.expires_at > _now()).order_by(DeletedRecord.deleted_at.desc()))).scalars().all())


async def find(db: AsyncSession, org_id: str, entity_id: str, entity_type: str = CLIENT):
    """This shop's unexpired copy of one record, or None."""
    from backend.models import DeletedRecord
    return (await db.execute(select(DeletedRecord).where(
        DeletedRecord.org_id == org_id, DeletedRecord.entity_type == entity_type,
        DeletedRecord.entity_id == entity_id, DeletedRecord.expires_at > _now())
        .order_by(DeletedRecord.deleted_at.desc()))).scalars().first()


def snapshot_of(row) -> dict:
    return _open(row.payload_enc)


async def has_copy(db: AsyncSession, org_id: str, entity_id: str, entity_type: str = CLIENT) -> bool:
    """Any copy at all (expired or not) of this record in this shop."""
    from backend.models import DeletedRecord
    return (await db.execute(select(DeletedRecord.id).where(
        DeletedRecord.org_id == org_id, DeletedRecord.entity_type == entity_type,
        DeletedRecord.entity_id == entity_id).limit(1))).scalar_one_or_none() is not None


async def purge_for(db: AsyncSession, org_id: str, entity_id: str, entity_type: str = CLIENT) -> int:
    """Delete every copy of one record in this shop (GDPR erase; a restore). Caller commits."""
    from backend.models import DeletedRecord
    res = await db.execute(delete(DeletedRecord).where(
        DeletedRecord.org_id == org_id, DeletedRecord.entity_type == entity_type,
        DeletedRecord.entity_id == entity_id).execution_options(synchronize_session=False))
    return res.rowcount or 0


async def purge_expired(db: AsyncSession, now: datetime | None = None) -> int:
    """The retention job (no signed-in shop, so every shop's rows): delete copies older than
    KEEP_DAYS, and the tags still naming those contacts (they can't come back any more). Caller
    commits."""
    from backend.models import DeletedRecord, Taggable
    now = now or _now()
    gone = (await db.execute(select(DeletedRecord.org_id, DeletedRecord.entity_id).where(
        DeletedRecord.expires_at <= now, DeletedRecord.entity_type == CLIENT))).all()
    n = (await db.execute(delete(DeletedRecord).where(DeletedRecord.expires_at <= now)
                          .execution_options(synchronize_session=False))).rowcount or 0
    from backend.models import Client
    for org_id, cid in gone:
        still = (await db.execute(select(Client.id).where(Client.id == cid))).scalar_one_or_none()
        if still is None:      # never restored: its tags are orphans now
            await db.execute(delete(Taggable).where(
                Taggable.org_id == org_id, Taggable.entity_type == "contact", Taggable.entity_id == cid)
                .execution_options(synchronize_session=False))
    return n
