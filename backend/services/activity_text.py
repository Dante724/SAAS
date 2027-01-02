"""The activity log read as sentences: "Anna refunded €40 cash on WO-1234 (approved by Marc)".

Rendered on the server so the activity list, the SIEM export, the API and any later screen say
the same thing. A few frequent actions have their own sentence (TEMPLATES); everything else uses
the generic ones ("Anna changed phone and notes on client", "Stripe webhook updated payment on
WO-12", "Teckli (nightly job: membership-sweep) created invoice"). Subjects are snapshotted when
the row is written (order, sale and invoice numbers, never customer names).
"""
from __future__ import annotations

from typing import Callable

CURRENCY_SIGNS = {"eur": "€", "usd": "$", "gbp": "£", "aud": "A$", "cad": "C$", "nzd": "NZ$",
                  "chf": "CHF ", "sek": "kr ", "nok": "kr ", "dkk": "kr ", "pln": "zł ", "jpy": "¥"}

FIELD_LABELS = {
    "wage_value": "pay rate", "wage_type": "pay type", "hourly_cost_rate": "hourly cost",
    "commission_labour": "labour commission", "commission_parts": "parts commission",
    "role_id": "role", "location_id": "location", "client_id": "customer", "manager_id": "manager",
    "unit_price": "price", "qty": "quantity", "addr_street": "street", "addr_city": "city",
    "addr_postcode": "postcode", "addr_country": "country", "is_estimate": "estimate",
    "max_discount_pct": "max discount", "perms_explicit": "permission mode",
    "permissions": "permissions", "discount": "discount", "status": "status",
}
ENTITY_LABELS = {"order": "job", "client": "customer", "asset": "asset", "order_line": "job line",
                 "sale_line": "sale line", "employee": "team member", "organisation": "shop settings"}


def money(value, currency: str | None) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    sign = CURRENCY_SIGNS.get((currency or "").lower())
    num = f"{v:,.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"
    return f"{sign}{num}" if sign else f"{num} {(currency or '').upper()}".strip()


def field_label(key: str) -> str:
    return FIELD_LABELS.get(key) or key.replace("_", " ")


def entity_label(entity: str) -> str:
    return ENTITY_LABELS.get(entity) or (entity or "record").replace("_", " ")


