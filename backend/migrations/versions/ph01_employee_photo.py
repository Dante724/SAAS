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


def downgrade() -> None:
    with op.batch_alter_table("employees") as b:
        b.drop_column("avatar_blob_id")
