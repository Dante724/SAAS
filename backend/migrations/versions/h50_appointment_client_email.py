"""H-50: appointments.client_email — keep the online visitor's email structured.

Additive and nullable: an online booking stored the typed email only inside `note`, so the
job made from it had no email. The column lets the booking carry phone + email to the client
created/linked at convert time (appointments._appointment_to_order).

Revision ID: h50
Revises: bq01
"""
import sqlalchemy as sa
from alembic import op

revision = "h50"
down_revision = "bq01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("appointments") as b:
        b.add_column(sa.Column("client_email", sa.String(length=200), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("appointments") as b:
        b.drop_column("client_email")
