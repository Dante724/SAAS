"""The activity log, recorded centrally: every change to a shop's data writes an audit_log row,
whatever made it (a person, an API key, a webhook, a nightly job, the Teckli console).

How it works (the same session-hook pattern as db/actors.py and db/tenancy.py):

1. ``after_flush`` diffs each new, changed or deleted row of a recorded table (activity_policy)
   from SQLAlchemy's attribute history: column attributes only, so nothing is lazy-loaded, and
   nothing is refreshed (a value never loaded is "?").
2. The changes are BUFFERED in ``session.info`` for the length of the transaction, each tagged with
   the innermost transaction it was made in. A savepoint that rolls back drops its own changes
   (``after_soft_rollback``; a closed savepoint keeps its parent link, so "inside a rolled-back
   savepoint" is a walk up the parents). A rollback of the whole transaction drops everything
   (the same event; ``after_rollback`` is not used: it also fires for a savepoint).
3. ``before_commit`` (outermost only: it also fires for a savepoint release) flushes, merges the
   buffer per row (first before, last after; created-then-deleted is nothing), resolves each row's
   location with one batched lookup per parent table, and writes every row with ONE Core
   executemany on the transaction's own connection: atomic with the change, no recursive flush.
4. ORM ``update()`` / ``delete()`` statements are recorded by ``do_orm_execute`` as one row per
   statement (with the row id when the WHERE names exactly one), unless executed with
   ``execution_options(skip_activity=True)`` (a running balance whose cause is recorded).
5. An explicit ``services.audit.record`` for the same row in the same transaction ABSORBS the
   automatic change (``claim``): one row, with the explicit action and diff plus before/after.

Automatic rows are told apart from the curated ones that existing code reads by name: their action
is past tense (``client.updated``, never ``client.update``) and their entity_type is the TABLE
(``clients``), so a reader of "the shift's trail" (entity_type "shift") or of "order.create" sees
exactly what it saw before. The activity list matches both (services/activity_view).

Who and where come from ``session.info`` (actor_id from get_current_employee; api_key_id from the
API key check) and from core/activity_context (source, IP, user agent; the request id from
core/middleware). Outside a request and a job, the source is "system".

Known gaps (documented, tested by grep): raw ``text()`` SQL and Core statements on tables.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from backend.db import activity_policy as policy

log = logging.getLogger("tekly.activity")

# Owner call 1: a failing activity-log insert fails the save (the change is not committed).
# False = best effort: the insert runs in a savepoint and a failure is only logged.
ACTIVITY_FAIL_CLOSED = True

_BUF = "activity_buf"
_CLAIMED = "activity_claimed"
_NOTES = "activity_notes"
_OFF = "activity_off"
_LOC_CACHE = "activity_loc_cache"

ACTOR_TYPES = ("staff", "api_key", "webhook", "system", "admin", "customer")
KIND_WORD = {"create": "created", "update": "updated", "delete": "deleted"}
AUTO_SUFFIXES = tuple(f".{w}" for w in KIND_WORD.values())
# Already on the row itself (entity_id, org_id, created_at): not repeated in a create's "after".
_ROW_KEYS = frozenset({"org_id", "created_at"})


# ── what is recorded ─────────────────────────────────────────────────────────
_AUDITED_CACHE: dict = {}


def _table_info(cls) -> dict | None:
    """Per mapped class: None when not recorded, else its table, pk keys and column keys."""
    hit = _AUDITED_CACHE.get(cls)
    if hit is not None or cls in _AUDITED_CACHE:
        return hit
    from backend.db.tenancy import OrgScoped
    info = None
    try:
        mapper = inspect(cls)
        table = mapper.local_table.name
        if policy.is_audited(table, issubclass(cls, OrgScoped)):
            cols = [(p.key, p.columns[0].name) for p in mapper.column_attrs
                    if not policy.column_skipped(table, p.columns[0].name)]
            info = {"table": table, "cols": cols,
                    "pk": [mapper.get_property_by_column(c).key for c in mapper.primary_key],
                    "has_loc": "location_id" in mapper.local_table.c,
                    "entity": policy.entity_name(table)}
    except Exception:  # noqa: BLE001 — an unmapped or odd class is simply not recorded
        info = None
    _AUDITED_CACHE[cls] = info
    return info


def entity_name(table: str) -> str:
    return policy.entity_name(table)


# ── value normalisation ──────────────────────────────────────────────────────
def _norm(v):
    if v is None or isinstance(v, (bool, int)):
        return v
    if isinstance(v, float):
        return v if v == v and v not in (float("inf"), float("-inf")) else str(v)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, Enum):
        return _norm(v.value)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"[{len(bytes(v))} bytes]"
    if isinstance(v, str):
        return v if len(v) <= policy.MAX_VALUE_CHARS else f"{v[:120]}… ({len(v)} characters)"
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [_norm(x) for x in v]
    return str(v)


def code_keys_q(org_ids):
    """The typed custom fields of these shops, to find the ones that ask for an unlock code."""
    from backend.models import CustomField
    f = CustomField.__table__.c
    return select(f.org_id, f.field_key, f.field_label, f.field_type).where(f.org_id.in_(sorted(org_ids)))


def code_keys_from(rows) -> dict:
    """{org_id: keys of its unlock-code fields} from code_keys_q's rows."""
    from backend.services.locked_codes import is_code_field
    out: dict = {}
    for org_id, key, label, kind in rows:
        if is_code_field(label, kind):
            out.setdefault(org_id, set()).add(key)
    return out


