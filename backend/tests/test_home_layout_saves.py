"""Home's layout saved one change at a time, so two tabs or two devices never write over each other."""
import asyncio
from datetime import datetime

import pytest
import pytest_asyncio

from backend.tests.home_shop import Shop, freeze

URL = "/api/prefs/listview:home"


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    freeze(monkeypatch)
    return await Shop(client, db, tenant).open()


async def change(shop, status=200, **fields):
    r = await shop.client.patch(URL, headers=shop.owner, json=fields)
    assert r.status_code == status, r.text
    return r.json().get("value")


async def test_only_what_is_sent_changes(shop):
    away = {"until": "2026-06-12T07:00:00Z", "count": 3}
    assert await change(shop, hidden=["chart"]) == {"v": 1, "hidden": ["chart"], "snooze": {}}
    await change(shop, period="30d", snooze={"urgent": away})
    got = await change(shop, snooze={"lowstock": {"never": True}})
    want = {"v": 1, "hidden": ["chart"], "period": "30d", "snooze": {"urgent": away, "lowstock": {"never": True}}}
    assert got == want == (await shop.get(URL))["value"]
    got = await change(shop, hidden=[], period=None, snooze={"urgent": None, "never_was": None})
    assert got == {"v": 1, "hidden": [], "snooze": {"lowstock": {"never": True}}}
    hand, _ = await shop.person()
    assert (await shop.get(URL, hand))["value"] == {}


async def test_a_line_that_is_over_is_cleared_away(shop):
    await shop.client.put(URL, headers=shop.owner, json={"value": {"v": 1, "snooze": {
        "urgent": {"until": "2026-06-10T18:59:00Z", "count": 1}}}})
    assert await change(shop, tab="team") == {"v": 1, "tab": "team", "snooze": {}}


async def test_anything_else_is_refused(shop):
    for bad in ({"note": 1}, {"hidden": ["a", "a"]}, {"hidden": "chart"}, {"tab": "money"}, {"snooze": {"urgent": {}}},
                {"snooze": {"urgent": {"until": "soon"}}}, {"snooze": {"urgent": {"until": "2028-01-01T00:00:00Z"}}},
                {"snooze": ["urgent"]}):
        await change(shop, 422, **bad)
    assert (await shop.get(URL))["value"] == {}
    assert (await shop.client.patch("/api/prefs/listview:orders", headers=shop.owner, json={})).status_code == 404


@pytest.mark.parametrize("tz,now,until", [
    ("America/Los_Angeles", datetime(2026, 6, 10, 19), "2026-06-11T13:00:00Z"),       # noon: 06:00 the next day
    ("America/Los_Angeles", datetime(2026, 6, 11, 6, 59), "2026-06-11T13:00:00Z"),    # a minute to midnight
    ("Asia/Tokyo", datetime(2026, 6, 10, 19), "2026-06-11T21:00:00Z"),                # 04:00 on the 11th there
    ("America/Los_Angeles", datetime(2026, 10, 31, 19), "2026-11-01T14:00:00Z")])     # the clocks change that night
async def test_tomorrow_ends_at_six_on_the_shops_clock(shop, monkeypatch, tz, now, until):
    from backend.models import Organisation
    (await shop.db.get(Organisation, shop.org_id)).timezone = tz
    await shop.db.commit()
    freeze(monkeypatch, now)
    line = {"urgent": {"until": "tomorrow", "count": 2}}
    want = {"urgent": {"until": until, "count": 2}}
    assert (await change(shop, snooze=line))["snooze"] == want
    r = await shop.client.put(URL, headers=shop.owner, json={"value": {"v": 1, "snooze": line}})
    assert r.status_code == 200 and (await shop.get(URL))["value"]["snooze"] == want


async def test_changes_that_arrive_together_are_all_kept(shop):
    """Each in its own connection, the first save of this person included."""
    keys = ["urgent", "overdue", "unpaid", "lowstock", "ready", "messages"]
    await asyncio.gather(*[change(shop, snooze={k: {"never": True}}) for k in keys], change(shop, tab="team"))
    got = (await shop.get(URL))["value"]
    assert set(got["snooze"]) == set(keys) and got["tab"] == "team"


@pytest.mark.parametrize("field", ["hidden", "shown", "order"])
async def test_null_puts_a_list_back_to_the_default(shop, field):
    await change(shop, tab="team", **{field: ["chart"]})
    assert await change(shop, **{field: None}) == {"v": 1, "tab": "team", "snooze": {}}
