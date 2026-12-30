"""Merge duplicate items into one, and undo it.

Every record that points at a merged item (jobs, job items, memberships, moves…) is moved to the one
kept; the list comes from the schema, so a new table can't be missed. The kept item's empty fields are
filled, and it answers to every number the others had. The merged items are deleted after a full,
encrypted copy is stored, which undo uses to put them back with the same ids.

Rows are moved with plain table statements: the item rules (db/asset_numbers.py) would refuse two
items sharing a number halfway through. Callers have checked that every item is this shop's.
"""
import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import Date, DateTime, Numeric, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.db.asset_numbers import ARCHIVED, in_use
from backend.models import AssetMovement, AssetNumber, Client, Device, MergeLog, _uuid
from backend.services import crypto
from backend.services import identifiers as ids
from backend.services.dates import now_utc

MAX_ITEMS = 10
ENTITY = "asset"
FILL = ("brand", "model", "color", "condition", "watch_out", "image_data", "passcode_enc", "passcode_earlier_enc", "purchase_date",
        "asset_group_id", "template_key", "vin", "hin", "imei", "client_id")
DT = Device.__table__
NT = AssetNumber.__table__


def _targets() -> list:
    """Every (table, column) that points at an item, except the number register (moved on its own)."""
    from backend.db.database import Base
    return [(t, c) for t in Base.metadata.sorted_tables if t.name not in (NT.name, DT.name) for c in t.columns
            if any(fk.column.table.name == DT.name for fk in c.foreign_keys)]


def name_of(d) -> str:
    return " ".join(x for x in (d["brand"], d["model"]) if x) or d["asset_type"] or "Item"


def _shown(d) -> dict:
    """{key: (kind, value)} an item shows."""
    out = {}
    for kind in ("vin", "hin", "imei", "serial"):
        k = ids.number_key(ids.normalize(kind, d[kind]))
        if k:
            out.setdefault(k, (kind, d[kind]))
    return out


async def load(db, org_id: str, target_id: str, source_ids: list) -> tuple:
    source_ids = list(dict.fromkeys(source_ids))
    if not source_ids or target_id in source_ids:
        raise HTTPException(400, "Pick at least two items to merge")
    if len(source_ids) >= MAX_ITEMS:
        raise HTTPException(400, f"Merge up to {MAX_ITEMS} items at a time")
    rows = {r["id"]: dict(r) for r in (await db.execute(select(DT).where(
        DT.c.org_id == org_id, DT.c.id.in_([target_id, *source_ids])).with_for_update())).mappings()}
    if len(rows) != len(source_ids) + 1:
        raise HTTPException(404, "One or more items were not found")
    if any(r["converted_to_part_id"] for r in rows.values()):
        raise HTTPException(409, "An item that became a product can't be merged")
    if len({r["owner_type"] for r in rows.values()}) > 1:
        raise HTTPException(409, "A company item and a customer's item can't be merged. Change the owner first.")
    return rows[target_id], [rows[i] for i in source_ids]


def _filled(target: dict, sources: list) -> dict:
    """What the kept item takes from the others: only what it doesn't have."""
    out = {}
    for f in FILL:
        if not target[f]:
            got = next((s[f] for s in sources if s[f]), None)
            if got:
                out[f] = got
    if not target["serial"] or target["is_generated_serial"]:
        real = next((s["serial"] for s in sources if s["serial"] and not s["is_generated_serial"]), None)
        if real:
            out.update(serial=real, is_generated_serial=False)
    if target["asset_status"] == ARCHIVED:      # one of them is still in use, so the item kept is too
        live = next((s for s in sources if s["asset_status"] != ARCHIVED), None)
        if live:
            out["asset_status"] = live["asset_status"] or "in_use"
    custom = dict(target["custom_data"] or {})
    for s in sources:
        for k, v in (s["custom_data"] or {}).items():
            if v not in (None, "", []) and custom.get(k) in (None, "", []):
                custom[k] = v
    if custom != (target["custom_data"] or {}):
        out["custom_data"] = custom
    return out


