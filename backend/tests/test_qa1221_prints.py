"""QA 21 Dec 2026, prints and receipts (L2, L3, L4, L5), plus what puts them past Orderry's:

- L4: a sale receipt's line amounts had no currency and a split payment didn't say how it was paid.
  Lines now carry the job line's variables (discount, warranty, serials…), and the receipt lists
  each payment, who served, and a scannable barcode. Orderry's sales receipt has no payment method.
- L2: the job's "Invoice" print had no invoice number and no technician; the invoice PDF had no
  technician.
- L3: a job layout printed against an invoice left {Order Status}, {Asset Brand}… on the page.
  An invoice that bills one job fills the job's fields (Orderry's rule); any known field a document
  has no value for prints blank.
- L5: the bench sticker's barcode comes from /order-barcode."""
import re
import uuid

import pytest
from sqlalchemy import select

from backend.models import DocumentTemplate

RAW = re.compile(r"\{[A-Z][A-Za-z ]+\}")       # an unfilled {Placeholder}


async def _register(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Fix-It", "name": "Owner Olga", "email": f"pr-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _box(client, H, name, option):
    r = await client.post("/api/cash/accounts", json={"name": name, "payment_option": option}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _sym(client, H):
    r = await client.post("/api/documents/preview", json={"body_html": "<p>[{Currency}]</p>",
                                                         "doc_type": "receipt"}, headers=H)
    return re.search(r"\[(.*?)\]", r.json()["html"]).group(1)


async def _receipt(client, H, sale_id):
    r = await client.get(f"/api/documents/render-sale/{sale_id}", headers=H)
    assert r.status_code == 200, r.text
    return r.json()["html"]


@pytest.mark.asyncio
async def test_sale_receipt_lists_lines_with_money_payments_seller_and_barcode(client):
    H = await _register(client)
    cash, card = await _box(client, H, "Till", "cash"), await _box(client, H, "Card", "card")
    r = await client.post("/api/sales", json={"lines": [
        {"kind": "service", "description": "Screen fit", "qty": 1, "unit_price": 1000, "discount": 10},
        {"kind": "service", "description": "Case", "qty": 2, "unit_price": 50}],
        "payments": [{"account_id": cash, "amount": 400, "cash_tendered": 400},
                     {"account_id": card, "amount": 600}]}, headers=H)
    assert r.status_code == 201, r.text
    sale = r.json()
    html = await _receipt(client, H, sale["id"])
    sym = await _sym(client, H)
    assert f"{sym}900.00" in html and f"{sym}100.00" in html      # line amounts carry the currency
    assert f"{sym}{sym}" not in html                              # the total doesn't print it twice
    assert "−10%" in html                                         # the line's discount, under it
    assert "Till" in html and f"{sym}400.00" in html and "Card" in html and f"{sym}600.00" in html
    assert "Served by Owner Olga" in html
    assert "<svg" in html and sale["sale_number"] in html          # scannable receipt number
    assert not RAW.search(html), RAW.findall(html)
    assert "Customer:" not in html and "Tax ID" not in html        # blank lines are left out


@pytest.mark.asyncio
async def test_unpaid_sale_receipt_has_no_payment_lines(client):
    H = await _register(client)
    sale = (await client.post("/api/sales", json={"lines": [
        {"kind": "service", "description": "Diagnosis", "qty": 1, "unit_price": 250}]}, headers=H)).json()
    html = await _receipt(client, H, sale["id"])
    assert "Not paid yet" in html and "Paid by" not in html
    assert not RAW.search(html), RAW.findall(html)


@pytest.mark.asyncio
async def test_untouched_default_receipt_and_invoice_are_upgraded_edited_ones_kept(client, db):
    from backend.routers import documents as d
    H = await _register(client)
    await client.get("/api/documents/templates", headers=H)       # seeds the defaults
    me = (await client.get("/api/auth/me", headers=H)).json()
    rows = {t.name: t for t in (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == me["org_id"]))).scalars().all()}
    from backend.services.ai import DOC_PRESETS, _assemble
    blocks = ["header"] + [b for b in DOC_PRESETS["invoice_detailed"]["blocks"] if b not in ("header", "invoice_header")]
    from backend.services.ai import _ITEMS_HTML, ITEMS_HTML_V1
    old_invoice = (_assemble(blocks[:1]) + d._INVOICE_LEAD_V1 + _assemble(blocks[1:])).replace(_ITEMS_HTML, ITEMS_HTML_V1)
    assert ITEMS_HTML_V1 in old_invoice                           # the items table every shop was seeded with
    rows["Sales receipt"].body_html = d._SALE_RECEIPT_V1          # as every shop had it
    rows["Invoice"].body_html = old_invoice
    rows["Work order"].body_html = "<p>Mine {Order Number}</p>"    # a shop's own: never touched
    await db.commit()
    await client.get("/api/documents/templates", headers=H)
    db.expire_all()
    got = {t.name: t.body_html for t in (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == me["org_id"]))).scalars().all()}
    assert got["Sales receipt"] == d.DEFAULT_SALE_RECEIPT_HTML
    assert "{Invoice Number}" in got["Invoice"] and "Technician" in got["Invoice"]
    assert _ITEMS_HTML in got["Invoice"] and ITEMS_HTML_V1 not in got["Invoice"]
    assert got["Work order"] == "<p>Mine {Order Number}</p>"
    # one changed by even a character stays the shop's
    rows = {t.name: t for t in (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == me["org_id"]))).scalars().all()}
    rows["Sales receipt"].body_html = d._SALE_RECEIPT_V1 + " "
    await db.commit()
    await client.get("/api/documents/templates", headers=H)
    db.expire_all()
    kept = (await db.execute(select(DocumentTemplate.body_html).where(
        DocumentTemplate.org_id == me["org_id"], DocumentTemplate.name == "Sales receipt"))).scalar_one()
    assert kept == d._SALE_RECEIPT_V1 + " "