def _code_keys(session: Session, changes: list) -> dict:
    orgs = {c["org_id"] for c in changes if c.get("org_id") and policy.has_form_values(c["before"], c["after"])}
    return code_keys_from(session.connection().execute(code_keys_q(orgs))) if orgs else {}


def _mask(table: str, values: dict, code_keys=frozenset()) -> dict:
    values = policy.mask_codes(values, code_keys)
    out = {}
    pii = policy.PII_COLUMNS.get(table, ()) if policy.MASK_PII else ()
    for k, v in values.items():
        if policy.is_secret(table, k):
            out[k] = policy.SECRET if v not in (None, "") else v
        elif k in pii:
            out[k] = policy.mask_pii(k, v)
        else:
            out[k] = v
    return out


# ── the buffer ───────────────────────────────────────────────────────────────
def _tag(session: Session):
    return session.get_nested_transaction() or session.get_transaction()


def _buf(session: Session) -> list:
    return session.info.setdefault(_BUF, [])


def _inside(tag, tx) -> bool:
    """Was a change tagged `tag` made inside transaction `tx` (or one of its savepoints)?"""
    t = tag
    while t is not None:
        if t is tx:
            return True
        t = t.parent
    return False


def _clear(session: Session) -> None:
    for k in (_BUF, _CLAIMED, _NOTES, _LOC_CACHE):
        session.info.pop(k, None)


def _segment(session, cls, info, state, kind, before, after, extra=None) -> dict:
    d = state.dict if state is not None else {}
    pk = None
    if state is not None:
        ident = [d.get(k) for k in info["pk"]]
        if all(i is not None for i in ident):
            pk = "|".join(str(i) for i in ident)
    org = d.get("org_id") if info["table"] != "organisations" else pk
    seg = {"table": info["table"], "entity": info["entity"], "pk": pk, "kind": kind,
           "before": before, "after": after, "org_id": org, "tag": _tag(session),
           "loc": d.get("location_id") if info["has_loc"] else None,
           "fks": {c: d.get(c) for c, _ in policy.LOCATION_PARENTS.get(info["table"], ()) if d.get(c)},
           "subject": _subject(info["table"], d)}
    if state is not None and state.info.get(_NOTES):
        seg["note"] = state.info.pop(_NOTES)
    if extra:
        seg.update(extra)
    return seg


