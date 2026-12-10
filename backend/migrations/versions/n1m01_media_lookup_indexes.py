"""N1: indexes for the file guard, and old product-photo links moved into parts.image_blob_id.

Opening a file that isn't tied to a job or customer (routers/media._unbound_kind) asks which
record points at it: a purchase order's supplier invoice, an inquiry timeline item, or a product
photo. None of those blob-id columns had an index, so each open scanned the shop's rows.

- ix_purchase_orders_supplier_invoice_blob_id, ix_event_feed_items_media_blob_id and
  ix_parts_image_blob_id. On Postgres they are built CONCURRENTLY so writes keep going.
- Products whose image_data is an /api/media/<id> or media:<id> link (older data) get that id in
  image_blob_id, so the guard finds them through the index. image_data itself is left as it is,
  and only ids of files that exist in the same shop are copied (the column is a foreign key).

Revision ID: n1m01
Revises: p1d01
"""
from alembic import op

revision = "n1m01"
down_revision = "p1d01"
branch_labels = None
depends_on = None

INDEXES = [
    ("ix_purchase_orders_supplier_invoice_blob_id", "purchase_orders", "supplier_invoice_blob_id"),
    ("ix_event_feed_items_media_blob_id", "event_feed_items", "media_blob_id"),
    ("ix_parts_image_blob_id", "parts", "image_blob_id"),
]

BACKFILL = """
UPDATE parts SET image_blob_id = (
    SELECT b.id FROM media_blobs b
    WHERE b.org_id = parts.org_id
      AND (parts.image_data = '/api/media/' || b.id OR parts.image_data = 'media:' || b.id))
WHERE image_blob_id IS NULL
  AND (image_data LIKE '/api/media/%' OR image_data LIKE 'media:%')
  AND length(image_data) < 120
"""


def upgrade() -> None:
    op.execute(BACKFILL)
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for name, table, col in INDEXES:
                op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({col})")
    else:
        for name, table, col in INDEXES:
            op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({col})")


def downgrade() -> None:
    # The copied blob ids stay: image_data still holds the same link, so nothing is lost either way.
    if op.get_bind().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for name, _table, _col in reversed(INDEXES):
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    else:
        for name, _table, _col in reversed(INDEXES):
            op.execute(f"DROP INDEX IF EXISTS {name}")
