"""The counter when an answer gets lost, across branches, and money given back again: the server's part."""
import asyncio
import json

import pytest
from sqlalchemy import func, select, text, update

from backend.tests import secfix_c_helpers as C
from backend.tests.test_sales_till import SELL, branch, give_back, key, line, ok, sell


async def sent(client, H, k):
    return ok(await client.post(f"/api/sales/sent/{k['Idempotency-Key']}", headers=H))


async def currency(db, org, code, sym):
    from backend.models import Organisation
    await db.execute(update(Organisation).where(Organisation.id == org).values(currency_code=code, currency=sym))
    await db.commit()


async def gift(client, H, value):
    cid = ok(await client.post("/api/clients", json={"name": "G"}, headers=H))["id"]
    g = ok(await client.post("/api/giftcards", json={"value": value, "client_id": cid}, headers=H))
    return g["code"], g["id"]


async def line_id(client, H, sid):
    return ok(await client.get(f"/api/sales/{sid}", headers=H))["lines"][0]["id"]


async def limited(db, org, where: dict, **perms):
    from backend.models import Role
    rid = await C.role(db, org, **{**SELL, **perms})
    await db.execute(update(Role).where(Role.id == rid).values(**where))
    await db.commit()
    return rid


# ── a lost answer ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_sale_the_till_was_told_was_not_made_never_arrives_late(client, db):
    H, org, loc = await C.shop(client)
    pid, acc = await C.product(client, H, loc), await C.account(client, H, "Till")
    k, body = key(), {"lines": [line(pid)], "account_id": acc}
    assert (await sent(client, H, k))["state"] == "none"
    late = await client.post("/api/sales", json=body, headers={**H, **k})
    assert late.status_code == 409, late.text
    assert await C.sales_count(db, org) == 0 and await C.balance(client, H, acc) == 0
    assert (await sent(client, H, k))["state"] == "none"
    ok(await client.post("/api/sales", json=body, headers={**H, **key()}))
    assert await C.sales_count(db, org) == 1


@pytest.mark.asyncio
async def test_the_question_and_the_sale_at_once_agree(client, db):
    H, org, loc = await C.shop(client)
    pid, acc = await C.product(client, H, loc, qty=50), await C.account(client, H, "Till")
    made = 0
    for _ in range(6):
        k = key()
        a, r = await asyncio.gather(client.post(f"/api/sales/sent/{k['Idempotency-Key']}", headers=H),
                                    client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc}, headers={**H, **k}))
        made += r.status_code == 201
        if ok(a)["state"] == "none":
            assert r.status_code == 409, r.text
        assert (await sent(client, H, k))["state"] == ("done" if r.status_code == 201 else "none")
    assert await C.sales_count(db, org) == made


@pytest.mark.asyncio
async def test_a_request_still_running_after_two_minutes_is_settled(client, db, monkeypatch):
    """The till asks while the first request hangs: young, it is "running"; old, it is given up, and
    when the server gets on with it after all, it can't save the sale."""
    from datetime import timedelta

    from backend.models import IdempotencyRecord
    from backend.routers import sales
    H, org, loc = await C.shop(client)
    pid, acc = await C.product(client, H, loc), await C.account(client, H, "Till")
    go, inside, real = asyncio.Event(), asyncio.Event(), sales._check_sold

    async def slow(*a):
        inside.set()
        await go.wait()
        return await real(*a)
    monkeypatch.setattr(sales, "_check_sold", slow)
    k = key()
    first = asyncio.create_task(client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc}, headers={**H, **k}))
    await inside.wait()
    assert (await sent(client, H, k))["state"] == "running"
    asked = (await db.execute(select(IdempotencyRecord.created_at).where(
        IdempotencyRecord.key == k["Idempotency-Key"]))).scalar_one()      # on the database's own clock
    await db.execute(update(IdempotencyRecord).where(IdempotencyRecord.key == k["Idempotency-Key"])
                     .values(created_at=asked - timedelta(minutes=5)))
    await db.commit()
    assert (await sent(client, H, k))["state"] == "none"
    go.set()
    assert (await first).status_code == 409
    assert await C.sales_count(db, org) == 0 and await C.on_hand(db, pid, loc) == 10
    assert await C.balance(client, H, acc) == 0


