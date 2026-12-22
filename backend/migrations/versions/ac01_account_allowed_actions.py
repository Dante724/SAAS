"""Cashbox allowed actions: the Access tab of a cash account is saved and obeyed.

Null = every action allowed, which is how every cashbox behaved before this column.

Revision ID: ac01
Revises: pa03
"""
import sqlalchemy as sa
from alembic import op

revision = "ac01"
down_revision = "pa03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("accounts") as b:
        b.add_column(sa.Column("allowed_actions", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("accounts") as b:
        b.drop_column("allowed_actions")
