"""Two warehouses at one location: every unit and the cost it carries stay in the same one."""
import random

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update

from backend.models import Organisation, Part, StockItemBatch, StockLevel, StockMovement
from backend.tests.inventory_helpers import branch, supplier
from backend.tests.secfix_c_helpers import account, product, shop


@pytest_asyncio.fixture
async def w(client, db):
    H, org, loc = await shop(client)
    r = await client.post("/api/settings/warehouses", headers=H, json={
        "name": "Back", "kind": "product", "scope": "location", "location_id": loc})
    await db.execute(update(Organisation).where(Organisation.id == org).values(inv_enable_bins=True))
    await db.commit()
    back = r.json()["id"]
    bins = {}
    for key, wid in (("front", None), ("back", back)):
        b = await client.post("/api/bins", headers=H, json={"location_id": loc, "name": key, "warehouse_id": wid})
        assert b.status_code == 201, b.text
        bins[key] = b.json()["id"]
    return {"client": client, "db": db, "H": H, "org": org, "loc": loc, "back": back, "bins": bins,
            "sup": await supplier(client, H), "box": await account(client, H, "Box")}


async def _call(w, method, path, body=None, ok=True):
    from backend.services import ratelimit
    ratelimit._HITS.clear()
    r = await w["client"].request(method, path, headers=w["H"], **({} if body is None else {"json": body}))
    assert r.status_code < 500, (path, body, r.text)
    if ok:
        assert r.status_code < 300, (path, body, r.text)
    return r


async def _places(w, pid=None):
    """({(product, location, warehouse): units on the shelf}, the same for the cost layers)."""
    w["db"].expire_all()
    out = []
    for model, qty in ((StockLevel, StockLevel.qty_available), (StockItemBatch, StockItemBatch.qty_remaining)):
        q = select(model.part_id, model.location_id, model.warehouse_id, func.sum(qty)).where(
            model.org_id == w["org"]).group_by(model.part_id, model.location_id, model.warehouse_id)
        out.append({(p, lo, wh): round(float(n), 4) for p, lo, wh, n in (await w["db"].execute(q)).all()
                    if abs(float(n)) > 1e-6 and pid in (None, p)})
    return out


async def _in_back(w, pid) -> float:
    shelf, layers = await _places(w, pid)
    assert shelf == layers
    return shelf.get((pid, w["loc"], w["back"]), 0.0)


async def _stock_back(w, pid, qty=5, cost=10.0, loose=True):
    """Put units in the second warehouse: into its bin, or (loose) found there by a count."""
    if not loose:
        await _call(w, "POST", f"/api/inventory/parts/{pid}/adjust", {
            "location_id": w["loc"], "qty": qty, "movement_type": "receive", "unit_cost": cost,
            "bin_id": w["bins"]["back"]})
        return
    from backend.services import stock_rows
    await stock_rows.add(w["db"], pid, w["loc"], qty, warehouse_id=w["back"])
    w["db"].add(StockItemBatch(org_id=w["org"], part_id=pid, location_id=w["loc"], warehouse_id=w["back"],
                               unit_cost=cost, qty_received=qty, qty_remaining=qty))
    await w["db"].commit()


async def _count(w, pid, counted, **where):
    st = (await _call(w, "POST", "/api/stocktake", {"location_id": w["loc"], "warehouse_id": w["back"], **where})).json()["id"]
    lines = (await _call(w, "GET", f"/api/stocktake/{st}")).json()["lines"]
    line = next(x for x in lines if x["part_id"] == pid)
    await _call(w, "PATCH", f"/api/stocktake/{st}/lines/{line['id']}", {"counted_qty": counted})
    await _call(w, "POST", f"/api/stocktake/{st}/post", {"uncounted": "keep"})
    return line


@pytest.mark.parametrize("counted", [7, 3])
async def test_a_count_of_the_second_warehouse_changes_only_it(w, counted):
    pid = await product(w["client"], w["H"], w["loc"], qty=20)
    await _stock_back(w, pid)
    assert (await _count(w, pid, counted))["system_qty"] == 5
    assert await _in_back(w, pid) == counted


async def test_a_count_of_an_empty_second_warehouse_lists_nothing_from_the_first(w):
    await product(w["client"], w["H"], w["loc"], qty=20)
    st = (await _call(w, "POST", "/api/stocktake", {"location_id": w["loc"], "warehouse_id": w["back"]})).json()
    assert st["lines"] == 0


async def test_stock_adjusted_into_a_bin_is_in_the_bins_warehouse(w):
    pid = await product(w["client"], w["H"], w["loc"], qty=0)
    await _stock_back(w, pid, loose=False)
    assert await _in_back(w, pid) == 5


