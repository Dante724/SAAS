"""One way to read and write on-hand stock (ii144a, council 2026-10-25).

A product's stock at a location can sit in several rows: one per bin, plus the unbinned row (and,
for older data, an unbinned row tagged with a warehouse). Code that looked up "the" row for
(product, location) with `scalar_one_or_none()` crashed as soon as a bin transfer created a second
one — so every read and write goes through here instead:

- `totals`  — available / reserved summed over every row at the location (availability checks);
- `add`     — atomic increment of the exact (product, location, bin) row, created when missing;
- `draw`    — guarded decrements: the named bin first, then unbinned rows, then the other bins
              (largest first). No row ever goes below zero; a shortfall raises `NotEnoughStock`
              unless the caller allows it, in which case it lands on the unbinned row;
- `landing` — where stock coming back goes: the bin it left, else the location's default bin;
- `place_units` — serial units follow the stock into those bins;
- `reserve` — reservations are a location-level idea and live on the unbinned row.

A product with Track inventory off has no quantity: `add` and `reserve` refuse it, `is_tracked` /
`tracked` / `require_tracked` are how the rest of the app asks.

Uniqueness is enforced by the database (uq_stock_levels_part_bin, uq_stock_levels_part_loc_unbinned).
Callers commit.
"""
from typing import Optional

from sqlalchemy import func, select, update

from backend.models import Part, StockLevel
from backend.services import stock_locks

_EPS = 1e-9

# The query condition for lists and reports: products that have a quantity.
TRACKED = Part.track_inventory.is_not(False)


def is_tracked(part) -> bool:
    """Does this product have a quantity in stock? (Track inventory on the product card)"""
    return getattr(part, "track_inventory", True) is not False


async def tracked(db, part_id: Optional[str], *, moves: bool = True) -> bool:
    """`is_tracked`, read fresh and held until the request commits: switching tracking off locks the
    part first, so it waits for whatever is being written on the strength of this answer. `moves=False`
    (writing down a count) moves no stock, so it waits for that switch only, not for a sale."""
    q = select(Part.track_inventory).where(Part.id == part_id)
    if moves:
        await stock_locks.ensure(db, part_id)
    else:
        q = q.with_for_update(read=True, key_share=True)
    v = (await db.execute(q)).scalar_one_or_none()
    return v is not False


async def tracked_ids(db, part_ids, *, lock: bool = True, moves: bool = True) -> set:
    """Which of these products have a quantity: `tracked` for a whole list, held in id order
    (`stock_locks`). Work on several products asks this first, so two such requests queue up.
    `moves=False`: written on a purchase order or a plan, as in `tracked`. `lock=False` only to show it."""
    ids = sorted({p for p in part_ids if p})
    out = set(ids)
    if lock and moves:
        await stock_locks.hold_parts(db, ids)
    for i in range(0, len(ids), 500):
        q = select(Part.id, Part.track_inventory).where(Part.id.in_(ids[i:i + 500])).order_by(Part.id)
        rows = (await db.execute(q.with_for_update(read=True, key_share=True) if lock and not moves else q)).all()
        out -= {pid for pid, on in rows if on is False}
    return out


async def require_tracked(db, *parts, doing: str = "", moves: bool = True) -> None:
    """409 when a product has no quantity to count, move or write off."""
    from fastapi import HTTPException
    for part in parts:
        if part is not None and not await tracked(db, part.id, moves=moves):
            raise HTTPException(409, f"“{part.name}” isn't tracked in stock, so {doing or 'it has no quantity to change'}. "
                                     f"Turn on Track inventory on the product first.")


class Take(tuple):
    """(bin, qty) taken off a shelf or going back to one, which also names the warehouse. Two warehouses can
    stand at one address, and stock in no bin has only this to say whose it is."""
    warehouse_id: Optional[str]

    def __new__(cls, parts, warehouse_id: Optional[str] = None):
        self = super().__new__(cls, parts)
        self.warehouse_id = warehouse_id
        return self