async def _job(client, H):
    me = (await client.get("/api/auth/me", headers=H)).json()
    cid = (await client.post("/api/clients", json={"name": "Ravi Kumar"}, headers=H)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "complaint": "Cracked screen",
                                                 "assigned_to_id": me["id"]}, headers=H)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", json={"line_type": "labour", "kind": "service",
                                                       "description": "Screen swap", "qty": 1, "unit_price": 100}, headers=H)
    return oid


async def _tpl(client, H, name):
    items = (await client.get("/api/documents/templates", headers=H)).json()["items"]
    return next(t["id"] for t in items if t["name"] == name)


@pytest.mark.asyncio
async def test_job_invoice_print_shows_invoice_number_and_technician(client):
    H = await _register(client)
    oid = await _job(client, H)
    tid = await _tpl(client, H, "Invoice")
    before = (await client.get(f"/api/documents/render/{oid}/{tid}", headers=H)).json()["html"]
    assert "Technician: Owner Olga" in before
    assert not RAW.search(before), RAW.findall(before)             # no invoice yet: no number, no braces
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100}, headers=H)).json()
    after = (await client.get(f"/api/documents/render/{oid}/{tid}", headers=H)).json()["html"]
    assert f"Invoice {inv['invoice_number']}" in after and "Issued" in after
    assert not RAW.search(after), RAW.findall(after)


@pytest.mark.asyncio
async def test_job_layout_on_an_invoice_fills_the_jobs_fields(client):
    H = await _register(client)
    oid = await _job(client, H)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100}, headers=H)).json()
    r = await client.post("/api/documents/templates", json={
        "name": "Job on invoice", "doc_type": "invoice", "body_html":
            "<p>{Order Number} · {Order Status} · {Order Malfunction}</p><p>Device: {Asset Brand}</p>"
            "<p>Sale {Sale Number}</p>{All Items Table}<p>Total {Order Total}</p>{Barcode}"}, headers=H)
    html = (await client.get(f"/api/documents/render-invoice/{inv['id']}/{r.json()['id']}", headers=H)).json()["html"]
    assert "Cracked screen" in html and "Screen swap" in html and "<svg" in html
    assert "Device:" not in html                                   # no device: the line goes
    assert not RAW.search(html), RAW.findall(html)


@pytest.mark.asyncio
async def test_order_barcode_for_the_bench_sticker(client):
    H = await _register(client)
    oid = await _job(client, H)
    b = (await client.get(f"/api/documents/order-barcode/{oid}", headers=H)).json()
    assert b["svg"].startswith("<svg") and b["code"]
    found = (await client.get(f"/api/documents/by-barcode/{b['code']}", headers=H)).json()
    assert found["id"] == oid                                      # scanning the sticker opens the job
    other = await _register(client)
    assert (await client.get(f"/api/documents/order-barcode/{oid}", headers=other)).status_code == 404


