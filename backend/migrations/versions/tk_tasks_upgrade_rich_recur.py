"""Tasks upgrade: rich description, recurrence, checklist, templates, feed edit/delete.

All adds are nullable or carry a server_default, so existing Postgres rows upgrade without a table
rewrite. No backfill of description_doc: legacy plain `description` is left untouched and lazily
migrated to a doc on the task's first rich edit. The two JSON columns are real ``jsonb`` on Postgres
(generic JSON on SQLite) via with_variant — a deliberate, documented deviation from the house
generic-JSON convention (there is no JSON-path consumer yet; it keeps the door open for GIN later).

Revision ID: tk_tasks_upgrade_rich_recur
Revises: an01
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "tk_tasks_upgrade_rich_recur"
down_revision = "an01"
branch_labels = None
depends_on = None


def _jsonb():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # tasks: rich description + recurrence + completion gate
    op.add_column("tasks", sa.Column("description_doc", _jsonb(), nullable=True))
    op.add_column("tasks", sa.Column("recurrence_rule", _jsonb(), nullable=True))
    op.add_column("tasks", sa.Column("recurrence_series_id", sa.String(), nullable=True))
    # Null = inherit the org default; True/False = explicit per-task override. No server_default so
    # existing rows read as "inherit", not "explicitly off".
    op.add_column("tasks", sa.Column("require_checklist_done", sa.Boolean(), nullable=True))
    op.create_index("ix_tasks_recurrence_series_id", "tasks", ["recurrence_series_id"])

    # organisations: the org default for the completion gate
    op.add_column("organisations", sa.Column("require_checklist_done_default", sa.Boolean(),
                                             nullable=False, server_default=sa.false()))

    # event_feed_items: edited / soft-deleted markers for task comments
    op.add_column("event_feed_items", sa.Column("edited_at", sa.DateTime(), nullable=True))
    op.add_column("event_feed_items", sa.Column("deleted_at", sa.DateTime(), nullable=True))

    # structured checklist items
    op.create_table(
        "task_checklist_items",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("task_id", sa.String(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("text", sa.String(500), nullable=False),
        sa.Column("done", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("done_by_id", sa.String(), sa.ForeignKey("employees.id"), nullable=True),
        sa.Column("done_at", sa.DateTime(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_task_checklist_items_org_id", "task_checklist_items", ["org_id"])
    op.create_index("ix_task_checklist_items_task_id", "task_checklist_items", ["task_id"])

    # personal task templates
    op.create_table(
        "task_templates",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("owner_employee_id", sa.String(), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("description_doc", _jsonb(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_task_templates_org_id", "task_templates", ["org_id"])
    op.create_index("ix_task_templates_owner_employee_id", "task_templates", ["owner_employee_id"])


def downgrade() -> None:
    op.drop_index("ix_task_templates_owner_employee_id", table_name="task_templates")
    op.drop_index("ix_task_templates_org_id", table_name="task_templates")
    op.drop_table("task_templates")
    op.drop_index("ix_task_checklist_items_task_id", table_name="task_checklist_items")
    op.drop_index("ix_task_checklist_items_org_id", table_name="task_checklist_items")
    op.drop_table("task_checklist_items")
    op.drop_column("event_feed_items", "deleted_at")
    op.drop_column("event_feed_items", "edited_at")
    op.drop_column("organisations", "require_checklist_done_default")
    op.drop_index("ix_tasks_recurrence_series_id", table_name="tasks")
    op.drop_column("tasks", "require_checklist_done")
    op.drop_column("tasks", "recurrence_series_id")
    op.drop_column("tasks", "recurrence_rule")
    op.drop_column("tasks", "description_doc")
