"""QA low #2: a draft's gross leaves out the manual bonuses and fines (they are added when pay is
confirmed, by design), and nothing said so. The runs list now says what is still to be added to
each draft, so the page can explain the gap."""
import pytest

from backend.tests.test_qa1213_payroll_pay_flow import _bonus, _draft, _last_month, _runs, _shop


@pytest.mark.asyncio
async def test_draft_says_which_bonuses_and_fines_come_at_confirm_pay(client):
    H, emp = await _shop(client)
    ps, pe = _last_month()
    await _draft(client, H, emp, ps, pe, base=1000)
    run = next(r for r in await _runs(client, H) if r["employee_id"] == emp)
    assert run["pending_bonuses"] == 0 and run["pending_fines"] == 0
    await _bonus(client, H, emp, ps, 800)
    await _bonus(client, H, emp, ps, 50, kind="penalty")
    run = next(r for r in await _runs(client, H) if r["employee_id"] == emp)
    assert run["gross_total"] == pytest.approx(1000)            # the maths is unchanged
    assert run["pending_bonuses"] == pytest.approx(800) and run["pending_fines"] == pytest.approx(50)
    r = await client.post(f"/api/payroll/runs/{run['id']}/accrue", headers=H)
    assert r.status_code == 200, r.text
    run = next(r for r in await _runs(client, H) if r["employee_id"] == emp)
    assert run["gross_total"] == pytest.approx(1750)
    assert "pending_bonuses" not in run                          # confirmed: nothing left to add
