"""Join the two Phase 2 safety-net revisions (cb01_recently_deleted and rv03_merge_products), which
both revise mmain03, so `alembic upgrade head` has one head. No schema change.

When the branch is merged and the two revisions are re-chained one after the other, this join is
no longer needed and can be dropped.

Revision ID: p2sn01
Revises: cb01_recently_deleted, rv03_merge_products
"""

revision = "p2sn01"
down_revision = ("cb01_recently_deleted", "rv03_merge_products")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
