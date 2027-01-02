"""The second net under `services/stock_locks`: when Postgres ends a stock-moving request because it and
another one wait for each other (40P01), the request runs again instead of answering 500.

Only where running the whole request again is safe: its path is on the list below (none of these sends a
message or charges a card), nothing of it was saved yet, and no answer has started. At most TRIES runs."""
import asyncio
import logging
import random
import re
from contextvars import ContextVar

from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.services.after_commit import is_outermost

log = logging.getLogger("tekly.deadlock")
TRIES = 3
MAX_BODY = 1_000_000       # a longer body is not kept for a second run
_ID = r"[^/]+"
_PATHS = re.compile("|".join(f"(?:{p})" for p in (
    rf"(?:POST /api/sales|DELETE /api/sales/{_ID}|POST /api/sales/{_ID}/returns)",
    r"POST /api/returns",
    rf"(?:POST|PATCH|PUT|DELETE) /api/orders/{_ID}/lines(?:/{_ID})?",
    rf"POST /api/orders/{_ID}/reserve-stock",
    r"POST /api/inventory/(?:postings|scan-adjust|reserve|parts/bulk-adjust|parts/merge)",
    rf"DELETE /api/inventory/postings/{_ID}",
    rf"POST /api/inventory/(?:parts/{_ID}/adjust|po/{_ID}/receive|reservations/{_ID}/release)",
    rf"(?:POST|PATCH|DELETE) /api/stock-docs/(?:returns|write-offs)(?:/{_ID})?",
    rf"(?:PATCH /api/transfers/{_ID}/status|POST /api/transfers/{_ID}/receive)",
    rf"POST /api/stocktake/{_ID}/post",
)))
_run: ContextVar = ContextVar("tekly_deadlock_run", default=None)


@event.listens_for(Session, "after_commit")
def _note_commit(session) -> None:
    run = _run.get()
    if run is not None and is_outermost(session):
        run["saved"] += 1


def not_work() -> None:
    """The commit just made was bookkeeping (an Idempotency-Key claimed or freed), not the request's work."""
    run = _run.get()
    if run is not None:
        run["saved"] -= 1


def is_deadlock(exc) -> bool:
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == "40P01"


class DeadlockRetryMiddleware:
    """Pure ASGI and the innermost one: the routes' own errors reach it, and a second run is invisible
    to everything around it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not _PATHS.fullmatch(f"{scope['method']} {scope['path'].rstrip('/')}"):
            return await self.app(scope, receive, send)
        kept, size, answered = [], 0, False

        async def keep():
            nonlocal size
            msg = await receive()
            size += len(msg.get("body") or b"")
            if size <= MAX_BODY:
                kept.append(msg)
            return msg

        async def note_send(msg):
            nonlocal answered
            answered = True
            await send(msg)

        # The layers around this one read what the route writes on the scope and its state (who asks, may they
        # see costs), so both stay the same objects; a second run starts from what they held at first.
        state = scope.setdefault("state", {})
        first, first_state = dict(scope), dict(state)
        for n in range(1, TRIES + 1):
            again = list(kept) if n > 1 else []
            if n > 1:
                scope.clear()
                scope.update(first)
                state.clear()
                state.update(first_state)

            async def read(again=again):
                return again.pop(0) if again else await keep()

            token = _run.set({"saved": 0})
            try:
                return await self.app(scope, read, note_send)
            except DBAPIError as e:
                if not is_deadlock(e) or n == TRIES or answered or size > MAX_BODY or _run.get()["saved"]:
                    raise
                log.warning("deadlock on %s %s: run %d of %d", scope["method"], scope["path"], n + 1, TRIES)
            finally:
                _run.reset(token)
            await asyncio.sleep(random.uniform(0.02, 0.1) * n)
