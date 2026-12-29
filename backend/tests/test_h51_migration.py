"""h51's migration: the five write-off rights are written on every role from "Manage inventory",
and the downgrade strips them. SQLite (up, down, up) and Postgres, same data-only SQL."""
import importlib.util
import itertools
import json
import sqlite3

import pytest

from backend.services import permissions as P
from backend.tests.test_sec_e_migration import ON_PG, VERSIONS, _alembic, _insert

CODES = ("can_write_off_assets", "can_view_write_offs", "can_create_write_offs",
         "can_edit_write_offs", "can_delete_write_offs")


def _module():
    spec = importlib.util.spec_from_file_location("_mig_h51", VERSIONS / "h51_writeoff_rights.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_copy_matches_the_service():
    mig = _module()
    assert mig.down_revision == "h50"
    assert mig.CODES == CODES and mig.OPT_IN == P.OPT_IN
    assert mig.FOLLOWS == {c: P.LATER_FOLLOWS[c] for c in CODES}
    samples = [{}, {"all": "write"}, {"can_manage_inventory": True}, {"can_manage_inventory": False},
               {"can_create_write_offs": False, "can_manage_inventory": True},
               {c: True for c in P.ALL_CODES - set(CODES)},
               {c: False for c in P.ALL_CODES - set(CODES)}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert mig.grant(perms, explicit) == P.grant_later_codes(perms, explicit, list(CODES))


@pytest.mark.skipif(ON_PG, reason="SQLite file database; Postgres runs the same data-only SQL")
def test_up_down_up(tmp_path):
    path = tmp_path / "h51.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "h50")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    roles = {
        "r-inv": (1, {"can_manage_inventory": True}),
        "r-noinv": (1, {"can_manage_inventory": False}),
        "r-set": (1, {"can_manage_inventory": True, "can_create_write_offs": False}),
        "r-legacy": (0, {}),
        "r-legacy-off": (0, {"can_manage_inventory": False}),
        "r-admin": (0, {"all": "write"}),
    }
    for rid, (explicit, perms) in roles.items():
        _insert(con, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": explicit,
                               "permissions": json.dumps(perms)})
    con.commit()
    con.close()

    def perms():
        c = sqlite3.connect(path)
        out = {r: json.loads(p) for r, p in c.execute("SELECT id, permissions FROM roles")}
        c.close()
        return out

    _alembic(url, "upgrade", "h51")
    up = perms()
    # an existing can_manage_inventory role gets ALL five rights True (no behaviour change)
    assert all(up["r-inv"][c] is True for c in CODES)
    assert all(up["r-noinv"][c] is False for c in CODES)
    assert up["r-set"]["can_create_write_offs"] is False            # an existing value is kept
    assert up["r-set"]["can_delete_write_offs"] is True             # the others still follow
    assert up["r-legacy"] == {}                                     # deny-wins: allowed anyway
    assert all(up["r-legacy-off"][c] is False for c in CODES)
    assert up["r-admin"] == {"all": "write"}                        # creator role untouched

    _alembic(url, "downgrade", "h50")
    down = perms()
    assert all(c not in p for p in down.values() for c in CODES)
    assert down["r-inv"] == {"can_manage_inventory": True}

    _alembic(url, "upgrade", "h51")
    again = perms()
    # r-set's kept value existed before the code did: the downgrade stripped it, so the second
    # upgrade writes it from Manage inventory like every other role
    assert again.pop("r-set")["can_create_write_offs"] is True
    assert again == {k: v for k, v in up.items() if k != "r-set"}


@pytest.mark.skipif(not ON_PG, reason="Postgres only: the backend-postgres job / scripts/test_pg.sh")
def test_pg_up_down_up():
    import uuid
    from urllib.parse import unquote

    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    from backend.tests.test_dbi_migrations import _SUITE_URL, _ok, _pg, _pg_insert
    suite = make_url(_SUITE_URL)
    url = unquote(suite.set(database=f"{suite.database}_h51{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False))
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", "h50")
        _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"}))
        _pg(url, *[_pg_insert(url, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": explicit,
                                             "permissions": json.dumps(perms)})
                   for rid, explicit, perms in (("r-inv", True, {"can_manage_inventory": True}),
                                                ("r-noinv", True, {"can_manage_inventory": False}),
                                                ("r-admin", False, {"all": "write"}))])

        def perms():
            return {r: (p if isinstance(p, dict) else json.loads(p))
                    for r, p in _pg(url, "SELECT id, permissions FROM roles")}
        _ok(url, "upgrade", "h51")
        up = perms()
        assert all(up["r-inv"][c] is True for c in CODES)
        assert all(up["r-noinv"][c] is False for c in CODES)
        assert up["r-admin"] == {"all": "write"}
        _ok(url, "downgrade", "h50")
        assert all(c not in p for p in perms().values() for c in CODES)
        _ok(url, "upgrade", "head")
        again = perms()
        assert {r: {c: p.get(c) for c in CODES} for r, p in again.items()} == \
            {r: {c: p.get(c) for c in CODES} for r, p in up.items()}
        assert again["r-admin"] == {"all": "write"}
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
