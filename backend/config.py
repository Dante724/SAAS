"""Centralised application configuration.

All runtime configuration is sourced from environment variables (or a local
.env file in development). Secrets never live in code. In production the app
refuses to boot with an unset/placeholder SECRET_KEY (fail-closed).
"""


from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_SECRETS = {
    "",
    "dev-secret-key-change-in-production",
    "change-this-to-a-long-random-string-at-least-32-chars",
}


# FORWARDED_ALLOW_IPS values that trust no real proxy (uvicorn's default is 127.0.0.1).
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _valid_fernet_keys(raw: str) -> bool:
    keys = [k.strip() for k in (raw or "").split(",") if k.strip()]
    if not keys:
        return False
    try:
        from cryptography.fernet import Fernet
        for k in keys:
            Fernet(k.encode())
    except Exception:
        return False
    return True


def _is_temp_dir(path: str) -> bool:
    """True for /tmp, /var/tmp and the OS temp dir (and anything under them), symlinks resolved."""
    import os
    import tempfile
    real = os.path.realpath(path or "")
    roots = {os.path.realpath(p) for p in ("/tmp", "/var/tmp", tempfile.gettempdir())}
    return any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots)


class Settings(BaseSettings):
    # hide_input_in_errors: a refused config must never echo its input (SECRET_KEY and the other
    # keys) into the startup error or logs; the messages below say what to fix.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # -- Core --
    APP_NAME: str = "Teckli"
    # development|staging|production|test. Unset means production: only an explicit development
    # or test relaxes the fail-closed checks (default SECRET_KEY, CORS '*', simulated payments).
    ENVIRONMENT: str = "production"
    SECRET_KEY: str = "dev-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    DATABASE_URL: str = "sqlite+aiosqlite:///./repairos.db"
    # Postgres pool + guards (per worker process: pool_size + max_overflow connections at most,
    # so workers x that must stay under the server's max_connections).
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT_S: int = 10                # wait this long for a free connection, then error (not hang)
    DB_POOL_RECYCLE_S: int = 1800
    SLOW_QUERY_MS: int = 500                   # log a WARNING (and count it in /metrics) for statements slower than this; 0 = off
    DB_STATEMENT_TIMEOUT_MS: int = 15000       # Postgres cancels any single statement running longer; 0 = off
    DB_IDLE_IN_TX_TIMEOUT_MS: int = 60000      # ends a session left idle inside a transaction; 0 = off
    # Read-side shop isolation (db/tenancy.py): enforce | report (log other-shop reads, filter none) | off
    TENANT_READ_GUARD: str = "enforce"

    # -- Operational toggles --
    SEED_DEMO: bool = False                    # seed demo data on startup (dev only)
    RUN_MIGRATIONS_ON_STARTUP: bool = False    # dev convenience; prod uses `alembic upgrade head`
    CORS_ORIGINS: str = "*"                     # csv allowlist; "*" disallowed in production
    LOG_LEVEL: str = "INFO"
    REDIS_URL: str = ""                        # set -> shared rate-limit store across instances (else in-process)
    # How many reverse proxies (load balancer, CDN…) sit in front of the app. 0 = clients connect
    # directly, so X-Forwarded-For is ignored (a client could write anything there). N = trust the
    # address appended by the N-th proxy from the right. Alternatively run uvicorn with
    # --proxy-headers --forwarded-allow-ips=<proxy ip> and leave this at 0.
    TRUSTED_PROXY_HOPS: int = 0
    # Deployed, the app refuses to boot until proxy trust is configured (TRUSTED_PROXY_HOPS >= 1,
    # or FORWARDED_ALLOW_IPS set to the load balancer's address): otherwise every anonymous user
    # behind the balancer shares one rate-limit bucket. Set this true only when nothing sits in
    # front of the app and clients connect straight to uvicorn.
    NO_REVERSE_PROXY: bool = False
    # Deployed, the app refuses to boot without REDIS_URL: with several workers or replicas,
    # in-process counters let each one allow the full limit. Set this true only to promise one
    # worker on one instance (the beta setup); WEB_CONCURRENCY > 1 is still refused.
    SINGLE_WORKER: bool = False
    # Global request ceilings per minute (core.observability.RateLimitMiddleware). Static files are
    # never counted. Signed-in requests count per user; anonymous ones per client IP.
    RATE_LIMIT_USER_PER_MIN: int = 600
    RATE_LIMIT_IP_PER_MIN: int = 600
    LOG_JSON: bool = False                      # structured JSON logs (recommended in prod)

    # -- Notification providers (absent keys -> simulated/logged) --
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_TLS: bool = True
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_FROM: str = ""
    TWILIO_WHATSAPP_FROM: str = ""
    # Texts (SMS/WhatsApp) one shop may send per day through the OPERATOR's Twilio account above,
    # i.e. while it has no Twilio keys of its own. Stops a free sign-up running toll fraud / SMS
    # pumping on the shared number; a shop on its own Twilio account is never capped. Trial shops
    # get the lower cap (every status other than "active" counts as trial). The day is the shop's own
    # calendar day; the count is kept in the database (operator_text_usage), so it holds across
    # workers and restarts. Enforced in services/notifications.TwilioAdapter. 0 refuses every text
    # on the shared account.
    OPERATOR_SMS_DAILY_CAP: int = 200
    OPERATOR_SMS_DAILY_CAP_TRIAL: int = 50
    # Percent of that daily cap kept back for transactional texts (job status updates, reminders,
    # messages about a job): campaigns, chats, birthday and win-back texts stop at cap - reserve,
    # so a blast can't use up the texts a shop's customers are waiting for.
    OPERATOR_SMS_RESERVE_PCT: int = 20
    # D1: a shop's live Twilio voice credentials are refused unless this is true AND
    # ENVIRONMENT=production. Test credentials (magic numbers, nothing dials) always work.
    ALLOW_LIVE_TELEPHONY: bool = False
    # WS-C: the Aircall adapter stays off (webhook 404s, settings refuse) until the owner has an
    # Aircall account and turns this on.
    AIRCALL_ENABLED: bool = False

    # -- Meta messaging (Messenger / Instagram / WhatsApp Cloud) — absent -> simulated --
    # One webhook verify token for all Meta channels; per-channel access tokens.
    META_VERIFY_TOKEN: str = ""          # echoed back on webhook subscription (GET hub.challenge)
    META_APP_SECRET: str = ""            # verifies X-Hub-Signature-256 on Meta webhooks
    META_PAGE_TOKEN: str = ""            # Facebook Page — Messenger send
    META_IG_TOKEN: str = ""             # Instagram — Direct send (falls back to page token)
    WHATSAPP_TOKEN: str = ""            # WhatsApp Cloud API access token
    WHATSAPP_PHONE_ID: str = ""         # WhatsApp Cloud phone-number id

    # -- Payments (Stripe) — absent keys -> simulated gateway --
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    # Where Stripe Checkout returns the customer. Empty (default) = back to their own pay page,
    # /pay/{intent_id} on PUBLIC_BASE_URL, which re-checks with the provider and shows "paid".
    STRIPE_SUCCESS_URL: str = ""
    STRIPE_CANCEL_URL: str = ""

    # -- Tekly subscription billing: Tekly's OWN Stripe account, which bills shops for Tekly.
    # Separate from STRIPE_SECRET_KEY above and from each shop's own keys (org_creds), which
    # take payments from the shop's customers. Required in production; test-mode keys only on
    # staging. One USD price list worldwide (yearly = 10 x monthly); Shop and Pro are graduated tiered
    # prices per location. See .env.example for what to create in Stripe.
    STRIPE_BILLING_SECRET_KEY: str = ""
    STRIPE_BILLING_WEBHOOK_SECRET: str = ""
    STRIPE_BILLING_PRICE_SOLO_MONTH: str = ""
    STRIPE_BILLING_PRICE_SOLO_YEAR: str = ""
    STRIPE_BILLING_PRICE_SHOP_MONTH: str = ""
    STRIPE_BILLING_PRICE_SHOP_YEAR: str = ""
    STRIPE_BILLING_PRICE_PRO_MONTH: str = ""
    STRIPE_BILLING_PRICE_PRO_YEAR: str = ""
    # Extra team members on Shop (beyond 4) and Pro (beyond 8): one $6 per-seat price for both.
    STRIPE_BILLING_PRICE_SHOP_SEAT_MONTH: str = ""
    STRIPE_BILLING_PRICE_SHOP_SEAT_YEAR: str = ""

    # -- Square (absent -> not selectable; per-org provider chooses at runtime) --
    SQUARE_ACCESS_TOKEN: str = ""
    SQUARE_LOCATION_ID: str = ""
    SQUARE_ENV: str = "sandbox"                # sandbox | production
    SQUARE_WEBHOOK_SIGNATURE_KEY: str = ""

    # -- Card readers (Stripe Terminal / Square Terminal) --
    # Off until a shop can actually connect a reader: every /api/payments/terminal/* route answers
    # 404 and the app hides every reader entry point (/auth/me card_readers). The tables, past
    # charges and the provider webhooks stay, so switching it on brings the feature back as it was.
    CARD_READERS_ENABLED: bool = False

    # -- API keys act as their creator (security fix wave PR B, owner call B1) --
    # Empty (the default): a key request the creator's role doesn't allow is refused (403). An ISO
    # date ("2026-12-01"): until that day such a request still works, carries a Warning header and
    # writes an apikey.would_refuse activity row; from that day it is refused. Set it only when
    # backend/scripts/apikey_role_report.py, run on a production copy, finds affected keys.
    KEY_ROLE_CAP_ENFORCE_AFTER: str = ""

    # -- Live-money guardrail (F4) --
    # Live keys (Stripe sk_live_/rk_live_, Square production) are refused unless this is true AND
    # ENVIRONMENT=production. Everywhere else only test/sandbox credentials can move money.
    ALLOW_LIVE_PAYMENTS: bool = False

    # -- SumUp --
    SUMUP_API_KEY: str = ""
    SUMUP_MERCHANT_CODE: str = ""

    # -- QuickBooks Online --
    QBO_CLIENT_ID: str = ""
    QBO_CLIENT_SECRET: str = ""
    QBO_REDIRECT_URI: str = ""                 # empty = {PUBLIC_BASE_URL}/api/integrations/qbo/callback
    QBO_ENVIRONMENT: str = "sandbox"

    # -- AI (Anthropic) — absent key -> deterministic stub --
    ANTHROPIC_API_KEY: str = ""
    AI_MODEL: str = "claude-sonnet-4-6"

    # -- Where users reach Tekly support (Help & support menu, "contact support" errors) --
    SUPPORT_EMAIL: str = "hello@tekly.app"
    SUPPORT_URL: str = ""              # help centre / contact page; empty = mailto SUPPORT_EMAIL

    # Owner decision 7: days of normal service after a shop's term end (sub_end) before it is held
    # like a suspended shop (services/org_live). The owner sees a "renew" banner meanwhile.
    SUB_LAPSE_GRACE_DAYS: int = 7

    HOME_DASHBOARD_CACHE_S: int = 30   # PERF-07: Home's shop-wide figures, per shop + branch (0 = off)

    # ── B3: media storage ─────────────────────────────────────────────────
    MEDIA_BACKEND: str = "db"          # db | local | s3  (db = legacy inline; local/s3 = offloaded)
    # PERF-22 (owner decision 4): one limit per file, on every upload path; the frontend shows the
    # same number (frontend-react/src/lib/media.ts MEDIA_MAX_MB, a test keeps them equal). There is
    # no per-shop total cap; MEDIA_ALERT_BYTES only tells the platform admins.
    MEDIA_MAX_BYTES: int = 10 * 1024 * 1024
    MEDIA_IMAGE_MAX_EDGE: int = 2000     # photos are shrunk to this long side on upload (0 = off)
    MEDIA_IMAGE_QUALITY: int = 80        # JPEG/WebP quality of a shrunk photo
    MEDIA_ALERT_BYTES: int = 25 * 1024 ** 3   # a shop past this much stored media alerts /admin once
    # Security fix wave PR A (owner decision 4): one decode cap for every untrusted image, and a
    # small, plain PNG for a customer's drawn signature. Real pads export ~10-90 KB, well under.
    IMAGE_MAX_PIXELS: int = 25_000_000      # Pillow refuses to decode more (decompression bombs)
    IMAGE_DECODE_CONCURRENCY: int = 2       # image decodes at once per process (CPU + memory bound)
    SIGNATURE_MAX_BYTES: int = 200_000      # public pads (track, portal, check-in); PNG only
    SIGNATURE_MAX_W: int = 4096
    SIGNATURE_MAX_H: int = 2048
    SIGNATURE_MAX_PIXELS: int = 4_000_000
    DOC_RENDER_MAX_BYTES: int = 5_000_000   # a document's {{component: …}} blocks expand to at most this
    # B-08: template rendering is CPU-bound regex work on shop-supplied HTML. A 60 KB body froze
    # the (single) event loop ~2.7 s; the old 2 M cap meant one print preview could freeze every
    # shop for ~45 min. A real printable template (even with an inline logo) is a few hundred KB at
    # most, so cap the body far tighter, run every render off the event loop in a small dedicated
    # pool, and put a hard wall-clock bound on each render. See backend/routers/documents.py.
    TEMPLATE_BODY_MAX_CHARS: int = 512_000
    DOC_RENDER_TIMEOUT_S: float = 5.0       # hard wall-clock bound on one document render
    DOC_RENDER_WORKERS: int = 4             # dedicated render threads (never the shared default pool)
    # Whole request body cap (base64 of a 10 MB upload is ~13.4 MB of JSON). 0 disables.
    MAX_REQUEST_BYTES: int = 16 * 1024 * 1024
    MEDIA_LOCAL_DIR: str = "/tmp/repairos-media"
    MEDIA_S3_BUCKET: str = ""
    MEDIA_S3_REGION: str = ""
    MEDIA_S3_PREFIX: str = "media/"

    # ── A6: email OAuth connectors (gated — inert until set) ───────────────
    GMAIL_CLIENT_ID: str = ""
    GMAIL_CLIENT_SECRET: str = ""
    OUTLOOK_CLIENT_ID: str = ""
    OUTLOOK_CLIENT_SECRET: str = ""
    EMAIL_OAUTH_REDIRECT: str = ""             # empty = {PUBLIC_BASE_URL}/api/integrations/email/callback

    # ── Token encryption at rest (OAuth access/refresh tokens) ─────────────
    # A urlsafe-base64 Fernet key. Unset (dev/tests) → tokens stored as-is;
    # decryption tolerates plaintext so rows survive turning encryption on/off.
    TOKEN_ENCRYPTION_KEY: str = ""

    # Owner decision 8: a customer tracking link (/track/{token}) stops working this many days
    # after its job is closed (services/track_links). One platform default, no per-shop setting.
    TRACK_LINK_DAYS: int = 90
    # Security wave PR F (audit public.md F3/F5; owner calls F1-F3). All defaulted, no new secrets.
    # Texts a shop's public pages (check-in confirmations) may trigger per shop per day, whichever
    # account sends them. Over it the check-in still works and shows its link on screen.
    PUBLIC_SMS_DAILY_CAP: int = 200
    # An UNPAIRED kiosk tablet: new phone numbers one IP may check in at a point (owner, approving
    # #262: 30 per 10 minutes, 200 a day). A paired one (staff opened the kiosk page on it while
    # signed in) has no per-IP cap, as before.
    KIOSK_UNPAIRED_PHONES_PER_10MIN: int = 30
    KIOSK_UNPAIRED_PHONES_PER_DAY: int = 200
    # How long a "Connect" press (Gmail, Outlook, QuickBooks OAuth) stays usable.
    OAUTH_STATE_TTL_MIN: int = 10

    # -- Web Push (VAPID) — absent keys -> notifications stored, push simulated --
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    XERO_CLIENT_ID: str = ""
    XERO_CLIENT_SECRET: str = ""
    VAPID_CLAIMS_EMAIL: str = ""               # empty = SMTP_FROM

    # -- Identifier lookups (VIN is free via NHTSA; IMEI TAC needs a provider) --
    VIN_LOOKUP_LIVE: bool = True          # attempt NHTSA vPIC enrichment (keyless, best-effort)
    IMEI_LOOKUP_API_KEY: str = ""         # absent -> structural validation only

    # -- Error tracking (Sentry protocol). Empty DSN = off. --
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    RELEASE: str = ""                       # e.g. the git SHA, set by the deploy

    # -- Prometheus scrape token for /metrics (required to expose it when deployed) --
    METRICS_TOKEN: str = ""

    # -- Auth refresh --
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 43200   # 30 days

    # -- Public base URL for shareable links (payment pages, portals). Empty -> relative. --
    PUBLIC_BASE_URL: str = ""
    # -- Tekly Sense: platform-wide stop for every shop's automatic customer messages. --
    SENSE_AGENTS_DISABLED: bool = False

    # -- Build 144ce: bootstrap platform-admin account for the /admin portal. --
    PLATFORM_ADMIN_EMAIL: str = ""
    PLATFORM_ADMIN_PASSWORD: str = ""
    # Signs /admin session tokens. Unset: derived from SECRET_KEY with a separate label, so a
    # shop token can never verify as an admin token (and vice versa). Set its own value in production.
    PLATFORM_SECRET_KEY: str = ""
    # Owner decision 9: an offboarded shop can be hard-purged from /admin this many days after
    # offboarding, never sooner. Clamped to 30..90 (below 30 counts as 30, above 90 as 90) by
    # services/shop_purge.purge_after_days. Nothing purges on a schedule.
    SHOP_PURGE_AFTER_DAYS: int = 30

    # -- Derived helpers --
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    @property
    def is_deployed(self) -> bool:
        """Production *and* staging: anything reachable by real users gets the fail-closed
        config checks and hardening (no demo seed, no simulated payments, no default admin,
        no runtime DDL, hidden API docs). Only development and test are relaxed."""
        return self.ENVIRONMENT.lower() in ("production", "staging")

    @property
    def public_base(self) -> str:
        """PUBLIC_BASE_URL without a trailing slash; local dev falls back to the dev server."""
        return (self.PUBLIC_BASE_URL or "http://localhost:8000").rstrip("/")

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    @property
    def billing_prices(self) -> dict[tuple[str, str], str]:
        """(plan, period) -> Stripe price id, for the prices that are set."""
        raw = {(plan, period): getattr(self, f"STRIPE_BILLING_PRICE_{plan.upper()}_{period.upper()}")
               for plan in ("solo", "shop", "pro") for period in ("month", "year")}
        return {k: v.strip() for k, v in raw.items() if v and v.strip()}

    @property
    def billing_seat_prices(self) -> dict[str, str]:
        """period -> Stripe price id for extra team members (Shop and Pro), for the ones that are set."""
        raw = {"month": self.STRIPE_BILLING_PRICE_SHOP_SEAT_MONTH, "year": self.STRIPE_BILLING_PRICE_SHOP_SEAT_YEAR}
        return {k: v.strip() for k, v in raw.items() if v and v.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @field_validator("ENVIRONMENT")
    @classmethod
    def _env_known(cls, v: str) -> str:
        if v.lower() not in {"development", "staging", "production", "test"}:
            raise ValueError("ENVIRONMENT must be development|staging|production|test")
        return v

    @model_validator(mode="after")
    def _derive_urls(self) -> "Settings":
        """OAuth callbacks follow PUBLIC_BASE_URL unless set explicitly (they used to default to
        the old app.repairos.dev domain and localhost)."""
        if not self.QBO_REDIRECT_URI:
            self.QBO_REDIRECT_URI = self.public_base + "/api/integrations/qbo/callback"
        if not self.EMAIL_OAUTH_REDIRECT:
            self.EMAIL_OAUTH_REDIRECT = self.public_base + "/api/integrations/email/callback"
        if not self.VAPID_CLAIMS_EMAIL:
            self.VAPID_CLAIMS_EMAIL = self.SMTP_FROM or "admin@localhost"
        return self

    @model_validator(mode="after")
    def _fail_closed_in_prod(self) -> "Settings":
        """Refuse to run production or staging with placeholder secrets, wildcard CORS, or
        secrets-at-rest left unencrypted."""
        if not self.is_deployed:
            return self
        try:
            self._check_deployed_config()
        except ValueError as e:
            if "ENVIRONMENT" not in self.model_fields_set:
                raise ValueError(f"{e} (ENVIRONMENT is not set, so production checks apply. "
                                 "Set ENVIRONMENT=development for local work.)") from None
            raise
        return self

    def _check_deployed_config(self) -> None:
        if self.SECRET_KEY in _PLACEHOLDER_SECRETS or len(self.SECRET_KEY) < 32:
            raise ValueError(
                "SECRET_KEY must be a strong (>=32 char) value in production. "
                "Generate: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        if "*" in self.cors_origin_list:
            raise ValueError("CORS_ORIGINS must be an explicit allowlist in production (no '*').")
        # The default DATABASE_URL is a local SQLite file: a deploy that forgot to set it booted
        # on an empty database (runtime DDL is off when deployed) and /api/health still said ok.
        if self.is_sqlite:
            raise ValueError("DATABASE_URL must point at Postgres in production/staging, not SQLite.")
        # Emailed links (verify, reset, invites, portals, pay links) and provider callbacks are
        # built from PUBLIC_BASE_URL; empty made them relative and broken in every inbox.
        from urllib.parse import urlparse
        _base = urlparse(self.PUBLIC_BASE_URL or "")
        if not (_base.scheme == "https" or (_base.scheme == "http" and _base.hostname in ("localhost", "127.0.0.1"))) \
                or not _base.hostname:
            raise ValueError("PUBLIC_BASE_URL must be the app's public https:// address in production/staging.")
        # Password reset, verification and invites go out through the platform SMTP account;
        # without it they were only printed to the log and reported as sent.
        if not (self.SMTP_HOST and self.SMTP_FROM):
            raise ValueError("SMTP_HOST and SMTP_FROM must be set in production/staging "
                             "(password reset and verification emails).")
        _stale = [k for k in ("STRIPE_SUCCESS_URL", "STRIPE_CANCEL_URL", "QBO_REDIRECT_URI",
                              "EMAIL_OAUTH_REDIRECT", "PUBLIC_BASE_URL")
                  if "repairos.dev" in (getattr(self, k) or "")]
        if _stale:
            raise ValueError(f"{', '.join(_stale)} still point at the old repairos.dev domain.")
        # OAuth tokens and shop integration credentials are encrypted with this key. Without
        # it, OAuth tokens were stored in plaintext and shop credentials fell back to a key
        # derived from SECRET_KEY (the JWT signing key).
        if not _valid_fernet_keys(self.TOKEN_ENCRYPTION_KEY):
            raise ValueError(
                "TOKEN_ENCRYPTION_KEY must be set in production/staging (comma-separated Fernet "
                "keys, newest first). Generate: python -c \"from cryptography.fernet import "
                "Fernet; print(Fernet.generate_key().decode())\""
            )
        # Webhook signing secrets must be set for any payment provider actually in
        # use, so inbound provider callbacks can't be forged. Gate each only on its
        # provider being configured — don't break shops that don't use it.
        if self.STRIPE_SECRET_KEY and not self.STRIPE_WEBHOOK_SECRET:
            raise ValueError(
                "STRIPE_WEBHOOK_SECRET must be set in production when Stripe is "
                "configured (STRIPE_SECRET_KEY present), to verify webhook signatures."
            )
        self._check_billing()
        if self.SQUARE_ACCESS_TOKEN and not self.SQUARE_WEBHOOK_SIGNATURE_KEY:
            raise ValueError(
                "SQUARE_WEBHOOK_SIGNATURE_KEY must be set in production when Square is "
                "configured (SQUARE_ACCESS_TOKEN present), to verify webhook signatures."
            )
        # Meta has no single "enabled" flag and plenty of shops don't use it, so a
        # missing app secret is a warning rather than a hard boot failure. When any
        # Meta channel is configured, the unsigned inbound webhook is a real risk.
        _meta_configured = any([
            self.META_VERIFY_TOKEN, self.META_PAGE_TOKEN,
            self.META_IG_TOKEN, self.WHATSAPP_TOKEN,
        ])
        import os
        # (WEB_CONCURRENCY > 1 without REDIS_URL is refused by _shared_rate_limits below, even
        # with SINGLE_WORKER)
        # Uploads written under /tmp vanish on the next container restart (photos, signatures,
        # attachments). The db and s3 backends never touch MEDIA_LOCAL_DIR.
        if (self.MEDIA_BACKEND or "").lower() == "local" and _is_temp_dir(self.MEDIA_LOCAL_DIR):
            raise ValueError(
                f"MEDIA_LOCAL_DIR={self.MEDIA_LOCAL_DIR} is a temporary folder: uploaded photos and "
                "files would be lost on every restart. Use MEDIA_BACKEND=s3 with MEDIA_S3_BUCKET "
                "(recommended), or point MEDIA_LOCAL_DIR at a persistent volume.")
        # Behind a load balancer with neither setting changed, every anonymous request looks
        # like it comes from the balancer, so they all share one rate-limit bucket (M18).
        forwarded = {p.strip() for p in os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1").split(",")
                     if p.strip()}
        if (self.TRUSTED_PROXY_HOPS < 1 and forwarded <= _LOOPBACK and not self.NO_REVERSE_PROXY):
            raise ValueError(
                "Proxy trust is not configured: with TRUSTED_PROXY_HOPS=0 and FORWARDED_ALLOW_IPS="
                "127.0.0.1, every user behind a load balancer shares one rate limit. Set "
                "FORWARDED_ALLOW_IPS to the load balancer's address/CIDR (or TRUSTED_PROXY_HOPS to "
                "the number of proxies in front), or NO_REVERSE_PROXY=true if clients connect "
                "straight to this server. See DEPLOY.md.")
        # Rate limits counted per process let N workers or replicas allow N times every limit
        # (M20). WEB_CONCURRENCY can't see `--workers N` or replicas, so require the shared
        # store unless the operator explicitly promises a single worker.
        if not self.REDIS_URL and not self.SINGLE_WORKER:
            raise ValueError(
                "REDIS_URL must be set in production/staging so rate limits are shared by every "
                "worker and instance. Running exactly one worker on one instance? Set "
                "SINGLE_WORKER=true. See DEPLOY.md.")
        if _meta_configured and not self.META_APP_SECRET:
            import logging
            logging.getLogger(__name__).warning(
                "META_APP_SECRET is not set in production but a Meta channel appears "
                "configured; /api/chats/webhook/meta will refuse every post (signatures fail "
                "closed). Set META_APP_SECRET to receive Meta messages."
            )

    @model_validator(mode="after")
    def _shared_rate_limits(self) -> "Settings":
        """Deployed with several workers, limits (sign-in lockouts included) must be counted in
        Redis: in-process counters let N workers allow N times every limit."""
        import os
        if self.is_deployed and not self.REDIS_URL and int(os.environ.get("WEB_CONCURRENCY", "1") or 1) > 1:
            raise ValueError("REDIS_URL must be set when WEB_CONCURRENCY > 1 in production/staging, so "
                             "rate limits are shared by every worker. Set REDIS_URL or run one worker "
                             "(SINGLE_WORKER=true promises exactly one).")
        return self


    def _check_billing(self) -> None:
        """Subscription billing must be complete wherever it's switched on, and switched on in
        production: without it trials end with no way to pay, and every shop goes read-only."""
        key = self.STRIPE_BILLING_SECRET_KEY.strip()
        if not key:
            if self.is_production:
                raise ValueError(
                    "STRIPE_BILLING_SECRET_KEY must be set in production: shops can't subscribe "
                    "to Teckli without it. See .env.example (Teckli subscription billing).")
            return
        missing = [n for n in ("STRIPE_BILLING_WEBHOOK_SECRET", "PUBLIC_BASE_URL",
                               *(f"STRIPE_BILLING_PRICE_{p}_{t}" for p in ("SOLO", "SHOP", "PRO", "SHOP_SEAT")
                                 for t in ("MONTH", "YEAR")))
                   if not str(getattr(self, n) or "").strip()]
        if missing:
            raise ValueError("Subscription billing is configured (STRIPE_BILLING_SECRET_KEY) but "
                             f"these are not set: {', '.join(missing)}")
        if not self.is_production and "_live_" in key:
            raise ValueError("STRIPE_BILLING_SECRET_KEY is a live key outside production; "
                             "staging must use a Stripe test-mode key (sk_test_…).")


settings = Settings()
