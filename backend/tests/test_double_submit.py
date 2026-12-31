"""Double clicks and two people on one job must move stock and money once (QA multi-shop run,
31 Oct 2026). Each race is replayed deterministically: session A reads the record, session B
does the same action and commits, then A acts on its stale copy — exactly what two requests
in flight at once do."""
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import Order, StockMovement
from backend.tests import kit_helpers as K

P = {"line_type": "part", "kind": "product", "description": "Part", "unit_price": 20}


def _other(db):
    return async_sessionmaker(db.bind, expire_on_commit=False)


async def _estimate_with_part(client, h, qty=2, stock=10):
    await client.get("/api/statuses?is_estimate=true", headers=h)   # seed estimate statuses
    loc = await K.loc(client, h)
    pid = await K.part(client, h, loc, "Screen", 50, 10, qty=stock)
    oid, cid = await K.job(client, h, loc, estimate=True)
    await K.add_line(client, h, oid, ref_id=pid, qty=qty, **P)
    return oid, pid, cid


async def _uses(db, oid):
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(StockMovement).where(
        StockMovement.ref_id == oid, StockMovement.movement_type == "use"))).scalar_one()


# ── 1. estimate → work order converts once ─────────────────────────────────────────────────────
class _Emp:
    id = None

    def __init__(self, org_id):
        self.org_id = org_id


@pytest.mark.asyncio
async def test_convert_twice_from_stale_copies_converts_once(client, tenant, db):
    from backend.routers.orders import _convert_estimate
    oid, pid, _ = await _estimate_with_part(client, tenant)
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()   # A: still an estimate
    async with _other(db)() as b:
        est = (await b.execute(select(Order).where(Order.id == oid))).scalar_one()
        assert await _convert_estimate(b, _Emp(est.org_id), est) == oid
    number = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["order_number"]
    assert await _convert_estimate(db, _Emp(stale.org_id), stale) is None          # A lost the race
    await db.rollback()
    assert await K.stock(client, tenant, pid) == 8                                 # deducted once
    assert await _uses(db, oid) == 1
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["order_number"] == number
    nxt = await client.post("/api/orders", headers=tenant, json={
        "client_id": None, "location_id": await K.loc(client, tenant), "complaint": "x", "lines": []})
    assert int(nxt.json()["order_number"][3:]) == int(number[3:]) + 1             # no WO number burned


@pytest.mark.asyncio
async def test_second_convert_click_returns_the_work_order(client, tenant):
    oid, pid, _ = await _estimate_with_part(client, tenant)
    assert (await client.post(f"/api/orders/{oid}/convert", headers=tenant)).status_code == 200
    r = await client.post(f"/api/orders/{oid}/convert", headers=tenant)
    assert r.status_code == 200 and r.json()["order_id"] == oid, r.text      # the screen just opens it
    assert await K.stock(client, tenant, pid) == 8                           # nothing deducted again


@pytest.mark.asyncio
async def test_double_customer_accept_converts_once(client, tenant, db):
    from backend.routers.public import _decide_estimate
    oid, pid, _ = await _estimate_with_part(client, tenant)
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    async with _other(db)() as b:
        o = (await b.execute(select(Order).where(Order.id == oid))).scalar_one()
        assert await _decide_estimate(b, o, "accept", None, "Bob") == oid
        await b.commit()
    with pytest.raises(HTTPException) as e:                 # second tap: refused, nothing moves
        await _decide_estimate(db, stale, "accept", None, "Bob")
    assert e.value.status_code == 409
    await db.rollback()
    assert await K.stock(client, tenant, pid) == 8
    assert await _uses(db, oid) == 1
    o = await K.order(client, tenant, oid)
    assert o["is_estimate"] is False


@pytest.mark.asyncio
async def test_accept_after_staff_convert_does_not_convert_again(client, tenant, db):
    from backend.routers.public import _decide_estimate
    oid, pid, _ = await _estimate_with_part(client, tenant)
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    assert (await client.post(f"/api/orders/{oid}/convert", headers=tenant)).status_code == 200
    with pytest.raises(HTTPException) as e:
        await _decide_estimate(db, stale, "accept", None, "Bob")
    assert e.value.status_code == 409
    await db.rollback()
    assert await K.stock(client, tenant, pid) == 8
    assert await _uses(db, oid) == 1


