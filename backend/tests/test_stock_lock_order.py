"""Two requests moving the same two products, named in a different order, both go through.

The races run on Postgres only (SQLite has no row locks): every pair in both orders, RACE_ROUNDS each. The
order itself is checked everywhere: `stock_locks.STRICT` refuses a request that locks out of order."""
import asyncio
import itertools
import os
import uuid

import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import Engine

from backend.core import deadlock_retry
from backend.models import (
    LoyaltyLedger,
    OrderLine,
    Organisation,
    Part,
    Posting,
    PurchaseOrder,
    StockItemBatch,
    StockLevel,
    StockMovement,
    Supplier,
)
from backend.routers import cash
from backend.services import stock_locks
from backend.tests.inventory_helpers import branch, supplier
from backend.tests.secfix_c_helpers import account, product, shop

ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")
ROUNDS = int(os.environ.get("RACE_ROUNDS", "3"))
on_postgres = pytest.mark.skipif(not ON_PG, reason="SQLite has no row locks: the backend-postgres job")


class Shop:
    """One shop, and for each kind of work a maker: it prepares what the work needs and returns the one
    request to race."""

    def __init__(self, client, db, H, org, loc, other, box, sup, cid):
        self.client, self.db, self.H, self.org = client, db, H, org
        self.loc, self.other, self.box, self.sup, self.cid = loc, other, box, sup, cid

    async def ok(self, method, path, body=None):
        from backend.services import ratelimit
        ratelimit._HITS.clear()
        r = await self.client.request(method, path, headers=self.H, **({} if body is None else {"json": body}))
        assert r.status_code < 300, (path, body, r.text)
        return r.json()

    def go(self, method, path, body=None, *, once=False):
        H = {**self.H, "Idempotency-Key": uuid.uuid4().hex} if once else self.H
        return self.client.request(method, path, headers=H, **({} if body is None else {"json": body}))

    @staticmethod
    def _id(s):
        return s.get("id") or s.get("sale_id")

    def _sale_body(self, ids):
        return {"location_id": self.loc, "account_id": self.box,
                "lines": [{"kind": "product", "ref_id": x, "qty": 1, "unit_price": 50} for x in ids]}

    async def sale(self, *ids):
        return self.go("POST", "/api/sales", self._sale_body(ids))

    async def sale_with_points(self, *ids):
        """The customer's row is locked while their points are spent."""
        return self.go("POST", "/api/sales", {**self._sale_body(ids), "client_id": self.cid, "redeem_points": 1}, once=True)

    async def sale_void(self, *ids):
        s = await self.ok("POST", "/api/sales", self._sale_body(ids))
        return self.go("DELETE", f"/api/sales/{self._id(s)}")

    async def sale_return(self, *ids):
        s = await self.ok("POST", "/api/sales", self._sale_body(ids))
        lines = (await self.ok("GET", f"/api/sales/{self._id(s)}"))["lines"]
        at = {ln["ref_id"]: ln["id"] for ln in lines}
        return self.go("POST", f"/api/sales/{self._id(s)}/returns", {
            "account_id": self.box, "lines": [{"line_id": at[x], "qty": 1} for x in ids]})

    async def posting(self, *ids):
        return self.go("POST", "/api/inventory/postings", {
            "location_id": self.loc, "lines": [{"part_id": x, "qty": 1, "purchase_price": 9} for x in ids]})

    async def write_off(self, *ids):
        return self.go("POST", "/api/stock-docs/write-offs", {
            "location_id": self.loc, "lines": [{"part_id": x, "qty": 1} for x in ids]})

    async def supplier_return(self, *ids):
        return self.go("POST", "/api/stock-docs/returns", {
            "supplier_id": self.sup, "location_id": self.loc, "lines": [{"part_id": x, "qty": 1} for x in ids]})

    async def supplier_return_cash(self, *ids):
        return self.go("POST", "/api/stock-docs/returns", {"settlement": "cash", "account_id": self.box,
            "supplier_id": self.sup, "location_id": self.loc, "lines": [{"part_id": x, "qty": 1, "unit_cost": 5} for x in ids]})

    async def supplier_return_undone(self, *ids):
        d = await self.ok("POST", "/api/stock-docs/returns", {"supplier_id": self.sup, "location_id": self.loc,
                                                              "lines": [{"part_id": x, "qty": 1, "unit_cost": 5} for x in ids]})
        return self.go("DELETE", f"/api/stock-docs/returns/{d['id']}")

    async def receive_on_credit(self, *ids):
        """From a supplier who is also a customer."""
        return await self.receive(*ids, on_credit=True)

    async def posting_on_credit(self, *ids):
        return self.go("POST", "/api/inventory/postings", {"supplier_id": self.sup, "location_id": self.loc, "lines": [
            {"part_id": x, "qty": 1, "purchase_price": 9} for x in ids]})

    async def job_prepaid(self, *ids):
        return self.go("POST", "/api/orders", {
            "location_id": self.loc, "client_id": self.cid, "complaint": "x",
            "prepayment": {"amount": 20, "account_id": self.box}, "lines": [
                {"kind": "product", "line_type": "part", "ref_id": x, "description": "Part", "qty": 1, "unit_price": 50}
                for x in ids]})

    async def _bought(self, ids, **paid):
        """A customer's item goes into stock as one more of the first product."""
        d = await self.ok("POST", "/api/assets", {"owner_type": "client", "client_id": self.cid, "brand": "Apple",
                                                  "model": "iPhone 13", "location_id": self.loc})
        return self.go("POST", "/api/conversions/asset-to-product", {
            "device_id": d["id"], "part_id": ids[0], "cost_price": 9, "sell_price": 50, "location_id": self.loc, **paid})

    async def bought_for_cash(self, *ids):
        return await self._bought(ids, account_id=self.box)

    async def bought_for_credit(self, *ids):
        return await self._bought(ids, to_credit=True)

    async def pay_supplier(self, *_ids):
        """Money only: the supplier, the till, the contact."""
        return self.go("POST", f"/api/suppliers/{self.sup}/pay", {"amount": 1, "account_id": self.box}, once=True)

    async def prepay_job(self, *_ids):
        """Money only: the till, the customer."""
        o = await self._job()
        return self.go("POST", f"/api/cash/orders/{o}/prepay", {"amount": 5, "account_id": self.box, "method": "cash"}, once=True)

    async def receive(self, *ids, on_credit=False):
        po = await self.ok("POST", "/api/inventory/po", {"supplier_id": self.sup, "location_id": self.loc,
                                                         "on_credit": on_credit, "lines": [
            {"part_id": x, "qty_ordered": 1, "unit_cost": 9} for x in ids]})
        return self.go("POST", f"/api/inventory/po/{po['id']}/receive", {"lines": []})

    async def _transfer(self, ids, *steps):
        t = (await self.ok("POST", "/api/transfers", {"from_location_id": self.loc, "to_location_id": self.other,
                                                      "lines": [{"part_id": x, "qty": 1} for x in ids]}))["id"]
        for s in steps:
            await self.ok("PATCH", f"/api/transfers/{t}/status", {"status": s})
        return t

    async def transfer_pack(self, *ids):
        return self.go("PATCH", f"/api/transfers/{await self._transfer(ids)}/status", {"status": "ready"})

    async def transfer_cancel(self, *ids):
        return self.go("PATCH", f"/api/transfers/{await self._transfer(ids, 'ready')}/status", {"status": "canceled"})

    async def transfer_land(self, *ids):
        t = await self._transfer(ids, "ready", "in_transit", "received")
        return self.go("PATCH", f"/api/transfers/{t}/status", {"status": "completed"})

    async def _job(self, ids=()):
        o = (await self.ok("POST", "/api/orders", {"location_id": self.loc, "client_id": self.cid, "complaint": "x"}))["id"]
        for x in ids:
            await self.ok("POST", f"/api/orders/{o}/lines", {
                "kind": "product", "line_type": "part", "ref_id": x, "description": "Part", "qty": 1, "unit_price": 50})
        return o

    async def job_kit(self, *ids):
        kit = (await self.ok("POST", "/api/bundles", {"name": "Kit", "price": 50, "price_mode": "fixed", "components": [
            {"ref_type": "product", "ref_id": x, "qty": 1} for x in ids]}))["id"]
        return self.go("POST", f"/api/orders/{await self._job()}/lines", {
            "kind": "bundle", "line_type": "part", "ref_id": kit, "description": "Kit", "qty": 1, "unit_price": 50})

    async def job_archive(self, *ids):
        return self.go("DELETE", f"/api/orders/{await self._job(ids)}")

    async def job_close(self, *ids):
        """What is still held for the job is let go, and the customer is charged."""
        o = await self._job(ids)
        for x in ids:
            await self.ok("POST", "/api/inventory/reserve", {"part_id": x, "location_id": self.loc, "qty": 1, "order_id": o})
        return self.go("PATCH", f"/api/orders/{o}/status", {"status": "closed"})

    async def job_hold(self, *ids):
        o = (await self.ok("POST", "/api/orders", {"location_id": self.loc, "client_id": self.cid, "complaint": "x",
                                                   "is_estimate": True}))["id"]
        for x in ids:
            await self.ok("POST", f"/api/orders/{o}/lines", {
                "kind": "product", "line_type": "part", "ref_id": x, "description": "Part", "qty": 1, "unit_price": 50})
        return self.go("POST", f"/api/orders/{o}/reserve-stock", {})

    async def customer_return(self, *ids):
        o = await self._job(ids)
        return self.go("POST", "/api/returns", {"order_id": o, "lines": [{"part_id": x, "qty": 1} for x in ids]})

    async def count(self, *ids):
        st = (await self.ok("POST", "/api/stocktake", {"location_id": self.loc}))["id"]
        for ln in (await self.ok("GET", f"/api/stocktake/{st}"))["lines"]:
            if ln["part_id"] in ids:
                await self.ok("PATCH", f"/api/stocktake/{st}/lines/{ln['id']}", {"counted_qty": 850})
        return self.go("POST", f"/api/stocktake/{st}/post", {"uncounted": "keep"})

    async def bulk_adjust(self, *ids):
        return self.go("POST", "/api/inventory/parts/bulk-adjust", {
            "location_id": self.loc, "rows": [{"part_id": x, "delta": 1} for x in ids]})

    async def undo_write_off(self, *ids):
        d = await self.ok("POST", "/api/stock-docs/write-offs", {
            "location_id": self.loc, "lines": [{"part_id": x, "qty": 1} for x in ids]})
        return self.go("DELETE", f"/api/stock-docs/write-offs/{d['id']}")

    async def job_order(self, *ids):
        return self.go("POST", "/api/orders", {"location_id": self.loc, "client_id": self.cid, "complaint": "x", "lines": [
            {"kind": "product", "line_type": "part", "ref_id": x, "description": "Part", "qty": 1, "unit_price": 50}
            for x in ids]})

    async def receive_for_job(self, *ids):
        """Goods a job waits for: they go on its lines as they arrive."""
        o = await self._job(ids)
        po = await self.ok("POST", "/api/inventory/po", {"supplier_id": self.sup, "location_id": self.loc, "lines": [
            {"part_id": x, "qty_ordered": 2, "unit_cost": 9} for x in ids]})
        await self.db.execute(update(OrderLine).where(OrderLine.order_id == o).values(qty=2, pending_stock=1))
        await self.db.execute(update(PurchaseOrder).where(PurchaseOrder.id == po["id"]).values(source_order_id=o))
        await self.db.commit()
        return self.go("POST", f"/api/inventory/po/{po['id']}/receive", {"lines": []})

    async def merge(self, *ids):
        """A new product folded into the first one."""
        spare = await product(self.client, self.H, self.loc, qty=3, name=f"Spare {uuid.uuid4().hex[:6]}")
        return self.go("POST", "/api/inventory/parts/merge", {"target_id": ids[0], "source_ids": [spare]})

    async def bulk_archive(self, *ids):
        """Two old products written off and archived in one go."""
        own = [await product(self.client, self.H, self.loc, qty=3, name=f"Old {uuid.uuid4().hex[:6]}") for _ in ids]
        return self.go("POST", "/api/inventory/parts/bulk", {"part_ids": own, "action": "set_active",
                                                             "number": 0, "write_off_remaining": True})

    async def undo_posting(self, *ids):
        await self.ok("POST", "/api/inventory/postings", {
            "supplier_id": self.sup, "location_id": self.loc, "lines": [{"part_id": x, "qty": 1, "purchase_price": 9} for x in ids]})
        doc = (await self.db.execute(select(Posting.id).where(Posting.org_id == self.org).order_by(
            Posting.created_at.desc()))).scalars().first()
        return self.go("DELETE", f"/api/inventory/postings/{doc}")

    async def _import(self, ids, header, *cells):
        names = dict((await self.db.execute(select(Part.id, Part.name).where(Part.id.in_(ids)))).all())
        new = [[f"New {uuid.uuid4().hex[:6]}", *cells] for _ in range(2)]      # made between the ones that exist
        rows = [new[0], *([names[x], *cells] for x in ids), new[1]]
        headers = ["Name", *header]
        r = await self.ok("POST", "/api/imports/products/preview", {"headers": headers, "rows": rows,
                          "mapping": dict(zip(headers, ("name", "min_stock", "opening_qty")))})
        assert r["counts"] == {"create": 2, "update": len(ids), "error": 0, "skip": 0}, r

        async def sent():
            out = await self.go("POST", "/api/imports/products/commit", {"headers": headers, "rows": rows,
                                "mapping": dict(zip(headers, ("name", "min_stock", "opening_qty")))})
            assert out.status_code >= 300 or out.json()["failed"] == 0, out.text      # a refused row answers 200
            return out
        return sent()

    async def import_stock(self, *ids):
        """A file with opening stock: products that exist, in its own order, among new ones."""
        return await self._import(ids, ["Min stock", "Opening stock"], str(uuid.uuid4().int % 10**6), "1")

    async def import_details(self, *ids):
        """A file that changes the products without moving stock."""
        return await self._import(ids, ["Min stock"], str(uuid.uuid4().int % 10**6))


