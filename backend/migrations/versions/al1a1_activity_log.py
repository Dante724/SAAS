"""Security fix wave, PR L: the central activity log and the role-rights framework.

audit_log (owner decision 3, "everything in the activity log"):
- who and where: actor_type, api_key_id, source, source_detail, location_id, subject, before,
  after, reason, approver_id, ip, user_agent, request_id, pay_keys. No FK on api_key_id and
  location_id: a key or location can be deleted, and ON DELETE SET NULL would UPDATE an
  append-only row. CHECKs on actor_type and source.
- backfill, before the append-only trigger exists: rows with no actor are "system"; on Postgres
  the API rows (diff.via_api_key) get their key id; payroll rows and employee edits are marked pay
  (hidden from viewers without the new right, which closes exploit M3 for old rows too).
- indexes for the activity list: by location, by entity, by actor, by key.
- append-only: SQLite refuses UPDATE; Postgres refuses UPDATE, DELETE and TRUNCATE, except a
  DELETE by retention (rows older than 30 days) or the shop purge (an offboarded shop), each of
  which sets the transaction-local tekly.audit_purge first. The triggers only bind when the app's
  database role does not own the table (ops: separate Postgres roles).

roles (owner decision 1, "roles for permissions"):
- max_discount_pct (NULL = the shop's discount approval limit applies, today's rule), 0..100.
- the new rights written on every role from what it can do today (services/permissions.
  grant_al1_codes; a frozen copy below), so nobody loses what they use, except the exploits.
  Each changed role's permissions go to role_permission_backups first; downgrade restores them.

Revision ID: al1a1
Revises: m22a1
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "al1a1"
down_revision = "m22a1"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

BACKUP = "role_permission_backups"

COLUMNS = [
    sa.Column("actor_type", sa.String(16), nullable=False, server_default="staff"),
    sa.Column("api_key_id", sa.String(), nullable=True),
    sa.Column("source", sa.String(16), nullable=False, server_default="staff"),
    sa.Column("source_detail", sa.String(60), nullable=True),
    sa.Column("location_id", sa.String(), nullable=True),
    sa.Column("subject", sa.String(120), nullable=True),
    sa.Column("before", sa.JSON(), nullable=True),
    sa.Column("after", sa.JSON(), nullable=True),
    sa.Column("reason", sa.String(500), nullable=True),
    sa.Column("approver_id", sa.String(), nullable=True),
    sa.Column("ip", sa.String(64), nullable=True),
    sa.Column("user_agent", sa.String(300), nullable=True),
    sa.Column("request_id", sa.String(64), nullable=True),
    sa.Column("pay_keys", sa.JSON(), nullable=True),
]
INDEXES = [
    ("ix_audit_log_org_loc_created", ["org_id", "location_id", "created_at"]),
    ("ix_audit_log_org_entity", ["org_id", "entity_type", "entity_id", "created_at"]),
    ("ix_audit_log_org_actor_created", ["org_id", "actor_id", "created_at"]),
    ("ix_audit_log_api_key", ["api_key_id"]),
]
ACTOR_CHECK = "actor_type IN ('staff','api_key','webhook','system','admin','customer')"
SOURCE_CHECK = "source IN ('staff','api','webhook','system','admin','public')"
CAP_CHECK = "max_discount_pct IS NULL OR (max_discount_pct >= 0 AND max_discount_pct <= 100)"

# Frozen copies of backend/models AUDIT_LOG_*_TRIGGERS (a test checks they agree).
SQLITE_TRIGGERS = [
    "CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log "
    "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END",
]
PG_TRIGGERS = [
    "CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$ "
    "BEGIN "
    "IF TG_OP = 'DELETE' THEN "
    "IF current_setting('tekly.audit_purge', true) = 'retention' "
    "AND OLD.created_at < (now() AT TIME ZONE 'utc') - interval '30 days' THEN RETURN OLD; END IF; "
    "IF current_setting('tekly.audit_purge', true) = 'shop' AND EXISTS ("
    "SELECT 1 FROM organisations o WHERE o.id = OLD.org_id AND o.offboarded_at IS NOT NULL) "
    "THEN RETURN OLD; END IF; "
    "END IF; "
    "RAISE EXCEPTION 'audit_log is append-only'; "
    "END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
    "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
    "FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()",
    "CREATE OR REPLACE FUNCTION audit_log_no_truncate() RETURNS trigger AS $$ "
    "BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log",
    "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
    "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_no_truncate()",
]
PG_DROP = [
    "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
    "DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log",
    "DROP FUNCTION IF EXISTS audit_log_append_only()",
    "DROP FUNCTION IF EXISTS audit_log_no_truncate()",
]

# ── frozen copy of services/permissions.grant_al1_codes (a test checks they agree) ──
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions",
          "can_approve_agent_sends", "can_export_gift_card_codes",
          # Tasks upgrade (Dec 2026): kept in sync with services.permissions.OPT_IN (a test
          # checks they agree). Inert here — this migration touches none of these codes.
          "can_edit_task_recurrence", "can_delete_others_comments", "can_make_task_comment_customer_visible"}
FOLLOWS = {
    "can_discount_no_approval": ("can_set_discount",),
    "can_edit_sale_price_no_approval": ("can_edit_sale_price",),
    "can_refund_cash": ("can_create_returns",),
    "can_refund_cashless": ("can_create_returns",),
    "can_refund_to_balance": ("can_create_returns",),
    "can_refund_gift_card": ("can_create_returns",),
    "can_override_fx_rate": ("can_transfer_money",),
    "can_export_whole_shop": ("can_manage_settings", "can_export_clients"),
    "can_view_pay_in_activity_log": ("can_view_payroll",),
    "can_approve_time": ("can_manage_payroll",),
    "can_export_gift_card_codes": (),
}


def grant(perms: dict, explicit: bool) -> tuple[dict, bool]:
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code):
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    values = {code: bool(like) and all(allows(c) for c in like) for code, like in FOLLOWS.items()}
    for code, value in values.items():
        if code in perms:
            continue
        if explicit or not value:
            perms[code] = value
    return perms, perms != before


def _load(raw) -> dict:
    return raw if isinstance(raw, dict) else (json.loads(raw) if raw else {})


def _backup_table(conn) -> None:
    if not sa.inspect(conn).has_table(BACKUP):
        op.create_table(
            BACKUP,
            sa.Column("role_id", sa.String(), primary_key=True),
            sa.Column("migration", sa.String(40), primary_key=True),
            sa.Column("org_id", sa.String()),
            sa.Column("permissions", sa.JSON()),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        )


def upgrade() -> None:
    conn = op.get_bind()
    pg = conn.dialect.name == "postgresql"

    # 1 ─ audit_log columns
    have = {c["name"] for c in sa.inspect(conn).get_columns("audit_log")}
    with op.batch_alter_table("audit_log") as b:
        for col in COLUMNS:
            if col.name not in have:
                b.add_column(col.copy())
        b.create_foreign_key("fk_audit_log_approver_id_employees", "employees", ["approver_id"], ["id"])
        b.create_check_constraint("actor_type_valid", ACTOR_CHECK)
        b.create_check_constraint("source_valid", SOURCE_CHECK)

    # 2 ─ backfill (before the append-only trigger)
    conn.execute(sa.text("UPDATE audit_log SET actor_type = 'system', source = 'system' WHERE actor_id IS NULL"))
    if pg:
        conn.execute(sa.text(
            "UPDATE audit_log SET api_key_id = diff::jsonb->>'via_api_key', actor_type = 'api_key', source = 'api' "
            "WHERE diff IS NOT NULL AND json_typeof(diff) = 'object' AND (diff::jsonb ->> 'via_api_key') IS NOT NULL"))
    conn.execute(sa.text(
        "UPDATE audit_log SET pay_keys = :p WHERE action LIKE 'payroll.%' OR action LIKE 'wage%' "
        "OR action LIKE 'commission%' OR (entity_type = 'employee' AND action = 'employee.update')"
    ).bindparams(sa.bindparam("p", type_=sa.JSON())), {"p": ["*"]})

    # 3 ─ indexes for the activity list
    for name, cols in INDEXES:
        op.create_index(name, "audit_log", cols)

    # 4 ─ append-only
    for sql in (PG_TRIGGERS if pg else SQLITE_TRIGGERS if conn.dialect.name == "sqlite" else []):
        conn.execute(sa.text(sql))

    # 5 ─ roles: the discount cap and the new rights
    with op.batch_alter_table("roles") as b:
        b.add_column(sa.Column("max_discount_pct", sa.Numeric(5, 2), nullable=True))
        b.create_check_constraint("max_discount_pct_range", CAP_CHECK)
    _backup_table(conn)
    done = {r[0] for r in conn.execute(sa.text(f"SELECT role_id FROM {BACKUP} WHERE migration = :m"),
                                       {"m": revision}).fetchall()}
    rows = conn.execute(sa.text("SELECT id, org_id, permissions, perms_explicit FROM roles")).fetchall()
    changed = 0
    for rid, org_id, raw, explicit in rows:
        if rid in done:
            continue
        perms = _load(raw)
        new, did = grant(perms, bool(explicit))
        if not did:
            continue
        conn.execute(sa.text(f"INSERT INTO {BACKUP} (role_id, migration, org_id, permissions) "
                             "VALUES (:r, :m, :o, :p)").bindparams(sa.bindparam("p", type_=sa.JSON())),
                     {"r": rid, "m": revision, "o": org_id, "p": perms})
        conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
            sa.bindparam("p", type_=sa.JSON())), {"p": new, "i": rid})
        changed += 1
    log.info("al1a1: new rights written on %d role(s)", changed)


def downgrade() -> None:
    conn = op.get_bind()
    pg = conn.dialect.name == "postgresql"
    # roles: permissions back as they were, then the cap
    if sa.inspect(conn).has_table(BACKUP):
        for rid, raw in conn.execute(sa.text(f"SELECT role_id, permissions FROM {BACKUP} WHERE migration = :m"),
                                     {"m": revision}).fetchall():
            conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
                sa.bindparam("p", type_=sa.JSON())), {"p": _load(raw), "i": rid})
        conn.execute(sa.text(f"DELETE FROM {BACKUP} WHERE migration = :m"), {"m": revision})
    with op.batch_alter_table("roles") as b:
        b.drop_constraint("max_discount_pct_range", type_="check")
        b.drop_column("max_discount_pct")
    # audit_log: the triggers first (batch mode rebuilds the table on SQLite)
    if pg:
        for sql in PG_DROP:
            conn.execute(sa.text(sql))
    elif conn.dialect.name == "sqlite":
        conn.execute(sa.text("DROP TRIGGER IF EXISTS audit_log_no_update"))
    for name, _ in INDEXES:
        op.drop_index(name, table_name="audit_log")
    with op.batch_alter_table("audit_log") as b:
        b.drop_constraint("actor_type_valid", type_="check")
        b.drop_constraint("source_valid", type_="check")
        b.drop_constraint("fk_audit_log_approver_id_employees", type_="foreignkey")
        for col in reversed(COLUMNS):
            b.drop_column(col.name)
