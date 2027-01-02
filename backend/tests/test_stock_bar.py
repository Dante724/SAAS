"""The bar over Stock: what the shop leaves its staff, what each person puts in it, and that a figure
that isn't in someone's bar, or that their role may not see, is never sent."""
import asyncio
import os
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from backend.models import AuditLog, AutomationSetting, Part, StockMovement, StockReservation
from backend.services.dates import now_utc
from backend.tests.inventory_helpers import branch, limited_role, supplier
from backend.tests.secfix_c_helpers import job, product, shop, staff

ALL = ("can_manage_inventory", "can_view_purchase_price", "can_create_purchase_orders", "can_view_prices")
PREF = "/api/prefs/listview:stock-bar"


@pytest_asyncio.fixture
async def s(client, db):
    H, org, loc = await shop(client)
    return {"H": H, "org": org, "loc": loc, "sup": await supplier(client, H), "db": db, "client": client}


async def _sum(s, H=None):
    r = await s["client"].get("/api/inventory/summary", headers=H or s["H"])
    assert r.status_code == 200, r.text
    return r.json()


async def _mine(s, H=None, **bar):
    r = await s["client"].patch(PREF, headers=H or s["H"], json=bar)
    assert r.status_code == 200, r.text


async def _list(s, side, H=None):
    r = await s["client"].get(f"/api/catalog/products?side={side}", headers=H or s["H"])
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _person(s, rights, **scope):
    return (await staff(s["client"], s["H"], await limited_role(s["db"], s["org"], rights, **scope)))[0]


async def _old(s, *pids):
    await s["db"].execute(update(Part).where(Part.id.in_(pids)).values(created_at=now_utc() - timedelta(days=200)))
    await s["db"].commit()


async def _went(s, pid, loc, days):
    s["db"].add(StockMovement(org_id=s["org"], part_id=pid, location_id=loc, movement_type="use", qty=-1,
                              created_at=now_utc() - timedelta(days=days)))
    await s["db"].commit()


async def test_the_shop_decides_what_staff_see_and_keeps_it_all(s):
    await product(s["client"], s["H"], s["loc"])
    clerk = await _person(s, ALL)
    assert (await _sum(s, clerk))["worth"] is not None
    for who, code in ((clerk, 403), (s["H"], 200)):
        r = await s["client"].put("/api/inventory/bar", headers=who, json={"staff": {"worth": False, "late": False}})
        assert r.status_code == code, r.text
    got = await _sum(s, clerk)
    assert got["worth"] is None and got["bar"]["allowed"] == ["low", "open", "idle", "held"]
    assert got["bar"]["places"] == ["low", "open", None] and got["bar"]["staff_off"] is None
    await _mine(s, clerk, places=["worth", "low", None])          # asking for it doesn't bring it back
    assert (await _sum(s, clerk))["worth"] is None
    own = await _sum(s)
    assert own["worth"] is not None and own["bar"]["staff_off"] == ["late", "worth"]
    manager = await _person(s, (*ALL, "can_manage_settings"))
    assert (await _sum(s, manager))["worth"] is not None
    r = await s["client"].put("/api/inventory/bar", headers=manager, json={"staff": {"worth": True}})
    assert r.status_code == 200 and r.json() == {"off": ["late"]}     # the other switch stays
    got = await _sum(s, clerk)
    assert got["worth"] is not None and got["bar"]["places"] == ["worth", "low", None]      # back where the person had it
    log = (await s["db"].execute(select(AuditLog).where(
        AuditLog.org_id == s["org"], AuditLog.action == "inventory.bar.update"))).scalars().all()
    assert len(log) == 2


async def test_a_figure_switched_off_for_staff_is_not_sent_whatever_it_is(s):
    """Also the amount that comes with Not sold in 90 days."""
    await _old(s, await product(s["client"], s["H"], s["loc"]))
    clerk = await _person(s, ALL)
    for fig in ("low", "worth", "idle", "held"):
        await _mine(s, clerk, places=[fig, None, None])
        assert (await _sum(s, clerk))[fig] is not None, fig
        for on in (False, True):
            r = await s["client"].put("/api/inventory/bar", headers=s["H"], json={"staff": {fig: on}})
            assert r.status_code == 200, r.text
            assert ((await _sum(s, clerk))[fig] is not None) is on, fig


@pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql"),
                    reason="needs concurrent writers (Postgres)")
async def test_two_saves_at_once_keep_both(s):
    managers = [await _person(s, (*ALL, "can_manage_settings")) for _ in range(2)]
    figs = ("worth", "late", "idle", "held")
    got = await asyncio.gather(*(s["client"].put("/api/inventory/bar", headers=managers[i % 2], json={"staff": {f: False}})
                                 for i, f in enumerate(figs)))
    assert {r.status_code for r in got} == {200}
    assert (await _sum(s))["bar"]["staff_off"] == ["late", "worth", "idle", "held"]
    rows = (await s["db"].execute(select(AutomationSetting).where(
        AutomationSetting.org_id == s["org"], AutomationSetting.key == "stock_bar"))).scalars().all()
    assert len(rows) == 1
    got = await asyncio.gather(*(s["client"].patch(PREF, headers=s["H"], json=b) for b in (
        {"covered": True}, {"show": False}, {"places": ["late", None, None]})))
    assert {r.status_code for r in got} == {200}
    bar = (await _sum(s))["bar"]
    assert (bar["covered"], bar["show"], bar["places"]) == (True, False, ["late", None, None])


