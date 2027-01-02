"""Security fix wave, PR A: public pages and files.

Ports the exploit probes from the 2026-11-14 security review (each passed = the exploit worked)
with the assertion flipped to "blocked", plus the plan's extra tests. Owner rule 2026-11-15:
"nothing breaks / customers notice nothing", so every refusal test sits next to a test that the
real signature pads, real templates and real ratings keep working exactly as before.
"""
import asyncio
import base64
import io
import os
import resource
import time

import pytest
from PIL import Image
from sqlalchemy import func, select

from backend.models import DocumentSignature, DocumentTemplate, Feedback, Order
from backend.tests._images import (
    PAD_SIZES,
    PUBLIC_PAD_SIZES,
    REAL_SIGNATURE_PNG,
    canvas_signature,
    canvas_signature_png,
    data_url,
    png_bomb,
)

SIG_ERROR = "We couldn't use that signature. Please clear it and sign again."


async def _estimate_link(client, tenant):
    oid = (await client.post("/api/orders", json={"complaint": "x", "is_estimate": True}, headers=tenant)).json()["id"]
    await client.patch(f"/api/orders/{oid}/status", json={"status": "est_sent"}, headers=tenant)   # a draft can't be answered
    tok = (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]
    return oid, tok


async def _portal_estimate(client, tenant):
    await client.get("/api/statuses?is_estimate=true", headers=tenant)
    cid = (await client.post("/api/clients", json={"name": "Bob"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid, "complaint": "x", "is_estimate": True},
                             headers=tenant)).json()["id"]
    await client.patch(f"/api/orders/{oid}/status", json={"status": "est_sent"}, headers=tenant)   # a draft can't be answered
    tok = (await client.post(f"/api/clients/{cid}/portal-link", headers=tenant)).json()["portal_token"]
    return oid, f"/api/public/portal/{tok}/order/{oid}/respond"


async def _respond_url(client, tenant, route):
    if route == "track":
        oid, tok = await _estimate_link(client, tenant)
        return oid, f"/api/public/track/{tok}/respond"
    return await _portal_estimate(client, tenant)


def _maxrss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1048576 if os.uname().sysname == "Darwin" else 1024)


def _clean_png(value: str) -> Image.Image:
    """The stored value is a re-saved PNG data URL with no text chunks."""
    assert value.startswith("data:image/png;base64,"), value[:40]
    img = Image.open(io.BytesIO(base64.b64decode(value.split(",", 1)[1])))
    assert img.format == "PNG"
    assert not getattr(img, "text", {}), img.text
    assert "Comment" not in img.info
    return img


async def _stored(db, oid):
    sig = (await db.execute(select(Order.signature).where(Order.id == oid))).scalar()
    doc = (await db.execute(select(DocumentSignature.signature_png).where(
        DocumentSignature.order_id == oid))).scalars().all()
    return sig, doc


# ── probes, flipped ──────────────────────────────────────────────────────────────────────────

async def test_bomb_signature_refused_on_respond(client, tenant, db):
    """test_sec.py::test_signature_bomb_certificate — a 13000x13000 PNG declined with: was 200."""
    oid, tok = await _estimate_link(client, tenant)
    sig = data_url(png_bomb(13000, 13000))
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "decline", "signature": sig, "name": "a"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == SIG_ERROR
    n = (await db.execute(select(func.count()).select_from(DocumentSignature).where(
        DocumentSignature.order_id == oid))).scalar()
    assert n == 0
    assert (await db.execute(select(Order.signature).where(Order.id == oid))).scalar() is None
    assert (await client.get(f"/api/public/track/{tok}/certificate.pdf")).status_code == 404


@pytest.mark.parametrize("route", ["track", "portal"])
async def test_bomb_signature_refused_on_accept_track_and_portal(client, tenant, route):
    """test_sec_bomb.py::test_public_signature_bomb — 16000x10000 on accept: was 200."""
    _, url = await _respond_url(client, tenant, route)
    sig = data_url(png_bomb(16000, 10000))
    await client.post(url.replace("/respond", "-warm/respond"), json={})   # route tables built outside the timing
    await client.post(url, json={"decision": "nope"})
    before, t = _maxrss_mb(), time.perf_counter()
    r = await client.post(url, json={"decision": "accept", "signature": sig, "name": "x"})
    elapsed = time.perf_counter() - t
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == SIG_ERROR
    assert elapsed < 0.5, elapsed
    assert _maxrss_mb() - before < 50


