"""B3 — media serving + storage status.

Streams a blob from whichever backend holds its bytes, so the client always uses
one stable URL (`/api/media/{id}`) regardless of db/local/s3.
"""

from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, MediaBlob
from backend.services.auth import get_current_employee, require_perm
from backend.services.dates import now_utc
from backend.services.media import REF_PREFIX, active_backend, backfill, decode, load, load_value, store

router = APIRouter(prefix="/api/media", tags=["media"])

PUBLIC_MEDIA_ITEMS = ("photo", "signature", "file")


@router.get("/status")
async def storage_status(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Current backend + how much media is offloaded vs still inline in the DB."""
    total, inline_bytes = (await db.execute(select(
        func.count(MediaBlob.id),
        func.coalesce(func.sum(MediaBlob.size_bytes), 0),
    ).where(MediaBlob.org_id == current.org_id))).one()
    offloaded = (await db.execute(select(func.count(MediaBlob.id)).where(
        MediaBlob.org_id == current.org_id, MediaBlob.backend != "db"))).scalar_one()
    return {"backend": active_backend(), "blobs": total,
            "offloaded_blobs": offloaded, "tracked_bytes": int(inline_bytes)}


@router.post("", status_code=201)
async def upload_media(
    payload: dict,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Generic upload → returns a blob id + stable URL. Body: {data, name?, mime?}."""
    data = payload.get("data")
    if not data:
        raise HTTPException(400, "data (base64 or data URL) is required")
    try:
        blob = await store(db, current.org_id, data,
                           name=payload.get("name"), mime=payload.get("mime"))
    except ValueError as e:   # Build 144cq: oversize upload
        raise HTTPException(413, str(e))
    await db.commit()
    return {"id": blob.id, "url": f"/api/media/{blob.id}", "backend": blob.backend,
            "size_bytes": blob.size_bytes}


@router.get("/{blob_id}")
async def get_media(
    blob_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    blob = (await db.execute(select(MediaBlob).where(
        MediaBlob.id == blob_id, MediaBlob.org_id == current.org_id))).scalar_one_or_none()
    if not blob:
        raise HTTPException(404, "Media not found")
    await _assert_may_open(db, current, blob)
    raw, mime = await load(blob)
    kw = safe_media_response(raw, mime, blob.name)
    # A blob's bytes never change under its id (PERF-02): let the signed-in browser keep it for
    # a short while instead of re-downloading every thumbnail. Never a shared cache.
    kw["headers"]["Cache-Control"] = MEDIA_CACHE
    return Response(content=raw, **kw)


async def _assert_may_open(db: AsyncSession, current: Employee, blob: MediaBlob) -> None:
    """PR E (isolation L1): a file attached to a job or a customer opens only for people who can see
    that job or customer. One primary-key read at most.

    F21: a file tied to neither is no longer shop-wide by default. `_unbound_kind` names it and each
    kind has its own rule; a kind nobody recognises opens for the shop owner only (fail closed).

    P2-09: a file attached to a money record (record_attachments) is checked first, by that row
    alone: finance viewers who can see the record. Refused on any doubt (services.record_attachments)."""
    from backend.services import record_attachments, scoping
    if await record_attachments.guard_open(db, current, blob):
        return
    if not (blob.order_id or blob.client_id):
        return await _assert_may_open_unbound(db, current, blob)
    scope = await scoping.scope_for(db, current)
    if scope.full:
        return
    from backend.models import Client, Order
    if blob.order_id:
        o = await db.get(Order, blob.order_id)
        ok = o is None or scoping.order_visible(scope, o)
    else:
        c = await db.get(Client, blob.client_id)
        ok = c is None or scoping.client_visible(scope, c)
    if not ok:
        raise scoping.forbid(scoping.OUT_OF_SCOPE_MEDIA)


# F21: a generic upload (POST /api/media) is unbound until the job or checklist it was picked for
# is saved; the uploader's preview reads it back meanwhile. Within this window an unreferenced
# file is that pending upload. Older and still unreferenced, it is an orphan: owner only.
PENDING_UPLOAD_WINDOW = timedelta(hours=24)
OPEN_KINDS = ("logo", "product_image", "employee_photo", "pending_upload")     # shop-wide, as before F21
NOT_YOURS_MEDIA = "Only the shop owner can open this file."
PO_FILE_MEDIA = ("This is a supplier's invoice, which shows purchase prices. It needs the "
                 "\"View the purchase price\" right.")


async def _unbound_kind(db: AsyncSession, blob: MediaBlob) -> tuple[str, Optional[str]]:
    """What a file with no job or customer is, from the records that point at it: (kind, record id).
    Checked most sensitive first. Every writer of unbound files is listed here (F21 survey):
    PO supplier invoices (inventory.py), inquiry timeline files (feed.py), product images and the
    shop logo (an id or /api/media URL in their columns), generic uploads (POST /api/media)."""
    from backend.models import EventFeedItem, Organisation, Part, PurchaseOrder
    url, ref = f"/api/media/{blob.id}", f"{REF_PREFIX}{blob.id}"
    po = (await db.execute(select(PurchaseOrder.id).where(
        PurchaseOrder.org_id == blob.org_id, PurchaseOrder.supplier_invoice_blob_id == blob.id)
        .limit(1))).scalar_one_or_none()
    if po:
        return "po_invoice", po
    lead = (await db.execute(select(EventFeedItem.entity_id).where(
        EventFeedItem.org_id == blob.org_id, EventFeedItem.media_blob_id == blob.id,
        EventFeedItem.entity_type == "lead").limit(1))).scalar_one_or_none()
    if lead:
        return "lead_file", lead
    if (await db.execute(select(Organisation.id).where(
            Organisation.id == blob.org_id, Organisation.logo_data.in_((url, ref))))).scalar_one_or_none():
        return "logo", None
    # ph01: a person's own photo, which every teammate sees in the person circles.
    if (await db.execute(select(Employee.id).where(
            Employee.org_id == blob.org_id, Employee.avatar_blob_id == blob.id).limit(1))).scalar_one_or_none():
        return "employee_photo", None
    # N1: the indexed blob id first. Only a file it misses reads image_data (an unindexed text
    # column holding photos), and a migration moved old /api/media links into the blob id.
    part = (await db.execute(select(Part.id).where(
        Part.org_id == blob.org_id, Part.image_blob_id == blob.id).limit(1))).scalar_one_or_none()
    if not part:
        part = (await db.execute(select(Part.id).where(
            Part.org_id == blob.org_id, Part.image_data.in_((url, ref))).limit(1))).scalar_one_or_none()
    if part:
        return "product_image", part
    if blob.created_at and blob.created_at >= now_utc() - PENDING_UPLOAD_WINDOW:
        return "pending_upload", None
    return "unknown", None


async def _assert_may_open_unbound(db: AsyncSession, current: Employee, blob: MediaBlob) -> None:
    from backend.services import scoping
    from backend.services.auth import has_perm, is_shop_owner
    kind, rec = await _unbound_kind(db, blob)
    if kind in OPEN_KINDS:
        return
    if kind == "po_invoice":
        if not await has_perm(db, current, "can_view_purchase_price"):
            raise scoping.forbid(PO_FILE_MEDIA)
        from backend.models import PurchaseOrder
        from backend.services import stock_places
        await stock_places.require(db, current, (await db.execute(select(PurchaseOrder.location_id).where(
            PurchaseOrder.id == rec))).scalar())
        return
    if kind == "lead_file":
        from backend.routers.feed import _verify_entity
        await _verify_entity(db, current.org_id, "lead", rec, current)   # the feed route's own check
        return
    if not await is_shop_owner(db, current):
        raise scoping.forbid(NOT_YOURS_MEDIA)


# N-8: short, so media that is erased (GDPR, retention), hidden from the customer, or left on a
# shared terminal after logout drops out of the browser's cache within a minute (it was an hour).
MEDIA_CACHE = "private, max-age=60"


# ── Customer-facing media (PERF-01) ─────────────────────────────────────────────────────────
# The track page and the portal's job view used to carry every photo inline as base64 in a JSON
# polled every 20 s. They now carry these URLs. The link's own token is the key: the job behind
# it must own the item, and the item must be one the customer is shown. Nothing else opens.

async def _feed_media(db: AsyncSession, order, item_id: str) -> Response:
    from backend.models import EventFeedItem
    it = (await db.execute(select(EventFeedItem).where(
        EventFeedItem.id == item_id,
        EventFeedItem.org_id == order.org_id,
        EventFeedItem.entity_type == "order",
        EventFeedItem.entity_id == order.id,
        EventFeedItem.visibility == "client",
        EventFeedItem.item_type.in_(PUBLIC_MEDIA_ITEMS)))).scalar_one_or_none()
    from backend.services.job_customer import changed_at
    since = await changed_at(db, order.id) if it else None
    if not it or (since and it.created_at <= since):    # an earlier customer's photo or signature
        raise HTTPException(404, "Media not found")
    if it.media_blob_id:
        blob = (await db.execute(select(MediaBlob).where(
            MediaBlob.id == it.media_blob_id, MediaBlob.org_id == order.org_id))).scalar_one_or_none()
        if not blob:
            raise HTTPException(404, "Media not found")
        raw, mime = await load(blob)
        mime = it.media_mime or mime
    elif it.media_data:
        raw, sniffed = await decode(it.media_data)
        mime = it.media_mime or sniffed or "application/octet-stream"
    else:
        raise HTTPException(404, "Media not found")
    return _public_media(raw, mime, it.media_name)


async def _rec_media(db: AsyncSession, order, rec_id: str) -> Response:
    from backend.models import Recommendation
    from backend.routers.public import _recommend_enabled
    r = (await db.execute(select(Recommendation).where(
        Recommendation.id == rec_id,
        Recommendation.org_id == order.org_id,
        Recommendation.order_id == order.id,
        Recommendation.status.in_(("sent", "approved", "declined"))))).scalar_one_or_none()
    if not r or not r.media_data or not await _recommend_enabled(db, order.org_id):
        raise HTTPException(404, "Media not found")
    got = await load_value(db, order.org_id, r.media_data)     # "media:<id>" or legacy inline
    if not got:
        raise HTTPException(404, "Media not found")
    raw, sniffed = got
    return _public_media(raw, sniffed or "application/octet-stream", None)


def _public_media(raw: bytes, mime: str, name) -> Response:
    kw = safe_media_response(raw, mime, name)
    kw["headers"]["Cache-Control"] = MEDIA_CACHE
    kw["headers"]["Referrer-Policy"] = "no-referrer"     # the token is in this URL
    kw["headers"]["X-Robots-Tag"] = "noindex"
    return Response(content=raw, **kw)


async def _track_order(db: AsyncSession, token: str):
    from backend.routers.public import _load
    return await _load(db, token)


async def _portal_order(db: AsyncSession, ptoken: str, order_id: str):
    from backend.models import Order
    from backend.routers.public import _client_by_portal
    client = await _client_by_portal(db, ptoken)
    order = (await db.execute(select(Order).where(
        Order.id == order_id, Order.client_id == client.id,
        Order.org_id == client.org_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Media not found")
    return order


@router.get("/track/{token}/feed/{item_id}")
async def track_feed_media(token: str, item_id: str, db: AsyncSession = Depends(get_db)):
    return await _feed_media(db, await _track_order(db, token), item_id)


@router.get("/track/{token}/rec/{rec_id}")
async def track_rec_media(token: str, rec_id: str, db: AsyncSession = Depends(get_db)):
    return await _rec_media(db, await _track_order(db, token), rec_id)


@router.get("/portal/{ptoken}/{order_id}/feed/{item_id}")
async def portal_feed_media(ptoken: str, order_id: str, item_id: str, db: AsyncSession = Depends(get_db)):
    return await _feed_media(db, await _portal_order(db, ptoken, order_id), item_id)


@router.get("/portal/{ptoken}/{order_id}/rec/{rec_id}")
async def portal_rec_media(ptoken: str, order_id: str, rec_id: str, db: AsyncSession = Depends(get_db)):
    return await _rec_media(db, await _portal_order(db, ptoken, order_id), rec_id)


# Types a browser may render inline without running script. Everything else — HTML, SVG,
# XML, JS, unknown — is served as an opaque download so an uploaded file can never execute
# as the app (the staff session token lives in this origin's localStorage).
_MAGIC = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "application/pdf": (b"%PDF-",),
}
_INLINE_NO_MAGIC = ("image/webp", "image/heic", "image/heif", "audio/", "video/", "text/plain")


def _inline_ok(raw: bytes, mime: str) -> bool:
    if mime in _MAGIC:
        return raw.startswith(_MAGIC[mime])   # declared type must match the bytes
    if mime == "image/webp":
        return raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return mime.startswith(_INLINE_NO_MAGIC)


def safe_media_response(raw: bytes, mime: str, name: str | None) -> dict:
    """Response kwargs (media_type + headers) that keep stored media inert."""
    from urllib.parse import quote
    mime = (mime or "").split(";", 1)[0].strip().lower()
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    if mime and _inline_ok(raw, mime):
        if mime != "application/pdf":     # sandboxing a PDF would block the browser's viewer
            headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; media-src 'self'; sandbox"
        return {"media_type": "text/plain; charset=utf-8" if mime == "text/plain" else mime,
                "headers": headers}
    fname = quote((name or "download").replace("\\", "_").replace("/", "_")[:120])
    headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{fname}"
    headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return {"media_type": "application/octet-stream", "headers": headers}


@router.post("/migrate-feed")
async def migrate_feed_media(
    limit: int = 500,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Move this shop's media still kept inline into the media store (PERF-06): timeline
    attachments and recommendation photos, and, when MEDIA_BACKEND is local/s3, blobs kept in
    the database. Idempotent and batched (services.media.backfill; the platform-wide run is
    `python -m backend.scripts.media_backfill`). Returns how many were moved."""
    out = await backfill(db, batch=max(1, min(limit, 500)), org_id=current.org_id)
    return {"migrated": sum(out.values()), **out, "backend": active_backend()}
