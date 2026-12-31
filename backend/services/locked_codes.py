"""Unlock codes belong in the item's locked passcode field, not in a job's ordinary form fields.

A shop's own "Passcode", "Login password" or "Pattern lock" field on a job was readable by anyone
who could open the job. Codes typed there now go to the item (devices.passcode_enc: encrypted, shown
only to roles that may see it, every look logged), and the daily sweep moves the ones saved before.
A job with no item keeps its value where it is: there is nowhere locked to put it.

What counts is the field as the shop has it now: its type and its label. The key is only the label
it was first given, so a field renamed to "Case colour" is no code, and a "Screen lock" list is a
choice, not a code.

An item has one code. A different one found on an older job, or replaced from a job's old field, is
kept beside it in devices.passcode_earlier_enc: as locked as the code, shown with it."""
import json
import logging
import re
from typing import Optional

from sqlalchemy import or_, select

from backend.models import CustomField, Device, FormLayout, Order

_CODE = re.compile(
    r"(^|_)(passcode|pass_code|password|pattern_lock|lock_pattern|screen_lock|unlock_code|unlock_pattern)(_\d+)?$"
    r"|^((device|phone|tablet|screen|unlock|lock|login)_)?pin(_code|_number)?(_\d+)?$")
# A name that says the code opens something else: a place, a network, an account at the bank.
_ELSEWHERE = re.compile(r"(^|_)(doors?|gates?|alarms?|garage|building|house|entry|entrance|lockbox|key_?box|locker|safe"
                        r"|wi_?fi|network|router|bank|banking)(_|$)")
_TYPED = {"text", "textarea", "number"}
log = logging.getLogger("tekly.locked_codes")
MAX_BYTES = 127     # the most text whose encrypted form (255 characters) fits devices.passcode_enc
REFUSED = ("Passcodes have their own locked field on the item, so they can't be kept in an ordinary one. "
           "Staff see it when they create the job and on the open job.")
NO_ITEM = "Asset tracking is off now, so a job can't keep an unlock code. Reload the page and try again without it."


def _slug(text: str) -> str:
    return re.sub(r"_+", "_", "".join(c.lower() if c.isalnum() else "_" for c in text)).strip("_")


def is_code_key(key) -> bool:
    return isinstance(key, str) and bool(_CODE.search(_slug(key)))


def is_code_field(label: Optional[str], field_type: Optional[str]) -> bool:
    """A typed field that asks for an unlock code. A yes/no or a picked option isn't one."""
    return field_type in _TYPED and is_code_key(label or "")


def is_item_code_field(label: Optional[str], field_type: Optional[str]) -> bool:
    """One that unlocks the customer's item ("Device passcode", "PIN"), not something else a job may
    need ("Gate unlock code", "Wifi password"). It goes with the item when a shop keeps none."""
    return is_code_field(label, field_type) and not _ELSEWHERE.search(_slug(label or ""))


def fits(code: str) -> bool:
    """Whether the item's locked field can hold it. Its length once encrypted goes by bytes, and a
    Hindi letter or an arrow is three. A longer one is kept among the earlier codes (a Text column)."""
    return len(code.encode()) <= MAX_BYTES


class Codes(dict):
    """{field_key: label} of a shop's unlock-code fields. `known`: every key that has a field now."""
    known: frozenset = frozenset()


def _codes(found: dict, rows) -> Codes:
    out = Codes(found)
    out.known = frozenset(r.field_key for r in rows)
    return out


def _codes_among(rows, type_id: Optional[str]) -> Codes:
    """{field_key: label} of the unlock-code fields a job of this type can hold: the type's own
    fields, and for a value left from another type, what that key is everywhere else in the shop."""
    own, other = {}, {}
    for r in rows:
        (own if r.type_id == type_id else other).setdefault(r.field_key, []).append(r)
    return _codes({k: rs[0].field_label for k, rs in {**other, **own}.items()
                   if all(is_code_field(r.field_label, r.field_type) for r in rs)}, rows)


def _fields_q(org_id: str):
    return select(CustomField.type_id, CustomField.field_key, CustomField.field_label, CustomField.field_type).where(
        CustomField.org_id == org_id, CustomField.entity_type == "order")