def _subject(table: str, d: dict) -> str | None:
    for c in policy.SUBJECT_COLUMNS:
        if c == "name" and table in policy.NO_NAME_SUBJECT:
            continue
        v = d.get(c)
        if v not in (None, "") and isinstance(v, (str, int)):
            return str(v)[:120]
    return None


@event.listens_for(Session, "after_flush")
def _collect(session: Session, flush_context) -> None:
    if session.info.get(_OFF):
        return
    buf = _buf(session)
    for obj in session.new:
        info = _table_info(type(obj))
        if not info or not policy.records_action(info["table"], "create"):
            continue
        st = inspect(obj)
        skip = _ROW_KEYS | set(info["pk"])
        after = {k: _norm(st.dict[k]) for k, _ in info["cols"] if st.dict.get(k) is not None and k not in skip}
        buf.append(_segment(session, type(obj), info, st, "create", {}, after))
    for obj in session.dirty:
        info = _table_info(type(obj))
        if not info or not policy.records_action(info["table"], "update"):
            continue
        st = inspect(obj)
        if st.deleted or st.was_deleted:
            continue
        before, after = {}, {}
        for k, _ in info["cols"]:
            h = st.attrs[k].history
            if not h.has_changes():
                continue
            new = _norm(h.added[0]) if h.added else None
            old = _norm(h.deleted[0]) if h.deleted else "?"
            if old == new:
                continue
            before[k], after[k] = old, new
        if after:
            buf.append(_segment(session, type(obj), info, st, "update", before, after))
    for obj in session.deleted:
        info = _table_info(type(obj))
        if not info or not policy.records_action(info["table"], "delete"):
            continue
        st = inspect(obj)
        skip = _ROW_KEYS | set(info["pk"])
        before = {k: _norm(st.dict[k]) for k, _ in info["cols"] if st.dict.get(k) is not None and k not in skip}
        buf.append(_segment(session, type(obj), info, st, "delete", before, {}))


@event.listens_for(Session, "after_soft_rollback")
def _drop_rolled_back(session: Session, previous_transaction) -> None:
    if not previous_transaction.nested:
        _clear(session)
        return
    for key in (_BUF, _CLAIMED):
        items = session.info.get(key)
        if items:
            session.info[key] = [s for s in items if not _inside(s["tag"], previous_transaction)]


@event.listens_for(Session, "after_transaction_end")
def _after_end(session: Session, transaction) -> None:
    # The whole transaction is over (committed or rolled back). after_commit is not used: it also
    # fires when a savepoint is released.
    if transaction.parent is None and not transaction.nested:
        _clear(session)


# ── bulk statements ──────────────────────────────────────────────────────────
def _bind_value(v):
    from sqlalchemy.sql.elements import BindParameter
    if isinstance(v, BindParameter):
        return _norm(v.effective_value)
    return "[calculated]"


def _single_eq(where, col_name: str):
    """The literal X when the WHERE clause is `col = X` or an AND that contains it directly."""
    from sqlalchemy.sql import operators
    from sqlalchemy.sql.elements import BinaryExpression, BindParameter, BooleanClauseList
    if where is None:
        return None
    parts = [where]
    if isinstance(where, BooleanClauseList) and where.operator is operators.and_:
        parts = list(where.clauses)
    for p in parts:
        if isinstance(p, BinaryExpression) and p.operator is operators.eq \
                and getattr(p.left, "name", None) == col_name and isinstance(p.right, BindParameter):
            return p.right.effective_value
    return None


