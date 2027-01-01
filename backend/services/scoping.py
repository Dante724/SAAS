"""Build 83 — record-level access scoping (Orderry "access conditions").

Roles already gate *features* (can_x). This adds gating by *record*: a specialist
may be allowed to open work orders in general, yet only see the ones assigned to
them; a salesperson may only open the contacts they manage.

Design notes:
  * **Default-allow.** The owner, or scope left at "all", means no filtering. This
    matches `require_perm`'s semantics and keeps existing installs unchanged.
  * **Filters are applied at the query**, not after fetching, so pagination and
    counts stay correct.
  * Scoping restricts *visibility*, not *association*: an employee scoped to "own
    contacts" can still attach any client to an order (Orderry behaves the same) —
    they just can't browse the full contact list.
"""
import json
from typing import Optional

from sqlalchemy import or_

from backend.models import Client, Employee, Order, Role


async def role_for(db, current: Employee) -> Optional[Role]:
    """The caller's role for record scoping; None means no limits (the owner, an API key).
    Someone else with no role is not the owner (launch B10): they get the narrowest scope."""
    if not current.role_id:
        if getattr(current, "api_key_id", None):
            return None
        from backend.services.auth import is_shop_owner
        if await is_shop_owner(db, current):
            return None
        return _no_role()
    from sqlalchemy import select
    return (await db.execute(select(Role).where(Role.id == current.role_id))).scalar_one_or_none()


def _no_role() -> Role:
    """A stand-in (never saved) for a teammate without a role: no permissions, only their own
    jobs, contacts and pay, no warehouses."""
    return Role(name="No role", permissions={}, perms_explicit=True,
                order_scope="own", contact_scope="own", location_scope="all",
                warehouse_scope="selected", warehouse_ids=[], account_ids=None,
                payroll_scope="own", payroll_employee_ids=None, payroll_visibility_days=None,
                hidden_status_keys=None)


def _ids(value) -> list:
    """Role list fields are JSON, but location_ids is a legacy Text column that may
    hold a JSON string. Accept both."""
    if not value:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            return []
    return []


def scope_clients(q, role: Optional[Role], current: Employee):
    """Restrict a Client query to the contacts this employee may see."""
    return q.where(*client_conds(scope_of_role(role, current.id)))


def scope_orders(q, role: Optional[Role], current: Employee):
    """Restrict an Order query to the work orders this employee may see."""
    return q.where(*order_conds(scope_of_role(role, current.id)))


def allowed_locations(role: Optional[Role]) -> Optional[list]:
    """Locations a role may see and act on. None = all; [] = none (SEC-03: "selected" with
    nothing picked allows nothing)."""
    if not role or (role.location_scope or "all") != "selected":
        return None
    return _ids(role.location_ids)


def scope_sales(q, role: Optional[Role]):
    """SEC-06: restrict a counter-Sale query to the role's locations."""
    from backend.models import Sale
    allowed = allowed_locations(role)
    return q if allowed is None else q.where(Sale.location_id.in_(allowed))


def may_use_location(role: Optional[Role], location_id: Optional[str]) -> bool:
    allowed = allowed_locations(role)
    return allowed is None or location_id is None or location_id in allowed


def allowed_warehouses(role: Optional[Role]) -> Optional[list]:
    """Location ids this role may act on in inventory. None = all."""
    if not role or (role.warehouse_scope or "all") == "all":
        return None
    return _ids(role.warehouse_ids)


def may_use_warehouse(role: Optional[Role], location_id: Optional[str]) -> bool:
    allowed = allowed_warehouses(role)
    if allowed is None or location_id is None:
        return True
    return location_id in allowed


def allowed_accounts(role: Optional[Role]) -> Optional[list]:
    """Cash accounts this role may see. None = all."""
    if not role or not role.account_ids:
        return None
    ids = _ids(role.account_ids)
    return ids or None


def may_use_account(role: Optional[Role], account_id: Optional[str]) -> bool:
    allowed = allowed_accounts(role)
    if allowed is None or account_id is None:
        return True
    return account_id in allowed


