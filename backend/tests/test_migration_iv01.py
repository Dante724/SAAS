"""iv01: stock movements keep four decimals and tell "free" from "not recorded"; down and up again keep the
amounts, the table's indexes and its checks."""
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.tests import db_isolation
from backend.tests.test_dbi_migrations import _SUITE_URL, ON_PG, _ok, _pg, _pg_insert

PREV = "fv01"
SHOW = "SELECT id, unit_cost FROM stock_movements ORDER BY id"
OLD = {"bought": 12.35, "zero": 0.0}


def _numbers(rows):
    return {i: None if c is None else float(c) for i, c in rows}


def test_iv01_round_trip_on_sqlite(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'iv01.db'}"
    eng = create_engine(url.replace("+aiosqlite", ""))

    def run(*stmts):
        with eng.begin() as con:
            return [con.execute(text(s)) for s in stmts][-1]

    def schema():
        with eng.connect() as con:
            return [(n, " ".join((s or "").split())) for n, s in con.execute(text(
                "SELECT name, sql FROM sqlite_master WHERE tbl_name IN ('stock_movements', 'write_off_lines', "
                "'purchase_return_lines') AND type = 'index' ORDER BY name")).all()]
    _ok(url, "upgrade", PREV)
    for key, cost in OLD.items():
        run("INSERT INTO stock_movements (id, org_id, part_id, location_id, movement_type, qty, unit_cost, created_at) "
            f"VALUES ('{key}', 'o', 'p', 'l', 'receive', 1, {cost}, '2026-01-01 00:00:00')")
    before = schema()
    for _again in range(2):
        _ok(url, "upgrade", "iv01")
        with eng.connect() as con:
            assert _numbers(con.execute(text(SHOW))) == {"bought": 12.35, "zero": None}
            assert "avg_cost" in {c[1] for c in con.execute(text("PRAGMA table_info('purchase_return_lines')"))}
            # the document lines' "moves something" check is still there
            assert "qty_nonzero" in con.execute(text("SELECT sql FROM sqlite_master WHERE name = 'write_off_lines'")).scalar()
        assert schema() == before
        run("UPDATE stock_movements SET unit_cost = 12.3456 WHERE id = 'bought'")
        _ok(url, "downgrade", PREV)
        with eng.connect() as con:
            assert _numbers(con.execute(text(SHOW))) == OLD
        assert schema() == before
    eng.dispose()


@pytest.mark.skipif(not ON_PG, reason="the same on Postgres: backend-postgres job")
def test_pg_iv01_round_trip():
    suite = make_url(_SUITE_URL)
    url = suite.set(database=f"{suite.database}_iv{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", PREV)
        _pg(url, _pg_insert(url, "organisations", {"id": "o", "name": "o", "account_id": "acct-o"}))
        _pg(url, _pg_insert(url, "locations", {"id": "l", "org_id": "o", "name": "Main"}))
        _pg(url, _pg_insert(url, "parts", {"id": "p", "org_id": "o", "name": "Cable"}))
        for key, cost in OLD.items():
            _pg(url, _pg_insert(url, "stock_movements", {
                "id": key, "org_id": "o", "part_id": "p", "location_id": "l", "movement_type": "receive", "unit_cost": cost}))
        for _again in range(2):
            _ok(url, "upgrade", "iv01")
            assert _numbers(_pg(url, SHOW)) == {"bought": 12.35, "zero": None}
            _pg(url, "UPDATE stock_movements SET unit_cost = 12.3456 WHERE id = 'bought'")
            assert _numbers(_pg(url, SHOW))["bought"] == 12.3456
            _ok(url, "downgrade", PREV)
            assert _numbers(_pg(url, SHOW)) == OLD
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