@pytest.mark.asyncio
async def test_a_sale_deleted_since_says_so(client, db):
    H, org, loc = await C.shop(client)
    pid, acc = await C.product(client, H, loc), await C.account(client, H, "Till")
    k = key()
    made = ok(await client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc}, headers={**H, **k}))
    assert (await sent(client, H, k))["deleted"] is False
    ok(await client.delete(f"/api/sales/{made['id']}", headers=H))
    got = await sent(client, H, k)
    assert got["state"] == "done" and got["deleted"] is True and got["sale"]["id"] == made["id"]


@pytest.mark.asyncio
async def test_somebody_elses_sale_is_said_to_be_that_and_stays_findable(client, db):
    H, org, loc = await C.shop(client)
    pid, acc = await C.product(client, H, loc), await C.account(client, H, "Till")
    rid = await C.role(db, org, **SELL)
    A, _ = await C.staff(client, H, rid, location_id=loc)
    B, _ = await C.staff(client, H, rid, location_id=loc)
    k, body = key(), {"lines": [line(pid)], "account_id": acc}
    made = ok(await client.post("/api/sales", json=body, headers={**A, **k}))
    for who in (B, H):
        assert await sent(client, who, k) == {"state": "other"}            # and nothing about the sale
    got = await sent(client, A, k)
    assert got["state"] == "done" and got["sale"]["id"] == made["id"]
    ok(await client.post("/api/sales", json=body, headers={**B, **key()}))      # a sale of their own
    assert await C.sales_count(db, org) == 2


# ── branches ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_only_branches_the_person_can_sell_from_are_offered(client, db):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    rid = await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": json.dumps([loc])})
    S, _ = await C.staff(client, H, rid, location_id=loc)
    assert [b["id"] for b in ok(await client.get("/api/sales/till", headers=S))["branches"]] == [loc]
    for b in ok(await client.get("/api/sales/till", headers=H))["branches"]:
        ok(await client.get(f"/api/sales/till?location_id={b['id']}", headers=H))
    assert (await client.get(f"/api/sales/items?location_id={other}", headers=S)).status_code == 403


@pytest.mark.asyncio
async def test_a_closed_branch_sells_nothing_but_its_unpaid_sale_can_be_paid(client, db):
    from backend.models import Location
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    drawer = await C.account(client, H, "Airport drawer", location_id=other)
    pid = await C.product(client, H, other)
    waiting = await sell(client, H, None, [line(pid)], location_id=other)
    await db.execute(update(Location).where(Location.id == other).values(active=False))
    await db.commit()
    r = await client.post("/api/sales", json={"lines": [line(pid)], "location_id": other}, headers={**H, **key()})
    assert r.status_code == 409, r.text
    assert await C.sales_count(db, org) == 1
    boxes = [a["id"] for a in ok(await client.get(f"/api/sales/till?for_sale={waiting['id']}", headers=H))["accounts"]]
    assert boxes == [drawer]
    ok(await client.post(f"/api/sales/{waiting['id']}/pay", json={"account_id": drawer}, headers={**H, **key()}))


@pytest.mark.asyncio
async def test_the_home_branch_closed_sells_from_the_next_one(client, db):
    from backend.models import Location
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    S, _ = await C.staff(client, H, await C.role(db, org, **SELL), location_id=loc)
    await db.execute(update(Location).where(Location.id == loc).values(active=False))
    await db.commit()
    assert ok(await client.get("/api/sales/till", headers=S))["location"]["id"] == other


