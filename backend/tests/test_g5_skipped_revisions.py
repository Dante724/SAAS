"""Databases that recorded d1a1 before it was moved after c1a3 (scratch databases).

d1a1 used to come straight after al1a1, then e1a1. A database migrated then says d1a1 (or later) in
alembic_version while e1a1 / sb01a / sf01a / c1a1 / c1a2 / c1a3 never ran, so `alembic upgrade
head` skipped them. env.py now applies them first; databases migrated in order are untouched.

SQLite files in the main job; the Postgres test (c1a3's CONCURRENTLY index inside the repair) runs
in the backend-postgres job.
"""
import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.db.skipped_revisions import SKIPPED, skipped_revisions
from backend.tests import db_isolation
from backend.tests.test_dbi_migrations import _SUITE_URL, ON_PG, REPO, _at, _ok, _pg, migration

_CFG = Config(str(REPO / "backend" / "alembic.ini"))
_CFG.set_main_option("script_location", str(REPO / "backend" / "migrations"))
SCRIPT = ScriptDirectory.from_config(_CFG)
HEAD = SCRIPT.get_current_head()


def _sync(url: str, fn, begin: bool = False):
    """Run fn(sync connection) against the scratch database."""
    async def go():
        eng = create_async_engine(url, poolclass=NullPool)
        try:
            async with (eng.begin() if begin else eng.connect()) as conn:
                return await conn.run_sync(fn)
        finally:
            await eng.dispose()
    return db_isolation.run(go())


def _markers(url: str) -> dict:
    def read(conn):
        insp = sa.inspect(conn)
        tables = set(insp.get_table_names())

        def cols(t):
            return {c["name"] for c in insp.get_columns(t)}

        def idx(t):
            return {i["name"] for i in insp.get_indexes(t)}

        return {
            "e1a1": "ix_media_blobs_order_id" in idx("media_blobs"),
            "sb01a": "rotated_by_id" in cols("api_keys") and "mfa_fail_count" in cols("employees"),
            "sf01a": {"oauth_states", "checkin_devices", "public_text_usage"} <= tables,
            "c1a2": "manager_approvals" in tables,
            "c1a3": "code_hash" in cols("gift_cards") and "uq_gift_cards_org_code_hash" in idx("gift_cards"),
            "d1a1": "review_reason" in cols("time_entries"),
        }
    return _sync(url, read)


def _version(url: str) -> list[str]:
    return _sync(url, lambda c: [r[0] for r in c.execute(sa.text("SELECT version_num FROM alembic_version"))])


def _run(url: str, *revs: str, stamp: str | None = None):
    """Apply revisions' own upgrade steps out of chain order, as the old branch did."""
    def go(conn):
        mc = MigrationContext.configure(conn, opts={"render_as_batch": True})
        with Operations.context(mc):
            for rev in revs:
                SCRIPT.get_revision(rev).module.upgrade()
        if stamp:
            conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stamp})
    _sync(url, go, begin=True)


def _skipped(url: str) -> list[str]:
    return _sync(url, lambda c: skipped_revisions(MigrationContext.configure(c), SCRIPT))


def _stale(tmp_path, base: str, name: str) -> str:
    """A database on the old branch: `base`, then d1a1 on top, alembic_version = d1a1."""
    _, url = _at(tmp_path, base, name)
    _run(url, "d1a1", stamp="d1a1")
    return url


def test_markers_name_revisions_in_chain_order():
    chain = [r.revision for r in SCRIPT.iterate_revisions("d1a1", "al1a1")][::-1]   # al1a1 excluded
    assert chain[:-1] == [rev for rev, _ in SKIPPED]
    assert migration("d1a1_time_entry_review").down_revision == SKIPPED[-1][0]


def _repairs(url: str, base: str):
    before = _markers(url)
    assert before["d1a1"] and not before["sb01a"] and not before["c1a3"]
    assert before["e1a1"] is (base == "e1a1")
    expected = [rev for rev, _ in SKIPPED if base == "al1a1" or rev != "e1a1"]
    assert _skipped(url) == expected

    r = _ok(url, "upgrade", "head")
    assert "were never applied" in r.stderr and ", ".join(expected) in r.stderr
    assert all(_markers(url).values()), _markers(url)
    assert _version(url) == [HEAD]
    assert _skipped(url) == []                        # a second run changes nothing
    r = _ok(url, "upgrade", "head")
    assert "were never applied" not in r.stderr


@pytest.mark.parametrize("base", ["e1a1", "al1a1"])
def test_upgrade_head_applies_revisions_skipped_by_the_old_chain(tmp_path, base):
    _repairs(_stale(tmp_path, base, f"stale_{base}"), base)


def test_database_already_past_d1a1_and_a_repair_cut_short(tmp_path):
    url = _stale(tmp_path, "e1a1", "stale_past")
    _run(url, "sb01a", stamp=HEAD)                    # upgraded on past d1a1; repair stopped after sb01a
    assert _skipped(url) == ["sf01a", "c1a1", "c1a2", "c1a3"]
    _ok(url, "upgrade", "head")
    assert all(_markers(url).values()), _markers(url)
    assert _version(url) == [HEAD]


def test_databases_migrated_in_order_are_left_alone(tmp_path):
    _, url = _at(tmp_path, "c1a2", "in_order")       # before d1a1: the normal chain runs c1a3 next
    assert _skipped(url) == []
    r = _ok(url, "upgrade", "head")
    assert "were never applied" not in r.stderr
    assert all(_markers(url).values())
    assert _skipped(url) == []
    r = _ok(url, "current")
    assert "were never applied" not in r.stderr


@pytest.mark.skipif(not ON_PG, reason="c1a3's CONCURRENTLY index inside the repair: backend-postgres job")
def test_pg_upgrade_head_applies_revisions_skipped_by_the_old_chain():
    suite = make_url(_SUITE_URL)
    url = suite.set(database=f"{suite.database}_g5s{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", "e1a1")
        _run(url, "d1a1", stamp="d1a1")
        _repairs(url, "e1a1")
        assert not _pg(url, "SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid")
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
