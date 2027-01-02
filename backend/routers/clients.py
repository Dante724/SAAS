from datetime import datetime
import hashlib
import json
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from backend.routers.assets import public_custom
from backend.db.database import get_db
from backend.models import Client, Device, Employee
from backend.services.auth import assert_perm, get_current_employee, require_perm, record_scope
from backend.core import paging as _paging
from backend.services.currency import group_amount
from backend.services.industry import number_note
from backend.services.money import q2
from backend.services.owned import get_owned_or_404
from backend.core.spreadsheet import MAX_IMPORT_ROWS, safe_row

from backend.services import addresses as _addr
from backend.services import recently_deleted
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/clients", tags=["clients"],
                   dependencies=[Depends(record_scope)])   # role record scope on {order_id}/{client_id}

class ClientIn(BaseModel):
    name: str
    client_type: str = "person"
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    source: Optional[str] = None
    birthday: Optional[str] = None   # 144ja — ISO YYYY-MM-DD; drives birthday notifications
    loyalty_tier: str = "standard"
    consent_phone: Optional[bool] = None
    consent_email: Optional[bool] = None
    notes: Optional[str] = None
    is_supplier: bool = False
    currency_code: Optional[str] = None   # Build 122: preferred billing currency (None → base)
    manager_id: Optional[str] = None
    payer_id: Optional[str] = None
    discount_card: Optional[str] = None
    disc_services_mode: str = "none"
    disc_services_value: float = 0.0
    disc_services_price_type_id: Optional[str] = None
    disc_materials_mode: str = "none"
    disc_materials_value: float = 0.0
    disc_materials_price_type_id: Optional[str] = None
    tax_id: Optional[str] = None
    reg_no: Optional[str] = None
    billing_address: Optional[str] = None
    custom_data: Optional[dict] = None
    addr_street: Optional[str] = None     # WS-C #12: structured address; `address` is rebuilt from these
    addr_city: Optional[str] = None
    addr_region: Optional[str] = None
    addr_postcode: Optional[str] = None
    addr_country: Optional[str] = None

class NewClientIn(ClientIn):
    # One per person being typed in, whichever form or button sends them: see add_client.
    add_key: Optional[str] = Field(None, max_length=80)


class DeviceIn(BaseModel):
    brand: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    imei: Optional[str] = None
    vin: Optional[str] = None
    hin: Optional[str] = None
    asset_type: Optional[str] = None
    color: Optional[str] = None
    condition: Optional[str] = None
    template_key: Optional[str] = None
    asset_group_id: Optional[str] = None
    custom_data: Optional[dict] = None

# The columns a contact's asset list never shows: the photo and the encrypted passcode.
_DEVICE_LIGHT = (defer(Device.image_data), defer(Device.passcode_enc), defer(Device.passcode_earlier_enc))


# "View the client info": without it a contact shows its name and what a job needs (devices,
# job count, the watch-out note), not how to reach the customer, their money, notes or IDs.
CLIENT_INFO_PERM = "can_view_client_info"
HIDDEN_WITHOUT_INFO = (
    "phone", "email", "address", "addr_street", "addr_city", "addr_region", "addr_postcode",
    "addr_country", "birthday", "notes", "tax_id", "reg_no", "billing_address", "balance",
    "discount_card", "disc_services_mode", "disc_services_value", "disc_services_price_type_id",
    "disc_materials_mode", "disc_materials_value", "disc_materials_price_type_id", "custom_data",
)


def _hide_client_info(row: dict) -> dict:
    for k in HIDDEN_WITHOUT_INFO:
        row[k] = None
    if row.get("supplier"):
        row["supplier"] = {**row["supplier"], "balance": None}
    row["client_info_hidden"] = True
    return row


async def _supplier_linked_ids(db: AsyncSession, org_id: str, client_ids) -> set:
    """The contact ids that back a supplier — one query, not one per row. A contact's own balance
    mirrors the supplier debt, so it is supplier money and follows the price-OR-finance rule."""
    client_ids = [cid for cid in client_ids if cid]
    if not client_ids:
        return set()
    from backend.models import Supplier
    rows = await db.execute(select(Supplier.client_id).where(
        Supplier.org_id == org_id, Supplier.client_id.in_(client_ids)))
    return {cid for (cid,) in rows if cid}


def _hide_supplier_money(row: dict) -> dict:
    """Null a supplier-linked contact's balance (and the supplier facet's) for a viewer without the
    price-OR-finance right. Null — not 0 — so the UI shows a dash, never a wrong ₹0."""
    row["balance"] = None
    if row.get("supplier"):
        row["supplier"] = {**row["supplier"], "balance": None}
    return row


def _ser_client(c: Client, supplier=None, order_count=None, *, show_info: bool = True,
                hide_money: bool = False) -> dict:
    row = _ser_client_full(c, supplier, order_count)
    if not show_info:
        return _hide_client_info(row)
    return _hide_supplier_money(row) if hide_money else row


def _ser_client_full(c: Client, supplier=None, order_count=None) -> dict:
    return {
        # Build 144am — supplier role facet: the mirrored PO-facing Supplier row (lead
        # time, PO currency, what we owe). None when this contact isn't a supplier. Lets
        # the one contact form edit supplier fields under a Supplier tab.
        "supplier": ({"id": supplier.id, "contact_name": supplier.contact_name,
                      "lead_days": supplier.lead_days, "currency": supplier.currency,
                      "balance": float(supplier.balance or 0)} if supplier else None),
        "id": c.id, "client_number": getattr(c, "client_number", None),
        "name": c.name, "client_type": c.client_type, "phone": c.phone, "email": c.email,
        "address": c.address, "source": c.source, "birthday": c.birthday,
        "marketing": {"source": c.source or None, "campaign": c.campaign, "medium": c.medium},   # P3-06
        "created_from": c.created_from,   # call, appointment, a chat or inquiry channel
        "addr_street": c.addr_street, "addr_city": c.addr_city, "addr_region": c.addr_region,
        "addr_postcode": c.addr_postcode, "addr_country": c.addr_country, "loyalty_tier": c.loyalty_tier,
        "balance": c.balance, "blacklisted": c.blacklisted, "notes": c.notes,
        "watch_out": getattr(c, "watch_out", None),
        "is_supplier": c.is_supplier, "manager_id": c.manager_id, "payer_id": c.payer_id,
        "currency_code": c.currency_code,
        "tax_id": c.tax_id, "reg_no": c.reg_no, "billing_address": c.billing_address,
        "client_info_hidden": False,
        "discount_card": c.discount_card,
        "disc_services_mode": c.disc_services_mode, "disc_services_value": c.disc_services_value,
        "disc_services_price_type_id": c.disc_services_price_type_id,
        "disc_materials_mode": c.disc_materials_mode, "disc_materials_value": c.disc_materials_value,
        "disc_materials_price_type_id": c.disc_materials_price_type_id,
        "created_at": c.created_at.isoformat(),
        "custom_data": c.custom_data or {},
        "devices": [{"id": d.id, "brand": d.brand, "model": d.model, "serial": d.serial,
                     "imei": d.imei, "vin": d.vin, "hin": d.hin, "condition": d.condition,
                     "asset_type": d.asset_type, "template_key": d.template_key, **number_note(d.template_key),
                     "custom_data": public_custom(d.custom_data)} for d in c.devices],
        "order_count": len(c.orders) if order_count is None else order_count,
    }

def _client_search_clause(search: str):
    """One box: the name (every word, any order, any case), the phone however it's typed
    (spaces, dashes, brackets, country code, trunk 0), the email or the discount card.
    The caller's query is already pinned to the shop."""
    from backend.services import search_match as sm
    search = " ".join(search.split())
    return or_(sm.contact_match([Client.name], Client.phone, Client.email, search),
               Client.discount_card.icontains(search, autoescape=True))


