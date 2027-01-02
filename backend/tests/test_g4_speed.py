"""Home and the profit / revenue reports on a big shop (seeded by big_shop.py: thousands of jobs over
two years, with lines, invoices, payments, credit notes, returns, sales and expenses).

- every endpoint gives exactly what the code before the speed work gave (g4_reference: the old
  functions swapped back in), to the cent and in the same order. The routers' own changes (reading
  a few columns instead of whole Order rows) run in both passes: G4_SNAPSHOT against a snapshot
  taken on the code before covers them;
- every endpoint stays within a statement ceiling (no query per job) and a generous time budget.

Tools for measuring by hand: G4_JOBS=10000 sets the size, G4_RUNS=3 takes the best of three,
G4_BENCH=1 prints each endpoint's time and statement count, G4_PROFILE=1 its slowest statements,
G4_SNAPSHOT=<file> writes every response to that file / compares with it when it exists (to
compare two checkouts).
"""
import json
import os
import time
from datetime import datetime, timedelta

from sqlalchemy import event, select

from backend.tests.big_shop import seed_big_shop
from backend.tests.g4_reference import use_reference
from backend.tests.home_shop import freeze

# 6,000 jobs: past the 5,000-id chunk on the all-time endpoints, and quick enough for every CI run
JOBS = int(os.environ.get("G4_JOBS", "6000"))
RUNS = int(os.environ.get("G4_RUNS", "1"))

ENDPOINTS = [
    ("home", "/api/reports/company-dashboard"),
    ("home_feed", "/api/reports/home-feed"),
    ("reports_dashboard", "/api/reports/dashboard"),
    ("finance_summary", "/api/finance/reports/summary"),
    ("pnl_month", "/api/finance/pnl?date_from={m0}&date_to={today}"),
    ("pnl_year", "/api/finance/pnl?date_from={y0}&date_to={today}"),
    ("job_profitability_30d", "/api/reports/job-profitability"),
    ("job_profitability_year", "/api/reports/job-profitability?from_={y0}&to={today}"),
    ("total_profit_month", "/api/reports/total-profit?date_from={m0}&date_to={today}"),
    ("total_profit_year", "/api/reports/total-profit?date_from={y0}&date_to={today}"),
    ("wo_profit_year", "/api/reports/run/wo_profit?date_from={y0}&date_to={today}"),
    ("profit_by_type_year", "/api/reports/run/profit_by_type?date_from={y0}&date_to={today}"),
    ("lost_money_year", "/api/reports/run/lost_money_jobs?date_from={y0}&date_to={today}"),
    ("dropped_jobs_year", "/api/reports/run/dropped_jobs?date_from={y0}&date_to={today}"),
    ("technicians_year", "/api/reports/run/technicians?date_from={y0}&date_to={today}"),
    ("lead_sources_year", "/api/reports/run/lead_sources?date_from={y0}&date_to={today}"),
    ("location_comparison", "/api/analytics/location-comparison"),
    ("trends", "/api/analytics/trends"),
    ("business_insights", "/api/analytics/business-insights"),
]


# Statements per endpoint, the same for any number of jobs (no query per job). A new statement is
# fine where it is needed: raise the ceiling with it.
# finance_summary: 49 measured (review of #318: the month's profit shares the P&L's lean core and the
# all-time job figures; it was 60 with a full P&L run inside it).
# rp01 (+1 on every report and report page): the caller's role is read for its Reports list
# (services/role_limits). The role is usually loaded already by the permission check; the owner's
# check doesn't load it, so for this test's owner it is one more statement.
# B-06 (+1 on every /reports/run report, the reports dashboard, total profit and job
# profitability): the endpoint reads the caller's record scope (scoping.scope_for) so a role
# limited to its own jobs/contacts only sees its own rows (and the shop-money reports are refused).
# For this test's owner that is one more statement (an unrestricted, no-op scope).
# home: 34 on most days. The parts a dropped job never took are read on their own (they aren't a cost
# of the job, so the month's profit leaves them out), only when a dropped job was earned this month or
# last: on the first days of a month there is often none, and 33 was measured on one of those.
CEILING = {
    "home": 34, "home_feed": 17, "reports_dashboard": 40, "finance_summary": 52, "pnl_month": 31,
    "pnl_year": 31, "job_profitability_30d": 22, "job_profitability_year": 22, "total_profit_month": 72,
    "total_profit_year": 72, "wo_profit_year": 24, "profit_by_type_year": 24, "lost_money_year": 25,
    "dropped_jobs_year": 27, "technicians_year": 14, "lead_sources_year": 12, "location_comparison": 46,
    "trends": 16, "business_insights": 39,
}
# Generous: at 10,000 jobs the slowest takes ~2 s on a laptop (it took ~4.5 s before); a budget is a
# guard against a return to minutes, not a benchmark, so a slow CI runner doesn't fail it.
BUDGET_MS = 20_000
TOTAL_BUDGET_MS = 90_000
# The last day of a month that follows a full one: this month's and last month's windows both hold
# every kind of job, so every statement is asked. Whatever the date of the run, this is what is counted.
NOW = datetime(2026, 12, 31)


