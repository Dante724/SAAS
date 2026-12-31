"""Cross-references migration (xref01): a new empty table + a nullable org flag, chained to the
real head. Existing rows upgrade untouched; the flag is NULL (read as on). Built on a DB the
migrations actually produce, not create_all (which the app test path uses). SQLite file DB; the
Postgres CI job runs the same alembic upgrade/downgrade."""
import importlib.util
import sqlite3

import pytest

from backend.tests.test_sec_e_migration import ON_PG, VERSIONS, _alembic, _insert


def _module():
    spec = importlib.util.spec_from_file_location("_mig_xref01", VERSIONS / "xref01_cross_references.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_down_revision_chains_to_the_real_head():
    # Guards against a stale literal: the parent must be the head before this feature.
    assert _module().down_revision == "an01"


@pytest.mark.skipif(ON_PG, reason="SQLite file DB; the Postgres job runs the same alembic upgrade/downgrade")
def test_upgrade_from_populated_db(tmp_path):
    path = tmp_path / "xref01.db"
    url = f"sqlite+aiosqlite:///{path}"
    # Build the schema at the head *before* this feature, then seed real rows.
    _alembic(url, "upgrade", "an01")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    _insert(con, "parts", {"id": "pA", "org_id": "orgA", "name": "Brake pad"})
    con.commit()
    con.close()

    _alembic(url, "upgrade", "head")
    con = sqlite3.connect(path)
    # (a) the table + its search index + the dedupe unique index exist
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "part_cross_refs" in tables
    idx = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='part_cross_refs'")}
    assert "ix_part_cross_refs_org_norm" in idx
    uniques = [r[1] for r in con.execute("PRAGMA index_list('part_cross_refs')") if r[2]]  # r[2]=unique
    assert uniques, "the (part_id, norm) unique constraint must exist"
    # (b) the pre-existing part survived and has no cross-refs (no backfill)
    assert con.execute("SELECT name FROM parts WHERE id='pA'").fetchone()[0] == "Brake pad"
    assert con.execute("SELECT COUNT(*) FROM part_cross_refs").fetchone()[0] == 0
    # (c) the new org flag exists, is nullable, and the existing row is NULL (read as on)
    cols = {r[1]: r for r in con.execute("PRAGMA table_info('organisations')")}
    assert "inv_enable_cross_refs" in cols
    assert con.execute("SELECT inv_enable_cross_refs FROM organisations WHERE id='orgA'").fetchone()[0] is None
    con.close()

    # (d) downgrade removes the column + table cleanly, then upgrade restores them
    _alembic(url, "downgrade", "-1")
    con = sqlite3.connect(path)
    assert "part_cross_refs" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "inv_enable_cross_refs" not in {r[1] for r in con.execute("PRAGMA table_info('organisations')")}
    con.close()
    _alembic(url, "upgrade", "head")


@pytest.mark.skipif(ON_PG, reason="SQLite file DB; FK cascade also proven on Postgres by the app suite")
def test_hard_delete_cascades_refs(tmp_path):
    path = tmp_path / "xref01_cascade.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "head")
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys=ON")               # SQLite needs this per connection
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    _insert(con, "parts", {"id": "pA", "org_id": "orgA", "name": "Brake pad"})
    for i, (v, n) in enumerate([("0123-ABC", "0123abc"), ("OEM.9", "oem9")]):
        _insert(con, "part_cross_refs",
                {"id": f"x{i}", "org_id": "orgA", "part_id": "pA", "value": v, "norm": n,
                 "created_at": "2026-12-30 00:00:00"})
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM part_cross_refs").fetchone()[0] == 2
    con.execute("DELETE FROM parts WHERE id='pA'")       # a true row delete cascades
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM part_cross_refs").fetchone()[0] == 0
    con.close()