# Audit SEC-02 / FIN-05: the cashbox restriction used to hide accounts from one list only; every
# other read and every posting took any account id the caller sent. get_current_employee binds the
# caller's allowed accounts to the request's session, post_transaction (the one choke point every
# money movement goes through) refuses the others, and the cash reads filter by it. Sessions with
# no bound scope (webhooks, background jobs, public pay links, API keys) are unrestricted.
_ACCOUNT_SCOPE = "allowed_accounts"
ACCOUNT_FORBIDDEN = "Your role can't use this cashbox."


def bind_account_scope(db, allowed: Optional[list]) -> None:
    db.info[_ACCOUNT_SCOPE] = frozenset(allowed) if allowed is not None else None


def session_allowed_accounts(db) -> Optional[frozenset]:
    """The accounts the acting employee may use on this request, or None for all."""
    return db.info.get(_ACCOUNT_SCOPE)


def account_allowed(db, account_id: Optional[str]) -> bool:
    allowed = session_allowed_accounts(db)
    return allowed is None or account_id is None or account_id in allowed


def assert_account_allowed(db, account_id: Optional[str]) -> None:
    if not account_allowed(db, account_id):
        from fastapi import HTTPException
        raise HTTPException(403, ACCOUNT_FORBIDDEN)


def scope_accounts(q, db, column):
    """Restrict a query to rows whose `column` is an account this employee may use."""
    allowed = session_allowed_accounts(db)
    return q if allowed is None else q.where(column.in_(sorted(allowed)))


def payroll_cutoff(role: Optional[Role], today):
    """Earliest date an employee may see their own compensation, or None for no limit.
    `today` is the shop's calendar day (services.dates.shop_today)."""
    if not role or not role.payroll_visibility_days:
        return None
    from datetime import timedelta
    return today - timedelta(days=int(role.payroll_visibility_days))


async def can_view_client(db, current: Employee, client: Client) -> bool:
    return client_visible(await scope_for(db, current), client)


async def can_view_order(db, current: Employee, order: Order) -> bool:
    return order_visible(await scope_for(db, current), order)


OUT_OF_SCOPE_CONTACT = "You can only act on contacts within your access"


async def guard_record_scope(request, db, current: Employee) -> None:
    """Router-level guard: on any route whose path names an `{order_id}` or `{client_id}`,
    refuse (403) when the caller's role scope ("own orders/contacts only", allowed
    locations, hidden statuses) excludes that record. Before this, only a few GETs checked
    scope, so a restricted technician could assign, edit, message, bill or delete any order
    or client whose id they knew. Records of another org (or missing) are left to the
    endpoint, which 404s."""
    from sqlalchemy import select
    pp = request.path_params
    if pp.get("order_id"):
        order = (await db.execute(select(Order).where(
            Order.id == pp["order_id"], Order.org_id == current.org_id))).scalar_one_or_none()
        if order is not None and not await can_view_order(db, current, order):
            from fastapi import HTTPException
            raise HTTPException(403, "You can only act on work orders within your access")
    if pp.get("client_id"):
        client = (await db.execute(select(Client).where(
            Client.id == pp["client_id"], Client.org_id == current.org_id))).scalar_one_or_none()
        if client is not None and not await can_view_client(db, current, client):
            from fastapi import HTTPException
            raise HTTPException(403, OUT_OF_SCOPE_CONTACT)


# ── Security fix wave, PR E: one access scope per request ──────────────────────────────────────
# Every route that reads or acts on a job, an invoice, a chat, an inquiry or a photo asks the same
# question through these helpers: lists filter in SQL (no per-row checks), single records answer
# 404 for another shop or an unknown id and 403 (with a sentence saying what to do) when the
# record is outside the caller's role. The legacy helpers above are thin wrappers over this, so
# their behaviour is unchanged (tests/test_sec_e_scope.py::test_t0_parity_with_old_rules).
from dataclasses import dataclass  # noqa: E402

from sqlalchemy import and_, exists, false, select, true  # noqa: E402

OUT_OF_SCOPE_ORDER = ("This job is outside your access (another branch or another person's job). "
                      "Ask a manager who can see it, or ask the owner to widen your role.")
OUT_OF_SCOPE_CLIENT = ("This customer is managed by someone else. Ask them or a manager to help, "
                       "or ask the owner to widen your role.")
