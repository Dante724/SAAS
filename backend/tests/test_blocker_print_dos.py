"""B-08 — a single print preview must not be able to freeze the server for every shop.

Template rendering is CPU-bound regex work on shop-supplied HTML. Before the fix it ran
synchronously on the (single) asyncio event loop, so a pathological/oversized template
blocked every other request — across every tenant — for as long as it took to render.

These tests pin the three parts of the fix:
  (a) an oversized body is rejected fast (size cap), and a render that runs long is cut off
      quickly with a clear error (timeout) instead of hanging;
  (b) a normal request is NOT blocked while a heavy template renders (render runs off loop).
No full-size payload is sent to any shared server — the "heavy" render is simulated by
monkeypatching the sync render to sleep, so the test is deterministic and cheap.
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
