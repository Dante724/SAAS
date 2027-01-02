"""How well the work went, worked out by hand: on time, fixed the first time, what held the late jobs up
and how long a repair takes (services/home_quality)."""
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from backend.models import Device, Order, OrderItem, OrderStatus, TimeEntry
from backend.services.home_quality import usual_range
from backend.tests.home_shop import NOW, Shop, freeze

DAY, HOUR = timedelta(days=1), timedelta(hours=1)


def wall(at):
    """A due time is on the branch's own clock: Los Angeles in June."""
    return at - 7 * HOUR


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    return await Shop(client, db, tenant).open()


async def rings(shop, q="period=7d", H=None):
    return (await shop.get(f"/api/home/overview?{q}", H))["performance"]


async def item(shop):
    return await shop.add(Device(org_id=shop.org_id, client_id=await shop.customer(), brand="Acer", model="One"))


async def test_on_time_by_hand(shop):
    due = NOW - 2 * DAY
    await shop.finished(due - HOUR, due_at=wall(due))                                  # in time
    await shop.finished(due + HOUR, due_at=wall(due))                                  # late
    a = await shop.finished(due + 1.9 * DAY, due_at=wall(due), status="delivered")     # ready in time, collected late
    await shop.moves(a, (due - 3 * HOUR, "in_repair", "ready"), (due + 1.9 * DAY, "ready", "delivered"))
    b = await shop.finished(due + HOUR, due_at=wall(due))       # ready in time, then worked on again past the due time
    await shop.moves(b, (due - 3 * HOUR, "in_repair", "ready"), (due - 2 * HOUR, "ready", "in_repair"),
                     (due + HOUR, "in_repair", "done"))
    await shop.finished(due + DAY)                                                     # no due time: not counted
    await shop.finished(due + DAY, due_at=wall(due), status="dropped")                 # dropped: not finished
    await shop.finished(NOW - 9 * DAY, due_at=wall(NOW - 8 * DAY), created_at=NOW - 12 * DAY)
    assert (await rings(shop))["on_time"] == {"value": 50.0, "previous": 100.0, "done": 2, "counted": 4}


async def test_on_time_goes_by_the_branchs_clock(shop):
    b = await shop.branch("London", "Europe/London")
    done = NOW - DAY
    await shop.finished(done, at=b, due_at=done + HOUR / 2)      # 20:00 there, due 19:30
    await shop.finished(done, due_at=done - 6 * HOUR)            # 12:00 here, due 13:00
    assert (await rings(shop))["on_time"]["done"] == 1
    assert (await rings(shop, f"period=7d&location_id={b}"))["on_time"]["value"] == 0


async def test_nothing_to_measure_is_null(shop):
    got = await rings(shop)
    assert got["target"] is None
    for key in ("on_time", "hours_billed", "estimates", "first_time"):
        assert got[key]["value"] is None and got[key]["previous"] is None, key
    team = await shop.get("/api/home/team?period=7d")
    assert team["repair_time"] is None and team["held_up"] is None
    assert team["sentence"] == {"most_finished": None, "came_back": None}


