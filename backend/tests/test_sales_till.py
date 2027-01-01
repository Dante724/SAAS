"""The counter: which branch sells, its cashboxes, its prices and stock, what a sale refuses, returns to
the last cent, and the list of sales with its totals."""
import asyncio
import uuid

import pytest
from sqlalchemy import select, update

from backend.tests import secfix_c_helpers as C


def line(pid, qty=1, price=30.0, **k):
    return {"kind": "product", "ref_id": pid, "description": "Cable", "qty": qty, "unit_price": price, **k}


def key():
    return {"Idempotency-Key": str(uuid.uuid4())}


async def branch(db, org, name="Second"):
    from backend.models import Location
    loc = Location(org_id=org, name=name, timezone="UTC")
    db.add(loc)
    await db.commit()
    return loc.id


def ok(r):
    """The answer of a call that has to work: a setup step that fails quietly makes the test check nothing."""
    assert r.status_code in (200, 201, 204), r.text
    return r.json() if r.content else None


async def sell(client, H, acc, lines, **k):
    r = await client.post("/api/sales", json={"lines": lines, "account_id": acc, **k}, headers={**H, **key()})
    assert r.status_code == 201, r.text
    return r.json()


async def give_back(client, H, sid, lid, qty, acc):
    r = await client.post(f"/api/sales/{sid}/returns", headers={**H, **key()},
                          json={"account_id": acc, "lines": [{"line_id": lid, "qty": qty}]})
    assert r.status_code == 201, r.text
    return r.json()


SELL = {"can_create_sales": True, "can_sell_services": True, "can_take_payments": True}


# ── where the sale is made ──────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_till_offers_its_own_branchs_cashboxes(client, db):
    H, org, loc = await C.shop(client)
    other = await branch(db, org, "Airport")
    theirs = await C.account(client, H, "Airport drawer", location_id=other)
    shared = await C.account(client, H, "Bank", "cashless")
    mine = await C.account(client, H, "Main drawer", location_id=loc)
    t = (await client.get("/api/sales/till", headers=H)).json()
    assert t["location"]["id"] == loc
    ids = [a["id"] for a in t["accounts"]]
    assert ids[0] == t["account_id"] and t["accounts"][0]["location_id"] == loc      # its own drawer comes first
    assert mine in ids and shared in ids and theirs not in ids
    there = (await client.get(f"/api/sales/till?location_id={other}", headers=H)).json()
    assert there["location"]["id"] == other and there["account_id"] == theirs
    assert all("balance" not in a for a in t["accounts"])


@pytest.mark.asyncio
async def test_a_cashbox_that_takes_no_money_in_is_not_offered(client, db):
    from backend.models import Account
    H, org, loc = await C.shop(client)
    a = await C.account(client, H, "A")
    b = await C.account(client, H, "B")
    c = await C.account(client, H, "Dollars", currency_code="EUR")
    await db.execute(update(Account).where(Account.id == a).values(allowed_actions=["expense"]))
    await db.commit()
    ids = [x["id"] for x in (await client.get("/api/sales/till", headers=H)).json()["accounts"]]
    assert b in ids and a not in ids and c not in ids


@pytest.mark.asyncio
async def test_a_sale_is_made_in_the_chosen_branch_and_only_an_allowed_one(client, db):
    from backend.models import Role, Sale
    H, org, loc = await C.shop(client)
    other = await branch(db, org)
    pid = await C.product(client, H, other, qty=5)
    acc = await C.account(client, H, "Bank", "cashless")
    made = await sell(client, H, acc, [line(pid)], location_id=other)
    assert (await db.execute(select(Sale.location_id).where(Sale.id == made["id"]))).scalar() == other
    assert await C.on_hand(db, pid, other) == 4

    rid = await C.role(db, org, "One branch", **SELL)
    await db.execute(update(Role).where(Role.id == rid).values(location_scope="selected", location_ids=f'["{other}"]'))
    await db.commit()
    S, _ = await C.staff(client, H, rid, location_id=loc)          # home branch is outside what the role may use
    t = (await client.get("/api/sales/till", headers=S)).json()
    assert t["location"]["id"] == other and [x["id"] for x in t["branches"]] == [other]
    r = await client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc, "location_id": loc}, headers=S)
    assert r.status_code == 403, r.text
    made = await sell(client, S, acc, [line(pid)])
    assert (await db.execute(select(Sale.location_id).where(Sale.id == made["id"]))).scalar() == other


