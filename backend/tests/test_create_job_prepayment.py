"""A prepayment taken on the create form is saved with the job: both or neither."""
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import Client, Order, Payment
from backend.tests.test_p1_money_audit import _acct, _balance, _client, _staff

pytestmark = pytest.mark.asyncio


async def _create(client, h, till, amount=200, method="cash", key=None, **body):
    return await client.post("/api/orders", headers={**h, "Idempotency-Key": key or uuid.uuid4().hex}, json={
        "complaint": "Cracked", "prepayment": {"amount": amount, "account_id": till, "method": method}, **body})


async def _count(db, model):
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def test_the_money_is_saved_with_the_job(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    cid = await _client(client, tenant)
    r = await _create(client, tenant, till, client_id=cid, lines=[
        {"description": "Screen", "kind": "service", "line_type": "labour", "qty": 1, "unit_price": 500}])
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["prepayment_total"] == 200
    assert await _balance(db, till) == 200.0
    pay = (await db.execute(select(Payment).where(Payment.order_id == job["id"]))).scalars().all()
    assert [(p.kind, p.method, float(p.amount), p.account_id, p.client_id) for p in pay] == [
        ("prepayment", "cash", 200.0, till, cid)]
    ctx = (await client.get(f"/api/cash/orders/{job['id']}/payment-context", headers=tenant)).json()
    assert ctx["remaining"] == 300
    assert (await client.get(f"/api/clients/{cid}/balance", headers=tenant)).json()["balance"] == -200.0


async def test_a_card_prepayment_on_an_unpriced_job_for_someone_new(client, tenant, db):
    card = (await client.post("/api/cash/accounts", headers=tenant, json={"name": "Card", "payment_option": "card"})).json()["id"]
    r = await _create(client, tenant, card, method="card", new_client={"name": "Rohan Mehta", "phone": "5550109"})
    assert r.status_code == 201, r.text
    pay = (await db.execute(select(Payment).where(Payment.order_id == r.json()["id"]))).scalar_one()
    assert pay.method == "card" and pay.client_id == r.json()["client"]["id"]
    assert await _balance(db, card) == 200.0


async def test_a_retry_takes_the_money_once(client, tenant, db):
    till, key = await _acct(client, tenant, "Till"), uuid.uuid4().hex
    first, again = await _create(client, tenant, till, key=key), await _create(client, tenant, till, key=key)
    assert first.json()["id"] == again.json()["id"]
    assert await _balance(db, till) == 200.0 and await _count(db, Payment) == 1


async def test_refused_money_leaves_no_job_and_no_customer(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    jobs, people = await _count(db, Order), await _count(db, Client)
    new = {"name": "Rohan Mehta", "phone": "5550109"}
    assert (await _create(client, tenant, "gone", new_client=new)).status_code == 404
    for bad in (0, -5, 0.001):
        assert (await _create(client, tenant, till, amount=bad, new_client=new)).status_code == 422
    assert (await _create(client, tenant, till, method="balance", new_client=new)).status_code == 422
    r = await _create(client, tenant, till, is_estimate=True, new_client=new)
    assert r.status_code == 422 and "approves" in r.json()["detail"]
    assert (await _count(db, Order), await _count(db, Client), await _count(db, Payment)) == (jobs, people, 0)
    assert await _balance(db, till) == 0.0


async def test_a_refused_job_takes_no_money(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    r = await _create(client, tenant, till, checklist_template_ids=["gone"])
    assert r.status_code == 404
    assert await _balance(db, till) == 0.0 and await _count(db, Payment) == 0


async def test_needs_the_right_to_take_payments(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    staff = await _staff(client, tenant, deny=("can_take_payments",))
    jobs = await _count(db, Order)
    assert (await _create(client, staff, till)).status_code == 403
    assert await _count(db, Order) == jobs and await _balance(db, till) == 0.0


async def test_another_shops_cashbox_is_refused(client, tenant, db):
    email = f"other-{uuid.uuid4().hex[:8]}@test.dev"
    reg = await client.post("/api/auth/register", json={
        "org_name": "Other shop", "name": "Other", "email": email, "password": "pw-test-12345"})
    assert reg.status_code == 201, reg.text
    theirs = await _acct(client, {"Authorization": f"Bearer {reg.json()['access_token']}"}, "Till")
    assert (await _create(client, tenant, theirs)).status_code == 404
    assert await _balance(db, theirs) == 0.0
