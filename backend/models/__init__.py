"""
Tekly — all database models.
31 tables covering the full Orderry feature set.
"""
import secrets
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates

from backend.core.client_source import current_client
from backend.db.database import Base
from backend.db.exact import Money   # DB-08: NUMERIC that reads back as an exact Decimal
from backend.db.tenancy import OrgScoped  # read-side shop isolation
from backend.db.secret_json import SecretFieldsJSON   # passcode-like custom fields, encrypted
from backend.services.dates import now_utc


def _uuid() -> str:
    return str(uuid.uuid4())

def _now() -> datetime:
    return now_utc()


TRIAL_DAYS = 14


# ── srch01: the work-order search box's trigram indexes (Postgres only) ───────────────────────
# Each is the exact expression services/search_match emits for that column, so the planner can
# use it (test_order_search_indexes compares them). gin_trgm_ops needs pg_trgm, which srch01
# creates on migrated databases and the before_create hook below on create_all ones.
_SEARCH_NUM_STRIP = (" ", "-", "#", "/", ".", "_")      # search_match.NUM_STRIP
_SEARCH_PHONE_STRIP = (" ", "-", "(", ")", ".", "/", "+")   # search_match.PHONE_STRIP


# Audit DB-07: CHECKs on values that are summed in SQL allow float dust (0.3 − 0.1 − 0.2 is
# −2.8e-17 on SQLite's REAL): a stock quantity may not go below −STOCK_DUST, money below −MONEY_DUST
# (half a cent; Numeric(12,2) rounds that to zero on Postgres).
STOCK_DUST = "0.000001"
MONEY_DUST = "0.005"


def _one_of(col: str, values) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def _search_stripped(expr: str, chars) -> str:
    for ch in chars:
        expr = f"replace({expr}, '{ch}', '')"
    return expr


def _search_flat(col: str) -> str:
    """number_match / code_match: lower-cased, NUM_STRIP removed."""
    return _search_stripped(f"lower({col})", _SEARCH_NUM_STRIP)


def _trgm_index(name: str, expr: str) -> Index:
    return Index(name, text(f"({expr}) gin_trgm_ops"), postgresql_using="gin").ddl_if(dialect="postgresql")


event.listen(Base.metadata, "before_create",
             DDL("CREATE EXTENSION IF NOT EXISTS pg_trgm").execute_if(dialect="postgresql"))


def _trial_end() -> date:
    from datetime import timedelta

    from backend.services.dates import platform_today
    return platform_today() + timedelta(days=TRIAL_DAYS)

# ─────────────────────────────────────────────
# ORGANISATION & LOCATIONS
# ─────────────────────────────────────────────

class Organisation(Base):
    __tablename__ = "organisations"
    __table_args__ = (CheckConstraint("admin_status IN ('active','suspended')", name="admin_status_valid"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    # Billing: the plan the shop is on (or will be on after its trial) — "solo" | "shop" | "pro".
    # During the trial every Pro feature is open; see services/billing.py.
    plan: Mapped[str] = mapped_column(String(50), default="pro")
    brand_primary_color: Mapped[Optional[str]] = mapped_column(String(9))     # #RRGGBB white-label accent
    brand_custom_domain: Mapped[Optional[str]] = mapped_column(String(120))   # portal.acme.com
    brand_email_from: Mapped[Optional[str]] = mapped_column(String(160))      # "Acme <no-reply@acme.com>"
    brand_hide_powered_by: Mapped[bool] = mapped_column(Boolean, default=False)
    # Settings › Documents: print the brand colour on documents. Off until the owner picks a colour
    # there, so a colour set for the portal alone never changes a printed page.
    doc_brand_color_on: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    subdomain: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    # The employee who created the shop. Only they can change their own account (password,
    # 2-step, email, role, access) — a teammate with equal permissions cannot. Not a foreign
    # key: organisations <-> employees would otherwise reference each other.
    owner_id: Mapped[Optional[str]] = mapped_column(String)
    # General / company profile (Settings > General > Company info)
    company_email: Mapped[Optional[str]] = mapped_column(String(150))
    company_phone: Mapped[Optional[str]] = mapped_column(String(50))
    company_address: Mapped[Optional[str]] = mapped_column(Text)
    country: Mapped[Optional[str]] = mapped_column(String(2))  # build 123: ISO 3166-1 alpha-2 country code
    # Build 144cg: captured at signup (Orderry-style onboarding).
    region: Mapped[Optional[str]] = mapped_column(String(20))       # us | ca | eu | mena | other (data-residency grouping)
    employee_count: Mapped[Optional[str]] = mapped_column(String(20))  # bracket, e.g. "1", "2-5", "6-20", "21-50", "50+"
    # Build 133: inventory settings (Settings > Inventory). All nullable → app coalesces
    # to sensible defaults; keeps the migration safe on populated tables.
    inv_enable_bins: Mapped[Optional[bool]] = mapped_column(Boolean)
    inv_unique_identifier: Mapped[Optional[str]] = mapped_column(String(10))   # name|sku|barcode|code
    inv_enable_reservations: Mapped[Optional[bool]] = mapped_column(Boolean)
    inv_po_to_job: Mapped[Optional[str]] = mapped_column(String(10))   # ADR-144po: "auto" (default) | "manual" — parts arriving on a job's PO
    inv_reservation_max_days: Mapped[Optional[int]] = mapped_column(Integer)
    inv_product_serial_template: Mapped[Optional[str]] = mapped_column(String(40))
    inv_asset_serial_template: Mapped[Optional[str]] = mapped_column(String(40))
    inv_asset_sticker_auto: Mapped[Optional[bool]] = mapped_column(Boolean)   # null = on: print a sticker when Tekly gives an item its number
    # ii144a: code generator (Settings > Inventory > Product codes). Empty = built-in default.
    inv_sku_template: Mapped[Optional[str]] = mapped_column(String(40))      # empty = SKUs stay as typed
    inv_bin_template: Mapped[Optional[str]] = mapped_column(String(40))      # default BIN-{C:4}
    inv_barcode_prefix: Mapped[Optional[str]] = mapped_column(String(2))     # GS1 in-store 20–29, default 20
    inv_default_product_type: Mapped[Optional[str]] = mapped_column(String(30))
    inv_default_vehicle_type: Mapped[Optional[str]] = mapped_column(String(30))
    company_details: Mapped[Optional[str]] = mapped_column(Text)  # registration / tax ID
    company_note: Mapped[Optional[str]] = mapped_column(Text)
    website: Mapped[Optional[str]] = mapped_column(String(150))
    logo_data: Mapped[Optional[str]] = mapped_column(Text)  # data-URI logo
    # F8: neutral defaults (REGION_DEFAULTS["other"]); sign-up sets the country's own currency.
    # Python-side only (no server_default), so changing them needs no migration.
    currency: Mapped[str] = mapped_column(String(8), default="$")
    currency_code: Mapped[str] = mapped_column(String(8), default="USD")
    # Build 121: document language + multi-currency support
    document_language: Mapped[Optional[str]] = mapped_column(String(8), default="en")
    currencies_json: Mapped[Optional[dict]] = mapped_column(JSON)   # [{code,symbol,rate,primary}]
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")   # F9: neutral; sign-up sets the country's
    industry_template: Mapped[str] = mapped_column(String(30), default="generic")  # renames the asset entity app-wide (Orderry-style)
    # The day new jobs start needing a customer here. Null = from the start (services: routers/forms
    # customer_rule_from); shops that existed before the rule got a date two weeks after the update.
    customer_rule_from: Mapped[Optional[date]] = mapped_column(Date)
    # Build 144al: customizable purchase-order charge types (labels the buyer can add to a PO)
    po_charge_types: Mapped[Optional[list]] = mapped_column(JSON)  # e.g. ["Shipping","In-transit","Customs"]
    # How many days to keep old records, by kind ({"notifications", "calls", "messages", "audit"});
    # a missing kind or null keeps them for good (services/retention.py).
    retention_days: Mapped[Optional[dict]] = mapped_column(JSON)
    # Build 144ah — POs whose total exceeds this need a manager (role with can_manage_settings)
    # to send. 0/None disables the gate.
    po_approval_threshold: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    # tk02: how a task_closed commission is paid when a task has several assignees:
    # split (default; null reads as split) | each_full | first_only (the primary owner, the old way).
    task_commission_mode: Mapped[Optional[str]] = mapped_column(String(12))
    payment_provider: Mapped[str] = mapped_column(String(20), default="auto")  # auto|stripe|square|sumup|simulated
    loyalty_earn_rate: Mapped[float] = mapped_column(Money(12, 4), default=0.0)   # points per 1.00 paid; 0 = program off
    loyalty_point_value: Mapped[float] = mapped_column(Money(12, 4), default=0.0)  # currency value of 1 point at redemption
    price_type_tickets_id: Mapped[Optional[str]] = mapped_column(String)   # default price list per doc type
    price_type_sales_id: Mapped[Optional[str]] = mapped_column(String)
    price_type_invoices_id: Mapped[Optional[str]] = mapped_column(String)
    price_decimals: Mapped[int] = mapped_column(Integer, default=2)
    # 144gy — margin-floor guardrail: warn/block a line whose margin falls below this.
    min_margin_pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    margin_guard: Mapped[str] = mapped_column(String, default="off")   # off | warn | block
    # 144hd — line discounts above this % need can_approve_discount (or manager). 0 = off.
    discount_approval_pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    contact_consent_phone_default: Mapped[bool] = mapped_column(Boolean, default=True)
    contact_consent_email_default: Mapped[bool] = mapped_column(Boolean, default=True)
    prohibit_dup_phone: Mapped[bool] = mapped_column(Boolean, default=False)
    prohibit_dup_email: Mapped[bool] = mapped_column(Boolean, default=False)
    prevent_backdating_invoices: Mapped[bool] = mapped_column(Boolean, default=False)
    default_due_days: Mapped[int] = mapped_column(Integer, default=0)
    default_comment_visibility: Mapped[str] = mapped_column(String(10), default="private")
    default_file_visibility: Mapped[str] = mapped_column(String(10), default="private")
    # How staff names show on the booking page, portal and customer messages:
    # full | first | first_initial | custom (custom = Employee.public_name, falling back to the full name).
    public_employee_name: Mapped[str] = mapped_column(String(16), default="full", server_default="full")
    warranty_count_from: Mapped[str] = mapped_column(String(10), default="closure")  # closure|created
    asset_one_open_ticket: Mapped[bool] = mapped_column(Boolean, default=False)
    enable_asset_tracking: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # Several items per job (tools / equipment / device shops only — see services/multi_asset.py).
    multi_asset_jobs: Mapped[bool] = mapped_column(Boolean, default=False)
    rounding_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    currency_display_style: Mapped[str] = mapped_column(String(10), default="symbol")  # symbol|code|iso
    currency_position: Mapped[str] = mapped_column(String(10), default="before")  # before|after
    # Build 144cd: org-wide security policy. When on, every member must set up an
    # authenticator (TOTP) before using the app, and can't turn their own 2FA off.
    require_mfa: Mapped[bool] = mapped_column(Boolean, default=False)   # opt-in: owners enable it
    max_sessions_per_login: Mapped[Optional[int]] = mapped_column(Integer)  # devices one login may use at once; null = no limit
    # Build 144ce: subscription lifecycle, controlled from the separate /admin portal.
    # sub_status is the BILLING switch (security wave PR F): trial | active | past_due | unpaid |
    # trial_lost | churned, written by the Stripe webhooks for Stripe-billed shops and by the admin
    # for custom / no-subscription shops ("new" is derived = trial started within 14 days;
    # "paid" = active; "lost paid" = churned). It no longer holds "suspended".
    sub_status: Mapped[str] = mapped_column(String(20), default="trial")
    # PR F: the platform admin's kill switch, written ONLY by routers/admin suspend / unsuspend
    # (with a reason). A shop is live when both switches allow it (services/org_live); a Stripe
    # event can never lift a suspension.
    admin_status: Mapped[str] = mapped_column(String(12), default="active", server_default="active", nullable=False)
    admin_status_reason: Mapped[Optional[str]] = mapped_column(String(500))
    admin_status_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    sub_start: Mapped[Optional[date]] = mapped_column(Date)
    sub_end: Mapped[Optional[date]] = mapped_column(Date)     # term end; past this the tenant is locked
    discount_pct: Mapped[float] = mapped_column(Money(5, 2), default=0.0)   # per-account discount %
    # Subscription billing (Tekly's own Stripe account, not the shop's). sub_status takes
    # past_due (card failed, Stripe still retrying) and unpaid (retries gave up) from Stripe.
    billing_period: Mapped[str] = mapped_column(String(10), default="month")   # month | year
    trial_ends_at: Mapped[Optional[date]] = mapped_column(Date, default=lambda: _trial_end())
    past_due_since: Mapped[Optional[date]] = mapped_column(Date)
    stripe_customer_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    stripe_subscription_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    stripe_subscription_item_id: Mapped[Optional[str]] = mapped_column(String(64))
    stripe_seat_item_id: Mapped[Optional[str]] = mapped_column(String(64))   # Shop's extra team members
    # Stripe current_period_end, or for a custom-priced shop the end of the term the admin agreed.
    billing_period_end: Mapped[Optional[date]] = mapped_column(Date)
    # "stripe" (self-serve Checkout) or "custom" (India and large deals: plan and term set by the
    # platform admin, invoiced outside Tekly; billing_note records the agreed price).
    billing_mode: Mapped[str] = mapped_column(String(10), default="stripe")
    billing_note: Mapped[Optional[str]] = mapped_column(Text)
    stripe_price_id: Mapped[Optional[str]] = mapped_column(String(64))   # the price being paid
    # Founding customers: while in the future, the shop keeps the Stripe price it signed up on
    # even when list prices change (services/billing never re-prices an existing subscription).
    price_locked_until: Mapped[Optional[date]] = mapped_column(Date)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    # `created` of the last subscription event applied, so a late, older event can't undo a newer one.
    billing_event_at: Mapped[Optional[int]] = mapped_column(Integer)
    admin_notes: Mapped[Optional[str]] = mapped_column(Text)          # platform-admin notes (never shown to tenant)
    # Admin panel sprint 1: a short, unique, typo-proof account ID the shop and Tekly
    # staff can read out (TK-7K4M-92Q); see backend/services/account_id.py.
    account_id: Mapped[str] = mapped_column(String(12), unique=True, index=True, nullable=False)   # set on insert
    discount_until: Mapped[Optional[date]] = mapped_column(Date)       # discount ends after this day
    discount_reason: Mapped[Optional[str]] = mapped_column(String(300))
    suspend_message: Mapped[Optional[str]] = mapped_column(String(500))  # shown to the shop while suspended
    assigned_admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True)  # whose book this shop is in
    last_contacted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # ── Time clocks (build 144x): org master switches. Effective clock for an
    # employee = org switch ON *and* their per-employee track_* flag ON. ──
    clock_wo_enabled: Mapped[bool] = mapped_column(Boolean, default=True)          # job/task labour timer
    clock_attendance_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # shop clock-in/out
    # optional: when on, stopping a job timer on an order adds/updates a labour line
    # priced by tracked time × the employee's billable rate (Orderry "time → service").
    clock_labour_billing: Mapped[bool] = mapped_column(Boolean, default=False)
    # br01: when someone starts another job: pause (the previous one) | several (at once) | ask
    clock_job_switch: Mapped[str] = mapped_column(String(8), default="pause", server_default="pause")
    clock_max_jobs: Mapped[int] = mapped_column(Integer, default=2, server_default="2")   # most jobs at once
    part_arrived_alerts: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))  # P3-05: "Part arrived" on/off (services/part_arrivals)
    # ── Public pages / online appointment config (Orderry "Public pages") ──
    appointment_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    page_color: Mapped[str] = mapped_column(String(16), default="#3b6fe0")
    page_radius: Mapped[int] = mapped_column(Integer, default=8)
    page_show_language: Mapped[bool] = mapped_column(Boolean, default=True)
    page_show_logo: Mapped[bool] = mapped_column(Boolean, default=True)
    appointment_time_slot: Mapped[int] = mapped_column(Integer, default=60)
    appointment_allow_multiple: Mapped[bool] = mapped_column(Boolean, default=True)
    appointment_consider_orders: Mapped[bool] = mapped_column(Boolean, default=False)
    # ── Build 144bo: availability engine policy ──
    appointment_lead_min: Mapped[int] = mapped_column(Integer, default=0)        # min minutes before earliest bookable slot
    appointment_window_days: Mapped[int] = mapped_column(Integer, default=30)    # how far ahead a client may book
    appointment_theme: Mapped[int] = mapped_column(Integer, default=1)           # client wizard skin 1..4
    page_background_pattern: Mapped[str] = mapped_column(String(20), default="none")  # 1a: none|topo|gears|dots|waves
    oe_show_logo: Mapped[bool] = mapped_column(Boolean, default=True)                 # 1b order/estimate header toggles
    oe_logo_size: Mapped[str] = mapped_column(String(6), default="big")              # small|big
    oe_show_name: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_show_address: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_show_email: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_show_description: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_separate_tables: Mapped[bool] = mapped_column(Boolean, default=False)
    oe_show_zero_price_products: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_show_zero_price_services: Mapped[bool] = mapped_column(Boolean, default=True)
    # 144bb — public-page feature switches (estimate approval, customer messaging)
    oe_allow_approval: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_estimate_line_choice: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))  # E5: customer may untick estimate lines
    oe_allow_messages: Mapped[bool] = mapped_column(Boolean, default=True)
    oe_msg_days_after_close: Mapped[int] = mapped_column(Integer, default=14)  # customer messages stay open N days after closing
    oe_allow_recommend: Mapped[bool] = mapped_column(Boolean, default=True)  # 144bd: customer approves recommended services
    oe_allow_staff_reply: Mapped[bool] = mapped_column(Boolean, default=True)  # 144be: staff can reply to customers on the public page
    oe_show_scheduled: Mapped[bool] = mapped_column(Boolean, default=False)  # 144dr: show "Scheduled for" on the track page
    book_show_employee_step: Mapped[bool] = mapped_column(Boolean, default=True)  # 144dr: online appointment asks the client to pick an employee
    # 144ih — accept/decline gating (Orderry parity): which statuses expose sign, per doc type.
    # Comma-separated status keys; empty = any status. Work orders are opt-in.
    oe_wo_allow_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    oe_approval_statuses: Mapped[Optional[str]] = mapped_column(String(500))       # estimate: trigger statuses (comma keys)
    oe_wo_approval_statuses: Mapped[Optional[str]] = mapped_column(String(500))    # work order: trigger statuses
    # 144ii — Orderry-exact accept/decline transitions + require-signature, per doc type.
    oe_estimate_require_signature: Mapped[bool] = mapped_column(Boolean, default=False)
    oe_wo_require_signature: Mapped[bool] = mapped_column(Boolean, default=False)
    # gc144g3 — what a customer agrees to when they sign at drop-off (Tekly Go intake). Empty =
    # the built-in wording (DEFAULT_DROPOFF_TERMS in routers/mobile_messages.py).
    dropoff_terms: Mapped[Optional[str]] = mapped_column(Text)
    oe_estimate_accept_status: Mapped[Optional[str]] = mapped_column(String(50))
    oe_estimate_decline_status: Mapped[Optional[str]] = mapped_column(String(50))
    oe_wo_accept_status: Mapped[Optional[str]] = mapped_column(String(50))
    oe_wo_decline_status: Mapped[Optional[str]] = mapped_column(String(50))
    # 144dr — invoice loop: auto-draft an invoice when a work order closes, and the default line-grouping mode.
    auto_draft_invoice_on_close: Mapped[bool] = mapped_column(Boolean, default=False)
    default_invoice_display: Mapped[str] = mapped_column(String(12), default="detailed")  # detailed|simplified|one_line
    cash_category_tickets_id: Mapped[Optional[str]] = mapped_column(String)           # 2b: default payment category per doc type
    cash_category_sales_id: Mapped[Optional[str]] = mapped_column(String)
    # Build 110: shared secret for inbound provider webhooks (inbox, comms). Generated at
    # registration; rotatable from Settings -> API. Inbound posts must present it.
    # whh1 (B8): every org gets one at creation, whatever the path (registration, platform admin,
    # seed); the migration backfilled orgs that had none, and inbound posts now fail closed.
    webhook_secret: Mapped[Optional[str]] = mapped_column(String(64), default=lambda: secrets.token_urlsafe(24))
    # Memberships (docs/SPEC_memberships.md §5): how plan money shows in the books, how long an
    # unpaid plan keeps its benefits, and whether checkout offers a plan to non-members.
    membership_spread_revenue: Mapped[bool] = mapped_column(Boolean, default=False)
    membership_grace_days: Mapped[int] = mapped_column(Integer, default=7)
    membership_lapse_days: Mapped[int] = mapped_column(Integer, default=30)
    membership_renewal_notice_days: Mapped[int] = mapped_column(Integer, default=30)
    membership_checkout_prompt: Mapped[bool] = mapped_column(Boolean, default=True)
    membership_prompt_threshold_pct: Mapped[float] = mapped_column(Money(9, 4), default=25.0)
    membership_prompt_snooze_days: Mapped[int] = mapped_column(Integer, default=90)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Audit DB-12: when the shop left Tekly (services/offboarding: exported, then switched off).
    # Its rows stay: money records are never deleted (no hard purge exists).
    offboarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    locations: Mapped[list["Location"]] = relationship(back_populates="org")
    employees: Mapped[list["Employee"]] = relationship(back_populates="org")

class Location(OrgScoped, Base):
    __tablename__ = "locations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[Optional[str]] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    timezone: Mapped[str] = mapped_column(String(100), default="UTC")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    receipt_header: Mapped[Optional[str]] = mapped_column(Text)
    price_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("price_types.id", ondelete="SET NULL"))   # DB-13
    legal_entity_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("legal_entities.id"))  # overrides org default at this location
    working_hours: Mapped[Optional[dict]] = mapped_column(JSON)  # build 136: {mon:{open,close,closed}, ...}
    # Build 144cm: stable creation order so listings are deterministic (the primary
    # "Main location" created at signup always sorts first). Fixes a flaky ordering
    # bug where /locations returned rows in random UUID order.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    org: Mapped["Organisation"] = relationship(back_populates="locations")
    orders: Mapped[list["Order"]] = relationship(back_populates="location", foreign_keys="Order.location_id")
    employees: Mapped[list["Employee"]] = relationship(back_populates="location")
    stock_levels: Mapped[list["StockLevel"]] = relationship(back_populates="location", foreign_keys="StockLevel.location_id")
    order_statuses: Mapped[list["OrderStatus"]] = relationship(back_populates="location")

# ─────────────────────────────────────────────
# STAFF & AUTH
# ─────────────────────────────────────────────

class Role(OrgScoped, Base):
    __tablename__ = "roles"
    __table_args__ = (CheckConstraint("max_discount_pct IS NULL OR (max_discount_pct >= 0 AND max_discount_pct <= 100)",
                                      name="max_discount_pct_range"),)   # al1a1
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    location_scope: Mapped[str] = mapped_column(String(10), default="all")  # all|selected
    location_ids: Mapped[Optional[str]] = mapped_column(Text)  # JSON list when scope=selected
    # ── Build 83: record-level scoping (Orderry "access conditions") ──────────
    contact_scope: Mapped[str] = mapped_column(String(10), default="all")   # all|own (own = clients I manage)
    order_scope: Mapped[str] = mapped_column(String(10), default="all")     # all|own (own = orders assigned to me)
    warehouse_scope: Mapped[str] = mapped_column(String(10), default="all")  # all|selected
    warehouse_ids: Mapped[Optional[dict]] = mapped_column(JSON)   # list of location ids when scope=selected
    account_ids: Mapped[Optional[dict]] = mapped_column(JSON)     # cash accounts this role may see (null = all)
    payroll_visibility_days: Mapped[Optional[int]] = mapped_column(Integer)  # how far back own-compensation is visible
    # E3: whose payroll this role may see and manage (own | all | selected); selected = payroll_employee_ids
    payroll_scope: Mapped[str] = mapped_column(String(10), default="all", server_default="all")
    payroll_employee_ids: Mapped[Optional[list]] = mapped_column(JSON)
    refund_ceiling: Mapped[Optional[Numeric]] = mapped_column(Money(12, 2))  # Build 108: above this needs approval
    # al1a1: the largest discount this role may give without approval (NULL = no cap). Enforced by
    # services/rights.discount_decision (PR C); stored and validated now.
    max_discount_pct: Mapped[Optional[Numeric]] = mapped_column(Numeric(5, 2))
    # A5: per-status VIEW ACL — order/estimate status keys this role may NOT see
    # (deny-wins, default-allow). Complements the existing transition (set) ACL.
    hidden_status_keys: Mapped[Optional[dict]] = mapped_column(JSON)  # list of OrderStatus.key
    # rp01 (Orderry: a tick per report, and "Access to prices"): the reports and the price levels
    # (PriceType ids) this role may use. NULL = all of them, which is every role made before.
    # none_as_null: None is SQL NULL (no limit), never the JSON value null, so "IS NULL" and a
    # Python None always agree.
    report_keys: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    price_type_ids: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    home_feed_sources: Mapped[Optional[dict]] = mapped_column(JSON)   # list of feed signal keys this role sees on Home (null/empty = all)
    home_route: Mapped[Optional[str]] = mapped_column(String(40))     # landing page for this role (e.g. "/my-work"); null = Home ("/")
    permissions: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    # True once every permission is written out explicitly (allow-list). Explicit roles are
    # default-deny: a permission added to the catalogue later stays off until someone turns
    # it on. Legacy roles (False) keep default-allow until snapshotted (services/permissions).
    perms_explicit: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    employees: Mapped[list["Employee"]] = relationship(back_populates="role")


class RolePermissionBackup(Base):
    """A role's permissions before a data migration changed them, so its downgrade can restore
    them (rt144a1: existing technician roles tightened). Written by migrations only."""
    __tablename__ = "role_permission_backups"
    role_id: Mapped[str] = mapped_column(String, primary_key=True)
    migration: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[Optional[str]] = mapped_column(String)
    permissions: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=now_utc)


class EmployeeGroup(OrgScoped, Base):
    """Build 83 — a named group of employees, separate from roles. Roles grant
    permissions; groups are used for assignment and notification targeting."""
    __tablename__ = "employee_groups"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    member_ids: Mapped[Optional[dict]] = mapped_column(JSON, default=list)  # employee ids
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

class Employee(OrgScoped, Base):
    __tablename__ = "employees"
    # Sign-in emails are case-insensitive (migration ls144r3); the app stores them lowercase.
    __table_args__ = (Index("uq_employees_email_lower", text("lower(email)"), unique=True),
                      CheckConstraint("mfa_fail_count >= 0", name="mfa_fail_count_nonneg"),     # sb01a
                      CheckConstraint("pw_fail_count >= 0", name="pw_fail_count_nonneg"))       # sb01a
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    role_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("roles.id"))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    pin_hash: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    wage_type: Mapped[str] = mapped_column(String(20), default="fixed")  # fixed|hourly|commission
    wage_value: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    hourly_cost_rate: Mapped[float] = mapped_column(Money(12, 2), default=0.0)   # labor cost per hour (time clock)
    billable_rate: Mapped[float] = mapped_column(Money(12, 2), default=0.0)      # charge-out rate per hour
    commission_labour: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    commission_parts: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    weekly_hours: Mapped[Optional[float]] = mapped_column(Float)   # build 144: expected working hours/week
    # build 144i: which clock drives hourly pay — labour hours (time on work
    # orders) or shop attendance (clock-in/out shifts). null = labour (default).
    hourly_basis: Mapped[Optional[str]] = mapped_column(String(16))
    # build 144j: which time clocks are visible to this employee. Both on by default.
    track_job_hours: Mapped[bool] = mapped_column(Boolean, default=True)      # work-order labour timer
    track_attendance: Mapped[bool] = mapped_column(Boolean, default=True)     # shop clock-in / clock-out
    clock_job_switch: Mapped[Optional[str]] = mapped_column(String(8))        # br01: pause|several|ask (null = the shop's)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    hired_at: Mapped[Optional[date]] = mapped_column(Date)
    # build 144k: richer employee profile (Orderry General tab)
    position: Mapped[Optional[str]] = mapped_column(String(120))    # job title, e.g. "Technician"
    extension: Mapped[Optional[str]] = mapped_column(String(20))    # B7: telephony extension for incoming-call routing
    tax_id: Mapped[Optional[str]] = mapped_column(String(60))       # Employee ITN / tax number
    public_name: Mapped[Optional[str]] = mapped_column(String(200))  # name shown on public documents
    note: Mapped[Optional[str]] = mapped_column(Text)              # internal note
    skills: Mapped[Optional[list]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    # ph01: the person's own photo (Orderry's personal avatar), a media blob; null = initials.
    avatar_blob_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("media_blobs.id", ondelete="SET NULL"), index=True)  # the file guard looks photos up by it
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    must_reset_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))  # H1: still on the old default password
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[Optional[str]] = mapped_column(String(255))         # base32 TOTP secret, encrypted (services/crypto)
    mfa_recovery_codes: Mapped[Optional[str]] = mapped_column(Text)        # JSON list of hashed single-use codes
    mfa_last_step: Mapped[Optional[int]] = mapped_column(Integer)          # last accepted TOTP time step (replay guard)  # bump to revoke all issued tokens (lost-device logout)
    # Build 144cb: email verification. Existing users default unverified; verification
    # is enforced only where the org opts in, so this never locks out current logins.
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    # Build 144ce: optional access window set from the /admin portal. Outside it the
    # user can't authenticate (both null = always allowed).
    access_start: Mapped[Optional[date]] = mapped_column(Date)
    access_end: Mapped[Optional[date]] = mapped_column(Date)
    # sb01a (security fix wave PR B, services/lockout): wrong 2-step codes and wrong password
    # re-checks, counted on the account (not in the rate limiter) so the lock is checked BEFORE a
    # code or password is, survives a cache flush, and only a success resets it.
    mfa_fail_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    mfa_last_fail_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    mfa_locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    pw_fail_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    pw_window_start: Mapped[Optional[datetime]] = mapped_column(DateTime)
    pw_locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    org: Mapped["Organisation"] = relationship(back_populates="employees")
    location: Mapped[Optional["Location"]] = relationship(back_populates="employees")
    role: Mapped[Optional["Role"]] = relationship(back_populates="employees")
    assigned_orders: Mapped[list["Order"]] = relationship(back_populates="assigned_to", foreign_keys="Order.assigned_to_id")
    tasks: Mapped[list["Task"]] = relationship(back_populates="assigned_employee", foreign_keys="Task.assigned_to_id")
    shifts: Mapped[list["Shift"]] = relationship(back_populates="employee")

class Shift(OrgScoped, Base):
    __tablename__ = "shifts"
    # w4s01: at most one open attendance shift per employee (clock-in's employee lock is app-only)
    __table_args__ = (Index("uq_shifts_open_employee", "employee_id", unique=True,
                            sqlite_where=text("ended_at IS NULL"), postgresql_where=text("ended_at IS NULL")),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    hours_worked: Mapped[float] = mapped_column(Float, default=0.0)
    # w4s01: closed by the 16 h cap (or as a duplicate open shift) and not yet corrected by a manager
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    employee: Mapped["Employee"] = relationship(back_populates="shifts")

class WageRecord(OrgScoped, Base):
    __tablename__ = "wage_records"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    base_amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    commission_amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    bonus: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    deductions: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    net_payable: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))

# ─────────────────────────────────────────────
# CLIENTS & DEVICES
# ─────────────────────────────────────────────

