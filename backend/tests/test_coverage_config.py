"""The coverage ratchet must see async DB code.

SQLAlchemy's asyncio layer runs every ORM call inside a greenlet. Without
``concurrency = ["greenlet"]`` coverage.py loses the trace the moment a
handler awaits the database, so the floor in ``[tool.coverage.report]`` is
enforced on an under-count (hardening council Q1: cash.py 32% vs 48% on the same tests).

It must NOT also list "thread": that combination made the SQLite CI shards freeze at random
(see the comment in pyproject.toml and the second test below).
"""
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[2]


def test_coverage_traces_sqlalchemy_greenlets():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text())
    run = cfg["tool"]["coverage"]["run"]
    assert "greenlet" in run.get("concurrency", []), \
        "[tool.coverage.run] concurrency must include 'greenlet' or async DB paths are not measured"


def test_coverage_does_not_trace_greenlets_in_worker_threads():
    """greenlet + thread together froze CI shards at random (main thread at 100% CPU in greenlet's
    cleanup of an exited thread's state, under coverage's tracer). With "greenlet" alone, worker
    threads are not traced, so they never create greenlet state and that cleanup never runs."""
    run = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["coverage"]["run"]
    assert "thread" not in run["concurrency"], \
        "concurrency = ['greenlet', 'thread'] makes the SQLite CI shards freeze at random; see pyproject"
