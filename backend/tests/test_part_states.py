"""Where each part on a job is, as the job's Work & parts tab words it: from stock, holds and the
job's purchase orders, and naming the order only to people who work with purchase orders."""
import pytest
from sqlalchemy import select

from backend.models import Order, OrderLine, POLine, PurchaseOrder, Role, StockLevel
from backend.services.dates import now_utc
from backend.tests import secfix_c_helpers as C

pytestmark = pytest.mark.asyncio


async def _part(client, H, name):
    r = await client.post("/api/inventory/parts", json={"name": name, "sku": name.upper().replace(" ", "-")}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _stock(db, org, loc, part, qty):
    row = (await db.execute(select(StockLevel).where(
        StockLevel.part_id == part, StockLevel.location_id == loc))).scalars().first()
    if row:
        row.qty_available = qty
    else:
        db.add(StockLevel(org_id=org, part_id=part, location_id=loc, qty_available=qty, qty_reserved=0))
    await db.commit()


def _want(part, name, qty=1):
    return {"line_type": "part", "kind": "product", "ref_id": part, "description": name, "qty": qty, "unit_price": 50}


async def _job(client, H, loc, *lines, **extra):
    r = await client.post("/api/orders", headers=H, json={
        "location_id": loc, "complaint": "needs parts", "lines": list(lines), **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _states(client, H, oid):
    r = await client.get(f"/api/orders/{oid}/part-states", headers=H)
    assert r.status_code == 200, r.text
    lines = (await client.get(f"/api/orders/{oid}", headers=H)).json()["lines"]
    return [r.json()["items"].get(ln["id"]) for ln in sorted(lines, key=lambda x: x["description"])]


def _from(state):
    return [(f["state"], f["qty"]) for f in state["from"]]


async def _po(db, org, loc, sid, oid, part, *, status="ordered", qty=1, received=0, expected=None, number="PO-1", kept_for=None):
    po = PurchaseOrder(org_id=org, supplier_id=sid, location_id=loc, po_number=number, source_order_id=oid,
                       status=status, total=0, on_credit=True, expected_at=expected)
    db.add(po)
    await db.flush()
    db.add(POLine(po_id=po.id, part_id=part, qty_ordered=qty, qty_received=received, reserved_order_id=kept_for,
                  unit_cost=5))
    await db.commit()
    return po.id


async def _supplier(client, H):
    return (await client.post("/api/suppliers", json={"name": "Acme"}, headers=H)).json()["id"]


async def test_taken_from_stock_and_out_of_stock(client, db):
    H, org, loc = await C.shop(client)
    have, none = await _part(client, H, "A screws"), await _part(client, H, "B keyboard")
    await _stock(db, org, loc, have, 5)
    oid = await _job(client, H, loc, _want(have, "A screws", 2), _want(none, "B keyboard"),
                     {"line_type": "labour", "kind": "custom", "description": "C labour", "qty": 1, "unit_price": 10},
                     {"line_type": "part", "kind": "custom", "description": "D loose part", "qty": 1, "unit_price": 10})
    a, b, labour, loose = await _states(client, H, oid)
    assert a == {"missing": 0, "arrived": False}
    assert b == {"missing": 1, "from": [], "short": 1}
    assert labour is None and loose is None            # nothing is known about these


async def test_only_what_is_short_counts_and_lines_share_an_order(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A cable")
    await _stock(db, org, loc, p, 1)
    oid = await _job(client, H, loc, _want(p, "A cable", 3))
    assert await _states(client, H, oid) == [{"missing": 2, "from": [], "short": 2}]
    r = await client.post(f"/api/orders/{oid}/lines", json=_want(p, "B cable", 1), headers=H)
    assert r.status_code in (200, 201), r.text
    rows = (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars().all()
    waiting = sum(float(ln.pending_stock) for ln in rows)
    sid = await _supplier(client, H)
    await _po(db, org, loc, sid, oid, p, qty=1)
    states = [s for s in await _states(client, H, oid) if s["missing"]]
    # one unit is coming: it answers for one line only, and nothing else is promised
    assert sum(s["missing"] for s in states) == waiting
    assert sum(f["qty"] for s in states for f in s["from"]) == 1
    assert sum(s["short"] for s in states) == waiting - 1


async def test_ordered_names_the_order_only_with_the_right(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A keyboard")
    oid = await _job(client, H, loc, _want(p, "A keyboard"))
    sid = await _supplier(client, H)
    due = now_utc().replace(microsecond=0)
    po = await _po(db, org, loc, sid, oid, p, expected=due, number="PO-00012")
    assert await _states(client, H, oid) == [
        {"missing": 1, "short": 0, "from": [
            {"state": "ordered", "qty": 1, "expected_at": due.isoformat(), "po_id": po, "po_number": "PO-00012"}]}]
    tech = await C.role(db, org, "Tech", can_view_tickets=True, can_edit_tickets=True)
    S, _ = await C.staff(client, H, tech)
    assert await _states(client, S, oid) == [
        {"missing": 1, "short": 0, "from": [{"state": "ordered", "qty": 1, "expected_at": due.isoformat()}]}]


async def test_draft_order_then_placed_then_arrived(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid = await _job(client, H, loc, _want(p, "A board"))
    sid = await _supplier(client, H)
    po = await _po(db, org, loc, sid, oid, p, status="draft")
    assert _from((await _states(client, H, oid))[0]) == [("draft", 1)]
    row = await db.get(PurchaseOrder, po)
    row.status = "ordered"
    await db.commit()
    s = (await _states(client, H, oid))[0]
    assert _from(s) == [("ordered", 1)] and s["from"][0]["expected_at"] is None
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=H, json={})
    assert r.status_code == 200, r.text
    # the shop's default: what arrives for the job is taken for it at once
    assert await _states(client, H, oid) == [{"missing": 0, "arrived": True}]


async def test_arrived_but_left_for_staff_to_take(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid = await _job(client, H, loc, _want(p, "A board"))
    sid = await _supplier(client, H)
    await _po(db, org, loc, sid, oid, p, status="received", received=1)
    assert (await _states(client, H, oid))[0]["short"] == 1      # it came and went elsewhere
    await _stock(db, org, loc, p, 1)
    assert await _states(client, H, oid) == [{"missing": 1, "short": 0, "from": [{"state": "arrived", "qty": 1}]}]


async def test_another_jobs_order_is_not_this_jobs(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid, other = [await _job(client, H, loc, _want(p, "A board")) for _ in range(2)]
    sid = await _supplier(client, H)
    await _po(db, org, loc, sid, oid, p, kept_for=other)
    assert (await _states(client, H, oid))[0]["short"] == 1
    assert _from((await _states(client, H, other))[0]) == [("ordered", 1)]


async def test_on_the_shelf_and_held(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid = await _job(client, H, loc, _want(p, "A board"))
    await _stock(db, org, loc, p, 1)
    assert _from((await _states(client, H, oid))[0]) == [("shelf", 1)]
    r = await client.post(f"/api/orders/{oid}/reserve-stock", json={"hold_days": 7}, headers=H)
    assert r.status_code == 201, r.text
    assert _from((await _states(client, H, oid))[0]) == [("held", 1)]


async def test_an_estimate_has_no_part_states(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid = await _job(client, H, loc, _want(p, "A board"), is_estimate=True)
    assert await _states(client, H, oid) == [None]


async def test_someone_elses_job_and_another_shop(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A board")
    oid = await _job(client, H, loc, _want(p, "A board"))
    rid = await C.role(db, org, "Own jobs", can_view_tickets=True)
    (await db.get(Role, rid)).order_scope = "own"
    (await db.get(Order, oid)).assigned_to_id = (await client.get("/api/auth/me", headers=H)).json()["id"]
    await db.commit()
    S, _ = await C.staff(client, H, rid)
    assert (await client.get(f"/api/orders/{oid}/part-states", headers=S)).status_code == 403
    X, _, _ = await C.shop(client, "Other Co")
    assert (await client.get(f"/api/orders/{oid}/part-states", headers=X)).status_code == 404


async def test_a_line_covered_from_several_places_says_each_and_what_is_short(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A bolt")
    oid = await _job(client, H, loc, _want(p, "A bolt", 3))
    sid = await _supplier(client, H)
    await _po(db, org, loc, sid, oid, p, qty=1)
    [s] = await _states(client, H, oid)
    assert (s["missing"], _from(s), s["short"]) == (3, [("ordered", 1)], 2)
    await _stock(db, org, loc, p, 1)
    r = await client.post(f"/api/orders/{oid}/reserve-stock", json={"hold_days": 7}, headers=H)
    assert r.status_code == 201, r.text
    [s] = await _states(client, H, oid)
    assert (_from(s), s["short"]) == ([("held", 1), ("ordered", 1)], 1)
    # "Order it" orders what is short, no more
    made = (await client.post(f"/api/orders/{oid}/create-po", headers=H, json={"supplier_id": sid, "only_shortfall": True})).json()
    rows = (await db.execute(select(POLine.qty_ordered).where(POLine.po_id == made["po_id"]))).scalars().all()
    assert [float(q) for q in rows] == [1]
    [s] = await _states(client, H, oid)
    assert (_from(s), s["short"]) == ([("held", 1), ("ordered", 1), ("draft", 1)], 0)


async def test_part_of_an_order_came_in(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A bolt")
    oid = await _job(client, H, loc, _want(p, "A bolt", 3))
    await _po(db, org, loc, await _supplier(client, H), oid, p, qty=3, received=1, status="partial")
    await _stock(db, org, loc, p, 1)
    [s] = await _states(client, H, oid)
    assert (_from(s), s["short"]) == ([("arrived", 1), ("ordered", 2)], 0)
    await _stock(db, org, loc, p, 2)                    # one more on the shelf is not the one that came
    assert _from((await _states(client, H, oid))[0]) == [("arrived", 1), ("ordered", 2)]


async def _receive(client, H, po, **body):
    r = await client.post(f"/api/inventory/po/{po}/receive", headers=H, json=body)
    assert r.status_code == 200, r.text


async def test_arrived_only_when_the_delivered_units_answer_for_the_line(client, db):
    H, org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    # off the shelf first, then an order for the job comes in unused
    p = await _part(client, H, "A fan")
    await _stock(db, org, loc, p, 1)
    oid = await _job(client, H, loc, _want(p, "A fan"))
    await _receive(client, H, await _po(db, org, loc, sid, oid, p, number="PO-1"))
    assert await _states(client, H, oid) == [{"missing": 0, "arrived": False}]
    # two off the shelf, one delivered: the line as a whole did not arrive
    p = await _part(client, H, "B fan")
    await _stock(db, org, loc, p, 2)
    oid = await _job(client, H, loc, _want(p, "B fan", 3))
    await _receive(client, H, await _po(db, org, loc, sid, oid, p, number="PO-2"))
    assert await _states(client, H, oid) == [{"missing": 0, "arrived": False}]
    # all of it delivered
    p = await _part(client, H, "C fan")
    oid = await _job(client, H, loc, _want(p, "C fan", 3))
    await _receive(client, H, await _po(db, org, loc, sid, oid, p, qty=3, number="PO-3"))
    assert await _states(client, H, oid) == [{"missing": 0, "arrived": True}]


async def test_incoming_orders_are_named_only_with_the_right(client, db):
    H, org, loc = await C.shop(client)
    p = await _part(client, H, "A keyboard")
    oid = await _job(client, H, loc, _want(p, "A keyboard"))
    po = await _po(db, org, loc, await _supplier(client, H), oid, p, number="PO-00012")
    [row] = (await client.get(f"/api/orders/{oid}/incoming-po", headers=H)).json()["items"]
    assert (row["po_id"], row["po_number"]) == (po, "PO-00012")
    S, _ = await C.staff(client, H, await C.role(db, org, "Tech", can_view_tickets=True, can_edit_tickets=True))
    r = await client.get(f"/api/orders/{oid}/incoming-po", headers=S)
    assert "PO-00012" not in r.text and po not in r.text
    assert r.json()["items"] == [{"status": "ordered", "expected_at": None, "parts": [{"part": "A keyboard", "outstanding": 1}]}]
