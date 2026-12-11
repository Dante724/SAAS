"""F15's migration (p1d01): "Export products" is written on every role from "Manage inventory",
and the downgrade strips it. SQLite, against a database built by the migrations (up, down, up)."""
import importlib.util
import itertools
import json
import sqlite3

import pytest

from backend.services import permissions as P
from backend.tests.test_sec_e_migration import ON_PG, VERSIONS, _alembic, _insert


def _module():
    spec = importlib.util.spec_from_file_location("_mig_p1d01", VERSIONS / "p1d01_export_products_right.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_copy_matches_the_service():
    mig = _module()
    assert mig.down_revision == "p1c01"
    assert mig.FOLLOWS == {"can_export_products": P.LATER_FOLLOWS["can_export_products"]} and mig.OPT_IN == P.OPT_IN
    samples = [{}, {"all": "write"}, {"can_manage_inventory": True}, {"can_manage_inventory": False},
               {"can_export_products": False, "can_manage_inventory": True},
               {c: True for c in P.ALL_CODES - {"can_export_products"}},
               {c: False for c in P.ALL_CODES - {"can_export_products"}}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert mig.grant(perms, explicit) == P.grant_later_codes(perms, explicit, ["can_export_products"])


@pytest.mark.skipif(ON_PG, reason="SQLite file database; Postgres runs the same data-only SQL")
def test_up_down_up(tmp_path):
    path = tmp_path / "p1d01.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "p1c01")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    roles = {
        "r-inv": (1, {"can_manage_inventory": True}),
        "r-noinv": (1, {"can_manage_inventory": False}),
        "r-set": (1, {"can_manage_inventory": True, "can_export_products": False}),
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

    _alembic(url, "upgrade", "p1d01")
    up = perms()
    assert up["r-inv"]["can_export_products"] is True
    assert up["r-noinv"]["can_export_products"] is False
    assert up["r-set"]["can_export_products"] is False                # an existing value is kept
    assert up["r-legacy"] == {}                                       # deny-wins: allowed anyway
    assert up["r-legacy-off"]["can_export_products"] is False
    assert up["r-admin"] == {"all": "write"}

    _alembic(url, "downgrade", "p1c01")
    down = perms()
    assert all("can_export_products" not in p for p in down.values())
    assert down["r-inv"] == {"can_manage_inventory": True}

    _alembic(url, "upgrade", "p1d01")
    again = perms()
    # r-set's value existed before the code did (a test-only case): the downgrade stripped it, so the
    # second upgrade writes it from Manage inventory like every other role
    assert again.pop("r-set")["can_export_products"] is True
    assert again == {k: v for k, v in up.items() if k != "r-set"}


@pytest.mark.skipif(not ON_PG, reason="Postgres only: the backend-postgres job / scripts/test_pg.sh")
def test_pg_up_down_up():
    import uuid

    from sqlalchemy.engine import make_url

    from backend.tests import db_isolation
    from backend.tests.test_dbi_migrations import _SUITE_URL, _ok, _pg, _pg_insert
    suite = make_url(_SUITE_URL)
    from urllib.parse import unquote
    # unquoted: alembic's env puts the URL in a configparser, where a "%" (the socket path's %2F) breaks
    url = unquote(suite.set(database=f"{suite.database}_p1d{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False))
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", "p1c01")
        _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"}))
        _pg(url, *[_pg_insert(url, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": explicit,
                                             "permissions": json.dumps(perms)})
                   for rid, explicit, perms in (("r-inv", True, {"can_manage_inventory": True}),
                                                ("r-noinv", True, {"can_manage_inventory": False}),
                                                ("r-admin", False, {"all": "write"}))])

        def perms():
            return {r: (p if isinstance(p, dict) else json.loads(p))
                    for r, p in _pg(url, "SELECT id, permissions FROM roles")}
        _ok(url, "upgrade", "p1d01")
        up = perms()
        assert up["r-inv"]["can_export_products"] is True and up["r-noinv"]["can_export_products"] is False
        assert up["r-admin"] == {"all": "write"}
        _ok(url, "downgrade", "p1c01")
        assert all("can_export_products" not in p for p in perms().values())
        _ok(url, "upgrade", "head")
        # later revisions add rights of their own (rv03: can_merge_products): compare this one's code
        again = perms()
        assert {r: p.get("can_export_products") for r, p in again.items()} == \
            {r: p.get("can_export_products") for r, p in up.items()}
        assert again["r-admin"] == {"all": "write"}
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
