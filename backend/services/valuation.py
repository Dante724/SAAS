"""What stock on hand is worth, defined once.

A product's stock is valued at one cost basis: its moving-average cost (`Part.avg_cost`, kept by
services/stock_posting on every receipt), else its list cost (`cost_price`) when no average has been
set yet. The product's Details tab and its Stock tab read it here, so they can't disagree (design
audit BUG-04: Details showed 0 where the Stock tab showed 80,000).

The stock-value *reports* (Stock valuation, Stock levels, Assortment) go one step further and value
on-hand stock at its **batch-ledger cost** — the weighted average of the product's live FIFO cost
layers (`ledger_unit_costs`), the very cost sales and write-offs draw. Valuing at a single moving
average instead let the Stock valuation report drift from the batch ledger (blocker B-01: the report
read 2,325 where the batches held 2,050), because FIFO consumption takes specific layers while the
moving average does not. A product whose on-hand units predate cost layers has no live layer, so the
reports fall back to this moving-average `unit_cost` for it — the same fallback the layers use — and
the figure never silently drops to zero.
"""
from backend.services.money import q2


def unit_cost(part) -> float:
    """The cost one unit of `part` is valued at (0 when there's no part or no cost at all)."""
    if part is None:
        return 0.0
    return float(part.avg_cost or part.cost_price or 0)


def cost_or_blank(*candidates) -> "float | None":
    """B6 — the cost to put on a PO line WHEN WE PRICE IT OURSELVES (never a cost a person typed):
    the first strictly-positive candidate, else None. Call it with a product (``cost_or_blank(part)``)
    to try its moving average then its list cost, or with already-computed figures
    (``cost_or_blank(line.cost_price)``) to normalise them.

    Returning None — not 0 — for a never-priced product is the whole point: a blank line books in at
    the product's last known cost on receipt (or is refused when there is none), so an auto-raised or
    copied purchase order can't silently book stock in free. A real typed 0 (a free line) must bypass
    this helper and stay 0.

    NOT the same as ``stock_posting.known_cost(db, part)``: that one is async, looks at live FIFO
    batches, and returns 0.0 (never None) — it answers "what did a unit cost" for a receipt already
    being posted. This one is sync, reads only the product's two cost fields, and returns None so a
    blank PO line stays blank.
    """
    for c in candidates:
        if c is None:
            continue
        # a Part (has avg_cost / cost_price) expands to its two cost fields, average first
        if hasattr(c, "avg_cost") or hasattr(c, "cost_price"):
            av = getattr(c, "avg_cost", None)
            cp = getattr(c, "cost_price", None)
            got = cost_or_blank(av, cp)
            if got is not None:
                return got
            continue
        try:
            v = float(c)
        except (TypeError, ValueError):
            continue
        if v > 0:
            return v
    return None


def stock_value(part, qty) -> float:
    """`qty` units of `part` at its valuation cost, to the cent."""
    return q2(float(qty or 0) * unit_cost(part))


async def ledger_unit_costs(db, org_id, part_ids, *, conds=()) -> dict:
    """{part_id: unit cost} valuing on-hand stock the way sales and write-offs cost it: the
    weighted average of the product's live FIFO cost layers (`StockItemBatch`) in scope. Pass
    `conds` (e.g. reports' warehouse/branch scope) to count only the layers in reach.

    A product with no live layer is absent from the result — value it at `unit_cost(part)`, the
    moving-average fallback the layers themselves use for units received before cost layers existed.
    Because a receipt adds a layer for exactly the units it brings in and sales/write-offs draw the
    layers and the shelf together, on-hand quantity equals live-layer quantity for a covered product;
    so `qty_on_hand * this` reconciles to the cent with the batch ledger
    (sum of qty_remaining * unit_cost) — the basis the stock-value reports must match (blocker B-01).
    """
    from sqlalchemy import func, select

    from backend.models import StockItemBatch
    ids = [p for p in set(part_ids) if p]
    out: dict = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        rows = (await db.execute(
            select(StockItemBatch.part_id,
                   func.sum(StockItemBatch.qty_remaining),
                   func.sum(StockItemBatch.qty_remaining * StockItemBatch.unit_cost))
            .where(StockItemBatch.org_id == org_id, StockItemBatch.part_id.in_(chunk),
                   StockItemBatch.qty_remaining > 0, *conds)
            .group_by(StockItemBatch.part_id))).all()
        for pid, qty, val in rows:
            qf = float(qty or 0)
            if qf > 0:
                out[pid] = float(val or 0) / qf
    return out
