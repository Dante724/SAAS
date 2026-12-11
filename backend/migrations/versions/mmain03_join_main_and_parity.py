"""Join the two migration heads again: mmain02 (main) and n1m01 (roadmap/orderry-parity, after Phase 1 and the N1 media indexes).

main still had b9nan01 (clear stored NaN/Infinity), mmain01 and mmain02, which parity never had.
Bringing main into parity left two heads, and `alembic upgrade head` refuses to run with two.
This revision only joins them: no schema change, safe whichever of the two a database is at.

Revision ID: mmain03
Revises: mmain02, n1m01
"""

revision = "mmain03"
down_revision = ("mmain02", "n1m01")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
