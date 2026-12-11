"""Phase 2 P2-02 / P2-03: the bulk-run record, its preview (dry run) and undo.

A bulk run is synchronous and capped at 500 rows (no background worker). Each run writes one
``bulk_runs`` row and one ``bulk_run_rows`` row per record with the value before and after, so
it can be undone for UNDO_WINDOW. Only reversible field changes are undoable (status, assignee,
priority, archive). Invoices, messages, merges and stock moves never are: they get a preview
and a confirmation only. Nor is an archive that gave money back (its refunds): no undo for money.

Two context switches live here, both scoped to one request:

- ``customer_messages_off``: "change without messaging". notification_rules.queue_order_event
  reads it and queues no customer messages (staff alerts still go). Undo always runs with it on.
- ``event_budget``: per-record webhook events a run may emit (MAX_EVENTS_PER_RUN). Past it,
  services/webhooks drops them and counts how many; the one ``bulk.completed`` event of the run
  says so (``events_dropped``), so a receiver knows to re-read instead of trusting the stream.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta

MAX_EVENTS_PER_RUN = 1000      # per-record webhook events one bulk run may emit
CONFIRM_COUNT_OVER = 50        # archiving more than this many rows needs confirm_count
UNDO_WINDOW = timedelta(hours=24)
MAX_ROWS = 500

# Field each undoable action changes on an order
FIELDS = {"set_status": "status", "assign": "assigned_to_id", "set_priority": "priority", "archive": "archived"}
UNDOABLE = frozenset(FIELDS)
# Actions that delete or archive (type-the-count above CONFIRM_COUNT_OVER)
DESTRUCTIVE = frozenset({"archive"})

customer_messages_off: ContextVar[bool] = ContextVar("tekly_bulk_silent", default=False)
event_budget: ContextVar[dict | None] = ContextVar("tekly_bulk_event_budget", default=None)


@contextmanager
def silenced(on: bool = True):
    token = customer_messages_off.set(bool(on))
    try:
        yield
    finally:
        customer_messages_off.reset(token)


@contextmanager
def budgeted(limit: int | None = None):
    budget = {"left": MAX_EVENTS_PER_RUN if limit is None else limit, "dropped": 0}
    token = event_budget.set(budget)
    try:
        yield budget
    finally:
        event_budget.reset(token)


def spend_event(event: str) -> bool:
    """May one more per-record webhook event go out in this run? Always True outside a run."""
    b = event_budget.get()
    if b is None or event == "bulk.completed":
        return True
    if b["left"] <= 0:
        b["dropped"] += 1
        return False
    b["left"] -= 1
    return True


def value_of(order, action: str) -> str | None:
    """The order's current value for an action, as stored on bulk_run_rows."""
    field = FIELDS.get(action) or ("archived" if action == "restore" else None)
    if field is None:
        return None
    v = getattr(order, field, None)
    if isinstance(v, bool):
        return "true" if v else "false"
    return None if v is None else str(v)


def target_of(action: str, value: str | None) -> str | None:
    """What a run sets, in the same form as value_of."""
    if action == "archive":
        return "true"
    if action == "restore":
        return "false"
    if action == "assign":
        return value or None
    return value


def already(order, action: str, value: str | None, label: str | None) -> str | None:
    """Why a record needs no change (it already has the value), or None."""
    if action in ("create_invoice", "group_invoice"):
        return None
    if value_of(order, action) != target_of(action, value):
        return None
    return {
        "set_status": f"Already {label or value}",
        "assign": f"Already assigned to {label}" if value else "Already unassigned",
        "set_priority": f"Already {label or value}",
        "archive": "Already archived",
        "restore": "Not archived",
    }.get(action)


def needs_confirm_count(action: str, n: int) -> bool:
    return action in DESTRUCTIVE and n > CONFIRM_COUNT_OVER


def summary(will_change: int, skipped: list) -> str:
    """"38 will change, 2 skipped (already closed)": the most common skip reasons in brackets."""
    text = f"{will_change} will change"
    if skipped:
        counts: dict = {}
        for s in skipped:
            counts[s["reason"]] = counts.get(s["reason"], 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])
        why = "; ".join(r if len(top) == 1 else f"{n} {r[:1].lower() + r[1:]}" for r, n in top[:3])
        if len(top) > 3:
            why += "; …"
        text += f", {len(skipped)} skipped ({why})"
    return text