@event.listens_for(Session, "do_orm_execute")
def _bulk(orm_state) -> None:
    if not (orm_state.is_update or orm_state.is_delete):
        return
    session = orm_state.session
    if session.info.get(_OFF) or orm_state.execution_options.get("skip_activity"):
        return
    mapper = orm_state.bind_mapper
    if mapper is None:
        return
    info = _table_info(mapper.class_)
    kind = "update" if orm_state.is_update else "delete"
    if not info or not policy.records_action(info["table"], kind):
        return
    stmt = orm_state.statement
    after = {}
    if kind == "update":
        try:
            raw = dict(getattr(stmt, "_values", None) or {})
            raw.update(dict(getattr(stmt, "_ordered_values", None) or ()))
        except Exception:  # noqa: BLE001
            raw = {}
        for k, v in raw.items():
            name = getattr(k, "key", None) or getattr(k, "name", None) or str(k)
            if policy.column_skipped(info["table"], name):
                continue
            after[name] = _bind_value(v)
        if not after:
            return                      # only bookkeeping columns (last_used_at): not activity
    result = orm_state.invoke_statement()
    rowcount = getattr(result, "rowcount", None)
    if rowcount == 0:
        return result
    where = stmt.whereclause
    pk = _single_eq(where, mapper.primary_key[0].name) if len(mapper.primary_key) == 1 else None
    org = _single_eq(where, "org_id") or session.info.get("tenant_org")
    if info["table"] == "organisations":
        org = pk
    seg = {"table": info["table"], "entity": info["entity"], "pk": str(pk) if pk is not None else None,
           "kind": kind, "before": {}, "after": after, "org_id": org, "tag": _tag(session),
           "loc": None, "fks": {}, "subject": None, "bulk": pk is None,
           "rowcount": rowcount, "lookup_self": pk is not None}
    _buf(session).append(seg)
    return result


# ── explicit records and notes ───────────────────────────────────────────────
def table_for(entity_type: str) -> str | None:
    from backend.db.database import Base
    return policy.table_for_entity(entity_type, Base.metadata.tables)


def claim(session: Session, entity_type: str, entity_id) -> dict | None:
    """For services.audit.record: take the buffered automatic change of this row (if any) out of
    the buffer and mark the row as described, so the commit writes no second row for it.
    Returns {"before", "after", "location_id", "subject", "pay_keys"} or None."""
    if entity_id is None:
        return None
    table = table_for(entity_type)
    if table is None:
        return None
    key = (table, str(entity_id))
    session.info.setdefault(_CLAIMED, []).append({"key": key, "tag": _tag(session)})
    buf = session.info.get(_BUF) or []
    mine = [s for s in buf if (s["table"], s["pk"]) == key]
    if not mine:
        return None
    session.info[_BUF] = [s for s in buf if (s["table"], s["pk"]) != key]
    merged = _merge(mine)
    if merged is None:
        return {"before": None, "after": None, "location_id": None, "subject": None, "pay_keys": None,
                "_segments": mine}
    locs = _resolve_locations(session, [merged])
    codes = _code_keys(session, [merged]).get(merged.get("org_id"), frozenset())
    before, after = _mask(table, merged["before"], codes), _mask(table, merged["after"], codes)
    pay = policy.pay_keys_for(table, set(before) | set(after))
    return {"before": before or None, "after": after or None, "location_id": locs[0],
            "subject": merged["subject"], "pay_keys": pay or None, "_segments": mine}


def unclaim(session: Session, claimed: dict | None, entity_type: str, entity_id) -> None:
    """The explicit row could not be written: put the automatic change back so it is still logged."""
    keys = session.info.get(_CLAIMED) or []
    if keys:
        keys.pop()
    if claimed and claimed.get("_segments"):
        _buf(session).extend(claimed["_segments"])


def annotate(db, obj=None, *, reason: str | None = None, approver_id: str | None = None) -> None:
    """Attach a reason and/or the approving manager to one object's change (or, with no object,
    to every change in this transaction)."""
    session = getattr(db, "sync_session", db)
    add = {}
    if reason:
        add["reason"] = reason[:500]
    if approver_id:
        add["approver_id"] = approver_id
    if obj is None:
        session.info.setdefault(_NOTES, {}).update(add)
        return
    st = inspect(obj)
    st.info.setdefault(_NOTES, {}).update(add)       # picked up by the object's next flush
    info = _table_info(type(obj))
    ident = [st.dict.get(k) for k in info["pk"]] if info else [None]
    if info and all(i is not None for i in ident):   # already flushed: its buffered change too
        pk = "|".join(str(i) for i in ident)
        for seg in session.info.get(_BUF) or []:
            if (seg["table"], seg["pk"]) == (info["table"], pk):
                seg.setdefault("note", {}).update(add)


