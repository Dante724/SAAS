"""Merge the two migration heads an01 (#358, item numbers) and zz01 (#360, Shop Intelligence).

zz01 was attached to z6b8d0f2h4j6, an old revision in the middle of the chain, so the base had two
heads and `alembic upgrade head` refused to run. This revision only joins them: no schema change.
It is safe whichever of the two a database already has.

Revision ID: mhan01
Revises: an01, zz01
"""

revision = "mhan01"
down_revision = ("an01", "zz01")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