def by_reason(skipped: list) -> list:
    counts: dict = {}
    for s in skipped:
        counts[s["reason"]] = counts.get(s["reason"], 0) + 1
    return [{"reason": r, "count": n} for r, n in sorted(counts.items(), key=lambda kv: -kv[1])]


_CHANNEL_VERB = {"sms": "text", "whatsapp": "WhatsApp", "email": "email", "chat": "message"}


def messages_text(by_channel: dict) -> str:
    """{"sms": 38, "email": 12} -> "This will text 38 customers and email 12 customers"."""
    parts = []
    for ch in ("sms", "whatsapp", "email", "chat"):
        n = by_channel.get(ch) or 0
        if n:
            parts.append(f"{_CHANNEL_VERB[ch]} {n} customer{'' if n == 1 else 's'}")
    for ch, n in by_channel.items():   # any other channel, by its own name
        if ch not in _CHANNEL_VERB and n:
            parts.append(f"{ch} {n} customer{'' if n == 1 else 's'}")
    return ("This will " + " and ".join(parts)) if parts else ""


async def predict_messages(db, org_id: str, orders: list, action: str, value: str | None) -> dict:
    """What the change sets off through the notification rules: customers messaged, per channel.
    Only a status change messages customers (the rules engine, services/notification_rules)."""
    from sqlalchemy import select

    out = {"customers": 0, "by_channel": {}, "text": ""}
    if action != "set_status" or not orders:
        return out
    from backend.models import NotificationRule, OrderStatus
    from backend.services.billing import org_has_feature
    from backend.services.notification_rules import _rule_matches, _status_overrides
    from backend.services.notifications import channel_consented
    if not await org_has_feature(db, org_id, "notification_rules"):
        return out
    rules = (await db.execute(select(NotificationRule).where(
        NotificationRule.org_id == org_id, NotificationRule.active == True))).scalars().all()  # noqa: E712
    if not rules:
        return out
    target = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.key == value,
        OrderStatus.record_type == "work_order"))).scalars().first()
    closing = bool(target.is_terminal) if target else value in ("done", "closed", "delivered")
    event = "closed" if closing else "status_changed"
    # Customers, not jobs: one customer with three of the selected jobs is one person texted.
    per_channel: dict = {}
    customers = set()
    for o in orders:
        client = getattr(o, "client", None)
        for rule in _status_overrides([r for r in rules if _rule_matches(r, event=event, status_key=value, order=o)]):
            ch = rule.channel
            recipient = (client.email if ch == "email" else client.phone) if client else None
            if recipient and channel_consented(client, ch):
                per_channel.setdefault(ch, set()).add(o.client_id)
                customers.add(o.client_id)
    by_channel = {ch: len(ids) for ch, ids in per_channel.items()}
    out.update(customers=len(customers), by_channel=by_channel, text=messages_text(by_channel))
    return out


# ── readable text for the Activity log ─────────────────────────────────────────────────────────

_TITLES = {
    "set_status": "Changed status to {label} on {n}",
    "assign": "Assigned {n} to {label}",
    "set_priority": "Set priority {label} on {n}",
    "archive": "Archived {n}",
    "restore": "Restored {n}",
    "create_invoice": "Invoiced {n}",
    "group_invoice": "Put {n} on group invoices",
    "export": "Exported {n}",
}
_NOUN = {"order": ("work order", "work orders"), "service": ("service", "services"),
         "asset": ("asset", "assets")}


def title(run, count: int | None = None) -> str:
    """count: the jobs changed, when the run never wrote its total (it stopped midway)."""
    one, many = _NOUN.get(run.entity_type, (run.entity_type, run.entity_type + "s"))
    n = (run.done_count if count is None else count) or 0
    things = f"{n} {one if n == 1 else many}"
    label = run.label or run.value or ("nobody" if run.action == "assign" else "")
    tpl = _TITLES.get(run.action, run.action.replace("_", " ").capitalize() + " on {n}")
    return tpl.format(n=things, label=label)