async def test_fixed_the_first_time_by_hand(shop):
    async def job(back=None, closed=NOW - 4 * DAY, **kw):
        """A finished job with an item, and `back` after it closed the same item for the same problem."""
        thing = await item(shop)
        one = await shop.finished(closed, created_at=closed - DAY, device_id=thing, **kw)
        if back:
            await shop.job(device_id=thing, created_at=closed + back)      # every job here says "x"
        return one, thing
    await job()
    await job(back=2 * DAY)                                                     # came back
    two, thing = await job()
    await shop.add(OrderItem(org_id=shop.org_id, order_id=two, asset_id=thing))
    other = await shop.job(created_at=NOW - DAY)
    await shop.add(OrderItem(org_id=shop.org_id, order_id=other, asset_id=thing, complaint="X."))  # as one of several
    three, _ = await job()
    await shop.job(created_at=NOW - DAY, continued_from_order_id=three)                # came back, another item
    four, thing = await job()
    await shop.job(created_at=NOW - DAY, device_id=thing, split_from_order_id=four)    # split off: not back
    five, thing = await job()
    await shop.job(created_at=NOW - DAY, device_id=thing, is_estimate=True)            # only an estimate
    await shop.job(created_at=NOW - DAY, device_id=thing, archived=True)               # deleted
    await shop.finished(NOW - 4 * DAY)                                                 # no item: can't be followed
    await job(back=2 * DAY, status="dropped")                                          # not finished
    # reopened two days later and closed again; and one reopened by a slip, minutes later
    six, _ = await job(closed=NOW - DAY)
    await shop.moves(six, (NOW - 4 * DAY, "ready", "done"), (NOW - 2 * DAY, "done", "in_repair"),
                     (NOW - DAY, "in_repair", "done"))
    seven, _ = await job(closed=NOW - DAY)
    await shop.moves(seven, (NOW - DAY - HOUR, "ready", "done"), (NOW - DAY - HOUR / 2, "done", "ready"),
                     (NOW - DAY, "ready", "done"))
    # the week before: one came back within the days this week's have had, one only after that
    await job(back=3 * DAY, closed=NOW - 11 * DAY)
    await job(back=9 * DAY, closed=NOW - 11 * DAY)
    got = (await rings(shop))["first_time"]
    assert got == {"value": 50.0, "previous": 50.0, "came_back": 4, "previous_came_back": 1, "finished": 8,
                   "watching": 4}


async def test_the_same_item_for_something_else_is_not_a_come_back(shop):
    """Each pair: the first job's problem and services, the second's, and whether it came back."""
    pairs = [
        ("No sound", ["Speaker"], "Cracked glass", ["Screen"], False),
        ("No sound", ["Speaker"], "Still quiet", ["Speaker"], True),                        # the same service
        ("No sound", ["Speaker", "Cleaning"], "Dirty", ["Battery", " cleaning "], True),    # one of them is enough
        ("No sound", ["Speaker"], " no  SOUND!", [], True),                                 # the same problem
        ("No sound", ["Speaker"], "No sound from the left", [], False),                     # alike is a guess
        ("Booked appointment", [], "Booked appointment", [], False),                        # written by Tekly
        (None, [], None, [], False),
    ]
    want = 0
    for problem, done, again, then, back in pairs:
        thing, want = await item(shop), want + back
        first = await shop.finished(NOW - 3 * DAY, device_id=thing, created_at=NOW - 5 * DAY, complaint=problem)
        second = await shop.job(device_id=thing, created_at=NOW - DAY, complaint=again)
        for job, names in ((first, done), (second, then)):
            for name in names:
                await shop.line(job, name, 10)
        await shop.line(first, "Glue", 1, part=True)                                        # a part is not a service
        await shop.line(second, "Glue", 1, part=True)
        got = (await rings(shop))["first_time"]
        assert got["came_back"] == want, (problem, again)
    assert got["finished"] == len(pairs)


async def test_a_job_with_several_items_is_compared_item_by_item(shop):
    phone, tablet = await item(shop), await item(shop)
    first = await shop.finished(NOW - 3 * DAY, device_id=phone, created_at=NOW - 5 * DAY, complaint="Two things")
    a = await shop.add(OrderItem(org_id=shop.org_id, order_id=first, asset_id=phone))
    b = await shop.add(OrderItem(org_id=shop.org_id, order_id=first, asset_id=tablet, complaint="Won't charge"))
    await shop.line(first, "Screen", 10, order_item_id=a)
    await shop.line(first, "Port", 10, order_item_id=b)
    one = await shop.job(device_id=tablet, created_at=NOW - DAY, complaint="Cracked")
    await shop.line(one, "Screen", 10)               # the screen was done on the phone, not on the tablet
    assert (await rings(shop))["first_time"]["came_back"] == 0
    await shop.job(device_id=tablet, created_at=NOW - DAY, complaint="won't charge")
    assert (await rings(shop))["first_time"]["came_back"] == 1


