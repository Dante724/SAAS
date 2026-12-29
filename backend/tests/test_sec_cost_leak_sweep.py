"""Whole-app cost-leak sweep (392).

Plants a handful of unmistakable cost values, seeds the documents that carry them (product, PO with a
freight charge, receipt, supplier payment → balance, write-off, return, stocktake, asset), then reads
every cost-bearing surface as two roles that may NOT see purchase prices and asserts none of the
planted numbers — nor a money figure derived only from them — comes back. It's the regression net that
sits over the per-route tests (print, reports, returns, stocktake, audit, finance, supplier scorecard):
if a new endpoint ever echoes a cost to a no-price role, this trips.

Roles:
  • noprice  — every right EXCEPT can_view_purchase_price (so it keeps finance + profit)
  • desk     — a view-only role without purchase-price, finance or payroll rights

A planted value is a cost (COST / CHARGE / ASSET and their line multiples) that no role here may read.
Supplier balances are deliberately NOT planted as leaks: the owner-approved rule is that supplier money
is visible with the price OR the finance right, and both roles above still hold one of those on the
routes that are finance-gated.
"""
import re
import uuid

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.asyncio

COST, CHARGE, ASSET = 37.13, 13.37, 612.83           # unmistakable, non-integer, two decimals
# the planted cost and every figure a response could build out of it alone
PLANTED = {COST, CHARGE, ASSET, round(5 * COST, 2), round(5 * COST + CHARGE, 2), round(COST + CHARGE, 2)}


def _leaks(text: str) -> set:
    """Planted cost values that appear as standalone numbers in the response text."""
    found = set()
    for m in re.finditer(r"(?<![\w.])\d[\d,]*\.\d+", text):
        try:
            v = round(float(m.group(0).replace(",", "")), 2)
        except ValueError:
            continue
        if v in PLANTED:
            found.add(v)
    return found


