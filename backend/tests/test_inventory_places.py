"""Someone limited to some locations works with those only, on every route of the inventory area: reading,
printing and changing. The table names every route; a new one fails `test_every_route_is_in_the_table`
until somebody says which place it belongs to."""
import json
from datetime import datetime

import pytest
from sqlalchemy import select, update

from backend.models import (
    Device,
    SerializedItem,
    StockItemBatch,
    StockLevel,
    StockMovement,
    StorageBin,
    Warehouse,
    WarehouseAccess,
)
from backend.tests.inventory_helpers import branch, limited_role, purchase_order, supplier
from backend.tests.secfix_c_helpers import product, shop, staff

RIGHTS = ("can_manage_inventory", "can_create_purchase_orders", "can_approve_purchase_orders", "can_reserve_stock",
          "can_view_purchase_price", "can_edit_products", "can_create_products",
          "can_convert_asset_to_product", "can_convert_product_to_asset")
LIMITS = {
    "location": lambda a, wid: {"location_scope": "selected", "location_ids": [a]},
    "warehouse": lambda a, wid: {"warehouse_scope": "selected", "warehouse_ids": json.dumps([a])},
    "one warehouse": lambda a, wid: {"warehouse_scope": "selected", "warehouse_ids": json.dumps([wid])},
}


class Place:
    """One location with a document of every kind in it."""


async def _place(client, db, H, org, loc, other, part, sup):
    x = Place()
    x.loc, x.other, x.part, x.sup = loc, other, part, sup

    async def made(path, body, key="id"):
        r = await client.post(path, headers=H, json=body)
        assert r.status_code in (200, 201), (path, r.text)
        return r.json()[key]
    line = [{"part_id": part, "qty": 1}]
    x.warehouse = (await db.execute(select(Warehouse.id).where(
        Warehouse.location_id == loc, Warehouse.kind == "product"))).scalars().first()
    x.write_off = await made("/api/stock-docs/write-offs", {"location_id": loc, "lines": line})
    x.write_off_line = (await client.get(f"/api/stock-docs/write-offs/{x.write_off}", headers=H)).json()["lines"][0]["id"]
    x.ret = await made("/api/stock-docs/returns", {"location_id": loc, "supplier_id": sup, "lines": line})
    x.count = await made("/api/stocktake", {"location_id": loc})
    x.bin = await made("/api/bins", {"location_id": loc, "name": f"Bin {loc[:4]}"})
    x.bin2 = await made("/api/bins", {"location_id": loc, "name": f"Other {loc[:4]}"})
    x.po = (await purchase_order(client, H, sup, loc, part))["id"]
    await made("/api/inventory/postings", {"location_id": loc, "lines": [{"part_id": part, "qty": 1, "purchase_price": 5}]},
               "lines_posted")
    from backend.models import Posting
    x.posting = (await db.execute(select(Posting.id).where(Posting.warehouse_id == x.warehouse))).scalars().first()
    x.hold = await made("/api/inventory/reserve", {"part_id": part, "location_id": loc, "qty": 1}, "reservation_id")
    return x


def _adjust(x, **more):
    return {"location_id": x.loc, "qty": 1, "movement_type": "receive", "unit_cost": 5, **more}


