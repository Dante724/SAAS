"""QA L6: a reopened, paid job read "Credit ₹7,328" on its client card.

Closing bills the job to the client's ledger; reopening reverses that charge while the payments
stay, so the client's balance is negative. That money is the reopened job's prepayment, not credit
the customer can spend. The order now says what this job holds (client_held_here) and how much of the
client's credit is really free (client_credit_free), so the drawer can tell them apart."""
import pytest

from backend.tests.test_balance_pay_double_spend import _balance, _close, _credit_client, _job, _move, _till


async def _order(client, h, oid):
    r = await client.get(f"/api/orders/{oid}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _pay_cash(client, h, oid, acc, amount):
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": acc, "amount": amount},
                          headers=h)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_reopened_paid_job_holds_its_money_it_is_not_free_credit(client, tenant):
    acc = await _till(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "Paid up"}, headers=tenant)).json()["id"]
    oid = await _job(client, tenant, cid, 100)
    await _pay_cash(client, tenant, oid, acc, 100)
    await _close(client, tenant, oid)
    closed = await _order(client, tenant, oid)
    assert "client_credit_free" not in closed and "client_held_here" not in closed           # balance 0
    await _move(client, tenant, oid, "in_repair")
    assert await _balance(client, tenant, cid) == pytest.approx(-100)        # what QA saw as "Credit"
    o = await _order(client, tenant, oid)
    assert o["client_held_here"] == pytest.approx(100)
    assert o["client_credit_free"] == pytest.approx(0)                       # all of it is this job's


@pytest.mark.asyncio
async def test_real_credit_beside_a_reopened_job_is_still_free(client, tenant):
    acc = await _till(client, tenant)
    cid = await _credit_client(client, tenant, 30)                          # 30 of real credit
    oid = await _job(client, tenant, cid, 100)
    await _pay_cash(client, tenant, oid, acc, 100)
    await _close(client, tenant, oid)
    await _move(client, tenant, oid, "in_repair")
    o = await _order(client, tenant, oid)
    assert o["client"]["balance"] == pytest.approx(-130)
    assert o["client_held_here"] == pytest.approx(100) and o["client_credit_free"] == pytest.approx(30)


@pytest.mark.asyncio
async def test_a_job_paid_from_credit_does_not_claim_another_jobs_money(client, tenant):
    """Review: counting every payment as "held here" let a job paid from credit claim the cash
    another open job holds. Its own ledger rows net to 0, so it claims nothing."""
    acc = await _till(client, tenant)
    cid = await _credit_client(client, tenant, 100)
    a, b = await _job(client, tenant, cid, 100), await _job(client, tenant, cid, 50)
    r = await client.post(f"/api/cash/orders/{a}/pay", json={"method": "balance"}, headers=tenant)
    assert r.status_code == 200, r.text
    await _pay_cash(client, tenant, b, acc, 50)
    assert await _balance(client, tenant, cid) == pytest.approx(-50)          # B's cash, held for B
    oa, ob = await _order(client, tenant, a), await _order(client, tenant, b)
    assert oa["client_held_here"] == pytest.approx(0) and oa["client_credit_free"] == pytest.approx(0)
    assert ob["client_held_here"] == pytest.approx(50)
