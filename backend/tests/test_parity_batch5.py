"""Batch 5 — Payroll & Purchasing Orderry-parity HIGH findings (deep test 2026-12-27).

B-07  A manager with 'special commissions' could set a rule that pays themself (service route).
H-16  'Send to supplier' claimed Sent even when nothing could go out (no contact for the channel).
H-22  Counter (POS) sales earned no commission, only work orders did.
H-35  A printed payslip listed every pay entry ever, not the month shown on screen.

(H-37 — PO approval limit enforcement — is a security/consistency fix, not Orderry
parity, so it lives in its own PR: see test_security_po_approval_limit.py.)
"""
from datetime import date, datetime

import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C

PAY_RULE = {"can_view_labors": True, "can_edit_labors": True, "can_delete_labors": True,
            "can_config_exceptional_commissions": True}


async def _service(client, H, price=100.0):
    r = await client.post("/api/catalog/services", json={"name": "Diagnostics", "price": price}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── B-07: self-set service commission ─────────────────────────────────────────
@pytest.mark.asyncio
async def test_manager_cannot_set_own_service_commission(client, db):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "CatMgr", **PAY_RULE)
    M, mid = await C.staff(client, H, rid, location_id=loc, name="Mia")
    sid = await _service(client, H)

    # a rule that pays themself → refused
    r = await client.post(f"/api/catalog/services/{sid}/commissions",
                          json={"employee_id": mid, "calc_type": "percent", "amount": 100}, headers=M)
    assert r.status_code == 403, r.text
    # an all-staff rule (None) pays them too → refused for a non-owner
    r = await client.post(f"/api/catalog/services/{sid}/commissions",
                          json={"employee_id": None, "calc_type": "flat", "amount": 99999}, headers=M)
    assert r.status_code == 403, r.text

    # someone else's rule is fine
    rid2 = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid2, location_id=loc, name="Tom")
    r = await client.post(f"/api/catalog/services/{sid}/commissions",
                          json={"employee_id": tid, "calc_type": "percent", "amount": 10}, headers=M)
    assert r.status_code == 201, r.text
    other_id = r.json()["id"]

    # the owner may set a rule that pays the manager
    r = await client.post(f"/api/catalog/services/{sid}/commissions",
                          json={"employee_id": mid, "calc_type": "percent", "amount": 10}, headers=H)
    assert r.status_code == 201, r.text
    own_id = r.json()["id"]

    # the manager can't delete a rule that pays them either; someone else's is fine
    assert (await client.delete(f"/api/catalog/services/{sid}/commissions/{own_id}", headers=M)).status_code == 403
    assert (await client.delete(f"/api/catalog/services/{sid}/commissions/{other_id}", headers=M)).status_code == 200


@pytest.mark.asyncio
async def test_self_service_commission_refusal_is_logged(client, db):
    from backend.models import AuditLog
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "CatMgr", **PAY_RULE)
    M, mid = await C.staff(client, H, rid, location_id=loc, name="Mia")
    sid = await _service(client, H)
    assert (await client.post(f"/api/catalog/services/{sid}/commissions",
                              json={"employee_id": mid, "calc_type": "percent", "amount": 50},
                              headers=M)).status_code == 403
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == org, AuditLog.action == "payroll.refused"))).scalars().all()
    assert rows and rows[0].actor_id == mid


