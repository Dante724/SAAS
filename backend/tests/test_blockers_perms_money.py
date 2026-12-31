"""Launch blockers — money-movement authorization & validation (deep-test 2026-12-27).

Each test reproduces a confirmed blocker:
  B-03  a technician (stock rights only) can pay suppliers from any till/bank, with no balance floor
  B-04  a "return to supplier" can add made-up cash to the till (no supplier, any unit cost)
  B-05  deleting a paid job auto-refunds the customer even without refund rights
  B-09  the hidden "work share" / booked-hours line fields multiply commission
  H-43  the owner can deactivate their own (last owner) account and lock the shop out
"""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Account, Supplier
from backend.tests.test_sec_e_scope import _person, _role  # noqa: F401
from backend.tests.test_writeoff_edit_restores_layers import _loc, _part, _receive

pytestmark = pytest.mark.asyncio


# technician: the stock-keeping role every tech has — no finance, no refund rights.
TECH = {
    "can_manage_inventory": True, "can_create_tickets": True, "can_edit_tickets": True,
    "can_add_services": True, "can_add_products": True, "can_delete_orders": True,
    "can_view_item_prices": True,
}
# a finance clerk who may record expenses but may not manage accounts (so: no overdraft).
FINANCE = {"can_create_expenses": True, "can_view_cashbox": True}


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _account(client, h, name="Till"):
    return (await client.post("/api/cash/accounts", json={"name": name, "is_company": True},
                              headers=h)).json()["id"]


async def _tech(client, db, org, loc):
    rid = await _role(db, org, "Tech", perms_explicit=True, permissions=dict(TECH))
    _id, H, _ = await _person(client, db, org, loc, rid, f"Tech{uuid.uuid4().hex[:3]}")
    return H


# ── B-03 ─────────────────────────────────────────────────────────────────────
async def test_b03_technician_cannot_pay_a_supplier(client, tenant, db):
    me = await _me(client, tenant)
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    H = await _tech(client, db, me["org_id"], loc)
    sid = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    acc = await _account(client, tenant)
    r = await client.post(f"/api/suppliers/{sid}/pay",
                          json={"amount": 50, "account_id": acc}, headers=H)
    assert r.status_code == 403, r.text


async def test_b03_supplier_payment_cannot_overdraw_without_right(client, tenant, db):
    me = await _me(client, tenant)
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    rid = await _role(db, me["org_id"], "Clerk", perms_explicit=True, permissions=dict(FINANCE))
    _, H, _ = await _person(client, db, me["org_id"], loc, rid, f"Clerk{uuid.uuid4().hex[:3]}")
    sid = (await client.post("/api/suppliers", json={"name": "Acme2"}, headers=tenant)).json()["id"]
    acc = await _account(client, tenant, "Bank")
    # give the account 100 and make us owe the supplier 300
    arow = (await db.execute(select(Account).where(Account.id == acc))).scalar_one()
    arow.balance = 100.0
    srow = (await db.execute(select(Supplier).where(Supplier.id == sid))).scalar_one()
    srow.balance = 300.0
    await db.commit()
    # within the balance: fine
    r = await client.post(f"/api/suppliers/{sid}/pay", json={"amount": 60, "account_id": acc}, headers=H)
    assert r.status_code == 200, r.text
    # would drive the account below zero: refused for a role without the accounts right
    r = await client.post(f"/api/suppliers/{sid}/pay", json={"amount": 200, "account_id": acc}, headers=H)
    assert r.status_code == 409, r.text


# ── B-04 ─────────────────────────────────────────────────────────────────────
async def test_b04_technician_cannot_take_a_cash_supplier_refund(client, tenant, db):
    me = await _me(client, tenant)
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    H = await _tech(client, db, me["org_id"], loc)
    sid = (await client.post("/api/suppliers", json={"name": "S"}, headers=tenant)).json()["id"]
    acc = await _account(client, tenant)
    pid = await _part(client, tenant)
    r = await client.post("/api/stock-docs/returns", headers=H, json={
        "location_id": loc, "supplier_id": sid, "settlement": "cash", "account_id": acc,
        "lines": [{"part_id": pid, "qty": 1, "unit_cost": 99999}]})
    assert r.status_code == 403, r.text


