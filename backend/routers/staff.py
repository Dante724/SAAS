import asyncio
import re
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, Role
from backend.services import audit
from backend.services import multi_asset as _ma
from backend.services.auth import (
    get_current_employee,
    hash_password,
    is_old_default_password,
    norm_email,
    require_perm,
)
from backend.services.dates import now_utc
from backend.services.money import Pct  # NUMERIC input bounds (N3)

router = APIRouter(prefix="/api/staff", tags=["staff"])


def _parse_date(s: Optional[str]):
    """Parse a 'YYYY-MM-DD' string into a date; empty/invalid -> None."""
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


class EmployeeIn(BaseModel):
    name: str
    email: str
    # No default: an omitted password means "email them a link to set their own".
    password: Optional[str] = None
    phone: Optional[str] = None
    role_id: Optional[str] = None
    location_id: Optional[str] = None
    wage_type: str = "fixed"
    wage_value: float = 0.0
    commission_labour: Pct = 0.0
    commission_parts: Pct = 0.0
    weekly_hours: Optional[float] = None
    hourly_basis: Optional[str] = None    # labour|attendance (null = labour)
    track_job_hours: bool = True          # show the work-order labour timer
    track_attendance: bool = True         # show the shop clock-in / clock-out
    clock_job_switch: Optional[Literal["pause", "several", "ask"]] = None   # null = the shop's setting
    # build 144k: general-info fields
    position: Optional[str] = None        # job title
    hired_at: Optional[str] = None        # YYYY-MM-DD
    tax_id: Optional[str] = None          # Employee ITN
    public_name: Optional[str] = None     # name on public documents
    note: Optional[str] = None

class EmployeeUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    current_password: Optional[str] = None   # required to change your OWN email
    phone: Optional[str] = None
    role_id: Optional[str] = None
    location_id: Optional[str] = None
    wage_type: Optional[str] = None
    wage_value: Optional[float] = None
    commission_labour: Optional[Pct] = None
    commission_parts: Optional[Pct] = None
    weekly_hours: Optional[float] = None
    hourly_basis: Optional[str] = None
    track_job_hours: Optional[bool] = None
    track_attendance: Optional[bool] = None
    clock_job_switch: Optional[Literal["pause", "several", "ask"]] = None
    position: Optional[str] = None
    hired_at: Optional[str] = None
    tax_id: Optional[str] = None
    public_name: Optional[str] = None
    note: Optional[str] = None
    skills: Optional[list[str]] = None
    active: Optional[bool] = None

class PasswordReset(BaseModel):
    password: str
    current_password: Optional[str] = None   # required to change your OWN password

class RoleIn(BaseModel):
    name: str
    permissions: dict = {}
    template: Optional[str] = None   # start from a template, as in the role editor (QA wave 3)
    # Build 83 — record-level access conditions
    contact_scope: str = "all"       # all|own
    order_scope: str = "all"         # all|own
    warehouse_scope: str = "all"     # all|selected
    warehouse_ids: list[str] = []
    payroll_visibility_days: Optional[int] = None


@router.get("/photos")
async def team_photos(db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(get_current_employee)):
    """ph01: {employee_id: small square photo as a data URL} for this shop, for the person circles.
    Everyone signed in to the shop sees teammates' faces, as in Orderry; another shop never does."""
    from backend.services import team_photos as tp
    return await tp.shop_photos(db, current.org_id)


