"""RBAC v2 endpoints: permission catalog, role templates, role matrix + scope.

Backward compatible with the existing flat Role.permissions dict; adds structured
catalog/templates and per-location scoping.
"""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import Employee, Role
from backend.services import audit
from backend.services.auth import get_current_employee, has_perm, require_perm
from backend.services.owned import require_unique_name
from backend.services.permissions import (
    CATALOG,
    EDIT_FOLLOWS,
    FOLLOWS,
    LATER_FOLLOWS,
    LEVEL_LABELS,
    LEVELS,
    LIMITS,
    ROLE_READERS,
    STORED_CODES,
    TEMPLATES,
    VIEW_FOLLOWS,
    effective_permissions,
    make_explicit,
    new_role_permissions,
    permission_errors,
    role_allows,
)

router = APIRouter(prefix="/api/settings/rbac", tags=["settings"])


@router.get("/catalog")
async def permission_catalog(current: Employee = Depends(get_current_employee)):
    """Grouped permission catalog for the role-editor UI (searchable matrix)."""
    return {"catalog": {group: [{"code": code, "label": label}
                                for code, label in perms]
                        for group, perms in CATALOG.items()},
            "templates": list(TEMPLATES.keys()),
            # al1a1: three-way rights and numeric limits, for the role editor's later controls
            "levels": {k: {"codes": list(v), "group": LEVEL_LABELS[k][0], "label": LEVEL_LABELS[k][1]}
                       for k, v in LEVELS.items()},
            "limits": LIMITS,
            # A right a role has no value for yet reads as the rights it follows (role_allows), so the
            # role editor shows what the role really can do: "all" = on when every one of them is on,
            # "any" = on when one of them is.
            "follows": {"all": {c: list(v) for c, v in (FOLLOWS | LATER_FOLLOWS).items()},
                        "any": {c: list(v) for c, v in (VIEW_FOLLOWS | EDIT_FOLLOWS).items()}}}


def _ser_role(r: Role, price_ids: Optional[set] = None) -> dict:
    """`price_ids`: the shop's price levels; a deleted one still on the role is left out (rp01)."""
    return {"id": r.id, "name": r.name, "permissions": r.permissions or {},
            # explicit roles are allow-lists: a code they don't list is OFF (see role_allows)
            "perms_explicit": bool(getattr(r, "perms_explicit", False)),
            # {code: bool} for every catalogue code, exactly as role_allows decides it (legacy deny-wins,
            # always-opt-in codes, rights that follow others). The role card and editor show this, so
            # they never count a right the server refuses, and saving the editor unchanged changes nothing.
            "effective": effective_permissions(r),
            "location_scope": getattr(r, "location_scope", "all"),
            "location_ids": json.loads(getattr(r, "location_ids", None) or "[]"),
            "contact_scope": getattr(r, "contact_scope", "all"),
            "order_scope": getattr(r, "order_scope", "all"),
            "warehouse_scope": getattr(r, "warehouse_scope", "all"),
            "warehouse_ids": getattr(r, "warehouse_ids", None) or [],
            "account_ids": getattr(r, "account_ids", None) or [],
            "payroll_visibility_days": getattr(r, "payroll_visibility_days", None),
            "payroll_scope": getattr(r, "payroll_scope", None) or "all",
            "payroll_employee_ids": getattr(r, "payroll_employee_ids", None) or [],
            "hidden_status_keys": getattr(r, "hidden_status_keys", None) or [],
            "home_feed_sources": getattr(r, "home_feed_sources", None) or [],
            "home_route": getattr(r, "home_route", None) or "",
            # rp01: null = every report / every price level
            "report_keys": _known(_nullable_list(getattr(r, "report_keys", None)), _report_keys()),
            "price_type_ids": _known(_nullable_list(getattr(r, "price_type_ids", None)), price_ids),
            "max_discount_pct": (float(r.max_discount_pct) if getattr(r, "max_discount_pct", None) is not None
                                 else None)}


@router.get("/roles")
async def list_roles(db: AsyncSession = Depends(get_db),
                     current: Employee = Depends(get_current_employee)):
    await assert_can_read_roles(db, current)
    rows = (await db.execute(select(Role).where(Role.org_id == current.org_id))).scalars().all()
    price_ids = await _org_price_ids(db, current.org_id)
    return {"items": [_ser_role(r, price_ids) for r in rows]}