@pytest.mark.asyncio
async def test_sold_by_lists_only_sellers_of_the_persons_branches(client, db):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    A, a = await C.staff(client, H, await C.role(db, org, **SELL), name="Ann", location_id=loc)
    B, b = await C.staff(client, H, await C.role(db, org, **SELL), name="Ben", location_id=other)
    service = [{"kind": "custom", "description": "x", "qty": 1, "unit_price": 5}]
    for who in (A, B):
        ok(await client.post("/api/sales", json={"lines": service}, headers={**who, **key()}))
    rid = await limited(db, org, {"location_scope": "selected", "location_ids": json.dumps([loc])})
    S, _ = await C.staff(client, H, rid, location_id=loc)
    assert [x["id"] for x in ok(await client.get("/api/sales", headers=S))["sellers"]] == [a]
    assert {x["id"] for x in ok(await client.get("/api/sales", headers=H))["sellers"]} == {a, b}


@pytest.mark.asyncio
async def test_an_approval_counts_only_in_the_branch_it_was_given_for(client, db):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    mid = await C.owner_pin(client, H)
    S, _ = await C.staff(client, H, await C.role(db, org, cap=5, can_set_discount=True, can_discount_no_approval=True, **SELL),
                         location_id=loc)
    acc = await C.account(client, H, "Bank", "cashless")
    pid = await C.product(client, H, other)
    ok(await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H, json={"location_id": loc, "qty": 5, "movement_type": "receive"}))
    body = {"lines": [line(pid, 1, 30, discount=50)], "account_id": acc}
    give = ok(await client.post("/api/manager-approvals", headers=S, json={
        "action": "sale.discount", "approver_id": mid, "pin": C.GOOD_PIN, "reason": "ok", "body": {**body, "location_id": loc}}))
    aid = give.get("id") or give.get("approval_id")
    r = await client.post("/api/sales", json={**body, "location_id": other, "approval_id": aid}, headers={**S, **key()})
    assert r.status_code == 409, r.text
    ok(await client.post("/api/sales", json={**body, "location_id": loc, "approval_id": aid}, headers={**S, **key()}))


# ── money back ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_money_goes_back_out_of_the_sales_branch(client, db):
    from backend.models import Account
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    mine, far = await C.account(client, H, "Main", location_id=loc), await C.account(client, H, "Airport", location_id=other)
    shared = await C.account(client, H, "Safe")
    pid = await C.product(client, H, loc)
    made = await sell(client, H, mine, [line(pid, 5)])
    lid = await line_id(client, H, made["id"])

    async def back(acc, who=H):
        return await client.post(f"/api/sales/{made['id']}/returns", headers={**who, **key()},
                                 json={"account_id": acc, "lines": [{"line_id": lid, "qty": 1}]})
    assert (await back(far)).status_code == 422
    assert await C.balance(client, H, far) == 0
    # someone at home in the other branch who may work in both gives it back out of the sale's own drawer
    S, _ = await C.staff(client, H, await C.role(db, org, can_create_returns=True, can_refund_cash=True, **SELL), location_id=other)
    r = ok(await back(mine, S))
    ok(await back(shared))
    ok(await client.delete(f"/api/returns/refunds/{r['refund_id']}", headers=H))
    again = {"amount": 30, "return_id": r["return_id"], "reason": "x"}
    x = await client.post("/api/returns/refunds", json={**again, "account_id": far}, headers={**H, **key()})
    assert x.status_code == 422, x.text
    ok(await client.post("/api/returns/refunds", json={**again, "account_id": mine}, headers={**H, **key()}))
    # the drawer that took the money may have moved to another branch since: it still gives it back
    await db.execute(update(Account).where(Account.id == mine).values(location_id=other))
    await db.commit()
    ok(await back(mine))


async def shut(db, *, boxes=(), places=()):
    from backend.models import Account, Location
    await db.execute(update(Account).where(Account.id.in_(boxes)).values(active=False))
    await db.execute(update(Location).where(Location.id.in_(places)).values(active=False))
    await db.commit()


