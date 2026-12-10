"""Phase 1 F1: index audit_log.request_id.

A bulk run writes one summary row (services/bulk_log.record_bulk) plus the row-level changes of
every job it touched, all with the same request_id. "Show the 38 rows" of a run filters on it, and
audit_log is the largest table, so the lookup needs its own index.

On Postgres it is built CONCURRENTLY inside an autocommit block, so writes to the log are never
blocked while it builds (engineering review M10). SQLite uses a plain CREATE INDEX. Both directions
are idempotent (IF [NOT] EXISTS), so a half-finished run can be re-run.

Revision ID: p1b01
Revises: d1a1
"""
import sqlalchemy as sa
from alembic import op

revision = "p1b01"
down_revision = "d1a1"
branch_labels = None
depends_on = None

NAME = "ix_audit_log_request_id"


def _has_index() -> bool:
    return NAME in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("audit_log")}


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.create_index(NAME, "audit_log", ["request_id"], postgresql_concurrently=True, if_not_exists=True)
    elif not _has_index():
        op.create_index(NAME, "audit_log", ["request_id"])


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.drop_index(NAME, table_name="audit_log", postgresql_concurrently=True, if_exists=True)
    elif _has_index():
        op.drop_index(NAME, table_name="audit_log")
