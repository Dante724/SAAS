"""Security fix wave, PR L: the activity log is append-only in the database itself. SQLite refuses
UPDATE; Postgres refuses UPDATE, DELETE and TRUNCATE, except a DELETE by retention (rows older
than 30 days) or the shop purge (an offboarded shop). The PG-only cases run in the CI
backend-postgres job."""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from backend.models import AuditLog, Organisation


async def _org(db, offboarded=False):
    o = Organisation(name=f"AO {uuid.uuid4().hex[:6]}",
                     offboarded_at=datetime.utcnow() if offboarded else None)
    db.add(o)
    await db.commit()
    return o.id


def _pg(db) -> bool:
    return db.bind.dialect.name == "postgresql"


async def _count(db, org) -> int:
    return (await db.execute(text("SELECT count(*) FROM audit_log WHERE org_id = :o AND entity_type = 'a'"), {"o": org})).scalar()


# 17
@pytest.mark.asyncio
async def test_update_is_refused(db):
    org = await _org(db)
    db.add(AuditLog(org_id=org, action="a.b", entity_type="a"))
    await db.commit()
    with pytest.raises((DBAPIError, IntegrityError)) as e:
        await db.execute(text("UPDATE audit_log SET action = 'forged' WHERE org_id = :o"), {"o": org})
    assert "append-only" in str(e.value)
    await db.rollback()


# 18
@pytest.mark.asyncio
async def test_delete_and_truncate_refused_on_postgres_except_purges(db):
    if not _pg(db):
        pytest.skip("Postgres only: SQLite triggers can't see a per-transaction flag")
    live, gone = await _org(db), await _org(db, offboarded=True)
    old = datetime.utcnow() - timedelta(days=40)
    for o in (live, gone):
        db.add_all([AuditLog(org_id=o, action="old", entity_type="a", created_at=old),
                    AuditLog(org_id=o, action="new", entity_type="a")])
    await db.commit()

    for sql in ("DELETE FROM audit_log WHERE org_id = :o", "TRUNCATE audit_log"):
        with pytest.raises(DBAPIError) as e:
            await db.execute(text(sql), {"o": live})
        assert "append-only" in str(e.value)
        await db.rollback()

    # retention: only rows past the 30-day minimum
    await db.execute(text("SELECT set_config('tekly.audit_purge', 'retention', true)"))
    await db.execute(text("DELETE FROM audit_log WHERE org_id = :o AND action = 'old'"), {"o": live})
    await db.commit()
    assert await _count(db, live) == 1
    await db.execute(text("SELECT set_config('tekly.audit_purge', 'retention', true)"))
    with pytest.raises(DBAPIError):
        await db.execute(text("DELETE FROM audit_log WHERE org_id = :o"), {"o": live})
    await db.rollback()
    # the flag is transaction-local: after a commit a plain DELETE is refused again
    with pytest.raises(DBAPIError):
        await db.execute(text("DELETE FROM audit_log WHERE org_id = :o"), {"o": gone})
    await db.rollback()

    # the shop purge: an offboarded shop only
    await db.execute(text("SELECT set_config('tekly.audit_purge', 'shop', true)"))
    with pytest.raises(DBAPIError):
        await db.execute(text("DELETE FROM audit_log WHERE org_id = :o"), {"o": live})
    await db.rollback()
    await db.execute(text("SELECT set_config('tekly.audit_purge', 'shop', true)"))
    await db.execute(text("DELETE FROM audit_log WHERE org_id = :o"), {"o": gone})
    await db.commit()
    assert await _count(db, gone) == 0 and await _count(db, live) == 1


# 19 ─ retention still deletes old rows through the trigger (purge_org sets the flag itself)
@pytest.mark.asyncio
async def test_retention_purge_passes_the_trigger(db):
    from backend.services import retention
    org = await _org(db)
    old = datetime.utcnow() - timedelta(days=100)
    db.add_all([AuditLog(org_id=org, action="old", entity_type="a", created_at=old),
                AuditLog(org_id=org, action="payroll.attendance_wages", entity_type="employee", created_at=old),
                AuditLog(org_id=org, action="new", entity_type="a")])
    await db.commit()
    done = await retention.purge_org(db, retention._Org(org, {"audit": 90}))
    assert done == {"audit": 1}
    left = (await db.execute(text("SELECT action FROM audit_log WHERE org_id = :o AND entity_type IN ('a', 'employee') "
                                  "ORDER BY action"), {"o": org})).scalars().all()
    assert left == ["new", "payroll.attendance_wages"]


def test_migration_triggers_match_the_models():
    import importlib.util
    import pathlib

    from backend import models
    p = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "al1a1_activity_log.py"
    spec = importlib.util.spec_from_file_location("al1a1", p)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.PG_TRIGGERS == models.AUDIT_LOG_PG_TRIGGERS
    assert mig.SQLITE_TRIGGERS == models.AUDIT_LOG_SQLITE_TRIGGERS