@router.get("")
async def list_clients(
    search: Optional[str] = None,
    role: str = "all",                 # Build 114: all | client | supplier
    skip: int = _paging.skip_query(), limit: int = _paging.limit_query(50),
    q: Optional[str] = Query(None, alias="q"),   # the pickers send ?q=; same as ?search=
    sort: str = "name",                # name | recent (pickers list the newest clients before you type)
    tag: Optional[str] = None,         # D3: only contacts carrying this tag (tag id)
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.services import scoping
    scope_role = await scoping.role_for(db, current)
    search = (search or q or "").strip() or None
    limit = _paging.clamp(limit)
    tagged = None
    if tag:
        from backend.models import Tag, Taggable
        if not (await db.execute(select(Tag.id).where(
                Tag.id == tag, Tag.org_id == current.org_id))).scalar_one_or_none():
            raise HTTPException(404, "Tag not found")
        tagged = select(Taggable.entity_id).where(
            Taggable.org_id == current.org_id, Taggable.tag_id == tag,
            Taggable.entity_type == "contact")

    q = (select(Client)
         .where(Client.org_id == current.org_id)
         # order counts come from one grouped query below; the asset's photo and passcode are
         # never printed in a list (PERF-04)
         .options(selectinload(Client.devices).options(*_DEVICE_LIGHT))
         .order_by(Client.created_at.desc() if sort == "recent" else Client.name, Client.id))
    q = scoping.scope_clients(q, scope_role, current)
    if role == "supplier":
        q = q.where(Client.is_supplier == True)  # noqa: E712
    elif role == "client":
        q = q.where(Client.is_supplier == False)  # noqa: E712
    if search:
        q = q.where(_client_search_clause(search))
    if tagged is not None:
        q = q.where(Client.id.in_(tagged))
    result = await db.execute(q.offset(skip).limit(limit))
    clients = result.scalars().all()
    count_q = select(func.count()).select_from(Client).where(Client.org_id == current.org_id)
    count_q = scoping.scope_clients(count_q, scope_role, current)   # count must respect the same scope
    if role == "supplier":
        count_q = count_q.where(Client.is_supplier == True)  # noqa: E712
    elif role == "client":
        count_q = count_q.where(Client.is_supplier == False)  # noqa: E712
    if search:   # the total counts the searched rows, not the whole shop
        count_q = count_q.where(_client_search_clause(search))
    if tagged is not None:
        count_q = count_q.where(Client.id.in_(tagged))
    total = (await db.execute(count_q)).scalar()
    from backend.models import Order
    ids = [c.id for c in clients]
    counts = dict((await db.execute(select(Order.client_id, func.count()).where(
        Order.client_id.in_(ids)).group_by(Order.client_id))).all()) if ids else {}
    from backend.services.auth import has_perm
    from backend.services.redact import can_see_supplier_money
    show = await has_perm(db, current, CLIENT_INFO_PERM)
    linked = set() if await can_see_supplier_money(db, current) else \
        await _supplier_linked_ids(db, current.org_id, ids)
    return {"total": total,
            "items": [_ser_client(c, order_count=counts.get(c.id, 0), show_info=show,
                                  hide_money=c.id in linked) for c in clients],
            "skip": skip, "limit": limit}

async def _guard_duplicates(db: AsyncSession, org, client_type: Optional[str], *, phone=None,
                           email=None, exclude_id: Optional[str] = None) -> None:
    """Orderry's "prohibit duplicate phone / email": no second contact of the same type (person or
    organisation — a company may share its owner's number) with this phone or email. Numbers are
    compared as numbers ("(647) 555-0199" is "+1 647 555 0199"), emails without case, and the
    duplicates that existed before the switch was turned on don't break the check."""
    from backend.services.owned import problem
    ctype = client_type or "person"
    if org.prohibit_dup_phone and phone:
        from backend.services.call_contacts import find_client
        dup = await find_client(db, org.id, phone, client_type=ctype, exclude_id=exclude_id)
        if dup:
            raise problem(409, f"{dup.name} already has this number.",
                          "Settings › Contacts › No duplicate phone numbers is on", existing_id=dup.id,
                          existing_name=dup.name)
    if org.prohibit_dup_email and email and email.strip():
        same_type = Client.client_type == ctype if ctype != "person" else \
            or_(Client.client_type == "person", Client.client_type.is_(None))
        q = select(Client.id, Client.name).where(Client.org_id == org.id, same_type,
                                                 func.lower(func.trim(Client.email)) == email.strip().lower())
        if exclude_id:
            q = q.where(Client.id != exclude_id)
        dup = (await db.execute(q.limit(1))).first()
        if dup is not None:
            raise problem(409, f"{dup.name} already has this email.",
                          "Settings › Contacts › No duplicate emails is on", existing_id=dup.id,
                          existing_name=dup.name)


async def _guard_edit(db: AsyncSession, current: Employee, client: Client, *, phone, email, client_type) -> None:
    """The duplicate guard on edit: only when the phone, email or contact type actually changes."""
    if (phone == client.phone and email == client.email and client_type == client.client_type):
        return
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    await _guard_duplicates(db, org, client_type,
                            phone=phone if (phone != client.phone or client_type != client.client_type) else None,
                            email=email if (email != client.email or client_type != client.client_type) else None,
                            exclude_id=client.id)


@router.post("", status_code=201)
async def create_client(
    data: NewClientIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    # A retried create with the same Idempotency-Key returns the first customer.
    from backend.services.idempotency import idem_begin
    claim = await idem_begin(db, current.org_id, request, "clients.create")
    if claim.replay is not None:
        return claim.replay
    try:
        await _guard_standing_discount(db, current, None, data.model_dump())
        result = await _create_client(ClientIn(**data.model_dump(exclude_unset=True, exclude={"add_key"})), db, current,
                                      add_key=data.add_key)
    except BaseException:
        await claim.release(db)
        raise
    await claim.finish(db, result)
    return result


async def _create_client(data: ClientIn, db: AsyncSession, current: Employee, add_key: Optional[str] = None):
    client, how = await add_client(data, db, current, add_key=add_key)
    await db.commit()
    await db.refresh(client)
    if how == "kept":         # not what was sent: say what is on the contact
        from backend.services.auth import has_perm
        show = await has_perm(db, current, CLIENT_INFO_PERM)
        return {"id": client.id, "name": client.name, **({"phone": client.phone, "email": client.email} if show else {})}
    if how == "saved":
        return {"id": client.id, "name": client.name}
    from backend.services.audit import record as _audit
    await _audit(db, org_id=current.org_id, actor_id=current.id, action="client.create",
                 entity_type="client", entity_id=client.id, diff={"name": client.name})
    await db.commit()
    return {"id": client.id, "name": client.name}


async def _claim_add(db: AsyncSession, current: Employee, add_key: str):
    """The row that remembers which contact this person's key made, and whether it is ours to fill in.
    It is saved with the contact, so a key whose add was refused or lost its connection midway is free
    again. A second request with the key waits here for the first to finish, and holds the row."""
    from backend.models import IdempotencyRecord
    from backend.db.database import insert_ignore
    key = "person:" + hashlib.sha256(f"{current.id}:{add_key}".encode()).hexdigest()
    # One insert, not a savepoint: on SQLite a savepoint of its own would be saved before the contact is.
    ours = await insert_ignore(db, IdempotencyRecord, id=str(uuid.uuid4()), org_id=current.org_id, key=key,
                               endpoint="clients.person", created_at=now_utc())
    return (await db.execute(select(IdempotencyRecord).where(
        IdempotencyRecord.org_id == current.org_id, IdempotencyRecord.key == key)
        .with_for_update().execution_options(populate_existing=True))).scalar_one(), ours


async def _as_saved(db: AsyncSession, client: Client) -> str:
    """A fingerprint of the contact as the database holds it, with the supplier a contact can be."""
    from backend.models import Supplier
    await db.refresh(client, [c.key for c in Client.__table__.columns])
    mirrors = (await db.execute(select(Supplier).where(Supplier.client_id == client.id).order_by(Supplier.id)
                                .execution_options(populate_existing=True))).scalars().all()
    rows = [_snapshot_row(client), *(_snapshot_row(m) for m in mirrors)]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


async def _in_use(db: AsyncSession, client: Client) -> bool:
    """Whether any record points at the contact, or at the supplier it is: a job, sale, invoice, note, tag…"""
    from backend.models import ClientPortalLink, EventFeedItem, Supplier, Taggable
    from backend.services.job_customer import FEED_ITEM
    uses = [getattr(cls, col) == client.id for cls, col in _client_fk_targets() if cls is not Supplier]
    uses += [ClientPortalLink.client_id == client.id, Taggable.entity_id == client.id,
             (EventFeedItem.org_id == client.org_id) & (EventFeedItem.item_type == FEED_ITEM)      # a job they were on once
             & EventFeedItem.media_name.contains(client.id)]
    mirrors = select(Supplier.id).where(Supplier.client_id == client.id).scalar_subquery()
    uses += [getattr(cls, col).in_(mirrors) for cls, col in _client_fk_targets("suppliers")]
    return bool((await db.execute(select(or_(*[select(1).where(u).exists() for u in uses])))).scalar())


async def _made_before(db: AsyncSession, current: Employee, row) -> tuple[Optional[Client], bool]:
    """The contact an add key made, held so nobody changes it meanwhile, and whether it is exactly as
    it was made and unused. One merged away is the contact it went into; a deleted one is None. One the
    caller can't open answers like any other they can't open."""
    from backend.models import MergeLog
    from backend.services import scoping
    had = row.response or {}
    cid, merged = had.get("client_id"), False
    client, logs = None, None
    while cid:
        client = (await db.execute(select(Client).where(Client.id == cid, Client.org_id == current.org_id)
                                   .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
        if client is not None:
            break
        if logs is None:
            logs = (await db.execute(select(MergeLog).where(
                MergeLog.org_id == current.org_id, MergeLog.entity_type.is_(None), MergeLog.undone_at.is_(None),
                MergeLog.created_at >= row.created_at).order_by(MergeLog.created_at))).scalars().all()
        into = next((m for m in logs if any(x.get("id") == cid for x in m.source_snapshots or [])), None)
        logs = [m for m in logs if m is not into]
        cid, merged = (into.target_id, True) if into else (None, merged)
    if client is None:
        return None, False
    untouched = not merged and await _as_saved(db, client) == had.get("was") and not await _in_use(db, client)
    # A role limited to its own contacts can add one it can't open (nobody manages it yet): while it is
    # untouched, all there is to see is what they typed.
    if not await scoping.can_view_client(db, current, client) and not (untouched and had.get("unseen")):
        raise HTTPException(403, scoping.OUT_OF_SCOPE_CONTACT)
    return client, untouched


async def add_client(data: ClientIn, db: AsyncSession, current: Employee, add_key: Optional[str] = None) -> tuple[Client, str]:
    """A new contact in the caller's transaction: every rule of adding one, and no commit, so a job
    and its new customer are saved together or not at all. Returns the contact and what was done.

    `add_key` is one per person being typed in. Sent again (the reply was lost, and another form or
    button sent them), it is the same contact: saved exactly as this request has it, as if it were the
    first ("saved"), while nobody and nothing has touched it since; else left as it is ("kept")."""
    from backend.models import Organisation
    from backend.services import scoping
    org = (await db.execute(select(Organisation).where(
        Organisation.id == current.org_id))).scalar_one()
    row = had = None
    if add_key:
        row, ours = await _claim_add(db, current, add_key)
        if not ours:
            had, untouched = await _made_before(db, current, row)
            if had is not None and not untouched:
                return had, "kept"
    await _guard_duplicates(db, org, data.client_type, phone=data.phone, email=data.email,
                            exclude_id=had.id if had is not None else None)
    payload = data.model_dump()
    # drop None consent so org-policy setdefault applies
    for k in ("consent_phone", "consent_email"):
        if payload.get(k) is None:
            payload.pop(k, None)
    # 144gp — enforce custom-field rules (required / lock / conditional visibility).
    from backend.routers.forms import resolve_custom_data, check_entity_required
    await check_entity_required(db, current.org_id, "client", data)
    payload["custom_data"] = await resolve_custom_data(
        db, current.org_id, "client", data.custom_data, creating=True)
    # Consent defaults from org policy unless explicitly provided
    payload.setdefault("consent_phone", org.contact_consent_phone_default)
    payload.setdefault("consent_email", org.contact_consent_email_default)
    addr = {k: payload.pop(k) for k in _addr.PARTS}
    client = Client(org_id=current.org_id, **payload)
    _addr.apply(client, {k: v for k, v in addr.items() if k in data.model_fields_set})
    if had is None:
        db.add(client)
        await db.flush()
    else:
        changed = [k for k in ClientIn.model_fields if (getattr(had, k) or None) != (getattr(client, k) or None)]
        await _set_source(db, current, had, client.source)
        for k in changed:
            if k != "source":
                setattr(had, k, getattr(client, k))
        client = had
        await db.flush()
        if changed:
            from backend.services.audit import record as _audit
            await _audit(db, org_id=current.org_id, actor_id=current.id, action="client.update",
                         entity_type="client", entity_id=client.id, diff={"fields": sorted(changed)})
    await _sync_supplier(db, current.org_id, client)   # Build 114: mirror to PO-facing Supplier
    if row is not None:
        await db.flush()
        row.response = {"client_id": client.id, "was": await _as_saved(db, client),
                        "unseen": not await scoping.can_view_client(db, current, client)}
        await db.flush()
    return client, "new" if had is None else "saved"


@router.get("/by-phone")
async def client_by_phone(
    phone: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    """Who already has this number, asked before a contact is added. A role limited to its own
    contacts learns only that the number is taken."""
    from backend.services import scoping
    from backend.services.auth import has_perm
    from backend.services.call_contacts import find_client
    c = await find_client(db, current.org_id, phone)
    if c is None:
        return {"match": None, "in_use": False}
    try:
        await scoping.require_pickable_client(db, current, c.id)
    except HTTPException:
        return {"match": None, "in_use": True}
    show = await has_perm(db, current, CLIENT_INFO_PERM)
    return {"match": {"id": c.id, "name": c.name, "phone": c.phone if show else None}, "in_use": True}


@router.get("/duplicates")
async def duplicate_phones(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm(CLIENT_INFO_PERM)),   # lists phone numbers
):
    """C: surface clients sharing a phone so staff can merge them. Phone is the
    universal match key; duplicates silently break notifications and call history.
    Defined before /{client_id} so the literal path wins over the wildcard."""
    from backend.models import Organisation
    from backend.services.call_contacts import phone_key
    country = (await db.execute(select(Organisation.country).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    # Group on the normalised number so formatting variants of one phone land together.
    by_key: dict = {}
    for c in (await db.execute(select(Client.id, Client.name, Client.phone, Client.client_type, Client.created_at).where(
            Client.org_id == current.org_id, Client.phone.isnot(None), Client.phone != "")
            .order_by(Client.created_at, Client.id))).all():
        # A value with letters in it isn't a phone number: only an identical value matches it.
        key = c.phone.strip().lower() if re.search(r"[A-Za-z]", c.phone) else phone_key(c.phone, country)
        key = (c.client_type or "person", key)     # a company may share its owner's number
        if len(key[1]) >= 4:
            by_key.setdefault(key, []).append(c)
    clusters = []
    for members in by_key.values():
        if len(members) < 2:
            continue
        clusters.append({
            "phone": members[0].phone, "count": len(members),
            "keep_hint_id": members[-1].id if members else None,  # latest-created wins
            "clients": [{"id": c.id, "name": c.name,
                         "created_at": c.created_at.isoformat() if c.created_at else None}
                        for c in members],
        })
    return {"items": clusters, "total": len(clusters)}


# ── P2-14: Recently deleted ─────────────────────────────────────────────────────────────────────
# Same right as delete (can_delete_clients); the caller's contact scope applies to the copy as it
# did to the contact ("own contacts only" sees only copies of contacts they managed).
@router.get("/recently-deleted")
async def list_recently_deleted(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    from backend.services import scoping
    scope = await scoping.scope_for(db, current)
    rows = await recently_deleted.live(db, current.org_id)
    who_ids = {r.deleted_by_id for r in rows if r.deleted_by_id}
    who = {i: n for i, n in (await db.execute(select(Employee.id, Employee.name).where(
        Employee.id.in_(who_ids), Employee.org_id == current.org_id))).all()} if who_ids else {}
    now = now_utc()
    items = []
    for r in rows:
        snap = recently_deleted.snapshot_of(r)
        if not snap or not scoping.client_visible(scope, _restore_client(snap)):
            continue
        items.append({"client_id": r.entity_id, "name": snap.get("name") or "",
                      "phone": snap.get("phone"), "email": snap.get("email"),
                      "deleted_at": r.deleted_at.isoformat() if r.deleted_at else None,
                      "deleted_by": who.get(r.deleted_by_id),
                      "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                      "days_left": recently_deleted.days_left(r.expires_at, now)})
    return {"items": items, "keep_days": recently_deleted.KEEP_DAYS}


@router.post("/recently-deleted/{client_id}/restore")
async def restore_deleted_client(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    """Bring a deleted contact back from its copy, with its original id (so its tags and any other
    record that still names it are attached again). Another shop's copy, an expired one and one
    outside the caller's contact scope all answer 404."""
    from backend.services import scoping
    from backend.services.audit import record
    row = await recently_deleted.find(db, current.org_id, client_id)
    snap = recently_deleted.snapshot_of(row) if row else {}
    if not snap or snap.get("id") != client_id or snap.get("org_id") != current.org_id:
        raise HTTPException(404, "Nothing to restore. It may have been more than 30 days ago.")
    restored = _restore_client(snap)
    if not scoping.client_visible(await scoping.scope_for(db, current), restored):
        raise HTTPException(404, "Nothing to restore. It may have been more than 30 days ago.")
    taken = (await db.execute(select(Client.id).where(Client.id == client_id)
                              # the id is global: a row with it in any shop blocks the restore
                              .execution_options(skip_tenant_filter=True))).scalar_one_or_none()
    if taken:
        raise HTTPException(409, "A contact with this record already exists, so it can't be restored.")
    # The shop's "no duplicate phone / email" rule holds for a restore as for a new contact: if
    # another contact took the number or email in the meantime, say who (nothing is changed).
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    await _guard_duplicates(db, org, restored.client_type, phone=restored.phone, email=restored.email,
                            exclude_id=client_id)
    dropped = await _drop_dead_links(db, restored, current.org_id)
    await _free_number(db, restored)
    db.add(restored)
    db.add_all(_restore_addresses(snap))
    from sqlalchemy.exc import IntegrityError
    try:
        await db.flush()
    except IntegrityError:
        # another restore of the same contact committed first (the id is the primary key)
        await db.rollback()
        raise HTTPException(409, "Already restored.")
    await recently_deleted.purge_for(db, current.org_id, client_id)
    await db.flush()
    await record(db, org_id=current.org_id, actor_id=current.id, action="client.restore",
                 entity_type="client", entity_id=client_id, diff={"name": restored.name})
    await db.commit()
    return {"ok": True, "client_id": client_id, "name": restored.name, "links_not_restored": dropped}


_LINK_NAMES = {"payer_id": "payer", "manager_id": "manager",
               "disc_services_price_type_id": "services price list",
               "disc_materials_price_type_id": "materials price list"}


async def _drop_dead_links(db: AsyncSession, c: Client, org_id: str) -> list:
    """A restored contact's links to rows deleted since (its payer contact, a price list, …) would
    point at nothing (a foreign-key error on Postgres): clear them and say which, in plain words."""
    dropped = []
    for fk in Client.__table__.foreign_keys:
        col = fk.parent.name
        if col in ("id", "org_id") or getattr(c, col, None) is None:
            continue
        tgt = fk.column.table
        q = select(fk.column).where(fk.column == getattr(c, col))
        if "org_id" in tgt.c:
            q = q.where(tgt.c.org_id == org_id)
        if (await db.execute(q.execution_options(skip_tenant_filter=True))).first() is None:
            setattr(c, col, None)
            dropped.append(f"{_LINK_NAMES.get(col, col.removesuffix('_id').replace('_', ' '))} link not restored")
    return dropped

@router.get("/{client_id}")
async def get_client(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    result = await db.execute(
        select(Client).where(Client.id == client_id, Client.org_id == current.org_id)
        .options(selectinload(Client.devices).options(*_DEVICE_LIGHT))
    )
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")
    from backend.services import scoping
    if not await scoping.can_view_client(db, current, client):
        raise HTTPException(403, "You can only open contacts you manage")
    from backend.models import Supplier
    mirror = (await db.execute(select(Supplier).where(
        Supplier.org_id == current.org_id, Supplier.client_id == client.id))).scalars().first()
    from backend.models import Order
    # counted, not every order the client ever had loaded as full rows (PERF-04)
    n_orders = (await db.execute(select(func.count()).select_from(Order).where(
        Order.client_id == client.id, Order.org_id == current.org_id))).scalar_one()
    from backend.services.auth import has_perm
    from backend.services.redact import can_see_supplier_money
    hide_money = mirror is not None and not await can_see_supplier_money(db, current)
    return _ser_client(client, supplier=mirror, order_count=n_orders,
                       show_info=await has_perm(db, current, CLIENT_INFO_PERM),
                       hide_money=hide_money)

@router.post("/{client_id}/portal-link")
async def issue_portal_link(
    client_id: str,
    replace: bool = False,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_client_info")),
):
    """Issue a customer-portal magic link for this client.

    The relative URL `/portal/{token}` lets the customer see all their work orders, estimates
    and invoices and approve estimates without a login. The link expires (services/portal_links);
    the token is shown once and only its hash is kept. Links the customer already has keep working
    (QA F1: a new link silently killed the one in their inbox) unless ``replace=true`` rotates them,
    or ``/portal-link/revoke`` stops them all.
    """
    from backend.services import portal_links
    client = (await db.execute(
        select(Client).where(Client.id == client_id, Client.org_id == current.org_id)
    )).scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")
    raw = await portal_links.issue(db, client, replace=replace)
    from backend.services import audit
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="client.portal_link_issue",
                       entity_type="client", entity_id=client.id, diff={"replace": replace})   # never the token
    await db.commit()
    # `token` mirrors the track link's field name; `portal_token` stays for existing callers.
    return {"portal_token": raw, "token": raw, "portal_url": f"/portal/{raw}",
            "expires_in_days": portal_links.LINK_DAYS}


@router.post("/{client_id}/portal-link/revoke")
async def revoke_portal_links(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_client_info")),   # same right as issuing one
):
    """Stop every portal link this client has (a lost phone, a forwarded email)."""
    from backend.services import portal_links
    client = (await db.execute(
        select(Client).where(Client.id == client_id, Client.org_id == current.org_id)
    )).scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")
    await portal_links.revoke_all(db, client.id)
    await db.commit()
    return {"ok": True}


_DISCOUNT_FIELDS = ("disc_services_mode", "disc_services_value", "disc_services_price_type_id",
                    "disc_materials_mode", "disc_materials_value", "disc_materials_price_type_id")


async def _guard_standing_discount(db, current: Employee, client: Optional[Client], sent: dict) -> None:
    """A client's standing discount applies to every future job, so changing it takes the
    discount right (a zero-permission Viewer set 60% here). Re-sending the saved values, as
    a full-form save does, needs nothing. client=None: a new client, compared with no discount."""
    def now(k):
        return getattr(client, k) if client is not None else ClientIn.model_fields[k].default
    if any(k in sent and sent[k] != now(k) for k in _DISCOUNT_FIELDS):
        await assert_perm(db, current, "can_discount_no_approval")   # PR C1: the "Yes" level
    # rp01: a personal price level the role can't use can't be given (re-sending the saved one can)
    # Turning the mode to "price level" with a level already saved counts as giving that level.
    from backend.services.role_limits import assert_price_type_allowed
    for side in ("services", "materials"):
        mode_k, id_k = f"disc_{side}_mode", f"disc_{side}_price_type_id"
        id_changed = id_k in sent and sent[id_k] != now(id_k)
        mode_changed = mode_k in sent and sent[mode_k] != now(mode_k)
        mode = sent[mode_k] if mode_k in sent else now(mode_k)
        if id_changed or (mode_changed and mode == "price_type"):
            await assert_price_type_allowed(db, current, sent[id_k] if id_k in sent else now(id_k))


def _required_name(value: Optional[str]) -> str:
    """A contact always has a name: saved trimmed, never blank."""
    name = (value or "").strip()
    if not name:
        raise HTTPException(422, "Enter the customer's name")
    return name


@router.put("/{client_id}")
async def update_client(
    client_id: str, data: ClientIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    result = await db.execute(select(Client).where(Client.id == client_id, Client.org_id == current.org_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")
    from backend.services.auth import has_perm
    if not await has_perm(db, current, CLIENT_INFO_PERM):
        # The form showed these blank: what comes back is not an edit, so the stored values stay.
        kept = {k: getattr(client, k) for k in HIDDEN_WITHOUT_INFO
                if k in ClientIn.model_fields and k != "custom_data"}
        kept.update({k: float(v) for k, v in kept.items() if k.endswith("_value") and v is not None})
        data = data.model_copy(update=kept)
        data.custom_data = None
        data.model_fields_set.difference_update(HIDDEN_WITHOUT_INFO)
    data.name = _required_name(data.name)
    await _guard_edit(db, current, client, phone=data.phone, email=data.email, client_type=data.client_type)
    await _guard_standing_discount(db, current, client, data.model_dump())
    if "address" in data.model_fields_set and not any(k in data.model_fields_set for k in _addr.PARTS):
        _addr.typed_line(client, data.address)
    if "source" in data.model_fields_set:
        await _set_source(db, current, client, data.source)
    for k, v in data.model_dump().items():
        if v is None and k in ("custom_data", "consent_phone", "consent_email"):
            continue  # don't wipe values / null NOT-NULL consent on a partial update
        if k == "custom_data" or k == "source" or k in _addr.PARTS:
            continue  # handled below (rule resolver / address parts only when sent) / above (source)
        setattr(client, k, v)
    _addr.apply(client, {k: getattr(data, k) for k in _addr.PARTS if k in data.model_fields_set})
    if data.custom_data is not None:
        from backend.routers.forms import resolve_custom_data
        client.custom_data = await resolve_custom_data(
            db, current.org_id, "client", data.custom_data, existing=client.custom_data or {})
    await db.flush()
    await _sync_supplier(db, current.org_id, client)   # Build 114: keep Supplier mirror in sync
    await db.commit()
    return {"ok": True}


class ClientPatch(BaseModel):
    # partial update — only fields explicitly sent are applied (exclude_unset)
    name: Optional[str] = None
    client_type: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    source: Optional[str] = None
    birthday: Optional[str] = None
    loyalty_tier: Optional[str] = None
    notes: Optional[str] = None
    watch_out: Optional[str] = None
    is_supplier: Optional[bool] = None
    blacklisted: Optional[bool] = None
    currency_code: Optional[str] = None
    manager_id: Optional[str] = None
    payer_id: Optional[str] = None
    discount_card: Optional[str] = None
    disc_services_mode: Optional[str] = None
    disc_services_value: Optional[float] = None
    disc_services_price_type_id: Optional[str] = None
    disc_materials_mode: Optional[str] = None
    disc_materials_value: Optional[float] = None
    disc_materials_price_type_id: Optional[str] = None
    tax_id: Optional[str] = None
    reg_no: Optional[str] = None
    billing_address: Optional[str] = None
    custom_data: Optional[dict] = None
    addr_street: Optional[str] = None     # WS-C #12: structured address; `address` is rebuilt from these
    addr_city: Optional[str] = None
    addr_region: Optional[str] = None
    addr_postcode: Optional[str] = None
    addr_country: Optional[str] = None


@router.patch("/{client_id}")
async def patch_client(
    client_id: str, data: ClientPatch,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    """Partial update — unlike PUT, only the fields sent are touched. Powers the
    client drawer's inline edits (custom data + the Orderry-style discount matrix)."""
    client = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")
    fields = data.model_dump(exclude_unset=True)
    if "name" in fields:
        fields["name"] = _required_name(fields["name"])
    hidden = sorted(set(fields) & set(HIDDEN_WITHOUT_INFO))
    if hidden:
        from backend.services.auth import has_perm
        if not await has_perm(db, current, CLIENT_INFO_PERM):
            from backend.services.owned import problem
            raise problem(403, "Your role can't see this customer's details, so it can't change them.",
                          "Needs the \"View the contact info\" right", fields=hidden)
    await _guard_edit(db, current, client, phone=fields.get("phone", client.phone),
                      email=fields.get("email", client.email),
                      client_type=fields.get("client_type") or client.client_type)
    await _guard_standing_discount(db, current, client, fields)
    cd = fields.pop("custom_data", None)
    if "source" in fields:
        await _set_source(db, current, client, fields.pop("source"))
    addr = {k: fields.pop(k) for k in _addr.PARTS if k in fields}
    if "address" in fields and not addr:
        _addr.typed_line(client, fields["address"])
    for k, v in fields.items():
        setattr(client, k, v)
    _addr.apply(client, addr)
    if cd is not None:
        from backend.routers.forms import resolve_custom_data
        client.custom_data = await resolve_custom_data(
            db, current.org_id, "client", cd, existing=client.custom_data or {})
    await db.flush()
    await _sync_supplier(db, current.org_id, client)
    await db.commit()
    return {"ok": True}


async def _set_source(db: AsyncSession, current: Employee, client: Client, value: Optional[str]) -> None:
    """The lead source picked on the client form (P3-06, D21). The first one is simply recorded;
    changing a recorded one is a correction: "Create tickets" right, logged with before and after."""
    from backend.services import marketing_source as mk
    new = (value or "").strip() or None
    if new:
        # "google search " is the list's "Google search": store the list entry, so the Marketing
        # report counts one source, not two spellings of it. A source not on the list stays as typed.
        new = mk._match(new, await mk.list_values(db, current.org_id, "lead_source")) or new
    old = (client.source or "").strip() or None
    if new == old:
        return
    if old and new and mk._norm(new) == mk._norm(old):
        # the same source in another spelling (an older "yelp " vs the list's "Yelp"): an ordinary
        # save, not a correction, so it needs no extra right, keeps the campaign and logs nothing.
        return
    if not old:
        client.source = new
        return
    # a campaign belongs to its source, so a new source starts without one
    await mk.correct(db, current, client, "client", {"source": new})


async def _sync_supplier(db: AsyncSession, org_id: str, client: Client) -> None:
    """Keep a PO-facing Supplier row in sync with a Contact marked as a supplier.

    A contact can be both a client and a supplier. Purchase orders reference a Supplier
    record, so when a contact is flagged is_supplier we ensure a linked Supplier exists
    (and mirror its name/phone/email); when the flag is cleared we leave any existing
    Supplier in place if it has purchase-order history, otherwise remove the mirror.
    """
    from backend.models import PurchaseOrder, Supplier

    existing = (await db.execute(select(Supplier).where(
        Supplier.org_id == org_id, Supplier.client_id == client.id))).scalars().first()
    if client.is_supplier:
        if existing:
            existing.name = client.name
            existing.phone = client.phone
            existing.email = client.email
        else:
            from backend.services.currency import org_symbol
            db.add(Supplier(org_id=org_id, client_id=client.id, name=client.name,
                            phone=client.phone, email=client.email, balance=0,
                            currency=await org_symbol(db, org_id)))
    elif existing:
        has_pos = (await db.execute(select(func.count()).select_from(PurchaseOrder).where(
            PurchaseOrder.supplier_id == existing.id))).scalar() or 0
        if not has_pos:
            await db.delete(existing)

HAS_HISTORY = ("This contact has history (orders, invoices, payments or devices) and can't be deleted. "
               "Merge it into another contact instead to preserve the records.")


@router.delete("/{client_id}")
async def delete_client(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    result = await db.execute(select(Client).where(Client.id == client_id, Client.org_id == current.org_id))
    client = result.scalar_one_or_none()
    # F13: contact scope is checked here too, not only by the router guard: a contact outside the
    # caller's scope answers exactly as one that doesn't exist.
    from backend.services import scoping
    if not client or not scoping.client_visible(await scoping.scope_for(db, current), client):
        raise HTTPException(404, "Contact not found")
    # 144aw: a contact with any history (orders, invoices, payments, devices, ledger, …) must not
    # be hard-deleted — doing so would orphan or cascade financial history and, under enforced FKs,
    # crash with an IntegrityError. Discover every table that references clients.id from the mapper
    # so no new table is ever missed, and refuse if anything points here. Merge is the safe path.
    if await _clients_with_history(db, [client_id]):
        raise HTTPException(409, HAS_HISTORY)
    await _delete_one(db, client, actor_id=current.id)
    await db.commit()
    # P2-14: an encrypted copy is kept for 30 days; the success message offers Undo
    return {"ok": True, "restorable": True, "keep_days": recently_deleted.KEEP_DAYS}


class BulkDeleteIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


SKIP_MESSAGES = {
    "history": HAS_HISTORY,
    "not_found": "Not found, or outside your access.",
}


@router.post("/bulk-delete")
async def bulk_delete_clients(
    data: BulkDeleteIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    """F16: delete the selected contacts in one server action. Each contact is checked on its own
    (this shop's, within the caller's contact scope, no history); what can go goes, the rest comes
    back in `skipped` with the reason, and one activity row records the whole run."""
    from backend.services import scoping
    from backend.services.audit import record
    ids = list(dict.fromkeys(data.ids))          # once each, in the order given
    found = {c.id: c for c in (await db.execute(select(Client).where(
        Client.id.in_(ids), Client.org_id == current.org_id))).scalars().all()}
    scope = await scoping.scope_for(db, current)
    visible = [i for i in ids if i in found and scoping.client_visible(scope, found[i])]
    with_history = await _clients_with_history(db, visible)
    deleted, skipped = [], []
    for cid in ids:
        if cid not in visible:
            skipped.append({"id": cid, "name": None, "reason": "not_found"})
        elif cid in with_history:
            skipped.append({"id": cid, "name": found[cid].name, "reason": "history"})
        else:
            await _delete_one(db, found[cid], actor_id=current.id)
            deleted.append(cid)
    await record(db, org_id=current.org_id, actor_id=current.id, action="client.bulk_delete",
                 entity_type="client", entity_id=None,
                 diff={"deleted": deleted, "skipped": [{"id": s["id"], "reason": s["reason"]} for s in skipped]})
    await db.commit()
    for s in skipped:
        s["message"] = SKIP_MESSAGES[s["reason"]]
    return {"deleted": deleted, "skipped": skipped}


async def _clients_with_history(db: AsyncSession, ids: list) -> set:
    """The ids (of `ids`) that any table points at (orders, invoices, devices, …): one GROUP BY
    query per referencing column, however many ids."""
    found: set = set()
    if not ids:
        return found
    for cls, col in _client_fk_targets():
        if (cls is Client and col == "id") or cls.__name__ == "DeliveryAddress":
            continue        # a saved address isn't history: it goes with the contact, and comes back with it
        c = getattr(cls, col)
        q = select(c).where(c.in_(list(ids)))
        if cls.__name__ == "ChatMessage":
            from backend.models import ChatMessage
            q = q.where(ChatMessage.kind != "note")   # P2-11: a team note isn't history; it goes with the contact
        found.update(r[0] for r in (await db.execute(q.group_by(c))).all())
    return found


async def _delete_one(db: AsyncSession, client: Client, *, actor_id: Optional[str] = None) -> None:
    """Delete a contact already checked for scope and history; its portal links stop working.
    P2-14: an encrypted copy is kept in "Recently deleted" for 30 days (restore brings it back
    with the same id). Portal links are access, not data: a restored contact gets new ones."""
    from backend.services import portal_links
    from backend.models import DeliveryAddress
    addresses = (await db.execute(select(DeliveryAddress).where(
        DeliveryAddress.org_id == client.org_id, DeliveryAddress.client_id == client.id))).scalars().all()
    await recently_deleted.keep(
        db, org_id=client.org_id, entity_id=client.id, actor_id=actor_id,
        snapshot={**_snapshot_client(client), "delivery_addresses": [_snapshot_row(a) for a in addresses]})
    for a in addresses:
        await db.delete(a)
    await db.flush()
    await portal_links.revoke_all(db, client.id)
    # P2-11: the contact's own team notes go with it (a job's notes stay with the job; a contact
    # with jobs is never deleted anyway)
    from sqlalchemy import delete as _delete

    from backend.models import ChatMessage
    await db.execute(_delete(ChatMessage).where(ChatMessage.org_id == client.org_id,
                                                ChatMessage.client_id == client.id, ChatMessage.kind == "note")
                     .execution_options(synchronize_session=False))
    await db.delete(client)


@router.post("/{client_id}/devices", status_code=201)
async def add_device(
    client_id: str, data: DeviceIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    result = await db.execute(select(Client).where(Client.id == client_id, Client.org_id == current.org_id))
    if not result.scalar_one_or_none():
        raise HTTPException(404, "Contact not found")
    from backend.models import Organisation
    from backend.services import industry as _ind
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    payload = data.model_dump()
    payload["template_key"] = _ind.normalize_template_key(
        payload.get("template_key") or (org.industry_template if org else None))
    if payload.get("custom_data") is None:
        payload.pop("custom_data", None)
    payload["asset_type"] = _ind.item_type(payload["template_key"], payload.get("asset_type"))
    device = Device(org_id=current.org_id, client_id=client_id, **payload)
    _ind.name_item(device)
    db.add(device)
    await db.commit()
    await db.refresh(device)
    return {"id": device.id}


@router.get("/{client_id}/documents")
async def client_documents(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """All work orders for this client (Orderry's Documents tab in the contact profile)."""
    from backend.models import Order
    from backend.services import scoping
    await get_owned_or_404(db, Client, client_id, current.org_id, "client")
    # SEC-05: the same record scope as the job list (own jobs, locations, hidden statuses)
    orders = (await db.execute(scoping.scope_orders(
        select(Order).where(Order.client_id == client_id, Order.org_id == current.org_id),
        await scoping.role_for(db, current), current)
        .order_by(Order.created_at.desc())
    )).scalars().all()
    return {"items": [{"id": o.id, "order_number": o.order_number, "status": o.status,
                       "total": o.total, "created_at": o.created_at.isoformat(),
                       "closed_at": o.closed_at.isoformat() if o.closed_at else None} for o in orders]}


@router.get("/{client_id}/purchases")
async def client_purchases(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 144aj — everything this client has bought from us: line items from both
    point-of-sale Sales and work-order billing, unified and newest-first, with a
    spend summary. Powers the contact profile's Purchases tab."""
    # tenancy: the client must belong to this org
    client = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not client:
        raise HTTPException(404, "Contact not found")

    from backend.models import Order, Sale, SaleLine
    from backend.services import scoping
    role = await scoping.role_for(db, current)

    items: list[dict] = []

    # ── POS sales ── (SEC-05/06: only the role's locations, as the sales list)
    sales = (await db.execute(scoping.scope_sales(
        select(Sale).where(Sale.client_id == client_id, Sale.org_id == current.org_id, Sale.voided_at.is_(None)),
        role).order_by(Sale.created_at.desc()))).scalars().all()
    # Fetch every sale's lines in ONE query, then group — avoids an N+1 (a query per sale).
    sale_lines: dict[str, list] = {}
    if sales:
        for ln in (await db.execute(select(SaleLine).where(
                SaleLine.sale_id.in_([s.id for s in sales])))).scalars().all():
            sale_lines.setdefault(ln.sale_id, []).append(ln)
    for s in sales:
        for ln in sale_lines.get(s.id, []):
            items.append({
                "date": s.created_at.isoformat(),
                "source_type": "sale", "source_id": s.id, "source_ref": s.sale_number,
                "item": ln.description or "(item)", "kind": ln.kind or "product",
                "qty": ln.qty, "unit_price": ln.unit_price, "total": ln.total,
            })

    # ── work-order billing (parts, labour, fees the customer was charged for) ──
    # SEC-05: only the jobs this role may open (a colleague's job showed its line prices here)
    orders = (await db.execute(scoping.scope_orders(
        select(Order).where(Order.client_id == client_id, Order.org_id == current.org_id), role, current)
        .options(selectinload(Order.lines)).order_by(Order.created_at.desc())
    )).scalars().all()
    kind_of = {"part": "product", "labour": "service", "fee": "fee"}
    for o in orders:
        for ln in (o.lines or []):
            if ln.line_type not in ("part", "labour", "fee"):
                continue
            items.append({
                "date": o.created_at.isoformat(),
                "source_type": "order", "source_id": o.id, "source_ref": o.order_number,
                "item": ln.description or "(item)",
                "kind": ln.kind or kind_of.get(ln.line_type, "product"),
                "qty": ln.qty, "unit_price": ln.unit_price, "total": ln.total,
            })

    items.sort(key=lambda x: x["date"], reverse=True)
    total_spent = q2(sum(i["total"] or 0 for i in items))
    from backend.services.auth import has_perm
    if not await has_perm(db, current, "can_view_item_prices"):
        # Re-check 24 Dec 2026: what was bought, not what it cost (as the job's own lines)
        for i in items:
            i.pop("unit_price", None)
            i.pop("total", None)
        total_spent = None
    dates = [i["date"] for i in items]
    return {
        "items": items,
        "summary": {
            "total_spent": total_spent,
            "item_count": len(items),
            "transaction_count": len({(i["source_type"], i["source_id"]) for i in items}),
            "first_at": min(dates) if dates else None,
            "last_at": max(dates) if dates else None,
        },
    }


# ── Build 82: CRM data ops — import, merge, export ───────────────────────────
class ImportIn(BaseModel):
    rows: list[dict] = Field(max_length=MAX_IMPORT_ROWS)  # raw rows as parsed from the CSV/sheet
    mapping: dict[str, str] = {}     # {source_column: client_field}
    update_existing: bool = True     # match on phone/email and update rather than duplicate
    dry_run: bool = False            # preview the outcome without writing


IMPORTABLE = {"name", "phone", "email", "address", "notes", "source", "discount_card"}


@router.post("/import")
async def import_clients(
    data: ImportIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Import contacts from a CSV/sheet with an explicit column mapping.

    Existing contacts are matched on **phone, then email** and (by default) updated
    in place rather than duplicated — this is Orderry's "update by import" behaviour.
    `dry_run` returns exactly what *would* happen without touching anything, so the
    UI can show a preview before committing.
    """
    unknown = set(data.mapping.values()) - IMPORTABLE
    if unknown:
        raise HTTPException(422, f"Can't map to unknown fields: {sorted(unknown)}")

    created = updated = skipped = 0
    errors: list[dict] = []
    preview: list[dict] = []

    for i, raw in enumerate(data.rows):
        # apply the mapping (source column → client field)
        rec = {}
        for src, field in data.mapping.items():
            val = raw.get(src)
            if val not in (None, ""):
                rec[field] = str(val).strip()
        if not rec.get("name"):
            errors.append({"row": i + 1, "error": "Missing name"})
            skipped += 1
            continue
        if not rec.get("phone") and not rec.get("email"):
            errors.append({"row": i + 1, "error": "Needs a phone or an email"})
            skipped += 1
            continue

        existing = None
        if rec.get("phone"):
            existing = (await db.execute(select(Client).where(
                Client.org_id == current.org_id, Client.phone == rec["phone"]))).scalars().first()
        if not existing and rec.get("email"):
            existing = (await db.execute(select(Client).where(
                Client.org_id == current.org_id, Client.email == rec["email"]))).scalars().first()

        if existing and not data.update_existing:
            skipped += 1
            preview.append({"row": i + 1, "action": "skip", "name": rec["name"]})
            continue
        if existing:
            updated += 1
            preview.append({"row": i + 1, "action": "update", "name": rec["name"],
                            "client_id": existing.id})
            if not data.dry_run:
                for k, v in rec.items():
                    # never blank out an existing value with an empty import cell
                    if v:
                        setattr(existing, k, v)
        else:
            created += 1
            preview.append({"row": i + 1, "action": "create", "name": rec["name"]})
            if not data.dry_run:
                db.add(Client(org_id=current.org_id, **rec))

    if not data.dry_run:
        await db.commit()
    return {"ok": True, "dry_run": data.dry_run, "created": created, "updated": updated,
            "skipped": skipped, "errors": errors, "preview": preview[:100]}


class MergeClientsIn(BaseModel):
    target_id: str
    source_ids: list[str]


_MERGE_FILL_FIELDS = ("phone", "email", "address", "notes", "discount_card", "source", "manager_id")
# P3-06: a source's campaign and medium travel with it, never on their own (services/marketing_source)
_MERGE_MARKETING = ("campaign", "medium")
_MERGE_FIELDS = _MERGE_FILL_FIELDS + _MERGE_MARKETING


def _merge_fills(current: dict, source: dict) -> dict:
    """What one merged contact fills in on the kept one: only its empty fields."""
    out = {f: source.get(f) for f in _MERGE_FILL_FIELDS if not current.get(f) and source.get(f)}
    have, theirs = (current.get("source") or "").strip().lower(), (source.get("source") or "").strip().lower()
    if theirs and have in ("", theirs):          # takes their source, or already has the same one
        out.update({f: source.get(f) for f in _MERGE_MARKETING if not current.get(f) and source.get(f)})
    return out


def _merge_values(c) -> dict:
    return {f: getattr(c, f, None) for f in _MERGE_FIELDS}


async def _resolve_merge(db, org_id: str, data: MergeClientsIn):
    """Shared validation for merge + its preview. Returns (target, sources)."""
    if not data.source_ids:
        raise HTTPException(400, "Pick at least one contact to merge in")
    if data.target_id in data.source_ids:
        raise HTTPException(400, "The target can't also be a source")
    target = (await db.execute(select(Client).where(
        Client.id == data.target_id, Client.org_id == org_id))).scalar_one_or_none()
    if not target:
        raise HTTPException(404, "Target contact not found")
    sources = (await db.execute(select(Client).where(
        Client.id.in_(data.source_ids), Client.org_id == org_id))).scalars().all()
    if len(sources) != len(data.source_ids):
        raise HTTPException(404, "One or more source contacts not found")
    return target, sources


def _snapshot_client(c: Client) -> dict:
    """Full column dict of a contact (datetimes as ISO strings) so it can be recreated verbatim."""
    return _snapshot_row(c)


def _snapshot_row(row) -> dict:
    from datetime import date as _date
    out = {}
    for col in row.__table__.columns:
        v = getattr(row, col.name)
        out[col.name] = v.isoformat() if isinstance(v, (datetime, _date)) else v
    return out


def _restore_addresses(snap: dict) -> list:
    """The delivery addresses kept with a deleted contact."""
    from backend.models import DeliveryAddress
    return [DeliveryAddress(**{**a, "org_id": snap["org_id"], "client_id": snap["id"],
                               "created_at": datetime.fromisoformat(a["created_at"])})
            for a in snap.get("delivery_addresses") or []]


async def _free_number(db: AsyncSession, c: Client) -> None:
    """A contact coming back keeps its number, unless another contact has it: then it gets a new one."""
    if c.client_number is not None and (await db.execute(select(Client.id).where(
            Client.org_id == c.org_id, Client.client_number == c.client_number).limit(1))).first():
        c.client_number = None


def _restore_client(snap: dict) -> Client:
    """Rebuild a Client from a snapshot, converting ISO strings back for DateTime and Date columns."""
    from datetime import date as _date

    from sqlalchemy import Date as _D
    from sqlalchemy import DateTime as _DT
    cols = {c.name: c for c in Client.__table__.columns}
    kwargs = {}
    for k, v in snap.items():
        col = cols.get(k)
        if col is None:
            continue
        if v is not None and isinstance(v, str):
            if isinstance(col.type, _DT):
                v = datetime.fromisoformat(v)
            elif isinstance(col.type, _D):
                v = _date.fromisoformat(v[:10])
        kwargs[k] = v
    return Client(**kwargs)


def _client_fk_targets(table: str = "clients"):
    """Every (model, column) in the schema that foreign-keys to clients.id — discovered from
    the mapper so the merge can never silently miss a table as new ones are added. This is the
    COMPLETE set a merge must re-point before deleting a source (orphaning any of these would
    lose history on SQLite and raise an IntegrityError on Postgres). Includes the second FK on
    Invoice (payer_client_id) and the Client self-reference (payer_id).

    Portal links are left out: they are access, not history. Delete and merge revoke them, so a
    merged-away contact's old link never opens the other contact's jobs."""
    from sqlalchemy import inspect as _inspect

    import backend.models as _m
    out = []
    for name in dir(_m):
        cls = getattr(_m, name)
        if not isinstance(cls, type) or not hasattr(cls, "__tablename__") or cls is _m.ClientPortalLink:
            continue
        try:
            mapper = _inspect(cls)
        except Exception:
            continue
        for col in mapper.columns:
            if any(fk.column.table.name == table for fk in col.foreign_keys):
                out.append((cls, col.key))
    return out


# Friendly UI labels for the main categories the merge-preview dialog shows by name.
_MOVE_LABELS = {"Device.client_id": "devices", "Order.client_id": "orders",
                "Invoice.client_id": "invoices", "Payment.client_id": "payments",
                "Feedback.client_id": "feedback", "ClientLedgerEntry.client_id": "ledger"}


@router.post("/merge/preview")
async def merge_clients_preview(
    data: MergeClientsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    """Dry-run a merge: report exactly what *would* move and which blank target fields would be
    filled, without changing anything. The UI shows this before the irreversible merge runs."""
    from sqlalchemy import func as _func
    target, sources = await _resolve_merge(db, current.org_id, data)
    sids = [s.id for s in sources]

    # Count every client-linked table that will move. The six main categories keep their
    # friendly label for the dialog; everything else rolls up into "other records" so the
    # preview never understates what a merge actually touches.
    moved = {"devices": 0, "orders": 0, "invoices": 0, "payments": 0, "feedback": 0, "ledger": 0}
    other = 0
    for model, attr in _client_fk_targets():
        if model is Client:
            continue   # the self-ref payer_id is re-pointed but not "history" to surface
        n = int((await db.execute(select(_func.count()).select_from(model).where(
            getattr(model, attr).in_(sids)))).scalar() or 0)
        label = _MOVE_LABELS.get(f"{model.__name__}.{attr}")
        if label:
            moved[label] += n
        else:
            other += n
    if other:
        moved["other records"] = other

    # Simulate the fill loop (first source with a value wins, target's own value is never overwritten).
    fills, working = [], _merge_values(target)
    for s in sources:
        got = _merge_fills(working, _merge_values(s))
        working.update(got)
        fills += [{"field": f, "value": v, "from": s.name} for f, v in got.items()]

    # A supplier-linked party's balance is supplier money. For a viewer without the price-OR-finance
    # right, null each such balance; if any party is hidden the summed result is unknowable too, so
    # null it rather than leak the hidden figures through the total.
    from backend.services.redact import can_see_supplier_money
    linked = set() if await can_see_supplier_money(db, current) else \
        await _supplier_linked_ids(db, current.org_id, [target.id, *sids])

    def _bal(party):
        return None if party.id in linked else float(party.balance or 0)

    src_balance = sum(float(s.balance or 0) for s in sources)
    any_hidden = bool(linked)
    return {
        "target": {"id": target.id, "name": target.name, "balance": _bal(target)},
        "sources": [{"id": s.id, "name": s.name, "balance": _bal(s)} for s in sources],
        "moved": moved,
        "field_fills": fills,
        "result_balance": None if any_hidden else float(target.balance or 0) + src_balance,
    }


@router.post("/merge")
async def merge_clients(
    data: MergeClientsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    """Merge duplicate contacts into one — now reversible.

    Devices, orders, invoices, payments, feedback and balance entries are re-pointed at the
    target; blank target fields fill from the sources (real values are never overwritten);
    balances are summed. Before the sources are deleted we snapshot them and record exactly
    what moved into a MergeLog, so the merge can be undone (POST /clients/merge/{id}/undo).
    """
    from backend.models import MergeLog
    target, sources = await _resolve_merge(db, current.org_id, data)
    source_ids = {s.id for s in sources}

    # What the target looked like before, so undo can put it back.
    target_before = _merge_values(target)
    target_before["balance"] = float(target.balance or 0)

    fk_targets = _client_fk_targets()
    moved_counts: dict = {}
    # moved_map: { "Model.column": { record_id: original_source_id } } — enough for undo to
    # put every re-pointed row back on the exact source it came from.
    moved_map: dict = {}
    snapshots = []
    for s in sources:
        snapshots.append(_snapshot_client(s))
        for field, value in _merge_fills(_merge_values(target), _merge_values(s)).items():
            setattr(target, field, value)
        target.balance = (target.balance or 0) + (s.balance or 0)

        for model, attr in fk_targets:
            key = f"{model.__name__}.{attr}"
            rows = (await db.execute(select(model).where(getattr(model, attr) == s.id))).scalars().all()
            for r in rows:
                # Never touch a source Client row itself — it's about to be deleted.
                if model is Client and r.id in source_ids:
                    continue
                setattr(r, attr, target.id)
                moved_map.setdefault(key, {})[r.id] = s.id
                moved_counts[key] = moved_counts.get(key, 0) + 1
        from backend.services import portal_links
        from backend.services.job_customer import HISTORY_KEY, repoint_history
        for rid, ref in (await repoint_history(db, current.org_id, s.id, target.id)).items():
            moved_map.setdefault(HISTORY_KEY, {}).setdefault(rid, ref)
        await portal_links.revoke_all(db, s.id)
        await db.delete(s)

    # Guard the self-reference edge: if the target's own payer was one of the merged sources,
    # it now points at itself — clear it rather than leave a self-payer.
    if getattr(target, "payer_id", None) == target.id:
        target.payer_id = None

    # One default delivery address: the kept contact's own, else the first that came over.
    from backend.models import DeliveryAddress
    came = moved_map.get("DeliveryAddress.client_id", {})
    if came:
        defaults = (await db.execute(select(DeliveryAddress).where(
            DeliveryAddress.org_id == current.org_id, DeliveryAddress.client_id == target.id,
            DeliveryAddress.is_default == True)       # noqa: E712
            .order_by(DeliveryAddress.created_at))).scalars().all()
        for a in sorted(defaults, key=lambda a: a.id in came)[1:]:
            a.is_default = False

    log = MergeLog(org_id=current.org_id, target_id=target.id, source_snapshots=snapshots,
                   moved=moved_map, target_before=target_before, created_by_id=current.id)
    db.add(log)
    await db.commit()
    friendly = {lbl: moved_counts.get(k, 0) for k, lbl in _MOVE_LABELS.items()}
    friendly["other"] = sum(n for k, n in moved_counts.items() if k not in _MOVE_LABELS)
    return {"ok": True, "target_id": target.id, "merged": len(sources),
            "moved": friendly, "merge_log_id": log.id}


@router.post("/merge/{log_id}/undo")
async def undo_merge(
    log_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_delete_clients")),
):
    """Reverse a merge: recreate the deleted source contacts and move their records back."""
    from backend.models import MergeLog
    log = (await db.execute(select(MergeLog).where(
        MergeLog.id == log_id, MergeLog.org_id == current.org_id,
        MergeLog.entity_type.is_(None)))).scalar_one_or_none()
    if not log:
        raise HTTPException(404, "Merge not found")
    if log.undone_at:
        raise HTTPException(400, "This merge was already undone")

    # 1) Recreate each source with its original id (skip any that somehow still exist).
    for snap in (log.source_snapshots or []):
        exists = (await db.execute(select(Client).where(Client.id == snap["id"]))).scalar_one_or_none()
        if not exists:
            back = _restore_client(snap)
            await _free_number(db, back)
            db.add(back)
    await db.flush()

    # 2) Move records back to their original source — only if still sitting on the target
    #    (guards against a row that was reassigned after the merge). Keyed by "Model.column"
    #    so the exact FK (incl. Invoice.payer_client_id and Client.payer_id) is reversed.
    by_key = {f"{model.__name__}.{attr}": (model, attr) for model, attr in _client_fk_targets()}
    for key, recs in (log.moved or {}).items():
        pair = by_key.get(key)
        if not pair:
            continue
        model, attr = pair
        for rid, sid in recs.items():
            row = (await db.execute(select(model).where(model.id == rid))).scalar_one_or_none()
            if row is not None and getattr(row, attr, None) == log.target_id:
                setattr(row, attr, sid)

    from backend.services.job_customer import HISTORY_KEY, restore_history
    await restore_history(db, current.org_id, log.target_id, (log.moved or {}).get(HISTORY_KEY) or {})

    # 3) Restore the target — delta-reverse the balance (never clobber post-merge activity) and
    #    restore only the fields this merge actually filled AND that haven't been edited since.
    target = (await db.execute(select(Client).where(
        Client.id == log.target_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if target:
        before = log.target_before or {}
        restored_balance = sum(float(s.get("balance") or 0) for s in (log.source_snapshots or []))
        target.balance = (target.balance or 0) - restored_balance
        # Recompute what the merge filled (same first-source-wins logic) to know the merged value.
        working = dict(before)
        for snap in (log.source_snapshots or []):
            working.update(_merge_fills(working, snap))
        for f in _MERGE_FIELDS:
            if f not in before:
                continue          # a merge logged before campaign and medium were carried: it never filled them
            orig, merged_val = before.get(f), working.get(f)
            if merged_val != orig and getattr(target, f, None) == merged_val:
                setattr(target, f, orig)

    log.undone_at = now_utc()
    await db.commit()
    return {"ok": True, "restored": len(log.source_snapshots or [])}


class ClientExportIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=5000)


@router.get("/export/csv")
async def export_clients(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_export_clients")),
):
    """Export the contact book as CSV (respects the caller's contact scope)."""
    return await _export_rows(db, current, None)


@router.post("/export/csv")
async def export_selected_clients(
    data: ClientExportIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_export_clients")),
):
    """F17: the list's "Export selected", built here (ids in the body) so it gets the same right,
    contact scope, activity row and owner alert as the whole export. Ids of another shop or
    outside the caller's scope are left out."""
    return await _export_rows(db, current, data.ids)


async def _export_rows(db: AsyncSession, current: Employee, ids: Optional[list]):
    import csv
    import io

    from fastapi.responses import StreamingResponse

    from backend.services import scoping
    from backend.services.whole_export import logged_export
    # A client export is client details too (as in the asset export's owner columns).
    await assert_perm(db, current, CLIENT_INFO_PERM)
    role = await scoping.role_for(db, current)
    q = select(Client).where(Client.org_id == current.org_id).order_by(Client.name)
    if ids is not None:
        q = q.where(Client.id.in_(ids))
    q = scoping.scope_clients(q, role, current)
    rows = (await db.execute(q)).scalars().all()
    # Supplier-linked contacts: their balance is supplier money — blank it in the export for a viewer
    # without the price-OR-finance right. Ordinary customers export as before.
    from backend.services.redact import can_see_supplier_money
    linked = set() if await can_see_supplier_money(db, current) else \
        await _supplier_linked_ids(db, current.org_id, [c.id for c in rows])

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["name", "phone", "email", "address", "source", "balance", "notes"])
    for c in rows:
        bal = "" if c.id in linked else (c.balance or 0)
        w.writerow(safe_row([c.name, c.phone or "", c.email or "", c.address or "",
                             c.source or "", bal, c.notes or ""]))
    # F17: every client export is logged and tells the owner (the selection and the whole list)
    await logged_export(db, current, action="client.export", entity_type="client",
                        what="selected contacts" if ids is not None else "contacts",
                        counts={"clients": len(rows)})
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=clients.csv"})


# ── Build 81: calls + feedback history on the client profile ─────────────────
@router.get("/{client_id}/job-history")
async def client_job_history(
    client_id: str,
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """What to know about a customer while booking them in: how long they have come here, their past
    jobs, what is still under warranty and the watch-out note. Only jobs this person may open, and
    no money for a role that doesn't see contact info, or item prices."""
    from backend.models import Order, OrderLine
    from backend.services import scoping
    from backend.services.auth import has_perm
    from backend.services.dates import shop_today
    c = await scoping.require_pickable_client(db, current, client_id)
    if not any([await has_perm(db, current, p) for p in
                (CLIENT_INFO_PERM, "can_create_tickets", "can_create_estimates")]):
        raise HTTPException(403, "Your role can't see a customer's past jobs")
    show = await has_perm(db, current, CLIENT_INFO_PERM)
    prices = show and await has_perm(db, current, "can_view_item_prices")
    role = await scoping.role_for(db, current)
    mine = scoping.scope_orders(select(Order).where(
        Order.org_id == current.org_id, Order.client_id == c.id, Order.archived.is_not(True),
        Order.is_estimate.is_not(True)), role, current)
    n = (await db.execute(select(func.count()).select_from(mine.subquery()))).scalar_one()
    recent = (await db.execute(mine.order_by(Order.created_at.desc(), Order.id.desc()).limit(limit))).scalars().all()
    covered = (await db.execute(mine.where(Order.warranty_until >= await shop_today(db, current.org_id))
                                .order_by(Order.warranty_until.desc(), Order.id).limit(3))).scalars().all()
    ids = {o.id for o in (*recent, *covered)}
    lines: dict = {}
    for ln in (await db.execute(select(OrderLine).where(OrderLine.order_id.in_(ids))
                                .order_by(OrderLine.created_at, OrderLine.id))).scalars() if ids else []:
        if ln.kind != "refund":
            lines.setdefault(ln.order_id, []).append(ln)
    dev_ids = {o.device_id for o in (*recent, *covered) if o.device_id}
    devs = {d.id: d for d in (await db.execute(select(Device).where(
        Device.id.in_(dev_ids)).options(*_DEVICE_LIGHT))).scalars()} if dev_ids else {}

    def what(o, warranted=False):
        """The job in a few words: the work done, else what the customer came in with."""
        ls = lines.get(o.id, [])
        if warranted:
            ls = sorted(ls, key=lambda x: -(x.warranty_days or 0))
        else:
            ls = sorted(ls, key=lambda x: x.line_type != "labour")
        return (ls[0].description if ls else None) or (o.complaint or "").strip()[:80] or None

    def item(o):
        d = devs.get(o.device_id)
        return (" ".join(x for x in (d.brand, d.model) if x) or d.asset_type) if d else None
    return {
        "id": c.id, "name": c.name, "since": c.created_at.isoformat() if c.created_at else None,
        "jobs": n, "watch_out": c.watch_out,
        "balance": float(c.balance or 0) if show and not c.is_supplier else None,
        "warranties": [{"order_id": o.id, "order_number": o.order_number, "until": o.warranty_until.isoformat(),
                        "device_id": o.device_id, "item": item(o), "what": what(o, True)} for o in covered],
        "past_jobs": [{"id": o.id, "order_number": o.order_number, "status": o.status, "what": what(o), "item": item(o),
                       "total": float(o.total or 0) if prices else None,
                       "created_at": o.created_at.isoformat() if o.created_at else None} for o in recent]}


@router.get("/{client_id}/calls")
async def client_calls(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm(CLIENT_INFO_PERM)),   # the customer's numbers
):
    from backend.models import Call
    await get_owned_or_404(db, Client, client_id, current.org_id, "client")
    rows = (await db.execute(select(Call).where(
        Call.org_id == current.org_id, Call.client_id == client_id)
        .order_by(Call.id.desc()).limit(100))).scalars().all()
    from backend.routers.comms import safe_recording_url as _safe_rec
    return {"items": [{
        "id": c.id, "direction": c.direction, "provider": c.provider,
        "from_number": c.from_number, "to_number": c.to_number,
        "duration_s": getattr(c, "duration_s", None),
        "recording_url": _safe_rec(getattr(c, "recording_url", None)),   # B9
        "created_at": c.created_at.isoformat() if getattr(c, "created_at", None) else None,
    } for c in rows]}


@router.get("/{client_id}/feedback")
async def client_feedback(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import Feedback
    await get_owned_or_404(db, Client, client_id, current.org_id, "client")
    rows = (await db.execute(select(Feedback).where(
        Feedback.org_id == current.org_id, Feedback.client_id == client_id)
        .order_by(Feedback.created_at.desc()).limit(50))).scalars().all()
    return {"items": [{
        "id": f.id, "order_id": f.order_id, "system": f.system, "rating": f.rating,
        "comment": f.comment,
        "submitted_at": f.submitted_at.isoformat() if f.submitted_at else None,
    } for f in rows]}


# ── Build 116: contact balance ledger — advance / payout / adjustment ─────────
@router.get("/{client_id}/balance")
async def client_balance(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm(CLIENT_INFO_PERM)),   # hidden on the contact too
):
    from backend.models import ClientLedgerEntry
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Contact not found")
    # A supplier-linked contact's balance and ledger are supplier money (price OR finance). A viewer
    # with neither right keeps the contact page but sees no balance and no entries here.
    from backend.services.redact import can_see_supplier_money
    if not await can_see_supplier_money(db, current) and \
            await _supplier_linked_ids(db, current.org_id, [client_id]):
        from backend.services import currency as _cur
        cur = (await _cur.rate_for_code(db, current.org_id, c.currency_code) if c.currency_code
               else await _cur.resolve_for_client(db, current.org_id, None))
        return {"balance": None, "currency": cur, "entries": []}
    rows = (await db.execute(select(ClientLedgerEntry).where(
        ClientLedgerEntry.client_id == client_id)
        .order_by(ClientLedgerEntry.created_at.desc()).limit(200))).scalars().all()
    # Build 122: include the client's display currency so balances can show converted.
    from backend.services import currency as _cur
    cur = (await _cur.rate_for_code(db, current.org_id, c.currency_code) if c.currency_code
           else await _cur.resolve_for_client(db, current.org_id, None))   # the org's own currency
    return {"balance": float(c.balance or 0),
            "currency": cur,
            "entries": [{"id": e.id, "entry_type": e.entry_type, "amount": float(e.amount),
                         "note": e.note, "ref_type": e.ref_type, "ref_id": e.ref_id,
                         "created_at": e.created_at.isoformat()} for e in rows]}


_KIND_WORDS = {"advance": "advance payment", "payout": "payout", "adjustment": "balance adjustment"}


class BalanceMoveIn(BaseModel):
    kind: str                          # advance | payout | adjustment
    amount: float
    note: Optional[str] = None
    account_id: Optional[str] = None   # 144av: cashbox for advance (cash in) / payout (cash out)

    @field_validator("amount")
    @classmethod
    def _amount(cls, v):
        from backend.services.money import check_money
        v = q2(check_money(v, allow_negative=True))
        if not v:
            raise ValueError("Enter an amount")
        return v


async def _assert_payout(db: AsyncSession, current: Employee, client: Client, amount: float,
                         account_id: Optional[str]) -> None:
    """B-02: money goes back to a customer only with the refund right for that cashbox, from an open
    drawer, and never beyond the credit they have free (a deposit on an open job isn't free) and the
    money the shop received: credit added by hand with no cashbox can only be spent here. The till
    may go below zero only for a role that manages the accounts, as for supplier payments."""
    from backend.models import Account
    from backend.routers.cash import assert_account_action
    from backend.services import refunds, scoping
    from backend.services.auth import has_perm
    from backend.services.ledger import available_credit, hand_credit
    from backend.services.money import add_to_column
    if not account_id:
        raise HTTPException(400, "Pick the cashbox the money comes out of.")
    acc = (await db.execute(select(Account).where(
        Account.id == account_id, Account.org_id == current.org_id))).scalar_one_or_none()
    if acc is None:
        raise HTTPException(404, "Cashbox not found")
    scoping.assert_account_allowed(db, acc.id)
    assert_account_action(acc, "expense")
    await refunds.assert_refund_right(db, current, acc)
    await refunds.require_drawer(db, current.org_id, acc, None)
    await add_to_column(db, acc, "balance", 0)
    # Adding 0 takes the row lock (Account, then Client), so payouts at once are checked in turn.
    await add_to_column(db, client, "balance", 0)
    credit = await available_credit(db, current.org_id, client.id)
    if amount > credit + 0.005:
        raise HTTPException(400, f"This customer has {group_amount(credit)} of credit to pay out. "
                                 "Deposits on open jobs are refunded from the job.")
    can_go = q2(max(0.0, credit - (await hand_credit(db, current.org_id, client.id))[0]))
    if amount > can_go + 0.005:
        raise HTTPException(400, f"Only {group_amount(can_go)} of this customer's {group_amount(credit)} credit "
                                 "can be paid out. The rest was added without money coming in, so it can only "
                                 "be spent in the shop.")
    if q2(float(acc.balance or 0) - amount) < 0 \
            and not await has_perm(db, current, "can_manage_accounts"):
        raise HTTPException(409, f"“{acc.name}” holds only {group_amount(float(acc.balance or 0))}; "
                                 f"paying {group_amount(amount)} would take it below zero. "
                                 "Add funds first, or ask someone who manages the accounts.")


@router.post("/{client_id}/balance", status_code=201)
async def move_balance(
    client_id: str, data: BalanceMoveIn, request: Request,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_make_client_payments")),
):
    """Post an advance, payout or manual adjustment against a contact's balance. Re-review N9
    (FIN-01 pattern): a retry with the same Idempotency-Key gets the first answer back; without a
    key, the same movement again within a few seconds is refused as a double click."""
    from backend.routers.cash import _keyed
    from backend.services.idempotency import run_once
    from backend.services.redact import can_see_supplier_money
    res = await run_once(db, current.org_id, request, "clients.balance", {"client_id": client_id, "body": data},
                         lambda: _move_balance(client_id, data, db, current, keyed=_keyed(request)))
    # The returned balance is supplier money for a supplier-linked contact. Null it for a viewer
    # without the price-OR-finance right — here, so an idempotent replay of a stored result is gated
    # by the caller's rights too, not by who first recorded the movement.
    if res.get("balance") is not None and await _supplier_linked_ids(db, current.org_id, [client_id]) \
            and not await can_see_supplier_money(db, current):
        res = {**res, "balance": None}
    return res


async def _move_balance(client_id: str, data: BalanceMoveIn, db: AsyncSession, current: Employee, *,
                        keyed: bool):
    """Post an advance, payout or manual adjustment against a contact's balance.

    Convention: a positive balance means the client owes us. An *advance* (client pays in)
    reduces what they owe (negative movement); a *payout* (we return funds) increases it
    back (positive). An *adjustment* is signed by the caller. The running balance is
    updated atomically alongside the ledger row so the two never disagree.
    """
    from backend.models import ClientLedgerEntry
    from backend.services.ledger import CASHBOX, NO_CASH
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Contact not found")
    if data.kind not in ("advance", "payout", "adjustment"):
        raise HTTPException(422, "kind must be advance|payout|adjustment")
    amt = abs(data.amount)
    if data.kind == "advance":
        signed = -amt
    elif data.kind == "payout":
        signed = amt
    else:
        signed = data.amount               # adjustment keeps the caller's sign
    if data.kind == "payout":
        await _assert_payout(db, current, c, amt, data.account_id)
    moves_cash = bool(data.account_id) and data.kind in ("advance", "payout")
    entry = ClientLedgerEntry(org_id=current.org_id, client_id=client_id,
                              entry_type=data.kind, amount=signed, note=data.note,
                              ref_type=CASHBOX if moves_cash else NO_CASH,
                              ref_id=data.account_id if moves_cash else None,
                              created_by_id=current.id)
    db.add(entry)
    # 144av: an advance (client pays cash in) and a payout (we return cash) physically move the
    # drawer, so mirror them into the cashbox. An adjustment is a book correction → no cash moves.
    if moves_cash:
        from backend.routers.cash import post_transaction
        delta = amt if data.kind == "advance" else -amt   # advance → + into account; payout → −
        await post_transaction(db, current.org_id, data.account_id,
                               "income" if data.kind == "advance" else "expense", delta,
                               comment=f"Customer {data.kind}", ref_type="client", ref_id=client_id,
                               employee_id=current.id)
    # Atomic UPDATE like post_contact_ledger (and after the cashbox, keeping the Account → Client
    # lock order): `c.balance = c.balance + signed` lost concurrent movements and left the
    # balance disagreeing with its own ledger.
    from backend.services.money import add_to_column
    await add_to_column(db, c, "balance", signed)
    if not keyed:
        # The contact row is locked now (the atomic UPDATE above, the last lock taken), so a second
        # identical request waits here and then sees the first one's ledger row.
        from datetime import timedelta

        from backend.routers.cash import _DOUBLE_CLICK_S
        from backend.services.dates import now_utc
        hit = (await db.execute(select(ClientLedgerEntry.id).where(
            ClientLedgerEntry.org_id == current.org_id, ClientLedgerEntry.client_id == client_id,
            ClientLedgerEntry.entry_type == data.kind, ClientLedgerEntry.amount == signed,
            ClientLedgerEntry.id != entry.id,
            ClientLedgerEntry.ref_type.is_(None) | ClientLedgerEntry.ref_type.in_((CASHBOX, NO_CASH)),
            ClientLedgerEntry.created_at >= now_utc() - timedelta(seconds=_DOUBLE_CLICK_S)).limit(1))).first()
        if hit:
            await db.rollback()
            raise HTTPException(409, f"This {_KIND_WORDS.get(data.kind, data.kind)} of {group_amount(amt)} was just recorded. If it's needed twice, "
                                     "record it again in a moment.")
    await db.commit()
    return {"id": entry.id, "balance": float(c.balance)}


@router.get("/{client_id}/payments")
async def client_payments(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_finance")),   # money, not contact info
):
    """Build 124 — the contact's Payments tab: every payment, prepayment and refund
    recorded against them, newest first, each linked back to its source order. Reads the
    Payment table directly, so the history is complete (no dependence on the ledger)."""
    from backend.models import Order, Payment
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Contact not found")
    rows = (await db.execute(select(Payment).where(Payment.client_id == client_id,
                                                  Payment.org_id == current.org_id)
            .order_by(Payment.paid_at.desc()).limit(200))).scalars().all()
    from backend.services.batching import names_by_id
    onum = await names_by_id(db, Order.id, Order.order_number, [p.order_id for p in rows],
                             org_col=Order.org_id, org_id=current.org_id)
    return {"items": [{
        "id": p.id, "kind": p.kind, "method": p.method, "amount": float(p.amount or 0),
        "order_id": p.order_id, "order_number": onum.get(p.order_id),
        "reference": p.reference, "paid_at": p.paid_at.isoformat() if p.paid_at else None,
    } for p in rows]}


@router.get("/{client_id}/communication")
async def client_communication(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_chats")),
):
    """Build 126 — the contact's Communication tab: every message exchanged with them
    across all channels (whatsapp/sms/email/social/call), newest first, plus who sent
    each outbound message.

    F14: it is the client's chats, so it needs "See customer chats" and the contact must be in
    the caller's scope (checked here as well as by the router guard)."""
    from backend.models import Employee as Emp
    from backend.models import InboxMessage, InboxThread
    from backend.services import scoping
    await scoping.require_client(db, current, client_id)
    threads = (await db.execute(select(InboxThread).where(
        InboxThread.org_id == current.org_id, InboxThread.client_id == client_id))).scalars().all()
    tmap = {t.id: t for t in threads}
    msgs = []
    if tmap:
        msgs = (await db.execute(select(InboxMessage).where(
            InboxMessage.thread_id.in_(list(tmap.keys())))
            .order_by(InboxMessage.created_at.desc()).limit(200))).scalars().all()
    from backend.services.batching import names_by_id
    names = await names_by_id(db, Emp.id, Emp.name, [m.author_id for m in msgs],
                              org_col=Emp.org_id, org_id=current.org_id)
    items = [{
        "id": m.id, "channel": tmap[m.thread_id].channel if m.thread_id in tmap else None,
        "direction": m.direction, "body": m.body,
        "author": names.get(m.author_id), "delivered": m.delivered,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    } for m in msgs]
    # C4: conversations from Chats (texts, WhatsApp, Meta, inbound email) belong here too.
    from backend.models import ChatMessage, ChatThread
    from backend.services.chat_status import UNDELIVERED
    chats = dict((await db.execute(select(ChatThread.id, ChatThread.channel).where(
        ChatThread.org_id == current.org_id, ChatThread.client_id == client_id))).all())
    if chats:
        cmsgs = (await db.execute(select(ChatMessage).where(
            ChatMessage.thread_id.in_(list(chats)), ChatMessage.status != "system",
            ChatMessage.kind == "message")   # P2-11: team notes are not customer communication
            .order_by(ChatMessage.created_at.desc()).limit(200))).scalars().all()
        names.update(await names_by_id(db, Emp.id, Emp.name,
                                       {m.author_id for m in cmsgs if m.author_id} - set(names),
                                       org_col=Emp.org_id, org_id=current.org_id))
        items += [{"id": m.id, "channel": chats.get(m.thread_id),
                   "direction": "inbound" if m.direction == "in" else "outbound", "body": m.body,
                   "author": names.get(m.author_id), "delivered": m.status not in UNDELIVERED,
                   "created_at": m.created_at.isoformat() if m.created_at else None} for m in cmsgs]
        items = sorted(items, key=lambda i: i["created_at"] or "", reverse=True)[:200]
    return {"items": items}


class MessageIn(BaseModel):
    channel: str = "email"          # email|sms|whatsapp|facebook|instagram|call
    body: str


@router.post("/{client_id}/communication", status_code=201)
async def send_client_message(
    client_id: str, data: MessageIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Log an outbound message to the contact, reusing an open thread on that channel or
    opening one. Delivery via the external provider is stubbed at the transport boundary
    (like the other channels); the message is recorded so the history is complete."""
    from backend.models import InboxMessage, InboxThread
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Contact not found")
    if not (data.body or "").strip():
        raise HTTPException(422, "Message body is required")
    valid = ("email", "sms", "whatsapp", "facebook", "instagram", "call")
    if data.channel not in valid:
        raise HTTPException(422, f"channel must be one of {list(valid)}")
    thread = (await db.execute(select(InboxThread).where(
        InboxThread.org_id == current.org_id, InboxThread.client_id == client_id,
        InboxThread.channel == data.channel).order_by(InboxThread.last_message_at.desc()))).scalars().first()
    if not thread:
        thread = InboxThread(org_id=current.org_id, channel=data.channel, client_id=client_id,
                             handle=(c.email if data.channel == "email" else c.phone),
                             status="open", unread=False, last_message_at=now_utc())
        db.add(thread)
        await db.flush()
    msg = InboxMessage(org_id=current.org_id, thread_id=thread.id, direction="outbound",
                       body=data.body.strip(), author_id=current.id, delivered=True)
    db.add(msg)
    thread.last_message_at = now_utc()
    await db.commit()
    return {"id": msg.id, "thread_id": thread.id, "channel": data.channel}


@router.post("/{client_id}/communication/suggest")
async def suggest_client_reply(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_reply_customer")),
):
    """Build 143 (Phase 8) — AI-drafted reply for the contact. Uses the last inbound
    message as context; degrades to a deterministic stub when no model is configured. The
    draft is returned for review — it is never auto-sent (staff must press Send)."""
    from backend.models import InboxMessage, InboxThread
    from backend.services import ai
    c = (await db.execute(select(Client).where(
        Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if not c:
        raise HTTPException(404, "Contact not found")
    tids = [t for (t,) in (await db.execute(select(InboxThread.id).where(
        InboxThread.org_id == current.org_id, InboxThread.client_id == client_id))).all()]
    last_in = None
    if tids:
        last_in = (await db.execute(select(InboxMessage).where(
            InboxMessage.thread_id.in_(tids), InboxMessage.direction == "inbound")
            .order_by(InboxMessage.created_at.desc()))).scalars().first()
    customer_message = (last_in.body if last_in else "") or "Hi, checking in on my repair."
    await ai.enforce_quota(current)
    out = await ai.suggest_reply(customer_message=customer_message,
                                 context=f"Customer {c.name}")
    return {"provider": out.get("provider", "stub"), "reply": out.get("reply", ""),
            "ai_drafted": True}


# ── Build 143: reusable message templates (Phase 4) ──
class MessageTemplateIn(BaseModel):
    name: str
    channel: str = "any"
    body: str


@router.get("/message-templates/all")
async def list_message_templates(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import MessageTemplate
    rows = (await db.execute(select(MessageTemplate).where(
        MessageTemplate.org_id == current.org_id).order_by(MessageTemplate.name))).scalars().all()
    return {"items": [{"id": t.id, "name": t.name, "channel": t.channel, "body": t.body} for t in rows]}


@router.post("/message-templates/all", status_code=201)
async def create_message_template(
    data: MessageTemplateIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import MessageTemplate
    if not data.name.strip() or not data.body.strip():
        raise HTTPException(422, "name and body are required")
    t = MessageTemplate(org_id=current.org_id, name=data.name.strip(),
                        channel=data.channel or "any", body=data.body)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return {"id": t.id, "name": t.name, "channel": t.channel, "body": t.body}


@router.delete("/message-templates/all/{template_id}")
async def delete_message_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import MessageTemplate
    t = (await db.execute(select(MessageTemplate).where(
        MessageTemplate.id == template_id, MessageTemplate.org_id == current.org_id))).scalar_one_or_none()
    if t:
        await db.delete(t)
        await db.commit()
    return {"ok": True}