KINDS = [k for k in vars(Shop) if not k.startswith("_") and k not in ("ok", "go")]
# Work that changes a till or a balance, too: raced with each other and with what shares one with it.
MONEY = ["supplier_return_cash", "supplier_return_undone", "receive_on_credit", "posting_on_credit", "job_prepaid",
         "job_close", "bought_for_cash", "bought_for_credit", "pay_supplier", "prepay_job"]
BESIDE = ["supplier_return", "undo_posting", "job_archive", "sale", "sale_void", "sale_return", "sale_with_points"]
STOCK = [k for k in KINDS if k not in MONEY]


@pytest.fixture
async def s(client, db, monkeypatch):
    monkeypatch.setattr(deadlock_retry, "TRIES", 1)      # the order alone has to hold, without the second net
    H, org, loc = await shop(client)
    cid = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()["id"]
    sup = await supplier(client, H)
    # the supplier is the customer, too: buying on credit and a job then move one balance
    await db.execute(update(Supplier).where(Supplier.id == sup).values(client_id=cid))
    await db.execute(update(Organisation).where(Organisation.id == org).values(loyalty_point_value=1))
    db.add(LoyaltyLedger(org_id=org, client_id=cid, points=10_000, ref_type="manual", note="Start"))
    await db.commit()
    return Shop(client, db, H, org, loc, await branch(client, H, "B"), await account(client, H, "Box"), sup, cid)