@pytest.mark.asyncio
async def test_another_shops_branch_is_refused(client, db):
    H, org, loc = await C.shop(client)
    H2, org2, loc2 = await C.shop(client, "Other")
    pid = await C.product(client, H, loc)
    r = await client.post("/api/sales", json={"lines": [line(pid)], "location_id": loc2}, headers=H)
    assert r.status_code == 404, r.text


# ── what is sold ────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_items_show_this_branchs_stock_variants_and_services(client, db):
    from backend.models import Part
    H, org, loc = await C.shop(client)
    other = await branch(db, org)
    pid = await C.product(client, H, loc, qty=3, name="Phone case")
    ok(await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                      json={"location_id": other, "qty": 9, "movement_type": "receive"}))
    red = await C.product(client, H, loc, qty=2, name="Phone case red")
    await db.execute(update(Part).where(Part.id == red).values(parent_id=pid))
    await db.commit()
    ok(await client.post("/api/catalog/services", json={"name": "Phone case fitting", "price": 12}, headers=H))
    rows = (await client.get("/api/sales/items?q=phone+case", headers=H)).json()
    by = {r["name"]: r for r in rows["items"]}
    assert by["Phone case"]["qty_available"] == 3 and by["Phone case red"]["qty_available"] == 2
    assert by["Phone case fitting"]["kind"] == "service" and by["Phone case fitting"]["price"] == 12
    assert rows["total"] == 3
    only = (await client.get("/api/sales/items?q=phone+case&kind=product&limit=1&skip=1", headers=H)).json()
    assert only["total"] == 2 and len(only["items"]) == 1


@pytest.mark.asyncio
async def test_someone_who_may_not_sell_services_is_not_offered_them(client, db):
    H, org, loc = await C.shop(client)
    ok(await client.post("/api/catalog/services", json={"name": "Fitting", "price": 12}, headers=H))
    S, _ = await C.staff(client, H, await C.role(db, org, can_create_sales=True), location_id=loc)
    assert (await client.get("/api/sales/items", headers=S)).json()["items"] == []
    assert (await client.get("/api/sales/till", headers=S)).json()["services"] is False


@pytest.mark.asyncio
async def test_the_counter_sales_price_list_is_what_the_till_charges(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, price=30, cost=10)
    ok(await client.post("/api/pricing/types", json={"name": "Everyone", "markup_pct": 500, "is_default": True}, headers=H))
    price = lambda r: next(x for x in r.json()["items"] if x["id"] == pid)   # noqa: E731
    assert price(await client.get("/api/sales/items", headers=H))["price"] == 30       # none chosen for the counter
    t = ok(await client.post("/api/pricing/types", json={"name": "Counter", "markup_pct": 50}, headers=H))
    ok(await client.put("/api/pricing/defaults", json={"price_type_sales_id": t["id"]}, headers=H))
    assert price(await client.get("/api/sales/items", headers=H))["price"] == 15
    sku = price(await client.get("/api/sales/items", headers=H))["sku"]
    assert (await client.get(f"/api/sales/lookup?code={sku}", headers=H)).json()["items"][0]["sell_price"] == 15
    q = ok(await client.post("/api/sales/quote", json={"lines": [line(pid, 2, 15)]}, headers=H))
    assert q["list_prices"] == [15] and "approval" not in q


