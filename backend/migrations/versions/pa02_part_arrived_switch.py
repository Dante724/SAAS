"""P3-05: organisations.part_arrived_alerts, the shop's on/off switch for "Part arrived" alerts.

On for every shop, so nothing changes until a shop turns it off in Settings > General. NOT NULL
with a constant server default that stays: the previous image's inserts don't name the column.

Revision ID: pa02
Revises: pa01
"""
import sqlalchemy as sa
from alembic import op

revision = "pa02"
down_revision = "pa01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("organisations", sa.Column(
        "part_arrived_alerts", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("organisations") as b:
        b.drop_column("part_arrived_alerts")