async def _adds_up(s, pid):
    s.db.expire_all()
    shelf = (await s.db.execute(select(func.sum(StockLevel.qty_available)).where(StockLevel.part_id == pid))).scalar()
    layers = (await s.db.execute(select(func.sum(StockItemBatch.qty_remaining)).where(
        StockItemBatch.part_id == pid))).scalar()
    moved = (await s.db.execute(select(func.sum(StockMovement.qty)).where(StockMovement.part_id == pid))).scalar()
    return float(shelf), float(layers), float(moved)


async def _race(s, one, two, p, q):
    for n in range(ROUNDS):
        a, b = ((p, q), (q, p)) if n % 2 else ((q, p), (p, q))
        work = [await getattr(s, one)(*a), await getattr(s, two)(*b)]
        from backend.services import ratelimit
        ratelimit._HITS.clear()
        got = await asyncio.gather(*work)
        assert [r.status_code for r in got if r.status_code >= 300] == [], [r.text[:300] for r in got]


@pytest.mark.parametrize("kind", KINDS)
async def test_every_kind_of_work_locks_its_products_in_one_order(s, kind):
    p, q = [await product(s.client, s.H, s.loc, qty=9, name=n) for n in "PQ"]
    for ids in ((p, q), (q, p)):
        r = await (await getattr(s, kind)(*ids))
        assert r.status_code < 300, r.text


