import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import backend.core.scheduled  # noqa: F401 — registers periodic jobs
from backend.config import settings
from backend.core.jobs import job_runner
from backend.core.logging import setup_logging
from backend.core.middleware import RequestContextMiddleware
from backend.db.database import init_db
from backend.routers import (
    admin,
    ai,
    analytics,
    apikeys,
    appointments,
    assets,
    auth,
    auto_print,
    automations,
    billing,
    bins,
    bulk_runs,
    bundles,
    cash,
    catalog,
    catalog_products,
    chats,
    checkin_public,
    checkins,
    checklists,
    clients,
    comms,
    comms_ai,
    compliance,
    conversions,
    currencies,
    custom_reports,
    directories,
    documents,
    engage,
    feed,
    feedback,
    finance,
    forms,
    home,
    imports,
    inbox,
    industry,
    insights,
    integrations_credentials,
    integrations_email,
    integrations_qbo,
    integrations_xero,
    inventory,
    leads,
    lookups,
    marketing,
    media,
    memberships,
    mfa,
    mobile_messages,
    notifications,
    order_items,
    orders,
    payments,
    payroll,
    pilot,
    platform,
    prefs,
    pricing,
    printing,
    public,
    push,
    rbac,
    recommendations,
    regions,
    reports,
    resources,
    returns,
    sales,
    scan,
    schedules,
    sense,
    serials,
    settings_finance,
    sso,
    staff,
    statuses,
    stock_docs,
    suppliers,
    tags,
    tasks,
    tech,
    telephony,
    terminals,
    timeclock,
    transfers,
    v1,
    v2,
    warehouses,
    webhooks,
)

setup_logging()
from backend.core.error_tracking import init_error_tracking  # noqa: E402

init_error_tracking()
log = logging.getLogger("tekly")