class NotEnoughStock(Exception):
    def __init__(self, have: float, want: float):
        super().__init__(f"only {have:g} available, {want:g} wanted")
        self.have = have
        self.want = want


async def rows(db, part_id: str, location_id: str, *, lock: bool = False) -> list[StockLevel]:
    """Every row for the product at the location: unbinned first (untagged before tagged),
    then bins by quantity, largest first."""
    # populate_existing: rows this session already holds are refreshed, so a retry after a lost race
    # plans on the current numbers, not the ones read before the other writer.
    q = (select(StockLevel).where(StockLevel.part_id == part_id, StockLevel.location_id == location_id)
         .execution_options(populate_existing=True))
    if lock:      # always in the same order, so two requests for the same bins queue up
        await stock_locks.ensure(db, part_id)
        q = q.order_by(StockLevel.id).with_for_update()
    return in_order((await db.execute(q)).scalars().all())


def in_order(found) -> list[StockLevel]:
    """The one order stock is drawn in: unbinned first (untagged before tagged), then the fullest bin."""
    return sorted(found, key=lambda r: (r.bin_id is not None, r.warehouse_id is not None,
                                        -(r.qty_available or 0), r.id or ""))


async def totals(db, part_id: str, location_id: str) -> tuple[float, float]:
    """(available, reserved) at the location, over every bin.

    Wave 4 (follow-up of re-review N3): `available` counts only the rows the person on the request
    can reach — the same rows `draw` may take from — so an availability check can't promise units
    in a warehouse they can't touch (the draw then fell short: a hold on stock nobody could pick,
    a sale told "stock changed, retry", a job line silently pending past `can_add_without_stock`).
    `reserved` stays the whole location's: holds are per location, not per warehouse, so free
    stock (available - reserved) errs on the safe side. A location they reach nothing at is a 403,
    as in `draw`. No person (background jobs) = every row."""
    from backend.services import warehouses as _wh
    reach = await _wh.reach_to_move(db)
    avail_col = StockLevel.qty_available
    if reach is not None:
        # nothing at this location is theirs: the same 403 a draw gives (not "only 0 here")
        if not (reach.touches(location_id) if isinstance(reach, _wh.Reach) else _wh.reachable(reach, location_id)):
            raise await _wh.deny(db, location_id)
        from sqlalchemy import case
        avail_col = case((_wh.reach_clause(reach), StockLevel.qty_available), else_=0)
    avail, res = (await db.execute(select(
        func.coalesce(func.sum(avail_col), 0),
        func.coalesce(func.sum(StockLevel.qty_reserved), 0)).where(
        StockLevel.part_id == part_id, StockLevel.location_id == location_id))).one()
    return float(avail or 0), float(res or 0)


async def free(db, part_id: str, location_id: str) -> float:
    avail, res = await totals(db, part_id, location_id)
    return avail - res


async def row_for(db, part_id: str, location_id: str, bin_id: Optional[str] = None, *,
                  create: bool = False, warehouse_id: Optional[str] = None) -> Optional[StockLevel]:
    """The exact row: the bin's, or (bin_id None) the location's main unbinned row."""
    if bin_id:
        q = (select(StockLevel).where(StockLevel.part_id == part_id, StockLevel.bin_id == bin_id)
             .execution_options(populate_existing=True))
        row = (await db.execute(q)).scalars().first()
    else:
        unbinned = [r for r in await rows(db, part_id, location_id) if r.bin_id is None]
        row = next((r for r in unbinned if r.warehouse_id == warehouse_id), None)
        if row is None and unbinned and warehouse_id is None:
            # No warehouse named = the location's default one. Two warehouses at one address: the fuller
            # row may be the other one's, and stock coming in must not land there.
            main = await warehouse_for(db, location_id)
            row = next((r for r in unbinned if r.warehouse_id == main), None if create else unbinned[0])
    if row is None and create:
        from backend.db.database import insert_ignore
        from backend.models import _uuid
        # QA fix D: a new row always says which warehouse it is in — the bin's, else the location's
        # default product warehouse. Untagged rows showed as a separate "—" warehouse in valuation.
        tag = warehouse_id or await warehouse_for(db, location_id, bin_id)
        # Insert-or-ignore: two requests receiving the first unit at once must both land on one row.
        await insert_ignore(db, StockLevel, id=_uuid(), part_id=part_id, location_id=location_id,
                            bin_id=bin_id, warehouse_id=tag, qty_available=0.0, qty_reserved=0.0)
        return await row_for(db, part_id, location_id, bin_id, warehouse_id=warehouse_id)
    return row


