"""P3-07: a booked appointment remembers where the customer came from (utm tags on the booking
link), so the client and job made from it get that source.

Adds nullable source / campaign / medium to appointments. Downgrade drops only these columns.
(The shop's capture settings - show medium, kiosk buttons, call tracking numbers - live in
automation_settings under key "marketing": no schema change.)

Revision ID: mk02
Revises: mk01
"""
import sqlalchemy as sa
from alembic import op

revision = "mk02"
down_revision = "mk01"
branch_labels = None
depends_on = None

_COLS = (("source", 100), ("campaign", 120), ("medium", 60))


def upgrade() -> None:
    with op.batch_alter_table("appointments") as b:
        for name, n in _COLS:
            b.add_column(sa.Column(name, sa.String(n), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("appointments") as b:
        for name, _n in reversed(_COLS):
            b.drop_column(name)
