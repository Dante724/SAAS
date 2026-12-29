from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from backend.config import settings

# Deterministic constraint names so Alembic batch-mode autogenerate can always
# render diffs (SQLite ALTER emulation requires every constraint to have a name).
_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

def pg_connect_args(cfg) -> dict:
    """asyncpg session settings: a statement_timeout so one runaway query can't hold a pooled
    connection (and a worker) indefinitely, and an idle-in-transaction timeout so a leaked
    transaction can't hold locks. Set either to 0 to leave it to the server (e.g. behind a
    PgBouncer that rejects startup parameters — then set them on the database role instead)."""
    if "asyncpg" not in (cfg.DATABASE_URL or ""):
        return {}
    server_settings = {}
    if cfg.DB_STATEMENT_TIMEOUT_MS:
        server_settings["statement_timeout"] = str(int(cfg.DB_STATEMENT_TIMEOUT_MS))
    if cfg.DB_IDLE_IN_TX_TIMEOUT_MS:
        server_settings["idle_in_transaction_session_timeout"] = str(int(cfg.DB_IDLE_IN_TX_TIMEOUT_MS))
    return {"server_settings": server_settings} if server_settings else {}


def engine_kwargs(cfg) -> dict:
    """create_async_engine options for this config."""
    # SQLite needs check_same_thread=False; Postgres/asyncpg must NOT receive it.
    connect_args = {"check_same_thread": False} if cfg.is_sqlite else {}
    # Deployed, a failed statement's error (and so every log line and Sentry event built from it)
    # leaves out the bound values: customer emails, phones and password hashes. Dev keeps them.
    kw = dict(echo=False, connect_args=connect_args, hide_parameters=cfg.is_deployed)
    if not cfg.is_sqlite:
        if cfg.ENVIRONMENT.lower() == "test":
            # Test suite on Postgres: pytest-asyncio gives every test a fresh event loop and asyncpg
            # connections are bound to the loop that opened them, so a pool would hand a later test a
            # connection from a dead loop ("attached to a different loop"). NullPool opens/closes per
            # checkout. Test-only — dev/staging/production keep the pooled settings below.
            from sqlalchemy.pool import NullPool

            kw["poolclass"] = NullPool
        else:
            # Bounded pool per worker; a request that can't get a connection within the timeout fails
            # fast instead of queueing forever behind a stuck query. All tunable from settings.
            kw.update(pool_size=cfg.DB_POOL_SIZE, max_overflow=cfg.DB_MAX_OVERFLOW,
                      pool_timeout=cfg.DB_POOL_TIMEOUT_S, pool_pre_ping=True,
                      pool_recycle=cfg.DB_POOL_RECYCLE_S)
        connect_args.update(pg_connect_args(cfg))
    return kw


# JSON columns (audit details, snapshots, webhook payloads) may now hold Decimal money read from
# Numeric columns: write it as a number, the way floats always were.
from backend.services.money import json_dumps as _json_dumps  # noqa: E402

engine = create_async_engine(settings.DATABASE_URL, json_serializer=_json_dumps, **engine_kwargs(settings))

# Enforce foreign keys on SQLite (dev) so it matches Postgres (prod), which always enforces them —
# otherwise a bad delete/orphan passes silently in dev and only fails in production.
if settings.is_sqlite:
    from sqlalchemy import event as _event

    @_event.listens_for(engine.sync_engine, "connect")
    def _fk_pragma_on(dbapi_conn, _rec):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# Slow statements (> SLOW_QUERY_MS) log a WARNING with the request id and count in /metrics.
from backend.core.observability import install_slow_query_log  # noqa: E402

install_slow_query_log()

from backend.db import (
    activity,  # noqa: E402,F401 — the activity log: every change, recorded centrally (PR L)
    actors,  # noqa: E402,F401 — records who discounted, refunded, closed a drawer
    marketing_carry,  # noqa: E402,F401 — a new job or sale takes its client's marketing source (P3-06)
    soft_void,  # noqa: E402,F401 — voided payments stay on record but out of every read (DB-11)
    tenancy,  # noqa: E402,F401 — registers the cross-tenant reference guard
)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMING_CONVENTION)


# Audit SEC-08: the flush-time check on soft (FK-less) id columns, registered with every session.
from backend.db import asset_numbers as _asset_numbers  # noqa: E402,F401 — one number, one item (after tenancy)
from backend.db import soft_refs as _soft_refs  # noqa: E402,F401


