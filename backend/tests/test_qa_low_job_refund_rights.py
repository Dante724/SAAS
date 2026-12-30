"""QA low #8: a job refund needed "Use finance" (can_view_finance) even for a role with the refund
rights; a till refund doesn't. Both now need the same: "Create returns" plus the refund right for
the payment type the money goes out in (cash / bank / card)."""
import pytest

from backend.tests import secfix_c_helpers as C

# The QA "Front desk": takes payments and refunds, no "Use finance".
DESK = {"can_view_finance": False, "can_take_payments": True, "can_make_client_payments": True,
        "can_create_returns": True, "can_refund_cash": True, "can_refund_cashless": True,
        "can_refund_card_payments": True, "can_create_tickets": True, "can_view_cashbox": True}


async def _deposit_job(client, H, loc, till, amount=100.0):
    oid, _ = await C.job(client, H, loc, amount)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={"amount": amount, "account_id": till},
                          headers=H)
    assert r.status_code == 201, r.text
    return oid


@pytest.mark.asyncio
async def test_job_refund_without_use_finance(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid = await _deposit_job(client, H, loc, till)
    rid = await C.role(db, org, "Front desk", **DESK)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 40, "account_id": till}, headers=S)
    assert r.status_code == 201, r.text
    assert await C.balance(client, H, till) == 60


@pytest.mark.asyncio
async def test_job_refund_still_needs_the_refund_rights(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid = await _deposit_job(client, H, loc, till)
    no_returns = await C.role(db, org, "No returns", **{**DESK, "can_create_returns": False})
    S, _ = await C.staff(client, H, no_returns, location_id=loc, name="A")
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 10, "account_id": till}, headers=S)
    assert r.status_code == 403, r.text
    no_cash = await C.role(db, org, "No cash", **{**DESK, "can_refund_cash": False})
    S2, _ = await C.staff(client, H, no_cash, location_id=loc, name="B")
    r = await client.post(f"/api/cash/orders/{oid}/refund", json={"amount": 10, "account_id": till}, headers=S2)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Your role can't refund in cash. Refund to the card, or ask a manager."
    assert await C.balance(client, H, till) == 100
