"""Invoice payment reminders (dunning) — data model.

Extends the notification-rule engine with invoice-due dunning rules, adds per-invoice reminder
state, a dedupe ledger (invoice_reminder_sends), and NotificationLog.invoice_id so reminder
history attaches to the invoice.

Every add is nullable or server-defaulted, so existing notification_rules / invoices /
notification_logs rows upgrade with no backfill: an existing rule materialises anchor='event'
(unchanged behaviour), an existing invoice materialises reminders_opted_out=false /
reminder_count_sent=0. Column alters run in batch mode so SQLite can downgrade them too.

Revision ID: inrem01
Revises: an01
"""
from alembic import op
import sqlalchemy as sa

revision = "inrem01"
down_revision = "an01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("notification_rules") as b:
        b.add_column(sa.Column("anchor", sa.String(20), nullable=False, server_default="event"))
        b.add_column(sa.Column("offset_days", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("repeat_mode", sa.String(10), nullable=False, server_default="once"))
        b.add_column(sa.Column("repeat_interval_days", sa.Integer(), nullable=True))
        b.add_column(sa.Column("max_sends", sa.Integer(), nullable=True))
        b.add_column(sa.Column("send_time_of_day", sa.String(5), nullable=False, server_default="09:00"))
        b.add_column(sa.Column("min_balance_threshold", sa.Numeric(12, 2), nullable=False, server_default="0"))
        b.add_column(sa.Column("suppress_on_partial", sa.Boolean(), nullable=False, server_default=sa.true()))
        b.add_column(sa.Column("preset", sa.String(20), nullable=True))

    with op.batch_alter_table("invoices") as b:
        b.add_column(sa.Column("payment_promise_date", sa.Date(), nullable=True))
        b.add_column(sa.Column("reminders_paused_until", sa.Date(), nullable=True))
        b.add_column(sa.Column("reminders_opted_out", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("last_reminder_sent_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("reminder_count_sent", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("notification_logs") as b:
        b.add_column(sa.Column("invoice_id", sa.String(), sa.ForeignKey("invoices.id"), nullable=True))
        b.create_index(b.f("ix_notification_logs_invoice_id"), ["invoice_id"], unique=False)

    op.create_table(
        "invoice_reminder_sends",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("invoice_id", sa.String(), sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("rule_id", sa.String(), sa.ForeignKey("notification_rules.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("period_key", sa.String(10), nullable=False),
        sa.Column("notification_log_id", sa.String(), sa.ForeignKey("notification_logs.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("invoice_id", "rule_id", "period_key", name="uq_invoice_reminder_send"),
    )
    op.create_index("ix_invoice_reminder_sends_org_id", "invoice_reminder_sends", ["org_id"], unique=False)
    op.create_index("ix_invoice_reminder_sends_invoice", "invoice_reminder_sends", ["invoice_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_invoice_reminder_sends_invoice", table_name="invoice_reminder_sends")
    op.drop_index("ix_invoice_reminder_sends_org_id", table_name="invoice_reminder_sends")
    op.drop_table("invoice_reminder_sends")

    with op.batch_alter_table("notification_logs") as b:
        b.drop_index(b.f("ix_notification_logs_invoice_id"))
        b.drop_column("invoice_id")

    with op.batch_alter_table("invoices") as b:
        b.drop_column("reminder_count_sent")
        b.drop_column("last_reminder_sent_at")
        b.drop_column("reminders_opted_out")
        b.drop_column("reminders_paused_until")
        b.drop_column("payment_promise_date")

    with op.batch_alter_table("notification_rules") as b:
        b.drop_column("preset")
        b.drop_column("suppress_on_partial")
        b.drop_column("min_balance_threshold")
        b.drop_column("send_time_of_day")
        b.drop_column("max_sends")
        b.drop_column("repeat_interval_days")
        b.drop_column("repeat_mode")
        b.drop_column("offset_days")
        b.drop_column("anchor")
