"""Phase 1, F10: the right "Manage currencies and rates" (can_manage_currencies).

Adding, editing and deleting currencies (and so their exchange rates) needed only "view finance",
and one wrong rate reprices every foreign quote. The new right follows "Create, edit and delete
accounts" (can_manage_accounts, services/permissions.FOLLOWS), so nobody who manages accounts
today loses anything.

Data only, written the al1a1 way (a frozen copy of the rule below; a test checks it agrees with
services/permissions):
- explicit (default-deny) roles: the code is stored from can_manage_accounts;
- legacy (deny-wins) roles: stored False only when can_manage_accounts is off (otherwise it is
  left unset and follows at run time, exactly as before);
- the shop creator's {"all": "write"} role is left alone.
Downgrade strips the code from every role (including roles switched on in the editor since), so
a role saved after a downgrade isn't refused for an unknown code. Re-running upgrade is a no-op
for roles that already hold the code.

Revision ID: p1c01
Revises: p1b01
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "p1c01"
down_revision = "p1b01"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

# ── frozen copy of services/permissions (FOLLOWS["can_manage_currencies"]) ──
CODE = "can_manage_currencies"
FOLLOWS_ON = ("can_manage_accounts",)


def grant(perms: dict, explicit: bool) -> tuple[dict, bool]:
    perms = dict(perms or {})
    if (not explicit and perms.get("all") == "write") or CODE in perms:
        return perms, False
    if explicit:
        perms[CODE] = all(perms.get(c) is True for c in FOLLOWS_ON)
        return perms, True
    if any(perms.get(c) is False for c in FOLLOWS_ON):
        perms[CODE] = False
        return perms, True
    return perms, False


def _load(raw) -> dict:
    return raw if isinstance(raw, dict) else (json.loads(raw) if raw else {})


def _save(conn, rid, perms):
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
    log.info("p1c01: %s written on %d role(s) from %s", CODE, changed, ", ".join(FOLLOWS_ON))


def downgrade() -> None:
    conn = op.get_bind()
    for rid, raw in conn.execute(sa.text("SELECT id, permissions FROM roles")).fetchall():
        perms = _load(raw)
        if CODE in perms:
            perms.pop(CODE)
            _save(conn, rid, perms)
