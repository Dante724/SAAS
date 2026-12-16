"""DIAGNOSTIC ONLY (not for merge): the SQLite test pattern in a loop, to catch the CI freeze.
Each iteration: open an aiosqlite engine, run a few queries in ORM-style greenlets, dispose it
(ending the aiosqlite worker threads), make some cyclic garbage. A watcher thread dumps every
thread's Python and native stack if the loop stops making progress."""
import asyncio, faulthandler, gc, os, subprocess, sys, threading, time, weakref

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 60
STALL = float(sys.argv[2]) if len(sys.argv) > 2 else 30
progress = [time.monotonic()]


def watch():
    while True:
        time.sleep(1)
        if time.monotonic() - progress[0] > STALL:
            sys.stderr.write(f"=== STALL in pid {os.getpid()} ===\n")
            faulthandler.dump_traceback(all_threads=True)
            cmd = os.environ.get("TEST_HANG_DUMP_CMD")
            if cmd:
                r = subprocess.run(cmd.replace("{pid}", str(os.getpid())), shell=True,
                                   capture_output=True, text=True, timeout=180)
                sys.stderr.write(r.stdout + r.stderr)
            sys.stderr.flush()
            os._exit(70)


class Node:
    def __init__(self):
        self.me = self


wkd = weakref.WeakKeyDictionary()


async def one(path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with eng.begin() as conn:
        await conn.execute(text("create table if not exists t (x int)"))
        await conn.execute(text("insert into t values (1)"))
    for _ in range(3):
        async with eng.connect() as conn:
            (await conn.execute(text("select count(*) from t"))).scalar()
            _ = eng.dialect.name
    for _ in range(50):
        n = Node(); wkd[n] = 1
    await eng.dispose()


def main():
    threading.Thread(target=watch, daemon=True).start()
    path = f"/tmp/stress_{os.getpid()}.db"
    start = time.monotonic(); i = 0
    while time.monotonic() - start < DUR:
        loop = asyncio.new_event_loop()
        loop.run_until_complete(one(path))
        loop.close()
        i += 1
        progress[0] = time.monotonic()
    print("done", i, flush=True)


main()
