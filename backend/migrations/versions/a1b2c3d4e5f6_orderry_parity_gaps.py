"""orderry_parity_gaps: recurrence, client numbering, track_inventory, delivery addresses,
booking categories, invoice bundle toggle, asset tracking toggle, event feed private flag

Revision ID: a1b2c3d4e5f6
Revises: 9533ae41bbd1
Create Date: 2026-12-31 03:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'a1b2c3d4e5f6'
down_revision = '9533ae41bbd1'
branch_labels = None
depends_on = None


def _has_column(table, column):
    from alembic import context
    conn = context.get_bind()
    result = conn.execute(sa.text(f"PRAGMA table_info({table})"))
    return column in [r[1] for r in result]


def _has_table(table):
    from alembic import context
    conn = context.get_bind()
    result = conn.execute(sa.text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=:t"), {"t": table})
    return result.fetchone() is not None


def upgrade() -> None:
    # G2: task recurrence
    if not _has_column('tasks', 'recurrence_rule'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.add_column(sa.Column('recurrence_rule', sa.Text(), nullable=True))
            batch_op.add_column(sa.Column('recurrence_parent_id', sa.String(), nullable=True))
            batch_op.add_column(sa.Column('recurrence_count', sa.Integer(), nullable=False, server_default='0'))

    # G7: client sequential numbering
    if not _has_column('clients', 'client_number'):
        with op.batch_alter_table('clients', schema=None) as batch_op:
            batch_op.add_column(sa.Column('client_number', sa.Integer(), nullable=True))

    # G6: products without inventory tracking
    if not _has_column('parts', 'track_inventory'):
        with op.batch_alter_table('parts', schema=None) as batch_op:
            batch_op.add_column(sa.Column('track_inventory', sa.Boolean(), nullable=False, server_default='1'))

    # G8: booking service categories
    if not _has_column('appointments', 'service_category_id'):
        with op.batch_alter_table('appointments', schema=None) as batch_op:
            batch_op.add_column(sa.Column('service_category_id', sa.String(), nullable=True))

    # G9: delivery addresses
    if not _has_table('delivery_addresses'):
        op.create_table(
            'delivery_addresses',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('org_id', sa.String(), sa.ForeignKey('organisations.id'), nullable=False),
            sa.Column('client_id', sa.String(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
            sa.Column('label', sa.String(100), nullable=False, server_default=''),
            sa.Column('street', sa.String(200), nullable=True),
            sa.Column('city', sa.String(120), nullable=True),
            sa.Column('region', sa.String(120), nullable=True),
            sa.Column('postcode', sa.String(20), nullable=True),
            sa.Column('country', sa.String(2), nullable=True),
            sa.Column('is_default', sa.Boolean(), nullable=False, server_default='0'),
            sa.Column('delivery_method', sa.String(30), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_delivery_addresses_client', 'delivery_addresses', ['org_id', 'client_id'])

    # G12: invoice bundle display toggle
    if not _has_column('invoices', 'bundle_display'):
        with op.batch_alter_table('invoices', schema=None) as batch_op:
            batch_op.add_column(sa.Column('bundle_display', sa.String(12), nullable=False, server_default='grouped'))

    # G13: org-level asset tracking toggle
    if not _has_column('organisations', 'enable_asset_tracking'):
        with op.batch_alter_table('organisations', schema=None) as batch_op:
            batch_op.add_column(sa.Column('enable_asset_tracking', sa.Boolean(), nullable=False, server_default='1'))

    # G11 enhancement: private comment flag
    if not _has_column('event_feed_items', 'is_private'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.add_column(sa.Column('is_private', sa.Boolean(), nullable=False, server_default='0'))

    # Expense status machine
    if not _has_column('expenses', 'status'):
        with op.batch_alter_table('expenses', schema=None) as batch_op:
            batch_op.add_column(sa.Column('status', sa.String(20), nullable=False, server_default='draft'))


def downgrade() -> None:
    if _has_column('expenses', 'status'):
        with op.batch_alter_table('expenses', schema=None) as batch_op:
            batch_op.drop_column('status')
    if _has_column('event_feed_items', 'is_private'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.drop_column('is_private')

    if _has_column('organisations', 'enable_asset_tracking'):
        with op.batch_alter_table('organisations', schema=None) as batch_op:
            batch_op.drop_column('enable_asset_tracking')

    if _has_column('invoices', 'bundle_display'):
        with op.batch_alter_table('invoices', schema=None) as batch_op:
            batch_op.drop_column('bundle_display')

    if _has_table('delivery_addresses'):
        op.drop_index('ix_delivery_addresses_client', 'delivery_addresses')
        op.drop_table('delivery_addresses')

    if _has_column('appointments', 'service_category_id'):
        with op.batch_alter_table('appointments', schema=None) as batch_op:
            batch_op.drop_column('service_category_id')

    if _has_column('parts', 'track_inventory'):
        with op.batch_alter_table('parts', schema=None) as batch_op:
            batch_op.drop_column('track_inventory')

    if _has_column('clients', 'client_number'):
        with op.batch_alter_table('clients', schema=None) as batch_op:
            batch_op.drop_column('client_number')

    if _has_column('tasks', 'recurrence_rule'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.drop_column('recurrence_count')
            batch_op.drop_column('recurrence_parent_id')
            batch_op.drop_column('recurrence_rule')
