"""P3-05: part_arrivals.created_at is always set, as the model says.

pa01 made the column nullable while the model has it NOT NULL. The app always writes it, so no row
should be empty; any that is takes the time it was cleared, else now.

Revision ID: pa03
Revises: pa02
"""
import sqlalchemy as sa
from alembic import op

revision = "pa03"
down_revision = "pa02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE part_arrivals SET created_at = COALESCE(cleared_at, CURRENT_TIMESTAMP) WHERE created_at IS NULL")
    with op.batch_alter_table("part_arrivals") as b:
        b.alter_column("created_at", existing_type=sa.DateTime(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("part_arrivals") as b:
        b.alter_column("created_at", existing_type=sa.DateTime(), nullable=True)
