"""The coverage ratchet must see async DB code.

SQLAlchemy's asyncio layer runs every ORM call inside a greenlet. Without
``concurrency = ["greenlet"]`` coverage.py loses the trace the moment a
handler awaits the database, so the floor in ``[tool.coverage.report]`` is
enforced on an under-count (hardening council Q1: cash.py 32% vs 48% on the same tests).

It must NOT also list "thread": that combination made the SQLite CI shards freeze at random
(see the comment in pyproject.toml and the second test below).
"""
import os
import subprocess
import sys
import textwrap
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


_WORKER_THREAD_PROBE = textwrap.dedent("""
    import gc, threading, greenlet

    def main_greenlets():   # one per thread that has greenlet state
        return sum(1 for o in gc.get_objects() if isinstance(o, greenlet.greenlet) and o.parent is None)

    greenlet.getcurrent()
    done, release = threading.Event(), threading.Event()

    def worker():
        sum(range(10))      # an ordinary traced call in a worker thread (like an aiosqlite worker)
        done.set()
        release.wait()

    t = threading.Thread(target=worker)
    t.start()
    done.wait()
    print("main-greenlets", main_greenlets())
    release.set()
    t.join()
""")


def test_worker_threads_get_no_greenlet_state_under_coverage(tmp_path):
    """The freeze itself: under the repo's coverage config, a worker thread must not get greenlet
    state. With concurrency = ["greenlet", "thread"] it does (2 main greenlets here). greenlet then
    frees that state on the main thread when the worker exits, and under coverage's tracer that
    teardown spun forever (py-spy on CI: PendingCallback_DestroyQueue -> ~ThreadState -> green_dealloc)."""
    probe = tmp_path / "probe.py"
    probe.write_text(_WORKER_THREAD_PROBE)
    # A plain child process: no pytest-cov subprocess hooks, its own data file.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    out = subprocess.run(
        [sys.executable, "-m", "coverage", "run", f"--rcfile={ROOT / 'pyproject.toml'}",
         f"--data-file={tmp_path / '.coverage'}", str(probe)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    line = next(ln for ln in out.stdout.splitlines() if ln.startswith("main-greenlets"))
    assert line == "main-greenlets 1", \
        f"a worker thread got greenlet state under coverage ({line}); see [tool.coverage.run] in pyproject"
