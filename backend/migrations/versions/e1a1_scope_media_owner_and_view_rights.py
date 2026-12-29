"""Security fix wave, PR E: access inside one shop.

media_blobs (isolation L1, owner call E7): order_id and client_id, the job or customer a file
belongs to, so /api/media/{id} applies that record's scope. Nullable, ON DELETE SET NULL, indexed.
Backfilled from every place a file is attached today, jobs first (the first owner wins, as at run
time): intake photos and markups, the job's signature, job timeline files, checklist files,
recommendation photos, then customer timeline files. Set-based UPDATEs, except the JSON lists
(intake photos/markups, checklist file ids), which are read per shop in batches of 1,000 rows.
A file no source names keeps today's shop-wide rule.

roles (isolation ML3, owner call E6): "See customer chats" (can_view_chats) and "See inquiries"
(can_view_leads), written on every role from what it could read today (services/permissions.
grant_view_codes; a frozen copy below): chats follow replying to or managing chats, inquiries follow
creating tickets. Only a role with all of those off loses anything. Each changed role's permissions
go to role_permission_backups first (al1a1's table); downgrade restores them.

Revision ID: e1a1
Revises: al1a1
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "e1a1"
down_revision = "al1a1"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

BACKUP = "role_permission_backups"
BATCH = 1000
OWNER_COLS = (("order_id", "orders", "fk_media_blobs_order_id"),
              ("client_id", "clients", "fk_media_blobs_client_id"))

# ── frozen copy of services/permissions.grant_view_codes (a test checks they agree) ──
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions",
          "can_approve_agent_sends", "can_export_gift_card_codes",
          # Tasks upgrade (Dec 2026): kept in sync with services.permissions.OPT_IN (a test
          # checks they agree). Inert here — this migration touches none of these codes.
          "can_edit_task_recurrence", "can_delete_others_comments", "can_make_task_comment_customer_visible"}
VIEW_FOLLOWS = {
    "can_view_chats": ("can_reply_customer", "can_manage_chats"),
    "can_view_leads": ("can_create_tickets",),
}


def grant(perms: dict, explicit: bool) -> tuple[dict, bool]:
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code):
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    for code, like in VIEW_FOLLOWS.items():
        if code in perms:
            continue
        value = any(allows(c) for c in like)
        if explicit or not value:
            perms[code] = value
    return perms, perms != before


def _load(raw):
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None


# Unowned files only, so the first owner wins (jobs before customers).
_FREE = "media_blobs.order_id IS NULL AND media_blobs.client_id IS NULL"
SET_BASED = [
    # the job's signature
    "UPDATE media_blobs SET order_id = (SELECT o.id FROM orders o WHERE o.signature_blob_id = media_blobs.id "
    "AND o.org_id = media_blobs.org_id LIMIT 1) WHERE " + _FREE + " AND EXISTS (SELECT 1 FROM orders o "
    "WHERE o.signature_blob_id = media_blobs.id AND o.org_id = media_blobs.org_id)",
    # job timeline files
    "UPDATE media_blobs SET order_id = (SELECT o.id FROM event_feed_items f JOIN orders o ON o.id = f.entity_id "
    "WHERE f.media_blob_id = media_blobs.id AND f.entity_type = 'order' AND o.org_id = media_blobs.org_id LIMIT 1) "
    "WHERE " + _FREE + " AND EXISTS (SELECT 1 FROM event_feed_items f JOIN orders o ON o.id = f.entity_id "
    "WHERE f.media_blob_id = media_blobs.id AND f.entity_type = 'order' AND o.org_id = media_blobs.org_id)",
    # recommendation photos ("media:<id>")
    "UPDATE media_blobs SET order_id = (SELECT r.order_id FROM recommendations r "
    "WHERE r.media_data = 'media:' || media_blobs.id AND r.org_id = media_blobs.org_id LIMIT 1) "
    "WHERE " + _FREE + " AND EXISTS (SELECT 1 FROM recommendations r "
    "WHERE r.media_data = 'media:' || media_blobs.id AND r.org_id = media_blobs.org_id)",
]
CLIENT_SET_BASED = (
    "UPDATE media_blobs SET client_id = (SELECT c.id FROM event_feed_items f JOIN clients c ON c.id = f.entity_id "
    "WHERE f.media_blob_id = media_blobs.id AND f.entity_type = 'client' AND c.org_id = media_blobs.org_id LIMIT 1) "
    "WHERE " + _FREE + " AND EXISTS (SELECT 1 FROM event_feed_items f JOIN clients c ON c.id = f.entity_id "
    "WHERE f.media_blob_id = media_blobs.id AND f.entity_type = 'client' AND c.org_id = media_blobs.org_id)")
BIND = sa.text("UPDATE media_blobs SET order_id = :o WHERE id = :b AND org_id = :org AND " + _FREE)


def _ids_in(value) -> list:
    v = _load(value)
    if isinstance(v, dict):
        v = list(v.values())
    return [i for i in (v or []) if isinstance(i, str) and i]


def _bind_json(conn, sql: str, cols: int) -> int:
    """Keyset over `sql` (id, org_id, order_id, json...) in batches; one executemany per batch."""
    after, n = "", 0
    while True:
        rows = conn.execute(sa.text(sql), {"after": after, "lim": BATCH}).fetchall()
        if not rows:
            return n
        params = [{"o": r[2], "b": b, "org": r[1]} for r in rows for c in range(cols) for b in _ids_in(r[3 + c])]
        if params:
            conn.execute(BIND, params)
            n += len(params)
        after = rows[-1][0]


def _backfill(conn) -> None:
    # 1 ─ intake photos and their marked-up copies (JSON on the job)
    n = _bind_json(conn, "SELECT id, org_id, id, intake_photos, intake_markups FROM orders "
                         "WHERE id > :after AND (intake_photos IS NOT NULL OR intake_markups IS NOT NULL) "
                         "ORDER BY id LIMIT :lim", 2)
    for sql in SET_BASED:                                  # 2 ─ signature, job timeline, recommendations
        conn.execute(sa.text(sql))
    # 3 ─ checklist files (JSON text on the item)
    n += _bind_json(conn, "SELECT id, org_id, order_id, file_ids FROM order_checklist_items "
                          "WHERE id > :after AND file_ids IS NOT NULL AND file_ids <> '[]' ORDER BY id LIMIT :lim", 1)
    conn.execute(sa.text(CLIENT_SET_BASED))                # 4 ─ customer timeline files
    log.info("e1a1: media owners backfilled (%d JSON references)", n)


def upgrade() -> None:
    conn = op.get_bind()
    sqlite = conn.dialect.name == "sqlite"
    have = {c["name"] for c in sa.inspect(conn).get_columns("media_blobs")}
    if sqlite:
        with op.batch_alter_table("media_blobs") as b:     # a table-level FK keeps its ON DELETE on SQLite
            for col, ref, fk in OWNER_COLS:
                if col not in have:
                    b.add_column(sa.Column(col, sa.String(), nullable=True))
                b.create_foreign_key(fk, ref, [col], ["id"], ondelete="SET NULL")
    else:
        for col, ref, fk in OWNER_COLS:
            if col not in have:
                op.add_column("media_blobs", sa.Column(col, sa.String(), nullable=True))
            op.create_foreign_key(fk, "media_blobs", ref, [col], ["id"], ondelete="SET NULL")
    for col, _, _ in OWNER_COLS:
        op.create_index(f"ix_media_blobs_{col}", "media_blobs", [col])
    _backfill(conn)

    # roles: the two read rights
    done = {r[0] for r in conn.execute(sa.text(f"SELECT role_id FROM {BACKUP} WHERE migration = :m"),
                                       {"m": revision}).fetchall()}
    rows = conn.execute(sa.text("SELECT id, org_id, permissions, perms_explicit FROM roles")).fetchall()
    changed = 0
    for rid, org_id, raw, explicit in rows:
        if rid in done:
            continue
        perms = _load(raw) or {}
        new, did = grant(perms, bool(explicit))
        if not did:
            continue
        conn.execute(sa.text(f"INSERT INTO {BACKUP} (role_id, migration, org_id, permissions) "
                             "VALUES (:r, :m, :o, :p)").bindparams(sa.bindparam("p", type_=sa.JSON())),
                     {"r": rid, "m": revision, "o": org_id, "p": perms})
        conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
            sa.bindparam("p", type_=sa.JSON())), {"p": new, "i": rid})
        changed += 1
    log.info("e1a1: chat and inquiry rights written on %d role(s)", changed)


def downgrade() -> None:
    conn = op.get_bind()
    for rid, raw in conn.execute(sa.text(f"SELECT role_id, permissions FROM {BACKUP} WHERE migration = :m"),
                                 {"m": revision}).fetchall():
        conn.execute(sa.text("UPDATE roles SET permissions = :p WHERE id = :i").bindparams(
            sa.bindparam("p", type_=sa.JSON())), {"p": _load(raw) or {}, "i": rid})
    conn.execute(sa.text(f"DELETE FROM {BACKUP} WHERE migration = :m"), {"m": revision})
    for col, _, _ in OWNER_COLS:
        op.drop_index(f"ix_media_blobs_{col}", table_name="media_blobs")
    if conn.dialect.name == "sqlite":
        with op.batch_alter_table("media_blobs") as b:
            for col, _, fk in OWNER_COLS:
                b.drop_constraint(fk, type_="foreignkey")
                b.drop_column(col)
    else:
        for col, _, fk in OWNER_COLS:
            op.drop_constraint(fk, "media_blobs", type_="foreignkey")
            op.drop_column("media_blobs", col)
