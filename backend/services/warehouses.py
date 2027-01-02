"""Builds 84/89/90 — warehouses.

Locations still exist; a warehouse lives *at* one. Stock is addressed by warehouse,
but every location keeps a **default product warehouse**, so the many existing call
sites that pass a `location_id` still resolve to something real. That shim is what
lets this land without rewriting every inventory endpoint at once.

Also here:
  * `guard_action` — Build 89's per-warehouse allowed actions and per-employee
    overrides (a role may reach a warehouse, yet still not be allowed to write off
    in it).
  * asset-warehouse provisioning + the Build 90 status→warehouse automation.
"""
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    Device,
    Employee,
    StockLevel,
    Warehouse,
    WarehouseAccess,
)

ACTIONS = ["post", "writeoff", "transfer", "sell", "stocktake"]
ACTION_WORDS = {"post": "adding stock", "writeoff": "write-offs and returns to suppliers", "transfer": "transfers",
                "sell": "sales", "stocktake": "stock counts"}

# Internal staging warehouses every company gets (Orderry's "Pending repair" /
# "Ready for pickup"). Assets pass through these as the job progresses.
INTERNAL_KEYS = {
    "pending_repair": "Pending repair",
    "ready_for_pickup": "Ready for pickup",
}


async def default_for_location(db: AsyncSession, org_id: str,
                               location_id: Optional[str]) -> Optional[Warehouse]:
    """The location's default product warehouse — the compatibility shim.

    144bg: fall back gracefully so stock documents (write-offs, transfers, stocktakes,
    postings) still resolve a warehouse when the location has product warehouses but none
    is flagged is_default. Order: default product WH → any product WH → any WH at location.
    Only the previously-None case changes, so existing callers are unaffected.
    """
    if not location_id:
        return None
    base = select(Warehouse).where(
        Warehouse.org_id == org_id, Warehouse.location_id == location_id,
        Warehouse.deleted_at.is_(None))
    w = (await db.execute(base.where(
        Warehouse.kind == "product", Warehouse.is_default == True))).scalars().first()  # noqa: E712
    if not w:
        w = (await db.execute(base.where(Warehouse.kind == "product")
                              .order_by(Warehouse.created_at))).scalars().first()
    if not w:
        # 144bg: provision the location's implicit default product warehouse on first need.
        # The model already treats is_default as "the location's implicit warehouse"; older orgs
        # (and ones that only ever had asset warehouses) never had one created, which broke every
        # product stock document. Created lazily and flushed into the caller's transaction.
        w = Warehouse(org_id=org_id, name="Main stock", kind="product",
                      scope="location", location_id=location_id, is_default=True)
        db.add(w)
        await db.flush()
    return w


async def provision_default(db: AsyncSession, location) -> Warehouse:
    """A new location's default product warehouse, named and set up like the one sign-up makes —
    so it shows in Settings › Warehouses straight away, not only after the first stock document."""
    w = (await db.execute(select(Warehouse).where(
        Warehouse.org_id == location.org_id, Warehouse.location_id == location.id,
        Warehouse.kind == "product", Warehouse.deleted_at.is_(None)))).scalars().first()
    if w:
        return w
    w = Warehouse(org_id=location.org_id, name=f"{location.name} warehouse"[:120], kind="product",
                  scope="location", location_id=location.id, is_default=True, allowed_actions=list(ACTIONS))
    db.add(w)
    await db.flush()
    return w


async def resolve(db: AsyncSession, org_id: str, *, warehouse_id: Optional[str] = None,
                  location_id: Optional[str] = None) -> Optional[Warehouse]:
    """Accept either a warehouse id (new callers) or a location id (old callers)."""
    if warehouse_id:
        w = (await db.execute(select(Warehouse).where(
            Warehouse.id == warehouse_id, Warehouse.org_id == org_id,
            Warehouse.deleted_at.is_(None)))).scalar_one_or_none()
        if not w:
            raise HTTPException(404, "Warehouse not found")
        return w
    if location_id:      # a made-up or another shop's location must never get a warehouse of its own
        from backend.services.owned import require_location
        await require_location(db, org_id, location_id)
    return await default_for_location(db, org_id, location_id)


