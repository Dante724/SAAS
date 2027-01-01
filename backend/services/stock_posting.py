"""Single source of truth for stock inflow.

Every path that brings stock in — manual postings, PO receipts, (later) returns and
transfers — routes one line through `apply_receipt_line` so quantity, movement audit,
FIFO cost layer, and moving-average cost are computed *the same way every time*. Before
this existed, postings and PO-receive each did their own thing and disagreed on the WAC
basis and on whether a cost layer was created.
"""
from decimal import Decimal

from sqlalchemy import func, select

from backend.models import Part, StockLevel, StockMovement
from backend.services.money import q2, q4


async def _lock_part(db, part: Part) -> None:
    """Row-lock `part` and reload it, so a moving-average update reads the average and on-hand
    another receipt just committed (two concurrent receipts otherwise each weight against the old
    average and the later write wins). Lock order: the part, then its stock rows.
    FOR NO KEY UPDATE, not FOR UPDATE: a draw holds the stock rows when it writes its movement, which
    references the part (FOR KEY SHARE), so a plain FOR UPDATE here deadlocked with it."""
    await db.execute(select(Part).where(Part.id == part.id)
                     .with_for_update(key_share=True).execution_options(populate_existing=True))


async def lock_parts(db, part_ids, *, alone: bool = False) -> None:
    """Row-lock several parts in id order before a multi-line receipt or recost, so two documents
    holding the same products in a different line order can't deadlock on `_lock_part`.
    `alone` (a merge) also waits for everything being written that points at them, such as a job line
    not saved yet."""
    ids = sorted({p for p in part_ids if p})
    if ids:
        await db.execute(select(Part.id).where(Part.id.in_(ids)).order_by(Part.id)
                         .with_for_update(key_share=not alone))


async def known_cost(db, part: Part) -> float:
    """What a unit on the shelf cost. An average of 0 is real when everything in stock came in free;
    otherwise it means "never recorded" and the catalog cost stands in."""
    if part.avg_cost:
        return float(part.avg_cost)
    from backend.models import StockItemBatch
    left, paid = (await db.execute(select(func.count(), func.coalesce(func.max(StockItemBatch.unit_cost), 0)).where(
        StockItemBatch.part_id == part.id, StockItemBatch.qty_remaining > 0))).one()
    return 0.0 if left and not paid else float(part.cost_price or 0)


