"""New jobs need a customer: shops already here get two weeks' notice before the rule starts.

Adds organisations.customer_rule_from (nullable). Existing shops get today + 14 days; a shop created
later has no date, so the rule applies from its first job. Forms a shop has saved are not touched.

Adds orders.estimate_shared_revision (nullable): the version of an estimate the customer was given.
Links to today's estimates may already be with their customers in ways nothing recorded (copied,
pasted in a message, the portal), so each counts as shared as it stands and stays answerable.

Adds devices.passcode_earlier_enc (nullable): other unlock codes known for an item, encrypted.

Revision ID: crf01
Revises: an01
"""
from datetime import date, timedelta

import sqlalchemy as sa
from alembic import op

revision = "crf01"
down_revision = "an01"
branch_labels = None
depends_on = None

NOTICE_DAYS = 14


def upgrade() -> None:
    op.add_column("organisations", sa.Column("customer_rule_from", sa.Date(), nullable=True))
    op.get_bind().execute(sa.text("UPDATE organisations SET customer_rule_from = :d"),
                          {"d": date.today() + timedelta(days=NOTICE_DAYS)})
    op.add_column("orders", sa.Column("estimate_shared_revision", sa.Integer(), nullable=True))
    op.get_bind().execute(sa.text("UPDATE orders SET estimate_shared_revision = COALESCE(estimate_revision, 1) "
                                  "WHERE is_estimate = :yes"), {"yes": True})
    op.add_column("devices", sa.Column("passcode_earlier_enc", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("devices", "passcode_earlier_enc")
    op.drop_column("orders", "estimate_shared_revision")
    op.drop_column("organisations", "customer_rule_from")
