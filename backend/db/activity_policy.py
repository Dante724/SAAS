"""What the activity log records (backend/db/activity.py), table by table and column by column.

Default IN: every shop-owned table (OrgScoped) and the shop itself (organisations). A table is
left out only when it is listed in SKIP_TABLES with the reason; tests/test_activity_log.py fails
when a new table with an org_id is neither recorded nor listed, like tenancy.UNSCOPED_ORG_TABLES.

Owner calls are single switches here (see the PR):
- MASK_PII: contact details are stored masked (•••1234, a•••@x.com) so an erasure request still
  means something in an append-only log.
- SKIP_LEDGERS: stock-movement and posting ledgers are consequences of a recorded document and are
  not listed line by line.
"""
from __future__ import annotations

import json
import re

# Owner call 4: contact details are masked in before/after.
MASK_PII = True
# Owner call 5: ledgers written as the consequence of a recorded document are skipped.
SKIP_LEDGERS = True

_LEDGERS = {
    "serial_events": "serial-number ledger, written by the stock document that moves the item",
    "asset_movements": "asset ledger, written by the job or document that moves the asset",
    "stock_movements": "stock ledger, written by the posting, sale or job line that moves stock",
    "posting_lines": "lines of a stock posting; the posting itself is recorded",
}

SKIP_TABLES: dict[str, str] = {
    # logs and history: they are the record themselves
    "audit_log": "the activity log itself",
    "admin_action_log": "the console's own append-only trail",
    "time_entry_audits": "the time-entry trail (field/old/new), written next to the change",
    "order_status_logs": "status history; the order's own change is recorded",
    "consent_log": "consent ledger, append-only on its own",
    "currency_rate_history": "rate history ledger",
    "notification_logs": "sent-message log",
    "integration_sync_logs": "sync log",
    "merge_logs": "merge log",
    "asset_numbers": "register behind an item's numbers; the item's own change is recorded",
    "deleted_records": "encrypted copies of deleted contacts (P2-14); the delete and the restore are recorded",
    "tax_stack_backfill_log": "migration log",
    "role_permission_backups": "written and read by migrations only",
    "automation_fires": "automation run log",
    # sessions, auth and housekeeping noise
    "auth_sessions": "sign-in sessions (the sign-in audit covers sign-ins)",
    "revoked_sessions": "session revocation list",
    "auth_tokens": "one-time tokens",
    "admin_sessions": "console sessions",
    "push_subscriptions": "a browser's push endpoint",
    "user_prefs": "a person's own screen preferences",
    "saved_filters": "a person's own saved filters",
    "idempotency_records": "retry de-duplication",
    "bulk_runs": "the bulk-run record; its summary row (order.bulk) and each job's change are recorded",
    "bulk_run_rows": "per-job undo values of a bulk run; each job's change is recorded",
    "api_idempotency_keys": "API retry de-duplication",
    "webhook_deliveries": "outbound webhook delivery attempts",
    "payment_webhook_events": "provider event de-duplication",
    "billing_events": "Stripe Billing event ledger",
    "message_handoffs": "message routing state",
    "staff_notifications": "a person's own notification inbox",
    "task_overdue_alerts": "alert de-duplication",
    "media_usage_alerts": "alert de-duplication",
    "insight_cards": "computed insight cache",
    "operator_text_usage": "usage counter",
    "public_text_usage": "usage counter (PR F public-text budget)",
    "oauth_states": "one-time OAuth states (the connection itself is recorded)",
    "number_sequences": "document number counters",
    "generated_documents": "rendered-document cache",
    "media_blobs": "stored file bytes (the owning record is recorded)",
}
if SKIP_LEDGERS:
    SKIP_TABLES.update(_LEDGERS)

# Tables recorded for some kinds of change only. The feed already shows when a comment is posted,
# and chat messages are the conversation itself: only edits and deletes are activity.
ACTION_POLICY: dict[str, frozenset] = {
    "event_feed_items": frozenset({"update", "delete"}),
    "order_comments": frozenset({"update", "delete"}),
    "chat_messages": frozenset({"delete"}),
    "inbox_messages": frozenset({"delete"}),
}

# Columns never recorded: bookkeeping that changes on every touch.
SKIP_COLUMNS_GLOBAL = frozenset({"updated_at", "last_used_at", "last_seen_at", "last_login_at",
                                 "last_synced_at", "search_text"})
