"""QA H3: a credit note on an invoice with no job gave the customer its value twice.

Issuing lowered the invoice's balance due AND posted the whole note as client credit, but an
invoice's own (job-less) lines are only billed to the client ledger as they are paid
(services/ledger.charge_jobless_invoice_money). On an unpaid 99.99 invoice a 18.75 note left
81.24 due and 18.75 of credit: 37.50 of value for an 18.75 note.

The rule: a credit note is worth its total exactly once. On a job-less invoice it lowers what is
still due first; only the part of the credit that covers money already billed (paid) becomes client
credit. Job invoices keep today's behaviour (the job is billed to the ledger when it closes).

Ledger convention: + the client owes us, − we owe the client.
"""
import pytest

from backend.services import reconcile
from backend.tests.test_opb_billing import _account, _balance, _client, _inv, _invoice, _note, _register

pytestmark = pytest.mark.asyncio


async def _pay(client, H, iid, amount, acc=None, method="cash"):
    body = {"amount": amount, "method": method}
    if acc:
        body["account_id"] = acc
    return await client.post(f"/api/finance/invoices/{iid}/pay", headers=H, json=body)


async def _issue(client, H, iid, amount):
    cn = await _note(client, H, invoice_id=iid,
                     lines=[{"description": "Goodwill", "qty": 1, "unit_price": amount, "tax_rate": 0}])
    r = await client.post(f"/api/finance/credit-notes/{cn['id']}/issue", headers=H)
    assert r.status_code == 200, r.text
    return cn["id"]


async def _cancel(client, H, cn_id):
    r = await client.post(f"/api/finance/credit-notes/{cn_id}/cancel", headers=H)
    assert r.status_code == 200, r.text


async def _clean(client, H, db):
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    db.expire_all()
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def test_unpaid_jobless_invoice_credit_is_given_once(client, db):
    H = await _register(client)
    cid, acc = await _client(client, H), await _account(client, H)
    iid = await _invoice(client, H, cid, price=99.99)
    cn = await _issue(client, H, iid, 18.75)
    inv = await _inv(client, H, iid)
    assert inv["balance_due"] == pytest.approx(81.24) and inv["status"] == "partial"
    assert await _balance(client, H, cid) == pytest.approx(0)          # no extra credit
    await _clean(client, H, db)
    # the note's value can't be spent a second time from the client's balance
    r = await _pay(client, H, iid, 18.75, method="balance")
    assert r.status_code == 400, r.text
    # paying what is due settles it, and nobody owes anybody
    r = await _pay(client, H, iid, 81.24, acc)
    assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _clean(client, H, db)
    # canceling the note brings the 18.75 back as due, with no ledger debt on top
    await _cancel(client, H, cn)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(18.75)
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _clean(client, H, db)


async def test_paid_jobless_invoice_credit_becomes_client_credit(client, db):
    H = await _register(client)
    cid, acc = await _client(client, H), await _account(client, H)
    iid = await _invoice(client, H, cid, price=99.99)
    assert (await _pay(client, H, iid, 99.99, acc)).status_code == 200
    assert await _balance(client, H, cid) == pytest.approx(0)
    cn = await _issue(client, H, iid, 18.75)
    inv = await _inv(client, H, iid)
    assert inv["balance_due"] == 0 and inv["status"] == "paid"
    assert await _balance(client, H, cid) == pytest.approx(-18.75)     # we owe them 18.75
    await _clean(client, H, db)
    await _cancel(client, H, cn)
    assert (await _inv(client, H, iid))["balance_due"] == 0
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _clean(client, H, db)


async def test_part_paid_jobless_invoice_splits_the_credit(client, db):
    H = await _register(client)
    cid, acc = await _client(client, H), await _account(client, H)
    iid = await _invoice(client, H, cid, price=99.99)
    assert (await _pay(client, H, iid, 50, acc)).status_code == 200
    # 49.99 still due: a 60 note clears it and the other 10.01 is client credit
    cn = await _issue(client, H, iid, 60)
    inv = await _inv(client, H, iid)
    assert inv["balance_due"] == 0 and inv["status"] == "paid"
    assert await _balance(client, H, cid) == pytest.approx(-10.01)
    await _clean(client, H, db)
    await _cancel(client, H, cn)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(49.99)
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _clean(client, H, db)


