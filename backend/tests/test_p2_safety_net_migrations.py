"""Phase 2 safety nets: the two migrations go up, down and up again, on SQLite and on Postgres.

- cb01_recently_deleted adds the deleted_records table (every column nullable) and drops it on the
  way down; nothing else changes.
- rv03_merge_products writes "Merge products" on every role from "Manage roles" + "Delete products"
  (a frozen copy of services/permissions.grant_later_codes) and strips it on the way down.
- p2sn01 joins them into one head.
"""
import importlib.util
import itertools
import json
import sqlite3

import pytest

from backend.services import permissions as P
from backend.tests.test_sec_e_migration import ON_PG, VERSIONS, _alembic, _insert

CODE = "can_merge_products"


def _module(name):
    spec = importlib.util.spec_from_file_location(f"_mig_{name}", VERSIONS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_revisions_and_the_frozen_copy_match_the_service():
    cb, rv, join = _module("cb01_recently_deleted"), _module("rv03_merge_products"), _module("p2sn01_join_safety_nets")
    assert cb.revision == "cb01_recently_deleted" and cb.down_revision == "mmain03"
    assert rv.revision == "rv03_merge_products" and rv.down_revision == "mmain03"
    assert set(join.down_revision) == {"cb01_recently_deleted", "rv03_merge_products"}
    assert rv.FOLLOWS == {CODE: P.LATER_FOLLOWS[CODE]} and rv.OPT_IN == P.OPT_IN
    samples = [{}, {"all": "write"}, {"can_manage_roles": True, "can_delete_products": True},
               {"can_manage_roles": True, "can_delete_products": False}, {"can_manage_roles": False},
               {CODE: False, "can_manage_roles": True, "can_delete_products": True},
               {c: True for c in P.ALL_CODES - {CODE}}, {c: False for c in P.ALL_CODES - {CODE}}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert rv.grant(perms, explicit) == P.grant_later_codes(perms, explicit, [CODE])


ROLES = {
    "r-admin-explicit": (1, {"can_manage_roles": True, "can_delete_products": True}),
    "r-manager": (1, {"can_manage_roles": False, "can_delete_products": True}),
    "r-legacy": (0, {}),
    "r-legacy-off": (0, {"can_delete_products": False}),
    "r-creator": (0, {"all": "write"}),
}


def _check_up(up):
    assert up["r-admin-explicit"][CODE] is True
    assert up["r-manager"][CODE] is False
    assert up["r-legacy"] == {}                     # deny-wins: allowed anyway, nothing written
    assert up["r-legacy-off"][CODE] is False
    assert up["r-creator"] == {"all": "write"}


@pytest.mark.skipif(ON_PG, reason="SQLite file database; the Postgres test below runs the same steps")
def test_up_down_up_sqlite(tmp_path):
    path = tmp_path / "p2sn.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "mmain03")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    for rid, (explicit, perms) in ROLES.items():
        _insert(con, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": explicit,
                               "permissions": json.dumps(perms)})
    con.commit()
    con.close()

    def state():
        c = sqlite3.connect(path)
        perms = {r: json.loads(p) for r, p in c.execute("SELECT id, permissions FROM roles")}
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols = {r[1]: r[3] for r in c.execute("PRAGMA table_info('deleted_records')")}
        c.close()
        return perms, tables, cols

    _alembic(url, "upgrade", "head")
    up, tables, cols = state()
    _check_up(up)
    assert "deleted_records" in tables
    assert set(cols) == {"id", "org_id", "entity_type", "entity_id", "payload_enc", "deleted_by_id",
                         "deleted_at", "expires_at"}
    assert not any(notnull for name, notnull in cols.items() if name != "id")      # additive and nullable

    _alembic(url, "downgrade", "mmain03")
    down, tables, _ = state()
    assert "deleted_records" not in tables
    assert down == {rid: perms for rid, (_e, perms) in ROLES.items()}              # exactly as before

    _alembic(url, "upgrade", "head")
    again, tables, _ = state()
    assert again == up and "deleted_records" in tables


@pytest.mark.skipif(not ON_PG, reason="Postgres only: the backend-postgres job / scripts/test_pg.sh")
def test_up_down_up_postgres():
    import uuid
    from urllib.parse import unquote

    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    from backend.tests.test_dbi_migrations import _SUITE_URL, _ok, _pg, _pg_insert
    suite = make_url(_SUITE_URL)
    url = unquote(suite.set(database=f"{suite.database}_p2sn{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False))
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", "mmain03")
        _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"}))
        _pg(url, *[_pg_insert(url, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": bool(explicit),
                                             "permissions": json.dumps(perms)})
                   for rid, (explicit, perms) in ROLES.items()])

        def perms():
            return {r: (p if isinstance(p, dict) else json.loads(p))
                    for r, p in _pg(url, "SELECT id, permissions FROM roles")}

        def has_table():
            return bool(_pg(url, "SELECT 1 FROM information_schema.tables WHERE table_name = 'deleted_records'"))

        _ok(url, "upgrade", "head")
        up = perms()
        _check_up(up)
        assert has_table()
        nullable = dict(_pg(url, "SELECT column_name, is_nullable FROM information_schema.columns "
                                 "WHERE table_name = 'deleted_records'"))
        assert all(v == "YES" for k, v in nullable.items() if k != "id")
        _ok(url, "downgrade", "mmain03")
        assert not has_table()
        assert perms() == {rid: p for rid, (_e, p) in ROLES.items()}
        _ok(url, "upgrade", "head")
        assert perms() == up and has_table()
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
