"""Purchase orders changed by two people at once, the approval limit, and who may read them."""
import asyncio
import os

import pytest
from sqlalchemy import func, select

from backend.models import ApprovalRequest, Organisation, POLine, PurchaseOrder
from backend.tests.inventory_helpers import limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import product, shop, staff

ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")
BUYER = ("can_manage_inventory", "can_create_purchase_orders", "can_view_purchase_price")


@pytest.fixture
def mails(monkeypatch):
    """Every message that goes out; `during` runs while it is on its way."""
    sent = []

    async def transport(*_a, **kw):
        sent.append(kw["recipient"])
        if during:
            await during.pop()()
        return "sent", None
    during: list = []
    monkeypatch.setattr("backend.services.customer_messages.transport", transport)
    return sent, during


async def _base(client, db, limit=100, rights=BUYER, cost=250.0):
    H, org, loc = await shop(client)
    sup = await supplier(client, H, email="parts@supplier.test")
    pid = await product(client, H, loc, cost=cost, qty=0)
    (await db.execute(select(Organisation).where(Organisation.id == org))).scalar_one().po_approval_threshold = limit
    await db.commit()
    S, _ = await staff(client, H, await limited_role(db, org, rights))
    return H, S, org, loc, sup, pid


async def _order(client, H, sup, loc, pid, qty=1, cost=90.0, draft=False):
    r = await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": sup, "location_id": loc, "draft": draft,
        "lines": [{"part_id": pid, "qty_ordered": qty, "unit_cost": cost}]})
    assert r.status_code == 201, r.text
    return r.json()


async def _show(client, H, po):
    return (await client.get(f"/api/inventory/po/{po}", headers=H)).json()


async def _waiting(db, org):
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.org_id == org, ApprovalRequest.status == "pending"))).scalar()


def _same_line(po, pid, **change):
    ln = po["lines"][0]
    return {"lines": [{"id": ln["id"], "part_id": pid, "qty_ordered": ln["qty_ordered"], "unit_cost": ln["unit_cost"], **change}]}


# ── two people at once ───────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(not ON_PG, reason="SQLite has no row locks: the backend-postgres job")
@pytest.mark.parametrize("join", ["merge", "group"])
async def test_joining_drafts_while_one_is_edited(client, db, join):
    """Both answer plainly, whoever is first, and no piece is lost or doubled."""
    H, _S, org, loc, sup, pid = await _base(client, db, limit=0)
    for _round in range(6):
        pos = [await purchase_order(client, H, sup, loc, pid, qty=2, draft=True) for _ in range(3)]
        out = await asyncio.gather(
            client.post(f"/api/inventory/po/{join}", headers=H, json={"po_ids": [p["id"] for p in pos]}),
            *(client.patch(f"/api/inventory/po/{p['id']}", headers=H, json=_same_line(p, pid, qty_ordered=5)) for p in pos))
        assert all(r.status_code in (200, 201, 409) for r in out), [(r.status_code, r.text[:200]) for r in out]
        assert out[0].status_code < 300, out[0].text
        db.expire_all()
        edited = sum(r.status_code == 200 for r in out[1:])
        open_lines = (await db.execute(select(func.sum(POLine.qty_ordered)).join(PurchaseOrder).where(
            PurchaseOrder.org_id == org, PurchaseOrder.status.in_(("draft", "ordered"))))).scalar()
        # an edit that came after the join was of the surviving draft: it set that line, 5 pieces
        assert float(open_lines) in {6 + 3 * n for n in range(edited + 1)} | {5}
        for (i,) in (await db.execute(select(PurchaseOrder.id).where(
                PurchaseOrder.org_id == org, PurchaseOrder.status.in_(("draft", "ordered"))))).all():
            assert (await client.post(f"/api/inventory/po/{i}/cancel", headers=H)).status_code == 200


@pytest.mark.skipif(not ON_PG, reason="SQLite has no row locks: the backend-postgres job")
async def test_receiving_everything_while_a_line_is_added(client, db):
    """The order is "received" only when nothing on it is still to come."""
    H, _S, org, loc, sup, pid = await _base(client, db, limit=0)
    other = await product(client, H, loc, qty=0, name="Case")
    for _round in range(6):
        po = await purchase_order(client, H, sup, loc, pid, qty=2)
        add = _same_line(po, pid)
        add["lines"].append({"part_id": other, "qty_ordered": 3, "unit_cost": 5})
        got, edit = await asyncio.gather(
            client.post(f"/api/inventory/po/{po['id']}/receive", headers=H, json={"lines": []}),
            client.patch(f"/api/inventory/po/{po['id']}", headers=H, json=add))
        assert got.status_code == 200 and edit.status_code in (200, 409), (got.text, edit.text)
        now = await _show(client, H, po["id"])
        left = sum(x["qty_ordered"] - x["qty_received"] for x in now["lines"])
        assert (now["status"] == "received") == (left == 0), now