# ── H-16: PO send must not claim Sent when nothing can go out ─────────────────
async def _supplier(client, H, **extra):
    r = await client.post("/api/suppliers", json={"name": "Acme Parts", **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _po(client, H, loc, supplier_id, unit_cost=5.0, qty=1):
    pid = await C.product(client, H, loc)
    r = await client.post("/api/inventory/po", json={
        "supplier_id": supplier_id, "location_id": loc, "draft": True,
        "lines": [{"part_id": pid, "qty_ordered": qty, "unit_cost": unit_cost}]}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["po_id"]


@pytest.mark.asyncio
async def test_po_send_refused_when_no_contact_for_channel(client, db):
    H, org, loc = await C.shop(client)
    sup = await _supplier(client, H)                      # no email, no phone
    po_id = await _po(client, H, loc, sup)
    r = await client.post(f"/api/inventory/po/{po_id}/send", json={"channel": "email"}, headers=H)
    assert r.status_code == 422, r.text
    assert "email" in r.json()["detail"].lower()


@pytest.mark.asyncio
async def test_po_send_with_email_is_recorded(client, db):
    H, org, loc = await C.shop(client)
    sup = await _supplier(client, H, email="orders@acme.dev")
    po_id = await _po(client, H, loc, sup)
    r = await client.post(f"/api/inventory/po/{po_id}/send", json={"channel": "email"}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    # no email provider is connected here: kept in the inbox, and the answer says it didn't go out
    assert body.get("logged") is True and body.get("delivered") is False and "isn't set up" in body["message"]


# ── H-22: commission on counter (POS) sales ───────────────────────────────────
@pytest.mark.asyncio
async def test_commission_paid_on_counter_sale(client, db):
    from backend.models import EmployeeBalanceLedger as L
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Till", can_create_sales=True, can_take_payments=True)
    S, sid = await C.staff(client, H, rid, location_id=loc, name="Sam")
    pid = await C.product(client, H, loc, price=100.0, cost=40.0)
    acc = await C.account(client, H, "Till cash")

    # owner sets a product-sold rule that pays the seller 10%
    r = await client.post("/api/payroll/rules", json={
        "employee_id": sid, "name": "Battery", "event": "product_sold",
        "calc_type": "percent", "amount": 10, "coefficient": 1}, headers=H)
    assert r.status_code == 201, r.text

    r = await client.post("/api/sales", json={
        "lines": [{"kind": "product", "ref_id": pid, "description": "Battery", "qty": 1, "unit_price": 100.0}],
        "account_id": acc}, headers=S)
    assert r.status_code == 201, r.text
    sale_id = r.json()["id"]

    db.expire_all()
    rows = (await db.execute(select(L).where(
        L.org_id == org, L.employee_id == sid, L.event == "product_sold"))).scalars().all()
    assert rows, "no commission posted for the counter sale"
    assert abs(sum(float(e.amount or 0) for e in rows) - 10.0) < 0.01

    # voiding the sale claws the commission back
    assert (await client.delete(f"/api/sales/{sale_id}", headers=H)).status_code == 200
    db.expire_all()
    net = (await db.execute(select(L).where(
        L.org_id == org, L.employee_id == sid))).scalars().all()
    assert abs(sum(float(e.amount or 0) for e in net)) < 0.01, "commission not reversed on void"


# ── H-35: payslip scoped to the selected period ───────────────────────────────
@pytest.mark.asyncio
async def test_payslip_rows_scoped_to_month(client, db):
    from backend.models import EmployeeBalanceLedger as L
    from backend.services.payroll_views import payslip_rows
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid, location_id=loc, name="Tom")

    # a November bonus and a December penalty, dated explicitly
    db.add(L(org_id=org, employee_id=tid, entry_type="bonus", amount=300, event=None,
             ref_type="manual", note="Nov bonus", created_at=datetime(2026, 11, 15, 12, 0)))
    db.add(L(org_id=org, employee_id=tid, entry_type="penalty", amount=-200, event=None,
             ref_type="manual", note="Dec penalty", created_at=datetime(2026, 12, 10, 12, 0)))
    await db.commit()

    dec = await payslip_rows(db, org, tid, ps=date(2026, 12, 1), pe=date(2026, 12, 31), tzname="UTC")
    notes = [r["note"] for r in dec["rows"]]
    assert "Dec penalty" in notes and "Nov bonus" not in notes
    assert abs(dec["running"] - (-200.0)) < 0.01     # the month's balance, not -200+300

    nov = await payslip_rows(db, org, tid, ps=date(2026, 11, 1), pe=date(2026, 11, 30), tzname="UTC")
    assert [r["note"] for r in nov["rows"]] == ["Nov bonus"]
    assert abs(nov["running"] - 300.0) < 0.01


@pytest.mark.asyncio
async def test_payslip_pdf_accepts_month(client, db):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Tech", can_create_tickets=True)
    _, tid = await C.staff(client, H, rid, location_id=loc, name="Tom")
    # owner prints another person's slip for a month — 200 OK, PDF bytes
    r = await client.get(f"/api/print/payroll-statement/{tid}?month=2026-12", headers=H)
    assert r.status_code == 200, r.text
    assert r.content[:4] == b"%PDF"
