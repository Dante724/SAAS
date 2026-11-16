"""al1a1 on real data (security fix wave, PR L): the activity-log columns, backfill and append-only
triggers; the roles' discount cap and the new rights written from what each role has today.

SQLite (main CI job): backfill, rights per rule (explicit, legacy, the admin role), backups, UPDATE
refused afterwards, downgrade restores everything, and upgrade again.
Postgres (backend-postgres job): the same plus the API-key backfill from diff.via_api_key, and
DELETE / TRUNCATE refused by the trigger; downgrade drops it.
"""
import json
import sqlite3
import uuid

import pytest
from sqlalchemy.engine import make_url

from backend.tests import db_isolation
from backend.tests.test_dbi_migrations import (
    _SUITE_URL,
    ON_PG,
    _at,
    _insert,
    _ok,
    _pg,
    _pg_insert,
    _two_shops,
)

PREV = "m22a1"

EXPLICIT = {"can_set_discount": True, "can_create_returns": False, "can_transfer_money": True,
            "can_view_payroll": False, "can_manage_payroll": True, "can_edit_sale_price": True}
LEGACY = {"can_create_returns": False}


def _seed(con):
    _two_shops(con)
    _insert(con, "employees", {"id": "emp-1", "org_id": "orgA", "name": "Anna", "email": "a@x.dev"})
    _insert(con, "roles", {"id": "r-exp", "org_id": "orgA", "name": "Desk", "perms_explicit": 1,
                           "permissions": json.dumps(EXPLICIT)})
    _insert(con, "roles", {"id": "r-leg", "org_id": "orgA", "name": "Old", "perms_explicit": 0,
                           "permissions": json.dumps(LEGACY)})
    _insert(con, "roles", {"id": "r-adm", "org_id": "orgA", "name": "admin", "perms_explicit": 0,
                           "permissions": json.dumps({"all": "write"})})
    _insert(con, "audit_log", {"id": "a-sys", "org_id": "orgA", "action": "order.update", "entity_type": "order"})
    _insert(con, "audit_log", {"id": "a-staff", "org_id": "orgA", "actor_id": "emp-1", "action": "role.update",
                               "entity_type": "role"})
    _insert(con, "audit_log", {"id": "a-pay", "org_id": "orgA", "actor_id": "emp-1",
                               "action": "payroll.attendance_wages", "entity_type": "employee"})
    _insert(con, "audit_log", {"id": "a-wage", "org_id": "orgA", "actor_id": "emp-1", "action": "employee.update",
                               "entity_type": "employee", "diff": json.dumps({"wage_value": [10, 12]})})


def test_al1a1_sqlite_backfill_rights_and_round_trip(tmp_path):
    path, url = _at(tmp_path, PREV, "al1a1")
    con = sqlite3.connect(path)
    _seed(con)
    con.commit()
    con.close()
    _ok(url, "upgrade", "al1a1")
    con = sqlite3.connect(path)
    rows = {r[0]: r[1:] for r in con.execute("SELECT id, actor_type, source, pay_keys FROM audit_log")}
    assert rows["a-sys"][:2] == ("system", "system") and rows["a-staff"][:2] == ("staff", "staff")
    assert json.loads(rows["a-pay"][2]) == ["*"] and json.loads(rows["a-wage"][2]) == ["*"]
    assert rows["a-staff"][2] is None
    perms = {r[0]: json.loads(r[1]) for r in con.execute("SELECT id, permissions FROM roles")}
    assert perms["r-exp"]["can_discount_no_approval"] is True and perms["r-exp"]["can_refund_cash"] is False
    assert perms["r-exp"]["can_override_fx_rate"] is True and perms["r-exp"]["can_view_pay_in_activity_log"] is False
    assert perms["r-exp"]["can_approve_time"] is True and perms["r-exp"]["can_export_gift_card_codes"] is False
    assert perms["r-leg"]["can_refund_cash"] is False and "can_discount_no_approval" not in perms["r-leg"]
    assert perms["r-adm"] == {"all": "write"}
    backups = {r[0] for r in con.execute("SELECT role_id FROM role_permission_backups WHERE migration = 'al1a1'")}
    assert backups == {"r-exp", "r-leg"}
    assert {r[1] for r in con.execute("PRAGMA table_info('roles')")} >= {"max_discount_pct"}
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE audit_log SET action = 'forged'")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE roles SET max_discount_pct = 120 WHERE id = 'r-exp'")
    with pytest.raises(sqlite3.IntegrityError):
        _insert(con, "audit_log", {"id": "a-bad", "org_id": "orgA", "action": "x", "entity_type": "x",
                                   "actor_type": "robot"})
    con.close()

    _ok(url, "downgrade", PREV)
    con = sqlite3.connect(path)
    assert "pay_keys" not in {r[1] for r in con.execute("PRAGMA table_info('audit_log')")}
    assert "max_discount_pct" not in {r[1] for r in con.execute("PRAGMA table_info('roles')")}
    perms = {r[0]: json.loads(r[1]) for r in con.execute("SELECT id, permissions FROM roles")}
    assert perms == {"r-exp": EXPLICIT, "r-leg": LEGACY, "r-adm": {"all": "write"}}
    con.execute("UPDATE audit_log SET action = action")       # the trigger is gone
    con.commit()
    con.close()
    _ok(url, "upgrade", "head")


@pytest.mark.skipif(not ON_PG, reason="the API-key backfill and DELETE/TRUNCATE triggers: backend-postgres job")
def test_pg_al1a1_backfill_triggers_and_round_trip():
    suite = make_url(_SUITE_URL)
    url = suite.set(database=f"{suite.database}_al{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", PREV)
        _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "A", "account_id": "acct-A"}))
        _pg(url, _pg_insert(url, "roles", {"id": "r-exp", "org_id": "orgA", "name": "Desk", "perms_explicit": True,
                                           "permissions": json.dumps(EXPLICIT)}),
            _pg_insert(url, "audit_log", {"id": "a-api", "org_id": "orgA", "action": "client.update",
                                          "entity_type": "client", "diff": json.dumps({"via_api_key": "key-1"})}))
        _ok(url, "upgrade", "head")
        assert _pg(url, "SELECT api_key_id, actor_type, source FROM audit_log WHERE id = 'a-api'")[0] == \
            ("key-1", "api_key", "api")
        perms = _pg(url, "SELECT permissions FROM roles WHERE id = 'r-exp'")[0][0]
        perms = perms if isinstance(perms, dict) else json.loads(perms)
        assert perms["can_discount_no_approval"] is True and perms["can_refund_cash"] is False
        for sql in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
            with pytest.raises(Exception, match="append-only"):
                _pg(url, sql)
        assert not _pg(url, "SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid")
        _ok(url, "downgrade", PREV)
        assert not _pg(url, "SELECT 1 FROM pg_trigger WHERE tgname LIKE 'audit_log_no_%'")
        perms = _pg(url, "SELECT permissions FROM roles WHERE id = 'r-exp'")[0][0]
        assert (perms if isinstance(perms, dict) else json.loads(perms)) == EXPLICIT
        _ok(url, "upgrade", "head")
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
