"""One number, one item. Runs before every flush, so every way of adding or editing an item
(work order, asset form, import, self check-in, inquiry, conversion) follows the same rules:

- identifiers are tidied, and words like "N/A" are not kept as numbers;
- an item with no number of its own gets one from the shop's pattern (Settings › Inventory).
  It is never given to another item, even after the real number is entered. Staff can take one
  before they save (Generate): each click uses one up, so nobody else is shown the same number;
- a number is either in the register, on one item, or free. Taking one is always a new row, so
  the unique index settles two saves at the same moment, and a taken one is refused with a 409
  that names the item, so staff open that one instead of adding it twice;
- an archived item gives its numbers up, so the next item can have them;
- a corrected typing mistake is free again. A number Teckli gave, and the numbers of items merged
  into this one, stay with the item, so an old sticker still finds it;
- a corrected number is written to the item's history.
"""
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import event, func, inspect, or_, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.services import identifiers as ids

LABELS = {"vin": "VIN", "hin": "HIN", "imei": "IMEI", "serial": "Serial"}
KINDS = tuple(LABELS)
MAX_LEN = {"vin": 20, "hin": 20, "imei": 40, "serial": 100}      # what the columns hold


ARCHIVED = "written_off"


def in_use(col):
    """A condition on Device.asset_status: not archived."""
    return or_(col.is_(None), col != ARCHIVED)


def _numbers(d) -> dict:
    """{key: (kind, value)} the item shows now."""
    out = {}
    for kind in KINDS:
        value = getattr(d, kind, None)
        key = ids.number_key(value)
        if key and key not in out:
            out[key] = (kind, value)
    return out


def _changes(d) -> list:
    """[(kind, old, new)] for the identifiers this flush changes."""
    out = []
    for kind in KINDS:
        h = inspect(d).attrs[kind].history
        if h.has_changes():
            old = h.deleted[0] if h.deleted else None
            new = getattr(d, kind)
            if ids.number_key(old) != ids.number_key(new):      # only tidied is no change
                out.append((kind, old, new))
    return out


def _generate(session, org_id: str, asset_type: str | None, pending: dict) -> str:
    from backend.models import AssetNumber, Device, NumberSequence, Organisation
    from backend.services import numbering
    if session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    tpl = session.execute(select(Organisation.inv_asset_serial_template).where(
        Organisation.id == org_id)).scalar_one_or_none()
    tpl = (tpl or "").strip() or numbering.CODE_DEFAULTS["asset_serial"]
    tokens = {"T": numbering.code_word(asset_type, "AST")}
    mine = (NumberSequence.org_id == org_id, NumberSequence.doc_type == "asset_serial",
            NumberSequence.scope_key == "org")
    session.execute(insert(NumberSequence).values(
        org_id=org_id, doc_type="asset_serial", scope_key="org",
        template=numbering.CODE_DEFAULTS["asset_serial"], next_value=1).on_conflict_do_nothing())
    for _ in range(500):
        session.execute(update(NumberSequence).where(*mine).values(next_value=NumberSequence.next_value + 1)
                        .execution_options(synchronize_session=False))
        n = session.execute(select(NumberSequence.next_value).where(*mine)).scalar_one() - 1
        value = ids.normalize("serial", numbering.render(tpl, n, tokens=tokens))
        key = ids.number_key(value)
        if key and key not in pending and not session.execute(select(AssetNumber.id).where(
                AssetNumber.org_id == org_id, AssetNumber.key == key)).first() and not session.execute(
                select(Device.id).where(Device.org_id == org_id, Device.serial == value).limit(1)).first():
            return value            # an archived item's sticker is never printed for another item
    raise HTTPException(409, "Couldn't find a free number. Check the pattern in Settings › Inventory.")


def taken_error(kind: str, value: str, holder) -> HTTPException:
    name = " ".join(x for x in (holder.brand, holder.model) if x) if holder is not None else ""
    return HTTPException(409, {
        "code": "number_taken",
        "message": f"{LABELS[kind]} {value} is already on file{f' ({name})' if name else ''}. "
                   "Use that item instead of adding it again.",
        "asset_id": holder.id if holder is not None else None, "number": value})


def given_taken_error(value: str) -> HTTPException:
    return HTTPException(409, {"code": "given_number_taken", "number": value,
                               "message": f"{value} is on another item now. Tap Generate for a new number."})


def _shows(key: str):
    """A condition on Device: it shows this number now, however it was typed."""
    from backend.models import Device
    out = []
    for kind in KINDS:
        c = func.upper(getattr(Device, kind))
        for ch in "- ./_":
            c = func.replace(c, ch, "")
        out.append(c.in_((key, f"US{key}")) if kind == "hin" else c == key)
    return or_(*out)


