"""F1: one readable activity-log entry per bulk action, and a fast lookup by request.

record_bulk writes ONE curated audit row for a whole bulk run: which action, how many jobs it
changed, their ids (capped), what was skipped and why. It shares the request id of the row-level
changes the run made, so "show the 38 rows" is one indexed lookup (ix_audit_log_request_id).
The summary keeps a batch_id slot for the Phase 2 bulk-run record.
"""
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend.models import AuditLog, Employee, Organisation
from backend.services.bulk_log import MAX_IDS, record_bulk

REPO = Path(__file__).resolve().parents[2]
_SUITE_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")


async def _shop(db):
    org = Organisation(name=f"Bulk Co {uuid.uuid4().hex[:4]}")
    db.add(org)
    await db.flush()
    me = Employee(org_id=org.id, name="Anna", email=f"bl-{uuid.uuid4().hex[:8]}@t.dev",
                  password_hash="x", active=True)
    db.add(me)
    await db.flush()
    return org.id, me.id


async def _bulk_rows(db, org_id):
    return (await db.execute(select(AuditLog).where(
        AuditLog.org_id == org_id, AuditLog.action == "order.bulk"))).scalars().all()


@pytest.mark.asyncio
async def test_record_bulk_writes_one_curated_row_with_count_and_ids(db):
    org_id, me = await _shop(db)
    await record_bulk(db, org_id=org_id, actor_id=me, action="archive", done=["a", "b", "c"],
                      skipped=[{"id": "d", "reason": "Order not found"}], reason="Spring clean")
    await db.commit()
    rows = await _bulk_rows(db, org_id)
    assert len(rows) == 1
    r = rows[0]
    assert r.entity_type == "order" and r.entity_id is None and r.actor_id == me
    assert r.reason == "Spring clean"
    assert r.diff["action"] == "archive"
    assert r.diff["count"] == 3 and r.diff["ids"] == ["a", "b", "c"]
    assert r.diff["skipped_count"] == 1 and r.diff["skipped"] == [{"id": "d", "reason": "Order not found"}]
    assert "batch_id" in r.diff          # Phase 2's bulk-run record fills it


@pytest.mark.asyncio
async def test_record_bulk_caps_ids_at_500(db):
    org_id, me = await _shop(db)
    ids = [f"o{i}" for i in range(MAX_IDS + 100)]
    await record_bulk(db, org_id=org_id, actor_id=me, action="set_priority", done=ids,
                      skipped=[{"id": f"s{i}", "reason": "x"} for i in range(MAX_IDS + 1)], value="2")
    await db.commit()
    (r,) = await _bulk_rows(db, org_id)
    assert MAX_IDS == 500
    assert r.diff["count"] == 600 and len(r.diff["ids"]) == 500
    assert r.diff["skipped_count"] == 501 and len(r.diff["skipped"]) == 500


@pytest.mark.asyncio
async def test_record_bulk_shares_request_id_with_row_changes(db):
    """The summary row and the per-job change rows of one run carry the same request id."""
    from backend.core.middleware import request_id_var
    from backend.models import Client
    org_id, me = await _shop(db)
    await db.commit()
    token = request_id_var.set("req-bulk-1")
    try:
        c = Client(org_id=org_id, name="Ravi")
        db.add(c)
        await db.flush()
        await record_bulk(db, org_id=org_id, actor_id=me, action="restore", done=[c.id])
        await db.commit()
    finally:
        request_id_var.reset(token)
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org_id,
                                                    AuditLog.request_id == "req-bulk-1"))).scalars().all()
    assert {r.action for r in rows} >= {"order.bulk", "client.created"}


def test_bulk_row_reads_as_a_sentence():
    from backend.services.activity_text import render

    def row(diff, reason=None):
        return SimpleNamespace(actor_id="e1", actor_type="staff", api_key_id=None, source="staff",
                               source_detail=None, action="order.bulk", entity_type="order", subject=None,
                               before=None, after=None, diff=diff, approver_id=None, reason=reason)
    names = {"e1": "Anna"}
    assert render(row({"action": "archive", "count": 38, "skipped_count": 2}), names, True) \
        == "Anna archived 38 jobs in one go (2 skipped)"
    assert render(row({"action": "restore", "count": 1, "skipped_count": 0}), names, True) \
        == "Anna restored 1 job in one go"
    assert render(row({"action": "assign", "count": 4, "skipped_count": 0, "label": "Marc"}), names, True) \
        == "Anna assigned 4 jobs to Marc in one go"
    assert render(row({"action": "set_priority", "count": 3, "skipped_count": 0, "label": "Urgent, same day"}),
                  names, True) == "Anna set priority Urgent, same day on 3 jobs in one go"
    assert render(row({"action": "set_status", "count": 2, "skipped_count": 1, "label": "Ready"}), names, True) \
        == "Anna moved 2 jobs to Ready in one go (1 skipped)"
    assert render(row({"action": "create_invoice", "count": 5, "skipped_count": 0}), names, True) \
        == "Anna invoiced 5 jobs in one go"
    assert render(row({"action": "group_invoice", "count": 2, "skipped_count": 0}), names, True) \
        == "Anna put 2 jobs on group invoices in one go"


def test_audit_log_has_a_request_id_index():
    names = {i.name: [c.name for c in i.columns] for i in AuditLog.__table__.indexes}
    assert names.get("ix_audit_log_request_id") == ["request_id"]


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, ENVIRONMENT="test", SEED_DEMO="false", DATABASE_URL=url)
    env.pop("TEST_DATABASE_URL", None)
    return subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *args],
                          cwd=REPO, env=env, capture_output=True, text=True, timeout=600)


def test_request_id_index_migration_up_down_up(tmp_path):
    """p1b01 upgrades, downgrades and upgrades again, on the suite's own backend: a SQLite file, or
    a throwaway database on the suite's Postgres (there the index is built CONCURRENTLY)."""
    import sqlalchemy as sa
    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    on_pg = _SUITE_URL.startswith("postgresql")
    if on_pg:
        suite = make_url(_SUITE_URL)
        url = suite.set(database=f"{suite.database}_p1b{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
        # alembic's ini interpolation reads "%" as a format: unescape a unix-socket host (scripts/test_pg.sh)
        url = url.replace("%2F", "/")
        db_isolation.run(db_isolation.create_postgres(url, suite.database))
    else:
        url = f"sqlite+aiosqlite:///{tmp_path / 'm.db'}"

    def has_index() -> bool:
        async def look():
            from sqlalchemy.ext.asyncio import create_async_engine
            from sqlalchemy.pool import NullPool
            eng = create_async_engine(url, poolclass=NullPool)
            try:
                async with eng.connect() as c:
                    return await c.run_sync(lambda sc: "ix_audit_log_request_id" in {
                        i["name"] for i in sa.inspect(sc).get_indexes("audit_log")})
            finally:
                await eng.dispose()
        return db_isolation.run(look())
    try:
        for args, want in ((("upgrade", "head"), True), (("downgrade", "p1b01-1"), False),
                           (("upgrade", "head"), True)):
            r = _alembic(url, *args)
            assert r.returncode == 0, r.stderr[-3000:]
            assert has_index() is want, args
    finally:
        if on_pg:
            db_isolation.run(db_isolation.drop_postgres(url, make_url(_SUITE_URL).database))