async def test_non_png_signature_refused(client, tenant):
    """test_sec_bomb.py::test_public_signature_not_image — a data:text/html "signature": was 200."""
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={
        "decision": "accept", "signature": "data:text/html,<script>alert(1)</script>", "name": "x"})
    assert r.status_code == 422, r.text


async def test_self_including_component_refused_on_save(client, tenant):
    """test_sec_comp.py::test_component_fanout — a block that includes itself 10x: was 201 and a
    16.8 MB preview."""
    body = "<p>" + "{{component: A}}" * 10 + "</p>"
    r = await client.post("/api/documents/templates", json={"name": "A", "doc_type": "component", "body_html": body},
                          headers=tenant)
    assert r.status_code == 422, r.text
    assert 'The block "A" includes itself (A → A)' in r.json()["detail"]


async def test_fanout_capped_at_render(client, tenant):
    """No cycle, but A = 40 x B, B = 40 x C, C = 5 KB: 8 MB of output. Refused, quickly."""
    for name, body in (("C", "<p>" + "x" * 5000 + "</p>"), ("B", "{{component: C}}" * 40),
                       ("A", "{{component: B}}" * 40)):
        r = await client.post("/api/documents/templates", json={"name": name, "doc_type": "component",
                                                                "body_html": body}, headers=tenant)
        assert r.status_code == 201, r.text
    await client.post("/api/documents/preview", json={"body_html": "<p>warm</p>", "doc_type": "work_order"},
                      headers=tenant)   # route tables built outside the timing
    t = time.perf_counter()
    r = await client.post("/api/documents/preview", json={"body_html": "{{component: A}}", "doc_type": "work_order"},
                          headers=tenant)
    assert r.status_code == 422, r.status_code
    assert r.json()["detail"] == "This document is too big to print. Remove some repeated blocks and try again."
    assert time.perf_counter() - t < 1.0
    assert len(r.content) < 3_000_000


async def test_feedback_rating_out_of_range_refused(client, tenant, db):
    """test_sec.py::test_feedback_rating_unbounded — rating 2,000,000,000 and a 100k comment: was 200,
    and the report average became 2e9."""
    from backend.models import FeedbackSettings
    oid, tok = await _estimate_link(client, tenant)
    o = await db.get(Order, oid)
    db.add(FeedbackSettings(org_id=o.org_id, active=True, system="five_point"))
    await db.commit()
    r = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": 2000000000, "comment": "x"})
    assert r.status_code == 422, r.text
    r = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": 5, "comment": "x" * 100000})
    assert r.status_code == 422, r.text
    rep = (await client.get("/api/feedback/report", headers=tenant)).json()
    assert rep["total"] == 0 and rep["average"] is None


async def test_feedback_comment_capped(client, tenant, db):
    from backend.models import FeedbackSettings
    oid, tok = await _estimate_link(client, tenant)
    o = await db.get(Order, oid)
    db.add(FeedbackSettings(org_id=o.org_id, active=True, system="five_point"))
    await db.commit()
    assert (await client.post(f"/api/public/track/{tok}/feedback",
                              json={"rating": 5, "comment": "x" * 2001})).status_code == 422
    r = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": 5, "comment": "x" * 2000})
    assert r.status_code == 200, r.text


# ── certificates ─────────────────────────────────────────────────────────────────────────────

async def _bomb_row(db, oid):
    o = await db.get(Order, oid)
    db.add(DocumentSignature(org_id=o.org_id, order_id=oid, doc_type="estimate", decision="accept",
                             signer_name="Old row", signature_png=data_url(png_bomb(13000, 13000)),
                             doc_hash="0" * 64, doc_total=0))
    await db.commit()