class Client(OrgScoped, Base):
    __tablename__ = "clients"
    # Clients list: filter org_id, sort by name (clients had no org index before).
    __table_args__ = (
        Index("ix_clients_org_name", "org_id", "name"),
        # srch01: the work-order search box (name words, phone however typed, billed-to company)
        _trgm_index("ix_clients_name_trgm", "name"),
        _trgm_index("ix_clients_phone_trgm", _search_stripped("phone", _SEARCH_PHONE_STRIP)),
        Index("ix_clients_payer_id", "payer_id"),
        Index("uq_clients_org_number", "org_id", "client_number", unique=True,
              sqlite_where=text("client_number IS NOT NULL"),
              postgresql_where=text("client_number IS NOT NULL")),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    client_number: Mapped[Optional[int]] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    # Memberships: "Not now" on the checkout plan offer hides it for this client until this date.
    membership_offer_snoozed_until: Mapped[Optional[date]] = mapped_column(Date)
    client_type: Mapped[str] = mapped_column(String(20), default="person")  # person|organization
    is_supplier: Mapped[bool] = mapped_column(Boolean, default=False)
    manager_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    payer_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"))
    discount_card: Mapped[Optional[str]] = mapped_column(String(60), index=True)
    # 144hl — B2B billing details for documents (Orderry client print variables)
    tax_id: Mapped[Optional[str]] = mapped_column(String(80))
    reg_no: Mapped[Optional[str]] = mapped_column(String(80))
    billing_address: Mapped[Optional[str]] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(200))
    address: Mapped[Optional[str]] = mapped_column(Text)
    # WS-C: structured address. When any part is set, `address` is rebuilt from them so old
    # documents, exports and the v1 API keep reading one line.
    addr_street: Mapped[Optional[str]] = mapped_column(String(200))
    addr_city: Mapped[Optional[str]] = mapped_column(String(120))
    addr_region: Mapped[Optional[str]] = mapped_column(String(120))
    addr_postcode: Mapped[Optional[str]] = mapped_column(String(20))
    addr_country: Mapped[Optional[str]] = mapped_column(String(2))   # ISO 3166-1 alpha-2
    source: Mapped[Optional[str]] = mapped_column(String(100))   # marketing source (lead_source list)
    # mk01 (P3-06): how the record was made (call, appointment, a chat or inquiry channel). Kept apart
    # from `source` so a channel never takes the place of where the customer heard of the shop.
    created_from: Mapped[Optional[str]] = mapped_column(String(30))
    # mk01 (P3-06): campaign (Campaigns list) and medium (cpc, email...: link tracking). Copied
    # forward, never overwritten automatically once recorded (services/marketing_source).
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    medium: Mapped[Optional[str]] = mapped_column(String(60))
    # 144ja — contact birthday (ISO YYYY-MM-DD, string keeps sqlite/postgres identical).
    # Drives the Contacts-module birthday notification (Orderry parity).
    birthday: Mapped[Optional[str]] = mapped_column(String(10))
    loyalty_tier: Mapped[str] = mapped_column(String(50), default="standard")
    consent_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_email: Mapped[bool] = mapped_column(Boolean, default=True)
    # WhatsApp is its own consent (agreeing to texts isn't agreeing to WhatsApp).
    # None = not asked yet; staff record the customer's answer from the phone app.
    consent_whatsapp: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    balance: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    blacklisted: Mapped[bool] = mapped_column(Boolean, default=False)
    # Build 122: preferred billing currency for this contact (None → org base). Documents
    # default to it, and it drives converted price/balance display.
    currency_code: Mapped[Optional[str]] = mapped_column(String(8))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    watch_out: Mapped[Optional[str]] = mapped_column(Text)   # Build 144ag — prominent per-contact warning shown on their work orders
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Discount matrix (Orderry "Managing contact discounts") — orders & invoices.
    # mode: none | percent | price_type. Sales-page discounts arrive with the Sales module.
    disc_services_mode: Mapped[str] = mapped_column(String(12), default="none")
    disc_services_value: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    disc_services_price_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("price_types.id"))
    disc_materials_mode: Mapped[str] = mapped_column(String(12), default="none")
    disc_materials_value: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    disc_materials_price_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("price_types.id"))
    devices: Mapped[list["Device"]] = relationship(back_populates="client")
    orders: Mapped[list["Order"]] = relationship(back_populates="client", foreign_keys="Order.client_id")
    invoices: Mapped[list["Invoice"]] = relationship(back_populates="client", foreign_keys="Invoice.client_id")
    custom_data: Mapped[Optional[dict]] = mapped_column(SecretFieldsJSON, default=dict)  # values for org custom client fields


class DeliveryAddress(OrgScoped, Base):
    __tablename__ = "delivery_addresses"
    __table_args__ = (Index("ix_delivery_addresses_client", "org_id", "client_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    street: Mapped[Optional[str]] = mapped_column(String(200))
    city: Mapped[Optional[str]] = mapped_column(String(120))
    region: Mapped[Optional[str]] = mapped_column(String(120))
    postcode: Mapped[Optional[str]] = mapped_column(String(20))
    country: Mapped[Optional[str]] = mapped_column(String(2))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    delivery_method: Mapped[Optional[str]] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ClientPortalLink(OrgScoped, Base):
    """A customer-portal magic link (/portal/{token}). Only the SHA-256 of the token is stored,
    and every link expires. A client can hold several (each message mints one); issuing a link
    from the client page replaces them all."""
    __tablename__ = "client_portal_links"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Device(OrgScoped, Base):
    __tablename__ = "devices"
    # Intake / scan look a device up by identifier within the shop (values stored normalized,
    # see services/identifiers.py).
    __table_args__ = (
        Index("ix_devices_org_serial", "org_id", "serial"),
        Index("ix_devices_org_imei", "org_id", "imei"),
        Index("ix_devices_org_vin", "org_id", "vin"),
        Index("ix_devices_org_hin", "org_id", "hin"),
        # srch01: the work-order search box (brand/model substrings, identifiers however typed)
        _trgm_index("ix_devices_brand_trgm", "brand"),
        _trgm_index("ix_devices_model_trgm", "model"),
        *(_trgm_index(f"ix_devices_{c}_trgm", _search_flat(c)) for c in ("serial", "imei", "vin", "hin")),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    # Build 144do (security): devices are now tenant-anchored directly. Previously
    # tenancy was inferred via client_id -> Client.org_id, which left company-owned
    # assets (client_id NULL) unscoped — a cross-tenant IDOR. Every asset query now
    # filters on org_id. NOT NULL since dbi01 (audit DB-14); ix_devices_org_serial & co lead with it.
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    owner_type: Mapped[str] = mapped_column(String(20), default="client")  # client|company
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"), index=True)  # warehouse the asset sits in
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 90: asset warehouse
    asset_status: Mapped[str] = mapped_column(String(20), default="in_use")  # in_use|in_stock|for_sale|sold|written_off
    purchase_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    sale_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    converted_to_part_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("parts.id"))  # if turned into sellable product
    asset_type: Mapped[Optional[str]] = mapped_column(String(50))  # Device|Vehicle|Tool|Appliance
    brand: Mapped[Optional[str]] = mapped_column(String(100))
    model: Mapped[Optional[str]] = mapped_column(String(100))
    serial: Mapped[Optional[str]] = mapped_column(String(100))
    imei: Mapped[Optional[str]] = mapped_column(String(40))
    vin: Mapped[Optional[str]] = mapped_column(String(20))   # vehicles: cars/trucks/bikes/RVs/powersports
    hin: Mapped[Optional[str]] = mapped_column(String(20))   # marine: hull identification number
    template_key: Mapped[Optional[str]] = mapped_column(String(30), index=True)  # industry template this asset was created under (null = legacy)
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"))  # per-template group
    is_generated_serial: Mapped[bool] = mapped_column(Boolean, default=False)
    given_number = None      # not saved: the serial this new item brings is one the shop gave (Generate)
    custom_data: Mapped[Optional[dict]] = mapped_column(SecretFieldsJSON, default=dict)  # values for org custom asset fields
    color: Mapped[Optional[str]] = mapped_column(String(50))
    condition: Mapped[Optional[str]] = mapped_column(String(50))
    watch_out: Mapped[Optional[str]] = mapped_column(Text)   # Build 144ag — prominent per-asset warning (e.g. "battery swollen") shown on its work orders
    # Build 144ai: an optional asset photo (data URL), shown on the board card,
    # in the work-order list (thumb + hover-enlarge), and on the general-info page.
    image_data: Mapped[Optional[str]] = mapped_column(Text)
    passcode_enc: Mapped[Optional[str]] = mapped_column(String(255))
    passcode_earlier_enc: Mapped[Optional[str]] = mapped_column(Text)   # crf01: other codes known for it (services/locked_codes), as locked
    purchase_date: Mapped[Optional[date]] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    client: Mapped["Client"] = relationship(back_populates="devices")
    orders: Mapped[list["Order"]] = relationship(back_populates="device", foreign_keys="Order.device_id")


class AssetNumber(OrgScoped, Base):
    """Every number a shop's items answer to: VIN, HIN, IMEI, serial, and the numbers Tekly gave.

    One number belongs to one item, whichever box it was typed in (the unique index is the final
    guard against two saves at once). A number Tekly gave, or that came with a merged
    item, stays here with ``current`` off, so an old sticker still finds the item. Kept by db/asset_numbers.py."""
    __tablename__ = "asset_numbers"
    __table_args__ = (Index("uq_asset_numbers_org_key", "org_id", "key", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    device_id: Mapped[str] = mapped_column(String, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(10))                 # vin|hin|imei|serial
    key: Mapped[str] = mapped_column(String(100))                 # letters and digits only, upper case
    value: Mapped[str] = mapped_column(String(100))               # as shown on the item
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    generated: Mapped[bool] = mapped_column(Boolean, default=False)   # given by Tekly: never reused
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    device: Mapped["Device"] = relationship()

# ─────────────────────────────────────────────
# ORDERS
# ─────────────────────────────────────────────

class RevokedSession(Base):
    """A sign-in ended with POST /api/auth/logout. Its tokens are rejected until they expire;
    rows past expires_at are swept by the jobs runner."""
    __tablename__ = "revoked_sessions"
    sid: Mapped[str] = mapped_column(String(64), primary_key=True)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class AuthSession(OrgScoped, Base):
    """One sign-in on one device. The token carries its `sid`; this row is what the user sees under
    "Signed-in devices", what a sign-out revokes, and what the shop's device limit counts."""
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)   # opaque id for the UI
    sid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id", ondelete="CASCADE"), index=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)   # "sign out everywhere" bumps the employee's
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)         # end of the whole sign-in (30 days)
    token_expires_at: Mapped[datetime] = mapped_column(DateTime)               # when its current token lapses; /refresh moves it
    ip: Mapped[Optional[str]] = mapped_column(String(64))
    device: Mapped[Optional[str]] = mapped_column(String(80))         # "Chrome on Mac" — parsed, not the raw UA
    via: Mapped[str] = mapped_column(String(20), default="password")  # password | register | invite
    mfa: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    revoked_by: Mapped[Optional[str]] = mapped_column(String)
    revoke_reason: Mapped[Optional[str]] = mapped_column(String(20))  # self | other | admin | limit | everywhere
    # sb01a (PR B): which app signed in ("go" = Tekly Go, from X-Tekly-Client), when this sign-in
    # last passed a 2-step code (a step-up counts for 10 minutes), and until when the Go payment PIN
    # is fresh (slides forward with use, like the app's 5-minute idle rule; services/stepup).
    client: Mapped[Optional[str]] = mapped_column(String(10))
    mfa_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    pin_fresh_until: Mapped[Optional[datetime]] = mapped_column(DateTime)


class OrderStatus(Base):
    """A configurable work-order status. Belongs to a status GROUP (new/in_progress/
    pending/ready/closed/dropped), which is what reports and triggers key off.
    Per-status automation: auto-invoice, auto-notify, request payment, lock edits."""
    __tablename__ = "order_statuses"
    # One row per key in each pipeline: a new shop's parallel first requests used to seed
    # the defaults several times over (migration ls144r1 removes the old copies).
    __table_args__ = (
        UniqueConstraint("org_id", "record_type", "key", name="uq_order_statuses_org_rt_key"),
    )   # DB-17: ix_order_statuses_org_id dropped (dbi01): the unique key above leads with org_id
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    key: Mapped[str] = mapped_column(String(50))           # stable slug, e.g. "in_repair"
    name: Mapped[str] = mapped_column(String(100))         # display label
    status_group: Mapped[str] = mapped_column(String(30), default="in_progress")  # new|in_progress|pending|ready|closed|dropped
    color: Mapped[str] = mapped_column(String(20), default="#888888")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_terminal: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # initial status for new orders
    triggers_invoice: Mapped[bool] = mapped_column(Boolean, default=False)
    triggers_notification: Mapped[bool] = mapped_column(Boolean, default=False)
    triggers_payment: Mapped[bool] = mapped_column(Boolean, default=False)  # open payment window
    locks_edits: Mapped[bool] = mapped_column(Boolean, default=False)
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=False)  # belongs to the estimate status set
    # 144ij — which record type this status set drives. Generalises the old
    # is_estimate boolean so ONE engine powers all 5 Orderry pipelines.
    # work_order|estimate|inquiry|invoice|transfer. is_estimate is kept as a
    # back-compat mirror (True iff record_type == 'estimate').
    record_type: Mapped[str] = mapped_column(String(20), default="work_order")
    shows_accept: Mapped[bool] = mapped_column(Boolean, default=False) # public page shows Accept/Decline
    converts_to_order: Mapped[bool] = mapped_column(Boolean, default=False)  # entering this status auto-creates a work order
    time_limit_min: Mapped[Optional[int]] = mapped_column(Integer)  # max minutes allowed in this status
    moves_asset_to: Mapped[Optional[str]] = mapped_column(String(40))  # warehouse/zone name for asset auto-move
    # 144gj — Orderry requirement gates: block entering this status until satisfied.
    require_comment: Mapped[bool] = mapped_column(Boolean, default=False)     # a comment must exist on the order
    require_payment: Mapped[bool] = mapped_column(Boolean, default=False)     # order must be fully paid (balance <= 0)
    require_checklist: Mapped[bool] = mapped_column(Boolean, default=False)   # every checklist item must be filled
    # Can the customer message the shop while an order is in this status? None = automatic:
    # open statuses yes, closed ones for Organisation.oe_msg_days_after_close days (services/messaging_rule).
    allow_messages: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    wip_limit: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    location: Mapped["Location"] = relationship(back_populates="order_statuses")

class Order(OrgScoped, Base):
    __tablename__ = "orders"
    # 144ej — order numbers are unique PER ORG, not globally (Orderry scopes
    # numbering to the account). Two tenants can each have their own "WO-00001".
    __table_args__ = (
        UniqueConstraint("org_id", "order_number", name="uq_order_org_number"),
        # Hot list query: filter org_id, sort created_at DESC (default WO list).
        Index("ix_orders_org_created", "org_id", "created_at"),
        # Status tabs: filter org_id + status.
        Index("ix_orders_org_status", "org_id", "status"),
        # 144ei — barcode is globally unique across ALL tenants (this unique index is also the
        # lookup path: dbi01 dropped the duplicate plain ix_orders_barcode, audit DB-17).
        Index("uq_orders_barcode", "barcode", unique=True),
        # SEC-12: tracking links are looked up by the token's SHA-256 (dbi02)
        Index("uq_orders_public_token_hash", "public_token_hash", unique=True),
        # srch01: the search box's job number, anywhere in it, and as "WO12" = "WO-00012"
        _trgm_index("ix_orders_number_trgm", _search_flat("order_number")),
        Index("ix_orders_number_digits", "org_id",
              text(f"ltrim({_search_flat('order_number')}, 'abcdefghijklmnopqrstuvwxyz0')"))
        .ddl_if(dialect="postgresql"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    order_number: Mapped[str] = mapped_column(String(50))
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    device_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"), index=True)
    assigned_to_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    manager_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)  # 144cp: the WO owner/manager (Orderry parity), distinct from the assigned specialist
    status: Mapped[str] = mapped_column(String(50), default="new")
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=False)  # estimate vs work order
    converted_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id", ondelete="SET NULL"))  # set on the estimate after it becomes an order
    converted_from_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id", ondelete="SET NULL"))   # set on the order created from an estimate
    signature: Mapped[Optional[str]] = mapped_column(Text)
    estimate_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # Build 75: public estimate approval
    # E5 — estimate extras. After valid_until the customer can't approve online. revision counts the
    # versions sent (history in estimate_revisions); a new one re-opens the customer's decision.
    estimate_valid_until: Mapped[Optional[date]] = mapped_column(Date)
    estimate_revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    estimate_shared_revision: Mapped[Optional[int]] = mapped_column(Integer)   # crf01: the version the customer was last given (sent, or its link copied); none = never shared
    estimate_decline_reason: Mapped[Optional[str]] = mapped_column(Text)   # what the customer wrote when declining
    signature_blob_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("media_blobs.id"))             # client e-signature on accept
    priority: Mapped[int] = mapped_column(Integer, default=0)  # 0=normal 1=urgent 2=VIP
    complaint: Mapped[Optional[str]] = mapped_column(Text)
    diagnosis: Mapped[Optional[str]] = mapped_column(Text)
    internal_notes: Mapped[Optional[str]] = mapped_column(Text)
    # Why a job was cancelled (a value from the "Cancellation reasons" directory), set when the
    # order enters a dropped-group status. Feeds the cancellations-by-reason report.
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(120))
    # mk01 (P3-06): marketing source/campaign/medium, copied from the inquiry or client when the
    # job is made (db/marketing_carry) and never overwritten automatically.
    source: Mapped[Optional[str]] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    medium: Mapped[Optional[str]] = mapped_column(String(60))
    # What the customer still owed when the job was dropped, written off so it isn't left as a
    # debt (balance due and the contact ledger both net it out). Back to 0 when reopened.
    written_off: Mapped[float] = mapped_column(Money(12, 2), default=0.0, server_default="0")
    tech_notes: Mapped[Optional[str]] = mapped_column(Text)   # 144bj: technician's working notes
    conclusion: Mapped[Optional[str]] = mapped_column(Text)   # 144bj: conclusion / client recommendations
    labour_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    parts_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # Build 122: stored money is always in the org base currency. currency_code + fx_rate
    # (units of this currency per 1 base) tell the UI/print layer how to *display* converted
    # amounts; the rate is snapshotted at creation so later rate changes don't alter old docs.
    currency_code: Mapped[Optional[str]] = mapped_column(String(8))
    fx_rate: Mapped[Optional[float]] = mapped_column(Money(18, 8))
    discount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    tax: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    prepayment_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    deposit_amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # requested deposit (e.g. on an estimate) the client can pay via pay-link
    warranty_until: Mapped[Optional[date]] = mapped_column(Date)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    status_entered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now)
    scheduled_for: Mapped[Optional[datetime]] = mapped_column(DateTime)
    scheduled_to: Mapped[Optional[datetime]] = mapped_column(DateTime)  # Phase G compound field
    duration_min: Mapped[int] = mapped_column(Integer, default=60)
    resource_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("resources.id"))  # Phase G
    type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("work_order_types.id"), index=True)
    template_key: Mapped[Optional[str]] = mapped_column(String(30), index=True)  # industry template at creation (null = legacy); historical records keep their own
    custom_data: Mapped[Optional[dict]] = mapped_column(SecretFieldsJSON, default=dict)
    intake_photos: Mapped[Optional[list]] = mapped_column(JSON, default=list)   # Build 144ak: media blob ids documenting device condition at check-in
    # 144dg — {original_blob_id: marked_blob_id}: a marked-up copy of an intake photo. The ORIGINAL
    # (in intake_photos) is never mutated, so the untouched check-in shot survives for disputes.
    intake_markups: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    # gc144g3 — {blob_id: "intake"|"before"|"after"|"damage"}: what a job photo shows, so a
    # before/after pair or a damage shot can be found again (unlabelled photos are just "photos").
    intake_photo_labels: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    # SEC-12 (audit 2026-11-12): the customer tracking link's token is never stored in clear.
    # Lookups compare its SHA-256 (public_token_hash); the token itself is kept only encrypted
    # (public_token_enc, services/crypto) because documents and messages re-print the link. The
    # link stops working N days after the job closes (services/track_links). `public_token` below
    # is the token in clear, as before, for reading, setting (rotate) and comparing in queries.
    # `legacy_public_token` is the old plaintext column, kept for the previous image until the
    # contract release: new code never writes it (always NULL) and only finds links the previous
    # image issued through it (during a deploy or after a rollback).
    legacy_public_token: Mapped[Optional[str]] = mapped_column("public_token", String(40), unique=True, index=True)
    public_token_hash: Mapped[Optional[str]] = mapped_column(String(64))
    public_token_enc: Mapped[Optional[str]] = mapped_column(Text)
    public_token_issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # PR F (audit public.md F4): staff turned this job's link off. Lookup and the automatic sends
    # never mint a new one while it is set; only staff "New link" / "Rotate" clears it.
    public_token_revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    @hybrid_property
    def public_token(self) -> Optional[str]:
        from backend.services.track_links import reveal
        return reveal(self)

    @public_token.inplace.setter
    def _public_token_setter(self, value: Optional[str]) -> None:
        from backend.services.track_links import assign
        assign(self, value)

    @public_token.inplace.comparator
    @classmethod
    def _public_token_comparator(cls):
        from backend.services.track_links import TokenComparator
        return TokenComparator(cls)
    client_msg_unread: Mapped[int] = mapped_column(Integer, default=0)  # 144ba: unread customer messages
    rec_unread: Mapped[int] = mapped_column(Integer, default=0)  # 144bd: unread recommendation decisions (approve/decline)
    barcode: Mapped[Optional[str]] = mapped_column(String(40), default=lambda: _uuid().replace("-", "")[:12].upper())  # Phase F scanner search; 144ei: globally unique via uq_orders_barcode (__table_args__)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True)  # soft-delete: hidden from lists, kept for the owner
    archive_reason: Mapped[Optional[str]] = mapped_column(Text)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    archived_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    # Several items per job: the job an item was split off from ("Split into its own job").
    split_from_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    # "Continue as a linked job": the job this one carries on from (any job, open or closed).
    continued_from_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id", ondelete="SET NULL"), index=True)
    client: Mapped[Optional["Client"]] = relationship(back_populates="orders", foreign_keys=[client_id])
    device: Mapped[Optional["Device"]] = relationship(back_populates="orders", foreign_keys=[device_id])
    location: Mapped["Location"] = relationship(back_populates="orders", foreign_keys=[location_id])
    assigned_to: Mapped[Optional["Employee"]] = relationship(back_populates="assigned_orders", foreign_keys=[assigned_to_id])
    manager: Mapped[Optional["Employee"]] = relationship(foreign_keys=[manager_id])  # 144cp
    # Audit DB-12: a job's lines, status history and comments never go with it. There is no
    # delete-orphan: code that removes a line deletes it explicitly (orders.delete_line), and
    # passive_deletes="all" makes a delete of the job itself fail on the FK instead of
    # silently nulling or removing its money rows.
    lines: Mapped[list["OrderLine"]] = relationship(back_populates="order", foreign_keys="OrderLine.order_id",
                                                    cascade="save-update, merge", passive_deletes="all",
                                                    order_by="(OrderLine.created_at, OrderLine.id)")
    status_logs: Mapped[list["OrderStatusLog"]] = relationship(back_populates="order", cascade="save-update, merge", passive_deletes="all")
    comments: Mapped[list["OrderComment"]] = relationship(back_populates="order", cascade="save-update, merge", passive_deletes="all")
    tasks: Mapped[list["Task"]] = relationship(back_populates="order")
    invoices: Mapped[list["Invoice"]] = relationship(back_populates="order", foreign_keys="Invoice.order_id")

class OrderLine(OrgScoped, Base):
    __tablename__ = "order_lines"
    __table_args__ = (CheckConstraint(_one_of("line_role", ("item", "giftcard", "coupon", "loyalty")),
                                      name="line_role_valid"),)   # FIN-03 (w4s01)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    line_type: Mapped[str] = mapped_column(String(20))  # labour|part|fee
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    description: Mapped[str] = mapped_column(String(500))
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    unit_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    cost_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    kind: Mapped[Optional[str]] = mapped_column(String(20))  # service|product|custom|membership
    technician_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    # Memberships: set by the server only, when a plan covers or discounts this line (the
    # selling line of a plan carries it too). Never accepted from the client.
    membership_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("memberships.id", ondelete="SET NULL"), index=True)
    work_share: Mapped[float] = mapped_column(Money(9, 4), default=1.0)  # for split lines (0.5/0.5)
    # 144av #2 — flat-rate/estimated labour hours we bill, to compare against actual clocked time.
    booked_hours: Mapped[float] = mapped_column(Float, default=0.0)
    # 144av #3 — split one service across techs: [{"employee_id": "...", "share": 0.5}, ...].
    # When set it overrides technician_id/work_share for payroll + time attribution.
    co_technicians: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    pending_stock: Mapped[float] = mapped_column(Money(14, 4), default=0.0)  # qty added without deduction
    warranty_days: Mapped[int] = mapped_column(Integer, default=0)  # per-line client warranty (Phase E)
    discount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    discount_type: Mapped[str] = mapped_column(String(10), default="pct")  # pct|fixed
    discount_paid_by: Mapped[str] = mapped_column(String(10), default="client")  # client|company
    # Who set the discount (stamped by backend/db/actors.py on every path); feeds Tekly Sense Watchdog.
    discount_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    tax_id: Mapped[Optional[str]] = mapped_column(String)
    tax_rate: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    tax_mode: Mapped[str] = mapped_column(String(10), default="imposed")  # included|imposed
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    order: Mapped["Order"] = relationship(back_populates="lines", foreign_keys=[order_id])
    # Several items per job: which of the job's items this line is for (null = the whole job).
    order_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_items.id"), index=True)
    # Kits print as one line (kit1p01). A kit still explodes into these real lines (money, stock,
    # cost, tax stay here); the tags only say which kit a line came from, so customer documents can
    # fold the group (services/kit_print.customer_lines) and a fixed kit price stays locked.
    bundle_group_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    bundle_name: Mapped[Optional[str]] = mapped_column(String(200))
    bundle_print_mode: Mapped[Optional[str]] = mapped_column(String(20))  # itemized|one_line|one_line_includes
    bundle_price_locked: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    bundle_qty: Mapped[Optional[float]] = mapped_column(Money(14, 4))
    bundle_std_price: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    # dbi03: when the line was added. A job's lines are read in this order (Order.lines), with id as
    # the tiebreak; before, they came back in whatever order the database chose. The server default
    # stamps lines inserted by code that doesn't know the column (the previous image).
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now,
                                                           server_default=text("CURRENT_TIMESTAMP"))
    # w4i01 (INV-02): the cost layers this line drew and still holds, {"layers": [{"batch_id",
    # "location_id", "qty"}, ...]} in draw order, so giving units back refills exactly those layers
    # (services/stock_consume). Null on lines drawn before it existed (they restore newest-first).
    stock_draws: Mapped[Optional[dict]] = mapped_column(JSON)
    # FIN-03 (w4s01): what the line is. 'item' = work, parts, fees, discounts; 'giftcard' / 'coupon' /
    # 'loyalty' = a redemption (a negative line plus a ledger row or a coupon use), which only the
    # redeem endpoints write, so a hand-typed "Coupon X" line is never mistaken for one. Nullable
    # until the contract release: on Postgres a line the previous image inserts (NULL) gets its role
    # from the old description rule (trigger fill_line_role); the app treats NULL as 'item'.
    line_role: Mapped[Optional[str]] = mapped_column(String(10), default="item")


ORDER_LINE_ROLES = ("item", "giftcard", "coupon", "loyalty")
REDEMPTION_ROLES = ("giftcard", "coupon", "loyalty")
# w4s01's bridge for the previous image (Postgres only; dropped in the contract release). c1a3: the
# card is matched by its code hash (services/giftcards.code_hash), the same sha256 in SQL.
ORDER_LINE_PG_TRIGGERS = [
    "CREATE OR REPLACE FUNCTION fill_line_role() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.line_role IS "
    "NULL THEN NEW.line_role := CASE WHEN NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND "
    "(coalesce(NEW.total, 0) < 0 OR coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 10) = "
    "'Gift card ' THEN 'giftcard' WHEN NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND "
    "(coalesce(NEW.total, 0) < 0 OR coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 7) = "
    "'Coupon ' THEN 'coupon' WHEN NEW.line_type = 'fee' AND coalesce(NEW.kind, 'custom') = 'custom' AND "
    "(coalesce(NEW.total, 0) < 0 OR coalesce(NEW.unit_price, 0) < 0) AND substr(NEW.description, 1, 16) = "
    "'Loyalty points (' THEN 'loyalty' ELSE 'item' END; IF NEW.line_role = 'giftcard' AND NEW.ref_id IS NULL "
    "THEN NEW.ref_id := (SELECT g.id FROM gift_cards g WHERE g.org_id = NEW.org_id AND g.code_hash = "
    "encode(sha256(convert_to(NEW.org_id || ':' || regexp_replace(upper(substr(NEW.description, 11)), "
    "'[[:space:]-]', '', 'g'), 'UTF8')), 'hex')); END IF; END IF; RETURN NEW; END $$",
    "DROP TRIGGER IF EXISTS fill_line_role ON order_lines",
    "CREATE TRIGGER fill_line_role BEFORE INSERT ON order_lines FOR EACH ROW EXECUTE FUNCTION fill_line_role()",
]
for _sql in ORDER_LINE_PG_TRIGGERS:
    event.listen(OrderLine.__table__, "after_create", DDL(_sql).execute_if(dialect="postgresql"))


class OrderItem(OrgScoped, Base):
    """Several items per job (multi-asset). One row per item the customer left on this job.

    Tenant-scoped twice over: org_id on every row, and every read/write also matches order_id,
    so an item can never be read or attached across shops or jobs. The job's own device stays
    on orders.device_id (item #1 is created for it) so everything that knows one item still works.

    outcome: open | fixed | cant_fix | declined
    """
    __tablename__ = "order_items"
    __table_args__ = (UniqueConstraint("order_id", "asset_id", name="uq_order_items_order_asset"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"))
    asset_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"), index=True)
    label: Mapped[Optional[str]] = mapped_column(String(200))     # for items with no asset record
    complaint: Mapped[Optional[str]] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(20), default="open")
    collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

# 144df — the legacy JSON JobKit model was retired; the Bundle engine (relabelled "Job Kit" in the UI)
# is now the single job-kit concept. Its table is dropped by migration jk144df01.

class OrderStatusLog(OrgScoped, Base):
    __tablename__ = "order_status_logs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    from_status: Mapped[Optional[str]] = mapped_column(String(50))
    to_status: Mapped[str] = mapped_column(String(50))
    changed_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    note: Mapped[Optional[str]] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # "go/<version>" | "web" | None (no request): which app made the change (core/client_source)
    client: Mapped[Optional[str]] = mapped_column(String(32), default=current_client)
    order: Mapped["Order"] = relationship(back_populates="status_logs")

class OrderComment(OrgScoped, Base):
    __tablename__ = "order_comments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    body: Mapped[str] = mapped_column(Text)
    visible_to_client: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    client: Mapped[Optional[str]] = mapped_column(String(32), default=current_client)   # which app (core/client_source)
    order: Mapped["Order"] = relationship(back_populates="comments")

# ─────────────────────────────────────────────
# INVENTORY
# ─────────────────────────────────────────────

class Bundle(OrgScoped, Base):
    """A catalog kit: one pick that explodes into component services/products
    on the order, auto-deducting component stock (Orderry Bundles)."""
    __tablename__ = "bundles"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    price_mode: Mapped[str] = mapped_column(String(10), default="sum")  # sum|fixed
    price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)            # used when fixed
    category_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id"), index=True)  # 144ax
    # How the kit prints for the customer: itemized (default) | one_line | one_line_includes.
    print_mode: Mapped[Optional[str]] = mapped_column(String(20), default="itemized", server_default="itemized")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BundleComponent(OrgScoped, Base):
    __tablename__ = "bundle_components"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    bundle_id: Mapped[str] = mapped_column(String, ForeignKey("bundles.id"), index=True)
    ref_type: Mapped[str] = mapped_column(String(10))  # service|product
    ref_id: Mapped[str] = mapped_column(String)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    # 144db — device-aware kit: when True, this product slot resolves at apply-time to the in-category
    # part that fits the work order's device (the configured ref_id is the fallback / default).
    device_variant: Mapped[bool] = mapped_column(Boolean, default=False)


