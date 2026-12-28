"""P3-05 — "Your part has arrived".

When stock comes in for a product that a job waiting for parts needs, and that makes the job's
part available where it wasn't before, the job is flagged ("Part arrived: iPhone 13 screen"),
its technician (or its manager when nobody is assigned) gets an in-app notification and push,
and the job offers a ready-made customer text that a person sends with one tap. Nothing is ever
sent to the customer from here.

Every path that brings stock in (purchase order receipt, posting, count-in, transfer in, a sale
or return put back on the shelf, a stocktake surplus, a bin move …) ends in `stock_rows.add`, so
the detection sits there instead of in each route:

- `stock_rows.add` / `draw` / `reserve` call `note_add` / `note_draw` / `note_reserve`. The first
  add of a product at a location in a transaction snapshots, before anything moves, the waiting
  jobs there and the stock that was free (on hand minus reserved), reconstructed from the changes
  this transaction already made. Draws and reservations are only remembered (no queries).
- At the transaction's real commit (`before_commit`, outermost only) each snapshot is compared
  with the numbers now. Jobs share the free stock oldest first; a job counts when its need was
  not covered before and is covered now. Its need is its lines' pending stock minus what it
  already holds reserved, so a job whose part was written off to it on receipt (a PO raised from
  the job) counts too, and stock reserved for another job frees nothing for this one.
- One alert per job per arrival: a job that already shows an open alert for the same product
  gets nothing new. Branches: only jobs at the location the stock came into.

Savepoints: changes made in a savepoint that rolls back are forgotten (services/after_commit).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import event, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from backend.services.after_commit import current_tx, is_outermost, undone
from backend.services.dates import now_utc

log = logging.getLogger("tekly.part_arrivals")

KIND = "inventory.part_arrived"
_INFO = "tekly_part_arrivals"
_EPS = 1e-9
WAITING_KEYS = {"waiting_parts"}          # the default "Waiting parts" status, whatever its group


@dataclass
class _Key:
    part_id: str
    location_id: str
    avail: list = field(default_factory=list)     # [(tx tag, delta)] changes to on-hand in this tx
    res: list = field(default_factory=list)       # [(tx tag, delta)] changes to reserved
    snap: dict | None = None                   # taken at the first add, before it
    snap_tag: object = None


def _state(db) -> dict | None:
    sync = getattr(db, "sync_session", db)
    return sync.info.get(_INFO)


def _key(db, part_id: str, location_id: str) -> _Key:
    sync = getattr(db, "sync_session", db)
    st = sync.info.setdefault(_INFO, {"db": db, "keys": {}})
    if isinstance(db, AsyncSession):
        st["db"] = db
    k = st["keys"].get((part_id, location_id))
    if k is None:
        k = st["keys"][(part_id, location_id)] = _Key(part_id, location_id)
    return k


def _sum(changes: list) -> float:
    return sum(d for _t, d in changes)


# ── hooks called by stock_rows ─────────────────────────────────────────────────
async def note_add(db, part_id: str, location_id: str, qty: float) -> None:
    """Stock is about to be added (call BEFORE the row changes)."""
    if not part_id or not location_id or qty is None:
        return
    if not isinstance(db, AsyncSession):
        return
    k = _key(db, part_id, location_id)
    if qty > _EPS and k.snap is None:
        try:
            k.snap = await _snapshot(db, part_id, location_id, k)
            k.snap_tag = current_tx(db)
        except Exception:  # noqa: BLE001 — an alert must never stop stock coming in
            log.exception("part-arrival snapshot failed (part=%s)", part_id)
            k.snap = None
    k.avail.append((current_tx(db), float(qty)))


def note_draw(db, part_id: str, location_id: str, qty: float) -> None:
    if qty and isinstance(db, AsyncSession):
        _key(db, part_id, location_id).avail.append((current_tx(db), -float(qty)))


def note_reserve(db, part_id: str, location_id: str, delta: float) -> None:
    if delta and isinstance(db, AsyncSession):
        _key(db, part_id, location_id).res.append((current_tx(db), float(delta)))


# ── the shop's switch (Settings > Job defaults) ─────────────────────────────────────
async def enabled(db, org_id: str) -> bool:
    """Does this shop want "Part arrived" alerts? On unless the shop turned them off."""
    from backend.models import Organisation
    return (await db.execute(select(Organisation.part_arrived_alerts).where(
        Organisation.id == org_id))).scalar_one_or_none() is not False


async def clear_all(db, org_id: str, by_id: str | None) -> None:
    """The shop turned the alerts off: what is showing goes away for good, so turning them on again
    later starts with new deliveries, not old ones. The caller commits."""
    from backend.models import PartArrival
    await db.execute(update(PartArrival).where(
        PartArrival.org_id == org_id, PartArrival.cleared_at.is_(None))
        .values(cleared_at=now_utc(), cleared_by_id=by_id, cleared_how="switched_off")
        .execution_options(synchronize_session=False))


# ── reading the shop ───────────────────────────────────────────────────────────
async def waiting_keys(db, org_id: str) -> set[str]:
    """Work-order statuses that mean "waiting": the default Waiting parts status and any status
    the shop put in the Pending group."""
    from backend.models import OrderStatus
    keys = set(WAITING_KEYS)
    for (k,) in (await db.execute(select(OrderStatus.key).where(
            or_(OrderStatus.org_id == org_id, OrderStatus.org_id.is_(None)),
            OrderStatus.status_group == "pending", OrderStatus.is_estimate == False,  # noqa: E712
            or_(OrderStatus.record_type == "work_order", OrderStatus.record_type.is_(None))))).all():
        if k:
            keys.add(k)
    return keys


async def _stock(db, part_id: str, location_id: str) -> tuple[float, float]:
    from backend.models import StockLevel
    a, r = (await db.execute(select(
        func.coalesce(func.sum(StockLevel.qty_available), 0), func.coalesce(func.sum(StockLevel.qty_reserved), 0))
        .where(StockLevel.part_id == part_id, StockLevel.location_id == location_id))).one()
    return float(a or 0), float(r or 0)


async def _needs(db, part_id: str, location_id: str, order_ids: list | None = None,
                 org_id: str | None = None, keys: set | None = None) -> dict[str, float]:
    """{order_id: units still needed} for jobs with this product pending: pending stock on its lines
    minus what the job holds reserved here."""
    from backend.models import Order, OrderLine, StockReservation
    q = (select(OrderLine.order_id, func.sum(OrderLine.pending_stock)).join(Order, Order.id == OrderLine.order_id)
         .where(OrderLine.ref_id == part_id, or_(OrderLine.kind == "product", OrderLine.line_type == "part"),
                Order.location_id == location_id))
    if order_ids is not None:
        q = q.where(Order.id.in_(order_ids or [""]))
    else:
        q = q.where(Order.org_id == org_id, Order.is_estimate == False, Order.archived == False,  # noqa: E712
                    Order.status.in_(keys or {""}), OrderLine.pending_stock > 0)
    pending = {oid: float(n or 0) for oid, n in (await db.execute(q.group_by(OrderLine.order_id))).all()}
    if order_ids is not None:
        for oid in order_ids:
            pending.setdefault(oid, 0.0)
    if not pending:
        return {}
    held = dict((await db.execute(select(StockReservation.order_id, func.sum(StockReservation.qty)).where(
        StockReservation.part_id == part_id, StockReservation.location_id == location_id,
        StockReservation.released == False, StockReservation.order_id.in_(list(pending)))  # noqa: E712
        .group_by(StockReservation.order_id))).all())
    return {oid: max(n - float(held.get(oid) or 0), 0.0) for oid, n in pending.items()}


async def _snapshot(db, part_id: str, location_id: str, k: _Key) -> dict | None:
    from backend.models import Order, Part
    org_id = (await db.execute(select(Part.org_id).where(Part.id == part_id))).scalar_one_or_none()
    if not org_id:
        return None
    cache = _state(db).setdefault("waiting", {})      # once per shop per transaction (imports add many)
    if org_id not in cache:         # None = this shop has the alerts switched off
        cache[org_id] = await waiting_keys(db, org_id) if await enabled(db, org_id) else None
    if cache[org_id] is None:
        return {"org_id": org_id, "jobs": []}
    needs = await _needs(db, part_id, location_id, org_id=org_id, keys=cache[org_id])
    if not needs:
        return {"org_id": org_id, "jobs": []}
    jobs = (await db.execute(select(Order.id, Order.status, Order.created_at).where(
        Order.id.in_(list(needs))))).all()
    jobs = sorted(jobs, key=lambda r: (r.created_at is None, r.created_at, r.id))   # oldest first
    avail, res = await _stock(db, part_id, location_id)
    return {"org_id": org_id,
            "jobs": [(j.id, j.status, needs[j.id]) for j in jobs],
            # what was there before this transaction touched it
            "free": (avail - _sum(k.avail)) - (res - _sum(k.res))}


def _ready(needs: list[float], free: float) -> list[bool]:
    """Oldest first: is each job's need covered by the free stock, after the jobs before it?"""
    out, cum = [], 0.0
    for n in needs:
        cum += n
        out.append(cum <= free + _EPS)
    return out


