"""B-01: po_lines.unit_cost nullable (a blank cost is not a free one)

Revision ID: bq01
Revises: bp01
Create Date: 2026-12-28

A purchase-order line with no cost used to be stored as 0 and then received into stock at 0,
silently booking free stock and corrupting valuation. The column becomes nullable with no default so
a blank cost stays NULL — on receipt it falls back to the product's last known cost (with a warning)
or is refused, exactly like a manual stock posting. A deliberate 0 (a free line) is still stored as 0.
"""
from alembic import op
import sqlalchemy as sa


revision = "bq01"
down_revision = "bp01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("po_lines", schema=None) as batch_op:
        batch_op.alter_column(
            "unit_cost",
            existing_type=sa.Numeric(12, 2),
            nullable=True,
            server_default=None,
            existing_nullable=False,
        )


def downgrade() -> None:
    # Backfill any NULLs before restoring NOT NULL, so the downgrade can't fail on existing data.
    op.execute("UPDATE po_lines SET unit_cost = 0 WHERE unit_cost IS NULL")
    with op.batch_alter_table("po_lines", schema=None) as batch_op:
        batch_op.alter_column(
            "unit_cost",
            existing_type=sa.Numeric(12, 2),
            nullable=False,
            existing_nullable=True,
        )