# ── sending ──────────────────────────────────────────────────────────────────────────────────────
async def test_an_order_canceled_while_it_is_sent_stays_canceled(client, db, mails):
    H, _S, _org, loc, sup, pid = await _base(client, db, limit=0)
    po = await purchase_order(client, H, sup, loc, pid, draft=True)

    async def cancel():
        assert (await client.post(f"/api/inventory/po/{po['id']}/cancel", headers=H)).status_code == 200
    mails[1].append(cancel)
    r = await client.post(f"/api/inventory/po/{po['id']}/send", headers=H, json={"channel": "email"})
    assert r.status_code == 200 and r.json()["po_status"] == "cancelled"
    assert "canceled" in r.json()["message"] and "Tell the supplier" in r.json()["message"]
    assert (await _show(client, H, po["id"]))["status"] == "cancelled"


async def test_an_order_raised_over_the_limit_while_it_is_sent_waits_for_approval(client, db, mails):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _order(client, H, sup, loc, pid, draft=True)
    full = await _show(client, H, po["id"])

    async def raise_it():
        assert (await client.patch(f"/api/inventory/po/{po['id']}", headers=H,
                                   json=_same_line(full, pid, qty_ordered=9))).status_code == 200
    mails[1].append(raise_it)
    r = await client.post(f"/api/inventory/po/{po['id']}/send", headers=S, json={"channel": "email"})
    assert r.status_code == 200 and r.json()["po_status"] == "draft", r.text
    assert await _waiting(db, org) == 1


async def test_pressing_send_twice_sends_once(client, db, mails):
    H, _S, _org, loc, sup, pid = await _base(client, db, limit=0)
    po = await purchase_order(client, H, sup, loc, pid, draft=True)
    K = {**H, "Idempotency-Key": "send-once"}
    first = await client.post(f"/api/inventory/po/{po['id']}/send", headers=K, json={"channel": "email"})
    again = await client.post(f"/api/inventory/po/{po['id']}/send", headers=K, json={"channel": "email"})
    assert first.json() == again.json() and first.json()["status"] == "sent"
    assert len(mails[0]) == 1


async def test_a_buyer_can_send_an_approved_order_again(client, db, mails):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _order(client, H, sup, loc, pid, qty=5)
    r = await client.post(f"/api/inventory/po/{po['id']}/send", headers=S, json={"channel": "email"})
    assert r.status_code == 200, r.text
    assert await _waiting(db, org) == 0


async def test_a_buyers_order_over_the_limit_is_a_draft_that_cannot_be_sent(client, db, mails):
    _H, S, org, loc, sup, pid = await _base(client, db)
    po = await _order(client, S, sup, loc, pid, qty=5)      # placed directly, 450 over a limit of 100
    assert po["status"] == "draft" and po["needs_approval"]
    r = await client.post(f"/api/inventory/po/{po['id']}/send", headers=S, json={"channel": "email"})
    assert r.status_code == 403 and "450" in r.json()["detail"]
    assert await _waiting(db, org) == 1 and not mails[0]


async def _placed_unasked(client, db, H, sup, loc, pid, **kw):
    """An order as a buyer could place it before placing went past the limit: nobody agreed to it."""
    po = await _order(client, H, sup, loc, pid, draft=True, **kw)
    (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po["id"]))).scalar_one().status = "ordered"
    await db.commit()
    return po["id"]


async def test_an_order_placed_over_the_limit_without_approval_is_not_sent_before_somebody_agrees(client, db, mails):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _placed_unasked(client, db, H, sup, loc, pid, qty=5)

    async def send(who):
        return await client.post(f"/api/inventory/po/{po}/send", headers=who, json={"channel": "email"})
    for _again in range(2):
        r = await send(S)
        assert r.status_code == 403 and "approval" in r.json()["detail"]
    assert await _waiting(db, org) == 1 and not mails[0]
    shown = (await _show(client, H, po))["approval"]
    assert shown["pending"] and shown["can_approve"] and not shown["delivery"] and shown["on_receipt"] is None
    assert (await client.post(f"/api/inventory/po/{po}/approve", headers=H)).status_code == 200
    r = await send(S)
    assert r.status_code == 200 and r.json()["po_status"] == "ordered", r.text
    assert len(mails[0]) == 1 and await _waiting(db, org) == 0


async def test_an_order_placed_within_the_limit_is_sent_without_asking(client, db, mails):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _placed_unasked(client, db, H, sup, loc, pid)      # 90 of 100
    assert (await client.post(f"/api/inventory/po/{po}/send", headers=S, json={"channel": "email"})).status_code == 200
    assert await _waiting(db, org) == 0