async def preview(db, org_id: str, target_id: str, source_ids: list) -> dict:
    target, sources = await load(db, org_id, target_id, source_ids)
    sids = [s["id"] for s in sources]
    counts = {}
    for t, c in _targets():
        n = (await db.execute(select(func.count()).select_from(t).where(c.in_(sids)))).scalar() or 0
        if n:
            counts[t.name] = counts.get(t.name, 0) + n
    owners = {s["client_id"] for s in (target, *sources) if s["client_id"]}
    fills = _filled(target, sources)
    return {"target_id": target["id"], "jobs": counts.get("orders", 0) + counts.get("order_items", 0),
            "other_records": sum(n for k, n in counts.items() if k not in ("orders", "order_items")),
            "fills": [f for f in fills if f not in ("is_generated_serial", "passcode_enc", "passcode_earlier_enc", "template_key", "asset_status")],
            "different_owners": len(owners) > 1}


def _revive(table, row: dict) -> dict:
    out = {}
    for k, v in row.items():
        c = table.c.get(k)
        if c is None:
            continue
        if isinstance(v, str):
            if isinstance(c.type, DateTime):
                v = datetime.fromisoformat(v)
            elif isinstance(c.type, Date):
                v = date.fromisoformat(v[:10])
            elif isinstance(c.type, Numeric):
                v = Decimal(v)
        out[k] = v
    return out


def _seal(data: dict) -> str:
    def plain(v):
        return v.isoformat() if isinstance(v, (date, datetime)) else str(v)
    return crypto.encrypt(json.dumps(data, default=plain))


async def _hold(db, org_id: str, device_id: str, numbers: dict, current) -> None:
    """Put the free ones of these numbers on an item."""
    taken = set((await db.execute(select(NT.c.key).where(NT.c.org_id == org_id, NT.c.key.in_(list(numbers))))).scalars())
    for k, (kind, value) in numbers.items():
        if k not in taken:
            await db.execute(insert(NT).values(id=_uuid(), org_id=org_id, device_id=device_id, kind=kind, key=k,
                                               value=value, current=k in current, generated=False, created_at=now_utc()))


async def merge(db, org_id: str, actor_id: str, target_id: str, source_ids: list, *, passcode: bool = True) -> str:
    """``passcode``: whether this person may see the items' unlock codes; if not, none is carried over."""
    target, sources = await load(db, org_id, target_id, source_ids)
    sids = [s["id"] for s in sources]
    numbers = [dict(r) for r in (await db.execute(select(NT).where(
        NT.c.device_id.in_([target_id, *sids])))).mappings()]
    moved: dict = {}
    try:
        for t, c in _targets():
            if "id" not in t.c:
                continue
            rows = (await db.execute(select(t.c.id, c).where(c.in_(sids)))).all()
            if rows:
                moved[f"{t.name}.{c.name}"] = {str(i): src for i, src in rows}
                await db.execute(update(t).where(c.in_(sids)).values({c.name: target_id}))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Two of these items are on the same job or membership. "
                                 "Remove one of them there first, then merge.")
    fills = _filled(target, sources)
    if not passcode:
        fills.pop("passcode_enc", None)
        fills.pop("passcode_earlier_enc", None)
    await db.execute(update(NT).where(NT.c.device_id.in_(sids)).values(device_id=target_id, current=False))
    await db.execute(delete(DT).where(DT.c.id.in_(sids)))
    if fills:
        await db.execute(update(DT).where(DT.c.id == target_id).values(**fills))
    await db.execute(update(NT).where(NT.c.device_id == target_id, NT.c.key.in_(_shown({**target, **fills})))
                     .values(current=True))
    if {**target, **fills}["asset_status"] != ARCHIVED:
        # archived items hold no numbers: theirs find the kept item too, unless another item has them now
        here = _shown({**target, **fills})
        await _hold(db, org_id, target_id, {**{k: v for s in sources for k, v in _shown(s).items()}, **here}, here)
    log = MergeLog(org_id=org_id, entity_type=ENTITY, target_id=target_id, moved=moved, created_by_id=actor_id,
                   source_snapshots=[{"sealed": _seal({"items": sources, "numbers": numbers, "fills": fills,
                                                       "before": {k: target[k] for k in fills}})}],
                   target_before={"client_ids": sorted({r["client_id"] for r in (target, *sources) if r["client_id"]})})
    db.add(log)
    names = ", ".join(f"{name_of(s)} ({s['serial'] or s['vin'] or s['hin'] or s['imei'] or 'no number'})" for s in sources)
    db.add(AssetMovement(org_id=org_id, asset_id=target_id, event_type="merge", note=f"Merged in {names}",
                         created_by_id=actor_id))
    await db.flush()
    log_id = log.id
    await db.commit()
    db.expire_all()
    return log_id