async def test_stored_bomb_never_decoded(client, tenant, db):
    """A bomb stored before this fix is drawn as "(signature on file)", never decoded."""
    oid, tok = await _estimate_link(client, tenant)
    await _bomb_row(db, oid)
    # FastAPI builds its route tables on the first request a process sees: do that outside the timing
    await client.get("/api/public/track/no-such-token/certificate.pdf")
    await client.get("/api/orders/no-such-order/certificate.pdf", headers=tenant)
    for url, headers in ((f"/api/public/track/{tok}/certificate.pdf", None),
                         (f"/api/orders/{oid}/certificate.pdf", tenant)):
        t, before = time.perf_counter(), _maxrss_mb()
        r = await client.get(url, headers=headers)
        assert r.status_code == 200, r.text
        assert time.perf_counter() - t < 1.0     # decoding it took ~170 MB and seconds
        assert _maxrss_mb() - before < 50
        assert r.content.startswith(b"%PDF")
        assert b"/Subtype /Image" not in r.content


async def test_real_signature_drawn_on_certificate(client, tenant):
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "signature": REAL_SIGNATURE_PNG,
                                                                    "name": "Sam"})
    assert r.status_code == 200, r.text
    pdf = await client.get(f"/api/public/track/{tok}/certificate.pdf")
    assert pdf.status_code == 200 and b"/Subtype /Image" in pdf.content


async def test_certificate_built_off_loop(client, tenant, monkeypatch):
    from backend.services import signcert
    _, tok = await _estimate_link(client, tenant)
    assert (await client.post(f"/api/public/track/{tok}/respond", json={
        "decision": "accept", "signature": REAL_SIGNATURE_PNG, "name": "Sam"})).status_code == 200

    def slow(sig, order, org):
        time.sleep(0.5)
        return b"%PDF-1.4 slow"
    monkeypatch.setattr(signcert, "build_certificate", slow)

    for _ in range(50):   # let the approval's background work (notifications) settle first
        t = time.perf_counter()
        await client.get("/api/health")
        if time.perf_counter() - t < 0.05:
            break

    async def probe(delay):
        # how late a health check answers while the certificate builds: the loop must stay free
        t = time.perf_counter()
        await asyncio.sleep(delay)
        await client.get("/api/health")
        return time.perf_counter() - t - delay
    pdf, *lags = await asyncio.gather(client.get(f"/api/public/track/{tok}/certificate.pdf"), probe(0.05), probe(0.15))
    assert pdf.status_code == 200 and pdf.content == b"%PDF-1.4 slow"
    assert min(lags) < 0.2, lags


async def test_certificate_cached_per_signature(client, tenant, monkeypatch):
    from backend.services import signcert
    calls = []
    real = signcert.build_certificate

    def counting(sig, order, org):
        calls.append(sig.id)
        return real(sig, order, org)
    monkeypatch.setattr(signcert, "build_certificate", counting)
    oid, tok = await _estimate_link(client, tenant)
    assert (await client.post(f"/api/public/track/{tok}/respond", json={
        "decision": "accept", "signature": REAL_SIGNATURE_PNG, "name": "Sam"})).status_code == 200
    a = await client.get(f"/api/public/track/{tok}/certificate.pdf")
    b = await client.get(f"/api/public/track/{tok}/certificate.pdf")
    c = await client.get(f"/api/orders/{oid}/certificate.pdf", headers=tenant)
    assert a.status_code == b.status_code == c.status_code == 200
    assert a.content == b.content
    assert len(calls) == 1


async def test_certificate_rate_limited_per_token(client, tenant):
    _, tok = await _estimate_link(client, tenant)
    assert (await client.post(f"/api/public/track/{tok}/respond", json={
        "decision": "accept", "signature": REAL_SIGNATURE_PNG, "name": "Sam"})).status_code == 200
    codes = [(await client.get(f"/api/public/track/{tok}/certificate.pdf")).status_code for _ in range(30)]
    assert codes[:10] == [200] * 10
    assert 429 in codes


# ── real signature pads keep working (owner rule: nothing breaks) ────────────────────────────

