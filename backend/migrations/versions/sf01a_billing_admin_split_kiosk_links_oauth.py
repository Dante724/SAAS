"""Security fix wave, PR F: billing vs suspension, kiosk devices, revoked links, OAuth states.

organisations (audit public.md F2):
- admin_status ('active' | 'suspended', CHECK), admin_status_reason, admin_status_at: the platform
  admin's kill switch, apart from the billing column (sub_status) the Stripe webhooks write.
- data: every shop with sub_status = 'suspended' gets admin_status = 'suspended' (same access: still
  off) and its billing value back from the last allowed "suspend" admin-log row's before.sub_status
  (else 'trial', what unsuspend fell back to). Every other shop is untouched.
- downgrade puts 'suspended' back into sub_status (the billing value during the suspension is lost,
  as it was before PR F). Rolling back the image WITHOUT this downgrade would un-suspend those
  shops: downgrade sf01a first (DEPLOY.md).

orders.public_token_revoked_at (F4): a link staff turned off; lookup never re-issues it.
checkin_devices (F3, owner call F1): kiosk tablets paired with a point (secret stored hashed).
public_text_usage (F3): public-triggered texts per shop per day (budget).
oauth_states (F5): one-time OAuth states bound to the person, session and browser.

Revision ID: sf01a
Revises: sb01a
"""
import sqlalchemy as sa
from alembic import op

revision = "sf01a"
down_revision = "sb01a"
branch_labels = None
depends_on = None

# What sub_status may hold after PR F (billing values only).
BILLING_VALUES = frozenset({"trial", "active", "past_due", "unpaid", "trial_lost", "churned"})


def billing_after_split(before_suspend):
    """The billing value a suspended shop gets back: what it was just before the suspension (the
    admin log's before.sub_status), when that is a billing value; else 'trial'."""
    prev = (before_suspend or {}).get("sub_status") if isinstance(before_suspend, dict) else None
    return prev if prev in BILLING_VALUES else "trial"


def move_suspended(conn) -> int:
    """Move every sub_status = 'suspended' shop to admin_status = 'suspended'. Returns how many."""
    orgs = sa.table("organisations", sa.column("id", sa.String), sa.column("sub_status", sa.String),
                    sa.column("admin_status", sa.String), sa.column("admin_status_reason", sa.String),
                    sa.column("admin_status_at", sa.DateTime))
    log = sa.table("admin_action_log", sa.column("id", sa.Integer), sa.column("org_id", sa.String),
                   sa.column("action", sa.String), sa.column("outcome", sa.String),
                   sa.column("before", sa.JSON), sa.column("reason", sa.String), sa.column("at", sa.DateTime))
    n = 0
    for (oid,) in conn.execute(sa.select(orgs.c.id).where(orgs.c.sub_status == "suspended")).all():
        last = conn.execute(sa.select(log.c.before, log.c.reason, log.c.at).where(
            log.c.org_id == oid, log.c.action == "suspend", log.c.outcome == "allowed")
            .order_by(log.c.id.desc()).limit(1)).first()
        conn.execute(orgs.update().where(orgs.c.id == oid).values(
            admin_status="suspended",
            sub_status=billing_after_split(last.before if last else None),
            admin_status_reason=((last.reason if last else None) or "Suspended before PR F")[:500],
            admin_status_at=(last.at if last and last.at else sa.func.now())))
        n += 1
    return n


def upgrade():
    with op.batch_alter_table("organisations") as b:
        b.add_column(sa.Column("admin_status", sa.String(12), nullable=False, server_default="active"))
        b.add_column(sa.Column("admin_status_reason", sa.String(500)))
        b.add_column(sa.Column("admin_status_at", sa.DateTime()))
        b.create_check_constraint("admin_status_valid", "admin_status IN ('active','suspended')")
    move_suspended(op.get_bind())

    with op.batch_alter_table("orders") as b:
        b.add_column(sa.Column("public_token_revoked_at", sa.DateTime()))

    op.create_table(
        "checkin_devices",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("point_id", sa.String(), sa.ForeignKey("checkin_points.id", ondelete="CASCADE"), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column("paired_by_id", sa.String(), sa.ForeignKey("employees.id", ondelete="SET NULL")),
        sa.Column("via", sa.String(8), nullable=False),
        sa.Column("paired_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime()),
        sa.Column("revoked_at", sa.DateTime()),
        sa.CheckConstraint("via IN ('session','code')", name="via_valid"),
    )
    op.create_index("uq_checkin_devices_secret_hash", "checkin_devices", ["secret_hash"], unique=True)
    op.create_index("ix_checkin_devices_point_id", "checkin_devices", ["point_id"])
    op.create_index("ix_checkin_devices_org_id", "checkin_devices", ["org_id"])
    op.create_index("ix_checkin_devices_paired_by_id", "checkin_devices", ["paired_by_id"])

    op.create_table(
        "public_text_usage",
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("sent", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "oauth_states",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("employee_id", sa.String(), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_sid", sa.String(64), nullable=False),
        sa.Column("browser_hash", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime()),
        sa.CheckConstraint("provider IN ('gmail','outlook','qbo')", name="provider_valid"),
    )
    op.create_index("uq_oauth_states_state_hash", "oauth_states", ["state_hash"], unique=True)
    op.create_index("ix_oauth_states_org_id", "oauth_states", ["org_id"])
    op.create_index("ix_oauth_states_employee_id", "oauth_states", ["employee_id"])
    op.create_index("ix_oauth_states_expires_at", "oauth_states", ["expires_at"])


def downgrade():
    for table, indexes in (
            ("oauth_states", ["ix_oauth_states_expires_at", "ix_oauth_states_employee_id",
                              "ix_oauth_states_org_id", "uq_oauth_states_state_hash"]),
            ("checkin_devices", ["ix_checkin_devices_paired_by_id", "ix_checkin_devices_org_id",
                                 "ix_checkin_devices_point_id", "uq_checkin_devices_secret_hash"])):
        for ix in indexes:
            op.drop_index(ix, table_name=table)
        op.drop_table(table)
    op.drop_table("public_text_usage")
    with op.batch_alter_table("orders") as b:
        b.drop_column("public_token_revoked_at")
    # Lossy by design: the billing value kept during a suspension goes (the old single column).
    op.execute("UPDATE organisations SET sub_status = 'suspended' WHERE admin_status = 'suspended'")
    with op.batch_alter_table("organisations") as b:
        b.drop_constraint("admin_status_valid", type_="check")
        b.drop_column("admin_status_at")
        b.drop_column("admin_status_reason")
        b.drop_column("admin_status")
