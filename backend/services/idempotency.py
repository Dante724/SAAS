"""Idempotency keys: a client sends `Idempotency-Key: <uuid>` on a create or a payment, and a
retry with the same key gets the first answer back instead of running again. Phones retry a lot
(double taps, a request that timed out but did reach the server), and a second job or a second
payment is far worse than a slow one.

Usage in a handler:

    claim = await idem_begin(db, current.org_id, request, "orders.create")
    if claim.replay is not None:
        return claim.replay
    try:
        ...do the work, commit...
    except BaseException:
        await claim.release(db)      # the work failed: let the client try again with the same key
        raise
    await claim.finish(db, result)   # remember the answer
    return result

Without the header nothing changes (claim.active is False and finish/release do nothing).
The key is reserved (committed) before the work starts, so two concurrent requests with one key
can't both run: the second sees the reservation and gets a 409 telling it to retry shortly.

The key is bound to the request it was first sent with: its method, path, query string and body
(`body=` when the caller passes one, else the JSON body FastAPI already read). The same key sent
with a different request (another amount, another job) is a 422, not the first request's answer
(BE-5 / SEC-21: callers without `body=` used to replay it). `run_once` wraps the whole
begin / work / finish-or-release dance for a handler.

Money safety:
- The work's first commit also stamps the key's `committed_at`, in the same transaction. From then
  on the key is never released: if building the answer fails after the money committed, a retry
  gets a 409 ("already carried out") instead of posting again. An error that says nothing was
  done (`idem_retry_safe = True` on the exception) still releases it.
- A key whose request died mid-flight (cancelled, process killed) would block retries for 48h. A
  key still in flight after STALE_AFTER, whose work never committed, can be taken over by a retry.
  Staleness is measured on the database clock (`created_at` is written by the database too), so a
  fast or slow app server clock can't make a running request look dead. The takeover gives the
  key a new `claim_token`; the original's commit checks its token is still the key's (row lock +
  compare), so a slow original that wakes up afterwards can't commit its posting too.
"""
import uuid
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Optional

from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, event, func, insert, literal, literal_column, select, update
from sqlalchemy.exc import IntegrityError

from backend.core.deadlock_retry import not_work
from backend.models import IdempotencyRecord

HEADER = "Idempotency-Key"
TTL = timedelta(hours=48)
STALE_AFTER = timedelta(minutes=2)

IN_FLIGHT = "The same request is still being processed. Try again in a moment."
DONE_NO_ANSWER = ("This request has already been carried out, but its answer was lost. "
                  "Refresh to see the result instead of sending it again.")
NO_ANSWER = {"__idempotency__": "committed-without-answer"}   # stored by release() after a commit
GIVEN_UP = {"__idempotency__": "given-up"}                    # stored by settle(): this key never runs again
GIVEN_UP_MSG = "This request was given up after its answer got lost, so it was not carried out. Send it again as a new one."
TAKEN_OVER = ("This request took too long and was sent again; the retry was carried out instead. "
              "Refresh to see the result.")


@dataclass
class Claim:
    record_id: Optional[str] = None
    replay: Any = None
    token: Optional[str] = None
    org_id: str = ""
    committed: bool = False
    _unwatch: Optional[Callable[[], None]] = field(default=None, repr=False)

    @property
    def active(self) -> bool:
        return self.record_id is not None

    def _mine(self):
        return (IdempotencyRecord.id == self.record_id) & (IdempotencyRecord.claim_token == self.token)

    def _watch(self, db) -> None:
        """Stamp committed_at in the same transaction as each commit the work makes, and refuse
        that commit if a retry has taken the key over. Only the real COMMIT counts: SQLAlchemy
        fires these events for a SAVEPOINT release too (every audit.record runs in one), and a
        work that failed after one had committed nothing, so its key must stay free (BE-1)."""
        from backend.services.after_commit import is_outermost
        sess = getattr(db, "sync_session", db)

        def before_commit(session):
            if not is_outermost(session):
                return
            res = session.execute(update(IdempotencyRecord).where(self._mine()).values(
                committed_at=func.coalesce(IdempotencyRecord.committed_at, datetime.utcnow()))
                .execution_options(synchronize_session=False))
            if res.rowcount != 1:
                raise HTTPException(409, TAKEN_OVER)

        def after_commit(session):
            if is_outermost(session):
                self.committed = True

        event.listen(sess, "before_commit", before_commit)
        event.listen(sess, "after_commit", after_commit)

        def unwatch():
            event.remove(sess, "before_commit", before_commit)
            event.remove(sess, "after_commit", after_commit)
        self._unwatch = unwatch

    def _stop(self) -> None:
        if self._unwatch is not None:
            self._unwatch()
            self._unwatch = None

    async def finish(self, db, response: Any) -> None:
        if not self.active:
            return
        self._stop()
        stored = await _without_codes(db, self.org_id, jsonable_encoder(response))
        await db.execute(update(IdempotencyRecord).where(self._mine()).values(
            response=stored).execution_options(synchronize_session=False))
        await db.commit()

    async def release(self, db, *, retry_safe: bool = False) -> None:
        """The work failed. Free the key for a retry, unless the work already committed (then the
        key stays, answered by DONE_NO_ANSWER) and the error doesn't say nothing was done."""
        if not self.active:
            return
        self._stop()
        try:
            await db.rollback()
            if self.committed and not retry_safe:
                # The money is in but the answer is lost: a retry is told so (409), never re-run.
                await db.execute(update(IdempotencyRecord).where(self._mine()).values(response=NO_ANSWER)
                                 .execution_options(synchronize_session=False))
            else:
                await db.execute(delete(IdempotencyRecord).where(self._mine()))
            await db.commit()
            not_work()
        except Exception:
            pass   # the stale window or the 48h sweep frees it


