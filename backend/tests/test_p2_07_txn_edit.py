"""P2-07: edit a transaction's category, comment and tags.

- Amount, date and account never change: the edit body refuses them outright (422).
- Every edit is kept: who, when, each field before and after (GET .../history).
- The existing "Correct account transactions" right.
- Income from a sale payment may move to another income category (never to an expense one), and
  that move is logged on its own so the P&L can footnote it.
- Once the transaction has been sent to QuickBooks or Xero the edit is refused, with the reason.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from backend.models import (
    Account,
    AuditLog,
    CashFlowItem,
    Employee,
    IntegrationMapping,
    Order,
    Payment,
    Role,
    Transaction,
)
from backend.services.auth import hash_password
from backend.services.dates import now_utc

PW = "pw-p207-staff-12345"


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, h, db, perms, **role_cols):
    me = await _me(client, h)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                perms_explicit=True, **role_cols)
    db.add(role)
    await db.flush()
    email = f"p207-{uuid.uuid4().hex[:8]}@p207.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _setup(client, h, db):
    """An account, two income and one expense category, and one manual income of 100."""
    org = (await _me(client, h))["org_id"]
    r = await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"}, headers=h)
    assert r.status_code in (200, 201), r.text
    aid = (await client.get("/api/cash/accounts", headers=h)).json()["items"][0]["id"]
    cats = {}
    for name, direction in (("Repairs", "income"), ("Accessories", "income"), ("Rent", "expense")):
        c = CashFlowItem(org_id=org, name=name, direction=direction)
        db.add(c)
        await db.flush()
        cats[name] = c.id
    await db.commit()
    r = await client.post("/api/cash/transactions", headers=h, json={
        "account_id": aid, "txn_type": "income", "amount": 100, "comment": "walk-in",
        "cash_flow_item_id": cats["Repairs"]})
    assert r.status_code == 201, r.text
    tid = (await client.get(f"/api/cash/transactions?account_id={aid}", headers=h)).json()["items"][0]["id"]
    return org, aid, cats, tid


async def _sale_income(db, org, aid, amount=Decimal("80.00"), ref_type="sale", ref_id=None, cat=None):
    t = Transaction(org_id=org, account_id=aid, txn_type="income", amount=amount, ref_type=ref_type,
                    ref_id=ref_id or str(uuid.uuid4()), cash_flow_item_id=cat, comment="Sale")
    db.add(t)
    await db.commit()
    return t.id


async def _tag(client, h, name):
    r = await client.post("/api/tags", json={"name": name}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── the edit itself ──────────────────────────────────────────────────────────────────────────

async def test_edit_category_comment_and_tags_keeps_money_fields(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    before = await db.get(Transaction, tid)
    amount, when, account = Decimal(str(before.amount)), before.actual_date, before.account_id
    t1, t2 = await _tag(client, tenant, "VAT receipt"), await _tag(client, tenant, "Owner")

    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={
        "cash_flow_item_id": cats["Accessories"], "comment": "Phone case", "tag_ids": [t1, t2]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cash_flow_item_id"] == cats["Accessories"]
    assert body["comment"] == "Phone case"
    assert sorted(t["id"] for t in body["tags"]) == sorted([t1, t2])

    db.expire_all()
    after = await db.get(Transaction, tid)
    assert Decimal(str(after.amount)) == amount
    assert after.actual_date == when and after.account_id == account
    assert after.status == "active"

    # tags can be taken off again
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"tag_ids": [t2]})
    assert r.status_code == 200 and [t["id"] for t in r.json()["tags"]] == [t2]


async def test_amount_date_and_account_can_never_change(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    r2 = await client.post("/api/cash/accounts", json={"name": "Safe", "payment_option": "cash"}, headers=tenant)
    other = r2.json().get("id") or [a for a in (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]
                                    if a["id"] != aid][0]["id"]
    for bad in ({"amount": 1}, {"actual_date": "2020-01-01"}, {"account_id": other},
                {"comment": "x", "amount": 5}, {"txn_type": "expense"}, {"status": "deleted"}):
        r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json=bad)
        assert r.status_code == 422, (bad, r.status_code, r.text)
    db.expire_all()
    t = await db.get(Transaction, tid)
    assert Decimal(str(t.amount)) == Decimal("100") and t.account_id == aid and t.comment == "walk-in"
    acc = await db.get(Account, aid)
    assert Decimal(str(acc.balance)) == Decimal("100")


async def test_every_edit_is_kept_in_the_history(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"comment": "first"})
    await client.patch(f"/api/cash/transactions/{tid}", headers=tenant,
                       json={"comment": "second", "cash_flow_item_id": cats["Accessories"]})
    r = await client.get(f"/api/cash/transactions/{tid}/history", headers=tenant)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 2
    newest, oldest = items
    assert oldest["changes"]["comment"] == {"from": "walk-in", "to": "first"}
    assert newest["changes"]["comment"] == {"from": "first", "to": "second"}
    assert newest["changes"]["category"] == {"from": "Repairs", "to": "Accessories"}
    assert newest["by"] and newest["at"]
    # an edit that changes nothing writes nothing
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"comment": "second"})
    assert r.status_code == 200
    assert len((await client.get(f"/api/cash/transactions/{tid}/history", headers=tenant)).json()["items"]) == 2


async def test_the_correct_transactions_right_is_needed(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    viewer = await _staff(client, tenant, db, {"can_view_finance": True})
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=viewer, json={"comment": "nope"})
    assert r.status_code == 403
    fixer = await _staff(client, tenant, db, {"can_view_finance": True, "can_correct_transactions": True})
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=fixer, json={"comment": "fixed"})
    assert r.status_code == 200, r.text
    # the detail tells the viewer why they can't edit, instead of hiding it
    d = (await client.get(f"/api/cash/transactions/{tid}", headers=viewer)).json()
    assert d["editable"] is False and "Correct account transactions" in d["locked_reason"]


async def test_category_must_match_the_direction(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant,
                           json={"cash_flow_item_id": cats["Rent"]})
    assert r.status_code == 422 and "income" in r.text.lower()
    # clearing the category is fine
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"cash_flow_item_id": None})
    assert r.status_code == 200 and r.json()["cash_flow_item_id"] is None


async def test_a_switched_off_category_is_refused(client, tenant, db):
    """Review 8: only categories in use can be picked."""
    org, aid, cats, tid = await _setup(client, tenant, db)
    old = CashFlowItem(org_id=org, name="Old repairs", direction="income", active=False)
    db.add(old)
    await db.commit()
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"cash_flow_item_id": old.id})
    assert r.status_code == 422 and "switched off" in r.text
    t = (await db.execute(select(Transaction).where(Transaction.id == tid))).scalar_one()
    await db.refresh(t)
    assert t.cash_flow_item_id == cats["Repairs"]


async def test_deleted_transactions_cannot_be_edited(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    assert (await client.delete(f"/api/cash/transactions/{tid}", headers=tenant)).status_code == 200
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"comment": "late"})
    assert r.status_code == 409


# ── sale income ──────────────────────────────────────────────────────────────────────────────

async def test_sale_income_moves_income_to_income_only_and_is_logged(client, tenant, db):
    org, aid, cats, _ = await _setup(client, tenant, db)
    sid = await _sale_income(db, org, aid, cat=cats["Repairs"])
    r = await client.patch(f"/api/cash/transactions/{sid}", headers=tenant, json={"cash_flow_item_id": cats["Rent"]})
    assert r.status_code == 422
    r = await client.patch(f"/api/cash/transactions/{sid}", headers=tenant,
                           json={"cash_flow_item_id": cats["Accessories"]})
    assert r.status_code == 200, r.text
    assert r.json()["recategorised_sale_income"] is True
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == org, AuditLog.entity_type == "transaction", AuditLog.entity_id == sid))).scalars().all()
    actions = {a.action for a in rows}
    assert "cash.sale_income_recategorised" in actions
    # the history says it too
    h = (await client.get(f"/api/cash/transactions/{sid}/history", headers=tenant)).json()["items"]
    assert h[0]["sale_income_recategorised"] is True


async def test_pnl_footnotes_recategorised_sale_income(client, tenant, db):
    org, aid, cats, _ = await _setup(client, tenant, db)
    sid = await _sale_income(db, org, aid, cat=cats["Repairs"])
    day = (now_utc() - timedelta(days=1)).strftime("%Y-%m-%d")
    to = (now_utc() + timedelta(days=1)).strftime("%Y-%m-%d")
    p = (await client.get(f"/api/finance/pnl?date_from={day}&date_to={to}", headers=tenant)).json()
    assert p["recategorised_sale_income"]["count"] == 0
    assert p["footnotes"] == []
    await client.patch(f"/api/cash/transactions/{sid}", headers=tenant, json={"cash_flow_item_id": cats["Accessories"]})
    p = (await client.get(f"/api/finance/pnl?date_from={day}&date_to={to}", headers=tenant)).json()
    assert p["recategorised_sale_income"]["count"] == 1
    assert Decimal(str(p["recategorised_sale_income"]["amount"])) == Decimal("80.00")
    assert p["footnotes"] and p["footnotes"][0]["marker"] == "†"
    assert p["footnotes"][0]["applies_to"] == "revenue"


# ── sent to accounting ───────────────────────────────────────────────────────────────────────

async def test_edit_refused_once_sent_to_quickbooks(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    db.add(IntegrationMapping(org_id=org, integration="qbo", entity_type="transaction", local_id=tid, remote_id="Q-1"))
    await db.commit()
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"comment": "late"})
    assert r.status_code == 409 and "Already sent to QuickBooks" in r.text
    d = (await client.get(f"/api/cash/transactions/{tid}", headers=tenant)).json()
    assert d["editable"] is False and d["locked_reason"] == "Already sent to QuickBooks"
    listed = (await client.get(f"/api/cash/transactions?account_id={aid}", headers=tenant)).json()["items"]
    assert listed[0]["locked_reason"] == "Already sent to QuickBooks"


async def test_edit_refused_once_the_payment_behind_it_went_to_xero(client, tenant, db):
    org, aid, cats, _ = await _setup(client, tenant, db)
    me = await _me(client, tenant)
    o = Order(org_id=org, location_id=me["location_id"], order_number=f"T-{uuid.uuid4().hex[:5]}")
    db.add(o)
    await db.flush()
    p = Payment(org_id=org, order_id=o.id, amount=50, method="cash")
    db.add(p)
    await db.flush()
    db.add(IntegrationMapping(org_id=org, integration="xero", entity_type="payment", local_id=p.id, remote_id="X-1"))
    await db.commit()
    tid = await _sale_income(db, org, aid, amount=Decimal("50.00"), ref_type="order", ref_id=o.id)
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"comment": "late"})
    assert r.status_code == 409 and "Already sent to Xero" in r.text


async def test_an_online_payment_for_an_invoice_with_no_job_locks_once_sent(client, tenant, db):
    """Review 1a: a pay link for an invoice with no job used to post its cash leg as order/None,
    so the payment sent to QuickBooks could not be traced and the leg stayed editable."""
    from backend.models import Client, Invoice, PaymentIntent
    from backend.services import payments
    org, aid, cats, _ = await _setup(client, tenant, db)
    c = Client(org_id=org, name="Ravi")
    db.add(c)
    await db.flush()
    inv = Invoice(org_id=org, client_id=c.id, invoice_number=f"INV-{uuid.uuid4().hex[:5]}", subtotal=60,
                  total=60, amount_paid=0, status="sent")
    db.add(inv)
    await db.flush()
    intent = PaymentIntent(org_id=org, provider="stripe", invoice_id=inv.id, account_id=aid, amount=60,
                           currency="usd", status="created")
    db.add(intent)
    await db.commit()
    await payments.mark_succeeded(db, intent)
    await db.commit()
    t = (await db.execute(select(Transaction).where(Transaction.org_id == org, Transaction.account_id == aid,
                                                    Transaction.txn_type == "invoice_payment"))).scalar_one()
    assert (t.ref_type, t.ref_id) == ("invoice", inv.id)
    r = await client.patch(f"/api/cash/transactions/{t.id}", headers=tenant, json={"comment": "before sync"})
    assert r.status_code == 200, r.text
    db.add(IntegrationMapping(org_id=org, integration="qbo", entity_type="payment", local_id=intent.payment_id,
                              remote_id="Q-P1"))
    await db.commit()
    r = await client.patch(f"/api/cash/transactions/{t.id}", headers=tenant, json={"comment": "late"})
    assert r.status_code == 409 and "Already sent to QuickBooks" in r.text


async def test_a_refund_locks_once_its_refund_payment_is_sent(client, tenant, db):
    """Review 1b: a refund's cash leg names the Refund; the lock follows Refund.payment_id."""
    from backend.models import Refund
    org, aid, cats, _ = await _setup(client, tenant, db)
    me = await _me(client, tenant)
    o = Order(org_id=org, location_id=me["location_id"], order_number=f"T-{uuid.uuid4().hex[:5]}")
    db.add(o)
    await db.flush()
    p = Payment(org_id=org, order_id=o.id, amount=20, method="cash", kind="refund")
    db.add(p)
    await db.flush()
    rf = Refund(org_id=org, order_id=o.id, account_id=aid, amount=20, payment_id=p.id)
    db.add(rf)
    await db.flush()
    t = Transaction(org_id=org, account_id=aid, txn_type="refund", amount=Decimal("-20.00"), ref_type="refund",
                    ref_id=rf.id, comment="Refund")
    db.add(t)
    await db.commit()
    r = await client.patch(f"/api/cash/transactions/{t.id}", headers=tenant, json={"comment": "before sync"})
    assert r.status_code == 200, r.text
    db.add(IntegrationMapping(org_id=org, integration="qbo", entity_type="payment", local_id=p.id, remote_id="Q-R1"))
    await db.commit()
    r = await client.patch(f"/api/cash/transactions/{t.id}", headers=tenant, json={"comment": "late"})
    assert r.status_code == 409 and "Already sent to QuickBooks" in r.text
    assert (await client.get(f"/api/cash/transactions/{t.id}", headers=tenant)).json()["locked_reason"] \
        == "Already sent to QuickBooks"


