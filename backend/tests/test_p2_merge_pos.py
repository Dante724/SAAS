"""Phase 2, P2-06: merge draft purchase orders of one supplier into the oldest draft.

Lines move (so a line's link to a job stays), lines for the same product at the same cost are added
up, and the emptied drafts are marked "grouped". Only drafts, one supplier, one location; never
another shop's POs. One transaction, logged.
"""
import pytest
from sqlalchemy import func, select

from backend.tests import kit_helpers as K
from backend.tests.test_p2_merge_products import _other_shop

pytestmark = pytest.mark.asyncio


async def _draft_po(client, h, sup, loc, lines):
    r = await client.post("/api/inventory/po", headers=h, json={
        "supplier_id": sup, "location_id": loc, "draft": True, "lines": lines})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_merge_draft_pos_of_one_supplier(client, tenant, db):
    from backend.models import POLine, PurchaseOrder
    loc = await K.loc(client, tenant)
    p1 = await K.part(client, tenant, loc, "Screw", 1, 0.1, qty=0)
    p2 = await K.part(client, tenant, loc, "Nut", 1, 0.2, qty=0)
    sup = (await client.post("/api/suppliers", json={"name": "Acme"}, headers=tenant)).json()["id"]
    a = await _draft_po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 2, "unit_cost": 0.1}])
    b = await _draft_po(client, tenant, sup, loc, [{"part_id": p1, "qty_ordered": 3, "unit_cost": 0.1},
                                                   {"part_id": p2, "qty_ordered": 4, "unit_cost": 0.2}])
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": [a, b]})
    assert r.status_code == 200, r.text
    assert r.json()["po_id"] == a
    db.expire_all()
    pos = {p.id: p for p in (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_([a, b])))).scalars()}
    assert pos[a].status == "draft" and pos[b].status == "grouped"
    lines = {ln.part_id: float(ln.qty_ordered) for ln in
             (await db.execute(select(POLine).where(POLine.po_id == a))).scalars()}
    assert lines == {p1: 5.0, p2: 4.0}
    assert float(pos[a].total) == pytest.approx(5 * 0.1 + 4 * 0.2)
    assert (await db.execute(select(func.count()).select_from(POLine).where(POLine.po_id == b))).scalar() == 0


async def test_merge_pos_refuses_non_drafts_mixed_suppliers_and_other_shops(client, tenant, db):
    loc = await K.loc(client, tenant)
    p = await K.part(client, tenant, loc, "Bolt", 1, 0.1, qty=0)
    s1 = (await client.post("/api/suppliers", json={"name": "S1"}, headers=tenant)).json()["id"]
    s2 = (await client.post("/api/suppliers", json={"name": "S2"}, headers=tenant)).json()["id"]
    line = [{"part_id": p, "qty_ordered": 1, "unit_cost": 1}]
    d1 = await _draft_po(client, tenant, s1, loc, line)
    d2 = await _draft_po(client, tenant, s2, loc, line)
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": [d1, d2]})
    assert r.status_code == 422 and "supplier" in r.text
    ordered = (await client.post("/api/inventory/po", headers=tenant, json={
        "supplier_id": s1, "location_id": loc, "lines": line})).json()["id"]
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": [d1, ordered]})
    assert r.status_code == 409 and "draft" in r.text.lower()
    d3 = await _draft_po(client, tenant, s1, loc, line)
    other = await _other_shop(client)
    assert (await client.post("/api/inventory/po/merge", headers=other, json={"po_ids": [d1, d3]})).status_code == 404


async def test_merge_pos_keeps_every_charge_and_reconciles(client, tenant, db):
    """Both drafts carry shipping: the merged PO keeps both charges, its total is lines + charges,
    the emptied draft carries none, and the nightly PO reconcile finds nothing."""
    from backend.models import PurchaseOrder
    from backend.services import reconcile
    loc = await K.loc(client, tenant)
    p = await K.part(client, tenant, loc, "Hinge", 1, 2, qty=0)
    sup = (await client.post("/api/suppliers", json={"name": "Ship Co"}, headers=tenant)).json()["id"]
    a = await _draft_po(client, tenant, sup, loc, [{"part_id": p, "qty_ordered": 1, "unit_cost": 2}])
    b = await _draft_po(client, tenant, sup, loc, [{"part_id": p, "qty_ordered": 3, "unit_cost": 2}])
    for po, amt in ((a, 5), (b, 7.5)):
        r = await client.patch(f"/api/inventory/po/{po}", headers=tenant,
                               json={"charges": [{"label": "Shipping", "amount": amt}]})
        assert r.status_code == 200, r.text
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": [a, b]})
    assert r.status_code == 200, r.text
    db.expire_all()
    pos = {x.id: x for x in (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_([a, b])))).scalars()}
    assert float(pos[a].total) == pytest.approx(4 * 2 + 5 + 7.5)
    assert sorted(float(c["amount"]) for c in pos[a].charges) == [5.0, 7.5]
    assert not pos[b].charges and float(pos[b].total) == 0
    org_id = pos[a].org_id
    assert [m for m in await reconcile.find_mismatches(db, org_id=org_id, checks=("po",))] == []


async def test_merge_pos_refuses_charges_booked_differently(client, tenant, db):
    """One draft spreads its charges into landed cost, the other books them as an expense: merging
    would change how one of them is booked, so it is refused with the reason."""
    loc = await K.loc(client, tenant)
    p = await K.part(client, tenant, loc, "Latch", 1, 2, qty=0)
    sup = (await client.post("/api/suppliers", json={"name": "Ship Co"}, headers=tenant)).json()["id"]
    a = await _draft_po(client, tenant, sup, loc, [{"part_id": p, "qty_ordered": 1, "unit_cost": 2}])
    b = await _draft_po(client, tenant, sup, loc, [{"part_id": p, "qty_ordered": 1, "unit_cost": 2}])
    assert (await client.patch(f"/api/inventory/po/{a}", headers=tenant, json={
        "charges": [{"label": "Shipping", "amount": 4}], "charges_to_cost": False})).status_code == 200
    assert (await client.patch(f"/api/inventory/po/{b}", headers=tenant, json={
        "charges": [{"label": "Customs", "amount": 3}], "charges_to_cost": True})).status_code == 200
    r = await client.post("/api/inventory/po/merge", headers=tenant, json={"po_ids": [a, b]})
    assert r.status_code == 409 and "charges" in r.text.lower()