# (route, path, body): each is asked about a place the person works at, then about one they don't
ONE = [
    ("GET /api/stock-docs/write-offs/{doc_id}", lambda x: f"/api/stock-docs/write-offs/{x.write_off}", None),
    ("PATCH /api/stock-docs/write-offs/{doc_id}", lambda x: f"/api/stock-docs/write-offs/{x.write_off}", lambda x: {"note": "x"}),
    ("PATCH /api/stock-docs/write-offs/{doc_id}/lines/{line_id}",
     lambda x: f"/api/stock-docs/write-offs/{x.write_off}/lines/{x.write_off_line}", lambda x: {"comment": "x"}),
    ("GET /api/print/write-offs/{doc_id}", lambda x: f"/api/print/write-offs/{x.write_off}", None),
    ("POST /api/stock-docs/write-offs", lambda x: "/api/stock-docs/write-offs",
     lambda x: {"location_id": x.loc, "lines": [{"part_id": x.part, "qty": 1}]}),
    ("DELETE /api/stock-docs/write-offs/{doc_id}", lambda x: f"/api/stock-docs/write-offs/{x.write_off}", None),
    ("GET /api/stock-docs/returns/{return_id}", lambda x: f"/api/stock-docs/returns/{x.ret}", None),
    ("PATCH /api/stock-docs/returns/{return_id}", lambda x: f"/api/stock-docs/returns/{x.ret}", lambda x: {"note": "x"}),
    ("GET /api/print/returns/{doc_id}", lambda x: f"/api/print/returns/{x.ret}", None),
    ("POST /api/stock-docs/returns", lambda x: "/api/stock-docs/returns",
     lambda x: {"location_id": x.loc, "supplier_id": x.sup, "lines": [{"part_id": x.part, "qty": 1}]}),
    ("DELETE /api/stock-docs/returns/{return_id}", lambda x: f"/api/stock-docs/returns/{x.ret}", None),
    ("GET /api/print/stocktakes/{st_id}", lambda x: f"/api/print/stocktakes/{x.count}", None),
    ("POST /api/inventory/parts/{part_id}/adjust", lambda x: f"/api/inventory/parts/{x.part}/adjust", _adjust),
    ("POST /api/inventory/scan-adjust", lambda x: "/api/inventory/scan-adjust", lambda x: _adjust(x, code="PLACES-1")),
    ("POST /api/inventory/parts/bulk-adjust", lambda x: "/api/inventory/parts/bulk-adjust",
     lambda x: {"location_id": x.loc, "rows": [{"part_id": x.part, "delta": 1}]}),
    ("GET /api/inventory/stock-at", lambda x: f"/api/inventory/stock-at?location_id={x.loc}&part_ids={x.part}", None),
    ("POST /api/inventory/postings", lambda x: "/api/inventory/postings",
     lambda x: {"location_id": x.loc, "lines": [{"part_id": x.part, "qty": 1, "purchase_price": 5}]}),
    ("POST /api/inventory/postings/commit", lambda x: "/api/inventory/postings/commit",
     lambda x: {"location_id": x.loc, "rows": [{"part_id": x.part, "qty": 1, "purchase_price": 5}]}),
    ("GET /api/inventory/postings/{posting_id}", lambda x: f"/api/inventory/postings/{x.posting}", None),
    ("DELETE /api/inventory/postings/{posting_id}", lambda x: f"/api/inventory/postings/{x.posting}", None),
    ("POST /api/inventory/reserve", lambda x: "/api/inventory/reserve",
     lambda x: {"part_id": x.part, "location_id": x.loc, "qty": 1}),
    ("POST /api/inventory/reservations/{res_id}/release", lambda x: f"/api/inventory/reservations/{x.hold}/release", lambda x: {}),
    ("GET /api/inventory/reorder-list", lambda x: f"/api/inventory/reorder-list?location_id={x.loc}", None),
    ("POST /api/inventory/reorder-list/draft-pos", lambda x: "/api/inventory/reorder-list/draft-pos",
     lambda x: {"location_id": x.loc, "items": [{"part_id": x.part, "qty": 3, "supplier_id": x.sup}]}),
    ("POST /api/inventory/reorder-forecast/create-pos", lambda x: "/api/inventory/reorder-forecast/create-pos",
     lambda x: {"location_id": x.loc}),
    ("GET /api/inventory/po/{po_id}", lambda x: f"/api/inventory/po/{x.po}", None),
    ("GET /api/inventory/po/{po_id}/receipts", lambda x: f"/api/inventory/po/{x.po}/receipts", None),
    ("GET /api/print/purchase-order/{po_id}", lambda x: f"/api/print/purchase-order/{x.po}", None),
    ("POST /api/inventory/po", lambda x: "/api/inventory/po",
     lambda x: {"supplier_id": x.sup, "location_id": x.loc, "draft": True,
                "lines": [{"part_id": x.part, "qty_ordered": 1, "unit_cost": 5}]}),
    ("PATCH /api/inventory/po/{po_id}", lambda x: f"/api/inventory/po/{x.po}", lambda x: {"expected_at": None}),
    ("GET /api/bins/{bin_id}/contents", lambda x: f"/api/bins/{x.bin}/contents", None),
    ("POST /api/bins", lambda x: "/api/bins", lambda x: {"location_id": x.loc, "name": f"New {x.loc[:4]}"}),
    ("PUT /api/bins/{bin_id}", lambda x: f"/api/bins/{x.bin}", lambda x: {"location_id": x.loc, "name": f"Bin {x.loc[:4]}"}),
    ("POST /api/bins/batches", lambda x: "/api/bins/batches",
     lambda x: {"part_id": x.part, "location_id": x.loc, "unit_cost": 5, "qty": 1}),
    ("POST /api/bins/transfer", lambda x: "/api/bins/transfer",
     lambda x: {"part_id": x.part, "destination_bin_id": x.bin2, "qty": 1}),
    ("DELETE /api/bins/{bin_id}", lambda x: f"/api/bins/{x.bin}", None),
]