# Units counted in whole items: 2.5 of these is a typo, not a quantity (QA fix D). Metres, kilos,
# litres and hours stay fractional.
COUNTED_UNITS = {"pcs", "pc", "piece", "pieces", "ea", "each", "unit", "units", "set", "sets"}


def order_qty(part, qty: float) -> float:
    """A suggested quantity to buy: whole items (rounded up) for a product counted in whole
    items, one decimal otherwise (W3-D: the reorder forecast suggested 0.5 pcs)."""
    if (getattr(part, "uom", None) or "pcs").strip().lower() in COUNTED_UNITS:
        import math
        return float(math.ceil(qty - _EPS))
    return round(qty, 1)


def is_counted(uom: Optional[str]) -> bool:
    """Is this unit counted in whole items?"""
    return (uom or "pcs").strip().lower() in COUNTED_UNITS


def check_whole(part, *qtys) -> None:
    """422 when a product counted in whole items is given a fractional quantity."""
    if not is_counted(getattr(part, "uom", None)):
        return
    for q in qtys:
        if q is not None and abs(float(q) - round(float(q))) > _EPS:
            from fastapi import HTTPException
            raise HTTPException(422, f"“{part.name}” is counted in whole {part.uom or 'pcs'}, so "
                                     f"{float(q):g} can't be entered. Use a whole number, "
                                     f"or change its unit on the product.")


async def warehouse_for(db, location_id: str, bin_id: Optional[str] = None) -> Optional[str]:
    """The warehouse stock at this place belongs to: the bin's own warehouse, else the location's
    default product warehouse (provisioned when the location has none yet)."""
    from backend.models import Location, StorageBin
    from backend.services import warehouses as _wh
    if bin_id:
        wid = (await db.execute(select(StorageBin.warehouse_id).where(StorageBin.id == bin_id))).scalar_one_or_none()
        if wid:
            return wid
    org_id = (await db.execute(select(Location.org_id).where(Location.id == location_id))).scalar_one_or_none()
    if not org_id:
        return None
    w = await _wh.default_for_location(db, org_id, location_id)
    return w.id if w else None


async def add(db, part_id: str, location_id: str, qty: float, *, bin_id: Optional[str] = None,
              warehouse_id: Optional[str] = None) -> StockLevel:
    """Add `qty` (may be negative for a correction the caller has checked) to the exact row."""
    await stock_locks.ensure(db, part_id)
    if qty > 0:
        await _check_tracked(db, part_id)
    warehouse_id = await _check_reach(db, location_id, warehouse_id, bin_id=bin_id)
    from backend.services import part_arrivals   # P3-05: a waiting job's part may just have come in
    from backend.services import stock_layers
    if await stock_layers.follow(db, part_id, location_id):
        await rows(db, part_id, location_id, lock=True)      # every row in the one order, as `draw` does
    await part_arrivals.note_add(db, part_id, location_id, qty)
    row = await row_for(db, part_id, location_id, bin_id, create=True, warehouse_id=warehouse_id)
    await _bump(db, row, "qty_available", qty)
    return row