@pytest.mark.asyncio
async def test_declined_estimate_cannot_be_accepted_later(client, tenant):
    oid, pid, _ = await _estimate_with_part(client, tenant)
    tok = (await K.order(client, tenant, oid))["public_token"]
    await client.patch(f"/api/orders/{oid}/status", json={"status": "est_sent"}, headers=tenant)   # a draft can't be answered
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "decline", "name": "Bob"})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "Bob"})
    assert r.status_code == 409, r.text
    o = await K.order(client, tenant, oid)
    assert o["is_estimate"] is True and await K.stock(client, tenant, pid) == 10


# ── 2 + 3 + 12. approved recommendations ───────────────────────────────────────────────────────
async def _wo_with_product_rec(client, h, stock=10, qty=2, cost=10):
    loc = await K.loc(client, h)
    pid = await K.part(client, h, loc, "Battery", 50, cost, qty=stock)
    oid, _ = await K.job(client, h, loc)
    r = await client.post(f"/api/orders/{oid}/recommendations", headers=h, json={
        "title": "Battery", "kind": "product", "ref_id": pid, "qty": qty, "unit_price": 50})
    assert r.status_code == 201, r.text
    await client.post(f"/api/orders/{oid}/recommendations/publish-all", headers=h, json={})
    return oid, pid, r.json()["id"]


@pytest.mark.asyncio
async def test_approved_product_rec_takes_stock_and_cost_and_delete_returns_it(client, tenant):
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    tok = (await K.order(client, tenant, oid))["public_token"]
    r = await client.post(f"/api/public/track/{tok}/recommendations/decide", json={"approve_ids": [rid]})
    assert r.status_code == 200 and r.json()["approved"] == 1, r.text
    assert await K.stock(client, tenant, pid) == 8                  # the part left the shelf
    ln = [x for x in await K.lines(client, tenant, oid) if x["kind"] == "product"][0]
    assert ln["cost_price"] == 10                                    # profit sees the real cost
    r = await client.delete(f"/api/orders/{oid}/lines/{ln['id']}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await K.stock(client, tenant, pid) == 10                 # back to where it was, no phantom


@pytest.mark.asyncio
async def test_staff_approve_for_customer_takes_stock(client, tenant):
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    r = await client.post(f"/api/orders/{oid}/recommendations/{rid}/approve-for-customer",
                          headers=tenant, json={"how": "phone"})
    assert r.status_code == 200, r.text
    assert await K.stock(client, tenant, pid) == 8


@pytest.mark.asyncio
async def test_double_decide_from_stale_copies_adds_once_and_total_matches_lines(client, tenant, db):
    from backend.routers.public import RecDecideIn, _decide_recommendations
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    await K.add_line(client, tenant, oid, line_type="labour", kind="service", description="Fit", unit_price=30, qty=1)
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    from backend.models import Recommendation
    stale_rec = (await db.execute(select(Recommendation).where(Recommendation.id == rid))).scalar_one()   # A: "sent"
    async with _other(db)() as b:
        o = (await b.execute(select(Order).where(Order.id == oid))).scalar_one()
        assert (await _decide_recommendations(b, o, RecDecideIn(approve_ids=[rid])))["approved"] == 1
        await b.commit()
    res = await _decide_recommendations(db, stale, RecDecideIn(approve_ids=[rid]))
    await db.commit()
    assert res["approved"] == 0 and res["skipped"] == [rid] and stale_rec is not None
    o = await K.order(client, tenant, oid)
    assert [x["description"] for x in o["lines"]].count("Battery") == 1
    assert o["total"] == pytest.approx(sum(x["total"] for x in o["lines"]))
    assert await K.stock(client, tenant, pid) == 8


@pytest.mark.asyncio
async def test_two_different_approvals_at_once_both_count(client, tenant):
    """Customer approves one item while staff take another by phone: both lines and the total
    agree. (The lost update is a Postgres READ COMMITTED race; both requests take lock_order.)"""
    import asyncio
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    r2 = await client.post(f"/api/orders/{oid}/recommendations", headers=tenant, json={
        "title": "Case", "kind": "custom", "qty": 1, "unit_price": 15})
    await client.post(f"/api/orders/{oid}/recommendations/publish-all", headers=tenant, json={})
    tok = (await K.order(client, tenant, oid))["public_token"]
    a, b = await asyncio.gather(
        client.post(f"/api/public/track/{tok}/recommendations/decide", json={"approve_ids": [rid]}),
        client.post(f"/api/orders/{oid}/recommendations/{r2.json()['id']}/approve-for-customer",
                    headers=tenant, json={"how": "phone"}))
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
    o = await K.order(client, tenant, oid)
    assert o["total"] == pytest.approx(sum(x["total"] for x in o["lines"])) == pytest.approx(115)


@pytest.mark.asyncio
async def test_customer_cannot_add_recommendations_to_a_closed_job(client, tenant):
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    sts = (await client.get("/api/statuses?is_estimate=false", headers=tenant)).json()
    sts = sts if isinstance(sts, list) else sts.get("items", [])
    closed = next(s["key"] for s in sts if s.get("status_group") == "closed")
    r = await client.patch(f"/api/orders/{oid}/status", headers=tenant, json={"status": closed, "force": True})
    assert r.status_code == 200, r.text
    tok = (await K.order(client, tenant, oid))["public_token"]
    r = await client.post(f"/api/public/track/{tok}/recommendations/decide", json={"approve_ids": [rid]})
    assert r.status_code == 409, r.text
    assert await K.stock(client, tenant, pid) == 10


# ── 4. payments: Idempotency-Key on every desktop money path ───────────────────────────────────
async def _till(client, h):
    return (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=h)).json()["id"]


