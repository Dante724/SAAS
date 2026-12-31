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
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _has_table(table):
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    # G1: rich text on tasks
    if not _has_column('tasks', 'description_html'):
        op.add_column('tasks', sa.Column('description_html', sa.Text(), nullable=True))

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
    if not _has_column('tasks', 'recurrence_rule'):
        op.add_column('tasks', sa.Column('recurrence_rule', sa.Text(), nullable=True))
    if not _has_column('tasks', 'recurrence_parent_id'):
        # written out: SQLite takes the link only as part of adding the column
        op.execute('ALTER TABLE tasks ADD COLUMN recurrence_parent_id VARCHAR REFERENCES tasks (id)')
    if not _has_column('tasks', 'recurrence_count'):
        op.add_column('tasks', sa.Column('recurrence_count', sa.Integer(), nullable=False, server_default='0'))

    # G11: event feed edit/delete/private enhancements
    if not _has_column('event_feed_items', 'edited_at'):
        op.add_column('event_feed_items', sa.Column('edited_at', sa.DateTime(), nullable=True))
    if not _has_column('event_feed_items', 'deleted_at'):
        op.add_column('event_feed_items', sa.Column('deleted_at', sa.DateTime(), nullable=True))

    # G6: products without inventory tracking toggle
    if not _has_column('parts', 'track_inventory'):
        op.add_column('parts', sa.Column('track_inventory', sa.Boolean(), nullable=False, server_default='1'))

    # G7: sequential contact numbering
    if not _has_column('clients', 'client_number'):
        op.add_column('clients', sa.Column('client_number', sa.Integer(), nullable=True))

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

    # G13: assets tracking on/off company setting
    if not _has_column('organisations', 'enable_asset_tracking'):
        op.add_column('organisations', sa.Column('enable_asset_tracking', sa.Boolean(), nullable=False, server_default='1'))


def downgrade() -> None:
    if _has_column('organisations', 'enable_asset_tracking'):
        op.drop_column('organisations', 'enable_asset_tracking')
    if _has_table('delivery_addresses'):
        op.drop_table('delivery_addresses')
    if _has_column('clients', 'client_number'):
        op.drop_column('clients', 'client_number')
    if _has_column('parts', 'track_inventory'):
        op.drop_column('parts', 'track_inventory')

    if _has_column('event_feed_items', 'deleted_at'):
        op.drop_column('event_feed_items', 'deleted_at')
    if _has_column('event_feed_items', 'edited_at'):
        op.drop_column('event_feed_items', 'edited_at')

    if _has_table('task_templates'):
        op.drop_table('task_templates')

    for col_name in ('recurrence_count', 'recurrence_parent_id', 'recurrence_rule'):
        if _has_column('tasks', col_name):
            with op.batch_alter_table('tasks', schema=None) as batch_op:
                batch_op.drop_column(col_name)

    if _has_column('tasks', 'description_html'):
        with op.batch_alter_table('tasks', schema=None) as batch_op:
            batch_op.drop_column('description_html')
