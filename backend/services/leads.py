"""WS-C — inquiries (leads): one place to create, update and convert them, and to turn a
missed call into one. The staff web router, the public API v2 and Teckli Go all go through here,
so the rules (tenant checks, respond-by times, custom fields, the timeline) are the same
everywhere.

Missed calls (automation key ``lead_on_missed_call``, on unless a shop turns it off):
  * the caller is matched to a contact by phone (same rule as the call log);
  * a repeat call from the same number while an inquiry is still open, within
    ``merge_hours`` (24 by default), is added to that inquiry instead of opening a new one;
  * one "Call back" task per inquiry, assigned to someone on duty;
  * everyone clocked in right now is alerted; with nobody on duty, the contact's manager,
    else the shop's admins.
Push/log titles stay generic: names and numbers only go in the stored notification body.
"""
import logging
from datetime import timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    TASK_CLOSED,
    AutomationSetting,
    Client,
    Device,
    Employee,
    Lead,
    LeadType,
    Location,
    Order,
    OrderStatusLog,
    Shift,
    Task,
    normalise_task_priority,
)
from backend.services import marketing_source as mk
from backend.services.dates import now_utc

log = logging.getLogger("tekly.leads")

STATUSES = ["new", "in_progress", "won", "lost"]
LABELS = {"new": "New", "in_progress": "In progress", "won": "Won", "lost": "Lost"}
OPEN = ("new", "in_progress")
SOURCES = ("phone", "walk_in", "whatsapp", "sms", "email", "instagram", "facebook", "web", "api", "other")

MISSED_KEY = "lead_on_missed_call"
ALERT_QUIET_MIN = 5   # repeat calls to one inquiry within this many minutes don't alert again
MISSED_DEFAULTS = {"merge_hours": 24, "sla_minutes": 30, "notify": True, "fallback_employee_id": None}
FIELDS = ("name", "phone", "email", "source", "inquiry", "manager_id", "lead_type_id",
          "device_brand", "device_model", "serial", "status")