@on_postgres
@pytest.mark.parametrize("one,two", [
    *itertools.combinations_with_replacement(STOCK, 2), *itertools.combinations_with_replacement(MONEY, 2),
    *itertools.product(MONEY, BESIDE)])
async def test_two_requests_on_the_same_products_both_go_through(s, one, two):
    p, q = [await product(s.client, s.H, s.loc, qty=900, name=n) for n in "PQ"]
    await _race(s, one, two, p, q)
    for pid in (p, q):
        shelf, layers, moved = await _adds_up(s, pid)
        assert shelf == layers == moved, pid


@pytest.mark.parametrize("kind", MONEY + BESIDE)
async def test_a_till_and_a_balance_are_locked_before_the_stock(s, kind, monkeypatch):
    """A payment holds the till and then the customer; work that took its products first could wait for it
    while it waits for that work. Any database: the locks asked for are noted, not the rows."""
    p, q = [await product(s.client, s.H, s.loc, qty=9, name=n) for n in "PQ"]
    request = await getattr(s, kind)(p, q)
    held, late = [], []

    def noting(module, name, what):
        real = getattr(module, name)

        async def noted(*a, **k):
            held.append(what)
            return await real(*a, **k)
        monkeypatch.setattr(module, name, noted)

    noting(stock_locks, "hold_parts", "stock")
    noting(stock_locks, "hold_balances", "money")
    noting(cash, "lock_accounts", "money")

    def moved(conn, cursor, sql, params, context, many):
        if sql.startswith("SELECT clients.id \nFROM"):      # a customer's row locked on its own
            held.append("money")
        if sql.startswith(("UPDATE accounts", "UPDATE clients", "UPDATE suppliers")):
            if "stock" in held and "money" not in held[:held.index("stock")]:
                late.append(sql)
    event.listen(Engine, "before_cursor_execute", moved)
    try:
        r = await request
    finally:
        event.remove(Engine, "before_cursor_execute", moved)
    assert r.status_code < 300, r.text
    assert not late