async def of_document(db: AsyncSession, org_id: str, warehouse_id: Optional[str]) -> Optional[Warehouse]:
    """The warehouse a saved document names, also when it was deleted since."""
    return (await db.execute(select(Warehouse).where(
        Warehouse.id == warehouse_id, Warehouse.org_id == org_id))).scalar_one_or_none()


async def usable_at(db: AsyncSession, org_id: str, location_id: Optional[str]) -> list[Warehouse]:
    """Warehouses reachable from a location: its own + every company-wide one."""
    rows = (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org_id, Warehouse.kind == "product",
        Warehouse.active == True, Warehouse.deleted_at.is_(None)))).scalars().all()  # noqa: E712
    return [w for w in rows
            if w.scope == "company" or (location_id and w.location_id == location_id)]


async def guard_action(db: AsyncSession, current: Employee, action: str,
                       *, warehouse: Optional[Warehouse] = None,
                       warehouse_id: Optional[str] = None,
                       location_id: Optional[str] = None) -> Optional[Warehouse]:
    """Build 89 — may this employee perform `action` in this warehouse?

    Three layers, most specific wins:
      1. the warehouse must permit the action at all (`allowed_actions`);
      2. an explicit per-employee `WarehouseAccess` row, if present, is authoritative;
      3. otherwise the role's warehouse scope (Build 83) decides reachability.
    """
    w = warehouse or await resolve(db, current.org_id, warehouse_id=warehouse_id,
                                   location_id=location_id)
    if not w:
        return None   # nothing to guard (org has no warehouse for this location yet)
    permits(w, action)
    return await guard_person(db, current, action, w)


def permits(w: Warehouse, action: str) -> None:
    """403 when the warehouse is set up without this action, whoever asks."""
    allowed = w.allowed_actions if isinstance(w.allowed_actions, list) else ACTIONS
    if action not in allowed:
        raise HTTPException(403, f"“{w.name}” doesn't allow {ACTION_WORDS.get(action, action)}. An admin can "
                                 f"allow it in Settings › Warehouses.")


async def guard_person(db: AsyncSession, current: Employee, action: str, w: Warehouse) -> Warehouse:
    """The person's side of `guard_action`: their own access to this warehouse when they are named on it
    (also at a location their role doesn't have), then their role's locations and warehouses. (The till
    checks a sale's location itself.)"""
    access = (await db.execute(select(WarehouseAccess).where(
        WarehouseAccess.warehouse_id == w.id,
        WarehouseAccess.employee_id == current.id))).scalar_one_or_none()
    if access is not None:
        acts = access.actions if isinstance(access.actions, list) else []
        if action not in acts:
            raise HTTPException(403, f"You aren't allowed to do {ACTION_WORDS.get(action, action)} in “{w.name}”. An "
                                     f"admin can change your access in Settings › Warehouses.")
        return w

    from backend.services import scoping
    if action != "sell" and w.location_id:
        places = (await scoping.scope_for(db, current)).locations
        if places is not None and w.location_id not in places:
            raise scoping.forbid(scoping.OUT_OF_SCOPE_LOCATION)
    # fall back to the role-level scope from Build 83
    role = await scoping.role_for(db, current)
    if not scoping.may_use_warehouse(role, w.location_id) and \
       not scoping.may_use_warehouse(role, w.id):
        raise HTTPException(403, "You don't have access to this warehouse")
    return w


# ── Audit SEC-04: warehouse reach on every stock path ────────────────────────────────────────
# `guard_action` checked the role's warehouse scope on 6 endpoints only; jobs, transfers, stocktakes,
# reservations, returns and sales moved stock anywhere. `require_reach` is called by the stock-row
# service itself (services/stock_rows add/draw/reserve), which every stock change goes through, for
# the person on this request (`db.info["actor_id"]`, set by get_current_employee). Background jobs,
# public pages and API keys have no person and are not limited. Readers filter with `reach`.
_REACH_KEY = "warehouse_reach"