async def code_fields(db, org_id: str, type_id: Optional[str]) -> Codes:
    return _codes_among((await db.execute(_fields_q(org_id))).all(), type_id)


async def item_codes_typed(db, org_id: str, type_id: Optional[str], custom: Optional[dict]) -> dict:
    """What `custom` holds in fields for the item's own unlock code."""
    fields = await code_fields(db, org_id, type_id)
    return {k: v for k, v in (custom or {}).items()
            if k in fields and is_item_code_field(fields[k], "text") and str(v if v is not None else "").strip()}


def without_codes(custom: Optional[dict], fields: Codes) -> dict:
    """A record's fields for somewhere a code must never go (a copy, a print, an export, the API):
    also without what a deleted code field left behind."""
    return {k: v for k, v in (custom or {}).items()
            if k not in fields and (k in fields.known or not is_code_key(k))}


async def code_keys(db, org_id: str, entity: str) -> Codes:
    """{field_key: label} of the unlock-code fields on contacts, items or inquiries."""
    rows = (await db.execute(select(CustomField.field_key, CustomField.field_label, CustomField.field_type).where(
        CustomField.org_id == org_id, CustomField.entity_type == entity))).all()
    return _codes({r.field_key: r.field_label for r in rows if is_code_field(r.field_label, r.field_type)}, rows)


def _held(text: str) -> set:
    """Every code in a locked field's text: "4821, Pattern lock: L" holds two."""
    return {text} | {p.split(": ", 1)[-1] for p in text.split(", ")} if text else set()


def take(custom: Optional[dict], fields: dict) -> tuple[dict, list[tuple[str, str]]]:
    """`custom` without its unlock codes, and the codes, the plain passcode first."""
    from backend.services import crypto
    rest, codes = {}, []
    for k, v in (custom or {}).items():
        typed = isinstance(v, (str, int, float)) and not isinstance(v, bool)
        # one that can't be decrypted (its key is gone) stays where it is
        if k in fields and typed and str(v).strip() and not crypto.is_encrypted(v):
            codes.append((fields[k], str(v).strip()))
        else:
            rest[k] = v
    codes.sort(key=lambda c: "passcode" not in c[0].lower())
    return rest, codes


def _open(raw: Optional[str]) -> Optional[str]:
    """What a locked value says; None when it can't be read (the key it was locked with is gone)."""
    from backend.services import crypto
    text = crypto.decrypt(raw)
    return None if crypto.is_encrypted(text) else text


def unreadable(device: Optional[Device]) -> bool:
    """The item has a code, but its key is gone. It stays stored, for when the key is back."""
    return bool(device is not None and device.passcode_enc and _open(device.passcode_enc) is None)


def code_of(device: Optional[Device]) -> str:
    """The item's code, "" when there is none to read; one too long for the locked field is only
    among the earlier ones."""
    if device is None or unreadable(device):
        return ""
    if device.passcode_enc:
        return _open(device.passcode_enc).strip()
    old = (device.custom_data or {}).get("passcode")        # saved before the locked field existed
    return str(old or "").strip() or next((e["code"] for e in earlier(device)), "")


def has_code(device: Optional[Device]) -> bool:
    return unreadable(device) or bool(code_of(device) or (device is not None and device.passcode_earlier_enc))


# passcode_earlier_enc is one locked value per line: a list of earlier codes, or a code that couldn't
# be read when another took its place. A line nobody can read now stays as it is.
def _parts(raw: Optional[str]) -> tuple[list[dict], list[str]]:
    """(the earlier codes that can be read, the lines that can't)."""
    codes, shut = [], []
    for line in (raw or "").split("\n"):
        text = _open(line) if line else None
        if text is None:
            shut += [line] if line else []
            continue
        try:
            got = json.loads(text)
        except ValueError:
            got = None
        codes += got if isinstance(got, list) and all(isinstance(g, dict) for g in got) else [{"code": text.strip(), "label": "Passcode", "job": None}]
    return codes, shut


def _joined(codes: list[dict], shut: list[str]) -> Optional[str]:
    from backend.services import crypto
    once = {c.get("code"): c for c in reversed(codes)}       # the first mention of a code is the one kept
    kept = [c for c in codes if once.get(c.get("code")) is c]
    return "\n".join([*([crypto.encrypt(json.dumps(kept))] if kept else []), *dict.fromkeys(shut)]) or None


