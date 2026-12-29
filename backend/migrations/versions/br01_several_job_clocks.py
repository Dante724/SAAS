"""Several job clocks: what happens when someone starts another job

Revision ID: br01
Revises: bq01
Create Date: 2026-12-29

organisations.clock_job_switch / clock_max_jobs hold the shop's choice (pause the previous job, run
several at once, ask), employees.clock_job_switch one person's own. time_entries.shared marks time
split between jobs that ran together, time_entries.paused a job waiting to be resumed. The
one-running-timer index now leaves shared timers out.
"""
from alembic import op
import sqlalchemy as sa


revision = "br01"
down_revision = "bq01"
branch_labels = None
depends_on = None

INDEX = "uq_time_entries_running_employee"
ONE = "state = 'running' AND ended_at IS NULL"


def _index(where: str) -> None:
    op.create_index(INDEX, "time_entries", ["employee_id"], unique=True,
                    sqlite_where=sa.text(where), postgresql_where=sa.text(where))


def upgrade() -> None:
    op.add_column("organisations", sa.Column("clock_job_switch", sa.String(8), nullable=False, server_default="pause"))
    op.add_column("organisations", sa.Column("clock_max_jobs", sa.Integer(), nullable=False, server_default="2"))
    op.add_column("employees", sa.Column("clock_job_switch", sa.String(8), nullable=True))
    op.add_column("time_entries", sa.Column("shared", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("time_entries", sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.drop_index(INDEX, table_name="time_entries")
    _index(ONE + " AND NOT shared")


def downgrade() -> None:
    # Timers still running side by side can't exist under the old rule: stop them, for a manager to fix.
    op.execute("UPDATE time_entries SET state = 'stopped', ended_at = started_at, duration_sec = 0, "
               f"needs_review = true WHERE {ONE} AND shared")
    op.drop_index(INDEX, table_name="time_entries")
    _index(ONE)
    op.drop_column("time_entries", "paused")
    op.drop_column("time_entries", "shared")
    op.drop_column("employees", "clock_job_switch")
    op.drop_column("organisations", "clock_max_jobs")
    op.drop_column("organisations", "clock_job_switch")
