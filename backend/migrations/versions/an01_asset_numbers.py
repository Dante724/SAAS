"""One number, one item: a register of every VIN, HIN, IMEI and serial a shop's items answer to.

Existing items keep everything they show. Where two of them already share a number, the oldest one
in use holds it here and the others stay as they are; the shop sees them under Assets as possible
duplicates and decides (nothing is merged or changed by this migration).

Revision ID: an01
Revises: poapp01
"""
import re
import uuid
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "an01"
down_revision = "poapp01"
branch_labels = None
depends_on = None

_PLACEHOLDERS = frozenset("""NA NONE NIL NULL UNKNOWN UNK TBD TBC TBA NOTAVAILABLE NOTAPPLICABLE NOTKNOWN NOTVISIBLE
    NOTREADABLE UNREADABLE ILLEGIBLE MISSING NOSERIAL NOSERIALNUMBER NOSN NOVIN NOHIN NOIMEI NONUMBER""".split())


def _key(value) -> str:
    k = "".join(ch for ch in str(value or "").upper() if ch.isalnum())
    if k in _PLACEHOLDERS or set(k) <= {"0"} or (len(k) > 1 and set(k) <= {"X"}):
        return ""
    return (k[2:] if re.fullmatch(r"US[A-Z]{3}[A-Z0-9]{9}", k) else k)[:100]


def upgrade() -> None:
    table = op.create_table(
        "asset_numbers",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("org_id", sa.String(), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("device_id", sa.String(), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("value", sa.String(100), nullable=False),
        sa.Column("current", sa.Boolean(), nullable=False),
        sa.Column("generated", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    conn = op.get_bind()
    devices = conn.execute(sa.text(
        "SELECT id, org_id, vin, hin, imei, serial, is_generated_serial, converted_to_part_id, asset_status "
        "FROM devices "
        "WHERE org_id IS NOT NULL ORDER BY org_id, created_at, id")).mappings().all()
    seen, rows, now = set(), [], datetime.utcnow()
    for d in devices:
        if d["asset_status"] == "written_off":
            continue            # archived: its number is free for an item in use
        for kind in ("vin", "hin", "imei", "serial"):
            key = _key(d[kind])
            if not key or (d["org_id"], key) in seen:
                continue
            given = bool(kind == "serial" and d["is_generated_serial"])
            if d["converted_to_part_id"] and not given:
                continue        # it's a product now: the number is free for an item
            seen.add((d["org_id"], key))
            rows.append({"id": str(uuid.uuid4()), "org_id": d["org_id"], "device_id": d["id"], "kind": kind,
                         "key": key, "value": str(d[kind])[:100], "current": not d["converted_to_part_id"],
                         "generated": given, "created_at": now})
    for i in range(0, len(rows), 1000):
        conn.execute(table.insert(), rows[i:i + 1000])
    op.create_index("uq_asset_numbers_org_key", "asset_numbers", ["org_id", "key"], unique=True)
    op.create_index("ix_asset_numbers_device_id", "asset_numbers", ["device_id"], unique=False)
    op.add_column("merge_logs", sa.Column("entity_type", sa.String(20), nullable=True))
    op.add_column("organisations", sa.Column("inv_asset_sticker_auto", sa.Boolean(), nullable=True))


def downgrade() -> None:
    # copies of merged items can't be read by the older code, which would take them for contacts
    op.execute("DELETE FROM merge_logs WHERE entity_type = 'asset'")
    op.drop_column("organisations", "inv_asset_sticker_auto")
    op.drop_column("merge_logs", "entity_type")
    op.drop_table("asset_numbers")
