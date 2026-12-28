"""an01 on a shop's real data: items that already share a number keep what they show, the oldest one
holds it in the register, another shop's same number is its own, and down/up works."""
import sqlite3
import uuid

import pytest
from sqlalchemy.engine import make_url

from backend.tests import db_isolation
from backend.tests.test_dbi_migrations import _SUITE_URL, ON_PG, _at, _insert, _ok, _pg, _pg_insert, _two_shops

PREV = "ph01"
ITEMS = [
    {"id": "old", "org_id": "orgA", "client_id": "cl-orgA", "hin": "US-ABC12345D404", "created_at": "2024-01-01 00:00:00"},
    {"id": "new", "org_id": "orgA", "client_id": "cl-orgA", "hin": "abc12345d404", "created_at": "2025-01-01 00:00:00"},
    {"id": "gone", "org_id": "orgA", "client_id": "cl-orgA", "hin": "ABC12345D404", "asset_status": "written_off",
     "created_at": "2023-01-01 00:00:00"},
    {"id": "none", "org_id": "orgA", "client_id": "cl-orgA", "serial": "N/A", "created_at": "2025-01-01 00:00:00"},
    {"id": "other", "org_id": "orgB", "client_id": "cl-orgB", "hin": "ABC12345D404", "created_at": "2025-01-01 00:00:00"},
]
HELD = {("orgA", "old", "ABC12345D404"), ("orgB", "other", "ABC12345D404")}
REGISTER = "SELECT org_id, device_id, key FROM asset_numbers"
SHOWN = "SELECT id, hin, serial FROM devices"
BEFORE = {(i["id"], i.get("hin"), i.get("serial")) for i in ITEMS}


def test_an01_sqlite_existing_duplicates_and_round_trip(tmp_path):
    path, url = _at(tmp_path, PREV, "an01")
    con = sqlite3.connect(path)
    _two_shops(con)
    for i in ITEMS:
        _insert(con, "devices", dict(i))
    con.commit()
    con.close()
    for step in (("upgrade", "an01"), ("downgrade", PREV), ("upgrade", "an01")):
        _ok(url, *step)
        con = sqlite3.connect(path)
        assert set(con.execute(SHOWN)) == BEFORE
        if step[0] == "upgrade":
            assert set(con.execute(REGISTER)) == HELD
            with pytest.raises(sqlite3.IntegrityError):
                con.execute("INSERT INTO asset_numbers SELECT 'x', org_id, 'new', kind, key, value, current, generated, "
                            "created_at FROM asset_numbers WHERE org_id = 'orgA'")
        con.close()


@pytest.mark.skipif(not ON_PG, reason="the same on Postgres: backend-postgres job")
def test_pg_an01_existing_duplicates_and_round_trip():
    suite = make_url(_SUITE_URL)
    url = suite.set(database=f"{suite.database}_an{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", PREV)
        for org in ("orgA", "orgB"):
            _pg(url, _pg_insert(url, "organisations", {"id": org, "name": org, "account_id": f"acct-{org}"}))
            _pg(url, _pg_insert(url, "clients", {"id": f"cl-{org}", "org_id": org, "name": org}))
        for i in ITEMS:
            _pg(url, _pg_insert(url, "devices", dict(i)))
        for step in (("upgrade", "an01"), ("downgrade", PREV), ("upgrade", "an01")):
            _ok(url, *step)
            assert {tuple(r) for r in _pg(url, SHOWN)} == BEFORE
            if step[0] == "upgrade":
                assert {tuple(r) for r in _pg(url, REGISTER)} == HELD
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