async def test_somebody_who_may_approve_sends_a_placed_order_as_it_is(client, db, mails):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _placed_unasked(client, db, H, sup, loc, pid, qty=5)
    assert (await client.post(f"/api/inventory/po/{po}/send", headers=H, json={"channel": "email"})).status_code == 200
    # and it is agreed to from now on
    assert (await client.post(f"/api/inventory/po/{po}/send", headers=S, json={"channel": "email"})).status_code == 200
    assert await _waiting(db, org) == 0


# ── the approval limit ───────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sees_costs", [True, False])
async def test_a_line_without_a_price_counts_at_its_last_cost(client, db, sees_costs):
    _H, S, org, loc, sup, pid = await _base(client, db, rights=BUYER if sees_costs else BUYER[:2], cost=713.57)
    po = await _order(client, S, sup, loc, pid, qty=2, cost=None)
    assert po["needs_approval"] and po["status"] == "draft"
    r = await client.post(f"/api/inventory/po/{po['id']}/status", headers=S, json={"status": "ordered"})
    assert r.status_code == 403
    assert ("1,427.14" in r.json()["detail"]) == sees_costs
    assert await _waiting(db, org) == 1


async def test_late_charges_take_an_approver_past_the_limit(client, db):
    H, S, _org, loc, sup, pid = await _base(client, db)
    po = await _order(client, S, sup, loc, pid)
    body = {"charges": [{"label": "Shipping", "amount": 900}]}
    assert (await client.post(f"/api/inventory/po/{po['id']}/recost", headers=S, json=body)).status_code == 403
    assert (await _show(client, H, po["id"]))["total"] == 90
    assert (await client.post(f"/api/inventory/po/{po['id']}/recost", headers=H, json=body)).status_code == 200


async def test_drafts_and_ordered_ones_are_not_grouped_together(client, db):
    _H, S, _org, loc, sup, pid = await _base(client, db)
    a, b = await _order(client, S, sup, loc, pid), await _order(client, S, sup, loc, pid, draft=True)
    r = await client.post("/api/inventory/po/group", headers=S, json={"po_ids": [a["id"], b["id"]]})
    assert r.status_code == 409 and b["po_number"] in r.json()["detail"] and "still a draft" in r.json()["detail"]


@pytest.mark.parametrize("how", ["lowered", "canceled", "grouped", "merged", "ordered under the limit"])
async def test_nobody_is_asked_to_approve_what_is_settled(client, db, how):
    H, S, org, loc, sup, pid = await _base(client, db)
    po = await _order(client, S, sup, loc, pid, qty=5)
    assert await _waiting(db, org) == 1
    full = await _show(client, H, po["id"])
    left = 0
    if how == "lowered":
        r = await client.patch(f"/api/inventory/po/{po['id']}", headers=S, json=_same_line(full, pid, qty_ordered=1))
    elif how == "canceled":
        r = await client.post(f"/api/inventory/po/{po['id']}/cancel", headers=S)
    elif how == "ordered under the limit":
        (await db.execute(select(Organisation).where(Organisation.id == org))).scalar_one().po_approval_threshold = 5000
        await db.commit()
        r = await client.post(f"/api/inventory/po/{po['id']}/status", headers=S, json={"status": "ordered"})
    else:       # the joined one is over the limit too: one request, for it
        other = await _order(client, S, sup, loc, pid, qty=5)
        r = await client.post(f"/api/inventory/po/{how.replace('grouped', 'group').replace('merged', 'merge')}", headers=S,
                              json={"po_ids": [po["id"], other["id"]]})
        left = 1
    assert r.status_code < 300, r.text
    assert await _waiting(db, org) == left


# ── who may read ─────────────────────────────────────────────────────────────────────────────────
async def test_orders_and_requests_are_read_by_the_people_who_work_with_them(client, db):
    H, S, org, loc, sup, pid = await _base(client, db, cost=713.57)
    po = await _order(client, S, sup, loc, pid, cost=713.57)
    nobody, _ = await staff(client, H, await limited_role(db, org, ("can_add_products",)))
    manager, _ = await staff(client, H, await limited_role(db, org, ("can_manage_settings",)))
    for path in ("/api/inventory/po", f"/api/inventory/po/{po['id']}", f"/api/inventory/po/{po['id']}/receipts",
                 "/api/approvals"):
        assert (await client.get(path, headers=nobody)).status_code == 403, path
        assert (await client.get(path, headers=H)).status_code == 200, path
    for who in (S, H):
        assert (await client.get("/api/inventory/po", headers=who)).json()["total"] == 1
    assert (await client.get("/api/inventory/summary", headers=nobody)).json()["orders"] is None
    asked = (await client.get("/api/approvals", headers=manager)).json()["items"][0]
    # the ids and the time are random digits: "713" turned up in them once in a while
    told = {k: v for k, v in asked.items() if k not in ("id", "requested_by_id", "created_at")}
    assert told["amount"] is None and "713" not in str(told)
    assert (await client.get("/api/approvals", headers=H)).json()["items"][0]["amount"] == 713.57