@router.get("/employees")
async def list_employees(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    result = await db.execute(
        select(Employee).where(Employee.org_id == current.org_id, Employee.active == True)  # noqa: E712
    )
    employees = result.scalars().all()
    from backend.services.auth import has_perm
    # Pay and tax ids are payroll data: only roles allowed to view payroll see colleagues' values.
    see_pay = await has_perm(db, current, "can_view_payroll")
    see_own = see_pay or await has_perm(db, current, "can_view_own_compensation")
    # Everyone needs the team's names (assignee pickers, schedules); their email, phone, the
    # manager's note and HR details (hours, hire date, time tracking) are for whoever manages staff
    # (a technician read them all — QA 31 Oct 2026, wave 3).
    see_contact = await has_perm(db, current, "can_manage_employees")
    from backend.services.payroll_views import in_scope, payroll_scope_ids
    scope = await payroll_scope_ids(db, current)   # E3: colleagues' pay only inside the payroll scope
    listed = await _picker_lists(db, current.org_id, employees)

    def pay(e, v):
        if e.id == current.id:
            return v if see_own else None
        return v if (see_pay and in_scope(scope, e.id)) else None
    def contact(e, v):
        return v if (see_contact or e.id == current.id) else None
    def hr(e, v):        # payroll works from hours and time tracking too
        return v if (see_contact or see_pay or e.id == current.id) else None
    return [{"id": e.id, "name": e.name, "email": contact(e, e.email),
             "phone": contact(e, e.phone), "wage_type": pay(e, e.wage_type), "wage_value": pay(e, e.wage_value),
             "commission_labour": pay(e, e.commission_labour), "commission_parts": pay(e, e.commission_parts),
             "weekly_hours": hr(e, e.weekly_hours), "hourly_basis": hr(e, e.hourly_basis or "labour"),
             "track_job_hours": hr(e, e.track_job_hours), "track_attendance": hr(e, e.track_attendance),
             "clock_job_switch": hr(e, e.clock_job_switch),
             "position": e.position,
             "hired_at": hr(e, e.hired_at.isoformat() if e.hired_at else None),
             "tax_id": pay(e, e.tax_id), "public_name": e.public_name, "note": contact(e, e.note),
             "skills": e.skills or [],
             "location_id": e.location_id, "role_id": e.role_id, "active": e.active,
             # whether their role shows them in the work order's Managers / Assignee pickers
             "in_managers": listed[e.id][0], "in_assignees": listed[e.id][1]} for e in employees]


async def _picker_lists(db, org_id, employees) -> dict:
    """{employee_id: (in Managers list, in Assignee list)} from each person's role."""
    from backend.models import Organisation, Role
    from backend.services.permissions import role_allows
    owner_id = (await db.execute(select(Organisation.owner_id).where(Organisation.id == org_id))).scalar_one_or_none()
    role_ids = {e.role_id for e in employees if e.role_id}
    roles = {r.id: r for r in (await db.execute(select(Role).where(Role.id.in_(role_ids)))).scalars().all()} if role_ids else {}
    out = {}
    for e in employees:
        if not e.role_id or e.id == owner_id:
            out[e.id] = (True, True)
        else:
            r = roles.get(e.role_id)
            out[e.id] = (bool(r) and role_allows(r, "display_in_managers"),
                         bool(r) and role_allows(r, "display_in_assignees"))
    return out

PAY_FIELDS = ("wage_type", "wage_value", "commission_labour", "commission_parts", "tax_id")
# Compensation edits are audited with their old and new values.
WAGE_AUDIT_FIELDS = ("wage_type", "wage_value", "hourly_basis", "weekly_hours",
                     "commission_labour", "commission_parts")


# ── Privilege guards ──────────────────────────────────────────────
# require_perm is default-allow, so a role's access is "everything except what it denies"
# (permissions set to False). No role, and the owner's {"all": "write"} role, deny nothing.
# An actor may only assign a role, or act on a teammate, whose denied set includes
# everything the actor is denied — i.e. never hand out or take over more access than they have.

async def _denied_for_role(db: AsyncSession, org_id: str, role_id: Optional[str]) -> set:
    # No role grants nothing through has_perm, but a few older checks still read "no role" as
    # the owner (record scope, POS overrides), so handing it out stays an owner-only action.
    if not role_id:
        return set()
    role = (await db.execute(select(Role).where(Role.id == role_id, Role.org_id == org_id))).scalar_one_or_none()
    if not role:
        raise HTTPException(400, "Unknown role")
    from backend.services.permissions import ALL_CODES, role_allows
    return {c for c in ALL_CODES if not role_allows(role, c)}


async def _my_denied(db: AsyncSession, current: Employee) -> set:
    """What the (non-owner) editor's own role denies. Having no role isn't the owner (launch
    B10): it denies everything, so a roleless invitee can't hand out or edit any access."""
    if not current.role_id:
        from backend.services.permissions import ALL_CODES
        return set(ALL_CODES)
    return await _denied_for_role(db, current.org_id, current.role_id)


async def _assert_can_assign_role(db: AsyncSession, current: Employee, role_id: Optional[str]) -> None:
    owner = await _is_owner(db, current)
    # "No role" means no limits at all: every permission and no location, record or payroll scope.
    # Only the owner can hand that out — a manager whose role has every permission but is scoped
    # to some locations or their own records used to pass the permission comparison below and
    # widen themselves (audit 2026-10-29, H4).
    if not role_id and not owner:
        raise HTTPException(403, "Only the shop owner can give someone unlimited access. Pick a role instead.")
    mine = set() if owner else await _my_denied(db, current)
    theirs = await _denied_for_role(db, current.org_id, role_id)
    if not mine <= theirs:
        raise HTTPException(403, "You can't assign a role with more access than your own")
    # Permissions alone aren't the whole story: a role also limits which locations, orders,
    # contacts, warehouses, cashboxes and statuses its holders see. Never hand out wider data
    # scope than you have.
    if role_id and not owner:
        await _assert_scope_covers(db, current, role_id)


async def _assert_scope_covers(db: AsyncSession, current: Employee, target_role_id: Optional[str]) -> None:
    """The (non-owner) actor's role must cover the target role's data scope: locations, record
    scope, warehouses, cashboxes, hidden statuses and payroll. No target role, or a dangling one,
    reads as unlimited (the safe direction). An actor with no role has no limits to stay within."""
    if not current.role_id:
        return
    from backend.routers.rbac import PAYROLL_ACCESS, _assert_scope_not_wider
    from backend.services.permissions import role_allows
    editor = (await db.execute(select(Role).where(
        Role.id == current.role_id, Role.org_id == current.org_id))).scalar_one_or_none()
    if editor is None:
        raise HTTPException(403, "Your role is missing; ask the owner")
    target = (await db.execute(select(Role).where(
        Role.id == target_role_id, Role.org_id == current.org_id))).scalar_one_or_none() if target_role_id else None
    grants_payroll = target is None or any(role_allows(target, c) for c in PAYROLL_ACCESS)
    _assert_scope_not_wider(editor, _ScopeView(target), grants_payroll=grants_payroll)


class _ScopeView:
    """A role's data-scope fields in the shape rbac._assert_scope_not_wider reads. None (no role)
    is the unlimited view."""
    def __init__(self, role: Optional[Role]):
        from backend.routers.rbac import _id_list
        for f in ("order_scope", "contact_scope", "warehouse_scope", "location_scope", "payroll_scope"):
            setattr(self, f, (getattr(role, f, None) or "all") if role is not None else "all")
        self.payroll_employee_ids = _id_list(getattr(role, "payroll_employee_ids", None))
        self.location_ids = _id_list(getattr(role, "location_ids", None))
        # "selected" with no locations picked was read as "every location" by some screens (the
        # role editor refuses to save it, rbac._check_locations). An old row like that counts as
        # all locations here, so a location-limited manager can't hand it out or manage its holders.
        if self.location_scope == "selected" and not self.location_ids:
            self.location_scope = "all"
        self.warehouse_ids = _id_list(getattr(role, "warehouse_ids", None))
        self.account_ids = _id_list(getattr(role, "account_ids", None))      # [] = every cashbox
        self.hidden_status_keys = _id_list(getattr(role, "hidden_status_keys", None))
        # rp01: None = every report / price level (and no role reads as unlimited, the safe way)
        self.report_keys = getattr(role, "report_keys", None) if role is not None else None
        self.price_type_ids = getattr(role, "price_type_ids", None) if role is not None else None


async def _is_owner(db: AsyncSession, emp: Employee) -> bool:
    from backend.services.auth import is_shop_owner
    return await is_shop_owner(db, emp)


async def _assert_current_password(db: AsyncSession, current: Employee, password: Optional[str]) -> None:
    if not password:
        raise HTTPException(403, "Enter your current password to change this")
    # PR B (finding M2): lockout-aware, shared with sign-in failures (services/lockout).
    from backend.services.lockout import recheck_password
    await recheck_password(db, current, password)


async def _assert_not_deactivating_owner(db: AsyncSession, emp: Employee) -> None:
    """H-43: the shop owner's account is the one guaranteed to hold every permission and to be able
    to switch teammates back on. Deactivating it (even the owner doing it to themselves, over the
    API) can lock the whole shop out with no way back, so it is refused — transfer ownership first."""
    if await _is_owner(db, emp):
        raise HTTPException(409, "You can't switch off the shop owner's account — the shop would be "
                                 "locked out. Transfer ownership to someone else first.")


async def _assert_can_manage(db: AsyncSession, current: Employee, emp: Employee) -> None:
    if emp.id == current.id:
        return
    # The shop owner's account (password, 2-step, email, role, access) is theirs alone:
    # an equally-privileged teammate must not be able to take it over.
    if await _is_owner(db, emp):
        raise HTTPException(403, "Only the shop owner can change the owner's account")
    owner = await _is_owner(db, current)
    mine = set() if owner else await _denied_for_role(db, current.org_id, current.role_id)
    try:
        theirs = await _denied_for_role(db, current.org_id, emp.role_id)
    except HTTPException:
        theirs = set()   # dangling role → treat as full access (the safe direction)
    if not mine <= theirs:
        raise HTTPException(403, "You can't change an account with more access than your own")
    # SEC-02 (final review): permissions alone aren't the whole story. A manager limited to some
    # locations, their own records, some cashboxes or warehouses must not set the password, 2FA
    # or email of a teammate who sees more, then sign in as them.
    if not owner:
        try:
            await _assert_scope_covers(db, current, emp.role_id)
        except HTTPException as e:
            if e.status_code != 403:
                raise
            raise HTTPException(403, "You can't change an account with wider access than your own") from None


@router.post("/employees", status_code=201)
async def create_employee(
    data: EmployeeIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_employees")),
):
    import secrets

    data.email = norm_email(data.email)
    # skip_tenant_filter: sign-in emails are unique across every shop (one email = one login).
    existing = await db.execute(select(Employee.id).where(func.lower(Employee.email) == data.email)
                                .execution_options(skip_tenant_filter=True))
    if existing.scalar_one_or_none():
        raise HTTPException(400, "Email already in use")
    if data.password is not None and len(data.password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters")
    if is_old_default_password(data.password):
        raise HTTPException(400, "Choose a different password")
    await _assert_can_assign_role(db, current, data.role_id)
    from backend.services.billing import assert_can_add
    await assert_can_add(db, current.org_id, "team_members")
    if not data.password:
        await _teammate_email_slot(current.org_id)   # the welcome e-mail goes to any address typed
    from backend.services.auth import has_perm
    from backend.services.payroll_views import payroll_scope_ids
    # A role limited to some people's payroll (E3) can't set a newcomer's pay: they're outside it.
    if not await has_perm(db, current, "can_view_payroll") or await payroll_scope_ids(db, current) is not None:
        defaults = EmployeeIn.model_fields
        for k in PAY_FIELDS:
            if k in defaults:
                setattr(data, k, defaults[k].default)
    emp = Employee(
        org_id=current.org_id,
        name=data.name, email=data.email,
        # Without a password, store a random one nobody knows; the welcome email lets
        # the teammate choose their own.
        password_hash=await asyncio.to_thread(hash_password, data.password or secrets.token_urlsafe(32)),
        phone=data.phone, role_id=data.role_id,
        location_id=data.location_id,
        wage_type=data.wage_type, wage_value=data.wage_value,
        commission_labour=data.commission_labour, commission_parts=data.commission_parts,
        weekly_hours=data.weekly_hours,
        hourly_basis=data.hourly_basis if data.hourly_basis in ("labour", "attendance") else "labour",
        track_job_hours=data.track_job_hours, track_attendance=data.track_attendance,
        clock_job_switch=data.clock_job_switch,
        position=data.position, tax_id=data.tax_id, public_name=data.public_name,
        note=data.note, hired_at=_parse_date(data.hired_at),
    )
    db.add(emp)
    await db.flush()
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.create",
                       entity_type="employee", entity_id=emp.id,
                       diff={"email": emp.email, "role_id": emp.role_id,
                             **{k: getattr(emp, k) for k in WAGE_AUDIT_FIELDS}})
    await db.commit()
    await db.refresh(emp)
    invite_sent = False
    if not data.password:
        await _send_set_password_email(db, emp, current.org_id)
        invite_sent = True
    out = {"id": emp.id, "name": emp.name, "invite_sent": invite_sent}
    from backend.services.billing import sync_seats
    await sync_seats(db, current.org_id)   # Shop and Pro bill members beyond the included ones as seats
    return out


MIN_PASSWORD_LEN = 8
SET_PASSWORD_TTL_MIN = 60 * 24 * 7   # same 7 days as teammate invites
# M17: the three e-mails a shop can send to any address it types (invite, set-password, send-reset)
# share one per-shop budget, so a shop can't use Tekly's sender as a relay. The subject line is
# fixed and the shop's name appears only in the body, capped, so it can't carry a pitch or a link.
TEAMMATE_EMAILS_PER_DAY = 20
SHOP_NAME_IN_EMAIL_MAX = 80


async def _teammate_email_slot(org_id: str) -> None:
    from backend.services.ratelimit import aenforce
    await aenforce("invite", org_id, TEAMMATE_EMAILS_PER_DAY, 86400)


def _shop_name(org) -> str:
    name = " ".join((getattr(org, "name", None) or "").split())
    return name[:SHOP_NAME_IN_EMAIL_MAX] or "your team"


async def _send_set_password_email(db: AsyncSession, emp: Employee, org_id: str) -> None:
    """Email a new teammate a single-use link to choose their password (reuses the
    password-reset token + /reset-password page, with an invite-length expiry)."""
    from backend.models import Organisation
    from backend.routers.auth import _link
    from backend.services import tokens as _tok
    from backend.services.notifications import send_direct_email
    raw = await _tok.issue(db, employee_id=emp.id, kind="reset", ttl_min=SET_PASSWORD_TTL_MIN)
    await db.commit()
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    url = _link(f"/reset-password?token={raw}")
    await send_direct_email(
        emp.email, "You've been added to your team on Teckli",
        f"Hi {emp.name},\n\nAn account has been created for you at {_shop_name(org)}. "
        f"Choose your password here:\n\n{url}\n\n"
        f"The link expires in 7 days and can be used once.")


@router.patch("/employees/{emp_id}")
async def update_employee(
    emp_id: str, data: EmployeeUpdate,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_employees")),
):
    emp = (await db.execute(select(Employee).where(Employee.id == emp_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await _assert_can_manage(db, current, emp)
    payload = data.model_dump(exclude_unset=True)
    if payload.get("active") is False:
        await _assert_not_deactivating_owner(db, emp)
    from backend.services.auth import has_perm, is_shop_owner
    from backend.services.payroll_views import in_scope, payroll_scope_ids
    own_pay = emp.id == current.id and current.role_id and not await is_shop_owner(db, current)
    if own_pay or not await has_perm(db, current, "can_view_payroll") \
            or not in_scope(await payroll_scope_ids(db, current), emp.id):
        # Pay is hidden from this role in list_employees (no payroll view, or outside its payroll
        # scope), so a full-form save would send blanks: never let it change compensation it can't see.
        # Nobody but the owner sets their own pay either (same rule as payroll's assert_not_self).
        for k in PAY_FIELDS:
            payload.pop(k, None)
    if "role_id" in payload and payload["role_id"] != emp.role_id:
        if emp.id == current.id and not await _is_owner(db, current):
            raise HTTPException(403, "You can't change your own role. Ask the owner.")
        await _assert_can_assign_role(db, current, payload["role_id"])
    current_password = payload.pop("current_password", None)
    if "email" in payload:
        payload["email"] = norm_email(payload["email"])
        if payload["email"] == norm_email(emp.email):
            payload.pop("email")
    if "email" in payload:
        if emp.id == current.id:
            # Changing your own sign-in email then resetting the password is an account takeover
            # for anyone holding a session token, so it needs the password too.
            await _assert_current_password(db, current, current_password)
        # skip_tenant_filter: sign-in emails are unique across every shop (one email = one login).
        dupe = (await db.execute(select(Employee.id).where(
            func.lower(Employee.email) == payload["email"], Employee.id != emp.id)
            .execution_options(skip_tenant_filter=True))).scalar_one_or_none()
        if dupe:
            raise HTTPException(400, "Email already in use")
        emp.email_verified = False   # the new address hasn't been proven yet
    if "hourly_basis" in payload and payload["hourly_basis"] not in ("labour", "attendance"):
        payload["hourly_basis"] = "labour"
    if payload.get("active") and not emp.active:
        from backend.services.billing import assert_can_add
        await assert_can_add(db, current.org_id, "team_members")
    if "skills" in payload:
        sk = payload["skills"]
        if not isinstance(sk, list) or len(sk) > 50:
            raise HTTPException(400, "skills must be a list of up to 50 strings")
        payload["skills"] = list(dict.fromkeys(s.strip().lower()[:60] for s in sk if isinstance(s, str) and s.strip()))
    if "hired_at" in payload:
        payload["hired_at"] = _parse_date(payload["hired_at"])
    changes = {k: {"from": getattr(emp, k), "to": v} for k, v in payload.items()
               if k in ("role_id", "email", "active", "location_id", *WAGE_AUDIT_FIELDS)
               and getattr(emp, k) != v}
    if "tax_id" in payload and payload["tax_id"] != emp.tax_id:
        changes["tax_id"] = {"changed": True}   # an identifier: record the change, not the value
    for k, v in payload.items():
        setattr(emp, k, v)
    if changes.get("active", {}).get("to") is False:
        await _end_sessions(db, emp, current)
        from backend.services.apikeys import flag_creator_keys
        await flag_creator_keys(db, emp, actor_id=current.id, why="switched off")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.update",
                       entity_type="employee", entity_id=emp.id,
                       diff={"fields": sorted(payload), **changes})
    await db.commit()
    if "active" in changes:
        from backend.services.billing import sync_seats
        await sync_seats(db, current.org_id)
    return {"ok": True}


@router.post("/employees/{emp_id}/password")
async def reset_password(
    emp_id: str, data: PasswordReset,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_employees")),
):
    emp = (await db.execute(select(Employee).where(Employee.id == emp_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await _assert_can_manage(db, current, emp)
    if emp.id == current.id:
        await _assert_current_password(db, current, data.current_password)
    if len(data.password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters")
    if is_old_default_password(data.password):
        raise HTTPException(400, "Choose a different password")
    emp.password_hash = await asyncio.to_thread(hash_password, data.password)
    from backend.services.sessions import sign_out_everywhere
    await sign_out_everywhere(db, emp, actor_id=current.id, reason="password_set")   # devices + pushes
    emp.must_reset_password = False
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.password_set",
                       entity_type="employee", entity_id=emp.id)
    await db.commit()
    return {"ok": True}


@router.post("/employees/{emp_id}/send-reset")
async def send_password_reset(
    emp_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_employees")),
):
    """Build 144cb — email a self-service reset link to a teammate instead of
    typing a password for them. Same token machinery as the logged-out flow."""
    emp = (await db.execute(select(Employee).where(
        Employee.id == emp_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await _assert_can_manage(db, current, emp)
    await _teammate_email_slot(current.org_id)
    from backend.routers.auth import _link
    from backend.services import tokens as _tok
    from backend.services.notifications import send_direct_email
    await _tok.invalidate_all(db, employee_id=emp.id, kind="reset")
    raw = await _tok.issue(db, employee_id=emp.id, kind="reset")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.password_reset_sent",
                       entity_type="employee", entity_id=emp.id)
    await db.commit()
    url = _link(f"/reset-password?token={raw}")
    await send_direct_email(
        emp.email, "Set your Teckli password",
        f"An administrator asked us to help you set your password. Open this link:\n\n{url}\n\n"
        f"It expires in 1 hour and can be used once.")
    return {"ok": True}


@router.post("/employees/{emp_id}/reset-mfa")
async def reset_employee_mfa(emp_id: str, db: AsyncSession = Depends(get_db),
                            current: Employee = Depends(require_perm("can_manage_employees"))):
    """Build 144cd — admin unlock: clear a teammate's 2FA so they can re-enroll
    (lost authenticator device). If the org mandates 2FA they'll be prompted to
    set it up again on next sign-in."""
    emp = (await db.execute(select(Employee).where(
        Employee.id == emp_id, Employee.org_id == current.org_id))).scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await _assert_can_manage(db, current, emp)
    emp.mfa_enabled = False
    emp.mfa_secret = None
    emp.mfa_recovery_codes = None
    emp.token_version = (emp.token_version or 0) + 1   # force re-login
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.mfa_reset",
                       entity_type="employee", entity_id=emp.id)
    await db.commit()
    return {"ok": True}


# ── Build 144cc: teammate invitations ─────────────────────────────
class InviteIn(BaseModel):
    email: str
    name: Optional[str] = None
    role_id: Optional[str] = None

    @field_validator("role_id")
    @classmethod
    def _blank_is_none(cls, v):
        return v or None   # the invite form sends "" for "no role"
    location_id: Optional[str] = None


@router.get("/invites")
async def list_invites(db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm("can_manage_employees"))):
    """Pending (unaccepted) invitations for this org."""
    from backend.models import Invite
    rows = (await db.execute(select(Invite).where(
        Invite.org_id == current.org_id, Invite.accepted_at.is_(None)
    ).order_by(Invite.created_at.desc()))).scalars().all()
    now = now_utc()
    return {"items": [{
        "id": i.id, "email": i.email, "name": i.name, "role_id": i.role_id,
        "location_id": i.location_id, "expired": i.expires_at < now,
        "created_at": i.created_at.isoformat() if i.created_at else None,
    } for i in rows]}


@router.post("/invites", status_code=201)
async def create_invite(data: InviteIn, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(require_perm("can_manage_employees"))):
    """Invite a teammate. Emails a single-use link; the invitee sets their own
    password on accept. Blocks if the email already has an account or open invite."""
    import hashlib
    import secrets
    from datetime import timedelta

    from backend.models import Invite
    email = (data.email or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(400, "A valid email is required")
    await _assert_can_assign_role(db, current, data.role_id)
    if not data.role_id:
        # Someone who joins with no role can do nothing (only the owner works without one), so an
        # invite must say what the new teammate may do.
        raise HTTPException(422, "Pick a role for the new teammate")
    from backend.services.billing import assert_can_add
    await assert_can_add(db, current.org_id, "team_members")
    await _teammate_email_slot(current.org_id)
    # skip_tenant_filter: sign-in emails are unique across every shop (one email = one login), so
    # an address already used at another shop can't be invited either. Only its shop id is read.
    dupe_org = (await db.execute(select(Employee.org_id).where(func.lower(Employee.email) == email)
                                 .execution_options(skip_tenant_filter=True))).scalar_one_or_none()
    dupe = dupe_org is not None
    if dupe and dupe_org == current.org_id:
        raise HTTPException(400, "Someone with that email is already on the team")
    if dupe:
        # One email = one Tekly login today; accepting would fail on the unique email.
        raise HTTPException(409, "That email already has a Teckli account at another shop. "
                                 "Invite them with a different email address.")
    open_inv = (await db.execute(select(Invite).where(
        Invite.org_id == current.org_id, Invite.email == email,
        Invite.accepted_at.is_(None)))).scalar_one_or_none()
    raw = secrets.token_urlsafe(32)
    if open_inv:
        open_inv.token_hash = hashlib.sha256(raw.encode()).hexdigest()
        open_inv.expires_at = now_utc() + timedelta(days=7)
        open_inv.name, open_inv.role_id, open_inv.location_id = data.name, data.role_id, data.location_id
        inv = open_inv
    else:
        inv = Invite(
            org_id=current.org_id, email=email, name=data.name, role_id=data.role_id,
            location_id=data.location_id, invited_by=current.id,
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=now_utc() + timedelta(days=7))
        db.add(inv)
    await db.flush()
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="invite.create",
                       entity_type="invite", entity_id=inv.id, diff={"email": email, "role_id": data.role_id})
    await db.commit()
    from backend.models import Organisation
    from backend.routers.auth import _link
    from backend.services import notifications
    from backend.services.notifications import send_direct_email
    org = (await db.execute(select(Organisation).where(
        Organisation.id == current.org_id))).scalar_one_or_none()
    org_name = _shop_name(org)
    url = _link(f"/accept-invite?token={raw}")
    sent = await send_direct_email(
        email, "You're invited to join your team on Teckli",
        f"{(current.name or '')[:SHOP_NAME_IN_EMAIL_MAX]} invited you to join {org_name} on Teckli.\n\n"
        f"Set your password and get started:\n\n{url}\n\n"
        f"This invitation expires in 7 days.")
    emailed = (sent or {}).get("status") == "sent"
    out = {"ok": True, "invite_id": inv.id, "emailed": emailed}
    if not emailed:
        # QA 12-13 bug 20: with no email provider the invite went nowhere and nobody was told.
        # The inviter (can_manage_employees, checked above) gets the link once, to pass on
        # themselves; it is never stored or listed, so re-inviting issues a fresh one.
        out["invite_url"] = url
        # Why it wasn't emailed, so the screen blames a missing email service only when it is one.
        out["reason"] = "send_failed" if notifications.email_provider_configured() else "no_provider"
    return out


@router.delete("/invites/{invite_id}")
async def revoke_invite(invite_id: str, db: AsyncSession = Depends(get_db),
                        current: Employee = Depends(require_perm("can_manage_employees"))):
    from backend.models import Invite
    inv = (await db.execute(select(Invite).where(
        Invite.id == invite_id, Invite.org_id == current.org_id))).scalar_one_or_none()
    if not inv:
        raise HTTPException(404, "Invite not found")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="invite.revoke",
                       entity_type="invite", entity_id=inv.id, diff={"email": inv.email})
    await db.delete(inv)
    await db.commit()
    return {"ok": True}


# ── Roles ─────────────────────────────────────

@router.get("/roles")
async def list_roles(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.routers.rbac import assert_can_read_roles
    await assert_can_read_roles(db, current)
    roles = (await db.execute(select(Role).where(Role.org_id == current.org_id))).scalars().all()
    counts = {}
    for e in (await db.execute(select(Employee).where(Employee.org_id == current.org_id, Employee.active == True))).scalars().all():  # noqa: E712
        if e.role_id:
            counts[e.role_id] = counts.get(e.role_id, 0) + 1
    return {"items": [{"id": r.id, "name": r.name, "permissions": r.permissions or {},
                       "contact_scope": getattr(r, "contact_scope", "all"),
                       "order_scope": getattr(r, "order_scope", "all"),
                       "warehouse_scope": getattr(r, "warehouse_scope", "all"),
                       "warehouse_ids": getattr(r, "warehouse_ids", None) or [],
                       "payroll_visibility_days": getattr(r, "payroll_visibility_days", None),
                       "employee_count": counts.get(r.id, 0)} for r in roles]}


# Role create/update share the role editor's rules (routers/rbac.py): explicit allow-lists,
# no granting what you don't have, no loosening your own limits, no editing your own role.
@router.post("/roles", status_code=201)
async def create_role(
    data: RoleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_roles")),
):
    from backend.routers import rbac as _rbac
    r = await _rbac.create_role(_rbac.RoleIn(**data.model_dump(exclude_unset=True)), db, current)
    return {"id": r["id"], "name": r["name"]}


@router.put("/roles/{role_id}")
async def update_role(
    role_id: str, data: RoleIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_roles")),
):
    from backend.routers import rbac as _rbac
    await _rbac.update_role(role_id, _rbac.RoleIn(**data.model_dump(exclude_unset=True)), db, current)
    return {"ok": True}


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_roles")),
):
    r = (await db.execute(select(Role).where(Role.id == role_id, Role.org_id == current.org_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Role not found")
    in_use = (await db.execute(select(func.count()).select_from(Employee).where(Employee.role_id == role_id))).scalar() or 0
    if in_use:
        raise HTTPException(400, f"{in_use} employee(s) still use this role")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="role.delete",
                       entity_type="role", entity_id=r.id, diff={"name": r.name})
    await db.delete(r)
    await db.commit()
    return {"ok": True}


async def _end_sessions(db: AsyncSession, emp: Employee, current: Employee) -> None:
    """Switched off: every device is signed out and its tokens stop for good (pushes go too), so
    switching the person back on later means signing in again, never the old sessions."""
    from backend.services.sessions import sign_out_everywhere
    await sign_out_everywhere(db, emp, actor_id=current.id, reason="deactivated")


@router.delete("/employees/{emp_id}")
async def deactivate_employee(
    emp_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_employees")),
):
    result = await db.execute(select(Employee).where(Employee.id == emp_id, Employee.org_id == current.org_id))
    emp = result.scalar_one_or_none()
    if not emp:
        raise HTTPException(404, "Employee not found")
    await _assert_can_manage(db, current, emp)
    await _assert_not_deactivating_owner(db, emp)
    emp.active = False
    await _end_sessions(db, emp, current)
    from backend.services.apikeys import flag_creator_keys
    await flag_creator_keys(db, emp, actor_id=current.id, why="switched off")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="employee.deactivate",
                       entity_type="employee", entity_id=emp.id)
    await db.commit()
    from backend.services.billing import sync_seats
    await sync_seats(db, current.org_id)   # Shop and Pro bill members beyond the included ones as seats
    return {"ok": True}

# ── Tasks ─────────────────────────────────────
# The old /api/staff/tasks endpoints (no permission checks, no feed, no alerts) were removed in
# tasks phase 0. Tasks live at /api/tasks (routers/tasks.py).


def _ser_location(ln) -> dict:
    return {"id": ln.id, "name": ln.name, "address": ln.address, "phone": ln.phone,
            "timezone": ln.timezone, "active": ln.active, "receipt_header": ln.receipt_header,
            "working_hours": ln.working_hours or None,
            "legal_entity_id": ln.legal_entity_id, "price_type_id": ln.price_type_id}


@router.get("/locations")
async def list_locations(
    reachable: bool = Query(False, description="Only locations this person can reach in inventory"),
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import Location
    rows = (await db.execute(select(Location).where(Location.org_id == current.org_id)
            .order_by(Location.created_at, Location.id))).scalars().all()
    if reachable:
        # The bulk-adjust drawer asks for this: leave out locations a limited person can't use, so the
        # list never offers one that would only read 0 and refuse the save. An unrestricted role keeps all.
        from backend.services import warehouses as _wh
        r = await _wh.reach(db, current)
        if r is not None:
            rows = [ln for ln in rows if r.touches(ln.id)]
    return {"items": [_ser_location(ln) for ln in rows]}


class LocationIn(BaseModel):
    name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    timezone: Optional[str] = None
    active: Optional[bool] = None
    receipt_header: Optional[str] = None
    working_hours: Optional[dict] = None       # {mon:{open,close,closed}, ...}
    legal_entity_id: Optional[str] = None      # Orderry: location→legal entity (drives invoices)
    price_type_id: Optional[str] = None        # per-location price level


@router.post("/locations", status_code=201)
async def create_location(
    data: LocationIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import Location
    if not data.name.strip():
        raise HTTPException(422, "Location name is required")
    from backend.services import billing
    if data.active is not False:
        await billing.assert_can_add(db, current.org_id, "locations")
    from backend.services.role_limits import guard_price_type_change
    data.price_type_id = await guard_price_type_change(db, current, None, data.price_type_id)   # rp01
    ln = Location(org_id=current.org_id, name=data.name.strip(),
                  address=data.address, phone=data.phone,
                  timezone=data.timezone or "UTC",
                  active=True if data.active is None else data.active,
                  receipt_header=data.receipt_header, working_hours=data.working_hours,
                  legal_entity_id=data.legal_entity_id, price_type_id=data.price_type_id)
    db.add(ln)
    await db.flush()
    # Launch B2/B6: the shop's timezone (unless one was picked) and a Cash drawer + Card account.
    from backend.services.shop_setup import setup_location
    await setup_location(db, ln)
    from backend.services.warehouses import provision_default
    await provision_default(db, ln)      # QA fix D: its stock has a warehouse from day one
    await db.commit()
    await db.refresh(ln)
    await billing.sync_quantity(db, current.org_id)   # billed per active location
    return _ser_location(ln)


@router.put("/locations/{location_id}")
async def update_location(
    location_id: str, data: LocationIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import Location
    ln = (await db.execute(select(Location).where(
        Location.id == location_id, Location.org_id == current.org_id))).scalar_one_or_none()
    if not ln:
        raise HTTPException(404, "Location not found")
    from backend.services import billing
    changes = data.model_dump(exclude_unset=True)
    reactivating = changes.get("active") and not ln.active
    if reactivating:
        await billing.assert_can_add(db, current.org_id, "locations")
    if "price_type_id" in changes:   # rp01: only a level the caller may use; a hidden one is kept
        from backend.services.role_limits import guard_price_type_change
        changes["price_type_id"] = await guard_price_type_change(db, current, ln.price_type_id,
                                                                 changes["price_type_id"])
    for k, v in changes.items():
        setattr(ln, k, v)
    await db.commit()
    await db.refresh(ln)
    if "active" in changes:
        await billing.sync_quantity(db, current.org_id)
    return _ser_location(ln)


@router.delete("/locations/{location_id}")
async def deactivate_location(
    location_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Deactivate rather than hard-delete — a location is referenced by orders, cash and
    warehouses, so it's archived (hidden from pickers) and can be reactivated."""
    from backend.models import Location
    ln = (await db.execute(select(Location).where(
        Location.id == location_id, Location.org_id == current.org_id))).scalar_one_or_none()
    if not ln:
        raise HTTPException(404, "Location not found")
    active_count = (await db.execute(select(func.count()).select_from(Location)
                    .where(Location.org_id == current.org_id, Location.active == True))).scalar() or 0  # noqa: E712
    if ln.active and active_count <= 1:
        raise HTTPException(409, "You must keep at least one active location")
    ln.active = False
    await db.commit()
    from backend.services.billing import sync_quantity
    await sync_quantity(db, current.org_id)
    return {"ok": True}


# ── Company / General settings (Settings > General) ──

@router.get("/company")
async def get_company(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    # Shop admin details (the account id support asks for, the device limit, payment set-up,
    # the documents' footer note) are for whoever runs the settings; everyone else gets what the
    # app needs to show prices, dates and the shop's name (QA wave 3: a technician read it all).
    from backend.services.auth import has_perm
    admin = await has_perm(db, current, "can_manage_settings")
    out = {
        "name": org.name, "account_id": org.account_id,   # read-only; what Teckli support asks for
        "company_email": org.company_email, "company_phone": org.company_phone,
        "company_address": org.company_address, "company_details": org.company_details,
        "company_note": org.company_note, "website": org.website, "logo_data": org.logo_data,
        "country": org.country,
        "currency": org.currency, "currency_code": org.currency_code, "timezone": org.timezone,
        "document_language": org.document_language or "en",
        "currencies": org.currencies_json or [],
        "industry_template": org.industry_template or "generic",
        "prohibit_dup_phone": org.prohibit_dup_phone,
        "prohibit_dup_email": org.prohibit_dup_email,
        "contact_consent_phone_default": org.contact_consent_phone_default,
        "contact_consent_email_default": org.contact_consent_email_default,
        "prevent_backdating_invoices": org.prevent_backdating_invoices,
        "default_due_days": org.default_due_days,
        "default_comment_visibility": org.default_comment_visibility,
        "default_file_visibility": org.default_file_visibility,
        "public_employee_name": getattr(org, "public_employee_name", None) or "full",
        "warranty_count_from": org.warranty_count_from,
        "asset_one_open_ticket": org.asset_one_open_ticket,
        "enable_asset_tracking": getattr(org, "enable_asset_tracking", True),
        "multi_asset_jobs": bool(org.multi_asset_jobs) and _ma.available(org),   # the switch itself, also while items are off
        "multi_asset_available": _ma.available(org),
        "rounding_enabled": org.rounding_enabled,
        "currency_display_style": org.currency_display_style,
        "currency_position": org.currency_position,
        "payment_provider": org.payment_provider or "auto",
        "clock_wo_enabled": org.clock_wo_enabled if org.clock_wo_enabled is not None else True,
        "clock_attendance_enabled": org.clock_attendance_enabled if org.clock_attendance_enabled is not None else True,
        "clock_labour_billing": bool(getattr(org, "clock_labour_billing", False)),
        "clock_job_switch": org.clock_job_switch or "pause",
        "clock_max_jobs": org.clock_max_jobs or 2,
        "part_arrived_alerts": org.part_arrived_alerts,
        "require_mfa": bool(getattr(org, "require_mfa", False)),
        "max_sessions_per_login": getattr(org, "max_sessions_per_login", None),
        # Settings › Finance › Invoices reads these back (QA 12-13 bug 16: they looked unsaved).
        "auto_draft_invoice_on_close": bool(getattr(org, "auto_draft_invoice_on_close", False)),
        "default_invoice_display": getattr(org, "default_invoice_display", None) or "detailed",
    }
    if not admin:
        for k in ("account_id", "company_note", "payment_provider", "require_mfa", "max_sessions_per_login"):
            out[k] = None
    return out


class CompanyIn(BaseModel):
    name: Optional[str] = None
    company_email: Optional[str] = None
    company_phone: Optional[str] = None
    company_address: Optional[str] = None
    company_details: Optional[str] = None
    company_note: Optional[str] = None
    website: Optional[str] = None
    logo_data: Optional[str] = None
    country: Optional[str] = None
    currency: Optional[str] = None
    currency_code: Optional[str] = None
    timezone: Optional[str] = None
    document_language: Optional[str] = None
    currencies: Optional[list] = None       # [{code, symbol, rate, primary}]
    industry_template: Optional[str] = None
    payment_provider: Optional[str] = None
    prohibit_dup_phone: Optional[bool] = None
    prohibit_dup_email: Optional[bool] = None
    contact_consent_phone_default: Optional[bool] = None
    contact_consent_email_default: Optional[bool] = None
    prevent_backdating_invoices: Optional[bool] = None
    default_due_days: Optional[int] = None
    default_comment_visibility: Optional[str] = None
    default_file_visibility: Optional[str] = None
    public_employee_name: Optional[str] = None          # full | first | first_initial | custom
    warranty_count_from: Optional[str] = None
    asset_one_open_ticket: Optional[bool] = None
    enable_asset_tracking: Optional[bool] = None
    multi_asset_jobs: Optional[bool] = None            # several items per job (eligible industries only)
    rounding_enabled: Optional[bool] = None
    currency_display_style: Optional[str] = None
    currency_position: Optional[str] = None
    clock_wo_enabled: Optional[bool] = None            # build 144x: WO/job/task timer master switch
    clock_attendance_enabled: Optional[bool] = None    # build 144x: shop attendance master switch
    clock_labour_billing: Optional[bool] = None        # build 144y: bill labour from tracked time
    clock_job_switch: Optional[Literal["pause", "several", "ask"]] = None   # br01: when someone starts another job
    clock_max_jobs: Optional[int] = Field(None, ge=2, le=5)                 # br01: most jobs at once
    part_arrived_alerts: Optional[bool] = None          # P3-05: "Part arrived" alerts on/off
    require_mfa: Optional[bool] = None                  # build 144cd: org-wide mandatory 2FA
    max_sessions_per_login: Optional[int] = None        # devices one login may use at once (null = no limit)
    oe_show_scheduled: Optional[bool] = None            # 144dr: show scheduled date on the track page
    book_show_employee_step: Optional[bool] = None      # 144dr: online appointment employee-pick step
    auto_draft_invoice_on_close: Optional[bool] = None  # 144dr: auto-draft an invoice when a WO closes
    default_invoice_display: Optional[str] = None       # 144dr: detailed|simplified|one_line


@router.put("/company")
async def update_company(
    data: CompanyIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    payload = data.model_dump(exclude_unset=True)
    if payload.get("logo_data"):
        from backend.services.media import check_size
        check_size(payload["logo_data"])   # PERF-22: the one per-file limit (413)
    if "industry_template" in payload:
        from backend.services import industry as _ind
        valid = set(_ind.TEMPLATE_KEYS) | set(_ind.LEGACY_ALIASES) | set(_ind.INPUT_ALIASES)
        given = payload["industry_template"]
        if given not in valid:
            raise HTTPException(422, f"Unknown industry_template. Valid: {sorted(valid)}")
        # The settings screen sends every field back: a shop saved under an older word ("watch" meant
        # General) keeps it. Picking a trade by one of its names now saves the trade.
        if given != org.industry_template:
            payload["industry_template"] = _ind.INPUT_ALIASES.get(given, given)
    for k in ("default_comment_visibility", "default_file_visibility"):
        if k in payload and payload[k] not in ("private", "public"):
            raise HTTPException(422, "Visibility must be private or public")
    if "public_employee_name" in payload:
        from backend.services.public_name import MODES as _name_modes
        if payload["public_employee_name"] not in _name_modes:
            raise HTTPException(422, f"public_employee_name must be one of {list(_name_modes)}")
    if payload.get("max_sessions_per_login") is not None:
        from backend.services.sessions import LIMIT_CHOICES
        if payload["max_sessions_per_login"] not in LIMIT_CHOICES:
            raise HTTPException(422, f"Devices per person must be one of {list(LIMIT_CHOICES)}, or no limit")
    # QA E3: a made-up currency or timezone breaks every amount and date that follows.
    from backend.services.currency import is_currency_code
    from backend.services.owned import problem
    if payload.get("currency_code"):
        payload["currency_code"] = payload["currency_code"].strip().upper()
        if not is_currency_code(payload["currency_code"]):
            raise problem(422, f"{payload['currency_code']} isn't a currency we know. Pick one like USD, EUR or GBP.",
                          "currency_code must be an ISO 4217 code", field="currency_code")
    for cur in payload.get("currencies") or []:
        code = cur.get("code") if isinstance(cur, dict) else None
        if code and not is_currency_code(code):
            raise problem(422, f"{code} isn't a currency we know. Pick one like USD, EUR or GBP.",
                          "currencies[].code must be an ISO 4217 code", field="currencies")
    if payload.get("timezone"):
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(payload["timezone"])
        except (KeyError, ValueError):
            raise problem(422, f"{payload['timezone']} isn't a time zone we know. Pick one from the list.",
                          "timezone must be an IANA name like Europe/London", field="timezone")
    if "payment_provider" in payload:
        valid = ("auto", "stripe", "square", "sumup", "simulated")
        if payload["payment_provider"] not in valid:
            raise HTTPException(422, f"Unknown payment_provider. Valid: {list(valid)}")
    if payload.get("enable_asset_tracking", True) is None:
        payload.pop("enable_asset_tracking")
    if payload.get("multi_asset_jobs"):
        from backend.services import industry as _ind
        tmpl = payload.get("industry_template", org.industry_template)
        if _ind.normalize_template_key(tmpl) not in _ma.ELIGIBLE:
            raise HTTPException(422, _ma.NOT_HERE)
    # Build 121: the API field is 'currencies' but the column is 'currencies_json'
    if "currencies" in payload:
        org.currencies_json = payload.pop("currencies")
    # F7: the home currency is fixed once the shop has money in its books; every stored amount is
    # in it. The settings screen resends every field, so only a real change is checked.
    from backend.services.currency import base_currency_lock_reason, symbol_contradicts, symbol_for
    new_code = payload.get("currency_code")
    if new_code and new_code != (org.currency_code or ""):
        reason = await base_currency_lock_reason(db, org.id, org.currency_code)
        if reason:
            raise problem(409, f"Home currency can't change once {reason}, because past amounts are in "
                               f"{org.currency_code or 'the current currency'}. Contact support if it was "
                               "set up wrong.", "currency_code is locked once money exists",
                          field="currency_code")
        sent = payload.get("currency")
        if sent and sent != org.currency and symbol_contradicts(sent, new_code):
            raise problem(422, f"{sent} isn't the symbol for {new_code}.",
                          "currency contradicts currency_code", field="currency")
        if not sent or sent == org.currency:     # the old symbol resent: the new code's own symbol
            payload["currency"] = symbol_for(new_code)
    elif payload.get("currency") and payload["currency"] != org.currency \
            and symbol_contradicts(payload["currency"], org.currency_code):
        raise problem(422, f"{payload['currency']} isn't the symbol for {org.currency_code}.",
                      "currency contradicts currency_code", field="currency")
    old_tz, old_trade = org.timezone, org.industry_template
    for k in ("clock_job_switch", "clock_max_jobs"):
        if payload.get(k, True) is None:
            payload.pop(k)                       # as below
    if payload.get("part_arrived_alerts", True) is None:
        payload.pop("part_arrived_alerts")       # an empty value changes nothing (the column is NOT NULL)
    if payload.get("part_arrived_alerts") is False and org.part_arrived_alerts:
        from backend.services import part_arrivals
        await part_arrivals.clear_all(db, org.id, current.id)
    for k, v in payload.items():
        setattr(org, k, v)
    # Launch B6: locations that followed the company clock (or never had one) follow the change;
    # a branch given its own zone keeps it.
    if payload.get("timezone") and payload["timezone"] != old_tz:
        from sqlalchemy import or_ as _or
        from sqlalchemy import update as _update

        from backend.models import Location
        await db.execute(_update(Location).where(
            Location.org_id == org.id,
            _or(Location.timezone.is_(None), Location.timezone.in_(["UTC", old_tz or "UTC"])))
            .values(timezone=payload["timezone"]).execution_options(synchronize_session=False))
    if "industry_template" in payload and "multi_asset_jobs" not in payload:
        await _ma.trade_picked(db, org, old_trade)
    await db.commit()
    return {"ok": True}


@router.get("/inventory-settings")
async def get_inventory_settings(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Build 133 — Settings > Inventory. Coalesces to sensible defaults for orgs that
    haven't set anything yet."""
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    from backend.services.redact import can_see_costs
    return {
        "enable_bins": bool(org.inv_enable_bins) if org.inv_enable_bins is not None else False,
        "unique_identifier": org.inv_unique_identifier or "name",
        "enable_reservations": bool(org.inv_enable_reservations) if org.inv_enable_reservations is not None else True,
        "reservation_max_days": org.inv_reservation_max_days if org.inv_reservation_max_days is not None else 14,
        "product_serial_template": org.inv_product_serial_template or "",
        "asset_serial_template": org.inv_asset_serial_template or "",
        "asset_sticker_auto": org.inv_asset_sticker_auto is not False,
        "sku_template": org.inv_sku_template or "",
        "bin_template": org.inv_bin_template or "",
        "barcode_prefix": org.inv_barcode_prefix or "20",
        "default_product_type": org.inv_default_product_type or "default",
        "default_vehicle_type": org.inv_default_vehicle_type or "Car",
        # a cost figure: left out for a role that can't see those (the screen hides the setting then)
        **({"po_approval_threshold": org.po_approval_threshold or 0} if await can_see_costs(db, current) else {}),
        "po_to_job": org.inv_po_to_job or "auto",
    }


class InventorySettingsIn(BaseModel):
    enable_bins: Optional[bool] = None
    unique_identifier: Optional[str] = None
    enable_reservations: Optional[bool] = None
    reservation_max_days: Optional[int] = Field(None, ge=0, le=3650)
    product_serial_template: Optional[str] = None
    asset_serial_template: Optional[str] = None
    asset_sticker_auto: Optional[bool] = None    # print a sticker at intake for items Teckli numbers
    sku_template: Optional[str] = None       # ii144a: empty = SKUs stay as typed
    bin_template: Optional[str] = None
    barcode_prefix: Optional[str] = None     # GS1 in-store 20–29
    default_product_type: Optional[str] = None
    default_vehicle_type: Optional[str] = None
    po_approval_threshold: Optional[float] = None
    po_to_job: Optional[str] = None      # auto | manual — parts arriving on a job's PO


@router.put("/inventory-settings")
async def update_inventory_settings(
    data: InventorySettingsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_inventory")),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    p = data.model_dump(exclude_unset=True)
    # H-37 — the PO spend-approval limit is the owner's control, not a stockroom setting. A role with
    # can_manage_inventory may edit the rest, but only a manager (can_manage_settings) may change the
    # limit. Checked on a real change, so saving the page with the limit untouched still works.
    limit_before = float(org.po_approval_threshold or 0)
    limit_changed = "po_approval_threshold" in p and float(p["po_approval_threshold"] or 0) != limit_before
    if limit_changed:
        from backend.services.auth import has_perm
        from backend.services.redact import can_see_costs
        if not await has_perm(db, current, "can_manage_settings") or not await can_see_costs(db, current):
            raise HTTPException(403, "Only a manager who can see purchase prices can change the purchase-order approval limit.")
    if "unique_identifier" in p and p["unique_identifier"] not in ("name", "sku", "barcode", "code"):
        raise HTTPException(422, "unique_identifier must be name|sku|barcode|code")
    if "po_to_job" in p and p["po_to_job"] not in ("auto", "manual"):
        raise HTTPException(422, "po_to_job must be auto or manual")
    from backend.services import numbering
    for k in ("product_serial_template", "asset_serial_template", "sku_template", "bin_template"):
        if k in p:
            p[k] = (p[k] or "").strip() or None
            why = numbering.template_problem(p[k]) if p[k] else None
            if why:
                raise HTTPException(422, why)
    if "barcode_prefix" in p:
        p["barcode_prefix"] = (p["barcode_prefix"] or "").strip() or None
        if p["barcode_prefix"] and p["barcode_prefix"] not in numbering.IN_STORE_PREFIXES:
            raise HTTPException(422, "Generated barcodes start with 20 to 29 — the range set aside for "
                                     "a shop's own codes, so they never clash with a manufacturer's.")
    mapping = {
        "po_to_job": "inv_po_to_job",
        "enable_bins": "inv_enable_bins", "unique_identifier": "inv_unique_identifier",
        "enable_reservations": "inv_enable_reservations", "reservation_max_days": "inv_reservation_max_days",
        "product_serial_template": "inv_product_serial_template", "asset_serial_template": "inv_asset_serial_template",
        "asset_sticker_auto": "inv_asset_sticker_auto",
        "sku_template": "inv_sku_template", "bin_template": "inv_bin_template", "barcode_prefix": "inv_barcode_prefix",
        "default_product_type": "inv_default_product_type", "default_vehicle_type": "inv_default_vehicle_type",
        "po_approval_threshold": "po_approval_threshold",
    }
    for k, v in p.items():
        setattr(org, mapping[k], v)
    if limit_changed:
        # Owner rule — every action is logged: record the PO spend-approval limit change (H-37).
        await audit.record(db, org_id=current.org_id, actor_id=current.id,
                           action="settings.po_approval_limit", entity_type="organisation",
                           entity_id=current.org_id,
                           diff={"from": limit_before, "to": float(p["po_approval_threshold"] or 0)})
    await db.commit()
    return {"ok": True}


@router.get("/public-pages")
async def get_public_pages(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    return {
        "slug": org.subdomain or org.id,
        "appointment_enabled": org.appointment_enabled,
        "page_color": org.page_color, "page_radius": org.page_radius,
        "page_show_language": org.page_show_language, "page_show_logo": org.page_show_logo,
        "appointment_time_slot": org.appointment_time_slot,
        "appointment_allow_multiple": org.appointment_allow_multiple,
        "appointment_consider_orders": org.appointment_consider_orders,
        "appointment_lead_min": org.appointment_lead_min,
        "appointment_window_days": org.appointment_window_days,
        "appointment_theme": org.appointment_theme,
        "page_background_pattern": org.page_background_pattern,
        "oe_show_logo": org.oe_show_logo, "oe_logo_size": org.oe_logo_size,
        "oe_show_name": org.oe_show_name, "oe_show_address": org.oe_show_address,
        "oe_show_email": org.oe_show_email, "oe_show_description": org.oe_show_description,
        "oe_separate_tables": org.oe_separate_tables,
        "oe_show_zero_price_products": org.oe_show_zero_price_products,
        "oe_show_zero_price_services": org.oe_show_zero_price_services,
        "oe_allow_approval": getattr(org, "oe_allow_approval", True),
        "oe_estimate_line_choice": getattr(org, "oe_estimate_line_choice", True),
        "oe_allow_messages": getattr(org, "oe_allow_messages", True),
        "oe_msg_days_after_close": getattr(org, "oe_msg_days_after_close", None) if getattr(org, "oe_msg_days_after_close", None) is not None else 14,
        "oe_allow_recommend": getattr(org, "oe_allow_recommend", True),
        "oe_show_scheduled": getattr(org, "oe_show_scheduled", False),
        "book_show_employee_step": getattr(org, "book_show_employee_step", True),
        "public_employee_name": getattr(org, "public_employee_name", None) or "full",
        "auto_draft_invoice_on_close": getattr(org, "auto_draft_invoice_on_close", False),
        "default_invoice_display": getattr(org, "default_invoice_display", "detailed"),
        "oe_allow_staff_reply": getattr(org, "oe_allow_staff_reply", True),
        "oe_wo_allow_approval": getattr(org, "oe_wo_allow_approval", False),
        "oe_approval_statuses": getattr(org, "oe_approval_statuses", None) or "",
        "oe_wo_approval_statuses": getattr(org, "oe_wo_approval_statuses", None) or "",
        "oe_estimate_require_signature": getattr(org, "oe_estimate_require_signature", False),
        "oe_wo_require_signature": getattr(org, "oe_wo_require_signature", False),
        "dropoff_terms": getattr(org, "dropoff_terms", None) or "",
        "oe_estimate_accept_status": getattr(org, "oe_estimate_accept_status", None) or "",
        "oe_estimate_decline_status": getattr(org, "oe_estimate_decline_status", None) or "",
        "oe_wo_accept_status": getattr(org, "oe_wo_accept_status", None) or "",
        "oe_wo_decline_status": getattr(org, "oe_wo_decline_status", None) or "",
    }


class PublicPagesIn(BaseModel):
    appointment_enabled: Optional[bool] = None
    page_color: Optional[str] = None
    page_radius: Optional[int] = None
    page_show_language: Optional[bool] = None
    page_show_logo: Optional[bool] = None
    page_background_pattern: Optional[str] = None
    oe_show_logo: Optional[bool] = None
    oe_logo_size: Optional[str] = None
    oe_show_name: Optional[bool] = None
    oe_show_address: Optional[bool] = None
    oe_show_email: Optional[bool] = None
    oe_show_description: Optional[bool] = None
    oe_separate_tables: Optional[bool] = None
    oe_show_zero_price_products: Optional[bool] = None
    oe_show_zero_price_services: Optional[bool] = None
    oe_allow_approval: Optional[bool] = None
    oe_estimate_line_choice: Optional[bool] = None      # E5: customers may untick estimate lines
    oe_allow_messages: Optional[bool] = None
    oe_msg_days_after_close: Optional[int] = Field(default=None, ge=0, le=365)
    oe_allow_recommend: Optional[bool] = None
    oe_allow_staff_reply: Optional[bool] = None
    oe_show_scheduled: Optional[bool] = None            # 144dr
    book_show_employee_step: Optional[bool] = None      # 144dr
    public_employee_name: Optional[str] = None          # full | first | first_initial | custom
    oe_wo_allow_approval: Optional[bool] = None         # 144ih
    oe_approval_statuses: Optional[str] = None          # 144ih comma-separated status keys
    oe_wo_approval_statuses: Optional[str] = None       # 144ih
    oe_estimate_require_signature: Optional[bool] = None  # 144ii
    oe_wo_require_signature: Optional[bool] = None
    dropoff_terms: Optional[str] = Field(default=None, max_length=4000)   # gc144g3 — signed at drop-off
    oe_estimate_accept_status: Optional[str] = None
    oe_estimate_decline_status: Optional[str] = None
    oe_wo_accept_status: Optional[str] = None
    oe_wo_decline_status: Optional[str] = None
    appointment_time_slot: Optional[int] = None
    appointment_allow_multiple: Optional[bool] = None
    appointment_consider_orders: Optional[bool] = None
    appointment_lead_min: Optional[int] = None
    appointment_window_days: Optional[int] = None
    appointment_theme: Optional[int] = None


@router.put("/public-pages")
async def update_public_pages(
    data: PublicPagesIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Company not found")
    payload = data.model_dump(exclude_unset=True)
    if "public_employee_name" in payload:
        from backend.services.public_name import MODES
        if payload["public_employee_name"] not in MODES:
            raise HTTPException(422, f"public_employee_name must be one of {list(MODES)}")
    for k, v in payload.items():
        setattr(org, k, v)
    await db.commit()
    return {"ok": True}


# SEC-01: never usable as a shop's public subdomain: anything shaped like an org id (32 hex digits,
# dashes ignored) and the names of the app's own hosts and public routes.
_ID_SHAPED = re.compile(r"[0-9a-f]{32}")
RESERVED_SUBDOMAINS = frozenset({
    "www", "api", "app", "admin", "book", "booking", "portal", "track", "status", "lookup",
    "public", "static", "assets", "media", "cdn", "mail", "email", "smtp", "help", "support",
    "docs", "blog", "login", "signin", "signup", "register", "dashboard", "account", "billing",
    "teckli", "tekly", "repairos", "staging", "dev", "test", "demo",
})


class SubdomainIn(BaseModel):
    subdomain: str


@router.put("/public-pages/subdomain")
async def change_subdomain(
    data: SubdomainIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """1a: change the public-page subdomain slug (must be unique, url-safe)."""
    import re as _re
    slug = data.subdomain.strip().lower()
    if not _re.fullmatch(r"[a-z0-9][a-z0-9-]{2,40}", slug):
        raise HTTPException(422, "Subdomain must be 3-40 chars: a-z, 0-9, hyphens")
    # SEC-01 (final review): a shop's booking link is /book/<org id> until it picks a subdomain,
    # so a subdomain that looks like an id could take over another shop's link. Ids are UUIDs:
    # refuse anything id-shaped (any shop's id included), and the words the app's own routes use.
    if _ID_SHAPED.fullmatch(slug.replace("-", "")) or slug in RESERVED_SUBDOMAINS:
        raise HTTPException(422, "That subdomain isn't available. Pick a name with letters in it.")
    from backend.models import Organisation
    # skip_tenant_filter: subdomains are unique across every shop.
    taken = (await db.execute(select(Organisation.id).where(
        or_(Organisation.subdomain == slug, Organisation.id == slug), Organisation.id != current.org_id)
        .execution_options(skip_tenant_filter=True))).first()
    if taken:
        raise HTTPException(409, "That subdomain is already taken")
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    org.subdomain = slug
    await db.commit()
    return {"ok": True, "subdomain": slug}


@router.get("/cash-categories")
async def get_cash_categories(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """2b: list cash-flow categories + the org's per-doc-type defaults."""
    from backend.models import CashFlowItem, Organisation
    rows = (await db.execute(select(CashFlowItem).where(
        CashFlowItem.org_id == current.org_id, CashFlowItem.active == True))).scalars().all()  # noqa: E712
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    return {"items": [{"id": c.id, "name": c.name, "direction": c.direction} for c in rows],
            "default_tickets_id": org.cash_category_tickets_id,
            "default_sales_id": org.cash_category_sales_id}


class CashDefaultsIn(BaseModel):
    default_tickets_id: Optional[str] = None
    default_sales_id: Optional[str] = None


@router.put("/cash-categories/defaults")
async def set_cash_defaults(
    data: CashDefaultsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == current.org_id))).scalar_one()
    org.cash_category_tickets_id = data.default_tickets_id
    org.cash_category_sales_id = data.default_sales_id
    await db.commit()
    return {"ok": True}

