"""Security fix wave, PR D: staff time requests (audit logic F3 / H5).

time_entries gets what a "Request" needs: why it is flagged (review_reason), the reason the person
gave (request_reason), the clock's first punch before any hand edit (original_started_at /
original_ended_at), who made the entry (created_by_id) and who reviewed it (reviewed_by_id,
reviewed_at). All nullable, so the change is instant on Postgres and nothing old is flagged:
flagging existing hand-made rows would hold up payrolls already in progress.

- created_by_id is backfilled from the entry's "create" audit row (144ay), where there is one.
- ix_time_entries_review (org_id, needs_review, started_at) serves the flagged-time window query.
  It starts with org_id, so the old single-column ix_time_entries_org_id is dropped (DB-17).
- created_by_id and reviewed_by_id get their own index (every FK column leads an index).
- can_approve_time needs no data step: al1a1 already stored it on every role from
  can_manage_payroll; this PR only starts enforcing it and shows it in the role editor.

Revision ID: d1a1
Revises: c1a3
"""
import sqlalchemy as sa
from alembic import op

revision = "d1a1"
down_revision = "c1a3"
branch_labels = None
depends_on = None

REASONS = ("manual", "self_edit", "api", "too_long", "auto_stop", "clipped", "empty")
REASON_CHECK = f"review_reason IN ({', '.join(repr(v) for v in REASONS)})"


FKS = (("fk_time_entries_created_by_id_employees", "created_by_id"),
       ("fk_time_entries_reviewed_by_id_employees", "reviewed_by_id"))


def _columns():
    return [
        sa.Column("review_reason", sa.String(16), nullable=True),
        sa.Column("request_reason", sa.String(500), nullable=True),
        sa.Column("original_started_at", sa.DateTime(), nullable=True),
        sa.Column("original_ended_at", sa.DateTime(), nullable=True),
        sa.Column("created_by_id", sa.String(), nullable=True),
        sa.Column("reviewed_by_id", sa.String(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
    ]


def _saved_sql(conn):
    return {n: q for n, q in conn.execute(sa.text(
        "SELECT name, sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name = 'time_entries' AND sql IS NOT NULL")).fetchall()}


def _sqlite_rebuild(conn, change):
    """SQLite can't add a REFERENCES column or a CHECK in place: rebuild through batch mode, then
    put back every index the rebuild lost or changed (alembic reflects the partial one-running-
    timer index only partly), as w2b01 does."""
    before = _saved_sql(conn)
    with op.batch_alter_table("time_entries", recreate="always") as b:
        change(b)
    after = _saved_sql(conn)
    for name, sql in before.items():
        if " ".join(after.get(name, "").split()) != " ".join(sql.split()):
            if name in after:
                op.execute(f'DROP INDEX "{name}"')
            op.execute(sql)


def upgrade() -> None:
    conn = op.get_bind()
    have = {c["name"] for c in sa.inspect(conn).get_columns("time_entries")}
    cols = [c for c in _columns() if c.name not in have]

    def change(b):
        for col in cols:
            b.add_column(col)
        for name, col in FKS:
            b.create_foreign_key(name, "employees", [col], ["id"])
        b.create_check_constraint("review_reason_valid", sa.text(REASON_CHECK))

    if conn.dialect.name == "sqlite":
        _sqlite_rebuild(conn, change)
    else:
        for col in cols:
            op.add_column("time_entries", col)
        for name, col in FKS:
            op.create_foreign_key(name, "time_entries", "employees", [col], ["id"])
        op.create_check_constraint("review_reason_valid", "time_entries", sa.text(REASON_CHECK))
    op.create_index("ix_time_entries_created_by_id", "time_entries", ["created_by_id"])
    op.create_index("ix_time_entries_reviewed_by_id", "time_entries", ["reviewed_by_id"])
    op.create_index("ix_time_entries_review", "time_entries", ["org_id", "needs_review", "started_at"])
    op.drop_index("ix_time_entries_org_id", table_name="time_entries")     # a prefix of the one above
    # who made it: the actor of the entry's first "create" audit row (only real employees)
    conn.execute(sa.text("""
        UPDATE time_entries SET created_by_id = (
            SELECT a.actor_id FROM time_entry_audits a
            JOIN employees e ON e.id = a.actor_id
            WHERE a.time_entry_id = time_entries.id AND a.action = 'create'
            ORDER BY a.at LIMIT 1)
        WHERE created_by_id IS NULL"""))


def downgrade() -> None:
    conn = op.get_bind()
    op.create_index("ix_time_entries_org_id", "time_entries", ["org_id"])
    op.drop_index("ix_time_entries_review", table_name="time_entries")
    op.drop_index("ix_time_entries_reviewed_by_id", table_name="time_entries")
    op.drop_index("ix_time_entries_created_by_id", table_name="time_entries")

    def change(b):
        b.drop_constraint("review_reason_valid", type_="check")
        for name, _col in FKS:
            b.drop_constraint(name, type_="foreignkey")
        for col in reversed(_columns()):
            b.drop_column(col.name)

    if conn.dialect.name == "sqlite":
        _sqlite_rebuild(conn, change)
    else:
        op.drop_constraint("review_reason_valid", "time_entries", type_="check")
        for name, _col in FKS:
            op.drop_constraint(name, "time_entries", type_="foreignkey")
        for col in reversed(_columns()):
            op.drop_column("time_entries", col.name)