@pytest.mark.asyncio
async def test_preview_without_a_record_keeps_its_placeholders(client):
    H = await _register(client)
    r = await client.post("/api/documents/preview", json={"body_html": "<p>Hello {Client Name}</p>",
                                                         "doc_type": "estimate"}, headers=H)
    assert "{Client Name}" in r.json()["html"]


@pytest.mark.asyncio
async def test_sale_variables_are_in_the_editor_catalogue(client):
    H = await _register(client)
    groups = {g["group"]: g for g in (await client.get("/api/documents/templates", headers=H)).json()["variable_groups"]}
    assert "Sale" in groups


# ── review fixes ─────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_receipt_discount_is_counted_once_and_lines_add_up(client):
    H = await _register(client)
    cash = await _box(client, H, "Till", "cash")
    sale = (await client.post("/api/sales", json={"lines": [
        {"kind": "service", "description": "Screen fit", "qty": 2, "unit_price": 500, "discount": 10}],
        "account_id": cash}, headers=H)).json()
    sym = await _sym(client, H)
    html = await _receipt(client, H, sale["id"])
    assert "Discount" not in html.split("Screen fit", 1)[1].split("Total", 1)[0].replace("−10%", "")
    r = await client.post("/api/documents/templates", json={"name": "Mine", "doc_type": "receipt", "body_html":
        "<table><tbody><tr><td>{Product Qty}</td><td>{Product Price}</td><td>{Product Amount}</td></tr></tbody></table>"
        "<p>Sub {Subtotal}</p><p>Disc {Total Discount}</p><p>All {Total Discount Sum}</p>"}, headers=H)
    mine = (await client.get(f"/api/documents/render-sale/{sale['id']}?template_id={r.json()['id']}", headers=H)).json()["html"]
    assert f"{sym}450.00" in mine and f"{sym}900.00" in mine        # 2 x 450 = 900
    assert f"Sub {sym}900.00" in mine and f"All {sym}100.00" in mine
    assert f"Disc {sym}100.00" not in mine                          # no whole-sale discount here


@pytest.mark.asyncio
async def test_job_invoice_print_keeps_its_heading_and_skips_void_invoices(client, db):
    from backend.models import Invoice
    H = await _register(client)
    oid = await _job(client, H)
    tid = await _tpl(client, H, "Invoice")
    html = (await client.get(f"/api/documents/render/{oid}/{tid}", headers=H)).json()["html"]
    assert re.search(r"<h2[^>]*>\s*Invoice\s*</h2>", html)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100}, headers=H)).json()
    row = (await db.execute(select(Invoice).where(Invoice.id == inv["id"]))).scalar_one()
    row.status = "void"
    await db.commit()
    html = (await client.get(f"/api/documents/render/{oid}/{tid}", headers=H)).json()["html"]
    assert inv["invoice_number"] not in html


@pytest.mark.asyncio
async def test_current_user_on_an_invoice_is_who_prints(client):
    H = await _register(client)
    rid = (await client.post("/api/settings/rbac/roles", json={"name": "Bench", "permissions": {"display_in_assignees": True}}, headers=H)).json()["id"]
    tech = (await client.post("/api/staff/employees", json={
        "name": "Tech Tom", "email": f"t-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345",
        "role_id": rid}, headers=H)).json()["id"]
    cid = (await client.post("/api/clients", json={"name": "Ravi"}, headers=H)).json()["id"]
    r = await client.post("/api/orders", json={"client_id": cid, "assigned_to_id": tech}, headers=H)
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100}, headers=H)).json()
    t = (await client.post("/api/documents/templates", json={"name": "By", "doc_type": "invoice",
                                                          "body_html": "<p>Printed by {Current User}</p><p>Tech {Order Assignee Name}</p>"}, headers=H)).json()["id"]
    html = (await client.get(f"/api/documents/render-invoice/{inv['id']}/{t}", headers=H)).json()["html"]
    assert "Printed by Owner Olga" in html and "Tech Tech Tom" in html