async def bring_back(client, H, sid, acc, qty=1, **more):
    return await client.post(f"/api/sales/{sid}/returns", headers={**H, **key()}, json={
        "account_id": acc, "lines": [{"line_id": await line_id(client, H, sid), "qty": qty}], **more})


@pytest.mark.asyncio
async def test_another_branchs_cashbox_says_which_ones_to_use(client, db):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    far, mine = await C.account(client, H, "Airport drawer", location_id=other), await C.account(client, H, "Main", location_id=loc)
    made = await sell(client, H, far, [line(await C.product(client, H, other))], location_id=other)
    assert ok(await client.get(f"/api/sales/{made['id']}", headers=H))["refund_anywhere"] is False
    r = await bring_back(client, H, made["id"], mine)
    assert r.status_code == 422 and "a cashbox of Airport or a company-wide one" in r.json()["detail"], r.text


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["branch", "cashbox"])
async def test_a_closed_branch_or_cashbox_never_keeps_the_customers_money(client, db, what):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    far, mine = await C.account(client, H, "Airport drawer", location_id=other), await C.account(client, H, "Main", location_id=loc)
    theirs = await C.account(client, H, "Back office", location_id=loc)
    made = await sell(client, H, far, [line(await C.product(client, H, other), 3)], location_id=other)
    await shut(db, **({"places": [other], "boxes": [far]} if what == "branch" else {"boxes": [far]}))
    assert ok(await client.get(f"/api/sales/{made['id']}", headers=H))["refund_anywhere"] is True
    x = await bring_back(client, H, made["id"], far)
    assert x.status_code == 422 and "closed" in x.json()["detail"], x.text
    S, _ = await C.staff(client, H, await limited(db, org, {"account_ids": [mine]}, can_create_returns=True, can_refund_cash=True), location_id=loc)
    assert (await bring_back(client, S, made["id"], theirs)).status_code == 403      # only one they may use
    r = ok(await bring_back(client, S, made["id"], mine))
    assert await C.balance(client, H, mine) == -30
    # the refund is deleted: it is given back the same way
    ok(await client.delete(f"/api/returns/refunds/{r['refund_id']}", headers=H))
    again = {"amount": 30, "return_id": r["return_id"], "reason": "x"}
    x = await client.post("/api/returns/refunds", json={**again, "account_id": far}, headers={**H, **key()})
    assert x.status_code == 422, x.text
    ok(await client.post("/api/returns/refunds", json={**again, "account_id": mine}, headers={**H, **key()}))
    assert await C.balance(client, H, mine) == -30


@pytest.mark.asyncio
async def test_a_closed_branchs_drawer_need_not_be_open_for_a_shared_cashbox(client, db):
    """Nobody can open a drawer in a closed branch; any open one in the shop will do."""
    from backend.models import CashShift
    from backend.services.dates import now_utc
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    safe = await C.account(client, H, "Safe")
    made = await sell(client, H, safe, [line(await C.product(client, H, other), 2)], location_id=other)
    _, me = await C.staff(client, H, await C.role(db, org, **SELL), location_id=loc)
    db.add(CashShift(location_id=other, opened_by_id=me, closed_at=now_utc()))
    db.add(CashShift(location_id=loc, opened_by_id=me))
    await db.commit()
    assert (await bring_back(client, H, made["id"], safe)).status_code == 409
    await shut(db, places=[other])
    ok(await bring_back(client, H, made["id"], safe))


