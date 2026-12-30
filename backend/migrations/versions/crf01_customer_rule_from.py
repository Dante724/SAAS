"""New jobs need a customer: shops already here get two weeks' notice before the rule starts.

Adds organisations.customer_rule_from (nullable). Existing shops get today + 14 days; a shop created
later has no date, so the rule applies from its first job. Forms a shop has saved are not touched.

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


def downgrade() -> None:
    op.drop_column("organisations", "customer_rule_from")
