"""Per-report rights and price-level access on a role (Orderry: one tick per report on the role's
Reports tab, and "Access to prices" with one tick per price level).

roles.report_keys: the report keys the role may open; roles.price_type_ids: the price levels it may
use. Both nullable JSON, and NULL means all of them, so every existing role keeps exactly the
access it has today. Additive; the same on SQLite and Postgres.

Revision ID: rp01
Revises: ph01, zz01 (also joins the two heads left on parity)
"""
import sqlalchemy as sa
from alembic import op

revision = "rp01"
down_revision = ("ph01", "zz01")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("roles", sa.Column("report_keys", sa.JSON(), nullable=True))
    op.add_column("roles", sa.Column("price_type_ids", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("roles", "price_type_ids")
    op.drop_column("roles", "report_keys")