class Appointment(OrgScoped, Base):
    """An appointment: service duration drives the slot; an employee can't be
    double-booked for overlapping windows."""
    __tablename__ = "appointments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    client_name: Mapped[Optional[str]] = mapped_column(String(200))
    service_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("services.id"))
    service_category_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id"), index=True)
    # 144dr — appointments without an assignee: take the request first, assign the tech
    # later (the repair flow). Nullable now; unassigned appointments show in a dedicated lane.
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    scheduled_for: Mapped[datetime] = mapped_column(DateTime, index=True)
    duration_min: Mapped[int] = mapped_column(Integer, default=60)
    status: Mapped[str] = mapped_column(String(20), default="booked")  # booked|done|canceled|no_show
    note: Mapped[Optional[str]] = mapped_column(Text)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)  # Build 85: appointment → work order
    client_phone: Mapped[Optional[str]] = mapped_column(String(40))                   # Build 85: public appointments
    # H-50: the email the online visitor typed, kept structured (not buried in `note`) so the
    # client made/linked when the booking converts carries it (appointments._appointment_to_order).
    client_email: Mapped[Optional[str]] = mapped_column(String(200))
    # mk02 (P3-07): where an online booking came from (utm tags on the link); passed to the client
    # and the job made from it, never overwriting theirs (services/marketing_source)
    source: Mapped[Optional[str]] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    medium: Mapped[Optional[str]] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # API v2 (bk1): last change, for GET /api/v2/appointments?updated_since= (UTC, like created_at).
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now, onupdate=_now)
    # Build 144bz: DB-level guard against the concurrent-create race — two clients
    # can't both grab the same offered slot for the same technician.
    __table_args__ = (
        Index("uq_appointment_emp_slot", "org_id", "employee_id", "scheduled_for",
              unique=True, sqlite_where=text("status = 'booked'"),
              postgresql_where=text("status = 'booked'")),
    )


class ChatThread(OrgScoped, Base):
    """One conversation with a contact on one channel. Auto-links to the CRM
    client by phone (most recent record wins). Transport is a simulated
    adapter until provider keys exist."""
    __tablename__ = "chat_threads"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    channel: Mapped[str] = mapped_column(String(20), default="whatsapp")  # whatsapp|sms|email
    contact_phone: Mapped[Optional[str]] = mapped_column(String(160), index=True)  # C4: phone, email or social id
    contact_name: Mapped[Optional[str]] = mapped_column(String(200))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    lead_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("leads.id"))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)  # Build 81: chat → work order
    last_message_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # C3: inbox status (new|reply_needed|replied|completed), set by message direction; replied
    # threads auto-complete after 24h. Spam threads sit in their own folder and notify nobody.
    status: Mapped[str] = mapped_column(String(16), default="new", server_default="new")
    last_inbound_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_outbound_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    is_spam: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    spam_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    __table_args__ = (Index("ix_chat_threads_org_status", "org_id", "is_spam", "status"),)


class ChatMessage(OrgScoped, Base):
    __tablename__ = "chat_messages"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    # P2-11: a team note has no thread (it belongs to a job and/or a customer, below), so no
    # thread-based path (send, status, AI draft, Communication tab) ever sees it.
    thread_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("chat_threads.id"))
    direction: Mapped[str] = mapped_column(String(5))  # in|out|note
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    status: Mapped[str] = mapped_column(String(15), default="sent")  # sent|failed|received|system|note
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    external_id: Mapped[Optional[str]] = mapped_column(String(160), index=True)  # C4: provider message id (de-dupe)
    # P2-11 (owner decision D12): message = to/from the customer; note = an internal team note that
    # must never reach the customer. Readers are pinned by tests/test_p2_team_notes.py.
    kind: Mapped[str] = mapped_column(String(10), default="message", server_default="message")
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)    # a note's job
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)  # a note's customer
    # C4: a provider retry racing the first delivery can't store the message twice.
    __table_args__ = (Index("uq_chat_messages_thread_external", "thread_id", "external_id", unique=True),)


class Part(OrgScoped, Base):
    __tablename__ = "parts"
    # Inventory list: filter org_id (parts had no org index before), sort by name.
    __table_args__ = (Index("ix_parts_org_name", "org_id", "name"),
                      # opa: one active product per MPN per org, case-insensitive (backs _checked_mpn;
                      # also the per-org index for MPN scans, which match on lower(mpn))
                      Index("uq_parts_org_mpn_active", "org_id", text("lower(mpn)"), unique=True,
                            sqlite_where=text("active = 1 AND mpn IS NOT NULL"),
                            postgresql_where=text("active AND mpn IS NOT NULL")),
                      # ii144a: one active product per SKU per shop, case-insensitive
                      Index("uq_parts_org_sku_active", "org_id", text("lower(sku)"), unique=True,
                            sqlite_where=text("active = 1 AND sku IS NOT NULL AND sku <> ''"),
                            postgresql_where=text("active AND sku IS NOT NULL AND sku <> ''")))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    sku: Mapped[Optional[str]] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(300))
    brand: Mapped[Optional[str]] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)  # 144av: product description (form)
    default_supplier_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("suppliers.id", ondelete="SET NULL"))  # 144av; 144ep: supplier mirror can be removed -> clear the preference
    category: Mapped[Optional[str]] = mapped_column(String(100))
    cost_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    avg_cost: Mapped[float] = mapped_column(Money(12, 4), default=0.0)  # weighted moving-average cost
    sell_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)   # store / counter price
    repair_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # 144bk: price when used on a work order (0 = fall back to sell_price)
    uom: Mapped[str] = mapped_column(String(10), default="pcs")  # pcs|m|kg|l|hr|set
    barcode: Mapped[Optional[str]] = mapped_column(String(100))
    warranty_days: Mapped[int] = mapped_column(Integer, default=0)  # client warranty (Phase E)
    supplier_warranty_days: Mapped[int] = mapped_column(Integer, default=0)
    min_stock: Mapped[int] = mapped_column(Integer, default=0)
    # build 144aa: default quantity to reorder when raising a PO for this product
    min_order_qty: Mapped[float] = mapped_column(Money(14, 4), default=0)
    # build 144bo: one-shot low-stock alert dedupe — set True when a low-stock alert fires,
    # reset False when a receipt lifts on-hand back above min_stock ("once until restocked").
    low_stock_alerted: Mapped[bool] = mapped_column(Boolean, default=False)
    # ── catalog master (Phase F) ──
    code: Mapped[Optional[str]] = mapped_column(String(100))            # internal article/code, distinct from SKU/barcode
    mpn: Mapped[Optional[str]] = mapped_column(String(64))              # opa: manufacturer part number
    category_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id"), index=True)
    barcode_type: Mapped[str] = mapped_column(String(12), default="code128")  # upca|ean13|ean8|code128|qr
    serialized: Mapped[bool] = mapped_column(Boolean, default=False)    # irreversible once True (Orderry rule)
    expiry_tracking: Mapped[bool] = mapped_column(Boolean, default=False)  # FEFO write-off when on
    # ── Build 76: asset metadata preserved across Asset → Product conversion ──
    template_key: Mapped[Optional[str]] = mapped_column(String(30), index=True)
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"))
    asset_brand: Mapped[Optional[str]] = mapped_column(String(100))
    asset_model: Mapped[Optional[str]] = mapped_column(String(100))
    compatibility_json: Mapped[Optional[dict]] = mapped_column(JSON)
    weight: Mapped[Optional[float]] = mapped_column(Float)              # kg
    dimensions: Mapped[Optional[str]] = mapped_column(String(60))       # "LxWxH" cm
    image_data: Mapped[Optional[str]] = mapped_column(Text)
    image_blob_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("media_blobs.id"), index=True)  # N1: the file guard looks photos up by it
    # ── variants (sizes/colors/configs): a variant is a Part whose parent_id points to the base product ──
    parent_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("parts.id"), index=True)
    variant_attrs: Mapped[Optional[dict]] = mapped_column(JSON)         # {"Size":"L","Color":"Red"}
    # build 144as: values for org custom product fields (Settings → Forms → Products)
    custom_data: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    track_inventory: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    stock_levels: Mapped[list["StockLevel"]] = relationship(back_populates="part", foreign_keys="StockLevel.part_id")
    movements: Mapped[list["StockMovement"]] = relationship(back_populates="part", foreign_keys="StockMovement.part_id")


class Service(OrgScoped, Base):
    """Services & Labors catalog — preset labor items with price + cost.
    Unlike Parts, services carry no stock; they are pure labor revenue."""
    __tablename__ = "services"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(String(2000), default="")     # 144ee
    category: Mapped[Optional[str]] = mapped_column(String(100))  # legacy free-text label
    category_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id"), index=True)  # 144bu: shared category tree
    is_labor: Mapped[bool] = mapped_column(Boolean, default=False)         # 144ee: Labor vs Service (Orderry type)
    unit: Mapped[str] = mapped_column(String(24), default="pc")            # 144ee: unit of measurement
    price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    cost_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    duration_min: Mapped[int] = mapped_column(Integer, default=60)  # drives appointment slot length
    # 144ax G3 — flat-rate labour: bill the booked (standard) hours × this price-as-hourly-rate
    # rather than a flat qty×price. When on, adding the service sets the line qty = booked hours.
    flat_rate: Mapped[bool] = mapped_column(Boolean, default=False)
    warranty_days: Mapped[int] = mapped_column(Integer, default=0)
    barcode: Mapped[Optional[str]] = mapped_column(String(100))
    bookable: Mapped[bool] = mapped_column(Boolean, default=True)          # 144ee: show on public appointment page
    allowed_employee_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)     # 144ek: who can perform (empty = all)
    required_resource_types: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # 144ek: resource types this service needs
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class SavedFilter(OrgScoped, Base):
    """A saved work-order filter combination. Private unless shared with all staff."""
    __tablename__ = "saved_filters"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"))
    name: Mapped[str] = mapped_column(String(150))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class UserPref(OrgScoped, Base):
    """Build 144ca — per-user UI preferences that follow the user across devices
    (e.g. list column layout + saved views). One row per (employee, key)."""
    __tablename__ = "user_prefs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"))
    pref_key: Mapped[str] = mapped_column(String(120))
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    __table_args__ = (
        Index("uq_userpref_emp_key", "employee_id", "pref_key", unique=True),
    )


class AuthToken(Base):
    """Build 144cb — single-use, expiring tokens for account flows that happen
    while logged out: password reset and email verification. Only the SHA-256
    hash of the token is stored, so a database leak can't be replayed. One row is
    consumed (``used_at`` set) the first time it validates."""
    __tablename__ = "auth_tokens"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(20))                     # reset | verify
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), index=True)   # sha256 hex of the raw token
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Invite(OrgScoped, Base):
    """Build 144cc — a pending teammate invitation. An admin creates it with the
    new person's email + role; we email a link carrying a single-use token (only
    its hash is stored). Accepting it creates the Employee with a password the
    invitee chooses. One open invite per (org, email) is enforced in the router."""
    __tablename__ = "invites"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    email: Mapped[str] = mapped_column(String(200))
    name: Mapped[Optional[str]] = mapped_column(String(200))
    role_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("roles.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    invited_by: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PlatformAdmin(Base):
    """Build 144ce — a super-user of the whole platform, NOT tied to any tenant.
    These accounts sign in at the separate /admin portal and can see and manage
    every organisation. Kept in their own table so tenant data and platform-operator
    data never mix."""
    __tablename__ = "platform_admins"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Admin panel sprint 1
    role_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("admin_roles.id"), index=True)       # admin_roles.id; none = owner (legacy)
    token_version: Mapped[int] = mapped_column(Integer, default=0)           # bump = every session ends
    mfa_secret: Mapped[Optional[str]] = mapped_column(Text)                  # encrypted at rest (crypto.encrypt)
    mfa_recovery: Mapped[Optional[str]] = mapped_column(Text)                # JSON of hashed single-use codes
    mfa_enrolled_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    mfa_last_step: Mapped[Optional[int]] = mapped_column(Integer)            # refuse a code twice
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


@event.listens_for(Session, "before_flush")
def _unique_account_ids(session, flush_context, instances):
    """Give each new shop an account ID no other shop has: redraw on a clash with the
    database or with another shop in the same flush. The UNIQUE column stays the
    final guard against a race between two signups."""
    new = [o for o in session.new if isinstance(o, Organisation)]
    if not new:
        return
    from backend.services import account_id as _acct
    taken = set()
    for org in new:
        for _ in range(20):
            if not org.account_id:
                org.account_id = _acct.new_account_id()
            clash = org.account_id in taken or session.execute(
                text("SELECT 1 FROM organisations WHERE account_id = :a"), {"a": org.account_id}).first()
            if not clash:
                break
            org.account_id = None
        else:
            raise RuntimeError("Couldn't find a free account ID")
        taken.add(org.account_id)


class AdminSession(Base):
    """One signed-in admin session. Tokens carry its id; logout, deactivation and a
    password or role change end it on the next request."""
    __tablename__ = "admin_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    admin_id: Mapped[str] = mapped_column(String, ForeignKey("platform_admins.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ip: Mapped[Optional[str]] = mapped_column(String(64))


class AdminRole(Base):
    """What an admin may do (permissions), on which shops (scope), which fields they
    see (field levels) and how far they can go (limits). See services/admin_access.py."""
    __tablename__ = "admin_roles"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    builtin: Mapped[Optional[str]] = mapped_column(String(30))     # owner|sales|account_manager|sales_am|support
    permissions: Mapped[Optional[dict]] = mapped_column(JSON)      # {code: true}; unticked = no
    field_levels: Mapped[Optional[dict]] = mapped_column(JSON)     # {field: hidden|own|shown}
    scope: Mapped[Optional[dict]] = mapped_column(JSON)            # {countries:[..], own_book:bool, stages:[..]}
    limits: Mapped[Optional[dict]] = mapped_column(JSON)           # {max_discount_pct, max_discount_months, max_trial_days}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AdminActionLog(Base):
    """Append-only record of every admin action, allowed or refused. A database trigger
    refuses UPDATE and DELETE, and each row carries a hash of the previous one so any
    tampering shows. Written in the same transaction as the change it records."""
    __tablename__ = "admin_action_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True)
    admin_email: Mapped[Optional[str]] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(60), index=True)
    outcome: Mapped[str] = mapped_column(String(20), default="allowed")    # allowed|refused|requested
    org_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("organisations.id", ondelete="SET NULL"), index=True)
    target: Mapped[Optional[str]] = mapped_column(String(120))
    before: Mapped[Optional[dict]] = mapped_column(JSON)
    after: Mapped[Optional[dict]] = mapped_column(JSON)
    reason: Mapped[Optional[str]] = mapped_column(String(500))
    ip: Mapped[Optional[str]] = mapped_column(String(64))
    prev_hash: Mapped[Optional[str]] = mapped_column(String(64))
    row_hash: Mapped[Optional[str]] = mapped_column(String(64))


# Append-only at the database level. Dev and tests build tables with create_all, so the
# triggers ride on the table's after_create; the Alembic migration installs the same.
ADMIN_LOG_SQLITE_TRIGGERS = [
    "CREATE TRIGGER IF NOT EXISTS admin_action_log_no_update BEFORE UPDATE ON admin_action_log "
    "BEGIN SELECT RAISE(ABORT, 'admin_action_log is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS admin_action_log_no_delete BEFORE DELETE ON admin_action_log "
    "BEGIN SELECT RAISE(ABORT, 'admin_action_log is append-only'); END",
]
ADMIN_LOG_PG_TRIGGERS = [
    "CREATE OR REPLACE FUNCTION admin_action_log_append_only() RETURNS trigger AS $$ "
    "BEGIN RAISE EXCEPTION 'admin_action_log is append-only'; END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS admin_action_log_no_change ON admin_action_log",
    "CREATE TRIGGER admin_action_log_no_change BEFORE UPDATE OR DELETE ON admin_action_log "
    "FOR EACH ROW EXECUTE FUNCTION admin_action_log_append_only()",
]
for _sql in ADMIN_LOG_SQLITE_TRIGGERS:
    event.listen(AdminActionLog.__table__, "after_create", DDL(_sql).execute_if(dialect="sqlite"))
for _sql in ADMIN_LOG_PG_TRIGGERS:
    event.listen(AdminActionLog.__table__, "after_create", DDL(_sql).execute_if(dialect="postgresql"))


class AdminApprovalRequest(OrgScoped, Base):
    """An action over someone's limit, waiting for the owner (e.g. a 30% discount)."""
    __tablename__ = "admin_approval_requests"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    requester_id: Mapped[str] = mapped_column(String, ForeignKey("platform_admins.id"), index=True)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    action: Mapped[str] = mapped_column(String(40))
    payload: Mapped[Optional[dict]] = mapped_column(JSON)
    reason: Mapped[Optional[str]] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="pending")   # pending|approved|declined|expired|cancelled
    decided_by: Mapped[Optional[str]] = mapped_column(String)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AdminShopNote(OrgScoped, Base):
    """A note on a shop's admin timeline (call notes, emails sent, contact)."""
    __tablename__ = "admin_shop_notes"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20), default="note")       # note|call|email
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AdminAssignmentLog(OrgScoped, Base):
    """Who a shop was handed from and to (sales → account manager, someone leaving)."""
    __tablename__ = "admin_assignment_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    from_admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"))
    to_admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"))
    by_admin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("platform_admins.id", ondelete="SET NULL"))
    reason: Mapped[Optional[str]] = mapped_column(String(300))
    at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PlatformCoupon(Base):
    """Build 144ce — a discount code generated in the /admin portal. Optionally
    scoped to a plan. Applying it to a tenant sets that tenant's discount_pct."""
    __tablename__ = "platform_coupons"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    percent: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    plan: Mapped[Optional[str]] = mapped_column(String(50))    # null = any plan
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[Optional[date]] = mapped_column(Date)
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BillingEvent(Base):
    """A Stripe Billing webhook event already applied. The primary key is Stripe's event id,
    so a redelivered event can't be applied twice (the insert fails and the handler stops)."""
    __tablename__ = "billing_events"
    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    type: Mapped[str] = mapped_column(String(80))
    org_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Tax(OrgScoped, Base):
    """A named, reusable tax rate. Mode: included (price already contains it,
    extracted for reporting) or imposed (added on top, shown to customer)."""
    __tablename__ = "taxes"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    rate: Mapped[float] = mapped_column(Money(9, 4), default=0.0)   # percent
    mode: Mapped[str] = mapped_column(String(10), default="imposed")  # included|imposed (aka inclusive|exclusive)
    code: Mapped[Optional[str]] = mapped_column(String(40))               # tax code (e.g. VAT reg)
    name_for_document: Mapped[Optional[str]] = mapped_column(String(100)) # print label if different from name
    location_scope: Mapped[str] = mapped_column(String(10), default="all")  # all|selected
    location_ids: Mapped[Optional[str]] = mapped_column(Text)             # JSON list when scope=selected
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

class ProductBarcode(OrgScoped, Base):
    """ii144a — every barcode a product answers to. A product can have several (a supplier's EAN, a
    repackaged unit's UPC, the shop's own label). `is_main` mirrors `parts.barcode` and is kept in sync
    by services/product_codes.py on every flush; `active` mirrors the product's, so an archived product
    releases its codes. Unique per shop among active rows — another shop's codes never clash."""
    __tablename__ = "product_barcodes"
    # ii144b: unique on the match key, so one GTIN typed as UPC-A on one product and EAN-13 on another clashes
    __table_args__ = (Index("uq_product_barcodes_org_key", "org_id", "match_key", unique=True,
                            sqlite_where=text("active = 1"), postgresql_where=text("active")),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id", ondelete="CASCADE"), index=True)
    barcode: Mapped[str] = mapped_column(String(100))
    barcode_type: Mapped[Optional[str]] = mapped_column(String(12))    # services/barcode_types.TYPES
    match_key: Mapped[str] = mapped_column(String(100))                # scan_codes.match_key: GTIN-14 for GTINs
    is_main: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    part: Mapped["Part"] = relationship()     # many-to-one only: orders the insert after a new product


class StockLevel(OrgScoped, Base):
    """On-hand for one product in one place. ii144a: a row is keyed (product, location, bin) — one row
    per bin, plus one unbinned row per (location, warehouse tag). Read and write it only through
    services/stock_rows.py, which sums and draws across a location's rows."""
    __tablename__ = "stock_levels"
    __table_args__ = (Index("ix_stock_levels_part_location", "part_id", "location_id"),   # phase 4 perf: hot lookup path
                      Index("uq_stock_levels_part_bin", "part_id", "bin_id", unique=True,
                            sqlite_where=text("bin_id IS NOT NULL"), postgresql_where=text("bin_id IS NOT NULL")),
                      Index("uq_stock_levels_part_loc_unbinned", "part_id", "location_id",
                            text("coalesce(warehouse_id, '')"), unique=True,
                            sqlite_where=text("bin_id IS NULL"), postgresql_where=text("bin_id IS NULL")),
                      # Audit DB-07: on-hand and held can't go below zero (draw() is guarded; this is
                      # the backstop for any other writer).
                      CheckConstraint(f"qty_available >= -{STOCK_DUST}", name="qty_available_nonneg"),
                      CheckConstraint(f"qty_reserved >= -{STOCK_DUST}", name="qty_reserved_nonneg"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"), index=True)
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)  # micro-location
    qty_available: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    qty_reserved: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    part: Mapped["Part"] = relationship(back_populates="stock_levels", foreign_keys=[part_id])
    location: Mapped["Location"] = relationship(back_populates="stock_levels", foreign_keys=[location_id])

class StockMovement(OrgScoped, Base):
    __tablename__ = "stock_movements"
    __table_args__ = (Index("ix_stock_movements_part_created", "part_id", "created_at"),   # phase 4 perf: hot lookup path
                      # PERF-09: a shop's movement feed, newest first
                      Index("ix_stock_movements_org_id_created_at", "org_id", "created_at"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"), index=True)
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)  # source/target bin
    movement_type: Mapped[str] = mapped_column(String(30))  # receive|use|return|writeoff|transfer
    qty: Mapped[float] = mapped_column(Money(14, 4))
    unit_cost: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # batch cost price for this movement
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    ref_type: Mapped[Optional[str]] = mapped_column(String(50))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    part: Mapped["Part"] = relationship(back_populates="movements", foreign_keys=[part_id])

class TelephonyConfig(OrgScoped, Base):
    """B7: per-org telephony/VoIP settings. Provider-agnostic; a simulated
    provider works with no external creds so the flow is usable out of the box."""
    __tablename__ = "telephony_config"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True, unique=True)
    provider: Mapped[str] = mapped_column(String(20), default="simulated")  # simulated|twilio|aircall|zadarma
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    caller_id_number: Mapped[Optional[str]] = mapped_column(String(40))
    config: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)  # provider creds ref / numbers
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Tag(OrgScoped, Base):
    """B6: a reusable label attachable to contacts, orders, chats, etc."""
    __tablename__ = "tags"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    color: Mapped[str] = mapped_column(String(20), default="#64748b")
    # Memberships: a tag Tekly adds and removes itself ("Boat Care member"). Staff can't edit,
    # attach or remove a system tag; `source` says what owns it (e.g. "plan:<id>").
    system: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[Optional[str]] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Taggable(OrgScoped, Base):
    """B6: join row — a tag applied to one entity (entity_type + entity_id)."""
    __tablename__ = "taggables"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    tag_id: Mapped[str] = mapped_column(String, ForeignKey("tags.id"))
    entity_type: Mapped[str] = mapped_column(String(20), index=True)  # contact|order|chat
    entity_id: Mapped[str] = mapped_column(String, index=True)
    __table_args__ = (UniqueConstraint("tag_id", "entity_type", "entity_id", name="uq_taggable"),)


class Supplier(OrgScoped, Base):
    __tablename__ = "suppliers"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    contact_name: Mapped[Optional[str]] = mapped_column(String(200))
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(200))
    lead_days: Mapped[int] = mapped_column(Integer, default=3)
    balance: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # what we owe the supplier (credit)
    currency: Mapped[str] = mapped_column(String(8), default="₹")
    # Build 114: link back to the unified Contact (Client) this supplier mirrors, so a
    # contact marked "supplier" and a PO-facing Supplier row stay in sync.
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    purchase_orders: Mapped[list["PurchaseOrder"]] = relationship(back_populates="supplier")

