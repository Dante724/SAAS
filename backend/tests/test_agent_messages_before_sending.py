"""What a payment reminder or a quote follow-up is checked for when it is about to go out, and who may
send it. Nothing here sends anything: run_due's own sender is replaced."""
import json
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.models import Client, EventFeedItem, Invoice, NotificationLog, Order, Organisation
from backend.services import notification_rules as rules
from backend.services import sense_agents
from backend.tests.home_shop import NOW, Shop, freeze

DAY, HOUR = timedelta(days=1), timedelta(hours=1)


@pytest_asyncio.fixture
async def shop(client, tenant, db, monkeypatch):
    from backend.config import settings
    freeze(monkeypatch)
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 0)
    s = await Shop(client, db, tenant).open()
    s.sent = []

    async def deliver(_db, _org, channel, *, recipient, subject, body, headers=None):
        s.sent.append((recipient, body))
        return {"status": "sent"}
    monkeypatch.setattr(rules, "_send", deliver)
    r = await client.put("/api/sense/settings", headers=tenant, json={"agents": {
        k: {"on": True, "auto_send": True, "channel": "email", "wait_days": 2} for k in ("collections", "quote_followup")}})
    assert r.status_code == 200, r.text
    return s


async def _person(shop, name):
    cid = await shop.customer(name)
    (await shop.db.get(Client, cid)).email = f"{name.lower()}@home.test"
    await shop.db.commit()
    return cid


async def _write(shop, now=NOW) -> int:
    return await sense_agents.run_agents(shop.db, shop.org_id, now=now)


async def _go(shop, now=NOW + HOUR) -> list:
    """Send what is due; the reasons of what was stopped."""
    await rules.run_due(shop.db, org_id=shop.org_id, now=now)
    shop.db.expire_all()
    return list((await shop.db.execute(select(NotificationLog.error).where(
        NotificationLog.org_id == shop.org_id, NotificationLog.trigger_event.like("agent.%"),
        NotificationLog.status == "skipped"))).scalars())


async def _set(shop, model, id_, **values):
    row = await shop.db.get(model, id_)
    for k, v in values.items():
        setattr(row, k, v)
    await shop.db.commit()


@pytest.mark.parametrize("name", ["Fix It", "Care for Phones", "Call for $5 is now due. Ltd"])
async def test_a_shops_name_never_stops_its_reminders(shop, name):
    await _set(shop, Organisation, shop.org_id, name=name)
    await shop.invoice(client_id=await _person(shop, "Cy"), total=100, due=NOW - 5 * DAY)
    assert await _write(shop) == 1
    assert await _go(shop) == [] and len(shop.sent) == 1 and "for $100 is now due." in shop.sent[0][1]


async def test_a_changed_amount_is_written_again_and_costs_no_try(shop):
    inv = await shop.invoice(client_id=await _person(shop, "Cy"), total=100, due=NOW - 5 * DAY)
    for paid in (10, 20, 30):                   # more often than a customer may be reminded
        assert await _write(shop) == 1
        await _set(shop, Invoice, inv, amount_paid=paid)
        assert set(await _go(shop)) == {sense_agents.AMOUNT_CHANGED}
    assert shop.sent == [] and await _write(shop) == 1
    await _go(shop)
    assert [to for to, _ in shop.sent] == ["cy@home.test"] and "for $70 is now due." in shop.sent[0][1]
    assert await _write(shop, NOW + 2 * HOUR) == 0             # a sent one does count


async def test_a_reminder_goes_to_who_pays_now(shop):
    cy, dad = await _person(shop, "Cy"), await _person(shop, "Dad")
    inv = await shop.invoice(client_id=cy, total=100, due=NOW - 5 * DAY)
    await _write(shop)
    await _set(shop, Invoice, inv, payer_client_id=dad)
    assert await _go(shop) == [sense_agents.PAYER_CHANGED] and shop.sent == []
    assert await _write(shop) == 1
    await _go(shop)
    assert [to for to, _ in shop.sent] == ["dad@home.test"]


async def test_a_reminder_stops_when_the_day_to_pay_moved_later(shop):
    inv = await shop.invoice(client_id=await _person(shop, "Cy"), total=100, due=NOW - 5 * DAY)
    await _write(shop)
    await _set(shop, Invoice, inv, due_at=NOW + 5 * DAY)
    assert await _go(shop) == [sense_agents.NOT_DUE_YET] and shop.sent == []


async def _quote(shop, client_id, **kw):
    return await shop.job(status="est_sent", is_estimate=True, client_id=client_id, created_at=NOW - 5 * DAY, **kw)


async def test_a_quote_follow_up_goes_to_who_it_is_for_now(shop):
    cy, dad = await _person(shop, "Cy"), await _person(shop, "Dad")
    o = await _quote(shop, cy)
    assert await _write(shop) == 1
    await _set(shop, Order, o, client_id=dad)
    await shop.add(EventFeedItem(org_id=shop.org_id, entity_type="order", entity_id=o, item_type="customer",
                                 media_name=f"{cy}>{dad}", created_at=NOW + HOUR / 2))
    assert await _go(shop) == [sense_agents.PAYER_CHANGED] and shop.sent == []
    assert await _write(shop) == 1
    await _go(shop)
    assert [to for to, _ in shop.sent] == ["dad@home.test"]


