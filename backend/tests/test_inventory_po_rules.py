"""Purchase orders: placing over the limit, editing, retries, freight, grouping and sending."""
import asyncio
import os

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ApprovalRequest, AuditLog, Part, POLine, PurchaseOrder
from backend.tests.inventory_helpers import branch, limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import on_hand, product, shop, staff

BUYER = ("can_manage_inventory", "can_create_purchase_orders", "can_view_purchase_price")


@pytest_asyncio.fixture
async def s(client, db):
    H, org, loc = await shop(client)
    return {"H": H, "org": org, "loc": loc, "sup": await supplier(client, H, email="parts@example.test"),
            "part": await product(client, H, loc)}


async def _staff(client, db, s, rights=BUYER):
    return (await staff(client, s["H"], await limited_role(db, s["org"], rights)))[0]


async def _get(client, s, po_id):
    return (await client.get(f"/api/inventory/po/{po_id}", headers=s["H"])).json()


async def _limit(client, s, amount):
    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": amount}, headers=s["H"])
    assert r.status_code == 200, r.text


# ── placing ──
async def test_ordering_over_the_limit_waits_for_approval(client, db, s):
    await _limit(client, s, 100)
    S = await _staff(client, db, s)
    body = {"supplier_id": s["sup"], "location_id": s["loc"],
            "lines": [{"part_id": s["part"], "qty_ordered": 1, "unit_cost": 250}]}
    r = await client.post("/api/inventory/po", headers=S, json=body)
    assert r.status_code == 201, r.text
    got = r.json()
    assert got["status"] == "draft" and got["needs_approval"] is True
    po = await _get(client, s, got["id"])
    assert po["status"] == "draft" and po["approval"]["pending"] is True and po["ordered_at"] is None
    asked = (await db.execute(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.ref_id == got["id"]))).scalar()
    assert asked == 1
    # under the limit, and for the owner, it is placed at once
    body["lines"][0]["unit_cost"] = 50
    assert (await client.post("/api/inventory/po", headers=S, json=body)).json()["status"] == "ordered"
    body["lines"][0]["unit_cost"] = 250
    assert (await client.post("/api/inventory/po", headers=s["H"], json=body)).json()["status"] == "ordered"


async def test_a_placed_order_cannot_be_edited_past_the_limit(client, db, s):
    await _limit(client, s, 100)
    S = await _staff(client, db, s)
    po = await purchase_order(client, S, s["sup"], s["loc"], s["part"], qty=1, cost=90)
    line = {"id": po["lines"][0]["id"], "part_id": s["part"], "qty_ordered": 5, "unit_cost": 90}
    r = await client.patch(f"/api/inventory/po/{po['id']}", headers=S, json={"lines": [line]})
    assert r.status_code == 403, r.text
    assert (await _get(client, s, po["id"]))["total"] == 90
    assert (await client.patch(f"/api/inventory/po/{po['id']}", headers=s["H"], json={"lines": [line]})).status_code == 200
    # already over it and approved: a change that doesn't raise the total is fine
    line["qty_ordered"] = 4
    assert (await client.patch(f"/api/inventory/po/{po['id']}", headers=S, json={"lines": [line]})).status_code == 200


# ── retries and two people at once ──
async def test_a_retry_neither_orders_nor_receives_twice(client, db, s):
    key = {"Idempotency-Key": "create-1"}
    body = {"supplier_id": s["sup"], "location_id": s["loc"],
            "lines": [{"part_id": s["part"], "qty_ordered": 4, "unit_cost": 10}]}
    a = await client.post("/api/inventory/po", headers={**s["H"], **key}, json=body)
    b = await client.post("/api/inventory/po", headers={**s["H"], **key}, json=body)
    assert a.json()["id"] == b.json()["id"]
    line = (await _get(client, s, a.json()["id"]))["lines"][0]["id"]
    before = await on_hand(db, s["part"], s["loc"])
    got = {"lines": [{"po_line_id": line, "qty": 1}]}
    for _ in range(2):
        r = await client.post(f"/api/inventory/po/{a.json()['id']}/receive",
                              headers={**s["H"], "Idempotency-Key": "receive-1"}, json=got)
        assert r.status_code == 200, r.text
    assert await on_hand(db, s["part"], s["loc"]) == before + 1


async def test_receiving_checks_the_order_again_once_it_has_the_lines(client, db, s, monkeypatch):
    po = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"])
    before = await on_hand(db, s["part"], s["loc"])
    from backend.services import stock_posting
    real = stock_posting.lock_parts

    async def canceled_meanwhile(session, ids):
        async with AsyncSession(db.bind) as other:
            await other.execute(update(PurchaseOrder).where(PurchaseOrder.id == po["id"]).values(status="cancelled"))
            await other.commit()
        return await real(session, ids)
    monkeypatch.setattr(stock_posting, "lock_parts", canceled_meanwhile)
    r = await client.post(f"/api/inventory/po/{po['id']}/receive", headers=s["H"], json={})
    assert r.status_code == 409, r.text
    assert await on_hand(db, s["part"], s["loc"]) == before