OUT_OF_SCOPE_LOCATION = ("Your role doesn't include this location. Pick one of your locations, or ask the "
                         "owner to add it to your role.")
OUT_OF_SCOPE_INVOICE = ("This invoice bills a job outside your access (another branch or another person's "
                        "job). Ask a manager who can see it, or ask the owner to widen your role.")
OUT_OF_SCOPE_INVOICE_EDIT = ("This invoice also bills a job outside your access, so only someone who can see "
                             "all of its jobs can change or cancel it. Ask a manager or the owner.")
OUT_OF_SCOPE_THREAD = ("This chat belongs to a customer or job outside your access. Ask a manager who can "
                       "see it, or ask the owner to widen your role.")
OUT_OF_SCOPE_LEAD = ("This inquiry belongs to another branch or another person. Ask a manager who can see "
                     "it, or ask the owner to widen your role.")
OUT_OF_SCOPE_MEDIA = ("This file belongs to a job or customer outside your access. Ask a manager who can "
                      "see it, or ask the owner to widen your role.")


def forbid(message: str):
    from backend.services.owned import problem
    return problem(403, message)


@dataclass(frozen=True)
class AccessScope:
    """What one person may see inside their shop. locations None = every location, empty = none."""
    employee_id: Optional[str]
    locations: Optional[frozenset]
    own_orders: bool = False
    own_contacts: bool = False
    hidden_statuses: frozenset = frozenset()

    @property
    def full(self) -> bool:
        return self.locations is None and not (self.own_orders or self.own_contacts or self.hidden_statuses)

    def places(self, location_id: Optional[str] = None):
        """The branches a figure covers, as services/home.places_for gives them: the one picked, else
        the role's own, or None for the whole shop."""
        return location_id or (None if self.locations is None else sorted(self.locations))


UNRESTRICTED = AccessScope(employee_id=None, locations=None)


def scope_limited(scope: AccessScope) -> bool:
    """B-06: a role that may see only its own work orders or its own contacts. Order-based reports
    and dashboards are narrowed to that person's own jobs; but shop-wide money / customer roll-ups
    (the owner analytics, build-your-own insights, whole-shop profit) have no per-person version, so
    a scope-limited role is refused them."""
    return bool(scope) and (scope.own_orders or scope.own_contacts)


SHOPWIDE_SCOPE_REFUSED = ("This covers the whole shop's money and customers. Your role only sees "
                          "its own work, so it can't open it. Ask the owner for broader access.")


async def assert_not_scope_limited(db, current) -> None:
    """403 when a role limited to its own work asks for a whole-shop money/customer aggregate (B-06)."""
    if scope_limited(await scope_for(db, current)):
        from fastapi import HTTPException
        raise HTTPException(403, SHOPWIDE_SCOPE_REFUSED)


def scope_of_role(role: Optional[Role], employee_id: Optional[str]) -> AccessScope:
    """The scope a role gives (no role = no record limits, as scope_orders always read it)."""
    if not role:
        return AccessScope(employee_id=employee_id, locations=None)
    # Optional attributes read defensively: callers (and tests) pass stub roles carrying only the
    # fields the old scope_orders read.
    locs = None
    if (getattr(role, "location_scope", None) or "all") == "selected":
        locs = frozenset(_ids(getattr(role, "location_ids", None)))   # SEC-03: selected with none = no locations
    return AccessScope(employee_id=employee_id, locations=locs,
                       own_orders=(getattr(role, "order_scope", None) or "all") == "own",
                       own_contacts=(getattr(role, "contact_scope", None) or "all") == "own",
                       hidden_statuses=frozenset(_ids(getattr(role, "hidden_status_keys", None))))


_SCOPE_CACHE = "access_scope"


async def scope_for(db, current) -> AccessScope:
    """This request's scope for `current`, worked out once per session. The shop owner and API keys
    (until PR B makes a key act as its creator) are unrestricted, as today."""
    if current is None or getattr(current, "api_key_id", None):
        return UNRESTRICTED
    session = getattr(db, "sync_session", db)
    cache = session.info.setdefault(_SCOPE_CACHE, {})
    hit = cache.get(current.id)
    if hit is not None:
        return hit
    from backend.services.rights import actor_role
    role, owner = await actor_role(db, current)
    scope = AccessScope(employee_id=current.id, locations=None) if owner else scope_of_role(role, current.id)
    cache[current.id] = scope
    return scope


