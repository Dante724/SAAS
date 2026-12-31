"""Phase 2, P2-05: the "Merge products" right (can_merge_products).

Merging duplicate products can't be undone, so it has its own right, on for owner/admin roles: it
follows "Manage roles" AND "Delete products" (services/permissions.LATER_FOLLOWS):
- explicit (default-deny) roles: True only when both are on;
- legacy (deny-wins) roles: written False when either is off;
- the shop creator's {"all": "write"} role is left alone (it has everything).
A role that already has a value is not touched, so running it twice changes nothing.

Downgrade strips the code from every role (the rights-migration rule): before this revision no role
had it. Data only: no schema change, the same SQL on SQLite and Postgres.

Revision ID: rv03_merge_products
Revises: cb01_recently_deleted
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "rv03_merge_products"
down_revision = "cb01_recently_deleted"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

CODE = "can_merge_products"

# ── frozen copy of services/permissions.grant_later_codes for this code (a test checks they agree) ──
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions",
          "can_approve_agent_sends", "can_export_gift_card_codes",
          # Tasks upgrade (Dec 2026): kept in sync with services.permissions.OPT_IN (a test
          # checks they agree). Inert here — this migration touches none of these codes.
          "can_edit_task_recurrence", "can_delete_others_comments", "can_make_task_comment_customer_visible"}
FOLLOWS = {CODE: ("can_manage_roles", "can_delete_products")}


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
    log.info("rv03_merge_products: %s written on %d role(s)", CODE, changed)


def downgrade() -> None:
    conn = op.get_bind()
    for rid, raw in conn.execute(sa.text("SELECT id, permissions FROM roles")).fetchall():
        perms = _load(raw)
        if CODE in perms:
            perms.pop(CODE)
            _save(conn, rid, perms)