async def test_one_shops_switches_are_its_own(s):
    await s["client"].put("/api/inventory/bar", headers=s["H"], json={"staff": {"low": False}})
    other, _, _ = await shop(s["client"])
    assert (await _sum(s, other))["bar"]["staff_off"] == []


async def test_a_figure_that_is_not_in_the_bar_is_not_sent(s):
    await product(s["client"], s["H"], s["loc"])
    await _mine(s, places=["late", None, "idle"])
    got = await _sum(s)
    assert (got["low"], got["out"], got["worth"], got["held"]) == (None, None, None, None)
    assert got["idle"] == {"value": 0, "products": 0} and got["bar"]["places"] == ["late", None, "idle"]
    await _mine(s, show=False)                                    # one change leaves the others
    got = await _sum(s)
    assert got["idle"] is None and got["bar"]["show"] is False and got["bar"]["places"] == ["late", None, "idle"]
    await _mine(s, show=None, places=None, covered=True)
    got = await _sum(s)
    assert got["bar"]["places"] == ["low", "open", "worth"] and got["bar"]["show"] and got["bar"]["covered"]


async def test_the_bar_of_one_person_is_not_the_bar_of_another(s):
    clerk = await _person(s, ALL)
    await _mine(s, clerk, show=False)
    assert (await _sum(s))["bar"]["show"] is True


async def test_a_bar_is_three_known_figures_each_once(s):
    for bad in ({"places": ["low"]}, {"places": ["low", "low", None]}, {"places": ["low", "pay", None]}, {"x": 1}):
        assert (await s["client"].patch(PREF, headers=s["H"], json=bad)).status_code == 422, bad
    assert (await s["client"].put("/api/inventory/bar", headers=s["H"], json={"staff": {"pay": False}})).status_code == 422


async def test_no_cost_and_no_orders_without_the_rights(s):
    a = await product(s["client"], s["H"], s["loc"])
    await _old(s, a)
    tech = await _person(s, ("can_view_orders",))
    for places in (["worth", "open", "idle"], ["late", "held", "low"]):
        await _mine(s, tech, places=places)
        got = await _sum(s, tech)
        assert got["worth"] is None and got["orders"] is None
        assert got["bar"]["allowed"] == ["low", "idle", "held"]
        if got["idle"]:
            assert got["idle"] == {"value": None, "products": 1}


async def test_not_sold_in_90_days_equals_its_list(s):
    away = await branch(s["client"], s["H"], "Two")
    still, sold, long_ago, fresh, none_left = [
        await product(s["client"], s["H"], s["loc"], qty=q, name=n)
        for n, q in (("Still", 5), ("Sold", 5), ("Long ago", 2), ("Fresh", 5), ("None left", 0))]
    there = await product(s["client"], s["H"], away, qty=1, name="There")
    await _old(s, still, sold, long_ago, none_left, there)
    await _went(s, sold, s["loc"], 10)
    await _went(s, long_ago, s["loc"], 120)
    await _mine(s, places=["idle", None, None])
    got, rows = (await _sum(s))["idle"], await _list(s, "idle")
    assert {p["id"] for p in rows} == {still, long_ago, there}
    assert got == {"products": 3, "value": round(sum(p["stock_value"] for p in rows), 2)}
    one = await _person(s, ALL, location_scope="selected", location_ids=[away])
    await _mine(s, one, places=["idle", None, None])
    assert (await _sum(s, one))["idle"]["products"] == 1 and [p["id"] for p in await _list(s, "idle", one)] == [there]


async def test_reserved_for_jobs_equals_its_list(s):
    a, b, c, d = [await product(s["client"], s["H"], s["loc"], qty=5, name=n) for n in "ABCD"]
    oid, _ = await job(s["client"], s["H"], s["loc"])
    for pid, order, days, gone in ((a, oid, 5, False), (a, oid, None, False), (b, None, 5, False),
                                   (c, oid, -1, False), (d, oid, 5, True)):
        s["db"].add(StockReservation(org_id=s["org"], part_id=pid, location_id=s["loc"], order_id=order, qty=1, released=gone,
                                     expires_at=None if days is None else now_utc() + timedelta(days=days)))
    await s["db"].commit()
    await _mine(s, places=["held", None, None])
    assert (await _sum(s))["held"] == 1 and [p["id"] for p in await _list(s, "held")] == [a]
    r = await s["client"].put("/api/staff/inventory-settings", headers=s["H"], json={"enable_reservations": False})
    assert r.status_code == 200, r.text
    got = await _sum(s)
    assert got["held"] is None and "held" not in got["bar"]["allowed"]