async def _balance(client, h, aid):
    accs = (await client.get("/api/cash/accounts", headers=h)).json()
    accs = accs if isinstance(accs, list) else accs.get("items", [])
    return float(next(a for a in accs if a["id"] == aid)["balance"])


async def _priced_job(client, h, total=100):
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15559"}, headers=h)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=h)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", json={
        "line_type": "labour", "description": "Fix", "qty": 1, "unit_price": total}, headers=h)
    return cid, oid


@pytest.mark.asyncio
async def test_prepay_double_click_with_same_key_posts_once(client, tenant):
    _cid, oid = await _priced_job(client, tenant)
    till = await _till(client, tenant)
    h = {**tenant, "Idempotency-Key": "prepay-1"}
    for _ in range(2):
        r = await client.post(f"/api/cash/orders/{oid}/prepay", headers=h, json={"amount": 30, "account_id": till})
        assert r.status_code == 201, r.text
        assert r.json()["prepaid"] == 30
    assert await _balance(client, tenant, till) == 30
    o = await K.order(client, tenant, oid)
    assert float(o.get("prepayment_total") or 30) == 30


@pytest.mark.asyncio
async def test_two_prepayments_from_stale_copies_both_count(client, tenant, db):
    from backend.models import Employee
    from backend.routers.cash import PrepayIn, _prepay_order
    _cid, oid = await _priced_job(client, tenant)
    till = await _till(client, tenant)
    stale = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()   # A: prepaid 0
    me = (await db.execute(select(Employee))).scalars().first()
    assert (await client.post(f"/api/cash/orders/{oid}/prepay", headers=tenant,
                              json={"amount": 30, "account_id": till})).status_code == 201
    r = await _prepay_order(oid, PrepayIn(amount=20, account_id=till), db, me)
    assert r["prepaid"] == 50 and stale is not None


@pytest.mark.asyncio
async def test_invoice_payment_double_click_with_same_key_posts_once(client, tenant):
    cid, oid = await _priced_job(client, tenant)
    till = await _till(client, tenant)
    inv = await K.invoice(client, tenant, oid, cid)
    h = {**tenant, "Idempotency-Key": "inv-pay-1"}
    for _ in range(2):
        r = await client.post(f"/api/finance/invoices/{inv}/pay", headers=h,
                              json={"amount": 40, "method": "cash", "account_id": till})
        assert r.status_code == 200, r.text
        assert r.json()["amount_paid"] == 40
    assert await _balance(client, tenant, till) == 40