@pytest.mark.parametrize("how", ["by hand", "by something else"])
async def test_a_reopened_job_counts_for_who_did_it_first(shop, how):
    """Ana finished it, it was reopened two days later and Ben put it right: it came back to Ana."""
    role = {"permissions": {"can_view_reports": True, "display_in_assignees": True}}
    (ana_h, ana), (ben_h, ben) = await shop.person(name="Ana", **role), await shop.person(name="Ben", **role)
    o = await shop.job(status="in_repair", assigned_to_id=ana, created_at=NOW - 6 * DAY)
    if how == "by hand":
        r = await shop.client.patch(f"/api/orders/{o}/assign", json={"assigned_to_id": ben}, headers=shop.owner)
        assert r.status_code == 200, r.text
    else:
        (await shop.db.get(Order, o)).assigned_to_id = ben
        await shop.db.commit()
    await shop.db.execute(update(Order).where(Order.id == o).values(
        status="done", closed_at=NOW - HOUR).execution_options(skip_activity=True))
    await shop.moves(o, (NOW - 4 * DAY, "ready", "done"), (NOW - 2 * DAY, "done", "in_repair"),
                     (NOW - HOUR, "in_repair", "done"))
    team = {p["name"]: (p["finished"], p["came_back"]) for p in (await shop.get("/api/home/team?period=7d"))["people"]}
    assert team == {"Ana": (0, 1), "Ben": (1, 0)}
    for H, (finished, back) in ((ana_h, team["Ana"]), (ben_h, team["Ben"])):
        mine = await shop.get("/api/home/mine?period=7d", H)
        assert (mine["finished"]["value"], mine["came_back"]["value"]) == (finished, back)
    from backend.services import sense
    card = {r["name"]: r["comebacks"] for r in (await sense.watchdog(shop.db, shop.org_id))["scorecard"]}
    assert (card["Ana"], card["Ben"]) == (1, 0)


async def test_a_come_back_after_a_month_is_a_new_job(shop):
    thing = await item(shop)
    await shop.finished(NOW - 38 * DAY, created_at=NOW - 40 * DAY, device_id=thing)
    await shop.job(device_id=thing, created_at=NOW - 7 * DAY)
    got = (await rings(shop, "period=custom&from=2026-05-01&to=2026-05-10"))["first_time"]
    assert got["value"] == 100 and got["watching"] == 0


async def test_team_mine_and_watchdog_count_the_same_come_backs(shop):
    hand, ana = await shop.person(name="Ana", permissions={"can_view_reports": True})
    for _ in range(2):
        thing = await item(shop)
        await shop.finished(NOW - 3 * DAY, assigned_to_id=ana, device_id=thing, created_at=NOW - 5 * DAY)
        await shop.job(device_id=thing, created_at=NOW - DAY)
    team = await shop.get("/api/home/team?period=30d")
    assert [(p["name"], p["finished"], p["came_back"]) for p in team["people"]] == [("Ana", 2, 2)]
    assert team["sentence"]["came_back"] == {"id": ana, "name": "Ana", "count": 2}
    mine = await shop.get("/api/home/mine?period=30d", hand)
    assert mine["came_back"]["value"] == 2 and mine["finished"]["value"] == 2
    from backend.services import sense
    card = (await sense.watchdog(shop.db, shop.org_id))["scorecard"]
    assert next(r for r in card if r["name"] == "Ana")["comebacks"] == 2


