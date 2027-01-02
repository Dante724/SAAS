"""Two requests moving the same two products, named in a different order, both go through.

The races run on Postgres only (SQLite has no row locks): every pair in both orders, RACE_ROUNDS each. The
order itself is checked everywhere: `stock_locks.STRICT` refuses a request that locks out of order."""
import asyncio
import itertools
import os
import uuid

import pytest
from sqlalchemy import func, select, update

from backend.models import OrderLine, Posting, PurchaseOrder, StockItemBatch, StockLevel, StockMovement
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

    def go(self, method, path, body=None):
        return self.client.request(method, path, headers=self.H, **({} if body is None else {"json": body}))

    @staticmethod
    def _id(s):
        return s.get("id") or s.get("sale_id")

    def _sale_body(self, ids):
        return {"location_id": self.loc, "account_id": self.box,
                "lines": [{"kind": "product", "ref_id": x, "qty": 1, "unit_price": 50} for x in ids]}

    async def sale(self, *ids):
        return self.go("POST", "/api/sales", self._sale_body(ids))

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

    async def receive(self, *ids):
        po = await self.ok("POST", "/api/inventory/po", {"supplier_id": self.sup, "location_id": self.loc, "lines": [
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
            "location_id": self.loc, "lines": [{"part_id": x, "qty": 1, "purchase_price": 9} for x in ids]})
        doc = (await self.db.execute(select(Posting.id).where(Posting.org_id == self.org).order_by(
            Posting.created_at.desc()))).scalars().first()
        return self.go("DELETE", f"/api/inventory/postings/{doc}")


KINDS = [k for k in vars(Shop) if not k.startswith("_") and k not in ("ok", "go")]


@pytest.fixture
async def s(client, db):
    H, org, loc = await shop(client)
    cid = (await client.post("/api/clients", json={"name": "Ann"}, headers=H)).json()["id"]
    return Shop(client, db, H, org, loc, await branch(client, H, "B"), await account(client, H, "Box"),
                await supplier(client, H), cid)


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
@pytest.mark.parametrize("one,two", list(itertools.combinations_with_replacement(KINDS, 2)))
async def test_two_requests_on_the_same_products_both_go_through(s, one, two):
    p, q = [await product(s.client, s.H, s.loc, qty=900, name=n) for n in "PQ"]
    await _race(s, one, two, p, q)
    for pid in (p, q):
        shelf, layers, moved = await _adds_up(s, pid)
        assert shelf == layers == moved, pid
