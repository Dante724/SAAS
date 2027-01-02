"""Several items per job — the items on a work order (tools / equipment / device shops).

GET    /api/orders/{id}/items             list (+ whether the feature is available / on)
GET    /api/orders/{id}/items/candidates  the job customer's other items you could add
POST   /api/orders/{id}/items             add an item: a customer asset, a new one, or a quick label
POST   /api/orders/{id}/items/labels      each item's own label, as a QR code and as a barcode
POST   /api/orders/{id}/items/{item_id}/number   give a quick-label item its own number (a real item)
PATCH  /api/orders/{id}/items/{item_id}   complaint, label, outcome, collected, order
DELETE /api/orders/{id}/items/{item_id}   remove (not item #1); its lines go back to "whole job"
POST   /api/orders/{id}/items/collect     "Collect & invoice these items": bill only their lines,
                                          mark them collected, leave the job open
POST   /api/orders/{id}/items/{item_id}/split   move the item + its lines to a new, linked job
POST   /api/orders/{id}/continue          "Continue as a linked job": a new job for the same customer
                                          and device that carries on from this one (any job, any shop type)
GET    /api/orders/{id}/linked            jobs linked to this one (continued from / in, split from / off)

Every query matches org_id AND order_id. Writes need the shop setting on (services/multi_asset)
and the "Create work orders" role permission.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Device, Employee, Order, OrderItem, OrderLine, Recommendation, TimeEntry
from backend.routers.orders import ItemFields, OrderIn, item_on_file, lock_item_code, new_item
from backend.services import multi_asset as ma
from backend.services.auth import get_current_employee, require_perm
from backend.services.dates import now_utc
from backend.services.industry import number_note
from backend.services.money import msum, q2

router = APIRouter(prefix="/api/orders", tags=["order-items"])


async def _order(db: AsyncSession, current: Employee, order_id: str) -> Order:
    o = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(404, "Order not found")
    # M3: a role limited to its own jobs can't list, edit or invoice items on a colleague's job.
    from backend.services import scoping
    if not await scoping.can_view_order(db, current, o):
        raise HTTPException(403, "You can only act on work orders assigned to you")
    return o


async def _locked(db: AsyncSession, current: Employee, order_id: str) -> Order:
    """`_order`, one at a time with every other change to the job's lines."""
    from backend.routers.orders import _lock_for_lines
    order = await _order(db, current, order_id)
    await _lock_for_lines(db, order)
    return order


def _asset_dict(d: Optional[Device]):
    if not d:
        return None
    return {"id": d.id, "brand": d.brand, "model": d.model, "serial": d.serial, "imei": d.imei,
            "asset_type": getattr(d, "asset_type", None), "client_id": d.client_id,
            "template_key": d.template_key, **number_note(d.template_key)}


async def _list(db: AsyncSession, order: Order):
    items = (await db.execute(select(OrderItem).where(
        OrderItem.org_id == order.org_id, OrderItem.order_id == order.id)
        .order_by(OrderItem.sort_order, OrderItem.created_at))).scalars().all()
    asset_ids = [i.asset_id for i in items if i.asset_id]
    assets = {d.id: d for d in (await db.execute(select(Device).where(
        Device.org_id == order.org_id, Device.id.in_(asset_ids)))).scalars().all()} if asset_ids else {}
    lines = (await db.execute(select(OrderLine.id, OrderLine.order_item_id, OrderLine.total).where(
        OrderLine.order_id == order.id, OrderLine.order_item_id.isnot(None)))).all()
    billed = await ma.invoiced_line_ids(db, order.org_id, order.id) if lines else set()
    totals: dict = {}
    unbilled: dict = {}
    for lid, iid, tot in lines:
        n, s = totals.get(iid, (0, 0.0))
        totals[iid] = (n + 1, s + float(tot or 0))
        if lid not in billed:
            c, t = unbilled.get(iid, (0, 0.0))
            unbilled[iid] = (c + 1, t + float(tot or 0))
    return [{"id": i.id, "asset_id": i.asset_id, "asset": _asset_dict(assets.get(i.asset_id)), "label": i.label,
             "complaint": i.complaint, "outcome": i.outcome or "open",
             "collected_at": i.collected_at.isoformat() if i.collected_at else None,
             "is_primary": bool(i.asset_id and i.asset_id == order.device_id), "sort_order": i.sort_order,
             "line_count": totals.get(i.id, (0, 0.0))[0], "total": q2(totals.get(i.id, (0, 0.0))[1]),
             "unbilled_lines": unbilled.get(i.id, (0, 0.0))[0],
             "unbilled_total": q2(unbilled.get(i.id, (0, 0.0))[1])}
            for i in items]