async def test_what_held_the_late_jobs_up_by_hand(shop):
    await shop.add(OrderStatus(org_id=shop.org_id, key="wait_ok", name="Needs a yes", status_group="pending",
                               record_type="work_order", sort_order=90))
    end, t = NOW - DAY, NOW - 11 * DAY

    async def late(*steps, **kw):
        o = await shop.finished(end, due_at=wall(end - DAY), created_at=t, **kw)
        if steps:
            await shop.moves(o, *steps)
        return o
    made = (t, None, "new")
    await late(made, (t + 6 * DAY, "new", "in_repair"), (end, "in_repair", "done"))             # 6 days untouched
    await late(made, (t + DAY, "new", "in_repair"), (end, "in_repair", "done"))                 # 9 worked on
    await late(made, (t + DAY, "new", "waiting_parts"), (t + 5 * DAY, "waiting_parts", "in_repair"),
               (t + 8 * DAY, "in_repair", "waiting_parts"), (end, "waiting_parts", "done"))     # 6 of 10, in two goes
    await late(made, (t + 2 * DAY, "new", "wait_ok"), (t + 9 * DAY, "wait_ok", "in_repair"), (end, "in_repair", "done"))
    await late()                                                                                # no history at all
    await late(made, (t + DAY, "new", "in_repair"), (t + 9.5 * DAY, "waiting_parts", "done"))     # a step missing
    # an estimate that became a job 2 days before the end: only the job's own time counts
    await late((t, None, "est_draft"), (end - 2 * DAY, None, "new"), (end - HOUR, "new", "in_repair"),
               (end, "in_repair", "done"))
    await late(status="dropped")
    await shop.finished(end, due_at=wall(end + DAY), created_at=t)                              # in time
    await shop.finished(end, created_at=t)                                                      # no due time
    got = (await shop.get("/api/home/team?period=7d"))["held_up"]
    parts = await shop.get("/api/statuses")
    parts = next(s["name"] for s in (parts["items"] if isinstance(parts, dict) else parts) if s["key"] == "waiting_parts")
    assert got["late_jobs"] == 7 == sum(r["jobs"] for r in got["reasons"])
    assert {r["key"]: (r["label"], r["jobs"]) for r in got["reasons"]} == {
        "new": ("Waiting to start", 2), "in_progress": ("Being worked on", 1), "status:waiting_parts": (parts, 1),
        "status:wait_ok": ("Needs a yes", 1), "other": ("Other", 2)}
    assert got["reasons"][-1]["key"] == "other"
    ring = (await rings(shop))["on_time"]
    assert ring["counted"] - ring["done"] == 7


async def test_a_stage_the_shop_renamed_is_held_up_under_its_own_name(shop):
    """Waiting statuses always were; a shop that renames the others reads its own words there too."""
    st = {s.key: s for s in (await shop.db.execute(select(OrderStatus).where(
        OrderStatus.org_id == shop.org_id, OrderStatus.record_type == "work_order"))).scalars()}
    st["new"].name, st["in_repair"].name = "Eingang", "In Arbeit"
    await shop.db.commit()
    end, t = NOW - DAY, NOW - 11 * DAY
    for first, second in ((6, "in_repair"), (1, "in_repair"), (1, "diagnosed")):
        o = await shop.finished(end, due_at=wall(end - DAY), created_at=t)
        await shop.moves(o, (t, None, "new"), (t + first * DAY, "new", second), (end, second, "done"))
    got = (await shop.get("/api/home/team?period=7d"))["held_up"]["reasons"]
    assert {(r["key"], r["label"], r["jobs"]) for r in got} == {
        ("status:new", "Eingang", 1), ("status:in_repair", "In Arbeit", 1), ("in_progress", "Being worked on", 1)}


def test_the_usual_range_needs_history_and_shrugs_off_odd_days():
    days = {date(2026, 1, 1) + timedelta(days=i): [2.0 + (i % 3), 2.0 + (i % 3)] for i in range(24)}
    usual = usual_range(days)
    assert usual == {"from": 0.0, "to": 7.0}                # quartiles 2 and 4: 2 - 3 (not below 0) to 4 + 3
    days[date(2026, 3, 1)] = [400.0]
    assert usual_range(days) == usual
    assert usual_range(dict(list(days.items())[:19])) is None
    assert usual_range({d: v[:1] for d, v in days.items()}) is None         # 25 days, but too few jobs
    steady = {date(2026, 1, 1) + timedelta(days=i): [3.0, 3.0] for i in range(20)}
    assert usual_range(steady) == {"from": 2.5, "to": 3.5}


async def test_repair_time_by_hand(shop):
    for i in range(10, 35):
        for _ in range(2):
            await shop.finished(NOW - i * DAY, created_at=NOW - (i + 2) * DAY)
    for took in (1, 2, 9):
        await shop.finished(NOW - DAY, created_at=NOW - (1 + took) * DAY)
    await shop.finished(NOW - 2 * DAY, created_at=NOW - 12 * DAY)
    await shop.finished(NOW - 2 * DAY, created_at=NOW - 99 * DAY, status="dropped")
    got = (await shop.get("/api/home/team?period=7d"))["repair_time"]
    assert got["usual"] == {"from": 1.5, "to": 2.5}
    assert got["points"] == [{"date": "2026-06-08", "days": 10.0, "jobs": 1}, {"date": "2026-06-09", "days": 2.0, "jobs": 3}]
    assert got["unusual"] == [{"date": "2026-06-08", "days": 10.0, "jobs": 1}]
    assert (got["average_days"], got["previous_days"]) == (5.5, 2.0)
    assert got["history"] == {"days": 25, "jobs": 50, "needed_days": 20, "needed_jobs": 30}