class PurchaseOrder(OrgScoped, Base):
    __tablename__ = "purchase_orders"
    # PO numbers are per shop like order numbers (migration ls144r2): a global unique made the
    # second shop's first PO-00001 a 500.
    __table_args__ = (UniqueConstraint("org_id", "po_number", name="uq_purchase_orders_org_number"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    # NOT NULL since dbi01 (audit DB-14); uq_purchase_orders_org_number leads with it.
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String, ForeignKey("suppliers.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    po_number: Mapped[str] = mapped_column(String(50))
    source_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)  # WO that needs these parts
    status: Mapped[str] = mapped_column(String(30), default="draft")  # RECEIPT state: draft|ordered|partial|received|cancelled (auto, receipt-driven)
    # 144an — manual, configurable WORKFLOW stage (references an OrderStatus key in the
    # 'purchase_order' pipeline). Human-driven and independent of the receipt state above.
    workflow_status: Mapped[Optional[str]] = mapped_column(String(50))
    # 144ap — landed cost: how much freight/charges has already been capitalised into the
    # cost of received units, so a later freight bill only applies the *delta* (recost).
    freight_capitalised: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # 144ar — how PO charges are spread across lines when capitalised into landed cost:
    # value (default, cost-weighted) | qty (per unit) | weight (per kg, uses Part.weight).
    alloc_basis: Mapped[str] = mapped_column(String(10), default="value")
    # 144ar — per-shipment freight already capitalised at receive time (freight billed WITH a
    # partial delivery), tracked separately from PO-level charge recost above.
    shipment_freight: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    on_credit: Mapped[bool] = mapped_column(Boolean, default=False)  # buy on credit → adds to supplier balance
    received_cost: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # cost of goods actually received
    expected_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ordered_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # ── Build 144al: editable PO — supplier document + optional charges ──
    supplier_invoice_no: Mapped[Optional[str]] = mapped_column(String(80))
    supplier_invoice_date: Mapped[Optional[date]] = mapped_column(Date)
    # Build 144aac — three-way match: the amount the supplier actually billed us, matched
    # against what we ordered and what we received.
    supplier_invoice_total: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    # Build 144aj — the supplier's invoice PDF/image, stored as a media blob (evidence for
    # the three-way match).
    supplier_invoice_blob_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("media_blobs.id"), index=True)
    supplier_invoice_name: Mapped[Optional[str]] = mapped_column(String(200))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # optional, customizable charges: [{"label": "Shipping", "amount": 12.5}, ...]
    charges: Mapped[Optional[list]] = mapped_column(JSON)
    # when True, charges are allocated into landed unit cost at receive (else flat expense)
    charges_to_cost: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    supplier: Mapped["Supplier"] = relationship(back_populates="purchase_orders")
    lines: Mapped[list["POLine"]] = relationship(back_populates="po", cascade="save-update, merge", passive_deletes="all")   # DB-12

class POLine(OrgScoped, Base):
    __tablename__ = "po_lines"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    po_id: Mapped[str] = mapped_column(String, ForeignKey("purchase_orders.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    qty_ordered: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    qty_received: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    # B-01: nullable with no default — a blank cost stays NULL (never silently 0), so receiving falls
    # back to the product's last known cost or refuses. A deliberate 0 (free line) is stored as 0.
    unit_cost: Mapped[Optional[float]] = mapped_column(Money(12, 2), nullable=True)
    po: Mapped["PurchaseOrder"] = relationship(back_populates="lines")

# ─────────────────────────────────────────────
# FINANCE
# ─────────────────────────────────────────────
    reserved_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)  # Build 94

class Invoice(OrgScoped, Base):
    __tablename__ = "invoices"
    # Invoices list: filter org_id, sort created_at DESC. One invoice number per shop (migration
    # ls144r4; scripts/find_duplicate_invoice_numbers.py finds legacy clashes).
    __table_args__ = (Index("ix_invoices_org_created", "org_id", "created_at"),
                      UniqueConstraint("org_id", "invoice_number", name="uq_invoices_org_number"),
                      CheckConstraint(f"amount_paid > -{MONEY_DUST}", name="amount_paid_nonneg"),   # DB-07
                      CheckConstraint(f"credited > -{MONEY_DUST}", name="credited_nonneg"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    invoice_number: Mapped[str] = mapped_column(String(50))
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    # 144dr — invoice loop. payer_client_id lets the bill go to a different party
    # (B2B / insurance / fleet); display_mode controls line grouping on the doc.
    payer_client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    display_mode: Mapped[str] = mapped_column(String(12), default="detailed")  # detailed|simplified|one_line
    bundle_display: Mapped[str] = mapped_column(String(12), default="grouped", server_default="grouped")  # grouped|ungrouped
    comment: Mapped[str] = mapped_column(String(1000), default="")              # 144ed: free-text note (Orderry parity)
    auto_drafted: Mapped[bool] = mapped_column(Boolean, default=False)          # created by the on-close automation
    status: Mapped[str] = mapped_column(String(30), default="draft")
    subtotal: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    discount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    tax: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    amount_paid: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # opb — sum of ISSUED credit notes linked to this invoice; balance due = total − paid − credited.
    credited: Mapped[float] = mapped_column(Money(12, 2), default=0.0, server_default="0")
    legal_entity_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("legal_entities.id"))
    issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # When it was first sent to the customer. A sent invoice is locked: it keeps the job lines it
    # billed instead of following later job changes (services/invoice_money).
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # 144if — e-invoicing (in-house UBL 2.1). status: none|issued|cleared|rejected|cancelled.
    einvoice_status: Mapped[str] = mapped_column(String(12), default="none")
    einvoice_number: Mapped[Optional[str]] = mapped_column(String(60))   # fiscal / clearance ref
    einvoice_format: Mapped[Optional[str]] = mapped_column(String(20))   # e.g. ubl2.1
    einvoice_issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    einvoice_xml: Mapped[Optional[str]] = mapped_column(Text)
    # Payment reminders (dunning). Per-invoice reminder state the engine reads to decide whether to
    # keep chasing. opted-out / paused / promised suppress sends; last_* and count are history the
    # invoice drawer shows. All nullable / defaulted so existing invoices upgrade with no backfill.
    payment_promise_date: Mapped[Optional[date]] = mapped_column(Date)
    reminders_paused_until: Mapped[Optional[date]] = mapped_column(Date)
    reminders_opted_out: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    last_reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    reminder_count_sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    order: Mapped[Optional["Order"]] = relationship(back_populates="invoices", foreign_keys=[order_id])
    client: Mapped[Optional["Client"]] = relationship(back_populates="invoices", foreign_keys=[client_id])
    payments: Mapped[list["Payment"]] = relationship(back_populates="invoice", foreign_keys="Payment.invoice_id")
    # Audit DB-12: no delete cascade onto money rows (see Order.lines); lines are removed explicitly.
    order_links: Mapped[list["InvoiceOrder"]] = relationship(
        back_populates="invoice", cascade="save-update, merge", passive_deletes="all")
    lines: Mapped[list["InvoiceLine"]] = relationship(
        foreign_keys="InvoiceLine.invoice_id", cascade="save-update, merge", passive_deletes="all")  # 144ed: free-form invoice lines

class DocumentSignature(OrgScoped, Base):
    """144ig — tamper-evident client e-signature on a document (estimate OR work order).

    Beyond Orderry's bare drawn scribble: we capture the typed name, the drawn image,
    the timestamp, the signer's IP + user agent, and a SHA-256 hash of the exact
    document content the customer saw at sign time (with its total). That record backs
    a downloadable signed-approval certificate that holds up for insurance / fleet /
    B2B disputes across jurisdictions.
    """
    __tablename__ = "document_signatures"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(20), default="estimate")   # estimate|work_order
    decision: Mapped[str] = mapped_column(String(10), default="accept")     # accept|decline
    signer_name: Mapped[Optional[str]] = mapped_column(String(200))
    signature_png: Mapped[Optional[str]] = mapped_column(Text)              # drawn signature data URL
    doc_hash: Mapped[Optional[str]] = mapped_column(String(64))             # sha256 of doc snapshot
    doc_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    currency_code: Mapped[Optional[str]] = mapped_column(String(3))
    signer_ip: Mapped[Optional[str]] = mapped_column(String(64))
    user_agent: Mapped[Optional[str]] = mapped_column(String(300))
    signed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")  # E5: estimate version decided


class EstimateRevision(OrgScoped, Base):
    """E5 — one earlier version of an estimate, kept when staff send a new one or the customer
    approves only some of its lines. The estimate itself always holds the latest version (what the
    customer sees); these rows are the history. ``lines`` is a snapshot: description, qty, unit
    price and total of each line, so later catalog or line edits never rewrite it."""
    __tablename__ = "estimate_revisions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    lines: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    valid_until: Mapped[Optional[date]] = mapped_column(Date)
    deposit_amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    decision: Mapped[Optional[str]] = mapped_column(String(20))       # approved | declined | None (not answered)
    decline_reason: Mapped[Optional[str]] = mapped_column(Text)
    skipped: Mapped[Optional[list]] = mapped_column(JSON, default=list)   # lines the customer left out
    note: Mapped[Optional[str]] = mapped_column(String(500))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_by_name: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class InvoiceOrder(OrgScoped, Base):
    """Build 144du — an invoice can bill several work orders (Orderry parity).
    order_id on Invoice stays the primary/first order for back-compat; this link
    table carries every order the invoice covers, including the primary."""
    __tablename__ = "invoice_orders"
    __table_args__ = (UniqueConstraint("invoice_id", "order_id", name="uq_invoice_order"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    invoice_id: Mapped[str] = mapped_column(String, ForeignKey("invoices.id"))
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    invoice: Mapped["Invoice"] = relationship(back_populates="order_links")

class Payment(OrgScoped, Base):
    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_paid_at", "paid_at"),   # phase 4 perf: hot lookup path
                      # PERF-09: a shop's money reports range its own payments by date
                      Index("ix_payments_org_id_paid_at", "org_id", "paid_at"),
                      # DB-07 (w4s01): money back is a refund row with a positive amount, never a negative payment
                      CheckConstraint("amount >= 0", name="amount_nonneg"),
                      CheckConstraint(_one_of("kind", ("payment", "prepayment", "refund")), name="kind_valid"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    invoice_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    # cash|card|transfer|balance|online|gift_card (FIN-09: a job paid from a gift card; no cashbox,
    # no new money — the card was paid for when it was sold; refunds of it go back to the card)
    method: Mapped[str] = mapped_column(String(50))
    kind: Mapped[str] = mapped_column(String(20), default="payment")  # prepayment|payment|refund
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"), index=True)
    amount: Mapped[float] = mapped_column(Money(12, 2))
    received_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    shift_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("cash_shifts.id"), index=True)
    reference: Mapped[Optional[str]] = mapped_column(String(200))
    provider_ref: Mapped[Optional[str]] = mapped_column(String(120))   # F2: card-reader charge id (pi_… / Square checkout)
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Set when one payment was put on several invoices or jobs: its rows share this id, so staff see
    # one payment. Two payments never share it. Rows from before it was kept have none.
    split_id: Mapped[Optional[str]] = mapped_column(String)
    # Audit DB-11: money rows are voided, never deleted. The refund a kind='refund' row was written
    # for (so a void finds exactly its own rows), and when/who voided it. A voided row stays on
    # record; reads leave it out unless they ask for it (db/soft_void.py). refund_id has no FK:
    # refunds.payment_id already points here, and a cycle can't be created on SQLite.
    refund_id: Mapped[Optional[str]] = mapped_column(String, index=True)
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    voided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    invoice: Mapped["Invoice"] = relationship(back_populates="payments", foreign_keys=[invoice_id])

class CashShift(OrgScoped, Base):
    __tablename__ = "cash_shifts"
    # Audit DB-04: one open drawer per location (open_shift's lock is app-only, a no-op on SQLite).
    __table_args__ = (Index("uq_cash_shifts_open_location", "location_id", unique=True,
                            sqlite_where=text("closed_at IS NULL"), postgresql_where=text("closed_at IS NULL")),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    opened_by_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"))
    opening_float: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    closing_float: Mapped[Optional[Decimal]] = mapped_column(Money(12, 2))
    expected_cash: Mapped[Optional[Decimal]] = mapped_column(Money(12, 2))
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    closed_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)  # who closed (counted) the drawer
    # 144bc — optional denomination breakdowns {"100": 2, "20": 5, ...} captured on open/close.
    open_denoms: Mapped[Optional[dict]] = mapped_column(JSON)
    close_denoms: Mapped[Optional[dict]] = mapped_column(JSON)
    opened_by: Mapped[Optional["Employee"]] = relationship(foreign_keys=[opened_by_id])
    payments: Mapped[list["Payment"]] = relationship(foreign_keys=[Payment.shift_id])


class CashDrawerMovement(OrgScoped, Base):
    """144bc — a manual cash in/out during an open shift (petty cash, bank run, change top-up).
    Each carries a mandatory note so the drawer can be reconciled; feeds expected_cash."""
    __tablename__ = "cash_drawer_movements"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    shift_id: Mapped[str] = mapped_column(String, ForeignKey("cash_shifts.id"), index=True)
    direction: Mapped[str] = mapped_column(String(4))        # in | out
    amount: Mapped[Decimal] = mapped_column(Money(12, 2))
    note: Mapped[str] = mapped_column(String(300))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ProcessorPayout(OrgScoped, Base):
    """144bf — a card/online processor's deposit to the bank (Stripe/Square/SumUp or manual). The
    third reconciliation leg: card payments the shop took, minus fees, should equal what the
    processor actually deposited. A connector will populate this table later; for now it's entered
    by hand. `gross − fee = net`."""
    __tablename__ = "processor_payouts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    provider: Mapped[str] = mapped_column(String(20), default="manual")   # stripe|square|sumup|manual
    payout_date: Mapped[date] = mapped_column(Date, default=date.today)
    gross_amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    fee_amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    net_amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    reference: Mapped[Optional[str]] = mapped_column(String(120))
    note: Mapped[Optional[str]] = mapped_column(String(300))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

class Expense(OrgScoped, Base):
    __tablename__ = "expenses"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    category: Mapped[Optional[str]] = mapped_column(String(100))
    recorded_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    description: Mapped[str] = mapped_column(String(500))
    amount: Mapped[Decimal] = mapped_column(Money(12, 2))
    receipt_url: Mapped[Optional[str]] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    expense_date: Mapped[date] = mapped_column(Date, default=date.today)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


EXPENSE_STATUSES = ("draft", "accrued", "paid")


class Account(OrgScoped, Base):
    """A cashbox/account. Holds a running balance. Its payment_option gates which
    payment methods appear at checkout. Company-scoped (all locations) or per-location."""
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))  # null = company-wide
    name: Mapped[str] = mapped_column(String(120))
    icon: Mapped[str] = mapped_column(String(40), default="wallet")
    payment_option: Mapped[str] = mapped_column(String(20), default="cash")  # cash|cashless|card
    is_company: Mapped[bool] = mapped_column(Boolean, default=False)
    is_virtual: Mapped[bool] = mapped_column(Boolean, default=False)
    balance: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # Build 144cr: an account is denominated in one currency. Null = org base
    # currency. Set at creation and locked afterwards; the balance stays native.
    currency_code: Mapped[Optional[str]] = mapped_column(String(8))
    fee_pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)      # transaction fee %
    fee_fixed: Mapped[float] = mapped_column(Money(12, 2), default=0.0)    # transaction fee fixed
    # The cashbox's Access tab (routers/cash.ACCOUNT_ACTIONS): what may be done with it. Null = all.
    allowed_actions: Mapped[Optional[list]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ConsentLog(OrgScoped, Base):
    """Build 144cs — GDPR proof-of-consent trail. Every grant/withdrawal of a
    client's contact/marketing consent is recorded permanently with who + when
    + source, so the controller can demonstrate lawful basis (GDPR Art. 7(1))."""
    __tablename__ = "consent_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20))     # email|phone|whatsapp|marketing
    granted: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[Optional[str]] = mapped_column(String(60))   # staff|appointment|import|erasure|mobile_verbal
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Currency(OrgScoped, Base):
    """Build 144cr — an additional (non-base) currency the company works with.
    ``rate`` is units of the BASE currency per 1 unit of this currency
    (i.e. ``1 <code> = rate <base>``). Editing the rate appends a history row."""
    __tablename__ = "currencies"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    code: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(8), default="")
    position: Mapped[str] = mapped_column(String(10), default="before")  # before|after
    rate: Mapped[float] = mapped_column(Money(18, 8), default=1.0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class CurrencyRateHistory(OrgScoped, Base):
    """Build 144cr — permanent audit trail of exchange-rate changes."""
    __tablename__ = "currency_rate_history"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    currency_id: Mapped[str] = mapped_column(String, ForeignKey("currencies.id"), index=True)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    rate: Mapped[float] = mapped_column(Money(18, 8))
    changed_by: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class CashFlowItem(OrgScoped, Base):
    """A tag categorising a transaction (Sales, Rent, Payroll, Supplier payment…)."""
    __tablename__ = "cash_flow_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String(120))
    direction: Mapped[str] = mapped_column(String(10), default="income")  # income|expense
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Transaction(OrgScoped, Base):
    """A single money movement against an account. Types: income, expense,
    transfer (paired), invoice_payment, fee. The ledger that feeds all reports."""
    __tablename__ = "transactions"
    # Finance P&L / fee aggregates: filter org_id + txn_type.
    __table_args__ = (Index("ix_transactions_org_type", "org_id", "txn_type"),
                      CheckConstraint(_one_of("status", ("active", "corrected", "deleted")),
                                      name="status_valid"))   # DB-07 (w4s01)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    account_id: Mapped[str] = mapped_column(String, ForeignKey("accounts.id"), index=True)
    txn_type: Mapped[str] = mapped_column(String(20))  # income|expense|transfer|invoice_payment|fee
    amount: Mapped[float] = mapped_column(Money(12, 2))        # signed: + in, - out
    cash_flow_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("cash_flow_items.id"), index=True)
    comment: Mapped[Optional[str]] = mapped_column(String(500))
    ref_type: Mapped[Optional[str]] = mapped_column(String(30))  # order|invoice|sale|manual
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    transfer_pair_id: Mapped[Optional[str]] = mapped_column(String)  # links the two halves of a transfer
    # 144bh: manual cash income/expense on a till during an open shift links here so the drawer's
    # expected cash includes it (sales go through Payment.shift_id; this covers manual till money).
    shift_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("cash_shifts.id"), index=True)
    fx_rate: Mapped[Optional[float]] = mapped_column(Money(18, 8))  # Build 144cr: rate snapshotted on a cross-currency transfer
    is_retroactive: Mapped[bool] = mapped_column(Boolean, default=False)
    actual_date: Mapped[datetime] = mapped_column(DateTime, default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # A1 (parity): money is never silently mutated. A transaction is corrected by
    # posting a signed delta row (reverses_txn_id) and deleted softly (status),
    # so the ledger stays append-only and auditable. balance_after is the running
    # account balance at post time — frozen forever, never recomputed after a
    # later delete/correction (matches Orderry's strikethrough ledger).
    status: Mapped[str] = mapped_column(String(12), default="active", server_default="active")  # active|corrected|deleted
    balance_after: Mapped[Optional[float]] = mapped_column(Money(12, 2))  # frozen snapshot at post time
    reverses_txn_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("transactions.id"), index=True)  # set on a correction delta row
    void_reason: Mapped[Optional[str]] = mapped_column(String(300))
    voided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))

# ─────────────────────────────────────────────
# TASKS & COMMS
# ─────────────────────────────────────────────

# Tasks phase 0: the only statuses a task may hold. "open" (written by automations until now) is
# not one of them; tk01 converted those rows to "todo".
TASK_STATUSES = ("todo", "in_progress", "done", "cancelled")
TASK_CLOSED = ("done", "cancelled")
# Priority is an integer: 0 normal, 1 high, 2 urgent, 3 reserved for a future "critical".
# The legacy words are still accepted on the way in.
TASK_PRIORITY_WORDS = {"low": 0, "normal": 0, "": 0, "high": 1, "urgent": 2, "critical": 3}
TASK_PRIORITY_MAX = 3
# Where a task came from. Automatic sources carry a source_ref so they can't duplicate.
TASK_SOURCES = ("manual", "automation", "inquiry", "missed_call", "go_part_request", "api")


def normalise_task_priority(value) -> int:
    """0-3 from an int, a digit string or a legacy word. ValueError for anything else."""
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError("priority must be 0-3")
    if isinstance(value, (int, float)) and float(value).is_integer():
        n = int(value)
    else:
        txt = str(value).strip().lower()
        if txt in TASK_PRIORITY_WORDS:
            return TASK_PRIORITY_WORDS[txt]
        if not txt.lstrip("-").isdigit():
            raise ValueError("priority must be 0-3 or normal/high/urgent")
        n = int(txt)
    if not 0 <= n <= TASK_PRIORITY_MAX:
        raise ValueError("priority must be 0-3")
    return n


TASK_OVERDUE_PENDING_WHERE = ("archived_at IS NULL AND overdue_alerted_at IS NULL AND due_at IS NOT NULL "
                              "AND status NOT IN ('done', 'cancelled')")


class Task(OrgScoped, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        # One OPEN automatic task per source_ref per shop: repeated status entries, hourly sweeps and
        # concurrent requests can never create a second one (ensure_task inserts behind this).
        Index("uq_tasks_open_source_ref", "org_id", "source_ref", unique=True,
              sqlite_where=text("source_ref IS NOT NULL AND archived_at IS NULL "
                                "AND status NOT IN ('done', 'cancelled')"),
              postgresql_where=text("source_ref IS NOT NULL AND archived_at IS NULL "
                                    "AND status NOT IN ('done', 'cancelled')")),
        # tk02: the list, My day and the counts all filter a shop's live tasks by status and due date.
        Index("ix_tasks_org_live_due", "org_id", "archived_at", "status", "due_at"),
        # tk02: My day's "done today".
        Index("ix_tasks_org_completed", "org_id", "completed_at"),
        # tk02: the overdue sweep reads only open tasks not yet alerted, across shops, by due time.
        Index("ix_tasks_overdue_pending", "due_at",
              sqlite_where=text(TASK_OVERDUE_PENDING_WHERE),
              postgresql_where=text(TASK_OVERDUE_PENDING_WHERE)),
        # tk02: "assigned to me / made by me" (My day, staff visibility). The three arms of that OR
        # each have an index, so Postgres can BitmapOr them instead of filtering the whole shop.
        Index("ix_tasks_org_assignee", "org_id", "assigned_to_id"),
        Index("ix_tasks_org_creator", "org_id", "created_by_id"),
        # assignee_ids is JSON: containment (@>) on its jsonb cast. Postgres only; SQLite matches
        # the quoted id in the JSON text (services/task_visibility.list_has).
        Index("ix_tasks_assignee_ids_gin", text("(assignee_ids::jsonb) jsonb_path_ops"),
              postgresql_using="gin").ddl_if(dialect="postgresql"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[Optional[str]] = mapped_column(Text)
    description_html: Mapped[Optional[str]] = mapped_column(Text)
    assigned_to_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    assignee_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # 144ex: multiple technicians (primary owner stays assigned_to_id)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)   # Build 86
    lead_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("leads.id"), index=True)       # Build 86
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"), index=True)           # Build 86
    parent_task_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("tasks.id"), index=True)            # Build 86: subtasks
    completed_on_time: Mapped[Optional[bool]] = mapped_column(Boolean)  # Build 86: on-time analysis
    status: Mapped[str] = mapped_column(String(30), default="todo")       # TASK_STATUSES
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0")   # tk01: 0 normal, 1 high, 2 urgent, 3 reserved
    source: Mapped[str] = mapped_column(String(30), default="manual", server_default="manual")   # TASK_SOURCES
    source_ref: Mapped[Optional[str]] = mapped_column(String(200))   # e.g. order:<id>:status:<key>:rule:<id>, lead:<id>

    @validates("priority")
    def _priority_int(self, _key, value):
        # Every writer goes through here: automation, inquiries, the legacy missed-call setting
        # ("normal"/"high" in their JSON config) and the API all end up as 0-3.
        return normalise_task_priority(value)

    @validates("status")
    def _status_canonical(self, _key, value):
        if value not in TASK_STATUSES:
            raise ValueError(f"task status must be one of {TASK_STATUSES}, got {value!r}")
        return value
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now, onupdate=_now)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime)   # tk01: soft delete (restore clears it)
    # tk02: when the assignees were told the task is overdue (once); cleared when due_at moves later.
    overdue_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # G2: recurrence engine
    recurrence_rule: Mapped[Optional[str]] = mapped_column(Text)
    recurrence_parent_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("tasks.id"), index=True)
    recurrence_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    assigned_employee: Mapped[Optional["Employee"]] = relationship(back_populates="tasks", foreign_keys=[assigned_to_id])
    order: Mapped[Optional["Order"]] = relationship(back_populates="tasks")


class TaskTemplate(OrgScoped, Base):
    __tablename__ = "task_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    owner_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[Optional[str]] = mapped_column(Text)
    description_html: Mapped[Optional[str]] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"), index=True)
    assignee_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now, onupdate=_now)


class NotificationTemplate(OrgScoped, Base):
    __tablename__ = "notification_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    channel: Mapped[str] = mapped_column(String(30))  # sms|email|whatsapp
    trigger_event: Mapped[str] = mapped_column(String(100))  # status_change|order_created
    trigger_status: Mapped[Optional[str]] = mapped_column(String(50))  # which status fires it
    name: Mapped[Optional[str]] = mapped_column(String(150))
    subject: Mapped[Optional[str]] = mapped_column(String(300))
    body_template: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class NotificationRule(OrgScoped, Base):
    """Build 80 — an external-notification rule.

    Orderry configures notifications per module as *rules*, not just templates:
    pick the event, the channel and template, and optionally delay the send, hold
    it to working hours, scope it to a location, or fire it a fixed interval
    *before* a scheduled appointment. This model is that rule; NotificationTemplate
    remains the message body it renders.
    """
    __tablename__ = "notification_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    module: Mapped[str] = mapped_column(String(16), default="order")   # order|lead|appointment|task|contact
    # 144jb: who the rule notifies — the client (external) or staff (internal:
    # the order's assignee + manager). Orderry keeps External and Internal
    # notifications as two separate settings pages; one engine powers both here.
    scope: Mapped[str] = mapped_column(String(10), default="client")   # client|staff
    # 144jb: for module="order", scope a rule to Jobs vs Estimates (Orderry splits
    # these). None = applies to every order record type.
    record_type: Mapped[Optional[str]] = mapped_column(String(20))     # work_order|estimate|None
    event: Mapped[str] = mapped_column(String(24))                     # created|status_changed|closed|reminder
    trigger_status_key: Mapped[Optional[str]] = mapped_column(String(60))
    channel: Mapped[str] = mapped_column(String(16), default="email")  # email|sms|whatsapp
    template_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("notification_templates.id"))
    delay_min: Mapped[int] = mapped_column(Integer, default=0)         # send N minutes after the event
    working_hours_only: Mapped[bool] = mapped_column(Boolean, default=False)
    chat_first: Mapped[bool] = mapped_column(Boolean, default=False)      # try the client's latest chat channel before the configured one
    reminder_offset_min: Mapped[int] = mapped_column(Integer, default=0)  # for event=reminder: N min before scheduled_for
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Invoice payment reminders (dunning). A rule with anchor="invoice_due" (module="invoice",
    # event="invoice_due") fires a fixed signed number of days from an invoice's due date, for as
    # long as it stays unpaid — a separate path from appointment reminders (reminder_offset_min),
    # which anchor off an order's scheduled_for. offset_days is signed: 0 = on due, +3 = three days
    # past due. Defaults leave every existing order/appointment rule anchor="event" and unchanged.
    anchor: Mapped[str] = mapped_column(String(20), default="event", server_default="event")  # event|invoice_due
    offset_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    repeat_mode: Mapped[str] = mapped_column(String(10), default="once", server_default="once")  # once|repeating
    repeat_interval_days: Mapped[Optional[int]] = mapped_column(Integer)
    max_sends: Mapped[Optional[int]] = mapped_column(Integer)   # once is additionally capped at 1
    send_time_of_day: Mapped[str] = mapped_column(String(5), default="09:00", server_default="09:00")  # shop-local wall clock
    min_balance_threshold: Mapped[float] = mapped_column(Money(12, 2), default=0.0, server_default="0")
    suppress_on_partial: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    preset: Mapped[Optional[str]] = mapped_column(String(20))   # e.g. "b2b_net30" tags a rule group
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class WorkOrderType(OrgScoped, Base):
    """A work-order template: Repair, Warranty, Rental, etc.
    Each type has its own set of custom fields and an initial status."""
    __tablename__ = "work_order_types"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str] = mapped_column(String(20), default="#4f8ef7")
    initial_status: Mapped[str] = mapped_column(String(50), default="new")
    default_asset_type: Mapped[str] = mapped_column(String(50), default="Device")  # Device|Vehicle|Tool|Appliance
    sched_default_duration: Mapped[int] = mapped_column(Integer, default=60)  # Phase G
    sched_required: Mapped[bool] = mapped_column(Boolean, default=False)  # Phase G: "Scheduled for" mandatory
    requires_signature: Mapped[bool] = mapped_column(Boolean, default=False)  # gate completion on signature
    requires_checklist: Mapped[bool] = mapped_column(Boolean, default=False)  # gate completion on required checklist items
    required_skills: Mapped[Optional[list]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class InsightCard(OrgScoped, Base):
    """Build 144ay — a saved Company Insights card (diagram or trend).
    Configuration only; the data is aggregated live on read."""
    __tablename__ = "insight_cards"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12), default="diagram")   # diagram | trend
    subject: Mapped[str] = mapped_column(String(40))                   # closed_orders | sales | payments
    metric: Mapped[str] = mapped_column(String(40), default="amount")  # count | amount | gross_profit | avg
    group_by: Mapped[Optional[str]] = mapped_column(String(40))        # type|seller|method|location|status_group|month|quarter
    period: Mapped[str] = mapped_column(String(20), default="30d")     # 30d | 24w | 24m (trend) / range key (diagram)
    view: Mapped[str] = mapped_column(String(12), default="chart")     # chart | table (diagram)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class CustomField(OrgScoped, Base):
    """A configurable field. May belong to a work-order TYPE (type_id set)
    or to a generic entity (client/device) when type_id is null."""
    __tablename__ = "custom_fields"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("work_order_types.id"))
    entity_type: Mapped[str] = mapped_column(String(50))  # order|client|device
    field_key: Mapped[str] = mapped_column(String(100))
    field_label: Mapped[str] = mapped_column(String(200))
    field_type: Mapped[str] = mapped_column(String(30))  # text|textarea|number|select|date|bool|header
    # 144hi — bind a select/multiselect's options to a Directory (by key) instead of a static list
    directory_key: Mapped[Optional[str]] = mapped_column(String(60))
    # 144hj — cascade: filter this directory field's options to children of another field's value
    parent_field_key: Mapped[Optional[str]] = mapped_column(String(100))
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    # build 144at: Orderry "Disable editing after creating" — value is set on create then read-only
    lock_after_create: Mapped[bool] = mapped_column(Boolean, default=False)
    # 144gp Phase C — surface this field's value on printouts / the customer portal
    show_on_print: Mapped[bool] = mapped_column(Boolean, default=False)
    # Forms step 2 — "Shows on": the work order screen (job card) and the customer portal / tracking page
    show_on_job_card: Mapped[bool] = mapped_column(Boolean, default=True)
    show_in_portal: Mapped[bool] = mapped_column(Boolean, default=False)
    # Self check-in: ask this field on the customer's check-in page (customer-facing fields only)
    ask_at_checkin: Mapped[bool] = mapped_column(Boolean, default=False)
    # 144gq — auto-fill source: "asset.<attr>" (from the linked device) or
    # "last_order.<field_key>" (from the client's most recent order). Pre-fills on open.
    autofill_source: Mapped[Optional[str]] = mapped_column(String(80))
    # 144gr — field-gates-status: when this field's value matches, block entering
    # `gate_status_key` until it clears (shared trigger vocabulary with upsell).
    gate_status_key: Mapped[Optional[str]] = mapped_column(String(50))
    gate_comparator: Mapped[Optional[str]] = mapped_column(String(6))   # is|is_not|lt|gt
    gate_value: Mapped[Optional[str]] = mapped_column(String(200))
    gate_threshold: Mapped[Optional[float]] = mapped_column(Float)
    placeholder: Mapped[Optional[str]] = mapped_column(String(200))
    options: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # 144gp — conditional visibility: show this field only when another field on the
    # same form matches. One condition, one operator (Smart Fields spec, Phase A).
    show_when_field_key: Mapped[Optional[str]] = mapped_column(String(100))
    show_when_op: Mapped[Optional[str]] = mapped_column(String(10))   # is|is_not|gt|lt|filled
    show_when_value: Mapped[Optional[str]] = mapped_column(String(200))
    # 144gp Phase B — action rule: a field value can auto-draft an upsell through the
    # same shared surface as checklist items. One rule per field.
    upsell_ref_id: Mapped[Optional[str]] = mapped_column(String)
    upsell_kind: Mapped[Optional[str]] = mapped_column(String(20))         # service|product|custom
    upsell_price: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    upsell_comparator: Mapped[Optional[str]] = mapped_column(String(6))    # is|is_not|lt|gt
    upsell_value: Mapped[Optional[str]] = mapped_column(String(200))       # match value (is/is_not)
    upsell_threshold: Mapped[Optional[float]] = mapped_column(Float)       # numeric (lt/gt)