SKIP_COLUMNS: dict[str, frozenset] = {
    "api_keys": frozenset({"last_used_at"}),
    # sb01a (PR B): the lockout counters tick on every wrong code or password; a lock writes its
    # own row (auth.mfa_locked / auth.pw_locked), as does a failed sign-in (auth.login_failed).
    "employees": frozenset({"mfa_last_step", "mfa_fail_count", "mfa_last_fail_at", "mfa_locked_until",
                            "pw_fail_count", "pw_window_start", "pw_locked_until"}),
}

# Secret columns: stored as "[changed]", never as a value. Matched on the name's parts, plus a
# list of columns whose content is a secret though the name doesn't say so.
_SECRET_PARTS = frozenset({"password", "secret", "token", "tokens", "otp", "pin", "passcode",
                           "credential", "credentials", "enc", "hash", "mfa", "salt", "nonce",
                           "apikey", "recovery"})
SECRET_COLUMNS = frozenset({
    ("telephony_config", "config"), ("org_integration_credentials", "data_enc"),
    ("ecommerce_integrations", "credential_ref"), ("employees", "mfa_recovery_codes"),
    ("gift_cards", "code"),        # PR C1: a gift-card code is spendable money (bearer token)
})
SECRET = "[changed]"


def is_secret(table: str, column: str) -> bool:
    if (table, column) in SECRET_COLUMNS:
        return True
    return bool(_SECRET_PARTS & set(column.lower().split("_")))


# Shop-made form values: a dict of field key -> value, where some of the keys are unlock codes.
FORM_COLUMNS = frozenset({"custom_data", "asset_custom_data", "answers"})


def mask_codes(obj, code_keys=frozenset()):
    """`obj` (a row's before, after or diff) with every unlock code inside a form column replaced.
    A key counts by its name, like encryption at rest does, or because the shop's field with that
    key asks for a code (`code_keys`). Applied when a row is written and again whenever one is read,
    so rows written before this don't show theirs either."""
    from backend.db.secret_json import is_secret_key

    def form(v):
        if isinstance(v, dict):
            return {k: (SECRET if x not in (None, "", [], {}) else x) if k in code_keys or is_secret_key(k)
                    else form(x) if isinstance(x, (dict, list)) else x for k, x in v.items()}
        if isinstance(v, list):                         # a diff's [old, new]
            return [form(x) for x in v]
        if isinstance(v, str) and v.lstrip()[:1] == "{":     # JSON kept as text, whole or cut short
            try:
                return form(json.loads(v))
            except ValueError:
                return SECRET
        return v

    if isinstance(obj, dict):
        return {k: form(v) if k in FORM_COLUMNS else mask_codes(v, code_keys) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask_codes(v, code_keys) for v in obj]
    return obj


def has_form_values(*parts) -> bool:
    """Whether masking these needs the shop's own field names (a cheap check before a query)."""
    return any(isinstance(p, dict) and (FORM_COLUMNS & p.keys() or has_form_values(*p.values())) for p in parts)


# Contact details of customers and leads (owner call 4).
PII_COLUMNS: dict[str, frozenset] = {
    "clients": frozenset({"phone", "email", "address", "addr_street", "addr_postcode",
                          "billing_address", "birthday"}),
    "leads": frozenset({"phone", "email"}),
    "appointments": frozenset({"client_phone"}),
    "checkins": frozenset({"phone", "email"}),
}


def mask_pii(column: str, value):
    """•••1234 for a phone, a•••@x.com for an email, ••• for anything else."""
    if value is None or value == "":
        return value
    s = str(value)
    if "email" in column and "@" in s:
        local, _, domain = s.partition("@")
        return f"{local[:1]}•••@{domain}"
    if "phone" in column:
        digits = re.sub(r"\D", "", s)
        return f"•••{digits[-4:]}" if digits else "•••"
    return "•••"


# Pay: values hidden from viewers without can_view_pay_in_activity_log ("*" = the whole row).
PAY_COLUMNS: dict[str, frozenset] = {
    "employees": frozenset({"wage_type", "wage_value", "hourly_cost_rate", "commission_labour",
                            "commission_parts", "hourly_basis", "weekly_hours", "tax_id",
                            "billable_rate"}),
    "time_entries": frozenset({"cost_rate"}),
}
PAY_TABLES = frozenset({"wage_records", "payroll_runs", "employee_balance_ledger", "commission_rules",
                        "employee_coefficients"})
PAY_ACTION_PREFIXES = ("payroll.", "wage", "commission")


def pay_keys_for(table: str, keys) -> list:
    if table in PAY_TABLES:
        return ["*"]
    cols = PAY_COLUMNS.get(table)
    return sorted(k for k in keys if k in cols) if cols else []


