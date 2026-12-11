"""Phase 2 P2-02: the bulk-run record (bulk_runs) and its per-row undo values (bulk_run_rows).

Additive only: two new tables, nothing existing changes. Every boolean has a server default and
every count defaults to 0, so a row written by an older app version is still valid.

Revision ID: bk01_bulk_runs
Revises: mmain03
"""
import sqlalchemy as sa
from alembic import op

revision = "bk01_bulk_runs"
down_revision = "mmain03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bulk_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("org_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(length=10), server_default="bulk", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="done", nullable=False),
        sa.Column("entity_type", sa.String(length=30), server_default="order", nullable=False),
        sa.Column("action", sa.String(length=30), nullable=False),
        sa.Column("value", sa.String(length=100), nullable=True),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("total_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("done_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("skipped_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("preview", sa.JSON(), nullable=True),
        sa.Column("silent", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("undoable", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("undo_until", sa.DateTime(), nullable=True),
        sa.Column("undone_at", sa.DateTime(), nullable=True),
        sa.Column("undone_by_id", sa.String(), nullable=True),
        sa.Column("undo_result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('bulk','export','import')", name=op.f("ck_bulk_runs_kind_valid")),
        sa.CheckConstraint("status IN ('running','done')", name=op.f("ck_bulk_runs_status_valid")),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"], name=op.f("fk_bulk_runs_org_id_organisations")),
        sa.ForeignKeyConstraint(["actor_id"], ["employees.id"], name=op.f("fk_bulk_runs_actor_id_employees"),
                                ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["undone_by_id"], ["employees.id"],
                                name=op.f("fk_bulk_runs_undone_by_id_employees"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_runs")),
    )
    op.create_index("ix_bulk_runs_org_created", "bulk_runs", ["org_id", "created_at"])

    op.create_table(
        "bulk_run_rows",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("org_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("entity_id", sa.String(), nullable=False),
        sa.Column("old_value", sa.String(length=100), nullable=True),
        sa.Column("new_value", sa.String(length=100), nullable=True),
        sa.Column("outcome", sa.String(length=10), server_default="done", nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=True),
        sa.Column("undo_outcome", sa.String(length=10), nullable=True),
        sa.Column("undo_reason", sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"], name=op.f("fk_bulk_run_rows_org_id_organisations")),
        sa.ForeignKeyConstraint(["run_id"], ["bulk_runs.id"], name=op.f("fk_bulk_run_rows_run_id_bulk_runs"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_run_rows")),
    )
    op.create_index("ix_bulk_run_rows_run", "bulk_run_rows", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_bulk_run_rows_run", table_name="bulk_run_rows")
    op.drop_table("bulk_run_rows")
    op.drop_index("ix_bulk_runs_org_created", table_name="bulk_runs")
    op.drop_table("bulk_runs")