def _release(session, d, row) -> None:
    """This item no longer has the number. An older duplicate that still shows it holds it from now
    on; otherwise it is free."""
    from backend.models import Device
    other = session.execute(select(Device).where(
        Device.org_id == d.org_id, Device.id != d.id, Device.converted_to_part_id.is_(None),
        in_use(Device.asset_status), _shows(row.key)).order_by(Device.created_at, Device.id).limit(1)).scalars().first()
    if other is None or other in session.deleted or row.key not in _numbers(other):
        session.delete(row)
        return
    row.device, row.device_id = other, other.id
    row.kind, row.value = _numbers(other)[row.key]
    row.current = True


def _rows(session, d) -> dict:
    from backend.models import AssetNumber
    return {r.key: r for r in session.execute(select(AssetNumber).where(
        AssetNumber.org_id == d.org_id, AssetNumber.device_id == d.id)).scalars() if r not in session.deleted}


def _settle(session, d, pending: dict) -> None:
    from backend.models import AssetNumber, Device, _uuid
    if not d.id:
        d.id = _uuid()
    is_new = inspect(d).pending
    known = {} if is_new else _rows(session, d)
    if d.converted_to_part_id:      # it's a product now: its own number may come back in on an item
        for row in known.values():
            row.current = False
            if not row.generated:
                _release(session, d, row)
        return
    if d.asset_status == ARCHIVED:
        for row in known.values():
            _release(session, d, row)
        return
    touched = None if is_new else {ids.number_key(now) for _, _, now in _changes(d)}
    wanted = _numbers(d)
    given = ids.number_key(getattr(d, "given_number", None))
    if not wanted:
        # No number of its own: its earlier shop number if it had one, else a new one.
        row = next((r for r in known.values() if r.generated), None)
        d.serial = row.value if row else _generate(session, d.org_id, d.asset_type, pending)
        wanted = _numbers(d)
        if row is None:
            key = ids.number_key(d.serial)
            known[key] = pending[key] = AssetNumber(org_id=d.org_id, device=d, kind="serial", key=key,
                                                    value=d.serial, current=True, generated=True)
            session.add(known[key])
    for key, row in known.items():
        if key in wanted:
            row.current, (row.kind, row.value) = True, wanted[key]
        elif row.generated or not row.current:
            row.current = False
        else:
            _release(session, d, row)
    for key, (kind, value) in wanted.items():
        if key in known:
            continue
        if len(value) > MAX_LEN[kind]:
            raise HTTPException(422, f"That {LABELS[kind]} is too long: up to {MAX_LEN[kind]} characters.")
        row = pending.get(key) or session.execute(select(AssetNumber).where(
            AssetNumber.org_id == d.org_id, AssetNumber.key == key)).scalar_one_or_none()
        if row is not None:
            if touched is not None and key not in touched:
                continue        # a duplicate from before this rule: other edits to it still save
            if key == given:
                raise given_taken_error(value)
            raise taken_error(kind, value, row.device or session.get(Device, row.device_id))
        known[key] = pending[key] = AssetNumber(org_id=d.org_id, device=d, kind=kind, key=key, value=value,
                                   current=True,
                                   generated=kind == "serial" and key == given)
        session.add(pending[key])
    row = known.get(ids.number_key(d.serial))
    d.is_generated_serial = bool(row is not None and row.generated)


@event.listens_for(Session, "before_flush")
def _one_number_one_item(session, flush_context, instances) -> None:
    from backend.models import AssetMovement, Device
    new = [o for o in session.new if isinstance(o, Device)]
    changed = [o for o in session.dirty if isinstance(o, Device) and o.org_id and (
        _changes(o) or inspect(o).attrs.converted_to_part_id.history.has_changes()
        or inspect(o).attrs.asset_status.history.has_changes()
        or not (_numbers(o) or o.converted_to_part_id or o.asset_status == ARCHIVED))]
    pending: dict = {}
    for d in [o for o in session.deleted if isinstance(o, Device) and o.org_id]:
        for row in _rows(session, d).values():
            _release(session, d, row)
    for d in new:
        ids.tidy_device(d)
        if d.org_id:
            _settle(session, d, pending)
    for d in changed:
        ids.tidy_device(d)
        _settle(session, d, pending)
        for kind, old, now in _changes(d):
            session.add(AssetMovement(
                org_id=d.org_id, asset_id=d.id, event_type="number",
                from_zone=(old or "")[:60] or None, to_zone=(now or "")[:60] or None,
                note=f"{LABELS[kind]} {'changed' if old and now else 'added' if now else 'removed'}",
                created_by_id=session.info.get("actor_id")))