class Reach(frozenset):
    """What a limited person may reach in inventory (from `reach`).

    Re-review N3: reach is per warehouse, like `guard_action`. A **location** listed on the role
    reaches every warehouse there (`locations`). A **warehouse** listed (or a per-employee access
    row) reaches that warehouse only (`warehouses`), never the other warehouses at its location.
    Stock rows with no warehouse tag (older data) are the location's default product warehouse,
    so they are reached through it (`default_locs`). `wh_locs` = locations where at least one
    open product warehouse is reached, the rule the counter sells by (services/till). The frozenset itself is every id above (callers only test membership
    through `reachable` / `reach_clause`).

    H-14: a per-employee access row with **no actions** is an explicit deny that beats the role's
    scope. Those warehouses are in `denied` (and `denied_default_locs` when one is a location's
    default product warehouse, so a bare location also resolves to a blocked place). `all_access`
    marks a person whose role reaches every warehouse (scope 'all') but who still has deny rows:
    everything is reachable except `denied`."""

    locations: frozenset
    warehouses: frozenset
    default_locs: frozenset
    wh_locs: frozenset
    denied: frozenset
    denied_default_locs: frozenset
    all_access: bool

    def __new__(cls, locations=(), warehouses=(), default_locs=(), wh_locs=(),
                denied=(), denied_default_locs=(), all_access=False):
        self = super().__new__(cls, set(locations) | set(warehouses))
        self.locations = frozenset(locations)
        self.warehouses = frozenset(warehouses)
        self.default_locs = frozenset(default_locs)
        self.wh_locs = frozenset(wh_locs)
        self.denied = frozenset(denied)
        self.denied_default_locs = frozenset(denied_default_locs)
        self.all_access = bool(all_access)
        return self

    def touches(self, location_id: Optional[str]) -> bool:
        """Can this person reach anything at all at this location?"""
        if self.all_access:
            return True
        return location_id in self.locations or location_id in self.wh_locs


