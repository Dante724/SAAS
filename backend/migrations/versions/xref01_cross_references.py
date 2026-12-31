"""Cross-references (part equivalents): a product/variant's alternative part numbers.

A new, empty table — no backfill, no row rewrites — so existing parts upgrade trivially. The
`inv_enable_cross_refs` flag is added nullable with no default (instant ADD COLUMN on Postgres,
NULL on every existing row), and the reader treats NULL as on (the parity default).

Revision ID: xref01
Revises: an01
"""
import sqlalchemy as sa
from alembic import op

revision = "xref01"
down_revision = "an01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "part_cross_refs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("part_id", sa.String(), sa.ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("value", sa.String(64), nullable=False),
        sa.Column("norm", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("part_id", "norm", name="uq_part_cross_refs_part_norm"),
    )
    op.create_index("ix_part_cross_refs_org_id", "part_cross_refs", ["org_id"])
    op.create_index("ix_part_cross_refs_part_id", "part_cross_refs", ["part_id"])
    op.create_index("ix_part_cross_refs_org_norm", "part_cross_refs", ["org_id", "norm"])
    op.add_column("organisations", sa.Column("inv_enable_cross_refs", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("organisations") as b:
        b.drop_column("inv_enable_cross_refs")
    op.drop_index("ix_part_cross_refs_org_norm", table_name="part_cross_refs")
    op.drop_index("ix_part_cross_refs_part_id", table_name="part_cross_refs")
    op.drop_index("ix_part_cross_refs_org_id", table_name="part_cross_refs")
    op.drop_table("part_cross_refs")