async def draw(db, part_id: str, location_id: str, qty: float, *, bin_id: Optional[str] = None,
               only: Optional[list[StockLevel]] = None) -> list[tuple[Optional[str], float]]:
    """Take `qty` out of the location. Returns [(bin_id, taken), …] in the order taken.

    Each row is decremented by a guarded UPDATE (`qty_available >= take`), so two requests drawing
    at once can't push a bin negative; a lost race re-reads and tries again. When the rows don't
    hold enough: `NotEnoughStock` (nothing is changed). On-hand never goes below zero (audit DB-07:
    a CHECK on stock_levels; the old `allow_short`, which booked the shortfall as negative stock on
    the unbinned row, had no caller left and is gone). `only` limits the draw to the given rows (a warehouse's rows, for stock documents)."""
    if qty <= _EPS:
        return []
    from backend.services import warehouses as _wh
    reach = await _wh.reach_to_move(db)
    if reach is not None and not (reach.touches(location_id) if isinstance(reach, _wh.Reach)
                                  else _wh.reachable(reach, location_id)):
        raise await _wh.deny(db, location_id)
    for _attempt in range(5):
        # Every row is locked first, in the one order `rows` uses: updating them fullest first met a
        # request locking them by id halfway (a Postgres deadlock).
        here = await rows(db, part_id, location_id, lock=True)
        candidates = only if only is not None else here
        if only is not None:
            for r in candidates:
                await db.refresh(r, attribute_names=["qty_available"])
        if reach is not None:      # re-review N3: only the warehouses this person can reach
            candidates = [r for r in candidates if _wh.reachable(reach, r.location_id, r.warehouse_id)]
        if bin_id:
            candidates = sorted(candidates, key=lambda r: r.bin_id != bin_id)
        have = sum(max(r.qty_available or 0, 0) for r in candidates)
        if have + _EPS < qty:
            raise NotEnoughStock(have, qty)
        plan, left = [], qty
        for r in candidates:
            take = min(max(r.qty_available or 0, 0), left)
            if take > _EPS:
                plan.append((r, take))
                left -= take
            if left <= _EPS:
                break
        done: list[tuple[StockLevel, float]] = []
        lost = False
        for r, take in plan:
            res = await db.execute(update(StockLevel).where(
                StockLevel.id == r.id, StockLevel.qty_available >= take - _EPS)
                .values(qty_available=StockLevel.qty_available - take)
                .execution_options(synchronize_session=False))
            if res.rowcount == 0:
                lost = True
                break
            done.append((r, take))
        if lost:
            for r, take in done:              # undo this attempt, then retry on fresh numbers
                await _bump(db, r, "qty_available", take)
            continue
        for r, _take in done:
            await db.refresh(r, attribute_names=["qty_available"])
        from backend.services import part_arrivals, stock_layers
        part_arrivals.note_draw(db, part_id, location_id, sum(t for _r, t in done))
        await stock_layers.follow(db, part_id, location_id)
        return [Take((r.bin_id, take), r.warehouse_id) for r, take in done]
    raise NotEnoughStock(0, qty)


async def reserve(db, part_id: str, location_id: str, delta: float, *,
                  ref_type: Optional[str] = None, ref_id: Optional[str] = None) -> None:
    """Hold (`delta` > 0) or release (`delta` < 0) stock at the location. A release never takes
    reserved below zero. Audit Q1: the change is logged as a zero-qty `reserve` / `unreserve`
    movement (on-hand doesn't move, so the movement ledger still sums to the shelf), naming the
    document behind it when the caller gives one."""
    from backend.models import StockMovement
    await stock_locks.ensure(db, part_id)
    if delta > 0:     # a release is always allowed: it only frees what someone else held
        await _check_tracked(db, part_id)
        # Wave 4: a limited person's hold sits on a row they can reach (their warehouse's unbinned
        # row), not on whichever unbinned row is largest — that was often another warehouse's, so
        # the hold was refused although the units it is checked against are theirs.
        target = await _check_reach(db, location_id, None)
        main = await row_for(db, part_id, location_id, None, create=True, warehouse_id=target)
        await _check_reach(db, location_id, main.warehouse_id)
        await _bump(db, main, "qty_reserved", delta)
        from backend.services import part_arrivals
        part_arrivals.note_reserve(db, part_id, location_id, delta)
        db.add(StockMovement(part_id=part_id, location_id=location_id, warehouse_id=main.warehouse_id,
                             movement_type="reserve", qty=0, ref_type=ref_type, ref_id=ref_id,
                             created_by_id=db.info.get("actor_id")))
        return
    want = left = -delta
    for _attempt in range(5):
        for r in await rows(db, part_id, location_id):
            if left <= _EPS:
                break
            await db.refresh(r, attribute_names=["qty_reserved"])
            take = min(max(r.qty_reserved or 0, 0), left)
            if take <= _EPS:
                continue
            # guarded, like draw: two releases at once can't take reserved below zero
            res = await db.execute(update(StockLevel).where(
                StockLevel.id == r.id, StockLevel.qty_reserved >= take - _EPS)
                .values(qty_reserved=StockLevel.qty_reserved - take)
                .execution_options(synchronize_session=False))
            if res.rowcount:
                await db.refresh(r, attribute_names=["qty_reserved"])
                left -= take
        if left <= _EPS:
            break
    if want - max(left, 0) > _EPS:
        from backend.services import part_arrivals
        part_arrivals.note_reserve(db, part_id, location_id, -(want - max(left, 0)))
        db.add(StockMovement(part_id=part_id, location_id=location_id, movement_type="unreserve", qty=0,
                             ref_type=ref_type, ref_id=ref_id, created_by_id=db.info.get("actor_id")))


