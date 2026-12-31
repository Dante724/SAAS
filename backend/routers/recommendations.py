"""Build 144bd — recommendations (upsell checklist the customer approves).

Staff side: draft/edit/delete recommendations on a work order, then publish to the
customer. Gated by the ``can_recommend`` role permission (default-allow, so existing
roles keep working; turn it off to make a role read-only here).

The customer-facing approve/decline endpoints live in ``public.py`` (no auth).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from backend.db.database import get_db
from backend.models import Employee, Order, OrderLine, Organisation, Recommendation
from backend.services.auth import get_current_employee, has_perm, require_perm, record_scope
from backend.services import media as _media
from backend.services.money import q2
from backend.services.dates import now_utc
from backend.services.money import Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/orders", tags=["recommendations"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}

VALID_KIND = {"service", "product", "custom"}
VALID_URGENCY = {"now", "soon"}     # None = no urgency label
URGENCY_ALIASES = {"later": "soon"}  # "later" reads the same as "can wait until next visit"
_URGENCY_MSG = "urgency must be one of: now, soon, later (same as soon), or empty for no label"


class RecIn(BaseModel):
    title: str
    note: Optional[str] = None
    kind: str = "custom"
    ref_id: Optional[str] = None
    qty: Qty = 1.0
    unit_price: float = 0.0
    media_data: Optional[str] = None
    order_item_id: Optional[str] = None     # several items per job: which item (null = whole job)
    urgency: Optional[str] = None           # now | soon | None


class RecPatch(BaseModel):
    title: Optional[str] = None
    note: Optional[str] = None
    kind: Optional[str] = None
    ref_id: Optional[str] = None
    qty: Optional[Qty] = None
    unit_price: Optional[float] = None
    media_data: Optional[str] = None
    order_item_id: Optional[str] = None     # "" / null = whole job
    urgency: Optional[str] = None           # now | soon | "" / None = no label

    @field_validator("qty", "unit_price")
    @classmethod
    def _not_null(cls, v):
        # left out = unchanged; an explicit null would store an empty amount (or fail as a 500)
        if v is None:
            raise ValueError("can't be empty: leave it out to keep the current value")
        return v


async def _check_item(db: AsyncSession, org_id: str, order_id: str, item_id: Optional[str]) -> Optional[str]:
    """Several items per job: the item must be on THIS job of THIS shop (else 422)."""
    if not item_id:
        return None
    from backend.services import multi_asset as ma
    await ma.require_enabled(db, org_id)
    await ma.item_for_order(db, org_id, order_id, item_id)
    return item_id


def _media_url(r: Recommendation, has_media: Optional[bool]) -> Optional[str]:
    """PERF-05: the photo is loaded from this URL with the staff session, never sent inline."""
    if has_media is None:          # read only what is loaded (the list defers the column)
        has_media = bool(inspect(r).dict.get("media_data"))
    return f"/api/orders/{r.order_id}/recommendations/{r.id}/media" if has_media else None


def serialize_rec(r: Recommendation, has_media: Optional[bool] = None) -> dict:
    """Everything about it, price included. Replies to staff go through _for()."""
    return {
        "id": r.id,
        "order_id": r.order_id,
        "title": r.title,
        "note": r.note,
        "kind": r.kind,
        "ref_id": r.ref_id,
        "qty": r.qty,
        "unit_price": r.unit_price,
        "line_total": q2((r.qty or 0) * (r.unit_price or 0)),
        "priced": bool(r.unit_price),
        "media_data": None,
        "media_url": _media_url(r, has_media),
        "status": r.status,
        "urgency": r.urgency,
        "decline_reason": r.decline_reason,
        "remind_after": r.remind_after.isoformat() if r.remind_after else None,
        "decided_by_name": r.decided_by_name,
        "source": r.source,
        "source_ref_id": r.source_ref_id,
        "order_item_id": r.order_item_id,
        "author_name": r.author_name,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "published_at": r.published_at.isoformat() if r.published_at else None,
        "decided_at": r.decided_at.isoformat() if r.decided_at else None,
    }


REC_PRICE_KEYS = ("unit_price", "line_total")


async def _sees_prices(db: AsyncSession, current: Employee) -> bool:
    return await has_perm(db, current, "can_view_item_prices")


def _for(sees: bool, row: dict) -> dict:
    """A recommendation as this person may read it: `priced` still says whether it has a price."""
    return row if sees else {k: v for k, v in row.items() if k not in REC_PRICE_KEYS}


async def _known_price(db: AsyncSession, order: Order, kind: str, ref_id: Optional[str], title: str) -> float:
    """The price of something added by a person who isn't shown prices, so it isn't lost: from the
    catalog, or from the suggestion they added it from (put off last time, or due for service)."""
    if ref_id and kind in ("service", "product"):
        from backend.routers.orders import _catalog_price
        return await _catalog_price(db, order.org_id, kind, ref_id)
    from backend.services import sense
    want = sense._norm(title)
    for feature, name, found in (("deferred", "title", sense.deferred_for),
                                 ("service_due", "description", sense.service_due_for)):
        if await sense.is_on(db, order.org_id, feature):
            for i in await found(db, order):
                if sense._norm(i[name]) == want:
                    return float(i["unit_price"] or 0)
    return 0.0


async def _order(db: AsyncSession, org_id: str, order_id: str) -> Order:
    o = (await db.execute(select(Order).where(
        Order.id == order_id, Order.org_id == org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Work order not found")
    return o


async def _rec(db: AsyncSession, org_id: str, order_id: str, rec_id: str) -> Recommendation:
    r = (await db.execute(select(Recommendation).where(
        Recommendation.id == rec_id, Recommendation.order_id == order_id,
        Recommendation.org_id == org_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Recommendation not found")
    return r


@router.get("/{order_id}/recommendations")
async def list_recommendations(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    await _order(db, current.org_id, order_id)
    has_media = Recommendation.media_data.is_not(None)
    rows = (await db.execute(select(Recommendation, has_media).options(defer(Recommendation.media_data))
                             .where(Recommendation.order_id == order_id,
                                    Recommendation.org_id == current.org_id)
                             .order_by(Recommendation.created_at))).all()
    sees = await _sees_prices(db, current)
    return {"items": [_for(sees, serialize_rec(r, bool(m))) for r, m in rows]}


@router.get("/{order_id}/recommendations/{rec_id}/media")
async def recommendation_media(
    order_id: str,
    rec_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """A recommendation's photo for the staff app (PERF-05). Stored in the media store, or for a
    row from before PERF-06 (until the backfill moves it) inline."""
    from fastapi import Response

    from backend.routers.media import MEDIA_CACHE, safe_media_response
    await _order(db, current.org_id, order_id)
    r = await _rec(db, current.org_id, order_id, rec_id)
    got = await _media.load_value(db, current.org_id, r.media_data)
    if not got:
        raise HTTPException(404, "Media not found")
    raw, mime = got
    kw = safe_media_response(raw, mime or "application/octet-stream", None)
    kw["headers"]["Cache-Control"] = MEDIA_CACHE
    return Response(content=raw, **kw)


async def _stored_photo(db: AsyncSession, org_id: str, payload: Optional[str], *,
                        order_id: Optional[str] = None) -> Optional[str]:
    """PERF-06: a new photo goes through the media store; the column keeps "media:<id>". PR E: the
    photo remembers its job."""
    if not payload:
        return None
    try:
        ref = await _media.store_ref(db, org_id, payload)
    except ValueError:
        raise HTTPException(413, "Photo too large")
    await _media.bind(db, org_id, [_media.ref_id(ref)], order_id=order_id)
    return ref


@router.post("/{order_id}/recommendations", status_code=201)
async def add_recommendation(
    order_id: str,
    data: RecIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_recommend")),
):
    order = await _order(db, current.org_id, order_id)
    if not (data.title or "").strip():
        raise HTTPException(400, "Title is required")
    if data.kind not in VALID_KIND:
        raise HTTPException(422, "kind must be service|product|custom")
    if data.media_data and _media.too_large(data.media_data):
        raise HTTPException(413, "Photo too large")
    data.urgency = URGENCY_ALIASES.get(data.urgency, data.urgency)
    if data.urgency and data.urgency not in VALID_URGENCY:
        raise HTTPException(422, _URGENCY_MSG)
    sees = await _sees_prices(db, current)
    if not sees and not data.unit_price:
        data.unit_price = await _known_price(db, order, data.kind, data.ref_id, data.title)
    r = Recommendation(
        org_id=current.org_id, order_id=order_id, title=data.title.strip(),
        note=data.note, kind=data.kind, ref_id=data.ref_id,
        qty=data.qty or 1.0, unit_price=data.unit_price or 0.0,
        media_data=await _stored_photo(db, current.org_id, data.media_data, order_id=order_id), status="draft", urgency=data.urgency or None,
        order_item_id=await _check_item(db, current.org_id, order_id, data.order_item_id),
        author_id=current.id, author_name=current.name)
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return _for(sees, serialize_rec(r))


@router.patch("/{order_id}/recommendations/{rec_id}")
async def update_recommendation(
    order_id: str,
    rec_id: str,
    data: RecPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_recommend")),
):
    r = await _rec(db, current.org_id, order_id, rec_id)
    if r.status in ("approved", "declined"):
        raise HTTPException(409, "This recommendation was already decided by the customer")
    fields = data.model_dump(exclude_unset=True)
    sees = await _sees_prices(db, current)
    if not sees:
        fields.pop("unit_price", None)      # they are not shown the price, so a save leaves it as it is
    if "kind" in fields and fields["kind"] not in VALID_KIND:
        raise HTTPException(422, "kind must be service|product|custom")
    if fields.get("media_data") and _media.too_large(fields["media_data"]):
        raise HTTPException(413, "Photo too large")
    kind, ref_id = fields.get("kind", r.kind), fields.get("ref_id", r.ref_id)
    if not sees and (kind, ref_id) != (r.kind, r.ref_id) and ref_id and kind in ("service", "product"):
        from backend.routers.orders import _catalog_price
        fields["unit_price"] = await _catalog_price(db, current.org_id, kind, ref_id)      # another item: its own price
    if "urgency" in fields:
        fields["urgency"] = URGENCY_ALIASES.get(fields["urgency"], fields["urgency"]) or None
        if fields["urgency"] and fields["urgency"] not in VALID_URGENCY:
            raise HTTPException(422, _URGENCY_MSG)
    if "order_item_id" in fields:
        fields["order_item_id"] = await _check_item(db, current.org_id, order_id, fields["order_item_id"])
    if "media_data" in fields:
        old = r.media_data
        fields["media_data"] = await _stored_photo(db, current.org_id, fields["media_data"], order_id=order_id)
        await _media.erase_refs(db, current.org_id, [old])      # the replaced photo's bytes go
    for k, v in fields.items():
        setattr(r, k, v)
    await db.commit()
    await db.refresh(r)
    return _for(sees, serialize_rec(r))


@router.post("/{order_id}/recommendations/{rec_id}/publish")
async def publish_recommendation(
    order_id: str,
    rec_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_publish_recommend")),
):
    """Move a draft to the customer's view (status=sent)."""
    r = await _rec(db, current.org_id, order_id, rec_id)
    delivery = None
    if r.status == "draft":
        r.status = "sent"
        r.published_at = now_utc()
        delivery = await _tell_customer(db, current, order_id, 1)
        await db.commit()
        await _shared(db, current, order_id, delivery)
        await db.refresh(r)
    return {**_for(await _sees_prices(db, current), serialize_rec(r)), "delivery": delivery}


