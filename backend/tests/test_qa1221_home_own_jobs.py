"""QA 21 Dec 2026 (M3): Home counted the whole shop's jobs for a role that sees only its own, and
"by assignee" showed other technicians' workloads. It now counts what that role's job list shows."""
import pytest

from backend.config import settings
from backend.tests.test_sec_e_scope import _job, two_branches  # noqa: F401  (fixture)


def _open_total(d):
    return sum(r["count"] for r in d["status_mix"])


async def _list_total(client, headers):
    r = await client.get("/api/orders", headers=headers)
    assert r.status_code == 200, r.text
    j = r.json()
    return j.get("total", len(j.get("items", [])))


@pytest.mark.parametrize("cache_s", [0, 30])
@pytest.mark.asyncio
async def test_own_jobs_role_counts_only_its_jobs(client, two_branches, monkeypatch, cache_s):
    monkeypatch.setattr(settings, "HOME_DASHBOARD_CACHE_S", cache_s, raising=False)
    s = two_branches
    H, T = s["H"], s["T"]
    # Tina gets one job; Manny already has o1 and gets another
    r = await client.patch(f"/api/orders/{s['o2']}/assign", headers=H, json={"assigned_to_id": s["t_id"]})
    assert r.status_code == 200, r.text
    extra = await _job(client, H, s["c1"], s["l1"])
    r = await client.patch(f"/api/orders/{extra}/assign", headers=H, json={"assigned_to_id": s["m_id"]})
    assert r.status_code == 200, r.text

    # the owner first, so a cached shop-wide answer would be there to leak
    owner = (await client.get("/api/reports/company-dashboard", headers=H)).json()
    mine = (await client.get("/api/reports/company-dashboard", headers=T)).json()

    assert _open_total(mine) == await _list_total(client, T)
    assert _open_total(mine) < _open_total(owner)
    assert mine["today"]["work_orders"] < owner["today"]["work_orders"]
    names = {r["name"] for r in mine["by_assignee"]}
    assert "Manny" not in names
    assert "Manny" in {r["name"] for r in owner["by_assignee"]}

    # and the owner's figures don't pick up Tina's afterwards
    again = (await client.get("/api/reports/company-dashboard", headers=H)).json()
    assert _open_total(again) == _open_total(owner)