@pytest.mark.parametrize("field", ["expected_at", "supplier_invoice_date"])
async def test_a_date_that_is_not_one_is_explained(client, s, field):
    po = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"])
    url = f"/api/inventory/po/{po['id']}"
    assert (await client.patch(url, headers=s["H"], json={field: "31/12/2026"})).status_code == 400
    if field == "supplier_invoice_date":
        assert (await client.post(f"{url}/invoice", headers=s["H"], json={field: "nope"})).status_code == 400
    else:
        r = await client.post("/api/inventory/po", headers=s["H"], json={
            "supplier_id": s["sup"], "location_id": s["loc"], "expected_at": "soon", "lines": []})
        assert r.status_code == 400


# ── prices ──
async def test_a_role_without_costs_cannot_see_or_change_charges(client, db, s):
    S = await _staff(client, db, s, ("can_manage_inventory", "can_create_purchase_orders"))
    po = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"])
    url = f"/api/inventory/po/{po['id']}"
    r = await client.patch(url, headers=s["H"], json={"charges": [{"label": "Shipping", "amount": 25}]})
    assert r.json()["total"] == 65
    assert "charges" not in (await client.get(url, headers=S)).json()
    # their form holds no charges: saving it must not wipe the real ones
    assert (await client.patch(url, headers=S, json={"notes": "call first", "charges": [],
                                                     "charges_to_cost": True})).status_code == 200
    now = await _get(client, s, po["id"])
    assert now["charges"] == [{"label": "Shipping", "amount": 25}] and now["charges_to_cost"] is False
    assert now["notes"] == "call first"
    for path, method in ((url, "patch"), (f"{url}/recost", "post")):
        r = await client.request(method, path, headers=S, json={"charges": [{"label": "x", "amount": 1}]})
        assert r.status_code == 403, r.text


async def test_freight_by_value_counts_a_line_with_no_price(client, db, s):
    other = await product(client, s["H"], s["loc"], cost=30, qty=1, name="Case")
    r = await client.post("/api/inventory/po", headers=s["H"], json={
        "supplier_id": s["sup"], "location_id": s["loc"],
        "lines": [{"part_id": s["part"], "qty_ordered": 1, "unit_cost": 10},
                  {"part_id": other, "qty_ordered": 1, "unit_cost": None}]})
    url = f"/api/inventory/po/{r.json()['id']}"
    await client.patch(url, headers=s["H"], json={"charges": [{"label": "Freight", "amount": 20}],
                                                  "charges_to_cost": True})
    assert (await client.post(f"{url}/receive", headers=s["H"], json={})).status_code == 200
    costs = {r["part"]: float(r["unit_cost"]) for r in (await client.get(f"{url}/receipts", headers=s["H"])).json()["items"]}
    assert costs == {"Cable": 15, "Case": 45}        # 20 split 10 : 30


# ── grouping ──
async def test_grouping_keeps_credit_charges_notes_dates_and_the_job(client, db, s):
    a = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"], on_credit=True, expected_at="2027-02-10")
    b = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"], expected_at="2027-02-01")
    await client.patch(f"/api/inventory/po/{a['id']}", headers=s["H"], json={
        "notes": "ring first", "charges": [{"label": "Shipping", "amount": 12}]})
    job = (await client.post("/api/orders", headers=s["H"], json={"location_id": s["loc"], "complaint": "x"})).json()["id"]
    r = await client.post(f"/api/suppliers/purchase-orders/{b['id']}/lines/{b['lines'][0]['id']}/reserve",
                          headers=s["H"], json={"order_id": job})
    assert r.status_code == 200, r.text
    r = await client.post("/api/inventory/po/group", headers=s["H"], json={"po_ids": [a["id"], b["id"]]})
    assert r.status_code == 201, r.text
    new = await _get(client, s, r.json()["po_id"])
    assert new["on_credit"] is True and new["notes"] == "ring first" and new["expected_at"].startswith("2027-02-01")
    assert new["charges_total"] == 12 and new["total"] == 92
    kept = (await db.execute(select(POLine.reserved_order_id).where(POLine.po_id == new["id"]))).scalars().all()
    assert sorted(kept, key=str) == sorted([None, job], key=str)
    away = await purchase_order(client, s["H"], s["sup"], await branch(client, s["H"], "Two"), s["part"])
    r = await client.post("/api/inventory/po/group", headers=s["H"], json={"po_ids": [new["id"], away["id"]]})
    assert r.status_code == 422, r.text