# ── at commit ──────────────────────────────────────────────────────────────────
async def process(db: AsyncSession, keys: list[_Key]) -> list[str]:
    """Flag the jobs whose part became available, and notify. Returns the flagged order ids."""
    from backend.models import Order, Part
    arrived: dict[str, list[str]] = {}       # order_id -> [part_id]
    status_of: dict[str, str] = {}
    org_of: dict[str, str] = {}
    for k in keys:
        snap = k.snap
        if not snap or not snap.get("jobs"):
            continue
        ids = [j[0] for j in snap["jobs"]]
        before = _ready([j[2] for j in snap["jobs"]], snap["free"])
        avail, res = await _stock(db, k.part_id, k.location_id)
        now_need = await _needs(db, k.part_id, k.location_id, order_ids=ids)
        after = _ready([now_need.get(i, 0.0) for i in ids], avail - res)
        current = dict((await db.execute(select(Order.id, Order.status).where(Order.id.in_(ids)))).all())
        for (oid, status, _need), was, now in zip(snap["jobs"], before, after):
            if now and not was and current.get(oid) == status:
                arrived.setdefault(oid, []).append(k.part_id)
                status_of[oid] = status
                org_of[oid] = snap["org_id"]
    if not arrived:
        return []
    names = dict((await db.execute(select(Part.id, Part.name).where(
        Part.id.in_({p for ps in arrived.values() for p in ps})))).all())
    done = []
    for oid, part_ids in arrived.items():
        if await _flag(db, org_of[oid], oid, status_of[oid], part_ids, names):
            done.append(oid)
    return done