async def test_hours_equal_the_utilization_report_and_keep_to_the_right(shop):
    b = await shop.branch("B")
    plain, ana = await shop.person(name="Ana", permissions={"can_view_reports": True})
    job_b = await shop.job(at=b)

    async def clocked(who, hours, billable, when=NOW - DAY, **kw):
        await shop.add(TimeEntry(**{"org_id": shop.org_id, "employee_id": who, "started_at": when, "state": "stopped",
                                    "ended_at": when + hours * HOUR, "duration_sec": int(hours * 3600),
                                    "billable": billable, **kw}))
    await clocked(ana, 3, True)
    await clocked(ana, 1, False, order_id=job_b)
    await clocked(shop.owner_id, 4, False, location_id=shop.main)
    await clocked(ana, 50, True, state="void")
    await clocked(ana, 2, True, when=NOW - 8 * DAY)
    got = (await rings(shop))["hours_billed"]
    assert got == {"value": 37.5, "previous": 100.0, "billed": 3, "clocked": 8}
    rep = await shop.get("/api/reports/run/labor_utilization?date_from=2026-06-04&date_to=2026-06-10")
    team = {p["name"]: p for p in (await shop.get("/api/home/team?period=7d"))["people"]}
    assert {r[0]: (r[1], r[2]) for r in rep["rows"]} == {
        n: (p["clocked_hours"], p["billed_hours"]) for n, p in team.items()}
    assert (await rings(shop, f"period=7d&location_id={b}"))["hours_billed"]["clocked"] == 1
    # without the payroll right: nobody else's hours, always their own
    assert "hours_billed" not in await rings(shop, H=plain)
    team = {p["id"]: p for p in (await shop.get("/api/home/team?period=7d", plain))["people"]}
    assert team[ana]["clocked_hours"] == 4 and shop.owner_id not in team
    mine = await shop.get("/api/home/mine?period=7d", plain)
    assert mine["hours_billed"] == {"value": 75.0, "previous": 100.0, "billed": 3, "clocked": 4}


@pytest.mark.parametrize("n", [1, 2])
async def test_each_job_keeps_its_own_history(shop, n):
    due = NOW - 2 * DAY
    for late in (False, True)[:n]:
        o = await shop.finished(NOW - DAY, due_at=wall(due))
        await shop.moves(o, ((due + HOUR) if late else (due - HOUR), "in_repair", "ready"))
    assert (await rings(shop))["on_time"]["done"] == 1
    assert (await shop.db.get(Order, o)).closed_at == NOW - DAY


@pytest.mark.parametrize("others,counts", [(20, False), (10, True)])
async def test_a_line_most_jobs_carry_says_nothing_about_the_fault(shop, others, counts):
    """A check-up on every job isn't what was repaired. Told from 20 jobs; the same problem, or the same
    service beside it, still counts."""
    for _ in range(others):
        await shop.line(await shop.job(), "Diagnostics", 10)

    async def pair(first, second):
        item = await shop.add(Device(org_id=shop.org_id, model="Phone"))
        ids = []
        for when, (problem, lines) in ((NOW - 6 * DAY, first), (NOW - 2 * DAY, second)):
            done = {"closed_at": when + DAY, "status": "done"} if lines is first[1] else {}
            ids.append(await shop.job(created_at=when, device_id=item, complaint=problem, **done))
            for name in lines:
                await shop.line(ids[-1], name, 20)
        return ids[0]
    check, screen, port = "Diagnostics", "Screen", "Port"
    await pair(("cracked", [check, screen]), ("water", [check, port]))
    ring = (await rings(shop))["first_time"]
    assert (ring["came_back"], ring["finished"]) == (int(counts), 1)
    await pair(("bent", [check, screen]), ("dark", [check, screen]))     # the same service
    await pair(("no sound", [check]), ("No sound.", [check]))            # the same problem
    assert (await rings(shop))["first_time"]["came_back"] == 2 + counts
