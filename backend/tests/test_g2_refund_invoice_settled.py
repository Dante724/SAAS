"""A refund that takes money off a job's price leaves the job's invoice settled: the customer was
charged less and paid less by the same amount, so the invoice must not start showing a balance
owed. The nightly integrity sweep reports an invoice whose paid/credited amounts no longer match
the job it bills."""
import pytest
from sqlalchemy import select

from backend.tests import kit_helpers as K


async def _paid_job(client, h, *, send=False, price=100):
    loc = await K.loc(client, h)
    oid, cid = await K.job(client, h, loc)
    await K.add_line(client, h, oid, line_type="labour", kind="service", description="Repair", unit_price=price)
    till = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=h)).json()["id"]
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=h)).json()
    if send:
        r = await client.post(f"/api/finance/invoices/{inv['id']}/send", json={"to": "payer@example.test"}, headers=h)
        assert r.status_code in (200, 201), r.text
    r = await client.post(f"/api/finance/invoices/{inv['id']}/pay",
                          json={"method": "cash", "amount": price, "account_id": till}, headers=h)
    assert r.status_code == 200, r.text
    return oid, inv["id"], till


@pytest.mark.asyncio
@pytest.mark.parametrize("send", [False, True])
async def test_a_goodwill_refund_on_a_paid_invoice_leaves_it_settled(client, tenant, db, send):
    oid, iid, till = await _paid_job(client, tenant, send=send)
    assert (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()["status"] == "paid"
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "amount": 30, "account_id": till,
                                                        "reason": "goodwill"}, headers=tenant)
    assert r.status_code == 201, r.text
    o = await K.order(client, tenant, oid)
    assert o["total"] == pytest.approx(70)
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()
    owed = float(inv["total"]) - float(inv["amount_paid"]) - float(inv.get("credited") or 0)
    assert owed == pytest.approx(0), inv
    assert inv["status"] == "paid", inv


@pytest.mark.asyncio
async def test_the_sweep_reports_an_invoice_left_owing_on_a_settled_job(client, tenant, db):
    """State a refund used to leave behind: the job is settled, its only invoice still bills the
    old price. Written directly, as the sweep exists to find rows like these already in a shop."""
    from backend.models import Invoice
    from backend.services import reconcile
    oid, iid, till = await _paid_job(client, tenant)
    org = (await db.execute(select(Invoice.org_id).where(Invoice.id == iid))).scalar_one()
    assert not [m for m in await reconcile.find_mismatches(db, org_id=org) if m.entity_id == iid]
    # 30 given back and taken off the job's price; the invoice kept billing the old price
    r = await client.post("/api/returns/refunds", json={"order_id": oid, "amount": 30, "account_id": till,
                                                        "reason": "goodwill"}, headers=tenant)
    assert r.status_code == 201, r.text
    assert not [m for m in await reconcile.find_mismatches(db, org_id=org) if m.entity_id == iid]
    row = (await db.execute(select(Invoice).where(Invoice.id == iid))).scalar_one()
    await db.refresh(row)
    row.subtotal, row.total, row.status = 100, 100, "partial"
    await db.commit()
    found = [m for m in await reconcile.find_mismatches(db, org_id=org) if m.entity_id == iid]
    assert [m.check for m in found] == ["invoice_job"], found


@pytest.mark.asyncio
@pytest.mark.parametrize("send", [False, True])
async def test_deleting_the_refund_puts_the_invoice_back(client, tenant, db, send):
    from backend.models import Invoice
    from backend.services import reconcile
    oid, iid, till = await _paid_job(client, tenant, send=send)
    rid = (await client.post("/api/returns/refunds", json={"order_id": oid, "amount": 30, "account_id": till,
                                                          "reason": "goodwill"}, headers=tenant)).json()["id"]
    r = await client.delete(f"/api/returns/refunds/{rid}", headers=tenant)
    assert r.status_code in (200, 204), r.text
    assert (await K.order(client, tenant, oid))["total"] == pytest.approx(100)
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()
    assert (float(inv["total"]), float(inv["amount_paid"]), inv["status"]) == (100, 100, "paid"), inv
    org = (await db.execute(select(Invoice.org_id).where(Invoice.id == iid))).scalar_one()
    assert not [m for m in await reconcile.find_mismatches(db, org_id=org) if m.entity_id == iid]


@pytest.mark.asyncio
async def test_an_invoice_with_its_own_lines_on_top_of_the_job_is_not_reported(client, tenant, db):
    from backend.models import Invoice
    from backend.services import reconcile
    loc = await K.loc(client, tenant)
    oid, _ = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, line_type="labour", kind="service", description="Repair", unit_price=40)
    r = await client.post("/api/finance/invoices", headers=tenant, json={
        "order_ids": [oid], "lines": [{"kind": "custom", "description": "Extra part", "qty": 1, "unit_price": 15}]})
    assert r.status_code in (200, 201), r.text
    iid = r.json()["id"]
    org = (await db.execute(select(Invoice.org_id).where(Invoice.id == iid))).scalar_one()
    assert not [m for m in await reconcile.find_mismatches(db, org_id=org) if m.check == "invoice_job"]