@pytest.mark.asyncio
async def test_a_split_sales_closed_cashbox_is_paid_out_of_an_open_one(client, db):
    H, org, loc = await C.shop(client)
    a, b, spare = await C.account(client, H, "Till"), await C.account(client, H, "Card", "card"), await C.account(client, H, "Bank", "cashless")
    made = ok(await client.post("/api/sales", headers={**H, **key()}, json={
        "lines": [line(await C.product(client, H, loc, price=50), 2, 50)],
        "payments": [{"account_id": a, "amount": 60}, {"account_id": b, "amount": 40}]}))
    sid = made["id"]
    assert (await bring_back(client, H, sid, spare)).status_code == 400        # both open: back the way it was paid
    await shut(db, boxes=[b])
    got = ok(await client.get(f"/api/sales/{sid}", headers=H))
    assert got["refund_anywhere"] and {p["account_id"]: p["closed"] for p in got["payments"]} == {a: False, b: True}
    x = await bring_back(client, H, sid, None)
    assert x.status_code == 422 and "Card is closed" in x.json()["detail"], x.text
    r = ok(await bring_back(client, H, sid, spare))
    assert {x["account_id"]: x["amount"] for x in r["refunds"]} == {a: 30, spare: 20}
    # the closed one's refund deleted and given back again, never more than its part
    gone = next(x for x in r["refunds"] if x["account_id"] == spare)
    ok(await client.delete(f"/api/returns/refunds/{gone['refund_id']}", headers=H))
    ret = ok(await client.get(f"/api/sales/{sid}", headers=H))["returns"][0]
    assert ret["to_pay"] == 20 and sum(p["amount"] for p in ret["to_pay_by"]) == 20
    again = {"return_id": ret["id"], "reason": "x"}
    ok(await client.post("/api/returns/refunds", json={**again, "amount": 20, "account_id": spare}, headers={**H, **key()}))
    # the rest: everything comes back, and no more than was paid
    r = ok(await bring_back(client, H, sid, spare))
    assert {x["account_id"]: x["amount"] for x in r["refunds"]} == {a: 30, spare: 20}
    assert await C.balance(client, H, a) == 0 and await C.balance(client, H, spare) == -40


@pytest.mark.asyncio
async def test_a_closed_card_cashbox_is_not_paid_back_in_cash_without_a_manager(client, db):
    H, org, loc = await C.shop(client)
    me = await C.owner_pin(client, H)
    a, b = await C.account(client, H, "Till"), await C.account(client, H, "Card", "card")
    drawer = await C.account(client, H, "Drawer")
    made = ok(await client.post("/api/sales", headers={**H, **key()}, json={
        "lines": [line(await C.product(client, H, loc, price=100), 1, 100)],
        "payments": [{"account_id": a, "amount": 60}, {"account_id": b, "amount": 40}]}))
    await shut(db, boxes=[b])
    for box in (drawer, a):
        r = await bring_back(client, H, made["id"], box)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "needs_approval", r.text
    lid = await line_id(client, H, made["id"])
    yes = ok(await client.post("/api/manager-approvals", headers=H, json={
        "action": "refund.other_tender", "approver_id": me, "pin": C.GOOD_PIN, "reason": "Terminal gone",
        "body": {"sale_id": made["id"], "account_id": a, "lines": [{"line_id": lid, "qty": 1}]}}))
    r = ok(await bring_back(client, H, made["id"], a, approval_id=yes["approval_id"]))
    assert sum(x["amount"] for x in r["refunds"]) == 100 and await C.balance(client, H, a) == -40


@pytest.mark.asyncio
async def test_a_split_sales_deleted_refunds_say_what_each_way_still_owes(client, db):
    H, org, loc = await C.shop(client)
    a, b = await C.account(client, H, "Till"), await C.account(client, H, "Card", "card")
    pid = await C.product(client, H, loc, price=50)
    made = ok(await client.post("/api/sales", json={"lines": [line(pid, 2, 50)], "payments": [
        {"account_id": a, "amount": 60}, {"account_id": b, "amount": 40}]}, headers={**H, **key()}))
    lid = await line_id(client, H, made["id"])
    r = ok(await client.post(f"/api/sales/{made['id']}/returns", json={"lines": [{"line_id": lid, "qty": 1}]}, headers={**H, **key()}))
    assert {x["account_id"]: x["amount"] for x in r["refunds"]} == {a: 30, b: 20}
    for x in r["refunds"]:
        ok(await client.delete(f"/api/returns/refunds/{x['refund_id']}", headers=H))
    ret = ok(await client.get(f"/api/sales/{made['id']}", headers=H))["returns"][0]
    assert ret["to_pay"] == 50 and {x["account_id"]: (x["amount"], x["room"]) for x in ret["to_pay_by"]} == {a: (30, 60), b: (20, 40)}
    for x in ret["to_pay_by"]:
        ok(await client.post("/api/returns/refunds", headers={**H, **key()}, json={
            "account_id": x["account_id"], "amount": x["amount"], "return_id": ret["id"], "reason": "x"}))
    ret = ok(await client.get(f"/api/sales/{made['id']}", headers=H))["returns"][0]
    assert ret["to_pay"] == 0 and ret["to_pay_by"] == []
    assert await C.balance(client, H, a) == 30 and await C.balance(client, H, b) == 20