async def test_goods_a_customer_brings_back_go_to_the_warehouse_they_left(w):
    pid = await product(w["client"], w["H"], w["loc"], qty=0)
    await _stock_back(w, pid)
    sell = {"account_id": w["box"], "location_id": w["loc"],
            "lines": [{"kind": "product", "ref_id": pid, "qty": 3, "unit_price": 50}]}
    sale = (await _call(w, "POST", "/api/sales", sell)).json()
    sid = sale.get("id") or sale.get("sale_id")
    assert await _in_back(w, pid) == 2
    line = (await _call(w, "GET", f"/api/sales/{sid}")).json()["lines"][0]["id"]
    await _call(w, "POST", f"/api/sales/{sid}/returns", {"lines": [{"line_id": line, "qty": 2}], "account_id": w["box"]})
    assert await _in_back(w, pid) == 4
    sale = (await _call(w, "POST", "/api/sales", sell)).json()
    await _call(w, "DELETE", f"/api/sales/{sale.get('id') or sale.get('sale_id')}")
    assert await _in_back(w, pid) == 4


async def test_a_part_taken_off_a_job_goes_back_to_the_warehouse_it_left(w):
    pid = await product(w["client"], w["H"], w["loc"], qty=0)
    await _stock_back(w, pid)
    order, line = await _job(w, pid, 3)
    assert await _in_back(w, pid) == 2
    await _call(w, "DELETE", f"/api/orders/{order}/lines/{line}")
    assert await _in_back(w, pid) == 5


async def test_a_canceled_transfer_goes_back_to_the_warehouse_it_left(w):
    away = await branch(w["client"], w["H"], "Away")
    pid = await product(w["client"], w["H"], w["loc"], qty=0)
    await _stock_back(w, pid)
    t = (await _call(w, "POST", "/api/transfers", {"from_location_id": w["loc"], "to_location_id": away,
                                                   "lines": [{"part_id": pid, "qty": 4}]})).json()["id"]
    await _call(w, "PATCH", f"/api/transfers/{t}/status", {"status": "ready"})
    await _call(w, "PATCH", f"/api/transfers/{t}/status", {"status": "canceled"})
    assert await _in_back(w, pid) == 5


@pytest.mark.parametrize("step", ["ready", "in_transit", "received", "completed"])
async def test_every_movement_of_a_transfer_names_its_warehouse(w, step):
    """Canceled at any point, or arrived: into the second warehouse's bin, which is what the history says."""
    away = await branch(w["client"], w["H"], "Away")
    pid = await product(w["client"], w["H"], w["loc"], qty=0)
    await _stock_back(w, pid, loose=False)
    t = (await _call(w, "POST", "/api/transfers", {"from_location_id": w["loc"], "to_location_id": away,
                                                   "lines": [{"part_id": pid, "qty": 4}]})).json()["id"]
    steps = ["ready", "in_transit", "received", "completed"]
    for s in steps[:steps.index(step) + 1]:
        await _call(w, "PATCH", f"/api/transfers/{t}/status", {"status": s})
    if step != "completed":
        await _call(w, "PATCH", f"/api/transfers/{t}/status", {"status": "canceled", "return_location_id": w["loc"]})
        assert await _in_back(w, pid) == 5
    moved = (await w["db"].execute(select(StockMovement.location_id, StockMovement.warehouse_id, func.sum(StockMovement.qty)).where(
        StockMovement.part_id == pid, StockMovement.qty != 0).group_by(StockMovement.location_id, StockMovement.warehouse_id))).all()
    shelf, _layers = await _places(w, pid)
    assert {(pid, lo, wh): float(n) for lo, wh, n in moved if n} == shelf


async def test_an_undone_document_refills_its_own_warehouses_layers(w):
    pid = await product(w["client"], w["H"], w["loc"], qty=5)
    await _stock_back(w, pid)
    docs = [(await _call(w, "POST", "/api/stock-docs/write-offs", {**at, "lines": [{"part_id": pid, "qty": 4}]})).json()["id"]
            for at in ({"warehouse_id": w["back"]}, {"location_id": w["loc"]})]
    await _call(w, "DELETE", f"/api/stock-docs/write-offs/{docs[0]}")
    assert await _in_back(w, pid) == 5