# Legacy names the explicit audit.record calls use for a table; every other table is named by
# its singular (orders -> order, categories -> category).
ENTITY_NAMES: dict[str, str] = {
    "devices": "asset",
    "organisations": "organisation",
    "telephony_config": "telephony_config",
    "feedback": "feedback",
    "taxes": "tax",
    "parts": "product",
}
# Other names explicit records use for the same tables.
ENTITY_ALIASES: dict[str, str] = {"contact": "clients"}


def entity_name(table: str) -> str:
    if table in ENTITY_NAMES:
        return ENTITY_NAMES[table]
    if table.endswith("ies"):
        return table[:-3] + "y"
    if table.endswith(("sses", "xes", "ches", "shes")):
        return table[:-2]
    if table.endswith("s"):
        return table[:-1]
    return table


def table_for_entity(name: str, tables) -> str | None:
    """The table an explicit record's entity_type names, or None (e.g. "integration")."""
    if name in ENTITY_ALIASES:
        return ENTITY_ALIASES[name]
    for t in tables:
        if entity_name(t) == name:
            return t
    return None


# Where a row's location comes from when it has no location_id of its own: (column, parent table)
# tried in order. One batched lookup per parent table per commit.
LOCATION_PARENTS: dict[str, tuple] = {
    "order_lines": (("order_id", "orders"),),
    "order_items": (("order_id", "orders"),),
    "order_comments": (("order_id", "orders"),),
    "order_checklists": (("order_id", "orders"),),
    "order_checklist_items": (("order_id", "orders"),),
    "document_signatures": (("order_id", "orders"),),
    "recommendations": (("order_id", "orders"),),
    "estimate_revisions": (("order_id", "orders"),),
    "invoices": (("order_id", "orders"),),
    "invoice_orders": (("order_id", "orders"),),
    "feedback": (("order_id", "orders"),),
    "chat_threads": (("order_id", "orders"),),
    "inbox_threads": (("order_id", "orders"),),
    "payments": (("order_id", "orders"), ("shift_id", "cash_shifts"), ("account_id", "accounts")),
    "payment_intents": (("order_id", "orders"), ("account_id", "accounts")),
    "refunds": (("order_id", "orders"), ("account_id", "accounts")),
    "transactions": (("shift_id", "cash_shifts"), ("account_id", "accounts")),
    "terminal_charges": (("order_id", "orders"), ("sale_id", "sales"), ("account_id", "accounts")),
    "cash_drawer_movements": (("shift_id", "cash_shifts"),),
    "sale_lines": (("sale_id", "sales"),),
    "client_return_lines": (("return_id", "client_returns"),),
    "po_lines": (("po_id", "purchase_orders"),),
    "stocktake_lines": (("stocktake_id", "stocktakes"),),
    "postings": (("warehouse_id", "warehouses"),),
    "write_offs": (("warehouse_id", "warehouses"),),
    "purchase_returns": (("warehouse_id", "warehouses"),),
    "stock_transfers": (("from_warehouse_id", "warehouses"),),
}
# People, roles and settings are shop-wide whatever location column they carry.
SHOP_WIDE_TABLES = frozenset({"employees", "invites", "roles", "organisations"})

# Columns that name a record in a sentence ("#1234"), tried in order; snapshotted at write time.
SUBJECT_COLUMNS = ("order_number", "sale_number", "invoice_number", "po_number", "number", "sku", "name", "title", "label")
# A child row with no subject of its own takes its parent's (a job line -> the job's number).
PARENT_SUBJECT = {"orders": "order_number", "sales": "sale_number", "purchase_orders": "po_number"}
# Customer-identifying tables never put a name in the subject.
NO_NAME_SUBJECT = frozenset({"clients", "leads", "appointments", "checkins", "chat_threads",
                             "inbox_threads", "calls"})

MAX_VALUE_CHARS = 300          # longer strings (logos, photos as data URLs) are cut
MAX_ROW_JSON = 16 * 1024       # a row's before+after over this is truncated with a marker


def is_audited(table: str, org_scoped: bool) -> bool:
    return (org_scoped or table == "organisations") and table not in SKIP_TABLES


def records_action(table: str, kind: str) -> bool:
    allowed = ACTION_POLICY.get(table)
    return allowed is None or kind in allowed


def column_skipped(table: str, column: str) -> bool:
    return column in SKIP_COLUMNS_GLOBAL or column in SKIP_COLUMNS.get(table, ())