async def _shared(db, current, order_id: str, delivery: dict) -> None:
    """The message carried the link: on an estimate the customer now has it."""
    if delivery["status"] == "sent":
        from backend.services.customer_messages import track_link
        from backend.services.estimate_sharing import given_by_staff
        await given_by_staff(db, current, track_link(await _order(db, current.org_id, order_id)))


async def _tell_customer(db, current, order_id: str, n: int) -> dict:
    """R1 — newly published recommendations: send the customer the link to their page."""
    from backend.models import Client
    from backend.services.customer_messages import send_to_customer, track_link
    o = await _order(db, current.org_id, order_id)
    from backend.services import track_links
    if await track_links.ensure_link(db, o) is None:     # PR F: staff turned the link off
        raise HTTPException(409, track_links.TURNED_OFF_MESSAGE)
    client = (await db.execute(select(Client).where(
        Client.id == o.client_id, Client.org_id == current.org_id))).scalar_one_or_none() if o.client_id else None
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    what = "a recommendation" if n == 1 else f"{n} recommendations"
    body = (f"{org.name if org else 'Your repair shop'} has {what} for your job {o.order_number}. "
            f"Take a look and choose what you'd like done: {track_link(o)}")
    return await send_to_customer(db, org_id=current.org_id, client=client, body=body,
                                  subject=f"Recommended work for {o.order_number}",
                                  order_id=o.id, trigger_event="recommendation_published", saved=False)


