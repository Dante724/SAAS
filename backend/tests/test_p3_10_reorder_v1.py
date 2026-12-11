"""P3-10: Reorder v1 for one branch.

The reorder list (GET /api/inventory/reorder-list) also counts the parts waiting jobs need at the
branch ("Buy 3 — 2 jobs are waiting for this part"), nets off what's already on an open purchase
order there, and POST /api/inventory/reorder-list/draft-pos turns the chosen lines into DRAFT
purchase orders grouped by supplier. It never sends, emails or submits anything (owner decision
D23), and running it again doesn't put a part on a second draft.
"""
import uuid

import pytest_asyncio
from sqlalchemy import select

from backend.models import Employee, InboxMessage, Order, POLine, PurchaseOrder, Role
from backend.services.auth import hash_password

PW = "pw-p310-staff-12345"
INV = {"can_manage_inventory": True}
INV_PO = {"can_manage_inventory": True, "can_create_purchase_orders": True}
INV_PO_COST = {**INV_PO, "can_view_purchase_price": True}


@pytest_asyncio.fixture
async def other_tenant(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": f"other-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, tenant, db, perms, **role_cols):
    me = await _me(client, tenant)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                perms_explicit=True, **role_cols)
    db.add(role)
    await db.flush()
    email = f"p310-{uuid.uuid4().hex[:8]}@p310.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _loc(client, tenant):
    return (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]