# asked only about the other place: what they do at home has tests of its own
AWAY = [(f"POST /api/inventory/po/{{po_id}}/{end}", lambda x, end=end: f"/api/inventory/po/{x.po}/{end}", lambda x, body=body: body)
        for end, body in (("send", {}), ("cancel", {}), ("status", {"status": "ordered"}), ("reject", {"reason": "x"}), ("approve", {}),
                          ("workflow", {"workflow_status": "po_draft"}), ("recost", {"shipment_freight": 5}),
                          ("invoice", {"supplier_invoice_total": 5}), ("receive", {}))] + [
    (f"POST /api/inventory/po/{end}", lambda x, end=end: f"/api/inventory/po/{end}", lambda x: {"po_ids": [x.po, x.po_home]})
    for end in ("group", "merge")]

# lists: what must be in the answer for one's own place, and never for another's
LISTS = [
    ("GET /api/stock-docs/write-offs", "/api/stock-docs/write-offs", "write_off"),
    ("GET /api/stock-docs/returns", "/api/stock-docs/returns", "ret"),
    ("GET /api/bins", "/api/bins", "bin"),
    ("GET /api/inventory/reservations", "/api/inventory/reservations", "hold"),
    ("GET /api/inventory/movements", "/api/inventory/movements", "posting"),
    ("GET /api/inventory/po", "/api/inventory/po", "po"),
]

# routes of the area that answer about the shop as a whole, or whose place has a test of its own
ELSEWHERE = {
    "the product itself: no stock moves": {
        "GET /api/inventory/parts", "GET /api/inventory/parts/{part_id}", "POST /api/inventory/parts",
        "PUT /api/inventory/parts/{part_id}", "GET /api/inventory/scan", "POST /api/inventory/serials/check",
        "POST /api/inventory/import/resolve-products", "POST /api/inventory/postings/preview",
        "POST /api/inventory/postings/extract", "POST /api/inventory/parts/apply-markup", "POST /api/inventory/parts/bulk",
        "POST /api/inventory/parts/merge/preview", "GET /api/inventory/suppliers", "GET /api/inventory/po-charge-types",
        "PUT /api/inventory/po-charge-types"},
    "the product's figures stay as wide as its warehouses (as the product list)": {"GET /api/inventory/parts/{part_id}/stock"},
    "test_the_history_of_a_product": {
        "GET /api/inventory/parts/{part_id}/movements", "GET /api/inventory/parts/{part_id}/batches",
        "GET /api/bins/part/{part_id}/detail", "GET /api/stock-docs/write-offs/suggestions"},
    "test_buying_counts_only_ones_places": {
        "GET /api/inventory/to-order", "GET /api/inventory/purchasing/cockpit", "GET /api/inventory/reorder-forecast"},
    "test_conversions": {"GET /api/inventory/conversions", "GET /api/conversions", "GET /api/conversions/prefill/product/{unit_id}",
                         "POST /api/conversions/product-to-asset"},
    "test_merging_needs_every_place": {"POST /api/inventory/parts/merge"},
    "a shop setting: no stock in it": {"PUT /api/inventory/bar"},
    "its own message goes to the whole shop": {"POST /api/inventory/reorder-digest"},
    "a device is not stock": {"GET /api/conversions/prefill/asset/{device_id}", "DELETE /api/conversions/{conversion_id}"},
    "the place it goes into is checked as an adjustment's": {"POST /api/conversions/asset-to-product"},
    "test_either_end_plans_the_source_sends_the_destination_receives": {
        "GET /api/transfers", "POST /api/transfers", "GET /api/transfers/{tid}", "PUT /api/transfers/{tid}",
        "PATCH /api/transfers/{tid}/status", "POST /api/transfers/{tid}/receive", "POST /api/transfers/{tid}/scan"},
    "test_inventory_summary.py (people with a limit)": {
        "GET /api/inventory/summary"},
    "test_the_orders_a_product_is_on": {"GET /api/inventory/parts/{part_id}/purchase-orders"},
}


def test_every_route_is_in_the_table():
    from backend.routers import bins, conversions, inventory, stock_docs, transfers
    named = {r for r, *_ in ONE + AWAY} | {r for r, *_ in LISTS} | {r for rs in ELSEWHERE.values() for r in rs}
    routes = {f"{m} {r.path}" for mod in (bins, conversions, inventory, stock_docs, transfers)
              for r in mod.router.routes for m in r.methods - {"HEAD"}}
    assert routes - named == set(), "say which place these belong to"