async def test_b04_cash_return_needs_a_supplier(client, tenant):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    acc = await _account(client, tenant)
    pid = await _part(client, tenant)
    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "location_id": loc, "settlement": "cash", "account_id": acc,
        "lines": [{"part_id": pid, "qty": 1, "unit_cost": 10}]})
    assert r.status_code == 422, r.text


async def test_b04_return_unit_cost_cannot_exceed_recorded_cost(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant)
    assert (await _receive(client, tenant, loc, pid, 10, 4)).status_code == 200
    sid = (await client.post("/api/suppliers", json={"name": "S2"}, headers=tenant)).json()["id"]
    # inflated credit is refused
    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "location_id": loc, "supplier_id": sid, "settlement": "balance",
        "lines": [{"part_id": pid, "qty": 1, "unit_cost": 99999}]})
    assert r.status_code == 422, r.text
    # the true cost still works
    r = await client.post("/api/stock-docs/returns", headers=tenant, json={
        "location_id": loc, "supplier_id": sid, "settlement": "balance",
        "lines": [{"part_id": pid, "qty": 1, "unit_cost": 4}]})
    assert r.status_code == 201, r.text


# ── B-05 ─────────────────────────────────────────────────────────────────────
async def test_b05_delete_paid_job_without_refund_right_is_blocked(client, tenant, db):
    me = await _me(client, tenant)
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    H = await _tech(client, db, me["org_id"], loc)
    cid = (await client.post("/api/clients", json={"name": "Cust"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc,
                                                   "complaint": "x"}, headers=tenant)).json()["id"]
    assert (await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "labour", "kind": "service", "description": "Fix",
        "qty": 1, "unit_price": 100})).status_code in (200, 201)
    acc = await _account(client, tenant)
    pay = await client.post(f"/api/cash/orders/{oid}/pay",
                            json={"method": "cash", "account_id": acc, "amount": 100}, headers=tenant)
    assert pay.status_code in (200, 201), pay.text
    # the technician can delete jobs, but must not refund money they aren't allowed to refund
    r = await client.post(f"/api/orders/{oid}/archive", headers=H,
                          json={"reason": "oops", "refund": True})
    assert r.status_code == 403, r.text


# ── B-09 ─────────────────────────────────────────────────────────────────────
async def test_b09_work_share_and_booked_hours_are_validated(client, tenant):
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "C"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc,
                                                   "complaint": "x"}, headers=tenant)).json()["id"]
    base = {"line_type": "labour", "kind": "service", "description": "Fix", "qty": 1,
            "unit_price": 100, "technician_id": None}
    # work share far outside 0–100%
    r = await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={**base, "work_share": 510})
    assert r.status_code == 422, r.text
    # negative booked hours
    r = await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={**base, "booked_hours": -5})
    assert r.status_code == 422, r.text
    # a real split still works
    r = await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={**base, "work_share": 0.5})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    line_id = body.get("line_id") or (body["lines"][-1]["id"] if "lines" in body else body["id"])
    # the patch path is guarded too
    r = await client.patch(f"/api/orders/{oid}/lines/{line_id}", headers=tenant, json={"work_share": 510})
    assert r.status_code == 422, r.text


# ── H-43 ─────────────────────────────────────────────────────────────────────
async def test_h43_owner_cannot_deactivate_own_account_via_delete(client, tenant):
    me = await _me(client, tenant)
    r = await client.delete(f"/api/staff/employees/{me['id']}", headers=tenant)
    assert r.status_code == 409, r.text


async def test_h43_owner_cannot_deactivate_own_account_via_patch(client, tenant):
    me = await _me(client, tenant)
    r = await client.patch(f"/api/staff/employees/{me['id']}", headers=tenant, json={"active": False})
    assert r.status_code == 409, r.text