async def undo(db, org_id: str, actor_id: str, log_id: str) -> int:
    log = (await db.execute(select(MergeLog).where(MergeLog.id == log_id, MergeLog.org_id == org_id,
                                                   MergeLog.entity_type == ENTITY).with_for_update())).scalar_one_or_none()
    if log is None:
        raise HTTPException(404, "Merge not found")
    if log.undone_at:
        raise HTTPException(409, "This merge was already undone")
    target = (await db.execute(select(DT).where(DT.c.id == log.target_id, DT.c.org_id == org_id))).mappings().first()
    if target is None:
        raise HTTPException(409, "The merged item no longer exists, so this can't be undone")
    kept = json.loads(crypto.decrypt(log.source_snapshots[0]["sealed"]))
    items = [_revive(DT, s) for s in kept["items"]]
    clients = {s["client_id"] for s in items if s["client_id"]}
    alive = set((await db.execute(select(Client.id).where(Client.id.in_(clients)))).scalars()) if clients else set()
    if clients - alive:
        raise HTTPException(409, "The owner of a merged item was deleted, so this can't be undone")
    # Every number that comes back must still be here, or be free.
    back_shown = {k for s in items for k in _shown(s)}
    theirs = {n["key"] for n in kept["numbers"] if n["device_id"] != log.target_id or n["key"] in back_shown}
    now_on = {r["key"]: dict(r) for r in (await db.execute(select(NT).where(
        NT.c.org_id == org_id, NT.c.key.in_({n["key"] for n in kept["numbers"]} | back_shown)))).mappings()}
    for k in sorted(theirs):
        if k in now_on and now_on[k]["device_id"] != log.target_id:
            d = (await db.execute(select(DT).where(DT.c.id == now_on[k]["device_id"]))).mappings().one()
            raise HTTPException(409, {"code": "number_taken", "asset_id": d["id"], "number": now_on[k]["value"],
                                      "message": f"{now_on[k]['value']} is on another item now ({name_of(d)}). "
                                                 "Change it there first, then undo."})
    for s in items:
        await db.execute(insert(DT).values(**s))
    by_name = {f"{t.name}.{c.name}": (t, c) for t, c in _targets()}
    for key, rows in log.moved.items():
        t, c = by_name.get(key, (None, None))
        if t is None:
            continue
        for src in set(rows.values()):
            mine = [i for i, s in rows.items() if s == src]
            for n in range(0, len(mine), 500):      # only what is still on the kept item
                await db.execute(update(t).where(t.c.id.in_(mine[n:n + 500]), c == log.target_id).values({c.name: src}))
    fills, before = _revive(DT, kept["fills"]), _revive(DT, kept["before"])
    back = {k: before[k] for k, v in fills.items() if target[k] == v}      # changed since: the newer value stays
    if back:
        await db.execute(update(DT).where(DT.c.id == log.target_id).values(**back))
    shown = _shown({**target, **back})
    for n in kept["numbers"]:
        if n["device_id"] != log.target_id:
            if n["key"] in now_on:
                await db.execute(update(NT).where(NT.c.id == now_on[n["key"]]["id"])
                                 .values(device_id=n["device_id"], current=n["current"], generated=n["generated"]))
            else:
                await db.execute(insert(NT).values(**_revive(NT, n)))
                now_on[n["key"]] = n
    archived = {**target, **back}["asset_status"] == ARCHIVED
    # what the merge took from archived items is free again, and an item that is archived again holds none
    let_go = {k for s in items if s["asset_status"] == ARCHIVED for k in _shown(s)} - {n["key"] for n in kept["numbers"]}
    await db.execute(delete(NT).where(NT.c.device_id == log.target_id,
                                      NT.c.id.is_not(None) if archived else NT.c.key.in_(let_go - set(shown))))
    await db.execute(update(NT).where(NT.c.device_id == log.target_id).values(current=NT.c.key.in_(shown)))
    # A number nobody holds any more (released since) goes to the item that shows it.
    for d_id, numbers in [(log.target_id, {} if archived else shown),
                          *((s["id"], _shown(s)) for s in items if s["asset_status"] != ARCHIVED)]:
        for k, (kind, value) in numbers.items():
            if k not in now_on:
                now_on[k] = {"device_id": d_id}
                await db.execute(insert(NT).values(id=_uuid(), org_id=org_id, device_id=d_id, kind=kind, key=k,
                                                   value=value, current=True, generated=False, created_at=now_utc()))
    log.undone_at = now_utc()
    db.add(AssetMovement(org_id=org_id, asset_id=log.target_id, event_type="merge",
                         note=f"Merge undone: {len(items)} item{'s' if len(items) != 1 else ''} put back",
                         created_by_id=actor_id))
    await db.commit()
    db.expire_all()
    return len(items)