@pytest.mark.asyncio
async def test_a_receipts_number_opens_that_sale(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    acc = await C.account(client, H, "Till")
    made = await sell(client, H, acc, [line(pid)])
    got = (await client.get(f"/api/sales/lookup?code={made['sale_number'].lower()}", headers=H)).json()
    assert got["items"] == [] and got["sale"]["id"] == made["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["client", "nobody", "service", "kind", "archived"])
async def test_what_a_sale_refuses(client, db, bad):
    from backend.models import Part
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    body = {"lines": [line(pid)]}
    if bad == "client":
        H2, _, _ = await C.shop(client, "Other")
        body["client_id"] = ok(await client.post("/api/clients", json={"name": "Not ours"}, headers=H2))["id"]
    elif bad == "nobody":
        body["client_id"] = str(uuid.uuid4())
    elif bad == "service":
        body["lines"] = [{"kind": "service", "ref_id": str(uuid.uuid4()), "description": "x", "unit_price": 5}]
    elif bad == "kind":
        body["lines"] = [{"kind": "junk", "description": "x", "unit_price": 5}]
    else:
        await db.execute(update(Part).where(Part.id == pid).values(active=False))
        await db.commit()
    r = await client.post("/api/sales", json=body, headers=H)
    assert r.status_code == {"client": 404, "nobody": 404, "service": 404, "kind": 422, "archived": 409}[bad], r.text
    assert await C.sales_count(db, org) == 0


# ── money back ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_returns_one_by_one_add_up_to_the_sale(client, db):
    from backend.models import ClientReturn, Sale
    H, org, loc = await C.shop(client)
    ok(await client.post("/api/catalog/taxes", json={"name": "VAT", "rate": 7, "mode": "imposed"}, headers=H))
    pid = await C.product(client, H, loc, price=5, cost=3.33)
    acc = await C.account(client, H, "Till")
    made = await sell(client, H, acc, [line(pid, 3, 5)], discount=5)           # 10.00 for three
    lid = (await client.get(f"/api/sales/{made['id']}", headers=H)).json()["lines"][0]["id"]
    back = [(await give_back(client, H, made["id"], lid, 1, acc))["refunded"] for _ in range(3)]
    assert round(sum(back), 2) == made["total"]
    assert await C.balance(client, H, acc) == 0
    sale = (await db.execute(select(Sale).where(Sale.id == made["id"]))).scalar_one()
    rets = (await db.execute(select(ClientReturn).where(ClientReturn.sale_id == sale.id))).scalars().all()
    assert round(sum(r.tax for r in rets), 2) == float(sale.tax)
    assert round(sum(r.cost for r in rets), 2) == float(sale.total_cost)


@pytest.mark.asyncio
async def test_a_deleted_refund_of_a_sale_can_be_paid_again_once(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    acc = await C.account(client, H, "Till")
    made = await sell(client, H, acc, [line(pid, 2)])
    lid = (await client.get(f"/api/sales/{made['id']}", headers=H)).json()["lines"][0]["id"]
    ret = await give_back(client, H, made["id"], lid, 1, acc)
    again = {"account_id": acc, "amount": 30, "return_id": ret["return_id"], "reason": "Paid again"}
    r = await client.post("/api/returns/refunds", json=again, headers={**H, **key()})
    assert r.status_code == 400, r.text                                         # it is paid: nothing is left to give
    assert (await client.delete(f"/api/returns/refunds/{ret['refund_id']}", headers=H)).status_code == 200
    assert await C.balance(client, H, acc) == 60
    assert (await client.get(f"/api/sales/{made['id']}", headers=H)).json()["returns"][0]["to_pay"] == 30
    assert (await client.post("/api/returns/refunds", json={**again, "amount": 31},
                              headers={**H, **key()})).status_code == 400
    r = await client.post("/api/returns/refunds", json=again, headers={**H, **key()})
    assert r.status_code == 201, r.text
    assert await C.balance(client, H, acc) == 30
    d = (await client.get(f"/api/sales/{made['id']}", headers=H)).json()
    assert d["refunded"] == 30 and d["returns"][0]["to_pay"] == 0
    assert (await client.post("/api/returns/refunds", json=again, headers={**H, **key()})).status_code == 400


@pytest.mark.asyncio
async def test_a_currency_without_cents_never_gets_any(client, db):
    from backend.models import Organisation
    H, org, loc = await C.shop(client)
    await db.execute(update(Organisation).where(Organisation.id == org).values(currency_code="JPY", currency="¥"))
    await db.commit()
    pid = await C.product(client, H, loc, price=333)
    acc = await C.account(client, H, "Till")
    body = {"lines": [line(pid, 3, 333, discount=10)]}
    q = ok(await client.post("/api/sales/quote", json=body, headers=H))
    assert q["due"] == 899                                                      # 899.1
    made = await sell(client, H, acc, body["lines"], expected_due=899)
    lid = (await client.get(f"/api/sales/{made['id']}", headers=H)).json()["lines"][0]["id"]
    back = [(await give_back(client, H, made["id"], lid, 1, acc))["refunded"] for _ in range(3)]
    assert back == [300, 300, 299]


# ── the list ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_list_searches_filters_pages_and_adds_up(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=50)
    acc = await C.account(client, H, "Till")
    bank = await C.account(client, H, "Bank", "cashless")
    cid = ok(await client.post("/api/clients", json={"name": "Maria Lopez"}, headers=H))["id"]
    one = await sell(client, H, acc, [line(pid, 2)], client_id=cid)
    two = await sell(client, H, bank, [line(pid)])
    three = await sell(client, H, None, [line(pid)])
    four = await sell(client, H, acc, [line(pid)])
    ok(await client.delete(f"/api/sales/{four['id']}", headers=H))
    lid = (await client.get(f"/api/sales/{one['id']}", headers=H)).json()["lines"][0]["id"]
    await give_back(client, H, one["id"], lid, 1, acc)

    async def ids(qs):
        r = await client.get(f"/api/sales?{qs}", headers=H)
        assert r.status_code == 200, r.text
        return [x["id"] for x in r.json()["items"]]
    assert await ids("q=maria") == [one["id"]]
    assert await ids(f"q={two['sale_number']}") == [two["id"]]
    assert set(await ids("q=cable")) == {one["id"], two["id"], three["id"], four["id"]}
    assert await ids("status=unpaid") == [three["id"]]
    assert await ids("status=refunded") == [one["id"]]
    assert await ids("status=deleted") == [four["id"]]
    assert set(await ids("status=paid")) == {one["id"], two["id"]}
    assert await ids(f"account_id={bank}") == [two["id"]]
    assert len(await ids("limit=2")) == 2 and len(await ids("limit=2&skip=3")) == 1
    d = (await client.get("/api/sales", headers=H)).json()
    assert d["total"] == 4
    s = d["summary"]
    assert s["count"] == 3 and s["amount"] == 120 and s["refunded"] == 30 and s["unpaid"] == 1 and s["due"] == 30
    assert s["paid"] == 2 and s["refunds"] == 1 and s["deleted"] == 1
    row = next(x for x in d["items"] if x["id"] == one["id"])
    assert row["client_name"] == "Maria Lopez" and row["seller_name"] == "Owner" and row["kinds"] == ["cash"]
    assert row["items"] == "Cable × 2" and row["created_at"].endswith("Z")
    t = (await client.get("/api/sales/till", headers=H)).json()["today"]
    day = (await client.get(f"/api/sales?date_from={t['date']}&date_to={t['date']}", headers=H)).json()
    assert (t["count"], t["amount"]) == (day["summary"]["count"], day["summary"]["amount"]) == (3, 120)


@pytest.mark.asyncio
async def test_cost_profit_and_the_days_total_need_their_rights(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    acc = await C.account(client, H, "Till")
    S, _ = await C.staff(client, H, await C.role(db, org, can_view_purchase_price=True, **SELL), location_id=loc)
    made = await sell(client, S, acc, [line(pid)])
    assert "profit" not in made and "total_cost" not in made
    row = (await client.get("/api/sales", headers=S)).json()
    assert "profit" not in row["items"][0] and "total_cost" not in row["items"][0]
    assert "amount" not in row["summary"] and row["summary"]["count"] == 1
    assert (await client.get("/api/sales/till", headers=S)).json()["today"] is None
    assert (await client.get("/api/sales", headers=H)).json()["items"][0]["profit"] == 20


@pytest.mark.asyncio
async def test_the_sale_that_went_through_is_found_by_its_key(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    acc = await C.account(client, H, "Till")
    k = key()
    assert (await client.post(f"/api/sales/sent/{key()['Idempotency-Key']}", headers=H)).json() == {"state": "none"}
    made = ok(await client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc}, headers={**H, **k}))
    got = (await client.post(f"/api/sales/sent/{k['Idempotency-Key']}", headers=H)).json()
    assert got["state"] == "done" and got["sale"]["id"] == made["id"]
    S, _ = await C.staff(client, H, await C.role(db, org, **SELL), location_id=loc)
    assert (await client.post(f"/api/sales/sent/{k['Idempotency-Key']}", headers=S)).json() == {"state": "other"}


@pytest.mark.asyncio
async def test_the_printed_receipt_follows_the_sales_branch(client, db):
    from backend.models import Role
    H, org, loc = await C.shop(client)
    other = await branch(db, org)
    pid = await C.product(client, H, loc)
    made = await sell(client, H, None, [line(pid)])
    rid = await C.role(db, org, **SELL)
    await db.execute(update(Role).where(Role.id == rid).values(location_scope="selected", location_ids=f'["{other}"]'))
    await db.commit()
    S, _ = await C.staff(client, H, rid, location_id=other)
    assert (await client.get(f"/api/documents/render-sale/{made['id']}", headers=S)).status_code == 403
    assert (await client.post(f"/api/documents/auto-print-sale/{made['id']}", headers=S)).status_code == 403


@pytest.mark.asyncio
async def test_a_customers_contact_stays_hidden_on_the_receipt(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    cid = ok(await client.post("/api/clients", json={"name": "M", "email": "m@t.dev", "phone": "5551234567"}, headers=H))["id"]
    made = await sell(client, H, None, [line(pid)], client_id=cid)
    S, _ = await C.staff(client, H, await C.role(db, org, **SELL), location_id=loc)
    r = (await client.get(f"/api/sales/{made['id']}/receipt", headers=S)).json()
    assert r["client_email"] is None and r["client_phone"] is None and r["has_client_email"] is True
    r = (await client.get(f"/api/sales/{made['id']}/receipt", headers=H)).json()
    assert r["client_email"] == "m@t.dev"


@pytest.mark.asyncio
async def test_the_last_piece_is_sold_once(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=1)
    acc = await C.account(client, H, "Till")
    rs = await asyncio.gather(*[client.post("/api/sales", json={"lines": [line(pid)], "account_id": acc},
                                            headers={**H, **key()}) for _ in range(2)])
    assert sorted(r.status_code for r in rs) == [201, 409], [r.text for r in rs]
    assert await C.on_hand(db, pid, loc) == 0 and await C.balance(client, H, acc) == 30


@pytest.mark.asyncio
async def test_a_cart_kept_on_the_device_is_read_again_by_its_items(client, db):
    from backend.models import Part
    H, org, loc = await C.shop(client)
    a, b = await C.product(client, H, loc), await C.product(client, H, loc, name="Case")
    r = (await client.get(f"/api/sales/items?ids={b}", headers=H)).json()
    assert [x["id"] for x in r["items"]] == [b] and a != b
    # "low" is the product's own limit, as in Inventory
    assert r["items"][0]["low_stock"] is False
    await db.execute(update(Part).where(Part.id == b).values(min_stock=10))
    await db.commit()
    assert (await client.get(f"/api/sales/items?ids={b}", headers=H)).json()["items"][0]["low_stock"] is True
    assert (await client.get("/api/sales/items?ids=", headers=H)).json()["items"] == []


@pytest.mark.asyncio
async def test_two_tills_taking_one_payment_take_it_once(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    acc = await C.account(client, H, "Till")
    for n in range(1, 4):
        made = await sell(client, H, None, [line(pid)])
        rs = await asyncio.gather(*[client.post(f"/api/sales/{made['id']}/pay", json={"account_id": acc},
                                                headers={**H, **key()}) for _ in range(3)])
        assert sorted(r.status_code for r in rs) == [200, 409, 409], [r.text for r in rs]
        assert await C.balance(client, H, acc) == 30 * n


@pytest.mark.asyncio
async def test_the_list_of_all_sales_is_as_long_as_its_count(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc)
    a, b = await sell(client, H, None, [line(pid)]), await sell(client, H, None, [line(pid)])
    assert (await client.delete(f"/api/sales/{a['id']}?reason=x", headers=H)).status_code == 200
    r = (await client.get("/api/sales?status=live", headers=H)).json()
    assert [x["id"] for x in r["items"]] == [b["id"]] and r["total"] == r["summary"]["count"] == 1
    # the figure follows the branch the page's lists are on, not the one the till sells from
    other = await branch(db, org, "Airport")
    t = (await client.get(f"/api/sales/till?location_id={other}&today_at=", headers=H)).json()
    assert t["location"]["id"] == other and t["today"]["count"] == 1
