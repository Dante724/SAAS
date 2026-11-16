"""Security fix wave, PR L: every change writes an activity-log row, centrally (db/activity.py),
whatever made it: a person, an API key, a webhook or a nightly job. Owner decision 3."""
import re
import uuid

import pytest
from sqlalchemy import event, select, update

from backend.models import AuditLog, Client, Organisation, Tag


async def _owner(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Log Co", "name": "Anna", "email": f"log-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    b = r.json()
    return {"Authorization": f"Bearer {b['access_token']}"}, b["org_id"]


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _rows(db, org_id, **where):
    db.expire_all()
    q = select(AuditLog).where(AuditLog.org_id == org_id)
    for k, v in where.items():
        q = q.where(getattr(AuditLog, k) == v)
    return (await db.execute(q.order_by(AuditLog.created_at, AuditLog.id))).scalars().all()


# 1 ─ a staff change with no explicit record is logged, with who and where, contact details masked
@pytest.mark.asyncio
async def test_staff_change_is_logged_with_context(client, db):
    h, org = await _owner(client)
    me = await _me(client, h)
    cid = (await client.post("/api/clients", json={"name": "Dana", "phone": "+15550111"}, headers=h)).json()["id"]
    r = await client.patch(f"/api/clients/{cid}", json={"phone": "+15559876"},
                           headers={**h, "User-Agent": "pytest-ua/1", "X-Request-ID": "req-abc"})
    assert r.status_code == 200, r.text
    rows = [x for x in await _rows(db, org, entity_type="clients", entity_id=cid) if x.action == "client.updated"]
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == me["id"] and row.actor_type == "staff" and row.source == "staff"
    assert row.user_agent == "pytest-ua/1" and row.request_id == "req-abc" and row.ip
    assert row.before == {"phone": "•••0111"} and row.after == {"phone": "•••9876"}
    created = [x for x in await _rows(db, org, entity_type="clients", entity_id=cid) if x.action == "client.created"]
    assert len(created) == 1 and created[0].after["name"] == "Dana" and created[0].after["phone"] == "•••0111"


# 2 ─ an API key's change is the key's, and the key id has its own column
@pytest.mark.asyncio
async def test_api_key_change_is_attributed_to_the_key(client, db):
    h, org = await _owner(client)
    r = await client.post("/api/api-keys", json={"name": "k", "scopes": ["contacts:read", "contacts:write"]}, headers=h)
    assert r.status_code == 201, r.text
    key_id, A = r.json()["id"], {"Authorization": f"Bearer {r.json()['key']}"}
    cid = (await client.post("/api/clients", json={"name": "Ann", "phone": "+15550111"}, headers=h)).json()["id"]
    r = await client.patch(f"/api/v2/contacts/{cid}", json={"notes": "VIP"}, headers=A)
    assert r.status_code == 200, r.text
    rows = await _rows(db, org, entity_id=cid, source="api")
    assert rows, "the API change wrote no activity row"
    assert all(x.api_key_id == key_id and x.actor_type == "api_key" and x.actor_id is None for x in rows)
    # v2's explicit "client.update" absorbed the automatic change: one row, with before/after
    (row,) = rows
    assert row.action == "client.update" and row.after == {"notes": "VIP"} and row.before == {"notes": None}
    assert row.diff["via_api_key"] == key_id        # kept: existing readers and tests use it


# 3 ─ webhooks are the provider's, never a person's
@pytest.mark.asyncio
async def test_token_webhook_is_logged_as_webhook(client, db):
    h, org = await _owner(client)
    secret = (await db.execute(select(Organisation.webhook_secret).where(Organisation.id == org))).scalar_one()
    r = await client.post(f"/api/comms/calls/webhook?org_id={org}", json={
        "provider": "simulated", "direction": "inbound", "from_number": "+15559876543",
        "to_number": "+15550000000", "status": "ringing"}, headers={"X-Webhook-Token": secret})
    assert r.status_code == 201, r.text
    rows = await _rows(db, org, entity_type="calls")
    assert rows and all(x.source == "webhook" and x.actor_type == "webhook" and x.actor_id is None for x in rows)
    assert rows[0].source_detail == "token webhook"


def test_every_inbound_webhook_route_classifies_as_webhook():
    from backend.core.activity_context import classify
    from backend.tests.test_route_permission_gate import _walk
    from main import app
    inbound = re.compile(r"/webhook(/|$)|/twilio/(voice|status)$")
    staff_managed = ("/api/webhooks", "/api/v2/webhooks", "/api/settings/webhook-secret")
    paths = {r.path for r in _walk(app.routes) if r.path.startswith("/api/")}
    for p in sorted(paths):
        if inbound.search(p) and not p.startswith(staff_managed):
            assert classify(p) == "webhook", p
    assert classify("/api/chats/threads/x/inbound") == "staff"     # a person logging a reply by hand
    assert classify("/api/v2/contacts/1") == "api" and classify("/api/public/track/t") == "public"
    assert classify("/api/admin/shops") == "admin" and classify("/api/clients") == "staff"


# 4 ─ nightly jobs are "system", named after the job
@pytest.mark.asyncio
async def test_scheduled_job_is_logged_as_system(client, db):
    from backend.core import scheduled
    from backend.core.jobs import run_exclusive
    h, org = await _owner(client)

    async def make_tag(s, oid):
        s.add(Tag(org_id=oid, name="Nightly"))
        return 1

    async def job():
        await scheduled._per_shop("tag-sweep", [org], make_tag)

    assert await run_exclusive("tag-sweep", job)
    rows = await _rows(db, org, entity_type="tags")
    assert len(rows) == 1
    assert rows[0].source == "system" and rows[0].source_detail == "tag-sweep"
    assert rows[0].actor_id is None and rows[0].actor_type == "system"


# 5 ─ an explicit record absorbs the automatic change of the same row: ONE row
@pytest.mark.asyncio
async def test_explicit_record_absorbs_automatic_change(client, db):
    h, org = await _owner(client)
    r = await client.post("/api/settings/rbac/roles", json={"name": "Desk", "permissions": {"can_create_tickets": True}},
                          headers=h)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    rows = await _rows(db, org, entity_type="role", entity_id=rid)
    assert [x.action for x in rows] == ["role.create"]
    assert rows[0].diff["name"] == "Desk" and rows[0].after["name"] == "Desk"
    r = await client.put(f"/api/settings/rbac/roles/{rid}", json={"name": "Front desk", "permissions": {}}, headers=h)
    assert r.status_code == 200, r.text
    rows = await _rows(db, org, entity_type="role", entity_id=rid)
    assert [x.action for x in rows] == ["role.create", "role.update"]
    assert rows[1].before["name"] == "Desk" and rows[1].after["name"] == "Front desk"


# 6 ─ savepoints: a rolled-back savepoint's change is not logged, a released one is
@pytest.mark.asyncio
async def test_savepoint_rollback_drops_its_changes(client, db):
    h, org = await _owner(client)
    try:
        async with db.begin_nested():
            db.add(Tag(org_id=org, name="Gone"))
            await db.flush()
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    async with db.begin_nested():
        db.add(Tag(org_id=org, name="Kept"))
    await db.commit()
    rows = await _rows(db, org, entity_type="tags")
    assert [x.after["name"] for x in rows] == ["Kept"]


# 7 ─ a rollback logs nothing; created-then-deleted in one transaction is nothing
@pytest.mark.asyncio
async def test_rollback_and_create_then_delete_log_nothing(client, db):
    h, org = await _owner(client)
    db.add(Tag(org_id=org, name="Rolled back"))
    await db.flush()
    await db.rollback()
    t = Tag(org_id=org, name="Brief")
    db.add(t)
    await db.flush()
    await db.delete(t)
    await db.commit()
    assert await _rows(db, org, entity_type="tags") == []


# 8 ─ sessions, retry keys and last-used stamps are not activity; secrets are never stored
@pytest.mark.asyncio
async def test_noise_skipped_and_secrets_hidden(client, db):
    h, org = await _owner(client)
    assert await _rows(db, org, entity_type="auth_sessions") == []
    r = await client.post("/api/api-keys", json={"name": "k", "scopes": ["contacts:read"]}, headers=h)
    key = r.json()
    async def keys():
        return [x for x in await _rows(db, org) if x.entity_type in ("api_key", "api_keys")]
    n = len(await keys())
    assert (await client.get("/api/v2/contacts", headers={"Authorization": f"Bearer {key['key']}"})).status_code == 200
    assert len(await keys()) == n      # last_used_at is not activity
    rows = await keys()
    blob = repr([(x.before, x.after, x.diff) for x in rows])
    assert key["key"] not in blob
    created = [x for x in rows if x.after and "key_hash" in x.after]
    assert created and all(x.after["key_hash"] == "[changed]" for x in created)
    rows = await _rows(db, org, entity_type="organisations")
    assert all((x.after or {}).get("webhook_secret") in (None, "[changed]") for x in rows)


# 9 ─ every table with a shop id is either recorded or skipped with a reason
def test_every_model_is_classified():
    from backend.db import activity_policy as policy
    from backend.db.database import Base
    from backend.db.tenancy import OrgScoped
    unclassified = []
    for m in Base.registry.mappers:
        t = m.local_table.name
        if "org_id" not in m.local_table.c and t != "organisations":
            continue
        if not (policy.is_audited(t, issubclass(m.class_, OrgScoped)) or t in policy.SKIP_TABLES
                or t in ("billing_events", "order_statuses", "admin_action_log", "role_permission_backups")):
            unclassified.append(t)
    assert not unclassified, f"record these or add them to SKIP_TABLES with a reason: {unclassified}"
    assert all(reason for reason in policy.SKIP_TABLES.values())
    assert set(policy.SKIP_TABLES) <= set(Base.metadata.tables)


# 10 ─ ORM bulk statements: one row each; a running balance (add_to_column) is not activity
@pytest.mark.asyncio
async def test_bulk_update_logged_add_to_column_not(client, db):
    from backend.db.tenancy import set_tenant
    from backend.services.money import add_to_column
    h, org = await _owner(client)
    for n in ("A", "B"):
        await client.post("/api/clients", json={"name": n}, headers=h)
    set_tenant(db, org)
    await db.execute(update(Client).where(Client.org_id == org).values(notes="bulk")
                     .execution_options(synchronize_session=False))
    await db.commit()
    rows = await _rows(db, org, action="client.bulk_updated")
    assert len(rows) == 1 and rows[0].diff == {"rows": 2} and rows[0].after == {"notes": "bulk"}
    one = (await db.execute(select(Client).where(Client.org_id == org))).scalars().first()
    one_id = one.id
    await add_to_column(db, one, "balance", 5)
    await db.commit()
    assert [x for x in await _rows(db, org, entity_type="clients")
            if "balance" in (x.after or {}) and x.action != "client.created"] == []
    # an update naming one row is that row's change
    await db.execute(update(Client).where(Client.id == one_id).values(notes="one")
                     .execution_options(synchronize_session=False))
    await db.commit()
    rows = await _rows(db, org, action="client.updated", entity_id=one_id)
    assert rows and rows[-1].after == {"notes": "one"}


# 11 ─ performance: 200 new rows -> one INSERT into audit_log, no lazy loads, one location lookup
@pytest.mark.asyncio
async def test_one_insert_per_commit_and_no_lazy_loads(client, db):
    from backend.models import Order, OrderLine
    h, org = await _owner(client)
    cid = (await client.post("/api/clients", json={"name": "Perf"}, headers=h)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=h)).json()["id"]
    db.expire_all()
    order_id = (await db.execute(select(Order.id).where(Order.id == oid))).scalar_one()
    stmts = []

    def count(conn, cursor, statement, params, context, executemany):
        stmts.append(statement)

    eng = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
    event.listen(eng, "before_cursor_execute", count)
    try:
        for i in range(200):
            db.add(OrderLine(order_id=order_id, org_id=org, line_type="labour", description=f"L{i}",
                             qty=1, unit_price=1))
        await db.commit()
    finally:
        event.remove(eng, "before_cursor_execute", count)
    inserts = [s for s in stmts if s.lstrip().upper().startswith("INSERT INTO AUDIT_LOG")]
    assert len(inserts) == 1
    lookups = [s for s in stmts if s.lstrip().upper().startswith("SELECT") and "location_id" in s and "orders" in s]
    assert len(lookups) <= 1
    rows = await _rows(db, org, action="order_line.created")
    assert len(rows) == 200


