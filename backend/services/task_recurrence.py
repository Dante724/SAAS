"""Tasks upgrade — recurrence rules (the Orderry model).

A repeating task carries a small rule and a series id. The next occurrence is created the moment
the current one is completed, with its due date computed from the **scheduled** due date, never from
when it was actually finished — so a weekly task closed three days late still lands a week after the
day it was meant for (no drift). The open occurrence is the one that carries the rule; completing it
hands the rule to its successor (the completed row keeps only the series id, for history), which is
what makes a double-complete spawn nothing and keeps the "Repeating" filter showing just the live
occurrence.

Rule shape (validated here): {"freq": "daily"|"weekly"|"monthly", "interval": <int 1..366>}.
Non-goals this round (spec §5): cron-complex rules, explicit weekday/day-of-month pinning beyond the
due date's own anchor, end dates / occurrence caps.
"""
from calendar import monthrange
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException

FREQS = ("daily", "weekly", "monthly")
_MAX_INTERVAL = 366


def validate_rule(rule) -> dict:
    """Return the normalised {freq, interval} or raise a clean 422."""
    if not isinstance(rule, dict):
        raise HTTPException(422, {"field": "recurrence", "reason": "A repeat rule must be an object."})
    freq = rule.get("freq")
    if freq not in FREQS:
        raise HTTPException(422, {"field": "recurrence", "reason": f"freq must be one of {list(FREQS)}."})
    interval = rule.get("interval")
    if not isinstance(interval, int) or isinstance(interval, bool) or not (1 <= interval <= _MAX_INTERVAL):
        raise HTTPException(422, {"field": "recurrence",
                                  "reason": f"interval must be a whole number from 1 to {_MAX_INTERVAL}."})
    return {"freq": freq, "interval": interval}


def _add_months(dt: datetime, months: int) -> datetime:
    """dt shifted by whole months, the day-of-month clamped to the target month's length
    (31 Jan + 1 month → 28/29 Feb). Time of day is preserved."""
    m0 = dt.month - 1 + months
    year = dt.year + m0 // 12
    month = m0 % 12 + 1
    day = min(dt.day, monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def next_due(due_at: Optional[datetime], rule: dict) -> datetime:
    """The next occurrence's due instant, anchored to the scheduled `due_at` (not to now)."""
    if due_at is None:
        raise HTTPException(422, {"field": "recurrence",
                                  "reason": "A repeating task needs a due date to repeat from."})
    freq, n = rule["freq"], rule["interval"]
    if freq == "daily":
        return due_at + timedelta(days=n)
    if freq == "weekly":
        return due_at + timedelta(weeks=n)
    return _add_months(due_at, n)
