"""add_task_description_html + task_templates + event_feed enhancements

Revision ID: 9533ae41bbd1
Revises: zz02
Create Date: 2026-12-31 02:05:35.654816
"""
from alembic import op
import sqlalchemy as sa

revision = '9533ae41bbd1'
down_revision = 'zz02'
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
    # G1: rich text on tasks
    if not _has_column('tasks', 'description_html'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.add_column(sa.Column('description_html', sa.Text(), nullable=True))

    # G3: task templates
    if not _has_table('task_templates'):
        op.create_table(
            'task_templates',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('org_id', sa.String(), sa.ForeignKey('organisations.id'), nullable=False, index=True),
            sa.Column('owner_id', sa.String(), sa.ForeignKey('employees.id'), nullable=True, index=True),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('title', sa.String(500), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('description_html', sa.Text(), nullable=True),
            sa.Column('priority', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('location_id', sa.String(), sa.ForeignKey('locations.id'), nullable=True, index=True),
            sa.Column('assignee_ids', sa.JSON(), nullable=True),
            sa.Column('active', sa.Boolean(), nullable=False, server_default='1'),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=True),
        )

    # G2: task recurrence engine
    for col_name, col_type in [
        ('recurrence_rule', sa.Text()),
        ('recurrence_parent_id', sa.String()),
        ('recurrence_count', sa.Integer()),
    ]:
        if not _has_column('tasks', col_name):
            with op.batch_alter_table('tasks', schema=None) as batch_op:
                batch_op.add_column(sa.Column(col_name, col_type, nullable=True))

    # G11: event feed edit/delete/private enhancements
    if not _has_column('event_feed_items', 'edited_at'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.add_column(sa.Column('edited_at', sa.DateTime(), nullable=True))
    if not _has_column('event_feed_items', 'deleted_at'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))

    # G6: products without inventory tracking toggle
    if not _has_column('parts', 'track_inventory'):
        with op.batch_alter_table('parts', schema=None) as batch_op:
            batch_op.add_column(sa.Column('track_inventory', sa.Boolean(), nullable=False, server_default='1'))

    # G7: sequential contact numbering
    if not _has_column('clients', 'client_number'):
        with op.batch_alter_table('clients', schema=None) as batch_op:
            batch_op.add_column(sa.Column('client_number', sa.Integer(), nullable=True))

    # G8: service categories in online booking
    if not _has_column('services', 'service_category_id'):
        with op.batch_alter_table('services', schema=None) as batch_op:
            batch_op.add_column(sa.Column('service_category_id', sa.String(), nullable=True))

    # G9: multi delivery addresses
    if not _has_table('delivery_addresses'):
        op.create_table(
            'delivery_addresses',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('org_id', sa.String(), sa.ForeignKey('organisations.id'), nullable=False),
            sa.Column('client_id', sa.String(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False, index=True),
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

    # G12: document-level bundle toggle
    if not _has_column('orders', 'bundle_display'):
        with op.batch_alter_table('orders', schema=None) as batch_op:
            batch_op.add_column(sa.Column('bundle_display', sa.String(12), nullable=False, server_default='grouped'))

    # G13: assets tracking on/off company setting
    if not _has_column('organisations', 'enable_asset_tracking'):
        with op.batch_alter_table('organisations', schema=None) as batch_op:
            batch_op.add_column(sa.Column('enable_asset_tracking', sa.Boolean(), nullable=False, server_default='1'))


def downgrade() -> None:
    if _has_column('organisations', 'enable_asset_tracking'):
        with op.batch_alter_table('organisations', schema=None) as batch_op:
            batch_op.drop_column('enable_asset_tracking')
    if _has_column('orders', 'bundle_display'):
        with op.batch_alter_table('orders', schema=None) as batch_op:
            batch_op.drop_column('bundle_display')
    if _has_table('delivery_addresses'):
        op.drop_table('delivery_addresses')
    if _has_column('services', 'service_category_id'):
        with op.batch_alter_table('services', schema=None) as batch_op:
            batch_op.drop_column('service_category_id')
    if _has_column('clients', 'client_number'):
        with op.batch_alter_table('clients', schema=None) as batch_op:
            batch_op.drop_column('client_number')
    if _has_column('parts', 'track_inventory'):
        with op.batch_alter_table('parts', schema=None) as batch_op:
            batch_op.drop_column('track_inventory')

    if _has_column('event_feed_items', 'deleted_at'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.drop_column('deleted_at')
    if _has_column('event_feed_items', 'edited_at'):
        with op.batch_alter_table('event_feed_items', schema=None) as batch_op:
            batch_op.drop_column('edited_at')

    if _has_table('task_templates'):
        op.drop_table('task_templates')

    for col_name in ('recurrence_count', 'recurrence_parent_id', 'recurrence_rule'):
        if _has_column('tasks', col_name):
            with op.batch_alter_table('tasks', schema=None) as batch_op:
                batch_op.drop_column(col_name)

    if _has_column('tasks', 'description_html'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.drop_column('description_html')
