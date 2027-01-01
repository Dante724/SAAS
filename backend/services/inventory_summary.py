"""Inventory's three questions: what is running out, what is on its way, what is the stock worth.

Each figure here and the list it opens are the same query, so the number on the strip always equals
the rows behind it."""
from sqlalchemy import func, or_, select

from backend.models import Part, PurchaseOrder, StockItemBatch, StockLevel, Supplier
from backend.services import stock_places, valuation
from backend.services.dates import shop_today
from backend.services.money import q2
from backend.services.stock_rows import TRACKED

PO_VIEWS = ("open", "late", "draft")


async def po_conds(db, org_id: str, view: str) -> list:
    """Purchase orders in one view. Open: placed, with goods still to come. Late: open and expected
    before today on the shop's calendar (due today isn't late)."""
    if view == "draft":
        return [PurchaseOrder.status == "draft"]
    conds = [PurchaseOrder.status.in_(("ordered", "partial"))]
    if view == "late":
        from datetime import datetime, time
        conds += [PurchaseOrder.expected_at.is_not(None),
                  PurchaseOrder.expected_at < datetime.combine(await shop_today(db, org_id), time.min)]
    return conds


def in_stock_query(org_id: str, places):
    """Ids of the tracked items with units on the shelf where this person works, variants included."""
    return (select(StockLevel.part_id).join(Part, Part.id == StockLevel.part_id)
            .where(Part.org_id == org_id, Part.active == True, TRACKED,  # noqa: E712
                   *places.conds(StockLevel.location_id, StockLevel.warehouse_id))
            .group_by(StockLevel.part_id).having(func.sum(StockLevel.qty_available) > 0))


async def unit_costs(db, org_id: str, part_ids, places) -> dict:
    """What a unit on the shelf cost, from the cost layers a sale would draw: Stock valuation's basis."""
    return await valuation.ledger_unit_costs(
        db, org_id, part_ids, conds=places.conds(StockItemBatch.location_id, StockItemBatch.warehouse_id))


def value(part, qty, costs: dict) -> float:
    unit = costs[part.id] if part.id in costs else valuation.unit_cost(part)
    return q2(max(float(qty or 0), 0) * unit)


async def stock_worth(db, org_id: str, places) -> dict:
    rows = (await db.execute(
        select(Part.id, Part.avg_cost, Part.cost_price, func.sum(StockLevel.qty_available).label("qty"))
        .join(StockLevel, StockLevel.part_id == Part.id)
        .where(Part.id.in_(in_stock_query(org_id, places)),
               *places.conds(StockLevel.location_id, StockLevel.warehouse_id))
        .group_by(Part.id, Part.avg_cost, Part.cost_price))).all()
    costs = await unit_costs(db, org_id, [r.id for r in rows], places)
    return {"value": q2(sum(value(r, r.qty, costs) for r in rows)), "products": len(rows)}


async def summary(db, current, *, purchasing: bool, worth: bool) -> dict:
    from backend.services.home import low_stock_for
    places = await stock_places.places_for(db, current)
    low = (await low_stock_for(db, current)).subquery()
    n_low, n_out = (await db.execute(select(
        func.count(), func.count().filter(low.c.qty <= 0)).select_from(low))).one()
    out = {"low": n_low, "out": n_out, "orders": None, "worth": None,
           "own_places": not places.all}     # the figures cover only the places this person works with
    if purchasing:
        base = select(func.count()).select_from(PurchaseOrder).join(
            Supplier, PurchaseOrder.supplier_id == Supplier.id).where(
            Supplier.org_id == current.org_id, *places.conds(PurchaseOrder.location_id))
        out["orders"] = {v: (await db.execute(base.where(*await po_conds(db, current.org_id, v)))).scalar() or 0
                         for v in PO_VIEWS}
    if worth:
        out["worth"] = await stock_worth(db, current.org_id, places)
    return out


def po_search(text: str) -> list:
    """Order number, supplier, or a product on it."""
    from backend.models import POLine
    like = f"%{text.strip()}%"
    return [or_(PurchaseOrder.po_number.ilike(like), Supplier.name.ilike(like),
                PurchaseOrder.id.in_(select(POLine.po_id).join(Part, Part.id == POLine.part_id).where(
                    or_(Part.name.ilike(like), Part.sku.ilike(like)))))]
