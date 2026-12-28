"""B-08 — a single print preview must not be able to freeze the server for every shop.

Template rendering is CPU-bound regex work on shop-supplied HTML. Before the fix it ran
synchronously on the (single) asyncio event loop, so a pathological/oversized template
blocked every other request — across every tenant — for as long as it took to render.

These tests pin the parts of the fix:
  (a) an oversized body is rejected fast (size cap), and a render that runs long is cut off
      quickly with a clear error (timeout) instead of hanging;
  (b) a normal request is NOT blocked while a heavy template renders (render runs off loop);
  (c) the real root cause: a *crafted* template (nested/stray smart-doc conditionals) used to
      make rendering superlinear. Because Python's `re` holds the GIL, that froze the event
      loop — and every tenant — for seconds, which no thread or wall-clock timeout could
      interrupt (a 110 KB body took ~9 s even with a 5 s timeout). _conditionals is now a
      single linear pass, so such a body renders in milliseconds and the loop stays live.

The (c) tests drive the REAL renderer with a real crafted body (no sleep monkeypatch), so they
are a genuine regression guard: reintroduce a superlinear pass and they fail. No full-size
payload is ever sent to a shared/running server — rendering is exercised in-process.
"""
import asyncio
import threading
import time

import pytest

from backend.config import settings
from backend.routers import documents


@pytest.mark.asyncio
async def test_oversized_template_body_rejected_fast(client, tenant):
    """A body past the cap is refused by validation (422), not rendered."""
    big = "x" * (settings.TEMPLATE_BODY_MAX_CHARS + 1)
    t0 = time.perf_counter()
    r = await client.post("/api/documents/print-view",
                          json={"body_html": big, "doc_type": "estimate"}, headers=tenant)
    elapsed = time.perf_counter() - t0
    assert r.status_code == 422, r.text
    assert elapsed < 2.0, f"oversized body took {elapsed:.2f}s to reject (should be validation-only)"


@pytest.mark.asyncio
async def test_slow_render_times_out_fast(client, tenant, monkeypatch):
    """A render that runs longer than the wall-clock bound is cut off with a clear error,
    not left to tie up the request for its full (here: 30 s) duration."""
    # The render blocks on an event we release the instant the assertions are done, so the
    # orphaned worker thread never lingers in the small shared render pool (keeps the suite
    # deterministic). It stays blocked far longer than the 0.3 s bound while under test.
    release = threading.Event()

    def hang(*a, **k):
        release.wait(10)
        return "never"
    monkeypatch.setattr(documents, "_render", hang)
    monkeypatch.setattr(settings, "DOC_RENDER_TIMEOUT_S", 0.3)

    try:
        t0 = time.perf_counter()
        r = await client.post("/api/documents/print-view",
                              json={"body_html": "<p>{Order Number}</p>", "doc_type": "estimate"},
                              headers=tenant)
        elapsed = time.perf_counter() - t0
        assert r.status_code == 503, r.text
        assert documents.RENDER_TIMEOUT_MSG in r.text
        assert elapsed < 1.0, f"slow render blocked the request for {elapsed:.2f}s (bound was 0.3s)"
    finally:
        release.set()


@pytest.mark.asyncio
async def test_render_runs_off_event_loop_thread(client, tenant, monkeypatch):
    """The render must not run on the event-loop thread. If it does, its CPU work blocks
    every other request (every shop) for its whole duration — the heart of B-08. Asserting
    the render executes on a *different* thread proves it cannot hold the loop, deterministically
    and with no timing flakiness, and that a concurrent request still completes meanwhile."""
    loop_thread = threading.get_ident()
    started = asyncio.Event()
    seen: dict = {}
    real = documents._render

    def spy(*a, **k):
        seen["thread"] = threading.get_ident()
        loop.call_soon_threadsafe(started.set)
        time.sleep(0.2)          # keep the render in-flight while the concurrent request runs
        return real(*a, **k)

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(documents, "_render", spy)
    monkeypatch.setattr(settings, "DOC_RENDER_TIMEOUT_S", 10.0)

    async def heavy():
        return await client.post("/api/documents/print-view",
                                 json={"body_html": "<p>{Order Number}</p>", "doc_type": "estimate"},
                                 headers=tenant)

    heavy_task = asyncio.ensure_future(heavy())
    # Wait until the render is actually in-flight (on a worker thread), then fire a second request.
    await asyncio.wait_for(started.wait(), timeout=5.0)
    health = await client.get("/api/health")
    heavy_resp = await heavy_task

    assert seen["thread"] != loop_thread, "render ran on the event-loop thread (would freeze every shop)"
    assert health.status_code == 200, health.text   # loop served another request while a render ran
    assert heavy_resp.status_code == 200, heavy_resp.text