@pytest.mark.parametrize("how", ["message", "status"])
async def test_a_quote_sent_again_is_left_alone_for_the_waiting_time(shop, how):
    cy = await _person(shop, "Cy")
    o = await _quote(shop, cy)
    assert await _write(shop) == 1
    if how == "message":
        await shop.add(NotificationLog(org_id=shop.org_id, scope="client", channel="email", order_id=o, client_id=cy,
                                       trigger_event="estimate_sent", body="x", status="sent", created_at=NOW + HOUR / 2))
    else:
        await _set(shop, Order, o, status_entered_at=NOW + HOUR / 2)
    assert await _go(shop) == [sense_agents.SENT_AGAIN] and shop.sent == []
    assert await _write(shop, NOW + DAY) == 0                  # still within the two days
    assert await _write(shop, NOW + 3 * DAY) == 1


async def test_a_role_of_some_branches_has_only_their_drafts(shop):
    b2 = await shop.branch("B2")
    here, there = [await shop.finished(at=at) for at in (b2, shop.main)]
    ids = {}
    for name, oid in (("here", here), ("there", there), ("nowhere", None)):
        ids[name] = await shop.add(NotificationLog(
            org_id=shop.org_id, scope="client", channel="sms", status="draft", body=name, order_id=oid,
            created_at=datetime.utcnow(),          # approving goes by the real clock: written just now
            trigger_event=f"agent.collections:{name}"))
    H, _ = await shop.person(location_scope="selected", location_ids=json.dumps([b2]),
                             permissions={"can_approve_agent_sends": True})

    async def seen(who):
        got = await shop.get("/api/sense/agents/drafts", who)
        rows = {x["body"] for x in got["items"]}
        assert got["total"] == len(rows)
        assert (await shop.get("/api/home/overview", who))["drafts_count"] == len(rows)
        return rows
    assert await seen(H) == {"here"} and await seen(shop.owner) == {"here", "there", "nowhere"}
    for what, done in (("discard", "discarded"), ("approve", "approved")):
        r = await shop.client.post(f"/api/sense/agents/drafts/{what}", headers=H,
                                   json={"ids": [ids["there"], ids["nowhere"]]})
        assert r.status_code == 200 and (r.json()[done], r.json()["not_allowed"], r.json()["failed"]) == (0, 2, 0)
    assert await seen(shop.owner) == {"here", "there", "nowhere"}
    r = await shop.client.post("/api/sense/agents/drafts/approve", headers=H, json={"ids": list(ids.values())})
    assert (r.json()["approved"], r.json()["not_allowed"]) == (1, 2) and await seen(shop.owner) == {"there", "nowhere"}


async def test_what_became_of_each_message(shop):
    now = datetime.utcnow()
    cy, dad = await _person(shop, "Cy"), await _person(shop, "Dad")

    async def draft(who, status="draft", at=now, to="a@home.test", event="agent.win_back:x"):
        return await shop.add(NotificationLog(org_id=shop.org_id, scope="client", channel="email", status=status, body="x",
                                              client_id=who, recipient=to, created_at=at, trigger_event=event))
    ids = [await draft(cy), await draft(cy), await draft(dad), await draft(None, to="z@home.test"),
           await draft(dad, at=now - 8 * DAY)]
    sent, other = await draft(cy, "sent"), await draft(cy, event="order_ready")
    got = await shop.get("/api/sense/agents/drafts")
    assert (got["total"], got["people"]) == (5, 3)
    assert [x["customer_id"] for x in got["items"]] == [dad, cy, cy, dad, None]
    r = await shop.client.post("/api/sense/agents/drafts/discard", headers=shop.owner, json={"ids": [ids[0], sent]})
    assert r.json() == {"discarded": 1, "failed": 1, "expired": 0, "not_allowed": 0}
    r = (await shop.client.post("/api/sense/agents/drafts/approve", headers=shop.owner,
                                json={"ids": [*ids, sent, other, "gone", ids[1]]})).json()
    assert r.pop("send_at").endswith("Z")
    assert r == {"approved": 3, "sent": 3, "failed": 4, "expired": 1, "not_allowed": 0}
    assert (await shop.get("/api/sense/agents/drafts"))["total"] == 0


async def test_the_real_number_waiting_past_the_lists_end(shop):
    cy = await _person(shop, "Cy")
    await shop.add(*[NotificationLog(org_id=shop.org_id, scope="client", channel="email", status="draft", body="x",
                                     client_id=cy, recipient="a", trigger_event=f"agent.win_back:{i}") for i in range(203)])
    got = await shop.get("/api/sense/agents/drafts")
    assert (len(got["items"]), got["total"], got["people"]) == (200, 203, 1)