async def assert_can_read_roles(db: AsyncSession, current: Employee) -> None:
    for code in ROLE_READERS:
        if await has_perm(db, current, code):
            return
    raise HTTPException(403, "You don't have access to roles")


class RoleIn(BaseModel):
    name: str
    permissions: dict = {}          # {code: bool}; without a template, omitted => off
    template: Optional[str] = None  # seed from a template
    location_scope: str = "all"
    location_ids: list[str] = []
    # Build 83 — record-level access conditions
    contact_scope: str = "all"      # all|own
    order_scope: str = "all"        # all|own
    warehouse_scope: str = "all"    # all|selected
    warehouse_ids: list[str] = []
    account_ids: list[str] = []     # empty = all accounts
    payroll_visibility_days: Optional[int] = None
    payroll_scope: str = "all"           # E3: own | all | selected (whose payroll the role sees)
    payroll_employee_ids: list[str] = []  # E3: the people when payroll_scope = selected
    hidden_status_keys: list[str] = []   # A5: order/estimate status keys this role can't view
    home_feed_sources: list[str] = []    # Home-feed signals this role sees ([] = all)
    home_route: Optional[str] = None      # landing page for this role ("" / None = Home)
    max_discount_pct: Optional[float] = Field(None, ge=0, le=100)  # al1a1: None = the shop's approval limit
    report_keys: Optional[list[str]] = None      # rp01: the reports this role may open (None = all)
    price_type_ids: Optional[list[str]] = None   # rp01: the price levels this role may use (None = all)


_SCOPE_FIELDS = ("location_scope", "location_ids", "contact_scope", "order_scope", "warehouse_scope",
                 "warehouse_ids", "account_ids", "payroll_visibility_days", "hidden_status_keys",
                 "home_feed_sources", "home_route", "payroll_scope", "payroll_employee_ids",
                 "max_discount_pct", "report_keys", "price_type_ids")


def _apply_scope(r: Role, data: "RoleIn") -> None:
    for field, value in (("contact_scope", data.contact_scope),
                         ("order_scope", data.order_scope),
                         ("warehouse_scope", data.warehouse_scope)):
        if value not in ("all", "own", "selected"):
            raise HTTPException(422, f"{field} must be all|own|selected")
        setattr(r, field, value)
    r.warehouse_ids = data.warehouse_ids or None
    r.account_ids = data.account_ids or None
    r.payroll_visibility_days = data.payroll_visibility_days
    if data.payroll_scope not in ("all", "own", "selected"):
        raise HTTPException(422, "payroll_scope must be all|own|selected")
    r.payroll_scope = data.payroll_scope
    r.payroll_employee_ids = (list(dict.fromkeys(data.payroll_employee_ids))
                              if data.payroll_scope == "selected" else None)
    r.hidden_status_keys = data.hidden_status_keys or None
    r.home_feed_sources = data.home_feed_sources or None
    r.home_route = (data.home_route or "").strip() or None
    cap = data.max_discount_pct
    if cap is not None and not (0 <= cap <= 100):
        raise HTTPException(422, "Max discount must be between 0 and 100%")
    r.max_discount_pct = cap
    r.report_keys = data.report_keys
    r.price_type_ids = data.price_type_ids


def _nullable_list(v) -> Optional[list]:
    """None stays None (no limit); anything else is the id list."""
    return None if v is None else _id_list(v)


def _report_keys() -> list:
    from backend.routers.reports import catalog_keys
    return catalog_keys()


async def _org_price_ids(db: AsyncSession, org_id: str, active_only: bool = False) -> set:
    from backend.models import PriceType
    q = select(PriceType.id).where(PriceType.org_id == org_id)
    if active_only:
        q = q.where(PriceType.active == True)  # noqa: E712
    return set((await db.execute(q)).scalars().all())


def _known(ids: Optional[list], known) -> Optional[list]:
    """A saved list without entries that no longer exist (a report taken off the list, a deleted
    price level). None stays None; `known` None = not checked."""
    if ids is None or known is None:
        return ids
    return [i for i in ids if i in known]