@pytest.mark.parametrize("size", list(PUBLIC_PAD_SIZES))
async def test_real_signatures_still_accepted_on_track(client, tenant, db, size):
    oid, tok = await _estimate_link(client, tenant)
    sig = canvas_signature(**PUBLIC_PAD_SIZES[size])
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "signature": sig, "name": "Sam"})
    assert r.status_code == 200, r.text
    order_sig, docs = await _stored(db, oid)
    assert len(docs) == 1
    assert docs[0] == order_sig == sig   # stored exactly as the pad sent it
    img = _clean_png(docs[0])
    assert img.size == (PUBLIC_PAD_SIZES[size]["w"], PUBLIC_PAD_SIZES[size]["h"])
    _clean_png(order_sig)


async def test_real_signature_still_accepted_on_portal(client, tenant, db):
    oid, url = await _portal_estimate(client, tenant)
    r = await client.post(url, json={"decision": "accept", "signature": REAL_SIGNATURE_PNG})
    assert r.status_code == 200, r.text
    assert r.json()["converted_order_id"]
    _, docs = await _stored(db, oid)
    _clean_png(docs[0])


async def test_decline_without_signature_unchanged(client, tenant):
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "decline", "reason": "Too much"})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("size", list(PAD_SIZES))
async def test_real_signatures_still_accepted_on_staff_route(client, tenant, db, size):
    oid = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()["id"]
    sig = canvas_signature(**PAD_SIZES[size])
    r = await client.post(f"/api/orders/{oid}/signature", json={"signature": sig, "note": "Signed on Teckli Go"},
                          headers=tenant)
    assert r.status_code == 200, r.text
    order_sig, _ = await _stored(db, oid)
    img = _clean_png(order_sig)
    assert img.size == (PAD_SIZES[size]["w"], PAD_SIZES[size]["h"])


async def test_go_signature_fast_compressed_over_200kb_still_accepted_on_staff_route(client, tenant, db):
    """A DPR-3 Go sheet exported with light compression can pass 200 KB; the staff route keeps its
    2 MB input limit (it is signed-in and already had it) and stores a re-compressed clean PNG."""
    img = Image.open(io.BytesIO(canvas_signature_png(2301, 1056, white=True, line=7.8, loops=12)))
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    raw = buf.getvalue()
    assert len(raw) > 200_000
    oid = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/signature", json={"signature": data_url(raw)}, headers=tenant)
    assert r.status_code == 200, r.text
    order_sig, _ = await _stored(db, oid)
    assert order_sig == data_url(raw)   # a plain canvas PNG is stored byte for byte


async def test_real_signature_still_accepted_on_mobile_complete(client, tenant, db):
    oid = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/complete", json={"signature": canvas_signature(**PAD_SIZES["go_phone_dpr3_1290x1056"])},
                          headers=tenant)
    assert r.status_code == 200, r.text
    order_sig, _ = await _stored(db, oid)
    _clean_png(order_sig)


async def test_staff_jpeg_signature_transcoded(client, tenant, db):
    """Owner-call default: an API client sending a JPEG keeps working; it is stored as a clean PNG."""
    img = Image.open(io.BytesIO(canvas_signature_png(600, 200, white=True))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    oid = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/signature", json={"signature": data_url(buf.getvalue(), "image/jpeg")},
                          headers=tenant)
    assert r.status_code == 200, r.text
    order_sig, _ = await _stored(db, oid)
    assert _clean_png(order_sig).size == (600, 200)


async def test_staff_signature_bomb_refused(client, tenant):
    oid = (await client.post("/api/orders", json={"complaint": "x"}, headers=tenant)).json()["id"]
    await client.post(f"/api/orders/{oid}/signature", json={"signature": "x"}, headers=tenant)   # warm the route
    t = time.perf_counter()
    r = await client.post(f"/api/orders/{oid}/signature", json={"signature": data_url(png_bomb(16000, 10000))},
                          headers=tenant)
    assert r.status_code == 422, r.text
    assert time.perf_counter() - t < 2.0   # refused from the header (decoding it takes minutes and GBs)