class FormLayout(OrgScoped, Base):
    """144da — Forms Editor system-field layout. One row per (org, entity, type_id).
    `data` holds the ordered system-field settings: [{key, visible, required, sort}].
    Entities: order|invoice|contact|product|vehicle. type_id only used for order."""
    __tablename__ = "form_layouts"
    __table_args__ = (UniqueConstraint("org_id", "entity", "type_id", name="uq_form_layout"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    entity: Mapped[str] = mapped_column(String(32))
    type_id: Mapped[Optional[str]] = mapped_column(String)  # work-order type (nullable); '' for none
    data: Mapped[Optional[list]] = mapped_column(JSON, default=list)

class AuditLog(OrgScoped, Base):
    """The shop's activity log: one row per change, whatever made it (backend/db/activity.py
    records every ORM change centrally; services/audit.record adds the curated business rows).
    Append-only: a database trigger refuses UPDATE (and on Postgres DELETE and TRUNCATE, except
    retention and the shop purge, see AUDIT_LOG_PG_TRIGGERS)."""
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_org_created", "org_id", "created_at"),   # phase 4 perf: hot lookup path
        Index("ix_audit_log_org_loc_created", "org_id", "location_id", "created_at"),
        Index("ix_audit_log_org_entity", "org_id", "entity_type", "entity_id", "created_at"),
        Index("ix_audit_log_org_actor_created", "org_id", "actor_id", "created_at"),
        Index("ix_audit_log_api_key", "api_key_id"),
        Index("ix_audit_log_request_id", "request_id"),   # F1: one bulk run's rows (p1b01)
        CheckConstraint("actor_type IN ('staff','api_key','webhook','system','admin','customer')",
                        name="actor_type_valid"),
        CheckConstraint("source IN ('staff','api','webhook','system','admin','public')",
                        name="source_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[Optional[str]] = mapped_column(String)
    diff: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    client: Mapped[Optional[str]] = mapped_column(String(32), default=current_client)   # which app (core/client_source)
    # al1a1: who and where (db/activity.context_columns). No FK on api_key_id / location_id: a key
    # or location can be deleted, and ON DELETE SET NULL would UPDATE an append-only row.
    actor_type: Mapped[str] = mapped_column(String(16), default="staff", server_default="staff")
    api_key_id: Mapped[Optional[str]] = mapped_column(String)
    source: Mapped[str] = mapped_column(String(16), default="staff", server_default="staff")
    source_detail: Mapped[Optional[str]] = mapped_column(String(60))     # provider or job name
    location_id: Mapped[Optional[str]] = mapped_column(String)           # NULL = shop-wide
    subject: Mapped[Optional[str]] = mapped_column(String(120))          # "#1234", snapshotted
    before: Mapped[Optional[dict]] = mapped_column(JSON)
    after: Mapped[Optional[dict]] = mapped_column(JSON)
    reason: Mapped[Optional[str]] = mapped_column(String(500))
    approver_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    ip: Mapped[Optional[str]] = mapped_column(String(64))
    user_agent: Mapped[Optional[str]] = mapped_column(String(300))
    request_id: Mapped[Optional[str]] = mapped_column(String(64))
    pay_keys: Mapped[Optional[list]] = mapped_column(JSON)              # keys holding pay; ["*"] = all


# Append-only (al1a1). Dev and tests build tables with create_all, so the triggers ride on the
# table's after_create; the Alembic migration installs the same. SQLite can't see a per-transaction
# flag, so there only UPDATE is refused; Postgres also refuses DELETE and TRUNCATE, except a DELETE
# by retention (rows older than its 30-day minimum) or by the shop purge (an offboarded shop), each
# of which sets the transaction-local flag tekly.audit_purge first.
AUDIT_LOG_SQLITE_TRIGGERS = [
    "CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log "
    "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END",
]
AUDIT_LOG_PG_TRIGGERS = [
    "CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$ "
    "BEGIN "
    "IF TG_OP = 'DELETE' THEN "
    "IF current_setting('tekly.audit_purge', true) = 'retention' "
    "AND OLD.created_at < (now() AT TIME ZONE 'utc') - interval '30 days' THEN RETURN OLD; END IF; "
    "IF current_setting('tekly.audit_purge', true) = 'shop' AND EXISTS ("
    "SELECT 1 FROM organisations o WHERE o.id = OLD.org_id AND o.offboarded_at IS NOT NULL) "
    "THEN RETURN OLD; END IF; "
    "END IF; "
    "RAISE EXCEPTION 'audit_log is append-only'; "
    "END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
    "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
    "FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()",
    "CREATE OR REPLACE FUNCTION audit_log_no_truncate() RETURNS trigger AS $$ "
    "BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql",
    "DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log",
    "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
    "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_no_truncate()",
]
for _sql in AUDIT_LOG_SQLITE_TRIGGERS:
    event.listen(AuditLog.__table__, "after_create", DDL(_sql).execute_if(dialect="sqlite"))
for _sql in AUDIT_LOG_PG_TRIGGERS:
    event.listen(AuditLog.__table__, "after_create", DDL(_sql).execute_if(dialect="postgresql"))
from backend.db.activity import fill_audit_context as _fill_audit_context  # noqa: E402

event.listen(AuditLog, "before_insert", _fill_audit_context)


class EventFeedItem(OrgScoped, Base):
    """Polymorphic event feed — attaches to a work order OR a client.

    item_type: comment | photo | signature | file | system
    visibility: private | client  (client = shown on public order page)
    """
    __tablename__ = "event_feed_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(20))   # order | client
    entity_id: Mapped[str] = mapped_column(String, index=True)
    item_type: Mapped[str] = mapped_column(String(20))     # comment|photo|signature|file|system
    body: Mapped[Optional[str]] = mapped_column(Text)       # comment text / system message
    # For photo/signature/file: data URL or base64 payload kept inline for the demo
    media_data: Mapped[Optional[str]] = mapped_column(Text)
    media_blob_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("media_blobs.id"), index=True)
    media_name: Mapped[Optional[str]] = mapped_column(String(300))
    media_mime: Mapped[Optional[str]] = mapped_column(String(100))
    visibility: Mapped[str] = mapped_column(String(20), default="private")
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    author_name: Mapped[Optional[str]] = mapped_column(String(200))
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Recommendation(OrgScoped, Base):
    """Build 144bd — upsell / recommended service or product on a work order.

    Anyone internal (role perm ``can_recommend``, default-allow) drafts an item;
    it stays staff-only (status=draft) until published to the customer (status=sent).
    The customer approves single or multiple items on the track/portal page; an
    approved item auto-creates the matching OrderLine so it flows into billing.

    status:  draft (internal) | sent (published to client) | approved | declined
    kind:    service | product | custom   (drives the created OrderLine's type)
    """
    __tablename__ = "recommendations"
    __table_args__ = (Index("ix_recommendations_org_remind_after", "org_id", "remind_after"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    note: Mapped[Optional[str]] = mapped_column(Text)          # "why we recommend this"
    kind: Mapped[str] = mapped_column(String(20), default="custom")   # service|product|custom
    ref_id: Mapped[Optional[str]] = mapped_column(String)      # linked service/product id
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    unit_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    media_data: Mapped[Optional[str]] = mapped_column(Text)    # inline photo proof (data URL)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    order_line_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_lines.id", ondelete="SET NULL"), index=True)  # set once approved
    # Several items per job: which of the job's items this is for (null = the whole job).
    order_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_items.id"), index=True)
    urgency: Mapped[Optional[str]] = mapped_column(String(10))          # now | soon | None (plain words on the page)
    decline_reason: Mapped[Optional[str]] = mapped_column(String(20))   # not_now (deferred, raise again later) | not_needed
    remind_after: Mapped[Optional[date]] = mapped_column(Date)          # set when the customer says "not now"
    decided_by_name: Mapped[Optional[str]] = mapped_column(String(200)) # name typed when confirming
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | checklist
    source_ref_id: Mapped[Optional[str]] = mapped_column(String)  # e.g. order_checklist_item id (idempotency + attribution)
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    author_name: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class InvoiceLine(OrgScoped, Base):
    """Lets one invoice bill a SUBSET of an order's lines (multi-invoice per order),
    OR carry a free-form catalog/manual line (Build 144ed — Orderry-style "Add
    labors, services, products" on the invoice itself). When ``order_line_id`` is
    null the row is a free line authored on the invoice; ``kind`` records what it
    is (service|product|labor|custom) and ``source_id`` the catalog item it came
    from (null for a hand-typed line)."""
    __tablename__ = "invoice_lines"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    invoice_id: Mapped[str] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    order_line_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_lines.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="custom")            # 144ed
    source_id: Mapped[Optional[str]] = mapped_column(String)                    # 144ed: catalog ref
    sort_order: Mapped[int] = mapped_column(Integer, default=0)                 # 144ed
    description: Mapped[str] = mapped_column(String(500), default="")
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    unit_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)


class StatusTransition(OrgScoped, Base):
    """Allowed status moves (from -> to), optionally restricted to a role."""
    __tablename__ = "status_transitions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    from_status_id: Mapped[str] = mapped_column(String, ForeignKey("order_statuses.id"))
    to_status_id: Mapped[str] = mapped_column(String, ForeignKey("order_statuses.id"))
    role_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("roles.id"))  # null = all roles


class AssetMovement(OrgScoped, Base):
    """Logs an asset moving between warehouses/zones, usually driven by a status change.

    Build 120: also used as the asset's lifecycle log — ``event_type`` distinguishes a
    zone move (the original use) from a transfer, write-off, ownership change or creation,
    and ``note``/``created_by_id`` capture who did it and why, so the History tab shows a
    full audit trail with dates, users and detail.
    """
    __tablename__ = "asset_movements"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    asset_id: Mapped[str] = mapped_column(String, ForeignKey("devices.id"), index=True)
    from_zone: Mapped[Optional[str]] = mapped_column(String(60))
    to_zone: Mapped[Optional[str]] = mapped_column(String(60))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    status_key: Mapped[Optional[str]] = mapped_column(String(50))
    # Build 120 lifecycle-log fields
    event_type: Mapped[Optional[str]] = mapped_column(String(24))  # zone|transfer|writeoff|owner|create|number|merge
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    moved_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class StockReservation(OrgScoped, Base):
    """Reserves stock for an order. Reserved qty is excluded from available."""
    __tablename__ = "stock_reservations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    released: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Warehouse(OrgScoped, Base):
    """Build 84 — a warehouse is a first-class entity (Settings → Warehouses).

    Orderry separates two parallel worlds and Tekly now does the same:
      * `kind="product"` — shop inventory (parts, materials, goods for sale).
      * `kind="asset"`   — the physical items being serviced/tracked. Every client
        and employee gets one automatically; the company gets a global one plus
        internal staging warehouses ("Pending repair", "Ready for pickup") and
        external ones for contractors.

    `scope` decides reach: a `location` warehouse is usable only from the location
    it belongs to; a `company` warehouse is usable from any location.

    Locations still exist — a warehouse lives *at* a location — but stock is now
    addressed by warehouse. Each location keeps one default product warehouse so
    every existing `location_id` call site still resolves (compatibility shim).
    """
    __tablename__ = "warehouses"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10), default="product")   # product|asset
    scope: Mapped[str] = mapped_column(String(10), default="location")  # location|company
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"), index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)   # the location's implicit warehouse
    # ── asset warehouses (Build 90) ──────────────────────────────────────────
    asset_role: Mapped[Optional[str]] = mapped_column(String(16))      # client|employee|internal|external|company
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    system_key: Mapped[Optional[str]] = mapped_column(String(30), index=True)  # pending_repair|ready_for_pickup
    # ── allowed actions (Build 89) ───────────────────────────────────────────
    allowed_actions: Mapped[Optional[dict]] = mapped_column(
        JSON, default=lambda: ["post", "writeoff", "transfer", "sell", "stocktake"])
    # ii144c: where stock received without a bin lands (Settings → Bins, "Default")
    default_bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id", ondelete="SET NULL",
                                                                             use_alter=True, name="fk_warehouses_default_bin"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # soft-delete → restorable
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class WarehouseAccess(OrgScoped, Base):
    """Build 89 — per-employee, per-warehouse permissions. Overrides the role's
    warehouse scope: an employee may be allowed to post here but not write off."""
    __tablename__ = "warehouse_access"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    warehouse_id: Mapped[str] = mapped_column(String, ForeignKey("warehouses.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    actions: Mapped[Optional[dict]] = mapped_column(JSON, default=list)  # subset of allowed_actions
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class StorageBin(OrgScoped, Base):
    """Bin-level (micro-location) storage within a warehouse (Orderry "bin locations").
    A warehouse divides into zones/shelves, and each bin is the smallest pick unit
    (e.g. A1, B2, C18H036). Bins carry a barcode for scan-based posting/stocktake."""
    __tablename__ = "storage_bins"
    # ii144a: bin name unique per warehouse (case-insensitive), bin code unique per shop — active bins only
    __table_args__ = (Index("uq_storage_bins_name", "location_id", text("coalesce(warehouse_id, '')"),
                            text("lower(name)"), unique=True,
                            sqlite_where=text("active = 1"), postgresql_where=text("active")),
                      Index("uq_storage_bins_barcode", "org_id", "barcode", unique=True,
                            sqlite_where=text("active = 1 AND barcode IS NOT NULL"),
                            postgresql_where=text("active AND barcode IS NOT NULL")),
                      # DB-16 release 1 (w4s01): one default bin per warehouse
                      Index("uq_storage_bins_default_warehouse", "warehouse_id", unique=True,
                            sqlite_where=text("is_default"), postgresql_where=text("is_default")))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))  # the warehouse
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    name: Mapped[str] = mapped_column(String(60))               # e.g. "A001" / "C18H036"
    zone: Mapped[Optional[str]] = mapped_column(String(40))      # section / area
    shelf: Mapped[Optional[str]] = mapped_column(String(40))     # stand / shelf / row
    bin_number: Mapped[Optional[str]] = mapped_column(String(40))
    barcode: Mapped[Optional[str]] = mapped_column(String(60), index=True)   # ii144a: from the bin template (routers/bins.py)
    barcode_type: Mapped[Optional[str]] = mapped_column(String(12))   # ii144b: how the bin label prints it (default Code 128)
    max_weight_capacity: Mapped[float] = mapped_column(Float, default=0.0)  # kg, 0 = unlimited
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # DB-16 release 1 (w4s01): this bin is its warehouse's default. Kept equal to
    # warehouses.default_bin_id by the triggers below (the app still writes default_bin_id); release 2
    # moves the app onto this flag and drops the FK that makes the warehouses <-> bins cycle.
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


_BIN_CLEAR = ("UPDATE storage_bins SET is_default = {f} WHERE warehouse_id = NEW.id AND is_default "
              "AND id {ne} NEW.default_bin_id")
_BIN_PUT = ("UPDATE storage_bins SET is_default = {t} WHERE id = NEW.default_bin_id AND warehouse_id = NEW.id "
            "AND NOT is_default")
_BIN_MOVED = ("UPDATE storage_bins SET is_default = EXISTS (SELECT 1 FROM warehouses w WHERE w.id = "
              "NEW.warehouse_id AND w.default_bin_id = NEW.id) WHERE id = NEW.id")
STORAGE_BIN_TRIGGERS = {
    "sqlite": [
        "CREATE TRIGGER IF NOT EXISTS warehouses_sync_default_bin AFTER UPDATE OF default_bin_id ON warehouses "
        f"BEGIN {_BIN_CLEAR.format(f='0', ne='IS NOT')}; {_BIN_PUT.format(t='1')}; END",
        "CREATE TRIGGER IF NOT EXISTS warehouses_sync_default_bin_ins AFTER INSERT ON warehouses "
        f"BEGIN {_BIN_CLEAR.format(f='0', ne='IS NOT')}; {_BIN_PUT.format(t='1')}; END",
        "CREATE TRIGGER IF NOT EXISTS storage_bins_sync_default AFTER UPDATE OF warehouse_id ON storage_bins "
        f"BEGIN {_BIN_MOVED}; END",
    ],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION warehouses_sync_default_bin() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        f"{_BIN_CLEAR.format(f='false', ne='IS DISTINCT FROM')}; {_BIN_PUT.format(t='true')}; RETURN NEW; END $$",
        "DROP TRIGGER IF EXISTS warehouses_sync_default_bin ON warehouses",
        "CREATE TRIGGER warehouses_sync_default_bin AFTER INSERT OR UPDATE OF default_bin_id ON warehouses "
        "FOR EACH ROW EXECUTE FUNCTION warehouses_sync_default_bin()",
        "CREATE OR REPLACE FUNCTION storage_bins_sync_default() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        f"IF NEW.warehouse_id IS DISTINCT FROM OLD.warehouse_id THEN {_BIN_MOVED}; END IF; RETURN NEW; END $$",
        "DROP TRIGGER IF EXISTS storage_bins_sync_default ON storage_bins",
        "CREATE TRIGGER storage_bins_sync_default AFTER UPDATE OF warehouse_id ON storage_bins "
        "FOR EACH ROW EXECUTE FUNCTION storage_bins_sync_default()",
    ],
}
for _dialect, _stmts in STORAGE_BIN_TRIGGERS.items():
    for _sql in _stmts:
        event.listen(StorageBin.__table__, "after_create", DDL(_sql).execute_if(dialect=_dialect))


# ════════ Payroll & Commissions (Mandate 1) ════════

class CommissionRule(OrgScoped, Base):
    """A payroll commission rule. Triggers on an event and pays a flat amount or
    a percentage. Percentage basis can be the line total or the margin
    (price − moving-average cost). Optional category override + seniority
    coefficient multiply the result."""
    __tablename__ = "commission_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))  # None = applies to all
    name: Mapped[str] = mapped_column(String(120), default="Commission")
    event: Mapped[str] = mapped_column(String(30))  # order_created|order_closed|labor_performed|product_sold
    calc_type: Mapped[str] = mapped_column(String(10), default="percent")  # percent|flat
    percent_basis: Mapped[str] = mapped_column(String(10), default="total")  # total|margin
    amount: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)  # % (0-100) or flat money
    coefficient: Mapped[Numeric] = mapped_column(Money(8, 4), default=1)  # seniority multiplier
    category: Mapped[Optional[str]] = mapped_column(String(120))  # optional product/labor category override
    # ── Build 70: rule conditions & timing ────────────────────────────────
    wo_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("work_order_types.id"))
    calc_timing: Mapped[str] = mapped_column(String(12), default="on_close")   # on_close|immediately|on_status
    trigger_status_key: Mapped[Optional[str]] = mapped_column(String(60))
    term_condition: Mapped[str] = mapped_column(String(10), default="any")      # any|on_time|overdue|urgent
    cancel_if_deleted: Mapped[bool] = mapped_column(Boolean, default=True)
    # ── Build 72: exceptional-commission priority (product → category → profile)
    rule_level: Mapped[str] = mapped_column(String(16), default="generic")      # generic|product|category|service|profile
    product_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("parts.id"))
    service_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("services.id"))  # 144ef: service-level exceptional commission
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class EmployeeCoefficient(OrgScoped, Base):
    """Build 72 — per-employee seniority coefficient scoped to a product, service,
    or category, applied on top of exceptional commissions. Separate coefficients
    can apply in the work-order vs the sales context (Orderry)."""
    __tablename__ = "employee_coefficients"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    scope_type: Mapped[str] = mapped_column(String(20))   # product|service|product_category|service_category
    scope_ref: Mapped[str] = mapped_column(String(160))   # part id or category name
    context: Mapped[str] = mapped_column(String(10), default="order")  # order|sales
    coefficient: Mapped[Numeric] = mapped_column(Money(8, 4), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class WorkSchedule(OrgScoped, Base):
    """Build 73 — a planned entry on an employee's work calendar: a shift with
    start/end minutes-of-day, or a whole-day absence. Payroll runs off actual
    timesheets (TimeEntry); this is the plan the timesheet is compared against."""
    __tablename__ = "work_schedules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    day: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(12), default="shift")   # shift|day_off|vacation|sick
    start_min: Mapped[int] = mapped_column(Integer, default=540)     # minutes from midnight (09:00)
    end_min: Mapped[int] = mapped_column(Integer, default=1020)      # 17:00
    note: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class EmployeeBalanceLedger(OrgScoped, Base):
    """Append-only ledger of every change to an employee's payroll balance.
    Positive = accrual (commission/bonus/base), negative = claw-back/penalty/payout.
    `idempotency_key` blocks the same accrual from posting twice (no double-dipping)."""
    __tablename__ = "employee_balance_ledger"
    # Audit DB-15: the idempotency key is unique per shop (it was global). dbi01 builds it.
    __table_args__ = (Index("uq_employee_balance_ledger_org_idempotency_key", "org_id", "idempotency_key",
                            unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    entry_type: Mapped[str] = mapped_column(String(20))  # commission|base|bonus|penalty|clawback|payout
    amount: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)  # signed
    event: Mapped[Optional[str]] = mapped_column(String(30))
    rule_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("commission_rules.id"))
    ref_type: Mapped[Optional[str]] = mapped_column(String(40))  # order|order_line|refund|payroll_run
    ref_id: Mapped[Optional[str]] = mapped_column(String, index=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(120))
    # Groups a commission with its reversals across close/reopen cycles: every accrual of the
    # same (event, line/order, rule, employee) and every claw-back of it share this key, so the
    # engine can see what is still open (the group's net) instead of trusting one fixed key.
    accrual_key: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)

    KEY_MAX = 120

    @staticmethod
    def normalize_key(raw: Optional[str]) -> Optional[str]:
        """Keys longer than the 120-char column (e.g. "<event>:<line>:<rule>:<employee>" is three
        UUIDs ≈ 126 chars) are replaced by a stable digest form. Postgres rejected them outright
        — every per-line commission accrual failed — while SQLite silently stored them. Keys
        that fit are unchanged, so existing rows keep matching."""
        if raw is None or len(raw) <= EmployeeBalanceLedger.KEY_MAX:
            return raw
        import hashlib
        return f"{raw[:60]}#sha256:{hashlib.sha256(raw.encode()).hexdigest()}"[:EmployeeBalanceLedger.KEY_MAX]

    @validates("idempotency_key", "accrual_key")
    def _fit_key(self, _key, value):
        return EmployeeBalanceLedger.normalize_key(value)


class PayrollRun(OrgScoped, Base):
    """A monthly payroll roll-up per employee: base salary for the period plus the
    sum of ledger commissions/bonuses/penalties, ending in a payout entry."""
    __tablename__ = "payroll_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    base_salary: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    commissions_total: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    hourly_total: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    bonuses_total: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    penalties_total: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    gross_total: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|accrued|paid|void
    accrued_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # The cashbox the pay came out of and the expense transaction posted there (P&L opex).
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"))
    cash_txn_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("transactions.id"), index=True)
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    voided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    void_reason: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ════════ Serialized Inventory & Cost Layers (Mandate 2) ════════

class StockItemBatch(OrgScoped, Base):
    """A distinct cost layer for a (part, warehouse[, bin]) — one row per intake at
    a given unit cost. FIFO/LIFO consume from these layers oldest/newest first."""
    __tablename__ = "stock_item_batches"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)
    po_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("purchase_orders.id"))
    unit_cost: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)  # this layer's cost
    qty_received: Mapped[Numeric] = mapped_column(Money(14, 3), default=0)
    qty_remaining: Mapped[Numeric] = mapped_column(Money(14, 3), default=0)  # consumed FIFO/LIFO
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, index=True)  # FEFO when set
    lot_number: Mapped[Optional[str]] = mapped_column(String(40))          # ii144b: GS1 (10) batch/lot from the label
    received_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class SerializedItem(OrgScoped, Base):
    """A unique serialized unit of a product, tracked individually through its
    lifecycle, with a hard link to the batch cost layer it came in on."""
    __tablename__ = "serialized_items"
    # ii144a: a serial is in stock (or reserved on a job) at most once per shop — the same normalised
    # form serial_intake compares (upper-case, no spaces). Sold / written-off history may repeat.
    __table_args__ = (Index("uq_serialized_items_live_serial", "org_id",
                            text("upper(replace(serial_number, ' ', ''))"), unique=True,
                            sqlite_where=text("status IN ('in_stock', 'allocated_to_order')"),
                            postgresql_where=text("status IN ('in_stock', 'allocated_to_order')")),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    serial_number: Mapped[str] = mapped_column(String(120), index=True)
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    batch_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("stock_item_batches.id"), index=True)
    po_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("purchase_orders.id"), index=True)
    unit_cost: Mapped[Numeric] = mapped_column(Money(12, 4), default=0)
    status: Mapped[str] = mapped_column(String(20), default="in_stock")  # in_stock|allocated_to_order|sold|written_off|converted_to_asset|in_transit
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    converted_asset_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"))  # Build 76
    # ii144c: the unit passport — who supplied it and until when they cover it
    supplier_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("suppliers.id", ondelete="SET NULL"))
    supplier_warranty_until: Mapped[Optional[date]] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class SerialEvent(OrgScoped, Base):
    """ii144c — one line of a serialized unit's history (the unit passport): received, moved, used on
    a job, returned, sold, written off, counted… Written by services/serial_log.py where the unit's
    status or place changes; `ref_type`/`ref_id` point at the document that did it."""
    __tablename__ = "serial_events"
    __table_args__ = (Index("ix_serial_events_item_created", "item_id", "created_at"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("serialized_items.id"))   # DB-12: the passport outlives nothing it describes (no CASCADE, dbi01)
    kind: Mapped[str] = mapped_column(String(20))   # received|moved|used|returned|sold|written_off|restored|converted|counted
    ref_type: Mapped[Optional[str]] = mapped_column(String(30))
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    label: Mapped[Optional[str]] = mapped_column(String(200))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id", ondelete="SET NULL"))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    item: Mapped["SerializedItem"] = relationship()   # many-to-one only: orders the insert after a new unit


class AssetProductConversion(OrgScoped, Base):
    """Build 76 — an immutable conversion document.

    Records a serialized product unit becoming a tracked asset, or an asset becoming
    a catalog product. Conversion documents are never deleted: a conversion is
    reversed by performing the opposite conversion, which writes a second document
    (Orderry semantics). `metadata_json` snapshots the field values at conversion
    time so the document stays meaningful even if the product or asset later changes.
    """
    __tablename__ = "asset_product_conversions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    direction: Mapped[str] = mapped_column(String(20))   # product_to_asset|asset_to_product
    part_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("parts.id"), index=True)
    serialized_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("serialized_items.id"))
    device_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"), index=True)
    owner_before: Mapped[Optional[str]] = mapped_column(String(20))   # company|client|supplier
    owner_after: Mapped[Optional[str]] = mapped_column(String(20))
    template_key: Mapped[Optional[str]] = mapped_column(String(30))
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"))
    serial_identifier: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    status: Mapped[str] = mapped_column(String(20), default="completed")  # completed|reversed
    reversed_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_product_conversions.id", ondelete="SET NULL",
                                                                     name="fk_asset_product_conversions_reversed_by_id"))   # the opposite conversion's id
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class NotificationLog(OrgScoped, Base):
    """Every notification the system rendered + attempted to deliver. This is the
    communication history shown on the order and the client profile."""
    __tablename__ = "notification_logs"
    __table_args__ = (Index("ix_notification_logs_org_created", "org_id", "created_at"),   # phase 4 perf: hot lookup path
                      # the outbox sweep: due "scheduled" rows and stuck "sending" rows
                      Index("ix_notification_logs_status_send_at", "status", "send_at"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    scope: Mapped[str] = mapped_column(String(12), default="client")  # client|employee
    channel: Mapped[str] = mapped_column(String(20))  # sms|email|whatsapp
    trigger_event: Mapped[Optional[str]] = mapped_column(String(60))
    template_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("notification_templates.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    # Payment reminders: the invoice a dunning send is about (null for order/appointment sends), so the
    # invoice's communication history filters by it. No order_id on a direct (non-order) invoice.
    invoice_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    recipient: Mapped[Optional[str]] = mapped_column(String(200))  # phone or email actually targeted
    subject: Mapped[Optional[str]] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")  # rendered message
    # Whether the body is HTML, fixed from the template when the message is rendered (a later
    # edit to the template mustn't change how an already-filled message is sent).
    is_html: Mapped[Optional[bool]] = mapped_column(Boolean)
    # queued|scheduled|sending|sent|skipped|dead|draft. "dead" = the outbox gave up (permanent error
    # or out of attempts); "failed" only on rows written before the outbox, and is still read as such.
    status: Mapped[str] = mapped_column(String(20), default="queued")
    rule_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("notification_rules.id", ondelete="SET NULL"), index=True)  # Build 80; SET NULL so deleting a rule that already fired keeps its log history
    send_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)  # due time for delayed/reminder sends
    # tk01: a delayed status message is only still true while the job is in this status; run_due
    # skips the send when the job has moved on (customer already collected, job cancelled ...).
    expect_status: Mapped[Optional[str]] = mapped_column(String(60))
    error: Mapped[Optional[str]] = mapped_column(Text)
    # Outbox delivery (services/notification_rules.run_due): tries so far, when the next retry is
    # due (None = send_at decides), the last provider error (short), and when a sweep claimed the
    # row for sending (a row "sending" for too long is reclaimed).
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_error: Mapped[Optional[str]] = mapped_column(String(255))
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class InvoiceReminderSend(OrgScoped, Base):
    """Dedupe ledger for invoice payment reminders. One row claims a (invoice, rule, period) before
    the NotificationLog is written, in the same transaction, so two concurrent sweeps can't both
    queue the same reminder: the loser hits the unique constraint and rolls back its savepoint.

    period_key is the scheduled calendar date (YYYY-MM-DD): a `once` rule writes one row ever
    (also capped by max_sends=1); a `repeating` rule writes a new row each interval day. rule_id is
    SET NULL on delete (mirrors NotificationLog.rule_id) so a deleted rule keeps the send history."""
    __tablename__ = "invoice_reminder_sends"
    __table_args__ = (
        UniqueConstraint("invoice_id", "rule_id", "period_key", name="uq_invoice_reminder_send"),
        Index("ix_invoice_reminder_sends_invoice", "invoice_id"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(String, ForeignKey("invoices.id"))
    rule_id: Mapped[Optional[str]] = mapped_column(
        String, ForeignKey("notification_rules.id", ondelete="SET NULL"))
    period_key: Mapped[str] = mapped_column(String(10))   # scheduled calendar date YYYY-MM-DD
    notification_log_id: Mapped[Optional[str]] = mapped_column(
        String, ForeignKey("notification_logs.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# PR D: why a time entry is flagged. manual / self_edit / api are "Requests" (the person's own
# time, or the API's); the rest are automatic checks.
TIME_REVIEW_REASONS = ("manual", "self_edit", "api", "too_long", "auto_stop", "clipped", "empty")
TIME_REQUEST_REASONS = ("manual", "self_edit", "api")


class TimeEntry(OrgScoped, Base):
    """A span of labor time, tracked against a work order (or non-job time when
    order_id is null). Rates are snapshotted at start so later raises don't
    rewrite history. One 'running' entry per employee, unless the shop lets people work on
    several jobs at once: those entries are `shared`, and their time is split evenly."""
    __tablename__ = "time_entries"
    __table_args__ = (
        # Audit DB-04 / LAB-05: one running timer per person, whatever the writer (br01: except
        # timers started side by side on purpose, which are `shared`).
        Index("uq_time_entries_running_employee", "employee_id", unique=True,
              sqlite_where=text("state = 'running' AND ended_at IS NULL AND NOT shared"),
              postgresql_where=text("state = 'running' AND ended_at IS NULL AND NOT shared")),
        CheckConstraint(_one_of("state", ("running", "stopped", "approved", "void")), name="state_valid"),
        CheckConstraint(_one_of("category", ("job", "task", "break", "admin", "other")), name="category_valid"),
        CheckConstraint(_one_of("source", ("timer", "manual")), name="source_valid"),
        CheckConstraint("duration_sec >= 0", name="duration_nonneg"),
        CheckConstraint(_one_of("review_reason", TIME_REVIEW_REASONS), name="review_reason_valid"),
        # PR D: the flagged-time window query (services/time_review.flagged_time)
        Index("ix_time_entries_review", "org_id", "needs_review", "started_at"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    # no index of its own: ix_time_entries_review (org_id, needs_review, started_at) leads with it (DB-17)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    # 144v: attribute a tech's time to a specific labour/service line on the order,
    # so several people on one WO each roll up to their own line for cost/commission.
    order_line_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_lines.id"), index=True)
    # build 144x: the work-order timer can also run against a standalone task
    task_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("tasks.id", ondelete="SET NULL"), index=True)  # 144ep: tasks are hard-deleted; keep the time (payroll history)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    category: Mapped[str] = mapped_column(String(16), default="job")  # job|task|break|admin|other
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    duration_sec: Mapped[int] = mapped_column(Integer, default=0)
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    cost_rate: Mapped[float] = mapped_column(Money(12, 2), default=0.0)      # per hour, snapshot
    billable_rate: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # per hour, snapshot
    note: Mapped[Optional[str]] = mapped_column(Text)
    gps_lat: Mapped[Optional[float]] = mapped_column(Float)  # capture at clock-in if permission granted
    gps_lng: Mapped[Optional[float]] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(10), default="timer")  # timer|manual
    state: Mapped[str] = mapped_column(String(10), default="running")  # running|stopped|approved|void
    # br01: ran beside another job of the same person, so duration_sec is this job's even share
    shared: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # br01: stopped by Pause or by starting another job; offered as Resume until picked up again
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # 144az — a tech can flag their own entry as disputed (wrong hours); a manager resolves it.
    disputed: Mapped[bool] = mapped_column(Boolean, default=False)
    dispute_note: Mapped[Optional[str]] = mapped_column(Text)
    approved_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    # PR D (audit H5): a "Request" is time someone logged or changed for themself, or that came in
    # through the API. review_reason says why the entry is flagged (NULL on older rows and on
    # normal punches); request_reason is what the person wrote; original_* keep the clock's first
    # punch before any hand edit; created_by / reviewed_by say who made it and who confirmed it.
    review_reason: Mapped[Optional[str]] = mapped_column(String(16))
    request_reason: Mapped[Optional[str]] = mapped_column(String(500))
    original_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    original_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    reviewed_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class TimeEntryAudit(OrgScoped, Base):
    """144ay — append-only edit history for a time entry. Makes the job clock usable as the
    system of record for payable hours (ADR 144ax → Option B): every edit/void/approve/reopen
    writes an immutable row of who changed what, old→new. Never updated or deleted."""
    __tablename__ = "time_entry_audits"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    time_entry_id: Mapped[str] = mapped_column(String, ForeignKey("time_entries.id"), index=True)
    action: Mapped[str] = mapped_column(String(16))        # create|edit|void|approve|reopen
    field: Mapped[Optional[str]] = mapped_column(String(32))   # which field (edit only)
    old_value: Mapped[Optional[str]] = mapped_column(Text)
    new_value: Mapped[Optional[str]] = mapped_column(Text)
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


def _new_webhook_secret() -> str:
    """A fresh endpoint signing secret, encrypted for storage (see services.webhooks)."""
    from backend.services.crypto import encrypt
    return encrypt("whsec_" + secrets.token_urlsafe(32))


class WebhookEndpoint(OrgScoped, Base):
    """A customer-registered URL that receives event callbacks.

    whh1: the signing secret is a `whsec_` token stored encrypted (services.crypto) and shown only
    on create / rotate. A rotation keeps the previous secret signing alongside the new one until
    previous_secret_expires_at. kind="automation" rows are the hidden targets of automation-rule
    webhook actions (source_id = the rule) so those go through the same signed, pinned outbox.
    Deleting is a soft delete (deleted_at) so the delivery log keeps its rows."""
    __tablename__ = "webhook_endpoints"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    secret: Mapped[str] = mapped_column(String(500), default=lambda: _new_webhook_secret())
    events: Mapped[str] = mapped_column(String(500), default="*")  # csv of events or *
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    description: Mapped[Optional[str]] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="endpoint", server_default="endpoint")  # endpoint|automation
    source_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("automation_rules.id", ondelete="SET NULL"), index=True)   # automation rule id
    previous_secret: Mapped[Optional[str]] = mapped_column(String(500))
    previous_secret_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    failing_since: Mapped[Optional[datetime]] = mapped_column(DateTime)
    disabled_reason: Mapped[Optional[str]] = mapped_column(String(200))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class WebhookDelivery(OrgScoped, Base):
    """One attempt to deliver one event to one endpoint (the delivery log)."""
    __tablename__ = "webhook_deliveries"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    endpoint_id: Mapped[str] = mapped_column(String, ForeignKey("webhook_endpoints.id"), index=True)
    event: Mapped[str] = mapped_column(String(60))
    payload: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|sending|sent|failed|abandoned
    response_code: Mapped[Optional[int]] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # whh1 (B5): when the retry sweep may try a failed row again (None = due now, or given up
    # once attempts reach the schedule's end); claimed_at lets the sweep reclaim rows a crashed
    # worker left in "sending".
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Lead(OrgScoped, Base):
    """An inquiry — the pre-order pipeline (Orderry Inquiries/Lead Funnel).
    Each lead carries a response-time SLA; "won" converts into a work order,
    creating the client on the fly if the contact isn't in CRM yet."""
    __tablename__ = "leads"
    __table_args__ = (
        Index("uq_leads_org_idempotency", "org_id", "idempotency_key", unique=True),
        Index("ix_leads_org_created", "org_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    name: Mapped[str] = mapped_column(String(200))             # contact name as given
    phone: Mapped[Optional[str]] = mapped_column(String(40))
    email: Mapped[Optional[str]] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(30), default="phone")  # the CHANNEL: phone|walk_in|whatsapp|instagram|web|other
    # mk01 (P3-06): where the customer heard of the shop (services/marketing_source)
    marketing_source: Mapped[Optional[str]] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    medium: Mapped[Optional[str]] = mapped_column(String(60))
    inquiry: Mapped[Optional[str]] = mapped_column(Text)        # what they asked for
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new|in_progress|won|lost
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    manager_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    sla_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # respond-by deadline
    converted_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # WS-C: richer inquiries — type, the device, custom fields, missed-call merging, and an
    # idempotency key so Tekly Go can create offline and retry without duplicates.
    lead_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("lead_types.id"))
    device_brand: Mapped[Optional[str]] = mapped_column(String(100))
    device_model: Mapped[Optional[str]] = mapped_column(String(100))
    serial: Mapped[Optional[str]] = mapped_column(String(100))        # serial number or IMEI
    custom_data: Mapped[Optional[dict]] = mapped_column(SecretFieldsJSON, default=dict)
    call_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # missed calls merged in
    last_call_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(64))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now, onupdate=_now)


class CheckinPoint(OrgScoped, Base):
    """Self check-in: a place where customers arrive (front door, key box, dock, counter
    tablet). A location can have several; each has its own unguessable QR token, which is
    all the public page ever sees — the server works out the shop and location from it."""
    __tablename__ = "checkin_points"
    __table_args__ = (
        Index("uq_checkin_points_token", "token", unique=True),
        Index("ix_checkin_points_org_loc", "org_id", "location_id"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    name: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(12), default="auto")   # walk_in|key_drop|auto (by working hours)
    kiosk: Mapped[bool] = mapped_column(Boolean, default=False)      # shared tablet: resets after each check-in
    job_type_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)   # offered job types; empty = default
    welcome_text: Mapped[Optional[str]] = mapped_column(Text)
    terms_template_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("document_templates.id"))
    require_photo: Mapped[bool] = mapped_column(Boolean, default=False)
    show_wait: Mapped[bool] = mapped_column(Boolean, default=True)
    token: Mapped[str] = mapped_column(String(64), default=lambda: secrets.token_urlsafe(24))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    scans: Mapped[int] = mapped_column(Integer, default=0)
    submits: Mapped[int] = mapped_column(Integer, default=0)
    rotated_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class CheckinDevice(OrgScoped, Base):
    """A kiosk tablet paired with a check-in point (security wave PR F, owner call F1).

    A kiosk point is one shared device, so it skips the per-IP caps. That freedom now belongs to
    a PAIRED device only: the tablet pairs itself the first time staff open the kiosk page on it
    while signed in to Tekly (routers/checkin_public.pair), and sends the secret it gets back on
    each check-in. An unpaired kiosk still works, with a per-IP ceiling. Only the secret's SHA-256
    is stored. Rotating the point's QR or switching kiosk off revokes its devices."""
    __tablename__ = "checkin_devices"
    __table_args__ = (
        Index("uq_checkin_devices_secret_hash", "secret_hash", unique=True),
        Index("ix_checkin_devices_point_id", "point_id"),
        Index("ix_checkin_devices_org_id", "org_id"),
        Index("ix_checkin_devices_paired_by_id", "paired_by_id"),
        CheckConstraint("via IN ('session','code')", name="via_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    point_id: Mapped[str] = mapped_column(String, ForeignKey("checkin_points.id", ondelete="CASCADE"), nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    paired_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    via: Mapped[str] = mapped_column(String(8), nullable=False, default="session")
    paired_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Checkin(OrgScoped, Base):
    """One customer's self check-in. The inquiry (Lead, source walk_in) is the record staff
    work with; this row keeps what only a check-in has: the queue number, the scanned
    identifier, the reading, the answers against the form as it was, the signature."""
    __tablename__ = "checkins"
    __table_args__ = (
        Index("uq_checkins_status_token", "status_token", unique=True),
        Index("uq_checkins_lead", "lead_id", unique=True),
        Index("uq_checkins_queue", "org_id", "location_id", "queue_day", "queue_no", unique=True),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    point_id: Mapped[str] = mapped_column(String, ForeignKey("checkin_points.id"))
    lead_id: Mapped[str] = mapped_column(String, ForeignKey("leads.id"))
    kind: Mapped[str] = mapped_column(String(10), default="walk_in")      # walk_in|key_drop
    queue_no: Mapped[int] = mapped_column(Integer)
    queue_day: Mapped[date] = mapped_column(Date)                          # shop-local day; numbers restart daily
    state: Mapped[str] = mapped_column(String(12), default="waiting")     # waiting|called|no_show|converted|cancelled
    job_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("work_order_types.id"))
    asset_group: Mapped[Optional[str]] = mapped_column(String(40))
    identifier_kind: Mapped[Optional[str]] = mapped_column(String(20))
    identifier_value: Mapped[Optional[str]] = mapped_column(String(100))
    decoded: Mapped[Optional[dict]] = mapped_column(JSON)                  # make / model / year from the decoders
    reading_kind: Mapped[Optional[str]] = mapped_column(String(20))       # template field key: mileage|hours|…
    reading_value: Mapped[Optional[float]] = mapped_column(Float)
    answers: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)   # field key -> value
    form_snapshot: Mapped[Optional[dict]] = mapped_column(JSON)          # the form as the customer saw it
    signature_png: Mapped[Optional[str]] = mapped_column(Text)
    signer_name: Mapped[Optional[str]] = mapped_column(String(200))
    signer_ip: Mapped[Optional[str]] = mapped_column(String(64))
    terms_hash: Mapped[Optional[str]] = mapped_column(String(64))
    photo_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # media blob ids (key drop)
    key_tag: Mapped[Optional[str]] = mapped_column(String(40))
    status_token: Mapped[str] = mapped_column(String(64), default=lambda: secrets.token_urlsafe(24))
    called_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    converted_order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now, onupdate=_now)