async def check_bin(db, org_id: str, location_id: str, bin_id: str):
    """The bin exists in this shop, is in use, and is at this location (404 otherwise)."""
    from fastapi import HTTPException

    from backend.models import StorageBin
    b = (await db.execute(select(StorageBin).where(
        StorageBin.id == bin_id, StorageBin.org_id == org_id, StorageBin.active == True))).scalar_one_or_none()  # noqa: E712
    if b is None:
        raise HTTPException(404, "Bin not found")
    if b.location_id != location_id:
        raise HTTPException(409, f"Bin '{b.name}' is at another location")
    return b


async def default_bin(db, org_id: str, location_id: str, warehouse_id: Optional[str] = None) -> Optional[str]:
    """ii144c — the bin stock received without one lands in: the default bin of the location's
    default product warehouse (or of `warehouse_id`), while that bin is still in use. None when it has none
    (never another warehouse's at the same address)."""
    from backend.models import StorageBin, Warehouse
    warehouse_id = warehouse_id or await warehouse_for(db, location_id)
    q = select(StorageBin.id).join(Warehouse, Warehouse.default_bin_id == StorageBin.id).where(
        Warehouse.org_id == org_id, Warehouse.location_id == location_id, Warehouse.kind == "product",
        Warehouse.deleted_at.is_(None), StorageBin.active == True,  # noqa: E712
        StorageBin.location_id == location_id, Warehouse.id == warehouse_id)
    return (await db.execute(q.order_by(Warehouse.is_default.desc()))).scalars().first()


async def landing_bin(db, org_id: str, location_id: str, came_from: Optional[str] = None, *,
                      warehouse_id: Optional[str] = None) -> Optional[str]:
    """The bin stock coming (back) in goes to: the one it left while that is in use at this location,
    else the default bin, else None (unbinned)."""
    from backend.models import StorageBin, Warehouse
    from backend.services import warehouses as _wh
    if came_from and (await db.execute(select(StorageBin.id).outerjoin(
            Warehouse, Warehouse.id == StorageBin.warehouse_id).where(
            StorageBin.id == came_from, StorageBin.org_id == org_id, StorageBin.location_id == location_id,
            StorageBin.active == True, Warehouse.deleted_at.is_(None)))).scalar_one_or_none():  # noqa: E712
        return came_from
    if came_from and not warehouse_id:      # a bin deleted since: still its own warehouse
        warehouse_id = (await db.execute(select(StorageBin.warehouse_id).where(
            StorageBin.id == came_from, StorageBin.location_id == location_id))).scalar_one_or_none()
    bin_id = await default_bin(db, org_id, location_id, warehouse_id)
    reach = await _wh.reach_to_move(db)
    if bin_id and reach is not None and not _wh.reachable(
            reach, location_id, await warehouse_for(db, location_id, bin_id)):
        return None      # not their warehouse: unbinned stock goes to one they can reach (`add`)
    return bin_id