@pytest.fixture
async def two(client, db):
    H, org, a = await shop(client)
    b = await branch(client, H, "Second")
    sup = await supplier(client, H)
    part = await product(client, H, a, qty=50)
    r = await client.put(f"/api/inventory/parts/{part}", headers=H, json={"name": "Cable", "sku": "PLACES-1"})
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/inventory/parts/{part}/adjust", headers=H, json={
        "location_id": b, "qty": 50, "movement_type": "receive", "unit_cost": 5})
    assert r.status_code == 200, r.text
    mine = await _place(client, db, H, org, a, b, part, sup)
    theirs = await _place(client, db, H, org, b, a, part, sup)
    return H, org, mine, theirs


async def _ask(client, S, row, x):
    name, path, body = row
    verb = name.split(" ")[0]
    return await client.request(verb, path(x), headers=S, **({} if body is None else {"json": body(x)}))


@pytest.mark.parametrize("how", list(LIMITS))
async def test_one_place_only(client, db, two, how):
    H, org, mine, theirs = two
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS[how](mine.loc, mine.warehouse)))
    wrong = []
    theirs.po_home = mine.po
    for row in AWAY:
        r = await _ask(client, S, row, theirs)
        if r.status_code not in (403, 404):
            wrong.append((row[0], "elsewhere", r.status_code, r.text[:90]))
    for name, path, attr in LISTS:
        text = (await client.get(path, headers=S)).text
        if getattr(mine, attr) not in text or getattr(theirs, attr) in text:
            wrong.append((name, getattr(mine, attr) in text, getattr(theirs, attr) in text))
    for row in ONE:
        r = await _ask(client, S, row, theirs)
        if r.status_code not in (403, 404):
            wrong.append((row[0], "elsewhere", r.status_code, r.text[:90]))
        r = await _ask(client, S, row, mine)
        if r.status_code >= 300:
            wrong.append((row[0], "at home", r.status_code, r.text[:90]))
    assert not wrong


@pytest.mark.parametrize("who", ["owner", "no limit"])
async def test_without_a_limit_everything_opens(client, db, two, who):
    H, org, mine, theirs = two
    S = H if who == "owner" else (await staff(client, H, await limited_role(db, org, RIGHTS)))[0]
    wrong = []
    for name, path, attr in LISTS:
        text = (await client.get(path, headers=S)).text
        if getattr(mine, attr) not in text or getattr(theirs, attr) not in text:
            wrong.append(name)
    for row in ONE:
        for x in (mine, theirs):
            r = await _ask(client, S, row, x)
            if r.status_code >= 300:
                wrong.append((row[0], r.status_code, r.text[:90]))
    assert not wrong


async def test_the_product_list_still_counts_the_other_branches(client, db, two):
    """Owner's decision: a plain product list says what the whole shop holds."""
    H, org, mine, _theirs = two
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))

    def figures(r):
        return [i["qty_available"] for i in r.json()["items"]]
    for path in ("/api/catalog/products", "/api/inventory/parts"):
        assert figures(await client.get(path, headers=S)) == figures(await client.get(path, headers=H))


@pytest.mark.parametrize("how", list(LIMITS))
async def test_the_history_of_a_product(client, db, two, how):
    H, org, mine, _theirs = two
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS[how](mine.loc, mine.warehouse)))

    async def places(X, path):
        r = (await client.get(path, headers=X)).json()
        return {x["location"] for x in (r if isinstance(r, list) else r["items"])}
    for kind in ("movements", "batches"):
        path = f"/api/inventory/parts/{mine.part}/{kind}"
        assert len(await places(H, path)) == 2
        assert len(await places(S, path)) == 1, kind
    path = f"/api/bins/part/{mine.part}/detail"
    everyone, here = [len((await client.get(path, headers=X)).json()["batches"]) for X in (H, S)]
    assert 0 < here < everyone


async def test_a_busy_branch_does_not_hide_ones_own_history(client, db, two):
    """The newest 200 are the newest of one's own places, not of the shop."""
    H, org, mine, theirs = two
    db.add_all([StockMovement(part_id=mine.part, location_id=theirs.loc, movement_type="receive", qty=1,
                              created_by_id=None) for _ in range(210)])
    await db.commit()
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))
    for path in (f"/api/inventory/parts/{mine.part}/movements", "/api/inventory/movements"):
        r = (await client.get(path, headers=S)).json()
        assert (r if isinstance(r, list) else r["items"]), path


