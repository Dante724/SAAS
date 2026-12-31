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


async def test_a_payout_names_the_cashbox_it_comes_out_of(client, tenant):
    till = await _acct(client, tenant, "Till")
    cid = await _credit(client, tenant, till, 50)
    r = await _move(client, tenant, cid, "payout", 50)
    assert r.status_code == 400 and "cashbox" in r.json()["detail"], r.text
    assert await _owed(client, tenant, cid) == -50.0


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


# ── Owner rule, 28 Dec 2026: only money the shop received goes back out as cash ──────────────────
async def _pay_from_credit(client, h, oid, amount):
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "balance", "amount": amount}, headers=_key(h))
    assert r.status_code == 200, r.text


async def _most(client, h, cid, till, amount):
    """`amount` can go out, and not a cent more."""
    r = await _move(client, h, cid, "payout", amount + 0.01, till)
    assert r.status_code == 400, r.text
    if amount:
        r = await _move(client, h, cid, "payout", amount, till)
        assert r.status_code == 201, r.text


async def _float(client, h):
    till = await _acct(client, h, "Till")
    await _income(client, h, till, 500)
    return till


@pytest.mark.parametrize("kind,amount", [("advance", 50), ("adjustment", -50)])
async def test_credit_added_by_hand_is_not_paid_out(client, tenant, db, kind, amount):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    assert (await _move(client, tenant, cid, kind, amount)).status_code == 201
    r = await _move(client, tenant, cid, "payout", 50, till)
    assert r.status_code == 400 and "spent in the shop" in r.json()["detail"], r.text
    assert await _balance(db, till) == 500.0 and await _owed(client, tenant, cid) == -50.0


async def test_an_adjustment_with_a_cashbox_named_moves_no_cash_so_it_is_not_paid_out(client, tenant, db):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    assert (await _move(client, tenant, cid, "adjustment", -50, till)).status_code == 201
    assert await _balance(db, till) == 500.0
    await _most(client, tenant, cid, till, 0)


async def test_hand_added_credit_can_still_be_spent(client, tenant):
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 50)
    oid = await _job(client, tenant, cid, price=50)
    await _pay_from_credit(client, tenant, oid, 50)
    assert await _owed(client, tenant, cid) == 0.0


@pytest.mark.parametrize("gift_first", [True, False])
async def test_mixed_credit_pays_out_only_the_money_received(client, tenant, gift_first):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    for hand in (gift_first, not gift_first):
        r = await _move(client, tenant, cid, "advance", 30 if hand else 20, None if hand else till)
        assert r.status_code == 201, r.text
    await _most(client, tenant, cid, till, 20)
    await _most(client, tenant, cid, till, 0)


async def test_hand_added_credit_is_spent_before_the_customers_own_money(client, tenant):
    till = await _float(client, tenant)
    cid = await _credit(client, tenant, till, 40)
    await _move(client, tenant, cid, "advance", 50)
    await _pay_from_credit(client, tenant, await _job(client, tenant, cid, price=60), 60)
    await _most(client, tenant, cid, till, 30)


@pytest.mark.parametrize("undo", ["archive", "reopen"])
async def test_undoing_a_job_does_not_turn_hand_added_credit_into_cash(client, tenant, undo):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 50)
    oid = await _job(client, tenant, cid, price=50)
    if undo == "archive":
        await _pay_from_credit(client, tenant, oid, 50)
        r = await client.delete(f"/api/orders/{oid}", headers=tenant)
    else:
        for s in ("done", "new"):
            r = await client.patch(f"/api/orders/{oid}/status", json={"status": s}, headers=tenant)
            assert r.status_code == 200, r.text
    assert r.status_code < 300, r.text
    assert await _owed(client, tenant, cid) == -50.0
    await _most(client, tenant, cid, till, 0)


async def test_a_cash_job_does_not_turn_hand_added_credit_into_cash(client, tenant):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 50)
    oid = await _job(client, tenant, cid, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": till, "amount": 100}, headers=_key(tenant))
    assert r.status_code == 200, r.text
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": "done"}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _owed(client, tenant, cid) == -50.0
    await _most(client, tenant, cid, till, 0)


async def test_old_hand_added_credit_already_used_does_not_hold_back_new_money(client, tenant):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 50)
    await _pay_from_credit(client, tenant, await _job(client, tenant, cid, price=50), 50)
    assert (await _move(client, tenant, cid, "advance", 70, till)).status_code == 201
    await _most(client, tenant, cid, till, 70)