class LeadType(OrgScoped, Base):
    """WS-C — an inquiry type (Repair, Sale, Consultation…) with its own respond-by time."""
    __tablename__ = "lead_types"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    sla_minutes: Mapped[int] = mapped_column(Integer, default=60)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PriceType(OrgScoped, Base):
    """A named markup over cost price (Orderry Settings > Prices and discounts).
    Computed price = cost basis x (1 + markup_pct/100). Products use avg_cost
    (falling back to cost_price); services use their cost_price. Selectable on
    lines and assignable to a client as their personal price level."""
    __tablename__ = "price_types"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    markup_pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    location_scope: Mapped[str] = mapped_column(String(10), default="all")  # all|selected
    location_ids: Mapped[Optional[str]] = mapped_column(Text)  # JSON list when scope=selected
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 144hb — optional promotional window: outside [starts_at, ends_at] the price is
    # not offered (auto-expiring promos). Null bound = open-ended on that side.
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Sale(OrgScoped, Base):
    """Over-the-counter sale (Orderry Sales page): services + products sold
    without a work order. One warehouse per sale; estimated profit = total − cost."""
    __tablename__ = "sales"
    # Audit DB-05 / FIN-17: one sale number per shop.
    __table_args__ = (Index("uq_sales_org_number", "org_id", "sale_number", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    sale_number: Mapped[str] = mapped_column(String(20))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    seller_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"), index=True)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total_cost: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    discount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # whole-sale discount amount
    # Launch B4: the tax inside `total` (imposed tax added on top + VAT contained in the price).
    tax: Mapped[float] = mapped_column(Money(12, 2), default=0.0, server_default="0")
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    coupon_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("coupons.id", ondelete="SET NULL"))          # the coupon used, so a void can give the use back
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)   # deleted ("Delete sales"): kept, but reversed
    voided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    void_reason: Mapped[Optional[str]] = mapped_column(String(300))
    # mk01 (P3-06): marketing source, copied from the client when the sale is made
    source: Mapped[Optional[str]] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    medium: Mapped[Optional[str]] = mapped_column(String(60))


class SaleLine(OrgScoped, Base):
    __tablename__ = "sale_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    sale_id: Mapped[str] = mapped_column(String, ForeignKey("sales.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # product|service
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    description: Mapped[str] = mapped_column(String(300), default="")
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    unit_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    cost_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)  # exact FIFO COGS for products
    discount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)    # pct
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # Launch B4: the tax the line carried (services/tax.pos_line_tax). total includes imposed tax.
    tax_rate: Mapped[float] = mapped_column(Money(9, 4), default=0.0, server_default="0")
    tax_mode: Mapped[str] = mapped_column(String(10), default="imposed", server_default="imposed")
    tax: Mapped[float] = mapped_column(Money(12, 2), default=0.0, server_default="0")
    # What the line drew, so a void puts it back exactly: {"layers": [{batch_id, qty}],
    # "holds": [{hold_id, qty}]} — FIFO cost layers and other jobs' reservations (override).
    stock_draws: Mapped[Optional[dict]] = mapped_column(JSON)


class Stocktake(OrgScoped, Base):
    """Guided count: snapshot system qty → enter counted → post one adjustment."""
    __tablename__ = "stocktakes"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)  # Build 84
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="in_progress")  # in_progress|posted
    note: Mapped[Optional[str]] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12), default="full")  # Build 91: full|partial
    # ii144c: count one category; blind = the counter never sees book quantities; by_bin = a line per bin
    category_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id", ondelete="SET NULL"))
    blind: Mapped[bool] = mapped_column(Boolean, default=False)
    by_bin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class StocktakeLine(OrgScoped, Base):
    __tablename__ = "stocktake_lines"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    stocktake_id: Mapped[str] = mapped_column(String, ForeignKey("stocktakes.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    system_qty: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    counted_qty: Mapped[Optional[float]] = mapped_column(Money(14, 4))
    variance: Mapped[float] = mapped_column(Money(14, 4), default=0.0)
    # ── Build 91 ─────────────────────────────────────────────────────────────
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)
    serialized_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("serialized_items.id"))
    is_unknown: Mapped[bool] = mapped_column(Boolean, default=False)   # found on the shelf, not in the system
    serial_mismatch: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[Optional[str]] = mapped_column(Text)


class StocktakeSerial(OrgScoped, Base):
    """ii144c — a serial counted in a stocktake, so the same unit scanned (or imported) twice
    counts once. `serial_key` is the normalised form serial_intake compares."""
    __tablename__ = "stocktake_serials"
    __table_args__ = (Index("uq_stocktake_serials_key", "stocktake_id", "serial_key", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    stocktake_id: Mapped[str] = mapped_column(String, ForeignKey("stocktakes.id", ondelete="CASCADE"))
    line_id: Mapped[str] = mapped_column(String, ForeignKey("stocktake_lines.id", ondelete="CASCADE"))
    serial_key: Mapped[str] = mapped_column(String(120))
    serialized_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("serialized_items.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

class ClientReturn(OrgScoped, Base):
    """Goods coming back from a client (separate from the money refund)."""
    __tablename__ = "client_returns"
    # Lists page newest-first inside one shop (audit 29 Oct 2026).
    __table_args__ = (Index("ix_client_returns_org_id_created_at", "org_id", "created_at"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # A till return (POST /sales/{id}/returns): its sale and what came back, for net sales (ret01).
    # amount = the items' worth to the customer, tax included (cash refund + gift-card part).
    sale_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("sales.id"), index=True)
    amount: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    tax: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    cost: Mapped[Optional[float]] = mapped_column(Money(12, 2))


class ClientReturnLine(OrgScoped, Base):
    __tablename__ = "client_return_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    return_id: Mapped[str] = mapped_column(String, ForeignKey("client_returns.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    restock: Mapped[bool] = mapped_column(Boolean, default=True)


class Refund(OrgScoped, Base):
    """Money going back to a client (separate from the goods return)."""
    __tablename__ = "refunds"
    # Lists page newest-first inside one shop (audit 29 Oct 2026).
    __table_args__ = (Index("ix_refunds_org_id_created_at", "org_id", "created_at"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    return_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("client_returns.id"), index=True)
    account_id: Mapped[str] = mapped_column(String, ForeignKey("accounts.id"), index=True)
    amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    payment_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("payments.id"), index=True)  # the refund Payment
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)   # deleted ("Delete refunds"): kept, but reversed
    voided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"), index=True)  # who made the refund
    void_reason: Mapped[Optional[str]] = mapped_column(String(300))


class StockTransfer(OrgScoped, Base):
    """Inter-branch transfer with transit statuses (Orderry Mar-2026):
    draft -> ready (reserves at source) -> in_transit (stock held on the transfer)
    -> received (arrived, verify) -> completed (lands at destination).
    Cancel before shipping returns the reservation; after shipping you choose
    the warehouse that takes the goods back."""
    __tablename__ = "stock_transfers"
    __table_args__ = (
        Index("uq_stock_transfers_org_number", "org_id", "transfer_number", unique=True),   # DB-05
        CheckConstraint(_one_of("status", ("draft", "ready", "in_transit", "received", "completed", "canceled")),
                        name="status_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    transfer_number: Mapped[str] = mapped_column(String(20))
    from_location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    to_location_id: Mapped[str] = mapped_column(String, ForeignKey("locations.id"))
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|ready|in_transit|received|completed|canceled
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    from_warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"))  # Build 93
    to_warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"))    # Build 93
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # Build 93: left the origin
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime)    # Build 93: confirmed at destination


class StockTransferLine(OrgScoped, Base):
    __tablename__ = "stock_transfer_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    transfer_id: Mapped[str] = mapped_column(String, ForeignKey("stock_transfers.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)


# ════════ Phase E — Customer Feedback ════════
    qty_received: Mapped[Optional[float]] = mapped_column(Money(14, 4))  # Build 93: what actually turned up
    # QA F2: the serialized units in the box (SerializedItem ids) — they travel with the transfer
    serial_ids: Mapped[Optional[list]] = mapped_column(JSON)
    received_serial_ids: Mapped[Optional[list]] = mapped_column(JSON)   # the ones that arrived (short delivery)
    bins: Mapped[Optional[list]] = mapped_column(JSON)             # bp01: [{bin_id, qty}] chosen at the source; None = fixed order
    to_bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id", ondelete="SET NULL"), index=True)  # bp01: where it lands; None = the default bin

class FeedbackSettings(OrgScoped, Base):
    """Per-org feedback config: which rating system + per-band answer messages.
    bands is a JSON list like [{"min":1,"max":3,"message":"..."}]."""
    __tablename__ = "feedback_settings"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    system: Mapped[str] = mapped_column(String(20), default="five_point")  # five_point|like|nps
    trigger_status_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_statuses.id"))
    heading: Mapped[str] = mapped_column(String(200), default="How did we do?")
    subheading: Mapped[Optional[str]] = mapped_column(String(300))
    question: Mapped[str] = mapped_column(String(300), default="How would you rate your experience?")
    clarify_question: Mapped[Optional[str]] = mapped_column(String(300), default="Tell us more")
    bands: Mapped[dict] = mapped_column(JSON, default=dict)  # {"low":"..","mid":"..","high":".."}
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    # 144ix — public review CTA: a one-tap link to the shop's Google (or any) review page.
    # F22: shown to EVERY rater, whatever the score. Offering it only to high raters ("review
    # gating") breaks Google's review policy and the FTC rule on reviews; test_f22 pins this.
    google_review_url: Mapped[Optional[str]] = mapped_column(String(400))


class Feedback(OrgScoped, Base):
    """A submitted customer rating for an order."""
    __tablename__ = "feedback"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    token: Mapped[str] = mapped_column(String(40), index=True, default=lambda: _uuid().replace("-", "")[:16])
    system: Mapped[str] = mapped_column(String(20), default="five_point")
    rating: Mapped[Optional[int]] = mapped_column(Integer)  # 1-5, 0/1 for like, 0-10 for nps
    comment: Mapped[Optional[str]] = mapped_column(Text)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ════════ Phase F — Documents, Templates & Barcodes ════════

class DocumentTemplate(OrgScoped, Base):
    """A print/PDF template with {variables}. doc_type groups it (Orderry families)."""
    __tablename__ = "document_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(30), default="work_order")  # work_order|estimate|invoice|receipt|act|label
    body_html: Mapped[str] = mapped_column(Text, default="")  # with {variables}
    auto_print_on: Mapped[Optional[str]] = mapped_column(String(20))  # create|close|none
    page_size: Mapped[str] = mapped_column(String(16), default="a4")   # a4|letter|label|receipt80|receipt58 — 144n/144ia
    # 144ia — exact physical size for true-to-size printing on any printer (labels/receipts/custom)
    page_w_mm: Mapped[Optional[float]] = mapped_column(Float)
    page_h_mm: Mapped[Optional[float]] = mapped_column(Float)
    margin_mm: Mapped[Optional[float]] = mapped_column(Float)
    font_family: Mapped[str] = mapped_column(String(40), default="Sans-Serif")
    # build 144o: JSON list of status keys this doc may be printed in. null/empty = any status.
    print_statuses: Mapped[Optional[str]] = mapped_column(Text)
    # opa: label templates — which product field {Barcode} encodes, and the symbology per field
    barcode_field: Mapped[Optional[str]] = mapped_column(String(12))   # barcode|sku|code|mpn (null = first filled)
    barcode_types: Mapped[Optional[dict]] = mapped_column(JSON)        # {"mpn": "code128", "barcode": "ean13"}
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class GeneratedDocument(OrgScoped, Base):
    """A rendered document instance attached to an order."""
    __tablename__ = "generated_documents"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id"), index=True)
    template_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("document_templates.id"))
    name: Mapped[str] = mapped_column(String(200), default="Document")
    rendered_html: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ════════ Phase G — Location Resources (bays/rooms/equipment) ════════

class Resource(OrgScoped, Base):
    """A schedulable location resource (bay, room, machine) — Orderry 'By resource'."""
    __tablename__ = "resources"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(30), default="bay")  # bay|room|equipment|other
    color: Mapped[str] = mapped_column(String(20), default="#2cd4c0")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# Import trigger for init_db
class ApiKey(OrgScoped, Base):
    """A token for the public REST API (Phase 2B). The plaintext key is shown
    once at creation; only its sha256 hash is stored."""
    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120), default="API key")
    prefix: Mapped[str] = mapped_column(String(16), index=True)      # tk_xxxxxxxx (rok_ for keys made before the rename; shown in UI)
    key_hash: Mapped[str] = mapped_column(String(64), index=True)    # sha256 of the full key
    scopes: Mapped[str] = mapped_column(String(300), default="read,write")  # csv
    rate_limit_per_min: Mapped[Optional[int]] = mapped_column(Integer)   # WS-C: null = the default limit
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # apih1: keys can expire (None = never, which is what keys made before apih1 keep), and a
    # rotation keeps the previous secret working until previous_expires_at so callers can swap.
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    previous_key_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    previous_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    rotated_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # sb01a (PR B): who rotated it last. created_by_id never changes: the key acts as its creator.
    rotated_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))


class PaymentIntent(OrgScoped, Base):
    """A payment being collected through an external gateway (Phase 2A). Tracks
    the checkout/charge lifecycle and, on success, links to the reconciled Payment."""
    __tablename__ = "payment_intents"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    invoice_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"))  # target cashbox
    provider: Mapped[str] = mapped_column(String(20), default="simulated")  # stripe|simulated
    provider_ref: Mapped[Optional[str]] = mapped_column(String(120), index=True)  # session/intent id
    amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="usd")
    status: Mapped[str] = mapped_column(String(16), default="created")  # created|pending|succeeded|failed|canceled
    checkout_url: Mapped[Optional[str]] = mapped_column(String(600))
    provider_link_id: Mapped[Optional[str]] = mapped_column(String(120))   # the link itself (Square needs it to delete one)
    payment_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("payments.id"), index=True, unique=True)
    error: Mapped[Optional[str]] = mapped_column(Text)
    viewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # A2: first time the client opened the link
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class QboConnection(OrgScoped, Base):
    """QuickBooks Online OAuth connection state for an org (Phase 2C)."""
    __tablename__ = "qbo_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True, unique=True)
    realm_id: Mapped[Optional[str]] = mapped_column(String(64))
    access_token: Mapped[Optional[str]] = mapped_column(Text)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    environment: Mapped[str] = mapped_column(String(12), default="sandbox")
    connected: Mapped[bool] = mapped_column(Boolean, default=False)
    state_nonce: Mapped[Optional[str]] = mapped_column(String(64))  # CSRF nonce for the OAuth round-trip
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class IntegrationMapping(OrgScoped, Base):
    """Maps a local record to its counterpart id in an external system (Phase 2C)."""
    __tablename__ = "integration_mappings"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    integration: Mapped[str] = mapped_column(String(20), default="qbo")
    entity_type: Mapped[str] = mapped_column(String(20))   # invoice|payment|contact
    local_id: Mapped[str] = mapped_column(String, index=True)
    remote_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class IntegrationSyncLog(OrgScoped, Base):
    """One sync attempt for one record (Phase 2C). The audit trail of the sync."""
    __tablename__ = "integration_sync_logs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    integration: Mapped[str] = mapped_column(String(20), default="qbo")
    entity_type: Mapped[str] = mapped_column(String(20))
    local_id: Mapped[Optional[str]] = mapped_column(String)
    direction: Mapped[str] = mapped_column(String(8), default="push")  # push|pull
    status: Mapped[str] = mapped_column(String(12), default="queued")  # ok|failed|skipped|queued
    remote_id: Mapped[Optional[str]] = mapped_column(String(64))
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class Category(OrgScoped, Base):
    """A shared, hierarchical category tree reused across products, services and
    bundles (Orderry keeps a tree per catalog type with an 'All ...' root).
    entity_type scopes the tree; parent_id builds the hierarchy."""
    __tablename__ = "categories"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(12), index=True)  # product|service|bundle
    name: Mapped[str] = mapped_column(String(160))
    parent_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("categories.id"), index=True)
    auto_deduct: Mapped[bool] = mapped_column(Boolean, default=False)  # bundle categories: deduct products from stock
    # Build 144ao: scope a category tree to an industry template (null = shared across templates)
    template_key: Mapped[Optional[str]] = mapped_column(String(30), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class StaffNotification(OrgScoped, Base):
    """Per-employee in-app notification (powers the technician unread count and
    the push payload). Created by services.push.notify()."""
    __tablename__ = "staff_notifications"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)  # job.assigned|schedule.changed|chat.message|estimate.approved|appointment.cancelled|payment.received
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text, default="")
    deep_link: Mapped[Optional[str]] = mapped_column(String(300))  # e.g. /tech#/order/<id>
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # 144bp: soft dismiss — row kept for history/audit but hidden from the bell + unread count.
    dismissed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class PushSubscription(OrgScoped, Base):
    """A Web Push (browser) subscription for one employee's device."""
    __tablename__ = "push_subscriptions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    endpoint: Mapped[str] = mapped_column(Text)            # unique push endpoint URL
    p256dh: Mapped[str] = mapped_column(String(255))       # client public key
    auth: Mapped[str] = mapped_column(String(255))         # client auth secret
    user_agent: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class ChecklistTemplate(OrgScoped, Base):
    """A reusable checklist (Build 144dp: Orderry-style Template → Steps →
    Sections → typed Fields). `scope` = all|selected; when 'selected', the
    applicable order types are listed in `type_ids` (JSON). `type_id` is kept for
    backward compatibility with the flat 144-era checklist."""
    __tablename__ = "checklist_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("work_order_types.id"), index=True)
    scope: Mapped[str] = mapped_column(String(12), default="all")          # all | selected
    type_ids: Mapped[str] = mapped_column(Text, default="[]")               # JSON list of work_order_type ids
    name: Mapped[str] = mapped_column(String(160))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # E4: attach automatically when an order enters one of these statuses.
    # List of {"record_type": "work_order"|"estimate", "key": OrderStatus.key}.
    auto_status_keys: Mapped[Optional[list]] = mapped_column(JSON)


class ChecklistStep(OrgScoped, Base):
    """A stage of a checklist template (e.g. Receipt → Diagnostics → Handover)."""
    __tablename__ = "checklist_steps"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    template_id: Mapped[str] = mapped_column(String, ForeignKey("checklist_templates.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ChecklistSection(OrgScoped, Base):
    """Groups fields by topic within a step. `allow_notes` lets staff add a free
    comment/photo where there is no dedicated field."""
    __tablename__ = "checklist_sections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    step_id: Mapped[str] = mapped_column(String, ForeignKey("checklist_steps.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    allow_notes: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ChecklistTemplateItem(OrgScoped, Base):
    """A typed field inside a section. `field_kind` drives the response control;
    `options` (JSON) holds choices for dropdown/multiselect."""
    __tablename__ = "checklist_template_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    template_id: Mapped[str] = mapped_column(String, ForeignKey("checklist_templates.id", ondelete="CASCADE"), index=True)
    section_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("checklist_sections.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(300))
    description: Mapped[Optional[str]] = mapped_column(Text)
    # check_result | yes_no | text | textarea | dropdown | multiselect | date | file | catalog_pick
    field_kind: Mapped[str] = mapped_column(String(20), default="check_result")
    options: Mapped[str] = mapped_column(Text, default="[]")               # JSON list of strings
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    client_visible: Mapped[bool] = mapped_column(Boolean, default=False)   # surfaced on the client track page
    affects_result: Mapped[bool] = mapped_column(Boolean, default=True)    # a Fail here fails the checklist
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # 144go — smart upsell: a Fail / threshold breach on this item auto-drafts a
    # recommendation for the linked catalog item.
    upsell_ref_id: Mapped[Optional[str]] = mapped_column(String)            # linked service/product id
    upsell_kind: Mapped[Optional[str]] = mapped_column(String(20))         # service | product | custom
    upsell_price: Mapped[Optional[float]] = mapped_column(Money(12, 2))           # snapshot price for the draft line
    upsell_threshold: Mapped[Optional[float]] = mapped_column(Float)       # numeric trigger threshold
    upsell_comparator: Mapped[Optional[str]] = mapped_column(String(4))    # lt | gt | fail


class OrderChecklist(OrgScoped, Base):
    """One template instantiated onto a work order. Header for its answers; a job
    can carry several (diagnostic, QA, handover). Snapshot — later template edits
    never touch it."""
    __tablename__ = "order_checklists"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    template_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("checklist_templates.id"))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(14), default="in_progress")  # in_progress | completed
    result: Mapped[Optional[str]] = mapped_column(String(10))               # passed | failed | None
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class OrderChecklistItem(OrgScoped, Base):
    """A field instantiated onto one work-order checklist (snapshot, so editing a
    template never mutates a job's history). `value` holds the typed answer as
    JSON; `file_ids` references uploaded media."""
    __tablename__ = "order_checklist_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    checklist_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_checklists.id", ondelete="CASCADE"), index=True)
    step_title: Mapped[Optional[str]] = mapped_column(String(200))
    section_title: Mapped[Optional[str]] = mapped_column(String(200))
    label: Mapped[str] = mapped_column(String(300))
    field_kind: Mapped[str] = mapped_column(String(20), default="check_result")
    options: Mapped[str] = mapped_column(Text, default="[]")
    value: Mapped[Optional[str]] = mapped_column(Text)                      # JSON: {"v": ...}
    file_ids: Mapped[str] = mapped_column(Text, default="[]")
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    client_visible: Mapped[bool] = mapped_column(Boolean, default=False)
    affects_result: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    done_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # 144go — snapshotted upsell config (see ChecklistTemplateItem)
    upsell_ref_id: Mapped[Optional[str]] = mapped_column(String)
    upsell_kind: Mapped[Optional[str]] = mapped_column(String(20))
    upsell_price: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    upsell_threshold: Mapped[Optional[float]] = mapped_column(Float)
    upsell_comparator: Mapped[Optional[str]] = mapped_column(String(4))