async def apply_receipt_line(
    db, *, org_id: str, part: Part, location_id: str, qty: float, unit_cost: float,
    created_by_id: str | None = None, ref_type: str = "posting", ref_id: str | None = None,
    bin_id: str | None = None, serials: list[str] | None = None,
    create_batch: bool = True, set_last_cost: bool = False, expiry_date=None, lot: str | None = None,
    supplier_id: str | None = None, movement_type: str = "receive", warehouse_id: str | None = None,
    cost_known: bool = False, out: dict | None = None,
    loose: bool = False, batch_id: str | None = None,
) -> float:
    """Post `qty` of `part` into `location_id` at `unit_cost`. Returns the unit cost used.

    - Moving-average cost is always weighted against **global** on-hand (all locations),
      matching how `avg_cost` is a single per-part column.
    - A FIFO `StockItemBatch` layer is born per receipt (so exact-COGS fulfilment works),
      plus one `SerializedItem` per provided serial.
    - `set_last_cost` also refreshes `part.cost_price` (postings do; PO-receive leaves it).
    - `expiry_date` dates the cost layer for FEFO (expiry-tracked products).
    - Serials are expected already checked by `serial_intake.validate_intake`.
    - ii144c: no bin given → the location warehouse's default bin, when one is set. `loose` keeps it
      in no bin instead. Each unit records
      its supplier and supplier-warranty end date (the product's supplier warranty from today).
    - `movement_type` names the audit row (a manual count-in is an `adjust`, not a `receive`);
      `warehouse_id` tags the movement and the cost layer (default: the stock row's warehouse).
    - `batch_id` names the cost layer (a posting's line and its layer share one id, so undoing the
      delivery finds exactly what it brought in).
    - `out`, when given, gets `out["batch"]`: the cost layer this receipt created (None without
      one) — a caller that answers with its id must not go looking for "the newest layer".
    """
    from backend.services import stock_rows
    await stock_rows.require_tracked(db, part, doing="no stock can be added")
    if bin_id:
        await stock_rows.check_bin(db, org_id, location_id, bin_id)
    elif not loose:
        bin_id = await stock_rows.default_bin(db, org_id, location_id, warehouse_id)

    # Global moving-average: weight existing on-hand (across ALL locations) against the
    # incoming qty at this receipt's unit cost. Only move the average when a real cost is
    # supplied — a zero-cost line must not drag the average to zero — unless the caller says 0 is
    # the real cost (`cost_known`: a free PO line, opening stock entered at 0).
    if unit_cost or cost_known:
        await _lock_part(db, part)
        on_hand = (await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
            .where(StockLevel.part_id == part.id))).scalar() or 0
        # Audit INV-01: units that aren't there carry no cost. A negative on-hand (older data, an
        # import undo) weighted in turned avg 10 + 2 @ 20 into 30; nothing on the shelf → the receipt's cost.
        on_hand = max(float(on_hand), 0.0)
        old_avg = await known_cost(db, part)
        denom = on_hand + qty
        part.avg_cost = q4(((on_hand * old_avg) + (qty * unit_cost)) / denom) if denom else unit_cost
        if set_last_cost:
            part.cost_price = unit_cost

    # ii144a: the exact (product, location, bin) row — the old code reused the location's single row
    # and only tagged it with the first bin, so a later bin transfer made a second row and crashed here.
    if bin_id:      # a bin is in its own warehouse, whatever the caller named
        warehouse_id = await stock_rows.warehouse_for(db, location_id, bin_id)
    row = await stock_rows.add(db, part.id, location_id, qty, bin_id=bin_id,
                               warehouse_id=None if bin_id else await stock_rows.elsewhere(db, location_id, warehouse_id))
    # QA fix D: the movement and the cost layer say which warehouse the stock went into (they were
    # NULL for postings and PO receipts, so valuation showed a separate "—" warehouse).
    warehouse_id = row.warehouse_id or warehouse_id or await stock_rows.warehouse_for(db, location_id, bin_id)

    db.add(StockMovement(part_id=part.id, location_id=location_id, bin_id=bin_id,
                         movement_type=movement_type, qty=qty, unit_cost=unit_cost if unit_cost or cost_known else None,
                         warehouse_id=warehouse_id,
                         created_by_id=created_by_id, ref_type=ref_type, ref_id=ref_id))

    if out is not None:
        out["batch"] = None
    if create_batch:
        from backend.models import SerializedItem, StockItemBatch
        batch = StockItemBatch(**({"id": batch_id} if batch_id else {}), org_id=org_id, part_id=part.id, location_id=location_id,
                               warehouse_id=warehouse_id, bin_id=bin_id, po_id=ref_id if ref_type == "po" else None,
                               unit_cost=Decimal(str(unit_cost)), qty_received=Decimal(str(qty)),
                               qty_remaining=Decimal(str(qty)), expiry_date=expiry_date,
                               lot_number=(lot or "").strip()[:40] or None)
        db.add(batch)
        await db.flush()
        if out is not None:
            out["batch"] = batch
        from datetime import timedelta

        from backend.models import _uuid
        from backend.services import serial_log
        from backend.services.dates import shop_today
        # The warranty runs from the day the shop received it, on the receiving branch's clock.
        until = (await shop_today(db, org_id, location_id) + timedelta(days=int(part.supplier_warranty_days))
                 if part.supplier_warranty_days and serials else None)
        for sn in (serials or [])[:int(qty)]:
            unit = SerializedItem(id=_uuid(), org_id=org_id, part_id=part.id, serial_number=sn, bin_id=bin_id,
                                  location_id=location_id, batch_id=batch.id,
                                  po_id=ref_id if ref_type == "po" else None, supplier_id=supplier_id,
                                  supplier_warranty_until=until,
                                  unit_cost=Decimal(str(unit_cost)), status="in_stock")
            db.add(unit)
            serial_log.record(db, unit, "received", ref_type=ref_type, ref_id=ref_id, actor_id=created_by_id)
    return unit_cost