async def test_a_corrected_mistake_does_not_hold_back_money(client, tenant):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 50)
    assert (await _move(client, tenant, cid, "adjustment", 50)).status_code == 201
    assert (await _move(client, tenant, cid, "advance", 20, till)).status_code == 201
    await _most(client, tenant, cid, till, 20)


async def test_a_forgiven_debt_does_not_hold_back_money(client, tenant):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    assert (await _move(client, tenant, cid, "adjustment", 80)).status_code == 201     # owes 80
    assert (await _move(client, tenant, cid, "adjustment", -80)).status_code == 201    # forgiven
    assert (await _move(client, tenant, cid, "advance", 60, till)).status_code == 201
    await _most(client, tenant, cid, till, 60)


async def test_advances_recorded_before_the_mark_are_told_apart_by_their_cash_row(client, tenant, db):
    from sqlalchemy import update

    from backend.models import ClientLedgerEntry
    till = await _float(client, tenant)
    cid = await _credit(client, tenant, till, 25)
    await _move(client, tenant, cid, "advance", 40)
    await db.execute(update(ClientLedgerEntry).where(ClientLedgerEntry.client_id == cid).values(ref_type=None, ref_id=None))
    await db.commit()
    await _most(client, tenant, cid, till, 25)


async def test_merging_customers_keeps_hand_added_credit_apart(client, tenant):
    till = await _float(client, tenant)
    real, hand = await _credit(client, tenant, till, 25), await _client(client, tenant, "Dupe")
    await _move(client, tenant, hand, "advance", 40)
    r = await client.post("/api/clients/merge", json={"target_id": real, "source_ids": [hand]}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _owed(client, tenant, real) == -65.0
    await _most(client, tenant, real, till, 25)


async def test_payouts_at_once_never_reach_hand_added_credit(client, tenant, db):
    till = await _float(client, tenant)
    cid = await _credit(client, tenant, till, 30)
    await _move(client, tenant, cid, "advance", 30)
    rs = await asyncio.gather(*[_move(client, tenant, cid, "payout", 10, till) for _ in range(6)])
    assert sorted(r.status_code for r in rs) == [201] * 3 + [400] * 3, [r.text for r in rs]
    assert await _balance(db, till) == 500.0 and await _owed(client, tenant, cid) == -30.0


# ── Found by the rules check against Orderry, 28 Dec 2026 ────────────────────────────────────────
async def _pay_cash(client, h, oid, till, amount):
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": till, "amount": amount},
                          headers=_key(h))
    assert r.status_code == 200, r.text


async def _set(client, h, oid, status):
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": status}, headers=h)
    assert r.status_code == 200, r.text


async def test_a_corrected_mistake_gives_the_customers_own_money_back(client, tenant):
    till = await _float(client, tenant)
    cid = await _credit(client, tenant, till, 100)
    await _move(client, tenant, cid, "adjustment", 40)
    await _move(client, tenant, cid, "adjustment", -40)
    await _most(client, tenant, cid, till, 100)


@pytest.mark.parametrize("close_first", [True, False])
async def test_paying_and_closing_in_either_order_gives_the_same_answer(client, tenant, close_first):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 100)
    oid = await _job(client, tenant, cid, price=100)
    if close_first:
        await _set(client, tenant, oid, "done")
    await _pay_cash(client, tenant, oid, till, 100)
    if not close_first:
        await _set(client, tenant, oid, "done")
    assert await _owed(client, tenant, cid) == -100.0
    await _most(client, tenant, cid, till, 0)


@pytest.mark.parametrize("kind", ["cash", "cashless", "card"])
async def test_a_job_paid_with_hand_added_credit_is_not_refunded_in_money(client, tenant, db, kind):
    till = await _float(client, tenant)
    acc = till if kind == "cash" else await _acct(client, tenant, "Other", kind)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 60)
    oid = await _job(client, tenant, cid, price=100)
    await _pay_from_credit(client, tenant, oid, 60)
    await _pay_cash(client, tenant, oid, till, 40)
    async def refund(amount):
        return await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": acc, "amount": amount, "reason": "Goodwill"},
                                 headers=_key(tenant))
    r = await refund(41)
    assert r.status_code == 400 and "credit note" in r.json()["detail"], r.text
    r = await refund(40)
    assert r.status_code == 201, r.text
    assert (await refund(1)).status_code == 400


