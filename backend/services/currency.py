"""Build 122 — multi-currency resolution.

Stored money is always in the org base currency. This module resolves which currency a
document should be *displayed* in and the rate to convert at, following the precedence:

    order override  →  client preference  →  org base currency

The rate is "units of the display currency per 1 unit of base" (e.g. base INR, display USD
at 0.012 means 1 INR = 0.012 USD). Rates come from the org's ``currencies_json`` list of
``{code, symbol, rate}``. The base currency always resolves to rate 1.0.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.exact import Exact
from backend.models import Client, Currency, Organisation
from backend.services.money import ZERO_DECIMAL, d2

# Common ISO-4217 code → display symbol (falls back to the code itself).
CURRENCY_SYMBOLS = {
    "USD": "$", "CAD": "$", "AUD": "$", "NZD": "$", "SGD": "$", "HKD": "$", "MXN": "$",
    "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥", "INR": "\u20b9",
    "AED": "AED", "SAR": "SAR", "QAR": "QAR", "KWD": "KWD", "BHD": "BHD", "OMR": "OMR",
    "CHF": "CHF", "SEK": "kr", "NOK": "kr", "DKK": "kr", "ZAR": "R", "BRL": "R$", "TRY": "₺",
}


# Active ISO-4217 codes — what a shop's base or extra currency may be set to.
ISO_4217 = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN
BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS
GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW
KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD
NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
SHP SLE SLL SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS
VES VND VUV WST XAF XCD XCG XOF XPF YER ZAR ZMW ZWG ZWL
""".split())


def is_currency_code(code: Optional[str]) -> bool:
    return bool(code) and code.strip().upper() in ISO_4217


def symbol_for(code: Optional[str], fallback: Optional[str] = None) -> Optional[str]:
    """Display symbol for a currency code; `fallback` when there is no code."""
    if not code:
        return fallback
    return CURRENCY_SYMBOLS.get(code.upper(), code.upper())


# F7: symbols that name one currency (or a small family) without doubt. "$", "kr" and "R" are
# shared by too many currencies to judge, so they are never called a contradiction.
_DISTINCT_SYMBOLS = {
    "\u20b9": {"INR"}, "€": {"EUR"}, "¥": {"JPY", "CNY"}, "₺": {"TRY"}, "₩": {"KRW", "KPW"},
    "₽": {"RUB"}, "₱": {"PHP"}, "₫": {"VND"}, "₦": {"NGN"}, "₪": {"ILS"}, "฿": {"THB"},
    "₴": {"UAH"}, "R$": {"BRL"},
    "£": {"GBP", "GIP", "FKP", "SHP", "EGP", "SYP", "LBP", "SSP"},
}


def symbol_contradicts(symbol: Optional[str], code: Optional[str]) -> bool:
    """True when `symbol` plainly belongs to another currency than `code` ("₹" for USD, "EUR"
    for GBP). A shop's own spelling ("US$", "Rs") is never a contradiction."""
    s = (symbol or "").strip()
    c = (code or "").strip().upper()
    if not s or not c or s == symbol_for(c) or s.upper() == c:
        return False
    if s in _DISTINCT_SYMBOLS:
        return c not in _DISTINCT_SYMBOLS[s]
    return s.upper() in ISO_4217


async def base_currency_lock_reason(db: AsyncSession, org_id: str, base_code: Optional[str]) -> Optional[str]:
    """F7: why the home currency can no longer change, or None while the books are empty.
    The reason finishes "Home currency can't change once …" (e.g. "invoices exist").

    Worked out now, with EXISTS queries, rather than read from a stamped column that a new money
    path could forget to set (architect review M7)."""
    from sqlalchemy import exists, or_

    from backend.models import Account, Invoice, Payment, Transaction
    base = (base_code or "").upper()
    checks = (
        ("invoices exist", exists().where(Invoice.org_id == org_id)),
        ("payments exist", exists().where(Payment.org_id == org_id)),
        ("money has moved through an account", exists().where(Transaction.org_id == org_id)),
        ("an account uses another currency", exists().where(
            Account.org_id == org_id, Account.currency_code.is_not(None), Account.currency_code != "",
            Account.currency_code != base)),
        ("other currencies have rates set against it", exists().where(
            Currency.org_id == org_id, Currency.active == True,  # noqa: E712
            or_(Currency.code != base, Currency.code.is_(None)))),
    )
    for reason, q in checks:
        if (await db.execute(select(q))).scalar():
            return reason
    return None


# F6: one step of the rate column (NUMERIC(18,8) today). Read from the column, so a later widening
# (Phase 4) is picked up without touching this code.
_RATE_STEP = Decimal(1).scaleb(-Currency.__table__.c.rate.type.scale)


def rate_at_scale(v) -> Exact:
    """An exchange rate exactly as the rate column stores it: every digit the column holds,
    rounded half-up beyond that. Rates were once cut to 6 decimals, which put VND 0.00003931
    at 0.000039 (0.8% off). Round only what is shown, never a rate that is stored or used."""
    d = v if isinstance(v, Decimal) else Decimal(repr(float(v)))
    return Exact(Decimal.quantize(Decimal(Decimal.__str__(d)), _RATE_STEP, rounding=ROUND_HALF_UP))


