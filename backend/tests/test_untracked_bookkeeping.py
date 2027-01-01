"""Track inventory switched off and on again while a job uses the product: every unit goes back where it
came from or nowhere, a job never gives back more than it holds, and importing a product sheet doesn't
stand in the way of sales."""
import asyncio
import random

import pytest
from sqlalchemy import func, select

from backend.models import (
    ClientReturnLine,
    OrderLine,
    Part,
    SaleLine,
    SerializedItem,
    StockItemBatch,
    StockLevel,
    StockMovement,
)
from backend.services.revenue import job_figures
from backend.tests import secfix_c_helpers as C
from backend.tests.test_import_centre import _import, _xlsx
from backend.tests.test_untracked_products import _empty, _job, _line, _only, _part, _receive, _set, _supplier, pg_only

pytestmark = pytest.mark.asyncio


async def _back(client, H, oid, pid, qty, restock=True):
    return await client.post("/api/returns", headers=H, json={
        "order_id": oid, "lines": [{"part_id": pid, "qty": qty, "restock": restock}]})


async def _add(client, H, oid, pid, qty, name="Screws"):
    r = await client.post(f"/api/orders/{oid}/lines", headers=H, json={**_line(pid, qty), "cost_price": 4, "description": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["line_id"]


async def _step(client, H, oid, what):
    r = await client.post(f"/api/orders/{oid}/{what}", headers=H, json={"reason": "x"})
    assert r.status_code == 200, r.text


async def _cost(db, oid):
    db.expire_all()
    return (await job_figures(db, [oid]))[oid]["parts_cost"]


@pytest.mark.parametrize("undo", ["line", "archive"])
async def test_a_return_of_uncounted_units_leaves_the_counted_ones(client, db, undo):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc, _line(pid, 2))
    assert (await _back(client, H, oid, pid, 2)).status_code == 201
    assert float((await db.execute(select(ClientReturnLine.uncounted))).scalar_one()) == 2
    await _set(client, H, pid, True)
    await _receive(client, H, pid, loc, 5)
    lid = await _add(client, H, oid, pid, 2)
    assert await C.on_hand(db, pid, loc) == 3
    if undo == "line":
        assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code == 200
    else:
        await _step(client, H, oid, "archive")
    assert await C.on_hand(db, pid, loc) == 5


async def test_units_undone_while_off_are_off_the_job_for_good(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    await _receive(client, H, pid, loc, 2)
    oid = await _job(client, H, loc, _line(pid, 2))
    lid = (await _only(db, oid)).id
    await _set(client, H, pid, False)
    assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code == 200
    await _set(client, H, pid, True)
    await _receive(client, H, pid, loc, 3)
    await _add(client, H, oid, pid, 3)
    assert (await _back(client, H, oid, pid, 5)).status_code == 409
    assert await C.on_hand(db, pid, loc) == 0
    assert (await _back(client, H, oid, pid, 3)).status_code == 201
    assert await C.on_hand(db, pid, loc) == 3 and await _cost(db, oid) == 0


async def test_archived_and_restored_while_off(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    await _receive(client, H, pid, loc, 2)
    oid = await _job(client, H, loc, _line(pid, 2))
    await _set(client, H, pid, False)
    await _step(client, H, oid, "archive")
    await _step(client, H, oid, "restore")
    assert (await _back(client, H, oid, pid, 4)).status_code == 409 and await _cost(db, oid) == 8
    assert (await _back(client, H, oid, pid, 2)).status_code == 201
    assert (await _back(client, H, oid, pid, 1)).status_code == 409 and await _cost(db, oid) == 0


class _Book:
    """What must be true, kept apart from the app. `held` alone says what can still be returned, by the
    rule of a product that is always tracked: up with every unit used, down with every unit returned
    or taken off, never below 0. The rest says where the units are: on the shelf, counted and out
    with the customer, never counted and out, or gone for good (undone while off, or scrapped); and
    per line [qty, waiting, never counted, of the waiting ones: returned before an archive]."""

    def __init__(self):
        self.on, self.archived, self.lines = True, False, {}
        self.came = self.shelf = self.out = self.loose = self.gone = self.held = self.restocked = 0

    def take(self, lid, n):
        q, w, u, r = self.lines.get(lid, (0, 0, 0, 0))
        got = min(n, self.shelf) if self.on else 0
        self.held += got if self.on else n
        self.shelf, self.out = self.shelf - got, self.out + got
        self.loose += 0 if self.on else n
        self.lines[lid] = (q + n, w + n - got, u, r) if self.on else (q + n, w, u + n, r)

    def counted_off(self, n, scrap=False):
        self.out -= n
        if self.on and not scrap:
            self.shelf += n
        else:
            self.gone += n

    def less(self, lid, n):
        q, w, u, r = self.lines[lid]
        waiting = min(n, w)
        left = n - waiting
        self.held = max(0, self.held - left)
        mine = min(left, u, self.loose)                                     # still out, of this line, never counted
        counted = min(left - mine, q - w - u, self.out)                     # still out, of this line, counted
        left -= mine + counted
        others = min(left, self.loose - mine)                               # still out, of the job's other lines
        self.loose -= mine + others
        self.counted_off(counted + min(left - others, self.out - counted))
        self.lines[lid] = (q - n, w - waiting, u - mine - min(left, u - mine), min(r, w - waiting))

    def back(self, n, restock):
        self.held -= n
        self.restocked += n if restock else 0
        counted = min(n, self.out)
        self.counted_off(counted, scrap=not restock)
        self.loose -= n - counted

    def archive(self):
        returned = sum(q - w - u for q, w, u, _r in self.lines.values()) - self.out
        for lid in sorted(self.lines):
            q, w, u, r = self.lines[lid]
            k = min(returned, q - w - u)
            returned -= k
            self.lines[lid] = (q, q - u, u, r + k)
        self.counted_off(self.out)
        self.archived, self.held = True, self.loose

    def restore(self):
        self.archived = False
        if not self.on:
            self.loose += sum(w - r for _q, w, _u, r in self.lines.values())
            self.lines = {lid: (q, 0, u + w, 0) for lid, (q, w, u, _r) in self.lines.items()}
            self.held = self.loose


async def _agree(client, db, H, loc, oid, pid, book, trail):
    db.expire_all()
    assert book.came == book.shelf + book.out + book.gone and book.held == book.out + book.loose, trail
    assert await C.on_hand(db, pid, loc) == book.shelf, trail
    for col in (StockMovement.qty, StockItemBatch.qty_remaining):     # the history and the cost layers say the same
        n = (await db.execute(select(func.coalesce(func.sum(col), 0)).where(col.class_.part_id == pid))).scalar()
        assert float(n) == book.shelf, (col.key, trail)
    lines, noted = {}, 0
    for ln in (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars():
        d = ln.stock_draws or {}
        lines[ln.id] = (float(ln.qty), float(ln.pending_stock or 0), d.get("untracked", 0), d.get("waiting_back", 0))
        noted += d.get("untracked", 0) - d.get("untracked_back", 0)
    assert lines == book.lines and noted == book.loose, (lines, book.lines, noted, book.loose, trail)
    assert 0 <= book.held <= sum(q - w for q, w, _u, _r in lines.values()), trail
    assert await _cost(db, oid) == max(0, 4 * (sum(q for q, *_ in lines.values()) - book.restocked)), trail
    if not book.archived:
        assert (await _back(client, H, oid, pid, book.held + 1)).status_code == 409, trail


@pytest.mark.parametrize("seed", [2, 12, 18, 19])
async def test_any_order_of_changes_keeps_the_count_right(client, db, seed):
    rnd = random.Random(seed)
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    oid = await _job(client, H, loc)
    book, trail = _Book(), []
    for _ in range(45):
        can = ["switch"] * 3 + ["receive"] * (2 * book.on)
        if book.archived:
            can += ["restore"] * 3
        else:
            can += ["add"] * 4 + ["archive"] + (["edit"] * 3 + ["remove"] if book.lines else []) + ["back"] * (3 * (book.held > 0))
        what, n = rnd.choice(can), rnd.randint(1, 4)
        trail.append((what, n))
        if what == "switch":
            if book.on and book.shelf:
                await _empty(client, H, pid, loc, book.shelf)
                book.came, book.shelf = book.came - book.shelf, 0
            waits = book.on and not book.archived and any(w for _q, w, _u, _r in book.lines.values())
            r = await client.put(f"/api/catalog/products/{pid}", headers=H, json={"name": "S", "track_inventory": not book.on})
            assert r.status_code == (409 if waits else 200), (r.text, trail)
            book.on = book.on if waits else not book.on
        elif what == "receive":
            assert (await _receive(client, H, pid, loc, n)).status_code in (200, 201), trail
            book.came, book.shelf = book.came + n, book.shelf + n
        elif what == "add":
            book.take(await _add(client, H, oid, pid, n, name=rnd.choice("abc")), n)
        elif what in ("edit", "remove"):
            lid = rnd.choice(list(book.lines))
            if what == "remove":
                assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code == 200, trail
                book.less(lid, book.lines[lid][0])
                del book.lines[lid]
            else:
                was = book.lines[lid][0]
                r = await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": n})
                assert r.status_code == 200, (r.text, trail)
                if n > was:
                    book.take(lid, n - was)
                elif n < was:
                    book.less(lid, was - n)
        elif what == "back":
            n, restock = min(n, book.held), rnd.random() < 0.8
            trail[-1] = (what, n, restock)
            r = await _back(client, H, oid, pid, n, restock)
            assert r.status_code == 201, (r.text, trail)
            book.back(n, restock)
        else:
            await _step(client, H, oid, what)
            getattr(book, what)()
        await _agree(client, db, H, loc, oid, pid, book, trail)


async def test_other_notes_on_the_line_are_kept_and_never_counted(client, db):
    """order_lines.stock_draws may carry keys that aren't about stock: they survive every step, and the
    line moves exactly the units a line without them does."""
    H, _org, loc = await C.shop(client)
    note = {"client_plan": {"id": "p1", "qty": 7, "layers": [{"batch_id": "x", "qty": 7}]}}

    async def story(extra):
        seen = []
        pid = await _part(client, H, track=True)
        oid = await _job(client, H, loc, _line(pid, 3))            # nothing in stock: all of it waits
        ln = await _only(db, oid)
        lid = ln.id
        ln.stock_draws = extra
        await db.commit()

        async def look(r=None):
            if r is not None:
                assert r.status_code in (200, 201), r.text
            ln = await _only(db, oid)
            mine = dict(ln.stock_draws or {})
            assert {k: mine.pop(k) for k in list(mine) if k == "client_plan"} == (extra or {})
            layers = sum(d["qty"] for d in mine.pop("layers", []))
            seen.append((float(ln.qty), float(ln.pending_stock or 0), layers, mine, await C.on_hand(db, pid, loc), await _cost(db, oid)))

        async def edit(n):
            await look(await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": n}))

        async def step(what):
            await look(await client.post(f"/api/orders/{oid}/{what}", headers=H, json={"reason": "x"}))

        await look()
        assert (await _back(client, H, oid, pid, 1)).status_code == 409      # it holds nothing yet
        await _receive(client, H, pid, loc, 9)
        await look(await client.post(f"/api/orders/{oid}/lines/{lid}/receive-stock", headers=H))
        await edit(5)
        await edit(4)
        await look(await _back(client, H, oid, pid, 1))
        await step("archive")
        await step("restore")
        await edit(1)
        await _empty(client, H, pid, loc, 9)
        await edit(3)
        await step("archive")
        await _set(client, H, pid, False)
        await step("restore")
        await edit(5)
        await edit(4)
        await look(await _back(client, H, oid, pid, 3))
        await step("archive")
        await step("restore")
        await edit(1)
        return seen

    assert await story(note) == await story(None)


async def _story(client, db, *steps, on, stock=0):
    """Do the steps on one job and one product; return [on hand, can one more come back] at the end."""
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H, track=on)
    if stock:
        await _receive(client, H, pid, loc, stock)
    oid, lines = await _job(client, H, loc), {}
    for what, *a in steps:
        if what == "add":
            lines[a[1]] = await _add(client, H, oid, pid, a[0], name=a[1])
        elif what == "back":
            assert (await _back(client, H, oid, pid, a[0])).status_code == 201
        elif what == "qty":
            assert (await client.patch(f"/api/orders/{oid}/lines/{lines[a[0]]}", headers=H, json={"qty": a[1]})).status_code == 200
        elif what == "remove":      # the line that comes first, or last, by id: either may hold the note
            lid = sorted(lines.values())[a[0]]
            assert (await client.delete(f"/api/orders/{oid}/lines/{lid}", headers=H)).status_code == 200
        elif what in ("on", "off"):
            if what == "off" and await C.on_hand(db, pid, loc):
                await _empty(client, H, pid, loc, await C.on_hand(db, pid, loc))
            await _set(client, H, pid, what == "on")
        elif what == "receive":
            await _receive(client, H, pid, loc, a[0])
        else:
            await _step(client, H, oid, what)
    have = await C.on_hand(db, pid, loc)
    return have, (await _back(client, H, oid, pid, 1)).status_code == 201


async def test_a_smaller_quantity_takes_units_still_out_first(client, db):
    cut = ("add", 2, "a"), ("back", 2), ("on",), ("receive", 5), ("add", 2, "a"), ("qty", "a", 2)
    assert await _story(client, db, *cut, on=False) == (5, False)


async def test_a_smaller_quantity_puts_the_serial_units_back(client, db):
    H, _org, loc = await C.shop(client)
    pid = await _part(client, H)
    oid = await _job(client, H, loc)
    lid = await _add(client, H, oid, pid, 2)
    assert (await _back(client, H, oid, pid, 2)).status_code == 201
    await _set(client, H, pid, True)
    assert (await client.post(f"/api/catalog/products/{pid}/serialize", headers=H)).status_code == 200
    r = await client.post("/api/inventory/postings", headers=H, json={"location_id": loc, "lines": [
        {"part_id": pid, "qty": 3, "purchase_price": 4, "serials": ["S1", "S2", "S3"]}]})
    assert r.status_code == 201, r.text
    assert await _add(client, H, oid, pid, 2) == lid

    async def units():
        db.expire_all()
        rows = (await db.execute(select(SerializedItem.status, SerializedItem.order_id).where(SerializedItem.part_id == pid))).all()
        return sorted((s, o == oid) for s, o in rows)

    assert await units() == [("allocated_to_order", True)] * 2 + [("in_stock", False)]
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 3})).status_code == 200
    assert await units() == [("allocated_to_order", True)] + [("in_stock", False)] * 2
    assert await C.on_hand(db, pid, loc) == 2
    assert (await client.patch(f"/api/orders/{oid}/lines/{lid}", headers=H, json={"qty": 2})).status_code == 200
    assert await units() == [("in_stock", False)] * 3 and await C.on_hand(db, pid, loc) == 3


@pytest.mark.parametrize("line", [0, -1])
@pytest.mark.parametrize("on", [True, False])
async def test_removing_either_of_two_lines_leaves_nothing_more_to_return(client, db, line, on):
    steps = ("add", 2, "a"), ("add", 2, "b"), ("back", 2), ("remove", line)
    assert await _story(client, db, *steps, on=on, stock=4 * on) == (4 * on, False)


@pytest.mark.parametrize("off_first", [True, False])
async def test_returned_units_stay_returned_after_archive_and_restore(client, db, off_first):
    end = (("off",), ("archive",)) if off_first else (("archive",), ("off",))
    assert await _story(client, db, ("add", 2, "a"), ("back", 2), *end, ("restore",), on=True, stock=2) == (0, False)
    assert await _story(client, db, ("add", 2, "a"), ("back", 1), *end, ("restore",), ("back", 1), on=True, stock=2) == (0, False)


# ── expiry dates ─────────────────────────────────────────────────────────────
async def test_off_needs_expiry_dates_off_too(client, db):
    H, _org, _loc = await C.shop(client)
    r = await client.post("/api/catalog/products", headers=H, json={"name": "Glue", "sku": "GL", "sell_price": 1, "expiry_tracking": True})
    pid = r.json()["id"]
    url = f"/api/catalog/products/{pid}"
    r = await client.put(url, headers=H, json={"name": "Glue", "track_inventory": False})
    assert r.status_code == 409 and "expiry dates" in r.json()["detail"], r.text
    assert (await client.put(f"/api/inventory/parts/{pid}", headers=H, json={"name": "Glue", "track_inventory": False})).status_code == 409
    sheet = _xlsx([["SKU", "Name", "Track inventory"], ["GL", "Glue", "no"]])
    r = await client.post("/api/catalog/products/import", headers=H, files={"file": ("p.xlsx", sheet, "application/octet-stream")})
    assert r.status_code == 409 and "expiry dates" in r.text, r.text
    db.expire_all()
    assert (await db.get(Part, pid)).track_inventory is True
    r = await client.put(url, headers=H, json={"name": "Glue", "track_inventory": False, "expiry_tracking": False})
    assert r.status_code == 200, r.text
    db.expire_all()
    p = await db.get(Part, pid)
    assert (p.track_inventory, p.expiry_tracking) == (False, False)


# ── imports beside sales ─────────────────────────────────────────────────────
async def _sheet_in(client, H, how, rows):
    head = ["SKU", "Name", "Sell price", "Track inventory"]
    if how == "centre":
        out = await _import(client, H, "products", None, raw=_xlsx([head, *rows]))
        assert not out["counts"]["error"], out
    else:
        r = await client.post("/api/catalog/products/import", headers=H,
                              files={"file": ("p.xlsx", _xlsx([head, *rows]), "application/octet-stream")})
        assert r.status_code == 200 and not r.json()["errors"], r.text


@pg_only
@pytest.mark.parametrize("how", ["sheet", "centre"])
async def test_an_import_that_switches_nothing_waits_for_nobody(client, db, how):
    H, _org, _loc = await C.shop(client)
    pid = await _part(client, H, track=True)
    p = await db.get(Part, pid)
    row = [p.sku, p.name, 12, "yes"]
    await db.commit()
    await db.execute(select(Part.id).where(Part.id == pid).with_for_update(read=True, key_share=True))   # a sale in progress
    await asyncio.wait_for(_sheet_in(client, H, how, [row]), 15)
    await db.rollback()


@pg_only
@pytest.mark.parametrize("how", ["sheet", "centre"])
async def test_an_import_that_switches_products_beside_sales(client, db, how):
    H, org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    full = [await C.product(client, H, loc, name=f"Full {i}", qty=90) for i in range(2)]
    loose = [await _part(client, H) for _ in range(6)]
    named = {pid: names for pid, *names in (await db.execute(select(Part.id, Part.sku, Part.name).where(Part.org_id == org))).all()}
    await db.commit()
    done, answers = [], []

    async def sell(ids):
        while not done:
            r = await client.post("/api/sales", headers=H, json={"account_id": box, "lines": [
                {"kind": "product", "ref_id": p, "description": "x", "qty": 1, "unit_price": 10} for p in ids]})
            answers.append(r.status_code)
            await asyncio.sleep(0)

    async def imports():
        try:
            for i in range(8):
                rows = [[*named[p], 20 + i, "yes" if p in full or i % 2 == 0 else "no"] for p in full + loose]
                rnd.shuffle(rows)
                await _sheet_in(client, H, how, [*rows, [f"extra-{how}-{i}", f"Extra {i}", 1, "yes"]])
        finally:
            done.append(True)

    rnd = random.Random(1)
    ids = sorted(full + loose)
    await asyncio.gather(imports(), sell(ids), sell(ids[::-1]), sell([full[1], full[0]]))
    assert set(answers) <= {201, 409} and 201 in answers, answers


@pg_only
@pytest.mark.parametrize("what", ["sale", "job", "copy", "archive", "return", "till_return", "transfer", "po", "link"])
async def test_several_products_are_held_in_the_order_an_import_takes_them(client, db, what):
    """While an import holds the first product, work on both waits for it with nothing else in hand."""
    H, _org, loc = await C.shop(client)
    box = await C.account(client, H, "Till")
    low, high = sorted([await _part(client, H, track=what == "transfer"), await _part(client, H, track=what == "transfer")])
    lines = [_line(high), _line(low)]
    if what == "transfer":
        for pid in (low, high):
            await _receive(client, H, pid, loc, 5)
    oid = await _job(client, H, loc, *lines)
    sold = (await client.post("/api/sales", headers=H, json={"account_id": box, "lines": lines})).json()["id"]
    sold_lines = dict((await db.execute(select(SaleLine.ref_id, SaleLine.id).where(SaleLine.sale_id == sold))).all())
    far = (await client.post("/api/staff/locations", headers=H, json={"name": "Second"})).json()["id"]
    sid = await _supplier(client, H)
    names = dict((await db.execute(select(Part.id, Part.name).where(Part.id.in_([low, high])))).all())
    plain = await _job(client, H, loc, *[{"line_type": "part", "kind": "custom", "description": names[p], "qty": 1, "unit_price": 5}
                                         for p in (high, low)])
    await db.commit()

    async def hold(pid):
        await db.execute(select(Part.id).where(Part.id == pid).with_for_update(nowait=True))

    await hold(low)
    call = asyncio.create_task({
        "sale": lambda: client.post("/api/sales", headers=H, json={"account_id": box, "lines": lines}),
        "job": lambda: client.post("/api/orders", headers=H, json={"location_id": loc, "complaint": "x", "lines": lines}),
        "copy": lambda: client.post(f"/api/orders/{oid}/duplicate", headers=H, json={}),
        "archive": lambda: client.post(f"/api/orders/{oid}/archive", headers=H, json={"reason": "x"}),
        "return": lambda: client.post("/api/returns", headers=H, json={
            "order_id": oid, "lines": [{"part_id": high, "qty": 1}, {"part_id": low, "qty": 1}]}),
        "till_return": lambda: client.post(f"/api/sales/{sold}/returns", headers=H, json={
            "account_id": box, "lines": [{"line_id": sold_lines[p], "qty": 1} for p in (high, low)]}),
        "transfer": lambda: client.post("/api/transfers", headers=H, json={
            "from_location_id": loc, "to_location_id": far, "lines": [{"part_id": p, "qty": 1} for p in (high, low)]}),
        "po": lambda: client.post("/api/inventory/po", headers=H, json={
            "supplier_id": sid, "location_id": loc, "lines": [{"part_id": p, "qty_ordered": 1, "unit_cost": 3} for p in (high, low)]}),
        "link": lambda: client.post(f"/api/orders/{plain}/create-po", headers=H, json={"supplier_id": sid}),
    }[what]())
    await asyncio.sleep(0.7)
    assert not call.done()
    await hold(high)
    await db.rollback()
    r = await asyncio.wait_for(call, 15)
    # nothing to buy for products without a quantity: the lines are linked, no order is made
    assert r.status_code in (200, 201), r.text


@pg_only
async def test_an_import_undo_locks_products_before_their_stock(client, db):
    H, org, loc = await C.shop(client)
    full, loose = await _part(client, H, track=True), await _part(client, H)
    sku = dict((await db.execute(select(Part.id, Part.sku).where(Part.org_id == org))).all())
    out = await _import(client, H, "products", [["SKU", "Opening stock", "Track inventory"],
                                                [sku[full], 5, "yes"], [sku[loose], None, "yes"]])
    await db.commit()
    await db.execute(select(Part.id).where(Part.id == loose).with_for_update())
    undo = asyncio.create_task(client.post(f"/api/imports/batches/{out['batch_id']}/undo", headers=H))
    await asyncio.sleep(0.7)
    assert not undo.done()
    await db.execute(select(StockLevel.id).where(StockLevel.part_id == full).with_for_update(nowait=True))   # as a sale would
    await db.rollback()
    r = await asyncio.wait_for(undo, 15)
    assert r.status_code == 200, r.text
    assert await C.on_hand(db, full, loc) == 0 and (await db.get(Part, loose)).track_inventory is False
