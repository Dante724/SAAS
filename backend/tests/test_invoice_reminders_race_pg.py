"""PR2 — the dedupe ledger is race-safe under real concurrent writers (risk R2).

Two sweeps queueing the same (invoice, rule, period) at once: exactly one wins on the
UniqueConstraint; the loser's INSERT raises inside its savepoint, is rolled back and swallowed, so
one ledger row and one NotificationLog remain. SQLite can't model this (it serialises writers and
ignores the concurrency), which is the whole point of pinning it on Postgres.
"""
import asyncio
import os
import uuid
from datetime import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import (
    Client,
    Invoice,
    InvoiceReminderSend,
    Location,
    NotificationLog,
    NotificationRule,
    Order,
    Organisation,
)
from backend.services import invoice_reminders as ir

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"),
                             reason="real concurrent writers + unique-constraint race: backend-postgres job")
NOON = datetime(2026, 12, 30, 12, 0)
WAIT = 15


async def _sweep(Session, org_id):
    async with Session() as s:
        return await ir.queue_invoice_reminders(s, org_id=org_id, now=NOON)


@pg_only
@pytest.mark.asyncio
async def test_two_concurrent_sweeps_queue_exactly_one(db):
    org = Organisation(id=str(uuid.uuid4()), name="Race Co")
    db.add(org)
    await db.flush()
    loc = Location(org_id=org.id, name="Main")
    client = Client(org_id=org.id, name="Pat", email="pat@example.test", consent_email=True)
    db.add_all([loc, client])
    await db.flush()
    order = Order(org_id=org.id, order_number=f"W-{uuid.uuid4().hex[:6]}",
                  location_id=loc.id, client_id=client.id, status="new")
    db.add(order)
    await db.flush()
    inv = Invoice(org_id=org.id, invoice_number="INV-RACE", order_id=order.id, client_id=client.id,
                  status="issued", total=100.0, due_at=datetime(2026, 12, 30, 0, 0))
    rule = NotificationRule(org_id=org.id, module="invoice", scope="client", event="invoice_due",
                            anchor="invoice_due", channel="email", offset_days=0, repeat_mode="once",
                            max_sends=1, active=True)
    db.add_all([inv, rule])
    await db.commit()

    Session = async_sessionmaker(db.bind, expire_on_commit=False)
    r1, r2 = await asyncio.wait_for(asyncio.gather(_sweep(Session, org.id), _sweep(Session, org.id)), WAIT)

    assert {r1, r2} == {0, 1}, ("exactly one sweep queues, the other claims nothing", r1, r2)
    async with Session() as s:
        led = (await s.execute(select(func.count()).select_from(InvoiceReminderSend).where(
            InvoiceReminderSend.invoice_id == inv.id))).scalar()
        logs = (await s.execute(select(func.count()).select_from(NotificationLog).where(
            NotificationLog.invoice_id == inv.id))).scalar()
    assert led == 1, f"one ledger claim survives the race, got {led}"
    assert logs == 1, f"one reminder queued, got {logs}"