class NotificationPreference(OrgScoped, Base):
    """Per-employee push/notification opt-out by kind. Absence of a row means
    enabled (notifications are on by default)."""
    __tablename__ = "notification_preferences"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class GiftCard(OrgScoped, Base):
    """PR C1 (c1a3): the code a customer holds is never stored in plain. `code_hash` is the keyed
    hash a till looks it up by (services/giftcards: one indexed lookup, as fast as before), staff see
    "GC-…" + `code_last4`, and `code_enc` is the encrypted copy for the owner's export. `code` is
    only ever set in memory: the before_insert/update hook below turns it into those three."""
    __tablename__ = "gift_cards"
    __table_args__ = (
        Index("uq_gift_cards_org_code_hash", "org_id", "code_hash", unique=True),   # DB-06, by hash (c1a3)
        CheckConstraint(f"balance > -{MONEY_DUST}", name="balance_nonneg"),     # DB-07
        CheckConstraint("initial_value >= 0", name="initial_value_nonneg"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    code: Mapped[Optional[str]] = mapped_column(String(40))            # always NULL once saved (c1a3)
    code_hash: Mapped[Optional[str]] = mapped_column(String(64))
    code_last4: Mapped[Optional[str]] = mapped_column(String(4))
    code_enc: Mapped[Optional[str]] = mapped_column(Text)
    initial_value: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    balance: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class GiftCardLedger(OrgScoped, Base):
    """Every load (+) and redemption (−); balance is always derivable."""
    __tablename__ = "gift_card_ledger"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    gift_card_id: Mapped[str] = mapped_column(String, ForeignKey("gift_cards.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Money(12, 2))                        # + load / − redeem
    ref_type: Mapped[Optional[str]] = mapped_column(String(20))         # order|sale|manual
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    note: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


@event.listens_for(GiftCard, "before_insert")
@event.listens_for(GiftCard, "before_update")
def _hash_gift_card_code(mapper, connection, target) -> None:
    """A plain code set on a card (issuing, or a fixture) is stored as hash + last 4 + encrypted
    copy, never as itself (PR C1)."""
    if target.code:
        from backend.services.giftcards import seal
        seal(target, target.code)


class ManagerApproval(OrgScoped, Base):
    """PR C1: a manager's one-time OK, given with their own PIN, for one exact cart (or refund) that
    went over the requester's limit. Single use (used_at), five minutes (expires_at), bound to the
    request by its fingerprint. The approver is never the requester, except the shop owner
    confirming their own refund to another payment type (owner call C5 holds the owner to it)."""
    __tablename__ = "manager_approvals"
    __table_args__ = (
        CheckConstraint("action IN ('sale.discount','sale.price','refund.other_tender')", name="action_valid"),
        Index("ix_manager_approvals_requester", "requester_id", "used_at"),
        Index("uq_manager_approvals_used_ref", "org_id", "used_ref_type", "used_ref_id", unique=True,
              sqlite_where=text("used_at IS NOT NULL"), postgresql_where=text("used_at IS NOT NULL")),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    requester_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), nullable=False)
    approver_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(7, 4))
    amount: Mapped[Optional[Decimal]] = mapped_column(Money(12, 2))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    used_ref_type: Mapped[Optional[str]] = mapped_column(String(20))
    used_ref_id: Mapped[Optional[str]] = mapped_column(String)


class Coupon(OrgScoped, Base):
    __tablename__ = "coupons"
    __table_args__ = (
        Index("uq_coupons_org_code", "org_id", "code", unique=True),        # DB-06
        CheckConstraint(_one_of("kind", ("pct", "fixed")), name="kind_valid"),   # DB-07
        CheckConstraint("value >= 0", name="value_nonneg"),
        CheckConstraint("min_total >= 0", name="min_total_nonneg"),
        CheckConstraint("uses >= 0 AND max_uses >= 0 AND (max_uses = 0 OR uses <= max_uses)",
                        name="uses_in_range"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    # 144bi: a coupon issued to a specific returning client (null = public code).
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(10), default="pct")        # pct|fixed
    value: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    min_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    max_uses: Mapped[int] = mapped_column(Integer, default=0)           # 0 = unlimited
    uses: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class LoyaltyLedger(OrgScoped, Base):
    """Per-client points: + earn on paid invoices, − burn at redemption."""
    __tablename__ = "loyalty_ledger"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id"), index=True)
    points: Mapped[float] = mapped_column(Money(14, 2))                        # + earn / − burn
    ref_type: Mapped[Optional[str]] = mapped_column(String(20))         # payment|order|manual
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    note: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ── Phase 1: numbering engine + legal entities ──────────────────────────────
class NumberSequence(OrgScoped, Base):
    """A per-scope document counter driven by a token template
    ({D}{M}{Y}{C:n}). scope_key: 'org' | 'loc:{id}' | 'entity:{id}'."""
    __tablename__ = "number_sequences"
    __table_args__ = (UniqueConstraint("org_id", "doc_type", "scope_key", name="uq_numseq_scope"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    doc_type: Mapped[str] = mapped_column(String(20))     # order|invoice|inquiry|sale|po|transfer
    scope_key: Mapped[str] = mapped_column(String(60), default="org")
    template: Mapped[str] = mapped_column(String(60))
    next_value: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class LegalEntity(OrgScoped, Base):
    """A billing entity used to issue invoices with its own details + numbering."""
    __tablename__ = "legal_entities"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[Optional[str]] = mapped_column(Text)
    tax_id: Mapped[Optional[str]] = mapped_column(String(60))
    details: Mapped[Optional[str]] = mapped_column(Text)      # free-form for print
    # 144hk — richer legal-entity print variables (Orderry parity)
    registration_no: Mapped[Optional[str]] = mapped_column(String(80))
    vat_no: Mapped[Optional[str]] = mapped_column(String(80))
    bank_name: Mapped[Optional[str]] = mapped_column(String(160))
    bank_account: Mapped[Optional[str]] = mapped_column(String(120))
    phone: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(160))
    director: Mapped[Optional[str]] = mapped_column(String(160))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ── Phase 2: tax engine depth ───────────────────────────────────────────────
class TaxGroup(OrgScoped, Base):
    __tablename__ = "tax_groups"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    member_tax_ids: Mapped[str] = mapped_column(Text, default="[]")   # JSON list of Tax.id
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TaxRule(OrgScoped, Base):
    """Ordered default tax stack per document family. Lower priority = applied
    first / highest precedence (Orderry: 'first tax has the highest priority')."""
    __tablename__ = "tax_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    doc_family: Mapped[str] = mapped_column(String(20))    # tickets_sales|posting
    tax_id: Mapped[str] = mapped_column(String, ForeignKey("taxes.id"))
    priority: Mapped[int] = mapped_column(Integer, default=0)


class TaxStackBackfillLog(OrgScoped, Base):
    """Migration taxbf01: one row per shop whose job tax stack was set to its default tax, with
    the stack it had before, so the migration's downgrade can put it back."""
    __tablename__ = "tax_stack_backfill_log"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    org_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    previous_tax_ids: Mapped[str] = mapped_column(Text, nullable=False)   # JSON list, priority order
    tax_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class TaxException(OrgScoped, Base):
    """Override the default stack for a specific labor/service/product/category."""
    __tablename__ = "tax_exceptions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    doc_family: Mapped[str] = mapped_column(String(20))    # tickets_sales|posting
    target_type: Mapped[str] = mapped_column(String(20))   # labor|service|product|category
    target_id: Mapped[str] = mapped_column(String)
    tax_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("taxes.id"))  # None + exempt=True => no tax
    exempt: Mapped[bool] = mapped_column(Boolean, default=False)
    taxation_system: Mapped[Optional[str]] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)



class PriceTypeItem(OrgScoped, Base):
    """Explicit price for a catalog item within a price type; overrides the
    cost x markup derivation when present."""
    __tablename__ = "price_type_items"
    __table_args__ = (UniqueConstraint("price_type_id", "item_type", "item_id", name="uq_ptitem"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    price_type_id: Mapped[str] = mapped_column(String, ForeignKey("price_types.id"))
    item_type: Mapped[str] = mapped_column(String(10))   # product|service
    item_id: Mapped[str] = mapped_column(String)
    price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)


class PriceTypeTier(OrgScoped, Base):
    """144he — quantity break: at or above min_qty, this price type uses tier_markup_pct
    instead of its base markup. Highest matching min_qty wins."""
    __tablename__ = "price_type_tiers"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    price_type_id: Mapped[str] = mapped_column(String, ForeignKey("price_types.id"), index=True)
    min_qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    markup_pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)



class Directory(OrgScoped, Base):
    """A named, org-customizable reference list (asset types, manufacturers,
    cancel reasons, lead sources...) that feeds dropdowns app-wide. `key` is a
    stable slug; some directories are system-seeded and cannot be deleted."""
    __tablename__ = "directories"
    __table_args__ = (UniqueConstraint("org_id", "key", name="uq_directory_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    key: Mapped[str] = mapped_column(String(40))          # asset_type|manufacturer|cancel_reason|lead_source|...
    name: Mapped[str] = mapped_column(String(80))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class DirectoryItem(OrgScoped, Base):
    __tablename__ = "directory_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    directory_id: Mapped[str] = mapped_column(String, ForeignKey("directories.id"), index=True)
    value: Mapped[str] = mapped_column(String(120))
    parent_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("directory_items.id", ondelete="SET NULL"))   # for hierarchical lists (mfr -> model)
    # 144hi — per-location visibility (Orderry): null = visible at every location
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"), index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# ─────────────────────────────────────────────
# INDUSTRY TEMPLATES — per-template asset directories
#
# These directories are ALWAYS scoped by (org_id, template_key) so an industry's
# asset structure never leaks into another. A phone shop's brands/models can never
# appear under Small Engine, and "Yamaha" can exist independently under
# powersports, marine, small_engine and bike as distinct rows. The code-level
# source of truth for labels, field schemas, default groups and scan kinds lives
# in backend/services/industry.py; these tables hold the org-editable data.
# ─────────────────────────────────────────────

class AssetGroup(OrgScoped, Base):
    """A per-template asset category (e.g. Phone/Tablet for mobile, Car/Truck for
    auto, Boat/Trailer for marine). Scoped by org + template_key."""
    __tablename__ = "asset_groups"
    __table_args__ = (UniqueConstraint("org_id", "template_key", "key", name="uq_asset_group_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    template_key: Mapped[str] = mapped_column(String(30), index=True)   # mobile_phone|computer|auto|...
    key: Mapped[str] = mapped_column(String(50))          # stable slug, e.g. "phone"
    label: Mapped[str] = mapped_column(String(80))        # display, e.g. "Phone"
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)  # seeded default group
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AssetBrand(OrgScoped, Base):
    """A brand within a template (optionally narrowed to one asset group). Two
    rows named the same under different templates are intentionally distinct."""
    __tablename__ = "asset_brands"
    __table_args__ = (
        UniqueConstraint("org_id", "template_key", "asset_group_id", "name",
                         name="uq_asset_brand_name"),
        # group-specific brands are covered above; this closes the template-wide
        # case (asset_group_id NULL), where SQLite treats NULLs as distinct.
        Index("uq_asset_brand_tpl_wide", "org_id", "template_key", "name", unique=True,
              sqlite_where=text("asset_group_id IS NULL"),
              postgresql_where=text("asset_group_id IS NULL")),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    template_key: Mapped[str] = mapped_column(String(30), index=True)
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AssetModel(OrgScoped, Base):
    """A model under a brand, within a template (and optionally a group)."""
    __tablename__ = "asset_models"
    __table_args__ = (UniqueConstraint("org_id", "template_key", "brand_id", "name",
                                       name="uq_asset_model_name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    template_key: Mapped[str] = mapped_column(String(30), index=True)
    brand_id: Mapped[str] = mapped_column(String, ForeignKey("asset_brands.id"), index=True)
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    year_from: Mapped[Optional[int]] = mapped_column(Integer)
    year_to: Mapped[Optional[int]] = mapped_column(Integer)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AssetIdentifierRule(OrgScoped, Base):
    """Which identifier kind is primary (and which are allowed) for a template,
    optionally overridden per asset group. Drives template-aware scanning so a
    phone never shows VIN and a car never shows IMEI. asset_group_id null = the
    template-wide default rule."""
    __tablename__ = "asset_identifier_rules"
    __table_args__ = (UniqueConstraint("org_id", "template_key", "asset_group_id",
                                       name="uq_asset_ident_rule"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    template_key: Mapped[str] = mapped_column(String(30), index=True)
    asset_group_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("asset_groups.id"), index=True)
    primary_kind: Mapped[str] = mapped_column(String(16))          # imei|vin|hin|serial|asset_tag|barcode|engine_serial
    allowed_kinds: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
class XeroConnection(OrgScoped, Base):
    """QuickBooks Online OAuth connection state for an org (Phase 2C)."""
    __tablename__ = "xero_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True, unique=True)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64))
    access_token: Mapped[Optional[str]] = mapped_column(Text)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    environment: Mapped[str] = mapped_column(String(12), default="sandbox")
    connected: Mapped[bool] = mapped_column(Boolean, default=False)
    state_nonce: Mapped[Optional[str]] = mapped_column(String(64))  # CSRF nonce for the OAuth round-trip
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class MediaBlob(OrgScoped, Base):
    """B3: an offloaded media object. The row holds metadata + a storage key;
    the bytes live in the configured backend (local FS or S3), not the DB.
    When MEDIA_BACKEND=db (legacy), `inline_data` still holds the payload so
    nothing breaks during migration."""
    __tablename__ = "media_blobs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    backend: Mapped[str] = mapped_column(String(10), default="db")   # db|local|s3
    storage_key: Mapped[Optional[str]] = mapped_column(String(300))  # path/object key when offloaded
    inline_data: Mapped[Optional[str]] = mapped_column(Text)         # base64/data-url when backend=db
    mime: Mapped[Optional[str]] = mapped_column(String(100))
    name: Mapped[Optional[str]] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # PR E (isolation L1): the job or customer the file belongs to, so /api/media/{id} applies that
    # record's scope. Set once, by the first attach (services.media.bind); none = shop-wide, as before
    # (product images, logos, PO files, unattached uploads).
    # use_alter: orders.signature_blob_id points back here, so the pair is a cycle
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey(
        "orders.id", ondelete="SET NULL", use_alter=True, name="fk_media_blobs_order_id"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey(
        "clients.id", ondelete="SET NULL", use_alter=True, name="fk_media_blobs_client_id"), index=True)


RECORD_ATTACHMENT_TYPES = ("transaction", "expense")


class RecordAttachment(OrgScoped, Base):
    """P2-09: a file (a receipt, an invoice) attached to a money record: a transaction or an expense.

    The single source of who may open the file: /api/media/{id} looks here first, and a file
    listed here opens only for finance viewers who can see the record (routers/media). Files are
    uploaded inline with the attach request, never adopted by blob id, so a row here always
    names the record the file was uploaded for. media_blobs is left as it is."""
    __tablename__ = "record_attachments"
    __table_args__ = (
        Index("ix_record_attachments_record", "org_id", "record_type", "record_id"),
        CheckConstraint(_one_of("record_type", RECORD_ATTACHMENT_TYPES), name="record_type_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))  # indexed by ix_record_attachments_record
    record_type: Mapped[str] = mapped_column(String(20))
    record_id: Mapped[str] = mapped_column(String)
    blob_id: Mapped[str] = mapped_column(String, ForeignKey("media_blobs.id", ondelete="CASCADE"), unique=True)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"),
                                                         index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class MediaUsageAlert(OrgScoped, Base):
    """PERF-22: a shop's stored media went past MEDIA_ALERT_BYTES. Platform admins only (shown in
    /admin and /metrics); shops never see it and nothing is blocked. One open row per shop
    (cleared_at IS NULL): the sweep opens it on the crossing and closes it when the shop drops back
    below, so the next crossing alerts again and a shop that stays over alerts once."""
    __tablename__ = "media_usage_alerts"
    __table_args__ = (Index("uq_media_usage_alerts_open", "org_id", unique=True,
                            sqlite_where=text("cleared_at IS NULL"), postgresql_where=text("cleared_at IS NULL")),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)            # stored media at the last sweep
    threshold_bytes: Mapped[int] = mapped_column(BigInteger, default=0)  # MEDIA_ALERT_BYTES when it crossed
    crossed_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime)



class EmailConnection(OrgScoped, Base):
    """A6: per-org OAuth email account (Gmail/Outlook) for sending notifications
    from the shop's own address. Gated like every provider — inert until
    connected. Tokens are stored for the send path; refresh handled at send time."""
    __tablename__ = "email_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    provider: Mapped[str] = mapped_column(String(10))              # gmail|outlook
    email_address: Mapped[Optional[str]] = mapped_column(String(200))
    sender_name: Mapped[Optional[str]] = mapped_column(String(120))
    access_token: Mapped[Optional[str]] = mapped_column(Text)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    connected: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    state_nonce: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)



class Call(OrgScoped, Base):
    """A7 — a VoIP call record (inbound/outbound), linked to a client if matched.
    Populated by the provider webhook; the provider itself is a gated seam."""
    __tablename__ = "calls"
    # D1: one row per provider call (Twilio CallSid), so webhook retries never duplicate.
    # whh1 (B9): the generic call webhook upserts on the provider's own call id.
    __table_args__ = (Index("uq_calls_org_provider_sid", "org_id", "provider_sid", unique=True),
                      Index("uq_calls_org_provider_external", "org_id", "provider", "external_id", unique=True))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    provider: Mapped[str] = mapped_column(String(20), default="manual")   # aircall|twilio|zadarma|manual
    direction: Mapped[str] = mapped_column(String(10), default="inbound") # inbound|outbound
    from_number: Mapped[Optional[str]] = mapped_column(String(40))
    to_number: Mapped[Optional[str]] = mapped_column(String(40))
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    employee_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    status: Mapped[str] = mapped_column(String(20), default="completed")  # ringing|completed|missed|voicemail
    duration_s: Mapped[int] = mapped_column(Integer, default=0)
    recording_url: Mapped[Optional[str]] = mapped_column(String(400))
    external_id: Mapped[Optional[str]] = mapped_column(String(120))
    provider_sid: Mapped[Optional[str]] = mapped_column(String(64))       # D1: Twilio CallSid
    # ── Build 105: VoIP + AI depth ────────────────────────────────────────────
    transcript: Mapped[Optional[str]] = mapped_column(Text)
    summary: Mapped[Optional[str]] = mapped_column(Text)
    sentiment: Mapped[Optional[str]] = mapped_column(String(12))     # positive|neutral|negative
    ai_processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class MarketingSpend(OrgScoped, Base):
    """P3-08: what the shop spent on a source (and campaign) in a month, entered by hand, so the
    Marketing report can show cost per paying job (mk03)."""
    __tablename__ = "marketing_spend"
    __table_args__ = (Index("ix_marketing_spend_org_month", "org_id", "month"),
                      CheckConstraint("amount >= 0", name="amount_not_negative"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    month: Mapped[date] = mapped_column(Date)                 # the first day of the month
    source: Mapped[str] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Money(12, 2), default=Decimal("0"), server_default="0")
    note: Mapped[Optional[str]] = mapped_column(String(200))
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now)


class Campaign(OrgScoped, Base):
    """A7 — a marketing campaign (SMS/email blast to a client segment)."""
    __tablename__ = "campaigns"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    channel: Mapped[str] = mapped_column(String(10), default="sms")       # sms|email
    subject: Mapped[Optional[str]] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    segment: Mapped[str] = mapped_column(String(20), default="all")       # all|loyalty|lapsed
    status: Mapped[str] = mapped_column(String(20), default="draft")      # draft|sent
    recipients: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class SsoConnection(OrgScoped, Base):
    """SSO groundwork — per-org identity provider config (SAML/OIDC). Metadata
    only; the actual assertion/token exchange is a gated seam (needs an IdP)."""
    __tablename__ = "sso_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    protocol: Mapped[str] = mapped_column(String(10), default="oidc")     # oidc|saml
    display_name: Mapped[str] = mapped_column(String(120), default="")
    issuer: Mapped[Optional[str]] = mapped_column(String(300))            # OIDC issuer / SAML entityID
    client_id: Mapped[Optional[str]] = mapped_column(String(200))
    client_secret: Mapped[Optional[str]] = mapped_column(String(300))
    metadata_url: Mapped[Optional[str]] = mapped_column(String(400))
    email_domain: Mapped[Optional[str]] = mapped_column(String(120))     # auto-route logins from this domain
    # Audit SEC-07: the domain routes logins only once the shop proves it owns it, by publishing
    # "tekly-sso-verification=<domain_token>" as a DNS TXT record (routers/sso.verify_domain).
    domain_token: Mapped[Optional[str]] = mapped_column(String(64))
    domain_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AutomationRule(OrgScoped, Base):
    """Build 144w — workflow automation: WHEN an event happens (and optional
    conditions match) THEN run an action beyond messaging.

    Complements NotificationRule (which owns the *messaging* side — delays,
    working hours, reminders). This engine owns the *do-something* actions
    Orderry's automation offers: create a task, assign a technician, tag the
    order, or call a webhook. Conditions and action_config are JSON blobs so the
    schema stays stable as we add fields.
    """
    __tablename__ = "automation_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(140))
    # order_created|status_changed|estimate_approved|payment_received|order_overdue|low_stock
    event: Mapped[str] = mapped_column(String(32), index=True)
    trigger_status: Mapped[Optional[str]] = mapped_column(String(60))   # for status_changed
    conditions: Mapped[Optional[str]] = mapped_column(Text)             # JSON list of {field,op,value}
    action_type: Mapped[str] = mapped_column(String(24))               # create_task|assign|add_tag|webhook|notify
    action_config: Mapped[Optional[str]] = mapped_column(Text)         # JSON action params
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    last_fired_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    fire_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # tk01: when the rule last went live (created, switched on, or its event changed). The scheduled
    # sweep only fires time-based rules for things that became due AFTER this, so switching a rule
    # on never fires it at the shop's whole historical backlog.
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now)


class AutomationFire(OrgScoped, Base):
    """tk01: a time-based rule fired for one subject in one episode (order X overdue since T, part
    Y low on stock). The hourly sweep checks it first, so repeated runs never re-fire a webhook,
    task or tag for the same thing."""
    __tablename__ = "automation_fires"
    __table_args__ = (UniqueConstraint("rule_id", "subject_ref", name="uq_automation_fires_rule_subject"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String, ForeignKey("automation_rules.id", ondelete="CASCADE"))
    subject_ref: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TaskOverdueAlert(OrgScoped, Base):
    """tk02: one assignee was told a task is overdue, for its current due time. The unique pair is
    the database guard that makes the overdue sweep send at most one alert per person per overdue
    spell (a second worker or a retried tick inserts nothing and sends nothing). Rows are deleted
    when the due time moves later, which re-arms the alert; someone added later has no row yet and
    gets their own alert."""
    __tablename__ = "task_overdue_alerts"
    __table_args__ = (UniqueConstraint("task_id", "employee_id", name="uq_task_overdue_alerts_task_employee"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    task_id: Mapped[str] = mapped_column(String, ForeignKey("tasks.id", ondelete="CASCADE"))
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)



class PartArrival(OrgScoped, Base):
    """P3-05: stock came in for a job that was waiting for it ("Part arrived: iPhone 13 screen").

    One row per job per arrival (services/part_arrivals). It shows on the job until someone acts
    on it (dismisses it, or texts the customer) or the job moves on: a row is live only while
    `cleared_at` is null and the job is still in the status it was in (`status`) when the part
    came in. The customer text is only ever sent by a person, never from here."""
    __tablename__ = "part_arrivals"
    __table_args__ = (Index("ix_part_arrivals_org_order", "org_id", "order_id"),)   # also serves org_id alone
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    order_id: Mapped[str] = mapped_column(String, ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    part_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)
    parts: Mapped[str] = mapped_column(String(300))            # display names, "iPhone 13 screen, Battery"
    status: Mapped[str] = mapped_column(String(50))            # the job's status when the part came in
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    cleared_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"),
                                                         index=True)
    cleared_how: Mapped[Optional[str]] = mapped_column(String(20))   # dismissed | sent (the customer was messaged) | switched_off

all_models = [
    Organisation, Location, Role, Employee, Shift, WageRecord,
    Client, Device, OrderStatus, Order, OrderLine, OrderItem, OrderStatusLog, OrderComment,
    LegalEntity, NumberSequence,
    Part, ProductBarcode, StockLevel, StockMovement, Supplier, PurchaseOrder, POLine, Service, SavedFilter, Tax,
    Invoice, InvoiceLine, Payment, CashShift, Expense, Account, CashFlowItem, Transaction,
    Task, NotificationTemplate, CustomField, AuditLog, EventFeedItem,
    WorkOrderType, StatusTransition, AssetMovement, StockReservation, StorageBin,
    CommissionRule, EmployeeBalanceLedger, PayrollRun, StockItemBatch, SerializedItem, SerialEvent, NotificationLog, Lead, LeadType, PriceType, Sale, SaleLine, Stocktake, StocktakeLine, StocktakeSerial, ClientReturn, ClientReturnLine, Refund, StockTransfer, StockTransferLine, Bundle, BundleComponent, Appointment, ChatThread, ChatMessage,
    Feedback, FeedbackSettings, DocumentTemplate, GeneratedDocument, Resource,
    TimeEntry, TimeEntryAudit, WebhookEndpoint, WebhookDelivery,
    ApiKey, PaymentIntent, QboConnection, IntegrationMapping, IntegrationSyncLog,
    Category,
    StaffNotification, PushSubscription,
    ChecklistTemplate, ChecklistTemplateItem, OrderChecklistItem,
    GiftCard, GiftCardLedger, Coupon, LoyaltyLedger,
    NumberSequence, LegalEntity, TaxGroup, TaxRule, TaxStackBackfillLog, TaxException,
    XeroConnection,
    Directory, DirectoryItem,
    AssetGroup, AssetBrand, AssetModel, AssetIdentifierRule,
    MediaBlob,
    Call, Campaign, SsoConnection,
    EmailConnection,
    PriceTypeItem,
    NotificationPreference,
    AutomationRule, AutomationFire, TaskOverdueAlert,
    PartArrival,
]


class PurchaseReturn(OrgScoped, Base):
    """Build 87 — a return-to-supplier document.

    The mirror image of a posting: stock leaves the warehouse and the money owed to
    the supplier is credited back (either to their balance or as a cash refund).
    Orderry keeps these as first-class documents with their own list and filters;
    a return that has been paid out can't be deleted until its payment is removed.
    """
    __tablename__ = "purchase_returns"
    __table_args__ = (
        Index("uq_purchase_returns_org_number", "org_id", "number", unique=True,     # DB-05
              sqlite_where=text("number IS NOT NULL"), postgresql_where=text("number IS NOT NULL")),
        CheckConstraint(_one_of("status", ("posted", "deleted")), name="status_valid"),     # DB-07
        CheckConstraint(_one_of("settlement", ("balance", "cash")), name="settlement_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    number: Mapped[Optional[str]] = mapped_column(String(40))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)
    supplier_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("suppliers.id"), index=True)
    settlement: Mapped[str] = mapped_column(String(16), default="balance")  # balance|cash
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"))
    total: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    status: Mapped[str] = mapped_column(String(16), default="posted")  # posted|deleted
    note: Mapped[Optional[str]] = mapped_column(Text)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)  # a paid return can't be deleted
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class PurchaseReturnLine(OrgScoped, Base):
    __tablename__ = "purchase_return_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    return_id: Mapped[str] = mapped_column(String, ForeignKey("purchase_returns.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    serialized_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("serialized_items.id"))
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1)
    unit_cost: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    total: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)


class WriteOff(OrgScoped, Base):
    """Build 88 — a write-off document.

    Previously a write-off was a fire-and-forget stock movement, so it could never be
    corrected. Orderry models it as an editable document whose **deletion restores the
    stock**, with per-line comments that can be private (internal) or public.
    """
    __tablename__ = "write_offs"
    # Lists page newest-first inside one shop (audit 29 Oct 2026).
    __table_args__ = (Index("ix_write_offs_org_id_created_at", "org_id", "created_at"),
                      Index("uq_write_offs_org_number", "org_id", "number", unique=True,     # DB-05
                            sqlite_where=text("number IS NOT NULL"), postgresql_where=text("number IS NOT NULL")),
                      CheckConstraint(_one_of("status", ("posted", "reverted")), name="status_valid"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    number: Mapped[Optional[str]] = mapped_column(String(40))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)
    reason: Mapped[Optional[str]] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="posted")  # posted|reverted
    note: Mapped[Optional[str]] = mapped_column(Text)
    total_cost: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    reverted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class WriteOffLine(OrgScoped, Base):
    __tablename__ = "write_off_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    write_off_id: Mapped[str] = mapped_column(String, ForeignKey("write_offs.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    serialized_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("serialized_items.id"))
    bin_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("storage_bins.id"), index=True)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1)
    unit_cost: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    comment: Mapped[Optional[str]] = mapped_column(Text)          # internal by default
    comment_public: Mapped[bool] = mapped_column(Boolean, default=False)


class Posting(OrgScoped, Base):
    """Build 93 — a stock posting (goods-in) as an editable document.

    Postings were a fire-and-forget bulk inflow, so a mistyped purchase price was
    permanent and quietly poisoned the moving-average cost. Now the posting is a
    document: it can be corrected while unpaid, deleting it takes the stock back out,
    and the settlement (supplier balance vs cash) is recorded rather than implied.
    """
    __tablename__ = "postings"
    # Lists page newest-first inside one shop (audit 29 Oct 2026).
    __table_args__ = (Index("ix_postings_org_id_created_at", "org_id", "created_at"),
                      Index("uq_postings_org_number", "org_id", "number", unique=True,     # DB-05
                            sqlite_where=text("number IS NOT NULL"), postgresql_where=text("number IS NOT NULL")),
                      CheckConstraint(_one_of("status", ("posted", "deleted")), name="status_valid"),
                      CheckConstraint(_one_of("settlement", ("balance", "cash")), name="settlement_valid"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    number: Mapped[Optional[str]] = mapped_column(String(40))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"), index=True)
    supplier_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("suppliers.id"), index=True)
    settlement: Mapped[str] = mapped_column(String(16), default="balance")  # balance|cash
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"))
    reference: Mapped[Optional[str]] = mapped_column(String(120))   # supplier invoice no.
    total: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    status: Mapped[str] = mapped_column(String(16), default="posted")  # posted|deleted
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class PostingLine(OrgScoped, Base):
    __tablename__ = "posting_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    posting_id: Mapped[str] = mapped_column(String, ForeignKey("postings.id"), index=True)
    part_id: Mapped[str] = mapped_column(String, ForeignKey("parts.id"), index=True)
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1)
    unit_cost: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)
    markup_pct: Mapped[Optional[float]] = mapped_column(Money(9, 4))
    price_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("price_types.id"))
    total: Mapped[Numeric] = mapped_column(Money(12, 2), default=0)