def earlier(device: Device) -> list[dict]:
    """Other codes known for this item: [{"code", "label", "job"}], in the order they were found."""
    return _parts(device.passcode_earlier_enc)[0]


def _keep(device: Device, label: str, code: str, job: Optional[str]) -> None:
    kept, shut = _parts(device.passcode_earlier_enc)
    if code and code not in {e.get("code") for e in kept}:
        device.passcode_earlier_enc = _joined([*kept, {"code": code, "label": label, "job": job}], shut)


def keep_earlier(device: Device, code: str) -> None:
    _keep(device, "Passcode", code, None)


def set_aside(device: Device) -> None:
    """Before a new code is written: one that can't be read is never written over, only moved."""
    if unreadable(device):
        kept, shut = _parts(device.passcode_earlier_enc)
        device.passcode_earlier_enc = _joined(kept, [*shut, device.passcode_enc])
        device.passcode_enc = None


def merged(target: dict, sources: list[dict]) -> dict:
    """The locked columns of an item that takes in others (rows as stored): its own code stays, and
    every other code, theirs and their earlier ones, is kept as an earlier one."""
    from backend.services import crypto

    def own(r) -> str:          # as stored, or from before the locked field existed
        return r["passcode_enc"] or str((r["custom_data"] or {}).get("passcode") or "").strip()
    theirs = [own(r) for r in sources if own(r)]
    now = own(target) or next((c for c in theirs if _open(c) is not None and fits(_open(c))), "")
    known, shut = _parts(target["passcode_earlier_enc"])
    has, codes = {c.get("code") for c in known} | {(_open(now) or "").strip()}, []
    for r in sources:
        more, closed = _parts(r["passcode_earlier_enc"])
        text = _open(own(r))
        if text is None:
            closed.append(own(r))
        codes += [{"code": (text or "").strip(), "label": "Passcode", "job": None}, *more]
        shut = shut + closed
    codes = [c for c in codes if c.get("code") and c["code"] not in has]
    out = {}
    if now and not own(target):
        out["passcode_enc"] = now if crypto.is_encrypted(now) else crypto.encrypt(now)
    if codes or len(shut) > len(_parts(target["passcode_earlier_enc"])[1]):
        out["passcode_earlier_enc"] = _joined([*known, *codes], shut)
    return out


def _lock(device: Device, codes: list[tuple[str, str]], *, replace: bool, job: Optional[str],
          keep_old: bool = True) -> None:
    """Put `codes` on the item. Its own code changes only when it has none, or with `replace` (the
    code was typed just now); whatever isn't its code after that is kept as an earlier one."""
    from backend.services import crypto
    now = code_of(device)
    codes = [c for i, c in enumerate(codes) if c[1] not in {x[1] for x in codes[:i]}]
    new = [c for c in codes if c[1] not in _held(now)]
    if not new:
        return
    if (now or unreadable(device)) and not replace:
        for label, code in new:
            _keep(device, label, code, job)
        return
    text, over = "", []
    for label, code in codes:
        longer = f"{text}, {label}: {code}" if text else code     # one code alone is kept bare
        if fits(longer):
            text = longer
        else:
            over.append((label, code))
    if text:
        if now and keep_old and now not in _held(text):
            _keep(device, "Passcode", now, None)
        set_aside(device)
        device.passcode_enc = crypto.encrypt(text)
        if "passcode" in (device.custom_data or {}):
            device.custom_data = {k: v for k, v in device.custom_data.items() if k != "passcode"}
    for label, code in over:
        _keep(device, label, code, job)


def lock_new(device: Optional[Device], custom: Optional[dict], fields: dict, given: Optional[str] = None,
             job: Optional[str] = None) -> dict:
    """For a job being saved: put its codes (and `given`, typed in the locked field) on the item and
    return the fields without them. What is typed now is the item's code. One typed in the locked
    field replaces the old code, as it does on the item; through a job's own field the old is kept."""
    rest, codes = take(custom, fields)
    given = (given or "").strip()
    if given:
        codes.insert(0, ("Passcode", given))
    if device is None or not codes:
        return dict(custom or {})
    _lock(device, codes, replace=True, job=job, keep_old=not given)
    return rest