async def _job_unbilled(db: AsyncSession, order: Order) -> float:
    """Whole-job lines (no item) not on an invoice yet."""
    rows = (await db.execute(select(OrderLine.id, OrderLine.total).where(
        OrderLine.order_id == order.id, OrderLine.order_item_id.is_(None)))).all()
    if not rows:
        return 0.0
    billed = await ma.invoiced_line_ids(db, order.org_id, order.id)
    return msum(t for i, t in rows if i not in billed)


@router.get("/{order_id}/items")
async def list_items(order_id: str, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(get_current_employee)):
    order = await _order(db, current, order_id)
    org = await ma.org_of(db, current.org_id)
    on = ma.enabled(org)
    if on:
        await ma.ensure_primary(db, order)
        await db.commit()
    if not ma.available(org):   # other industries never see items, not even leftovers
        return {"available": False, "enabled": False, "items": [], "split_from": None, "split_off": [], "job_unbilled": 0.0}
    return {"available": ma.available(org), "enabled": on, "items": await _list(db, order),
            **(await _links(db, order))}


async def _links(db: AsyncSession, order: Order) -> dict:
    """Jobs linked by "Split into its own job" — this shop's only."""
    src = None
    if order.split_from_order_id:
        row = (await db.execute(select(Order.id, Order.order_number).where(
            Order.id == order.split_from_order_id, Order.org_id == order.org_id))).first()
        src = {"id": row[0], "order_number": row[1]} if row else None
    kids = (await db.execute(select(Order.id, Order.order_number).where(
        Order.org_id == order.org_id, Order.split_from_order_id == order.id)
        .order_by(Order.created_at))).all()
    return {"split_from": src, "split_off": [{"id": i, "order_number": n} for i, n in kids],
            "job_unbilled": await _job_unbilled(db, order)}


@router.get("/{order_id}/items/candidates")
async def item_candidates(order_id: str, db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(get_current_employee)):
    """The job customer's other items (this shop only) that aren't on the job yet."""
    order = await _order(db, current, order_id)
    if not order.client_id or not ma.enabled(await ma.org_of(db, current.org_id)):
        return {"items": []}
    on_job = select(OrderItem.asset_id).where(OrderItem.org_id == current.org_id, OrderItem.order_id == order.id,
                                              OrderItem.asset_id.isnot(None))
    rows = (await db.execute(select(Device).where(
        Device.org_id == current.org_id, Device.client_id == order.client_id,
        Device.id.notin_(on_job), Device.id != (order.device_id or "")).limit(200))).scalars().all()
    return {"items": [_asset_dict(d) for d in rows]}


NAME_MAX = 100      # what an item's model holds, so a name is never cut when the item gets a number


async def _kind_of_job(db: AsyncSession, order: Order) -> tuple[Optional[str], Optional[str]]:
    """What a named item most likely is: the same as the job's main item, else the shop's first group."""
    from backend.models import AssetGroup
    from backend.services.industry import TEMPLATES, normalize_template_key
    if order.device_id:
        main = (await db.execute(select(Device.asset_type, Device.asset_group_id).where(
            Device.id == order.device_id, Device.org_id == order.org_id))).first()
        if main and main[0]:
            return main[0], main[1]
    org = await ma.org_of(db, order.org_id)
    template = order.template_key or normalize_template_key(org.industry_template)
    first = (await db.execute(select(AssetGroup.label, AssetGroup.id).where(
        AssetGroup.org_id == order.org_id, AssetGroup.active.is_(True),
        AssetGroup.template_key == template)
        .order_by(AssetGroup.sort_order, AssetGroup.label).limit(1))).first()
    if first:
        return first[0][:50], first[1]
    groups = (TEMPLATES.get(template) or {}).get("groups")      # not looked at in this shop yet
    return (groups[0]["label"], None) if groups else (None, None)


