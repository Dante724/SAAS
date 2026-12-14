"""A refund that lowers a job's price, against every shape of invoice: tax included in the price
or added on top, sent or not, a part or the whole amount, two invoices on one job, money held on
the job, an invoice with a discount, and two refunds in a row. After the refund each invoice bills
the lower price (subtotal, tax and total as the job's lines give them), keeps nothing owing, and
deleting the refund puts every figure back exactly. The integrity sweep stays clean throughout."""
import pytest
from sqlalchemy import select

from backend.tests import kit_helpers as K

FIELDS = ("subtotal", "discount", "tax", "total", "amount_paid", "status")


async def _till(client, h):
    return (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=h)).json()["id"]


async def _job(client, h, *, mode, lines=(100,)):
    loc = await K.loc(client, h)
    oid, _ = await K.job(client, h, loc)
    for price in lines:
        await K.add_line(client, h, oid, line_type="labour", kind="service", description="Repair",
                         unit_price=price, tax_rate=20 if mode else 0, tax_mode=mode or "imposed")
    return oid, [ln["id"] for ln in await K.lines(client, h, oid)]


async def _inv(client, h, iid):
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=h)).json()
    return {k: (inv[k] if k == "status" else round(float(inv.get(k) or 0), 2)) for k in FIELDS}


async def _pay(client, h, iid, till, amount):
    r = await client.post(f"/api/finance/invoices/{iid}/pay",
                          json={"method": "cash", "amount": amount, "account_id": till}, headers=h)
    assert r.status_code == 200, r.text


async def _refund(client, h, oid, till, amount):
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "amount": amount, "account_id": till,
                                                        "reason": "goodwill"}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _delete(client, h, rid):
    r = await client.delete(f"/api/returns/refunds/{rid}", headers=h)
    assert r.status_code in (200, 204), r.text


async def _clean(db, h, client):
    from backend.services import reconcile
    org = (await client.get("/api/auth/me", headers=h)).json()["org_id"]
    db.expire_all()
    assert await reconcile.find_mismatches(db, org_id=org) == []


def _owing(inv):
    return round(inv["total"] - inv["amount_paid"], 2)


async def _matches_job(client, h, oid, inv):
    o = await K.order(client, h, oid)
    assert (inv["tax"], inv["subtotal"]) == (pytest.approx(o["tax"]), pytest.approx(o["total"] - o["tax"]))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["included", "imposed", None])
@pytest.mark.parametrize("send", [False, True])
@pytest.mark.parametrize("part", [True, False])
async def test_one_invoice(client, tenant, db, mode, send, part):
    oid, _ = await _job(client, tenant, mode=mode)
    till = await _till(client, tenant)
    iid = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    if send:
        r = await client.post(f"/api/finance/invoices/{iid}/send", json={"to": "payer@example.test"}, headers=tenant)
        assert r.status_code == 200, r.text
    before = await _inv(client, tenant, iid)
    await _pay(client, tenant, iid, till, before["total"])
    paid = await _inv(client, tenant, iid)
    amount = 30 if part else paid["total"]
    rid = await _refund(client, tenant, oid, till, amount)
    inv = await _inv(client, tenant, iid)
    assert inv["total"] == pytest.approx(paid["total"] - amount)
    assert inv["amount_paid"] == pytest.approx(paid["amount_paid"] - amount)
    assert _owing(inv) == 0 and inv["subtotal"] >= 0 and inv["tax"] >= 0, inv
    assert inv["status"] == ("paid" if part else ("issued" if send else "draft")), inv
    await _matches_job(client, tenant, oid, inv)
    await _clean(db, tenant, client)
    await _delete(client, tenant, rid)
    assert await _inv(client, tenant, iid) == paid
    await _clean(db, tenant, client)