async def item_is_shown(db, org_id: str, type_id: Optional[str]) -> bool:
    """Whether this job type's form has the item on it, and so the locked field."""
    from backend.services.asset_tracking import tracks_items
    if not await tracks_items(db, org_id):
        return False
    rows = {r.type_id: r for r in (await db.execute(select(FormLayout).where(
        FormLayout.org_id == org_id, FormLayout.entity == "order",
        or_(FormLayout.type_id.is_(None), FormLayout.type_id == type_id)))).scalars()}
    row = rows.get(type_id) or rows.get(None)
    return not any(isinstance(i, dict) and (i.get("ref") == "sys:asset" or i.get("key") in ("asset", "vehicle"))
                   and i.get("visible") is False for i in ((row.data or []) if row else []))


async def sweep(db, batch: int = 500) -> int:
    """Move codes still sitting in jobs' own fields to the item. Newest job first, so its code is the
    item's; an older, different one is kept beside it with its job number. Each job is its own
    transaction, read again under its lock: one that fails is logged (never its values, which an
    error's text can carry) and tried again tomorrow. Returns jobs changed."""
    orgs = (await db.execute(select(CustomField.org_id).where(CustomField.entity_type == "order").distinct()
                             .execution_options(skip_tenant_filter=True))).scalars().all()
    await db.commit()
    done = 0
    for org_id in sorted(orgs):
        try:
            done += await _sweep_shop(db, org_id, batch)
        except Exception as e:  # noqa: BLE001
            await db.rollback()
            log.warning("passcode sweep: shop %s stopped (%s)", org_id, type(e).__name__)
    return done


async def _sweep_shop(db, org_id: str, batch: int) -> int:
    rows = (await db.execute(_fields_q(org_id).execution_options(skip_tenant_filter=True))).all()
    if not any(is_code_field(r.field_label, r.field_type) for r in rows):
        return 0
    by_type: dict = {}
    after, done = None, 0
    while True:
        q = select(Order.id, Order.created_at, Order.type_id, Order.custom_data).where(
            Order.org_id == org_id, Order.device_id.is_not(None), Order.custom_data.is_not(None))
        if after:
            q = q.where(or_(Order.created_at < after[0], (Order.created_at == after[0]) & (Order.id < after[1])))
        page = (await db.execute(q.order_by(Order.created_at.desc(), Order.id.desc()).limit(batch)
                                 .execution_options(skip_tenant_filter=True))).all()
        await db.commit()       # nothing is held while the page is worked through
        if not page:
            return done
        after = (page[-1].created_at, page[-1].id)
        for o in page:
            if o.type_id not in by_type:
                by_type[o.type_id] = _codes_among(rows, o.type_id)
            if not take(o.custom_data, by_type[o.type_id])[1]:
                continue
            try:
                done += await _sweep_job(db, org_id, o.id, rows)
                await db.commit()
            except Exception as e:  # noqa: BLE001
                await db.rollback()
                log.warning("passcode sweep: job %s left as it is (%s)", o.id, type(e).__name__)


async def _sweep_job(db, org_id: str, order_id: str, rows) -> int:
    from backend.routers.feed import log_system_event
    from backend.services.invoice_money import lock_order
    fresh = {"skip_tenant_filter": True, "populate_existing": True}
    await lock_order(db, order_id)
    o = (await db.execute(select(Order).where(Order.id == order_id, Order.org_id == org_id)
                          .execution_options(**fresh))).scalar_one_or_none()
    if o is None or not o.device_id:
        return 0
    rest, codes = take(o.custom_data, _codes_among(rows, o.type_id))
    dev = (await db.execute(select(Device).where(Device.id == o.device_id, Device.org_id == org_id)
                            .with_for_update(key_share=True).execution_options(**fresh))).scalar_one_or_none()
    if dev is None or not codes:
        return 0
    _lock(dev, codes, replace=False, job=o.order_number)
    o.custom_data = rest
    await log_system_event(db, org_id, "order", o.id, "Passcode moved to the item's locked field")
    return 1