async def own(db: AsyncSession, model, obj_id: Optional[str], org_id: str, what: str):
    """The row if it belongs to this shop, else 404 (never reveal another shop's ids)."""
    if not obj_id:
        return None
    row = (await db.execute(select(model).where(model.id == obj_id, model.org_id == org_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


def ser(l: Lead, *, order_number: Optional[str] = None, type_name: Optional[str] = None) -> dict:
    overdue = bool(l.sla_due_at and l.status in OPEN and l.sla_due_at < now_utc())
    return {
        "id": l.id, "name": l.name, "phone": l.phone, "email": l.email, "source": l.source,
        "marketing": mk.read(l),   # P3-06: where they heard of the shop (source is the channel)
        "inquiry": l.inquiry, "status": l.status, "client_id": l.client_id,
        "manager_id": l.manager_id, "location_id": l.location_id,
        "lead_type_id": l.lead_type_id, "lead_type": type_name,
        "device_brand": l.device_brand, "device_model": l.device_model, "serial": l.serial,
        "custom_data": l.custom_data or {},
        "call_count": l.call_count or 0,
        "last_call_at": l.last_call_at.isoformat() if l.last_call_at else None,
        "converted_order_id": l.converted_order_id, "converted_order_number": order_number,
        "sla_due_at": l.sla_due_at.isoformat() if l.sla_due_at else None,
        "sla_overdue": overdue,
        "created_at": l.created_at.isoformat() if l.created_at else None,
        "updated_at": l.updated_at.isoformat() if l.updated_at else None,
    }


async def ser_many(db: AsyncSession, rows: list[Lead]) -> list[dict]:
    """Serialize with converted job numbers and type names resolved in two queries."""
    oids = [l.converted_order_id for l in rows if l.converted_order_id]
    tids = [l.lead_type_id for l in rows if l.lead_type_id]
    nums = dict((await db.execute(select(Order.id, Order.order_number).where(Order.id.in_(oids)))).all()) if oids else {}
    names = dict((await db.execute(select(LeadType.id, LeadType.name).where(LeadType.id.in_(tids)))).all()) if tids else {}
    return [ser(l, order_number=nums.get(l.converted_order_id), type_name=names.get(l.lead_type_id)) for l in rows]


async def ser_one(db: AsyncSession, l: Lead) -> dict:
    return (await ser_many(db, [l]))[0]


async def _feed(db, org_id: str, lead_id: str, message: str) -> None:
    from backend.routers.feed import log_system_event
    await log_system_event(db, org_id, "lead", lead_id, message)


async def _emit(db, org_id: str, event: str, lead: Lead) -> None:
    """inquiry.updated / inquiry.converted. (inquiry.created comes from the ORM hook in
    services/webhooks.py, so every way an inquiry is made sends it exactly once.)"""
    from backend.services.webhooks import emit_event, lead_data
    await emit_event(db, org_id, event, lead_data(lead))


def _clean(v, n: int) -> Optional[str]:
    v = (v or "").strip() if isinstance(v, str) else v
    return (v[:n] if isinstance(v, str) else v) or None


async def _default_location(db, org_id: str) -> Optional[str]:
    return (await db.execute(select(Location.id).where(Location.org_id == org_id)
                             .order_by(Location.id).limit(1))).scalar_one_or_none()


async def _lock_lead(db: AsyncSession, org_id: str, lead: Lead) -> None:
    """Serialise converts of one inquiry across transactions, then refresh `lead` to what is
    committed now. Postgres: a FOR UPDATE row lock. SQLite ignores FOR UPDATE and only serialises
    writers, so a no-op UPDATE takes the write lock now; the second convert then waits and reads
    the converted_order_id the first one saved."""
    if db.get_bind().dialect.name == "sqlite":
        from sqlalchemy import update
        await db.execute(update(Lead).where(Lead.id == lead.id, Lead.org_id == org_id)
                         .values(updated_at=Lead.updated_at).execution_options(synchronize_session=False))
    await db.execute(select(Lead.id).where(Lead.id == lead.id, Lead.org_id == org_id).with_for_update())
    await db.refresh(lead, ["converted_order_id", "status", "client_id"])


async def create_lead(db: AsyncSession, org_id: str, data: dict, *, actor: Optional[Employee] = None,
                      idempotency_key: Optional[str] = None, via: str = "staff") -> tuple[Lead, bool]:
    """Create an inquiry. Returns (lead, created). With an idempotency key, a retry returns the
    inquiry the first attempt created (created=False) instead of a duplicate. Commits."""
    from backend.services.call_contacts import find_client
    key = _clean(idempotency_key, 64)
    if key:
        prior = (await db.execute(select(Lead).where(Lead.org_id == org_id, Lead.idempotency_key == key))).scalar_one_or_none()
        if prior:
            return prior, False
    name = _clean(data.get("name"), 200)
    if not name:
        raise HTTPException(422, "Enter the customer's name")
    source = data.get("source") or "phone"
    if source not in SOURCES:
        raise HTTPException(422, "Unknown channel")
    ltype = await own(db, LeadType, data.get("lead_type_id"), org_id, "Inquiry type")
    if ltype and not ltype.active:
        raise HTTPException(422, "That inquiry type is switched off")
    manager = await own(db, Employee, data.get("manager_id"), org_id, "Employee")
    client = await own(db, Client, data.get("client_id"), org_id, "Contact")
    phone = _clean(data.get("phone"), 40)
    if not client and phone:
        client = await find_client(db, org_id, phone)
    from backend.routers.forms import resolve_custom_data
    custom = await resolve_custom_data(db, org_id, "lead", data.get("custom_data"), creating=True)
    sla = ltype.sla_minutes if ltype else int(data.get("sla_minutes") or 60)
    # P3-06: where they heard of the shop. Given (a tracked link, the kiosk buttons) or, for the
    # channels that say it (walk-in, Instagram, Facebook, web), taken from the channel.
    marketing = mk.clean(data.get("marketing") or {})
    if not marketing["source"]:
        marketing = mk.clean({"source": mk.for_channel(source)})
    lead = Lead(org_id=org_id, marketing_source=marketing["source"], campaign=marketing["campaign"],
                medium=marketing["medium"],
                location_id=(actor.location_id if actor and actor.location_id else await _default_location(db, org_id)),
                name=name, phone=phone, email=_clean(data.get("email"), 200), source=source,
                inquiry=_clean(data.get("inquiry"), 4000), status="new",
                client_id=client.id if client else None,
                manager_id=(manager.id if manager else (actor.id if actor else None)),
                lead_type_id=ltype.id if ltype else None,
                device_brand=_clean(data.get("device_brand"), 100), device_model=_clean(data.get("device_model"), 100),
                serial=_clean(data.get("serial"), 100), custom_data=custom,
                idempotency_key=key, sla_due_at=now_utc() + timedelta(minutes=max(sla, 1)))
    db.add(lead)
    try:
        await db.flush()
    except IntegrityError:          # a concurrent retry with the same key won the insert
        await db.rollback()
        prior = (await db.execute(select(Lead).where(Lead.org_id == org_id, Lead.idempotency_key == key))).scalar_one_or_none() if key else None
        if prior is None:
            raise
        return prior, False
    who = actor.name if actor else ("the API" if via == "api" else "Teckli")
    await _feed(db, org_id, lead.id, f"Inquiry logged by {who}" + (f" ({ltype.name})" if ltype else ""))
    await db.commit()
    await db.refresh(lead)
    return lead, True


async def update_lead(db: AsyncSession, org_id: str, lead: Lead, payload: dict,
                      *, actor: Optional[Employee] = None) -> Lead:
    """Apply a partial update. Every referenced id must be this shop's. Commits."""
    payload = {k: v for k, v in payload.items() if k in FIELDS or k == "custom_data"}
    if "status" in payload and payload["status"] not in STATUSES:
        raise HTTPException(422, f"status must be one of {STATUSES}")
    if payload.get("status") == "won" and not lead.converted_order_id:
        raise HTTPException(422, "Convert the inquiry to a job to win it")
    if "status" in payload and payload["status"] != lead.status and lead.converted_order_id:
        raise HTTPException(409, "This inquiry is already a job")
    if "source" in payload and payload["source"] not in SOURCES:
        raise HTTPException(422, "Unknown channel")
    if "name" in payload and not _clean(payload["name"], 200):
        raise HTTPException(422, "Enter the customer's name")
    if payload.get("manager_id"):
        await own(db, Employee, payload["manager_id"], org_id, "Employee")
    if payload.get("lead_type_id") and payload["lead_type_id"] != lead.lead_type_id:
        t = await own(db, LeadType, payload["lead_type_id"], org_id, "Inquiry type")
        if not t.active:
            raise HTTPException(422, "That inquiry type is switched off")
        if lead.status in OPEN and lead.created_at:     # the respond-by time follows the new type
            lead.sla_due_at = lead.created_at + timedelta(minutes=max(t.sla_minutes, 1))
    if "custom_data" in payload:
        from backend.routers.forms import resolve_custom_data
        lead.custom_data = await resolve_custom_data(db, org_id, "lead", payload.pop("custom_data"),
                                                     existing=lead.custom_data or {})
    before = lead.status
    limits = {"name": 200, "phone": 40, "email": 200, "inquiry": 4000, "device_brand": 100,
              "device_model": 100, "serial": 100}
    for k, v in payload.items():
        setattr(lead, k, _clean(v, limits[k]) if k in limits else (v or None if k.endswith("_id") else v))
    if lead.status != before:
        who = actor.name if actor else "the API"
        await _feed(db, org_id, lead.id, f"Moved from {LABELS.get(before, before)} to {LABELS[lead.status]} by {who}")
    lead.updated_at = now_utc()
    await _emit(db, org_id, "inquiry.updated", lead)
    await db.commit()
    await db.refresh(lead)
    return lead


async def convert_lead(db: AsyncSession, org_id: str, lead: Lead, *, actor: Optional[Employee] = None,
                       is_estimate: bool = False, device_for=None, extra=None) -> dict:
    """Win the inquiry: link (or create) the contact, attach the device, open the job (or
    estimate) at its default status. Commits.

    Self check-in passes `device_for(client) -> device_id` to pick or create the device itself
    (VIN / HIN as well as IMEI / serial) and `extra(order, client)` to fill the job before the
    commit, so the whole conversion lands at once.

    WO-05: the job then goes through the same steps as one made at the counter: a valid starting
    status (WO-06), one open ticket per asset (Q27), the order.create audit row, and after the
    commit the creation notifications, commissions, automations, checklists and webhook."""
    from backend.routers.orders import (
        SystemActor, _new_job_steps, _queue_created_messages, active_employee_id, assert_asset_free, initial_job_status,
        record_job_created, stamp_new_job)
    from backend.services.call_contacts import find_or_create_person
    from backend.services.numbering import next_number
    # Lock the inquiry row first so two converts of the SAME inquiry can't both open a job: the
    # loser waits here, then re-reads the committed converted_order_id below and is refused.
    # (Postgres row lock; SQLite ignores FOR UPDATE but serialises writers, so a no-op UPDATE
    # takes the write lock there — front-desk duplicate-convert race.)
    await _lock_lead(db, org_id, lead)
    if lead.converted_order_id:
        raise HTTPException(409, "This inquiry is already a job")
    if lead.status == "lost":
        raise HTTPException(409, "Reopen the inquiry before converting it")
    client = await own(db, Client, lead.client_id, org_id, "Contact") if lead.client_id else None
    if not client:
        # Serialised find-or-create: two converts of different inquiries with the same phone
        # collapse to one contact instead of racing to insert two.
        client = await find_or_create_person(
            db, org_id, phone=lead.phone,
            build=lambda: Client(org_id=org_id, name=lead.name, phone=lead.phone, email=lead.email,
                                 client_type="person", manager_id=lead.manager_id, created_from=lead.source))
    lead.client_id = client.id
    # F23 / P3-06 (D21): where the customer heard of the shop goes with them; a source the contact
    # already has is never overwritten. (The channel - phone, text - is how they reached the shop,
    # not a marketing source, so it is not copied.)
    mk.carry(lead, client)

    device_id, item = None, ""
    from backend.services import asset_tracking
    if not await asset_tracking.tracks_items(db, org_id):
        # the shop keeps no items: what they said it is stays readable on the job
        item = asset_tracking.item_text(lead.device_brand, lead.device_model, lead.serial)
    elif device_for is not None:
        device_id = await device_for(client)
    elif lead.device_brand or lead.device_model or lead.serial:
        from backend.services import identifiers as ids
        kind = ids.guess_kind(lead.serial) if lead.serial else "serial"
        ident = {"imei": None, "serial": None}
        if lead.serial:
            ident["imei" if kind == "imei" else "serial"] = ids.normalize("imei" if kind == "imei" else "serial", lead.serial)
        dev = None
        val = ident["imei"] or ident["serial"]
        if val:
            # only this customer's own device: the same IMEI under another contact is not theirs
            dev = (await db.execute(select(Device).where(Device.org_id == org_id, Device.client_id == client.id,
                                                         (Device.imei == val) | (Device.serial == val))
                                    .order_by(Device.id).limit(1))).scalar_one_or_none()
        if dev is None:
            from backend.models import Organisation
            from backend.services import industry
            tk = industry.normalize_template_key((await db.execute(select(Organisation.industry_template).where(
                Organisation.id == org_id))).scalar_one_or_none())
            dev = Device(org_id=org_id, client_id=client.id, owner_type="client", asset_type=industry.item_type(tk, None),
                         brand=lead.device_brand, model=lead.device_model, serial=ident["serial"], imei=ident["imei"],
                         **({"template_key": tk} if industry.has_item_form(tk) else {}))
            from backend.db.asset_numbers import set_aside_taken
            await set_aside_taken(db, dev)
            db.add(dev)
            await db.flush()
        device_id = dev.id

    if not is_estimate:
        await assert_asset_free(db, org_id, device_id)
    location_id = lead.location_id or (actor.location_id if actor else None) or await _default_location(db, org_id)
    if not location_id:
        raise HTTPException(409, "Add a location before converting inquiries")
    # CLI-02: never onto someone who has left
    assignee = await active_employee_id(db, org_id, lead.manager_id) or (actor.id if actor else None)
    # An employee who sees only their own work orders stays on the one they convert (creator_rule).
    # A customer's own self check-in has no employee creator (SystemActor, id None): unchanged.
    from backend.services.creator_rule import creator_on_new_order
    assignee, manager = await creator_on_new_order(db, actor, assignee, None)
    order = Order(org_id=org_id, location_id=location_id, client_id=client.id, device_id=device_id,
                  order_number=await next_number(db, org_id, "order"),
                  status=await initial_job_status(db, org_id, is_estimate=is_estimate), is_estimate=is_estimate,
                  complaint="\n".join(x for x in (lead.inquiry or f"Inquiry from {lead.name}", item) if x),
                  assigned_to_id=assignee, manager_id=manager)
    # the job keeps the inquiry's own source; with none, it takes the client's (db/marketing_carry)
    mk.carry(lead, order)
    await stamp_new_job(db, order)
    db.add(order)
    await db.flush()
    if extra is not None:
        await extra(order, client)
        if order.type_id and not is_estimate:   # self check-in picked a job type: its own start
            order.status = await initial_job_status(db, org_id, type_id=order.type_id)
    await record_job_created(db, org_id, actor.id if actor else None, order, source=f"inquiry:{lead.source}")
    db.add(OrderStatusLog(order_id=order.id, from_status=None, to_status=order.status,
                          changed_by_id=actor.id if actor else None,
                          note=f"Created from inquiry ({lead.source})"))
    lead.status = "won"
    lead.converted_order_id = order.id
    lead.updated_at = now_utc()
    from backend.routers.feed import log_system_event
    await log_system_event(db, org_id, "order", order.id, f"Created from inquiry: {lead.name} ({lead.source})")
    await _feed(db, org_id, lead.id, f"Converted to {'estimate' if is_estimate else 'job'} {order.order_number}")
    # Any open call-back task for this inquiry is done: the customer is now a job.
    for t in (await db.execute(select(Task).where(Task.org_id == org_id, Task.lead_id == lead.id,
                                                  Task.archived_at.is_(None),
                                                  Task.status.notin_(TASK_CLOSED)))).scalars().all():
        t.order_id = t.order_id or order.id
        prev = t.status
        t.status, t.completed_at = "done", now_utc()
        from backend.services.tasks_core import emit_changes
        await emit_changes(db, t, prev_status=prev, completed=True)
    await _emit(db, org_id, "inquiry.converted", lead)
    actor_or_api = actor or SystemActor(org_id, name="API")
    _pushes = await _queue_created_messages(db, actor_or_api, order)   # WO-08: saved with the job
    await db.commit()
    # order.created webhook (work orders only, with "source"), notifications, commissions…
    client_id = client.id
    await _new_job_steps(db, actor_or_api, order, pushes=_pushes,
                         notify_assignee=True if actor is None else None, webhook_extra={"source": "inquiry"})
    return {"ok": True, "order_id": order.id, "order_number": order.order_number,
            "client_id": client_id, "device_id": device_id}


# ── Missed call → inquiry ────────────────────────────────────────────────────
async def missed_settings(db: AsyncSession, org_id: str) -> dict:
    s = (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == MISSED_KEY))).scalar_one_or_none()
    cfg = {**MISSED_DEFAULTS, **((s.config if s and isinstance(s.config, dict) else {}) or {})}
    return {"enabled": True if s is None else bool(s.enabled), "config": cfg}


async def on_duty(db: AsyncSession, org_id: str) -> list[Employee]:
    """Active employees clocked in (open attendance shift) at one of this shop's locations."""
    locs = select(Location.id).where(Location.org_id == org_id)
    rows = (await db.execute(
        select(Employee).join(Shift, Shift.employee_id == Employee.id)
        .where(Employee.org_id == org_id, Employee.active == True,  # noqa: E712
               Shift.ended_at.is_(None), Shift.location_id.in_(locs))
        .order_by(Shift.started_at))).scalars().all()
    # De-duplicate in Python (longest on shift first): Postgres rejects SELECT DISTINCT with an
    # ORDER BY on a column outside the select list.
    seen: dict[str, Employee] = {}
    for e in rows:
        seen.setdefault(e.id, e)
    return list(seen.values())


async def _admins(db: AsyncSession, org_id: str) -> list[Employee]:
    from backend.services.auth import has_perm
    staff = (await db.execute(select(Employee).where(Employee.org_id == org_id, Employee.active == True)  # noqa: E712
                              .order_by(Employee.created_at))).scalars().all()
    return [e for e in staff if await has_perm(db, e, "can_manage_settings")]


async def _recipients(db, org_id: str, client: Optional[Client], cfg: dict) -> tuple[list[Employee], bool]:
    """(who to alert, whether they're on duty). Every id is re-checked against the shop."""
    duty = await on_duty(db, org_id)
    if duty:
        return duty, True
    for eid in (client.manager_id if client else None, cfg.get("fallback_employee_id")):
        if eid:
            e = (await db.execute(select(Employee).where(Employee.id == eid, Employee.org_id == org_id,
                                                         Employee.active == True))).scalar_one_or_none()  # noqa: E712
            if e:
                return [e], False
    return await _admins(db, org_id), False


async def on_missed_call(db: AsyncSession, org_id: str, call) -> Optional[dict]:
    """Open (or add to) an inquiry for a missed inbound call, make sure it has a call-back task
    and alert whoever is on duty. Returns {"lead_id", "task_id", "merged"} or None when the
    automation is off or the caller is anonymous. Commits."""
    from backend.services import call_contacts as cc
    st = await missed_settings(db, org_id)
    number = (call.from_number or "").strip()
    if not st["enabled"] or len(cc.digits(number)) < 4:
        return None
    cfg = st["config"]
    now = now_utc()
    try:
        raw = cfg.get("merge_hours")
        merge_hours = max(0, min(int(MISSED_DEFAULTS["merge_hours"] if raw is None else raw), 24 * 14))
    except (TypeError, ValueError):
        merge_hours = MISSED_DEFAULTS["merge_hours"]
    client = await own(db, Client, call.client_id, org_id, "Contact") if call.client_id else await cc.find_client(db, org_id, number)

    lead = None
    if merge_hours:
        since = now - timedelta(hours=merge_hours)
        candidates = (await db.execute(select(Lead).where(
            Lead.org_id == org_id, Lead.status.in_(OPEN), Lead.phone.is_not(None),
            or_(Lead.created_at >= since, Lead.last_call_at >= since))
            .order_by(Lead.created_at.desc()).limit(500))).scalars().all()
        lead = next((l for l in candidates if cc.same_number(l.phone, number)
                     and (l.last_call_at or l.created_at) >= since), None)
    name = client.name if client else cc.format_phone(number)
    merged = lead is not None
    quiet = False                     # a burst of repeat calls alerts once, not once per call
    if lead:
        quiet = bool(lead.last_call_at and now - lead.last_call_at < timedelta(minutes=ALERT_QUIET_MIN))
        lead.call_count = (lead.call_count or 0) + 1
        lead.last_call_at = now
        lead.updated_at = now
        if client and not lead.client_id:
            lead.client_id = client.id
        await _feed(db, org_id, lead.id, "Missed a call from this customer" if lead.call_count == 1
                    else f"Missed another call ({lead.call_count} in total)")
    else:
        try:
            sla = max(1, int(cfg.get("sla_minutes") or 30))
        except (TypeError, ValueError):
            sla = MISSED_DEFAULTS["sla_minutes"]
        tracked = await mk.from_call(db, org_id, getattr(call, "to_number", None))   # P3-07: a tracking number's source
        lead = Lead(org_id=org_id, location_id=await _default_location(db, org_id), name=name[:200],
                    marketing_source=tracked["source"], campaign=tracked["campaign"], medium=tracked["medium"],
                    phone=number[:40], email=client.email if client else None, source="phone",
                    inquiry="Missed call: call them back", status="new",
                    client_id=client.id if client else None,
                    manager_id=client.manager_id if client else None,
                    call_count=1, last_call_at=now, custom_data={},
                    sla_due_at=now + timedelta(minutes=sla))
        db.add(lead)
        await db.flush()
        await _feed(db, org_id, lead.id, "Inquiry opened from a missed call")
    
    # The older task-only automation's settings still shape the call-back task when it's on.
    legacy = (await db.execute(select(AutomationSetting).where(
        AutomationSetting.org_id == org_id, AutomationSetting.key == "task_on_missed_call"))).scalar_one_or_none()
    legacy_cfg = (legacy.config if legacy and legacy.enabled and isinstance(legacy.config, dict) else {}) or {}
    if legacy_cfg.get("assign_to") and not cfg.get("fallback_employee_id"):
        cfg = {**cfg, "fallback_employee_id": legacy_cfg["assign_to"]}
    try:
        priority = normalise_task_priority(legacy_cfg.get("priority") or "high")
    except ValueError:
        priority = 1
    people, duty = await _recipients(db, org_id, client, cfg)
    assignee = None
    if client and client.manager_id and any(p.id == client.manager_id for p in people):
        assignee = client.manager_id
    elif people:
        assignee = people[0].id
    # One open call-back task per inquiry (source_ref lead:<id>); the people on duty are alerted
    # below with a missed_call push, so the task itself doesn't add a second alert.
    from backend.services.auto_tasks import ensure_task
    task, created = await ensure_task(
        db, org_id=org_id, source="inquiry", source_ref=f"lead:{lead.id}",
        title=f"Call back {name}", description=f"Missed call from {number}. Return the call.",
        assigned_to_id=assignee, client_id=lead.client_id, lead_id=lead.id,
        location_id=lead.location_id, priority=priority, due_at=lead.sla_due_at, notify=False)
    if not created:
        task.description = f"Missed call from {number} ({lead.call_count} calls). Return the call."
    await db.commit()
    await db.refresh(task)

    if cfg.get("notify", True) and not quiet:
        from backend.services.push import notify
        body = f"{name} ({number})" + (f": {lead.call_count} missed calls" if lead.call_count > 1 else "")
        for p in people:
            try:
                await notify(db, org_id=org_id, employee_id=p.id, kind="missed_call",
                             title="Missed call: call back needed", body=body,
                             deep_link=f"/inquiries?lead={lead.id}")
            except Exception:   # an alert must never undo the inquiry
                log.warning("missed-call alert failed for an employee", exc_info=True)
    log.info("missed call → inquiry lead=%s merged=%s on_duty=%s alerted=%d", lead.id, merged, duty, len(people))
    return {"lead_id": lead.id, "task_id": task.id, "merged": merged}