def _note_for(session: Session, change: dict) -> dict:
    out = dict(session.info.get(_NOTES) or {})
    out.update(change.get("note") or {})
    return out


def suspend(db) -> None:
    """Stop recording on this session (retention and the shop purge: they delete the log)."""
    getattr(db, "sync_session", db).info[_OFF] = True


# ── context ──────────────────────────────────────────────────────────────────
def context_columns(session: Session, actor_id: str | None = None) -> dict:
    """The who/where columns for a row written on this session now."""
    from backend.core.activity_context import current_meta
    from backend.core.middleware import request_id_var
    meta = current_meta()
    source = meta.source if meta else "system"
    info = session.info
    api_key_id = info.get("api_key_id")
    actor = actor_id if actor_id is not None else info.get("actor_id")
    if api_key_id:
        actor_type = "api_key"
    elif actor:
        actor_type = "staff"
    elif source == "admin":
        actor_type = "admin"
    elif source == "webhook":
        actor_type = "webhook"
    elif source == "public":
        actor_type = "customer"
    else:
        actor_type = "system"
    return {"actor_id": None if api_key_id and actor_id is None else actor, "actor_type": actor_type,
            "api_key_id": api_key_id, "source": source,
            "source_detail": (meta.source_detail if meta else None),
            "ip": meta.ip if meta else None, "user_agent": meta.user_agent if meta else None,
            "request_id": request_id_var.get()}


def fill_audit_context(mapper, connection, target) -> None:
    """before_insert on AuditLog: an explicit row written through the ORM (audit.record, the
    console's shop trail, the few direct adds) gets the same who/where columns."""
    from sqlalchemy.orm import object_session
    session = object_session(target)
    ctx = context_columns(session, actor_id=target.actor_id) if session is not None else {}
    for k, v in ctx.items():
        if k == "actor_id":
            continue
        if getattr(target, k, None) is None:
            setattr(target, k, v)
    if target.actor_type is None:
        target.actor_type = "staff" if target.actor_id else "system"
    if target.source is None:
        target.source = "system"
    if target.pay_keys is None and (target.action or "").startswith(policy.PAY_ACTION_PREFIXES):
        target.pay_keys = ["*"]


# ── writing ──────────────────────────────────────────────────────────────────
def _merge(segs: list) -> dict | None:
    """One row's segments (in order) -> one change, or None when nothing is left."""
    first, last = segs[0], segs[-1]
    if first["kind"] == "create" and last["kind"] == "delete":
        return None
    kind = "create" if first["kind"] == "create" else ("delete" if last["kind"] == "delete" else "update")
    before, after = {}, {}
    for s in segs:
        for k, v in (s["before"] or {}).items():
            before.setdefault(k, v)
        after.update(s["after"] or {})
    if kind == "update":
        for k in list(after):
            if k in before and before[k] == after[k]:
                before.pop(k)
                after.pop(k)
        if not after and not any(s.get("bulk") or s["kind"] == "delete" for s in segs):
            return None
    if kind == "delete":
        after = {}
        before = next((s["before"] for s in reversed(segs) if s["kind"] == "delete"), before) or before
    m = dict(last)
    m.update(kind=kind, before=before, after=after,
             subject=next((s["subject"] for s in reversed(segs) if s.get("subject")), None),
             loc=next((s["loc"] for s in reversed(segs) if s.get("loc")), None),
             org_id=next((s["org_id"] for s in reversed(segs) if s.get("org_id")), None),
             fks={k: v for s in segs for k, v in (s.get("fks") or {}).items()},
             note={k: v for s in segs for k, v in (s.get("note") or {}).items()},
             rowcount=sum(s.get("rowcount") or 0 for s in segs) or None,
             lookup_self=any(s.get("lookup_self") for s in segs))
    return m


