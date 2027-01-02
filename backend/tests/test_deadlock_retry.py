"""A request Postgres ended because of a deadlock runs again, but only where that can't do anything twice."""
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from backend.core import deadlock_retry
from backend.models import Part, StockLevel, StockMovement, Stocktake
from backend.services import stock_locks
from backend.tests.inventory_helpers import limited_role
from backend.tests.secfix_c_helpers import product, shop, staff


class Deadlock(Exception):
    sqlstate = "40P01"


def _ends(monkeypatch, times, *, after_commit=False):
    """The first `times` requests to take their stock locks are ended as a deadlock's loser."""
    real, left = stock_locks.hold, [times]

    async def hold(db, pairs, **kw):
        await real(db, pairs, **kw)
        if left[0]:
            left[0] -= 1
            if after_commit:
                await db.execute(text("SELECT 1"))
                await db.commit()
            raise DBAPIError("x", {}, Deadlock())
    monkeypatch.setattr(stock_locks, "hold", hold)
    return left


async def _write_off(client, H, loc, part, **headers):
    return await client.post("/api/stock-docs/write-offs", headers={**H, **headers}, json={
        "location_id": loc, "lines": [{"part_id": part, "qty": 1}]})


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "one-write-off"}])
async def test_the_loser_runs_again_and_moves_the_stock_once(client, db, monkeypatch, headers):
    H, _, loc = await shop(client)
    p = await product(client, H, loc, qty=5)
    _ends(monkeypatch, deadlock_retry.TRIES - 1)
    r = await _write_off(client, H, loc, p, **headers)
    assert r.status_code == 201, r.text
    assert float((await db.execute(select(StockLevel.qty_available).where(StockLevel.part_id == p))).scalar()) == 4
    assert (await db.execute(select(func.count()).select_from(StockMovement).where(
        StockMovement.part_id == p, StockMovement.qty < 0))).scalar() == 1


@pytest.mark.parametrize("times,after_commit,runs", [(9, False, deadlock_retry.TRIES), (9, True, 1)])
async def test_it_gives_up_after_a_few_runs_and_never_repeats_saved_work(client, monkeypatch, times, after_commit, runs):
    H, _, loc = await shop(client)
    p = await product(client, H, loc, qty=5)
    left = _ends(monkeypatch, times, after_commit=after_commit)
    assert (await _write_off(client, H, loc, p)).status_code == 500
    assert times - left[0] == runs


@pytest.mark.parametrize("line", [
    "POST /api/inventory/po/1/send", "POST /api/sales/1/pay", "POST /api/sales/1/receipt/email", "POST /api/orders",
    "POST /api/returns/refunds", "GET /api/sales"])
def test_what_sends_or_takes_money_is_not_on_the_list(line):
    assert not deadlock_retry._PATHS.fullmatch(line)


@pytest.mark.parametrize("ended", [0, 1])
async def test_costs_stay_hidden_from_a_role_without_that_right(client, db, monkeypatch, ended):
    H, org, loc = await shop(client)
    p = await product(client, H, loc, qty=5, cost=73)
    S, _ = await staff(client, H, await limited_role(db, org, ("can_manage_inventory",)))
    _ends(monkeypatch, ended)
    r = await client.post("/api/inventory/postings", headers=S, json={"location_id": loc, "lines": [{"part_id": p, "qty": 1}]})
    assert r.status_code == 201 and r.json()["warnings"], r.text
    assert "73" not in r.text and "avg_cost" not in r.text


async def test_a_scan_sent_again_counts_once(client, db):
    H, _, loc = await shop(client)
    await db.execute(update(Part).where(Part.id == await product(client, H, loc, qty=5)).values(sku="SCAN-1"))
    await db.commit()
    st = (await client.post("/api/stocktake", json={"location_id": loc}, headers=H)).json()["id"]
    got = [(await client.post(f"/api/stocktake/{st}/scan", json={"code": "SCAN-1"},
                              headers={**H, "Idempotency-Key": k})).json()["counted_qty"] for k in ("a", "a", "b")]
    assert got == [1, 1, 2]
    assert (await db.execute(select(Stocktake.status).where(Stocktake.id == st))).scalar() != "posted"
