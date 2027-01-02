"""What Teckli prints, a scanner reads, and the scan opens the right thing: each code is drawn at the
size and dots of a 203 dpi label printer, read back by a barcode reader, and looked up like a scan."""
import os
import re

import pytest
import zxingcpp

VIN, HIN, IMEI = "1HGCM82633A004352", "ABC12345D404", "352099001761481"


def _dots(svg: str, width_mm: float, dpi: int = 203):
    """The code as the printer lays it down: `width_mm` wide, whole dots, black or white."""
    w, h = (float(x) for x in re.search(r"viewBox='0 0 ([\d.]+) ([\d.]+)'", svg).groups())
    s = width_mm / 25.4 * dpi / w
    H, W = round(h * s) + 40, round(w * s) + 40
    img = bytearray(b'\xff' * (H * W))
    for x, y, rw, rh in re.findall(r"<rect x='([\d.]+)' y='([\d.]+)' width='([\d.]+)' height='([\d.]+)' fill='#000'", svg):
        x, y, rw, rh = float(x), float(y), float(rw), float(rh)
        a, b = 20 + round(x * s), 20 + round((x + rw) * s)
        for row in range(20 + round(y * s), 20 + round((y + rh) * s)):
            img[row * W + a:row * W + b] = bytes(b - a)
    return bytes(img), W, H


def _read(svg: str, width_mm: float, name: str):
    img, w, h = _dots(svg, width_mm)
    if os.environ.get("CODES_DIR"):       # to try the same pictures in the phone app's reader
        with open(f"{os.environ['CODES_DIR']}/{name}_{w}x{h}.gray", "wb") as f:
            f.write(img)
    got = zxingcpp.read_barcode(memoryview(img).cast("B", shape=[h, w]))
    assert got is None or got.format != zxingcpp.BarcodeFormat.MicroQRCode, "phone cameras can't read a Micro QR"
    return got.text if got else None


def _svg(html: str) -> str:
    return re.search(r"<svg.*?</svg>", html, re.S).group(0)


async def _scan(client, h, code):
    return (await client.post("/api/scan/resolve", json={"code": code}, headers=h)).json()


async def _template(client, h, body, **kw):
    r = await client.post("/api/documents/templates", json={"name": "T", "doc_type": "work_order", "body_html": body, **kw}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,value", [("vin", VIN), ("hin", HIN), ("imei", IMEI), ("serial", "sn-Ab/12 x"),
                                        ("serial", "S" * 40), ("serial", None)])
async def test_an_item_sticker_opens_its_item(client, tenant, kind, value):
    cid = (await client.post("/api/clients", json={"name": "Ana", "phone": "+15550001"}, headers=tenant)).json()["id"]
    a = (await client.post("/api/assets", json={"client_id": cid, "brand": "X", **({kind: value} if value else {})},
                           headers=tenant)).json()
    s = (await client.get(f"/api/assets/{a['id']}/sticker", params={"number": kind}, headers=tenant)).json()
    text = _read(_svg(s["html"]), 21, f"sticker-{kind}-{len(value or '')}")
    assert text == s["number"]
    hit = await _scan(client, tenant, text)
    assert (hit["type"], hit["id"]) == ("asset", a["id"])


@pytest.mark.asyncio
async def test_a_job_ticket_opens_its_work_order(client, tenant):
    o = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()
    # A ticket prints the barcode about 75 mm wide. 50 mm is the narrowest checked here: at 40 mm a 203 dpi
    # printer rounds some of the (random) job codes to bars this reader can't tell apart, about 1 in 140.
    for var, mm in (("{Barcode}", 50), ("{QR Code}", 20)):
        t = await _template(client, tenant, f"<div>{var}</div>")
        html = (await client.get(f"/api/documents/render/{o['id']}/{t}", headers=tenant)).json()["html"]
        text = _read(_svg(html), mm, "job-" + var.strip("{}").replace(" ", ""))
        hit = await _scan(client, tenant, text)
        assert (hit.get("type"), hit.get("id")) == ("order", o["id"]), (var, text, hit)
    for typed in (o["order_number"], o["order_number"].lower()):
        assert (await _scan(client, tenant, typed)).get("id") == o["id"], typed


