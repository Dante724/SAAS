"""Phase 2, P2-05: merge duplicate products (preview, then one logged transaction; no undo) and
merge draft purchase orders of one supplier.

- "Merge products" is its own right (can_merge_products), on for owner/admin roles.
- The preview lists what moves: stock per warehouse, job and sale lines, PO lines, serials, prices
  and barcodes. Conflicts are listed (the target's value is kept), never silently overwritten; a
  blocking conflict (serialized vs not, different units) refuses the merge.
- Stock totals before equal stock totals after, per place and overall.
- Another shop can't preview or merge your products, nor merge your POs.
"""
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import (
    AuditLog,
    Employee,
    Location,
    Organisation,
    Part,
    PriceType,
    PriceTypeItem,
    ProductBarcode,
    Role,
    Sale,
    SaleLine,
    SerializedItem,
    StockLevel,
)
from backend.services import permissions as P
from backend.services.auth import hash_password
from backend.tests import kit_helpers as K

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def shop(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    owner = (await db.execute(select(Employee).where(Employee.id == org.owner_id))).scalar_one()
    org_id, location_id, owner_id = org.id, owner.location_id, owner.id

    async def staff(perms: dict):
        role = Role(org_id=org_id, name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
        db.add(role)
        await db.flush()
        email = f"s-{uuid.uuid4().hex[:8]}@p2m.test"
        db.add(Employee(org_id=org_id, location_id=location_id, role_id=role.id, name="Staff", email=email,
                        password_hash=hash_password("pw-staff-12345"), active=True))
        await db.commit()
        tok = (await client.post("/api/auth/token", data={"username": email, "password": "pw-staff-12345"})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}

    return {"org_id": org_id, "owner_id": owner_id, "staff": staff}


async def _other_shop(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@other.test"
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Other", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _second_location(db, org_id, name="Branch B"):
    b = Location(org_id=org_id, name=name)
    db.add(b)
    await db.commit()
    return b.id


async def _receive(client, h, pid, loc, qty, cost=10, serials=None):
    body = {"location_id": loc, "qty": qty, "movement_type": "receive", "unit_cost": cost}
    if serials:
        body["serials"] = serials
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=h, json=body)
    assert r.status_code == 200, r.text


async def _stock_by_place(db, pids) -> dict:
    db.expire_all()
    rows = (await db.execute(select(StockLevel.location_id, func.sum(StockLevel.qty_available),
                                    func.sum(StockLevel.qty_reserved))
                             .where(StockLevel.part_id.in_(pids)).group_by(StockLevel.location_id))).all()
    return {loc: (round(float(a or 0), 4), round(float(r or 0), 4)) for loc, a, r in rows}


# ── the right ─────────────────────────────────────────────────────────────────────────────────
async def test_merge_products_is_a_right_of_its_own():
    assert "can_merge_products" in P.ALL_CODES
    assert P.new_role_permissions("Full access")["can_merge_products"] is True
    for template in ("Manager", "Partner", "Specialist"):
        assert P.new_role_permissions(template)["can_merge_products"] is False, template


async def test_preview_and_merge_need_the_right(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    a = await K.part(client, tenant, loc, "Battery", 50, 10, qty=0)
    b = await K.part(client, tenant, loc, "Battery dup", 50, 10, qty=0)
    body = {"target_id": a, "source_ids": [b]}
    h = await shop["staff"]({"can_manage_inventory": True, "can_edit_products": True,
                             "can_delete_products": True})
    assert (await client.post("/api/inventory/parts/merge/preview", headers=h, json=body)).status_code == 403
    assert (await client.post("/api/inventory/parts/merge", headers=h, json=body)).status_code == 403
    h2 = await shop["staff"]({"can_merge_products": True})
    assert (await client.post("/api/inventory/parts/merge/preview", headers=h2, json=body)).status_code == 200
    assert (await client.post("/api/inventory/parts/merge", headers=h2, json=body)).status_code == 200


# ── the preview ───────────────────────────────────────────────────────────────────────────────
async def test_preview_lists_what_moves_and_changes_nothing(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    loc_b = await _second_location(db, shop["org_id"])
    target = await K.part(client, tenant, loc, "Screen", 99, 10, qty=0, sku="SCR-1")
    source = await K.part(client, tenant, loc, "Screen (old)", 89, 12, qty=0, sku="SCR-OLD")
    await _receive(client, tenant, target, loc, 2)
    await _receive(client, tenant, source, loc, 3)
    await _receive(client, tenant, source, loc_b, 4)
    # a job line, a sale line, an open PO line, a price-list price, an extra barcode
    oid, _ = await K.job(client, tenant, loc)
    await K.add_line(client, tenant, oid, ref_id=source, qty=1, line_type="part", kind="product",
                     description="Screen (old)", unit_price=89)
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    r = await client.post("/api/inventory/po", headers=tenant, json={
        "supplier_id": sup, "location_id": loc, "lines": [{"part_id": source, "qty_ordered": 5, "unit_cost": 12}]})
    assert r.status_code == 201, r.text
    sale = Sale(org_id=shop["org_id"], location_id=loc, sale_number="S-1", seller_id=shop["owner_id"])
    db.add(sale)
    await db.flush()
    db.add(SaleLine(org_id=shop["org_id"], sale_id=sale.id, kind="product", ref_id=source, description="x"))
    pt = PriceType(org_id=shop["org_id"], name="Trade")
    db.add(pt)
    await db.flush()
    db.add(PriceTypeItem(org_id=shop["org_id"], price_type_id=pt.id, item_type="product", item_id=source, price=70))
    db.add(ProductBarcode(org_id=shop["org_id"], part_id=source, barcode="4006381333931", match_key="04006381333931"))
    await db.commit()
    before = await _stock_by_place(db, [target, source])

    r = await client.post("/api/inventory/parts/merge/preview", headers=tenant,
                          json={"target_id": target, "source_ids": [source]})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["target"]["id"] == target and [s["id"] for s in p["sources"]] == [source]
    places = {row["location_id"]: row for row in p["stock"]}
    # 3 received at the main place, 1 of them used on the job
    assert places[loc]["target_qty"] == 2 and places[loc]["moving_qty"] == 2 and places[loc]["after_qty"] == 4
    assert places[loc_b]["target_qty"] == 0 and places[loc_b]["moving_qty"] == 4 and places[loc_b]["after_qty"] == 4
    assert p["stock_total_before"] == p["stock_total_after"] == 8
    m = p["moves"]
    assert m["job_lines"] == 1 and m["sale_lines"] == 1 and m["po_lines"] == 1
    assert m["serials"] == 0 and m["prices"] == 1
    assert "4006381333931" in p["barcodes"]
    fields = {c["field"]: c for c in p["conflicts"]}
    assert fields["sell_price"]["target"] == 99 and fields["sell_price"]["sources"][0]["value"] == 89
    assert fields["sku"]["kept"] == "SCR-1"
    assert p["blocking"] == []
    assert p["can_merge"] is True
    # nothing changed
    assert await _stock_by_place(db, [target, source]) == before
    db.expire_all()
    assert (await db.execute(select(Part.active).where(Part.id == source))).scalar_one() is True


async def test_price_list_clash_is_a_conflict_and_the_targets_price_is_kept(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    target = await K.part(client, tenant, loc, "Cable", 9, 2, qty=0)
    source = await K.part(client, tenant, loc, "Cable dup", 9, 2, qty=0)
    pt = PriceType(org_id=shop["org_id"], name="Trade")
    db.add(pt)
    await db.flush()
    db.add(PriceTypeItem(org_id=shop["org_id"], price_type_id=pt.id, item_type="product", item_id=target, price=7))
    db.add(PriceTypeItem(org_id=shop["org_id"], price_type_id=pt.id, item_type="product", item_id=source, price=6))
    pt_id = pt.id
    await db.commit()
    p = (await client.post("/api/inventory/parts/merge/preview", headers=tenant,
                           json={"target_id": target, "source_ids": [source]})).json()
    clash = [c for c in p["conflicts"] if c["field"] == "price_list"]
    assert clash and clash[0]["kept"] == 7 and clash[0]["sources"][0]["value"] == 6
    assert p["moves"]["prices"] == 0
    assert (await client.post("/api/inventory/parts/merge", headers=tenant,
                              json={"target_id": target, "source_ids": [source]})).status_code == 200
    db.expire_all()
    prices = (await db.execute(select(PriceTypeItem.item_id, PriceTypeItem.price)
                               .where(PriceTypeItem.price_type_id == pt_id))).all()
    # the target's price is kept; the clashing one stays on the archived source, untouched
    assert sorted((i, float(pr)) for i, pr in prices) == sorted([(target, 7.0), (source, 6.0)])


async def test_blocking_conflicts_refuse_the_merge_and_change_nothing(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    a = await K.part(client, tenant, loc, "Oil", 9, 2, qty=3)
    b = await K.part(client, tenant, loc, "Oil (litre)", 9, 2, qty=2)
    pb = (await db.execute(select(Part).where(Part.id == b))).scalar_one()
    pb.uom = "l"
    await db.commit()
    before = await _stock_by_place(db, [a, b])
    p = (await client.post("/api/inventory/parts/merge/preview", headers=tenant,
                           json={"target_id": a, "source_ids": [b]})).json()
    assert p["can_merge"] is False and p["blocking"] and "unit" in p["blocking"][0].lower()
    r = await client.post("/api/inventory/parts/merge", headers=tenant, json={"target_id": a, "source_ids": [b]})
    assert r.status_code == 409, r.text
    assert await _stock_by_place(db, [a, b]) == before
    db.expire_all()
    assert (await db.execute(select(Part.active).where(Part.id == b))).scalar_one() is True


# ── the merge ─────────────────────────────────────────────────────────────────────────────────
async def test_stock_in_two_places_is_conserved_and_lines_prices_barcodes_move(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    loc_b = await _second_location(db, shop["org_id"])
    target = await K.part(client, tenant, loc, "Screen", 99, 10, qty=0)
    s1 = await K.part(client, tenant, loc, "Screen dup 1", 99, 10, qty=0)
    s2 = await K.part(client, tenant, loc, "Screen dup 2", 99, 10, qty=0)
    await _receive(client, tenant, target, loc, 1)
    await _receive(client, tenant, s1, loc, 2)
    await _receive(client, tenant, s1, loc_b, 5)
    await _receive(client, tenant, s2, loc_b, 7)
    sale = Sale(org_id=shop["org_id"], location_id=loc, sale_number="S-2", seller_id=shop["owner_id"])
    db.add(sale)
    await db.flush()
    db.add(SaleLine(org_id=shop["org_id"], sale_id=sale.id, kind="product", ref_id=s2, description="x"))
    pt = PriceType(org_id=shop["org_id"], name="Trade")
    db.add(pt)
    await db.flush()
    db.add(PriceTypeItem(org_id=shop["org_id"], price_type_id=pt.id, item_type="product", item_id=s1, price=80))
    db.add(ProductBarcode(org_id=shop["org_id"], part_id=s2, barcode="5901234123457", match_key="05901234123457"))
    sale_id, pt_id = sale.id, pt.id
    await db.commit()
    all_ids = [target, s1, s2]
    before = await _stock_by_place(db, all_ids)
    total_before = sum(a for a, _ in before.values())

    r = await client.post("/api/inventory/parts/merge", headers=tenant,
                          json={"target_id": target, "source_ids": [s1, s2]})
    assert r.status_code == 200, r.text

    after_all = await _stock_by_place(db, all_ids)
    assert after_all == before                                       # per place, nothing created or lost
    assert await _stock_by_place(db, [target]) == before             # and it all sits on the target
    assert sum(a for a, _ in after_all.values()) == total_before == 15
    db.expire_all()
    assert (await db.execute(select(SaleLine.ref_id).where(SaleLine.sale_id == sale_id))).scalar_one() == target
    assert (await db.execute(select(PriceTypeItem.item_id).where(PriceTypeItem.price_type_id == pt_id))
            ).scalar_one() == target
    assert (await db.execute(select(ProductBarcode.part_id).where(ProductBarcode.barcode == "5901234123457"))
            ).scalar_one() == target
    assert set((await db.execute(select(Part.active).where(Part.id.in_([s1, s2])))).scalars().all()) == {False}


async def test_serials_move_with_their_stock(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    loc_b = await _second_location(db, shop["org_id"])
    ids = []
    for name in ("Phone", "Phone dup"):
        r = await client.post("/api/catalog/products", headers=tenant, json={
            "name": name, "sku": "P-" + uuid.uuid4().hex[:6], "sell_price": 500, "cost_price": 300, "serialized": True})
        assert r.status_code in (200, 201), r.text
        ids.append(r.json()["id"])
    target, source = ids
    await _receive(client, tenant, target, loc, 1, 300, serials=["SN-T1"])
    await _receive(client, tenant, source, loc, 1, 300, serials=["SN-S1"])
    await _receive(client, tenant, source, loc_b, 2, 300, serials=["SN-S2", "SN-S3"])
    before = await _stock_by_place(db, ids)
    p = (await client.post("/api/inventory/parts/merge/preview", headers=tenant,
                           json={"target_id": target, "source_ids": [source]})).json()
    assert p["moves"]["serials"] == 3
    assert (await client.post("/api/inventory/parts/merge", headers=tenant,
                              json={"target_id": target, "source_ids": [source]})).status_code == 200
    assert await _stock_by_place(db, [target]) == before
    db.expire_all()
    serials = (await db.execute(select(SerializedItem.serial_number).where(SerializedItem.part_id == target))
               ).scalars().all()
    assert sorted(serials) == ["SN-S1", "SN-S2", "SN-S3", "SN-T1"]


async def test_the_merge_is_logged_with_what_moved(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    a = await K.part(client, tenant, loc, "Glass", 20, 4, qty=1)
    b = await K.part(client, tenant, loc, "Glass dup", 20, 4, qty=2)
    assert (await client.post("/api/inventory/parts/merge", headers=tenant,
                              json={"target_id": a, "source_ids": [b]})).status_code == 200
    db.expire_all()
    row = (await db.execute(select(AuditLog).where(AuditLog.action == "product.merge"))).scalar_one()
    assert row.entity_id == a and row.diff["sources"][0]["id"] == b
    assert row.diff["moved"]["stock"] >= 1 and row.diff["stock_total"] == 3


async def test_another_shop_cannot_preview_or_merge_your_products(client, tenant, shop, db):
    loc = await K.loc(client, tenant)
    a = await K.part(client, tenant, loc, "Mine A", 20, 4, qty=1)
    b = await K.part(client, tenant, loc, "Mine B", 20, 4, qty=2)
    other = await _other_shop(client)
    other_loc = await K.loc(client, other)
    theirs = await K.part(client, other, other_loc, "Theirs", 20, 4, qty=1)
    before = await _stock_by_place(db, [a, b])
    for body in ({"target_id": a, "source_ids": [b]},            # both mine
                 {"target_id": theirs, "source_ids": [a]}):      # my product into theirs
        assert (await client.post("/api/inventory/parts/merge/preview", headers=other, json=body)).status_code == 404
        assert (await client.post("/api/inventory/parts/merge", headers=other, json=body)).status_code == 404
    assert await _stock_by_place(db, [a, b]) == before
    db.expire_all()
    assert set((await db.execute(select(Part.active).where(Part.id.in_([a, b])))).scalars().all()) == {True}


async def test_preview_and_merge_agree_on_lines_of_a_grouped_po(client, tenant, shop, db):
    """A "grouped" PO is closed (its lines went into the new PO): its lines stay on the archived
    source, in the preview and in the merge alike."""
    from backend.models import PurchaseOrder
    loc = await K.loc(client, tenant)
    target = await K.part(client, tenant, loc, "Fan", 9, 1, qty=0)
    source = await K.part(client, tenant, loc, "Fan (dup)", 9, 1, qty=0)
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    po_ids = []
    for _ in range(2):
        r = await client.post("/api/inventory/po", headers=tenant, json={
            "supplier_id": sup, "location_id": loc, "draft": True,
            "lines": [{"part_id": source, "qty_ordered": 1, "unit_cost": 1}]})
        po_ids.append(r.json()["id"])
    grouped = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_ids[0]))).scalar_one()
    grouped.status = "grouped"
    await db.commit()
    body = {"target_id": target, "source_ids": [source]}
    pre = (await client.post("/api/inventory/parts/merge/preview", headers=tenant, json=body)).json()
    r = await client.post("/api/inventory/parts/merge", headers=tenant, json=body)
    assert r.status_code == 200, r.text
    assert pre["moves"]["po_lines"] == r.json()["moved"]["po_lines"] == 1
    assert pre["kept_on_source"]["closed_po_lines"] == 1