# 12 ─ a reason and an approver can be attached to an automatic row
@pytest.mark.asyncio
async def test_annotate_reason_and_approver(client, db):
    from backend.db import activity
    h, org = await _owner(client)
    me = await _me(client, h)
    t = Tag(org_id=org, name="Why")
    db.add(t)
    activity.annotate(db, t, reason="Customer asked", approver_id=me["id"])
    await db.commit()
    (row,) = await _rows(db, org, entity_type="tags")
    assert row.reason == "Customer asked" and row.approver_id == me["id"]


# explicit records keep working when the activity column cannot be filled, and the who/where
# columns are filled on every explicit row
@pytest.mark.asyncio
async def test_explicit_rows_get_context_columns(client, db):
    h, org = await _owner(client)
    rows = await _rows(db, org)
    assert rows and all(x.actor_type in ("staff", "system", "customer") and x.source for x in rows)


# the explicit records name tables the merge can find
def test_explicit_record_entity_types_map_to_tables():
    import pathlib

    from backend.db import activity_policy as policy
    from backend.db.database import Base
    root = pathlib.Path(__file__).resolve().parents[1]
    names = set()
    for f in list(root.joinpath("routers").rglob("*.py")) + list(root.joinpath("services").rglob("*.py")):
        t = f.read_text()
        for m in re.finditer(r"record\((?:[^()]|\([^()]*\))*?entity_type=\"([a-z_]+)\"", t, re.S):
            names.add(m.group(1))
    # entity types that name no table: a provider, a settings area
    not_tables = {"integration", "settings", "shop", "item", "subscription", "pilot", "report",
                  "payroll", "data", "export", "search"}
    unmapped = sorted(n for n in names if n not in not_tables
                      and policy.table_for_entity(n, Base.metadata.tables) is None)
    assert not unmapped, f"map these in activity_policy.ENTITY_NAMES/ENTITY_ALIASES: {unmapped}"