@pytest.mark.asyncio
async def test_undiscounted_line_has_no_zero_percent(client):
    H = await _register(client)
    cash = await _box(client, H, "Till", "cash")
    sale = (await client.post("/api/sales", json={"lines": [
        {"kind": "service", "description": "Screen fit", "qty": 1, "unit_price": 1000}],
        "account_id": cash}, headers=H)).json()
    html = await _receipt(client, H, sale["id"])
    assert "−0%" not in html and "(−" not in html


@pytest.mark.asyncio
async def test_untouched_default_work_order_gets_the_aligned_table(client, db):
    from backend.services.ai import DOC_PRESETS, _ITEMS_HTML, ITEMS_HTML_V1, _assemble
    H = await _register(client)
    await client.get("/api/documents/templates", headers=H)
    me = (await client.get("/api/auth/me", headers=H)).json()
    wo = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == me["org_id"], DocumentTemplate.name == "Work order"))).scalar_one()
    assert _ITEMS_HTML in wo.body_html                             # a new shop starts with it
    wo_id = wo.id
    wo.body_html = wo.body_html.replace(_ITEMS_HTML, ITEMS_HTML_V1)
    await db.commit()
    await client.get("/api/documents/templates", headers=H)
    db.expire_all()
    wo = (await db.execute(select(DocumentTemplate).where(DocumentTemplate.id == wo_id))).scalar_one()
    assert _ITEMS_HTML in wo.body_html and ITEMS_HTML_V1 not in wo.body_html


@pytest.mark.asyncio
async def test_figures_in_print_tables_are_right_aligned(client):
    H = await _register(client)
    oid = await _job(client, H)
    for name in ("Invoice", "Work order"):
        tid = await _tpl(client, H, name)
        html = (await client.get(f"/api/documents/render/{oid}/{tid}", headers=H)).json()["html"]
        for head in ("Qty", "Price", "Amount"):
            cell = re.search(rf"<th style=\"([^\"]*)\">{head}</th>", html)
            assert cell and "text-align:right" in cell.group(1), (name, head)
    t = (await client.post("/api/documents/templates", json={"name": "T", "doc_type": "work_order",
                                                          "body_html": "<div>{All Items Table}</div>"}, headers=H)).json()["id"]
    html = (await client.get(f"/api/documents/render/{oid}/{t}", headers=H)).json()["html"]
    for head in ("Qty", "Unit Price", "Tax", "Amount"):
        cell = re.search(rf"<th style='([^']*)'>{head}</th>", html)
        assert cell and "text-align:right" in cell.group(1), head
    assert re.search(r"<th style='[^']*text-align:left[^']*'>Description</th>", html)