@pytest.mark.asyncio
@pytest.mark.parametrize("code,price,card", [("JPY", 333, 100), ("JPY", 10, 3), ("USD", 33.35, 10), ("USD", 10, 3.33)])
async def test_a_deleted_refund_is_owed_as_it_was(client, db, code, price, card):
    H, org, loc = await C.shop(client)
    await currency(db, org, code, "x")
    acc = await C.account(client, H, "Till")
    pid = await C.product(client, H, loc, price=price)
    g, _ = await gift(client, H, card)
    made = await sell(client, H, acc, [line(pid, 3, price)], gift_card_code=g)
    lid, owed = await line_id(client, H, made["id"]), 0
    for _ in range(3):
        r = await give_back(client, H, made["id"], lid, 1, acc)
        ok(await client.delete(f"/api/returns/refunds/{r['refund_id']}", headers=H))
        rets = ok(await client.get(f"/api/sales/{made['id']}", headers=H))["returns"]
        now = next(x["to_pay"] for x in rets if x["id"] == r["return_id"])
        assert now == r["refunded"]
        owed += now
        # paid again and deleted again, it is still the same money
        again = ok(await client.post("/api/returns/refunds", headers={**H, **key()}, json={
            "account_id": acc, "amount": now, "return_id": r["return_id"], "reason": "x"}))
        ok(await client.delete(f"/api/returns/refunds/{again['id']}", headers=H))
    rets = ok(await client.get(f"/api/sales/{made['id']}", headers=H))["returns"]
    assert round(sum(x["to_pay"] for x in rets), 2) == round(owed, 2) == made["due"]


@pytest.mark.asyncio
async def test_returns_never_put_more_back_than_the_card_and_the_sale_gave(client, db):
    from backend.models import ClientReturn, GiftCard
    H, org, loc = await C.shop(client)
    await currency(db, org, "JPY", "¥")
    acc = await C.account(client, H, "Till")
    pid = await C.product(client, H, loc, price=1, qty=20)
    g, gid = await gift(client, H, 6)
    made = await sell(client, H, acc, [line(pid, 10, 1)], discount=4, gift_card_code=g)
    assert made["total"] == made["gift_card"] == 6
    lid = await line_id(client, H, made["id"])
    for _ in range(10):
        await give_back(client, H, made["id"], lid, 1, acc)
    db.expire_all()
    assert float((await db.execute(select(GiftCard.balance).where(GiftCard.id == gid))).scalar()) == 6
    assert float((await db.execute(select(func.sum(ClientReturn.amount)).where(ClientReturn.sale_id == made["id"]))).scalar()) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("code,price", [("JPY", 333), ("USD", 33.35)])
async def test_what_is_left_to_give_back_is_told_before_the_return(client, db, code, price):
    H, org, loc = await C.shop(client)
    await currency(db, org, code, "x")
    acc = await C.account(client, H, "Till")
    pid = await C.product(client, H, loc, price=price)
    made = await sell(client, H, acc, [line(pid, 3, price)], discount=5)
    lid, left = await line_id(client, H, made["id"]), made["total"]
    for _ in range(3):
        d = ok(await client.get(f"/api/sales/{made['id']}", headers=H))
        assert d["left"] == {"value": round(left, 2), "gift_card": 0, "money": round(left, 2)}
        left -= (await give_back(client, H, made["id"], lid, 1, acc))["refunded"]
    assert round(left, 2) == 0


