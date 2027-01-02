"""What a stock movement cost, as exact as its cost layer: four decimals, and empty when none was recorded
(0 = the goods were free). Write-off and supplier return lines keep the product's average cost when the
units left, so undoing them puts the average back.

Until now 0 also stood for "not recorded" and an undo read it that way, so the zeros already written become
empty. On Postgres stock_movements is rewritten once, in one statement.

Revision ID: iv01
Revises: fv01
"""
import sqlalchemy as sa
from alembic import op

revision = "iv01"
down_revision = "fv01"
branch_labels = None
depends_on = None

_LINES = ("write_off_lines", "purchase_return_lines")
_OLD, _NEW = sa.Numeric(12, 2), sa.Numeric(14, 4)


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    for table in _LINES:
        op.add_column(table, sa.Column("avg_cost", sa.Numeric(12, 4), nullable=True))
    if _pg():
        op.execute("ALTER TABLE stock_movements ALTER COLUMN unit_cost DROP NOT NULL, "
                   "ALTER COLUMN unit_cost TYPE NUMERIC(14,4) USING NULLIF(unit_cost, 0)")
        return
    with op.batch_alter_table("stock_movements") as b:
        b.alter_column("unit_cost", type_=_NEW, existing_type=_OLD, nullable=True, existing_nullable=False)
    op.execute("UPDATE stock_movements SET unit_cost = NULL WHERE unit_cost = 0")


def downgrade() -> None:
    if _pg():
        op.execute("ALTER TABLE stock_movements ALTER COLUMN unit_cost TYPE NUMERIC(12,2) "
                   "USING round(coalesce(unit_cost, 0), 2), ALTER COLUMN unit_cost SET NOT NULL")
    else:
        op.execute("UPDATE stock_movements SET unit_cost = round(coalesce(unit_cost, 0), 2)")
        with op.batch_alter_table("stock_movements") as b:
            b.alter_column("unit_cost", type_=_OLD, existing_type=_NEW, nullable=False, existing_nullable=True)
    for table in reversed(_LINES):
        op.drop_column(table, "avg_cost")
