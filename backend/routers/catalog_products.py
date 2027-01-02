"""Catalog master (Phase F) — the My Company > Products surface.

Holds the product *definitions* (cards, variants, categories) and catalog-side
operations: serialize toggle (irreversible, Orderry rule), Orderry-style
write-off (serial -> specific serials, non-serial -> qty with FEFO when expiry
tracking is on), barcode generation, and Excel import/export. Stock *balances*
and movements continue to live under /api/inventory.
"""
import asyncio
import base64
import binascii
import io
import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update as sa_update
from sqlalchemy.orm import defer
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import (
    Part, StockLevel, SerializedItem,
    Category, Employee,
)
from backend.services.auth import assert_perm, get_current_employee, permission_refused, require_perm, require_perm_any
from backend.routers.forms import resolve_custom_data
from backend.services import inventory_summary, product_codes, product_page, stock_rows, stock_tracking
from backend.services.money import MAX_MONEY, q2
from backend.services.owned import get_owned_or_404, require_unique_name
from backend.services.redact import assert_sees_prices, can_see_costs, can_see_prices, drop_cost_fields, hide_prices
from backend.services import valuation
from backend.services.stock_rows import is_tracked
from backend.core.spreadsheet import (
    MAX_XLSX_BYTES, open_xlsx, parse_off_loop, safe_row, unguard_cell, xlsx_data_rows,
)
from backend.services.import_cells import MAX_IMPORT_COLS
from backend.services.money import Pct, Qty  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/catalog", tags=["catalog-products"])


# ── Categories (shared tree: product|service|bundle) ─────────────────────────
async def _category_counts(db, org_id, entity_type="product"):
    if entity_type == "bundle":
        from backend.models import Bundle
        rows = (await db.execute(select(Bundle.category_id, func.count()).where(
            Bundle.org_id == org_id, Bundle.category_id.isnot(None), Bundle.active == True)  # noqa: E712
            .group_by(Bundle.category_id))).all()
        return {cid: n for cid, n in rows}
    if entity_type == "service":
        from backend.models import Service
        rows = (await db.execute(select(Service.category_id, func.count()).where(
            Service.org_id == org_id, Service.category_id.isnot(None), Service.active == True)  # noqa: E712
            .group_by(Service.category_id))).all()
        return {cid: n for cid, n in rows}
    rows = (await db.execute(select(Part.category_id, func.count()).where(
        Part.org_id == org_id, Part.category_id.isnot(None), Part.active == True)  # noqa: E712
        .group_by(Part.category_id))).all()
    return {cid: n for cid, n in rows}


async def category_and_below(db, org_id, cid) -> set:
    """This category's id and every id below it: what a category filter covers."""
    kids: dict = {}
    for i, parent in (await db.execute(select(Category.id, Category.parent_id).where(
            Category.org_id == org_id))).all():
        kids.setdefault(parent, []).append(i)
    out, stack = set(), [cid]
    while stack:
        nid = stack.pop()
        if nid not in out:
            out.add(nid)
            stack.extend(kids.get(nid, []))
    return out


# Service categories open to whoever edits services; products and kits stay with the stock right.
_category_editor = require_perm_any("can_manage_inventory", "can_edit_labors")


async def _assert_category_kind(db, current, entity_type) -> None:
    if entity_type != "service":
        await assert_perm(db, current, "can_manage_inventory")


async def _category_tree(db, org_id, entity_type, template_key=None):
    rows = (await db.execute(select(Category).where(
        Category.org_id == org_id, Category.entity_type == entity_type))).scalars().all()
    if template_key:
        # a template sees its own categories plus the shared (null-template) ones
        rows = [c for c in rows if (c.template_key or None) in (None, template_key)]
    counts = await _category_counts(db, org_id, entity_type)
    by_parent: dict = {}
    for c in rows:
        by_parent.setdefault(c.parent_id, []).append(c)

    def build(pid):
        out = []
        for c in sorted(by_parent.get(pid, []), key=lambda x: x.name.lower()):
            kids = build(c.id)
            own = counts.get(c.id, 0)
            out.append({"id": c.id, "name": c.name, "auto_deduct": c.auto_deduct,
                        "template_key": c.template_key, "own_count": own,
                        "count": own + sum(k["count"] for k in kids), "children": kids})
        return out
    return build(None)


@router.get("/categories")
async def list_categories(entity_type: str = Query("product"),
                          template_key: Optional[str] = None,
                          db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(get_current_employee)):
    if entity_type not in ("product", "service", "bundle"):
        raise HTTPException(400, "entity_type must be product|service|bundle")
    return {"entity_type": entity_type,
            "tree": await _category_tree(db, current.org_id, entity_type, template_key)}


async def _sync_part_category_name(db, org_id, part):
    """Keep the denormalized Part.category name in step with category_id, so the POS
    and inventory (which group by the name string) reflect the managed tree."""
    if part.category_id:
        cat = (await db.execute(select(Category).where(
            Category.id == part.category_id, Category.org_id == org_id))).scalar_one_or_none()
        part.category = cat.name if cat else part.category
    else:
        part.category = None


class CategoryIn(BaseModel):
    entity_type: str = "product"
    name: str
    parent_id: Optional[str] = None
    auto_deduct: bool = False
    template_key: Optional[str] = None


@router.post("/categories", status_code=201)
async def create_category(data: CategoryIn, db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(_category_editor)):
    if data.entity_type not in ("product", "service", "bundle"):
        raise HTTPException(400, "entity_type must be product|service|bundle")
    await _assert_category_kind(db, current, data.entity_type)
    name = (data.name or "").strip()
    if not name:
        raise HTTPException(400, "Category name is required")
    if data.parent_id:
        await get_owned_or_404(db, Category, data.parent_id, current.org_id, "parent category",
                               extra=(Category.entity_type == data.entity_type,))
    await require_unique_name(db, Category, current.org_id, name, "category", extra=(
        Category.entity_type == data.entity_type, Category.parent_id.is_(None) if not data.parent_id
        else Category.parent_id == data.parent_id))
    c = Category(org_id=current.org_id, entity_type=data.entity_type, name=name,
                 parent_id=data.parent_id or None, auto_deduct=data.auto_deduct,
                 template_key=(data.template_key or None))
    db.add(c); await db.commit(); await db.refresh(c)
    return {"id": c.id, "name": c.name, "entity_type": c.entity_type,
            "parent_id": c.parent_id, "template_key": c.template_key, "count": 0}


class CategoryPatch(BaseModel):
    name: Optional[str] = None
    parent_id: Optional[str] = None
    template_key: Optional[str] = None