# ── SQL filters for lists ──────────────────────────────────────────────────────────────────────
def own_order_cond(employee_id):
    """"Only work orders assigned to them" (owner 24 Dec 2026, Orderry's "My orders"): the person is
    the assigned technician or the manager. Unassigned work orders are not theirs."""
    return or_(Order.assigned_to_id == employee_id, Order.manager_id == employee_id)


def is_own_order(employee_id, order) -> bool:
    return employee_id is not None and employee_id in (order.assigned_to_id, getattr(order, "manager_id", None))


def order_conds(scope: AccessScope) -> list:
    conds = []
    if scope.own_orders:
        conds.append(own_order_cond(scope.employee_id))
    if scope.locations is not None:
        conds.append(Order.location_id.in_(sorted(scope.locations)))
    if scope.hidden_statuses:
        # A5: per-status VIEW ACL
        conds.append(Order.status.not_in(sorted(scope.hidden_statuses)))
    return conds


def client_conds(scope: AccessScope) -> list:
    # "own": clients I manage. Unmanaged clients stay visible only to full-access roles.
    return [Client.manager_id == scope.employee_id] if scope.own_contacts else []


def location_conds(column, scope: AccessScope, *, null_ok: bool = True) -> list:
    if scope.locations is None:
        return []
    cond = column.in_(sorted(scope.locations))
    return [or_(cond, column.is_(None)) if null_ok else cond]


def visible_orders_subq(scope: AccessScope, org_id: str):
    return select(Order.id).where(Order.org_id == org_id, *order_conds(scope))


def _my_clients_subq(scope: AccessScope, org_id: str):
    return select(Client.id).where(Client.org_id == org_id, *client_conds(scope))


def draft_conds(scope: AccessScope, org_id: str) -> list:
    """Agent messages waiting for an OK follow the job they are about. One about no job (an invoice
    without one, a customer not seen for a while) is for people who see the whole shop."""
    from backend.models import NotificationLog
    return [] if scope.full else [NotificationLog.order_id.in_(visible_orders_subq(scope, org_id))]


def invoice_conds(scope: AccessScope, org_id: str) -> list:
    """Invoices follow the jobs they bill (any one visible job is enough to list it); an invoice
    with no job follows contact scope."""
    if scope.full:
        return []
    from backend.models import Invoice, InvoiceOrder
    vis = visible_orders_subq(scope, org_id)
    linked = exists().where(InvoiceOrder.invoice_id == Invoice.id, InvoiceOrder.order_id.in_(vis))
    jobless = and_(Invoice.order_id.is_(None), ~exists().where(InvoiceOrder.invoice_id == Invoice.id))
    if scope.own_contacts:
        jobless = and_(jobless, or_(Invoice.client_id.is_(None),
                                    Invoice.client_id.in_(_my_clients_subq(scope, org_id))))
    return [or_(Invoice.order_id.in_(vis), linked, jobless)]


def payment_conds(scope: AccessScope, org_id: str) -> list:
    """Payments follow the job they are for (a visible job is enough); a payment with no job
    follows contact scope. Used by the reporting layer so a scoped role can't dump every
    payment (with its amounts and the customer behind it) through a report."""
    if scope.full:
        return []
    from backend.models import Payment
    linked = Payment.order_id.in_(visible_orders_subq(scope, org_id))
    jobless = Payment.order_id.is_(None)
    if scope.own_contacts:
        jobless = and_(jobless, or_(Payment.client_id.is_(None),
                                    Payment.client_id.in_(_my_clients_subq(scope, org_id))))
    return [or_(linked, jobless)]


def lead_conds(scope: AccessScope) -> list:
    """Inquiries: the role's branches (plus ones with no branch); "own contacts" = mine plus the
    unassigned ones (owner call E4)."""
    from backend.models import Lead
    conds = location_conds(Lead.location_id, scope)
    if scope.own_contacts:
        conds.append(or_(Lead.manager_id == scope.employee_id, Lead.manager_id.is_(None)))
    return conds