async def test_buying_counts_only_ones_places(client, db, two):
    H, org, mine, theirs = two
    from backend.models import Part
    await db.execute(update(Part).where(Part.id == mine.part).values(min_stock=70))      # 50 or so here, 100 in all
    await db.commit()
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))

    async def low(X):
        return [i["available"] for i in (await client.get("/api/inventory/reorder-list", headers=X)).json()["items"]]
    assert await low(H) == [] and len(await low(S)) == 1
    board = (await client.get("/api/inventory/purchasing/cockpit", headers=S)).json()["buckets"]
    assert theirs.po not in json.dumps(board)
    assert (await client.get("/api/inventory/to-order", headers=S)).status_code == 200
    # the forecast: used at the other branch only, so nothing to buy here
    db.add(StockMovement(part_id=mine.part, location_id=theirs.loc, warehouse_id=theirs.warehouse,
                         movement_type="use", qty=-500))
    await db.commit()

    async def soon(X):
        return len((await client.get("/api/inventory/reorder-forecast", headers=X)).json()["items"])
    assert await soon(H) == 1 and await soon(S) == 0


async def test_the_orders_a_product_is_on(client, db, two):
    H, org, mine, _theirs = two
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))
    path = f"/api/inventory/parts/{mine.part}/purchase-orders"
    assert len((await client.get(path, headers=H)).json()["items"]) == 2
    assert [i["id"] for i in (await client.get(path, headers=S)).json()["items"]] == [mine.po]


async def test_conversions(client, db, two):
    from backend.models import AssetProductConversion
    H, org, mine, theirs = two
    made = {}
    for x in (mine, theirs):
        d = Device(org_id=org, brand="Box", model=x.loc[:6], location_id=x.loc, owner_type="company",
                   converted_to_part_id=x.part)
        u = SerializedItem(org_id=org, part_id=x.part, serial_number=f"SN-{x.loc[:8]}", status="in_stock",
                           location_id=x.loc, warehouse_id=x.warehouse)
        db.add_all([d, u])
        await db.flush()
        c = AssetProductConversion(org_id=org, direction="asset_to_product", part_id=x.part, device_id=d.id,
                                   serialized_item_id=u.id)
        db.add(c)
        await db.flush()
        made[x.loc] = (d.id, u.id, c.id)
    await db.commit()
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))
    for path, at in (("/api/conversions", 2), ("/api/inventory/conversions", 0)):
        assert {i["id"] for i in (await client.get(path, headers=H)).json()["items"]} == {m[at] for m in made.values()}
        assert {i["id"] for i in (await client.get(path, headers=S)).json()["items"]} == {made[mine.loc][at]}
    for loc, ok in ((mine.loc, True), (theirs.loc, False)):
        r = await client.get(f"/api/conversions/prefill/product/{made[loc][1]}", headers=S)
        assert (r.status_code == 200) is ok, r.text
    r = await client.post("/api/conversions/product-to-asset", headers=S, json={"serialized_item_id": made[theirs.loc][1]})
    assert r.status_code == 403


async def test_merging_needs_every_place(client, db, two):
    H, org, mine, _theirs = two
    other = await product(client, H, mine.loc, name="Twin", qty=0)
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](mine.loc, None)))
    body = {"target_id": other, "source_ids": [mine.part]}
    assert (await client.post("/api/inventory/parts/merge", headers=S, json=body)).status_code == 403


