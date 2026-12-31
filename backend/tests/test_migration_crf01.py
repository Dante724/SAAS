"""crf01: shops already here get a start date two weeks out, a later shop none; forms are untouched.
Estimates there are count as shared as they stand, so a customer who has the link can still answer."""
import sqlite3
from datetime import date, timedelta

from backend.tests.test_dbi_migrations import _at, _insert, _ok, _two_shops


def test_crf01_gives_existing_shops_notice_and_round_trips(tmp_path):
    path, url = _at(tmp_path, "an01", "crf01")
    con = sqlite3.connect(path)
    _two_shops(con)
    _insert(con, "orders", {"id": "est1", "org_id": "orgA", "order_number": "E1", "is_estimate": 1, "estimate_revision": 3})
    _insert(con, "orders", {"id": "job1", "org_id": "orgA", "order_number": "W1", "is_estimate": 0, "estimate_revision": 1})
    con.commit()
    con.close()
    for step in (("upgrade", "crf01"), ("downgrade", "an01"), ("upgrade", "crf01")):
        _ok(url, *step)
    con = sqlite3.connect(path)
    due = {str(date.today() + timedelta(days=n)) for n in (13, 14, 15)}      # the run may cross midnight
    assert {r[0] for r in con.execute("SELECT customer_rule_from FROM organisations")} <= due
    _insert(con, "organisations", {"id": "orgC", "name": "New shop", "account_id": "acct-orgC"})
    assert con.execute("SELECT customer_rule_from FROM organisations WHERE id = 'orgC'").fetchone() == (None,)
    assert dict(con.execute("SELECT id, estimate_shared_revision FROM orders WHERE id IN ('est1', 'job1')").fetchall()) == {"est1": 3, "job1": None}
    con.close()
