"""P3-05: "Your part has arrived" — part_arrivals.

One row per job per stock arrival that made a waiting job's part available. The job shows it
("Part arrived: iPhone 13 screen") until someone dismisses it, texts the customer, or the job's
status changes. New table only; nothing existing changes.

Revision ID: pa01
Revises: ch02
"""
import sqlalchemy as sa
from alembic import op

revision = "pa01"
down_revision = "ch02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "part_arrivals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("org_id", sa.String(), nullable=False),
        sa.Column("order_id", sa.String(), nullable=False),
        sa.Column("part_ids", sa.JSON(), nullable=True),
        sa.Column("parts", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("cleared_at", sa.DateTime(), nullable=True),
        sa.Column("cleared_by_id", sa.String(), nullable=True),
        sa.Column("cleared_how", sa.String(length=20), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["cleared_by_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_part_arrivals_org_id", "part_arrivals", ["org_id"])
    op.create_index("ix_part_arrivals_order_id", "part_arrivals", ["order_id"])
    op.create_index("ix_part_arrivals_cleared_by_id", "part_arrivals", ["cleared_by_id"])
    op.create_index("ix_part_arrivals_org_order", "part_arrivals", ["org_id", "order_id"])


def downgrade() -> None:
    op.drop_index("ix_part_arrivals_org_order", table_name="part_arrivals")
    op.drop_index("ix_part_arrivals_cleared_by_id", table_name="part_arrivals")
    op.drop_index("ix_part_arrivals_order_id", table_name="part_arrivals")
    op.drop_index("ix_part_arrivals_org_id", table_name="part_arrivals")
    op.drop_table("part_arrivals")