@pytest.mark.asyncio
async def test_a_label_template_for_items_opens_the_item(client, tenant):
    cid = (await client.post("/api/clients", json={"name": "Ana", "phone": "+15550001"}, headers=tenant)).json()["id"]
    for var, mm, value in (("{Barcode}", 46, VIN), ("{Barcode}", 46, HIN), ("{QR Code}", 20, "SN-9")):
        kind = {VIN: "vin", HIN: "hin"}.get(value, "serial")
        a = (await client.post("/api/assets", json={"client_id": cid, "brand": "X", kind: value}, headers=tenant)).json()
        t = await _template(client, tenant, f"<div>{var}</div>", page_size="label")
        r = await client.post("/api/documents/render-asset-labels", json={"template_id": t, "asset_ids": [a["id"]]}, headers=tenant)
        text = _read(_svg(r.json()["html"]), mm, f"label-{kind}")
        assert (await _scan(client, tenant, text or "?")).get("id") == a["id"], (var, value, text)


@pytest.mark.asyncio
async def test_scanning_an_item_gives_its_one_open_job(client, tenant, db):
    from sqlalchemy import select

    from backend.models import Order, OrderStatus
    from backend.tests.test_asset_numbers import _limited
    cid = (await client.post("/api/clients", json={"name": "Ana", "phone": "+15550001"}, headers=tenant)).json()["id"]
    a = (await client.post("/api/assets", json={"client_id": cid, "brand": "X", "hin": HIN}, headers=tenant)).json()
    assert (await _scan(client, tenant, HIN))["open_order"] is None

    async def job(**kw):
        r = await client.post("/api/orders", json={"client_id": cid, "device_id": a["id"], **kw}, headers=tenant)
        assert r.status_code in (200, 201), r.text
        return r.json()
    one = await job()
    assert (await _scan(client, tenant, HIN))["open_order"] == {"id": one["id"], "label": one["order_number"]}
    # someone who may only see their own jobs isn't told about another person's
    boss = (await client.get("/api/auth/me", headers=tenant)).json()["id"]
    row = (await db.execute(select(Order).where(Order.id == one["id"]))).scalar_one()
    row.assigned_to_id = boss
    await db.commit()
    tim = await _limited(client, tenant, db, order_scope="own", permissions={"can_view_asset_info": True})
    assert (await _scan(client, tim, HIN))["open_order"] is None
    two = await job()                                             # two open jobs: the item page lists them
    assert (await _scan(client, tenant, HIN))["open_order"] is None
    # finished: only the second is left
    row.status = (await db.execute(select(OrderStatus.key).where(
        OrderStatus.org_id == row.org_id, OrderStatus.is_terminal.is_(True), OrderStatus.is_estimate.isnot(True)))).scalars().first()
    await db.commit()
    assert (await _scan(client, tenant, HIN))["open_order"]["id"] == two["id"]
    row = (await db.execute(select(Order).where(Order.id == two["id"]))).scalar_one()
    row.archived = True                                           # a removed job never opens
    await db.commit()
    assert (await _scan(client, tenant, HIN))["open_order"] is None


# ── December 2026 review: what a senior engineer and a tester found ──────────────────────────────
async def _asset(client, h, **kw):
    cid = (await client.post("/api/clients", json={"name": "Ana", "phone": "+15550001"}, headers=h)).json()["id"]
    r = await client.post("/api/assets", json={"client_id": cid, "brand": "X", **kw}, headers=h)
    assert r.status_code in (200, 201), r.text
    return cid, r.json()


