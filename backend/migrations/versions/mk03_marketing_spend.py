"""P3-08: what the shop spent on marketing, per month, source and (optionally) campaign, so the
Marketing report can show cost per paying job.

New table marketing_spend. Downgrade drops it (only the spend entered since).

Revision ID: mk03
Revises: mk02
"""
import sqlalchemy as sa
from alembic import op

revision = "mk03"
down_revision = "mk02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "marketing_spend",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("org_id", sa.String(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("campaign", sa.String(120), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_by_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"]),
        sa.ForeignKeyConstraint(["created_by_id"], ["employees.id"]),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_marketing_spend_amount_not_negative")),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_marketing_spend_org_month", "marketing_spend", ["org_id", "month"])


def downgrade() -> None:
    op.drop_index("ix_marketing_spend_org_month", table_name="marketing_spend")
    op.drop_table("marketing_spend")
