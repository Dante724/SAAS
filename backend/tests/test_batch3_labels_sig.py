"""Batch 3 LAYOUT findings (held for owner): price-tag content (H-30), label page size (H-31),
and the captured customer signature on the printout (H-36)."""
import pytest
from sqlalchemy import select

from backend.models import DocumentTemplate, Order


async def _pricetag_tpl(client, db, tenant):
    await client.get("/api/documents/templates", headers=tenant)   # seeds defaults
    return (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.doc_type == "label", DocumentTemplate.name == "Price tag"))).scalar_one()


# ── H-30: the default price tag prints the product name and code ─────────────
@pytest.mark.asyncio
async def test_h30_price_tag_shows_name_and_code(client, tenant, db):
    tpl = await _pricetag_tpl(client, db, tenant)
    p = (await client.post("/api/inventory/parts",
                           json={"name": "Blue Widget", "sku": "BW-42"}, headers=tenant)).json()
    r = await client.post("/api/documents/render-labels", headers=tenant,
                          json={"template_id": tpl.id, "part_ids": [p["id"]], "copies": 1})
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    assert "Blue Widget" in html, "product name missing from price tag"
    assert "BW-42" in html, "product code/SKU missing from price tag"


# ── H-31: default label templates carry a real width x height ────────────────
@pytest.mark.asyncio
async def test_h31_default_labels_have_a_saved_size(client, tenant, db):
    await client.get("/api/documents/templates", headers=tenant)
    labels = (await db.execute(select(DocumentTemplate).where(
        DocumentTemplate.doc_type == "label"))).scalars().all()
    assert labels
    for t in labels:
        assert t.page_w_mm and t.page_h_mm, f"{t.name} has no saved label size (would print on A4)"
        assert float(t.page_w_mm) < 210.0 and float(t.page_h_mm) < 297.0, f"{t.name} is A4-sized"
        assert not t.margin_mm, f"{t.name}: a page margin pushes the barcode onto a second label"


# ── H-36: the captured signature is an OPT-IN {Customer Signature} variable ──
# Owner decision: Orderry parity is unproven (no template signature variable; e-signature lives on
# the public page), so this is off by default — it prints only where a shop adds the variable, and
# {Sign Here} stays the blank hand-signing line.
@pytest.mark.asyncio
async def test_h36_customer_signature_is_opt_in(client, tenant, db):
    from backend.models import DocumentSignature
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15559"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=tenant)).json()["id"]
    order = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    png = ("data:image/png;base64,"
           "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    db.add(DocumentSignature(org_id=order.org_id, order_id=oid, doc_type="work_order",
                             decision="accept", signer_name="Pat Customer", signature_png=png,
                             doc_total=0.0, revision=1))
    await db.commit()

    # Opted in: the variable renders the captured signature + signer name.
    r = await client.post("/api/documents/print-view", headers=tenant,
                          json={"body_html": "SIG=[{Customer Signature}]",
                                "doc_type": "work_order", "order_id": oid})
    assert r.status_code == 200, r.text
    assert "data:image/png;base64," in r.json()["html"], "opt-in signature variable did not render"
    assert "Pat Customer" in r.json()["html"], "signer name not shown with the signature"

    # Default behaviour: {Sign Here} stays the blank line and never leaks the e-signature.
    r2 = await client.post("/api/documents/print-view", headers=tenant,
                           json={"body_html": "<div>{Sign Here}</div>",
                                 "doc_type": "work_order", "order_id": oid})
    assert r2.status_code == 200, r2.text
    assert "data:image/png;base64," not in r2.json()["html"], "{Sign Here} must not auto-fill the signature"
    assert "Signature / Date" in r2.json()["html"]


# ── H-32: invoice/credit-note PDFs carry the shop's logo and brand colour ────
_PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def test_h32_logo_image_decodes_and_rejects_garbage():
    from backend.services.printing import _logo_image
    assert _logo_image(f"data:image/png;base64,{_PNG}") is not None
    assert _logo_image(_PNG) is not None            # bare base64 too
    assert _logo_image("data:image/png;base64,not-base64!!") is None
    assert _logo_image(None) is None


def test_h32_render_document_embeds_the_logo():
    from backend.services.printing import render_document
    kw = dict(title="Invoice", org_name="Shop", number="INV-1",
              meta=[("Bill to", "C")], headers=["Description", "Qty", "Unit", "Total"],
              rows=[["Fix", "1", "100", "100"]], totals=["", "", "Total", "100"])
    plain = render_document(**kw)
    branded = render_document(**kw, logo=f"data:image/png;base64,{_PNG}", brand_color="#1b6fff")
    assert plain[:4] == b"%PDF" and branded[:4] == b"%PDF"
    assert len(branded) > len(plain), "logo not embedded in the branded PDF"