def _db_now(db, *, ago: Optional[timedelta] = None):
    """The database's clock (UTC, naive, like the column), optionally `ago` earlier."""
    secs = int((ago or timedelta()).total_seconds())
    if db.get_bind().dialect.name == "postgresql":
        now = func.timezone("UTC", func.now())
        return now - literal_column(f"interval '{secs} seconds'") if secs else now
    # SQLite: same text form as stored datetimes ('YYYY-MM-DD HH:MM:SS.ffffff'), so they compare.
    return func.strftime("%Y-%m-%d %H:%M:%f000", "now", f"-{secs} seconds")


def request_hash(body: Any) -> str:
    return hashlib.sha256(json.dumps(jsonable_encoder(body), sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()


def _request_digest(request: Any, body: Any) -> Optional[str]:
    """What the key is bound to: method, path, query and body. `body` is what the caller passed;
    without one, the request's own body, read from Starlette's cache (FastAPI has already read it
    to build the handler's model; the stream itself is never touched here). Parsed as JSON, so a
    retry that only reorders keys or spacing still matches."""
    url = getattr(request, "url", None)
    method, path = getattr(request, "method", None), getattr(url, "path", None)
    query = getattr(url, "query", None) or None
    if body is None:
        raw = getattr(request, "_body", None)
        if isinstance(raw, (bytes, bytearray)) and raw:
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"sha256": hashlib.sha256(raw).hexdigest()}
    if method is None and path is None and body is None:
        return None
    return request_hash({"method": method, "path": path, "query": query, "body": body})


def _dicts(obj):
    if isinstance(obj, dict):
        yield obj
    for v in obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else ():
        yield from _dicts(v)


async def _without_codes(db, org_id: str, reply: Any) -> Any:
    """The answer as it is stored: a job with no item shows its unlock code in its own fields, and
    that must not sit in this table in plain text."""
    from backend.db.activity_policy import has_form_values, mask_codes
    if not any(has_form_values(d) for d in _dicts(reply)):
        return reply
    from backend.models import CustomField
    from backend.services.locked_codes import is_code_field
    rows = (await db.execute(select(CustomField.field_key, CustomField.field_label, CustomField.field_type).where(
        CustomField.org_id == org_id))).all()
    return mask_codes(reply, frozenset(r.field_key for r in rows if is_code_field(r.field_label, r.field_type)))


async def _with_codes(db, org_id: str, reply: Any) -> Any:
    """A stored answer as it is sent again: what was masked is read from the job as it is now. A
    value the job no longer has (its code moved to the item) is left out, never sent as a mask."""
    from backend.db.activity_policy import FORM_COLUMNS, SECRET
    from backend.models import Order
    if SECRET not in json.dumps(reply, ensure_ascii=False):
        return reply
    reply = json.loads(json.dumps(reply))       # the stored row is not to be changed
    for d in list(_dicts(reply)):
        for col in FORM_COLUMNS & d.keys():
            masked = [k for k, v in d[col].items() if v == SECRET] if isinstance(d[col], dict) else []
            now = {}
            if masked and col == "custom_data" and d.get("id"):
                now = (await db.execute(select(Order.custom_data).where(
                    Order.id == str(d["id"]), Order.org_id == org_id))).scalar_one_or_none() or {}
            for k in masked:
                if now.get(k) in (None, ""):
                    del d[col][k]
                else:
                    d[col][k] = now[k]
    return reply


async def idem_begin(db, org_id: str, request: Request, endpoint: str, *, body: Any = None) -> Claim:
    key = (request.headers.get(HEADER) or "").strip() if request is not None else ""
    if not key:
        return Claim()
    if len(key) > 80:
        raise HTTPException(400, "Idempotency-Key is too long (80 characters at most)")
    digest = _request_digest(request, body)
    existing = (await db.execute(select(IdempotencyRecord).where(
        IdempotencyRecord.org_id == org_id, IdempotencyRecord.key == key)
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if existing is not None:
        if existing.endpoint != endpoint:
            raise HTTPException(422, "This Idempotency-Key was already used for a different action")
        if digest is not None and existing.request_hash is not None and existing.request_hash != digest \
                and existing.response != GIVEN_UP:
            raise HTTPException(422, "This Idempotency-Key was already used with a different request")
        if existing.response == NO_ANSWER:
            raise HTTPException(409, DONE_NO_ANSWER)
        if existing.response == GIVEN_UP:
            raise HTTPException(409, GIVEN_UP_MSG)
        if existing.response is not None:
            return Claim(replay=await _with_codes(db, org_id, existing.response))
        stale = IdempotencyRecord.created_at < _db_now(db, ago=STALE_AFTER)
        if existing.committed_at is not None:
            # Its money is in. Still running, or it died before saving the answer: never re-run.
            died = (await db.execute(select(literal(1)).where(
                IdempotencyRecord.id == existing.id, stale))).first() is not None
            raise HTTPException(409, DONE_NO_ANSWER if died else IN_FLIGHT)
        # In flight and nothing committed yet: if it has been so for STALE_AFTER (database clock),
        # its request is taken to be dead and the key is taken over. Only one retry can win
        # (compare on the token), and the original can't commit after this.
        token = uuid.uuid4().hex
        same = (IdempotencyRecord.claim_token == existing.claim_token) if existing.claim_token else (
            IdempotencyRecord.claim_token.is_(None))
        res = await db.execute(update(IdempotencyRecord).where(
            IdempotencyRecord.id == existing.id, same, stale,
            IdempotencyRecord.response.is_(None), IdempotencyRecord.committed_at.is_(None),
        ).values(created_at=_db_now(db), claim_token=token,
                 request_hash=digest if digest is not None else existing.request_hash)
            .execution_options(synchronize_session=False))
        await db.commit()
        not_work()
        if res.rowcount == 1:
            claim = Claim(record_id=existing.id, token=token, org_id=org_id)
            claim._watch(db)
            return claim
        raise HTTPException(409, IN_FLIGHT)
    rec_id, token = str(uuid.uuid4()), uuid.uuid4().hex
    try:
        await db.execute(insert(IdempotencyRecord).values(
            id=rec_id, org_id=org_id, key=key, endpoint=endpoint, request_hash=digest,
            claim_token=token, created_at=_db_now(db)))
        await db.commit()
        not_work()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, IN_FLIGHT)
    claim = Claim(record_id=rec_id, token=token, org_id=org_id)
    claim._watch(db)
    return claim


async def settle(db, org_id: str, endpoint: str, key: str) -> tuple[str, Any]:
    """What became of the request sent with this key, asked by a client that never got its answer:
    ("done", its answer), ("check", None) when it was carried out but its answer is gone, ("running",
    None), or ("none", None). "none" is final: the key is marked as given up in the same record the
    request needs, so one that arrives late is refused, and one still running after STALE_AFTER
    can't commit any more (its token is gone; see Claim._watch)."""
    stale = IdempotencyRecord.created_at < _db_now(db, ago=STALE_AFTER)
    for _ in range(3):
        rec = (await db.execute(select(IdempotencyRecord).where(
            IdempotencyRecord.org_id == org_id, IdempotencyRecord.key == key)
            .execution_options(populate_existing=True))).scalar_one_or_none()
        if rec is None:
            try:
                await db.execute(insert(IdempotencyRecord).values(
                    id=str(uuid.uuid4()), org_id=org_id, key=key, endpoint=endpoint, response=GIVEN_UP,
                    claim_token=uuid.uuid4().hex, created_at=_db_now(db)))
                await db.commit()
                return "none", None
            except IntegrityError:           # it arrived just now: look again
                await db.rollback()
                continue
        if rec.endpoint != endpoint or rec.response == GIVEN_UP:
            return "none", None
        if rec.response == NO_ANSWER:
            return "check", None
        if rec.response is not None:
            return "done", await _with_codes(db, org_id, rec.response)
        rec_id, committed = rec.id, rec.committed_at is not None
        if (await db.execute(select(literal(1)).where(IdempotencyRecord.id == rec_id, stale))).first() is None:
            return "running", None
        if committed:
            return "check", None
        res = await db.execute(update(IdempotencyRecord).where(
            IdempotencyRecord.id == rec_id, stale, IdempotencyRecord.response.is_(None),
            IdempotencyRecord.committed_at.is_(None)).values(response=GIVEN_UP, claim_token=uuid.uuid4().hex)
            .execution_options(synchronize_session=False))
        await db.commit()
        if res.rowcount == 1:
            return "none", None              # else it committed in this very moment: look again
    return "running", None


async def run_once(db, org_id: str, request: Optional[Request], endpoint: str, body: Any,
                   work: Callable[[], Awaitable[Any]]) -> Any:
    """Run `work()` once per Idempotency-Key (bound to this request); a retry gets the first answer."""
    claim = await idem_begin(db, org_id, request, endpoint, body=body)
    if claim.replay is not None:
        return claim.replay
    try:
        result = await work()
    except BaseException as e:
        await claim.release(db, retry_safe=bool(getattr(e, "idem_retry_safe", False)))
        raise
    await claim.finish(db, result)
    return result


async def sweep(db) -> int:
    """Delete keys older than 48h. Returns how many were removed."""
    res = await db.execute(delete(IdempotencyRecord).where(
        IdempotencyRecord.created_at < datetime.utcnow() - TTL))
    await db.commit()
    return res.rowcount or 0
