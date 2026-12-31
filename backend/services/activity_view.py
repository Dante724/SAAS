"""Reading the activity log: one function for the activity list, the SIEM export and the API.

- Location scope: a viewer whose role is limited to some locations sees those locations' rows,
  plus shop-wide rows (no location: people, roles, settings) only when they made them themselves
  (owner call 2, the switch below).
- Pay: without can_view_pay_in_activity_log the values under a row's pay_keys read
  {"hidden": true}; the row itself is still listed ("pay details hidden"), never dropped.
- Names: one query for every person on the page (actors and approvers), one for API keys, one for
  locations. Keyset paging on (created_at, id), newest first.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime

from sqlalchemy import and_, or_, select

# Owner call 2: does a location-limited viewer see shop-wide rows (role edits, settings) made by
# others? False = only their own.
SCOPED_VIEWERS_SEE_SHOP_WIDE = False

PAY_RIGHT = "can_view_pay_in_activity_log"
HIDDEN = {"hidden": True}


def redact_pay(values, pay_keys) -> object:
    """values with every pay key's value hidden ("*" = all of them)."""
    if not pay_keys or not isinstance(values, dict):
        return values
    if "*" in pay_keys:
        return {k: HIDDEN for k in values}
    return {k: (HIDDEN if k in pay_keys else v) for k, v in values.items()}


# Audit snapshots of these entities are purchasing/stock documents, where a "total"/"amount" means
# cost; for every other entity a total is sell-side (revenue) and stays visible.
_COST_DOC_TYPES = frozenset({
    "purchase_order", "po", "purchase_orders", "posting", "postings", "purchase_return",
    "purchase_returns", "return", "returns", "write_off", "write_offs", "stocktake", "stocktakes",
    "supplier", "suppliers", "part", "parts", "product", "products", "stock_movement", "stock_level",
    # line- and batch-level rows of the same purchasing/stock documents (audit writes one row per
    # table): each carries a product's own buying cost in total/amount/value/unit_cost, so a no-price
    # role must not read them either. Supplier-owed money (client_ledger_entries) is deliberately NOT
    # here — that is visible with the price OR the finance right and stays for a finance role. Sale /
    # order / invoice lines are selling prices, not costs, and are not here.
    "po_lines", "purchase_return_lines", "write_off_lines", "posting_lines",
    "stocktake_lines", "stocktake_serials", "stock_transfer_lines", "stock_transfers",
    "stock_item_batches", "stock_movements", "stock_levels",
    # an asset↔product conversion snapshots the device's buying price in its metadata_json
    "asset_product_conversions",
})
# The document money fields that reveal cost on a purchasing/stock snapshot (COST_KEYS are stripped
# everywhere regardless; these are the extras that are only cost in that context).
_DOC_MONEY = frozenset({
    "subtotal", "total", "total_cost", "charges", "charges_total", "supplier_invoice_total",
    "freight_capitalised", "shipment_freight", "amount", "value", "cost", "price_paid",
    "net_value", "surplus_value", "shortage_value",
})
# Tables where only SOME money fields are product cost — the rest of the row is sell-side and stays.
# Used instead of the whole _DOC_MONEY set, so e.g. a customer return keeps its refund amount and tax.
_DOC_COST_FIELDS = {
    "client_returns": frozenset({"cost"}),      # cost of the goods brought back; keep amount + tax
}
# Supplier-owed money. Visible with the purchase-price OR the finance right (owner rule), so it is
# dropped only for a viewer who holds NEITHER. Keyed by the stored table/entity name.
_SUPPLIER_MONEY = {
    "supplier": frozenset({"balance"}),
    "suppliers": frozenset({"balance"}),
    "client_ledger_entries": frozenset({"amount"}),   # only when the ledger party is a supplier
    "transaction": frozenset({"amount", "balance_after"}),   # only a supplier-payment transaction
}


def _strip_costs(obj, money_fields):
    """Drop cost/margin fields (COST_KEYS) at any depth, plus the extra money fields named for this
    row — document totals that mean cost here, a supplier balance, a supplier-ledger amount."""
    from backend.services.redact import COST_KEYS
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in COST_KEYS or k in money_fields:
                continue
            out[k] = _strip_costs(v, money_fields)
        return out
    if isinstance(obj, list):
        return [_strip_costs(v, money_fields) for v in obj]
    return obj