async def _check_lists(db: AsyncSession, org_id: str, data: "RoleIn", role: Optional[Role] = None) -> "RoleIn":
    """rp01: report keys must be on the Reports list, price levels this shop's. An entry the role
    already had that no longer exists (a report since removed, a deleted price level) is dropped
    quietly, so an old role still saves; only a newly added unknown one is refused."""
    update = {}
    for field, known, what in (("report_keys", set(_report_keys()), "report"),
                               ("price_type_ids", await _org_price_ids(db, org_id), "price level")):
        sent = getattr(data, field)
        if sent is None:
            continue
        ids = list(dict.fromkeys(i for i in sent if i))
        had = set(_id_list(getattr(role, field, None))) if role is not None else set()
        unknown = [i for i in ids if i not in known and i not in had]
        if unknown:
            raise HTTPException(422, ("Unknown report: " + ", ".join(sorted(unknown))) if field == "report_keys"
                                else f"One of the selected {what}s doesn't exist")
        update[field] = [i for i in ids if i in known]
    return data.model_copy(update=update) if update else data


def _require_some(data: "RoleIn") -> None:
    """An empty list would be "none at all": refused, like a location-limited role with no locations."""
    if data.report_keys is not None and not data.report_keys:
        raise HTTPException(422, "Pick at least one report, or allow all reports")
    if data.price_type_ids is not None and not data.price_type_ids:
        raise HTTPException(422, "Pick at least one price level, or allow all price levels")


async def _keep_hidden_entries(db: AsyncSession, editor: Optional[Role], role: Optional[Role],
                               data: "RoleIn") -> "RoleIn":
    """rp01: an editor limited to some reports or price levels hands out only what's on their own
    list. They can't widen a role to "all", can't add what they don't have, and can't take away
    what they can't see: entries the role already has outside the editor's list are kept (the role
    editor doesn't show them). A role that had all of them keeps all of them when the editor leaves
    every one of theirs ticked."""
    if editor is None:
        return data
    update = {}
    for field, what in (("report_keys", "reports"), ("price_type_ids", "price levels")):
        mine_raw = getattr(editor, field, None)
        if mine_raw is None:
            continue
        mine = set(_id_list(mine_raw))
        theirs = getattr(data, field, None)
        refused = HTTPException(403, f"You can't give a role {what} you don't have")
        if role is None:
            if theirs is None or not set(theirs) <= mine:
                raise refused
            continue
        before = getattr(role, field, None)
        if theirs is None:
            if before is None:
                continue                   # unchanged: it had all of them and keeps them
            raise refused
        everything = (_report_keys() if field == "report_keys"
                      else sorted(await _org_price_ids(db, role.org_id, active_only=True))) if before is None else None
        hidden = [i for i in (everything if before is None else _id_list(before)) if i not in mine]
        if set(theirs) - mine - set(hidden):
            raise refused
        merged = list(dict.fromkeys([*theirs, *hidden]))
        if before is None and set(everything) <= set(merged):
            merged = None
        update[field] = merged
    return data.model_copy(update=update) if update else data


async def _check_locations(db: AsyncSession, org_id: str, data: "RoleIn") -> "RoleIn":
    """A role limited to "selected" locations must name at least one, all of them this shop's
    (F1: an empty list was read as "every location" by some screens and "none" by others)."""
    if data.location_scope not in ("all", "selected"):
        raise HTTPException(422, "location_scope must be all|selected")
    if data.location_scope != "selected":
        return data
    ids = list(dict.fromkeys(i for i in (data.location_ids or []) if i))
    if not ids:
        raise HTTPException(422, "Pick at least one location for a role limited to selected locations")
    from backend.models import Location
    found = (await db.execute(select(func.count()).select_from(Location).where(
        Location.org_id == org_id, Location.id.in_(ids)))).scalar() or 0
    if found != len(ids):
        raise HTTPException(422, "One of the selected locations doesn't exist")
    return data.model_copy(update={"location_ids": ids})


def _validate(perms: dict):
    errors = permission_errors(perms)
    if errors:
        raise HTTPException(422, "; ".join(errors))


# ── No self-widening ──────────────────────────────────────────────────────────
# Whoever edits roles (anyone but the owner) can only hand out what they have themselves,
# can't loosen record/location limits they're under, and can't edit their own role.
_NARROW = {"own", "selected"}