@router.post("/{order_id}/recommendations/publish-all")
async def publish_all(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_publish_recommend")),
):
    await _order(db, current.org_id, order_id)
    rows = (await db.execute(select(Recommendation).where(
        Recommendation.order_id == order_id, Recommendation.org_id == current.org_id,
        Recommendation.status == "draft"))).scalars().all()
    now = now_utc()
    for r in rows:
        r.status = "sent"
        r.published_at = now
    delivery = await _tell_customer(db, current, order_id, len(rows)) if rows else None
    await db.commit()
    if delivery:
        await _shared(db, current, order_id, delivery)
    return {"published": len(rows), "delivery": delivery}


@router.post("/{order_id}/recommendations/{rec_id}/unpublish")
async def unpublish_recommendation(
    order_id: str,
    rec_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_publish_recommend")),
):
    """Pull a sent (not-yet-decided) recommendation back to draft."""
    r = await _rec(db, current.org_id, order_id, rec_id)
    if r.status == "sent":
        r.status = "draft"
        r.published_at = None
        await db.commit()
        await db.refresh(r)
    return _for(await _sees_prices(db, current), serialize_rec(r))


@router.delete("/{order_id}/recommendations/{rec_id}", status_code=204)
async def delete_recommendation(
    order_id: str,
    rec_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_recommend")),
):
    r = await _rec(db, current.org_id, order_id, rec_id)
    if r.status == "approved":
        # The approved work is already on the job (and maybe invoiced); deleting the
        # recommendation would leave that line with no record of who agreed to it.
        raise HTTPException(409, "The customer already approved this. Remove the line from the job instead.")
    await _media.erase_refs(db, current.org_id, [r.media_data])
    await db.delete(r)
    await db.commit()


