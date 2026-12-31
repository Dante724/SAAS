"""PR2 — the invoice-reminder engine: offset math, suppression, dedupe, cancel-on-pay, seeder.

The two-worker race (real concurrent writers) lives in test_invoice_reminders_race_pg.py; everything
here runs on both SQLite and Postgres.
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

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
from backend.services.invoicing import settle_status

NOON = datetime(2026, 12, 30, 12, 0)   # a fixed "now", comfortably after the 09:00 send time


async def _org(db) -> str:
    org = Organisation(id=str(uuid.uuid4()), name="Dunning Co")
    db.add(org)
    await db.flush()
    return org.id


async def _sendable_invoice(db, org_id, *, due_at, total=100.0, amount_paid=0.0, status="issued",
                            with_order=True, consent_email=True, email="pat@example.test"):
    client = Client(org_id=org_id, name="Pat Rivera", email=email, consent_email=consent_email)
    db.add(client)
    await db.flush()
    order_id = None
    if with_order:
        loc = Location(org_id=org_id, name="Main")
        db.add(loc)
        await db.flush()
        order = Order(org_id=org_id, order_number=f"W-{uuid.uuid4().hex[:6]}",
                      location_id=loc.id, client_id=client.id, status="new")
        db.add(order)
        await db.flush()
        order_id = order.id
    inv = Invoice(org_id=org_id, invoice_number=f"INV-{uuid.uuid4().hex[:6]}", order_id=order_id,
                  client_id=client.id, status=status, total=total, amount_paid=amount_paid, due_at=due_at)
    db.add(inv)
    await db.flush()
    return inv, client


async def _rule(db, org_id, *, offset_days=0, channel="email", repeat_mode="once", max_sends=None,
                repeat_interval_days=None, suppress_on_partial=True, min_balance_threshold=0.0,
                working_hours_only=False, send_time_of_day="09:00"):
    rule = NotificationRule(org_id=org_id, module="invoice", scope="client", event="invoice_due",
                            anchor="invoice_due", channel=channel, offset_days=offset_days,
                            repeat_mode=repeat_mode, max_sends=max_sends,
                            repeat_interval_days=repeat_interval_days,
                            suppress_on_partial=suppress_on_partial,
                            min_balance_threshold=min_balance_threshold,
                            working_hours_only=working_hours_only, send_time_of_day=send_time_of_day,
                            active=True)
    db.add(rule)
    await db.flush()
    return rule


async def _logs(db, inv_id):
    return (await db.execute(select(NotificationLog).where(
        NotificationLog.invoice_id == inv_id))).scalars().all()


async def _ledger(db, inv_id):
    return (await db.execute(select(InvoiceReminderSend).where(
        InvoiceReminderSend.invoice_id == inv_id))).scalars().all()


# ── offset math ──────────────────────────────────────────────────────────────────────────────

async def test_due_today_offset_zero_queues_one_with_link_and_no_pay_now(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0)
    n = await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    assert n == 1
    logs = await _logs(db, inv.id)
    assert len(logs) == 1 and logs[0].status == "scheduled" and logs[0].order_id is None
    assert logs[0].trigger_event == "invoice_due" and logs[0].channel == "email"
    assert "/track/" in logs[0].body and "Pay now" not in logs[0].body
    led = await _ledger(db, inv.id)
    assert len(led) == 1 and led[0].period_key == "2026-12-30" and led[0].notification_log_id == logs[0].id


async def test_offset_plus_three_not_due_then_due(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=3)
    # due+2 09:30: the +3 moment (Jan 2 09:00) hasn't arrived
    assert await ir.queue_invoice_reminders(db, org_id=org, now=datetime(2027, 1, 1, 9, 30)) == 0
    assert await _logs(db, inv.id) == []
    # due+3 at 09:00 exactly: fires once
    assert await ir.queue_invoice_reminders(db, org_id=org, now=datetime(2027, 1, 2, 9, 0)) == 1


async def test_send_time_of_day_gate(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0, send_time_of_day="09:00")
    assert await ir.queue_invoice_reminders(db, org_id=org, now=datetime(2026, 12, 30, 8, 59)) == 0
    assert await ir.queue_invoice_reminders(db, org_id=org, now=datetime(2026, 12, 30, 9, 0)) == 1


async def test_backlog_burst_avoided_on_old_invoice(db):
    """Turning reminders on over an invoice already weeks overdue fires nothing: every offset
    moment is outside the catch-up window."""
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 1, 0, 0))
    for off in (0, 3, 7, 14):
        await _rule(db, org, offset_days=off)
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 0


# ── suppression ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("setup,expect", [
    ("opted_out", 0), ("paused", 0), ("promise", 0), ("below_threshold", 0),
    ("no_consent", 0), ("no_order", 0), ("void", 0), ("paid", 0), ("no_due_date", 0),
])
async def test_suppression(db, setup, expect):
    org = await _org(db)
    due = datetime(2026, 12, 30, 0, 0)
    kw = {}
    if setup == "no_consent":
        kw["consent_email"] = False
    if setup == "no_order":
        kw["with_order"] = False
    if setup == "void":
        kw["status"] = "void"
    if setup == "paid":
        kw["status"] = "paid"
    if setup == "no_due_date":
        due = None
    inv, _ = await _sendable_invoice(db, org, due_at=due, **kw)
    if setup == "opted_out":
        inv.reminders_opted_out = True
    if setup == "paused":
        inv.reminders_paused_until = NOON.date() + timedelta(days=5)
    if setup == "promise":
        inv.payment_promise_date = NOON.date() + timedelta(days=2)
    await db.flush()
    thresh = 500.0 if setup == "below_threshold" else 0.0
    await _rule(db, org, offset_days=0, min_balance_threshold=thresh)
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == expect
    assert len(await _ledger(db, inv.id)) == 0


async def test_threshold_boundary_sends_at_equal(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0), total=100.0)
    await _rule(db, org, offset_days=0, min_balance_threshold=100.0)   # balance == threshold: not below
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 1


async def test_partial_suppressed_by_default_but_sends_remaining_when_off(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0),
                                     total=100.0, amount_paid=30.0, status="partial")
    r = await _rule(db, org, offset_days=0, suppress_on_partial=True)
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 0
    r.suppress_on_partial = False
    await db.flush()
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 1
    body = (await _logs(db, inv.id))[0].body
    assert "70" in body   # the remaining balance, not the 100 total


# ── dedupe + repeating ─────────────────────────────────────────────────────────────────────

async def test_double_sweep_queues_once(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0)
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 1
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 0
    assert len(await _ledger(db, inv.id)) == 1
    assert len(await _logs(db, inv.id)) == 1


async def test_once_rule_never_repeats(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0, repeat_mode="once")
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 1
    assert await ir.queue_invoice_reminders(db, org_id=org, now=datetime(2027, 1, 10, 12, 0)) == 0


async def test_repeating_rule_caps_at_max_sends(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0, repeat_mode="repeating", repeat_interval_days=1, max_sends=3)
    now = NOON
    sends = 0
    for _ in range(6):   # sweep weekly-ish; each fresh period adds one until the cap
        sends += await ir.queue_invoice_reminders(db, org_id=org, now=now)
        now = now + timedelta(days=1)
    assert sends == 3
    led = await _ledger(db, inv.id)
    assert len(led) == 3 and len({x.period_key for x in led}) == 3


# ── cancel-on-pay (risk R1) ────────────────────────────────────────────────────────────────

async def test_on_invoice_settled_cancels_scheduled(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0)
    await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    inv.amount_paid, = (inv.total,)
    settle_status(inv)
    await db.flush()
    cancelled = await ir.cancel_invoice_reminders(db, inv)
    assert cancelled == 1
    log = (await _logs(db, inv.id))[0]
    assert log.status == "skipped" and log.error == "Invoice paid"


async def test_paid_invoice_queues_nothing_new(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0),
                                     total=100.0, amount_paid=100.0, status="paid")
    await _rule(db, org, offset_days=0)
    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 0


async def test_cancel_on_pay_through_credit_choke_point(db):
    """Risk R1: a payment recorded through the shared money-in path (_credit, the cash/finance
    choke point) cancels scheduled reminders, not only the online-card path."""
    from backend.services.invoice_money import apply_payment_to_invoice
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0), total=100.0)
    await _rule(db, org, offset_days=0)
    await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    assert (await _logs(db, inv.id))[0].status == "scheduled"
    await apply_payment_to_invoice(db, inv, 100.0, method="cash")
    await db.flush()
    assert (await _logs(db, inv.id))[0].status == "skipped"


async def test_dispatch_guard_skips_paid_invoice(db):
    """The send-time net: even if nothing cancelled it, run_due's _hold_or_skip skips a reminder
    for an invoice that is now settled, whatever path settled it."""
    from backend.services.notification_rules import _hold_or_skip
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0)
    await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    log = (await _logs(db, inv.id))[0]
    inv.amount_paid = inv.total
    settle_status(inv)
    await db.flush()
    skipped = await _hold_or_skip(db, org, log, NOON)
    assert skipped is True and log.status == "skipped"


# ── seeder ──────────────────────────────────────────────────────────────────────────────────

async def test_seeder_idempotent_and_lazy(db):
    org = await _org(db)
    assert await ir.seed_invoice_reminder_rules(db, org) == 4
    assert await ir.seed_invoice_reminder_rules(db, org) == 0
    rules = (await db.execute(select(NotificationRule).where(
        NotificationRule.org_id == org, NotificationRule.module == "invoice"))).scalars().all()
    assert len(rules) == 4 and sorted(r.offset_days for r in rules) == [0, 3, 7, 14]
    assert all(r.channel == "email" and r.active for r in rules)


async def test_lazy_seed_lights_up_existing_org_on_first_sweep(db):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    # No rules yet: the sweep seeds the 4 starters, then the offset-0 one fires today.
    n = await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    count = (await db.execute(select(func.count()).select_from(NotificationRule).where(
        NotificationRule.org_id == org, NotificationRule.module == "invoice"))).scalar()
    assert count == 4 and n == 1


# ── error leaves no ledger ghost (QA S2) ─────────────────────────────────────────────────────

async def test_queue_error_leaves_no_ledger_row(db, monkeypatch):
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    await _rule(db, org, offset_days=0)

    async def boom(*a, **k):
        raise RuntimeError("log build failed after the ledger claim")
    monkeypatch.setattr(ir, "_build_log", boom)

    n = await ir.queue_invoice_reminders(db, org_id=org, now=NOON)
    assert n == 0
    assert len(await _ledger(db, inv.id)) == 0   # the savepoint rolled the claim back
    assert len(await _logs(db, inv.id)) == 0


# ── owner-edited copy (override template) ────────────────────────────────────────────────────

async def test_queue_uses_owner_edited_template(db):
    """When a rule points at a NotificationTemplate (the owner gave it their own wording in the
    Settings card), the queued reminder carries that copy, not the built-in starter text."""
    from backend.models import NotificationTemplate
    org = await _org(db)
    inv, _ = await _sendable_invoice(db, org, due_at=datetime(2026, 12, 30, 0, 0))
    rule = await _rule(db, org, offset_days=0)
    t = NotificationTemplate(org_id=org, channel="email", trigger_event="invoice_due",
                             subject="Our own subject",
                             body_template="Hi {First Name}, pay {Invoice Number}: {Invoice Link}")
    db.add(t)
    await db.flush()
    rule.template_id = t.id
    await db.flush()

    assert await ir.queue_invoice_reminders(db, org_id=org, now=NOON) == 1
    log = (await _logs(db, inv.id))[0]
    assert log.subject == "Our own subject"
    assert log.body.startswith("Hi Pat, pay ") and "{First Name}" not in log.body