async def _editor_role(db: AsyncSession, current: Employee) -> Optional[Role]:
    from backend.services.auth import is_shop_owner
    if await is_shop_owner(db, current):
        return None                 # the owner: no limits to stay within
    if not current.role_id:
        from backend.services.scoping import _no_role
        return _no_role()           # no role isn't the owner (launch B10): nothing to hand out
    role = (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()
    if role is None:
        raise HTTPException(403, "Your role is missing; ask the owner")
    return role


PAYROLL_ACCESS = ("can_view_payroll", "can_manage_payroll")


def _assert_scope_not_wider(editor: Role, data: "RoleIn", *, grants_payroll: bool = True,
                            lists: bool = True) -> None:
    """`grants_payroll`: whether the role being given out can see anyone's payroll at all. A role
    without payroll rights has nothing for its payroll scope to widen, so it isn't compared."""
    fields = ["order_scope", "contact_scope", "warehouse_scope", "location_scope"]
    if grants_payroll:
        fields.append("payroll_scope")
    for field in fields:
        if (getattr(editor, field, None) or "all") in _NARROW and (getattr(data, field, None) or "all") not in _NARROW:
            raise HTTPException(403, f"You can't give a role wider access than your own ({field.replace('_', ' ')})")
    mine = getattr(editor, "payroll_scope", "all") if grants_payroll else "all"
    if mine == "own" and getattr(data, "payroll_scope", "all") != "own":
        raise HTTPException(403, "You can't give a role wider access than your own (payroll scope)")
    if mine == "selected":
        if getattr(data, "payroll_scope", "all") != "selected":
            raise HTTPException(403, "You can only give a role payroll access to people your own role covers")
        if not set(data.payroll_employee_ids or []) <= set(editor.payroll_employee_ids or []):
            raise HTTPException(403, "You can't give a role payroll access to people outside your own")
    if getattr(editor, "location_scope", "all") == "selected":
        mine = set(_id_list(editor.location_ids))
        if not set(data.location_ids or []) <= mine:
            raise HTTPException(403, "You can't give a role locations you don't have")
    # SEC-03 (final review): the kind of scope isn't enough, the actual lists count too.
    # Cashboxes: an empty list means every till, so a till-limited editor must name a subset.
    my_accounts = set(_id_list(getattr(editor, "account_ids", None)))
    if my_accounts:
        theirs = set(_id_list(getattr(data, "account_ids", None)))
        if not theirs or not theirs <= my_accounts:
            raise HTTPException(403, "You can't give a role cashboxes you don't have")
    # Warehouses: a limited editor (any scope but "all", see scoping.allowed_warehouses) can only
    # hand out warehouses on their own list.
    if (getattr(editor, "warehouse_scope", None) or "all") != "all":
        if not set(_id_list(getattr(data, "warehouse_ids", None))) <= set(_id_list(editor.warehouse_ids)):
            raise HTTPException(403, "You can't give a role warehouses you don't have")
    # rp01: reports and price levels: a limited editor hands out only what's on their own list.
    # Editing a role checks them in _keep_hidden_entries instead (which also keeps the entries the
    # editor can't see), so guard_role_change passes lists=False.
    if lists:
        for field, what in (("report_keys", "reports"), ("price_type_ids", "price levels")):
            mine = getattr(editor, field, None)
            if mine is None:
                continue
            theirs = getattr(data, field, None)
            if theirs is None or not set(_id_list(theirs)) <= set(_id_list(mine)):
                raise HTTPException(403, f"You can't give a role {what} you don't have")
    # Hidden statuses: whatever the editor can't see stays hidden for the role they give out.
    missing = set(_id_list(getattr(editor, "hidden_status_keys", None))) - set(
        _id_list(getattr(data, "hidden_status_keys", None)))
    if missing:
        raise HTTPException(403, "You can't give a role access to statuses hidden from you: "
                                 + ", ".join(sorted(missing)))


def _id_list(v) -> list:
    """A role's id list, whether stored as JSON text (location_ids) or a JSON column."""
    if not v:
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return [i for i in v if i] if isinstance(v, (list, tuple, set)) else []


async def guard_role_change(db: AsyncSession, current: Employee, role: Optional[Role],
                            new_perms: dict, data: Optional["RoleIn"] = None) -> dict:
    """Check (and for a new role, cap) a role change. Returns the permissions to save."""
    editor = await _editor_role(db, current)
    if editor is None:
        return new_perms
    if role is not None and role.id == editor.id:
        raise HTTPException(403, "You can't change your own role. Ask the owner or another manager.")
    held = {c for c in STORED_CODES if role_allows(editor, c)}
    if role is None:
        # A new role: anything the editor doesn't have is simply left off.
        new_perms = {c: (v and c in held) for c, v in new_perms.items()}
    else:
        before = {c for c in STORED_CODES if role_allows(role, c)}
        added = {c for c, v in new_perms.items() if v and c not in before}
        beyond = sorted(added - held)
        if beyond:
            raise HTTPException(403, f"You can't grant permissions you don't have: {', '.join(beyond)}")
        # A right the role has no value for follows others (role_allows: LATER_FOLLOWS and the
        # like), so turning those on could hand it out without it being sent ("Run marketing
        # campaigns" follows "Manage company settings"). Compare what the role can really do: a
        # right it gains that way and the editor doesn't have is saved as off.
        from types import SimpleNamespace
        after = SimpleNamespace(permissions=new_perms, perms_explicit=True)
        for c in sorted(STORED_CODES - before - held):
            if c not in new_perms and role_allows(after, c):
                new_perms[c] = False
    if data is not None:
        _assert_scope_not_wider(editor, data, grants_payroll=any(new_perms.get(c) for c in PAYROLL_ACCESS),
                                lists=False)
        _assert_cap_not_wider(editor, data, role)
    return new_perms


def _assert_cap_not_wider(editor: Role, data: "RoleIn", role: Optional[Role]) -> None:
    """al1a1: an editor with a discount cap can't hand out a higher one, or none at all (a cap
    the role already has and that isn't being changed is left alone)."""
    mine = getattr(editor, "max_discount_pct", None)
    theirs = getattr(data, "max_discount_pct", None)
    if mine is None:
        return
    current = getattr(role, "max_discount_pct", None) if role is not None else None
    if role is not None and (None if current is None else float(current)) == (None if theirs is None else float(theirs)):
        return
    if theirs is None or float(theirs) > float(mine):
        raise HTTPException(403, f"You can't give a role a bigger discount limit than your own ({float(mine):g}%)")


@router.post("/roles", status_code=201)
async def create_role(data: RoleIn, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_manage_roles"))):
    _validate(data.permissions)
    if data.template and data.template not in TEMPLATES:
        raise HTTPException(422, f"Unknown template. Valid: {list(TEMPLATES)}")
    await require_unique_name(db, Role, current.org_id, data.name, "role")
    data = await _check_locations(db, current.org_id, data)
    data = await _check_lists(db, current.org_id, data)
    data = await _keep_hidden_entries(db, await _editor_role(db, current), None, data)
    _require_some(data)
    perms = new_role_permissions(data.template, data.permissions)
    perms = await guard_role_change(db, current, None, perms, data)
    r = Role(org_id=current.org_id, name=data.name, permissions=perms, perms_explicit=True,
             location_scope=data.location_scope,
             location_ids=json.dumps(data.location_ids) if data.location_ids else None)
    _apply_scope(r, data)
    db.add(r)
    await db.flush()
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="role.create",
                       entity_type="role", entity_id=r.id, diff={"name": r.name, "permissions": perms})
    await db.commit()
    await db.refresh(r)
    return _ser_role(r, await _org_price_ids(db, current.org_id))


@router.put("/roles/{role_id}")
async def update_role(role_id: str, data: RoleIn, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_manage_roles"))):
    r = (await db.execute(select(Role).where(
        Role.id == role_id, Role.org_id == current.org_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Role not found")
    _validate(data.permissions)
    await require_unique_name(db, Role, current.org_id, data.name, "role", exclude_id=r.id, current_name=r.name)
    # A field the client didn't send keeps its current value. Defaulting it to "all" would quietly
    # widen a restricted role (the old role editor never sent location or account limits).
    current_vals = _ser_role(r, await _org_price_ids(db, current.org_id))
    missing = {k: current_vals[k] for k in _SCOPE_FIELDS if k not in data.model_fields_set}
    if missing:
        data = RoleIn(**{**data.model_dump(), **missing})
    data = await _check_locations(db, current.org_id, data)
    data = await _check_lists(db, current.org_id, data, r)
    if r.id != getattr(current, "role_id", None):      # own role: refused below (guard_role_change)
        data = await _keep_hidden_entries(db, await _editor_role(db, current), r, data)
    _require_some(data)
    # Codes the editor didn't send keep their current value (the role is an explicit allow-list).
    make_explicit(r)
    merged = {**(r.permissions or {}), **{k: bool(v) for k, v in data.permissions.items()}}
    merged = await guard_role_change(db, current, r, merged, data)
    r.name = data.name
    r.permissions = merged
    r.perms_explicit = True
    r.location_scope = data.location_scope
    r.location_ids = json.dumps(data.location_ids) if data.location_ids else None
    _apply_scope(r, data)
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="role.update",
                       entity_type="role", entity_id=r.id, diff={"name": r.name, "permissions": merged})
    await db.commit()
    from backend.core.cost_redaction import invalidate_role
    invalidate_role(r.id)
    return _ser_role(r, await _org_price_ids(db, current.org_id))


@router.delete("/roles/{role_id}")
async def delete_role(role_id: str, db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(require_perm("can_manage_roles"))):
    r = (await db.execute(select(Role).where(
        Role.id == role_id, Role.org_id == current.org_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(404, "Role not found")
    # People without a role have full access, so never orphan anyone: move them first.
    from backend.models import Employee as _E
    from backend.models import Invite as _I
    used = (await db.execute(select(func.count()).select_from(_E).where(_E.role_id == r.id))).scalar() or 0
    invited = (await db.execute(select(func.count()).select_from(_I).where(_I.role_id == r.id, _I.accepted_at.is_(None)))).scalar() or 0
    if used or invited:
        raise HTTPException(409, f"{used + invited} {'person uses' if used + invited == 1 else 'people use'} this role. Give them another role first.")
    await audit.record(db, org_id=current.org_id, actor_id=current.id, action="role.delete",
                       entity_type="role", entity_id=r.id, diff={"name": r.name})
    await db.delete(r)
    await db.commit()
    return {"ok": True}


# ── Build 83: employee groups (separate from roles) ──────────────────────────
from backend.models import EmployeeGroup  # noqa: E402


def _ser_group(g: EmployeeGroup) -> dict:
    return {"id": g.id, "name": g.name, "member_ids": g.member_ids or []}


@router.get("/groups")
async def list_groups(db: AsyncSession = Depends(get_db),
                      current: Employee = Depends(get_current_employee)):
    rows = (await db.execute(select(EmployeeGroup).where(
        EmployeeGroup.org_id == current.org_id))).scalars().all()
    return {"items": [_ser_group(g) for g in rows]}


class GroupIn(BaseModel):
    name: str
    member_ids: list[str] = []


@router.post("/groups", status_code=201)
async def create_group(data: GroupIn, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm("can_manage_roles"))):
    g = EmployeeGroup(org_id=current.org_id, name=data.name, member_ids=data.member_ids)
    db.add(g)
    await db.commit()
    await db.refresh(g)
    return _ser_group(g)


@router.put("/groups/{group_id}")
async def update_group(group_id: str, data: GroupIn, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm("can_manage_roles"))):
    g = (await db.execute(select(EmployeeGroup).where(
        EmployeeGroup.id == group_id, EmployeeGroup.org_id == current.org_id))).scalar_one_or_none()
    if not g:
        raise HTTPException(404, "Group not found")
    g.name = data.name
    g.member_ids = data.member_ids
    await db.commit()
    return _ser_group(g)


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str, db: AsyncSession = Depends(get_db),
                       current: Employee = Depends(require_perm("can_manage_roles"))):
    g = (await db.execute(select(EmployeeGroup).where(
        EmployeeGroup.id == group_id, EmployeeGroup.org_id == current.org_id))).scalar_one_or_none()
    if g:
        await db.delete(g)
        await db.commit()
    return {"ok": True}