async def test_a_count_lists_an_archived_product_only_while_some_of_it_is_here(w):
    a, b, left, empty = [await product(w["client"], w["H"], w["loc"], qty=n, name=name)
                         for n, name in ((3, "Cable"), (2, "Cable two"), (1, "Old, one left"), (0, "Empty"))]
    await _call(w, "POST", "/api/inventory/parts/merge", {"target_id": a, "source_ids": [b]})
    await w["db"].execute(update(Part).where(Part.id == left).values(active=False))
    await w["db"].commit()
    await _call(w, "POST", f"/api/inventory/parts/{empty}/adjust", {"location_id": w["loc"], "qty": 1, "movement_type": "receive"})
    await _call(w, "POST", "/api/stock-docs/write-offs", {"location_id": w["loc"], "lines": [{"part_id": empty, "qty": 1}]})
    st = (await _call(w, "POST", "/api/stocktake", {"location_id": w["loc"]})).json()["id"]
    lines = (await _call(w, "GET", f"/api/stocktake/{st}")).json()["lines"]
    assert {ln["part_id"]: ln["system_qty"] for ln in lines} == {a: 5, left: 1, empty: 0}


async def test_merged_products_keep_their_units_where_they_are(w):
    a = await product(w["client"], w["H"], w["loc"], qty=3)
    b = await product(w["client"], w["H"], w["loc"], qty=2, name="Cable two")
    await _stock_back(w, b)
    await _call(w, "POST", "/api/inventory/parts/merge", {"target_id": a, "source_ids": [b]})
    assert await _in_back(w, a) == 5


async def _job(w, pid, qty):
    cid = (await _call(w, "POST", "/api/clients", {"name": "Cara"})).json()["id"]
    order = (await _call(w, "POST", "/api/orders", {"client_id": cid, "location_id": w["loc"], "complaint": "x"})).json()["id"]
    await _call(w, "POST", f"/api/orders/{order}/lines", {
        "kind": "product", "line_type": "part", "ref_id": pid, "description": "x", "qty": qty, "unit_price": 30})
    return order, (await _call(w, "GET", f"/api/orders/{order}")).json()["lines"][0]["id"]