# ── isolation ────────────────────────────────────────────────────────────────────────────────

async def test_another_shops_transaction_category_or_tag_is_404(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.patch(f"/api/cash/transactions/{tid}", headers=other, json={"comment": "x"})).status_code == 404
    assert (await client.get(f"/api/cash/transactions/{tid}", headers=other)).status_code == 404
    assert (await client.get(f"/api/cash/transactions/{tid}/history", headers=other)).status_code == 404
    o_org, o_aid, o_cats, o_tid = await _setup(client, other, db)
    o_tag = await _tag(client, other, "Theirs")
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"cash_flow_item_id": o_cats["Accessories"]})
    assert r.status_code == 404
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=tenant, json={"tag_ids": [o_tag]})
    assert r.status_code == 404


async def test_a_cashbox_limited_role_cannot_edit_another_cashbox(client, tenant, db):
    org, aid, cats, tid = await _setup(client, tenant, db)
    r = await client.post("/api/cash/accounts", json={"name": "Card", "payment_option": "card"}, headers=tenant)
    other_acc = r.json().get("id") or [a for a in (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]
                                       if a["id"] != aid][0]["id"]
    limited = await _staff(client, tenant, db, {"can_view_finance": True, "can_correct_transactions": True},
                           account_ids=[other_acc])
    r = await client.patch(f"/api/cash/transactions/{tid}", headers=limited, json={"comment": "x"})
    assert r.status_code in (403, 404)
