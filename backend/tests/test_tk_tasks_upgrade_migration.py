"""Tasks upgrade migration (tk_tasks_upgrade_rich_recur): existing rows upgrade in place, no
backfill of description_doc, server_defaults materialise, and down->up round-trips. Built against a
real migrated database (not create_all), SQLite here; the jsonb-type and json-path asserts run only
on the Postgres leg (CI). Reuses the migration-test harness from test_sec_e_migration.
"""
import importlib.util
import json
import sqlite3

import pytest

from backend.tests.test_sec_e_migration import ON_PG, VERSIONS, _alembic, _insert

REV = "tk_tasks_upgrade_rich_recur"


def _module():
    spec = importlib.util.spec_from_file_location(f"_mig_{REV}", VERSIONS / f"{REV}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_revision_chains_after_the_verified_head():
    mod = _module()
    assert mod.revision == REV
    assert mod.down_revision == "an01"   # must equal `alembic heads` before this migration


@pytest.mark.skipif(ON_PG, reason="SQLite file DB; the PG upgrade/jsonb path is checked on the Postgres CI leg")
def test_existing_rows_upgrade_without_backfill_or_rewrite(tmp_path):
    path = tmp_path / "tk.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "an01")               # the head before this migration
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    _insert(con, "tasks", {"id": "t1", "org_id": "orgA", "title": "Old one",
                           "description": "replace the glass", "priority": 2, "status": "todo"})
    _insert(con, "tasks", {"id": "t2", "org_id": "orgA", "title": "No desc",
                           "description": None, "priority": 0, "status": "todo"})
    _insert(con, "event_feed_items", {"id": "f1", "org_id": "orgA", "entity_type": "task",
                                      "entity_id": "t1", "item_type": "comment", "body": "hi"})
    con.commit()
    con.close()

    _alembic(url, "upgrade", REV)
    con = sqlite3.connect(path)
    cols = {c[1] for c in con.execute("PRAGMA table_info('tasks')")}
    for c in ("description_doc", "recurrence_rule", "recurrence_series_id", "require_checklist_done"):
        assert c in cols, c
    rows = {r[0]: r for r in con.execute(
        "SELECT id, description, priority, description_doc, recurrence_series_id, require_checklist_done FROM tasks")}
    # no backfill: description_doc is NULL on every existing row
    assert rows["t1"][3] is None and rows["t2"][3] is None
    # existing description + priority untouched (no rewrite)
    assert rows["t1"][1] == "replace the glass" and rows["t1"][2] == 2
    assert rows["t2"][1] is None and rows["t2"][2] == 0
    # server_default materialised on existing rows
    assert rows["t1"][4] is None                     # recurrence_series_id null
    assert rows["t1"][5] is None                     # require_checklist_done null = inherit org default
    # org default materialised
    org_default = con.execute("SELECT require_checklist_done_default FROM organisations WHERE id='orgA'").fetchone()[0]
    assert org_default in (0, False)
    # feed columns added, null on existing rows
    feed_cols = {c[1] for c in con.execute("PRAGMA table_info('event_feed_items')")}
    assert "edited_at" in feed_cols and "deleted_at" in feed_cols
    f1 = con.execute("SELECT edited_at, deleted_at FROM event_feed_items WHERE id='f1'").fetchone()
    assert f1 == (None, None)
    # new tables + hot-FK indexes
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"task_checklist_items", "task_templates"} <= tables
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "ix_tasks_recurrence_series_id" in idx
    assert "ix_task_checklist_items_task_id" in idx
    assert "ix_task_templates_owner_employee_id" in idx
    con.close()

    # down -> up round-trip
    _alembic(url, "downgrade", "-1")
    con = sqlite3.connect(path)
    cols = {c[1] for c in con.execute("PRAGMA table_info('tasks')")}
    assert "description_doc" not in cols and "recurrence_rule" not in cols
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "task_checklist_items" not in tables and "task_templates" not in tables
    # original data intact after downgrade
    assert con.execute("SELECT description FROM tasks WHERE id='t1'").fetchone()[0] == "replace the glass"
    con.close()
    _alembic(url, "upgrade", REV)                    # re-runnable


@pytest.mark.skipif(not ON_PG, reason="jsonb type + json-path read are Postgres-only")
def test_description_doc_is_real_jsonb_on_postgres(tmp_path):
    import os
    import subprocess
    import sys
    url = os.environ["DATABASE_URL"]               # the Postgres leg points here
    base = url.rsplit("/", 1)[0] + "/tk_mig_jsonb"
    # run the whole chain on a scratch database, then inspect the column type and a json path
    env = dict(os.environ, ENVIRONMENT="test", SEED_DEMO="false", DATABASE_URL=base)
    env.pop("TEST_DATABASE_URL", None)
    import sqlalchemy as sa
    admin = sa.create_engine(url.replace("+asyncpg", "").rsplit("/", 1)[0] + "/postgres",
                             isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.exec_driver_sql("DROP DATABASE IF EXISTS tk_mig_jsonb")
        c.exec_driver_sql("CREATE DATABASE tk_mig_jsonb")
    try:
        subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", REV],
                       cwd=VERSIONS.parents[2], env=env, capture_output=True, text=True, timeout=600, check=True)
        eng = sa.create_engine(base.replace("+asyncpg", ""))
        with eng.connect() as c:
            typ = c.exec_driver_sql(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name='tasks' AND column_name='description_doc'").scalar()
            assert typ == "jsonb", typ
            c.exec_driver_sql("INSERT INTO organisations (id, name) VALUES ('o','S')")
            c.exec_driver_sql(
                "INSERT INTO tasks (id, org_id, title, status, priority, require_checklist_done, description_doc) "
                "VALUES ('t','o','T','todo',0,false,%s)", (json.dumps({"type": "doc", "content": []}),))
            c.commit()
            got = c.exec_driver_sql("SELECT description_doc->>'type' FROM tasks WHERE id='t'").scalar()
            assert got == "doc"
    finally:
        with admin.connect() as c:
            c.exec_driver_sql("DROP DATABASE IF EXISTS tk_mig_jsonb")
