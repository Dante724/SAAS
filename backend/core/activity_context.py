"""Where a change came from, for the activity log (backend/db/activity.py).

A pure-ASGI middleware (the same pattern as core/client_source.py) puts one small mutable
``RequestMeta`` into a context variable for the length of each /api/ request: the caller's IP and
user agent, the request id, and the SOURCE of the request, decided by its path:

    /api/v1, /api/v2            -> "api"      (an API key)
    /api/admin                  -> "admin"    (the Teckli console)
    /api/public, /api/portal..  -> "public"   (customers on public links)
    inbound provider webhooks   -> "webhook"  (WEBHOOK_PATHS)
    anything else under /api/   -> "staff"

The webhook checks (core/webhook_security) also mark the source themselves, belt and braces, and
the job runner wraps every job in ``system_context(name)``. Outside any request and any job (a
script, a test fixture) there is no meta at all, which the log records as source "system".

The holder is mutable on purpose: FastAPI runs dependencies and the endpoint in copies of the
request's context, so ``mark_source`` changes the shared object rather than re-setting the variable.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

SOURCES = ("staff", "api", "webhook", "system", "admin", "public")

# Inbound provider webhooks: they are authenticated by a signature or a per-shop token, never by
# a person. tests/test_activity_log.py checks every route of the app against this list.
WEBHOOK_PATHS = tuple(re.compile(p) for p in (
    r"^/api/billing/webhook$",
    r"^/api/payments/(stripe|square)/webhook(/[^/]+)?$",
    r"^/api/chats/webhook(/.*)?$",
    r"^/api/inbox/webhook(/.*)?$",
    r"^/api/comms/calls/webhook$",
    r"^/api/comms/twilio/(voice|status)$",
    r"^/api/telephony/aircall/webhook$",
))

_PREFIX_SOURCES = (
    ("/api/v1/", "api"), ("/api/v2/", "api"), ("/api/v1", "api"), ("/api/v2", "api"),
    ("/api/admin/", "admin"), ("/api/admin", "admin"),
    ("/api/public/", "public"), ("/api/portal/", "public"),
    ("/api/media/track/", "public"), ("/api/media/portal/", "public"),
)

UA_MAX = 300


@dataclass
class RequestMeta:
    ip: str | None = None
    user_agent: str | None = None
    path: str | None = None
    method: str | None = None
    source: str = "staff"
    source_detail: str | None = None


_meta: ContextVar[RequestMeta | None] = ContextVar("tekly_activity_meta", default=None)


def classify(path: str) -> str:
    """The source of a request, from its path alone."""
    p = path or ""
    for rx in WEBHOOK_PATHS:
        if rx.match(p):
            return "webhook"
    for prefix, source in _PREFIX_SOURCES:
        if p == prefix.rstrip("/") or p.startswith(prefix):
            return source
    return "staff"


def current_meta() -> RequestMeta | None:
    return _meta.get()


def mark_source(source: str, detail: str | None = None) -> None:
    """Override the source for the rest of this request (a webhook check knows it is a webhook,
    and which provider). Outside a request it starts a meta of its own."""
    if source not in SOURCES:
        raise ValueError(f"unknown activity source {source!r}")
    m = _meta.get()
    if m is None:
        _meta.set(RequestMeta(source=source, source_detail=detail))
        return
    m.source = source
    if detail:
        m.source_detail = detail[:60]


@contextmanager
def system_context(job_name: str):
    """Everything written inside is a system job's work, named after the job."""
    token = _meta.set(RequestMeta(source="system", source_detail=(job_name or "job")[:60]))
    try:
        yield
    finally:
        _meta.reset(token)


def _client_ip(scope) -> str | None:
    try:
        from starlette.requests import Request

        from backend.services.ratelimit import client_ip
        return client_ip(Request(scope))[:64]
    except Exception:  # noqa: BLE001 — an odd scope never breaks a request
        return None


class ActivityContextMiddleware:
    """Pure ASGI (not BaseHTTPMiddleware) so the context variable is set in the same context the
    endpoint runs in."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            return await self.app(scope, receive, send)
        ua = None
        for k, v in scope.get("headers") or []:
            if k == b"user-agent":
                ua = v.decode("latin-1")[:UA_MAX]
                break
        path = scope.get("path", "")
        token = _meta.set(RequestMeta(ip=_client_ip(scope), user_agent=ua, path=path[:200],
                                      method=scope.get("method"), source=classify(path)))
        try:
            await self.app(scope, receive, send)
        finally:
            _meta.reset(token)
