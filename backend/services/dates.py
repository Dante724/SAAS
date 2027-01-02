"""Parse ISO date/datetime from request input, returning a clean 400 instead of a 500
when the client sends something malformed. Mirrors the guarded pattern already used in
public.py. Use for request-body/query values; internal/stored values don't need it."""
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException


# Timestamps are stored as naive UTC (DateTime without a zone) on SQLite and Postgres alike;
# see docs/ADR-tz-timestamps.md for why they are not timestamptz. now_utc() is the one source
# of "now" for those columns: computed from an aware clock (datetime.utcnow() is deprecated) and
# returned naive so it compares with and stores into the existing columns unchanged.
def _clock() -> datetime:
    """The aware current instant. The single seam tests patch to freeze time."""
    return datetime.now(timezone.utc)


def now_utc() -> datetime:
    return _clock().replace(tzinfo=None)


_BAD_ZONES: set = set()


def _unknown_zone(tzname) -> None:
    """Log an unknown zone name once per process (DUE-8): the shop still works, on UTC."""
    if tzname not in _BAD_ZONES:
        _BAD_ZONES.add(tzname)
        import logging
        logging.getLogger("tekly.dates").warning("unknown timezone %r; using UTC", tzname)


def zone(tzname: str | None):
    """ZoneInfo for a shop's timezone name; UTC when it is empty or unknown (logged once)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tzname or "UTC")
    except Exception:
        _unknown_zone(tzname)
        return timezone.utc


def today_in(tzname: str | None) -> date:
    """The calendar date right now on the shop's clock (not the server's)."""
    return _clock().astimezone(zone(tzname)).date()


def org_today(org) -> date:
    """today_in() for a loaded Organisation (or anything with a .timezone)."""
    return today_in(getattr(org, "timezone", None))


def platform_today() -> date:
    """The UTC calendar day, for dates the platform owns rather than the shop: subscription
    start/end, platform coupons and the staff access windows set from the admin portal. These must
    not move with Organisation.timezone, which the tenant controls (a far-west zone would otherwise
    keep a lapsed account open for up to 12 more hours)."""
    return today_in("UTC")


async def shop_today(db, org_id: str, location_id: str | None = None) -> date:
    return today_in(await shop_tzname(db, org_id, location_id))


def day_start_utc(day: date, tzname: str | None) -> datetime:
    """Naive-UTC instant at which `day` begins on the shop's clock — the floor for filtering
    stored timestamps by the shop's day."""
    local = datetime.combine(day, time.min, tzinfo=zone(tzname))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def day_end_utc(day: date, tzname: str | None) -> datetime:
    return day_start_utc(day + timedelta(days=1), tzname)


class BadDateValue(HTTPException, ValueError):
    """A malformed date from the request (final review QA-4). It is a ValueError, so callers that
    catch ValueError to word their own error still do; one nobody catches is a 422, not a 500
    (FastAPI answers any HTTPException with its status and detail)."""

    def __init__(self, value):
        super().__init__(422, f"Invalid date: expected YYYY-MM-DD or an ISO datetime, got {str(value)[:40]!r}")


def range_edge(value: str, tzname: str | None, *, end: bool) -> datetime:
    """One end of a report window as naive UTC, the one rule every report uses. A date-only value
    (YYYY-MM-DD, what the Reports, P&L and export screens send) is a whole day on the shop's clock,
    the same day the dashboard calls "today"; a date-only "To" covers all of that day. A value with
    a time is taken as given. Raises BadDateValue (a ValueError, and a 422 if uncaught) on a
    malformed value."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise BadDateValue(value) from None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    if parsed.time() != time.min:
        return parsed
    if end:
        return day_end_utc(parsed.date(), tzname) - timedelta(seconds=1)
    return day_start_utc(parsed.date(), tzname)


def report_edge(value: str, tzname: str | None, *, end: bool) -> datetime:
    """range_edge for a report window compared with `<=`: a date-only "To" runs to the last
    microsecond of that shop day, not 23:59:59 (RPT-06: a row stamped 23:59:59.5 was in neither
    that day's window nor the next). A due date keeps range_edge's 23:59:59."""
    edge = range_edge(value, tzname, end=end)
    if end and datetime.fromisoformat(value).tzinfo is None and datetime.fromisoformat(value).time() == time.min:
        return edge + timedelta(seconds=1) - timedelta(microseconds=1)
    return edge


def parse_dt(value, field: str = "date") -> datetime:
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise HTTPException(400, f"Invalid {field}: expected an ISO datetime, got {value!r}")


async def parse_money_moment(db, org_id: str, value, field: str = "date") -> tuple[datetime, date]:
    """When money moved, from a backdated payment / cash entry: (naive UTC instant, shop day).

    A date-only value (what the Record payment and cash entry forms send) is that day on the shop's
    clock: now if it is today there, else noon shop time, so reports that bucket by the shop's day
    (day_start_utc / report_edge) put it on that day. It used to be stored as UTC midnight, the
    shop's previous day anywhere west of UTC (BE-3). A value with a zone is that instant; a naive
    value with a time is taken as UTC, as before."""
    tzname = await shop_tzname(db, org_id)
    raw = value.strip() if isinstance(value, str) else value
    if isinstance(raw, str) and len(raw) == 10:
        day = parse_date(raw, field)
        if day == today_in(tzname):
            return now_utc(), day
        return wall_to_utc(datetime.combine(day, time(12, 0)), tzname), day
    dt = parse_dt(raw, field)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt, utc_to_wall(dt, tzname).date()


def parse_date(value, field: str = "date") -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise HTTPException(400, f"Invalid {field}: expected YYYY-MM-DD, got {value!r}")


# Scheduled times (Order.scheduled_for/_to, Appointment.scheduled_for) are stored as naive *shop
# wall-clock* time: the public booking page, working hours and slot maths all use the location's
# local clock (public._local_now). A client that sends an instant with a zone ("…Z", "+05:30") is
# converted into that clock before it is stored, so every screen and message reads the same time.
def to_wall_clock(dt: datetime, tzname: str | None) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(zone(tzname)).replace(tzinfo=None)


async def shop_tzname(db, org_id: str, location_id: str | None = None) -> str:
    """The clock scheduled times are kept in: the location's timezone, else the shop's. A location
    left on the default "UTC" counts as unset (launch B6: every location used to be created on UTC),
    the same rule as shop_timezone() below, so both helpers always agree."""
    from sqlalchemy import select

    from backend.models import Location, Organisation
    if location_id:
        tz = (await db.execute(select(Location.timezone).where(
            Location.id == location_id, Location.org_id == org_id))).scalar()
        if tz and tz != "UTC":
            return tz
    return (await db.execute(select(Organisation.timezone).where(Organisation.id == org_id))).scalar() or "UTC"


def location_tz(location, org) -> str:
    """shop_tzname() for rows already loaded: the location's zone unless it is unset or the old
    "UTC" default, else the shop's, else UTC."""
    tz = getattr(location, "timezone", None) if location is not None else None
    if tz and tz != "UTC":
        return tz
    return getattr(org, "timezone", None) or "UTC"


def _zone(tzname):
    return zone(tzname)


def wall_to_utc(dt: datetime, tzname: str | None) -> datetime:
    """Naive shop wall-clock time → naive UTC, the clock send_at / created_at are kept in."""
    from datetime import timezone
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_zone(tzname))
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_wall(dt: datetime, tzname: str | None) -> datetime:
    """Naive UTC → naive shop wall-clock time."""
    from datetime import timezone
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_zone(tzname)).replace(tzinfo=None)


