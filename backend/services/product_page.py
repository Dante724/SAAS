"""One page of the stock list: which products, in which order.

The screen shows fifty products at a time, filtered by what is in stock and sorted by any column. Here
the whole list is read as a few bare columns, so the full rows (photos, codes, bins, costs) are only
loaded for the page that is shown."""
from sqlalchemy import func, select

from backend.models import Category, Part, StockLevel
from backend.services import inventory_summary, valuation
from backend.services.margin import unit_margin_pct
from backend.services.stock_tracking import is_tracked

AVAIL = ("in", "out", "low")
COST_SORTS = ("cost_price", "stock_value")
PRICE_SORTS = ("sell_price", "margin")
SORTS = ("name", "category", "qty_available", "qty_reserved", *COST_SORTS, *PRICE_SORTS)


def _available(row, avail) -> bool:
    if not is_tracked(row):
        return avail == "in"            # no quantity is kept: always there to use, never low or out
    if avail == "in":
        return row.qty > 0
    return row.qty <= 0 if avail == "out" else row.qty <= (row.min_stock or 0)


async def _sort_key(db, org_id, rows, sort, places):
    if sort == "category":
        names = dict((await db.execute(select(Category.id, Category.name).where(Category.org_id == org_id))).all())
        return lambda r: (names.get(r.category_id) or "").lower() or None
    if sort == "stock_value":
        costs = await inventory_summary.unit_costs(db, org_id, [r.id for r in rows if r.qty > 0], places)
        return lambda r: inventory_summary.value(r, r.qty, costs)
    return {"cost_price": valuation.unit_cost,
            "margin": lambda r: unit_margin_pct(r.sell_price, r.avg_cost, r.cost_price),
            "qty_available": lambda r: r.qty, "qty_reserved": lambda r: r.reserved,
            "sell_price": lambda r: r.sell_price}.get(sort)


async def ordered(db, org_id: str, q, places, *, avail=None, sort=None, desc=False, stock_at=(),
                  only_held=False) -> tuple[list, int]:
    """(ids in order, how many there were before `avail`). `q` selects the products, `stock_at` narrows
    the shelves that count, `only_held` leaves out what none of those shelves holds."""
    held = (select(StockLevel.part_id, func.sum(StockLevel.qty_available).label("qty"),
                   func.sum(StockLevel.qty_reserved).label("reserved"))
            .where(StockLevel.org_id == org_id, *places.conds(StockLevel.location_id, StockLevel.warehouse_id), *stock_at)
            .group_by(StockLevel.part_id).subquery())
    rows = (await db.execute(
        q.with_only_columns(Part.id, Part.name, Part.category_id, Part.cost_price, Part.avg_cost, Part.sell_price,
                            Part.min_stock, Part.track_inventory, func.coalesce(held.c.qty, 0).label("qty"),
                            func.coalesce(held.c.reserved, 0).label("reserved"))
        .outerjoin(held, held.c.part_id == Part.id))).all()
    if only_held:
        rows = [r for r in rows if r.qty or r.reserved]
    matches = len(rows)
    if avail:
        rows = [r for r in rows if _available(r, avail)]
    rows.sort(key=lambda r: ((r.name or "").lower(), r.id), reverse=desc and sort in (None, "name"))
    key = await _sort_key(db, org_id, rows, sort, places)
    if key:                                   # equal ones stay by name; what has no value goes last
        known = [(key(r), r) for r in rows]
        blank = [r for v, r in known if v is None]
        known = sorted((x for x in known if x[0] is not None), key=lambda x: x[0], reverse=desc)
        rows = [r for _, r in known] + blank
    return [r.id for r in rows], matches
