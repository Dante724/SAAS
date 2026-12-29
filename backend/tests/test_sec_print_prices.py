"""Costs on printed documents and the supplier scorecard follow the viewer's permissions.

The cost-redaction middleware strips cost fields from JSON by name, but a printed PDF is built from
plain lists and bytes it never sees, and the supplier scorecard returned a couple of money fields
under names the middleware doesn't know. A role without the purchase-price right could open the
purchase-order / write-off / return / stocktake PDFs (cost and total columns) and read a supplier's
spend, balance and price trend. Each now requires that right for the money part; the rest of the
document (quantities, counts, delivery stats) still prints for anyone who can open the screen.
"""
import json
import uuid

import pytest
from sqlalchemy import select

from backend.models import PurchaseOrder, PurchaseReturn, Stocktake, StockTransfer, WriteOff

pytestmark = pytest.mark.asyncio

# What render_document was asked to draw, captured so a test can read the columns a role would get.
_cap: list = []


@pytest.fixture(autouse=True)
def _capture_render(monkeypatch):
    _cap.clear()

    def fake(**kw):
        _cap.append(kw)
        return b"%PDF-1.4\n%redaction-test\n"

    monkeypatch.setattr("backend.services.printing.render_document", fake)


async def _org(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()["org_id"]


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _no_price_headers(client, db, org):
    """A fresh role WITHOUT the purchase-price right (but allowed to open the screens)."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    role = Role(org_id=org, name=f"NP {uuid.uuid4().hex[:4]}", perms_explicit=True,
                permissions={"can_view_inventory": True, "can_manage_inventory": True,
                             "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    email = f"np-{uuid.uuid4().hex[:6]}@x.dev"
    db.add(Employee(org_id=org, name="No price", email=email, password_hash=hash_password("pw-123456789"),
                    active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-123456789"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def _print(client, h, path):
    _cap.clear()
    r = await client.get(path, headers=h)
    assert r.status_code == 200, (path, r.text)
    return _cap[-1]


async def test_supplier_performance_hides_money_from_a_no_price_role(client, tenant, db):
    org = await _org(client, tenant)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    owner = (await client.get(f"/api/suppliers/{sid}/performance", headers=tenant)).json()
    assert {"total_spend", "balance", "price_trend"} <= set(owner)     # the owner sees the money
    H = await _no_price_headers(client, db, org)
    nc = (await client.get(f"/api/suppliers/{sid}/performance", headers=H)).json()
    for k in ("total_spend", "balance", "price_trend"):
        assert k not in nc, k
    assert "on_time_pct" in nc and "total_pos" in nc                   # delivery analytics still come through


async def test_purchase_order_pdf_drops_cost_columns_for_a_no_price_role(client, tenant, db):
    org, loc = await _org(client, tenant), await _loc(client, tenant)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    po = PurchaseOrder(org_id=org, supplier_id=sid, location_id=loc, po_number="PO-SEC")
    db.add(po)
    await db.commit()
    path = f"/api/print/purchase-order/{po.id}"
    owner = await _print(client, tenant, path)
    assert "Unit cost" in owner["headers"] and "Total" in owner["headers"]
    np = await _print(client, await _no_price_headers(client, db, org), path)
    assert "Unit cost" not in np["headers"] and "Total" not in np["headers"]
    assert np.get("totals") is None


async def test_purchase_order_pdf_combines_blank_line_rule_with_no_price_redaction(client, tenant, db):
    """Combined 392 + 383 (B6 #6) on one PO: a role that can see costs gets a blank (no agreed price)
    line printed as "" — never 0.00 — while a typed cost prints as itself; a role without the
    purchase-price right gets no unit-cost / total columns and no grand total at all."""
    from backend.models import POLine
    org, loc = await _org(client, tenant), await _loc(client, tenant)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    pid = (await client.post("/api/catalog/products", json={"name": "Screen", "sku": "SCR-1", "sell_price": 99},
                             headers=tenant)).json()["id"]
    po = PurchaseOrder(org_id=org, supplier_id=sid, location_id=loc, po_number="PO-MIX")
    db.add(po)
    await db.flush()
    db.add(POLine(org_id=org, po_id=po.id, part_id=pid, qty_ordered=2, unit_cost=None))   # blank: no agreed price
    db.add(POLine(org_id=org, po_id=po.id, part_id=pid, qty_ordered=3, unit_cost=5))       # a typed cost
    await db.commit()
    path = f"/api/print/purchase-order/{po.id}"

    owner = await _print(client, tenant, path)
    assert "Unit cost" in owner["headers"] and "Total" in owner["headers"]
    blank = next(r for r in owner["rows"] if r[2] == "2")
    typed = next(r for r in owner["rows"] if r[2] == "3")
    assert blank[3] == "" and blank[4] == ""                 # 383: a blank line is empty, not 0.00
    assert typed[3] == "5.00" and typed[4] == "15.00"        # a typed cost still prints

    np = await _print(client, await _no_price_headers(client, db, org), path)
    assert "Unit cost" not in np["headers"] and "Total" not in np["headers"]   # 392: columns gone
    assert np.get("totals") is None
    assert all(len(r) == 3 for r in np["rows"])              # each row is just name / sku / qty


async def test_write_off_pdf_drops_the_cost_column_but_keeps_the_comment(client, tenant, db):
    org = await _org(client, tenant)
    doc = WriteOff(org_id=org, number="WO-SEC")
    db.add(doc)
    await db.commit()
    path = f"/api/print/write-offs/{doc.id}"
    owner = await _print(client, tenant, path)
    assert "Unit cost" in owner["headers"]
    np = await _print(client, await _no_price_headers(client, db, org), path)
    assert "Unit cost" not in np["headers"]
    assert "Comment" in np["headers"]                 # the non-cost columns still print
    assert np.get("totals") is None


async def test_return_pdf_drops_cost_columns_for_a_no_price_role(client, tenant, db):
    org = await _org(client, tenant)
    doc = PurchaseReturn(org_id=org, number="RET-SEC")
    db.add(doc)
    await db.commit()
    path = f"/api/print/returns/{doc.id}"
    owner = await _print(client, tenant, path)
    assert "Unit cost" in owner["headers"] and "Total" in owner["headers"]
    np = await _print(client, await _no_price_headers(client, db, org), path)
    assert "Unit cost" not in np["headers"] and "Total" not in np["headers"]


async def test_stocktake_pdf_drops_the_value_column_but_keeps_the_count(client, tenant, db):
    org, loc = await _org(client, tenant), await _loc(client, tenant)
    doc = Stocktake(org_id=org, location_id=loc, kind="full", status="posted")
    db.add(doc)
    await db.commit()
    path = f"/api/print/stocktakes/{doc.id}"
    owner = await _print(client, tenant, path)
    assert "Value" in owner["headers"]
    np = await _print(client, await _no_price_headers(client, db, org), path)
    assert "Value" not in np["headers"]
    assert "Variance" in np["headers"] and "Counted" in np["headers"]   # the count still prints


async def _new_loc(client, h, name):
    return (await client.post("/api/staff/locations", json={"name": name}, headers=h)).json()["id"]


async def test_print_routes_404_for_a_place_the_viewer_cant_reach(client, tenant, db):
    # IDOR: the write-off / return / transfer PDFs loaded by id only, so someone limited to one place
    # could open another's document by guessing the id (its list already hides it). Now 404, like the list.
    from backend.models import Warehouse
    from backend.tests.test_scoping_crm_chat import _scoped_login
    org = await _org(client, tenant)
    loc1 = await _loc(client, tenant)
    loc2 = await _new_loc(client, tenant, "Far")
    loc3 = await _new_loc(client, tenant, "Iso")
    wh = {}
    for loc, nm in ((loc1, "Main WH"), (loc2, "Far WH")):
        w = Warehouse(org_id=org, name=nm, kind="product", scope="location", location_id=loc, is_default=True)
        db.add(w)
        await db.flush()
        wh[loc] = w.id
    wo = WriteOff(org_id=org, number="WO-ACC", warehouse_id=wh[loc1])
    ret = PurchaseReturn(org_id=org, number="RET-ACC", warehouse_id=wh[loc1])
    tr = StockTransfer(org_id=org, transfer_number="TR-ACC", from_location_id=loc1, to_location_id=loc3, status="draft")
    db.add_all([wo, ret, tr])
    await db.commit()
    # a person who can reach only loc2 (the Far warehouse) — not loc1 or loc3
    P = (await _scoped_login(client, db, org, email=f"sc-{uuid.uuid4().hex[:6]}@x.dev",
                             warehouse_scope="selected", warehouse_ids=[wh[loc2]],
                             location_scope="selected", location_ids=json.dumps([loc2])))[0]
    for path in (f"/api/print/write-offs/{wo.id}", f"/api/print/returns/{ret.id}", f"/api/print/transfers/{tr.id}"):
        assert (await client.get(path, headers=tenant)).status_code == 200, path    # owner reaches everything
        assert (await client.get(path, headers=P)).status_code == 404, path         # the far-only role cannot
