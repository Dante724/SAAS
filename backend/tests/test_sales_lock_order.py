"""A sale and everything beside it take their locks in one order: cashboxes (by id), the customer, stock.

Two requests that take the same rows in opposite orders wait for each other, and Postgres ends one of
them with an error. SQLite has no row locks, so there these only check that the work goes through."""
import asyncio
import os

import pytest
from sqlalchemy import func, select, update

from backend.tests import secfix_c_helpers as C
from backend.tests.test_sales_till import key, line, ok

ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")
ROUNDS = int(os.environ.get("RACE_ROUNDS", "4")) if ON_PG else 1


class Counter:
    """A shop with two cashboxes, one product and one customer who has points."""

    @classmethod
    async def open(cls, client, db):
        from backend.models import LoyaltyLedger, Organisation
        c = cls()
        c.client, c.db = client, db
        c.H, c.org, c.loc = await C.shop(client)
        c.a, c.b = sorted([await C.account(client, c.H, "Till"), await C.account(client, c.H, "Card", "card")])
        c.pid = await C.product(client, c.H, c.loc, qty=500)
        c.cid = ok(await client.post("/api/clients", json={"name": "Cara"}, headers=c.H))["id"]
        c.sup = ok(await client.post("/api/suppliers", json={"name": "Parts Co"}, headers=c.H))["id"]
        await db.execute(update(Organisation).where(Organisation.id == c.org).values(loyalty_point_value=1))
        db.add(LoyaltyLedger(org_id=c.org, client_id=c.cid, points=1000, ref_type="manual", note="Start"))
        await db.commit()
        c.started = await c.money()
        return c

    async def money(self):
        return {x: float(await C.balance(self.client, self.H, x)) for x in (self.a, self.b)}

    async def points(self):
        from backend.models import LoyaltyLedger
        return float((await self.db.execute(select(func.sum(LoyaltyLedger.points)).where(
            LoyaltyLedger.client_id == self.cid))).scalar())

    def post(self, path, body):
        return self.client.post(path, json=body, headers={**self.H, **key()})

    def sale(self, **k):
        return self.post("/api/sales", {"client_id": self.cid, "location_id": self.loc, "lines": [line(self.pid)], **k})

    def halves(self, *boxes):
        return [{"account_id": x, "amount": 15} for x in boxes]

    async def made(self, **k):
        return ok(await self.sale(**k))["id"]

    async def card(self):
        return ok(await self.post("/api/giftcards", {"value": 10, "client_id": self.cid}))["code"]

    # Each prepares what it needs and returns the one request to run beside the others.
    async def points_sale(self):
        return self.sale(account_id=self.a, redeem_points=5)

    async def points_split_sale(self):
        return self.sale(payments=[{"account_id": self.b, "amount": 15}, {"account_id": self.a, "amount": 10}],
                         redeem_points=5)

    async def gift_card_sale(self):
        return self.sale(account_id=self.a, gift_card_code=await self.card())

    async def pay_split(self):
        return self.post(f"/api/sales/{await self.made()}/pay", {"payments": self.halves(self.a, self.b)})

    async def pay_split_turned(self):
        return self.post(f"/api/sales/{await self.made()}/pay", {"payments": self.halves(self.b, self.a)})

    async def delete(self):
        sid = await self.made(payments=[{"account_id": self.b, "amount": 15}, {"account_id": self.a, "amount": 10}],
                              redeem_points=5)
        return self.client.delete(f"/api/sales/{sid}", headers=self.H)

    async def delete_gift_card_sale(self):
        sid = await self.made(account_id=self.a, gift_card_code=await self.card())
        return self.client.delete(f"/api/sales/{sid}", headers=self.H)

    async def _back(self, sid, **money):
        lid = ok(await self.client.get(f"/api/sales/{sid}", headers=self.H))["lines"][0]["id"]
        return self.post(f"/api/sales/{sid}/returns", {"lines": [{"line_id": lid, "qty": 1}], **money})

    async def give_back(self):
        sid = await self.made(payments=self.halves(self.a, self.b))
        return await self._back(sid, refunds=self.halves(self.a, self.b))

    async def give_back_turned(self):
        sid = await self.made(payments=self.halves(self.a, self.b))
        return await self._back(sid, refunds=self.halves(self.b, self.a))

    async def give_back_gift_card(self):
        return await self._back(await self.made(account_id=self.a, gift_card_code=await self.card()), account_id=self.a)

    async def job_payment(self):
        oid, _ = await C.job(self.client, self.H, self.loc, 20, self.cid)
        return self.post(f"/api/cash/orders/{oid}/pay", {"method": "cash", "account_id": self.a, "amount": 20})

    async def supplier_refund(self):
        return self.post("/api/stock-docs/returns", {"supplier_id": self.sup, "location_id": self.loc, "settlement": "cash",
                                                     "account_id": self.a, "lines": [{"part_id": self.pid, "qty": 1}]})

    async def _item(self):
        from backend.models import Device
        d = Device(org_id=self.org, client_id=self.cid, brand="Sony", model="A7", owner_type="client")
        self.db.add(d)
        await self.db.commit()
        return {"device_id": d.id, "part_id": self.pid, "location_id": self.loc, "cost_price": 10}

    async def buy_in(self):
        return self.post("/api/conversions/asset-to-product", {**await self._item(), "account_id": self.a})

    async def buy_in_for_credit(self):
        return self.post("/api/conversions/asset-to-product", {**await self._item(), "to_credit": True})


async def together(*requests):
    """All of them at once; the answers that are not a success."""
    answers = await asyncio.gather(*requests, return_exceptions=True)
    return [str(r)[:160] if isinstance(r, BaseException) else f"{r.request.url.path}: {r.status_code} {r.text[:160]}"
            for r in answers if isinstance(r, BaseException) or r.status_code >= 300]


@pytest.mark.asyncio
async def test_points_are_spent_beside_four_payments_of_the_same_customer(client, db):
    c = await Counter.open(client, db)
    bad = []
    for _ in range(ROUNDS):
        bad += await together(*[await c.points_sale() if i == 2 else await c.job_payment() for i in range(5)])
    assert not bad, bad
    assert (await c.money())[c.a] - c.started[c.a] == ROUNDS * (25 + 4 * 20)
    assert await c.points() == 1000 - 5 * ROUNDS


PAIRS = [
    ("points_split_sale", "job_payment"), ("pay_split", "pay_split_turned"), ("give_back", "give_back_turned"),
    ("points_sale", "delete"), ("points_split_sale", "delete"), ("points_sale", "give_back_turned"),
    ("gift_card_sale", "delete_gift_card_sale"), ("gift_card_sale", "give_back_gift_card"),
    ("delete", "give_back"), ("delete", "job_payment"), ("pay_split_turned", "delete"),
    ("points_sale", "supplier_refund"), ("delete", "supplier_refund"), ("give_back", "supplier_refund"),
    ("points_sale", "buy_in"), ("points_sale", "buy_in_for_credit"), ("delete", "buy_in"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("one,other", PAIRS, ids=["+".join(p) for p in PAIRS])
async def test_two_at_once_both_go_through(client, db, one, other):
    c = await Counter.open(client, db)
    bad = []
    for _ in range(ROUNDS):
        bad += await together(*[await getattr(c, k)() for k in (one, other) * 3])
    assert not bad, bad
