"""A goods return on a job says how many of its units were put on the job while the product wasn't
tracked in stock (they never left a shelf). Empty on every return so far: all of them were counted.

Revision ID: ut02
Revises: ut01
"""
import sqlalchemy as sa
from alembic import op

revision = "ut02"
down_revision = "ut01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("client_return_lines", sa.Column("uncounted", sa.Numeric(14, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("client_return_lines", "uncounted")