async def _supplier(client, tenant, name="Acme Parts"):
    r = await client.post("/api/suppliers", json={"name": f"{name} {uuid.uuid4().hex[:4]}"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _part(client, tenant, loc, *, name, stock=0, min_stock=0, supplier=None, cost=20):
    body = {"name": name, "sku": f"P310-{uuid.uuid4().hex[:6]}", "sell_price": 50, "cost_price": cost,
            "min_stock": min_stock}
    if supplier:
        body["default_supplier_id"] = supplier
    r = await client.post("/api/catalog/products", headers=tenant, json=body)
    assert r.status_code in (200, 201), r.text
    pid = r.json()["id"]
    if stock:
        r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                              json={"location_id": loc, "qty": stock, "movement_type": "receive"})
        assert r.status_code in (200, 201), r.text
    return pid


async def _job(client, tenant, loc, pid, qty):
    """A job at `loc` that needs `qty` of the part, with nothing on the shelf: it waits for it."""
    r = await client.post("/api/orders", headers=tenant, json={
        "location_id": loc, "complaint": "needs a part",
        "lines": [{"line_type": "part", "kind": "product", "ref_id": pid, "description": "Part",
                   "qty": qty, "unit_price": 50}]})
    assert r.status_code in (200, 201), r.text
    return r.json()


async def _row(client, h, loc, pid):
    r = await client.get(f"/api/inventory/reorder-list?location_id={loc}", headers=h)
    assert r.status_code == 200, r.text
    return next((i for i in r.json()["items"] if i["id"] == pid), None)


async def _draft(client, h, loc, items):
    return await client.post("/api/inventory/reorder-list/draft-pos", headers=h,
                             json={"location_id": loc, "items": items})


# ── what to buy and why ──────────────────────────────────────────────────────────────────────

async def test_waiting_jobs_are_counted_and_named(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Screen X")
    j1 = await _job(client, tenant, loc, pid, 2)
    j2 = await _job(client, tenant, loc, pid, 1)
    row = await _row(client, tenant, loc, pid)
    assert row is not None
    assert row["waiting_qty"] == 3
    assert row["suggested_qty"] == 3
    assert {j["id"] for j in row["waiting_jobs"]} == {j1["id"], j2["id"]}
    assert all(j["order_number"] for j in row["waiting_jobs"])
    assert "jobs" in row["reasons"]


async def test_jobs_and_low_stock_add_up(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Battery Y", min_stock=2)
    await _job(client, tenant, loc, pid, 1)
    row = await _row(client, tenant, loc, pid)
    # one for the job, then back to 2x the minimum on the shelf
    assert row["waiting_qty"] == 1 and row["suggested_qty"] == 5
    assert set(row["reasons"]) == {"jobs", "low"}


async def test_plain_low_stock_row_is_unchanged(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Glue Z", stock=1, min_stock=5)
    row = await _row(client, tenant, loc, pid)
    assert row["available"] == 1 and row["suggested_qty"] == 9
    assert row["waiting_qty"] == 0 and row["waiting_jobs"] == [] and row["reasons"] == ["low"]


async def test_jobs_at_another_branch_or_closed_dont_count(client, tenant, db):
    l1 = await _loc(client, tenant)
    l2 = (await client.post("/api/staff/locations", json={"name": "Branch Two"}, headers=tenant)).json()["id"]
    pid = await _part(client, tenant, l1, name="Port W")
    await _job(client, tenant, l2, pid, 4)
    est = await _job(client, tenant, l1, pid, 1)
    done = await _job(client, tenant, l1, pid, 2)
    live = await _job(client, tenant, l1, pid, 1)
    for oid, col, val in ((est["id"], "is_estimate", True), (done["id"], "archived", True)):
        o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
        setattr(o, col, val)
    await db.commit()
    row = await _row(client, tenant, l1, pid)
    assert [j["id"] for j in row["waiting_jobs"]] == [live["id"]]
    assert row["waiting_qty"] == 1
    at_two = await _row(client, tenant, l2, pid)
    assert at_two["waiting_qty"] == 4


async def test_open_purchase_orders_are_netted_off(client, tenant):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Cam V", supplier=sup)
    await _job(client, tenant, loc, pid, 3)
    r = await client.post("/api/inventory/po", headers=tenant, json={
        "supplier_id": sup, "location_id": loc, "draft": False,
        "lines": [{"part_id": pid, "qty_ordered": 2, "unit_cost": 20}]})
    assert r.status_code == 201, r.text
    row = await _row(client, tenant, loc, pid)
    assert row["on_order"] == 2 and row["suggested_qty"] == 1
    assert row["supplier_id"] == sup and row["supplier_name"]


# ── draft purchase orders ────────────────────────────────────────────────────────────────────

async def test_drafts_are_grouped_by_supplier(client, tenant, db):
    loc = await _loc(client, tenant)
    s1, s2 = await _supplier(client, tenant, "One"), await _supplier(client, tenant, "Two")
    a = await _part(client, tenant, loc, name="A part", supplier=s1, min_stock=1)
    b = await _part(client, tenant, loc, name="B part", supplier=s1, min_stock=1)
    c = await _part(client, tenant, loc, name="C part", supplier=s2, min_stock=1)
    r = await _draft(client, tenant, loc, [{"part_id": a, "qty": 2}, {"part_id": b, "qty": 3},
                                           {"part_id": c, "qty": 1}])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["po_count"] == 2
    by_sup = {c_["supplier_id"]: c_ for c_ in body["created"]}
    assert by_sup[s1]["lines"] == 2 and by_sup[s2]["lines"] == 1
    po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == by_sup[s1]["po_id"]))).scalar_one()
    assert po.location_id == loc
    lines = (await db.execute(select(POLine).where(POLine.po_id == po.id))).scalars().all()
    assert {(ln.part_id, float(ln.qty_ordered)) for ln in lines} == {(a, 2.0), (b, 3.0)}
    assert float(po.total) == 100.0           # 5 x 20


async def test_no_supplier_is_listed_then_picked(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Orphan part", min_stock=1)
    body = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 2}])).json()
    assert body["po_count"] == 0
    assert [n["part_id"] for n in body["needs_supplier"]] == [pid]
    sup = await _supplier(client, tenant)
    body = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 2, "supplier_id": sup}])).json()
    assert body["po_count"] == 1 and body["created"][0]["supplier_id"] == sup
    assert body["needs_supplier"] == []


