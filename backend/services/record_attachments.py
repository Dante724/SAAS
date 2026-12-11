"""P2-09: files attached to money records: transactions and expenses (receipts, supplier bills).

record_attachments is the single source of scope for these files:
- a file is uploaded inline with the attach request (`add`) and the row names the record it was
  uploaded for. No request takes an existing blob id, so nobody can pull another file in.
- /api/media/{id} asks `guard_open` first. A file listed here opens only for finance viewers
  ("Use finance") who can see the record itself, loaded through the signed-in shop's session
  (cashbox scope for a transaction, location scope for an expense). Anything that goes wrong on the
  way refuses (fail closed). media_blobs is not changed.
- At most MAX_FILES files per record, counted under a lock on the record's row, so two uploads at
  once can't make it eleven. Each file at most MAX_FILE_BYTES; photos are shrunk by the shared image
  pipeline (services/media.store).
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import func, select, update

from backend.models import Employee, Expense, MediaBlob, RecordAttachment, Transaction

log = logging.getLogger("tekly.attachments")

RECORD_TYPES = {"transaction": Transaction, "expense": Expense}
MAX_FILES = 10
MAX_FILE_BYTES = 10 * 1024 * 1024
FINANCE_RIGHT = "can_view_finance"

FULL = f"This record already has {MAX_FILES} files. Remove one to add another."
NOT_FOUND = "Record not found"
FINANCE_ONLY = 'Receipts and bills on money records open only for people with the "Use finance" right.'


def too_big_message() -> str:
    return f"That file is over the {MAX_FILE_BYTES // (1024 * 1024)} MB limit. Try a smaller file."


def model_for(record_type: str):
    m = RECORD_TYPES.get(record_type)
    if m is None:
        raise HTTPException(404, NOT_FOUND)
    return m


async def load_parent(db, current, record_type: str, record_id: str):
    """The record, read through the signed-in shop's session (tenant read guard) and its own org
    filter, then the viewer's cashbox / location scope. 404 when it isn't this shop's."""
    from backend.services import scoping
    m = model_for(record_type)
    rec = (await db.execute(select(m).where(m.id == record_id, m.org_id == current.org_id))).scalar_one_or_none()
    if rec is None:
        raise HTTPException(404, NOT_FOUND)
    if record_type == "transaction":
        scoping.assert_account_allowed(db, rec.account_id)
    elif rec.location_id:
        from backend.services.auth import check_location_access
        await check_location_access(db, current, rec.location_id)
    return rec


async def _lock_parent(db, record_type: str, rec) -> None:
    """Hold the record's row until commit: a row lock on Postgres, the write lock on SQLite."""
    m = model_for(record_type)
    await db.execute(update(m).where(m.id == rec.id, m.org_id == rec.org_id).values(id=m.id)
                     .execution_options(synchronize_session=False))


async def add(db, current, record_type: str, rec, data: str, *, name: Optional[str] = None,
              mime: Optional[str] = None) -> RecordAttachment:
    """Store `data` (data URL or base64) and attach it to `rec`. Caller checked the right and commits."""
    from backend.services import media
    if not data:
        raise HTTPException(400, "Choose a file to attach")
    if media.payload_bytes(data) > MAX_FILE_BYTES:
        raise HTTPException(413, too_big_message())
    await _lock_parent(db, record_type, rec)
    n = (await db.execute(select(func.count()).select_from(RecordAttachment).where(
        RecordAttachment.org_id == current.org_id, RecordAttachment.record_type == record_type,
        RecordAttachment.record_id == rec.id))).scalar_one()
    if n >= MAX_FILES:
        raise HTTPException(409, FULL)
    try:
        blob = await media.store(db, current.org_id, data, name=(name or None) and name[:300],
                                 mime=(mime or None) and mime[:100])
    except media.MediaTooLarge:
        raise HTTPException(413, too_big_message())
    if blob.size_bytes > MAX_FILE_BYTES:
        raise HTTPException(413, too_big_message())
    row = RecordAttachment(org_id=current.org_id, record_type=record_type, record_id=rec.id, blob_id=blob.id,
                           created_by_id=getattr(current, "id", None))
    db.add(row)
    await db.flush()
    await _log(db, current, "finance.attachment_added", row, blob.name)
    return row