def _base(org: Optional[Organisation]) -> dict:
    """The org's base currency, with the symbol derived from the code when unset."""
    code = (org.currency_code if org else None) or ""
    return {"code": code, "symbol": (org.currency if org else None) or symbol_for(code, ""), "rate": 1.0}


async def home_rates(db: AsyncSession, org_id: str) -> tuple:
    """(home currency code, {code: Decimal rate}) from the shop's currency registry, the source
    Finance › Overview's "Cash and bank now" uses (Currency.rate = home money per 1 unit)."""
    code = (await db.execute(select(Organisation.currency_code).where(Organisation.id == org_id))).scalar_one_or_none()
    rates = {(c.code or "").upper(): Decimal(str(c.rate)) for c in (await db.execute(select(Currency).where(
        Currency.org_id == org_id, Currency.active == True))).scalars().all() if c.rate}  # noqa: E712
    return (code or "USD").upper(), rates


def to_home(amount, code: Optional[str], base: str, rates: dict) -> Optional[Decimal]:
    """An amount in `code` as home money, or None when there is no rate for it: such an
    amount is shown apart, never added to home money 1:1."""
    code = (code or "").upper()
    if not code or code == base:
        return Decimal(str(amount or 0))
    if code in rates:
        return Decimal(str(amount or 0)) * rates[code]
    return None


def group_amount(amount, zero_decimal: bool = False) -> str:
    """`1,234.50` / `1,200`: grouped, cents only when there are some (owner, 22 Dec 2026: one money
    format, matching the app screens; whole amounts never show .00)."""
    v = d2(amount or 0) + 0           # + 0 turns -0.00 into 0.00, so a rounded-away refund isn't "-0"
    if zero_decimal or v == v.to_integral_value():
        return f"{v:,.0f}"
    return f"{v:,.2f}"


def format_money(amount, symbol: Optional[str], code: Optional[str] = None) -> str:
    """`$1,234.50`, `$1,200` — symbol + grouped amount; cents only when there are some."""
    num = group_amount(amount, (code or "").lower() in ZERO_DECIMAL)
    sym = symbol or ""
    if sym and len(sym) > 1 and sym.isalpha():        # "AED 1,200.00", "kr 99.00"
        return f"{sym} {num}"
    return f"{sym}{num}"


async def org_symbol(db: AsyncSession, org_id: str) -> str:
    """The shop's own money symbol (derived from its code when unset), e.g. for a new supplier."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    return _base(org)["symbol"]


def org_formatter(org: Optional[Organisation]):
    """`org_money` for an Organisation already loaded: `fmt(12.5) -> "$12.50"`, `fmt(1200) -> "$1,200"`."""
    b = _base(org)
    return lambda amount: format_money(amount, b["symbol"], b["code"])


async def org_money(db: AsyncSession, org_id: str):
    """A formatter bound to the org's base currency: `fmt(12.5) -> "$12.50"`."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    return org_formatter(org)


async def _registry(db: AsyncSession, org_id: str, base_code: str, code: str) -> Optional[dict]:
    """Build 144cr/Stage-2: read the Currencies registry (single source of truth).

    The registry stores ``rate`` as *base per 1 unit of this currency*; this
    module needs *display per 1 unit of base*, so we return the reciprocal.
    """
    if not code or code.upper() == (base_code or "").upper():
        return None
    c = (await db.execute(select(Currency).where(
        Currency.org_id == org_id, Currency.code == code.upper(),
        Currency.active == True))).scalar_one_or_none()  # noqa: E712
    if not c or not c.rate:
        return None
    return {"code": c.code, "symbol": c.symbol or c.code, "rate": float(rate_at_scale(Decimal(1) / Decimal(str(c.rate))))}


def _lookup(org: Organisation, code: str) -> Optional[dict]:
    """Legacy fallback: the old ``currencies_json`` list (display-per-base)."""
    if not code:
        return None
    if org.currency_code and code.upper() == org.currency_code.upper():   # F8: never assume INR
        return _base(org)
    for c in (org.currencies_json or []):
        if (c.get("code") or "").upper() == code.upper():
            return {"code": c["code"], "symbol": c.get("symbol") or c["code"], "rate": float(c.get("rate") or 1.0)}
    return None


async def resolve_for_client(
    db: AsyncSession, org_id: str, client_id: Optional[str],
    override_code: Optional[str] = None,
) -> dict:
    """Resolve the effective display currency for a new document.

    Returns ``{code, symbol, rate}`` in base currency terms. ``override_code`` (a per-document
    choice) wins; otherwise the client's preference; otherwise the org base.
    """
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    base = _base(org)
    if not org:
        return base

    code = override_code
    if not code and client_id:
        c = (await db.execute(select(Client).where(Client.id == client_id))).scalar_one_or_none()
        if c and c.currency_code:
            code = c.currency_code
    if not code:
        return base
    return (await _registry(db, org_id, base["code"], code)) or _lookup(org, code) or base


async def rate_for_code(db: AsyncSession, org_id: str, code: str) -> dict:
    """Look up a currency's ``{code, symbol, rate}`` by code, base-relative."""
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    if not org:
        return {"code": code, "symbol": code, "rate": 1.0}
    return ((await _registry(db, org_id, org.currency_code or "", code)) or _lookup(org, code)
            or _base(org))