@pytest.mark.asyncio
async def test_pos_charge_double_click_with_same_key_makes_one_sale(client, tenant):
    till = await _till(client, tenant)
    h = {**tenant, "Idempotency-Key": "sale-1"}
    body = {"account_id": till, "lines": [
        {"line_type": "labour", "kind": "custom", "description": "Diagnostic", "qty": 1, "unit_price": 45}]}
    ids = set()
    for _ in range(2):
        r = await client.post("/api/sales", headers=h, json=body)
        assert r.status_code == 201, r.text
        ids.add(r.json()["id"])
    assert len(ids) == 1
    assert await _balance(client, tenant, till) == 45


@pytest.mark.asyncio
async def test_order_payment_double_click_with_same_key_posts_once(client, tenant):
    _cid, oid = await _priced_job(client, tenant)
    till = await _till(client, tenant)
    h = {**tenant, "Idempotency-Key": "pay-1"}
    for _ in range(2):
        r = await client.post(f"/api/cash/orders/{oid}/pay", headers=h,
                              json={"method": "cash", "account_id": till, "amount": 25})
        assert r.status_code in (200, 201), r.text
    assert await _balance(client, tenant, till) == 25


# ── 5 + 6. transfers and stocktakes move once ──────────────────────────────────────────────────
async def _me_emp(db):
    from backend.models import Employee
    return (await db.execute(select(Employee))).scalars().first()


@pytest.mark.asyncio
async def test_transfer_completed_twice_credits_destination_once(client, tenant, db):
    from backend.models import Location, StockTransfer
    from backend.routers.transfers import StatusIn, change_status
    from backend.tests.test_stocktake_postings_print import _loc, _me, _part, _stock
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    dest = Location(org_id=me["org_id"], name="Branch B")
    db.add(dest)
    await db.commit()
    p = await _part(client, tenant, sku="TR-2", barcode="TR-2")
    await _stock(client, tenant, p["id"], 10)
    tid = (await client.post("/api/transfers", headers=tenant, json={
        "from_location_id": loc, "to_location_id": dest.id, "lines": [{"part_id": p["id"], "qty": 4}]})).json()["id"]
    for st in ("ready", "in_transit", "received"):
        assert (await client.patch(f"/api/transfers/{tid}/status", json={"status": st}, headers=tenant)).status_code == 200
    stale = (await db.execute(select(StockTransfer).where(StockTransfer.id == tid))).scalar_one()   # A: "received"
    emp = await _me_emp(db)
    r = await client.patch(f"/api/transfers/{tid}/status", json={"status": "completed"}, headers=tenant)
    assert r.status_code == 200, r.text
    with pytest.raises(HTTPException) as e:
        await change_status(tid, StatusIn(status="completed"), db, emp)
    assert e.value.status_code == 409 and stale is not None
    await db.rollback()
    ins = (await db.execute(select(func.coalesce(func.sum(StockMovement.qty), 0)).where(
        StockMovement.ref_id == tid, StockMovement.movement_type == "transfer_in"))).scalar_one()
    assert float(ins) == 4


@pytest.mark.asyncio
async def test_stocktake_posted_twice_applies_once(client, tenant, db):
    from backend.models import Stocktake
    from backend.routers.sales import post_stocktake
    from backend.tests.test_stocktake_postings_print import _wh
    w = await _wh(client, tenant)
    st = (await client.post("/api/stocktake", json={"warehouse_id": w["id"], "kind": "partial"}, headers=tenant)).json()
    r = (await client.post(f"/api/stocktake/{st['id']}/scan", json={
        "code": "FOUND-77", "qty": 4, "register_unknown": True}, headers=tenant)).json()
    stale = (await db.execute(select(Stocktake).where(Stocktake.id == st["id"]))).scalar_one()   # A: still a draft
    emp = await _me_emp(db)
    assert (await client.post(f"/api/stocktake/{st['id']}/post", headers=tenant)).status_code == 200
    with pytest.raises(HTTPException) as e:
        await post_stocktake(st["id"], None, db, emp)
    assert e.value.status_code == 409 and stale is not None
    await db.rollback()
    assert await K.stock(client, tenant, r["part_id"]) == 4


# ── 7 + 8. two people on one line ──────────────────────────────────────────────────────────────
async def _wo_line(client, h, db, qty=2):
    from backend.models import OrderLine
    loc = await K.loc(client, h)
    pid = await K.part(client, h, loc, "Screen", 50, 10, qty=10)
    oid, _ = await K.job(client, h, loc)
    lid = (await K.add_line(client, h, oid, ref_id=pid, qty=qty, **P))["line_id"]
    stale = (await db.execute(select(OrderLine).where(OrderLine.id == lid))).scalar_one()   # A's copy
    return oid, pid, lid, stale, await _me_emp(db)


