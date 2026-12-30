"""Unlock codes belong in the item's locked passcode field, not in a job's ordinary form fields.

A shop's own "Passcode", "Login password" or "Pattern lock" field on a job was readable by anyone
who could open the job. Codes typed there now go to the item (devices.passcode_enc: encrypted, shown
only to roles that may see it, every look logged), and the daily sweep moves the ones saved before.
A job with no item keeps its value where it is: there is nowhere locked to put it."""
import re
from typing import Optional

from sqlalchemy import or_, select

from backend.models import CustomField, Device, FormLayout, Order

_CODE = re.compile(
    r"(^|_)(passcode|pass_code|password|pattern_lock|lock_pattern|screen_lock|unlock_code|unlock_pattern)(_\d+)?$"
    r"|^((device|phone|tablet|screen|unlock|lock|login)_)?pin(_code|_number)?(_\d+)?$")
_TYPED = {"text", "textarea", "number"}
MAX = 100      # what fits devices.passcode_enc once encrypted
REFUSED = ("Passcodes have their own locked field on the item, so they can't be kept in an ordinary one. "
           "Staff see it when they create the job and on the open job.")


def _slug(text: str) -> str:
    return re.sub(r"_+", "_", "".join(c.lower() if c.isalnum() else "_" for c in text)).strip("_")


def is_code_key(key) -> bool:
    return isinstance(key, str) and bool(_CODE.search(_slug(key)))


def is_code_field(label: Optional[str], field_type: Optional[str], key: Optional[str] = None) -> bool:
    """A typed field that asks for an unlock code. A yes/no or a picked option isn't one."""
    return field_type in _TYPED and (is_code_key(label or "") or is_code_key(key or ""))


def _label(key: str) -> str:
    return re.sub(r"_\d+$", "", _slug(key)).replace("_", " ").capitalize()


def merged(current: str, codes: list[tuple[str, str]], *, note: str = "") -> Optional[str]:
    """The locked field's text with `codes` added, or None when they don't fit. One code alone is
    kept bare, so it can be typed straight in; any further one says what it is."""
    out = (current or "").strip()
    for label, value in codes:
        value = value.strip()
        if not value or value == out or value in [p.split(": ", 1)[-1] for p in out.split(", ")]:
            continue
        out = value if not out else f"{out}, {label}{note}: {value}"
    return out if len(out) <= MAX else None


def take(custom: Optional[dict]) -> tuple[dict, list[tuple[str, str]]]:
    """`custom` without its unlock codes, and the codes, the plain passcode first."""
    rest, codes = {}, []
    for k, v in (custom or {}).items():
        typed = isinstance(v, (str, int, float)) and not isinstance(v, bool)
        if typed and str(v).strip() and is_code_key(k):
            codes.append((_label(k), str(v)))
        else:
            rest[k] = v
    codes.sort(key=lambda c: "passcode" not in c[0].lower())
    return rest, codes


def lock_new(device: Optional[Device], custom: Optional[dict], given: Optional[str] = None) -> dict:
    """For a job being saved: put its codes (and `given`, typed in the locked field) on the item and
    return the fields without them. What is typed now replaces the item's older code."""
    from backend.services import crypto
    rest, codes = take(custom)
    given = (given or "").strip()
    if device is None or not (codes or given):
        return dict(custom or {})
    text = merged(given, codes)
    if text is None:
        return dict(custom or {})
    device.passcode_enc = crypto.encrypt(text)
    return rest


async def item_is_shown(db, org_id: str, type_id: Optional[str]) -> bool:
    """Whether this job type's form has the item on it, and so the locked field."""
    rows = {r.type_id: r for r in (await db.execute(select(FormLayout).where(
        FormLayout.org_id == org_id, FormLayout.entity == "order",
        or_(FormLayout.type_id.is_(None), FormLayout.type_id == type_id)))).scalars()}
    row = rows.get(type_id) or rows.get(None)
    return not any(isinstance(i, dict) and (i.get("ref") == "sys:asset" or i.get("key") in ("asset", "vehicle"))
                   and i.get("visible") is False for i in ((row.data or []) if row else []))


async def sweep(db, batch: int = 500) -> int:
    """Move codes still sitting in jobs' own fields to the item. Newest job first, so its code is the
    item's; an older, different one is kept beside it with its job number. Returns jobs changed."""
    from backend.routers.feed import log_system_event
    from backend.services import crypto
    fields = (await db.execute(select(CustomField.org_id, CustomField.field_key, CustomField.field_label,
                                      CustomField.field_type).where(CustomField.entity_type == "order")
                               .execution_options(skip_tenant_filter=True))).all()
    orgs = {f.org_id for f in fields if is_code_field(f.field_label, f.field_type, f.field_key)}
    done = 0
    for org_id in sorted(orgs):
        after = None
        while True:
            q = select(Order).where(Order.org_id == org_id, Order.device_id.is_not(None),
                                    Order.custom_data.is_not(None))
            if after:
                q = q.where(or_(Order.created_at < after[0], (Order.created_at == after[0]) & (Order.id < after[1])))
            rows = (await db.execute(q.order_by(Order.created_at.desc(), Order.id.desc()).limit(batch)
                                     .execution_options(skip_tenant_filter=True))).scalars().all()
            if not rows:
                break
            after = (rows[-1].created_at, rows[-1].id)
            for o in rows:
                rest, codes = take(o.custom_data)
                if not codes:
                    continue
                dev = (await db.execute(select(Device).where(Device.id == o.device_id, Device.org_id == org_id)
                                        .execution_options(skip_tenant_filter=True))).scalar_one_or_none()
                if dev is None:
                    continue
                now = crypto.decrypt(dev.passcode_enc) if dev.passcode_enc else ""
                text = merged(now, codes, note=f" ({o.order_number})" if now else "")
                if text is None:
                    continue
                dev.passcode_enc = crypto.encrypt(text)
                o.custom_data = rest
                await log_system_event(db, org_id, "order", o.id, "Passcode moved to the item's locked field")
                done += 1
            await db.commit()
    return done