async def undo_posting(db, doc, *, actor_id: str | None = None) -> list[str]:
    """Take a delivery typed in by mistake back out: its stock, its cost layers and units, its effect
    on the products' cost and what the shop owes the supplier for it. Refused (409, nothing changes)
    once any of it was sold, used or moved to another warehouse, or is held for a job. Returns the
    products whose selling price the delivery set (the price before it isn't known). The caller has
    claimed the document (status `deleted`) and commits."""
    from fastapi import HTTPException

    from backend.models import Posting, PostingLine, SerializedItem, StockItemBatch, Supplier
    from backend.services import serial_log, stock_rows
    lines = (await db.execute(select(PostingLine).where(PostingLine.posting_id == doc.id)
                              .order_by(PostingLine.part_id, PostingLine.id))).scalars().all()
    await lock_parts(db, [ln.part_id for ln in lines])
    priced = []
    for ln in lines:
        part = (await db.execute(select(Part).where(Part.id == ln.part_id)
                                 .execution_options(populate_existing=True))).scalar_one()
        gone = HTTPException(409, f"Can't undo {doc.number}: some of \u201c{part.name}\u201d was already used, sold or "
                                  "moved. Correct what is left with a write-off or a stock take.")
        qty = float(ln.qty)
        layer = (await db.execute(select(StockItemBatch).where(StockItemBatch.id == ln.id))).scalar_one_or_none()
        if layer is None:
            raise gone
        here = await stock_rows.rows(db, part.id, layer.location_id, lock=True)
        layer = (await db.execute(select(StockItemBatch).where(StockItemBatch.id == ln.id)
                                  .with_for_update().execution_options(populate_existing=True))).scalar_one()
        units = (await db.execute(select(SerializedItem).where(SerializedItem.batch_id == layer.id)
                                  .with_for_update().execution_options(populate_existing=True))).scalars().all()
        if layer.qty_remaining != layer.qty_received or any(u.status != "in_stock" for u in units):
            raise gone
        rows = [r for r in here if not layer.warehouse_id or r.warehouse_id == layer.warehouse_id]
        on_hand = float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
            StockLevel.part_id == part.id))).scalar() or 0)
        old_avg = await known_cost(db, part)
        try:
            taken = await stock_rows.draw(db, part.id, layer.location_id, qty, bin_id=layer.bin_id, only=rows)
        except stock_rows.NotEnoughStock:
            raise gone
        have, held = await stock_rows.totals(db, part.id, layer.location_id)
        if have + 1e-6 < held:
            raise HTTPException(409, f"Can't undo {doc.number}: some of \u201c{part.name}\u201d is held for a job. "
                                     "Release it first.")
        for bin_id, n in taken:
            db.add(StockMovement(part_id=part.id, location_id=layer.location_id, bin_id=bin_id,
                                 warehouse_id=layer.warehouse_id, movement_type="posting_undone", qty=-n,
                                 unit_cost=layer.unit_cost, ref_type="posting", ref_id=doc.id, created_by_id=actor_id))
        cost = float(layer.unit_cost or 0)
        layer.qty_remaining = Decimal("0")
        for u in units:
            u.status = "written_off"
            serial_log.record(db, u, "written_off", ref_type="posting", ref_id=doc.id,
                              label="Delivery undone", actor_id=actor_id)
        await db.flush()
        # The cost goes back to what the rest of the stock cost. The layers say it best: goods sold
        # since then left at the average this delivery had moved.
        rest = on_hand - qty
        left, value = (await db.execute(select(
            func.coalesce(func.sum(StockItemBatch.qty_remaining), 0),
            func.coalesce(func.sum(StockItemBatch.qty_remaining * StockItemBatch.unit_cost), 0)).where(
            StockItemBatch.part_id == part.id, StockItemBatch.qty_remaining > 0))).one()
        if rest > 1e-6 and abs(float(left) - rest) < 1e-6:
            before = float(value) / float(left)
        else:
            before = max(on_hand * old_avg - qty * cost, 0) / rest if rest > 1e-6 else 0
        last = (await db.execute(select(StockItemBatch.unit_cost).outerjoin(
            PostingLine, PostingLine.id == StockItemBatch.id).outerjoin(
            Posting, Posting.id == PostingLine.posting_id).where(
            StockItemBatch.part_id == part.id, StockItemBatch.id != layer.id,
            func.coalesce(Posting.status, "posted") == "posted", func.coalesce(Posting.id, "") != doc.id)
            .order_by(StockItemBatch.received_at.desc()).limit(1))).scalar()
        if q2(part.cost_price or 0) == q2(ln.unit_cost or 0):       # not changed by hand since
            part.cost_price = q2(last) if last is not None else q2(before) if before else part.cost_price
        part.avg_cost = q4(before) if rest > 1e-6 else 0
        if ln.markup_pct is not None:
            priced.append(part.name)
    if doc.supplier_id and doc.total:
        sup = (await db.execute(select(Supplier).where(Supplier.id == doc.supplier_id))).scalar_one_or_none()
        if sup:
            from backend.services.ledger import adjust_supplier_ap
            await adjust_supplier_ap(db, doc.org_id, sup, -float(doc.total), entry_type="posting",
                                     note=f"Delivery {doc.number} undone", ref_type="posting", ref_id=doc.id,
                                     created_by_id=actor_id)
    return priced