def thread_conds(scope: AccessScope, org_id: str) -> list:
    """Chats follow what they are attached to: the job, else the customer, else the inquiry. A chat
    from an unknown number stays visible to branch-limited desks (owner call E3), not to roles
    limited to their own contacts."""
    if scope.full:
        return []
    from backend.models import ChatThread, Lead
    no_order, no_client = ChatThread.order_id.is_(None), ChatThread.client_id.is_(None)
    by_client = true() if not scope.own_contacts else ChatThread.client_id.in_(_my_clients_subq(scope, org_id))
    leads = select(Lead.id).where(Lead.org_id == org_id, *lead_conds(scope))
    return [or_(
        ChatThread.order_id.in_(visible_orders_subq(scope, org_id)),
        and_(no_order, ChatThread.client_id.isnot(None), by_client),
        and_(no_order, no_client, ChatThread.lead_id.isnot(None), ChatThread.lead_id.in_(leads)),
        and_(no_order, no_client, ChatThread.lead_id.is_(None), false() if scope.own_contacts else true()),
    )]


# ── single records ─────────────────────────────────────────────────────────────────────────────
def order_visible(scope: AccessScope, order) -> bool:
    if scope.own_orders and not is_own_order(scope.employee_id, order):
        return False
    if scope.locations is not None and order.location_id not in scope.locations:
        return False   # SEC-03: an empty selection allows nothing
    if order.status in scope.hidden_statuses:
        return False
    return True


def client_visible(scope: AccessScope, client) -> bool:
    return not scope.own_contacts or client.manager_id == scope.employee_id


def lead_visible(scope: AccessScope, lead) -> bool:
    if scope.locations is not None and lead.location_id is not None and lead.location_id not in scope.locations:
        return False
    if scope.own_contacts and lead.manager_id not in (scope.employee_id, None):
        return False
    return True