async def test_running_again_does_not_duplicate(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Dup part", supplier=sup)
    await _job(client, tenant, loc, pid, 2)
    first = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 2}])).json()
    assert first["po_count"] == 1
    # the list now says it's on the draft and there's nothing more to buy
    row = await _row(client, tenant, loc, pid)
    assert row["suggested_qty"] == 0
    assert [d["po_number"] for d in row["open_drafts"]] == [first["created"][0]["po_number"]]
    again = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 2}])).json()
    assert again["po_count"] == 0
    assert again["already_on_draft"][0]["po_number"] == first["created"][0]["po_number"]
    n = (await db.execute(select(POLine).join(PurchaseOrder, POLine.po_id == PurchaseOrder.id).where(
        POLine.part_id == pid, PurchaseOrder.status == "draft"))).scalars().all()
    assert len(n) == 1


async def test_lines_for_waiting_jobs_are_earmarked(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Earmark part", supplier=sup)
    j1 = await _job(client, tenant, loc, pid, 2)
    j2 = await _job(client, tenant, loc, pid, 1)
    body = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 5}])).json()
    po_id = body["created"][0]["po_id"]
    lines = (await db.execute(select(POLine).where(POLine.po_id == po_id))).scalars().all()
    got = {ln.reserved_order_id: float(ln.qty_ordered) for ln in lines}
    assert got == {j1["id"]: 2.0, j2["id"]: 1.0, None: 2.0}


async def test_never_sent(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Unsent part", supplier=sup)
    await _job(client, tenant, loc, pid, 1)
    before = len((await db.execute(select(InboxMessage))).scalars().all())
    body = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 1}])).json()
    po = (await db.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == body["created"][0]["po_id"]))).scalar_one()
    assert po.status == "draft" and po.workflow_status == "po_draft"
    assert po.ordered_at is None
    assert len((await db.execute(select(InboxMessage))).scalars().all()) == before
    # nothing to receive against yet: no stock moved
    row = await _row(client, tenant, loc, pid)
    assert row["available"] == 0


# ── rights, branch and cost ──────────────────────────────────────────────────────────────────

async def test_draft_needs_the_purchase_order_right(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Rights part", supplier=sup, min_stock=1)
    inv_only = await _staff(client, tenant, db, INV)
    r = await _draft(client, inv_only, loc, [{"part_id": pid, "qty": 1}])
    assert r.status_code == 403, r.text
    no_inv = await _staff(client, tenant, db, {"can_create_purchase_orders": True})
    r = await _draft(client, no_inv, loc, [{"part_id": pid, "qty": 1}])
    assert r.status_code == 403, r.text
    buyer = await _staff(client, tenant, db, INV_PO)
    r = await _draft(client, buyer, loc, [{"part_id": pid, "qty": 1}])
    assert r.status_code == 201, r.text


async def test_draft_only_for_a_branch_the_person_reaches(client, tenant, db):
    l1 = await _loc(client, tenant)
    l2 = (await client.post("/api/staff/locations", json={"name": "Branch Two"}, headers=tenant)).json()["id"]
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, l1, name="Reach part", supplier=sup, min_stock=1)
    l1_buyer = await _staff(client, tenant, db, INV_PO, warehouse_scope="selected", warehouse_ids=[l1])
    r = await _draft(client, l1_buyer, l2, [{"part_id": pid, "qty": 1}])
    assert r.status_code == 403, r.text
    r = await _draft(client, l1_buyer, l1, [{"part_id": pid, "qty": 1}])
    assert r.status_code == 201, r.text


