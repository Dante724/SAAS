"""P2-09: files attached to money records (a receipt on an expense or a transaction).

One new table, record_attachments: which record a stored file (media_blobs) was uploaded for. It is
the single source of who may open that file (routers/media). Additive only: no existing table or
column changes, media_blobs included.

Revision ID: at01
Revises: rv03_merge_products
"""
import sqlalchemy as sa
from alembic import op

revision = "at01"
down_revision = "rv03_merge_products"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "record_attachments",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("org_id", sa.String(), nullable=False),
        sa.Column("record_type", sa.String(length=20), nullable=False),
        sa.Column("record_id", sa.String(), nullable=False),
        sa.Column("blob_id", sa.String(), nullable=False),
        sa.Column("created_by_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"], name="fk_record_attachments_org_id_organisations"),
        sa.ForeignKeyConstraint(["blob_id"], ["media_blobs.id"], name="fk_record_attachments_blob_id_media_blobs",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["employees.id"],
                                name="fk_record_attachments_created_by_id_employees", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_record_attachments"),
        sa.UniqueConstraint("blob_id", name="uq_record_attachments_blob_id"),
        sa.CheckConstraint("record_type IN ('transaction', 'expense')",
                           name="record_type_valid"),
    )
    op.create_index("ix_record_attachments_created_by_id", "record_attachments", ["created_by_id"])
    op.create_index("ix_record_attachments_record", "record_attachments", ["org_id", "record_type", "record_id"])


def downgrade() -> None:
    op.drop_index("ix_record_attachments_record", table_name="record_attachments")
    op.drop_index("ix_record_attachments_created_by_id", table_name="record_attachments")
    op.drop_table("record_attachments")
