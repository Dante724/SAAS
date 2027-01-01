"""The four numbers above the work orders are filters: each counts exactly the jobs it lists."""
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from backend.models import Employee, Order, Role
from backend.services.dates import now_utc
from backend.tests.test_batch2_order_paging import _loc, _order

pytestmark = pytest.mark.asyncio
KEYS = ("open", "urgent", "late", "owed")


async def _jobs(client, h, db):
    loc = await _loc(client, h)
    cid = (await client.post("/api/clients", json={"name": "Quick Cara", "phone": "+15550077"}, headers=h)).json()["id"]
    ids = [(await _order(client, h, loc, cid))["id"] for _ in range(6)]
    async def put(i, **v):
        await db.execute(update(Order).where(Order.id == ids[i]).values(**v))
    await put(0, priority=1, total=50)
    await put(1, priority=2, due_at=now_utc() - timedelta(days=3))
    await put(2, due_at=now_utc() + timedelta(days=40))
    await put(3, priority=2, due_at=now_utc() - timedelta(days=3), status="done", total=70)      # finished: still owed
    await put(4, is_estimate=True, priority=2, due_at=now_utc() - timedelta(days=3), total=90)   # never counted
    await put(5, archived=True, priority=2, total=90)
    await db.commit()
    return loc, ids


async def test_each_number_is_the_length_of_its_list(client, tenant, db):
    loc, ids = await _jobs(client, tenant, db)
    want = {"open": {0, 1, 2}, "urgent": {0, 1}, "late": {1}, "owed": {0, 3}}
    for at in ("", f"&location_id={loc}"):
        c = (await client.get("/api/orders/quick-counts?" + at.lstrip("&"), headers=tenant)).json()
        for k in KEYS:
            r = (await client.get(f"/api/orders?quick={k}{at}", headers=tenant)).json()
            assert {o["id"] for o in r["items"]} == {ids[i] for i in want[k]}, k
            assert r["total"] == (c["owed_jobs"] if k == "owed" else c[k]) == len(want[k]), k
        assert (c["same_day"], c["unassigned"], c["owed"], c["owed_on_jobs"]) == (1, 3, 120, 120)
        # what the bars under the numbers are made of
        assert sum(c["open_statuses"].values()) == 3 and "done" not in c["open_statuses"]
        assert (c["late_week"], c["owed_finished"]) == (0, 70) and c["oldest_late_days"] in (2, 3, 4)
    rows = (await client.get("/api/orders?quick=owed", headers=tenant)).json()["items"]
    assert {o["id"]: o["owed"] for o in rows} == {ids[0]: 50, ids[3]: 70}
    assert "owed" not in (await client.get("/api/orders", headers=tenant)).json()["items"][0]


async def test_the_board_takes_the_same_filter(client, tenant, db):
    _, ids = await _jobs(client, tenant, db)
    b = (await client.get("/api/orders/board?quick=urgent", headers=tenant)).json()
    assert {c["id"] for col in b["columns"] for c in col["cards"]} == {ids[0], ids[1]}


async def test_what_customers_owe_needs_the_money_rights(client, tenant, db):
    await _jobs(client, tenant, db)
    assert (await client.get("/api/orders?quick=nope", headers=tenant)).status_code == 422
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    emp = (await db.execute(select(Employee).where(Employee.id == me["id"]))).scalar_one()
    from backend.services import quick_filters as qf
    from backend.services import scoping
    role = Role(org_id=emp.org_id, name="Bench", permissions={"can_view_finance": False})
    db.add(role)
    await db.flush()
    staff = Employee(org_id=emp.org_id, name="Bench Ben", email="ben@quick.test", role_id=role.id, active=True, password_hash="x")
    db.add(staff)
    await db.commit()
    assert not await qf.may_see_owed(db, staff)
    c = await qf.counts(db, staff, role, None)
    assert c["owed"] is None and c["owed_jobs"] is None and c["owed_finished"] is None and c["open"] == 3
    from fastapi import HTTPException

    from backend.routers.orders import _quick
    with pytest.raises(HTTPException) as e:
        await _quick(db, staff, "owed")
    assert e.value.status_code == 403


async def _home(client, h, at=""):
    kpis = (await client.get("/api/reports/company-dashboard" + at, headers=h)).json()["kpis"]
    feed = {i["key"]: i["count"] for i in (await client.get("/api/reports/home-feed", headers=h)).json()["items"]}
    return kpis, feed


async def test_home_counts_the_same_jobs(client, tenant, db):
    """Archived jobs and estimates are in neither, and late follows each branch's own clock."""
    from backend.models import Location
    loc, ids = await _jobs(client, tenant, db)
    org_id = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    far = Location(org_id=org_id, name="Far branch", timezone="Pacific/Kiritimati")   # 14 hours ahead of UTC
    db.add(far)
    await db.flush()
    await db.execute(update(Order).where(Order.id == ids[2]).values(location_id=far.id, due_at=now_utc() + timedelta(hours=3)))
    await db.commit()
    c = (await client.get("/api/orders/quick-counts", headers=tenant)).json()
    kpis, feed = await _home(client, tenant)
    assert c["late"] == kpis["overdue"] == feed["overdue"] == 2
    assert c["urgent"] == kpis["urgent"] == feed["urgent"] == 2
    assert c["owed"] == kpis["receivables"]


async def test_a_hidden_status_is_in_no_figure(client, tenant, db):
    """A role that can't see Done jobs isn't told what they owe, here or on Home."""
    from backend.routers.reports import _company_figures
    from backend.services import quick_filters as qf
    from backend.services import scoping
    await _jobs(client, tenant, db)
    org_id = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    role = Role(org_id=org_id, name="Front", hidden_status_keys=["done"],
                permissions={"can_view_finance": True, "can_view_invoices": True, "can_view_item_prices": True})
    db.add(role)
    await db.flush()
    staff = Employee(org_id=org_id, name="Front Fay", email="fay@quick.test", role_id=role.id, active=True, password_hash="x")
    db.add(staff)
    await db.commit()
    c = await qf.counts(db, staff, role, None)
    assert (c["owed"], c["owed_on_jobs"], c["owed_jobs"]) == (50, 50, 1)
    conds = scoping.order_conds(await scoping.scope_for(db, staff))
    assert (await _company_figures(db, org_id, None, conds))["kpis"]["receivables"] == 50


async def test_less_than_a_cent_is_not_owed(client, tenant, db):
    _, ids = await _jobs(client, tenant, db)
    await db.execute(update(Order).where(Order.id == ids[2]).values(total=0.004))
    await db.commit()
    assert (await client.get("/api/orders?quick=owed", headers=tenant)).json()["total"] == 2
    assert (await client.get("/api/orders/quick-counts", headers=tenant)).json()["owed_jobs"] == 2
