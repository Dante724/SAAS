"""Ordering parts from a job: the supplier email is really sent and honestly reported, one-off
products can be ordered, a part already in the catalog is reused, and only what is missing is ordered."""
import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from backend.config import settings
from backend.models import (
    ApprovalRequest,
    InboxMessage,
    OrderLine,
    Part,
    POLine,
    PurchaseOrder,
)
from backend.tests import secfix_c_helpers as C

pytestmark = pytest.mark.asyncio


class _Mail:
    def __init__(self):
        self.sent, self.fail = [], False

    async def send(self, *, recipient, subject, body, **kw):
        if self.fail:
            raise RuntimeError("mail server is down")
        self.sent.append((recipient, subject, body))
        return {"status": "sent", "error": None}


@pytest.fixture
def mail(monkeypatch):
    from backend.services import customer_messages as cm
    real, fake = cm._adapter_for, _Mail()
    monkeypatch.setattr(cm, "_adapter_for", lambda ch, creds=None: fake if ch == "email" else real(ch, creds))
    return fake


async def _supplier(client, H, email="orders@acme.example"):
    r = await client.post("/api/suppliers", json={"name": "Acme Parts", "email": email}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _one_off(name="Rare screen", qty=1, line_type="part", kind="custom", cost=60):
    return {"line_type": line_type, "kind": kind, "description": name, "qty": qty, "unit_price": 90, "cost_price": cost}


async def _job(client, H, loc, *lines, **extra):
    r = await client.post("/api/orders", headers=H, json={
        "location_id": loc, "complaint": "needs a part", "lines": list(lines), **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _raise(client, H, oid, sid, key=None, **body):
    h = {**H, "Idempotency-Key": key} if key else H
    return await client.post(f"/api/orders/{oid}/create-po", headers=h, json={"supplier_id": sid, **body})


async def _count(db, model, *where):
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar()


async def _line(db, oid):
    db.expire_all()
    return (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalar_one()


async def _ordered(db, po_id):
    db.expire_all()
    return {ln.part_id: float(ln.qty_ordered) for ln in (await db.execute(
        select(POLine).where(POLine.po_id == po_id))).scalars()}


# ── the supplier email ────────────────────────────────────────────────────────
async def test_the_supplier_is_really_emailed(client, db, mail):
    H, org, loc = await C.shop(client, name="Fix It")
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off(qty=2, kind="product"))
    r = await _raise(client, H, oid, sid, auto_send=True)
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["status"] == "ordered" and j["delivery"]["status"] == "sent"
    assert "orders@acme.example" in j["delivery"]["message"]
    [(to, subject, body)] = mail.sent
    assert to == "orders@acme.example" and j["po_number"] in subject
    assert "2 x Rare screen" in body and "60" not in body      # what to send, never our cost
    msg = (await db.execute(select(InboxMessage).where(InboxMessage.org_id == org))).scalars().all()
    assert all(m.delivered for m in msg)


async def test_no_email_address_still_orders_and_says_so(client, db, mail):
    H, _org, loc = await C.shop(client)
    sid = await _supplier(client, H, email=None)
    j = (await _raise(client, H, await _job(client, H, loc, _one_off()), sid, auto_send=True)).json()
    assert j["status"] == "ordered" and j["delivery"]["status"] == "no_contact"
    assert mail.sent == []


async def test_email_not_set_up_still_orders_and_says_so(client, db, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_HOST", "")
    H, _org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    j = (await _raise(client, H, await _job(client, H, loc, _one_off()), sid, auto_send=True)).json()
    assert j["status"] == "ordered" and j["delivery"]["status"] == "not_set_up"


async def test_a_mail_failure_keeps_the_order(client, db, mail):
    mail.fail = True
    H, org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    j = (await _raise(client, H, await _job(client, H, loc, _one_off()), sid, auto_send=True)).json()
    assert j["delivery"]["status"] == "failed"
    db.expire_all()
    po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == j["po_id"]))).scalar_one()
    assert po.status == "ordered" and po.workflow_status == "po_ordered" and po.ordered_at is not None


async def test_without_the_tick_it_is_a_draft_and_nothing_is_sent(client, mail):
    H, _org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    j = (await _raise(client, H, await _job(client, H, loc, _one_off()), sid)).json()
    assert j["status"] == "draft" and j["delivery"] is None and mail.sent == []


async def test_a_retry_or_double_click_orders_and_emails_once(client, db, mail):
    H, org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off())
    key = f"t-{uuid.uuid4()}"
    both = await asyncio.gather(*[_raise(client, H, oid, sid, key, auto_send=True) for _ in range(2)])
    assert sorted(r.status_code for r in both) in ([201, 201], [201, 409])
    again = await _raise(client, H, oid, sid, key, auto_send=True)
    assert again.json()["po_number"] == next(r for r in both if r.status_code == 201).json()["po_number"]
    other_tab = await _raise(client, H, oid, sid, f"t-{uuid.uuid4()}", auto_send=True)
    assert other_tab.status_code == 400 and "already on order" in other_tab.text
    assert len(mail.sent) == 1
    assert await _count(db, PurchaseOrder, PurchaseOrder.org_id == org) == 1
    assert await _count(db, Part, Part.org_id == org) == 1