@router.patch("/categories/{cid}")
async def update_category(cid: str, data: CategoryPatch, db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(_category_editor)):
    c = (await db.execute(select(Category).where(
        Category.id == cid, Category.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Category not found")
    await _assert_category_kind(db, current, c.entity_type)
    sent = data.model_fields_set
    new_name = data.name.strip() if data.name is not None and data.name.strip() else c.name
    parent = (data.parent_id or None) if "parent_id" in sent else c.parent_id
    # a rename or a move must not land next to a sibling of the same name; re-saving as-is is fine
    await require_unique_name(db, Category, current.org_id, new_name, "category", exclude_id=c.id,
                              current_name=c.name if parent == c.parent_id else None, extra=(
        Category.entity_type == c.entity_type,
        Category.parent_id.is_(None) if not parent else Category.parent_id == parent))
    if data.name is not None and data.name.strip():
        old = c.name
        c.name = data.name.strip()
        # keep product name-mirrors in sync after a rename
        parts = (await db.execute(select(Part).where(
            Part.org_id == current.org_id, Part.category_id == cid, Part.category == old))).scalars().all()
        for p in parts:
            p.category = c.name
        from backend.models import Service
        await db.execute(sa_update(Service).where(Service.org_id == current.org_id, Service.category_id == cid)
                         .values(category=c.name[:100]).execution_options(synchronize_session=False))
    if "parent_id" in sent:
        if data.parent_id == cid:
            raise HTTPException(400, "A category can't be its own parent")
        # 144bc security: block moving a node under one of its own descendants (would orphan a subtree)
        if data.parent_id:
            await get_owned_or_404(db, Category, data.parent_id, current.org_id, "parent category",
                                   extra=(Category.entity_type == c.entity_type,))
            if data.parent_id in await category_and_below(db, current.org_id, cid):
                raise HTTPException(400, "Can't move a category under one of its own sub-categories")
        c.parent_id = data.parent_id or None
    if "template_key" in sent:
        c.template_key = data.template_key or None
    await db.commit()
    return {"id": c.id, "name": c.name, "parent_id": c.parent_id, "template_key": c.template_key}


@router.delete("/categories/{cid}")
async def delete_category(cid: str, db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(_category_editor)):
    c = (await db.execute(select(Category).where(Category.id == cid, Category.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Category not found")
    await _assert_category_kind(db, current, c.entity_type)
    # block delete if in use — the tree is shared across products, services AND bundles,
    # so all three must be checked or a service/bundle category delete would orphan rows.
    # Archived items don't count (no screen shows them); they just lose the category.
    from backend.models import Service, Bundle
    kids = (await db.execute(select(func.count()).select_from(Category).where(Category.parent_id == cid))).scalar() or 0
    used = 0
    for m in (Part, Service, Bundle):
        used += (await db.execute(select(func.count()).select_from(m).where(
            m.category_id == cid, m.active == True))).scalar() or 0  # noqa: E712
    if kids or used:
        raise HTTPException(409, "Category is in use (has sub-categories, products, services or bundles) — move them first")
    for m in (Part, Service, Bundle):
        gone = {"category_id": None} if m is Bundle else {"category_id": None, "category": None}
        await db.execute(sa_update(m).where(m.org_id == current.org_id, m.category_id == cid)
                         .values(**gone).execution_options(synchronize_session=False))
    await db.delete(c); await db.commit()
    return {"ok": True}


async def _resolve_category_path(db, org_id, path: str) -> Optional[str]:
    """Resolve / create a 'A > B > C' product category path, return leaf id."""
    if not path:
        return None
    parent = None
    for name in [p.strip() for p in path.split(">") if p.strip()]:
        existing = (await db.execute(select(Category).where(
            Category.org_id == org_id, Category.entity_type == "product",
            Category.name == name, Category.parent_id == parent))).scalar_one_or_none()
        if not existing:
            existing = Category(org_id=org_id, entity_type="product", name=name, parent_id=parent)
            db.add(existing); await db.flush()
        parent = existing.id
    return parent


# ── Product master ───────────────────────────────────────────────────────────
_FULL = object()


def _ser_product(p: Part, qty=0.0, reserved=0.0, variant_count=0, image=_FULL, has_image=None, costs=None) -> dict:
    """`image`: what goes in image_data — the full photo by default; lists pass a small thumbnail
    (and `has_image`) so a catalogue of photos isn't sent whole on every list."""
    img = p.image_data if image is _FULL else image
    from backend.services.margin import unit_margin_pct
    margin = unit_margin_pct(p.sell_price, p.avg_cost, p.cost_price)
    return {"id": p.id, "name": p.name, "code": p.code, "sku": p.sku, "mpn": p.mpn, "barcode": p.barcode,
            "barcode_type": p.barcode_type, "brand": p.brand, "category_id": p.category_id,
            "description": p.description, "default_supplier_id": p.default_supplier_id,
            "uom": p.uom, "cost_price": p.cost_price, "avg_cost": p.avg_cost, "sell_price": p.sell_price,
            "min_stock": p.min_stock, "serialized": p.serialized, "expiry_tracking": p.expiry_tracking,
            "weight": p.weight, "dimensions": p.dimensions, "image_data": img,
            "has_image": bool(img) if has_image is None else has_image,
            "warranty_days": p.warranty_days, "repair_price": p.repair_price or 0,
            "supplier_warranty_days": p.supplier_warranty_days, "parent_id": p.parent_id,
            "variant_attrs": p.variant_attrs, "variant_count": variant_count,
            "custom_data": p.custom_data or {},
            "compatibility_json": p.compatibility_json or {},
            "margin_pct": margin, "qty_available": qty, "qty_reserved": reserved,
            # BUG-04: the cost basis and value the Stock tab and stock reports use (services/valuation),
            # so Details never multiplies a raw avg_cost of 0 for stock that has no average yet.
            # `costs`: what the units on the shelf cost by their own layers, as Stock valuation counts.
            "unit_cost": q2(costs[p.id] if costs and p.id in costs else valuation.unit_cost(p)),
            "stock_value": inventory_summary.value(p, qty, costs or {}),
            "low_stock": is_tracked(p) and qty <= (p.min_stock or 0), "active": p.active,
            "track_inventory": is_tracked(p)}


async def _stock_for(db, part_id, warehouse_id=None, wh_location_id=None, reach=None):
    q = select(StockLevel).where(StockLevel.part_id == part_id)
    from backend.services import warehouses as _whs
    if reach is not None:          # SEC-04: only warehouses the person can reach
        q = q.where(_whs.reach_clause(reach))
    if warehouse_id:
        # Match the warehouse's own rows, plus location-level rows (warehouse_id NULL) for the
        # same location — postings/sales write location-keyed stock, so a warehouse filter must
        # include those or it hides most on-hand (same split handled in the stocktake engine).
        cond = StockLevel.warehouse_id == warehouse_id
        if wh_location_id:
            cond = cond | ((StockLevel.warehouse_id.is_(None)) & (StockLevel.location_id == wh_location_id))
        q = q.where(cond)
    sls = (await db.execute(q)).scalars().all()
    return sum(s.qty_available for s in sls), sum(s.qty_reserved for s in sls)


@router.get("/products")
async def list_products(search: Optional[str] = None, category_id: Optional[str] = None,
                        warehouse_id: Optional[str] = None, include_variants: bool = False,
                        bin_id: Optional[str] = None,      # only products with stock in this bin ("none" = in no bin)
                        low_stock: bool = False,           # only what Home counts as low or out of stock, variants too
                        in_stock: bool = False,            # only what the strip's "Stock worth" adds up, variants too
                        side: Optional[Literal["idle", "held"]] = None,     # the strip's other figures, variants too
                        q_: Optional[str] = Query(None, alias="q"),     # QA E6: `q` is the usual name
                        # PERF-12: an optional page (no limit = the whole catalogue, as before)
                        limit: Optional[int] = Query(None, ge=1, le=1000), skip: int = Query(0, ge=0),
                        # the stock list's own page: what is available, the column's order, every id of it
                        avail: Optional[Literal["in", "low", "out"]] = None,
                        sort: Optional[str] = None, dir: Literal["asc", "desc"] = "asc",  # noqa: A002
                        ids_only: bool = False,
                        ids: Optional[str] = Query(None, max_length=8000),     # these products, comma-separated
                        tracked: bool = False,                                 # only those with a quantity
                        db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    search = search or q_
    from backend.services import stock_places
    places = await stock_places.places_for(db, current)
    if not (low_stock or in_stock or side):        # the plain list keeps showing what every branch holds
        places = stock_places.Places(None, places.reach)
    q = select(Part).where(Part.org_id == current.org_id, Part.active == True)  # noqa: E712
    if low_stock:
        from backend.services.home import low_stock_for
        q = q.where(Part.id.in_((await low_stock_for(db, current)).with_only_columns(Part.id)))
    elif in_stock:
        q = q.where(Part.id.in_(inventory_summary.in_stock_query(current.org_id, places)))
    elif side:
        q = q.where(Part.id.in_(inventory_summary.side_query(side, current.org_id, places)))
    elif not include_variants and ids is None:
        q = q.where(Part.parent_id.is_(None))  # base products only
    if ids is not None:
        q = q.where(Part.id.in_([i for i in ids.split(",") if i][:200]))
    if tracked:
        q = q.where(stock_rows.TRACKED)
    if search and search.strip():
        q = q.where(product_codes.list_search(current.org_id, search))   # + extra barcodes (ii144a)
    if category_id:       # with everything filed below it
        q = q.where(Part.category_id.in_(await category_and_below(db, current.org_id, category_id)))
    wh_location_id = None
    if warehouse_id:
        from backend.models import Warehouse
        wh_location_id = (await db.execute(select(Warehouse.location_id).where(
            Warehouse.id == warehouse_id, Warehouse.org_id == current.org_id))).scalar_one_or_none()
    if bin_id:
        here = [StockLevel.location_id == wh_location_id] if wh_location_id else []
        q = q.where(Part.id.in_(select(StockLevel.part_id).where(
            StockLevel.bin_id.is_(None) if bin_id == "none" else StockLevel.bin_id == bin_id,
            StockLevel.qty_available > 0, *here)))
    paged = bool(limit is not None or skip)
    total = matches = None
    order: dict = {}
    if avail or sort or ids_only:
        by = await _may_sort(db, current, sort)
        order_ids, matches = await product_page.ordered(
            db, current.org_id, q, places, avail=avail, sort=by, desc=bool(by) and dir == "desc",
            stock_at=[_in_warehouse(warehouse_id, wh_location_id)] if warehouse_id else (), only_held=bool(warehouse_id))
        if ids_only:
            return {"ids": order_ids, "total": len(order_ids)}
        total = len(order_ids)
        page = order_ids[skip:skip + limit] if limit is not None else order_ids[skip:]
        order = {pid: i for i, pid in enumerate(page)}
        q = select(Part).where(Part.org_id == current.org_id, Part.id.in_(page))
    elif paged and not warehouse_id:
        total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        q = q.order_by(Part.name, Part.id).offset(skip).limit(limit)
    else:
        q = q.order_by(Part.name, Part.id)
    rows = (await db.execute(q.options(defer(Part.image_data)))).scalars().all()
    if order:
        rows = sorted(rows, key=lambda p: order[p.id])
    # Stock and variant counts for the whole page in two grouped queries (this used to be two
    # queries per product — ~2,000 round trips for a 1,000-item catalogue).
    ids = [p.id for p in rows]
    stock: dict = {}
    variants: dict = {}
    extras: dict = {}
    if ids:
        sq = select(StockLevel.part_id, func.coalesce(func.sum(StockLevel.qty_available), 0),
                    func.coalesce(func.sum(StockLevel.qty_reserved), 0)).where(StockLevel.part_id.in_(ids))
        if warehouse_id:
            sq = sq.where(_in_warehouse(warehouse_id, wh_location_id))
        # SEC-04: on-hand only at warehouses the person can reach
        sq = sq.where(*places.conds(StockLevel.location_id, StockLevel.warehouse_id))
        stock = {pid: (qty, res) for pid, qty, res in (await db.execute(sq.group_by(StockLevel.part_id))).all()}
        variants = dict((await db.execute(select(Part.parent_id, func.count()).where(
            Part.parent_id.in_(ids)).group_by(Part.parent_id))).all())
        from backend.models import ProductBarcode
        for pid, code in (await db.execute(select(ProductBarcode.part_id, ProductBarcode.barcode).where(
                ProductBarcode.org_id == current.org_id, ProductBarcode.part_id.in_(ids),
                ProductBarcode.is_main == False))).all():  # noqa: E712
            extras.setdefault(pid, []).append(code)
    thumbs = await _thumbnails(db, ids)
    from backend.services import bin_picks
    costs = await inventory_summary.unit_costs(db, current.org_id, ids, places)
    in_bins = await bin_picks.bins_of(db, ids) if await bin_picks.enabled(db, current.org_id) else {}
    out = []
    for p in rows:
        # warehouse_id scopes the stock figure to one warehouse; parts with no stock there drop out.
        qty, res = stock.get(p.id, (0, 0))
        if warehouse_id and qty == 0 and res == 0:
            continue
        out.append({**_ser_product(p, qty, res, variants.get(p.id, 0), image=thumbs.get(p.id),
                                   has_image=p.id in thumbs, costs=costs),
                    "extra_barcodes": extras.get(p.id, []),   # ii144a: the list's search finds them
                    "bins": in_bins.get(p.id, [])})           # where it sits, in the order it is drawn
    if total is None:
        # one warehouse's view drops the parts with nothing there, so its page is cut after that
        total = len(out)
        if paged:
            out = out[skip:skip + limit] if limit is not None else out[skip:]
    if not await can_see_prices(db, current, till=True):
        out = [hide_prices(r) for r in out]
    res = {"items": out, "total": total}
    if matches is not None:
        res["matches"] = matches          # how many there are whatever is in stock: "3 match, but they aren't shown"
    return res


def _in_warehouse(warehouse_id, location_id):
    """Shelf rows of one warehouse, and the location's own rows that name no warehouse."""
    cond = StockLevel.warehouse_id == warehouse_id
    if location_id:
        cond = cond | ((StockLevel.warehouse_id.is_(None)) & (StockLevel.location_id == location_id))
    return cond


async def _may_sort(db, current, sort: Optional[str]) -> Optional[str]:
    """The column to sort by. One this person doesn't see would give its figures away by the order."""
    from backend.services.redact import can_see_costs
    if sort not in product_page.SORTS or (
            sort in product_page.COST_SORTS + ("margin",) and not await can_see_costs(db, current)) or (
            sort in product_page.PRICE_SORTS and not await can_see_prices(db, current, till=True)):
        return None
    return sort


async def _checked_mpn(db, org_id, mpn, exclude_id=None) -> Optional[str]:
    """Normalise an MPN (trimmed, blank = none) and refuse one another active product of this
    org already uses — two cards with one MPN make scans and supplier imports ambiguous."""
    v = (mpn or "").strip()[:64] or None
    if v:
        q = select(Part).where(Part.org_id == org_id, Part.active == True,  # noqa: E712
                               func.lower(Part.mpn) == v.lower())
        if exclude_id:
            q = q.where(Part.id != exclude_id)
        clash = (await db.execute(q)).scalars().first()
        if clash:
            raise HTTPException(409, f"MPN {v} is already used by {clash.name}")
    return v


async def commit_mpn_safe(db) -> None:
    """Commit; a concurrent save that slipped past the app checks hits a unique index → plain 409
    (MPN here; barcode / SKU / the rest via core/db_errors.py)."""
    from sqlalchemy.exc import IntegrityError

    from backend.core.db_errors import unique_violation_message
    try:
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        msg = unique_violation_message(e)
        if msg:
            raise HTTPException(409, msg)
        raise


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    code: Optional[str] = Field(None, max_length=100)
    sku: Optional[str] = Field(None, max_length=100)
    mpn: Optional[str] = Field(None, max_length=64)   # opa: manufacturer part number
    barcode: Optional[str] = Field(None, max_length=100)
    barcode_type: str = "code128"
    brand: Optional[str] = None
    description: Optional[str] = None
    default_supplier_id: Optional[str] = None
    category_id: Optional[str] = None
    uom: str = "pcs"
    cost_price: float = Field(0.0, ge=0, lt=MAX_MONEY)     # W3-D: past the column is a 422, not a 500
    sell_price: float = Field(0.0, ge=0, lt=MAX_MONEY)
    repair_price: Optional[float] = Field(None, ge=0, lt=MAX_MONEY)   # price on a work order; blank/0 = store price
    min_stock: int = Field(0, ge=0)
    serialized: bool = False
    expiry_tracking: bool = False
    track_inventory: Optional[bool] = None      # off: no quantity, sold and used freely (services/stock_tracking)
    weight: Optional[float] = Field(None, ge=0)
    dimensions: Optional[str] = None
    image_data: Optional[str] = None
    warranty_days: int = Field(0, ge=0)
    supplier_warranty_days: int = Field(0, ge=0)
    custom_data: Optional[dict] = None
    compatibility_json: Optional[dict] = None   # 144jt: {"fits": [{brand, model?}]}

    # Identity fields are trimmed before they're checked or saved: " abc-1 " and "abc-1" are one
    # SKU, and a name of spaces is no name (min_length then refuses it).
    @field_validator("name", "code", "sku", "mpn", "barcode", "brand", mode="before")
    @classmethod
    def _trim(cls, v):
        if isinstance(v, str):
            v = v.strip()
        return v

    @field_validator("code", "sku", "mpn", "barcode", "brand")
    @classmethod
    def _blank_is_none(cls, v):
        return v or None


# ── Product photo (data URL) ─────────────────────────────────────────────────
# The drawer shrinks a photo to ~800px JPEG before upload, so a real one is well under this.
MAX_IMAGE_BYTES = 400 * 1024
_IMAGE_HEAD = re.compile(r"^data:image/(jpeg|jpg|png|webp);base64,", re.I)


def _checked_image(value: Optional[str]) -> Optional[str]:
    """A product photo as stored: a JPEG / PNG / WebP data URL of at most MAX_IMAGE_BYTES.
    Blank clears it. 422 for another type, 413 for a bigger one."""
    if value is None or not str(value).strip():
        return None
    v = str(value).strip()
    if not _IMAGE_HEAD.match(v):
        raise HTTPException(422, "The photo must be a JPEG, PNG or WebP image")
    b64 = v.split(",", 1)[1]
    if len(b64) * 3 // 4 > MAX_IMAGE_BYTES:
        raise HTTPException(413, f"The photo is too large — up to {MAX_IMAGE_BYTES // 1024} KB "
                                 "(the product drawer shrinks photos for you)")
    try:
        base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "The photo couldn't be read")
    return v


_THUMBS: dict = {}          # part id -> ((length, sample), thumbnail data URL | None)
THUMB_EDGE = 96
_TILES: dict = {}           # the same for the counter's tiles, which show a photo larger
TILE_EDGE = 320


def _make_thumb(data_url: str, edge: int = THUMB_EDGE) -> Optional[str]:
    """A small JPEG for list rows and the POS grid (a few KB instead of the full photo)."""
    try:
        from PIL import Image

        from backend.services.images import open_capped
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=False)
        # Header first: over the decode cap is no thumbnail (a big JPEG opens at a lower scale).
        img, _ = open_capped(raw, draft_edge=edge * 2)
        img.thumbnail((edge, edge))
        if img.mode not in ("RGB", "L"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
            img = bg
        out = io.BytesIO()
        img.convert("RGB").save(out, "JPEG", quality=70)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
    except Exception:  # noqa: BLE001 — an unreadable photo just shows no thumbnail
        return None


# When PIL can't read a photo (a format or variant it lacks, a truncated file) the browser often
# still can, so the list sends the photo itself, up to this size; past it, a plain grey tile, so
# the row still shows that the product has a photo (the product view has the full one).
THUMB_FALLBACK_MAX = 160_000      # characters of data URL (~120 KB)
THUMB_PLACEHOLDER = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4"
                     "nGN49OIDAAVqAru/zcVKAAAAAElFTkSuQmCC")          # 1x1 slate-200 PNG


def _thumb_fallback(data_url: Optional[str]) -> Optional[str]:
    if not data_url:
        return None
    return data_url if len(data_url) <= THUMB_FALLBACK_MAX else THUMB_PLACEHOLDER


async def _thumbnails(db, ids: list, tiles: bool = False) -> dict:
    """{part id: thumbnail} for the products that have a photo. The full photos are read only for
    rows whose photo changed since the last list (keyed by length + a sample of the data). `tiles`: the larger size."""
    if not ids:
        return {}
    sig = {pid: (n, sample) for pid, n, sample in (await db.execute(select(
        Part.id, func.length(Part.image_data), func.substr(Part.image_data, 200, 48)).where(
        Part.id.in_(ids), Part.image_data.is_not(None), Part.image_data != ""))).all()}
    cache, most = (_TILES, 1_500) if tiles else (_THUMBS, 20_000)
    out = {pid: cache[pid][1] for pid, k in sig.items() if cache.get(pid, (None,))[0] == k}
    stale = [pid for pid in sig if pid not in out]
    if stale:
        if len(cache) > most:
            cache.clear()
        photos = (await db.execute(select(Part.id, Part.image_data).where(Part.id.in_(stale)))).all()
        # N-6: decoding and resizing a page of full photos (PIL) is CPU work: on a cold cache (after
        # a deploy, per worker) it blocked the event loop for every shop. It runs on a worker thread.
        make = (lambda data: _make_thumb(data, TILE_EDGE)) if tiles else _make_thumb
        made = await asyncio.to_thread(lambda: [(pid, make(data or "") or _thumb_fallback(data))
                                                for pid, data in photos])
        for pid, thumb in made:
            cache[pid] = (sig[pid], thumb)
            out[pid] = thumb
    return out


@router.post("/products", status_code=201)
async def create_product(data: ProductIn, request: Request, db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(require_perm("can_create_products"))):
    """QA 12-13 bug 5: the drawer sends one Idempotency-Key per opened form, so a double-click
    (or a retried request) gets the first product back instead of a second one."""
    from backend.services.idempotency import run_once
    return await run_once(db, current.org_id, request, "catalog.products.create", data.model_dump(),
                          lambda: _create_product(data, db, current))


async def _create_product(data: ProductIn, db: AsyncSession, current: Employee):
    # ii144a: SKU and barcode are always unique; the shop's chosen identifier (name by default) too.
    data.barcode = _checked_barcode(data.barcode_type if data.barcode_type in BARCODE_TYPES else None,
                                    product_codes.clean(data.barcode))
    await product_codes.ensure_identity_free(db, current.org_id, name=data.name, sku=data.sku,
                                             barcode=data.barcode, code=data.code, barcode_type=data.barcode_type)
    from backend.routers.forms import check_entity_required
    await check_entity_required(db, current.org_id, "product", data)   # built-ins the product form requires
    if data.category_id:
        await get_owned_or_404(db, Category, data.category_id, current.org_id, "category")
    payload = data.model_dump()
    payload["mpn"] = await _checked_mpn(db, current.org_id, data.mpn)
    payload["image_data"] = _checked_image(data.image_data)
    payload["repair_price"] = q2(data.repair_price or 0)
    if not await can_see_costs(db, current):
        drop_cost_fields(payload)          # can't see costs, can't set them
    # enforce required custom fields (Settings → Forms → Products) on create
    payload["custom_data"] = await resolve_custom_data(
        db, current.org_id, "product", payload.get("custom_data"), creating=True)
    if payload["track_inventory"] is None:
        payload.pop("track_inventory")
    stock_tracking.check_new(data.track_inventory, data.serialized, data.expiry_tracking)
    p = Part(org_id=current.org_id, **payload)
    await _sync_part_category_name(db, current.org_id, p)
    await product_codes.fill_new_product(db, p)
    db.add(p); await commit_mpn_safe(db); await db.refresh(p)
    return _with_barcode_warning(_ser_product(p), p.barcode)


class BulkProductsIn(BaseModel):
    ids: list[str]
    action: str                       # category | price | delete
    category_id: Optional[str] = None
    price_pct: Optional[Pct] = None  # adjust by +/- percent
    price_set: Optional[float] = None  # set absolute price
    write_off_remaining: bool = False  # delete: write off what's still in stock, then archive


@router.post("/products/bulk")
async def bulk_products(data: BulkProductsIn, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(require_perm("can_manage_inventory"))):
    """Build 144ap — bulk actions from the Products multi-select: move to a category,
    adjust price, or soft-delete (write-off keeps history)."""
    if not data.ids:
        raise HTTPException(422, "No products selected")
    # H-06: bulk reprice and re-categorise edit the catalog, so they need the edit right (not just
    # "manage inventory"); a bulk delete/archive needs the delete right.
    if data.action == "delete":
        await assert_perm(db, current, "can_delete_products")
    elif data.action in ("price", "category"):
        await assert_perm(db, current, "can_edit_products")
    if data.action == "price":
        await assert_sees_prices(db, current)
    if data.action == "category" and data.category_id:
        await get_owned_or_404(db, Category, data.category_id, current.org_id, "category")
    parts = (await db.execute(select(Part).where(
        Part.id.in_(data.ids), Part.org_id == current.org_id))).scalars().all()
    n = 0
    blocked: list[str] = []
    blocked_items: list[dict] = []    # why each was kept: {id, name, reason, in_stock}

    def _keep(p, reason, in_stock=0.0):
        blocked.append(p.name)
        blocked_items.append({"id": p.id, "name": p.name, "reason": reason, "in_stock": in_stock})
    if data.action == "delete" and data.write_off_remaining:
        from backend.services import stock_locks
        await stock_locks.hold_parts(db, [p.id for p in parts])      # `write_off_remaining` empties each one
    for p in parts:
        if data.action == "category":
            p.category_id = data.category_id or None
            await _sync_part_category_name(db, current.org_id, p)
        elif data.action == "price":
            if data.price_set is not None:
                p.sell_price = q2(float(data.price_set))
            elif data.price_pct is not None:
                p.sell_price = q2((p.sell_price or 0) * (1 + float(data.price_pct) / 100))
        elif data.action == "delete":
            # 144co: never silently orphan a job kit — skip parts still in use, report them.
            from backend.services.catalog_links import catalog_usage
            if await catalog_usage(db, current.org_id, "product", p.id):
                _keep(p, "Used in a bundle or job kit. Remove it there first")
                continue
            # on an open job / estimate / PO: it would vanish from those screens. Checked before any
            # write-off, so a product that stays active keeps its stock.
            reason = await product_codes.in_use_blocker(db, current.org_id, p)
            if reason:
                _keep(p, reason)
                continue
            from backend.services import stock_archive        # still in stock: same rule as inventory
            if data.write_off_remaining:
                try:   # per product: a write-off refused halfway leaves nothing behind
                    async with db.begin_nested():
                        await stock_archive.write_off_remaining(db, current, p)
                except HTTPException as e:
                    _keep(p, e.detail)
                    continue
            if await stock_archive.archive_blocker(db, current.org_id, p):
                have = float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
                                                .where(StockLevel.part_id == p.id))).scalar() or 0)
                _keep(p, f"{have:g} still in stock", in_stock=have)
                continue
            p.active = False
        else:
            raise HTTPException(400, "Unknown action")
        n += 1
    await db.commit()
    return {"ok": True, "count": n, "blocked": blocked, "blocked_items": blocked_items}


# ── Excel export / import ────────────────────────────────────────────────────
# MPN (opa) goes last so existing sheets keep their column positions; import matches by header.
_COLS = ["Code", "SKU", "Barcode", "Name", "Category", "UoM", "Cost price",
         "Sell price", "Min stock", "Customer warranty (days)", "Serialized", "MPN", "Track inventory"]


# Old header -> current header, so sheets exported before a rename still import.
_OLD_COLS = {"Client warranty (days)": "Customer warranty (days)"}

_FIELD_COL = {"code": "Code", "sku": "SKU", "barcode": "Barcode", "category_id": "Category", "uom": "UoM",
              "cost_price": "Cost price", "sell_price": "Sell price", "min_stock": "Min stock",
              "warranty_days": "Customer warranty (days)", "serialized": "Serialized"}


class ProductExportIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=5000)


@router.get("/products/export")
async def export_products(db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(require_perm("can_export_products"))):
    """The whole catalogue as Excel. F15: needs "Export products", is logged and tells the owner."""
    return await _export_products(db, current, None)


@router.post("/products/export")
async def export_selected_products(data: ProductExportIn, db: AsyncSession = Depends(get_db),
                                   current: Employee = Depends(require_perm("can_export_products"))):
    """F15: the list's "Export selected", built here (ids in the body) so it gets the same right,
    activity row and owner alert as the whole export. Ids of another shop are ignored."""
    return await _export_products(db, current, data.ids)


async def _export_products(db: AsyncSession, current: Employee, ids: Optional[list]):
    import openpyxl
    from backend.services.whole_export import logged_export
    q = select(Part).where(Part.org_id == current.org_id, Part.parent_id.is_(None))
    if ids is not None:
        q = q.where(Part.id.in_(ids))
    rows = (await db.execute(q)).scalars().all()
    # category id -> path
    cats = {c.id: c for c in (await db.execute(select(Category).where(
        Category.org_id == current.org_id, Category.entity_type == "product"))).scalars().all()}
    def path(cid):
        names = []
        while cid and cid in cats:
            names.append(cats[cid].name); cid = cats[cid].parent_id
        return " > ".join(reversed(names))
    show_cost = await can_see_costs(db, current)     # the cost and price columns stay empty otherwise
    show_price = await can_see_prices(db, current, till=True)
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Products"; ws.append(_COLS)
    for p in rows:
        ws.append(safe_row([p.code, p.sku, p.barcode, p.name, path(p.category_id), p.uom, p.cost_price if show_cost else None,
                            p.sell_price if show_price else None, p.min_stock, p.warranty_days, "yes" if p.serialized else "no", p.mpn,
                            "yes" if is_tracked(p) else "no"]))
    buf = io.BytesIO(); await asyncio.to_thread(wb.save, buf); buf.seek(0)
    await logged_export(db, current, action="product.export", entity_type="product",
                        what="selected products" if ids is not None else "products",
                        counts={"products": len(rows)})
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": 'attachment; filename="products.xlsx"'})


class _RowError(Exception):
    pass


def _num(v, label: str, *, integer: bool = False):
    """A sheet cell as a number ≥ 0 (blank = 0) — _RowError with the column name otherwise."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return 0
    try:
        n = float(str(v).strip().replace(",", ".")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        raise _RowError(f"{label} “{v}” isn't a number")
    if n != n or n in (float("inf"), float("-inf")):
        raise _RowError(f"{label} “{v}” isn't a number")
    if n < 0:
        raise _RowError(f"{label} can't be negative")
    if integer:
        if n != int(n):
            raise _RowError(f"{label} must be a whole number")
        return int(n)
    return q2(n)


def _text(v) -> Optional[str]:
    """A code cell as text: a whole-number cell without its “.0”, trimmed, blank = None."""
    if isinstance(v, float) and v == int(v):
        v = int(v)
    return product_codes.clean(v)


def _read_products_sheet(raw: bytes) -> list:
    """(sheet row number, cell values) of the active sheet's non-blank rows, bounded like every
    import (core/spreadsheet.xlsx_data_rows). Runs in parse_off_loop's threads."""
    wb = open_xlsx(raw)
    try:
        return list(xlsx_data_rows(wb.active, MAX_IMPORT_COLS))
    finally:
        wb.close()


@router.post("/products/import")
async def import_products(file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                          current: Employee = Depends(require_perm("can_manage_inventory"))):
    """Create / update products from an Excel sheet. Each row is checked on its own: good rows are
    imported, bad ones come back as {row, message} (sheet row numbers). Nothing imports → 409.
    New products need the right to create them and changes the right to edit them, as everywhere else;
    prices this person can't see are left as they are."""
    from backend.services.auth import has_perm
    may_create = await has_perm(db, current, "can_create_products")
    may_edit = await has_perm(db, current, "can_edit_products")
    if not (may_create or may_edit):
        raise permission_refused("can_edit_products")
    hidden = set()
    if not await can_see_costs(db, current):
        hidden.add("cost_price")
    if not await can_see_prices(db, current):
        hidden.add("sell_price")
    sheet = await parse_off_loop(_read_products_sheet, await file.read(MAX_XLSX_BYTES + 1))
    first = sheet[0][1] if sheet and sheet[0][0] == 1 else ()       # the header is row 1
    header = [str(v).strip() if v is not None else "" for v in first]
    idx = {name: header.index(name) for name in _COLS if name in header}
    for old, new in _OLD_COLS.items():      # a sheet exported before a column was renamed
        if new not in idx and old in header:
            idx[new] = header.index(old)
    if "Name" not in idx:
        raise HTTPException(400, "Import file must have a 'Name' column")
    created = updated = 0
    errors: list[dict] = []
    # Pass 1 — read + check every row on its own (no writes yet).
    rows: list[dict] = []
    for rownum, row in (sheet[1:] if first else sheet):
        cells = [unguard_cell(v) for v in row]

        def g(col, cells=cells):
            i = idx.get(col)
            return cells[i] if i is not None and i < len(cells) else None
        name = _text(g("Name"))
        if not name:
            if any(c not in (None, "") for c in cells):
                errors.append({"row": rownum, "message": "Name is empty"})
            continue
        try:
            if len(name) > 300:
                raise _RowError("Name is longer than 300 characters")
            sku, code = _text(g("SKU")), _text(g("Code"))
            for label, v in (("SKU", sku), ("Code", code)):
                if v and len(v) > 100:
                    raise _RowError(f"{label} is longer than 100 characters")
            try:
                barcode, bc_type = product_codes.sheet_barcode(g("Barcode"))
            except ValueError as e:
                raise _RowError(str(e)[:1].upper() + str(e)[1:])
            fields = dict(code=code, sku=sku, barcode=barcode,
                          uom=str(g("UoM") or "pcs").strip()[:10] or "pcs",
                          cost_price=_num(g("Cost price"), "Cost price"),
                          sell_price=_num(g("Sell price"), "Sell price"),
                          min_stock=_num(g("Min stock"), "Min stock", integer=True),
                          warranty_days=_num(g("Customer warranty (days)"), "Customer warranty", integer=True),
                          serialized=str(g("Serialized") or "no").strip().lower() in ("yes", "true", "1"))
            # blank, or a sheet without the column, leaves it as it is (on for a new product)
            track = {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}.get(
                str(g("Track inventory") if g("Track inventory") is not None else "").strip().lower())
            if track is False and fields["serialized"]:
                raise _RowError("Serialized products need Track inventory")
            mpn = None
            if "MPN" in idx:          # an older sheet without the column leaves MPNs alone
                raw = g("MPN")
                mpn = _text(raw) or ""
                if len(mpn) > 64:     # same limit as the drawer / API (422 there)
                    raise _RowError("MPN is longer than 64 characters")
        except _RowError as e:
            errors.append({"row": rownum, "message": str(e)})
            continue
        rows.append({"row": rownum, "name": name, "fields": fields, "bc_type": bc_type, "mpn": mpn, "track": track,
                     "category": str(g("Category") or "").strip()})

    # Codes repeated inside the sheet: neither row can be right, so both are reported.
    def _dupes(key):
        seen: dict = {}
        for r in rows:
            v = key(r)
            if v:
                seen.setdefault(v, []).append(r["row"])
        return {n: [m for m in ns if m != n] for ns in seen.values() if len(ns) > 1 for n in ns}
    from backend.services import scan_codes
    sheet_dupes = [
        ("SKU", _dupes(lambda r: (r["fields"]["sku"] or "").lower())),
        ("barcode", _dupes(lambda r: r["fields"]["barcode"] and scan_codes.match_key(r["fields"]["barcode"], r["bc_type"]))),
        ("MPN", _dupes(lambda r: (r["mpn"] or "").lower())),
    ]

    # Pass 2 — match each row and check it against the catalogue.
    ok_rows = []
    for r in rows:
        rownum, name, fields = r["row"], r["name"], r["fields"]
        clash = next((f"{label} is also on row {', '.join(map(str, d[rownum]))}"
                      for label, d in sheet_dupes if rownum in d), None)
        if clash:
            errors.append({"row": rownum, "message": clash})
            continue
        # ii144a: match on the shop's chosen identifier (Settings › Inventory), by name when the row leaves it empty
        existing = await product_codes.match_for_import(
            db, current.org_id, name=name, sku=fields["sku"], barcode=fields["barcode"], code=fields["code"])
        want = {k for k in ("sku", "barcode") if _FIELD_COL[k] in idx and fields[k]}
        try:
            await product_codes.ensure_identity_free(
                db, current.org_id, sku=fields["sku"], barcode=fields["barcode"], barcode_type=r["bc_type"],
                exclude_part_id=existing.id if existing else None, fields=want)
        except HTTPException as e:
            errors.append({"row": rownum, "message": str(e.detail)})
            continue
        if not (may_edit if existing else may_create):
            errors.append({"row": rownum, "message": "Your role can't edit products" if existing
                           else "Your role can't create products"})
            continue
        r["existing"] = existing
        ok_rows.append(r)

    # MPNs are checked against the sheet's end state, so swapping two products' MPNs in one import
    # works: a product that holds the MPN today is fine when this same sheet gives it another one.
    if "MPN" in idx:
        moving = {r["existing"].id: (r["mpn"] or "").lower() for r in ok_rows if r["existing"] is not None}
        keep = []
        for r in ok_rows:
            v = r["mpn"]
            if v:
                q = select(Part).where(Part.org_id == current.org_id, Part.active == True,  # noqa: E712
                                       func.lower(Part.mpn) == v.lower())
                if r["existing"] is not None:
                    q = q.where(Part.id != r["existing"].id)
                holder = (await db.execute(q)).scalars().first()
                if holder is not None and moving.get(holder.id, v.lower()) == v.lower():
                    errors.append({"row": r["row"], "message": f"MPN {v} is already used by {holder.name}"})
                    continue
            keep.append(r)
        ok_rows = keep

    # Pass 3 — apply.
    await stock_tracking.lock_file(db, [
        (r["existing"], r["track"], r["fields"]["serialized"] and "Serialized" in idx, None)
        for r in ok_rows if r["existing"]])
    mpn_rows = []
    for r in ok_rows:
        name, fields, existing = r["name"], r["fields"], r["existing"]
        fields["category_id"] = await _resolve_category_path(db, current.org_id, r["category"])
        if existing:
            try:
                await stock_tracking.apply(db, existing, r["track"], serialized=fields["serialized"] and "Serialized" in idx,
                                           fields=fields)
            except HTTPException as e:
                errors.append({"row": r["row"], "message": str(e.detail)})
                continue
            target = existing
            existing.name = name          # matched by SKU / barcode / code: the sheet's name wins
            for k, v in fields.items():
                if k == "serialized" and existing.serialized:
                    continue  # never un-serialize
                if _FIELD_COL.get(k) not in idx:
                    continue  # ii144a: a column the sheet doesn't have leaves the field alone
                if k in hidden:
                    continue
                setattr(existing, k, v)
                if k == "barcode" and r["bc_type"]:
                    existing.barcode_type = r["bc_type"]
            updated += 1
        else:
            for k in hidden:
                fields[k] = 0
            target = Part(org_id=current.org_id, name=name, barcode_type=r["bc_type"] or "code128",
                          track_inventory=r["track"] is not False, **fields)
            await product_codes.fill_new_product(db, target)
            db.add(target); created += 1
        if r["mpn"] is not None:
            mpn_rows.append((target, r["mpn"] or None))
    if mpn_rows:
        for part, _v in mpn_rows:      # clear first, so a swap never collides mid-way
            part.mpn = None
        await db.flush()
        for part, v in mpn_rows:
            part.mpn = v
    errors.sort(key=lambda e: e["row"])
    if errors and not (created or updated):
        await db.rollback()
        raise HTTPException(409, "Nothing was imported. " + "; ".join(
            f"Row {e['row']}: {e['message']}" for e in errors[:20]))
    await commit_mpn_safe(db)
    return {"ok": True, "created": created, "updated": updated, "errors": errors}


@router.get("/products/{pid}")
async def get_product(pid: str, db: AsyncSession = Depends(get_db), current: Employee = Depends(get_current_employee)):
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    from backend.services import warehouses as _whs
    _reach = await _whs.reach(db, current)          # SEC-04
    qty, res = await _stock_for(db, pid, reach=_reach)
    variants = (await db.execute(select(Part).where(Part.parent_id == pid))).scalars().all()
    var_out = []
    for v in variants:
        vqty, vres = await _stock_for(db, v.id, reach=_reach)
        var_out.append(_ser_product(v, vqty, vres))
    serials = []
    if p.serialized:
        srows = (await db.execute(select(SerializedItem).where(
            SerializedItem.part_id == pid, SerializedItem.status == "in_stock"))).scalars().all()
        serials = [{"id": s.id, "serial_number": s.serial_number, "location_id": s.location_id,
                    "bin_id": s.bin_id, "status": s.status} for s in srows]
    from backend.services import stock_places
    product = _ser_product(p, qty, res, len(variants), costs=await inventory_summary.unit_costs(
        db, current.org_id, [pid], stock_places.Places(None, _reach)))
    if not await can_see_prices(db, current, till=True):
        product, var_out = hide_prices(product), [hide_prices(v) for v in var_out]
    return {"product": product, "variants": var_out, "serials_in_stock": serials}


@router.put("/products/{pid}")
async def update_product(pid: str, data: ProductIn, db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(require_perm("can_edit_products"))):
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    # A1: only fields the caller sent are written. A drawer that doesn't show weight, image or
    # barcode type must not reset them to the defaults (a QR product silently becoming Code128,
    # a product photo vanishing). The same goes for cost when it isn't sent.
    payload = data.model_dump(exclude_unset=True)
    payload["name"] = data.name
    if payload.get("category_id"):
        await get_owned_or_404(db, Category, payload["category_id"], current.org_id, "category")
    if "image_data" in payload:
        payload["image_data"] = _checked_image(payload["image_data"])
    if "repair_price" in payload:
        payload["repair_price"] = q2(payload["repair_price"] or 0)
    if "mpn" in payload:
        payload["mpn"] = await _checked_mpn(db, current.org_id, data.mpn, exclude_id=p.id)
    if ("barcode" in payload or "barcode_type" in payload) and (
            product_codes.clean(payload.get("barcode", p.barcode)) != product_codes.clean(p.barcode)
            or payload.get("barcode_type", p.barcode_type) != p.barcode_type):
        kind = payload.get("barcode_type", p.barcode_type)
        payload["barcode"] = _checked_barcode(kind if kind in BARCODE_TYPES else None,
                                              product_codes.clean(payload.get("barcode", p.barcode)))
    await product_codes.ensure_identity_free(
        db, current.org_id, exclude_part_id=p.id, fields=set(payload),
        barcode_type=payload.get("barcode_type", p.barcode_type),
        **{k: payload.get(k) for k in ("name", "sku", "barcode", "code")})
    if not await can_see_costs(db, current):
        drop_cost_fields(payload)
    sees_prices = await can_see_prices(db, current, till=True)
    if not sees_prices:                    # a form that showed no price can't wipe it
        payload.pop("sell_price", None)
        payload.pop("repair_price", None)
    # serialization is irreversible once enabled — cannot be turned off here
    if p.serialized and "serialized" in payload and not payload["serialized"]:
        raise HTTPException(409, "Serialization cannot be disabled once enabled (Orderry rule)")
    if payload.get("serialized") and not p.serialized:
        await assert_perm(db, current, "can_track_serials")
    # only touch custom_data when the caller explicitly sent it (avoid wiping on partial saves)
    if "custom_data" in data.model_fields_set:
        # enforce required + lock_after_create against the stored values. (144aw: this resolve was
        # mistakenly nested under the compatibility_json branch below, so required/lock went
        # unenforced on edits unless compatibility_json also happened to be sent.)
        payload["custom_data"] = await resolve_custom_data(
            db, current.org_id, "product", payload.get("custom_data"), existing=p.custom_data or {})
    await stock_tracking.apply(db, p, payload.pop("track_inventory", None),
                               serialized=payload.get("serialized"), expiry=payload.get("expiry_tracking"), fields=payload)
    for k, v in payload.items():
        setattr(p, k, v)
    if "category_id" in payload:
        await _sync_part_category_name(db, current.org_id, p)
    await commit_mpn_safe(db); await db.refresh(p)
    out = _ser_product(p)
    return _with_barcode_warning(out if sees_prices else hide_prices(out), p.barcode if "barcode" in payload else None)


# ── Variants ─────────────────────────────────────────────────────────────────
class VariantIn(BaseModel):
    name: Optional[str] = None        # defaults to "<base> (<attrs>)"
    sku: Optional[str] = None
    barcode: Optional[str] = None
    sell_price: Optional[float] = Field(None, ge=0, lt=MAX_MONEY)
    cost_price: Optional[float] = Field(None, ge=0, lt=MAX_MONEY)
    variant_attrs: dict               # {"Size":"L","Color":"Red"}


@router.post("/products/{pid}/variants", status_code=201)
async def create_variant(pid: str, data: VariantIn, db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(require_perm("can_manage_inventory"))):
    base = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not base:
        raise HTTPException(404, "Base product not found")
    if base.parent_id:
        raise HTTPException(409, "Cannot create a variant of a variant")
    label = ", ".join(f"{k}: {v}" for k, v in data.variant_attrs.items())
    name = (data.name or "").strip() or f"{base.name} ({label})"
    await product_codes.ensure_identity_free(db, current.org_id, name=name, sku=data.sku, barcode=data.barcode)
    v = Part(org_id=current.org_id, parent_id=base.id, name=name,
             sku=data.sku, barcode=data.barcode, category_id=base.category_id,
             uom=base.uom, barcode_type=base.barcode_type, serialized=base.serialized,
             track_inventory=base.track_inventory,
             cost_price=(data.cost_price if data.cost_price is not None and await can_see_costs(db, current)
                         else base.cost_price),
             sell_price=data.sell_price if data.sell_price is not None else base.sell_price,
             variant_attrs=data.variant_attrs)
    await product_codes.fill_new_product(db, v)
    db.add(v); await commit_mpn_safe(db); await db.refresh(v)
    out = _ser_product(v)
    return out if await can_see_prices(db, current, till=True) else hide_prices(out)


# ── Serialize toggle (irreversible) ──────────────────────────────────────────
@router.post("/products/{pid}/serialize")
async def enable_serialization(pid: str, db: AsyncSession = Depends(get_db),
                               current: Employee = Depends(require_perm("can_manage_inventory"))):
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    if p.serialized:
        raise HTTPException(409, "Product is already serialized")
    await assert_perm(db, current, "can_track_serials")
    await stock_tracking.apply(db, p, None, serialized=True)
    p.serialized = True
    await db.commit()
    return {"ok": True, "serialized": True,
            "note": "Serialization is now enabled and cannot be reverted. Every unit needs a serial number."}


# ── Barcodes: generator, bulk fill, several per product (ii144a) ────────────
# Generated codes are GS1 in-store numbers (EAN-13 20–29 by default, the prefix is a shop setting)
# from a per-shop counter, with the check digit, skipping any code already in use. They are valid,
# scan everywhere and can never collide with a manufacturer's barcode. Existing codes are never
# rewritten. ii144b: every type in services/barcode_types.py — non-GTIN types (Code 39/128, ITF, 2D)
# carry the in-store EAN-13 digits, ITF-14 / GS1-128 the same GTIN, so every form scans to one product.
from backend.services import barcode_types as _bt  # noqa: E402

BARCODE_TYPES = tuple(_bt.TYPES)
_TYPES_MSG = "type must be one of " + "|".join(BARCODE_TYPES)


def _with_barcode_warning(out: dict, barcode) -> dict:
    """QA E5: a GTIN-length barcode with a bad check digit is saved, with a `warnings` note."""
    from backend.services.scan_codes import gtin_warning
    w = gtin_warning(barcode)
    if w:
        out = {**out, "warnings": [w]}
    return out


def _checked_barcode(kind, value):
    """A typed barcode in the form its type stores (check digit verified) — 422 with the reason."""
    if not kind or not value:
        return value
    try:
        return _bt.normalize(kind, value)
    except ValueError as e:
        raise HTTPException(422, str(e))
MAX_BULK_BARCODES = 5000


@router.post("/products/{pid}/barcode/generate")
async def generate_barcode(pid: str, type: str = Query("code128"),
                           db: AsyncSession = Depends(get_db),
                           current: Employee = Depends(require_perm("can_manage_inventory"))):
    if type not in BARCODE_TYPES:
        raise HTTPException(400, _TYPES_MSG)
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    code = (await product_codes.next_barcodes(db, current.org_id, 1, type))[0]
    if product_codes.clean(p.barcode):
        # The product already has a barcode (often the manufacturer's, printed on the box): keep it
        # as the main one so it still scans, and add the generated code as an extra barcode.
        from backend.models import ProductBarcode
        from backend.services import scan_codes
        db.add(ProductBarcode(org_id=current.org_id, part_id=p.id, barcode=code, barcode_type=type,
                              match_key=scan_codes.match_key(code, type), is_main=False,
                              active=p.active is not False))
        await commit_mpn_safe(db)
        return {"ok": True, "barcode": code, "barcode_type": type, "is_main": False,
                "main_barcode": p.barcode}
    p.barcode = code; p.barcode_type = type
    await commit_mpn_safe(db)
    return {"ok": True, "barcode": code, "barcode_type": type, "is_main": True, "main_barcode": code}


class GenerateMissingIn(BaseModel):
    ids: Optional[list[str]] = Field(None, max_length=MAX_BULK_BARCODES)   # default: every active product
    type: str = "ean13"


@router.post("/products/barcodes/generate-missing")
async def generate_missing_barcodes(data: GenerateMissingIn, db: AsyncSession = Depends(get_db),
                                    current: Employee = Depends(require_perm("can_manage_inventory"))):
    """Give every product that has no barcode one (Orderry "products without barcode → Add barcode").
    Only empty barcodes are filled; ids from another shop are ignored."""
    if data.type not in BARCODE_TYPES:
        raise HTTPException(400, _TYPES_MSG)
    q = select(Part).where(Part.org_id == current.org_id, Part.active == True,  # noqa: E712
                           (Part.barcode.is_(None)) | (func.trim(Part.barcode) == ""))
    if data.ids is not None:
        q = q.where(Part.id.in_(data.ids))
    parts = (await db.execute(q.order_by(Part.created_at).limit(MAX_BULK_BARCODES + 1))).scalars().all()
    more = len(parts) > MAX_BULK_BARCODES
    parts = parts[:MAX_BULK_BARCODES]
    codes = await product_codes.next_barcodes(db, current.org_id, len(parts), data.type) if parts else []
    for p, code in zip(parts, codes):
        p.barcode = code
        p.barcode_type = data.type
    await commit_mpn_safe(db)
    return {"ok": True, "generated": len(parts), "more": more}


def _ser_barcode(b) -> dict:
    return {"id": b.id, "barcode": b.barcode, "barcode_type": b.barcode_type, "is_main": b.is_main}


async def _own_product(db, org_id, pid) -> Part:
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    return p


@router.get("/products/{pid}/barcodes")
async def list_barcodes(pid: str, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(get_current_employee)):
    from backend.models import ProductBarcode
    await _own_product(db, current.org_id, pid)
    rows = (await db.execute(select(ProductBarcode).where(
        ProductBarcode.part_id == pid, ProductBarcode.org_id == current.org_id)
        .order_by(ProductBarcode.is_main.desc(), ProductBarcode.created_at))).scalars().all()
    return {"items": [_ser_barcode(b) for b in rows]}


class BarcodeIn(BaseModel):
    barcode: str = Field(min_length=1, max_length=100)
    barcode_type: Optional[str] = None


@router.post("/products/{pid}/barcodes", status_code=201)
async def add_barcode(pid: str, data: BarcodeIn, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_manage_inventory"))):
    """An extra barcode the product answers to (a supplier's EAN, a repack's UPC). The first one
    on a product without a barcode becomes its main barcode."""
    from backend.models import ProductBarcode
    p = await _own_product(db, current.org_id, pid)
    code = product_codes.clean(data.barcode)
    if not code:
        raise HTTPException(422, "Enter a barcode")
    if data.barcode_type and data.barcode_type not in BARCODE_TYPES:
        raise HTTPException(422, _TYPES_MSG)
    code = _checked_barcode(data.barcode_type, code)
    from backend.services import scan_codes
    key = scan_codes.match_key(code, data.barcode_type)
    if (await db.execute(select(ProductBarcode.id).where(
            ProductBarcode.part_id == pid, ProductBarcode.match_key == key))).first():
        raise HTTPException(409, "This product already has that barcode")
    await product_codes.ensure_barcode_free(db, current.org_id, code, kind=data.barcode_type)
    if not product_codes.clean(p.barcode):
        p.barcode = code
        if data.barcode_type:
            p.barcode_type = data.barcode_type
        await commit_mpn_safe(db)
        row = (await db.execute(select(ProductBarcode).where(
            ProductBarcode.part_id == pid, ProductBarcode.is_main == True))).scalars().first()  # noqa: E712
    else:
        row = ProductBarcode(org_id=current.org_id, part_id=pid, barcode=code, barcode_type=data.barcode_type,
                             match_key=key, is_main=False, active=p.active is not False)
        db.add(row)
        await commit_mpn_safe(db)
    return _ser_barcode(row)


@router.delete("/products/{pid}/barcodes/{bid}")
async def remove_barcode(pid: str, bid: str, db: AsyncSession = Depends(get_db),
                         current: Employee = Depends(require_perm("can_manage_inventory"))):
    from backend.models import ProductBarcode
    p = await _own_product(db, current.org_id, pid)
    row = (await db.execute(select(ProductBarcode).where(
        ProductBarcode.id == bid, ProductBarcode.part_id == pid,
        ProductBarcode.org_id == current.org_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(404, "Barcode not found")
    if row.is_main:
        p.barcode = None          # the hook drops the main row
    else:
        await db.delete(row)
    await db.commit()
    return {"ok": True}


# ── Serial numbers from the shop's template (ii144a) ─────────────────────────
class SerialsIn(BaseModel):
    count: int = Field(ge=1, le=500)


@router.post("/products/{pid}/serials/generate")
async def generate_serials(pid: str, data: SerialsIn, db: AsyncSession = Depends(get_db),
                           current: Employee = Depends(require_perm("can_manage_inventory"))):
    """Serials for units that arrived without one, from Settings › Inventory's serial pattern
    (Orderry-style text{C:n}). Nothing is saved here — the serials are filled into the intake
    form and checked like typed ones; the counter moves on so they're never offered twice."""
    p = await _own_product(db, current.org_id, pid)
    if not p.serialized:
        raise HTTPException(409, f"“{p.name}” isn't tracked by serial number")
    serials = await product_codes.next_serials(db, current.org_id, data.count)
    await db.commit()
    return {"serials": serials}


# ── Write-off (Orderry rules: serial vs non-serial, FEFO) ─────────────────────
class WriteOffIn(BaseModel):
    location_id: str
    qty: Optional[Qty] = None           # non-serialized
    serials: Optional[list[str]] = None   # serialized: specific serial numbers
    comment: Optional[str] = None


@router.post("/products/{pid}/write-off")
async def write_off(pid: str, data: WriteOffIn, db: AsyncSession = Depends(get_db),
                    current: Employee = Depends(require_perm("can_manage_inventory"))):
    p = (await db.execute(select(Part).where(Part.id == pid, Part.org_id == current.org_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(404, "Product not found")
    if p.serialized:
        if not data.serials:
            raise HTTPException(400, "Serialized product: provide the serial numbers to write off")
        done = []
        for sn in data.serials:
            from backend.services.serial_intake import matches as _sn_matches
            si = (await db.execute(select(SerializedItem).where(
                SerializedItem.part_id == pid, _sn_matches(SerializedItem.serial_number, sn),
                SerializedItem.status == "in_stock",
                SerializedItem.location_id == data.location_id))).scalars().first()   # QA F2: here, not elsewhere
            if not si:
                raise HTTPException(404, f"Serial '{sn}' not in stock here")
            si.status = "written_off"
            from backend.services import serial_log
            serial_log.record(db, si, "written_off", ref_type="product_write_off",
                              label=(getattr(data, "reason", None) or "Written off"), actor_id=current.id)
            done.append(si)
        # H-10: don't take units reserved for a job (the till already blocks this).
        from backend.services import stock_rows as _sr
        _free = await _sr.free(db, p.id, data.location_id)
        if len(done) > _free + 1e-9:
            raise HTTPException(
                409, f"Can't write off {len(done)} of “{p.name}” — only {max(_free, 0):g} are free; "
                     f"the rest are reserved for a job. Release the hold first.")
        # one write-off path (services/stock_writeoff): out of the unit's own bin and its own cost
        # layer, logged as an outflow (it was +qty here)
        from backend.services import stock_writeoff
        qty = 0
        for si in done:
            try:
                await stock_writeoff.write_off(db, part=p, location_id=data.location_id, qty=1,
                                               created_by_id=current.id, bin_id=si.bin_id, batch_id=si.batch_id)
                qty += 1
            except HTTPException as e:
                if e.status_code != 409:
                    raise
                # the unit was in stock but the location's count was already 0 (taken by a concurrent
                # request, or older data): nothing left to draw, as before
        done = [si.serial_number for si in done]
        await db.commit()
        return {"ok": True, "written_off": done, "qty": qty}

    # non-serialized
    qty = data.qty or 0
    if qty <= 0:
        raise HTTPException(400, "Provide a positive qty to write off")
    # one write-off path (services/stock_writeoff): refused beyond stock, FEFO/FIFO layers consumed,
    # the movement logged as an outflow (it was +qty here)
    from backend.services import stock_writeoff
    out = await stock_writeoff.write_off(db, part=p, location_id=data.location_id, qty=qty,
                                         created_by_id=current.id, respect_reservations=True)
    await db.commit()
    return {"ok": True, "qty": qty, "method": "FEFO" if p.expiry_tracking else "FIFO",
            "qty_available": out["qty_available"]}