# ── Orderry parity: the variables Orderry's templates have that Tekly lacked ──────────────────
@pytest.mark.asyncio
async def test_orderry_variables_fill_on_job_and_invoice(client, db):
    from backend.models import Client, Device, Part
    H = await _register(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    sup = (await client.post("/api/suppliers", json={"name": "Acme Parts"}, headers=H)).json()["id"]
    part = Part(org_id=me["org_id"], name="Screen", sku="SKU-77", code="C-12", mpn="MPN-9",
                default_supplier_id=sup, brand="Apple", sell_price=100)
    db.add(part)
    await db.commit()
    pid = part.id
    cid = (await client.post("/api/clients", json={"name": "Ravi Kumar Singh"}, headers=H)).json()["id"]
    c = (await db.execute(select(Client).where(Client.id == cid))).scalar_one()
    c.addr_street, c.addr_city, c.addr_postcode, c.addr_country = "12 MG Road", "Pune", "411001", "India"
    dev = Device(org_id=me["org_id"], client_id=cid, brand="Tata", model="Nexon",
                 custom_data={"plate": "MH12AB1234", "year": "2021"})
    db.add(dev)
    await db.commit()
    did = dev.id
    oid = (await client.post("/api/orders", json={"client_id": cid, "device_id": did, "manager_id": me["id"]},
                             headers=H)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/lines", json={"line_type": "part", "kind": "product", "ref_id": pid,
                                                            "description": "Screen", "qty": 1, "unit_price": 100},
                          headers=H)
    assert r.status_code in (200, 201), r.text
    body = ("<p>F {Client First Name}|M {Client Middle Name}|L {Client Last Name}</p>"
            "<p>B {Client Billing Address Line 1}|{Client Billing Address City}|{Client Billing Address Postal Code}"
            "|{Client Billing Address Country}</p><p>P {Vehicle Number Plate}|Y {Asset Year}</p>"
            "<table><tbody><tr><td>{Product Name}</td><td>{Product Default Supplier Name}</td>"
            "<td>{Product Default supplier Name}</td><td>{Product SKU Barcode}</td></tr></tbody></table>")
    t = (await client.post("/api/documents/templates", json={"name": "Parity", "doc_type": "work_order",
                                                          "body_html": body}, headers=H)).json()["id"]
    html = (await client.get(f"/api/documents/render/{oid}/{t}", headers=H)).json()["html"]
    assert "F Ravi|M Kumar|L Singh" in html
    assert "B 12 MG Road|Pune|411001|India" in html
    assert "P MH12AB1234|Y 2021" in html
    assert html.count("Acme Parts") == 2 and ">Apple<" not in html        # the supplier, not the brand
    assert "<svg" in html and "SKU-77" in html                             # the SKU as a scannable code
    assert "{" not in html.split("<body", 1)[1]

    aid = await _box(client, H, "Front till", "cash")
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 100, "comment": "Thanks!"},
                             headers=H)).json()
    pay = {"method": "cash", "amount": 50, "account_id": aid}
    pr = await client.post(f"/api/finance/invoices/{inv['id']}/pay", json=pay, headers=H)
    assert pr.status_code == 200, pr.text
    ib = ("<p>By {Invoice Created By}|Mgr {Invoice Manager Name}|Via {Payment Method}|C {Comment}|Paid {Paid}"
          "|T {Invoice Total Amount}|M {Client Middle Name}</p><div>{Invoice Table Grouped}</div>")
    ti = (await client.post("/api/documents/templates", json={"name": "Inv parity", "doc_type": "invoice",
                                                           "body_html": ib}, headers=H)).json()["id"]
    html = (await client.get(f"/api/documents/render-invoice/{inv['id']}/{ti}", headers=H)).json()["html"]
    sym = await _sym(client, H)
    assert "By Owner Olga|Mgr Owner Olga|Via Front till" in html
    assert "C Thanks!" in html and f"Paid {sym}50.00" in html and "M Kumar" in html
    assert "<table" in html and "{" not in html.split("<body", 1)[1]


@pytest.mark.asyncio
async def test_orderry_variables_are_in_the_editor_catalogue(client):
    H = await _register(client)
    groups = (await client.get("/api/documents/templates", headers=H)).json()["variable_groups"]
    flat = {v for g in groups for v in g["items"]}
    for v in ("{Client Middle Name}", "{Client Billing Address City}", "{Vehicle Number Plate}",
              "{Product SKU Barcode}", "{Invoice Created By}", "{Invoice Manager Name}", "{Payment Method}",
              "{Paid}", "{Total Discount Sum}", "{Manager Name}"):
        assert v in flat, v


@pytest.mark.asyncio
async def test_estimate_default_has_logo_sign_line_approval_and_is_upgraded(client, db):
    from backend.routers import documents as d
    H = await _register(client)
    await client.get("/api/documents/templates", headers=H)
    me = (await client.get("/api/auth/me", headers=H)).json()
    est = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.org_id == me["org_id"], DocumentTemplate.name == "Estimate"))).scalar_one()
    eid = est.id
    assert est.body_html == d.DEFAULT_ESTIMATE_HTML
    for v in ("{Company Logo}", "{Sign Here}", "{Approve Button}", "{Estimate Valid Until}", "{Company Phone}"):
        assert v in est.body_html, v
    est.body_html = d._ESTIMATE_V1                                 # as every shop had it
    await db.commit()
    await client.get("/api/documents/templates", headers=H)
    db.expire_all()
    assert (await db.execute(select(DocumentTemplate.body_html).where(
        DocumentTemplate.id == eid))).scalar_one() == d.DEFAULT_ESTIMATE_HTML
    oid = await _job(client, H)
    html = (await client.get(f"/api/documents/render/{oid}/{eid}", headers=H)).json()["html"]
    assert "Signature / Date" in html and "Approve online" in html
    assert not re.findall(r"\{[A-Z][A-Za-z ]+\}", html.split("<body", 1)[1])
