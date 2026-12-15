"""Margin means the same thing everywhere (owner decision): (sell − avg cost) / sell × 100, one
decimal, avg cost falling back to cost price, None without a sell price. The catalogue used to show
a markup on average cost and the stock list a margin on cost price, so one product read 66.7% in
one place and 40% in another."""
import pytest
from sqlalchemy import update

from backend.services.margin import unit_margin_pct


def test_unit_margin_pct():
    assert unit_margin_pct(100, 60, 80) == 40.0          # avg cost wins over cost price
    assert unit_margin_pct(100, None, 70) == 30.0        # never bought in: cost price
    assert unit_margin_pct(100, 0, 70) == 30.0
    assert unit_margin_pct(50, 60, None) == -20.0        # sells below cost
    assert unit_margin_pct(100, None, None) == 100.0
    assert unit_margin_pct(0, 60, 70) is None            # no sell price, no margin
    assert unit_margin_pct(None, 60, 70) is None
    assert unit_margin_pct(120, None, 40) == 66.7


async def _product(client, h, db, *, sell, avg, cost):
    from backend.models import Part
    p = (await client.post("/api/catalog/products", json={"name": f"P{sell}-{avg}-{cost}", "sell_price": sell}, headers=h)).json()
    await db.execute(update(Part).where(Part.id == p["id"]).values(avg_cost=avg, cost_price=cost, sell_price=sell))
    await db.commit()
    return p["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("sell,avg,cost,want", [(100, 60, 80, 40.0), (100, 0, 70, 30.0), (0, 60, 70, None)])
async def test_catalog_and_stock_list_agree(client, tenant, db, sell, avg, cost, want):
    pid = await _product(client, tenant, db, sell=sell, avg=avg, cost=cost)
    detail = (await client.get(f"/api/catalog/products/{pid}", headers=tenant)).json()["product"]
    listed = next(p for p in (await client.get("/api/catalog/products", headers=tenant)).json()["items"] if p["id"] == pid)
    part = (await client.get(f"/api/inventory/parts/{pid}", headers=tenant)).json()
    parts = (await client.get("/api/inventory/parts", headers=tenant)).json()
    row = next(p for p in (parts["items"] if isinstance(parts, dict) else parts) if p["id"] == pid)
    assert detail["margin_pct"] == listed["margin_pct"] == part["margin_pct"] == row["margin_pct"] == want


@pytest.mark.asyncio
async def test_service_margin_same_rule(client, tenant):
    s = (await client.post("/api/catalog/services", json={"name": "Free check", "price": 0, "cost_price": 5}, headers=tenant)).json()
    assert s["margin_pct"] is None
    s = (await client.post("/api/catalog/services", json={"name": "Screen fit", "price": 80, "cost_price": 20}, headers=tenant)).json()
    assert s["margin_pct"] == 75.0
