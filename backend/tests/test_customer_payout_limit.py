"""Launch blocker B-02 (deep test 2026-12-27): paying money back to a customer had no limit.

POST /clients/{id}/balance with kind "payout" paid out any amount to anyone, needed only the right
to take payments, ignored a closed drawer, and took the till below zero. A deposit held for an open
job could be paid out too, while the job still showed it as paid.
"""
import asyncio
import uuid

import pytest

from backend.tests.test_p1_money_audit import _acct, _balance, _client, _income, _job, _loc, _me, _staff

pytestmark = pytest.mark.asyncio


def _key(h):
    return {**h, "Idempotency-Key": uuid.uuid4().hex}


async def _move(client, h, cid, kind, amount, till=None):
    return await client.post(f"/api/clients/{cid}/balance", headers=_key(h),
                             json={"kind": kind, "amount": amount, "account_id": till})


async def _owed(client, h, cid):
    return (await client.get(f"/api/clients/{cid}/balance", headers=h)).json()["balance"]


async def _credit(client, h, till, amount):
    cid = await _client(client, h)
    r = await _move(client, h, cid, "advance", amount, till)
    assert r.status_code == 201, r.text
    return cid


async def test_payout_stops_at_the_customers_credit(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    await _income(client, tenant, till, 500)
    cid = await _credit(client, tenant, till, 40)
    r = await _move(client, tenant, cid, "payout", 40.01, till)
    assert r.status_code == 400 and "40" in r.json()["detail"], r.text
    assert await _balance(db, till) == 540.0 and await _owed(client, tenant, cid) == -40.0
    assert (await _move(client, tenant, cid, "payout", 40, till)).status_code == 201
    assert await _balance(db, till) == 500.0 and await _owed(client, tenant, cid) == 0.0
    assert (await _move(client, tenant, cid, "payout", 1, till)).status_code == 400


async def test_payout_limit_holds_without_a_cashbox(client, tenant):
    cid = await _client(client, tenant)
    assert (await _move(client, tenant, cid, "payout", 99999)).status_code == 400
    assert await _owed(client, tenant, cid) == 0.0


async def test_deposit_held_for_an_open_job_is_not_paid_out(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    cid = await _client(client, tenant)
    oid = await _job(client, tenant, cid, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", headers=_key(tenant),
                          json={"account_id": till, "amount": 60})
    assert r.status_code in (200, 201), r.text
    assert await _owed(client, tenant, cid) == -60.0
    assert (await _move(client, tenant, cid, "payout", 60, till)).status_code == 400
    assert await _balance(db, till) == 60.0


async def test_payout_needs_the_refund_right(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    cid = await _credit(client, tenant, till, 50)
    no_refund = await _staff(client, tenant, deny=("can_refund_cash",))
    assert (await _move(client, no_refund, cid, "payout", 10, till)).status_code == 403
    assert await _balance(db, till) == 50.0
    # taking money in still needs only the payment right
    assert (await _move(client, no_refund, cid, "advance", 5, till)).status_code == 201


async def test_payout_does_not_take_the_till_below_zero(client, tenant, db):
    till, other = await _acct(client, tenant, "Till"), await _acct(client, tenant, "Other")
    cid = await _credit(client, tenant, till, 50)
    clerk = await _staff(client, tenant, deny=("can_manage_accounts",))
    r = await _move(client, clerk, cid, "payout", 50, other)
    assert r.status_code == 409 and "below zero" in r.json()["detail"], r.text
    assert await _balance(db, other) == 0.0 and await _owed(client, tenant, cid) == -50.0
    assert (await _move(client, clerk, cid, "payout", 50, till)).status_code == 201


async def test_cash_payout_needs_an_open_drawer(client, tenant, db):
    from backend.models import CashShift
    from backend.services.dates import now_utc
    till = await _acct(client, tenant, "Till")
    cid = await _credit(client, tenant, till, 50)
    db.add(CashShift(location_id=await _loc(client, tenant), opened_by_id=(await _me(client, tenant))["id"],
                     opening_float=0, closed_at=now_utc()))
    await db.commit()
    r = await _move(client, tenant, cid, "payout", 10, till)
    assert r.status_code == 409 and "drawer" in r.json()["detail"], r.text
    assert await _balance(db, till) == 50.0


@pytest.mark.parametrize("amount", ["NaN", "Infinity", 0, 1e15])
async def test_impossible_amounts_are_refused(client, tenant, amount):
    cid = await _client(client, tenant)
    for kind in ("advance", "payout", "adjustment"):
        assert (await _move(client, tenant, cid, kind, amount)).status_code == 422


async def test_payouts_at_once_never_pay_more_than_the_credit(client, tenant, db):
    till = await _acct(client, tenant, "Till")
    await _income(client, tenant, till, 500)
    cid = await _credit(client, tenant, till, 30)
    rs = await asyncio.gather(*[_move(client, tenant, cid, "payout", 10, till) for _ in range(6)])
    assert sorted(r.status_code for r in rs) == [201] * 3 + [400] * 3, [r.text for r in rs]
    assert await _balance(db, till) == 500.0 and await _owed(client, tenant, cid) == 0.0