def calendar_day(dt: datetime, tzname: str | None) -> date:
    """The shop day of a date field that is filled two ways: a day somebody picked is stored as plain
    midnight and is that day wherever the shop is; anything else is a UTC moment, so the day it falls
    on by the shop's clock."""
    return (dt if dt.time() == time.min else utc_to_wall(dt, tzname)).date()


def utc_iso(dt: datetime | None) -> str | None:
    """A stored instant (naive UTC: created_at, started_at, …) as ISO 8601 with a "Z", so a browser
    reads it as UTC instead of guessing it is local time. Never use this for scheduled times: those
    are shop wall-clock and must stay without a zone."""
    if dt is None:
        return None
    from datetime import timezone
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat() + "Z"


async def parse_wall_dt(db, org_id: str, location_id: str | None, value, field: str = "date") -> datetime:
    """parse_dt for a scheduled time: the result is naive shop wall-clock time."""
    dt = parse_dt(value, field)
    return to_wall_clock(dt, await shop_tzname(db, org_id, location_id)) if dt.tzinfo else dt


def local_now(tzname) -> datetime:
    """'Now' as naive wall-clock time in `tzname`. Scheduled and due times are stored as naive
    shop-local time (the web app sends datetime-local values), so "today" and "overdue" must be
    measured on the same clock, not UTC. Unknown or empty zones fall back to UTC."""
    return utc_to_wall(now_utc(), tzname)


async def wall_now_for(db, org_id: str, now: datetime | None = None):
    """local_now() per branch, for a list that spans branches: returns f(location_id) → "now" on
    that branch's clock (shop_tzname's rule, one query). Due and scheduled times are shop wall-clock,
    so "overdue" is `due_at < f(location_id)`, never `due_at < now_utc()` (that flagged a New York
    job due in two hours as overdue, and an IST job two hours late as on time). `now` (naive UTC)
    stands in for the present moment."""
    from sqlalchemy import select

    from backend.models import Location, Organisation
    rows = (await db.execute(select(Organisation.timezone, Location.id, Location.timezone)
                             .outerjoin(Location, Location.org_id == Organisation.id)
                             .where(Organisation.id == org_id))).all()
    org_tz = (rows[0][0] if rows else None) or "UTC"
    tzs = {lid: tz for _, lid, tz in rows if tz and tz != "UTC"}
    now = now or now_utc()
    cache: dict = {}

    def at(location_id: str | None = None) -> datetime:
        tz = tzs.get(location_id) or org_tz
        if tz not in cache:
            cache[tz] = utc_to_wall(now, tz)
        return cache[tz]
    at.shop_tz = org_tz
    at.zone = lambda location_id=None: tzs.get(location_id) or org_tz
    at.branches = list(tzs)          # the branches that may keep another clock than the shop
    return at


async def shop_timezone(db, employee) -> str:
    """The zone the employee's shop runs on: their branch's zone when one is set (a branch left
    on the default "UTC" counts as unset), else the company's, else UTC."""
    from sqlalchemy import select

    from backend.models import Location, Organisation
    if getattr(employee, "location_id", None):
        tz = (await db.execute(select(Location.timezone).where(
            Location.id == employee.location_id, Location.org_id == employee.org_id))).scalar()
        if tz and tz != "UTC":
            return tz
    tz = (await db.execute(select(Organisation.timezone).where(
        Organisation.id == employee.org_id))).scalar()
    return tz or "UTC"
