"""The same file committed twice at once (a retry while the first import is still running) imports
it once: the second waits for the first and is then refused as already imported. An import that
failed half way leaves nothing behind, so the same file can be imported again.

The race needs real concurrency: Postgres only. The crash case runs on both databases."""
import asyncio
import os

import pytest

from backend.services import audit
from backend.tests.test_import_rerun_guard import _commit, _n_clients, _parse

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="Postgres row locks")
WAIT = 15
SETTLE = 0.5
CSV = "Name,Address\nAlice Jones,1 High St\nBob Smith,2 High St\n"


@pg_only
@pytest.mark.asyncio
async def test_a_retry_while_the_first_import_runs_imports_once(client, tenant, monkeypatch):
    p = await _parse(client, tenant, CSV)
    held, go = asyncio.Event(), asyncio.Event()
    real = audit.record
    calls = 0

    async def slow_record(*a, **k):        # the first import pauses just before it commits
        nonlocal calls
        calls += 1
        if calls == 1:
            held.set()
            await asyncio.wait_for(go.wait(), WAIT)
        return await real(*a, **k)
    monkeypatch.setattr(audit, "record", slow_record)

    first = asyncio.create_task(_commit(client, tenant, p))
    await asyncio.wait_for(held.wait(), WAIT)
    second = asyncio.create_task(_commit(client, tenant, p))
    await asyncio.sleep(SETTLE)
    assert not second.done(), "the retry must wait for the running import"
    go.set()
    a, b = await asyncio.wait_for(asyncio.gather(first, second), WAIT)
    assert a.status_code == 200 and a.json()["created"] == 2, a.text
    assert b.status_code == 409 and "already imported" in b.json()["detail"], b.text
    assert await _n_clients(client, tenant) == 2


@pytest.mark.asyncio
async def test_an_import_that_failed_can_be_run_again(client, tenant, monkeypatch):
    p = await _parse(client, tenant, CSV)
    real = audit.record

    async def broken(*a, **k):
        raise RuntimeError("simulated failure before the import commits")
    monkeypatch.setattr(audit, "record", broken)
    r = await _commit(client, tenant, p)
    assert r.status_code == 500, r.text
    monkeypatch.setattr(audit, "record", real)
    assert await _n_clients(client, tenant) == 0
    r = await _commit(client, tenant, p)
    assert r.status_code == 200 and r.json()["created"] == 2, r.text
    assert await _n_clients(client, tenant) == 2