@pytest.mark.asyncio
@pytest.mark.parametrize("send", [False, True])
async def test_two_invoices_on_one_job(client, tenant, db, send):
    oid, (a, b) = await _job(client, tenant, mode=None, lines=(100, 100))
    till = await _till(client, tenant)
    invs = []
    for line in (a, b):
        r = await client.post(f"/api/cash/orders/{oid}/invoices", json={"line_ids": [line]}, headers=tenant)
        assert r.status_code == 201, r.text
        invs.append(r.json()["invoice_id"])
    for iid in invs:
        if send:
            assert (await client.post(f"/api/finance/invoices/{iid}/send", json={"to": "payer@example.test"},
                                      headers=tenant)).status_code == 200
        await _pay(client, tenant, iid, till, 100)
    paid = [await _inv(client, tenant, i) for i in invs]
    rid = await _refund(client, tenant, oid, till, 150)
    now = [await _inv(client, tenant, i) for i in invs]
    assert sorted(x["total"] for x in now) == [0, 50]
    assert all(_owing(x) == 0 for x in now), now
    assert (await K.order(client, tenant, oid))["total"] == pytest.approx(50)
    await _clean(db, tenant, client)
    await _delete(client, tenant, rid)
    assert [await _inv(client, tenant, i) for i in invs] == paid
    await _clean(db, tenant, client)


@pytest.mark.asyncio
@pytest.mark.parametrize("send", [False, True])
async def test_money_held_on_the_job_and_an_invoice(client, tenant, db, send):
    """Paid 130 on a 100 job: 30 is held as an overpayment. A 50 refund gives the 30 back first
    (the price stays) and takes 20 off the price and the invoice."""
    oid, _ = await _job(client, tenant, mode="included")
    till = await _till(client, tenant)
    iid = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    if send:
        assert (await client.post(f"/api/finance/invoices/{iid}/send", json={"to": "payer@example.test"},
                                  headers=tenant)).status_code == 200
    await _pay(client, tenant, iid, till, 100)
    r = await client.post(f"/api/cash/orders/{oid}/prepay", json={"amount": 30, "account_id": till}, headers=tenant)
    assert r.status_code == 201, r.text
    paid = await _inv(client, tenant, iid)
    rid = await _refund(client, tenant, oid, till, 50)
    inv = await _inv(client, tenant, iid)
    assert (inv["total"], inv["amount_paid"], inv["status"]) == (80, 80, "paid"), inv
    assert (await K.order(client, tenant, oid))["total"] == pytest.approx(80)
    await _matches_job(client, tenant, oid, inv)
    await _clean(db, tenant, client)
    await _delete(client, tenant, rid)
    assert await _inv(client, tenant, iid) == paid
    await _clean(db, tenant, client)


@pytest.mark.asyncio
async def test_an_invoice_with_a_discount(client, tenant, db):
    oid, _ = await _job(client, tenant, mode="imposed")
    till = await _till(client, tenant)
    r = await client.post("/api/finance/invoices", json={"order_id": oid, "discount_pct": 10}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    iid = r.json()["id"]
    before = await _inv(client, tenant, iid)
    await _pay(client, tenant, iid, till, before["total"])
    paid = await _inv(client, tenant, iid)
    rid = await _refund(client, tenant, oid, till, 30)
    inv = await _inv(client, tenant, iid)
    assert inv["discount"] == paid["discount"]
    assert inv["total"] == pytest.approx(paid["total"] - 30) and _owing(inv) == 0 and inv["status"] == "paid", inv
    await _clean(db, tenant, client)
    await _delete(client, tenant, rid)
    assert await _inv(client, tenant, iid) == paid
    await _clean(db, tenant, client)


@pytest.mark.asyncio
@pytest.mark.parametrize("send", [False, True])
async def test_two_refunds_then_the_first_deleted(client, tenant, db, send):
    oid, _ = await _job(client, tenant, mode="included")
    till = await _till(client, tenant)
    iid = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    if send:
        assert (await client.post(f"/api/finance/invoices/{iid}/send", json={"to": "payer@example.test"},
                                  headers=tenant)).status_code == 200
    await _pay(client, tenant, iid, till, 100)
    first = await _refund(client, tenant, oid, till, 30)
    await _refund(client, tenant, oid, till, 20)
    inv = await _inv(client, tenant, iid)
    assert (inv["total"], inv["amount_paid"], inv["status"]) == (50, 50, "paid"), inv
    await _delete(client, tenant, first)
    inv = await _inv(client, tenant, iid)
    assert (inv["total"], inv["amount_paid"], inv["status"]) == (80, 80, "paid"), inv
    await _matches_job(client, tenant, oid, inv)
    await _clean(db, tenant, client)
