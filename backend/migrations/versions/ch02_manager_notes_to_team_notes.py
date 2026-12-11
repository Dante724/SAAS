"""Owner decision 2026-12-11: team notes replace "Manager notes" on the job screen.

Each job's non-empty manager note (orders.diagnosis) is copied into ONE team note on that job:
kind 'note', direction 'note', order_id the job, org_id the job's shop, no author (the UI shows
"Team note · Moved from manager notes"), dated at the job's last change, body unchanged.

- Idempotent: a copy's id is MOVED_PREFIX + the job's id, and a job that already has one is skipped,
  so running the copy again (or after a partial run) never makes a second note.
- The old column is neither dropped nor changed: rollback-safe, and the readers that still use it
  (tracking page, document merge fields, webhooks, job duplicate, Tekly Go) keep working.
- Downgrade deletes only the copies (by their id prefix); notes people wrote stay.

Revision ID: ch02
Revises: ch01
"""
import sqlalchemy as sa
from alembic import op

revision = "ch02"
down_revision = "ch01"
branch_labels = None
depends_on = None

# Same prefix as backend/routers/chats.py MOVED_NOTE_PREFIX (the UI label keys off it).
MOVED_PREFIX = "mgrnote-"

COPY_SQL = (
    "INSERT INTO chat_messages (id, org_id, order_id, client_id, thread_id, author_id, kind, direction, "
    "body, status, created_at) "
    f"SELECT '{MOVED_PREFIX}' || o.id, o.org_id, o.id, NULL, NULL, NULL, 'note', 'note', o.diagnosis, 'note', "
    "COALESCE(o.updated_at, o.created_at) "
    "FROM orders o "
    "WHERE o.diagnosis IS NOT NULL AND trim(o.diagnosis) <> '' "
    f"AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.id = '{MOVED_PREFIX}' || o.id)"
)


def upgrade() -> None:
    op.execute(sa.text(COPY_SQL))


def downgrade() -> None:
    op.execute(sa.text(f"DELETE FROM chat_messages WHERE kind = 'note' AND id LIKE '{MOVED_PREFIX}%'"))
