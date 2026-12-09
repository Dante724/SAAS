"""Security fix wave, PR C1 (logic F6): gift-card codes are no longer stored in plain.

A gift-card code is spendable money, and every employee could list them all. Now:
- gift_cards.code_hash: sha256 of "<org_id>:<code, upper case, no spaces or dashes>", the one
  indexed column a till looks a card up by (unique per shop, replacing uq_gift_cards_org_code);
- gift_cards.code_last4: what staff see ("GC-…1A2B");
- gift_cards.code_enc: the code encrypted with TOKEN_ENCRYPTION_KEY (services/crypto), for the
  owner's export. Deployed (production/staging), the migration refuses to run without that key.
- gift_cards.code is emptied (made nullable).

Copies of the codes in text are masked ("Gift card GC-…1A2B"): payment references, the customers'
ledger notes, cashbox comments, job line descriptions, job timeline text and the activity log's
gift-card rows. The activity log is append-only; this is the one deliberate exception, recorded by a
system row per shop ("gift-card codes masked (n rows)"). Before masking, any gift-card job line still
without its card id gets it from its description, so nothing is lost.

Postgres: the fill_line_role trigger (the previous image's bridge, w4s01) matches a line's card by the
same hash in SQL. Downgrade: the codes are decrypted back into `code` (masked text stays masked), the
old index and trigger come back and the new columns go.

Revision ID: c1a3
Revises: c1a2
"""
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "c1a3"
down_revision = "c1a2"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")
BATCH = 2000

# New codes (GC-XXXX-XXXX-XXXX-XXXX) and legacy ones (GC- and 6 hex): keep only the last four.
_NEW = re.compile(r"GC-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}-([0-9A-Z]{4})(?![0-9A-Za-z])")
_LEGACY = re.compile(r"GC-[0-9A-F]{2}([0-9A-F]{4})(?![0-9A-Za-z])")
PG_NEW = (r"GC-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}-([0-9A-Z]{4})(?![0-9A-Za-z])", "GC-…\\1")
PG_LEGACY = (r"GC-[0-9A-F]{2}([0-9A-F]{4})(?![0-9A-Za-z])", "GC-…\\1")
# (table, id column, text column)
TEXTS = [("payments", "id", "reference"), ("client_ledger_entries", "id", "note"),
         ("transactions", "id", "comment"), ("order_lines", "id", "description"),
         ("event_feed_items", "id", "body"), ("gift_card_ledger", "id", "note")]

# Frozen copies of backend/models ORDER_LINE_PG_TRIGGERS: before (w4s01) and after (a test checks).
_ROLE = ("CASE WHEN NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND (coalesce(NEW.total, 0) "
         "< 0 OR coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 10) = 'Gift card ' THEN 'giftcard' "
         "WHEN NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND (coalesce(NEW.total, 0) < 0 OR "
         "coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 7) = 'Coupon ' THEN 'coupon' WHEN "
         "NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND (coalesce(NEW.total, 0) < 0 OR "
         "coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 16) = 'Loyalty points (' THEN 'loyalty' "
         "ELSE 'item' END")
_HEAD = ("CREATE OR REPLACE FUNCTION fill_line_role() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.line_role "
         f"IS NULL THEN NEW.line_role := {_ROLE}; IF NEW.line_role = 'giftcard' AND NEW.ref_id IS NULL THEN "
         "NEW.ref_id := (SELECT g.id FROM gift_cards g WHERE g.org_id = NEW.org_id AND ")
_TAIL = "); END IF; END IF; RETURN NEW; END $$"
_BIND = ["DROP TRIGGER IF EXISTS fill_line_role ON order_lines",
         "CREATE TRIGGER fill_line_role BEFORE INSERT ON order_lines FOR EACH ROW EXECUTE FUNCTION fill_line_role()"]
OLD_PG_TRIGGERS = [_HEAD + "g.code = upper(trim(substr(NEW.description, 11)))" + _TAIL, *_BIND]
PG_TRIGGERS = [_HEAD + "g.code_hash = encode(sha256(convert_to(NEW.org_id || ':' || regexp_replace(upper(substr("
               "NEW.description, 11)), '[[:space:]-]', '', 'g'), 'UTF8')), 'hex')" + _TAIL, *_BIND]
SQLITE_AUDIT_TRIGGER = ("CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log "
                        "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END")


def canon(code: str) -> str:
    return re.sub(r"[\s-]", "", (code or "").upper())


def code_hash(org_id: str, code: str) -> str:
    return hashlib.sha256(f"{org_id}:{canon(code)}".encode()).hexdigest()


def mask(text):
    """Every gift-card code in a text, masked to its last four characters."""
    if not text or "GC-" not in text:
        return text
    return _LEGACY.sub(lambda m: "GC-…" + m.group(1), _NEW.sub(lambda m: "GC-…" + m.group(1), text))