async def require_order(db, current, order_id: Optional[str], *, label: str = "Work order"):
    """The job (this shop's), or 404; 403 when it is outside the caller's scope."""
    from fastapi import HTTPException
    order = None
    if order_id:
        order = (await db.execute(select(Order).where(
            Order.id == order_id, Order.org_id == current.org_id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, f"{label} not found")
    if not order_visible(await scope_for(db, current), order):
        raise forbid(OUT_OF_SCOPE_ORDER)
    return order


async def require_orders(db, current, ids) -> dict:
    """{id: Order} for the ids that are this shop's (unknown ids are dropped, as the callers always
    did); 403 naming the first job outside the caller's scope. One query."""
    ids = [i for i in (ids or []) if i]
    if not ids:
        return {}
    rows = (await db.execute(select(Order).where(
        Order.id.in_(ids), Order.org_id == current.org_id))).scalars().all()
    scope = await scope_for(db, current)
    by_id = {o.id: o for o in rows}
    for oid in ids:
        o = by_id.get(oid)
        if o is not None and not order_visible(scope, o):
            from backend.services.owned import problem
            raise problem(403, f"{o.order_number}: {OUT_OF_SCOPE_ORDER}")
    return by_id


async def require_client(db, current, client_id: Optional[str]):
    from fastapi import HTTPException
    c = None
    if client_id:
        c = (await db.execute(select(Client).where(
            Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Contact not found")
    if not client_visible(await scope_for(db, current), c):
        raise forbid(OUT_OF_SCOPE_CLIENT)
    return c


async def require_pickable_client(db, current, client_id: Optional[str]):
    """H-64: the client an own-contacts role may pick when *creating* an order or lead. Like
    Orderry's "Only own clients" and our own `lead_visible`, an unmanaged contact (manager_id
    None) is fair game and the creator becomes its manager; only a contact already managed by
    someone else is refused — so a walk-in a technician books in is allowed, but reaching into
    another person's customer is not."""
    from fastapi import HTTPException
    c = None
    if client_id:
        c = (await db.execute(select(Client).where(
            Client.id == client_id, Client.org_id == current.org_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Contact not found")
    scope = await scope_for(db, current)
    if scope.own_contacts and c.manager_id not in (scope.employee_id, None):
        raise forbid(OUT_OF_SCOPE_CLIENT)
    return c


async def invoice_visible(db, current, inv, *, write: bool = False) -> bool:
    """Reads, payments and sending need one billed job in scope; changing or cancelling needs all of
    them (owner call E5). An invoice with no job follows contact scope."""
    scope = await scope_for(db, current)
    if scope.full:
        return True
    from backend.models import InvoiceOrder
    oids = set((await db.execute(select(InvoiceOrder.order_id).where(
        InvoiceOrder.invoice_id == inv.id))).scalars().all())
    if inv.order_id:
        oids.add(inv.order_id)
    oids.discard(None)
    if not oids:
        if not scope.own_contacts or not inv.client_id:
            return True
        mgr = (await db.execute(select(Client.manager_id).where(Client.id == inv.client_id))).scalar_one_or_none()
        return mgr == scope.employee_id
    orders = (await db.execute(select(Order).where(
        Order.id.in_(sorted(oids)), Order.org_id == inv.org_id))).scalars().all()
    seen = [order_visible(scope, o) for o in orders]
    return all(seen) if write else any(seen)


async def require_invoice(db, current, invoice_id: Optional[str], *, write: bool = False, options=()):
    from fastapi import HTTPException

    from backend.models import Invoice
    inv = None
    if invoice_id:
        inv = (await db.execute(select(Invoice).where(
            Invoice.id == invoice_id, Invoice.org_id == current.org_id).options(*options))).scalar_one_or_none()
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    if not await invoice_visible(db, current, inv, write=False):
        raise forbid(OUT_OF_SCOPE_INVOICE)
    if write and not await invoice_visible(db, current, inv, write=True):
        raise forbid(OUT_OF_SCOPE_INVOICE_EDIT)
    return inv


async def thread_visible(db, current, thread) -> bool:
    scope = await scope_for(db, current)
    if scope.full:
        return True
    if thread.order_id:
        o = (await db.execute(select(Order).where(Order.id == thread.order_id))).scalar_one_or_none()
        return o is None or order_visible(scope, o)
    if thread.client_id:
        if not scope.own_contacts:
            return True
        c = (await db.execute(select(Client).where(Client.id == thread.client_id))).scalar_one_or_none()
        return c is not None and client_visible(scope, c)
    if thread.lead_id:
        from backend.models import Lead
        lead = (await db.execute(select(Lead).where(Lead.id == thread.lead_id))).scalar_one_or_none()
        return lead is None or lead_visible(scope, lead)
    return not scope.own_contacts


async def require_thread(db, current, thread_id: Optional[str], *, options=()):
    from fastapi import HTTPException

    from backend.models import ChatThread
    t = None
    if thread_id:
        t = (await db.execute(select(ChatThread).where(
            ChatThread.id == thread_id, ChatThread.org_id == current.org_id).options(*options)
            .execution_options(populate_existing=True))).scalar_one_or_none()   # fresh after a lock
    if t is None:
        raise HTTPException(404, "Thread not found")
    if not await thread_visible(db, current, t):
        raise forbid(OUT_OF_SCOPE_THREAD)
    return t


async def require_lead(db, current, lead_id: Optional[str]):
    from fastapi import HTTPException

    from backend.models import Lead
    lead = None
    if lead_id:
        lead = (await db.execute(select(Lead).where(
            Lead.id == lead_id, Lead.org_id == current.org_id))).scalar_one_or_none()
    if lead is None:
        raise HTTPException(404, "Inquiry not found")
    if not lead_visible(await scope_for(db, current), lead):
        raise forbid(OUT_OF_SCOPE_LEAD)
    return lead


async def assert_location(db, current, location_id: Optional[str]) -> None:
    """A location-limited role may only act on its own branches. No location = allowed."""
    if not location_id:
        return
    scope = await scope_for(db, current)
    if scope.locations is not None and location_id not in scope.locations:
        # a plain-string detail, as check_location_access always answered (API clients and the
        # app read it as text)
        from fastapi import HTTPException
        raise HTTPException(403, OUT_OF_SCOPE_LOCATION)