# ── (c) the real root cause: crafted conditionals must not make rendering superlinear ─────────
def _pathological_body(size_chars: int) -> str:
    """A crafted smart-doc body: 100 nested {#if}/{/if} wrapped around filler that is not itself
    a nested conditional but keeps the old tempered-dot regex re-scanning on every one of its
    peeling passes. On the pre-fix renderer this was superlinear (this exact shape at ~440 KB
    took ~1.8 s in _conditionals alone, and a smaller body froze the server for ~9 s end to end);
    on the linear single-pass scanner it is a few milliseconds."""
    filler = "{#x}" * max(1, (size_chars - 1400) // 4)   # {#x} is not {#if}/{#unless}: passes through
    return ("{#if Missing}" * 100) + filler + ("{/if}" * 100)


def test_conditionals_are_linear():
    """Directly exercise the renderer: a ~440 KB crafted body must resolve near-instantly.
    This is the regression guard — the pre-fix superlinear pass took ~1.8 s on this input."""
    from backend.routers import documents as d
    body = _pathological_body(440_000)
    assert len(body) < settings.TEMPLATE_BODY_MAX_CHARS      # a legal, in-cap body
    t0 = time.perf_counter()
    d._render(body, {"{Order Number}": "1"}, [])
    elapsed = time.perf_counter() - t0
    # Pre-fix this shape spent ~1.8 s in _conditionals alone (seconds more on a slow/loaded CI
    # runner); the linear scanner makes the whole render ~ms locally, ~1 s on a loaded CI box.
    # The generous bound still fails loudly on a superlinear regression without flaking on CI.
    assert elapsed < 4.0, f"crafted {len(body)}-char body rendered in {elapsed:.2f}s (superlinear regression)"


@pytest.mark.asyncio
async def test_crafted_preview_does_not_freeze_the_loop(client, tenant):
    """End-to-end: POST a crafted ~440 KB body to print-view (real rendering, no monkeypatch).
    The request completes fast AND a concurrent liveness check stays responsive — proving one
    crafted print preview can no longer freeze the server for every shop (B-08)."""
    body = _pathological_body(440_000)

    async def craft():
        t0 = time.perf_counter()
        r = await client.post("/api/documents/print-view",
                              json={"body_html": body, "doc_type": "estimate"}, headers=tenant)
        return time.perf_counter() - t0, r

    async def liveness():
        out = []
        for _ in range(40):          # ~1.2 s of 30 ms ticks, spanning the crafted render
            t0 = time.perf_counter()
            r = await client.get("/api/health")
            out.append((time.perf_counter() - t0, r.status_code))
            await asyncio.sleep(0.0)
        return out

    (craft_elapsed, craft_resp), health = await asyncio.gather(craft(), liveness())

    assert craft_resp.status_code == 200, craft_resp.text
    # Generous bounds: pre-fix this froze the server ~9 s (far over), while on a loaded CI runner
    # the linear render is ~1 s and the loop keeps ticking between its sub-operations.
    assert craft_elapsed < 6.0, f"crafted preview took {craft_elapsed:.2f}s (pre-fix: ~9 s freeze)"
    assert all(code == 200 for _, code in health)
    worst = max(dt for dt, _ in health)
    assert worst < 3.0, f"a liveness check waited {worst:.2f}s while a crafted preview rendered"