class ItemIn(ItemFields):
    asset_id: Optional[str] = None      # one on file; or the asset_ details of a new one, as on a new job
    label: Optional[str] = Field(None, max_length=NAME_MAX)
    complaint: Optional[str] = Field(None, max_length=4000)


ON_THIS_JOB = "That item is already on this job"


def _typed(x: ItemFields) -> list[str]:
    """The numbers typed for an item. "N/A" and dashes are not numbers."""
    from backend.db.asset_numbers import KINDS
    from backend.services import identifiers
    return [v for k in KINDS if (v := identifiers.normalize(k, getattr(x, f"asset_{k}")))]


async def _on_job(db: AsyncSession, order: Order, asset_id: str) -> bool:
    return (await db.execute(select(OrderItem.id).where(
        OrderItem.org_id == order.org_id, OrderItem.order_id == order.id,
        OrderItem.asset_id == asset_id))).first() is not None


async def _new_or_known(db: AsyncSession, current: Employee, order: Order, data: ItemFields) -> Optional[str]:
    """The item this describes, by the rules of a new job: a number on file is that item, else it is new."""
    from backend.services.industry import normalize_template_key, own_numbers
    x = OrderIn(client_id=order.client_id, **data.model_dump(include=set(ItemFields.model_fields)))
    await item_on_file(x, db, current)
    if not x.device_id:
        org = await ma.org_of(db, current.org_id)
        described = (x.asset_type, x.asset_brand, x.asset_model, x.asset_color, x.asset_condition, x.asset_custom_data)
        if not _typed(x) and own_numbers(org.industry_template) and any(described):
            x.asset_generate = True      # a garment or a ring has no number: the shop's own is given
        if not (x.asset_generate or _typed(x)):
            if x.asset_serial or x.asset_imei or x.asset_vin or x.asset_hin:
                raise HTTPException(422, "Enter this item's number, or tap Generate if it has none.")
            return None
        x.device_id = await new_item(db, current, x, order.template_key or normalize_template_key(org.industry_template))
    await lock_item_code(db, current, x)
    return x.device_id


@router.post("/{order_id}/items", status_code=201)
async def add_item(order_id: str, data: ItemIn, request: Request, db: AsyncSession = Depends(get_db),
                   current: Employee = Depends(require_perm("can_create_tickets"))):
    """A retry with the same Idempotency-Key (the answer was lost on the way) adds nothing twice."""
    from backend.services.idempotency import run_once

    async def work():
        with ma.one_at_a_time():
            return await _add_item(db, current, order_id, data)
    return await run_once(db, current.org_id, request, "orders.items.add", None, work)


async def _add_item(db: AsyncSession, current: Employee, order_id: str, data: ItemIn) -> dict:
    from backend.db import asset_numbers
    from backend.routers.orders import assert_asset_free
    await ma.require_enabled(db, current.org_id)
    order = await _order(db, current, order_id)
    await ma.lock_job(db, order)
    label = (data.label or "").strip() or None
    data.device_id = data.asset_id or data.device_id
    if data.device_id and not (await db.execute(select(Device.id).where(
            Device.id == data.device_id, Device.org_id == current.org_id))).scalar_one_or_none():
        raise HTTPException(422, "That item isn't in your shop")
    await asset_numbers.take_turns(db, current.org_id, [data])
    await ma.ensure_primary(db, order)
    typed = _typed(data)
    if typed and not data.device_id:
        held = await asset_numbers.holder(db, current.org_id, *typed)
        if held is not None and await _on_job(db, order, held.id):
            raise HTTPException(409, ON_THIS_JOB)       # also a number from Generate, sent again
    data.asset_id = await _new_or_known(db, current, order, data)
    if not data.asset_id and not label:
        raise HTTPException(422, "Pick one of the customer's items, or enter a number or a name")
    if data.asset_id and await _on_job(db, order, data.asset_id):
        raise HTTPException(409, ON_THIS_JOB)
    n = await ma.count(db, current.org_id, order.id)
    if n >= ma.MAX_ITEMS:
        raise HTTPException(422, f"A job can hold up to {ma.MAX_ITEMS} items")
    if not order.is_estimate:
        await assert_asset_free(db, current.org_id, data.asset_id, exclude_order_id=order.id)      # Q27
    it = OrderItem(org_id=current.org_id, order_id=order.id, asset_id=data.asset_id, label=label,
                   complaint=(data.complaint or "").strip() or None, sort_order=n)
    db.add(it)
    await db.commit()
    return {"ok": True, "id": it.id, "items": await _list(db, order)}