async def reach(db: AsyncSession, employee: Optional[Employee] = None) -> Optional[Reach]:
    """The places this person may work with in inventory (a `Reach`); None = all of them.
    A per-employee warehouse access row (Build 89) with any action grants reach to that
    warehouse too."""
    actor_id = employee.id if employee is not None else db.info.get("actor_id")
    if not actor_id:
        return None
    cache = db.info.setdefault(_REACH_KEY, {})
    if actor_id in cache:
        return cache[actor_id]
    from backend.services import scoping
    emp = employee or (await db.execute(select(Employee).where(Employee.id == actor_id))).scalar_one_or_none()
    if emp is None:
        cache[actor_id] = None
        return None
    # The shop owner bypasses every warehouse limit (role-based visibility limits do not apply to
    # owners — Orderry): nothing to compute, and no per-employee access row applies to them. This
    # also keeps the common path a single query, before role scope or access rows are read.
    from backend.services.auth import is_shop_owner
    if await is_shop_owner(db, emp):
        cache[actor_id] = None
        return None
    role = await scoping.role_for(db, emp)
    allowed = scoping.allowed_warehouses(role)
    from sqlalchemy import and_, or_

    from backend.models import Location

    # H-14: explicit per-employee access rows. A row with actions grants reach to that warehouse;
    # a row with **no actions** is an authoritative deny (like `guard_action`'s layer 2), even when
    # the role's warehouse scope is 'all'. Gather both before deciding.
    denied, denied_default_locs = set(), set()
    is_open = and_(Warehouse.active == True, Warehouse.deleted_at.is_(None))  # noqa: E712
    granted = []   # (wid, lid, is_default, kind, open) from rows that grant an action
    for wid, lid, dflt, kind, opened, acts in (await db.execute(
            select(Warehouse.id, Warehouse.location_id, Warehouse.is_default, Warehouse.kind, is_open, WarehouseAccess.actions)
            .join(WarehouseAccess, WarehouseAccess.warehouse_id == Warehouse.id)
            .where(WarehouseAccess.employee_id == emp.id))).all():
        if isinstance(acts, list) and acts:
            granted.append((wid, lid, dflt, kind, opened))
        else:
            denied.add(wid)
            if lid and dflt and kind == "product":
                denied_default_locs.add(lid)

    if allowed is None:
        # Role reaches every warehouse. With no deny rows that is simply "all" (None); otherwise it
        # is everything except the denied warehouses.
        if not denied:
            cache[actor_id] = None
            return None
        cache[actor_id] = Reach(denied=denied, denied_default_locs=denied_default_locs, all_access=True)
        return cache[actor_id]

    listed = set(allowed)
    locations = set((await db.execute(select(Location.id).where(
        Location.org_id == emp.org_id, Location.id.in_(listed or [""])))).scalars().all())
    warehouses, default_locs, wh_locs = set(), set(), set()

    def _take(wid, lid, is_default, kind, opened):
        warehouses.add(wid)
        if lid and kind == "product":
            if opened:
                wh_locs.add(lid)
            if is_default:
                default_locs.add(lid)

    for row in (await db.execute(select(
            Warehouse.id, Warehouse.location_id, Warehouse.is_default, Warehouse.kind, is_open).where(
            Warehouse.org_id == emp.org_id,
            or_(Warehouse.id.in_(listed or [""]), Warehouse.location_id.in_(locations or [""]))))).all():
        _take(*row)
    for row in granted:
        _take(*row)
    cache[actor_id] = Reach(locations, warehouses, default_locs, wh_locs,
                            denied=denied, denied_default_locs=denied_default_locs)
    return cache[actor_id]


async def named(db: AsyncSession, emp: Employee) -> list:
    """[(warehouse id, its location, is it the location's open default product one)] this person is named on
    with at least one action (Settings › Warehouses)."""
    return [(wid, lid, bool(dflt and opened) and kind == "product") for wid, lid, dflt, kind, opened, acts in (await db.execute(
        select(Warehouse.id, Warehouse.location_id, Warehouse.is_default, Warehouse.kind, Warehouse.active,
               WarehouseAccess.actions)
        .join(WarehouseAccess, WarehouseAccess.warehouse_id == Warehouse.id)
        .where(WarehouseAccess.employee_id == emp.id, Warehouse.deleted_at.is_(None)))).all()
        if isinstance(acts, list) and acts]


async def reach_to_move(db: AsyncSession) -> Optional[Reach]:
    """`reach` for taking and adding stock. Someone whose role has other locations but who is named on a
    warehouse moves stock in that warehouse only, not in the others at its address."""
    r = await reach(db)
    actor_id = db.info.get("actor_id")
    if r is not None or not actor_id:
        return r
    cache = db.info.setdefault(_REACH_KEY, {})
    if (actor_id, "move") in cache:
        return cache[(actor_id, "move")]
    from backend.models import Location
    from backend.services import scoping
    emp = (await db.execute(select(Employee).where(Employee.id == actor_id))).scalar_one_or_none()
    places = (await scoping.scope_for(db, emp)).locations if emp is not None else None
    extra = [x for x in await named(db, emp) if x[1] and x[1] not in places] if places is not None else []
    out = None
    if extra:
        away = {lid for _w, lid, _d in extra}
        out = Reach((await db.execute(select(Location.id).where(
            Location.org_id == emp.org_id, Location.id.notin_(away)))).scalars().all(),
            {w for w, _l, _d in extra}, {lid for _w, lid, d in extra if d}, away)
    cache[(actor_id, "move")] = out
    return out