async def test_unit_cost_hidden_without_the_cost_right(client, tenant, db):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Costly part", min_stock=1, cost=33)
    buyer = await _staff(client, tenant, db, INV_PO)
    row = await _row(client, buyer, loc, pid)
    assert "unit_cost" not in row and "est_cost" not in row
    seer = await _staff(client, tenant, db, INV_PO_COST)
    row = await _row(client, seer, loc, pid)
    assert row["unit_cost"] == 33 and row["est_cost"] == 33 * row["suggested_qty"]
    sup = await _supplier(client, tenant)
    body = (await _draft(client, buyer, loc, [{"part_id": pid, "qty": 1, "supplier_id": sup}])).json()
    assert "total" not in body["created"][0]


async def test_cannot_draft_another_shops_part_or_supplier(client, tenant, other_tenant):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    theirs = await _part(client, other_tenant, await _loc(client, other_tenant), name="Theirs", min_stock=1)
    r = await _draft(client, tenant, loc, [{"part_id": theirs, "qty": 1, "supplier_id": sup}])
    assert r.status_code in (404, 422), r.text
    mine = await _part(client, tenant, loc, name="Mine", min_stock=1)
    their_sup = await _supplier(client, other_tenant)
    r = await _draft(client, tenant, loc, [{"part_id": mine, "qty": 1, "supplier_id": their_sup}])
    assert r.status_code in (404, 422), r.text


# ── review fixes ─────────────────────────────────────────────────────────────────────────────

async def test_same_idempotency_key_makes_one_draft(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Double click part", supplier=sup, min_stock=1)
    h = {**tenant, "Idempotency-Key": f"test-{uuid.uuid4()}"}
    body = {"location_id": loc, "items": [{"part_id": pid, "qty": 2}]}
    first = await client.post("/api/inventory/reorder-list/draft-pos", headers=h, json=body)
    again = await client.post("/api/inventory/reorder-list/draft-pos", headers=h, json=body)
    assert first.status_code == 201, first.text
    assert again.status_code in (200, 201), again.text
    assert again.json()["created"] == first.json()["created"]
    n = (await db.execute(select(PurchaseOrder).join(POLine, POLine.po_id == PurchaseOrder.id).where(
        POLine.part_id == pid))).scalars().all()
    assert len(n) == 1


async def test_po_raised_from_the_job_counts_as_covering_it(client, tenant, db):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Raised part", supplier=sup)
    j1 = await _job(client, tenant, loc, pid, 2)
    j2 = await _job(client, tenant, loc, pid, 1)
    r = await client.post(f"/api/orders/{j1['id']}/create-po", headers=tenant, json={"supplier_id": sup})
    assert r.status_code in (200, 201), r.text
    raised = r.json()["po_id"]
    po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == raised))).scalar_one()
    po.status = "ordered"                      # placed: no longer a draft, still to come
    await db.commit()
    body = (await _draft(client, tenant, loc, [{"part_id": pid, "qty": 1}])).json()
    assert body["po_count"] == 1, body
    lines = (await db.execute(select(POLine).where(POLine.po_id == body["created"][0]["po_id"]))).scalars().all()
    assert [(ln.reserved_order_id, float(ln.qty_ordered)) for ln in lines] == [(j2["id"], 1.0)]


async def test_no_minimum_and_shelf_covers_the_jobs_is_not_listed(client, tenant):
    loc = await _loc(client, tenant)
    pid = await _part(client, tenant, loc, name="Covered part")
    await _job(client, tenant, loc, pid, 2)
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=tenant,
                          json={"location_id": loc, "qty": 2, "movement_type": "receive"})
    assert r.status_code in (200, 201), r.text
    row = await _row(client, tenant, loc, pid)
    # the arrival may have gone straight to the jobs; either way there's nothing to buy
    assert row is None, row


async def test_half_of_a_whole_item_is_refused(client, tenant):
    loc = await _loc(client, tenant)
    sup = await _supplier(client, tenant)
    pid = await _part(client, tenant, loc, name="Whole part", supplier=sup, min_stock=1)
    r = await _draft(client, tenant, loc, [{"part_id": pid, "qty": 0.5}])
    assert r.status_code == 422, r.text