async def test_signature_limits(client, tenant, db, monkeypatch):
    # over 200 KB (incompressible noise, a valid PNG)
    noise = Image.frombytes("RGBA", (256, 200), os.urandom(256 * 200 * 4))
    buf = io.BytesIO()
    noise.save(buf, "PNG")
    assert len(buf.getvalue()) > 200_000
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "signature": data_url(buf.getvalue())})
    assert r.status_code == 422 and r.json()["detail"] == SIG_ERROR

    # 5000 x 100: refused from the header, before any decode
    from PIL import ImageFile
    loads = []
    real_load = ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: (loads.append(1), real_load(self))[1])
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept",
                                                                    "signature": canvas_signature(5000, 100)})
    assert r.status_code == 422 and r.json()["detail"] == SIG_ERROR
    assert loads == []
    monkeypatch.undo()

    # truncated
    raw = canvas_signature_png(600, 150)
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept",
                                                                    "signature": data_url(raw[: len(raw) // 2])})
    assert r.status_code == 422 and r.json()["detail"] == SIG_ERROR

    # not base64
    _, tok = await _estimate_link(client, tenant)
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept",
                                                                    "signature": "data:image/png;base64,%%%%"})
    assert r.status_code == 422

    # a text chunk is accepted and stripped
    oid, tok = await _estimate_link(client, tenant)
    sig = data_url(canvas_signature_png(600, 150, text_chunk=b"<script>alert(1)</script>"))
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "signature": sig})
    assert r.status_code == 200, r.text
    _, docs = await _stored(db, oid)
    _clean_png(docs[0])
    assert b"<script>" not in base64.b64decode(docs[0].split(",", 1)[1])


# ── check-in ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("size", ["checkin_320x120", "checkin_640x120"])
async def test_real_signature_still_accepted_on_checkin(client, tenant, db, size):
    from backend.models import Checkin
    from backend.tests.test_self_checkin import _body, _setup
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}",
                          json=_body(s, signature=canvas_signature(**PAD_SIZES[size])))
    assert r.status_code == 201, r.text
    stored = (await db.execute(select(Checkin.signature_png).where(
        Checkin.status_token == r.json()["status_token"]))).scalar()
    _clean_png(stored)


async def test_checkin_double_tap_still_matches(client, tenant):
    from backend.tests.test_self_checkin import _body, _setup
    s = await _setup(client, tenant)
    body = _body(s, signature=REAL_SIGNATURE_PNG)
    a = await client.post(f"/api/public/checkin/{s['token']}", json=body)
    b = await client.post(f"/api/public/checkin/{s['token']}", json=body)
    assert a.status_code == b.status_code == 201, (a.text, b.text)
    assert a.json()["status_token"] == b.json()["status_token"]
    assert a.json()["queue_no"] == b.json()["queue_no"]


async def test_checkin_bomb_and_missing_signature(client, tenant):
    from backend.tests.test_self_checkin import _body, _setup
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s, signature=data_url(png_bomb(16000, 10000))))
    assert r.status_code == 422 and r.json()["detail"] == SIG_ERROR
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s, signature=None))
    assert r.status_code == 422 and r.json()["detail"] == "Sign to agree to the shop's terms"


# ── document components ──────────────────────────────────────────────────────────────────────

async def _component(client, tenant, name, body):
    return await client.post("/api/documents/templates", json={"name": name, "doc_type": "component", "body_html": body},
                             headers=tenant)


async def test_indirect_cycle_refused_on_update(client, tenant):
    a = await _component(client, tenant, "Header", "<p>{{component: Footer}}</p>")
    assert a.status_code == 201, a.text
    b = await _component(client, tenant, "Footer", "<p>Thanks</p>")
    assert b.status_code == 201, b.text
    r = await client.put(f"/api/documents/templates/{b.json()['id']}", json={
        "name": "Footer", "doc_type": "component", "body_html": "<p>{{component: header}}</p>"}, headers=tenant)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == ('The block "Footer" includes itself (Footer → Header → Footer). '
                                  "Remove one of the {{component: …}} lines and save again.")
    # an edit that keeps it loop-free still saves
    r = await client.put(f"/api/documents/templates/{b.json()['id']}", json={
        "name": "Footer", "doc_type": "component", "body_html": "<p>Thanks again</p>"}, headers=tenant)
    assert r.status_code == 200, r.text