def _cursor(created_at, row_id) -> str:
    raw = json.dumps([created_at.isoformat() if created_at else None, row_id])
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str):
    try:
        ts, rid = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return datetime.fromisoformat(ts), str(rid)
    except Exception:  # noqa: BLE001
        from fastapi import HTTPException
        raise HTTPException(422, "That page link is no longer valid. Reload the list.")


async def viewer_locations(db, viewer) -> list | None:
    """The location ids a viewer is limited to, or None for the whole shop."""
    from backend.models import Role
    from backend.services.auth import is_shop_owner
    if not getattr(viewer, "role_id", None) or await is_shop_owner(db, viewer):
        return None
    role = (await db.execute(select(Role).where(Role.id == viewer.role_id))).scalar_one_or_none()
    if role is None or (getattr(role, "location_scope", "all") or "all") != "selected":
        return None
    try:
        return [i for i in json.loads(role.location_ids or "[]") if i]
    except ValueError:
        return []


async def list_activity(db, viewer, *, entity_type=None, entity_id=None, action=None, actor_id=None,
                        source=None, location_id=None, since=None, until=None, q=None, cursor=None,
                        limit: int = 50) -> dict:
    from backend.models import ApiKey, AuditLog, Employee, Location, Organisation
    from backend.services import activity_text
    from backend.services.auth import has_perm

    org_id = viewer.org_id
    can_pay = await has_perm(db, viewer, PAY_RIGHT)
    from backend.services.redact import can_see_costs, can_see_supplier_money
    can_cost = await can_see_costs(db, viewer)
    can_supplier = await can_see_supplier_money(db, viewer)   # price OR finance
    qy = select(AuditLog).where(AuditLog.org_id == org_id)
    locs = await viewer_locations(db, viewer)
    if locs is not None:
        shop_wide = AuditLog.location_id.is_(None)
        if not SCOPED_VIEWERS_SEE_SHOP_WIDE:
            shop_wide = and_(shop_wide, AuditLog.actor_id == viewer.id)
        qy = qy.where(or_(AuditLog.location_id.in_(locs or [""]), shop_wide))
    if entity_type:     # the curated rows' name ("client") and the automatic rows' table ("clients")
        from backend.db.activity import table_for
        qy = qy.where(AuditLog.entity_type.in_({entity_type, table_for(entity_type) or entity_type}))
    for col, val in ((AuditLog.entity_id, entity_id),
                     (AuditLog.action, action), (AuditLog.actor_id, actor_id),
                     (AuditLog.source, source), (AuditLog.location_id, location_id)):
        if val:
            qy = qy.where(col == val)
    if since:
        qy = qy.where(AuditLog.created_at >= since)
    if until:
        qy = qy.where(AuditLog.created_at < until)
    if q:
        like = f"%{q.strip()[:60]}%"
        qy = qy.where(or_(AuditLog.subject.ilike(like), AuditLog.action.ilike(like)))
    if cursor:
        ts, rid = _decode_cursor(cursor)
        qy = qy.where(or_(AuditLog.created_at < ts, and_(AuditLog.created_at == ts, AuditLog.id < rid)))
    rows = (await db.execute(qy.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                             .limit(limit + 1))).scalars().all()
    more = len(rows) > limit
    rows = rows[:limit]

    # Which contact-ledger rows belong to a supplier (so their amount follows the supplier-money rule,
    # while a customer's ledger amount stays). Resolved once for the page, and only when it matters.
    supplier_cids: set = set()
    if not can_supplier:
        from backend.models import Supplier
        cids = {snap.get("client_id") for r in rows if r.entity_type == "client_ledger_entries"
                for snap in [(r.after or r.before or {})] if isinstance(snap, dict) and snap.get("client_id")}
        if cids:
            supplier_cids = set((await db.execute(select(Supplier.client_id).where(
                Supplier.org_id == org_id, Supplier.client_id.in_(cids)))).scalars().all())

    people = {i for r in rows for i in (r.actor_id, r.approver_id) if i}
    names = {i: n for i, n in (await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == org_id, Employee.id.in_(sorted(people)))))} if people else {}
    key_ids = {r.api_key_id for r in rows if r.api_key_id}
    key_names = {i: n for i, n in (await db.execute(select(ApiKey.id, ApiKey.name).where(
        ApiKey.org_id == org_id, ApiKey.id.in_(sorted(key_ids)))))} if key_ids else {}
    loc_ids = {r.location_id for r in rows if r.location_id}
    loc_names = {i: n for i, n in (await db.execute(select(Location.id, Location.name).where(
        Location.org_id == org_id, Location.id.in_(sorted(loc_ids)))))} if loc_ids else {}
    currency = (await db.execute(select(Organisation.currency_code).where(
        Organisation.id == org_id))).scalar_one_or_none() if rows else None

    # Unlock codes in form values are masked when a row is written; rows from before that are masked
    # here, on the way out. The stored row is never touched.
    from backend.db import activity
    policy = activity.policy
    codes = activity.code_keys_from((await db.execute(activity.code_keys_q({org_id}))).all()).get(org_id, frozenset()) \
        if any(policy.has_form_values(r.before, r.after, r.diff) for r in rows) else frozenset()

    items = []
    for r in rows:
        r_diff, r_before, r_after = (policy.mask_codes(v, codes) for v in (r.diff, r.before, r.after))
        pay_keys = r.pay_keys or []
        hidden = bool(pay_keys) and not can_pay
        # A role without the purchase-price right must not read costs back out of an audit snapshot.
        # COST_KEYS are stripped everywhere; a purchasing/stock document also loses its money totals
        # (cost there), a named table loses only its cost field (keeping sell-side amounts), and a
        # viewer with neither the price nor the finance right loses supplier-owed money too. A sell-side
        # order/sale/invoice total is left alone.
        if can_cost:
            diff_v, before_v, after_v = r_diff, r_before, r_after
        else:
            fields = set(_DOC_MONEY) if r.entity_type in _COST_DOC_TYPES else set()
            fields |= _DOC_COST_FIELDS.get(r.entity_type, frozenset())
            if not can_supplier:
                et = r.entity_type
                snap = r.after or r.before or {}
                diff = r.diff if isinstance(r.diff, dict) else {}
                if et in ("supplier", "suppliers"):
                    fields |= _SUPPLIER_MONEY["supplier"]
                elif et == "client_ledger_entries":
                    if isinstance(snap, dict) and snap.get("client_id") in supplier_cids:
                        fields |= _SUPPLIER_MONEY["client_ledger_entries"]
                elif et in ("transaction", "transactions"):
                    # a cashbox transaction that is a supplier payment / its reversal is supplier money;
                    # a customer payment (ref_type "client") is not and stays.
                    if (isinstance(snap, dict) and snap.get("ref_type") == "supplier_payment") or "supplier_id" in diff:
                        fields |= _SUPPLIER_MONEY["transaction"]
            diff_v = _strip_costs(r_diff, fields)
            before_v = _strip_costs(r_before, fields)
            after_v = _strip_costs(r_after, fields)
        items.append({
            "id": r.id, "action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id,
            "actor_id": r.actor_id,
            "actor": names.get(r.actor_id, "—") if r.actor_id else "system",
            "actor_type": r.actor_type, "api_key_id": r.api_key_id,
            "source": r.source, "source_detail": r.source_detail,
            "location_id": r.location_id, "location": loc_names.get(r.location_id),
            "subject": r.subject,
            "diff": redact_pay(diff_v, pay_keys) if hidden else diff_v,
            "before": redact_pay(before_v, pay_keys) if hidden else before_v,
            "after": redact_pay(after_v, pay_keys) if hidden else after_v,
            "reason": r.reason, "approver_id": r.approver_id,
            "approver": names.get(r.approver_id) if r.approver_id else None,
            "pay_hidden": hidden,
            "summary": activity_text.render(r, names, can_pay, currency, key_names, pay_hidden=hidden),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })
    nxt = _cursor(rows[-1].created_at, rows[-1].id) if more and rows else None
    return {"items": items, "next_cursor": nxt}
