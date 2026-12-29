"""Phase 1, F15: the "Export products" right (can_export_products).

The product export had no right of its own. It now needs can_export_products, written here on every
role from what the role does today (it follows "Manage inventory", services/permissions.
LATER_FOLLOWS), so nobody who exports products today loses it:
- explicit (default-deny) roles: the value of can_manage_inventory;
- legacy (deny-wins) roles: written False only when can_manage_inventory is off;
- the shop creator's {"all": "write"} role is left alone (it has everything).
A role that already has a value is not touched, so running it twice changes nothing.

Downgrade strips the code from every role (the rights-migration rule): before this revision no
role had it. Data only: no schema change, the same SQL on SQLite and Postgres.

Revision ID: p1d01
Revises: p1c01
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "p1d01"
down_revision = "p1c01"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

CODE = "can_export_products"

# ── frozen copy of services/permissions.grant_later_codes for this code (a test checks they agree) ──
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions",
          "can_approve_agent_sends", "can_export_gift_card_codes",
          # Tasks upgrade (Dec 2026): kept in sync with services.permissions.OPT_IN (a test
          # checks they agree). Inert here — this migration touches none of these codes.
          "can_edit_task_recurrence", "can_delete_others_comments", "can_make_task_comment_customer_visible"}
FOLLOWS = {CODE: ("can_manage_inventory",)}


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
    log.info("p1d01: %s written on %d role(s)", CODE, changed)


def downgrade() -> None:
    conn = op.get_bind()
    for rid, raw in conn.execute(sa.text("SELECT id, permissions FROM roles")).fetchall():
        perms = _load(raw)
        if CODE in perms:
            perms.pop(CODE)
            _save(conn, rid, perms)
