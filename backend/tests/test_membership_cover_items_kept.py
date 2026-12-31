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