# ── transfers: two ends ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", list(LIMITS))
async def test_either_end_plans_the_source_sends_the_destination_receives(client, db, two, how):
    H, org, a, b = two
    c = await branch(client, H, "Third")
    cw = (await db.execute(select(Warehouse.id).where(Warehouse.location_id == c))).scalars().first()

    async def person(loc, wid):
        return (await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS[how](loc, wid))))[0]
    source, dest, stranger = await person(a.loc, a.warehouse), await person(b.loc, b.warehouse), await person(c, cw)
    body = {"from_location_id": a.loc, "to_location_id": b.loc, "lines": [{"part_id": a.part, "qty": 2}]}

    async def code(X, verb, path, sent=None):
        r = await client.request(verb, f"/api/transfers{path}", headers=X, **({} if sent is None else {"json": sent}))
        return r.status_code

    assert await code(stranger, "POST", "", body) == 403
    for X in (source, dest):
        r = await client.post("/api/transfers", headers=X, json=body)
        assert r.status_code == 201, r.text
        t = r.json()["id"]
        assert await code(X, "PUT", f"/{t}", body) == 200
        assert await code(X, "POST", f"/{t}/scan", {"code": "PLACES-1"}) == 200
        assert await code(X, "PATCH", f"/{t}/status", {"status": "canceled"}) == 200
    t = (await client.post("/api/transfers", headers=dest, json=body)).json()["id"]
    for X, seen in ((source, True), (dest, True), (stranger, False)):
        assert (await code(X, "GET", f"/{t}") == 200) is seen
        assert ((await client.get(f"/api/print/transfers/{t}", headers=X)).status_code == 200) is seen
        rows = (await client.get("/api/transfers", headers=X)).json()
        assert (t in [i["id"] for i in rows["items"]]) is seen
        assert rows["total"] == len(rows["items"])
    assert await code(stranger, "PUT", f"/{t}", body) == 403
    may = [(await client.get(f"/api/transfers/{t}", headers=X)).json()["may"] for X in (source, dest)]
    assert may == [{"edit": True, "send": True, "receive": False}, {"edit": True, "send": False, "receive": True}]

    line = (await client.get(f"/api/transfers/{t}", headers=H)).json()["lines"][0]["id"]
    got = {"lines": [{"line_id": line, "qty_received": 2}]}
    for status, by, not_by in (("ready", source, dest), ("in_transit", source, dest), ("received", dest, source),
                               ("completed", dest, source)):
        if status == "received":
            assert await code(source, "POST", f"/{t}/receive", got) == 403
        r = await client.patch(f"/api/transfers/{t}/status", headers=not_by, json={"status": status})
        assert r.status_code == 403 and "Only someone" in r.json()["detail"]["message"], r.text
        assert await code(stranger, "PATCH", f"/{t}/status", {"status": status}) == 403
        r = await client.patch(f"/api/transfers/{t}/status", headers=by, json={"status": status})
        assert r.status_code == 200, (status, r.text)
        if status == "received":
            assert await code(dest, "POST", f"/{t}/receive", got) == 200

    # packed goods go back on the shelf they came from: the source cancels; shipped ones where they land
    for stage, back, ok, no in (("ready", None, source, dest), ("in_transit", a.loc, source, dest),
                                ("in_transit", b.loc, dest, source)):
        t = (await client.post("/api/transfers", headers=H, json=body)).json()["id"]
        for s in ("ready", "in_transit")[:1 if stage == "ready" else 2]:
            assert await code(H, "PATCH", f"/{t}/status", {"status": s}) == 200
        cancel = {"status": "canceled", "return_location_id": back}
        assert await code(no, "PATCH", f"/{t}/status", cancel) == 403
        assert await code(ok, "PATCH", f"/{t}/status", cancel) == 200


async def test_a_warehouse_without_transfers_says_so_and_where_to_change_it(client, db, two):
    H, _org, a, b = two
    body = {"from_location_id": a.loc, "to_location_id": b.loc, "lines": [{"part_id": a.part, "qty": 2}]}
    t = (await client.post("/api/transfers", headers=H, json=body)).json()["id"]
    await db.execute(update(Warehouse).where(Warehouse.id == a.warehouse).values(allowed_actions=["post"]))
    await db.commit()
    for r in (await client.post("/api/transfers", headers=H, json=body),
              await client.patch(f"/api/transfers/{t}/status", headers=H, json={"status": "ready"})):
        assert r.status_code == 403
        assert "doesn't allow transfers" in r.text and "Settings › Warehouses" in r.text


# ── a warehouse deleted since ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["write-offs", "returns"])
async def test_documents_of_a_deleted_warehouse(client, db, two, kind):
    from backend.services import stock_rows
    H, org, a, _b = two
    back = (await client.post("/api/settings/warehouses", headers=H, json={
        "name": "Back room", "kind": "product", "scope": "location", "location_id": a.loc})).json()["id"]
    await stock_rows.add(db, a.part, a.loc, 3, warehouse_id=back)
    await db.commit()
    doc = (await client.post(f"/api/stock-docs/{kind}", headers=H, json={
        "warehouse_id": back, "supplier_id": a.sup, "lines": [{"part_id": a.part, "qty": 3}]})).json()
    assert (await client.delete(f"/api/settings/warehouses/{back}", headers=H)).status_code == 200
    url = f"/api/stock-docs/{kind}/{doc['id']}"
    S, _ = await staff(client, H, await limited_role(db, org, RIGHTS, **LIMITS["location"](a.loc, None)))
    for X in (H, S):
        r = await client.get(url, headers=X)
        assert r.status_code == 200 and r.json()["warehouse_name"] == "Back room"
        assert (await client.patch(url, headers=X, json={"note": "checked"})).json()["note"] == "checked"
        assert doc["id"] in (await client.get(f"/api/stock-docs/{kind}", headers=X)).text

    async def on_hand():
        r = await client.get(f"/api/inventory/stock-at?location_id={a.loc}&part_ids={a.part}", headers=H)
        return r.json()["levels"][a.part]
    had = await on_hand()
    if kind == "write-offs":       # one unit less: it needs a place as well
        line = f"{url}/lines/{doc['lines'][0]['id']}"
        r = await client.patch(line, headers=H, json={"qty": 2})
        assert r.status_code == 409 and r.json()["detail"]["into"] == a.warehouse
        assert (await client.patch(line, headers=H, json={"qty": 4})).status_code == 409      # nothing left there to take
        assert (await client.patch(f"{line}?into={a.warehouse}", headers=H, json={"qty": 2})).status_code == 200
    r = await client.delete(url, headers=S)
    assert r.status_code == 409
    d = r.json()["detail"]
    assert "“Back room” was deleted" in d["message"] and d["into"] == a.warehouse and d["into_name"]
    assert (await client.delete(f"{url}?into={back}", headers=S)).status_code == 409
    assert (await client.delete(f"{url}?into={a.warehouse}", headers=S)).status_code == 200
    assert await on_hand() == had + 3