async def test_stacked_notes_on_a_jobless_invoice_stay_worth_their_total(client, db):
    H = await _register(client)
    cid, acc = await _client(client, H), await _account(client, H)
    iid = await _invoice(client, H, cid, price=99.99)
    assert (await _pay(client, H, iid, 50, acc)).status_code == 200
    one = await _issue(client, H, iid, 30)          # 49.99 due -> 19.99 due, no credit
    assert await _balance(client, H, cid) == pytest.approx(0)
    two = await _issue(client, H, iid, 30)          # 19.99 due -> 0, 10.01 credit
    assert (await _inv(client, H, iid))["balance_due"] == 0
    assert await _balance(client, H, cid) == pytest.approx(-10.01)
    await _clean(client, H, db)
    # canceling the first note: 30 credited, 50 paid, 19.99 due again and no credit left
    await _cancel(client, H, one)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(19.99)
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _cancel(client, H, two)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(49.99)
    assert await _balance(client, H, cid) == pytest.approx(0)
    await _clean(client, H, db)


async def test_job_invoice_credit_note_unchanged(client, db):
    H = await _register(client)
    cid = await _client(client, H)
    loc = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    r = await client.post("/api/orders", headers=H, json={
        "client_id": cid, "location_id": loc,
        "lines": [{"line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 99.99}]})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=H)
    assert r.status_code == 200, r.text
    iid = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=H)).json()["id"]
    assert await _balance(client, H, cid) == pytest.approx(99.99)      # the closed job is billed
    cn = await _issue(client, H, iid, 18.75)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(81.24)
    assert await _balance(client, H, cid) == pytest.approx(81.24)      # owes 81.24, once
    await _clean(client, H, db)
    await _cancel(client, H, cn)
    assert await _balance(client, H, cid) == pytest.approx(99.99)
    await _clean(client, H, db)


async def test_another_shop_cannot_issue_or_cancel_the_note(client):
    H, other = await _register(client), await _register(client)
    cid = await _client(client, H)
    iid = await _invoice(client, H, cid, price=99.99)
    cn = await _note(client, H, invoice_id=iid,
                     lines=[{"description": "Goodwill", "qty": 1, "unit_price": 18.75, "tax_rate": 0}])
    assert (await client.post(f"/api/finance/credit-notes/{cn['id']}/issue", headers=other)).status_code == 404
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(99.99)
    r = await client.post(f"/api/finance/credit-notes/{cn['id']}/issue", headers=H)
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/finance/credit-notes/{cn['id']}/cancel", headers=other)).status_code == 404
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(81.24)


# ── review fixes ──────────────────────────────────────────────────────────────
async def test_online_overpayment_is_not_billed_twice_by_a_note(client, db):
    """An online payment over the invoice adds the excess to amount_paid, but that excess was
    never billed: it is client credit already. A note then cancel must leave it as it was."""
    from backend.models import PaymentIntent
    from backend.services import payments
    H = await _register(client)
    cid, acc = await _client(client, H), await _account(client, H)
    iid = await _invoice(client, H, cid, price=100)
    org = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    intent = PaymentIntent(org_id=org, provider="stripe", invoice_id=iid, account_id=acc, amount=120,
                           currency="usd", status="created")
    db.add(intent)
    await db.commit()
    await payments.mark_succeeded(db, intent)
    await db.commit()
    assert await _balance(client, H, cid) == pytest.approx(-20)       # the 20 over is credit
    cn = await _issue(client, H, iid, 20)
    assert await _balance(client, H, cid) == pytest.approx(-40)       # paid in full: the note is credit
    await _clean(client, H, db)
    await _cancel(client, H, cn)
    assert await _balance(client, H, cid) == pytest.approx(-20)
    await _clean(client, H, db)


async def _order(client, H, cid, price=40):
    loc = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    r = await client.post("/api/orders", headers=H, json={
        "client_id": cid, "location_id": loc,
        "lines": [{"line_type": "labour", "description": "Fix", "qty": 1, "unit_price": price}]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_jobs_cannot_change_on_a_credited_invoice(client, db):
    """Whether a note's credit is client credit depends on the invoice billing a job, so its jobs
    can't change while it has issued notes (as an invoice with notes can't be deleted)."""
    H = await _register(client)
    cid = await _client(client, H)
    iid = await _invoice(client, H, cid, price=100)
    cn = await _issue(client, H, iid, 20)
    oid = await _order(client, H, cid)
    r = await client.post(f"/api/finance/invoices/{iid}/orders", json={"order_id": oid}, headers=H)
    assert r.status_code == 409 and "credit note" in r.json()["detail"], r.text
    await _cancel(client, H, cn)
    assert (await _inv(client, H, iid))["balance_due"] == pytest.approx(100)
    assert await _balance(client, H, cid) == pytest.approx(0)            # nobody owes 20 never credited
    await _clean(client, H, db)
    # with the note gone the job can be added, and once credited again it can't be taken off
    r = await client.post(f"/api/finance/invoices/{iid}/orders", json={"order_id": oid}, headers=H)
    assert r.status_code == 200, r.text
    await _issue(client, H, iid, 10)
    r = await client.delete(f"/api/finance/invoices/{iid}/orders/{oid}", headers=H)
    assert r.status_code == 409 and "credit note" in r.json()["detail"], r.text
