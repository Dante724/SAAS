"""QA 18 Dec 2026, medium bugs M4-M6: money on a job's Invoices and payments tab.

M4  New Specialist (and Partner) roles saw the tab, while its invoice list refused them.
M5  Any role could set the deposit the customer is asked to pay; it needs "Take payments".
M6  A gift card on a job needed discount rights; it is a way to pay, so "Take payments" does too.
"""
import pytest

from backend.services import permissions as P
from backend.tests import secfix_c_helpers as C

PAYS = {"can_create_tickets": True, "can_take_payments": True}
NO_PAY = {"can_create_tickets": True}


def test_new_technician_roles_dont_get_the_invoices_tab():
    for name in ("Specialist", "Partner"):
        assert P.TEMPLATES[name].get("can_view_invoices_tab") is False, name
    assert "can_view_invoices_tab" not in P.TEMPLATES["Manager"]


@pytest.mark.asyncio
async def test_deposit_needs_take_payments(client, db):
    H, org, loc = await C.shop(client)
    oid, _ = await C.job(client, H, loc, amount=200.0)
    tech, _ = await C.staff(client, H, await C.role(db, org, "Tech", **NO_PAY), location_id=loc)
    r = await client.patch(f"/api/orders/{oid}/deposit", json={"percent": 50}, headers=tech)
    assert r.status_code == 403, r.text
    assert "Take payments" in r.json()["detail"]
    desk, _ = await C.staff(client, H, await C.role(db, org, "Desk", **PAYS), location_id=loc)
    r = await client.patch(f"/api/orders/{oid}/deposit", json={"percent": 50}, headers=desk)
    assert r.status_code == 200, r.text
    assert r.json()["deposit_amount"] == 100.0


async def _gift_card(client, H, till, value=50.0):
    cid = (await client.post("/api/clients", json={"name": "Gina"}, headers=H)).json()["id"]
    r = await client.post("/api/giftcards", json={"client_id": cid, "value": value, "account_id": till}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["code_full"]


@pytest.mark.asyncio
async def test_gift_card_on_a_job_takes_take_payments_or_discount_rights(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    oid, _ = await C.job(client, H, loc, amount=100.0)
    code = await _gift_card(client, H, till)
    # nobody without either right
    tech, _ = await C.staff(client, H, await C.role(db, org, "Tech", **NO_PAY), location_id=loc)
    r = await client.post(f"/api/orders/{oid}/redeem-giftcard", json={"code": code, "amount": 10}, headers=tech)
    assert r.status_code == 403, r.text
    # the front desk, who takes payments but gives no discounts outright
    desk, _ = await C.staff(client, H, await C.role(db, org, "Desk", **PAYS), location_id=loc)
    r = await client.post(f"/api/orders/{oid}/redeem-giftcard", json={"code": code, "amount": 10}, headers=desk)
    assert r.status_code == 200, r.text
    # and whoever had it before (discounts without a PIN) still does
    mgr, _ = await C.staff(client, H, await C.role(db, org, "Mgr", can_create_tickets=True, can_set_discount=True,
                                                   can_discount_no_approval=True), location_id=loc)
    r = await client.post(f"/api/orders/{oid}/redeem-giftcard", json={"code": code, "amount": 10}, headers=mgr)
    assert r.status_code == 200, r.text
