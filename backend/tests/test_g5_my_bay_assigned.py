"""My bay (/timeclock/my-work) shows the open work orders assigned to me (Order.assigned_to_id),
not only the ones where a service line names me as technician. A job given to a tech with no
labour line yet used to be missing from their bay."""
import pytest
from sqlalchemy import update

from backend.tests.test_launch_b8_scale import _bulk_orders, _me


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


@pytest.mark.asyncio
async def test_bay_shows_open_jobs_assigned_to_me_without_lines(client, tenant, db):
    from backend.models import Order, OrderLine
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    assigned, estimate, archived, closed, someone_else, with_line = await _bulk_orders(db, me["org_id"], loc, 6)
    await db.execute(update(Order).where(Order.id.in_([assigned, estimate, archived, closed, with_line]))
                     .values(assigned_to_id=me["id"]))
    await db.execute(update(Order).where(Order.id == estimate).values(is_estimate=True))
    await db.execute(update(Order).where(Order.id == archived).values(archived=True))
    from datetime import datetime
    await db.execute(update(Order).where(Order.id == closed).values(closed_at=datetime.utcnow()))
    db.add(OrderLine(order_id=with_line, kind="service", line_type="labour", description="Swap screen",
                     qty=1, unit_price=50, technician_id=me["id"]))
    await db.commit()

    r = await client.get("/api/timeclock/my-work", headers=tenant)
    assert r.status_code == 200, r.text
    body = r.json()
    cards = {c["order_id"]: c for c in body["orders"]}
    assert set(cards) == {assigned, with_line}
    assert body["orders_total"] == 2
    assert cards[assigned]["lines"] == []                 # a card with no lines of mine still shows
    assert cards[assigned]["status"] == "new" and cards[assigned]["next_status"]
    assert [ln["description"] for ln in cards[with_line]["lines"]] == ["Swap screen"]
    assert someone_else not in cards


@pytest.mark.asyncio
async def test_assigned_and_line_on_the_same_job_is_one_card(client, tenant, db):
    from backend.models import Order, OrderLine
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    (oid,) = await _bulk_orders(db, me["org_id"], loc, 1, assigned_to_id=me["id"])
    db.add(OrderLine(order_id=oid, kind="service", line_type="labour", description="Diagnose",
                     qty=1, unit_price=20, technician_id=me["id"]))
    await db.commit()
    body = (await client.get("/api/timeclock/my-work", headers=tenant)).json()
    assert [c["order_id"] for c in body["orders"]] == [oid]
    assert body["orders_total"] == 1
    assert len(body["lines"]) == 1


@pytest.mark.asyncio
async def test_assigned_jobs_are_capped_and_ordered_like_the_rest(client, tenant, db):
    """Assigned-only jobs follow the same cap, count and urgency order; still no IN list per order."""
    from backend.models import Order
    from backend.routers.timeclock import MY_WORK_CAP
    from backend.tests.test_launch_b8_scale import MAX_PARAMS, _watch
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    n = MY_WORK_CAP + 15
    ids = await _bulk_orders(db, me["org_id"], loc, n, assigned_to_id=me["id"])
    await db.execute(update(Order).values(priority=0))
    await db.execute(update(Order).where(Order.id == ids[-1]).values(priority=2))
    await db.commit()
    with _watch(db, Order) as s:
        r = await client.get("/api/timeclock/my-work", headers=tenant)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["orders"]) == MY_WORK_CAP and body["orders_total"] == n
    assert body["orders"][0]["order_id"] == ids[-1]
    assert s["loaded"] <= MY_WORK_CAP
    assert s["max_params"] <= MAX_PARAMS


@pytest.mark.asyncio
async def test_other_techs_assigned_jobs_stay_out(client, tenant, db):
    from backend.tests.test_launch_b8_scale import _tech
    me = await _me(client, tenant)
    loc = await _loc(client, tenant)
    t = await _tech(db, me["org_id"], loc, "bay-other@test.dev")
    await _bulk_orders(db, me["org_id"], loc, 3, assigned_to_id=t.id)
    body = (await client.get("/api/timeclock/my-work", headers=tenant)).json()
    assert body["orders"] == [] and body["orders_total"] == 0