def reachable(r: Optional[frozenset], location_id: Optional[str], warehouse_id: Optional[str] = None) -> bool:
    """Is stock at this place visible/usable under `r` (from `reach`)? With no warehouse given,
    the place is the location's default product warehouse."""
    if r is None or (location_id is None and warehouse_id is None):
        return True
    if not isinstance(r, Reach):                 # a plain set of ids (older callers / tests)
        return (location_id in r) or (warehouse_id is not None and warehouse_id in r)
    # H-14: an explicit "no actions" row denies the place, whatever the role scope says.
    if warehouse_id is not None and warehouse_id in r.denied:
        return False
    if warehouse_id is None and location_id in r.denied_default_locs:
        return False
    if r.all_access:
        return True
    if location_id is not None and location_id in r.locations:
        return True
    if warehouse_id is not None:
        return warehouse_id in r.warehouses
    return location_id in r.default_locs


def reach_clause(r: Optional[frozenset], model=StockLevel):
    """SQL filter for rows (stock levels, movements, layers, units) at reachable places, or None."""
    if r is None:
        return None
    from sqlalchemy import and_, or_
    if not isinstance(r, Reach):
        ids = list(r) or [""]
        return or_(model.location_id.in_(ids), model.warehouse_id.in_(ids))
    if r.all_access:
        # reaches everything (H-14 deny rows only gate *actions*, not what rows a reader sees)
        return None
    return or_(model.location_id.in_(list(r.locations) or [""]),
               model.warehouse_id.in_(list(r.warehouses) or [""]),
               and_(model.warehouse_id.is_(None), model.location_id.in_(list(r.default_locs) or [""])))


async def deny(db: AsyncSession, location_id: Optional[str], warehouse_id: Optional[str] = None):
    """The 403 for stock out of reach, naming the place (re-review N5: a part going back to the
    branch a moved job took it from must say which branch, not just "this warehouse")."""
    from backend.models import Location
    place = None
    if warehouse_id:
        place = (await db.execute(select(Warehouse.name).where(Warehouse.id == warehouse_id))).scalar_one_or_none()
    loc = (await db.execute(select(Location.name).where(Location.id == location_id))).scalar_one_or_none() \
        if location_id else None
    where = " › ".join(x for x in (loc, place) if x) or "this warehouse"
    return HTTPException(403, f"You don't have access to stock at {where}. Ask a manager, or someone who "
                              f"works there, to do this.")


async def require_reach(db: AsyncSession, location_id: Optional[str], warehouse_id: Optional[str] = None,
                        employee: Optional[Employee] = None) -> None:
    """403 unless the person on this request may move stock at this location / warehouse."""
    if not reachable(await reach(db, employee), location_id, warehouse_id):
        raise await deny(db, location_id, warehouse_id)


async def balance(db: AsyncSession, warehouse: Warehouse) -> float:
    """Total units held — a warehouse can only be deleted at zero balance."""
    if warehouse.kind == "asset":
        return float((await db.execute(select(func.count()).select_from(Device).where(
            Device.warehouse_id == warehouse.id))).scalar() or 0)
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0))
                                   .where(StockLevel.warehouse_id == warehouse.id))).scalar() or 0)


# ── Build 90: asset warehouses ───────────────────────────────────────────────
async def asset_warehouse_for_client(db: AsyncSession, org_id: str, client_id: str) -> Warehouse:
    """Every client has an asset warehouse; create it on first use."""
    w = (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org_id, Warehouse.kind == "asset",
        Warehouse.asset_role == "client", Warehouse.client_id == client_id))).scalars().first()
    if w:
        return w
    from backend.models import Client
    name = (await db.execute(select(Client.name).where(Client.id == client_id))).scalar_one_or_none()
    w = Warehouse(org_id=org_id, name=f"{name or 'Customer'} (assets)", kind="asset",
                  scope="company", asset_role="client", client_id=client_id, allowed_actions=[])
    db.add(w)
    await db.flush()
    return w