async def _product(client, h, **kw):
    r = await client.post("/api/inventory/parts", json={"name": "Screen", "sell_price": 10, **kw}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _job(client, h, **kw):
    r = await client.post("/api/orders", json=kw, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["0", "000000", "N/A", "---", "XXXX", "unknown", "http://[", "???"])
async def test_a_code_that_is_no_number_opens_nothing(client, tenant, code):
    await _asset(client, tenant, serial="SN-REAL-1")
    await _asset(client, tenant)
    assert (await _scan(client, tenant, code))["matched"] is False
    r = await client.post("/api/assets/scan-resolve", json={"identifier": code}, headers=tenant)
    assert r.status_code < 500 and not (r.json().get("existing") or {}).get("id"), r.text


@pytest.mark.parametrize("text", ["SÉRIE-é9", "Ж-15", "中文1", "²³¹²", "265632586561", "a1234567", "12345", "AB12345678CD"])
def test_a_code_never_prints_as_something_else(text):
    from backend.services.codes import code128_svg, qr_svg
    assert _read(code128_svg(text), 50, "any") == text
    assert _read(qr_svg(text), 21, "anyqr") == text


def test_codes_are_drawn_so_phones_can_read_them():
    from backend.services import barcode_types
    from backend.services.codes import _code128_values, qr_svg
    # zxing-js can't tell a start C beside something dark, and a tilted smallest QR can't be squared up
    assert _code128_values("265632586561")[0] == 104
    assert "viewBox='0 0 87 87'" in qr_svg("A")                   # 25 modules + quiet, not 21
    v = barcode_types.normalize("itf14", "1540014128876")
    assert _read(barcode_types.svg("itf14", v), 60, "itf14") == v


@pytest.mark.asyncio
async def test_an_item_that_was_a_product_and_came_back(client, tenant):
    r = await client.post("/api/assets", json={"owner_type": "company", "brand": "X", "serial": "CONV-1"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    r = await client.post(f"/api/assets/{r.json()['id']}/convert-to-product", json={"sale_price": 50}, headers=tenant)
    assert r.status_code == 201, r.text
    pid = r.json()["part_id"]
    assert (await _scan(client, tenant, "CONV-1"))["id"] == pid
    cid, a = await _asset(client, tenant, serial="CONV-1")
    one = await _job(client, tenant, client_id=cid, device_id=a["id"])
    hit = await _scan(client, tenant, "CONV-1")
    assert (hit["type"], hit["open_order"]["id"]) == ("asset", one["id"])


@pytest.mark.asyncio
async def test_archived_products_give_way_and_take_no_stock(client, tenant, db):
    from sqlalchemy import select

    from backend.models import Location, Part
    old = await _product(client, tenant, sku="ARCH-1")
    row = (await db.execute(select(Part).where(Part.id == old))).scalar_one()
    row.active = False
    await db.commit()
    loc = (await db.execute(select(Location.id).where(Location.org_id == row.org_id))).scalars().first()
    r = await client.post("/api/inventory/scan-adjust", json={"code": "ARCH-1", "location_id": loc, "qty": 1}, headers=tenant)
    assert r.status_code == 409 and "archived" in r.text
    new = await _product(client, tenant, sku="NEW-1", code="ARCH-1")
    assert (await _scan(client, tenant, "ARCH-1"))["id"] == new
    r = await client.post("/api/inventory/scan-adjust", json={"code": "ARCH-1", "location_id": loc, "qty": 1, "unit_cost": 5}, headers=tenant)
    assert r.status_code == 200 and r.json()["part_id"] == new, r.text


@pytest.mark.asyncio
async def test_a_products_makers_number_and_a_bin_in_small_letters_scan(client, tenant, db):
    from sqlalchemy import select

    from backend.models import Location, Part, StorageBin
    pid = await _product(client, tenant, sku="S-1")
    (await db.execute(select(Part).where(Part.id == pid))).scalar_one().mpn = "MPN-77"
    await db.commit()
    assert (await _scan(client, tenant, "mpn-77"))["id"] == pid
    loc = (await db.execute(select(Location))).scalars().first()
    db.add(StorageBin(org_id=loc.org_id, location_id=loc.id, name="Shelf A", barcode="shelf-a", active=True))
    await db.commit()
    assert not (await _scan(client, tenant, "SHELF-A"))["matched"]       # bins are off until the shop turns them on
    await client.put("/api/staff/inventory-settings", json={"enable_bins": True}, headers=tenant)
    hit = await _scan(client, tenant, "SHELF-A")                  # Code 39 has capitals only
    assert (hit["type"], hit["label"]) == ("bin", "Shelf A")


@pytest.mark.asyncio
async def test_a_job_code_is_one_that_scans(client, tenant):
    cid, _ = await _asset(client, tenant)
    a, b = await _job(client, tenant, client_id=cid), await _job(client, tenant, client_id=cid)

    async def put(code):
        return await client.patch(f"/api/orders/{a['id']}/code", json={"barcode": code}, headers=tenant)
    assert (await put("abc-77")).json()["barcode"] == "ABC-77"
    assert (await _scan(client, tenant, "abc-77"))["id"] == a["id"]
    assert (await client.get("/api/documents/by-barcode/abc-77", headers=tenant)).json()["id"] == a["id"]
    assert (await put(b["order_number"])).status_code == 409
    assert (await put("²³¹²")).status_code == 422
    assert (await put("A" * 41)).status_code == 422


@pytest.mark.asyncio
async def test_a_scan_tells_a_narrow_role_nothing_it_may_not_see(client, tenant, db):
    from sqlalchemy import select

    from backend.models import Order
    from backend.tests.test_asset_numbers import _limited
    cid, _ = await _asset(client, tenant, serial="SN-HIDE-1")
    job = await _job(client, tenant, client_id=cid)
    row = (await db.execute(select(Order).where(Order.id == job["id"]))).scalar_one()
    row.assigned_to_id = (await client.get("/api/auth/me", headers=tenant)).json()["id"]
    await db.commit()
    tim = await _limited(client, tenant, db, order_scope="own",
                         permissions={"can_view_asset_info": False, "can_create_tickets": False})
    for code in (job["order_number"], row.barcode, f"/orders?open={job['id']}", "SN-HIDE-1"):
        hit = await _scan(client, tim, code)
        assert hit["matched"] is False and hit["message"] and "id" not in hit and "label" not in hit, (code, hit)
    assert (await client.get(f"/api/documents/by-barcode/{job['order_number']}", headers=tim)).status_code == 404


@pytest.mark.asyncio
async def test_our_label_templates_have_a_label_size_and_fit_it(client, tenant, db):
    from sqlalchemy import select

    from backend.models import DocumentTemplate
    from backend.routers import documents as D
    await client.get("/api/documents/templates", headers=tenant)
    rows = {t.name: t for t in (await db.execute(select(DocumentTemplate))).scalars().all()}
    for name in ("Price tag", "Bin label", "Serial label"):
        assert (rows[name].page_w_mm, rows[name].page_h_mm) == D.LABEL_MM
    # a shop's untouched old price tag is brought up to date; one it changed is left alone
    rows["Price tag"].body_html, rows["Price tag"].page_w_mm, rows["Price tag"].page_h_mm = D._PRICETAG_V1, None, None
    rows["Bin label"].body_html, rows["Bin label"].page_w_mm, rows["Bin label"].page_h_mm = "<b>mine</b>", None, None
    await db.commit()
    await client.get("/api/documents/templates", headers=tenant)
    db.expire_all()
    rows = {t.name: t for t in (await db.execute(select(DocumentTemplate))).scalars().all()}
    assert rows["Price tag"].body_html == D.DEFAULT_PRICETAG_HTML and rows["Price tag"].page_w_mm == 50
    assert rows["Bin label"].body_html == "<b>mine</b>" and rows["Bin label"].page_w_mm is None


@pytest.mark.asyncio
async def test_the_check_in_qr_opens_on_a_phone_and_at_the_counter(client, tenant, monkeypatch):
    from backend.config import settings
    from backend.tests.test_self_checkin import _body, _setup
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://shop.example")
    s = await _setup(client, tenant)
    tok = (await client.post(f"/api/public/checkin/{s['token']}", json=_body(s))).json()["status_token"]
    link = _read((await client.get(f"/api/public/checkin/s/{tok}/qr.svg")).text, 40, "checkin")
    assert link == f"https://shop.example/c/s/{tok}"
    from urllib.parse import quote
    r = await client.get(f"/api/checkins/by-code/{quote(link, safe='')}", headers=tenant)
    assert r.status_code == 200, r.text