# ── the list ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_list_never_reads_a_table_once_per_sale(client, db):
    """20,000 sales took seven seconds, and a search never ended: each sale looked its lines up by itself."""
    from sqlalchemy import event
    engine = db.get_bind()
    if engine.dialect.name != "sqlite":
        pytest.skip("reads SQLite's plan")
    H, org, loc = await C.shop(client)
    seen: list = []

    def note(conn, cur, st, pa, ctx, many):
        if "FROM sales" in st and st.lstrip().startswith("SELECT"):
            seen.append((st, pa))
    event.listen(engine, "before_cursor_execute", note)
    try:
        for q in ("", "?q=cable+12&status=refunded", "?account_id=x&status=unpaid"):
            ok(await client.get(f"/api/sales{q}", headers=H))
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert seen
    for st, pa in seen:
        plan = [r[3] for r in (await (await db.connection()).exec_driver_sql("EXPLAIN QUERY PLAN " + st, pa)).all()]
        assert not [p for p in plan if "CORRELATED" in p], (st, plan)
    assert (await db.execute(text("select 1"))).scalar() == 1


# ── a role limited to some warehouses ───────────────────────────────────────────────────────────
async def two_rooms(client, db):
    """The branch's own warehouse holds 2 cables, a back room at the same branch holds 3; there is
    another branch too. (owner, org, branch, {floor, back}, product, cashbox, other branch)"""
    from backend.models import StockLevel, Warehouse
    from backend.services import warehouses
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    await warehouses.default_for_location(db, org, other)
    await db.commit()
    pid, acc = await C.product(client, H, loc, qty=2), await C.account(client, H, "Till")
    floor = (await db.execute(select(StockLevel.warehouse_id).where(StockLevel.part_id == pid))).scalar_one()
    back = Warehouse(org_id=org, name="Back room", kind="product", scope="location", location_id=loc, is_default=False)
    db.add(back)
    await db.flush()
    db.add(StockLevel(org_id=org, part_id=pid, location_id=loc, warehouse_id=back.id, qty_available=3, qty_reserved=0))
    await db.commit()
    return H, org, loc, {"floor": floor, "back": back.id}, pid, acc, other


async def held_in(db, pid, warehouse):
    from backend.models import StockLevel
    db.expire_all()
    return float((await db.execute(select(func.coalesce(func.sum(StockLevel.qty_available), 0)).where(
        StockLevel.part_id == pid, StockLevel.warehouse_id == warehouse))).scalar_one())


@pytest.mark.asyncio
@pytest.mark.parametrize("home", [True, False])
@pytest.mark.parametrize("listed,has", [(["floor"], 2), (["back"], 3), (["floor", "back"], 5), (["branch"], 5), (["branch", "floor"], 5)])
async def test_a_role_limited_to_warehouses_sells_what_it_can_reach(client, db, listed, has, home):
    H, org, loc, rooms, pid, acc, other = await two_rooms(client, db)
    rid = await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": [{**rooms, "branch": loc}[x] for x in listed]},
                        can_create_returns=True, can_refund_cash=True, can_delete_sales=True)
    S, _ = await C.staff(client, H, rid, location_id=loc if home else None)
    till = ok(await client.get("/api/sales/till", headers=S))
    assert till["location"]["id"] == loc and [b["id"] for b in till["branches"]] == [loc]
    sku = ok(await client.get(f"/api/inventory/parts/{pid}", headers=H))["sku"]
    for path in ("items", f"lookup?code={sku}"):
        row = next(x for x in ok(await client.get(f"/api/sales/{path}", headers=S))["items"] if x["id"] == pid)
        assert row["qty_available"] == has, path
    assert (await client.get(f"/api/sales/items?location_id={other}", headers=S)).status_code == 403
    x = await client.post("/api/sales", json={"lines": [line(pid, has + 1)], "account_id": acc}, headers={**S, **key()})
    assert x.status_code == 409 and f"Only {has}" in x.json()["detail"], x.text
    before = {k: await held_in(db, pid, w) for k, w in rooms.items()}
    sid = (await sell(client, S, acc, [line(pid, has)]))["id"]
    assert sum([await held_in(db, pid, w) for w in rooms.values()]) == 5 - has
    if len(listed) == 1 and listed != ["branch"]:            # the other room was left alone
        mine = listed[0]
        assert await held_in(db, pid, rooms[mine]) == 0
        ok(await bring_back(client, S, sid, acc))
        assert await held_in(db, pid, rooms[mine]) == 1       # and what comes back goes where they can put it
        assert all([await held_in(db, pid, w) == before[k] for k, w in rooms.items() if k != mine])
    assert [s["id"] for s in ok(await client.get("/api/sales", headers=S))["items"]] == [sid]