async def test_over_the_approval_limit_it_waits_and_nothing_is_sent(client, db, mail):
    H, org, loc = await C.shop(client)
    r = await client.put("/api/staff/inventory-settings", json={"po_approval_threshold": 50}, headers=H)
    assert r.status_code == 200, r.text
    rid = await C.role(db, org, "Stock", can_manage_inventory=True, can_create_purchase_orders=True,
                       can_create_products=True, can_view_all_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off(), _one_off("Rare cable"))
    j = (await _raise(client, S, oid, sid, auto_send=True)).json()
    assert j["status"] == "draft" and j["delivery"]["status"] == "needs_approval" and mail.sent == []
    assert await _count(db, ApprovalRequest, ApprovalRequest.ref_id == j["po_id"]) == 1


async def test_emailing_needs_the_purchase_order_right(client, db, mail):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Shelf", can_manage_inventory=True, can_create_products=True)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    sid = await _supplier(client, H)
    r = await _raise(client, S, await _job(client, H, loc, _one_off()), sid, auto_send=True)
    assert r.status_code == 403 and mail.sent == []
    assert await _count(db, PurchaseOrder, PurchaseOrder.org_id == org) == 0


# ── one-off products ──────────────────────────────────────────────────────────
async def test_a_one_off_product_is_ordered_and_a_one_off_service_is_not(client, db):
    H, _org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off("Ribbon cable", qty=3), _one_off("Water damage clean", line_type="labour"))
    j = (await _raise(client, H, oid, sid)).json()
    assert j["line_count"] == 1 and [p["name"] for p in j["created_parts"]] == ["Ribbon cable"]
    db.expire_all()
    lines = {ln.description: ln for ln in (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars()}
    cable, clean = lines["Ribbon cable"], lines["Water damage clean"]
    cable_id = cable.id
    assert cable.kind == "product" and cable.ref_id == j["created_parts"][0]["id"] and cable.pending_stock == 3
    assert clean.kind == "custom" and clean.ref_id is None
    # and it is used on the job when it arrives, like any other part
    await client.post(f"/api/inventory/po/{j['po_id']}/status", json={"status": "ordered"}, headers=H)
    r = await client.post(f"/api/inventory/po/{j['po_id']}/receive", headers=H, json={})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.execute(select(OrderLine.pending_stock).where(OrderLine.id == cable_id))).scalar_one() == 0


async def test_holding_stock_names_the_parts_that_are_not_in_the_catalog(client):
    H, _org, loc = await C.shop(client)
    oid = await _job(client, H, loc, _one_off("Ribbon cable"), _one_off("Clean", line_type="labour"))
    r = await client.post(f"/api/orders/{oid}/reserve-stock", headers=H, json={"hold_days": 7})
    assert r.status_code == 201, r.text
    assert r.json()["not_in_catalog"] == ["Ribbon cable"] and r.json()["reserved"] == []


# ── reusing the catalog ───────────────────────────────────────────────────────
@pytest.mark.parametrize("typed", ["  macbook   KEYBOARD ", "mbk-1", "4006381333931"])
async def test_an_existing_product_is_reused(client, db, typed):
    H, org, loc = await C.shop(client)
    pid = (await client.post("/api/inventory/parts", headers=H, json={
        "name": "MacBook Keyboard", "sku": "MBK-1", "barcode": "4006381333931"})).json()["id"]
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off(typed))
    j = (await _raise(client, H, oid, sid)).json()
    assert j["created_parts"] == [] and [p["id"] for p in j["linked_parts"]] == [pid]
    assert (await _line(db, oid)).ref_id == pid
    assert await _count(db, Part, Part.org_id == org) == 1


async def test_similar_ambiguous_archived_or_foreign_products_are_not_reused(client, db):
    H, org, loc = await C.shop(client)
    other, _o, _l = await C.shop(client, name="Other shop")
    await C.product(client, other, _l, name="Lens", qty=0)
    db.add_all([Part(org_id=org, name=name) for name in ("Fan", "fan", "Fan 2")])
    gone = await C.product(client, H, loc, name="Old dock", qty=0)
    (await db.execute(select(Part).where(Part.id == gone))).scalar_one().active = False
    await db.commit()
    sid = await _supplier(client, H)
    for name in ("Lens", "Fan", "Fan2", "Old dock"):
        j = (await _raise(client, H, await _job(client, H, loc, _one_off(name)), sid)).json()
        assert [p["name"] for p in j["created_parts"]] == [name] and j["linked_parts"] == [], name


