"""Employee photo: each person's own picture for the person circles (like Orderry's avatar).

Null = no photo, the circle shows initials, which is how every employee looked before.

Revision ID: ph01
Revises: ac01
"""
import sqlalchemy as sa
from alembic import op

revision = "ph01"
down_revision = "ac01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("employees") as b:
        b.add_column(sa.Column("avatar_blob_id", sa.String(), nullable=True))
        b.create_foreign_key(b.f("fk_employees_avatar_blob_id_media_blobs"), "media_blobs",
                             ["avatar_blob_id"], ["id"], ondelete="SET NULL")
        # the media file guard finds the person a photo belongs to by it (routers/media._unbound_kind)
        b.create_index(b.f("ix_employees_avatar_blob_id"), ["avatar_blob_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("employees") as b:
        b.drop_index(b.f("ix_employees_avatar_blob_id"))
        b.drop_constraint(b.f("fk_employees_avatar_blob_id_media_blobs"), type_="foreignkey")
        b.drop_column("avatar_blob_id")
