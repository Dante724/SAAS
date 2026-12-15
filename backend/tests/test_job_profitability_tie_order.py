"""Job Profitability: jobs with the same margin come back in a fixed order (order number, then
id), the same on every load. The earned-jobs query has no ORDER BY, so without a tie-breaker the
database was free to return tied jobs in any order."""
import uuid

from backend.models import Order
from backend.services import revenue as money_rules


async def _tenant(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Tie Co", "name": "Admin", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _closed_job(client, H, loc, price, cost):
    cid = (await client.post("/api/clients", json={"name": "Cust"}, headers=H)).json()["id"]
    o = (await client.post("/api/orders", json={
        "client_id": cid, "location_id": loc, "complaint": "fix"}, headers=H)).json()
    await client.post(f"/api/orders/{o['id']}/lines", json={
        "line_type": "part", "kind": "product", "description": "Part",
        "qty": 1, "unit_price": price, "cost_price": cost}, headers=H)
    r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": "closed"}, headers=H)
    assert r.status_code == 200, r.text
    return o


async def test_tied_margins_have_a_stable_order(client, monkeypatch):
    H = await _tenant(client)
    d = (await client.get("/api/staff/locations", headers=H)).json()
    loc = (d if isinstance(d, list) else d["items"])[0]["id"]

    # Two jobs with the same margin (40), plus one higher to check the primary sort is kept.
    a = await _closed_job(client, H, loc, 100, 60)
    b = await _closed_job(client, H, loc, 50, 10)
    top = await _closed_job(client, H, loc, 200, 10)

    # Make the database hand the jobs back in a different order on each call (by order number
    # descending, then ascending): the report must not depend on that order.
    real = money_rules.earned_jobs_query
    calls = {"n": 0}

    async def shuffled(*args, **kw):
        q = await real(*args, **kw)
        calls["n"] += 1
        return q.order_by(Order.order_number.desc() if calls["n"] % 2 else Order.order_number.asc())
    monkeypatch.setattr(money_rules, "earned_jobs_query", shuffled)

    orders = []
    for _ in range(4):
        rep = (await client.get("/api/reports/job-profitability", headers=H)).json()
        orders.append([r["order_id"] for r in rep["rows"]])
        tied = [r for r in rep["rows"] if r["order_id"] in (a["id"], b["id"])]
        assert [r["margin"] for r in tied] == [40, 40]

    assert all(o == orders[0] for o in orders), orders
    assert orders[0][0] == top["id"]                 # highest margin still first
    tied_expected = sorted([a, b], key=lambda o: (o["order_number"], o["id"]))
    assert orders[0][1:] == [o["id"] for o in tied_expected]