# ── the guard itself ─────────────────────────────────────────────────────────────────────────────
def _part(org, pid):
    return Part(id=pid, org_id=org, name=pid)


async def test_a_product_made_in_this_transaction_has_no_place_in_the_order(s):
    """Nobody else can see it yet, so nobody can wait for it. Everything else is still checked."""
    s.db.add_all([_part(s.org, "b-old"), _part(s.org, "c-old")])
    await s.db.commit()
    await stock_locks.hold_parts(s.db, ["b-old"])
    s.db.add(_part(s.org, "z-new"))
    await s.db.flush()
    await stock_locks.hold_parts(s.db, ["z-new"])
    s.db.add(_part(s.org, "a-new"))
    await s.db.flush()
    await stock_locks.hold_parts(s.db, ["a-new"])           # sorts before both
    await stock_locks.hold_parts(s.db, ["c-old"])           # after b-old: fine, whatever z-new is
    await s.db.rollback()
    await stock_locks.hold_parts(s.db, ["c-old"])
    s.db.add(_part(s.org, "a-new"))
    await s.db.flush()
    with pytest.raises(stock_locks.OutOfOrder):
        await stock_locks.hold_parts(s.db, ["a-new", "b-old"])      # the new one is no excuse for the old one


async def test_a_product_made_in_an_undone_savepoint_is_not_ours_any_more(s):
    async with s.db.begin_nested():
        s.db.add(_part(s.org, "k-kept"))
    point = await s.db.begin_nested()
    s.db.add(_part(s.org, "m-gone"))
    await s.db.flush()
    await point.rollback()
    assert set(stock_locks.made(s.db)) == {"k-kept"}
    await s.db.rollback()
    assert not stock_locks.made(s.db)


async def test_the_guard_is_not_taken_for_an_ordinary_error(s):
    """Code that carries on after any error (one row of a file, one job of a list) must not swallow it."""
    p, q = sorted([await product(s.client, s.H, s.loc, qty=9, name=n) for n in "PQ"])
    await stock_locks.hold_parts(s.db, [q])
    with pytest.raises(stock_locks.OutOfOrder):
        try:
            await stock_locks.hold_parts(s.db, [p])
        except Exception:  # noqa: BLE001
            pass
