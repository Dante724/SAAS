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
    from datetime import datetime, timedelta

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
    await db.execute(update(IdempotencyRecord).where(IdempotencyRecord.key == k["Idempotency-Key"])
                     .values(created_at=datetime.utcnow() - timedelta(minutes=5)))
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