async def insert_ignore(db: AsyncSession, model, **values) -> bool:
    """INSERT … ON CONFLICT DO NOTHING, for seeds that several requests can run at once (a new
    shop's first page load, Settings › Industry & assets). Two seeds can both see "row missing"
    and race to insert it; the loser must quietly skip rather than 500 on the unique constraint.
    Returns True if this call inserted."""
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    # A Core insert skips the ORM flush that fills a child row's shop from its parent (tenancy.
    # ORG_PARENTS): fill it here the same way, so the NOT NULL org_id never sees a gap.
    from backend.db.tenancy import ORG_PARENTS, org_for_new_row
    table = model.__table__.name
    if table in ORG_PARENTS and not values.get("org_id"):
        tenant = db.sync_session.info.get("tenant_org")
        values["org_id"] = await db.run_sync(lambda s: org_for_new_row(s, table, values, tenant))
    res = await db.execute(insert(model).values(**values).on_conflict_do_nothing())
    return res.rowcount == 1


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

def _sqlite_type(coltype) -> str:
    import sqlalchemy as sa
    if isinstance(coltype, sa.Boolean):
        return "BOOLEAN"
    if isinstance(coltype, (sa.Integer, sa.BigInteger, sa.SmallInteger)):
        return "INTEGER"
    if isinstance(coltype, (sa.Float, sa.Numeric)):
        return "REAL"
    if isinstance(coltype, (sa.DateTime, sa.Date, sa.Time)):
        return "DATETIME"
    return "TEXT"


def _sync_columns(conn):
    """Add any model columns that are missing from already-existing tables.

    create_all() makes new tables but never alters existing ones, so when a
    model gains a column an older DB would otherwise raise "no such column".
    This brings the live SQLite schema up to the model without dropping data
    (a tiny stand-in for a migration tool). Only additive — never destructive.
    """
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text
    insp = sa_inspect(conn)
    existing_tables = set(insp.get_table_names())
    for table_name, table in Base.metadata.tables.items():
        if table_name not in existing_tables:
            continue
        have = {c["name"] for c in insp.get_columns(table_name)}
        for col in table.columns:
            if col.name in have:
                continue
            ddl = f"ALTER TABLE {table_name} ADD COLUMN {col.name} {_sqlite_type(col.type)}"
            d = col.default
            if d is not None and getattr(d, "is_scalar", False):
                val = d.arg
                if isinstance(val, bool):
                    val = 1 if val else 0
                elif isinstance(val, str):
                    val = "'" + val.replace("'", "''") + "'"
                ddl += f" DEFAULT {val}"
            conn.execute(text(ddl))
            print(f"[auto-migrate] {table_name}: added column {col.name}")