def _resolve_locations(session: Session, changes: list) -> list:
    """Each change's location: its own, else its parent's (identity map first, then ONE batched
    query per parent table). People, roles and settings are shop-wide (None). A change with no
    subject of its own takes its parent's ("WO-0012" for a job line), from the same lookup."""
    from backend.db.database import Base
    tables = Base.metadata.tables
    cache = session.info.setdefault(_LOC_CACHE, {})      # (table, id) -> (location_id, subject)
    want: dict[str, set] = {}
    plan = []
    for c in changes:
        cands = []
        if c["table"] in policy.SHOP_WIDE_TABLES:
            plan.append((None, cands))
            continue
        if c.get("lookup_self") and c["pk"] and not c.get("loc") and "location_id" in tables[c["table"]].c:
            cands.append((c["table"], c["pk"]))
        for col, parent in policy.LOCATION_PARENTS.get(c["table"], ()):
            v = (c.get("fks") or {}).get(col)
            if v:
                cands.append((parent, str(v)))
        if c.get("loc") and c.get("subject"):
            cands = []
        for key in cands:
            if key not in cache:
                hit = _from_identity_map(session, *key)
                if hit is not None:
                    cache[key] = hit
                else:
                    want.setdefault(key[0], set()).add(key[1])
        plan.append((c.get("loc"), cands))
    for parent, ids in want.items():
        t = tables[parent]
        subj = policy.PARENT_SUBJECT.get(parent)
        cols = [t.c.id, t.c.location_id] + ([t.c[subj]] if subj else [])
        found = {str(r[0]): (r[1], r[2] if subj else None)
                 for r in session.connection().execute(select(*cols).where(t.c.id.in_(sorted(ids))))}
        for i in ids:
            cache[(parent, i)] = found.get(i) or (None, None)
    out = []
    for c, (own, cands) in zip(changes, plan):
        hits = [cache.get(k) or (None, None) for k in cands]
        if not c.get("subject"):
            c["subject"] = next((h[1] for h in hits if h[1]), None)
        if c["table"] in policy.SHOP_WIDE_TABLES:
            out.append(None)
        else:
            out.append(own or next((h[0] for h in hits if h[0]), None))
    return out


_CLASS_FOR_TABLE: dict = {}


def _class_for_table(table: str):
    if table not in _CLASS_FOR_TABLE:
        from backend.db.tenancy import _class_for_table as find
        _CLASS_FOR_TABLE[table] = find(table)
    return _CLASS_FOR_TABLE[table]


def _from_identity_map(session: Session, table: str, pid: str):
    cls = _class_for_table(table)
    if cls is None:
        return None
    obj = session.identity_map.get(inspect(cls).identity_key_from_primary_key([pid]))
    if obj is None:
        return None
    subj = policy.PARENT_SUBJECT.get(table)
    return (getattr(obj, "location_id", None), getattr(obj, subj, None) if subj else None)


def _org_for_bulk(session: Session, changes: list) -> None:
    """Bulk changes with a row id but no shop: one query per table for org_id."""
    from backend.db.database import Base
    want: dict[str, list] = {}
    for c in changes:
        if not c.get("org_id") and c.get("pk"):
            want.setdefault(c["table"], []).append(c)
    for table, cs in want.items():
        t = Base.metadata.tables[table]
        if "org_id" not in t.c:
            continue
        rows = session.connection().execute(select(t.c.id, t.c.org_id).where(
            t.c.id.in_(sorted({c["pk"] for c in cs}))))
        found = {str(r[0]): r[1] for r in rows}
        for c in cs:
            c["org_id"] = found.get(c["pk"])


