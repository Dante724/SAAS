"""Security fix wave, PR C1 (H4 / logic F2, F5, F10): money back is capped once, whatever the path.

- A credit note and a refund on the same paid job paid the customer twice: the refund cap is now
  what was paid less what credit notes already gave back, and a credit note can't credit money a
  refund already returned. Issuing a note locks the job before the invoice, as refunds do.
- A job prepaid by card was refunded in cash from the till. Cash goes out only up to the cash the
  job took; more needs a manager's PIN (owner call C5), the owner included.
- Refunds need the right for their payment type (cash / bank / card; owner call C6), and a cash
  refund needs an open drawer where the location uses drawers (owner call C4).
- Prepay and invoice record-payment need "Take payments", like /pay (F10)."""
import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C

# A desk that takes payments and refunds, but only some kinds.
DESK = {"can_view_finance": True, "can_take_payments": True, "can_make_client_payments": True,
        "can_create_returns": True, "can_refund_cash": True, "can_refund_cashless": True,
        "can_refund_card_payments": False, "can_create_tickets": True, "can_view_cashbox": True}


async def _paid_job(client, H, loc, acc, amount=100.0, closed=False):
    oid, cid = await C.job(client, H, loc, amount)
    await C.pay(client, H, oid, acc, amount)
    if closed:
        await C.close(client, H, oid)
    return oid, cid


async def _refund(client, H, oid, acc, amount, **extra):
    return await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": acc, "amount": amount,
                                                           "reason": "Customer", **extra}, headers=H)


# ── the probes ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_credit_note_then_refund(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till)
    r = await C.credit_note(client, H, cid, await C.invoice_of(db, oid), 100)
    assert r.status_code == 200, r.text
    r = await _refund(client, H, oid, till, 100)
    assert r.status_code == 400, r.text
    assert "already given back as a credit note" in r.json()["detail"]
    assert await C.balance(client, H, till) == 100
    # the credit still pays exactly one more job of 100, not two
    o2, _ = await C.job(client, H, loc, 200, client_id=cid)
    r = await client.post(f"/api/cash/orders/{o2}/pay", json={"method": "balance", "amount": 200}, headers=H)
    assert r.status_code in (400, 409), r.text
    r = await client.post(f"/api/cash/orders/{o2}/pay", json={"method": "balance", "amount": 100}, headers=H)
    assert r.status_code in (200, 201), r.text


@pytest.mark.asyncio
async def test_closed_job_credit_note_then_refund(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till, closed=True)
    assert (await C.credit_note(client, H, cid, await C.invoice_of(db, oid), 100)).status_code == 200
    assert await C.client_balance(db, cid) == pytest.approx(-100)
    r = await _refund(client, H, oid, till, 100)
    assert r.status_code == 400, r.text
    assert "already given back as a credit note" in r.json()["detail"]
    assert await C.client_balance(db, cid) == pytest.approx(-100)
    assert await C.balance(client, H, till) == 100


@pytest.mark.asyncio
async def test_prepay_card_refund_cash(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    card = await C.account(client, H, "Card", "card")
    oid, cid = await C.job(client, H, loc, 500)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={"amount": 500, "account_id": card, "method": "card"},
                          headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 500, "account_id": till}, headers=H)
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    assert d["code"] == "needs_approval" and d["action"] == "refund.other_tender"
    assert d["message"].startswith("This job was paid by card")
    assert await C.balance(client, H, till) == 0
    # back to the card it came from: fine
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 200, "account_id": card}, headers=H)
    assert r.status_code == 201, r.text
    # without a cash-refund right: 403 before anything else
    rid = await C.role(db, org, "Desk", **{**DESK, "can_refund_cash": False})
    S, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 10, "account_id": till}, headers=S)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Your role can't refund in cash. Refund to the card, or ask a manager."


# ── refund cap and credit notes ──────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_partial_credit_note_then_the_rest_as_a_refund(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till, closed=True)
    assert (await C.credit_note(client, H, cid, await C.invoice_of(db, oid), 30)).status_code == 200
    r = await _refund(client, H, oid, till, 71)
    assert r.status_code == 400, r.text
    r = await _refund(client, H, oid, till, 70)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_a_credit_note_after_a_full_refund_is_refused(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till, closed=True)
    iid = await C.invoice_of(db, oid)
    assert (await _refund(client, H, oid, till, 100)).status_code == 201
    r = await C.credit_note(client, H, cid, iid, 1)
    assert r.status_code == 422, r.text
    assert "already refunded" in r.json()["detail"]


@pytest.mark.asyncio
async def test_an_invoice_billing_two_jobs_shares_its_credit(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    cid = (await client.post("/api/clients", json={"name": "Bo"}, headers=H)).json()["id"]
    a, _ = await C.job(client, H, loc, 60, client_id=cid)
    b, _ = await C.job(client, H, loc, 40, client_id=cid)
    r = await client.post("/api/finance/invoices", json={"order_ids": [a, b]}, headers=H)
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    r = await client.post(f"/api/finance/invoices/{iid}/pay", json={"method": "cash", "amount": 100, "account_id": till},
                          headers=H)
    assert r.status_code in (200, 201), r.text
    assert (await C.credit_note(client, H, cid, iid, 50)).status_code == 200
    # job a: paid 60, credited 30 → 30 can still go back
    assert (await _refund(client, H, a, till, 31)).status_code == 400
    assert (await _refund(client, H, a, till, 30)).status_code == 201


@pytest.mark.asyncio
async def test_overpayment_and_open_job_deposit_refunds_still_work(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await C.job(client, H, loc, 100)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={"amount": 120, "account_id": till}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 20, "account_id": till}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 100, "account_id": till}, headers=H)
    assert r.status_code == 201, r.text        # W3-C: the deposit on an open job
    assert await C.balance(client, H, till) == 0


