"""Plan cover in a shop that keeps items (the default): what each line costs when added and once the job
is closed. A plan covers work on its own item only, whatever happened to the job's items on the way."""
import pytest
from sqlalchemy import func, select

from backend.models import MembershipUsage, OrderLine
from backend.tests.test_form_required_levels import _closing_status

# case: (total when added, after the change, once closed, uses counted)
CASES = {
    "own item": (0, 0, 0, 1), "other item": (80, 80, 80, 0), "no item": (80, 80, 80, 0),
    "listed item": (0, 0, 0, 1), "whole job": (80, 80, 80, 0),
    "retag to name-only": (0, 0, 80, 0), "retag to whole job": (0, 0, 80, 0),
    "remove item": (0, 0, 80, 0), "retag, remove": (0, 0, 80, 0), "retag, split": (0, 0, 80, 0),
}


async def _new(client, url, h, **body):
    r = await client.post(url, json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("case", CASES)
async def test_lines_cost_what_they_always_did(client, tenant, db, case):
    h = tenant
    await client.put("/api/staff/company", json={"industry_template": "tools", "multi_asset_jobs": True}, headers=h)
    done = await _closing_status(client, h)
    svc = (await _new(client, "/api/catalog/services", h, name="Visit", price=80))["id"]
    plan = await _new(client, "/api/memberships/plans", h, name="Care", price_yearly=300,
                      items=[{"kind": "service", "service_id": svc, "qty": 5}])
    c = (await _new(client, "/api/clients", h, name="Member", phone="+15550111"))["id"]
    own, other = [(await _new(client, "/api/assets", h, owner_type="client", client_id=c, brand="DeWalt", serial=s))["id"]
                  for s in ("D-1", "D-2")]
    await _new(client, "/api/memberships", h, plan_id=plan["id"], client_id=c, billing="yearly", device_id=own)

    async def total():
        return (await client.get(f"/api/orders/{oid}", headers=h)).json()["total"]
    on_job = {"own item": own, "other item": other}.get(case)
    oid = (await _new(client, "/api/orders", h, client_id=c, complaint="x", **({"device_id": on_job} if on_job else {})))["id"]
    tag = None
    if not on_job and case != "no item":
        tag = (await _new(client, f"/api/orders/{oid}/items", h, asset_id=own))["items"][0]["id"]
        items = (await _new(client, f"/api/orders/{oid}/items", h, label="Case"))["items"]
        named = next(i["id"] for i in items if i["id"] != tag)
    await _new(client, f"/api/orders/{oid}/lines", h, description="Visit", kind="service", ref_id=svc, line_type="labour",
               qty=1, unit_price=80, **({"order_item_id": tag} if tag and case != "whole job" else {}))
    line = (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalar_one()
    got = [await total()]
    if case.startswith("retag"):
        r = await client.patch(f"/api/orders/{oid}/lines/{line.id}", headers=h,
                               json={"order_item_id": None if case.endswith("whole job") else named})
        assert r.status_code == 200, r.text
    if case.endswith("remove") or case == "remove item":
        assert (await client.delete(f"/api/orders/{oid}/items/{tag}", headers=h)).status_code == 200
    if case.endswith("split"):
        assert (await client.post(f"/api/orders/{oid}/items/{tag}/split", headers=h)).status_code == 201
    got.append(await total())
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": done}, headers=h)
    assert r.status_code == 200, r.text
    got.append(await total())
    got.append((await db.execute(select(func.count()).select_from(MembershipUsage).where(MembershipUsage.order_id == oid))).scalar())
    assert tuple(got) == CASES[case]
    await db.refresh(line)
    assert not line.stock_draws


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["apply", "sell"])
async def test_a_plan_applied_while_someone_edits_the_line_keeps_its_stock_record(client, tenant, db, monkeypatch, way):
    """The edit lands just before the plan gets the job's lock: the plan must see it, not write over it."""
    from backend.models import OrderLine
    from backend.services import invoice_money
    from backend.tests import kit_helpers as k
    from backend.tests.test_asset_tracking_switch import _new, _switch
    h = tenant
    location = await k.loc(client, h)
    part = await k.part(client, h, location, "Screen", 100, 10, qty=5)
    plan = await _new(client, "/api/memberships/plans", h, name="Care", price_yearly=300,
                      items=[{"kind": "discount", "pct": 10, "applies_to": "both"}])
    cid = (await _new(client, "/api/clients", h, name="M", phone="+15550111"))["id"]
    await _switch(client, h, False)
    oid = (await _new(client, "/api/orders", h, client_id=cid, complaint="x", location_id=location))["id"]
    await _new(client, f"/api/orders/{oid}/lines", h, line_type="part", kind="product", ref_id=part,
               description="Screen", qty=1, unit_price=100)
    lid = next(ln["id"] for ln in await k.lines(client, h, oid) if ln["kind"] == "product")
    sold = {"plan_id": plan["id"], "client_id": cid, "billing": "yearly"}
    if way == "apply":
        await _new(client, "/api/memberships", h, **sold)
    real, edits = invoice_money.lock_order, []

    async def someone_first(session, order_id):
        if not edits:
            edits.append(1)
            edits.append((await client.patch(f"/api/orders/{oid}/lines/{lid}", json={"qty": 3}, headers=h)).status_code)
        return await real(session, order_id)
    monkeypatch.setattr(invoice_money, "lock_order", someone_first)
    if way == "apply":
        r = await client.post(f"/api/memberships/order/{oid}/apply", headers=h)
        assert r.status_code == 200, r.text
    else:
        await _new(client, "/api/memberships", h, **sold, order_id=oid)
    assert edits == [1, 200]
    line = (await db.execute(select(OrderLine).where(OrderLine.id == lid).execution_options(populate_existing=True))).scalar_one()
    assert (line.qty, line.discount, line.total) == (3, 10, 270)
    assert sum(d["qty"] for d in line.stock_draws["layers"]) == 3 and line.stock_draws["client_plan"]
