"""L-1 spike: the SQLAlchemy session events the activity log relies on behave as assumed, on
SQLite and on Postgres (TEST_DATABASE_URL). If this fails after a SQLAlchemy upgrade, revisit
db/activity.py's savepoint handling before anything else.

What db/activity.py relies on (observed on SQLAlchemy 2.1):
- every flush can name the innermost REAL transaction it belongs to
  (``get_nested_transaction() or get_transaction()``), never a flush-internal subtransaction;
- a rolled-back savepoint fires ``after_soft_rollback`` with that same nested transaction;
- a closed savepoint keeps its ``parent`` link, so "was this change made inside a savepoint that
  was later rolled back?" is answered by walking parents (no re-tagging on release);
- ``before_commit`` fires for a savepoint RELEASE too (with the savepoint still open), so the
  writer only acts when no savepoint is open.
"""
import pytest
from sqlalchemy import event

from backend.models import Organisation


@pytest.mark.asyncio
async def test_savepoint_events(db):
    seen: list[tuple] = []
    tags: list = []

    def soft_rb(session, prev_tx):
        seen.append(("soft_rollback", prev_tx.nested, prev_tx is tags[-1]))

    def before_commit(session):
        seen.append(("before_commit", session.in_nested_transaction()))

    def after_flush(session, ctx):
        tx = session.get_nested_transaction() or session.get_transaction()
        tags.append(tx)
        seen.append(("flush", tx.nested))

    s = db.sync_session
    for name, fn in (("after_soft_rollback", soft_rb), ("before_commit", before_commit),
                     ("after_flush", after_flush)):
        event.listen(s, name, fn)
    try:
        db.add(Organisation(name="Spike"))
        await db.flush()
        root = s.get_transaction()
        try:
            async with db.begin_nested():
                db.add(Organisation(name="Gone"))
                await db.flush()
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        async with db.begin_nested():
            db.add(Organisation(name="Kept"))
        released = tags[-1]
        await db.commit()
    finally:
        for name, fn in (("after_soft_rollback", soft_rb), ("before_commit", before_commit),
                         ("after_flush", after_flush)):
            event.remove(s, name, fn)

    assert tags[0] is root and not root.nested
    # the rolled-back savepoint: its flush is tagged with it, and the soft rollback names it
    assert ("flush", True) in seen
    assert [e for e in seen if e[0] == "soft_rollback"] == [("soft_rollback", True, True)]
    # the released savepoint: a closed transaction keeps its parent (the root)
    assert released.nested and released.parent is root
    # before_commit fires for the release with the savepoint open, and once more for the outer commit
    assert [e for e in seen if e[0] == "before_commit"] == [("before_commit", True), ("before_commit", False)]