async def init_db():
    """Schema bootstrap.

    Development (SQLite) keeps the convenient create_all + additive column sync so
    contributors and the QA harnesses work with zero setup. Production NEVER runs
    runtime DDL — the schema is owned by Alembic (`alembic upgrade head`). The
    only exception is an explicit RUN_MIGRATIONS_ON_STARTUP escape hatch.
    """
    import logging

    from backend.models import all_models  # noqa: F401 – import triggers registration
    log = logging.getLogger("tekly.db")

    if settings.is_deployed and not settings.RUN_MIGRATIONS_ON_STARTUP:
        log.info("Production mode: skipping runtime DDL; schema is managed by Alembic.")
        return

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.is_sqlite:
            await conn.run_sync(_sync_columns)
        # Build 144do (security): self-heal any pre-existing devices that predate
        # the devices.org_id column (create_all/_sync_columns adds the column but
        # can't backfill data). Idempotent — only touches rows still NULL. In
        # production the equivalent runs inside Alembic migration r8t0v2x4z6b8.
        from sqlalchemy import text as _text
        await conn.execute(_text(
            "UPDATE devices SET org_id = ("
            "  SELECT c.org_id FROM clients c WHERE c.id = devices.client_id"
            ") WHERE client_id IS NOT NULL AND org_id IS NULL"))
        await conn.execute(_text(
            "UPDATE devices SET org_id = ("
            "  SELECT o.org_id FROM orders o WHERE o.device_id = devices.id"
            "  ORDER BY o.created_at DESC LIMIT 1"
            ") WHERE org_id IS NULL"))
        # Admin panel: dev databases that predate shop account IDs get one each (production
        # does this in migration ad144s1). Idempotent: only shops still without an ID.
        if settings.is_sqlite:
            from backend.services.account_id import new_account_id as _new_id
            taken = {r[0] for r in (await conn.execute(_text(
                "SELECT account_id FROM organisations WHERE account_id IS NOT NULL"))).fetchall()}
            for (oid,) in (await conn.execute(_text("SELECT id FROM organisations WHERE account_id IS NULL"))).fetchall():
                aid = _new_id()
                while aid in taken:
                    aid = _new_id()
                taken.add(aid)
                await conn.execute(_text("UPDATE organisations SET account_id = :a WHERE id = :i"), {"a": aid, "i": oid})
            await conn.execute(_text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_organisations_account_id ON organisations (account_id)"))

    # Build 144am — unify suppliers with contacts. A supplier is the same real-world
    # entity as a Contact, and the app now opens the one contact form (with a
    # Client/Supplier role switch). Suppliers created before build 114 have no backing
    # Client, so they never carried a ledger and were invisible to Contacts/reports.
    # Self-heal: give every orphan supplier a linked Contact marked is_supplier. Idempotent
    # — only touches suppliers with client_id IS NULL. In production this backfill lives in
    # the matching Alembic migration.
    from sqlalchemy import select as _select

    from backend.models import Client as _Client
    from backend.models import Supplier as _Supplier
    async with AsyncSessionLocal() as session:
        orphans = (await session.execute(
            _select(_Supplier).where(_Supplier.client_id.is_(None)))).scalars().all()
        from sqlalchemy import or_ as _or
        for s in orphans:
            contact = None
            # Match only on identifiers actually present — a NULL phone/email would become
            # `IS NULL` and wrongly link the supplier to any contact missing that field.
            terms = []
            if s.phone:
                terms.append(_Client.phone == s.phone)
            if s.email:
                terms.append(_Client.email == s.email)
            if terms:
                contact = (await session.execute(_select(_Client).where(
                    _Client.org_id == s.org_id, _or(*terms)))).scalars().first()
            if not contact:
                contact = _Client(org_id=s.org_id, name=s.name, phone=s.phone,
                                  email=s.email, is_supplier=True)
                session.add(contact)
                await session.flush()
            elif not contact.is_supplier:
                contact.is_supplier = True
            s.client_id = contact.id
        if orphans:
            await session.commit()

    # 144ah — backfill starter client notifications for existing orgs that have none, so a
    # shop created before this build still gets order received/status-changed/completed sends.
    # Idempotent per org (seed_default_rules no-ops when the org already has client rules). In
    # production the equivalent runs inside the matching Alembic migration.
    from backend.models import Organisation as _Org
    from backend.services.notification_rules import seed_default_rules as _seed_rules
    async with AsyncSessionLocal() as session:
        org_ids = (await session.execute(_select(_Org.id))).scalars().all()
        made = 0
        for oid in org_ids:
            made += await _seed_rules(session, oid)
        if made:
            await session.commit()

    # Retire OrderStatus.triggers_notification: turn flagged statuses into equivalent
    # per-status rules (only where no rule already fires) and clear the flag. Runs after the
    # starter-rule seed above so "covered" sees those rules. Idempotent. In production the
    # equivalent runs inside Alembic migration nt144p4.
    from backend.services import legacy_status_notifs as _legacy
    async with AsyncSessionLocal() as session:
        for oid in org_ids:
            await _legacy.convert(session, oid)
        await session.commit()

    # Roles become explicit allow-lists (new permissions start off). Snapshot any legacy role
    # so it grants exactly what it granted before. Idempotent. In production the equivalent
    # runs inside Alembic migration rp144p8.
    from sqlalchemy import select as _sel

    from backend.models import Role as _Role
    from backend.services.permissions import make_explicit as _make_explicit
    async with AsyncSessionLocal() as session:
        changed = [r for r in (await session.execute(_sel(_Role))).scalars().all() if _make_explicit(r)]
        if changed:
            await session.commit()

    # 144an — seed the manual workflow stage for POs created before the field existed, mapping
    # each PO's receipt state to a sensible starting stage. Idempotent (only NULL rows). In
    # production the equivalent runs inside the matching Alembic migration.
    async with engine.begin() as conn:
        from sqlalchemy import text as _t
        await conn.execute(_t(
            "UPDATE purchase_orders SET workflow_status = CASE "
            "WHEN status='received' THEN 'po_received' "
            "WHEN status IN ('cancelled','canceled') THEN 'po_cancelled' "
            "WHEN status='grouped' THEN 'po_closed' "
            "WHEN status='draft' THEN 'po_draft' "
            "ELSE 'po_ordered' END "
            "WHERE workflow_status IS NULL"))