async def test_a_bin_of_a_deleted_warehouse_takes_nothing_back(client, db, two):
    from backend.services import stock_rows
    _H, org, a, _b = two
    w = Warehouse(org_id=org, name="Gone", kind="product", scope="location", location_id=a.loc)
    db.add(w)
    await db.flush()
    b = StorageBin(org_id=org, location_id=a.loc, warehouse_id=w.id, name="G1", barcode="G1")
    db.add(b)
    await db.flush()
    assert await stock_rows.landing_bin(db, org, a.loc, b.id) == b.id
    from backend.services.dates import now_utc
    w.deleted_at = now_utc()
    await db.flush()
    assert await stock_rows.landing_bin(db, org, a.loc, b.id, warehouse_id=a.warehouse) != b.id


# ── search looks at every record ────────────────────────────────────────────────────────────────
async def test_search_reaches_past_the_newest_page(client, db, two):
    from backend.models import (
        PurchaseReturn,
        PurchaseReturnLine,
        StockTransfer,
        StockTransferLine,
        WriteOff,
        WriteOffLine,
    )
    H, org, a, b = two
    old = await product(client, H, a.loc, name="Seldom seen", qty=0)
    first = StockTransfer(org_id=org, transfer_number="TR-OLD", from_location_id=a.loc, to_location_id=b.loc)
    wo = WriteOff(org_id=org, number="WO-OLD", warehouse_id=a.warehouse, reason="Water")
    rt = PurchaseReturn(org_id=org, number="RT-OLD", warehouse_id=a.warehouse, supplier_id=a.sup)
    db.add_all([first, wo, rt])
    await db.flush()
    db.add_all([StockTransferLine(transfer_id=first.id, part_id=old, qty=1),
                WriteOffLine(write_off_id=wo.id, part_id=old, qty=1, unit_cost=1),
                PurchaseReturnLine(return_id=rt.id, part_id=old, qty=1, unit_cost=1, total=1)])
    await db.commit()
    db.add_all([x for i in range(205) for x in (
        StockTransfer(org_id=org, transfer_number=f"TR-N{i}", from_location_id=a.loc, to_location_id=b.loc),
        WriteOff(org_id=org, number=f"WO-N{i}", warehouse_id=a.warehouse),
        PurchaseReturn(org_id=org, number=f"RT-N{i}", warehouse_id=a.warehouse))])
    await db.commit()
    for path, x, words in (("/api/transfers", first, ("tr-old", "seldom")), ("/api/stock-docs/returns", rt, ("rt-old", "SELDOM")),
                           ("/api/stock-docs/write-offs", wo, ("wo-old", "seldom", "water"))):
        for w in words:
            r = (await client.get(path, headers=H, params={"search": w})).json()
            assert [i["id"] for i in r["items"]] == [x.id] and r["total"] == 1, (path, w)
        got, total = set(), None
        for skip in range(0, 300, 50):
            r = (await client.get(path, headers=H, params={"skip": skip, "limit": 50})).json()
            got |= {i["id"] for i in r["items"]}
            total = r["total"]
        assert len(got) == total >= 206, path


@pytest.mark.parametrize("state,counts", [({}, True), ({"active": False}, False), ({"deleted_at": datetime(2026, 1, 2)}, False),
                                          ({"kind": "asset"}, False)])
async def test_a_branch_counts_when_an_open_product_warehouse_in_it_is_reached(client, db, two, state, counts):
    """The counter's rule (services/till): a closed room, or one for customers' items, opens no branch."""
    H, org, mine, theirs = two
    room = (await client.post("/api/settings/warehouses", headers=H, json={
        "name": "Room", "kind": "product", "scope": "location", "location_id": theirs.loc})).json()["id"]
    if state:
        await db.execute(update(Warehouse).where(Warehouse.id == room).values(**state))
        await db.commit()
    S, _ = await staff(client, H, await limited_role(
        db, org, RIGHTS, warehouse_scope="selected", warehouse_ids=json.dumps([mine.warehouse, room])))
    assert (await client.get(f"/api/inventory/po/{mine.po}", headers=S)).status_code == 200
    assert (await client.get(f"/api/inventory/po/{theirs.po}", headers=S)).status_code == (200 if counts else 403)
    assert (theirs.po in (await client.get("/api/inventory/po", headers=S)).text) is counts
    places = (await client.get("/api/staff/locations?reachable=true", headers=S)).json()["items"]
    assert (theirs.loc in [x["id"] for x in places]) is counts