def _encrypt(value: str) -> str:
    from backend.services import crypto
    return crypto.encrypt(value)


def _decrypt(value):
    from backend.services import crypto
    return crypto.decrypt(value)


def _deployed() -> bool:
    return (os.environ.get("ENVIRONMENT") or "").lower() in ("production", "prod", "staging")


def _mask_json(v):
    if isinstance(v, str):
        return mask(v)
    if isinstance(v, dict):
        return {k: _mask_json(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_mask_json(x) for x in v]
    return v


def _load(raw):
    if raw is None or isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def _mask_audit_log(conn) -> dict:
    """Mask codes in the activity log's gift-card rows (diff, before, after): the one deliberate
    write to the append-only log. Returns {org_id: rows changed}."""
    pg = conn.dialect.name == "postgresql"
    cols = {c["name"] for c in sa.inspect(conn).get_columns("audit_log")}
    jcols = [c for c in ("diff", "before", "after") if c in cols]
    rows = conn.execute(sa.text(
        "SELECT id, org_id, " + ", ".join(f'"{c}"' for c in jcols) + " FROM audit_log WHERE entity_type IN ('gift_card', 'gift_cards') "
        "OR action LIKE 'giftcard.%'")).fetchall()
    changes, per_org = [], {}
    for row in rows:
        new = {}
        for i, c in enumerate(jcols):
            v = _load(row[2 + i])
            if isinstance(v, dict) and isinstance(v.get("code"), str) and not v["code"].startswith("GC-…"):
                v = {**v, "code": ("[changed]" if c != "diff" else "GC-…" + canon(v["code"])[-4:])}
            m = _mask_json(v)
            if m != _load(row[2 + i]):
                new[c] = m
        if new:
            changes.append((row[0], new))
            per_org[row[1]] = per_org.get(row[1], 0) + 1
    if not changes:
        return per_org
    if pg:
        conn.execute(sa.text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    else:
        conn.execute(sa.text("DROP TRIGGER IF EXISTS audit_log_no_update"))
    try:
        for rid, new in changes:
            sets = ", ".join(f'"{c}" = :{c}' for c in new)
            stmt = sa.text(f"UPDATE audit_log SET {sets} WHERE id = :id").bindparams(
                *[sa.bindparam(c, type_=sa.JSON()) for c in new])
            conn.execute(stmt, {"id": rid, **new})
    finally:
        if pg:
            conn.execute(sa.text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
        else:
            conn.execute(sa.text(SQLITE_AUDIT_TRIGGER))
    return per_org


def backfill(conn) -> dict:
    """Hash the codes, mask their copies, empty `code`. Idempotent. Returns counts."""
    pg = conn.dialect.name == "postgresql"
    out = {"cards": 0, "lines_linked": 0, "texts": 0}
    # 1 ─ gift-card job lines still without their card: link them while the plain code is there
    lines = conn.execute(sa.text(
        "SELECT l.id, l.org_id, l.description FROM order_lines l WHERE l.line_role = 'giftcard' "
        "AND l.ref_id IS NULL AND l.description LIKE 'Gift card %'")).fetchall()
    for lid, org_id, desc in lines:
        gid = conn.execute(sa.text("SELECT id FROM gift_cards WHERE org_id = :o AND upper(code) = :c"),
                           {"o": org_id, "c": (desc or "")[10:].strip().upper()}).scalar()
        if gid:
            conn.execute(sa.text("UPDATE order_lines SET ref_id = :g WHERE id = :i"), {"g": gid, "i": lid})
            out["lines_linked"] += 1
    # 2 ─ hash, last 4, encrypted copy, in batches
    while True:
        batch = conn.execute(sa.text(
            "SELECT id, org_id, code FROM gift_cards WHERE code IS NOT NULL AND code_hash IS NULL LIMIT :n"),
            {"n": BATCH}).fetchall()
        if not batch:
            break
        conn.execute(sa.text("UPDATE gift_cards SET code_hash = :h, code_last4 = :l, code_enc = :e WHERE id = :i"),
                     [{"h": code_hash(o, c), "l": canon(c)[-4:], "e": _encrypt(c.strip().upper()), "i": i}
                      for i, o, c in batch])
        out["cards"] += len(batch)
    # 3 ─ mask the copies in text
    have = set(sa.inspect(conn).get_table_names())
    per_org: dict = {}
    for table, idc, col in TEXTS:
        if table not in have:
            continue
        if pg:
            for pat, rep in (PG_NEW, PG_LEGACY):
                res = conn.execute(sa.text(
                    f"UPDATE {table} SET {col} = regexp_replace({col}, :p, :r, 'g') "
                    f"WHERE {col} LIKE '%GC-%' AND {col} ~ :p"), {"p": pat, "r": rep})
                out["texts"] += res.rowcount or 0
        else:
            rows = conn.execute(sa.text(f"SELECT {idc}, {col} FROM {table} WHERE {col} LIKE '%GC-%'")).fetchall()
            upd = [{"i": r[0], "t": mask(r[1])} for r in rows if mask(r[1]) != r[1]]
            if upd:
                conn.execute(sa.text(f"UPDATE {table} SET {col} = :t WHERE {idc} = :i"), upd)
            out["texts"] += len(upd)
    if "audit_log" in have:
        per_org = _mask_audit_log(conn)
    # 4 ─ the plain codes go
    conn.execute(sa.text("UPDATE gift_cards SET code = NULL WHERE code IS NOT NULL AND code_hash IS NOT NULL"))
    # 5 ─ one system row per shop whose activity log was masked
    if "audit_log" in have:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for org_id, n in per_org.items():
            conn.execute(sa.text(
                "INSERT INTO audit_log (id, org_id, actor_id, action, entity_type, entity_id, diff, created_at, "
                "actor_type, source, reason) VALUES (:i, :o, NULL, 'giftcard.codes_masked', 'gift_card', NULL, "
                ":d, :t, 'system', 'system', :r)").bindparams(sa.bindparam("d", type_=sa.JSON())),
                {"i": uuid.uuid4().hex, "o": org_id, "d": {"rows": n}, "t": now,
                 "r": f"gift-card codes masked ({n} rows)"})
    return out


def upgrade() -> None:
    conn = op.get_bind()
    pg = conn.dialect.name == "postgresql"
    from backend.services import crypto
    if _deployed() and not crypto.is_active():
        raise RuntimeError("c1a3: set TOKEN_ENCRYPTION_KEY on the migrate job (gift-card codes are encrypted "
                           "for the owner's export).")
    have = {c["name"] for c in sa.inspect(conn).get_columns("gift_cards")}
    with op.batch_alter_table("gift_cards") as b:
        for col in (sa.Column("code_hash", sa.String(64), nullable=True),
                    sa.Column("code_last4", sa.String(4), nullable=True),
                    sa.Column("code_enc", sa.Text(), nullable=True)):
            if col.name not in have:
                b.add_column(col)
        b.alter_column("code", existing_type=sa.String(40), nullable=True)
    counts = backfill(conn)
    log.info("c1a3: %(cards)d gift card(s) hashed, %(lines_linked)d job line(s) linked, %(texts)d text(s) masked",
             counts)
    idx = {i["name"] for i in sa.inspect(conn).get_indexes("gift_cards")}
    for name in ("uq_gift_cards_org_code", "ix_gift_cards_code"):
        if name in idx:
            op.drop_index(name, table_name="gift_cards")
    if pg:
        with op.get_context().autocommit_block():
            conn.execute(sa.text("CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_gift_cards_org_code_hash "
                                 "ON gift_cards (org_id, code_hash)"))
        for sql in PG_TRIGGERS:
            conn.execute(sa.text(sql))
    else:
        op.create_index("uq_gift_cards_org_code_hash", "gift_cards", ["org_id", "code_hash"], unique=True)


def downgrade() -> None:
    conn = op.get_bind()
    pg = conn.dialect.name == "postgresql"
    rows = conn.execute(sa.text("SELECT id, code_enc FROM gift_cards WHERE code IS NULL AND code_enc IS NOT NULL"))
    back = [{"c": _decrypt(e), "i": i} for i, e in rows.fetchall()]
    back = [b for b in back if b["c"] and not str(b["c"]).startswith("enc:")]
    if back:
        conn.execute(sa.text("UPDATE gift_cards SET code = :c WHERE id = :i"), back)
    if pg:
        for sql in OLD_PG_TRIGGERS:
            conn.execute(sa.text(sql))
    op.drop_index("uq_gift_cards_org_code_hash", table_name="gift_cards")
    op.create_index("uq_gift_cards_org_code", "gift_cards", ["org_id", "code"], unique=True)
    op.create_index("ix_gift_cards_code", "gift_cards", ["code"])
    missing = conn.execute(sa.text("SELECT count(*) FROM gift_cards WHERE code IS NULL")).scalar()
    with op.batch_alter_table("gift_cards") as b:
        b.drop_column("code_enc")
        b.drop_column("code_last4")
        b.drop_column("code_hash")
        if not missing:          # every code came back: the column is required again, as before
            b.alter_column("code", existing_type=sa.String(40), nullable=False)
    if missing:
        log.warning("c1a3 downgrade: %d gift card(s) could not be decrypted (TOKEN_ENCRYPTION_KEY?): their "
                    "code stays empty and they can't be redeemed until upgraded again", missing)
