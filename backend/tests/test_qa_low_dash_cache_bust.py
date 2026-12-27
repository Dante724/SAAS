"""QA low #5: after money was recorded, Home's totals lagged up to 30 s behind (the shop's cached
dashboard figures). Recording money now drops the shop's cached figures, in-process and in Redis."""
import pytest

from backend.config import settings
from backend.routers import reports
from backend.services import ratelimit
from backend.tests.test_slow_query_and_shared_cache import FakeAsyncRedis


class _Redis(FakeAsyncRedis):
    async def incr(self, k):
        self.store[k] = str(int(self.store.get(k) or 0) + 1).encode()
        return int(self.store[k])


async def _home_money(client, h):
    return (await client.get("/api/reports/company-dashboard", headers=h)).json()["kpis"]["total_money"]


async def _income(client, h, acc, amount):
    r = await client.post("/api/cash/transactions", json={"account_id": acc, "txn_type": "income", "amount": amount},
                          headers=h)
    assert r.status_code == 201, r.text


async def _check(client, tenant):
    acc = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                             headers=tenant)).json()["id"]
    before = await _home_money(client, tenant)
    await _income(client, tenant, acc, 200)
    assert await _home_money(client, tenant) == pytest.approx(before + 200)
    # and the Reports tiles' cache is dropped as well
    await client.get("/api/reports/dashboard", headers=tenant)
    await _income(client, tenant, acc, 50)
    assert await _home_money(client, tenant) == pytest.approx(before + 250)
    # deleting a payment shows at once too
    txn = (await client.get(f"/api/cash/transactions?account_id={acc}", headers=tenant)).json()["items"][0]["id"]
    r = await client.delete(f"/api/cash/transactions/{txn}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _home_money(client, tenant) == pytest.approx(before + 200)


@pytest.mark.asyncio
async def test_home_total_is_fresh_after_income_in_process(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 30)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(ratelimit, "_aredis", None)
    reports._dash_cache.clear()
    await _check(client, tenant)


@pytest.mark.asyncio
async def test_home_total_is_fresh_after_income_with_redis(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", 30)
    monkeypatch.setattr(settings, "REDIS_URL", "redis://fake:6379/0")
    monkeypatch.setattr(ratelimit, "_aredis", _Redis())
    reports._dash_cache.clear()
    await _check(client, tenant)


@pytest.mark.asyncio
async def test_other_shops_cache_is_kept(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(ratelimit, "_aredis", None)
    reports._dash_cache.clear()
    await reports._dash_put("org-a", {"x": 1})
    await reports._dash_put("org-b", {"x": 2}, key=("home", "org-b", ""), redis_key="home:org-b:")
    await reports.bust_dash("org-a")
    assert await reports._dash_get("org-a") is None
    assert await reports._dash_get("org-b", key=("home", "org-b", ""), redis_key="home:org-b:") == {"x": 2}


@pytest.mark.asyncio
async def test_a_read_between_posting_and_commit_doesnt_stay_cached(client, tenant, db, monkeypatch):
    # Review fix: the cache was cleared before the commit, so a dashboard read in that gap stored
    # the old figures again for the whole TTL. It is cleared once more after the commit.
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(ratelimit, "_aredis", None)
    reports._dash_cache.clear()
    from sqlalchemy import select

    from backend.models import Account, Employee
    from backend.routers.cash import post_transaction
    acc = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                             headers=tenant)).json()["id"]
    org_id = (await db.execute(select(Account.org_id).where(Account.id == acc))).scalar_one()
    await post_transaction(db, org_id, acc, "income", 200)
    await reports._dash_put(org_id, {"stale": True})          # a read racing the commit
    await db.commit()
    assert await reports._dash_get(org_id) is None