async def places(db, org_id: str, log_id: str) -> list:
    """Where the items of a merge are (the kept one and the ones to put back), for the location check."""
    log = (await db.execute(select(MergeLog).where(MergeLog.id == log_id, MergeLog.org_id == org_id,
                                                   MergeLog.entity_type == ENTITY))).scalar_one_or_none()
    if log is None:
        raise HTTPException(404, "Merge not found")
    kept = json.loads(crypto.decrypt(log.source_snapshots[0]["sealed"]))
    rows = (await db.execute(select(DT.c.client_id, DT.c.location_id).where(
        DT.c.id == log.target_id, DT.c.org_id == org_id))).mappings().all()
    return [*rows, *kept["items"]]


async def forget(db, org_id: str, client_id: str) -> None:
    """Erasure: no copy of this person's items or merged contacts is kept (those merges can't be undone),
    and a kept item that is someone else's now no longer answers to this person's numbers."""
    logs = (await db.execute(select(MergeLog).where(MergeLog.org_id == org_id))).scalars().all()
    contacts = [(g, {s.get("id") for s in g.source_snapshots or [] if isinstance(s, dict)})
                for g in logs if g.entity_type is None]
    person, grew = {client_id}, True
    while grew:         # contacts merged into this one, and into those
        more = {i for g, src in contacts if g.target_id in person and not g.undone_at for i in src if i} - person
        person |= more
        grew = bool(more)
    for g, src in contacts:
        if g.target_id in person or src & person:
            await db.delete(g)
    for g in logs:
        if g.entity_type != ENTITY or not person & set((g.target_before or {}).get("client_ids") or []):
            continue
        kept = json.loads(crypto.decrypt(g.source_snapshots[0]["sealed"]))
        items = {s["id"] for s in kept["items"] if s["client_id"] in person}
        if items and not g.undone_at:
            await db.execute(delete(NT).where(
                NT.c.id.in_([n["id"] for n in kept["numbers"] if n["device_id"] in items]),
                NT.c.device_id == g.target_id, NT.c.current.is_(False)))
            await db.execute(delete(AssetMovement).where(
                AssetMovement.org_id == org_id, AssetMovement.asset_id == g.target_id,
                AssetMovement.event_type == "merge").execution_options(synchronize_session=False))
        await db.delete(g)
    await db.flush()


async def duplicates(db, org_id: str, limit: int = 50) -> list:
    """Groups of items that show the same number (kept from before numbers were unique)."""
    rows = (await db.execute(select(
        Device.id, Device.vin, Device.hin, Device.imei, Device.serial, Device.brand, Device.model, Device.asset_type,
        Client.name.label("owner")).outerjoin(Client, Client.id == Device.client_id).where(
        Device.org_id == org_id, Device.converted_to_part_id.is_(None), in_use(Device.asset_status),
        or_(Device.vin.is_not(None), Device.hin.is_not(None), Device.imei.is_not(None), Device.serial.is_not(None)))
        .order_by(Device.created_at, Device.id))).mappings().all()
    groups: dict = {}
    for r in rows:
        for k in {ids.number_key(ids.normalize(f, r[f])) for f in ("vin", "hin", "imei", "serial")} - {""}:
            groups.setdefault(k, []).append(r)
    out, seen = [], set()
    for k, rs in groups.items():
        members = tuple(sorted(r["id"] for r in rs))
        if len(rs) < 2 or members in seen:
            continue
        seen.add(members)
        number = next(r[f] for r in rs for f in ("vin", "hin", "imei", "serial") if ids.number_key(r[f]) == k)
        out.append({"number": number, "items": [
            {"id": r["id"], "name": name_of(r), "owner_name": r["owner"]} for r in rs[:MAX_ITEMS]]})
    return out[:limit]
