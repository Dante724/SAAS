"""Costs on printed documents and the supplier scorecard follow the viewer's permissions.

The cost-redaction middleware strips cost fields from JSON by name, but a printed PDF is built from
plain lists and bytes it never sees, and the supplier scorecard returned a couple of money fields
under names the middleware doesn't know. A role without the purchase-price right could open the
purchase-order / write-off / return / stocktake PDFs (cost and total columns) and read a supplier's
spend, balance and price trend. Each now requires that right for the money part; the rest of the
document (quantities, counts, delivery stats) still prints for anyone who can open the screen.
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import PurchaseOrder, PurchaseReturn, Stocktake, WriteOff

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
