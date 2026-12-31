"""Where each part on a job is, line by line, from the stock and purchase records.

A line's `pending_stock` is what the job still waits for (`missing`); the rest was taken from stock
for it. What a line waits for is matched, in this order, with: goods that came in for the job, stock
held for it, purchase orders placed for it, draft orders, and what is free on the shelf. Two lines for
the same product share those, first line first, as when a purchase order is raised from the job.

A line with everything: `{missing: 0, arrived}`; `arrived` when units that came on an order for the job
answer for the whole line. A line that takes nothing from stock: `{missing: 0, untracked}`. Any other: `{missing, from, short}`, where `from` lists each place units come
from (`state`: arrived, held, ordered, draft or shelf; `qty`) and `short` is what nothing answers for.
"""
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

EPS = 1e-9


async def _used_since_arrival(db, order, pos) -> dict:
    """{part: units the job took from stock since its first delivery came in}: those can be the
    delivered units. What it took earlier came off the shelf."""
    from backend.models import StockMovement
    rows = (await db.execute(
        select(StockMovement.part_id, StockMovement.ref_type, StockMovement.qty, StockMovement.created_at)
        .where(StockMovement.org_id == order.org_id, StockMovement.part_id.in_({p.part_id for p in pos}),
               or_(and_(StockMovement.ref_type == "po", StockMovement.ref_id.in_({p.id for p in pos}),
                        StockMovement.movement_type == "receive"),
                   and_(StockMovement.ref_type == "order", StockMovement.ref_id == order.id,
                        StockMovement.movement_type.in_(("use", "return"))))))).all()
    came: dict = {}
    for r in rows:
        if r.ref_type == "po":
            came[r.part_id] = min(came.get(r.part_id, r.created_at), r.created_at)
    out: dict = {}
    for r in rows:
        if r.ref_type == "order" and r.part_id in came and r.created_at >= came[r.part_id]:
            out[r.part_id] = out.get(r.part_id, 0.0) - float(r.qty or 0)
    return {part: max(n, 0.0) for part, n in out.items()}


async def for_order(db, order, *, see_orders: bool) -> dict:
    """{line id: where its units are} for the job's stock-tracked parts. An estimate takes nothing from
    stock, so it has none. `see_orders`: name the purchase order (id and number)."""
    from backend.models import POLine, PurchaseOrder
    from backend.routers.orders import _held_for_job
    from backend.services import stock_rows
    from backend.services.stock_consume import taken_qty, untracked_qty
    lines = [ln for ln in order.lines if ln.kind == "product" and ln.ref_id]
    if order.is_estimate or not lines:
        return {}
    # a product with no quantity (Track inventory off, now or when it was added) is never waited for
    counted = await stock_rows.tracked_ids(db, {ln.ref_id for ln in lines}, lock=False)
    loose = {ln.id: {"missing": 0, "untracked": True} for ln in lines
             if ln.ref_id not in counted or (untracked_qty(ln) and taken_qty(ln) + float(ln.pending_stock or 0) <= EPS)}
    lines = [ln for ln in lines if ln.id not in loose]
    if not lines:
        return loose
    parts = {ln.ref_id for ln in lines}
    # the same link as services/po_links: a line kept for another job is not this job's
    pos = (await db.execute(
        select(POLine.part_id, POLine.qty_ordered, POLine.qty_received, PurchaseOrder.id,
               PurchaseOrder.po_number, PurchaseOrder.status, PurchaseOrder.expected_at)
        .join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.org_id == order.org_id, POLine.part_id.in_(parts),
               PurchaseOrder.status.in_(("draft", "ordered", "partial", "received", "closed")),
               func.coalesce(POLine.reserved_order_id, PurchaseOrder.source_order_id) == order.id)
        .order_by(PurchaseOrder.expected_at.is_(None), PurchaseOrder.expected_at, PurchaseOrder.po_number))).all()
    received: dict = {}
    for p in pos:
        if float(p.qty_received or 0) > EPS:
            received[p.part_id] = received.get(p.part_id, 0.0) + float(p.qty_received)
    used = await _used_since_arrival(db, order, [p for p in pos if p.part_id in received]) if received else {}
    delivered = {part: min(n, received[part]) for part, n in used.items()}      # units with the job that came for it
    waiting = {ln.ref_id for ln in lines if float(ln.pending_stock or 0) > EPS}
    held = await _held_for_job(db, order.org_id, order.id) if waiting else {}
    sources: dict = {}        # {part: [[state, units left, purchase order]]}
    for part in waiting:
        try:
            free = max(await stock_rows.free(db, part, order.location_id), 0.0)
        except HTTPException:      # stock this person can't reach: they can't use it
            free = 0.0
        kept = max(held.get(part, 0.0), 0.0)
        came = min(max(received.get(part, 0.0) - delivered.get(part, 0.0), 0.0), kept + free)
        from_kept = min(came, kept)
        coming = {"ordered": [], "draft": []}
        for p in pos:
            if p.part_id == part and p.status in ("draft", "ordered", "partial"):
                state = "draft" if p.status == "draft" else "ordered"
                coming[state].append([state, float(p.qty_ordered or 0) - float(p.qty_received or 0), p])
        sources[part] = [["arrived", came, None], ["held", kept - from_kept, None], *coming["ordered"],
                         *coming["draft"], ["shelf", free - (came - from_kept), None]]
    out = loose
    for ln in lines:
        need = float(ln.pending_stock or 0)
        if need <= EPS:
            qty = float(ln.qty or 0)
            arrived = qty > EPS and delivered.get(ln.ref_id, 0.0) + EPS >= qty
            if arrived:
                delivered[ln.ref_id] -= qty
            out[ln.id] = {"missing": 0, "arrived": arrived}
            continue
        left, rows = need, []
        for s in sources[ln.ref_id]:
            use = min(left, s[1])
            if use <= EPS:
                continue
            s[1] -= use
            left -= use
            row = {"state": s[0], "qty": round(use, 4)}
            if s[2] is not None:
                row["expected_at"] = s[2].expected_at.isoformat() if s[2].expected_at else None
                if see_orders:
                    row["po_id"], row["po_number"] = s[2].id, s[2].po_number
            rows.append(row)
        out[ln.id] = {"missing": need, "from": rows, "short": round(left, 4) if left > EPS else 0}
    return out
