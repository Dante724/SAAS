"""Cross-references (part equivalents): the ONE place that normalizes, parses, validates and
stores a product's alternative part numbers, and the ONE query that finds a product by them.

A cross-reference is any other number a part is known by (an OEM number, an aftermarket or analog
number, a supplier's code) that a customer or supplier might quote instead of the shop's own SKU.

Normalization drift is the top bug (report risk R4): if storage normalizes one way and search
another, a stored reference silently becomes unfindable and no error fires. So every path —
the card save, import, dedupe, and all the search sites — calls `normalize()` here, never a
private copy. The match is EXACT on the normalized key (no LIKE): partials never match, and
leading zeros are significant (`0123` is not `123`).
"""
from typing import Optional, Union

from sqlalchemy import select

from backend.models import Organisation, PartCrossRef

# Limits (app-enforced; the DB only backs dedupe + the String(64) width).
MIN_LEN = 3
MAX_LEN = 64
MAX_PER_PART = 100

# Separators between pasted entries: semicolon and newlines only. A comma is a literal character
# (many real part numbers would be split wrongly by it), so it stays inside an entry — Orderry's rule.
_SPLIT = (";", "\n", "\r")
# Characters dropped when building the normalized key.
_STRIP = (" ", "-", ".", "/")


class CrossRefError(ValueError):
    """A whole cross-reference set was refused (e.g. over the 100 cap). The caller turns this into
    a 422 on the card save, or a per-row warning on import, so the rest of the save still goes through."""


def normalize(value: Optional[str]) -> str:
    """The lossy key used for storage, dedupe and search. Lower-cased, with spaces, hyphens,
    periods and slashes removed. Leading zeros are kept on purpose. May be "" for a blank input."""
    s = (value or "").strip().lower()
    for ch in _STRIP:
        s = s.replace(ch, "")
    return s


def _split(raw: Union[str, list, tuple, None]) -> list[str]:
    """Flatten the input into display strings. Accepts a pasted blob ("A;B\\nC"), a chips array,
    or a mix of the two (each list element may itself hold separators)."""
    parts: list[str] = []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    for item in items:
        text = "" if item is None else str(item)
        for sep in _SPLIT[1:]:
            text = text.replace(sep, _SPLIT[0])
        parts.extend(text.split(_SPLIT[0]))
    return [p.strip() for p in parts if p and p.strip()]


def parse_and_validate(raw: Union[str, list, tuple, None]) -> tuple[list[tuple[str, str]], list[str]]:
    """Turn raw card/import input into the clean set to store, plus human warnings.

    Returns (entries, warnings) where entries is [(display_value, norm)] deduped by norm (first
    wins, keeping the first-typed display form). Length-invalid entries are dropped with a warning
    that names them; the valid ones still return. Going over the 100 cap refuses the WHOLE set
    (raises CrossRefError) so a partial, surprising write never happens."""
    values = _split(raw)
    entries: list[tuple[str, str]] = []
    warnings: list[str] = []
    seen: set[str] = set()
    dupes = 0
    for v in values:
        if len(v) < MIN_LEN:
            warnings.append(f"“{v}” is too short (at least {MIN_LEN} characters).")
            continue
        if len(v) > MAX_LEN:
            warnings.append(f"“{v[:20]}…” is too long (at most {MAX_LEN} characters).")
            continue
        n = normalize(v)
        if not n:
            warnings.append(f"“{v}” has no searchable characters.")
            continue
        if n in seen:
            dupes += 1
            continue
        seen.add(n)
        entries.append((v, n))
    if dupes:
        warnings.append(f"{dupes} duplicate{'s' if dupes != 1 else ''} removed.")
    if len(entries) > MAX_PER_PART:
        raise CrossRefError(f"Max {MAX_PER_PART} cross-references per product (you have {len(entries)}).")
    return entries, warnings


async def load_values(db, part_id: str) -> list[str]:
    """The stored display values for one part/variant, in a stable order."""
    rows = (await db.execute(select(PartCrossRef).where(
        PartCrossRef.part_id == part_id).order_by(PartCrossRef.created_at, PartCrossRef.id))).scalars().all()
    return [r.value for r in rows]


async def set_cross_refs(db, part, entries: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """Replace a part's cross-reference set with `entries` ([(display, norm)]), as a minimal diff:
    rows whose norm is unchanged are left alone (no churn, no audit noise), rows missing from the
    new set are deleted, new norms are inserted. Returns (old_values, new_values) for the audit diff.
    The part must already have an id (flush a brand-new product first)."""
    existing = (await db.execute(select(PartCrossRef).where(
        PartCrossRef.part_id == part.id).order_by(PartCrossRef.created_at, PartCrossRef.id))).scalars().all()
    old_values = [r.value for r in existing]
    by_norm = {r.norm: r for r in existing}
    want = {n: v for v, n in entries}          # norm -> display (entries already deduped by norm)
    for r in existing:
        if r.norm not in want:
            await db.delete(r)
    for value, norm in entries:
        if norm not in by_norm:
            db.add(PartCrossRef(org_id=part.org_id, part_id=part.id, value=value, norm=norm))
    new_values = [v for v, _n in entries]
    return old_values, new_values


async def enabled(db, org_id: str) -> bool:
    """Whether cross-reference search is on for the shop. NULL (unset) and True both read as on —
    it is a low-risk parity feature; only an explicit False turns it off (then nothing surfaces)."""
    v = (await db.execute(select(Organisation.inv_enable_cross_refs).where(
        Organisation.id == org_id))).scalar_one_or_none()
    return v is not False


def cross_ref_part_ids(org_id: str, query: str):
    """Subquery of part ids whose cross-reference set contains `query` — EXACT on the normalized
    key, so partials can't match and the (org_id, norm) index serves it. Returns None when the
    query normalizes to nothing (the caller then adds no cross-ref branch)."""
    n = normalize(query)
    if not n:
        return None
    return select(PartCrossRef.part_id).where(PartCrossRef.org_id == org_id, PartCrossRef.norm == n)