# ── payment types ────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_each_refund_needs_the_right_for_its_payment_type(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    bank = await C.account(client, H, "Bank", "cashless")
    card = await C.account(client, H, "Card", "card")
    oid, cid = await C.job(client, H, loc, 300)
    for acc in (till, bank, card):
        await C.pay(client, H, oid, acc, 100, method={till: "cash", bank: "cashless", card: "card"}[acc])
    rid = await C.role(db, org, "Desk", **{**DESK, "can_refund_cash": False, "can_refund_cashless": False})
    S, _ = await C.staff(client, H, rid, location_id=loc)
    r = await _refund(client, S, oid, till, 10)
    assert r.status_code == 403 and "in cash" in r.json()["detail"], r.text
    r = await _refund(client, S, oid, bank, 10)
    assert r.status_code == 403 and "bank" in r.json()["detail"], r.text
    r = await _refund(client, S, oid, card, 10)
    assert r.status_code == 403 and "card" in r.json()["detail"], r.text
    rid = await C.role(db, org, "Desk2", **DESK)
    S2, _ = await C.staff(client, H, rid, location_id=loc)
    assert (await _refund(client, S2, oid, till, 10)).status_code == 201
    assert (await _refund(client, S2, oid, bank, 10)).status_code == 201


@pytest.mark.asyncio
async def test_cash_out_only_up_to_cash_in_then_a_pin(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    card = await C.account(client, H, "Card", "card")
    oid, cid = await C.job(client, H, loc, 100)
    await C.pay(client, H, oid, till, 40)
    await C.pay(client, H, oid, card, 60, method="card")
    await C.close(client, H, oid)
    assert (await _refund(client, H, oid, till, 40)).status_code == 201       # the cash it took
    r = await _refund(client, H, oid, till, 10)
    assert r.status_code == 409 and C.code_of(r) == "needs_approval", r.text
    # the owner confirms with their own PIN (owner call C5 holds the owner to it too)
    me = await C.owner_pin(client, H)
    body = {"order_id": oid, "account_id": till, "amount": 10}
    a = await client.post("/api/manager-approvals", json={"action": "refund.other_tender", "approver_id": me,
                                                  "pin": C.GOOD_PIN, "reason": "Card machine down", "body": body},
                          headers=H)
    assert a.status_code == 201, a.text
    r = await _refund(client, H, oid, till, 10, approval_id=a.json()["approval_id"])
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_a_cash_refund_needs_an_open_drawer_where_drawers_are_used(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till, closed=True)
    assert (await _refund(client, H, oid, till, 10)).status_code == 201       # never used a drawer
    sh = (await client.post("/api/finance/shifts/open", json={"location_id": loc, "opening_float": 50},
                            headers=H)).json()["id"]
    assert (await _refund(client, H, oid, till, 11)).status_code == 201       # drawer open
    rc = await client.post(f"/api/finance/shifts/{sh}/close", json={"closing_float": 30}, headers=H)
    assert rc.status_code == 200, rc.text
    r = await _refund(client, H, oid, till, 12)
    assert r.status_code == 409 and r.json()["detail"] == "Open the cash drawer first, then refund.", r.text


@pytest.mark.asyncio
async def test_sale_returns_need_the_refund_right(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    rid = await C.role(db, org, "Desk", can_create_sales=True, can_sell_services=True, can_create_returns=True,
                       can_refund_cash=False, can_take_payments=True)   # QA 17 Dec 2026: money in needs it
    S, _ = await C.staff(client, H, rid, location_id=loc)
    s = (await client.post("/api/sales", json={"account_id": till, "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 10}]}, headers=S)).json()
    line = (await client.get(f"/api/sales/{s['id']}", headers=H)).json()["lines"][0]["id"]
    r = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": line, "qty": 1}],
                                                                "account_id": till}, headers=S)
    assert r.status_code == 403 and "in cash" in r.json()["detail"], r.text
    r = await client.post(f"/api/sales/{s['id']}/returns", json={"lines": [{"line_id": line, "qty": 1}],
                                                                "account_id": till}, headers=H)
    assert r.status_code == 201, r.text


# ── money-in gates (F10) ─────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_prepay_and_invoice_payment_need_take_payments(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await C.job(client, H, loc, 100)
    rid = await C.role(db, org, "Viewer", can_view_finance=True, can_take_payments=False, can_create_tickets=True)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={"amount": 10, "account_id": till}, headers=S)
    assert r.status_code == 403, r.text
    iid = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=H)).json()["id"]
    r = await client.post(f"/api/finance/invoices/{iid}/pay", json={"method": "cash", "amount": 10, "account_id": till},
                          headers=S)
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_every_refund_is_in_the_activity_log(client, db):
    from backend.models import AuditLog
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, cid = await _paid_job(client, H, loc, till, closed=True)
    r = await _refund(client, H, oid, till, 10)
    assert r.status_code == 201, r.text
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org, AuditLog.entity_id == r.json()["id"])))
    assert rows.scalars().first() is not None
