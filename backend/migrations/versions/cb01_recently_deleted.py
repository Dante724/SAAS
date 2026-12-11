"""P2-14: "Recently deleted" contacts (deleted_records).

A deleted contact is kept here for 30 days as an encrypted copy (services/recently_deleted), so it
can be restored with its original id. Additive: one new table, every column nullable. Downgrade
drops it (the copies are a 30-day convenience, not history).

Revision ID: cb01_recently_deleted
Revises: bk01_bulk_runs
"""
import sqlalchemy as sa
from alembic import op

revision = "cb01_recently_deleted"
down_revision = "bk01_bulk_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deleted_records",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=True),
        sa.Column("entity_type", sa.String(30), nullable=True),
        sa.Column("entity_id", sa.String(), nullable=True),
        sa.Column("payload_enc", sa.Text(), nullable=True),
        sa.Column("deleted_by_id", sa.String(), sa.ForeignKey("employees.id", ondelete="SET NULL"), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_deleted_records_org_id", "deleted_records", ["org_id"])
    op.create_index("ix_deleted_records_entity_id", "deleted_records", ["entity_id"])
    op.create_index("ix_deleted_records_expires_at", "deleted_records", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_deleted_records_expires_at", table_name="deleted_records")
    op.drop_index("ix_deleted_records_entity_id", table_name="deleted_records")
    op.drop_index("ix_deleted_records_org_id", table_name="deleted_records")
    op.drop_table("deleted_records")
