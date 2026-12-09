"""F11 (W1-16): put existing shops that were stuck on Indian rupees back on their own currency.

Until F8, a shop whose sign-up sent no currency started on INR (₹). This script finds the shops
that are still on INR/₹ but whose country says otherwise, and moves them to that country's
currency. It never changes amounts: stored money stays as typed, only the label changes.

SAFE BY DEFAULT. Without --apply it only prints what it would change (a dry run) and writes
nothing. It never touches:
  - a shop whose country is India (IN), or whose country is unknown (empty);
  - a shop whose country has no currency we know;
  - a shop not on exactly INR with the ₹ symbol (blank counts as ₹);
  - a shop with extra currencies set up (their rates are against INR and would turn wrong).

Usage (the owner reviews the dry run, then runs it on production):

    python -m scripts.backfill_org_currency                     # dry run: list only
    python -m scripts.backfill_org_currency --apply --csv before.csv
    python -m scripts.backfill_org_currency --reverse before.csv  # put them back

--apply writes the before-CSV first (id, name, country, currency_code, currency), then changes
the shops in one transaction and records "org.currency_backfill" in each shop's activity log.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import sys

INR, RUPEE = "INR", "₹"
FIELDS = ("id", "name", "country", "currency_code", "currency", "new_currency_code", "new_currency")


def target_currency(country: str | None) -> tuple[str, str] | None:
    """(code, symbol) for a country, or None when we don't know it."""
    from backend.services import regions, shop_setup
    c = (country or "").strip().upper()
    if not c:
        return None
    d = shop_setup.country_defaults(c)
    if d and d.get("currency_code"):
        return d["currency_code"], d.get("currency") or d["currency_code"]
    return regions.COUNTRY_CURRENCY.get(c)


async def plan(session) -> tuple[list[dict], list[dict]]:
    """(to_change, skipped): every shop on INR/₹, split by whether it is safe to move."""
    from sqlalchemy import select

    from backend.models import Currency, Organisation
    orgs = (await session.execute(select(Organisation).where(Organisation.currency_code == INR)
                                  .order_by(Organisation.id))).scalars().all()
    with_extras = set((await session.execute(select(Currency.org_id).where(
        Currency.active == True))).scalars().all())  # noqa: E712
    change, skipped = [], []
    for o in orgs:
        row = {"id": o.id, "name": o.name, "country": o.country or "", "currency_code": o.currency_code,
               "currency": o.currency or ""}
        country = (o.country or "").strip().upper()
        tgt = target_currency(country)
        if not country:
            reason = "country unknown"
        elif country == "IN":
            reason = "an Indian shop: rupees are right"
        elif (o.currency or RUPEE) != RUPEE:
            reason = f"symbol is {o.currency!r}, not ₹: set on purpose?"
        elif tgt is None:
            reason = f"no currency known for {country}"
        elif tgt[0] == INR:
            reason = f"{country} uses INR"
        elif o.id in with_extras:
            reason = "has extra currencies with rates against INR"
        else:
            change.append({**row, "new_currency_code": tgt[0], "new_currency": tgt[1]})
            continue
        skipped.append({**row, "reason": reason})
    return change, skipped


def write_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


async def apply(session, rows: list[dict]) -> int:
    """Move each planned shop to its new currency, re-checking it is still on INR/₹."""
    from sqlalchemy import select

    from backend.models import Organisation
    from backend.services import audit
    done = 0
    for r in rows:
        o = (await session.execute(select(Organisation).where(Organisation.id == r["id"]))).scalar_one_or_none()
        if not o or o.currency_code != INR or (o.country or "").strip().upper() in ("", "IN"):
            continue
        o.currency_code, o.currency = r["new_currency_code"], r["new_currency"]
        await audit.record(session, org_id=o.id, actor_id=None, action="org.currency_backfill",
                           entity_type="organisation", entity_id=o.id,
                           diff={"currency_code": [INR, r["new_currency_code"]],
                                 "currency": [r["currency"], r["new_currency"]]},
                           reason="F11: shop was stuck on the old INR default; country is " + (o.country or ""))
        done += 1
    await session.commit()
    return done


async def reverse(session, path: str) -> int:
    """Put back the code and symbol recorded in a before-CSV (only for shops still as we left them)."""
    from sqlalchemy import select

    from backend.models import Organisation
    from backend.services import audit
    done = 0
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        o = (await session.execute(select(Organisation).where(Organisation.id == r["id"]))).scalar_one_or_none()
        if not o or o.currency_code != r["new_currency_code"]:
            continue
        o.currency_code, o.currency = r["currency_code"], r["currency"]
        await audit.record(session, org_id=o.id, actor_id=None, action="org.currency_backfill",
                           entity_type="organisation", entity_id=o.id,
                           diff={"currency_code": [r["new_currency_code"], r["currency_code"]]},
                           reason="F11: reversed from " + path)
        done += 1
    await session.commit()
    return done


def _print(change: list[dict], skipped: list[dict], applied: bool) -> None:
    head = "CHANGED" if applied else "WOULD CHANGE (dry run, nothing written)"
    print(f"{head}: {len(change)} shop(s)")
    for r in change:
        print(f"  {r['id']}  {r['name']!r:40}  {r['country']}  INR/₹ -> {r['new_currency_code']}/{r['new_currency']}")
    print(f"LEFT ALONE: {len(skipped)} shop(s) on INR")
    for r in skipped:
        print(f"  {r['id']}  {r['name']!r:40}  {r['country'] or '-'}  {r['reason']}")


async def main(argv: list[str] | None = None, session_factory=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true", help="really change the shops (default: dry run)")
    p.add_argument("--csv", help="with --apply: where to write the before-CSV (required)")
    p.add_argument("--reverse", metavar="CSV", help="restore the shops listed in a before-CSV")
    a = p.parse_args(argv)
    if a.apply and a.reverse:
        p.error("--apply and --reverse can't be used together")
    if a.apply and not a.csv:
        p.error("--apply needs --csv PATH, so the change can be reversed")
    if session_factory is None:
        from backend.db.database import AsyncSessionLocal as session_factory
    async with session_factory() as session:
        if a.reverse:
            print(f"Reversed {await reverse(session, a.reverse)} shop(s) from {a.reverse}")
            return 0
        change, skipped = await plan(session)
        if a.apply:
            write_csv(a.csv, change)
            n = await apply(session, change)
            _print(change, skipped, True)
            print(f"Before-CSV: {a.csv}  ({n} shop(s) changed)")
        else:
            _print(change, skipped, False)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