def _list(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def actor_text(row, names: dict, key_names: dict | None = None) -> str:
    kind = getattr(row, "actor_type", None) or ("staff" if row.actor_id else "system")
    if kind == "api_key":
        n = (key_names or {}).get(row.api_key_id)
        return f"API key “{n}”" if n else "An API key"
    if row.actor_id:
        return names.get(row.actor_id) or "A team member"
    if kind == "webhook":
        detail = (row.source_detail or "").strip()
        return f"{detail[:1].upper()}{detail[1:]} webhook" if detail else "A webhook"
    if kind == "admin":
        return "Teckli support"
    if kind == "customer":
        return "A customer (public link)"
    detail = getattr(row, "source_detail", None)
    return f"Teckli (nightly job: {detail})" if detail else "Teckli"


def _on(row) -> str:
    s = getattr(row, "subject", None)
    if not s:
        return ""
    return f" #{s}" if str(s).isdigit() else f" {s}"


def _refund(row, who, ctx) -> str:
    after = row.after or {}
    diff = row.diff if isinstance(row.diff, dict) else {}
    amount = after.get("amount", diff.get("amount"))
    method = after.get("method") or diff.get("method")
    what = money(amount, ctx["currency"]) if amount is not None else "a refund"
    s = f"{who} refunded {what}"
    if method:
        s += f" {method}"
    on = _on(row)
    return s + (f" on{on}" if on else "")


_TIME_VERBS = {   # PR D: staff time requests
    "time_entry.request": "logged time by hand for {whose}, waiting for a manager",
    "time_entry.add": "added time for {whose}",
    "time_entry.self_edit": "changed {whose} hours, waiting for a manager",
    "time_entry.edit": "changed hours for {whose}",
    "time_entry.confirm": "confirmed hand-logged time for {whose}",
}


def _time(row, who, ctx) -> str:
    diff = row.diff if isinstance(row.diff, dict) else {}
    emp = diff.get("employee_id")
    whose = "their own" if emp and emp == row.actor_id else (ctx["names"].get(emp) or "a teammate")
    if row.action == "time_entry.request" and whose == "their own":
        whose = "themself"
    elif whose == "their own" and row.action != "time_entry.self_edit":
        whose = "themself"
    text = f"{who} {_TIME_VERBS[row.action].format(whose=whose)}"
    mins = diff.get("minutes")
    if mins:
        text += f" ({mins // 60}h {mins % 60}m)" if mins >= 60 else f" ({mins}m)"
    return text


_BULK_VERBS = {   # F1: the one summary line of a bulk run (services/bulk_log.record_bulk)
    "archive": "archived {jobs}",
    "restore": "restored {jobs}",
    "assign": "assigned {jobs} to {label}",
    "set_priority": "set priority {label} on {jobs}",
    "set_status": "moved {jobs} to {label}",
    "create_invoice": "invoiced {jobs}",
    "group_invoice": "put {jobs} on group invoices",
    "undo": "undid \"{label}\" on {jobs}",          # P2-03: the undo of a bulk run
}


def _bulk(row, who, ctx) -> str:
    diff = row.diff if isinstance(row.diff, dict) else {}
    n = int(diff.get("count") or 0)
    act = diff.get("action") or ""
    label = diff.get("label") or diff.get("value") or ("nobody" if act == "assign" else "")
    verb = _BULK_VERBS.get(act, act.replace("_", " ") + " {jobs}")
    text = f"{who} " + verb.format(jobs=f"{n} job{'' if n == 1 else 's'}", label=label) + " in one go"
    skipped = int(diff.get("skipped_count") or 0)
    return text + (f" ({skipped} skipped)" if skipped else "")


TEMPLATES: dict[str, Callable] = {
    "order.bulk": _bulk,
    "refund.created": _refund,
    "refund.create": _refund,
    **{action: _time for action in _TIME_VERBS},
}

VERBS = {"created": "created", "updated": "changed", "deleted": "deleted"}


def render(row, names: dict, can_pay: bool, currency: str | None = None,
           key_names: dict | None = None, pay_hidden: bool = False) -> str:
    who = actor_text(row, names, key_names)
    action = row.action or ""
    ctx = {"currency": currency, "names": names}
    head0, _, verb0 = action.rpartition(".")
    auto = verb0 in ("created", "updated", "deleted") or verb0.startswith("bulk_")
    entity = entity_label(head0 if auto and head0 else row.entity_type)   # auto rows: entity_type is the table
    if action in TEMPLATES:
        text = TEMPLATES[action](row, who, ctx)
    else:
        head, _, verb = action.rpartition(".")
        if verb.startswith("bulk_"):
            n = (row.diff or {}).get("rows") if isinstance(row.diff, dict) else None
            text = f"{who} {VERBS.get(verb[5:], verb[5:])} {n or 'several'} {entity} records"
        elif verb == "updated":
            fields = [field_label(k) for k in (row.after or {})]
            text = f"{who} changed {_list(fields) or 'details'} on {entity}{_on(row)}"
        elif verb in ("created", "deleted"):
            text = f"{who} {verb} {entity}{_on(row)}"
        else:
            words = (verb or action).replace("_", " ")
            text = f"{who}: {head.replace('_', ' ').replace('.', ' ')} {words}".strip() + _on(row)
    approver = getattr(row, "approver_id", None)
    if approver:
        text += f" (approved by {names.get(approver) or 'a manager'})"
    if pay_hidden:
        text += " (pay details hidden)"
    return text
