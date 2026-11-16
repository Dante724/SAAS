"""Security fix wave, PR B: API keys act as their creator; 2-step and password lockouts; the Go PIN.

Additive only (server defaults, so a Postgres 16 ADD COLUMN is instant):

api_keys
- rotated_by_id (FK employees, nullable): who rotated the key last. created_by_id never changes,
  the key keeps acting as its creator. No index: actor column (tests/test_db_schema_rules ACTOR);
  the creator lookups filter by org_id first (at most 25 active keys a shop).
- backfill: for keys already rotated, the newest apikey.rotate activity row names the rotator.

employees (services/lockout: checked before the code or password, reset only by a success)
- mfa_fail_count INT NOT NULL DEFAULT 0 (>= 0), mfa_last_fail_at, mfa_locked_until
- pw_fail_count INT NOT NULL DEFAULT 0 (>= 0), pw_window_start, pw_locked_until

auth_sessions (services/stepup)
- client VARCHAR(10): "go" for Tekly Go (X-Tekly-Client at sign-in)
- mfa_verified_at: the sign-in's last 2-step code (fresh for 10 minutes)
- pin_fresh_until: the Go payment PIN's sliding window (owner call B3)

Revision ID: sb01a
Revises: al1a1
"""
import sqlalchemy as sa
from alembic import op

revision = "sb01a"
down_revision = "al1a1"
branch_labels = None
depends_on = None

EMP_COLUMNS = [
    sa.Column("mfa_fail_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    sa.Column("mfa_last_fail_at", sa.DateTime(), nullable=True),
    sa.Column("mfa_locked_until", sa.DateTime(), nullable=True),
    sa.Column("pw_fail_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    sa.Column("pw_window_start", sa.DateTime(), nullable=True),
    sa.Column("pw_locked_until", sa.DateTime(), nullable=True),
]
EMP_CHECKS = [("mfa_fail_count_nonneg", "mfa_fail_count >= 0"), ("pw_fail_count_nonneg", "pw_fail_count >= 0")]
SESSION_COLUMNS = [
    sa.Column("client", sa.String(10), nullable=True),
    sa.Column("mfa_verified_at", sa.DateTime(), nullable=True),
    sa.Column("pin_fresh_until", sa.DateTime(), nullable=True),
]
FK = "fk_api_keys_rotated_by_id_employees"


def upgrade() -> None:
    conn = op.get_bind()
    with op.batch_alter_table("api_keys") as b:
        b.add_column(sa.Column("rotated_by_id", sa.String(), nullable=True))
        b.create_foreign_key(FK, "employees", ["rotated_by_id"], ["id"])
    # Who rotated each already-rotated key: the newest apikey.rotate row (the rotator was only
    # ever recorded there). The audit row's actor is a teammate of the same shop.
    conn.execute(sa.text(
        "UPDATE api_keys SET rotated_by_id = ("
        " SELECT a.actor_id FROM audit_log a"
        " WHERE a.action = 'apikey.rotate' AND a.entity_id = api_keys.id AND a.org_id = api_keys.org_id"
        " AND a.actor_id IN (SELECT e.id FROM employees e WHERE e.org_id = api_keys.org_id)"
        " ORDER BY a.created_at DESC LIMIT 1)"
        " WHERE rotated_at IS NOT NULL AND rotated_by_id IS NULL"))
    # employees and auth_sessions: plain ADD COLUMN (instant on Postgres). SQLite can only add a CHECK
    # by rebuilding the table, and that rebuild drops the lower(email) unique index (corg02 explains),
    # so it is put back right after.
    for col in EMP_COLUMNS:
        op.add_column("employees", col.copy())
    if conn.dialect.name == "sqlite":
        with op.batch_alter_table("employees") as b:
            for name, sql in EMP_CHECKS:
                b.create_check_constraint(name, sql)
        op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_employees_email_lower ON employees (lower(email))")
    else:
        for name, sql in EMP_CHECKS:
            op.create_check_constraint(op.f(f"ck_employees_{name}"), "employees", sql)
    for col in SESSION_COLUMNS:
        op.add_column("auth_sessions", col.copy())


def downgrade() -> None:
    conn = op.get_bind()
    sqlite = conn.dialect.name == "sqlite"
    with op.batch_alter_table("auth_sessions") as b:
        for col in reversed(SESSION_COLUMNS):
            b.drop_column(col.name)
    if not sqlite:
        for name, _ in EMP_CHECKS:
            op.drop_constraint(op.f(f"ck_employees_{name}"), "employees", type_="check")
    with op.batch_alter_table("employees") as b:
        if sqlite:
            for name, _ in EMP_CHECKS:
                b.drop_constraint(name, type_="check")
        for col in reversed(EMP_COLUMNS):
            b.drop_column(col.name)
    if sqlite:   # the rebuild dropped the expression index (corg02 explains)
        op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_employees_email_lower ON employees (lower(email))")
    with op.batch_alter_table("api_keys") as b:
        b.drop_constraint(FK, type_="foreignkey")
        b.drop_column("rotated_by_id")