class _Shop:
    """Random work on one shop's stock; refusals (not enough stock) are part of it."""

    def __init__(self, w, rng, parts, away, kit):
        self.w, self.rng, self.parts, self.away, self.kit = w, rng, parts, away, kit
        self.docs, self.trs, self.jobs, self.sales = [], [], [], []

    def part(self):
        return self.rng.choice(self.parts)

    def qty(self):
        return self.rng.choice([1, 2, 3, 4])

    async def go(self, method, path, body=None):
        r = await _call(self.w, method, path, body, ok=False)
        return r.json() if r.status_code < 300 else None

    async def receive(self):
        where = self.rng.choice([{}, {}, {"bin_id": self.w["bins"]["front"]}, {"bin_id": self.w["bins"]["back"]}])
        await self.go("POST", f"/api/inventory/parts/{self.part()}/adjust", {
            "location_id": self.w["loc"], "qty": self.qty() + 2, "movement_type": "receive",
            "unit_cost": self.rng.choice([0, 3, 12.3456, 20]), **where})

    async def order_in(self):
        po = await self.go("POST", "/api/inventory/po", {"supplier_id": self.w["sup"], "location_id": self.w["loc"], "lines": [
            {"part_id": self.part(), "qty_ordered": self.qty(), "unit_cost": self.rng.choice([5, 9.99])}]})
        await self.go("POST", f"/api/inventory/po/{po['id']}/receive", {
            "lines": [], "bin_id": self.rng.choice([None, *self.w["bins"].values()])})

    async def document(self):
        kind = self.rng.choice(["write-offs", "returns"])
        d = await self.go("POST", f"/api/stock-docs/{kind}", {
            **self.rng.choice([{"location_id": self.w["loc"]}, {"warehouse_id": self.w["back"]}]),
            "supplier_id": self.w["sup"], "lines": [{"part_id": self.part(), "qty": self.qty()}]})
        if d:
            self.docs.append((kind, d["id"], d["lines"][0]["id"]))

    async def undo(self):
        if self.docs:
            kind, did, _ln = self.docs.pop(self.rng.randrange(len(self.docs)))
            await self.go("DELETE", f"/api/stock-docs/{kind}/{did}")

    async def correct(self):
        for kind, did, ln in self.docs[-1:]:
            if kind == "write-offs":
                await self.go("PATCH", f"/api/stock-docs/{kind}/{did}/lines/{ln}", {"qty": self.qty()})

    async def transfer(self):
        ends = [self.w["loc"], self.away]
        self.rng.shuffle(ends)
        t = await self.go("POST", "/api/transfers", {"from_location_id": ends[0], "to_location_id": ends[1],
                                                     "lines": [{"part_id": self.part(), "qty": self.qty()}]})
        self.trs.append([t["id"], "draft"])

    async def move_on(self):
        if not self.trs:
            return
        t = self.rng.choice(self.trs)
        new = "canceled" if self.rng.random() < .25 else {
            "draft": "ready", "ready": "in_transit", "in_transit": "received", "received": "completed"}[t[1]]
        if await self.go("PATCH", f"/api/transfers/{t[0]}/status", {"status": new, "return_location_id": self.w["loc"]}):
            t[1] = new
            if new in ("canceled", "completed"):
                self.trs.remove(t)

    async def sell(self):
        line = {"kind": "product", "ref_id": self.part(), "qty": self.qty(), "unit_price": 50}
        s = await self.go("POST", "/api/sales", {"location_id": self.w["loc"], "account_id": self.w["box"], "lines": [line]})
        if s:
            self.sales.append(s.get("id") or s.get("sale_id"))

    async def sale_back(self):
        if self.sales:
            sid = self.sales.pop()
            if self.rng.random() < .5:
                await self.go("DELETE", f"/api/sales/{sid}")
                return
            ln = (await self.go("GET", f"/api/sales/{sid}"))["lines"][0]
            await self.go("POST", f"/api/sales/{sid}/returns", {"lines": [{"line_id": ln["id"], "qty": 1}],
                                                                "account_id": self.w["box"]})

    async def work(self):
        if self.rng.random() < .5 and self.jobs:
            order, line = self.jobs.pop()
            await self.go("DELETE", f"/api/orders/{order}/lines/{line}")
        else:
            self.jobs.append(await _job(self.w, self.part(), self.qty()))

    async def kit_on_a_job(self):
        order, _line = await _job(self.w, self.part(), 1)
        made = await self.go("POST", f"/api/orders/{order}/lines", {
            "kind": "bundle", "line_type": "part", "ref_id": self.kit, "description": "Kit", "qty": 1, "unit_price": 50})
        for ln in (await self.go("GET", f"/api/orders/{order}"))["lines"] if made else []:
            if ln.get("bundle_group_id"):
                self.jobs.append((order, ln["id"]))

    async def count(self):
        st = await self.go("POST", "/api/stocktake", {"location_id": self.w["loc"], "by_bin": self.rng.random() < .4,
                                                      "warehouse_id": self.rng.choice([None, self.w["back"]])})
        for ln in (await self.go("GET", f"/api/stocktake/{st['id']}"))["lines"]:
            await self.go("PATCH", f"/api/stocktake/{st['id']}/lines/{ln['id']}", {
                "counted_qty": max(0, (ln["system_qty"] or 0) + self.rng.choice([0, 1, 2, -1]))})
        await self.go("POST", f"/api/stocktake/{st['id']}/post", {"uncounted": "keep"})

    async def move_bin(self):
        a, b = self.rng.choice([(None, "back"), (None, "front"), ("back", "front"), ("front", "back")])
        await self.go("POST", "/api/bins/transfer", {
            "part_id": self.part(), "location_id": self.w["loc"], "qty": 1,
            "source_bin_id": self.w["bins"].get(a), "destination_bin_id": self.w["bins"][b]})


@pytest.mark.parametrize("seed", range(6))
async def test_shelf_and_cost_layers_agree_in_every_warehouse_after_every_step(w, seed):
    rng = random.Random(seed)
    parts = [await product(w["client"], w["H"], w["loc"], qty=6, name=f"P{i}") for i in range(4)]
    for p in parts[:2]:
        await _stock_back(w, p, qty=8)
    kit = (await _call(w, "POST", "/api/bundles", {"name": "Kit", "price": 50, "price_mode": "fixed", "components": [
        {"ref_type": "product", "ref_id": parts[0], "qty": 2}, {"ref_type": "product", "ref_id": parts[1], "qty": 1}]})).json()["id"]
    work = _Shop(w, rng, parts, await branch(w["client"], w["H"], "Away"), kit)
    steps = [work.receive, work.order_in, work.document, work.document, work.undo, work.correct, work.transfer, work.move_on,
             work.move_on, work.move_on, work.sell, work.sell, work.sale_back, work.work, work.work, work.kit_on_a_job,
             work.count, work.move_bin]
    for n in range(45):
        step = rng.choice(steps)
        await step()
        if n == 30:
            gone = parts.pop()
            await _call(w, "POST", "/api/inventory/parts/merge", {"target_id": parts[0], "source_ids": [gone]}, ok=False)
        shelf, layers = await _places(w)
        assert shelf == layers, (seed, n, step.__name__)
    assert (await w["db"].execute(select(func.count()).select_from(Part).where(Part.org_id == w["org"]))).scalar() == 4