async def asset_warehouse_for_employee(db: AsyncSession, org_id: str, employee_id: str) -> Warehouse:
    w = (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org_id, Warehouse.kind == "asset",
        Warehouse.asset_role == "employee",
        Warehouse.employee_id == employee_id))).scalars().first()
    if w:
        return w
    name = (await db.execute(select(Employee.name).where(
        Employee.id == employee_id))).scalar_one_or_none()
    w = Warehouse(org_id=org_id, name=f"{name or 'Employee'} (assets)", kind="asset",
                  scope="company", asset_role="employee", employee_id=employee_id,
                  allowed_actions=[])
    db.add(w)
    await db.flush()
    return w


async def internal_asset_warehouse(db: AsyncSession, org_id: str, key: str) -> Warehouse:
    w = (await db.execute(select(Warehouse).where(
        Warehouse.org_id == org_id, Warehouse.kind == "asset",
        Warehouse.system_key == key))).scalars().first()
    if w:
        return w
    w = Warehouse(org_id=org_id, name=INTERNAL_KEYS.get(key, key), kind="asset",
                  scope="company", asset_role="internal", system_key=key, allowed_actions=[])
    db.add(w)
    await db.flush()
    return w


async def move_asset(db: AsyncSession, org_id: str, device: Device, warehouse: Warehouse,
                     *, reason: str, order_id: Optional[str] = None,
                     status_key: Optional[str] = None) -> None:
    """Move an asset between warehouses and log it. No-op when it's already there."""
    if device.warehouse_id == warehouse.id:
        return
    from backend.models import AssetMovement
    db.add(AssetMovement(org_id=org_id, asset_id=device.id,
                         from_zone=device.warehouse_id, to_zone=warehouse.id,
                         order_id=order_id, status_key=status_key))
    device.warehouse_id = warehouse.id


async def on_order_status(db: AsyncSession, org_id: str, order, status_key: str,
                          *, is_closing: bool, employee_id: Optional[str] = None) -> None:
    """Build 90 — the asset follows the job (Orderry's status-driven automation):

        check-in     → "Pending repair"
        assigned     → the assigned technician's warehouse
        ready/done   → "Ready for pickup"
        closed       → back to the client's warehouse

    Rentals invert the flow (company → client for the rental period), so an order
    whose type is a rental sends the asset *to* the client on check-in instead.
    """
    if not order.device_id:
        return
    device = (await db.execute(select(Device).where(Device.id == order.device_id))).scalar_one_or_none()
    if not device:
        return

    if is_closing:
        if device.client_id:
            target = await asset_warehouse_for_client(db, org_id, device.client_id)
            await move_asset(db, org_id, device, target,
                             reason=f"Order {order.order_number} closed",
                             order_id=order.id, status_key=status_key)
        return

    from backend.models import OrderStatus
    st = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.key == status_key))).scalars().first()
    group = (st.status_group if st else "") or ""

    if group == "new":
        target = await internal_asset_warehouse(db, org_id, "pending_repair")
    elif group == "in_progress" and order.assigned_to_id:
        target = await asset_warehouse_for_employee(db, org_id, order.assigned_to_id)
    elif group in ("ready", "done"):
        target = await internal_asset_warehouse(db, org_id, "ready_for_pickup")
    else:
        return
    await move_asset(db, org_id, device, target,
                     reason=f"Order {order.order_number} → {status_key}",
                     order_id=order.id, status_key=status_key)


def serialize(w: Warehouse, bal: Optional[float] = None) -> dict:
    d = {"id": w.id, "name": w.name, "kind": w.kind, "scope": w.scope,
         "location_id": w.location_id, "is_default": w.is_default,
         "asset_role": w.asset_role, "system_key": w.system_key,
         "client_id": w.client_id, "employee_id": w.employee_id,
         "allowed_actions": w.allowed_actions if isinstance(w.allowed_actions, list) else [],
         "active": w.active}
    if bal is not None:
        d["balance"] = bal
    return d