async def test_someone_named_on_a_warehouse_elsewhere_works_in_that_one_only(client, db):
    """The role has location A; Settings › Warehouses names the person on B's second warehouse."""
    H, org, a = await shop(client)
    b, c = await branch(client, H, "B"), await branch(client, H, "C")
    second = (await client.post("/api/settings/warehouses", headers=H, json={
        "name": "B back room", "kind": "product", "scope": "location", "location_id": b})).json()["id"]
    main = (await db.execute(select(Warehouse.id).where(
        Warehouse.location_id == b, Warehouse.kind == "product", Warehouse.id != second))).scalars().one()
    pid = await product(client, H, a, qty=5)
    from backend.services import stock_rows
    for wid in (main, second):
        await stock_rows.add(db, pid, b, 5, warehouse_id=wid)
        db.add(StockItemBatch(org_id=org, part_id=pid, location_id=b, warehouse_id=wid, unit_cost=10, qty_received=5, qty_remaining=5))
    await db.commit()
    S, eid = await staff(client, H, await limited_role(db, org, ("can_manage_inventory", "can_view_purchase_price"),
                                                       location_scope="selected", location_ids=[a]), location_id=a)
    work = [("/api/stock-docs/write-offs", {"lines": [{"part_id": pid, "qty": 1}]}), ("/api/stocktake", {})]

    async def tries(**where):
        return [(await client.post(u, headers=S, json={**where, **body})).status_code for u, body in work]
    assert await tries(warehouse_id=second) == [403, 403]                  # not named yet
    db.add(WarehouseAccess(warehouse_id=second, employee_id=eid, org_id=org,
                           actions=["post", "writeoff", "transfer", "stocktake"]))
    await db.commit()
    assert await tries(warehouse_id=second) == [201, 201]
    assert await tries(warehouse_id=main) == [403, 403]
    assert await tries(location_id=b) == [403, 403]                        # B's default one isn't theirs
    assert await tries(location_id=c) == [403, 403]
    docs = (await client.get("/api/stock-docs/write-offs", headers=S)).json()["items"]
    assert len(docs) == 1
    r = await client.delete(f"/api/stock-docs/write-offs/{docs[0]['id']}", headers=S)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert dict((await db.execute(select(StockLevel.warehouse_id, StockLevel.qty_available).where(
        StockLevel.part_id == pid, StockLevel.location_id == b))).all()) == {main: 5, second: 5}


async def test_someone_named_on_a_locations_own_warehouse_posts_adjusts_and_moves_there(client, db):
    H, org, a = await shop(client)
    b = await branch(client, H, "B")
    pid = await product(client, H, a, qty=5)
    S, eid = await staff(client, H, await limited_role(db, org, ("can_manage_inventory", "can_view_purchase_price"),
                                                       location_scope="selected", location_ids=[a]), location_id=a)
    wid = (await db.execute(select(Warehouse.id).where(Warehouse.location_id == b, Warehouse.kind == "product"))).scalars().one()
    db.add(WarehouseAccess(warehouse_id=wid, employee_id=eid, org_id=org,
                           actions=["post", "writeoff", "transfer", "stocktake"]))
    await db.commit()
    for path, body, want in (
            (f"/api/inventory/parts/{pid}/adjust", {"location_id": b, "qty": 5, "movement_type": "receive"}, 200),
            ("/api/inventory/postings", {"location_id": b, "lines": [{"part_id": pid, "qty": 1, "purchase_price": 5}]}, 201),
            ("/api/stock-docs/write-offs", {"location_id": b, "lines": [{"part_id": pid, "qty": 1}]}, 201),
            ("/api/stocktake", {"location_id": b}, 201)):
        r = await client.post(path, headers=S, json=body)
        assert r.status_code == want, (path, r.text)
    t = await client.post("/api/transfers", headers=S, json={
        "from_location_id": b, "to_location_id": a, "lines": [{"part_id": pid, "qty": 2}]})
    assert t.status_code == 201, t.text
    r = await client.patch(f"/api/transfers/{t.json()['id']}/status", headers=S, json={"status": "ready"})
    assert r.status_code == 200, r.text