class _Count:
    """Statements sent while open, and (G4_PROFILE=1) the slowest of them."""
    def __init__(self, engine):
        self.engine, self.n, self.slow, self._t = engine, 0, [], 0.0

    def _before(self, conn, cur, stmt, *a):
        self.n += 1
        self._t = time.perf_counter()

    def _after(self, conn, cur, stmt, *a):
        self.slow.append(((time.perf_counter() - self._t) * 1000, stmt))

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._before)
        event.listen(self.engine, "after_cursor_execute", self._after)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._before)
        event.remove(self.engine, "after_cursor_execute", self._after)


def _urls(now: datetime) -> list:
    d = {"today": now.date().isoformat(), "m0": now.date().replace(day=1).isoformat(),
         "y0": now.date().replace(year=now.year - 1).isoformat()}
    return [(k, u.format(**d)) for k, u in ENDPOINTS]


def _steady(body):
    """A response without what moves with the clock between two runs: the default 30-day window's
    edges, when Home was worked out and the reconciling row's date (all "now")."""
    if isinstance(body, dict):
        return {k: _steady(v) for k, v in body.items()
                if k not in ("range", "checked_at") and not (k == "date" and body.get("kind") == "other")}
    if isinstance(body, list):
        return [_steady(v) for v in body]
    return body


async def _measure(client, tenant, db, now, runs=RUNS) -> dict:
    from backend.routers import reports
    out = {}
    for key, url in _urls(now):
        reports._dash_cache.clear()
        if runs:
            await client.get(url, headers=tenant)      # warm (imports, statement cache)
        best = None
        for _ in range(max(runs, 1)):                          # the best of a few runs: timings are noisy
            reports._dash_cache.clear()                # the Reports tiles keep 30 s: measure them cold
            with _Count(db.bind.sync_engine) as c:
                t0 = time.perf_counter()
                r = await client.get(url, headers=tenant)
                ms = (time.perf_counter() - t0) * 1000
            if best is None or ms < best[0]:
                best = (ms, c)
        ms, c = best
        assert r.status_code == 200, (key, r.status_code, r.text[:300])
        out[key] = {"ms": ms, "statements": c.n, "body": r.json()}
        if os.environ.get("G4_PROFILE"):
            print(f"\n== {key} {ms:.0f} ms, SQL {sum(t for t, _ in c.slow):.0f} ms")
            for t, stmt in (c.slow if key in os.environ.get("G4_ALL", "").split(",") else
                            sorted(c.slow, key=lambda x: -x[0])[:4]):
                print(f"  {t:7.0f} ms  {' '.join(stmt.split())[:700]}")
    return out


async def test_big_shop_reports_fast_and_unchanged(client, tenant, db, monkeypatch):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    now = NOW
    freeze(monkeypatch, now + timedelta(hours=23))
    t0 = time.perf_counter()
    counts = await seed_big_shop(db, me["org_id"], jobs=JOBS, now=now)
    seeded = time.perf_counter() - t0
    res = await _measure(client, tenant, db, now)

    if os.environ.get("G4_BENCH"):
        print(f"\nseeded {counts} in {seeded:.1f}s ({db.bind.dialect.name})")
        for k, v in res.items():
            print(f"{k:28s} {v['ms']:9.0f} ms {v['statements']:5d} statements")

    over = {k: v["statements"] for k, v in res.items() if v["statements"] > CEILING[k]}
    assert not over, f"more statements than the ceiling: {over}"
    slow = {k: round(v["ms"]) for k, v in res.items() if v["ms"] > BUDGET_MS}
    assert not slow, f"over the time budget: {slow}"
    assert sum(v["ms"] for v in res.values()) < TOTAL_BUDGET_MS

    # the same answers as the code before the speed work, to the cent and in the same order
    with monkeypatch.context() as m:
        use_reference(m)
        ref = await _measure(client, tenant, db, now, runs=0)
    for k in res:
        assert _steady(res[k]["body"]) == _steady(ref[k]["body"]), k
    snap = os.environ.get("G4_SNAPSHOT")
    if snap:
        # the registered shop's own ids are random: name them instead
        from backend.models import Location
        own = {me["org_id"]: "ORG", me["id"]: "ADMIN"}
        own.update({lid: f"LOC{i}" for i, lid in enumerate((await db.execute(
            select(Location.id).where(Location.org_id == me["org_id"]).order_by(Location.created_at))).scalars())})
        text = json.dumps({k: _steady(v["body"]) for k, v in res.items()}, sort_keys=True, default=str)
        for real, name in own.items():
            text = text.replace(real, name)
        bodies = json.loads(text)
        if os.path.exists(snap):
            with open(snap) as f:
                old = json.load(f)
            if bodies != old and os.environ.get("G4_SNAPSHOT_OUT"):
                with open(os.environ["G4_SNAPSHOT_OUT"], "w") as f:
                    json.dump(bodies, f, sort_keys=True, default=str)
            for k in bodies:
                assert bodies[k] == old[k], k
        else:
            with open(snap, "w") as f:
                json.dump(bodies, f, sort_keys=True, default=str)
