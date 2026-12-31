"""Where each part on a job is, line by line, from the stock and purchase records.

A line's `pending_stock` is what the job still waits for; the rest was taken from stock for it.
What a line waits for is matched, in this order, with: goods that came in for the job, stock held
for it, purchase orders placed for it, draft orders, and what is free on the shelf. Two lines for
the same product share those, first line first, as when a purchase order is raised from the job.

States: `taken` (all of it is with the job; `arrived` when it came on an order for the job),
`arrived` (came in, not taken yet), `held`, `ordered`, `draft`, `shelf` and `out`.
"""
from fastapi import HTTPException
from sqlalchemy import func, select

EPS = 1e-9


async def for_order(db, order, *, see_orders: bool) -> dict:
    """{line id: {state, missing, …}} for the job's stock-tracked parts. An estimate takes nothing from
    stock, so it has none. `see_orders`: name the purchase order (id and number)."""
    from backend.models import POLine, PurchaseOrder
    from backend.routers.orders import _held_for_job
    from backend.services import stock_rows
    lines = [ln for ln in order.lines if ln.kind == "product" and ln.ref_id]
    if order.is_estimate or not lines:
        return {}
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
    received = {p.part_id for p in pos if float(p.qty_received or 0) > EPS}
    waiting = {ln.ref_id for ln in lines if float(ln.pending_stock or 0) > EPS}
    held = await _held_for_job(db, order.org_id, order.id) if waiting else {}
    sources: dict = {}        # {part: [[state, units left, purchase order]]}
    for part in waiting:
        try:
            free = max(await stock_rows.free(db, part, order.location_id), 0.0)
        except HTTPException:      # stock this person can't reach: they can't use it
            free = 0.0
        mine = [p for p in pos if p.part_id == part and p.status in ("draft", "ordered", "partial")]
        coming = [[("draft" if p.status == "draft" else "ordered"),
                   float(p.qty_ordered or 0) - float(p.qty_received or 0), p] for p in mine]
        here = [["held", held.get(part, 0.0), None], ["shelf", free, None]]
        if part in received:
            here = [["arrived", held.get(part, 0.0) + free, None]]
        placed = [c for c in coming if c[0] == "ordered"]
        drafts = [c for c in coming if c[0] == "draft"]
        sources[part] = [*(here if part in received else here[:1]), *placed, *drafts,
                         *([] if part in received else here[1:])]
    out = {}
    for ln in lines:
        need = float(ln.pending_stock or 0)
        if need <= EPS:
            out[ln.id] = {"state": "taken", "missing": 0, "arrived": ln.ref_id in received}
            continue
        src = next((s for s in sources[ln.ref_id] if s[1] > EPS), None)
        row = {"state": src[0] if src else "out", "missing": need}
        if src:
            po = src[2]
            if po is not None:
                row["expected_at"] = po.expected_at.isoformat() if po.expected_at else None
                if see_orders:
                    row["po_id"], row["po_number"] = po.id, po.po_number
            left = need
            for s in sources[ln.ref_id]:
                use = min(left, max(s[1], 0.0))
                s[1] -= use
                left -= use
        out[ln.id] = row
    return out
