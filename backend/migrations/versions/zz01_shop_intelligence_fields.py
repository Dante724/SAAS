"""Shop Intelligence — add skills, required_skills, and wip_limit.

Three additive columns that power the smart scheduling features:
- Employee.skills (JSON): list of skill tags per technician
- WorkOrderType.required_skills (JSON): skills needed for this job type
- OrderStatus.wip_limit (Integer): max concurrent orders in this status (null = unlimited)

All nullable with safe defaults so existing rows need no backfill.

Revision ID: zz01
Revises: z6b8d0f2h4j6
"""
from alembic import op
import sqlalchemy as sa

revision = "zz01"
down_revision = "z6b8d0f2h4j6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("employees") as b:
        b.add_column(sa.Column("skills", sa.JSON(), server_default="[]", nullable=True))
    with op.batch_alter_table("work_order_types") as b:
        b.add_column(sa.Column("required_skills", sa.JSON(), server_default="[]", nullable=True))
    with op.batch_alter_table("order_statuses") as b:
        b.add_column(sa.Column("wip_limit", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("order_statuses") as b:
        b.drop_column("wip_limit")
    with op.batch_alter_table("work_order_types") as b:
        b.drop_column("required_skills")
    with op.batch_alter_table("employees") as b:
        b.drop_column("skills")
