"""Track inventory now does what it says: products already switched off that hold stock stay tracked.

Until now the switch changed nothing, so a product could be off and still have units, reservations,
serial numbers or open documents counting on them. Those are switched back on, so they go on exactly
as before; the shop can turn them off again once nothing counts on the quantity. The rest stay off, at
their own cost price instead of an average of deliveries.

Data only. Revision ID: ut01
Revises: op01
"""
from alembic import op

revision = "ut01"
down_revision = "op01"
branch_labels = None
depends_on = None

IN_USE = (
    "serialized = true",
    "expiry_tracking = true",
    "EXISTS (SELECT 1 FROM stock_levels s WHERE s.part_id = parts.id AND (s.qty_available <> 0 OR s.qty_reserved <> 0))",
    "EXISTS (SELECT 1 FROM stock_reservations r WHERE r.part_id = parts.id AND r.released = false)",
    "EXISTS (SELECT 1 FROM stock_transfer_lines l JOIN stock_transfers t ON t.id = l.transfer_id "
    "WHERE l.part_id = parts.id AND t.status NOT IN ('completed', 'canceled'))",
    "EXISTS (SELECT 1 FROM stocktake_lines l JOIN stocktakes t ON t.id = l.stocktake_id "
    "WHERE l.part_id = parts.id AND t.status <> 'posted')",
    "EXISTS (SELECT 1 FROM order_lines l JOIN orders o ON o.id = l.order_id WHERE l.ref_id = parts.id "
    "AND l.pending_stock > 0 AND o.is_estimate = false AND o.archived = false)",
)


def upgrade() -> None:
    op.execute("UPDATE parts SET track_inventory = true WHERE track_inventory = false AND (" + " OR ".join(IN_USE) + ")")
    op.execute("UPDATE parts SET cost_price = CASE WHEN COALESCE(cost_price, 0) = 0 THEN avg_cost ELSE cost_price END, "
               "avg_cost = 0 WHERE track_inventory = false AND avg_cost <> 0")


def downgrade() -> None:
    pass    # which ones were off isn't kept, and before this the switch changed nothing