async def landing(db, org_id: str, location_id: str, parts, *, loose_to_default: bool = False,
                  warehouse_id: Optional[str] = None) -> list[tuple[Optional[str], float]]:
    """Where `parts` ([(bin the stock left, qty), …]) goes back: [(bin, qty), …], one entry per bin.
    Stock that left unbinned goes back unbinned (an undo is exact), or with `loose_to_default` to the
    default bin (goods coming back in), both in the warehouse it left (`Take`)."""
    out: dict = {}
    for p in parts:
        b, q = p
        if q <= _EPS:
            continue
        wid = warehouse_id or getattr(p, "warehouse_id", None)
        to = await landing_bin(db, org_id, location_id, b, warehouse_id=wid) if b or loose_to_default else None
        at = (to, None if to else wid)
        out[at] = out.get(at, 0.0) + float(q)
    return [Take((b, q), wid) for (b, wid), q in out.items()]


async def of_warehouse(db, found: list, location_id: str, warehouse_id: Optional[str]) -> list[StockLevel]:
    """Those of a location's rows that are in this warehouse: a bin's row is where its bin is, and one that
    names no warehouse in use is in the default one. All of them while the location has only one."""
    at = await warehouse_of_rows(db, found, location_id) if warehouse_id else None
    return list(found) if at is None else [r for r in found if at(r) == warehouse_id]


async def warehouse_of_rows(db, found: list, location_id: str):
    """row -> the id of the warehouse it is in, or None while the location has a single one."""
    from backend.models import StorageBin
    here = await product_warehouses(db, location_id)
    if len(here) < 2:
        return None
    ids = {r.bin_id for r in found if r.bin_id}
    of_bin = dict((await db.execute(select(StorageBin.id, StorageBin.warehouse_id).where(
        StorageBin.id.in_(ids)))).all()) if ids else {}
    main = await warehouse_for(db, location_id)
    return lambda r: next((x for x in (of_bin.get(r.bin_id), r.warehouse_id) if x in here), main)


async def product_warehouses(db, location_id: Optional[str]) -> set:
    from backend.models import Warehouse
    return set((await db.execute(select(Warehouse.id).where(
        Warehouse.location_id == location_id, Warehouse.kind == "product",
        Warehouse.deleted_at.is_(None)))).scalars().all())


async def elsewhere(db, location_id: str, warehouse_id: Optional[str]) -> Optional[str]:
    """The warehouse, unless it is the location's default one (which needs no naming)."""
    return None if not warehouse_id or warehouse_id == await warehouse_for(db, location_id) else warehouse_id


# A till line remembers what it took: "bins" [[bin, qty], …] and, for stock in no bin that was in another
# warehouse than the default one, "loose" [[warehouse, qty], …]. A place is (bin, warehouse or None).

async def note_places(db, draws: dict, location_id: str, drawn) -> None:
    held: dict = {}
    for t in drawn:
        at = (t[0], None if t[0] else await elsewhere(db, location_id, t.warehouse_id))
        held[at] = held.get(at, 0.0) + t[1]
    keep_places(draws, held)


def keep_places(draws: dict, held: dict) -> None:
    per: dict = {}
    for (b, _w), q in held.items():
        if q > _EPS:
            per[b] = per.get(b, 0.0) + q
    draws["bins"] = [[b, q] for b, q in per.items()]
    draws.pop("loose", None)
    loose = [[w, q] for (_b, w), q in held.items() if w and q > _EPS]
    if loose:
        draws["loose"] = loose


def places_out(draws: dict) -> dict:
    """{place: qty} a till line still has out, in the order drawn."""
    held: dict = {}
    for b, q in draws.get("bins") or []:
        left = float(q)
        for w, n in (draws.get("loose") or []) if b is None else []:
            held[(None, w)] = held.get((None, w), 0.0) + float(n)
            left -= float(n)
        if left > _EPS:
            held[(b, None)] = held.get((b, None), 0.0) + left
    return held


def at_places(parts) -> list:
    """[(place, qty), …] from `pick_back`, as `landing` takes them."""
    return [Take((place[0], q), place[1]) for place, q in parts]