@pytest.mark.asyncio
async def test_qty_and_price_edited_at_once_keep_both(client, tenant, db):
    from backend.routers.orders import LineUpdate, update_line
    oid, pid, lid, stale, emp = await _wo_line(client, tenant, db)
    r = await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=tenant, json={"qty": 3})   # B: qty
    assert r.status_code == 200, r.text
    await update_line(oid, lid, LineUpdate(unit_price=30), db, emp)                             # A: price
    o = await K.order(client, tenant, oid)
    ln = next(x for x in o["lines"] if x["id"] == lid)
    assert ln["qty"] == 3 and ln["unit_price"] == 30 and ln["total"] == pytest.approx(90)
    assert o["total"] == pytest.approx(90)
    assert await K.stock(client, tenant, pid) == 7 and stale is not None


@pytest.mark.asyncio
async def test_two_qty_edits_at_once_move_stock_to_match(client, tenant, db):
    from backend.routers.orders import LineUpdate, update_line
    oid, pid, lid, stale, emp = await _wo_line(client, tenant, db)
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=tenant, json={"qty": 3})).status_code == 200
    await update_line(oid, lid, LineUpdate(qty=4), db, emp)
    ln = next(x for x in await K.lines(client, tenant, oid) if x["id"] == lid)
    assert ln["qty"] == 4
    assert await K.stock(client, tenant, pid) == 6 and stale is not None      # 10 − 4, nothing extra taken


@pytest.mark.asyncio
async def test_line_removed_twice_returns_stock_once(client, tenant, db, monkeypatch):
    """Two real DELETEs in flight. Without a lock both read the line, then both return its stock:
    the hook holds each request just before it returns stock until the other one gets there too
    (or 1s passes, which is what happens when the second is correctly queued behind a lock)."""
    import asyncio

    from backend.routers import orders as orders_router
    oid, pid, lid, stale, emp = await _wo_line(client, tenant, db)
    await db.rollback()
    real, arrived, go = orders_router._reverse_fulfillment, [], asyncio.Event()

    async def _both_read_the_line(*a, **kw):
        arrived.append(1)
        if len(arrived) >= 2:
            go.set()
        try:
            await asyncio.wait_for(go.wait(), 1)
        except asyncio.TimeoutError:
            pass
        return await real(*a, **kw)
    monkeypatch.setattr(orders_router, "_reverse_fulfillment", _both_read_the_line)
    rs = await asyncio.gather(*[client.delete(f"/api/orders/{oid}/lines/{lid}", headers=tenant) for _ in range(2)])
    monkeypatch.setattr(orders_router, "_reverse_fulfillment", real)
    assert sorted(r.status_code for r in rs)[0] == 200
    assert sorted(r.status_code for r in rs)[1] in (404, 409), [r.text for r in rs]
    assert await K.stock(client, tenant, pid) == 10 and stale is not None


@pytest.mark.asyncio
async def test_same_product_merged_at_once_counts_both(client, tenant, db):
    from backend.routers.orders import LineIn, add_line
    oid, pid, lid, stale, emp = await _wo_line(client, tenant, db)
    await K.add_line(client, tenant, oid, ref_id=pid, qty=1, **P)                  # B merges +1 → 3
    await add_line(oid, LineIn(ref_id=pid, qty=1, **P), db, emp)                   # A merges +1 on a stale 2
    ln = next(x for x in await K.lines(client, tenant, oid) if x["id"] == lid)
    assert ln["qty"] == 4
    assert await K.stock(client, tenant, pid) == 6 and stale is not None


# ── 9. one job, one bill ───────────────────────────────────────────────────────────────────────
async def _create_invoice(client, h, oid, cid):
    return await client.post("/api/finance/invoices", headers=h, json={"order_id": oid, "client_id": cid})