async def test_the_same_new_part_twice_makes_one_product(client, db):
    H, org, loc = await C.shop(client)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off("Hinge"), _one_off("hinge", qty=2))
    j = (await _raise(client, H, oid, sid)).json()
    assert len(j["created_parts"]) == 1 and j["line_count"] == 2
    j2 = (await _raise(client, H, await _job(client, H, loc, _one_off("Hinge ")), sid)).json()
    assert j2["created_parts"] == [] and j2["line_count"] == 1
    assert await _count(db, Part, Part.org_id == org) == 1


async def test_a_reused_product_that_is_on_the_shelf_is_linked_not_ordered(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, name="MacBook Keyboard", qty=5)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off("MacBook keyboard"))
    r = await _raise(client, H, oid, sid)
    assert r.status_code == 201, r.text
    assert r.json()["line_count"] == 0 and r.json()["po_number"] is None
    assert await _count(db, PurchaseOrder, PurchaseOrder.org_id == org) == 0
    line = await _line(db, oid)
    assert line.ref_id == pid and line.pending_stock == 1
    r = await client.post(f"/api/orders/{oid}/lines/{line.id}/receive-stock", json={}, headers=H)
    assert r.status_code == 200 and r.json()["pending"] == 0
    assert await C.on_hand(db, pid, loc) == 4


async def test_adding_to_the_catalog_needs_the_right(client, db):
    H, org, loc = await C.shop(client)
    rid = await C.role(db, org, "Shelf", can_manage_inventory=True, can_view_all_orders=True)
    S, _ = await C.staff(client, H, rid, location_id=loc)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _one_off("Unknown part"))
    r = await _raise(client, S, oid, sid)
    assert r.status_code == 403 and "Unknown part" in r.text
    assert await _count(db, Part, Part.org_id == org) == 0
    assert (await _line(db, oid)).ref_id is None


# ── only what is missing ──────────────────────────────────────────────────────
def _stocked(pid, qty, name="Cable"):
    return {"line_type": "part", "kind": "product", "ref_id": pid, "description": name, "qty": qty, "unit_price": 30}


async def test_parts_the_job_already_took_are_not_ordered(client, db):
    H, _org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=2)
    sid = await _supplier(client, H)
    r = await _raise(client, H, await _job(client, H, loc, _stocked(pid, 2)), sid)
    assert r.status_code == 400, r.text
    # one of three came from the shelf: only the other two are ordered
    pid = await C.product(client, H, loc, qty=1, name="Fan")
    j = (await _raise(client, H, await _job(client, H, loc, _stocked(pid, 3, "Fan")), sid)).json()
    assert await _ordered(db, j["po_id"]) == {pid: 2.0}


async def test_an_earlier_order_and_held_stock_count(client, db):
    H, _org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=0)
    sid = await _supplier(client, H)
    oid = await _job(client, H, loc, _stocked(pid, 2))
    first = (await _raise(client, H, oid, sid)).json()
    assert await _ordered(db, first["po_id"]) == {pid: 2.0}
    assert (await _raise(client, H, oid, sid)).status_code == 400
    line = await _line(db, oid)
    r = await client.patch(f"/api/orders/{oid}/lines/{line.id}", json={"qty": 6}, headers=H)
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                          json={"location_id": loc, "qty": 1, "movement_type": "receive"})
    assert r.status_code in (200, 201), r.text
    r = await client.post(f"/api/orders/{oid}/reserve-stock", headers=H, json={"hold_days": 7})
    assert [x["qty"] for x in r.json()["reserved"]] == [1]
    second = (await _raise(client, H, oid, sid)).json()
    assert await _ordered(db, second["po_id"]) == {pid: 3.0}      # 6 needed, 2 coming, 1 held
    # a cancelled order no longer covers anything
    await client.post(f"/api/inventory/po/{first['po_id']}/cancel", headers=H)
    third = (await _raise(client, H, oid, sid)).json()
    assert await _ordered(db, third["po_id"]) == {pid: 2.0}


async def test_stock_held_for_another_job_does_not_count(client, db):
    H, _org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=0)
    sid = await _supplier(client, H)
    a, b = await _job(client, H, loc, _stocked(pid, 1)), await _job(client, H, loc, _stocked(pid, 1))
    await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                      json={"location_id": loc, "qty": 1, "movement_type": "receive"})
    r = await client.post(f"/api/orders/{a}/reserve-stock", headers=H, json={"hold_days": 7})
    assert [x["qty"] for x in r.json()["reserved"]] == [1]
    assert (await _raise(client, H, a, sid)).status_code == 400
    j = (await _raise(client, H, b, sid)).json()
    assert await _ordered(db, j["po_id"]) == {pid: 1.0}
