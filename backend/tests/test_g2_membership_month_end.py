"""Monthly membership billing keeps the day it started on: a member who joined on the 31st is
billed on the last day of February and then on the 31st again, not on the 28th for ever after.
A member whose dates already slipped (billed before this fix) keeps their current dates: nothing
guesses the day they lost."""
from datetime import date

import pytest
from sqlalchemy import select

from backend.models import Membership, MembershipPeriod, Organisation
from backend.services import memberships as svc
from backend.tests.test_memberships import _client_and_boat, _plan, _register, _sell, _service


def test_month_end_follows_the_start_day():
    start = date(2027, 1, 31)
    ends, at = [], start
    for _ in range(5):
        at = svc.monthly_period_end(start, at)
        ends.append(at)
    assert ends == [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30), date(2027, 5, 31), date(2027, 6, 30)]
    assert svc.monthly_period_end(date(2027, 1, 15), date(2027, 3, 15)) == date(2027, 4, 15)
    assert svc.monthly_period_end(date(2028, 1, 30), date(2028, 2, 29)) == date(2028, 3, 30)


def test_dates_that_already_slipped_are_left_alone():
    # term started on the 31st, but periods were already cut on the 28th before this fix
    assert svc.monthly_period_end(date(2027, 1, 31), date(2027, 3, 28)) == date(2027, 4, 28)


@pytest.mark.asyncio
async def test_the_sweep_bills_a_31st_member_on_month_ends(client, db):
    H, org_id = await _register(client)
    plan = await _plan(client, H, await _service(client, H, "Oil change", 80))
    cid, boat = await _client_and_boat(client, H)
    m = await _sell(client, H, plan["id"], cid, boat, billing="monthly")
    # as if sold on 31 January: dates of the first period, written the way the sale writes them
    row = (await db.execute(select(Membership).where(Membership.id == m["id"]))).scalar_one()
    first = (await db.execute(select(MembershipPeriod).where(MembershipPeriod.membership_id == m["id"]))).scalar_one()
    row.term_start, row.term_end = date(2027, 1, 31), date(2028, 1, 31)
    row.period_start, row.period_end = svc.first_period("monthly", row.term_start, row.term_end)
    first.period_start, first.period_end, first.due_on = row.period_start, row.period_end, row.period_start
    await db.commit()
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one()
    till = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=H)).json()["id"]

    async def pay_all():            # a member who pays stays active
        for iid, amount in (await db.execute(select(MembershipPeriod.invoice_id, MembershipPeriod.amount).where(
                MembershipPeriod.membership_id == m["id"], MembershipPeriod.paid_at.is_(None)))).all():
            r = await client.post(f"/api/finance/invoices/{iid}/pay", headers=H,
                                  json={"amount": float(amount), "method": "cash", "account_id": till})
            assert r.status_code == 200, r.text
    for day in (date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)):
        await pay_all()
        await svc.sweep(db, org, today=day)
        await db.commit()
    ends = (await db.execute(select(MembershipPeriod.period_end).where(MembershipPeriod.membership_id == m["id"])
                             .order_by(MembershipPeriod.period_start))).scalars().all()
    assert ends == [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30), date(2027, 5, 31)]
