"""P2-11 — team notes in the chat timeline (owner decision D12).

chat_messages gains:
  kind       'message' (to or from the customer, every existing row) or 'note' (internal team
             note). NOT NULL, server default 'message', so old code inserting without it still works.
  order_id   the job a note is written on (nullable, FK orders)
  client_id  the customer a note is written on (nullable, FK clients)
and thread_id becomes nullable: a note belongs to a job / customer, never to a conversation, so no
thread-based send path can pick it up. Notes are stored with direction 'note' (fits VARCHAR(5)).

Additive and deploy-safe: the old image never writes a note and reads only by thread_id.
Downgrade deletes the notes (they have no thread) before restoring NOT NULL on thread_id.

Revision ID: ch01
Revises: rv03_merge_products
"""
import sqlalchemy as sa
from alembic import op

revision = "ch01"
down_revision = "rv03_merge_products"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("kind", sa.String(length=10), nullable=False, server_default="message"))
    with op.batch_alter_table("chat_messages") as b:
        b.add_column(sa.Column("order_id", sa.String(), nullable=True))
        b.add_column(sa.Column("client_id", sa.String(), nullable=True))
        b.create_foreign_key("fk_chat_messages_order_id_orders", "orders", ["order_id"], ["id"])
        b.create_foreign_key("fk_chat_messages_client_id_clients", "clients", ["client_id"], ["id"])
        b.alter_column("thread_id", existing_type=sa.String(), nullable=True)
    op.create_index("ix_chat_messages_order_id", "chat_messages", ["order_id"])
    op.create_index("ix_chat_messages_client_id", "chat_messages", ["client_id"])


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM chat_messages WHERE thread_id IS NULL"))
    op.drop_index("ix_chat_messages_client_id", table_name="chat_messages")
    op.drop_index("ix_chat_messages_order_id", table_name="chat_messages")
    with op.batch_alter_table("chat_messages") as b:
        b.alter_column("thread_id", existing_type=sa.String(), nullable=False)
        b.drop_constraint("fk_chat_messages_client_id_clients", type_="foreignkey")
        b.drop_constraint("fk_chat_messages_order_id_orders", type_="foreignkey")
        b.drop_column("client_id")
        b.drop_column("order_id")
        b.drop_column("kind")