async def get(db, current, attachment_id: str) -> RecordAttachment:
    row = (await db.execute(select(RecordAttachment).where(
        RecordAttachment.id == attachment_id, RecordAttachment.org_id == current.org_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "File not found")
    return row


async def _log(db, current, action: str, row: RecordAttachment, name: Optional[str]) -> None:
    """A receipt is evidence for the books: adding or removing one is kept in the audit log."""
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action=action,
                       entity_type=row.record_type, entity_id=row.record_id,
                       diff={"name": name, "blob_id": row.blob_id})


async def remove(db, current, row: RecordAttachment) -> None:
    """Take the file off the record and destroy its bytes (the blob row goes with it)."""
    from backend.services import media
    blob = (await db.execute(select(MediaBlob).where(
        MediaBlob.id == row.blob_id, MediaBlob.org_id == current.org_id))).scalar_one_or_none()
    await _log(db, current, "finance.attachment_removed", row, blob.name if blob else None)
    await db.delete(row)
    await db.flush()
    if blob is not None:
        await media.erase(db, [blob])
        await db.delete(blob)


def _ser(a: RecordAttachment, blob: Optional[MediaBlob], who: Optional[str]) -> dict:
    return {"id": a.id, "url": f"/api/media/{a.blob_id}", "name": blob.name if blob else None,
            "mime": blob.mime if blob else None, "size_bytes": blob.size_bytes if blob else 0,
            "created_at": a.created_at.isoformat() if a.created_at else None, "by": who}


async def serialize_for(db, current, record_type: str, record_id: str) -> list[dict]:
    """The record's files for a finance viewer; nothing at all for anyone else."""
    from backend.services.auth import has_perm
    if not await has_perm(db, current, FINANCE_RIGHT):
        return []
    rows = (await db.execute(select(RecordAttachment, MediaBlob, Employee.name)
                             .join(MediaBlob, MediaBlob.id == RecordAttachment.blob_id)
                             .outerjoin(Employee, Employee.id == RecordAttachment.created_by_id).where(
        RecordAttachment.org_id == current.org_id, RecordAttachment.record_type == record_type,
        RecordAttachment.record_id == record_id).order_by(RecordAttachment.created_at, RecordAttachment.id))).all()
    return [_ser(a, b, who) for a, b, who in rows]


async def counts(db, org_id: str, record_type: str, ids: Iterable[str]) -> dict[str, int]:
    ids = sorted(set(ids))
    if not ids:
        return {}
    return {rid: n for rid, n in (await db.execute(select(RecordAttachment.record_id, func.count()).where(
        RecordAttachment.org_id == org_id, RecordAttachment.record_type == record_type,
        RecordAttachment.record_id.in_(ids)).group_by(RecordAttachment.record_id))).all()}


def has_attachment(record_type: str, id_col):
    """SQL: the record (by `id_col`) has at least one file."""
    return select(RecordAttachment.id).where(
        RecordAttachment.record_type == record_type, RecordAttachment.record_id == id_col).exists()


async def guard_open(db, current, blob: MediaBlob) -> bool:
    """For /api/media/{id}: True when the file belongs to a money record and this viewer may open it;
    raises 403/404 when it belongs to one and they may not; False when it isn't a record attachment
    (the caller's other rules apply). Any error on the way refuses: fail closed."""
    from backend.services import scoping
    from backend.services.auth import has_perm
    try:
        row = (await db.execute(select(RecordAttachment).where(
            RecordAttachment.blob_id == blob.id))).scalar_one_or_none()
    except Exception:  # noqa: BLE001 — can't tell what the file is: refuse
        log.exception("record attachment lookup failed for blob %s", blob.id)
        raise scoping.forbid(FINANCE_ONLY)
    if row is None:
        return False
    try:
        if row.org_id != current.org_id or row.org_id != blob.org_id:
            raise HTTPException(404, "Media not found")
        if not await has_perm(db, current, FINANCE_RIGHT):
            raise scoping.forbid(FINANCE_ONLY)
        await load_parent(db, current, row.record_type, row.record_id)   # gone, or out of scope: refused
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(404, "Media not found")
        raise
    except Exception:  # noqa: BLE001
        log.exception("record attachment check failed for blob %s", blob.id)
        raise scoping.forbid(FINANCE_ONLY)
    return True