class ApproveForCustomerIn(BaseModel):
    how: str = "phone"            # phone | in_person
    customer_name: Optional[str] = None


@router.post("/{order_id}/recommendations/{rec_id}/approve-for-customer")
async def approve_for_customer(
    order_id: str,
    rec_id: str,
    data: ApproveForCustomerIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_approve_rec_for_customer")),
):
    """The customer said yes on the phone or at the counter: staff record it. Logged with who
    took the approval and how, so it never reads as the customer clicking it themselves."""
    if data.how not in ("phone", "in_person"):
        raise HTTPException(422, "how must be phone|in_person")
    order = await _order(db, current.org_id, order_id)
    from backend.services.invoice_money import lock_order
    await lock_order(db, order.id)          # approvals on one job queue up (see add_approved_to_total)
    await db.refresh(order)
    r = (await db.execute(select(Recommendation).where(
        Recommendation.id == rec_id, Recommendation.org_id == current.org_id,
        Recommendation.order_id == order_id).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Recommendation not found")
    if r.status not in ("draft", "sent", "declined"):
        raise HTTPException(409, "This recommendation was already approved")
    from backend.routers.orders import _guard_editable, _order_perms
    await _guard_editable(db, order, current)
    line = await approve_recommendation(db, r, ("draft", "sent", "declined"),
                                        current=current, perms=await _order_perms(db, current))
    if line is None:
        raise HTTPException(409, "This recommendation was already approved")
    who = (data.customer_name or "").strip()[:120] or "Customer"
    r.decided_by_name = f"{who}, {'by phone' if data.how == 'phone' else 'in person'} (taken by {current.name})"[:200]
    r.decline_reason = None
    r.remind_after = None
    await add_approved_to_total(db, order, [line.id])
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="rec.approve_for_customer",
                       entity_type="recommendation", entity_id=r.id, diff={"how": data.how, "name": who})
    from backend.routers.public import customer_approved_work
    await customer_approved_work(db, order, f"{who} ({'by phone' if data.how == 'phone' else 'in person'})")
    await db.commit()
    await db.refresh(r)
    return _for(await _sees_prices(db, current), serialize_rec(r))


class ReplyIn(BaseModel):
    body: str
    channel: Optional[str] = None   # auto (default) | email | sms


@router.post("/{order_id}/customer-reply", status_code=201)
async def customer_reply(
    order_id: str,
    data: ReplyIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Build 144be — staff replies to the customer from the job's activity box. Same path as the
    conversation box (orders.post_customer_message): one thread, really sent, honest result.
    Gated by the org toggle ``oe_allow_staff_reply`` and the ``can_reply_customer`` permission."""
    from backend.routers.orders import post_customer_message
    return await post_customer_message(db, current, order_id, data.body, data.channel)


@router.post("/{order_id}/recommendations/seen")
async def clear_rec_unread(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Staff opened the tab — clear the approve/decline notification dot."""
    o = await _order(db, current.org_id, order_id)
    o.rec_unread = 0
    await db.commit()
    return {"ok": True}


async def _live_item(db: AsyncSession, rec: Recommendation) -> Optional[str]:
    """The rec's item, only if it is still on the rec's job in the rec's shop."""
    if not rec.order_item_id:
        return None
    from backend.models import OrderItem
    return (await db.execute(select(OrderItem.id).where(
        OrderItem.id == rec.order_item_id, OrderItem.org_id == rec.org_id,
        OrderItem.order_id == rec.order_id))).scalar_one_or_none()


async def approve_recommendation(db: AsyncSession, rec: Recommendation,
                                 from_statuses=("sent", "declined"), *, current=None,
                                 perms=None) -> Optional[OrderLine]:
    """Shared by the approve endpoints: mark approved + create the OrderLine.

    144be — the approved line runs the SAME price chain as a hand-added estimate line:
    the org's default tax stack is auto-applied (honouring tax-inclusive pricing and
    product/category exceptions) and the total is computed with ``_calc_line``, so an
    approved upsell can never disagree with the rest of the order's tax treatment.

    The approval is claimed with a conditional UPDATE on the status, so a double tap (or the
    customer and staff at once) adds the work once: the loser gets None. A product line takes
    its catalog cost and its stock through the same deduction as a hand-added line, so removing
    it later returns only what was really taken. Staff (``current``) follow the add-line rules;
    the customer only takes free stock and anything else is booked as pending.
    """
    from types import SimpleNamespace

    from backend.routers.orders import _auto_apply_tax, _calc_line, _catalog_cost, _catalog_warranty, _maybe_deduct
    won = await db.execute(update(Recommendation).where(
        Recommendation.id == rec.id, Recommendation.status.in_(tuple(from_statuses)))
        .values(status="approved").execution_options(synchronize_session=False))
    if won.rowcount != 1:
        return None
    line_type = "labour" if rec.kind == "service" else ("part" if rec.kind == "product" else "fee")
    shim = SimpleNamespace(
        qty=rec.qty or 1.0, unit_price=rec.unit_price or 0.0,
        discount=0.0, discount_type="pct",
        kind=rec.kind, line_type=line_type, ref_id=rec.ref_id,
        tax_id=None, tax_rate=0.0, tax_mode="imposed")
    try:
        await _auto_apply_tax(db, rec.org_id, shim)
    except Exception:  # noqa: BLE001 — tax is best-effort; never block an approval
        pass
    total = _calc_line(shim)
    ol = OrderLine(
        order_id=rec.order_id, line_type=line_type, kind=rec.kind, ref_id=rec.ref_id,
        description=rec.title, qty=rec.qty or 1.0, unit_price=rec.unit_price or 0.0,
        cost_price=await _catalog_cost(db, rec.org_id, rec.kind, rec.ref_id),
        discount=0.0, discount_type="pct",
        tax_id=shim.tax_id, tax_rate=shim.tax_rate or 0.0, tax_mode=shim.tax_mode or "imposed",
        # 144bl: attribute the upsell to whoever recommended it, so the existing
        # per-line commission engine pays them when the order closes.
        technician_id=rec.author_id,
        order_item_id=await _live_item(db, rec),
        warranty_days=await _catalog_warranty(db, rec.org_id, rec.kind, rec.ref_id),   # G2: catalog warranty
        total=total)
    db.add(ol)
    await db.flush()
    if rec.kind == "product" and rec.ref_id:
        order = (await db.execute(select(Order).where(Order.id == rec.order_id))).scalar_one()
        if not order.is_estimate:
            from backend.services.stock_rows import tracked
            if current is not None or not await tracked(db, ol.ref_id):
                await _maybe_deduct(db, order, ol, ol.qty, perms or {},
                                    current or SimpleNamespace(id=None, role_id="customer"))
            else:
                from backend.services.reservations import plan_consumption
                plan = await plan_consumption(db, part_id=ol.ref_id, location_id=order.location_id,
                                              order_id=order.id, qty=ol.qty)
                take = plan["free_take"]
                customer = SimpleNamespace(id=None, role_id="customer")   # never overrides a hold
                if take > 0:
                    await _maybe_deduct(db, order, ol, take, {}, customer)
                ol.pending_stock = (ol.pending_stock or 0) + (ol.qty - take)
            await db.flush()
    rec.status = "approved"
    rec.order_line_id = ol.id
    rec.decided_at = now_utc()
    return ol


async def add_approved_to_total(db: AsyncSession, order: Order, new_line_ids: list[str]) -> None:
    """Fold approved lines into the job total. Callers hold lock_order, so this reads every line
    saved so far. A total that is the sum of its lines is recomputed from the lines. A job priced
    at check-in whose total isn't its lines keeps its quote and the new lines are added on."""
    if not new_line_ids:
        return
    from backend.routers.orders import _recalc_order
    await db.refresh(order, ["total"])
    lines = (await db.execute(select(OrderLine.id, OrderLine.total).where(
        OrderLine.order_id == order.id))).all()
    added = sum(float(t or 0) for i, t in lines if i in new_line_ids)
    before = sum(float(t or 0) for i, t in lines if i not in new_line_ids)
    prev_total = float(order.total or 0)
    if abs(prev_total - before) < 0.005:
        await _recalc_order(db, order)                   # also brings draft invoices along
    else:
        order.total = q2(prev_total + added)
        from backend.services.invoice_money import sync_order_invoices
        await sync_order_invoices(db, order, prev_total)    # a draft invoice follows the job