class LabelTemplate(OrgScoped, Base):
    """Build 95 — a printable label or price tag.

    `fields` is the ordered list of things to show (name, sku, price, barcode…), so one
    template serves a shelf tag and another a small product label without new code.
    """
    __tablename__ = "label_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16), default="label")  # label|price_tag
    width_mm: Mapped[float] = mapped_column(Float, default=50)
    height_mm: Mapped[float] = mapped_column(Float, default=30)
    price_type_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("price_types.id"))
    fields: Mapped[Optional[dict]] = mapped_column(
        JSON, default=lambda: ["name", "sku", "price", "barcode"])
    barcode_type: Mapped[str] = mapped_column(String(12), default="code128")  # code128|qr
    # opa: which product field the barcode encodes, and the symbology chosen per field
    barcode_field: Mapped[Optional[str]] = mapped_column(String(12))   # barcode|sku|code|mpn (null = barcode)
    barcode_types: Mapped[Optional[dict]] = mapped_column(JSON)        # {"mpn": "code128", "barcode": "ean13"}
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AutomationSetting(OrgScoped, Base):
    """Build 97 — a per-org automation toggle with a small JSON config.

    Keyed by name (`task_on_missed_call`, …) so new automations don't each need a column.
    Kept deliberately simple: a bool and a config blob is enough for the rules we have,
    and anything richer already belongs in the NotificationRule engine.
    """
    __tablename__ = "automation_settings"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    key: Mapped[str] = mapped_column(String(40), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class InboxThread(OrgScoped, Base):
    """Build 104 — one conversation with one customer, across whatever channel it
    arrived on. The unified inbox exists so the front desk stops tab-hopping between
    WhatsApp, SMS, social DMs and email: every message lands in one stream keyed by
    thread, and a job or invoice can be raised straight from it.
    """
    __tablename__ = "inbox_threads"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    channel: Mapped[str] = mapped_column(String(16), index=True)   # whatsapp|sms|email|facebook|instagram|call
    external_id: Mapped[Optional[str]] = mapped_column(String(160), index=True)  # provider thread id
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    subject: Mapped[Optional[str]] = mapped_column(String(240))
    handle: Mapped[Optional[str]] = mapped_column(String(160))     # phone / email / social handle
    assigned_to_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|snoozed|closed
    unread: Mapped[bool] = mapped_column(Boolean, default=True)
    last_message_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)  # if converted
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class InboxMessage(OrgScoped, Base):
    """Build 104 — a single message within a thread."""
    __tablename__ = "inbox_messages"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String, ForeignKey("inbox_threads.id"), index=True)
    direction: Mapped[str] = mapped_column(String(8))              # inbound|outbound
    body: Mapped[Optional[str]] = mapped_column(Text)
    media_url: Mapped[Optional[str]] = mapped_column(String(400))
    author_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))  # outbound sender
    external_id: Mapped[Optional[str]] = mapped_column(String(160))
    delivered: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class EmailAccount(OrgScoped, Base):
    """Build 106 — one of up to N connected sending mailboxes for the org, with a
    per-account allow-list of who may send from it. Multi-account email with sender
    permissions keeps a personal inbox from becoming a shared free-for-all.
    """
    __tablename__ = "email_accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    address: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[Optional[str]] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(16), default="gmail")   # gmail|smtp|outlook
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    allowed_employee_ids: Mapped[Optional[list]] = mapped_column(JSON, default=list)  # empty = everyone
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class EcommerceIntegration(OrgScoped, Base):
    """Build 107 — a connected online store. Product and order sync run against this
    record; credentials are referenced, never stored in the clear here.
    """
    __tablename__ = "ecommerce_integrations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    platform: Mapped[str] = mapped_column(String(16))             # shopify|woocommerce|etsy|amazon
    store_url: Mapped[Optional[str]] = mapped_column(String(240))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id"))
    warehouse_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("warehouses.id"))
    credential_ref: Mapped[Optional[str]] = mapped_column(String(120))  # secret manager handle
    sync_products: Mapped[bool] = mapped_column(Boolean, default=True)
    sync_orders: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class EcommerceOrderMap(OrgScoped, Base):
    """Build 107 — maps an external store order to a Tekly order, so re-syncing the
    same store order updates rather than duplicates."""
    __tablename__ = "ecommerce_order_maps"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    integration_id: Mapped[str] = mapped_column(String, ForeignKey("ecommerce_integrations.id"), index=True)
    external_order_id: Mapped[str] = mapped_column(String(160), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    external_status: Mapped[Optional[str]] = mapped_column(String(40))
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ApprovalRequest(OrgScoped, Base):
    """Build 108 — a pending approval for an action that exceeds a role's authority,
    e.g. a refund above the refund ceiling. Rather than a blunt allow/deny permission,
    a sensitive action can be *requested* and an authorised employee approves or rejects
    it, leaving an auditable record.
    """
    __tablename__ = "approval_requests"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))                 # refund|discount|retro_edit
    amount: Mapped[Optional[Numeric]] = mapped_column(Money(12, 2))
    ref_type: Mapped[Optional[str]] = mapped_column(String(40))
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    requested_by_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id"))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|approved|rejected
    decided_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class ClientLedgerEntry(OrgScoped, Base):
    """Build 116 — append-only movements on a contact's balance.

    Every advance (client pays money in), payout (we return money), invoice charge, and
    manual adjustment posts one row here. The contact's ``balance`` is the running sum;
    keeping the individual movements means the Balance tab can show a full audited history
    the way Orderry does, rather than just a single number.
    """
    __tablename__ = "client_ledger_entries"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id"), index=True)
    entry_type: Mapped[str] = mapped_column(String(16))   # advance|payout|charge|adjustment
    amount: Mapped[Numeric] = mapped_column(Money(12, 2))  # signed: + owed to us, - we owe
    note: Mapped[Optional[str]] = mapped_column(Text)
    ref_type: Mapped[Optional[str]] = mapped_column(String(32))
    ref_id: Mapped[Optional[str]] = mapped_column(String)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class MergeLog(OrgScoped, Base):
    """Build 144aj — one record per contact merge, enough to reverse it.

    A merge hard-deletes the source contacts after re-pointing their history at the target.
    To make that recoverable we snapshot each source's full row and record exactly which
    records moved (and from which source) plus the target fields/balance we changed, so an
    undo can recreate the sources with their original ids and put everything back.
    """
    __tablename__ = "merge_logs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    entity_type: Mapped[Optional[str]] = mapped_column(String(20))       # null = contacts; "asset" = items (services/asset_merge.py)
    target_id: Mapped[str] = mapped_column(String, index=True)
    source_snapshots: Mapped[list] = mapped_column(JSON, default=list)   # full column dicts of each deleted source
    moved: Mapped[dict] = mapped_column(JSON, default=dict)              # {model: {record_id: original_source_id}}
    target_before: Mapped[dict] = mapped_column(JSON, default=dict)      # target's filled fields + balance before the merge
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class DeletedRecord(OrgScoped, Base):
    """P2-14 — "Recently deleted": an encrypted copy of a deleted contact, kept KEEP_DAYS (30) so
    it can be restored with its original id (services/recently_deleted). The daily retention job
    purges expired copies; a GDPR erase never keeps one and purges any copy already kept.

    The copy is the full row as JSON, Fernet-encrypted with TOKEN_ENCRYPTION_KEY (services/crypto),
    so the name shown in the list is read from it, never stored in clear."""
    __tablename__ = "deleted_records"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    entity_type: Mapped[Optional[str]] = mapped_column(String(30))    # "client"
    entity_id: Mapped[Optional[str]] = mapped_column(String, index=True)
    payload_enc: Mapped[Optional[str]] = mapped_column(Text)
    deleted_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)


class MessageTemplate(OrgScoped, Base):
    """Build 143 — a reusable message snippet the front desk inserts into a reply
    (Phase 4: templates + snippet insertion). Org-scoped, per channel."""
    __tablename__ = "message_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    channel: Mapped[str] = mapped_column(String(16), default="any")   # any|email|sms|whatsapp
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class OrgIntegrationCredential(OrgScoped, Base):
    """Per-org (per-shop) provider credentials for the multi-tenant integrations.

    This is what makes the keyed connectors (Stripe/Square/SumUp, Twilio, SMTP,
    Meta, …) truly per-tenant: each shop stores its OWN keys here, encrypted at
    rest, instead of sharing one global set from server env. The effective-creds
    resolver prefers this row and falls back to env only as an operator default.
    One row per (org, provider); the secret fields live inside `data_enc`.
    """
    __tablename__ = "org_integration_credentials"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    provider: Mapped[str] = mapped_column(String(20))     # stripe|square|sumup|twilio|smtp|meta
    data_enc: Mapped[Optional[str]] = mapped_column(Text)  # Fernet-encrypted JSON of the fields
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    __table_args__ = (UniqueConstraint("org_id", "provider", name="uq_org_integration_cred"),)


class CustomReport(OrgScoped, Base):
    """A user-defined report (custom report builder). `config` is a JSON spec —
    {source, columns, filters, group_by, aggregate, sort} — validated server-side
    against a strict whitelist before it ever touches the DB. Org-scoped."""
    __tablename__ = "custom_reports"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    config: Mapped[dict] = mapped_column(JSON)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class CreditNote(OrgScoped, Base):
    """opb — a credit note: money the shop owes back to a client, as a numbered, locked document.

    draft → issued (locked, numbered via services/numbering doc_type "credit_note") → canceled.
    Linked to an invoice it lowers that invoice's balance due (Invoice.credited); standalone it adds
    client credit. Either way issuing posts a "credit_note" movement to the contact ledger and
    canceling an issued note posts the reversal. The number is taken on issue, so deleted drafts
    never leave gaps in the sequence."""
    __tablename__ = "credit_notes"
    __table_args__ = (Index("ix_credit_notes_org_created", "org_id", "created_at"),
                      UniqueConstraint("org_id", "number", name="uq_credit_notes_org_number"))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    number: Mapped[Optional[str]] = mapped_column(String(50))          # set on issue
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id"), index=True)
    invoice_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="draft")   # draft|issued|canceled
    reason: Mapped[str] = mapped_column(String(500), default="")
    subtotal: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    tax_total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    issued_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    canceled_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    # Audit DB-12: no delete cascade (a draft's lines are deleted explicitly: services/credit_notes).
    lines: Mapped[list["CreditNoteLine"]] = relationship(
        cascade="save-update, merge", passive_deletes="all", order_by="CreditNoteLine.sort_order")


class CreditNoteLine(OrgScoped, Base):
    """opb — one credited line: qty × unit price, plus tax at tax_rate percent."""
    __tablename__ = "credit_note_lines"
    __table_args__ = (CheckConstraint("qty <> 0", name="qty_nonzero"),)   # DB-07 (w4s01): a document line moves something
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)   # DB-02: its own shop, filled from the parent (tenancy.ORG_PARENTS)
    credit_note_id: Mapped[str] = mapped_column(
        String, ForeignKey("credit_notes.id"), index=True)     # DB-12: no ON DELETE CASCADE (dbi01)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(String(500), default="")
    qty: Mapped[float] = mapped_column(Money(12, 3), default=1.0)
    unit_price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    tax_rate: Mapped[float] = mapped_column(Money(7, 3), default=0.0)   # percent
    net: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    tax: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    total: Mapped[float] = mapped_column(Money(12, 2), default=0.0)


class PaymentTerminal(OrgScoped, Base):
    """F2/F3 — a card reader the shop charges from (server-driven). provider is stripe|square, or
    simulated (local development only). reader_id is Stripe's tmr_… or Square's device id."""
    __tablename__ = "payment_terminals"
    __table_args__ = (UniqueConstraint("org_id", "provider", "reader_id", name="uq_payment_terminal_reader"),
                      # Review P8: a real (live) reader belongs to one shop. Sandbox test devices are
                      # shared ids by design (e.g. Square's documented ones), so only live rows count.
                      Index("uq_payment_terminal_live_reader", "provider", "reader_id", unique=True,
                            sqlite_where=text("test_mode = 0"), postgresql_where=text("NOT test_mode")))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    provider: Mapped[str] = mapped_column(String(20))
    reader_id: Mapped[str] = mapped_column(String(120))
    label: Mapped[str] = mapped_column(String(120))
    location_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("locations.id", ondelete="SET NULL"), index=True)
    provider_location: Mapped[Optional[str]] = mapped_column(String(120))   # Stripe tml_… the reader is registered to
    device_type: Mapped[Optional[str]] = mapped_column(String(60))
    test_mode: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TerminalCharge(OrgScoped, Base):
    """One attempt to take money on a reader, for a work order or a counter sale. Settled exactly
    once (webhook or status poll) into the cash system; payment_id links the recorded Payment."""
    __tablename__ = "terminal_charges"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    terminal_id: Mapped[str] = mapped_column(String, ForeignKey("payment_terminals.id"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    provider_ref: Mapped[Optional[str]] = mapped_column(String(120), index=True)   # pi_… / Square checkout id
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(120))        # Square payment id (refunds)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    sale_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("sales.id"), index=True)
    account_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("accounts.id"))
    amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="usd")
    status: Mapped[str] = mapped_column(String(16), default="pending")   # pending|processing|succeeded|declined|canceled|failed
    error: Mapped[Optional[str]] = mapped_column(Text)
    payment_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("payments.id"), unique=True)
    refunded_amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    created_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    # One open charge per reader, and per order / sale across readers, enforced by the database
    # (idg01): the start check alone was check-then-insert, so two taps at once could both pass it
    # and send two card charges. "pending" is services/terminal.OPEN.
    __table_args__ = (
        Index("uq_terminal_charges_open_per_reader", "terminal_id", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
        Index("uq_terminal_charges_open_per_order", "order_id", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
        Index("uq_terminal_charges_open_per_sale", "sale_id", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
    )


class PaymentWebhookEvent(OrgScoped, Base):
    """Provider webhook events already applied (Stripe evt_…, Square event_id): a redelivery is
    acknowledged without being applied twice."""
    __tablename__ = "payment_webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_payment_webhook_event"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(20))
    event_id: Mapped[str] = mapped_column(String(255))
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ImportBatch(OrgScoped, Base):
    """One committed spreadsheet import (Products, Services, Clients, Assets, Suppliers): who,
    which file, the counts, and what the undo needs — ids created, field values before an update,
    stock posted. `undone_at` is set once it has been rolled back."""
    __tablename__ = "import_batches"
    __table_args__ = (Index("ix_import_batches_org_kind", "org_id", "kind", "created_at"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    kind: Mapped[str] = mapped_column(String(20))
    file_name: Mapped[Optional[str]] = mapped_column(String(255))
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    created_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    undo: Mapped[Optional[dict]] = mapped_column(JSON)
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ImportMapping(OrgScoped, Base):
    """A remembered column mapping {sheet header: field} per list, and per supplier for
    postings / purchase orders (supplier_id NULL = the list's own default)."""
    __tablename__ = "import_mappings"
    __table_args__ = (Index("ix_import_mappings_org_kind", "org_id", "kind", "supplier_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    kind: Mapped[str] = mapped_column(String(20))
    supplier_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("suppliers.id", ondelete="CASCADE"))
    mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class IdempotencyRecord(OrgScoped, Base):
    """One row per client-chosen Idempotency-Key, so a create or a payment that is retried
    (double tap, a timeout on a phone's flaky connection) runs once and the retry gets the
    first answer back. `response` is null while the first request is still in flight.
    Rows older than 48h are swept by services/idempotency.sweep()."""
    __tablename__ = "idempotency_records"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    key: Mapped[str] = mapped_column(String(80))
    endpoint: Mapped[str] = mapped_column(String(80))
    # sha256 of what was asked (path ids + body), when the endpoint passes it: the same key sent
    # with a different request is refused instead of replaying the first answer for it (idg01).
    request_hash: Mapped[Optional[str]] = mapped_column(String(64))
    # Set in the same transaction as the work's first commit (idg01). Once set, the work's money
    # is in: the key is never released or taken over, so a retry can't post it again.
    committed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # Who holds the key right now (idg02): a retry that takes over a dead request's key gets a
    # new token, and the original's commits only go through while the token is still its own.
    claim_token: Mapped[Optional[str]] = mapped_column(String(32))
    response: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    __table_args__ = (UniqueConstraint("org_id", "key", name="uq_idempotency_org_key"),)


class BulkRun(OrgScoped, Base):
    """One bulk run (P2-02): who changed what on how many records, what its preview said, and
    whether it can still be undone. Runs are synchronous and capped at 500 rows; the per-row old
    and new values live in bulk_run_rows. kind: bulk | export | import."""
    __tablename__ = "bulk_runs"
    __table_args__ = (
        Index("ix_bulk_runs_org_created", "org_id", "created_at"),
        CheckConstraint("kind IN ('bulk','export','import')", name="kind_valid"),
        CheckConstraint("status IN ('running','done')", name="status_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(10), default="bulk", server_default="bulk")
    # Written "running" before the first job, "done" after the last: a run that stopped midway
    # still has its record and the rows of the jobs it changed, so it can be undone.
    status: Mapped[str] = mapped_column(String(10), default="done", server_default="done")
    entity_type: Mapped[str] = mapped_column(String(30), default="order", server_default="order")
    action: Mapped[str] = mapped_column(String(30))
    value: Mapped[Optional[str]] = mapped_column(String(100))
    label: Mapped[Optional[str]] = mapped_column(String(200))        # readable value: "Ready", "Anna"
    reason: Mapped[Optional[str]] = mapped_column(String(500))
    request_id: Mapped[Optional[str]] = mapped_column(String(64))    # the audit rows of this run
    total_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    done_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    preview: Mapped[Optional[dict]] = mapped_column(JSON)            # the dry-run result it ran after
    silent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())   # no customer messages
    undoable: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    undo_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    undone_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    undo_result: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BulkRunRow(OrgScoped, Base):
    """One record of a bulk run: its value before and after (the undo value), and what happened
    to it in the run and in the undo."""
    __tablename__ = "bulk_run_rows"
    __table_args__ = (Index("ix_bulk_run_rows_run", "run_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    run_id: Mapped[str] = mapped_column(String, ForeignKey("bulk_runs.id", ondelete="CASCADE"))
    entity_id: Mapped[str] = mapped_column(String)
    old_value: Mapped[Optional[str]] = mapped_column(String(100))
    new_value: Mapped[Optional[str]] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(10), default="done", server_default="done")   # done | skipped
    reason: Mapped[Optional[str]] = mapped_column(String(300))
    undo_outcome: Mapped[Optional[str]] = mapped_column(String(10))                            # restored | skipped
    undo_reason: Mapped[Optional[str]] = mapped_column(String(300))


class MessageHandoff(OrgScoped, Base):
    """A text or WhatsApp a staff member opened on their own phone from Tekly Go. Tekly fills in
    the message; the phone's own SMS/WhatsApp app sends it after the person taps Send, so Tekly
    can't know it was delivered, only what the person told us when they came back ("Sent?").
    state: opened → sent | cancelled, or unknown when nobody answered within 24h. Only `sent`
    goes into the customer's portal thread."""
    __tablename__ = "message_handoffs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id", ondelete="SET NULL"), index=True)
    client_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("clients.id", ondelete="SET NULL"))
    actor_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id", ondelete="SET NULL"))
    channel: Mapped[str] = mapped_column(String(10))            # sms|whatsapp
    template_id: Mapped[Optional[str]] = mapped_column(String)
    body: Mapped[str] = mapped_column(Text)
    to_number: Mapped[Optional[str]] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(12), default="opened")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class ApiIdempotencyKey(OrgScoped, Base):
    """apih1: a public-API write sent with an Idempotency-Key header. The same key with the same
    body replays the stored response; with a different body it is refused. Kept for 24 hours.
    status_code is None while the first request is still running."""
    __tablename__ = "api_idempotency_keys"
    __table_args__ = (UniqueConstraint("org_id", "key_id", "idem_key", name="uq_api_idempotency_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    key_id: Mapped[str] = mapped_column(String, ForeignKey("api_keys.id"), index=True)
    idem_key: Mapped[str] = mapped_column(String(255))
    route: Mapped[str] = mapped_column(String(80))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[Optional[int]] = mapped_column(Integer)
    response_body: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


# ── Memberships (docs/SPEC_memberships.md) ───────────────────────────────────────────────────────

class MembershipPlan(OrgScoped, Base):
    """What a shop sells: a list of included items, priced monthly and/or yearly."""
    __tablename__ = "membership_plans"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    template_key: Mapped[Optional[str]] = mapped_column(String(30))       # null = any asset
    asset_group_ids: Mapped[Optional[list]] = mapped_column(JSON)          # empty = any group
    price_monthly: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    price_yearly: Mapped[Optional[float]] = mapped_column(Money(12, 2))
    term: Mapped[str] = mapped_column(String(10), default="rolling")      # rolling|season
    season_start: Mapped[Optional[str]] = mapped_column(String(5))        # "MM-DD"
    season_end: Mapped[Optional[str]] = mapped_column(String(5))
    presale_days: Mapped[int] = mapped_column(Integer, default=60)
    late_join: Mapped[str] = mapped_column(String(10), default="prorated")  # prorated|full
    color: Mapped[str] = mapped_column(String(20), default="#0059ba")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class MembershipPlanItem(OrgScoped, Base):
    """One included item: a catalog service with a count per plan year, a discount, or a perk."""
    __tablename__ = "membership_plan_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    plan_id: Mapped[str] = mapped_column(String, ForeignKey("membership_plans.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="service")      # service|discount|perk
    service_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("services.id"))
    label: Mapped[str] = mapped_column(String(200), default="")
    qty: Mapped[int] = mapped_column(Integer, default=1)
    pct: Mapped[float] = mapped_column(Money(9, 4), default=0.0)
    applies_to: Mapped[str] = mapped_column(String(10), default="labour")  # labour|parts|both
    window_start: Mapped[Optional[str]] = mapped_column(String(5))        # "MM-DD", seasonal items
    window_end: Mapped[Optional[str]] = mapped_column(String(5))
    rollover: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Membership(OrgScoped, Base):
    """One plan on one asset, paid by one client."""
    __tablename__ = "memberships"
    __table_args__ = (
        Index("ix_memberships_org_status_end", "org_id", "status", "period_end"),
        # Audit DB-04: one live membership per plan per asset (sell's check-then-insert had no lock).
        Index("uq_memberships_live_device_plan", "device_id", "plan_id", unique=True,
              sqlite_where=text(f"{_one_of('status', ('scheduled', 'active', 'paused'))} AND device_id IS NOT NULL"),
              postgresql_where=text(f"{_one_of('status', ('scheduled', 'active', 'paused'))} "
                                    "AND device_id IS NOT NULL")),
        CheckConstraint(_one_of("status", ("scheduled", "active", "paused", "lapsed", "cancelled")),
                        name="status_valid"),     # DB-07
        CheckConstraint(_one_of("billing", ("monthly", "yearly")), name="billing_valid"),
        CheckConstraint("price >= 0", name="price_nonneg"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"))
    plan_id: Mapped[str] = mapped_column(String, ForeignKey("membership_plans.id"), index=True)
    client_id: Mapped[str] = mapped_column(String, ForeignKey("clients.id"), index=True)
    device_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"), index=True)
    billing: Mapped[str] = mapped_column(String(10), default="yearly")    # monthly|yearly
    price: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    # scheduled (pre-sold) | active | paused (unpaid, in grace) | lapsed | cancelled
    status: Mapped[str] = mapped_column(String(12), default="active")
    term_start: Mapped[date] = mapped_column(Date)                         # plan year / season
    term_end: Mapped[date] = mapped_column(Date)
    period_start: Mapped[date] = mapped_column(Date)                       # current billing period
    period_end: Mapped[date] = mapped_column(Date)
    renews: Mapped[bool] = mapped_column(Boolean, default=True)            # off = ends at period end
    manager_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    sold_by_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("employees.id"))
    ended_on: Mapped[Optional[date]] = mapped_column(Date)
    ended_reason: Mapped[Optional[str]] = mapped_column(String(20))       # cancelled|unpaid|transferred|duplicate (w2b01)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class MembershipAsset(OrgScoped, Base):
    """The assets a membership covers. Phase 1 writes one row; fleet plans will write several."""
    __tablename__ = "membership_assets"
    __table_args__ = (UniqueConstraint("membership_id", "device_id", name="uq_membership_asset"),
                      # Audit DB-04 (w4s01): one live membership of a plan per asset, over every asset a
                      # membership covers (w2b01's index sees only memberships.device_id)
                      Index("uq_membership_assets_live_device_plan", "device_id", "plan_id", unique=True,
                            sqlite_where=text("live"), postgresql_where=text("live")))
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    membership_id: Mapped[str] = mapped_column(String, ForeignKey("memberships.id"))
    device_id: Mapped[str] = mapped_column(String, ForeignKey("devices.id"), index=True)
    # Copies of the membership's plan and "is it live" (scheduled/active/paused), written only by the
    # database triggers below, whichever code changes the membership. Never set them in the app.
    plan_id: Mapped[Optional[str]] = mapped_column(String)
    live: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


_LIVE_SQL = "('scheduled', 'active', 'paused')"
_MS_PICK = ("plan_id = (SELECT m.plan_id FROM memberships m WHERE m.id = NEW.membership_id), live = "
            f"coalesce((SELECT m.status IN {_LIVE_SQL} FROM memberships m WHERE m.id = NEW.membership_id), 0)")
MEMBERSHIP_ASSET_TRIGGERS = {
    "sqlite": [
        "CREATE TRIGGER IF NOT EXISTS membership_assets_fill AFTER INSERT ON membership_assets "
        f"BEGIN UPDATE membership_assets SET {_MS_PICK} WHERE id = NEW.id; END",
        "CREATE TRIGGER IF NOT EXISTS membership_assets_refill AFTER UPDATE OF membership_id ON membership_assets "
        f"BEGIN UPDATE membership_assets SET {_MS_PICK} WHERE id = NEW.id; END",
        "CREATE TRIGGER IF NOT EXISTS memberships_sync_assets AFTER UPDATE OF status, plan_id ON memberships "
        f"BEGIN UPDATE membership_assets SET plan_id = NEW.plan_id, live = (NEW.status IN {_LIVE_SQL}) "
        "WHERE membership_id = NEW.id; END",
    ],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION membership_assets_fill() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        f"SELECT m.plan_id, (m.status IN {_LIVE_SQL}) INTO NEW.plan_id, NEW.live FROM memberships m "
        "WHERE m.id = NEW.membership_id; NEW.live := coalesce(NEW.live, false); RETURN NEW; END $$",
        "DROP TRIGGER IF EXISTS membership_assets_fill ON membership_assets",
        "CREATE TRIGGER membership_assets_fill BEFORE INSERT OR UPDATE OF membership_id ON membership_assets "
        "FOR EACH ROW EXECUTE FUNCTION membership_assets_fill()",
        "CREATE OR REPLACE FUNCTION memberships_sync_assets() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
        f"UPDATE membership_assets SET plan_id = NEW.plan_id, live = (NEW.status IN {_LIVE_SQL}) "
        "WHERE membership_id = NEW.id AND (plan_id IS DISTINCT FROM NEW.plan_id OR live IS DISTINCT FROM "
        f"(NEW.status IN {_LIVE_SQL})); RETURN NEW; END $$",
        "DROP TRIGGER IF EXISTS memberships_sync_assets ON memberships",
        "CREATE TRIGGER memberships_sync_assets AFTER UPDATE OF status, plan_id ON memberships "
        "FOR EACH ROW EXECUTE FUNCTION memberships_sync_assets()",
    ],
}
for _dialect, _stmts in MEMBERSHIP_ASSET_TRIGGERS.items():
    for _sql in _stmts:
        event.listen(MembershipAsset.__table__, "after_create", DDL(_sql).execute_if(dialect=_dialect))


class MembershipPeriod(OrgScoped, Base):
    """One billing period and what charges it: a plan invoice, or the work order it was sold on."""
    __tablename__ = "membership_periods"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    membership_id: Mapped[str] = mapped_column(String, ForeignKey("memberships.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    amount: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    invoice_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("invoices.id"), index=True)
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    due_on: Mapped[date] = mapped_column(Date)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    nudges: Mapped[int] = mapped_column(Integer, default=0)                # reminders already sent
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class MembershipUsage(OrgScoped, Base):
    """An included item used on a work order, at the list price that was waived."""
    __tablename__ = "membership_usage"
    __table_args__ = (UniqueConstraint("order_line_id", name="uq_membership_usage_line"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), index=True)
    membership_id: Mapped[str] = mapped_column(String, ForeignKey("memberships.id"), index=True)
    plan_item_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("membership_plan_items.id"))
    device_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("devices.id"))
    order_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("orders.id"), index=True)
    order_line_id: Mapped[Optional[str]] = mapped_column(String, ForeignKey("order_lines.id", ondelete="SET NULL"))
    qty: Mapped[float] = mapped_column(Money(14, 4), default=1.0)
    value: Mapped[float] = mapped_column(Money(12, 2), default=0.0)
    term_start: Mapped[date] = mapped_column(Date)                         # which plan year it counts in
    used_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PublicTextUsage(OrgScoped, Base):
    """Texts a shop's PUBLIC pages triggered today (check-in confirmations), whichever account sent
    them (security wave PR F): a flood of public check-ins can't run up the shop's texting bill.
    One row per shop per shop-local day; notifications.reserve_public_text() bumps it atomically."""
    __tablename__ = "public_text_usage"
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class OAuthState(OrgScoped, Base):
    """One "Connect" press for an OAuth integration (Gmail, Outlook, QuickBooks), security wave PR F.

    The provider redirects the browser back with ``state``; the callback accepts it only once,
    within OAUTH_STATE_TTL_MIN, from the browser that pressed Connect (a cookie whose hash is kept
    here), while the person who pressed it is still signed in on that session and still allowed to
    manage settings. Only hashes of the state and the cookie are stored."""
    __tablename__ = "oauth_states"
    __table_args__ = (
        Index("uq_oauth_states_state_hash", "state_hash", unique=True),
        Index("ix_oauth_states_org_id", "org_id"),
        Index("ix_oauth_states_employee_id", "employee_id"),
        Index("ix_oauth_states_expires_at", "expires_at"),
        CheckConstraint("provider IN ('gmail','outlook','qbo')", name="provider_valid"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), nullable=False)
    employee_id: Mapped[str] = mapped_column(String, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    session_sid: Mapped[str] = mapped_column(String(64), nullable=False)
    browser_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # the email_connections / qbo_connections row being connected (by provider)
    target_id: Mapped[Optional[str]] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class OperatorTextUsage(OrgScoped, Base):
    """Texts a shop sent today through the OPERATOR's shared Twilio account (H12 toll-fraud cap).
    One row per shop per shop-local day; services/notifications.reserve_operator_text() bumps
    `sent` with one conditional upsert, so concurrent sends from every worker share the count."""
    __tablename__ = "operator_text_usage"
    org_id: Mapped[str] = mapped_column(String, ForeignKey("organisations.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    sent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# Audit 2026-11-12 DB-10: composite indexes for filters the reports actually run (migration corg01).
Index("ix_sales_org_id_location_id_created_at", Sale.org_id, Sale.location_id, Sale.created_at)
Index("ix_appointments_org_id_employee_id", Appointment.org_id, Appointment.employee_id)


# ── Audit 2026-11-12 DB-03: the database refuses cross-shop references (migration dbi01) ──────────
# A money or stock row names its parent by (org_id, id), not by id alone, so a payment, job line,
# stock movement or level that points at another shop's job, client, product, employee… is
# rejected by the database itself, whatever writes it (ORM, Core insert, bulk update, raw SQL).
# The ORM flush guard (backend/db/tenancy.py) still runs first and answers with a friendly 404.
# Each parent gets UNIQUE (org_id, id) for the keys to reference. The plain FK on the id column
# stays (its name and ON DELETE are unchanged), so relationships between these tables name their
# foreign_keys explicitly. dbi01 builds the same lists (a test compares them).
TENANT_PARENTS = ("accounts", "cash_flow_items", "cash_shifts", "clients", "devices", "employees",
                  "invoices", "locations", "order_items", "order_lines", "orders", "parts", "sales",
                  "storage_bins", "warehouses")
TENANT_FKS = (
    ("payments", "order_id", "orders"), ("payments", "invoice_id", "invoices"),
    ("payments", "account_id", "accounts"), ("payments", "client_id", "clients"),
    ("payments", "shift_id", "cash_shifts"), ("payments", "received_by_id", "employees"),
    ("payments", "voided_by_id", "employees"),
    ("transactions", "account_id", "accounts"), ("transactions", "shift_id", "cash_shifts"),
    ("transactions", "cash_flow_item_id", "cash_flow_items"), ("transactions", "employee_id", "employees"),
    ("transactions", "voided_by_id", "employees"),
    ("order_lines", "order_id", "orders"), ("order_lines", "order_item_id", "order_items"),
    ("order_lines", "technician_id", "employees"), ("order_lines", "discount_by_id", "employees"),
    ("invoice_lines", "invoice_id", "invoices"), ("invoice_lines", "order_line_id", "order_lines"),
    ("sale_lines", "sale_id", "sales"),
    ("stock_movements", "part_id", "parts"), ("stock_movements", "location_id", "locations"),
    ("stock_movements", "warehouse_id", "warehouses"), ("stock_movements", "bin_id", "storage_bins"),
    ("stock_movements", "created_by_id", "employees"),
    ("stock_levels", "part_id", "parts"), ("stock_levels", "location_id", "locations"),
    ("stock_levels", "warehouse_id", "warehouses"), ("stock_levels", "bin_id", "storage_bins"),
    ("orders", "client_id", "clients"), ("orders", "device_id", "devices"), ("orders", "location_id", "locations"),
    ("invoices", "order_id", "orders"), ("invoices", "client_id", "clients"),
    ("stock_reservations", "part_id", "parts"),
)


def tenant_fk_name(child: str, col: str) -> str:
    return f"fk_{child}_{col}_org"


for _parent in TENANT_PARENTS:
    _pt = Base.metadata.tables[_parent]
    Index(f"uq_{_parent}_org_id_id", _pt.c.org_id, _pt.c.id, unique=True)
for _child, _col, _parent in TENANT_FKS:
    Base.metadata.tables[_child].append_constraint(ForeignKeyConstraint(
        ["org_id", _col], [f"{_parent}.org_id", f"{_parent}.id"], name=tenant_fk_name(_child, _col)))
del _parent, _pt, _child, _col


@event.listens_for(Order, "before_insert")
def _order_gets_a_track_link(_mapper, _conn, order) -> None:
    """Every new job has a tracking link from birth (it was a column default before SEC-12 split
    the token into a hash and a ciphertext, which one default can't fill together)."""
    if order.public_token_hash is None and order.legacy_public_token is None:
        from backend.services.track_links import new_token
        order.public_token = new_token()
