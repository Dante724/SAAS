"""Security fix wave, PR C1: till rights (owner call C2).

The POS never enforced "Give discounts" or "Change prices", so a role that may not do either sold
at any price. PR C1 enforces them as three-way rights ("Yes / Needs approval / No"). So that no sale
that works today is refused, a role that may not discount (or change prices) becomes "Needs
approval": at the till it asks for a manager's PIN. Outside the till such a role can do exactly
what it could before (jobs, coupons and a client's standing discount need "Yes").

Data only: each changed role's permissions go to role_permission_backups (migration 'c1a1') first;
downgrade restores them. The discount cap (roles.max_discount_pct) is left empty: empty means "the
shop's discount approval %, else 25%" (owner call C1), so a later change to the shop's threshold
still applies. The refund, FX and gift-card export rights were written by al1a1.

Revision ID: c1a1
Revises: al1a1
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "c1a1"
down_revision = "al1a1"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

BACKUP = "role_permission_backups"

# ── frozen copy of services/permissions.grant_c1_levels (a test checks they agree) ──
LEVELS = {
    "sale_discount": ("can_set_discount", "can_discount_no_approval"),
    "sale_price": ("can_edit_sale_price", "can_edit_sale_price_no_approval"),
}


def grant(perms: dict, explicit: bool) -> tuple[dict, bool]:
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)
    for base, direct in LEVELS.values():
        off = perms.get(base) is not True if explicit else perms.get(base) is False
        if off:
            perms[base] = True
            perms[direct] = False
    return perms, perms != before


def _load(raw) -> dict:
    return raw if isinstance(raw, dict) else (json.loads(raw) if raw else {})


def upgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table(BACKUP):      # created by al1a1; defensive for a partial chain
        op.create_table(
            BACKUP,
            sa.Column("role_id", sa.String(), primary_key=True),
            sa.Column("migration", sa.String(40), primary_key=True),
            sa.Column("org_id", sa.String()),
            sa.Column("permissions", sa.JSON()),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        )
    done = {r[0] for r in conn.execute(sa.text(f"SELECT role_id FROM {BACKUP} WHERE migration = :m"),
                                       {"m": revision}).fetchall()}
    changed = 0
    for rid, org_id, raw, explicit in conn.execute(sa.text(
            "SELECT id, org_id, permissions, perms_explicit FROM roles")).fetchall():
        if rid in done:
            continue
        perms = _load(raw)
        new, did = grant(perms, bool(explicit))
        if not did:
            continue
        conn.execute(sa.text(f"INSERT INTO {BACKUP} (role_id, migration, org_id, permissions) "
                             "VALUES (:r, :m, :o, :p)").bindparams(sa.bindparam("p", type_=sa.JSON())),
                     {"r": rid, "m": revision, "o": org_id, "p": perms})
        conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
            sa.bindparam("p", type_=sa.JSON())), {"p": new, "i": rid})
        changed += 1
    log.info("c1a1: %d role(s) now ask for approval at the till instead of selling at any price", changed)


def downgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table(BACKUP):
        return
    for rid, raw in conn.execute(sa.text(f"SELECT role_id, permissions FROM {BACKUP} WHERE migration = :m"),
                                 {"m": revision}).fetchall():
        conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
            sa.bindparam("p", type_=sa.JSON())), {"p": _load(raw), "i": rid})
    conn.execute(sa.text(f"DELETE FROM {BACKUP} WHERE migration = :m"), {"m": revision})
