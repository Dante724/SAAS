"""Merge migration heads ph01 and zz01.

Revision ID: zz02
Revises: ph01, zz01
"""

revision = "zz02"
down_revision = ("ph01", "zz01")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
