"""sp01: payments get a split_id; the ones already there keep none, so nothing is guessed about them."""
import sqlite3

from backend.tests.test_dbi_migrations import _at, _insert, _ok, _two_shops


def test_sp01_leaves_old_payments_unmarked_and_round_trips(tmp_path):
    path, url = _at(tmp_path, "crf01", "sp01")
    con = sqlite3.connect(path)
    _two_shops(con)
    for pid in ("p1", "p2"):
        _insert(con, "payments", {"id": pid, "org_id": "orgA", "method": "cash", "kind": "payment", "amount": 10})
    con.commit()
    con.close()
    for step in (("upgrade", "sp01"), ("downgrade", "crf01"), ("upgrade", "sp01")):
        _ok(url, *step)
    con = sqlite3.connect(path)
    assert con.execute("SELECT id, split_id FROM payments ORDER BY id").fetchall() == [("p1", None), ("p2", None)]
    con.close()