async def apply_cost_adjustment(
    db, *, org_id: str, part: Part, add_cost_total: float,
    po_id: str | None = None, created_by_id: str | None = None, note: str | None = None,
    received_qty: float | None = None,
) -> dict:
    """144ap — landed-cost recost. Add `add_cost_total` (e.g. a freight bill that landed after
    the goods) to the inventory value of `part` WITHOUT changing quantity.

    With `po_id` + `received_qty` (the PO's units of this part received so far) the cost belongs
    to those units only (QA fix D): `add_cost_total / received_qty` per unit, landing on the PO's
    units still on hand (its FIFO layers). The share of units already sold or used is sunk COGS
    and is not pushed into inventory, and other stock (opening stock, other POs) is not touched.
    Without them: spread over everything on hand (the older behaviour).

    - The moving average (`avg_cost`) rises by what landed, over global on-hand.
    - The PO's remaining FIFO layers rise by the per-unit amount, so exact COGS carries it too.
    - A zero-qty `recost` StockMovement records it.
    Returns {applied, on_hand, expensed}: `applied` landed on inventory, `expensed` went to units
    already gone.
    """
    if not add_cost_total:
        return {"applied": 0.0, "on_hand": 0.0, "expensed": 0.0}
    from backend.models import StockItemBatch
    await _lock_part(db, part)
    rows = (await db.execute(select(StockLevel).where(StockLevel.part_id == part.id))).scalars().all()
    on_hand = float(sum(r.qty_available or 0 for r in rows))
    if on_hand <= 0:
        return {"applied": 0.0, "on_hand": 0.0, "expensed": q2(add_cost_total)}   # nothing on hand to revalue
    loc_id = next((r.location_id for r in rows if (r.qty_available or 0) > 0), rows[0].location_id if rows else None)

    layers_q = (select(StockItemBatch).where(StockItemBatch.part_id == part.id, StockItemBatch.qty_remaining > 0)
                .with_for_update().execution_options(populate_existing=True))   # unit_cost += …: locked, fresh
    if po_id and received_qty and received_qty > 0:
        add_per_unit = add_cost_total / received_qty
        po_layers = (await db.execute(layers_q.where(StockItemBatch.po_id == po_id))).scalars().all()
        has_po_layers = (await db.execute(select(StockItemBatch.id).where(
            StockItemBatch.part_id == part.id, StockItemBatch.po_id == po_id).limit(1))).scalar_one_or_none()
        if has_po_layers:
            left = min(float(sum(float(b.qty_remaining or 0) for b in po_layers)), on_hand)
        else:      # received before cost layers existed: assume the PO's units are what's left first
            left = min(float(received_qty), on_hand)
        layers = po_layers
    else:
        add_per_unit = add_cost_total / on_hand
        left = on_hand
        layers = (await db.execute(layers_q.where(StockItemBatch.po_id == po_id) if po_id else layers_q)).scalars().all()
    applied = add_per_unit * left
    if applied:
        part.avg_cost = q4((part.avg_cost or part.cost_price or 0) + applied / on_hand)
    for b in layers:
        b.unit_cost = (b.unit_cost or Decimal("0")) + Decimal(str(q4(add_per_unit)))

    from backend.services import stock_rows
    db.add(StockMovement(part_id=part.id, location_id=loc_id, movement_type="recost", qty=0,
                         warehouse_id=await stock_rows.warehouse_for(db, loc_id) if loc_id else None,
                         unit_cost=q4(add_per_unit), created_by_id=created_by_id,
                         ref_type="po" if po_id else "recost", ref_id=po_id))
    return {"applied": q2(applied), "on_hand": on_hand, "expensed": q2(add_cost_total - applied)}


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
