"""Orderry-parity write-off rights (asset + stock), split out of "Manage inventory".

help.orderry.com gates write-off behind its own rights, not the broad inventory right:
  - asset write-off → "Can write-off assets" (Assets group);
  - stock/product write-off → a separate "Write-offs" group (view / create / edit / delete).
  (Source: https://help.orderry.com/en/articles/9145981-employee-permissions-for-the-inventory-block)

Tekly had all of these gated by can_manage_inventory. This writes the five new rights on every role
from what it does today (they follow "Manage inventory", services/permissions.LATER_FOLLOWS), so
nobody who writes off stock or assets today loses it:
  - explicit (default-deny) roles: the value of can_manage_inventory;
  - legacy (deny-wins) roles: written False only when can_manage_inventory is off;
  - the shop creator's {"all": "write"} role is left alone (it has everything).
A role that already has a value for a code is not touched, so running it twice changes nothing.
New Specialist/Partner roles start with these OFF — that is our optional-off template choice
(services/permissions._NOT_FOR_STAFF), not a documented Orderry role default.

Downgrade strips the five codes from every role (the rights-migration rule): before this revision
no role had them. Data only: no schema change, the same SQL on SQLite and Postgres.

Revision ID: h51
Revises: h50
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "h51"
down_revision = "h50"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

CODES = ("can_write_off_assets", "can_view_write_offs", "can_create_write_offs",
         "can_edit_write_offs", "can_delete_write_offs")

# ── frozen copy of services/permissions.grant_later_codes for these codes (a test checks they agree) ──
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions",
          "can_approve_agent_sends", "can_export_gift_card_codes"}
FOLLOWS = {c: ("can_manage_inventory",) for c in CODES}


def grant(perms: dict, explicit: bool) -> tuple[dict, bool]:
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code):
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    for code, like in FOLLOWS.items():
        if code in perms:
            continue
        value = bool(like) and all(allows(c) for c in like)
        if explicit or not value:
            perms[code] = value
    return perms, perms != before


def _load(raw) -> dict:
    return raw if isinstance(raw, dict) else (json.loads(raw) if raw else {})


def _save(conn, rid, perms) -> None:
    conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
        sa.bindparam("p", type_=sa.JSON())), {"p": perms, "i": rid})


def upgrade() -> None:
    conn = op.get_bind()
    changed = 0
    for rid, raw, explicit in conn.execute(sa.text("SELECT id, permissions, perms_explicit FROM roles")).fetchall():
        new, did = grant(_load(raw), bool(explicit))
        if did:
            _save(conn, rid, new)
            changed += 1
    log.info("h51: write-off rights written on %d role(s)", changed)


def downgrade() -> None:
    conn = op.get_bind()
    for rid, raw in conn.execute(sa.text("SELECT id, permissions FROM roles")).fetchall():
        perms = _load(raw)
        if any(c in perms for c in CODES):
            for c in CODES:
                perms.pop(c, None)
            _save(conn, rid, perms)