ROUTERS = [
    auth, billing, orders, clients, inventory, finance, staff, reports, feed, forms,
    notifications, public, catalog, assets, cash, statuses, feedback, documents,
    bins, payroll, leads, pricing, sales, sense, returns, transfers, bundles, appointments,
    chats, resources, timeclock, webhooks, payments, apikeys, v1,
    integrations_qbo, ai, catalog_products, tech, push, checklists, lookups, engage, settings_finance, rbac, directories, analytics, media, compliance, platform, mfa, sso, comms, integrations_xero, integrations_email, integrations_credentials, industry, schedules, conversions, warehouses, tasks, stock_docs, suppliers, printing, inbox, comms_ai, automations, insights, recommendations, order_items, prefs, admin, currencies, tags, telephony, custom_reports, regions, scan, serials,
    terminals, auto_print, v2, imports, mobile_messages, pilot, memberships, checkin_public, checkins,
    bulk_runs, marketing, home,
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting Teckli (env=%s)", settings.ENVIRONMENT)
    if settings.is_deployed and not _have_react:
        raise RuntimeError(f"React build missing ({_react_index}). Build frontend-react before starting "
                           "in production/staging (the Dockerfile does this).")
    await init_db()
    from backend.services.media import warn_if_unconfigured
    warn_if_unconfigured()   # PERF-22: a deployed server with no object storage refuses uploads
    # Build 144ce: ensure a bootstrap platform admin exists for the /admin portal.
    try:
        from backend.db.database import AsyncSessionLocal
        from backend.services.admin_access import ensure_builtin_roles
        from backend.services.platform_auth import ensure_seed_admin
        async with AsyncSessionLocal() as _s:
            await ensure_seed_admin(_s)
            await ensure_builtin_roles(_s)   # Owner, Sales and account management, Sales, ...
            await _s.commit()
    except Exception:  # noqa: BLE001 — never block startup on this
        log.exception("platform admin seed skipped")
    if settings.SEED_DEMO:
        if settings.is_deployed:
            log.warning("SEED_DEMO is enabled in production — refusing to seed demo data.")
        else:
            from scripts.seed import seed_demo_data
            await seed_demo_data()
    await job_runner.start()
    try:
        yield
    finally:
        await job_runner.stop()
        # Web pushes for work committed just before shutdown are still sending (re-review N4).
        try:
            from backend.services import push as _push
            await asyncio.wait_for(_push.wait_pending(), timeout=15)
        except Exception:  # noqa: BLE001 — a push is best-effort; never block a deploy on one
            log.warning("pushes still pending at shutdown were not all sent")
        log.info("Teckli shut down cleanly")


# Build 144cq: hide the interactive API docs / schema in production.
_docs_kwargs = {} if not settings.is_deployed else {
    "docs_url": None, "redoc_url": None, "openapi_url": None,
}
from backend.core.finite_numbers import (  # noqa: E402
    NonFiniteJsonMiddleware,
    too_large_number_handler,
)
from backend.core.utc_instants import ApiJSONResponse  # noqa: E402

app = FastAPI(
    title="Teckli API",
    description="Orderry-style repair shop management",
    version="0.1.0",
    lifespan=lifespan,
    # B9: a stored NaN goes out as null, not a 500. B6: instants go out with a "Z".
    default_response_class=ApiJSONResponse,
    **_docs_kwargs,
)

# Innermost: cost/margin fields leave the server only for roles allowed to see them.
from backend.core.cost_redaction import CostRedactionMiddleware  # noqa: E402
from backend.services.org_creds import CredentialsUnreadable  # noqa: E402


@app.exception_handler(CredentialsUnreadable)
async def _unreadable_creds(_request, exc: CredentialsUnreadable):
    # Audit M10: a shop's saved keys that can't be decrypted are refused everywhere (never swapped
    # for the operator's); paths that don't handle it say what to do instead of a 500.
    return JSONResponse(status_code=409, content={"detail": str(exc)})


from backend.services.track_links import TrackLinkExpired  # noqa: E402


@app.exception_handler(TrackLinkExpired)
async def _track_link_expired(_request, exc: TrackLinkExpired):
    # Owner decision 8: an expired tracking link (any route keyed by it) gets one recognisable
    # answer the track page renders as "this link has expired, contact the shop".
    return JSONResponse(status_code=410, headers=exc.headers,
                        content={"detail": exc.detail, "expired": True, "shop": exc.shop})


from backend.services import images as _images  # noqa: E402,F401 — installs the Pillow decode cap (PR A)
from backend.services.org_live import PublicOff  # noqa: E402


@app.exception_handler(PublicOff)
async def _public_off(_request, exc: PublicOff):
    # Owner call F5 (PR F): an admin-suspended shop's track page and portal get one recognisable
    # answer the pages render as "this shop isn't taking requests online, contact them".
    return JSONResponse(status_code=403, headers=exc.headers,
                        content={"detail": exc.detail, "off": True, "shop": exc.shop})


from backend.services.media import MediaStoreUnavailable, MediaTooLarge  # noqa: E402


@app.exception_handler(MediaTooLarge)
async def _media_too_large(_request, exc: MediaTooLarge):
    # PERF-22: every upload path, however it reaches media.store(), answers an over-limit file alike.
    return JSONResponse(status_code=413, content={"detail": str(exc)})


@app.exception_handler(MediaStoreUnavailable)
async def _media_store_unavailable(_request, exc: MediaStoreUnavailable):
    # PERF-22: deployed with no object storage. Fail closed; never keep the bytes in the database.
    return JSONResponse(status_code=503, content={"detail": str(exc)})


from backend.core.deadlock_retry import DeadlockRetryMiddleware  # noqa: E402

app.add_middleware(DeadlockRetryMiddleware)      # first added = innermost: it sees the routes' own errors
app.add_middleware(CostRedactionMiddleware)
# Which app (Tekly Go or the web) made the request; write sites read it via column defaults.
from backend.core.client_source import ClientSourceMiddleware  # noqa: E402

app.add_middleware(ClientSourceMiddleware)
# Where a change came from (staff, API key, webhook, public link, console), its IP and user agent:
# the activity log (backend/db/activity.py) reads it for every row it writes.
from backend.core.activity_context import ActivityContextMiddleware  # noqa: E402

app.add_middleware(ActivityContextMiddleware)
app.add_middleware(RequestContextMiddleware)
from backend.core.observability import (  # noqa: E402
    MetricsMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    is_public_api_path,
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(MetricsMiddleware)
app.add_middleware(RateLimitMiddleware, window_s=60)  # limits: settings.RATE_LIMIT_*_PER_MIN
from decimal import InvalidOperation  # noqa: E402

# Inside the size cap: a JSON body with a bare NaN / Infinity token is refused (B9).
app.add_middleware(NonFiniteJsonMiddleware)
from backend.core.bad_input import NulByteMiddleware  # noqa: E402

# QA-2: a NUL character in the query, path or a JSON string is a 422, not a Postgres 500.
app.add_middleware(NulByteMiddleware)
app.add_exception_handler(InvalidOperation, too_large_number_handler)   # 1e307 can't round to cents
from backend.core.body_limit import BodySizeLimitMiddleware

# Inside CORS so a 413 still carries CORS headers and the browser can show the message.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.MAX_REQUEST_BYTES)
class _CorsExceptPublicApi(CORSMiddleware):
    """CORS for the app's own browser screens only. /api/v1 is called server to server with a
    secret key, so browsers on other sites get no CORS grant for it (A11): a key pasted into a
    web page can't be used from there, and preflights get no allow headers."""
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            if is_public_api_path(scope.get("path", "")):
                return await self.app(scope, receive, send)
        return await super().__call__(scope, receive, send)


from backend.core.observability import PublicApiTransportMiddleware  # noqa: E402

# Deployed: /api/v1 and /api/v2 over plain HTTP are refused with 403 (A11).
app.add_middleware(PublicApiTransportMiddleware)
app.add_middleware(
    _CorsExceptPublicApi,
    allow_origins=settings.cors_origin_list,
    # Credentials cannot be combined with a wildcard origin (CORS spec); only
    # enable them for an explicit allowlist.
    allow_credentials="*" not in settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

from backend.core.db_errors import install_db_error_handlers  # noqa: E402

# ii144a: unique clash → 409. N3 / QA-1: a value a column can't hold → 422, decided by SQLSTATE on
# any DBAPIError (asyncpg doesn't raise DataError). P2-2: CHECK violation → 422. QA-3: OverflowError → 422.
install_db_error_handlers(app)

for r in ROUTERS:
    app.include_router(r.router)
app.include_router(sales.st_router)
app.include_router(industry.scan_router)
from backend.routers import credit_notes  # noqa: E402 — opb: credit notes

app.include_router(credit_notes.router)
from backend.routers import devices  # noqa: E402 — signed-in devices and the per-login device limit

app.include_router(devices.router)
from backend.routers import approvals  # noqa: E402 — PR C1: a manager's PIN approval at the till

app.include_router(approvals.router)
from backend.routers import stepup  # noqa: E402 — PR E: "confirm it's you" before whole-shop exports

app.include_router(stepup.router)
from backend.routers import part_arrivals  # noqa: E402 — P3-05: "Your part has arrived" on the job

app.include_router(part_arrivals.router)
from backend.routers import task_templates  # noqa: E402

app.include_router(task_templates.router)
from backend.routers import delivery_addresses  # noqa: E402

app.include_router(delivery_addresses.router)


@app.get("/health", include_in_schema=False)
@app.get("/api/health", tags=["meta"])
async def health():
    """Liveness: the process is up and serving. Never touches the database, so a DB blip doesn't
    make the container HEALTHCHECK restart every replica at once. Readiness (database reachable)
    is /api/readyz: point load balancers that should stop routing on DB loss there."""
    return {"status": "ok"}   # no environment name: it helps an attacker


# ── Frontend (SPA) ──
frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
app.mount("/static", StaticFiles(directory=os.path.join(frontend_dir, "static")), name="static")

# ── React redesign (guarded root cutover) ──
# The React app is served at "/" and at every page route below, sign-in included
# (/login, /signup, /reset-password, /verify-email, /accept-invite). Assets are served
# from the built dist folder at /assets/*. What still comes from the vanilla-JS
# frontend/ folder: the technician phone app (/tech, sw.js, offline.html), the platform
# operator console (/admin), the customer portal (/portal/<token>) and the test
# payment page (/pay/<id>).
react_dir = os.path.join(os.path.dirname(__file__), "frontend-react", "dist")
_react_index = os.path.join(react_dir, "index.html")
_have_react = os.path.isfile(_react_index)
class _HashedAssets(StaticFiles):
    """Vite file names carry a content hash, so they can be cached for a year without ever going
    stale; a new build references new names."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code in (200, 304):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


if os.path.isdir(os.path.join(react_dir, "assets")):
    app.mount("/assets", _HashedAssets(directory=os.path.join(react_dir, "assets")), name="react-assets")


_NOT_BUILT = ("<!doctype html><meta charset=utf-8><title>Teckli</title>"
              "<body style='font-family:system-ui;padding:40px'><h2>The web app isn't built</h2>"
              "<p>Run <code>cd frontend-react &amp;&amp; npm ci &amp;&amp; npm run build</code>, then restart. "
              "Sign-in is still available at <a href='/login'>/login</a>.</p></body>")


def _serve_react():
    # The old fallback served the legacy shell, whose hashed bundle no longer exists — a blank
    # page. Say what's wrong instead (deployed environments refuse to boot without the build).
    if _have_react:
        # The shell names the current hashed bundles. Without a cache policy browsers reused a
        # stale copy heuristically, so after a deploy people kept running the previous release.
        return FileResponse(_react_index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse(_NOT_BUILT, status_code=503)


@app.get("/", include_in_schema=False)
async def serve_frontend():
    return _serve_react()


# All auth pages are now React (served from the redesign bundle; main.tsx detects
# the path and renders the matching <Login/> / <Signup/> / <ResetPassword/> /
# <VerifyEmail/> / <AcceptInvite/>). The legacy vanilla-JS auth shell is retired.
@app.get("/login", include_in_schema=False)
@app.get("/signup", include_in_schema=False)
@app.get("/reset-password", include_in_schema=False)
@app.get("/verify-email", include_in_schema=False)
@app.get("/accept-invite", include_in_schema=False)
async def serve_auth_pages():
    return _serve_react()


# Back-compat: the old preview path now just points at the redesign at root.
@app.get("/app2", include_in_schema=False)
@app.get("/app2/{path:path}", include_in_schema=False)
async def serve_react_legacy_path(path: str = ""):
    return _serve_react()


@app.get("/track", include_in_schema=False)
async def serve_track_lookup():
    # Bare /track → React lookup page (order number + phone → the tracking link).
    return _serve_react()


@app.get("/track/{token}", include_in_schema=False)
async def serve_track(token: str):
    # Public tracking / estimate / e-sign is now a React page (served from the
    # redesign bundle; it detects "/track/" and renders <PublicTrack/>).
    return _serve_react()


@app.get("/admin", include_in_schema=False)
async def serve_admin():
    # Tekly's own back office (separate login, outside any shop): a React page built from
    # frontend-react/admin.html. It has no inline script, so it gets the app's strict CSP.
    page = os.path.join(react_dir, "admin.html")
    if os.path.isfile(page):
        return FileResponse(page, headers={"Cache-Control": "no-cache"})
    return HTMLResponse(_NOT_BUILT, status_code=503)


@app.get("/c/{token}", include_in_schema=False)
@app.get("/c/s/{token}", include_in_schema=False)
async def serve_checkin(token: str):
    # Self check-in page and the customer's status page (main.tsx detects "/c/").
    return _serve_react()


@app.get("/book/{slug}", include_in_schema=False)
async def serve_book(slug: str):
    # Appointment 2.0 — React page (main.tsx detects "/book/" and renders <PublicAppointment/>).
    return _serve_react()


# ── Tekly Go (phone app, a second page of the React build) ──
# Served at /go/. Its service worker lives at /go/sw.js and controls only /go/, so it never
# touches the web app or the /tech worker's root scope.
_go_dir = os.path.join(react_dir, "go")
_go_index = os.path.join(_go_dir, "index.html")


@app.get("/go", include_in_schema=False)
async def serve_go_root():
    return RedirectResponse("/go/", status_code=307)


@app.get("/go/sw.js", include_in_schema=False)
async def serve_go_sw():
    if not os.path.isfile(os.path.join(_go_dir, "sw.js")):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return FileResponse(os.path.join(_go_dir, "sw.js"), media_type="text/javascript",
                        headers={"Service-Worker-Allowed": "/go/", "Cache-Control": "no-cache"})


@app.get("/go/manifest.webmanifest", include_in_schema=False)
async def serve_go_manifest():
    if not os.path.isfile(os.path.join(_go_dir, "manifest.webmanifest")):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return FileResponse(os.path.join(_go_dir, "manifest.webmanifest"), media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})


@app.get("/go/{path:path}", include_in_schema=False)
async def serve_go(path: str = ""):
    # Every Go route (/go/today, /go/job/<id>, /go/scan …) is the same shell; the router picks the screen.
    if os.path.isfile(_go_index):
        return FileResponse(_go_index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse(_NOT_BUILT, status_code=503)


# ── Technician PWA ──
@app.get("/tech", include_in_schema=False)
async def serve_tech():
    return FileResponse(os.path.join(frontend_dir, "tech.html"))


@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    # The app domain is private (staff screens, tokenised customer links); the marketing site has
    # its own robots.txt and sitemap.
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@app.get("/sw.js", include_in_schema=False)
async def serve_sw():
    # Root-scoped service worker (controls "/"). No-cache so updates ship promptly.
    return FileResponse(
        os.path.join(frontend_dir, "sw.js"),
        media_type="text/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/manifest.webmanifest", include_in_schema=False)
async def serve_manifest():
    return FileResponse(
        os.path.join(frontend_dir, "manifest.webmanifest"),
        media_type="application/manifest+json",
    )


@app.get("/pay/{intent_id}", include_in_schema=False)
async def serve_pay(intent_id: str):
    return FileResponse(os.path.join(frontend_dir, "pay.html"))


@app.get("/offline.html", include_in_schema=False)
async def serve_offline():
    return FileResponse(os.path.join(frontend_dir, "offline.html"))


@app.get("/portal/{token}", include_in_schema=False)
async def serve_portal(token: str):
    # Customer portal (all of a customer's jobs) — React page (main.tsx detects "/portal/"
    # and renders <PublicPortal/>).
    return _serve_react()


def _contained_file(base_dir: str, rel: str):
    """Return the real path of `rel` under `base_dir` if it is an existing file *inside*
    base_dir, else None. Guards the SPA fallback against path traversal: `..` segments,
    percent-encoded slashes (decoded by the server before routing), absolute paths (which
    os.path.join would otherwise let replace the base) and symlinks pointing outside."""
    if not rel or "\x00" in rel or "\\" in rel:
        return None
    try:
        base = os.path.realpath(base_dir)
        cand = os.path.realpath(os.path.join(base, rel))
        if os.path.commonpath([base, cand]) != base or not os.path.isfile(cand):
            return None
    except (ValueError, OSError):
        return None
    return cand


@app.get("/{path:path}", include_in_schema=False)
async def serve_spa(path: str):
    # Never let the SPA fallback answer for API/asset namespaces — return a real 404.
    if path.startswith(("api/", "static/", "assets/")):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    # Serve a real built React file (favicon, vite.svg, etc.) if present.
    if path and _have_react:
        rcand = _contained_file(react_dir, path)
        if rcand:
            return FileResponse(rcand)
    # Then any real legacy file (public assets), else the React SPA shell so
    # client-side routes resolve on hard refresh. Traversal attempts fall through to
    # the shell, exactly like any other unknown path.
    candidate = _contained_file(frontend_dir, path)
    if candidate:
        return FileResponse(candidate)
    return _serve_react()