async def test_rename_into_cycle_refused(client, tenant):
    x = await _component(client, tenant, "X", "<p>{{component: Y}}</p>")
    y = await _component(client, tenant, "Z", "<p>{{component: X}}</p>")
    assert x.status_code == y.status_code == 201
    r = await client.put(f"/api/documents/templates/{y.json()['id']}", json={
        "name": "Y", "doc_type": "component", "body_html": "<p>{{component: X}}</p>"}, headers=tenant)
    assert r.status_code == 422, r.text
    assert "includes itself" in r.json()["detail"]


async def test_document_with_components_still_renders(client, tenant):
    assert (await _component(client, tenant, "Head", "<h1>Shop</h1>{{component: Sub}}")).status_code == 201
    assert (await _component(client, tenant, "Sub", "<p>Sub line</p>")).status_code == 201
    body = "{{component: Head}}<p>Body</p>{{component: Head}}{{component: Unknown}}"
    r = await client.post("/api/documents/preview", json={"body_html": body, "doc_type": "work_order"}, headers=tenant)
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    assert html.count("<h1>Shop</h1>") == 2 and html.count("Sub line") == 2
    assert "{{component" not in html


async def test_existing_cycle_renders_safely(client, tenant, db):
    a = await _component(client, tenant, "P", "<p>P</p>")
    b = await _component(client, tenant, "Q", "Q {{component: P}}")
    assert a.status_code == b.status_code == 201
    row = await db.get(DocumentTemplate, a.json()["id"])
    row.body_html = "P {{component: Q}}{{component: P}}"   # a loop saved before this fix
    await db.commit()
    await client.post("/api/documents/preview", json={"body_html": "<p>warm</p>", "doc_type": "work_order"},
                      headers=tenant)
    t = time.perf_counter()
    r = await client.post("/api/documents/preview", json={"body_html": "{{component: P}}", "doc_type": "work_order"},
                          headers=tenant)
    assert r.status_code == 200, r.text
    assert time.perf_counter() - t < 0.5
    assert "P Q" in r.json()["html"] and "{{component" not in r.json()["html"]


# ── feedback ─────────────────────────────────────────────────────────────────────────────────

async def _feedback_on(client, tenant, system="five_point"):
    r = await client.put("/api/feedback/settings", json={"system": system, "active": True}, headers=tenant)
    assert r.status_code == 200, r.text


async def test_feedback_once_per_ticket(client, tenant, db):
    await _feedback_on(client, tenant)
    oid, tok = await _estimate_link(client, tenant)
    a, b = await asyncio.gather(client.post(f"/api/public/track/{tok}/feedback", json={"rating": 5}),
                                client.post(f"/api/public/track/{tok}/feedback", json={"rating": 1}))
    assert sorted([a.status_code, b.status_code]) == [200, 409], (a.text, b.text)
    n = (await db.execute(select(func.count()).select_from(Feedback).where(
        Feedback.order_id == oid, Feedback.submitted_at.isnot(None)))).scalar()
    assert n == 1
    # the emailed-link route: a second pending row of an already-rated job is refused
    o = await db.get(Order, oid)
    extra = Feedback(org_id=o.org_id, order_id=oid, system="five_point")
    db.add(extra)
    await db.commit()
    r = await client.post(f"/api/feedback/public/{extra.token}", json={"rating": 3})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Thanks, we already have your feedback for this job."


async def test_feedback_link_route_still_works_and_checks_range(client, tenant, db):
    await _feedback_on(client, tenant, "nps")
    oid, _ = await _estimate_link(client, tenant)
    o = await db.get(Order, oid)
    fb = Feedback(org_id=o.org_id, order_id=oid, system="nps")
    db.add(fb)
    await db.commit()
    assert (await client.post(f"/api/feedback/public/{fb.token}", json={"rating": 11})).status_code == 422
    r = await client.post(f"/api/feedback/public/{fb.token}", json={"rating": 10, "comment": "great"})
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/feedback/public/{fb.token}", json={"rating": 9})).status_code == 409


