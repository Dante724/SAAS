"""Inventory's figures: what is running out, what is on its way, what the stock is worth, what doesn't
sell and what is kept for jobs.

Each figure here and the list it opens are the same query, so the number on the strip always equals
the rows behind it."""
from datetime import timedelta

from sqlalchemy import func, or_, select

from backend.models import (
    Part,
    PurchaseOrder,
    StockItemBatch,
    StockLevel,
    StockMovement,
    StockReservation,
    Supplier,
)
from backend.services import stock_places, valuation
from backend.services.dates import now_utc, shop_today
from backend.services.money import q2
from backend.services.stock_rows import TRACKED

PO_VIEWS = ("open", "late", "draft")
IDLE_DAYS = 90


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


def idle_query(org_id: str, places):
    """Ids of what is on the shelf and wasn't sold or used in a job for 90 days. Something the shop has
    had for less than that hasn't had its chance yet, so it isn't counted."""
    since = now_utc() - timedelta(days=IDLE_DAYS)
    went = select(StockMovement.part_id).join(Part, Part.id == StockMovement.part_id).where(
        Part.org_id == org_id, StockMovement.movement_type == "use", StockMovement.created_at >= since,
        *places.conds(StockMovement.location_id, StockMovement.warehouse_id))
    return in_stock_query(org_id, places).where(Part.created_at < since, Part.id.not_in(went))


def held_query(org_id: str, places):
    """Ids of the items with units kept for a job (a hold past its date keeps nothing)."""
    return select(StockReservation.part_id).join(Part, Part.id == StockReservation.part_id).where(
        StockReservation.org_id == org_id, StockReservation.released == False,  # noqa: E712
        StockReservation.order_id.is_not(None), StockReservation.qty > 0,
        or_(StockReservation.expires_at.is_(None), StockReservation.expires_at > now_utc()),
        Part.org_id == org_id, Part.active == True,  # noqa: E712
        *places.conds(StockReservation.location_id, StockReservation.warehouse_id)).distinct()


def side_query(side: str, org_id: str, places):
    """The ids behind Not sold in 90 days and Reserved for jobs."""
    return (idle_query if side == "idle" else held_query)(org_id, places)


async def unit_costs(db, org_id: str, part_ids, places) -> dict:
    """What a unit on the shelf cost, from the cost layers a sale would draw: Stock valuation's basis."""
    return await valuation.ledger_unit_costs(
        db, org_id, part_ids, conds=places.conds(StockItemBatch.location_id, StockItemBatch.warehouse_id))


def value(part, qty, costs: dict) -> float:
    unit = costs[part.id] if part.id in costs else valuation.unit_cost(part)
    return q2(max(float(qty or 0), 0) * unit)


async def stock_worth(db, org_id: str, places, ids=None) -> dict:
    """What the stock on the shelf cost (of `ids` only, when given)."""
    rows = (await db.execute(
        select(Part.id, Part.avg_cost, Part.cost_price, func.sum(StockLevel.qty_available).label("qty"))
        .join(StockLevel, StockLevel.part_id == Part.id)
        .where(Part.id.in_(in_stock_query(org_id, places) if ids is None else ids),
               *places.conds(StockLevel.location_id, StockLevel.warehouse_id))
        .group_by(Part.id, Part.avg_cost, Part.cost_price))).all()
    costs = await unit_costs(db, org_id, [r.id for r in rows], places)
    return {"value": q2(sum(value(r, r.qty, costs) for r in rows)), "products": len(rows)}


async def summary(db, current, *, purchasing: bool, worth: bool, holds: bool = False,
                  decides: bool = False) -> dict:
    """The figures in this person's bar (services/stock_bar) and, for purchasing, the orders' own three.
    One that isn't in the bar is null: not counted, and its amount never sent."""
    from backend.services import stock_bar
    from backend.services.home import low_stock_for
    places = await stock_places.places_for(db, current)
    org_id = current.org_id
    bar = await stock_bar.bar_for(db, current, {
        "low", "idle", *(("open", "late") if purchasing else ()), *(("worth",) if worth else ()),
        *(("held",) if holds else ())}, decides=decides)
    shown = bar.pop("shown")
    out = {"low": None, "out": None, "orders": None, "worth": None, "idle": None, "held": None, "bar": bar,
           "own_places": not places.all}     # the figures cover only the places this person works with
    if "low" in shown:
        low = (await low_stock_for(db, current)).subquery()
        out["low"], out["out"] = (await db.execute(select(
            func.count(), func.count().filter(low.c.qty <= 0)).select_from(low))).one()
    if purchasing:
        base = select(func.count()).select_from(PurchaseOrder).join(
            Supplier, PurchaseOrder.supplier_id == Supplier.id).where(
            Supplier.org_id == org_id, *places.conds(PurchaseOrder.location_id))
        out["orders"] = {v: (await db.execute(base.where(*await po_conds(db, org_id, v)))).scalar() or 0
                         for v in PO_VIEWS}
    if "worth" in shown:
        out["worth"] = await stock_worth(db, org_id, places)
    if "idle" in shown:
        ids = idle_query(org_id, places)
        out["idle"] = await stock_worth(db, org_id, places, ids) if worth else {
            "value": None, "products": (await db.execute(select(func.count()).select_from(ids.subquery()))).scalar() or 0}
    if "held" in shown:
        out["held"] = (await db.execute(select(func.count()).select_from(
            held_query(org_id, places).subquery()))).scalar() or 0
    return out


def po_search(text: str) -> list:
    """Order number, supplier, or a product on it."""
    from backend.models import POLine
    like = f"%{text.strip()}%"
    return [or_(PurchaseOrder.po_number.ilike(like), Supplier.name.ilike(like),
                PurchaseOrder.id.in_(select(POLine.po_id).join(Part, Part.id == POLine.part_id).where(
                    or_(Part.name.ilike(like), Part.sku.ilike(like)))))]
