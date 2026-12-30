"""PR1 — the inrem01 migration upgrades existing rows and holds the dedupe constraint.

Runs alembic on a throwaway SQLite DB stamped at the parent revision (an01), inserts legacy rows
the way old code would (no new columns), upgrades, and asserts the server-defaults materialised
in-DB (not just as a Python default on new inserts). The Postgres leg of the same assertions runs
in CI (the whole suite runs on Postgres); the batch-mode downgrade round-trip is the SQLite risk
this pins directly.
"""
import sqlite3
import uuid

from backend.tests.test_dbi_migrations import _alembic, _at, _insert, _ok


def _rows(con, sql, *args):
    return con.execute(sql, args).fetchall()


def test_existing_rows_get_invoice_reminder_defaults(tmp_path):
    path, url = _at(tmp_path, "an01", "inrem_pre")
    con = sqlite3.connect(path)
    org = f"org-{uuid.uuid4().hex[:8]}"
    _insert(con, "organisations", {"id": org, "name": "Dunning Co", "account_id": f"acct-{org}"})
    # A legacy appointment/order rule and a legacy invoice, written without any of the new columns.
    _insert(con, "notification_rules", {"id": "rule-legacy", "org_id": org, "module": "order",
                                        "scope": "client", "event": "created", "channel": "email"})
    _insert(con, "invoices", {"id": "inv-legacy", "org_id": org, "invoice_number": "INV-OLD",
                              "status": "issued", "total": 120.0, "amount_paid": 0.0})
    con.commit()
    con.close()

    _ok(url, "upgrade", "inrem01")

    con = sqlite3.connect(path)
    rule = _rows(con, "SELECT anchor, offset_days, repeat_mode, send_time_of_day, "
                      "min_balance_threshold, suppress_on_partial, preset "
                      "FROM notification_rules WHERE id='rule-legacy'")[0]
    assert rule[0] == "event"          # anchor: the legacy rule is untouched, not invoice-shaped
    assert rule[1] == 0                # offset_days
    assert rule[2] == "once"           # repeat_mode
    assert rule[3] == "09:00"          # send_time_of_day
    assert float(rule[4]) == 0.0       # min_balance_threshold
    assert rule[5] in (1, True)        # suppress_on_partial materialised true
    assert rule[6] is None             # preset

    inv = _rows(con, "SELECT reminders_opted_out, reminder_count_sent, payment_promise_date, "
                     "reminders_paused_until, last_reminder_sent_at FROM invoices WHERE id='inv-legacy'")[0]
    assert inv[0] in (0, False)        # reminders_opted_out materialised false
    assert inv[1] == 0                 # reminder_count_sent materialised 0
    assert inv[2] is None and inv[3] is None and inv[4] is None

    log_cols = [r[1] for r in con.execute("PRAGMA table_info('notification_logs')")]
    assert "invoice_id" in log_cols
    assert _rows(con, "SELECT name FROM sqlite_master WHERE name='invoice_reminder_sends'")

    # The unique dedupe constraint is live after the migration.
    con.execute("INSERT INTO invoice_reminder_sends (id, org_id, invoice_id, rule_id, period_key, created_at) "
                "VALUES ('s1', ?, 'inv-legacy', 'rule-legacy', '2026-12-30', '2026-12-30')", (org,))
    con.commit()
    try:
        con.execute("INSERT INTO invoice_reminder_sends (id, org_id, invoice_id, rule_id, period_key, created_at) "
                    "VALUES ('s2', ?, 'inv-legacy', 'rule-legacy', '2026-12-30', '2026-12-30')", (org,))
        con.commit()
        raised = False
    except sqlite3.IntegrityError:
        raised = True
    con.close()
    assert raised, "uq_invoice_reminder_send did not reject a duplicate (invoice, rule, period)"


def test_inrem01_downgrade_then_upgrade_round_trips(tmp_path):
    """batch_alter_table means SQLite can drop the added columns too: down one, back to head."""
    path, url = _at(tmp_path, "inrem01", "inrem_rt")
    _ok(url, "downgrade", "an01")
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info('notification_rules')")]
    assert "anchor" not in cols
    assert not con.execute("SELECT name FROM sqlite_master WHERE name='invoice_reminder_sends'").fetchone()
    con.close()
    _ok(url, "upgrade", "inrem01")
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info('notification_rules')")]
    assert "anchor" in cols
    con.close()