async def _login(client, db, org, name, perms):
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    role = Role(org_id=org, name=f"{name} {uuid.uuid4().hex[:4]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"{uuid.uuid4().hex[:8]}@x.dev"
    db.add(Employee(org_id=org, name=name, email=email, password_hash=hash_password("pw-123456789"),
                    active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-123456789"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def _seed(client, H):
    """Create the cost-bearing documents; return the ids the sweep reads back."""
    ids = {}
    me = (await client.get("/api/auth/me", headers=H)).json()
    ids["org"] = me["org_id"]
    ids["loc"] = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    ids["sup"] = (await client.post("/api/suppliers", json={"name": "Acme Parts", "email": "a@acme.dev"}, headers=H)).json()["id"]
    ids["part"] = (await client.post("/api/catalog/products",
                 json={"name": "Idle screen", "sku": "IDLE-1", "sell_price": 99, "cost_price": COST,
                       "supplier_id": ids["sup"], "min_stock": 50}, headers=H)).json()["id"]
    po = (await client.post("/api/inventory/po", json={"supplier_id": ids["sup"], "location_id": ids["loc"],
          "on_credit": True, "lines": [{"part_id": ids["part"], "qty_ordered": 5, "unit_cost": COST}]}, headers=H)).json()
    ids["po"] = po.get("po_id") or po.get("id")
    await client.patch(f"/api/inventory/po/{ids['po']}", json={"charges": [{"label": "Shipping", "amount": CHARGE}]}, headers=H)
    await client.post(f"/api/inventory/po/{ids['po']}/receive", json={"lines": []}, headers=H)
    for route, key in (("/api/stock-docs/write-offs", "wo"), ("/api/stock-docs/returns", "ret")):
        body = {"location_id": ids["loc"], "lines": [{"part_id": ids["part"], "qty": 1}]}
        if key == "ret":
            body["supplier_id"] = ids["sup"]
        else:
            body["reason"] = "Broken"
        r = await client.post(route, json=body, headers=H)
        ids[key] = (r.json() or {}).get("id") if r.status_code < 400 else None
    st = (await client.post("/api/stocktake", json={"location_id": ids["loc"]}, headers=H)).json().get("id")
    ids["st"] = st
    if st:
        for ln in (await client.get(f"/api/stocktake/{st}/lines", headers=H)).json().get("items", []):
            if ln.get("part_id") == ids["part"]:
                await client.patch(f"/api/stocktake/{st}/lines/{ln['id']}", json={"counted_qty": 1}, headers=H)
        await client.post(f"/api/stocktake/{st}/post", json={}, headers=H)
    r = await client.post("/api/assets", json={"owner_type": "company", "brand": "Bosch", "model": "Kiosk",
                                               "purchase_price": ASSET}, headers=H)
    ids["asset"] = (r.json() or {}).get("id") if r.status_code < 400 else None
    acct = (await client.get("/api/cash/accounts", headers=H)).json()["items"][0]["id"]
    await client.post(f"/api/suppliers/{ids['sup']}/pay", json={"amount": 50, "account_id": acct}, headers=H)
    return ids


def _urls(ids):
    """The PRODUCT-cost surfaces to read, with the seeded ids filled in; None ids are skipped.

    These carry a product's own buying cost (unit cost, cost columns, stock value, PO line totals),
    which needs the purchase-price right on every route — so NO role here may read a planted value.

    Deliberately NOT swept here: supplier-owed money (the supplier scorecard/ledger, the audit log's
    ledger entries, the finance summary). The owner-approved rule is that supplier money is visible
    with the price OR the finance right, and both roles below hold finance — so a planted number that
    has become a supplier-owed figure is legitimately visible to them there. Those surfaces have their
    own tests (test_sec_print_prices, test_144ah_po_approval, the finance-summary/FinanceHub tests).
    """
    u = [
        "/api/inventory/parts", f"/api/inventory/parts/{ids['part']}",
        "/api/inventory/po", f"/api/inventory/po/{ids['po']}",
        "/api/stock-docs/write-offs", "/api/stock-docs/returns",
        "/api/assets",
        "/api/reports/run/sold_products", "/api/reports/run/provided_services",
        "/api/reports/run/stock_valuation", "/api/reports/run/stock_levels",
        "/api/reports/run/assortment", "/api/reports/run/dead_stock",
        "/api/reports/export-csv/sold_products", "/api/reports/export-csv/stock_levels",
    ]
    for key, path in (("st", "/api/stocktake/{}"), ("asset", "/api/assets/{}")):
        if ids.get(key):
            u.append(path.format(ids[key]))
    return u


async def test_no_cost_value_reaches_a_no_price_role(client, tenant, db):
    ids = await _seed(client, tenant)

    from backend.services.permissions import ALL_CODES
    allp = {k: True for k in ALL_CODES}
    roles = {
        "noprice": await _login(client, db, ids["org"], "noprice", {**allp, "can_view_purchase_price": False}),
        "desk": await _login(client, db, ids["org"], "desk",
                             {k: True for k in ALL_CODES
                              if k.startswith("can_view") and k not in
                              ("can_view_purchase_price", "can_view_finance", "can_view_payroll")}),
    }

    # sanity: the owner CAN see a planted cost somewhere, so the probe values are really present
    owner_part = (await client.get(f"/api/inventory/parts/{ids['part']}", headers=tenant)).text
    assert _leaks(owner_part), "probe setup failed: the owner can't see the planted cost either"

    leaks = []
    for who, h in roles.items():
        for url in _urls(ids):
            r = await client.get(url, headers=h)
            if r.status_code >= 400:
                continue          # a route this role can't open is a different concern, not a leak
            got = _leaks(r.text)
            if got:
                leaks.append((who, url, sorted(got), r.text[:400]))
    assert not leaks, "cost values leaked to a no-price role:\n" + "\n".join(
        f"  {who} {url} saw {vals}" for who, url, vals, _ in leaks)


# ── Audit log ────────────────────────────────────────────────────────────────
# The audit log carries full before/after/diff snapshots of every write, so a product cost can ride
# in on a line- or batch-level row (po_lines, purchase_return_lines, write_off_lines, posting_lines,
# stock_item_batches, stock_movements). activity_view._strip_costs drops the cost fields there for a
# role without the purchase-price right — on BOTH audit exits, since the screen (/api/compliance/audit)
# and the SIEM export (/api/siem/audit.ndjson) read through the same list_activity. Supplier-owed money
# (client_ledger_entries.amount) stays, because supplier money is visible with the price OR finance right.

_LINE_DOCS = {"po_lines", "purchase_return_lines", "write_off_lines", "posting_lines",
              "stock_item_batches", "stock_movements"}
_COST_FIELDS = {"unit_cost", "cost_price", "avg_cost", "purchase_price", "landed_cost", "total_cost",
                "margin", "margin_pct", "profit", "cogs", "total", "amount", "value", "cost", "subtotal"}


def _cost_fields(obj) -> set:
    """Cost-bearing field names present (with a non-empty value) anywhere in a snapshot."""
    found = set()

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in _COST_FIELDS and v not in (None, "", 0, 0.0, "0", "0.00"):
                    found.add(k)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return found


def _audit_items(text_or_json, is_ndjson):
    import json
    if is_ndjson:
        return [json.loads(ln) for ln in text_or_json.splitlines() if ln.strip()]
    return text_or_json["items"]


def _has(it, key) -> bool:
    """Is `key` present (any value) anywhere in the row's diff / before / after?"""
    for part in ("after", "before", "diff"):
        o = it.get(part)
        if isinstance(o, dict) and key in o:
            return True
    return False


# line/batch audit rows the seed reliably produces — a wrong table name here must make the test fail,
# not pass silently, so the owner-presence check below asserts each one is actually in the log.
_EXPECTED_LINE_DOCS = {"po_lines", "purchase_return_lines", "write_off_lines", "stock_item_batches"}


async def test_audit_log_redaction(client, tenant, db):
    ids = await _seed(client, tenant)
    from backend.services.permissions import ALL_CODES
    allp = {k: True for k in ALL_CODES}
    # finance-but-no-price: may see supplier money, not product cost.
    finance = await _login(client, db, ids["org"], "finance", {**allp, "can_view_purchase_price": False})
    # neither price nor finance, but allowed to open the log (needs can_manage_settings).
    neither = await _login(client, db, ids["org"], "neither",
                           {**{k: True for k in ALL_CODES if k.startswith("can_view")
                               and k not in ("can_view_purchase_price", "can_view_finance", "can_view_payroll")},
                            "can_manage_settings": True})

    exits = (("/api/compliance/audit?limit=500", False), ("/api/siem/audit.ndjson?limit=500", True))
    for url, is_ndjson in exits:
        for who, h in (("finance", finance), ("neither", neither)):
            r = await client.get(url, headers=h)
            assert r.status_code == 200, (who, url, r.text[:200])
            items = _audit_items(r.json() if not is_ndjson else r.text, is_ndjson)
            supplier_amts, supplier_bal_shown = [], False
            for it in items:
                et = it.get("entity_type")
                snap = {"diff": it.get("diff"), "before": it.get("before"), "after": it.get("after")}
                # product cost is hidden from BOTH roles on every line/batch doc
                if et in _LINE_DOCS:
                    bad = _cost_fields(snap)
                    assert not bad, f"{who} {url}: product cost {bad} left on a {et} audit row"
                if et in ("suppliers", "supplier") and _has(it, "balance"):
                    supplier_bal_shown = True
                if et == "client_ledger_entries" and (it.get("after") or {}).get("ref_type") == "supplier_payment":
                    amt = (it.get("after") or {}).get("amount")
                    if amt is not None:
                        supplier_amts.append(amt)
            if who == "finance":   # price OR finance → supplier money stays
                assert supplier_amts, f"{url}: supplier ledger amount wrongly hidden from a finance role"
                assert supplier_bal_shown, f"{url}: supplier balance wrongly hidden from a finance role"
            else:                  # neither right → supplier money gone, but the log still opens
                assert not supplier_amts, f"{url}: supplier ledger amount leaked to a neither-right role"
                assert not supplier_bal_shown, f"{url}: supplier balance leaked to a neither-right role"

    # a price role still sees line costs (nothing is blanket-removed) AND each expected line doc is present
    owner_items = (await client.get("/api/compliance/audit?limit=500", headers=tenant)).json()["items"]
    present = {it.get("entity_type") for it in owner_items}
    missing = _EXPECTED_LINE_DOCS - present
    assert not missing, f"setup: expected line-doc audit rows never appeared (a wrong table name?): {missing}"
    assert any(_cost_fields({"diff": it.get("diff"), "before": it.get("before"), "after": it.get("after")})
               for it in owner_items if it.get("entity_type") in _LINE_DOCS), \
        "a price role should still see line costs in the audit log"


async def test_audit_log_client_return_keeps_refund_hides_cost(client, tenant, db):
    """A customer return (client_returns) carries the refund amount + tax (sell side, kept) and the
    cost of the returned goods (product cost, hidden from a no-price role) — only "cost" is stripped."""
    from datetime import datetime

    from backend.models import AuditLog
    from backend.services.permissions import ALL_CODES
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    # naive UTC — the created_at column is TIMESTAMP WITHOUT TIME ZONE (asyncpg rejects a tz-aware value)
    db.add(AuditLog(org_id=org, action="client_return.created", entity_type="client_returns",
                    entity_id="cr-test", actor_type="staff", source="staff",
                    created_at=datetime.utcnow(),
                    after={"cost": 37.13, "amount": 99.0, "tax": 9.0, "reason": "changed mind"}))
    await db.commit()

    h = await _login(client, db, org, "noprice", {k: True for k in ALL_CODES if k != "can_view_purchase_price"})
    row = next(it for it in (await client.get("/api/compliance/audit?limit=500", headers=h)).json()["items"]
               if it.get("entity_type") == "client_returns")
    assert not _has(row, "cost"), "the cost of returned goods leaked to a no-price role"
    assert _has(row, "amount") and _has(row, "tax"), "the refund amount/tax were wrongly hidden (sell side)"

    owner_row = next(it for it in (await client.get("/api/compliance/audit?limit=500", headers=tenant)).json()["items"]
                     if it.get("entity_type") == "client_returns")
    assert _has(owner_row, "cost"), "a price role should still see the returned-goods cost"


def _txn_rows(items, ref_type):
    """Cashbox-transaction audit rows (automatic 'transactions' or hand-written 'transaction') whose
    supplier/customer nature matches ref_type — a supplier payment, or a reversal carrying supplier_id."""
    out = []
    for it in items:
        if it.get("entity_type") not in ("transaction", "transactions"):
            continue
        snap = it.get("after") or it.get("before") or {}
        diff = it.get("diff") if isinstance(it.get("diff"), dict) else {}
        if ref_type == "supplier_payment":
            if snap.get("ref_type") == "supplier_payment" or "supplier_id" in diff:
                out.append(it)
        elif snap.get("ref_type") == ref_type:
            out.append(it)
    return out


async def test_audit_log_supplier_payment_transaction(client, tenant, db):
    """A cashbox transaction that is a supplier payment (or its reversal) is supplier money: hidden
    from a viewer with neither the price nor the finance right, shown to a finance role. A customer
    payment on the same table is NOT supplier money and keeps its amount."""
    from datetime import datetime

    from sqlalchemy import select

    from backend.models import AuditLog, Transaction
    from backend.services.permissions import ALL_CODES
    ids = await _seed(client, tenant)          # includes a $50 supplier payment
    sup, org = ids["sup"], ids["org"]

    # reverse the supplier payment so a reversal transaction row exists too
    txn = (await db.execute(select(Transaction).where(
        Transaction.org_id == org, Transaction.ref_type == "supplier_payment",
        Transaction.ref_id == sup))).scalars().first()
    assert txn is not None, "setup: expected a supplier-payment transaction"
    rr = await client.post(f"/api/suppliers/{sup}/payments/{txn.id}/reverse",
                           headers=tenant, json={"reason": "paid the wrong amount"})
    assert rr.status_code < 400, rr.text

    # a customer payment on the same table (ref_type 'client') — must stay visible to everyone
    db.add(AuditLog(org_id=org, action="transaction.created", entity_type="transactions",
                    entity_id="cust-txn", actor_type="staff", source="staff", created_at=datetime.utcnow(),
                    after={"ref_type": "client", "txn_type": "income", "amount": 77.0, "balance_after": 120.0}))
    await db.commit()

    allp = {k: True for k in ALL_CODES}
    finance = await _login(client, db, org, "finance2", {**allp, "can_view_purchase_price": False})
    neither = await _login(client, db, org, "neither2",
                           {**{k: True for k in ALL_CODES if k.startswith("can_view")
                               and k not in ("can_view_purchase_price", "can_view_finance", "can_view_payroll")},
                            "can_manage_settings": True})

    for url, is_ndjson in (("/api/compliance/audit?limit=500", False), ("/api/siem/audit.ndjson?limit=500", True)):
        fin = await client.get(url, headers=finance)
        nei = await client.get(url, headers=neither)
        fin_items = _audit_items(fin.json() if not is_ndjson else fin.text, is_ndjson)
        nei_items = _audit_items(nei.json() if not is_ndjson else nei.text, is_ndjson)

        sup_fin = _txn_rows(fin_items, "supplier_payment")
        sup_nei = _txn_rows(nei_items, "supplier_payment")
        assert sup_fin, f"{url}: setup expected supplier-payment transaction rows"
        assert any(_has(it, "amount") for it in sup_fin), f"{url}: finance lost the supplier payment amount"
        for it in sup_nei:
            assert not _has(it, "amount") and not _has(it, "balance_after"), \
                f"{url}: a supplier payment's money leaked to a neither-right role"
            assert "50" not in (it.get("summary") or ""), \
                f"{url}: a supplier payment amount leaked into the summary sentence"

        cust_nei = _txn_rows(nei_items, "client")
        assert cust_nei and (cust_nei[0].get("after") or {}).get("amount") == 77.0, \
            f"{url}: a customer payment's amount was wrongly hidden from a neither-right role"
