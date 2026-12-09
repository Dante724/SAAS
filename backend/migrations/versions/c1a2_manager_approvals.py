"""Security fix wave, PR C1: manager_approvals, a manager's one-time PIN approval at the till.

One row per approval: the shop, where, which action (an over-the-limit discount, a price change, a
refund in another payment type), who asked and who approved, why, the request it is bound to (a
sha256 fingerprint of the exact cart or refund), and when it expires (five minutes) and was used.
A used approval names what it allowed (used_ref_type/used_ref_id), and can allow only one thing.

Revision ID: c1a2
Revises: c1a1
"""
import sqlalchemy as sa
from alembic import op

revision = "c1a2"
down_revision = "c1a1"
branch_labels = None
depends_on = None

ACTIONS = "action IN ('sale.discount','sale.price','refund.other_tender')"


def upgrade() -> None:
    op.create_table(
        "manager_approvals",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("location_id", sa.String(), sa.ForeignKey("locations.id"), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("requester_id", sa.String(), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("approver_id", sa.String(), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("requested_pct", sa.Numeric(7, 4), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_ref_type", sa.String(20), nullable=True),
        sa.Column("used_ref_id", sa.String(), nullable=True),
        sa.CheckConstraint(ACTIONS, name=op.f("ck_manager_approvals_action_valid")),
    )
    op.create_index("ix_manager_approvals_requester", "manager_approvals", ["requester_id", "used_at"])
    op.create_index("uq_manager_approvals_used_ref", "manager_approvals", ["org_id", "used_ref_type", "used_ref_id"],
                    unique=True, sqlite_where=sa.text("used_at IS NOT NULL"),
                    postgresql_where=sa.text("used_at IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_manager_approvals_used_ref", table_name="manager_approvals")
    op.drop_index("ix_manager_approvals_requester", table_name="manager_approvals")
    op.drop_table("manager_approvals")