class LabelsIn(BaseModel):
    item_ids: Optional[list[str]] = Field(None, max_length=ma.MAX_ITEMS)      # None = every item


@router.post("/{order_id}/items/labels")
async def item_labels_for_job(order_id: str, data: LabelsIn, db: AsyncSession = Depends(get_db),
                              current: Employee = Depends(get_current_employee)):
    """What prints for each item: its own number as a QR code and, when it fits the label, as a barcode.
    The screen shows these and prints these. An item that is only a name has no number and no label."""
    from backend.db import asset_numbers
    from backend.routers.assets import may_look_up
    from backend.services import codes, item_labels
    await may_look_up(db, current)
    order = await _order(db, current, order_id)
    org = await ma.org_of(db, current.org_id)
    if not ma.available(org):
        return {"items": [], "css": item_labels.CSS}
    if ma.enabled(org):
        await ma.ensure_primary(db, order)
    items = (await db.execute(select(OrderItem).where(
        OrderItem.org_id == current.org_id, OrderItem.order_id == order.id)
        .order_by(OrderItem.sort_order, OrderItem.created_at))).scalars().all()
    if data.item_ids is not None:
        items = [i for i in items if i.id in set(data.item_ids)]
    assets = {d.id: d for d in (await db.execute(select(Device).where(
        Device.org_id == current.org_id, Device.id.in_([i.asset_id for i in items if i.asset_id])))).scalars().all()}
    for d in sorted(assets.values(), key=lambda d: d.id):
        if not any(getattr(d, k) for k in asset_numbers.KINDS):     # two screens at once: one number, not two
            await db.refresh(d, with_for_update=True)
            await asset_numbers.ensure_number(db, d)
    await db.commit()
    out = []
    for i in items:
        d = assets.get(i.asset_id)
        row = {"id": i.id, "asset_id": i.asset_id, "name": ma.display_name(i, d), "number": None, "qr": None, "bar": None, "code": None}
        kind = item_labels.kind_of(d) if d else None
        if d and getattr(d, kind):
            value = getattr(d, kind)
            row.update(number=value, qr=item_labels.label(org.name, d, kind), code=codes.qr_svg(value),
                       bar=item_labels.label(org.name, d, kind, "bar") if item_labels.bar_width_mm(value) else None)
        out.append(row)
    return {"items": out, "css": item_labels.CSS}