async def open_alerts(db, org_id: str, order_ids: list[str]) -> dict[str, object]:
    """{order_id: PartArrival} — the live alert of each job (not cleared, job still in the status
    it was in when the part came in)."""
    from backend.models import Order, PartArrival
    if not order_ids:
        return {}
    rows = (await db.execute(select(PartArrival).join(Order, Order.id == PartArrival.order_id).where(
        PartArrival.org_id == org_id, PartArrival.order_id.in_(order_ids), PartArrival.cleared_at.is_(None),
        PartArrival.status == Order.status).order_by(PartArrival.created_at.desc()))).scalars().all()
    out: dict = {}
    for r in rows:
        out.setdefault(r.order_id, r)
    return out


async def _flag(db, org_id: str, order_id: str, status: str, part_ids: list[str], names: dict) -> bool:
    from backend.models import Order, PartArrival
    from backend.routers.feed import log_system_event
    existing = (await open_alerts(db, org_id, [order_id])).get(order_id)
    new_ids = [p for p in dict.fromkeys(part_ids) if not existing or p not in (existing.part_ids or [])]
    if not new_ids:
        return False                  # this job already shows an alert for this part: one per arrival
    new_names = [names.get(p) or "part" for p in new_ids]
    if existing:
        existing.part_ids = list(existing.part_ids or []) + new_ids
        existing.parts = ", ".join([existing.parts] + new_names)[:300]
        alert = existing
    else:
        alert = PartArrival(org_id=org_id, order_id=order_id, part_ids=new_ids,
                            parts=", ".join(new_names)[:300], status=status)
        db.add(alert)
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one()
    label = ", ".join(new_names)
    head = f"Part arrived: {label}" if len(new_names) == 1 else f"Parts arrived: {label}"
    await log_system_event(db, org_id, "order", order_id, head)
    to = order.assigned_to_id or order.manager_id
    if to and to != db.info.get("actor_id"):
        from backend.services import push
        await push.notify(db, org_id=org_id, employee_id=to, kind=KIND, title=head[:160],
                          body=f"{order.order_number} can go ahead.", deep_link=f"/orders?open={order_id}",
                          commit=False)
    return True


# ── session hooks ──────────────────────────────────────────────────────────────
@event.listens_for(Session, "before_commit")
def _on_commit(session) -> None:
    if not is_outermost(session):
        return                          # a SAVEPOINT release: the caller's work isn't saved yet
    st = session.info.pop(_INFO, None)
    if not st:
        return
    keys = [k for k in st["keys"].values() if k.snap and k.snap.get("jobs")]
    if not keys:
        return
    from sqlalchemy.util import await_only
    await_only(_process_safely(st["db"], keys))


async def _process_safely(db: AsyncSession, keys: list) -> None:
    """In a savepoint: a failure undoes only the alert, never the stock change being committed."""
    try:
        async with db.begin_nested():
            await process(db, keys)
    except Exception:  # noqa: BLE001
        log.exception("part-arrival check failed")


@event.listens_for(Session, "after_soft_rollback")
def _on_rollback(session, rolled_back) -> None:
    st = session.info.get(_INFO)
    if not st:
        return
    if rolled_back.parent is None:
        session.info.pop(_INFO, None)
        return
    for k in st["keys"].values():
        k.avail = [c for c in k.avail if not undone(c[0], rolled_back)]
        k.res = [c for c in k.res if not undone(c[0], rolled_back)]
        if k.snap is not None and undone(k.snap_tag, rolled_back):
            k.snap = k.snap_tag = None       # the add it was taken for is gone; a later add re-takes it


# ── the customer text ──────────────────────────────────────────────────────────
def customer_text(device: str | None) -> str:
    what = (device or "").strip() or "device"
    return (f"Good news, the part for your {what} has arrived. "
            f"We're back on your repair and will let you know when it's ready.")