@pytest.mark.parametrize("system,ok,bad", [
    ("five_point", [1, 5], [0, 6]),
    ("like", [1, -1, 0], [2, -2]),     # the track page sends 1 (Good) and -1 (Not great)
    ("nps", [0, 10], [11, -1]),
])
async def test_feedback_ranges_per_system(client, tenant, system, ok, bad):
    await _feedback_on(client, tenant, system)
    for r_ in bad:
        _, tok = await _estimate_link(client, tenant)
        r = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": r_})
        assert r.status_code == 422, (r_, r.text)
    for r_ in ok:
        _, tok = await _estimate_link(client, tenant)
        r = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": r_})
        assert r.status_code == 200, (r_, r.text)


async def test_report_ignores_out_of_range_rows(client, tenant, db):
    from backend.services.dates import now_utc
    await _feedback_on(client, tenant)
    oid, tok = await _estimate_link(client, tenant)
    assert (await client.post(f"/api/public/track/{tok}/feedback", json={"rating": 4})).status_code == 200
    oid2, _ = await _estimate_link(client, tenant)
    o = await db.get(Order, oid2)
    db.add(Feedback(org_id=o.org_id, order_id=oid2, system="five_point", rating=2_000_000_000, submitted_at=now_utc()))
    await db.commit()
    rep = (await client.get("/api/feedback/report", headers=tenant)).json()
    assert rep["average"] == 4
    assert "2000000000" not in rep["distribution"]


# ── public length caps ───────────────────────────────────────────────────────────────────────

async def test_public_length_caps(client, tenant, db):
    _, tok = await _estimate_link(client, tenant)
    big = "x" * 20_001
    # a long message is still accepted and kept to 2000 characters, as today; an absurd one is refused
    assert (await client.post(f"/api/public/track/{tok}/message", json={"body": "m" * 2500})).status_code == 200
    assert (await client.post(f"/api/public/track/{tok}/message", json={"body": big})).status_code == 422
    assert (await client.post(f"/api/public/track/{tok}/new-request", json={"body": big})).status_code == 422
    assert (await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept",
                                                                        "name": "n" * 201})).status_code == 422
    ids = [f"id{i}" for i in range(201)]
    assert (await client.post(f"/api/public/track/{tok}/recommendations/decide",
                              json={"approve_ids": ids})).status_code == 422
    assert (await client.post(f"/api/public/track/{tok}/recommendations/decide",
                              json={"approve_ids": ["x" * 65]})).status_code == 422
    appt = {"name": "Sam", "date": "2030-01-01", "time": "10:00"}
    for k, n in (("name", 201), ("phone", 41), ("email", 201), ("note", 2001), ("identifier", 101), ("date", 33)):
        r = await client.post("/api/public/appointment/no-such-shop", json={**appt, k: "1" * n})
        assert r.status_code == 422, (k, r.status_code)
    req = {"name": "Sam", "phone": "555"}
    for k, n in (("name", 201), ("issue", 2001), ("service_name", 201)):
        r = await client.post("/api/public/appointment/no-such-shop/request", json={**req, k: "1" * n})
        assert r.status_code == 422, (k, r.status_code)
    # check-in answers: bounded
    chk = {"name": "Sam", "phone": "+1 555 014 2290", "agree": True}
    r = await client.post("/api/public/checkin/no-such-point", json={**chk, "answers": {f"k{i}": "v" for i in range(201)}})
    assert r.status_code == 422
    r = await client.post("/api/public/checkin/no-such-point", json={**chk, "answers": {"k": "v" * 5001}})
    assert r.status_code == 422
    r = await client.post("/api/public/checkin/no-such-point", json={**chk, "signature": "x" * 280_001})
    assert r.status_code == 422
    # normal values reach the handler as before (no such shop / point: 404)
    assert (await client.post("/api/public/appointment/no-such-shop", json=appt)).status_code == 404
    assert (await client.post("/api/public/checkin/no-such-point",
                              json={**chk, "answers": {"k": "v"}})).status_code in (404, 410)