@router.post("/{order_id}/items/{item_id}/number")
async def number_item(order_id: str, item_id: str, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_create_tickets"))):
    """An item that was only a name becomes one of the customer's items, with a number of its own.
    Its work, parts and result stay with it."""
    await ma.require_enabled(db, current.org_id)
    order = await _order(db, current, order_id)
    it = (await db.execute(select(OrderItem).where(
        OrderItem.id == item_id, OrderItem.org_id == current.org_id, OrderItem.order_id == order.id)
        .with_for_update())).scalar_one_or_none()
    if it is None:
        raise HTTPException(422, "That item isn't on this job")
    if not it.asset_id:         # a second tap changes nothing
        name = (it.label or "").strip()
        if len(name) > NAME_MAX:
            raise HTTPException(422, f"This name is too long for an item with a number: up to {NAME_MAX} characters.")
        kind, group = await _kind_of_job(db, order)
        it.asset_id = await _new_or_known(db, current, order, ItemFields(
            asset_model=name, asset_generate=True, asset_type=kind, asset_group_id=group))
        await db.commit()
    return {"ok": True, "items": await _list(db, order)}


class ItemUpdate(BaseModel):
    label: Optional[str] = Field(None, max_length=200)
    complaint: Optional[str] = Field(None, max_length=4000)
    outcome: Optional[str] = None
    collected: Optional[bool] = None
    sort_order: Optional[int] = Field(None, ge=0, le=10000)


@router.patch("/{order_id}/items/{item_id}")
async def update_item(order_id: str, item_id: str, data: ItemUpdate, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_create_tickets"))):
    await ma.require_enabled(db, current.org_id)
    order = await _order(db, current, order_id)
    it = await ma.item_for_order(db, current.org_id, order.id, item_id)
    p = data.model_dump(exclude_unset=True)
    if "outcome" in p:
        if p["outcome"] not in ma.OUTCOMES:
            raise HTTPException(422, f"Outcome must be one of {list(ma.OUTCOMES)}")
        it.outcome = p["outcome"]
    if "label" in p:
        it.label = (p["label"] or "").strip() or None
        if not it.asset_id and not it.label:
            raise HTTPException(422, "An item needs a name")
    if "complaint" in p:
        it.complaint = (p["complaint"] or "").strip() or None
    if "collected" in p:
        if it.collected_at and not p["collected"] and not order.is_estimate:      # back on this job: it may be on another by now
            from backend.routers.orders import assert_asset_free
            await assert_asset_free(db, current.org_id, it.asset_id, exclude_order_id=order.id)      # Q27
        it.collected_at = now_utc() if p["collected"] else None
    if "sort_order" in p:
        it.sort_order = p["sort_order"]
    await db.commit()
    return {"ok": True, "items": await _list(db, order)}


@router.delete("/{order_id}/items/{item_id}")
async def remove_item(order_id: str, item_id: str, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_create_tickets"))):
    await ma.require_enabled(db, current.org_id)
    order = await _locked(db, current, order_id)
    it = await ma.item_for_order(db, current.org_id, order.id, item_id)
    if it.asset_id and it.asset_id == order.device_id:
        raise HTTPException(409, "The job's main item can't be removed")
    await db.execute(update(OrderLine).where(OrderLine.order_id == order.id, OrderLine.order_item_id == it.id)
                     .values(order_item_id=None))
    await db.execute(update(Recommendation).where(
        Recommendation.org_id == current.org_id, Recommendation.order_id == order.id,
        Recommendation.order_item_id == it.id).values(order_item_id=None))
    await db.delete(it)
    await db.commit()
    return {"ok": True, "items": await _list(db, order)}


class CollectIn(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=ma.MAX_ITEMS)
    # Whole-job lines (not tagged to an item): None = bill them only with the last items to go.
    include_job_lines: Optional[bool] = None


@router.post("/{order_id}/items/collect", status_code=201)
async def collect_items(order_id: str, data: CollectIn, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(require_perm("can_create_invoices"))):
    """The customer takes some items now: one invoice for just those items' lines (not yet
    billed), the items marked collected, and the job stays open for the rest."""
    await ma.require_enabled(db, current.org_id)
    order = await _locked(db, current, order_id)
    await ma.ensure_primary(db, order)
    ids = list(dict.fromkeys(data.item_ids))
    chosen = [await ma.item_for_order(db, current.org_id, order.id, i) for i in ids]
    every = (await db.execute(select(OrderItem).where(
        OrderItem.org_id == current.org_id, OrderItem.order_id == order.id))).scalars().all()
    last_out = all(i.collected_at or i.id in ids for i in every)
    with_job = last_out if data.include_job_lines is None else data.include_job_lines
    billed = await ma.invoiced_line_ids(db, current.org_id, order.id)
    lines = (await db.execute(select(OrderLine).where(OrderLine.order_id == order.id))).scalars().all()
    to_bill = [l for l in lines if l.id not in billed and
               ((l.order_item_id in ids) or (with_job and not l.order_item_id))]
    inv = await ma.bill_lines(db, order, to_bill) if to_bill else None
    now = now_utc()
    for it in chosen:
        it.collected_at = it.collected_at or now
    names = await ma.item_names(db, current.org_id, ids)
    from backend.routers.feed import log_system_event
    what = ", ".join(names[i][0] for i in ids if i in names)
    await log_system_event(db, current.org_id, "order", order.id,
                           f"Collected {what}" + (f" — invoice {inv.invoice_number}" if inv else " — nothing to bill"))
    await db.commit()
    return {"ok": True, "invoice": ({"id": inv.id, "invoice_number": inv.invoice_number, "total": inv.total}
                                    if inv else None),
            "line_count": len(to_bill), "items": await _list(db, order)}


@router.post("/{order_id}/items/{item_id}/split", status_code=201)
async def split_item(order_id: str, item_id: str, db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(require_perm("can_create_tickets"))):
    """Move one item and the lines tagged to it onto a new job for the same customer, linked
    back to this one. Its recommendations and logged time on those lines go with it, and so does all
    their stock: what was taken, held, ordered and brought back for them (services/job_split).
    Re-review N2: the new job goes through the create pipeline (services/new_job)."""
    from backend.routers.feed import log_system_event
    from backend.routers.orders import (
        _guard_editable,
        _recalc_order,
        active_employee_id,
        assert_asset_free,
        initial_job_status,
        job_number,
    )
    from backend.services import job_split, new_job
    from backend.services.audit import record as _audit
    await ma.require_enabled(db, current.org_id)
    order = await _locked(db, current, order_id)
    await _guard_editable(db, order, current)
    it = await ma.item_for_order(db, current.org_id, order.id, item_id)
    if it.asset_id and it.asset_id == order.device_id:
        raise HTTPException(409, "The job's main item stays on this job — split off the others")
    if it.collected_at:
        raise HTTPException(409, "That item was already collected")
    if await ma.count(db, current.org_id, order.id) < 2:
        raise HTTPException(409, "It's the only item on this job")
    in_job = (select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)
              .execution_options(populate_existing=True))
    lines = (await db.execute(in_job)).scalars().all()
    line_ids = [ln.id for ln in lines if ln.order_item_id == it.id]
    if set(line_ids) & await ma.invoiced_line_ids(db, current.org_id, order.id):
        raise HTTPException(409, "That item's work is already on an invoice")

    if not order.is_estimate:
        from backend.services.billing import assert_can_add_job
        await assert_can_add_job(db, current.org_id)                # Solo: new jobs a month
        await assert_asset_free(db, current.org_id, it.asset_id, exclude_order_id=order.id)   # Q27

    # The number before the stock, as when a job is created: the other way round the two can deadlock.
    number = await job_number(db, current.org_id, bool(order.is_estimate))
    await job_split.lock(db, order, [ln.ref_id for ln in lines if ln.order_item_id == it.id and ln.kind == "product"])
    lines = (await db.execute(in_job)).scalars().all()      # a delivery may have come in meanwhile
    status = await initial_job_status(db, current.org_id, is_estimate=bool(order.is_estimate),
                                      type_id=order.type_id)        # WO-06: one of the shop's statuses
    name = (await ma.item_names(db, current.org_id, [it.id])).get(it.id, ("Item", 0))[0]
    new = Order(order_number=number, org_id=current.org_id,
                client_id=order.client_id, device_id=it.asset_id, location_id=order.location_id,
                priority=order.priority, complaint=it.complaint or order.complaint,
                # CLI-02: not someone who has left since
                assigned_to_id=await active_employee_id(db, current.org_id, order.assigned_to_id),
                manager_id=await active_employee_id(db, current.org_id, order.manager_id), type_id=order.type_id,
                template_key=order.template_key, status=status, is_estimate=order.is_estimate,
                due_at=order.due_at, currency_code=order.currency_code, fx_rate=order.fx_rate,
                split_from_order_id=order.id)
    await new_job.begin_new_job(db, current, new)
    products = [ln for ln in lines if ln.kind == "product" and ln.ref_id]
    await job_split.move_stock(db, order, new, [ln for ln in products if ln.order_item_id == it.id],
                               [ln for ln in products if ln.order_item_id != it.id])
    it.order_id, it.sort_order = new.id, 0
    if line_ids:
        await db.execute(update(OrderLine).where(OrderLine.order_id == order.id, OrderLine.id.in_(line_ids))
                         .values(order_id=new.id))
        await db.execute(update(TimeEntry).where(TimeEntry.org_id == current.org_id, TimeEntry.order_id == order.id,
                                                 TimeEntry.order_line_id.in_(line_ids)).values(order_id=new.id))
    await db.execute(update(Recommendation).where(
        Recommendation.org_id == current.org_id, Recommendation.order_id == order.id,
        Recommendation.order_item_id == it.id).values(order_id=new.id))
    await db.flush()
    db.expire(order, ["lines"])
    await _recalc_order(db, order)
    await _recalc_order(db, new)
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.split_item",
                 entity_type="order", entity_id=new.id,
                 diff={"from": order.order_number, "to": new.order_number, "item": name})
    await log_system_event(db, current.org_id, "order", order.id, f"Split {name} into its own job {new.order_number}")
    await log_system_event(db, current.org_id, "order", new.id, f"Split from {order.order_number} ({name})")
    pushes = await new_job.seal_new_job(db, current, new, source="split", from_order=order.order_number)
    await db.commit()
    result = {"ok": True, "id": new.id, "order_number": new.order_number, "line_count": len(line_ids)}
    await new_job.after_new_job(db, current, new, pushes)
    return {**result, "items": await _list(db, order), **(await _links(db, order))}


class ContinueIn(BaseModel):
    complaint: Optional[str] = Field(None, max_length=5000)


@router.post("/{order_id}/continue", status_code=201)
async def continue_as_linked_job(order_id: str, data: ContinueIn, db: AsyncSession = Depends(get_db),
                                 current: Employee = Depends(require_perm("can_create_tickets"))):
    """Start a new job that carries on from this one — open or closed, e.g. the customer came back
    or the work needs a second visit. Same customer, device, location, type, people and job fields;
    a fresh status, no lines. Linked both ways.
    Re-review N2: the new job goes through the create pipeline (services/new_job): the plan's job
    limit, one open ticket per asset, a valid starting status, nobody who has left, the audit row,
    the "created" messages, commissions and automations."""
    from backend.routers.feed import log_system_event
    from backend.routers.orders import active_employee_id, assert_asset_free, initial_job_status, job_number
    from backend.services import locked_codes, new_job
    from backend.services.audit import record as _audit
    from backend.services.billing import assert_can_add_job
    order = await _order(db, current, order_id)
    if order.is_estimate:
        raise HTTPException(409, "Estimates can't be continued — create a job from the estimate instead")
    await assert_can_add_job(db, current.org_id)                      # Solo: new jobs a month
    await assert_asset_free(db, current.org_id, order.device_id)      # Q27: the asset may still be in
    status = await initial_job_status(db, current.org_id, type_id=order.type_id)
    complaint = (data.complaint or "").strip() or order.complaint
    new = Order(order_number=await job_number(db, current.org_id, False), org_id=current.org_id,
                client_id=order.client_id, device_id=order.device_id,
                location_id=order.location_id, priority=order.priority, complaint=complaint,
                assigned_to_id=await active_employee_id(db, current.org_id, order.assigned_to_id),   # CLI-02
                manager_id=await active_employee_id(db, current.org_id, order.manager_id),
                type_id=order.type_id,
                template_key=order.template_key, status=status, is_estimate=False,
                currency_code=order.currency_code, fx_rate=order.fx_rate,
                # an unlock code stays with the item, it isn't copied from job to job
                custom_data=locked_codes.without_codes(order.custom_data, await locked_codes.code_fields(
                    db, current.org_id, order.type_id)),
                continued_from_order_id=order.id)
    await new_job.begin_new_job(db, current, new)
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="order.continue",
                 entity_type="order", entity_id=new.id, diff={"from": order.order_number, "to": new.order_number})
    await log_system_event(db, current.org_id, "order", order.id, f"Continued in job {new.order_number}")
    await log_system_event(db, current.org_id, "order", new.id, f"Continued from job {order.order_number}")
    pushes = await new_job.seal_new_job(db, current, new, source="continue", from_order=order.order_number)
    await db.commit()
    result = {"ok": True, "id": new.id, "order_number": new.order_number}
    await new_job.after_new_job(db, current, new, pushes)
    return result


@router.get("/{order_id}/linked")
async def linked_jobs(order_id: str, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(get_current_employee)):
    """Every job linked to this one, this shop only."""
    order = await _order(db, current, order_id)

    from backend.services import scoping

    async def visible(rows):   # only jobs this person may open (own-jobs / location-limited roles)
        return [{"id": o.id, "order_number": o.order_number, "status": o.status}
                for o in rows if await scoping.can_view_order(db, current, o)]

    async def one(oid):
        if not oid:
            return None
        got = await visible((await db.execute(select(Order).where(
            Order.id == oid, Order.org_id == current.org_id))).scalars().all())
        return got[0] if got else None

    async def many(col):
        return await visible((await db.execute(select(Order).where(
            Order.org_id == current.org_id, col == order.id).order_by(Order.created_at))).scalars().all())
    return {"continued_from": await one(order.continued_from_order_id),
            "continued_in": await many(Order.continued_from_order_id),
            "split_from": await one(order.split_from_order_id),
            "split_off": await many(Order.split_from_order_id)}
