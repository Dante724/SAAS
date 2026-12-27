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


FK = "fk_employees_avatar_blob_id_media_blobs"
IX = "ix_employees_avatar_blob_id"
# SQLite can only add a foreign key by rebuilding the table, and that rebuild drops the lower(email)
# unique index (corg02 explains), so it is put back right after, as sb01a does.
EMAIL_IX = "CREATE UNIQUE INDEX IF NOT EXISTS uq_employees_email_lower ON employees (lower(email))"


def upgrade() -> None:
    sqlite = op.get_bind().dialect.name == "sqlite"
    op.add_column("employees", sa.Column("avatar_blob_id", sa.String(), nullable=True))
    if sqlite:
        with op.batch_alter_table("employees") as b:
            b.create_foreign_key(FK, "media_blobs", ["avatar_blob_id"], ["id"], ondelete="SET NULL")
        op.execute(EMAIL_IX)
    else:
        op.create_foreign_key(FK, "employees", "media_blobs", ["avatar_blob_id"], ["id"], ondelete="SET NULL")
    # the media file guard finds the person a photo belongs to by it (routers/media._unbound_kind)
    op.create_index(IX, "employees", ["avatar_blob_id"], unique=False)


def downgrade() -> None:
    sqlite = op.get_bind().dialect.name == "sqlite"
    op.drop_index(IX, table_name="employees")
    if not sqlite:
        op.drop_constraint(FK, "employees", type_="foreignkey")
    with op.batch_alter_table("employees") as b:
        if sqlite:
            b.drop_constraint(FK, type_="foreignkey")
        b.drop_column("avatar_blob_id")
    if sqlite:
        op.execute(EMAIL_IX)