async def give_number(db, org_id: str, asset_type: str | None) -> str:
    """Take the shop's next number before the item is saved. It is used up: no one else gets it.
    Put it on the item as ``serial`` and ``given_number`` so the register knows the shop gave it."""
    return await db.run_sync(lambda session: _generate(session, org_id, asset_type, {}))


async def take_turns(db, org_id: str, items: list) -> None:
    """Two saves that bring the same numbers or items go one after the other, whichever order they list
    them in, and whether the item was picked or one of its numbers typed. Held until the save ends. ``items``: anything with asset_serial, asset_imei… and device_id."""
    if db.get_bind().dialect.name != "postgresql":
        return
    from backend.models import AssetNumber
    picked = {x.device_id for x in items if x.device_id}
    typed = {k for x in items for kind in KINDS if (k := ids.number_key(ids.normalize(kind, getattr(x, f"asset_{kind}"))))}
    if not picked | typed:
        return
    # An item answers to every number it has: each of them, and the item itself, is taken.
    mine = AssetNumber.org_id == org_id
    held = (await db.execute(select(AssetNumber.key, AssetNumber.device_id).where(mine, AssetNumber.device_id.in_(
        select(AssetNumber.device_id).where(mine, or_(AssetNumber.key.in_(typed), AssetNumber.device_id.in_(picked))))))).all()
    said = typed | {k for k, _ in held} | {f"item:{i}" for i in picked | {d for _, d in held}}
    turns = {int.from_bytes(sha256(f"{org_id}:{k}".encode()).digest()[:8], "big", signed=True) for k in said}
    for turn in sorted(turns):
        await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": turn})


async def ensure_number(db, d) -> None:
    """Give an item saved before this rule its shop number when it has none."""
    if not _numbers(d) and not d.converted_to_part_id and d.asset_status != ARCHIVED:
        if d not in db.new:
            flag_modified(d, "serial")      # so the save below settles it
        await db.flush()


async def forget(db, items: list) -> None:
    """Erasure: none of these items' numbers are kept."""
    def run(session):
        for d in items:
            for row in _rows(session, d).values():
                _release(session, d, row)
    with db.no_autoflush:
        await db.run_sync(run)
    await db.flush()


async def find(db, org_id: str, *values) -> list:
    """Items any of these numbers belong to, old numbers included."""
    from backend.models import AssetNumber, Device
    keys = {k for k in (ids.number_key(v) for v in values) if k}
    if not keys:
        return []
    return list((await db.execute(select(Device).where(Device.org_id == org_id, Device.id.in_(
        select(AssetNumber.device_id).where(AssetNumber.org_id == org_id, AssetNumber.key.in_(keys))))
        .order_by(Device.created_at, Device.id))).scalars().all())


async def holder(db, org_id: str, *values):
    """The item that has one of these numbers, or None when they are free to use."""
    from backend.models import AssetNumber, Device
    keys = {k for k in (ids.number_key(v) for v in values) if k}
    if not keys:
        return None
    return (await db.execute(select(Device).join(AssetNumber, AssetNumber.device_id == Device.id).where(
        Device.org_id == org_id, AssetNumber.org_id == org_id, AssetNumber.key.in_(keys),
        Device.converted_to_part_id.is_(None)).order_by(Device.created_at, Device.id).limit(1))).scalars().first()


async def set_aside_taken(db, d) -> None:
    """For items made from what a customer typed (self check-in, inquiries): a number that is
    already on another item, or too long to be one, is never attached to this one and never refused
    to the customer. Staff get a note on the item so they can check it and merge the two."""
    ids.tidy_device(d)
    for kind in KINDS:
        value = getattr(d, kind)
        if value and len(value) > MAX_LEN[kind]:        # a sentence, not a number: staff read it in the note
            setattr(d, kind, None)
            note = f"The customer wrote this as the {LABELS[kind]}: {value}"
            d.watch_out = f"{d.watch_out}\n{note}" if d.watch_out else note
            continue
        other = await holder(db, d.org_id, value)
        if other is not None and other.id != d.id:
            setattr(d, kind, None)
            note = f"The customer gave {LABELS[kind]} {value}, which is already on another item. Check if it's the same one."
            d.watch_out = f"{d.watch_out}\n{note}" if d.watch_out else note


def matches(org_id: str, text: str, *, old_only: bool = False):
    """A condition on Device: any number it has or had contains `text`, however it's typed.
    ``old_only``: just the ones it no longer shows (the caller searches the others itself)."""
    from backend.models import AssetNumber, Device
    key = ids.number_key(text)
    if not key or not all(ch.isalnum() or ch in " -./_" for ch in text):       # "50%" is no number
        return None
    return Device.id.in_(select(AssetNumber.device_id).where(
        AssetNumber.org_id == org_id, AssetNumber.key.contains(key, autoescape=True),
        *([AssetNumber.current.is_(False)] if old_only else [])))