def pick_back(held: dict, qty: float, first=()) -> tuple[list, float]:
    """Choose which of the places stock was taken from give `qty` back: one unit for each place in
    `first` (serial units' own bins), then the last one drawn. `held` ({place: qty still out}, in the
    order drawn) is reduced. Returns ([(place, qty), …], what no place explains)."""
    out: dict = {}
    left = float(qty)
    for place, want in [*((p, 1.0) for p in first), *((p, left) for p in reversed(list(held)))]:
        take = min(max(float(held.get(place) or 0), 0.0), want, left)
        if take > _EPS:
            held[place] = float(held[place]) - take
            out[place] = out.get(place, 0.0) + take
            left -= take
    return list(out.items()), max(left, 0.0)


def per_bin(drawn) -> list[tuple[Optional[str], float]]:
    """A draw's [(bin, qty), …] with one entry per bin (and warehouse): one movement each."""
    out: dict = {}
    for t in drawn:
        at = (t[0], getattr(t, "warehouse_id", None))
        out[at] = out.get(at, 0.0) + t[1]
    return [Take((b, q), w) for (b, w), q in out.items()]


def place_units(units, landed) -> None:
    """Point serial units at the bins their stock went to (`landing`): a unit whose own bin is one of
    them keeps it, the others fill what is left."""
    room: dict = {}
    for b, q in landed:
        room[b] = room.get(b, 0.0) + q
    rest = []
    for u in units:
        if room.get(u.bin_id, 0) >= 1 - _EPS:
            room[u.bin_id] -= 1
        else:
            rest.append(u)
    for u in rest:
        to = next((b for b, q in room.items() if q >= 1 - _EPS), None)
        if to in room:
            room[to] -= 1
        u.bin_id = to


async def _check_tracked(db, part_id: str) -> None:
    """The last line of defence: no path may give an untracked product stock or a hold."""
    if not await tracked(db, part_id):
        await require_tracked(db, (await db.execute(select(Part).where(Part.id == part_id))).scalar_one())


async def _check_reach(db, location_id: Optional[str], warehouse_id: Optional[str] = None, *,
                       bin_id: Optional[str] = None) -> Optional[str]:
    """Audit SEC-04: every stock change checks the warehouse scope of the person on the request
    (none for background jobs), here rather than in each of the many routes that move stock.

    Re-review N3: the check is per warehouse. Stock added with no warehouse named lands in the
    bin's warehouse, else the location's default one, else (for someone who can reach only
    another warehouse at the location) the warehouse they can reach. Returns the warehouse the
    row should be in (None = leave it to `row_for`, unchanged for unrestricted people)."""
    from backend.services import warehouses as _wh
    reach = await _wh.reach_to_move(db)
    if reach is None:
        return warehouse_id
    if not isinstance(reach, _wh.Reach) or location_id in reach.locations:
        await _wh.require_reach(db, location_id, warehouse_id)
        return warehouse_id
    target = warehouse_id or await warehouse_for(db, location_id, bin_id)
    if target is not None and not _wh.reachable(reach, location_id, target) and not warehouse_id and not bin_id:
        from backend.models import Warehouse
        mine = (await db.execute(select(Warehouse.id).where(
            Warehouse.location_id == location_id, Warehouse.kind == "product", Warehouse.deleted_at.is_(None),
            Warehouse.id.in_(list(reach.warehouses) or [""])).order_by(Warehouse.created_at))).scalars().first()
        target = mine or target
    if not _wh.reachable(reach, location_id, target):
        raise await _wh.deny(db, location_id, target if warehouse_id or bin_id else None)
    return target


async def _bump(db, row: StockLevel, attr: str, delta: float) -> None:
    from backend.services.money import add_to_column
    await add_to_column(db, row, attr, delta, round_to=None)


def newest(created_at, number) -> tuple:
    """Newest first. Documents made in the same moment follow their numbers, the last one on top
    (the longer number first, so 100000 comes before 99999)."""
    from sqlalchemy import func
    return created_at.desc(), func.length(number).desc(), number.desc()
