"""P2-13: a profit line on each closed job, and two profit views.

"Price £180 − parts £62 − labour £35 = £83 profit", from services/profit.job_figures (the maths
every profit screen uses; never a second formula). Only "See estimated profit" sees any of it:
for anyone else the line is absent from the API response, not hidden by the UI.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from backend.models import Employee, Order, Role, WorkOrderType
from backend.services.auth import hash_password
from backend.services.dates import now_utc
from backend.services.profit import job_figures

PW = "pw-p213-staff-12345"
COST_WORDS = (b'"profit_line"', b'"cogs"', b'"labour_cost"', b'"profit"', b'"margin"')


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, h, db, perms):
    me = await _me(client, h)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms, perms_explicit=True)
    db.add(role)
    await db.flush()
    email = f"p213-{uuid.uuid4().hex[:8]}@p213.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _job(client, h, *, price=180, cost=62, labour_rate=35, minutes=60, close=True, type_id=None):
    me = await _me(client, h)
    cid = (await client.post("/api/clients", json={"name": "Cust"}, headers=h)).json()["id"]
    body = {"client_id": cid, "location_id": me["location_id"], "complaint": "fix"}
    if type_id:
        body["type_id"] = type_id
    o = (await client.post("/api/orders", json=body, headers=h)).json()
    if price or cost:
        r = await client.post(f"/api/orders/{o['id']}/lines", headers=h, json={
            "line_type": "part", "kind": "product", "description": "Screen",
            "qty": 1, "unit_price": price, "cost_price": cost})
        assert r.status_code in (200, 201), r.text
    if minutes:
        emp = (await client.post("/api/staff/employees", json={
            "name": "Tech", "email": f"t-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345",
            "wage_type": "hourly", "wage_value": labour_rate}, headers=h)).json()
        r = await client.post("/api/timeclock/entries", headers=h, json={
            "employee_id": emp["id"], "order_id": o["id"], "category": "job",
            "started_at": (now_utc() - timedelta(hours=2)).isoformat(), "duration_min": minutes})
        assert r.status_code in (200, 201), r.text
    if close:
        r = await client.patch(f"/api/orders/{o['id']}/status", json={"status": "closed"}, headers=h)
        assert r.status_code == 200, r.text
    return o["id"]


async def test_closed_job_shows_the_profit_line(client, tenant, db):
    oid = await _job(client, tenant)
    o = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()
    pl = o["profit_line"]
    assert Decimal(str(pl["price"])) == Decimal("180")
    assert Decimal(str(pl["parts"])) == Decimal("62")
    assert Decimal(str(pl["labour"])) == Decimal("35")
    assert Decimal(str(pl["profit"])) == Decimal("83")
    assert pl["lost_money"] is False
    # the very figures every profit screen uses
    org = (await _me(client, tenant))["org_id"]
    f = (await job_figures(db, org, [await db.get(Order, oid)]))[oid]
    assert Decimal(str(pl["profit"])) == Decimal(str(f["profit"]))
    assert Decimal(str(pl["parts"])) == Decimal(str(f["cogs"]))
    # and they agree with the Job profitability report
    rep = (await client.get("/api/reports/job-profitability", headers=tenant)).json()
    assert [r["margin"] for r in rep["rows"] if r["order_id"] == oid] == [float(pl["profit"])]


async def test_open_jobs_have_no_profit_line(client, tenant, db):
    oid = await _job(client, tenant, close=False)
    assert "profit_line" not in (await client.get(f"/api/orders/{oid}", headers=tenant)).json()


async def test_zero_price_job_and_job_with_no_parts(client, tenant, db):
    free = await _job(client, tenant, price=0, cost=0, minutes=30, labour_rate=20)
    pl = (await client.get(f"/api/orders/{free}", headers=tenant)).json()["profit_line"]
    assert Decimal(str(pl["price"])) == 0 and Decimal(str(pl["parts"])) == 0
    assert Decimal(str(pl["profit"])) == Decimal("-10") and pl["lost_money"] is True
    no_parts = await _job(client, tenant, price=0, cost=0, minutes=0)
    pl = (await client.get(f"/api/orders/{no_parts}", headers=tenant)).json()["profit_line"]
    assert Decimal(str(pl["profit"])) == 0 and pl["lost_money"] is False


async def test_read_leak_no_cost_fields_without_the_right(client, tenant, db):
    oid = await _job(client, tenant)
    # sees costs, but not profit: no profit line, no profit fields
    costs_only = await _staff(client, tenant, db, {"can_view_orders": True, "can_view_all_orders": True,
                                                   "can_view_purchase_price": True})
    # sees nothing of either
    plain = await _staff(client, tenant, db, {"can_view_orders": True, "can_view_all_orders": True})
    # profit without purchase prices: parts cost would show, so the line is withheld too
    profit_only = await _staff(client, tenant, db, {"can_view_orders": True, "can_view_all_orders": True,
                                                    "can_see_profit": True})
    for h in (costs_only, plain, profit_only):
        r = await client.get(f"/api/orders/{oid}", headers=h)
        assert r.status_code == 200, r.text
        assert "profit_line" not in r.json()
        for word in (b'"profit_line"', b'"labour_cost"', b'"profit"', b'"margin"'):
            assert word not in r.content, word
    for h in (plain, profit_only):
        assert b'"cogs"' not in (await client.get(f"/api/orders/{oid}", headers=h)).content
    # the profit views refuse them
    for key in ("lost_money_jobs", "profit_by_type"):
        for h in (costs_only, plain, profit_only):
            r = await client.get(f"/api/reports/run/{key}", headers=h)
            assert r.status_code == 403, (key, r.status_code)
            assert b"Profit" not in r.content


async def test_jobs_that_lost_money_view(client, tenant, db):
    good = await _job(client, tenant)                                    # +83
    bad = await _job(client, tenant, price=50, cost=40, minutes=60)      # 50 − 40 − 35 = −25
    r = await client.get("/api/reports/run/lost_money_jobs", headers=tenant)
    assert r.status_code == 200, r.text
    body = r.json()
    numbers = {o["id"]: o["order_number"] for o in [(await client.get(f"/api/orders/{i}", headers=tenant)).json()
                                                     for i in (good, bad)]}
    col = body["columns"].index("Order #")
    listed = [row[col] for row in body["rows"]]
    assert numbers[bad] in listed and numbers[good] not in listed
    profit = body["columns"].index("Profit")
    assert [row[profit] for row in body["rows"] if row[col] == numbers[bad]] == [-25.0]


async def test_most_profitable_repair_types_view(client, tenant, db):
    org = (await _me(client, tenant))["org_id"]
    screens, batteries = WorkOrderType(org_id=org, name="Screens"), WorkOrderType(org_id=org, name="Batteries")
    db.add_all([screens, batteries])
    await db.commit()
    await _job(client, tenant, type_id=screens.id)                                   # +83
    await _job(client, tenant, type_id=screens.id, price=100, cost=20, minutes=0)    # +80
    await _job(client, tenant, type_id=batteries.id, price=60, cost=30, minutes=0)   # +30
    r = await client.get("/api/reports/run/profit_by_type", headers=tenant)
    assert r.status_code == 200, r.text
    body = r.json()
    c = {k: body["columns"].index(k) for k in ("Repair type", "Jobs", "Profit", "Avg profit per job")}
    rows = body["rows"]
    assert [row[c["Repair type"]] for row in rows][:2] == ["Screens", "Batteries"]
    assert rows[0][c["Jobs"]] == 2 and rows[0][c["Profit"]] == 163.0 and rows[0][c["Avg profit per job"]] == 81.5
    assert rows[1][c["Profit"]] == 30.0


async def test_average_profit_per_type_is_rounded_to_the_penny(client, tenant, db):
    """Review 6: three jobs making 10 + 10 + 0 average 6.67, not 6.666666…"""
    org = (await _me(client, tenant))["org_id"]
    t = WorkOrderType(org_id=org, name="Charging ports")
    db.add(t)
    await db.commit()
    for price, cost in ((30, 20), (30, 20), (20, 20)):
        await _job(client, tenant, type_id=t.id, price=price, cost=cost, minutes=0)
    body = (await client.get("/api/reports/run/profit_by_type", headers=tenant)).json()
    c = {k: body["columns"].index(k) for k in ("Repair type", "Profit", "Avg profit per job")}
    row = next(r for r in body["rows"] if r[c["Repair type"]] == "Charging ports")
    assert row[c["Profit"]] == 20.0 and row[c["Avg profit per job"]] == 6.67
