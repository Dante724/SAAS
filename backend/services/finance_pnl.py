"""144jr — Owner P&L ("did I make money?").

A plain-language profit statement neither Orderry nor most repair CRMs give the
owner: net sales − cost of parts − operating expenses = profit, in the shop's own
currency, org-scoped, for any period.

Method: the shop-wide definitions in services/revenue (read its docstring), so the P&L shows
the same revenue as the dashboards and every report.
- **Net revenue** = net sales: completed jobs ex tax, counter sales and manual invoices, less
  credit notes and refunds.
- **Tax collected** — shown for context, not part of profit.
- **COGS** = the cost of the parts on those jobs (returned, restocked parts excluded), of the
  counter sales, and of costed manual-invoice lines.
- **Operating expenses** = expense records + expense cash transactions (never a refund to a
  customer, nor their own advance handed back), less what was reversed or corrected. This is cash-basis while revenue is accrual — a pragmatic owner view; labelled as
  such in the UI.
- **One branch** (location_id): its sales and cost of parts, and only the expenses and fees that
  belong to it (expense records tagged to it, transactions on its cashboxes); a shop-wide expense
  belongs to no branch. Its days are the branch's clock (shop_tzname with the branch).
  Finance › Overview's "Profit this month" is pnl_core, so for a branch-limited role it is the
  P&L of that branch to the cent.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Invoice, Transaction
from backend.services.money import q2
from backend.services.dates import now_utc, report_edge, shop_tzname, zone

_EXCLUDED_INVOICE = ("draft", "void", "cancelled", "canceled")


def _shop_date(instant: datetime, tz: str) -> str:
    """The shop's calendar date of a naive-UTC instant (the period the owner asked for)."""
    return instant.replace(tzinfo=timezone.utc).astimezone(zone(tz)).strftime("%Y-%m-%d")


async def pnl_core(db: AsyncSession, org_id: str, df: datetime, dt: datetime, tz: str,
                   locations: Optional[list] = None, *, dropped: Optional[set] = None,
                   earned: Optional[dict] = None) -> dict:
    """The money lines of the P&L for naive-UTC instants df..dt (tz = the clock an expense record's
    day is read on): revenue, tax, gross sales, cost of parts, operating expenses, processing fees
    and the profits. `locations`: a list of branches summed as one (None = the whole shop), in the
    same statements as one branch. `dropped`: the shop's dropped status keys, when the caller
    already has them; `earned`: the figures of the jobs earned in the period, when the caller
    already has them (see net_sales). Shared by compute_pnl and Finance › Overview, so the two can't drift."""
    from backend.services.revenue import net_sales, spending
    ns = await net_sales(db, org_id, df, dt, locations, dropped=dropped, earned=earned)
    # 144ba — payment-processing fees are real money the shop loses, posted as their own `fee`
    # transaction (not `expense`): reported separately AND subtracted from net profit.
    opex, fees, unconverted = await spending(db, org_id, df, dt, tz, locations)
    revenue, cogs = ns["revenue"], ns["cogs"]
    gross_profit = revenue - cogs
    return {"revenue": revenue, "tax": ns["tax"], "gross": ns["gross"], "cogs": cogs, "opex": opex,
            "fees": fees, "gross_profit": gross_profit, "net_profit": gross_profit - opex - fees,
            "unconverted": unconverted}


async def compute_pnl(db: AsyncSession, org_id: str, date_from: Optional[str],
                      date_to: Optional[str], location_id=None) -> dict:
    """location_id: one branch, a list of branches (a branch-limited role's own, summed as one;
    one branch's clock when there is one, else the shop's), or None for the whole shop."""
    locations = None if not location_id else (
        sorted(location_id) if isinstance(location_id, (list, tuple, set, frozenset)) else [location_id])
    # A date-only range is the shop's day, as on Total profit and every other report: read as UTC
    # days the P&L for "today" missed the shop's evening and counted the next morning.
    tz = await shop_tzname(db, org_id, locations[0] if locations and len(locations) == 1 else None)
    df = report_edge(date_from, tz, end=False) if date_from else now_utc() - timedelta(days=30)
    dt = report_edge(date_to, tz, end=True) if date_to else now_utc() + timedelta(days=1)

    inv_date = func.coalesce(Invoice.issued_at, Invoice.created_at)
    iconds = [Invoice.org_id == org_id, Invoice.status.notin_(_EXCLUDED_INVOICE), inv_date >= df, inv_date <= dt]
    if locations is not None:     # a branch's invoices are its jobs' (a manual invoice has no branch)
        from backend.models import Order
        iconds.append(Invoice.order_id.in_(select(Order.id).where(
            Order.org_id == org_id, Order.location_id.in_(locations))))
    inv_count = int((await db.execute(select(func.count()).where(*iconds))).scalar() or 0)

    core = await pnl_core(db, org_id, df, dt, tz, locations)
    revenue, tax_collected, gross_sales, cogs = core["revenue"], core["tax"], core["gross"], core["cogs"]
    opex, fees = core["opex"], core["fees"]
    txn_date = func.coalesce(Transaction.actual_date, Transaction.created_at)

    # P2-07: sale income moved to another income category in the period. Revenue here comes from the
    # jobs and sales themselves, so the figure doesn't move; the P&L marks it so the owner knows the
    # cash flow categories were changed by hand.
    from backend.models import AuditLog
    from backend.services.money import d2
    from backend.services.txn_edit import SALE_RECAT
    recat = select(AuditLog.id).where(AuditLog.org_id == org_id, AuditLog.action == SALE_RECAT,
                                      AuditLog.entity_type == "transaction",
                                      AuditLog.entity_id == Transaction.id).exists()
    rc_n, rc_amt = (await db.execute(select(func.count(), func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.org_id == org_id, Transaction.status != "deleted", txn_date >= df, txn_date <= dt, recat))).one()
    footnotes = []
    if rc_n:
        footnotes.append({"marker": "†", "applies_to": "revenue", "text": (
            f"{rc_n} sale payment{'s' if rc_n != 1 else ''} in this period "
            f"{'were' if rc_n != 1 else 'was'} moved to another income category by hand. "
            "Revenue is unchanged: it comes from the jobs and sales themselves.")})

    gross_profit, net_profit = core["gross_profit"], core["net_profit"]
    pct = lambda n: round(n / revenue * 100, 1) if revenue else 0.0

    return {
        "revenue": q2(revenue),
        "tax_collected": q2(tax_collected),
        "gross_sales": q2(gross_sales),
        "cogs": q2(cogs),
        "gross_profit": q2(gross_profit),
        "gross_margin_pct": pct(gross_profit),
        "opex": q2(opex),
        "fees": q2(fees),
        "net_profit": q2(net_profit),
        "net_margin_pct": pct(net_profit),
        "invoice_count": inv_count,
        "recategorised_sale_income": {"count": int(rc_n or 0), "amount": d2(rc_amt)},
        "footnotes": footnotes,
        # spending from a cashbox in a currency with no exchange rate: left out of opex, fees and profit
        "unconverted": core["unconverted"],
        "date_from": _shop_date(df, tz),
        "date_to": _shop_date(dt, tz),
    }