# the known gap: raw SQL and Core table writes bypass the ORM hook. Each is listed here with why;
# a new one fails this test until it is recorded (use the ORM or audit.record) or listed.
UNLOGGED_WRITES = {
    "db/database.py": "startup backfill of shop account ids (no request, no person)",
    "db/secret_json.py": "startup re-encryption of stored secrets (no change of meaning)",
    "services/tax_backfill.py": "migration-time tax rule backfill",
    "routers/public.py": "a customer declining estimate lines: the order lines' removal is a Core delete "
                         "(the order's own change and the feed event are recorded)",
    "routers/directories.py": "clearing a directory's items when it is deleted (the directory row is recorded)",
}


def test_unlogged_raw_writes_are_listed():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    raw = re.compile(r"text\(\s*[fr]?[\"'](UPDATE|INSERT|DELETE)|__table__\.(insert|update|delete)\(")
    found = set()
    for folder in ("routers", "services", "core", "db"):
        for f in root.joinpath(folder).rglob("*.py"):
            rel = f.relative_to(root).as_posix()
            src = f.read_text()
            hits = [m for m in raw.finditer(src) if "audit_log" not in src[m.start():m.start() + 200]
                    and "AuditLog.__table__" not in src[max(0, m.start() - 10):m.end()]]
            if hits:
                found.add(rel)
    assert found <= set(UNLOGGED_WRITES), f"raw writes the activity log can't see: {sorted(found - set(UNLOGGED_WRITES))}"


