"""P3-06: where each customer came from, recorded on clients, inquiries, jobs and sales.

The shop's own "Lead sources" list (directories) gives the source; a new "Campaigns" list gives
the campaign; "medium" (cpc, email...) is kept for link tracking and only shown when a shop turns
it on. The value is copied forward (inquiry -> client -> job -> sale) and never overwritten
automatically once recorded (owner decision D21); staff corrections are logged.

- clients:  `source` already exists (the lead source picked on the client); adds campaign, medium.
- leads:    `source` is the CHANNEL (phone, walk-in, WhatsApp...), so the marketing source gets its
            own column, marketing_source; plus campaign, medium.
- orders, sales: source, campaign, medium.
- Backfill: jobs and sales with no source take their client's current source (a client's source is
  never overwritten, so it is the one recorded when the job was made). Rows with a value, and
  rows without a client, are untouched.
- Downgrade drops only the columns added here; clients.source and every older column stay.

Revision ID: mk01
Revises: ch02
"""
import sqlalchemy as sa
from alembic import op

revision = "mk01"
down_revision = "ch02"
branch_labels = None
depends_on = None

_NEW = {
    "clients": ("campaign", "medium"),
    "leads": ("marketing_source", "campaign", "medium"),
    "orders": ("source", "campaign", "medium"),
    "sales": ("source", "campaign", "medium"),
}
_LEN = {"source": 100, "marketing_source": 100, "campaign": 120, "medium": 60}


def upgrade() -> None:
    for table, cols in _NEW.items():
        with op.batch_alter_table(table) as b:
            for c in cols:
                b.add_column(sa.Column(c, sa.String(_LEN[c]), nullable=True))
    for table in ("orders", "sales"):
        op.execute(
            f"UPDATE {table} SET source = (SELECT c.source FROM clients c WHERE c.id = {table}.client_id) "
            f"WHERE source IS NULL AND client_id IS NOT NULL AND EXISTS ("
            f"SELECT 1 FROM clients c WHERE c.id = {table}.client_id AND c.source IS NOT NULL AND c.source <> '')")


def downgrade() -> None:
    for table, cols in reversed(list(_NEW.items())):
        with op.batch_alter_table(table) as b:
            for c in reversed(cols):
                b.drop_column(c)
