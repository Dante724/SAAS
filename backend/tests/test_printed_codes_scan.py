"""What Tekly prints, a scanner reads, and the scan opens the right thing: each code is drawn at the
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
    for var, mm in (("{Barcode}", 40), ("{QR Code}", 20)):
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