# ── sending ──
async def test_sending_says_what_happened_and_can_be_repeated(client, db, s, monkeypatch):
    po = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"], draft=True)
    send = f"/api/inventory/po/{po['id']}/send"
    r = (await client.post(send, headers=s["H"], json={"channel": "email"})).json()
    assert r["status"] == "not_set_up" and r["delivered"] is False and "isn't set up" in r["message"]
    assert (await _get(client, s, po["id"]))["status"] == "draft"
    answers = iter([("failed", "no"), ("sent", None)])

    async def provider(*a, **k):
        return next(answers)
    monkeypatch.setattr("backend.services.customer_messages.transport", provider)
    r = (await client.post(send, headers=s["H"], json={"channel": "email"})).json()
    assert r["status"] == "failed" and r["delivered"] is False
    r = (await client.post(send, headers=s["H"], json={"channel": "email"})).json()
    assert r["status"] == "sent" and r["delivered"] is True
    assert (await _get(client, s, po["id"]))["status"] == "ordered"      # with the supplier = placed
    await client.post(f"/api/inventory/po/{po['id']}/cancel", headers=s["H"])
    assert (await client.post(send, headers=s["H"], json={"channel": "email"})).status_code == 409


# ── posting stock and bulk changes ──
async def test_a_markup_needs_the_right_to_edit_prices(client, db, s):
    S = await _staff(client, db, s, ("can_manage_inventory", "can_view_purchase_price"))
    for path, rows in (("postings", "lines"), ("postings/commit", "rows")):
        body = {"location_id": s["loc"], rows: [{"part_id": s["part"], "qty": 1, "purchase_price": 10, "markup_pct": 50}]}
        assert (await client.post(f"/api/inventory/{path}", headers=S, json=body)).status_code == 403
        assert float((await db.execute(select(Part.sell_price).where(Part.id == s["part"]))).scalar()) == 30
        body[rows][0]["markup_pct"] = None
        assert (await client.post(f"/api/inventory/{path}", headers=S, json=body)).status_code == 201


async def test_a_posting_keeps_its_note(client, db, s):
    await client.post("/api/inventory/postings/commit", headers=s["H"], json={
        "location_id": s["loc"], "note": "Box 7", "rows": [{"part_id": s["part"], "qty": 1, "purchase_price": 10}]})
    from backend.models import Posting
    assert (await db.execute(select(Posting.note).where(Posting.org_id == s["org"]))).scalars().all() == ["Box 7"]


async def test_the_reason_for_a_stock_change_is_kept(client, db, s):
    r = await client.post("/api/inventory/parts/bulk-adjust", headers=s["H"], json={
        "location_id": s["loc"], "rows": [{"part_id": s["part"], "set_qty": 7, "note": "Shelf recount"}]})
    assert r.status_code == 200, r.text
    await client.post(f"/api/inventory/parts/{s['part']}/adjust", headers=s["H"], json={
        "location_id": s["loc"], "qty": 2, "movement_type": "receive", "note": "Found a box"})
    moves = (await client.get(f"/api/inventory/parts/{s['part']}/movements", headers=s["H"])).json()
    assert [m["note"] for m in moves][:2] == ["Found a box", "Shelf recount"]
    logged = (await db.execute(select(AuditLog.reason).where(
        AuditLog.org_id == s["org"], AuditLog.action == "stock.adjust"))).scalars().all()
    assert sorted(logged) == ["Found a box", "Shelf recount"]


async def test_an_order_due_today_is_not_late(client, s, monkeypatch):
    from datetime import datetime, timedelta, timezone
    noon = datetime.now(timezone.utc).replace(hour=12, minute=0)
    monkeypatch.setattr("backend.services.dates._clock", lambda: noon)
    day = noon.date()
    today = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"], expected_at=day.isoformat())
    late = await purchase_order(client, s["H"], s["sup"], s["loc"], s["part"],
                                expected_at=(day - timedelta(days=2)).isoformat())
    got = (await client.get("/api/inventory/purchasing/cockpit", headers=s["H"])).json()["buckets"]
    assert [(r["po_id"], r["days_late"]) for r in got["overdue"]] == [(late["id"], 2)]
    assert [r["po_id"] for r in got["arriving"]] == [today["id"]]


@pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="two requests only run side by side on Postgres")
async def test_two_people_receiving_the_same_order_at_once_land_it_once(client, db, s):
    for i in range(5):
        pid = await product(client, s["H"], s["loc"], qty=0, name=f"Cable {i}")
        po = await purchase_order(client, s["H"], s["sup"], s["loc"], pid, qty=4)
        other, _e = await staff(client, s["H"], await limited_role(db, s["org"], ("can_manage_inventory",)))
        body = {"lines": [{"po_line_id": po["lines"][0]["id"], "qty": 4}]}
        got = await asyncio.gather(*(client.post(f"/api/inventory/po/{po['id']}/receive", headers=H, json=body)
                                     for H in (s["H"], other)))
        assert sorted(r.status_code for r in got) in ([200, 400], [200, 409], [200, 422]), [r.text for r in got]
        assert await on_hand(db, pid, s["loc"]) == 4