# an explicit record whose row's location needs a lookup (its parent isn't loaded): the claim runs
# on the sync session, never as bare IO from async code (it used to 500 refund deletes)
@pytest.mark.asyncio
async def test_explicit_record_on_a_child_row_looks_up_its_location(client, db):
    from backend.models import Location, Order, OrderLine
    from backend.services import audit
    h, org = await _owner(client)
    me = await _me(client, h)
    cid = (await client.post("/api/clients", json={"name": "Loc"}, headers=h)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=h)).json()["id"]
    loc = (await db.execute(select(Order.location_id).where(Order.id == oid))).scalar_one()
    db.expunge_all()
    line = OrderLine(order_id=oid, org_id=org, line_type="labour", description="L", qty=1, unit_price=1)
    db.add(line)
    await db.commit()
    db.expunge_all()     # the order is not in the identity map: its location must be queried
    line = (await db.execute(select(OrderLine).where(OrderLine.order_id == oid))).scalars().first()
    line.description = "Changed"
    await audit.record(db, org_id=org, actor_id=me["id"], action="order_line.edit",
                       entity_type="order_line", entity_id=line.id, diff={"description": "Changed"})
    await db.commit()
    (row,) = await _rows(db, org, action="order_line.edit")
    assert row.after == {"description": "Changed"} and row.location_id == loc
    assert loc is None or (await db.execute(select(Location.id).where(Location.id == loc))).scalar_one()
