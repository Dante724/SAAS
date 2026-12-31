"""PR1 — data model for invoice payment reminders (dunning).

The schema for these tests is built by Base.metadata.create_all (conftest), so the new
columns/table must exist on the models. The migration itself is covered by
test_invoice_reminders_migration_pg.py against a stamped head on Postgres.
"""
import os
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.models import (
    Invoice,
    InvoiceReminderSend,
    NotificationLog,
    NotificationRule,
    Organisation,
)

ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")


async def _org(db) -> str:
    org = Organisation(id=str(uuid.uuid4()), name="Reminders Co")
    db.add(org)
    await db.flush()
    return org.id


async def test_notification_rule_invoice_columns_default(db):
    """A bare NotificationRule carries the new invoice-reminder fields with safe defaults, so an
    existing appointment/order rule keeps its meaning (anchor='event', nothing invoice-shaped)."""
    org_id = await _org(db)
    rule = NotificationRule(org_id=org_id, module="order", scope="client",
                            event="created", channel="email")
    db.add(rule)
    await db.flush()
    assert rule.anchor == "event"
    assert rule.offset_days == 0
    assert rule.repeat_mode == "once"
    assert rule.repeat_interval_days is None
    assert rule.max_sends is None
    assert rule.send_time_of_day == "09:00"
    assert float(rule.min_balance_threshold) == 0.0
    assert rule.suppress_on_partial is True
    assert rule.preset is None


async def test_invoice_reminder_state_columns_default(db):
    """A new invoice has empty reminder state: not opted out, zero sends, no promise/pause."""
    org_id = await _org(db)
    inv = Invoice(org_id=org_id, invoice_number="INV-1", total=100.0)
    db.add(inv)
    await db.flush()
    assert inv.payment_promise_date is None
    assert inv.reminders_paused_until is None
    assert inv.reminders_opted_out is False
    assert inv.last_reminder_sent_at is None
    assert inv.reminder_count_sent == 0


async def test_notification_log_has_invoice_id(db):
    """Reminder history attaches to the invoice via NotificationLog.invoice_id (null for order rules)."""
    org_id = await _org(db)
    inv = Invoice(org_id=org_id, invoice_number="INV-2", total=50.0)
    db.add(inv)
    await db.flush()
    log = NotificationLog(org_id=org_id, channel="email", status="scheduled", invoice_id=inv.id)
    db.add(log)
    await db.flush()
    assert log.invoice_id == inv.id


async def test_invoice_reminder_send_ledger_unique(db):
    """The dedupe ledger refuses a second row for the same (invoice, rule, period): this unique
    constraint is the idempotency guarantee a double sweep relies on."""
    org_id = await _org(db)
    inv = Invoice(org_id=org_id, invoice_number="INV-3", total=200.0)
    rule = NotificationRule(org_id=org_id, module="invoice", scope="client",
                            event="invoice_due", channel="email", anchor="invoice_due")
    db.add_all([inv, rule])
    await db.flush()

    db.add(InvoiceReminderSend(org_id=org_id, invoice_id=inv.id, rule_id=rule.id, period_key="2026-12-30"))
    await db.flush()

    db.add(InvoiceReminderSend(org_id=org_id, invoice_id=inv.id, rule_id=rule.id, period_key="2026-12-30"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_invoice_reminder_send_different_period_ok(db):
    """A repeating rule gets a fresh period_key each interval day, so a new day is a new row."""
    org_id = await _org(db)
    inv = Invoice(org_id=org_id, invoice_number="INV-4", total=200.0)
    rule = NotificationRule(org_id=org_id, module="invoice", scope="client",
                            event="invoice_due", channel="email", anchor="invoice_due")
    db.add_all([inv, rule])
    await db.flush()
    db.add(InvoiceReminderSend(org_id=org_id, invoice_id=inv.id, rule_id=rule.id, period_key="2026-12-30"))
    db.add(InvoiceReminderSend(org_id=org_id, invoice_id=inv.id, rule_id=rule.id, period_key="2027-01-06"))
    await db.flush()
    rows = (await db.execute(select(InvoiceReminderSend).where(
        InvoiceReminderSend.invoice_id == inv.id))).scalars().all()
    assert len(rows) == 2
