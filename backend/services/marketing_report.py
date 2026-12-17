"""Marketing report (P3-08): jobs, revenue and profit per source and campaign, and what each cost.

No profit maths of its own: every figure comes from services/profit.job_figures, the same as
Reports > Job profitability, so the totals are that report's. Jobs count the way Job profitability
counts them: finished or first billed in the period, dropped jobs left out. Counter sales are not
in it (they are not jobs; Total profit has them). Each job is grouped by the source recorded on it
(services/marketing_source).

Spend is what the shop entered per month (marketing_spend); a month counts when it overlaps the
period in the SHOP'S dates (a US shop's November must not reach into December's spend). Cost per
paying job = spend / jobs with revenue above zero (a free warranty job brought in no money).
Spend is shop-wide: a location filter narrows the jobs, not the spend.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import MarketingSpend, Order
from backend.services import revenue as money_rules
from backend.services.dates import utc_to_wall
from backend.services.marketing_source import _match, list_values
from backend.services.money import q2
from backend.services.profit import job_figures

NOT_RECORDED = "Not recorded"
PROFIT_LOCKED = "Needs the See estimated profit right"


def month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def _blank(source: str, campaign: Optional[str]) -> dict:
    return {"source": source, "campaign": campaign, "jobs": 0, "paying_jobs": 0, "revenue": 0.0, "profit": 0.0,
            "spend": 0.0}


def _finish(r: dict, show_profit: bool) -> dict:
    r["revenue"], r["spend"] = q2(r["revenue"]), q2(r["spend"])
    r["profit"] = q2(r["profit"]) if show_profit else None
    r["cost_per_job"] = q2(r["spend"] / r["paying_jobs"]) if r["paying_jobs"] and r["spend"] else None
    return r


def local_days(start: datetime, end: datetime, tz: Optional[str]) -> tuple[date, date]:
    """The report window (naive UTC instants) as the shop's first and last calendar day."""
    return utc_to_wall(start, tz).date(), utc_to_wall(end - timedelta(microseconds=1), tz).date()


async def spend_in(db: AsyncSession, org_id: str, start: datetime, end: datetime,
                   tz: Optional[str]) -> list[MarketingSpend]:
    first, last = local_days(start, end, tz)
    return list((await db.execute(select(MarketingSpend).where(
        MarketingSpend.org_id == org_id, MarketingSpend.month >= month_start(first),
        MarketingSpend.month <= last).order_by(MarketingSpend.month.desc(), MarketingSpend.source))).scalars().all())


async def build(db: AsyncSession, org_id: str, start: datetime, end: datetime, *, tz: Optional[str],
                location_id: Optional[str] = None, allowed_locations: Optional[set] = None, show_profit: bool) -> dict:
    earned = await money_rules.earned_jobs_query(db, org_id, start, end, location_id, allowed_locations=allowed_locations)
    orders = (await db.execute(earned)).scalars().all()
    figs = await job_figures(db, org_id, earned.with_only_columns(Order.id)) if orders else {}

    cells: dict[tuple, dict] = {}
    # One source however it was spelled: a value that matches a Lead sources entry ("yelp ", "YELP")
    # is counted under that entry, as the client form now stores it (marketing_source._match).
    listed = await list_values(db, org_id, "lead_source")

    def cell(source: Optional[str], campaign: Optional[str]) -> dict:
        src = (source or "").strip()
        src = (_match(src, listed) or src) if src else src
        key = (src or NOT_RECORDED, ((campaign or "").strip() or None) if source else None)
        if key not in cells:
            cells[key] = _blank(*key)
        return cells[key]

    for o in orders:
        f, c = figs[o.id], cell(o.source, o.campaign)
        c["jobs"] += 1
        c["paying_jobs"] += 1 if f["revenue"] > 0 else 0
        c["revenue"] += f["revenue"]
        c["profit"] += f["profit"]
    for sp in await spend_in(db, org_id, start, end, tz):
        cell(sp.source, sp.campaign)["spend"] += float(sp.amount or 0)

    by_source: dict[str, dict] = {}
    for (src, camp), c in cells.items():
        top = by_source.setdefault(src, {**_blank(src, None), "campaigns": []})
        for k in ("jobs", "paying_jobs", "revenue", "profit", "spend"):
            top[k] += c[k]
        top["campaigns"].append(_finish(dict(c), show_profit))
    total = _blank("", None)
    for top in by_source.values():
        if all(c["campaign"] is None for c in top["campaigns"]):
            top["campaigns"] = []          # no campaigns: the source row says it all
        for k in ("jobs", "paying_jobs", "revenue", "profit", "spend"):
            total[k] += top[k]
        _finish(top, show_profit)
        top["campaigns"].sort(key=lambda r: (r["campaign"] is None, -r["revenue"], r["campaign"] or ""))
    rows = sorted(by_source.values(), key=lambda r: (r["source"] == NOT_RECORDED, -r["revenue"], r["source"]))
    total = _finish(total, show_profit)
    total.pop("source"), total.pop("campaign")
    return {"sources": rows, "totals": total, "profit_locked": None if show_profit else PROFIT_LOCKED,
            "range": {"from": start.isoformat(), "to": end.isoformat()}}