@pytest.mark.asyncio
async def test_a_branch_whose_only_listed_warehouse_is_closed_is_not_offered(client, db):
    from backend.models import Warehouse
    H, org, loc, rooms, pid, acc, other = await two_rooms(client, db)
    rid = await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": [rooms["back"]]})
    away, _ = await C.staff(client, H, rid)
    await db.execute(update(Warehouse).where(Warehouse.id == rooms["back"]).values(active=False))
    await db.commit()
    assert (await client.get("/api/sales/till", headers=away)).status_code == 400
    assert (await client.get(f"/api/sales/items?location_id={loc}", headers=away)).status_code == 403


@pytest.mark.asyncio
async def test_a_warehouse_right_does_not_open_a_branch_the_role_may_not_use(client, db):
    H, org, loc, rooms, pid, acc, other = await two_rooms(client, db)
    rid = await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": [rooms["floor"]],
                                  "location_scope": "selected", "location_ids": json.dumps([other])})
    S, _ = await C.staff(client, H, rid)
    assert (await client.get(f"/api/sales/items?location_id={loc}", headers=S)).status_code == 403


@pytest.mark.asyncio
async def test_a_bin_label_is_read_by_who_may_use_its_warehouse(client, db):
    from backend.models import Organisation, StorageBin
    H, org, loc, rooms, *_ = await two_rooms(client, db)
    await db.execute(update(Organisation).where(Organisation.id == org).values(inv_enable_bins=True))
    db.add(StorageBin(org_id=org, name="B-7", barcode="BINB7", location_id=loc, warehouse_id=rooms["back"]))
    await db.commit()
    for listed, yes in ((rooms["back"], True), (loc, True), (rooms["floor"], False)):
        S, _ = await C.staff(client, H, await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": [listed]}))
        assert ok(await client.post("/api/scan/resolve", json={"code": "BINB7"}, headers=S))["matched"] is yes


@pytest.mark.asyncio
async def test_a_phone_in_a_warehouse_out_of_reach_is_not_sold(client, db):
    from backend.models import Part, SerializedItem
    H, org, loc, rooms, pid, acc, other = await two_rooms(client, db)
    await db.execute(update(Part).where(Part.id == pid).values(serialized=True))
    for sn, room in (("SN-FLOOR", "floor"), ("SN-BACK", "back")):
        db.add(SerializedItem(org_id=org, part_id=pid, serial_number=sn, location_id=loc, warehouse_id=rooms[room], status="in_stock"))
    await db.commit()
    S, _ = await C.staff(client, H, await limited(db, org, {"warehouse_scope": "selected", "warehouse_ids": [rooms["floor"]]}))
    body = {"lines": [{**line(pid), "serials": ["SN-BACK"]}], "account_id": acc}
    assert (await client.post("/api/sales", json=body, headers={**S, **key()})).status_code == 409
    body["lines"][0]["serials"] = ["SN-FLOOR"]
    ok(await client.post("/api/sales", json=body, headers={**S, **key()}))
