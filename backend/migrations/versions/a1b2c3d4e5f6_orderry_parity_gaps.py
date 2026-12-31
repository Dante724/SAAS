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
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _has_table(table):
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    # G2: task recurrence
    if not _has_column('tasks', 'recurrence_rule'):
        op.add_column('tasks', sa.Column('recurrence_rule', sa.Text(), nullable=True))
        op.add_column('tasks', sa.Column('recurrence_parent_id', sa.String(), nullable=True))
        op.add_column('tasks', sa.Column('recurrence_count', sa.Integer(), nullable=False, server_default='0'))

    # G7: client sequential numbering
    if not _has_column('clients', 'client_number'):
        op.add_column('clients', sa.Column('client_number', sa.Integer(), nullable=True))

    # G6: products without inventory tracking
    if not _has_column('parts', 'track_inventory'):
        op.add_column('parts', sa.Column('track_inventory', sa.Boolean(), nullable=False, server_default='1'))

    # G8: booking service categories
    if not _has_column('appointments', 'service_category_id'):
        op.execute('ALTER TABLE appointments ADD COLUMN service_category_id VARCHAR REFERENCES categories (id)')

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
        op.add_column('invoices', sa.Column('bundle_display', sa.String(12), nullable=False, server_default='grouped'))

    # G13: org-level asset tracking toggle
    if not _has_column('organisations', 'enable_asset_tracking'):
        op.add_column('organisations', sa.Column('enable_asset_tracking', sa.Boolean(), nullable=False, server_default='1'))

    # G11 enhancement: private comment flag
    if not _has_column('event_feed_items', 'is_private'):
        op.add_column('event_feed_items', sa.Column('is_private', sa.Boolean(), nullable=False, server_default='0'))

    # Expense status machine
    if not _has_column('expenses', 'status'):
        op.add_column('expenses', sa.Column('status', sa.String(20), nullable=False, server_default='draft'))


def downgrade() -> None:
    if _has_column('expenses', 'status'):
        op.drop_column('expenses', 'status')
    if _has_column('event_feed_items', 'is_private'):
        op.drop_column('event_feed_items', 'is_private')

    if _has_column('organisations', 'enable_asset_tracking'):
        op.drop_column('organisations', 'enable_asset_tracking')

    if _has_column('invoices', 'bundle_display'):
        op.drop_column('invoices', 'bundle_display')

    if _has_table('delivery_addresses'):
        op.drop_index('ix_delivery_addresses_client', 'delivery_addresses')
        op.drop_table('delivery_addresses')

    if _has_column('appointments', 'service_category_id'):
        with op.batch_alter_table('appointments', schema=None) as batch_op:
            batch_op.drop_column('service_category_id')

    if _has_column('parts', 'track_inventory'):
        op.drop_column('parts', 'track_inventory')

    if _has_column('clients', 'client_number'):
        op.drop_column('clients', 'client_number')

    if _has_column('tasks', 'recurrence_rule'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.drop_column('recurrence_count')
            batch_op.drop_column('recurrence_parent_id')
            batch_op.drop_column('recurrence_rule')
