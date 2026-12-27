"""QA (Dec 2026, low #6): printouts showed blank fields as dashes ("Device: — — · SN —" on a job with
no device) and amounts without the shop's currency. Empty fields and lines are left out, and
amounts carry the shop's currency, as everywhere else in the app."""
import re
import uuid

import pytest

from backend.routers.documents import _render

DEVICE = "<p><strong>Device:</strong> {Asset Brand} {Asset Model} · SN {Asset Serial Number}</p>"
CLIENT = "<p><strong>For:</strong> {Client Name}<br/>{Client Phone} · {Client Email}<br/>{Client Address}</p>"


def test_a_line_whose_fields_are_all_blank_is_left_out():
    out = _render("<p>Hi</p>" + DEVICE, {"{Asset Brand}": "—", "{Asset Model}": "—", "{Asset Serial Number}": "—"}, [])
    assert "Device" not in out and "—" not in out and "SN" not in out
    assert "<p>Hi</p>" in out


def test_a_blank_field_takes_its_separator_and_label_with_it():
    out = _render(DEVICE, {"{Asset Brand}": "Apple", "{Asset Model}": "iPhone 13", "{Asset Serial Number}": "—"}, [])
    assert "Apple iPhone 13" in out
    assert "SN" not in out and "—" not in out and "·" not in out


def test_blank_lines_inside_a_paragraph_are_dropped():
    doc = {"{Client Name}": "Ravi", "{Client Phone}": "", "{Client Email}": "r@x.in", "{Client Address}": "—"}
    out = _render(CLIENT, doc, [])
    assert "Ravi" in out and "r@x.in" in out
    assert "—" not in out and "·" not in out
    assert len(re.findall(r"<br\s*/?>", out)) == 1


def test_a_sentence_keeps_its_words():
    out = _render("<p>Thank you, {Client Name}!</p>", {"{Client Name}": "—"}, [])
    assert "Thank you!" in out


def test_filled_fields_are_untouched():
    out = _render(DEVICE, {"{Asset Brand}": "Apple", "{Asset Model}": "iPhone", "{Asset Serial Number}": "SN-1"}, [])
    assert "Apple iPhone · SN SN-1" in out


async def _register(client):
    email = f"pb-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_a_job_with_no_device_prints_no_dashes_and_amounts_carry_the_currency(client):
    H = await _register(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    cid = (await client.post("/api/clients", json={"name": "Ravi Kumar"}, headers=H)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "complaint": "screen"}, headers=H)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/lines", json={
        "line_type": "labour", "kind": "service", "description": "Screen swap", "qty": 1,
        "unit_price": 123.45}, headers=H)
    assert r.status_code in (200, 201), r.text
    tpls = (await client.get("/api/documents/templates", headers=H)).json()["items"]
    wo = next(t for t in tpls if t["name"] == "Work order")
    html = (await client.get(f"/api/documents/render/{oid}/{wo['id']}", headers=H)).json()["html"]
    assert "Device:" not in html and "· SN" not in html
    assert "—" not in html
    sym = me.get("currency") or "$"
    assert f"{sym}123.45" in html


def test_a_template_that_already_writes_the_currency_doesnt_print_it_twice():
    doc = {"{Currency}": "₹", "{Currency Code}": "INR", "{Order Total}": "₹1,000.00"}
    out = _render("<p>{Currency}{Order Total} / {Currency} {Order Total} / {Order Total} {Currency Code}</p>", doc, [])
    assert "₹₹" not in out and "₹ ₹" not in out and "INR" not in out
    assert out.count("₹1,000.00") == 3


def test_a_table_row_that_writes_the_currency_doesnt_print_it_twice():
    doc = {"{Currency}": "₹"}
    rows = [{"{Product Name}": "Screen", "{Product Price}": "₹500.00"}]
    out = _render("<table><tbody><tr><td>{Product Name}</td><td>{Currency}{Product Price}</td></tr></tbody></table>", doc, rows)
    assert "₹₹" not in out and "₹500.00" in out


@pytest.mark.asyncio
async def test_an_invoice_document_carries_the_currency(client):
    H = await _register(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    cid = (await client.post("/api/clients", json={"name": "Ravi Kumar"}, headers=H)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=H)).json()["id"]
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid, "subtotal": 50}, headers=H)).json()["id"]
    tid = (await client.post("/api/documents/templates", json={
        "name": "Inv", "doc_type": "invoice", "body_html": "<p>Total {Invoice Total}</p><p>Note: {Invoice Comment}</p>"},
        headers=H)).json()["id"]
    html = (await client.get(f"/api/documents/render-invoice/{inv}/{tid}", headers=H)).json()["html"]
    sym = me.get("currency") or "$"
    assert f"Total {sym}50" in html and "50.00" not in html
    assert "Note:" not in html and "—" not in html


def test_a_line_with_the_shops_own_words_is_kept_when_its_field_is_blank():
    # Review fix: a handover / signature line must not vanish just because its date is blank.
    out = _render("<p>Received by: ____________ on {Order Done Date}</p>", {"{Order Done Date}": "—"}, [])
    assert "Received by: ____________" in out and "—" not in out
    out = _render("<p>Warranty covers parts and labour from {Order Done Date}</p>", {"{Order Done Date}": ""}, [])
    assert "Warranty covers parts and labour" in out
