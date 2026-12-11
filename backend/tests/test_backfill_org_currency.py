"""F11 (W1-16): scripts/backfill_org_currency.py moves shops stuck on the old INR default to their
country's currency. It is a data script, so it is tested by what it must never do: a dry run (the
default) changes nothing, and it never touches a shop whose country is India or unknown."""
import csv

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import AuditLog, Currency, Organisation
from scripts import backfill_org_currency as B

RUPEE = "₹"


def _factory(db):
    """Sessions on the test database (never the app's configured one)."""
    return async_sessionmaker(db.bind, expire_on_commit=False)


async def _seed(db):
    shops = {
        "us": dict(country="US", currency_code="INR", currency=RUPEE),
        "gb_blank": dict(country="GB", currency_code="INR", currency=""),
        "india": dict(country="IN", currency_code="INR", currency=RUPEE),
        "unknown": dict(country=None, currency_code="INR", currency=RUPEE),
        "empty_country": dict(country="", currency_code="INR", currency=RUPEE),
        "own_symbol": dict(country="US", currency_code="INR", currency="Rs"),
        "extras": dict(country="US", currency_code="INR", currency=RUPEE),
        "fine": dict(country="FR", currency_code="EUR", currency="€"),
    }
    ids = {}
    for key, kw in shops.items():
        o = Organisation(name=f"Shop {key}", **kw)
        db.add(o)
        await db.flush()
        ids[key] = o.id
    db.add(Currency(org_id=ids["extras"], code="USD", symbol="$", rate=83.0))
    await db.commit()
    return ids


async def _state(db, ids):
    db.expire_all()
    rows = (await db.execute(select(Organisation.id, Organisation.currency_code, Organisation.currency)
                             .where(Organisation.id.in_(ids.values())))).all()
    by_id = {r[0]: (r[1], r[2]) for r in rows}
    return {k: by_id[v] for k, v in ids.items()}


async def _backfill_log(db):
    db.expire_all()
    return (await db.execute(select(AuditLog).where(AuditLog.action == "org.currency_backfill"))).scalars().all()


@pytest.mark.asyncio
async def test_backfill_dry_run_changes_nothing(db, capsys):
    ids = await _seed(db)
    before = await _state(db, ids)
    assert await B.main([], session_factory=_factory(db)) == 0
    assert await _state(db, ids) == before
    assert await _backfill_log(db) == []
    out = capsys.readouterr().out
    assert "dry run, nothing written" in out
    assert ids["us"] in out and ids["gb_blank"] in out          # the preview lists what it would do


@pytest.mark.asyncio
async def test_backfill_safe_set_never_touches_india_or_unknown_country(db, tmp_path):
    ids = await _seed(db)
    before = await _state(db, ids)
    path = tmp_path / "before.csv"
    assert await B.main(["--apply", "--csv", str(path)], session_factory=_factory(db)) == 0
    after = await _state(db, ids)
    assert after["us"] == ("USD", "$")
    assert after["gb_blank"] == ("GBP", "£")
    for key in ("india", "unknown", "empty_country", "own_symbol", "extras", "fine"):
        assert after[key] == before[key], key
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert {r["id"] for r in rows} == {ids["us"], ids["gb_blank"]}
    assert {r["currency_code"] for r in rows} == {"INR"}
    log = await _backfill_log(db)
    assert {a.org_id for a in log} == {ids["us"], ids["gb_blank"]}


@pytest.mark.asyncio
async def test_apply_needs_a_before_csv(db):
    ids = await _seed(db)
    before = await _state(db, ids)
    with pytest.raises(SystemExit):
        await B.main(["--apply"], session_factory=_factory(db))
    assert await _state(db, ids) == before


@pytest.mark.asyncio
async def test_backfill_reverse_restores(db, tmp_path):
    ids = await _seed(db)
    before = await _state(db, ids)
    path = tmp_path / "before.csv"
    await B.main(["--apply", "--csv", str(path)], session_factory=_factory(db))
    assert (await _state(db, ids))["us"] == ("USD", "$")
    assert await B.main(["--reverse", str(path)], session_factory=_factory(db)) == 0
    assert await _state(db, ids) == before
