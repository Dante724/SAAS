"""Finance records that can be undone or ticked off: an expense and a processor payout can be deleted
(kept on record with who, when and why), a drawer pay-in/out is voided with its cash transaction, and
an unbalanced drawer can be marked as looked at.

Revision ID: fv01
Revises: ut02
"""
import sqlalchemy as sa
from alembic import op

revision = "fv01"
down_revision = "ut02"
branch_labels = None
depends_on = None

_DELETED = ("expenses", "processor_payouts")


def upgrade() -> None:
    for table in _DELETED:
        with op.batch_alter_table(table) as b:
            b.add_column(sa.Column("deleted_at", sa.DateTime(), nullable=True))
            b.add_column(sa.Column("deleted_by_id", sa.String(), nullable=True))
            b.add_column(sa.Column("delete_reason", sa.String(300), nullable=True))
            b.create_foreign_key(f"fk_{table}_deleted_by_id_employees", "employees", ["deleted_by_id"], ["id"])
    op.add_column("cash_drawer_movements", sa.Column("voided_at", sa.DateTime(), nullable=True))
    with op.batch_alter_table("cash_shifts") as b:
        b.add_column(sa.Column("reviewed_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("reviewed_by_id", sa.String(), nullable=True))
        b.add_column(sa.Column("review_note", sa.String(300), nullable=True))
        b.create_foreign_key("fk_cash_shifts_reviewed_by_id_employees", "employees", ["reviewed_by_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("cash_shifts") as b:
        b.drop_constraint("fk_cash_shifts_reviewed_by_id_employees", type_="foreignkey")
        b.drop_column("review_note")
        b.drop_column("reviewed_by_id")
        b.drop_column("reviewed_at")
    op.drop_column("cash_drawer_movements", "voided_at")
    for table in reversed(_DELETED):
        with op.batch_alter_table(table) as b:
            b.drop_constraint(f"fk_{table}_deleted_by_id_employees", type_="foreignkey")
            b.drop_column("delete_reason")
            b.drop_column("deleted_by_id")
            b.drop_column("deleted_at")