@pytest.mark.asyncio
async def test_second_create_invoice_click_returns_the_same_invoice(client, tenant, db):
    from backend.models import Invoice
    cid, oid = await _priced_job(client, tenant)
    first = await _create_invoice(client, tenant, oid, cid)
    assert first.status_code == 201, first.text
    again = await _create_invoice(client, tenant, oid, cid)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"], again.text
    n = (await db.execute(select(func.count()).select_from(Invoice).where(Invoice.order_id == oid))).scalar_one()
    assert n == 1


@pytest.mark.asyncio
async def test_work_added_after_a_draft_invoice_reaches_it(client, tenant):
    oid, pid, rid = await _wo_with_product_rec(client, tenant)
    cid = None                                                            # the job's own client
    await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 100})
    iid = (await _create_invoice(client, tenant, oid, cid)).json()["id"]
    tok = (await K.order(client, tenant, oid))["public_token"]
    assert (await client.post(f"/api/public/track/{tok}/recommendations/decide", json={"approve_ids": [rid]})).status_code == 200
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()
    assert inv["total"] == pytest.approx((await K.order(client, tenant, oid))["total"])     # 100 + 2 × 50


@pytest.mark.asyncio
async def test_work_added_after_a_sent_invoice_goes_on_a_new_one(client, tenant, db):
    from backend.models import Invoice
    from backend.services.invoice_money import mark_sent
    cid, oid = await _priced_job(client, tenant)
    iid = (await _create_invoice(client, tenant, oid, cid)).json()["id"]
    inv = (await db.execute(select(Invoice).where(Invoice.id == iid))).scalar_one()
    await mark_sent(db, inv)
    await db.commit()
    await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "labour", "description": "Extra", "qty": 1, "unit_price": 40})
    r = await _create_invoice(client, tenant, oid, cid)
    assert r.status_code == 201 and r.json()["id"] != iid, r.text
    assert r.json()["total"] == pytest.approx(40)                           # only what's new
    again = await _create_invoice(client, tenant, oid, cid)
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]


@pytest.mark.asyncio
async def test_sub_invoice_cannot_bill_a_line_twice_and_bills_the_rest(client, tenant):
    cid, oid = await _priced_job(client, tenant)
    await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "labour", "description": "Second", "qty": 1, "unit_price": 30})
    first = (await K.lines(client, tenant, oid))[0]["id"]
    assert (await client.post(f"/api/cash/orders/{oid}/invoices", headers=tenant, json={"line_ids": [first]})).status_code == 201
    r = await client.post(f"/api/cash/orders/{oid}/invoices", headers=tenant, json={"line_ids": [first]})
    assert r.status_code == 409, r.text
    rest = await client.post(f"/api/cash/orders/{oid}/invoices", headers=tenant, json={"line_ids": []})
    assert rest.status_code == 201 and rest.json()["total"] == pytest.approx(30), rest.text


@pytest.mark.asyncio
async def test_cancelled_invoice_does_not_block_a_new_one(client, tenant, db):
    from backend.models import Invoice
    cid, oid = await _priced_job(client, tenant)
    iid = await K.invoice(client, tenant, oid, cid)
    inv = (await db.execute(select(Invoice).where(Invoice.id == iid))).scalar_one()
    inv.status = "cancelled"
    await db.commit()
    r = await _create_invoice(client, tenant, oid, cid)
    assert r.status_code == 201 and r.json()["id"] != iid, r.text


# ── load: reading the board must not write ─────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_ensure_seeded_does_not_write_on_a_seeded_shop(client, tenant, db):
    from sqlalchemy import event

    from backend.models import OrderStatus, Organisation
    from backend.routers.statuses import ensure_seeded
    await client.get("/api/statuses", headers=tenant)                     # seeds
    org_id = (await db.execute(select(Organisation.id))).scalars().first()
    writes: list[str] = []

    def _spy(conn, cursor, statement, *a):
        if statement.lstrip().split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(db.bind.sync_engine, "before_cursor_execute", _spy)
    try:
        await ensure_seeded(db, org_id)
    finally:
        event.remove(db.bind.sync_engine, "before_cursor_execute", _spy)
    assert writes == []
    # the self-heal still removes a mis-typed estimate status when there is one
    db.add(OrderStatus(org_id=org_id, key="est_orphan", name="Orphan", record_type="work_order"))
    await db.commit()
    await ensure_seeded(db, org_id)
    left = (await db.execute(select(func.count()).select_from(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.key == "est_orphan"))).scalar_one()
    assert left == 0