def _rows(session: Session, segs: list) -> list[dict]:
    claimed = {c["key"] for c in session.info.get(_CLAIMED) or []}
    groups: dict = {}
    order = []
    for s in segs:
        k = (s["table"], s["pk"]) if s["pk"] is not None else (s["table"], id(s))
        if k[1] is not None and (s["table"], s["pk"]) in claimed:
            continue
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(s)
    changes = [m for m in (_merge(groups[k]) for k in order) if m is not None]
    if not changes:
        return []
    _org_for_bulk(session, changes)
    # A shop deleted in this transaction takes its log with it (the row's org_id FK could not be
    # met), and a person deleted in it can't be named as actor or approver (FK on employees).
    gone_orgs = {c["pk"] for c in changes if c["table"] == "organisations" and c["kind"] == "delete"}
    gone_people = {c["pk"] for c in changes if c["table"] == "employees" and c["kind"] == "delete"}
    changes = [c for c in changes if c.get("org_id") and c["org_id"] not in gone_orgs]
    if not changes:
        return []
    locs = _resolve_locations(session, changes)
    codes = _code_keys(session, changes)
    ctx = context_columns(session)
    if ctx.get("actor_id") in gone_people:
        ctx["actor_id"] = None
    from backend.core.client_source import current_client
    from backend.models import _now, _uuid
    now = _now()
    rows = []
    for c, loc in zip(changes, locs):
        table = c["table"]
        mine = codes.get(c["org_id"], frozenset())
        before, after = _mask(table, c["before"], mine), _mask(table, c["after"], mine)
        word = KIND_WORD[c["kind"]]
        action = f"{c['entity']}.bulk_{word}" if c.get("bulk") else f"{c['entity']}.{word}"
        note = _note_for(session, c)
        diff = {"rows": c["rowcount"]} if c.get("bulk") else None
        before, after, truncated = _fit(before, after)
        if truncated:
            diff = {**(diff or {}), "_truncated": True}
        pay = policy.pay_keys_for(table, set(before) | set(after))
        rows.append({
            "id": _uuid(), "org_id": c["org_id"], "action": action[:100], "entity_type": table[:50],
            "entity_id": c["pk"], "diff": diff, "created_at": now, "client": current_client(),
            **ctx, "location_id": loc, "subject": c.get("subject"),
            "before": before or None, "after": after or None,
            "reason": note.get("reason"),
            "approver_id": None if note.get("approver_id") in gone_people else note.get("approver_id"),
            "pay_keys": pay or None,
        })
    return rows


def _fit(before: dict, after: dict):
    import json
    blob = json.dumps([before, after], default=str)
    if len(blob) <= policy.MAX_ROW_JSON:
        return before, after, False
    keep = policy.MAX_ROW_JSON // 2

    def cut(d):
        out, size = {}, 0
        for k, v in d.items():
            n = len(json.dumps(v, default=str))
            if size + n > keep:
                out[k] = "[too long]"
            else:
                out[k] = v
                size += n
        return out
    return cut(before), cut(after), True


@event.listens_for(Session, "before_commit")
def _write(session: Session) -> None:
    if session.in_nested_transaction():
        return                          # a savepoint release: the outer commit writes
    if session.info.get(_OFF):
        _clear(session)
        return
    if not session.info.get(_BUF) and not session.new and not session.dirty and not session.deleted:
        return
    session.flush()
    segs = session.info.get(_BUF)
    if not segs:
        return
    from backend.models import AuditLog
    try:
        rows = _rows(session, segs)
        if rows:
            if ACTIVITY_FAIL_CLOSED:
                session.connection().execute(AuditLog.__table__.insert(), rows)
            else:
                with session.connection().begin_nested():
                    session.connection().execute(AuditLog.__table__.insert(), rows)
    except Exception:
        if ACTIVITY_FAIL_CLOSED:
            log.exception("activity log rows not written: the change is not saved")
            raise
        log.exception("activity log rows not written (best effort)")
    finally:
        session.info.pop(_BUF, None)