async def test_the_customers_own_credit_can_still_be_refunded_to_the_bank(client, tenant):
    till = await _float(client, tenant)
    bank = await _acct(client, tenant, "Bank", "cashless")
    cid = await _credit(client, tenant, till, 50)
    oid = await _job(client, tenant, cid, price=50)
    await _pay_from_credit(client, tenant, oid, 50)
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "account_id": bank, "amount": 50, "reason": "Goodwill"},
                          headers=_key(tenant))
    assert r.status_code == 201, r.text


async def _note(client, h, amount, **on):
    r = await client.post("/api/finance/credit-notes", json={**on, "lines": [{"description": "Goodwill", "qty": 1,
                                                                     "unit_price": amount}]}, headers=h)
    assert r.status_code in (200, 201), r.text
    nid = r.json()["id"]
    r = await client.post(f"/api/finance/credit-notes/{nid}/issue", headers=h)
    assert r.status_code == 200, r.text


async def test_a_credit_note_on_its_own_is_credit_and_not_cash(client, tenant):
    till = await _float(client, tenant)
    cid = await _credit(client, tenant, till, 20)
    await _note(client, tenant, 100, client_id=cid)
    assert await _owed(client, tenant, cid) == -120.0
    await _most(client, tenant, cid, till, 20)


@pytest.mark.parametrize("by_hand", [True, False])
async def test_a_credit_note_pays_out_only_what_was_paid_with_money(client, tenant, by_hand):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _move(client, tenant, cid, "advance", 100, None if by_hand else till)
    oid = await _job(client, tenant, cid, price=100)
    await _pay_from_credit(client, tenant, oid, 100)
    await _set(client, tenant, oid, "done")
    r = await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    await _note(client, tenant, 100, invoice_id=r.json()["id"])
    assert await _owed(client, tenant, cid) == -100.0
    await _most(client, tenant, cid, till, 0 if by_hand else 100)


async def _supplier_debt(db, cid, amount):
    from sqlalchemy import select

    from backend.models import Client
    from backend.services.ledger import post_contact_ledger
    org = (await db.execute(select(Client.org_id).where(Client.id == cid))).scalar_one()
    await post_contact_ledger(db, org, cid, "posting", -amount, ref_type="posting", ref_id="p1")
    await db.commit()


async def test_what_we_owe_a_supplier_is_not_customer_credit(client, tenant, db):
    till = await _float(client, tenant)
    cid = await _client(client, tenant)
    await _supplier_debt(db, cid, 500)
    oid = await _job(client, tenant, cid, price=100)
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "balance", "amount": 100}, headers=_key(tenant))
    assert r.status_code == 400, r.text
    await _most(client, tenant, cid, till, 0)
    assert (await _move(client, tenant, cid, "advance", 30, till)).status_code == 201    # their own money still works
    await _pay_from_credit(client, tenant, oid, 10)
    await _most(client, tenant, cid, till, 20)


async def _overpaid(client, h, till):
    """100 taken on a job that came to 60; the other 40 then paid a second job."""
    cid = await _client(client, h)
    a, b = await _job(client, h, cid, price=60), await _job(client, h, cid, price=40)
    r = await client.post(f"/api/cash/orders/{a}/prepay", json={"account_id": till, "amount": 100}, headers=_key(h))
    assert r.status_code in (200, 201), r.text
    await _set(client, h, a, "done")
    return cid, a, b


@pytest.mark.parametrize("spent", [True, False])
async def test_an_overpayment_that_paid_another_job_is_not_given_back_again(client, tenant, db, spent):
    till = await _float(client, tenant)
    cid, a, b = await _overpaid(client, tenant, till)
    if spent:
        await _pay_from_credit(client, tenant, b, 40)
    r = await client.post(f"/api/cash/orders/{a}/refund", json={"account_id": till, "amount": 40}, headers=_key(tenant))
    assert r.status_code == (400 if spent else 201), r.text
    r = await client.post(f"/api/orders/{a}/archive", json={"reason": "x", "refund": True}, headers=tenant)
    assert r.status_code == 200, r.text
    assert await _balance(db, till) == (540.0 if spent else 500.0)
    assert await _owed(client, tenant, cid) == 0.0
