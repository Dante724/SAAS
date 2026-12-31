"""Join the two lines of migrations (payment split, and tasks / delivery addresses / contact numbers).

Also adds what the models name and those migrations left out: the unique contact number per shop, and
the indexes on the two new links.

Revision ID: op01
Revises: sp01, a1b2c3d4e5f6
"""
import sqlalchemy as sa
from alembic import op

revision = "op01"
down_revision = ("sp01", "a1b2c3d4e5f6")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("uq_clients_org_number", "clients", ["org_id", "client_number"], unique=True,
                    sqlite_where=sa.text("client_number IS NOT NULL"),
                    postgresql_where=sa.text("client_number IS NOT NULL"))
    op.create_index("ix_tasks_recurrence_parent_id", "tasks", ["recurrence_parent_id"])
    op.create_index("ix_appointments_service_category_id", "appointments", ["service_category_id"])


def downgrade() -> None:
    op.drop_index("ix_appointments_service_category_id", table_name="appointments")
    op.drop_index("ix_tasks_recurrence_parent_id", table_name="tasks")
    op.drop_index("uq_clients_org_number", table_name="clients")
