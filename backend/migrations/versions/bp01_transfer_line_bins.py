"""The bins a transfer line leaves from and lands in (bin picker).

stock_transfer_lines.bins: [{"bin_id", "qty"}, ...] chosen at the source, used when the box is packed.
stock_transfer_lines.to_bin_id: the bin it goes into at the destination; a deleted bin leaves NULL.
Both nullable, and NULL keeps today's rule (the fixed draw order out, the default bin in).

Revision ID: bp01
Revises: rp01
"""
import sqlalchemy as sa
from alembic import op

revision = "bp01"
down_revision = "rp01"
branch_labels = None
depends_on = None

T, FK, IX = "stock_transfer_lines", "fk_stock_transfer_lines_to_bin", "ix_stock_transfer_lines_to_bin_id"


def upgrade() -> None:
    with op.batch_alter_table(T) as b:      # SQLite rebuilds the table to add the key; Postgres alters it
        b.add_column(sa.Column("bins", sa.JSON(), nullable=True))
        b.add_column(sa.Column("to_bin_id", sa.String(), nullable=True))
        b.create_foreign_key(FK, "storage_bins", ["to_bin_id"], ["id"], ondelete="SET NULL")
    op.create_index(IX, T, ["to_bin_id"])


def downgrade() -> None:
    op.drop_index(IX, table_name=T)
    with op.batch_alter_table(T) as b:
        b.drop_constraint(FK, type_="foreignkey")
        b.drop_column("to_bin_id")
        b.drop_column("bins")
