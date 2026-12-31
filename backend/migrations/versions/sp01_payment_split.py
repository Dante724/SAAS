"""One payment put on several invoices is shown as one: its rows share an id.

Adds payments.split_id (nullable). Rows already there keep none and are listed one by one: nothing
recorded says which of them were taken together, and two real payments can look exactly alike.

Revision ID: sp01
Revises: crf01
"""
import sqlalchemy as sa
from alembic import op

revision = "sp01"
down_revision = "crf01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("split_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("payments", "split_id")
