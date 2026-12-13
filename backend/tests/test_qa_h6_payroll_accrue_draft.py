"""QA H6: payroll could not be paid from the web.

The Payroll tab's "Run payroll" only makes drafts (run-all with draft=true), the server refuses to
pay a draft, and nothing could accrue a draft or get rid of one. Now a draft is accrued with
POST /api/payroll/runs/{id}/accrue (closed months only, under the same guards as run-all: the
right to accrue, payroll scope, nobody accrues their own pay, one accrual per period, reviewed time)
or discarded with DELETE /api/payroll/runs/{id} (a draft posts nothing, so nothing is reversed).
"""
import uuid

import pytest

from backend.models import Organisation
from backend.services import reconcile
from backend.services.dates import today_in

pytestmark = pytest.mark.asyncio

PAST = ("2026-06-01", "2026-06-30")


async def _register(client):
    email = f"h6-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Pay Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = (await client.get("/api/auth/me", headers=H)).json()
    return H, me["org_id"], me["id"]


async def _person(client, H, name, wage=1000, role_id=None):
    email = f"p-{uuid.uuid4().hex[:8]}@t.dev"
    body = {"name": name, "email": email, "password": "pw-test-12345", "wage_type": "fixed", "wage_value": wage}
    if role_id:
        body["role_id"] = role_id
    r = await client.post("/api/staff/employees", json=body, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return r.json()["id"], {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _role(client, H, name, template="Manager", **extra):
    r = await client.post("/api/settings/rbac/roles", json={"name": name, "template": template, **extra}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _draft(client, H, eid, period=PAST):
    r = await client.post("/api/payroll/run-all", headers=H, json={
        "period_start": period[0], "period_end": period[1], "employee_ids": [eid], "draft": True})
    assert r.status_code == 201, r.text
    assert r.json()["results"][0]["status"] == "draft", r.text
    return await _run_for(client, H, eid)


async def _runs(client, H):
    return (await client.get("/api/payroll/runs", headers=H)).json()["items"]


async def _run_for(client, H, eid):
    return next(r for r in await _runs(client, H) if r["employee_id"] == eid)["id"]


async def _status(client, H, run_id):
    return next((r["status"] for r in await _runs(client, H) if r["id"] == run_id), None)


async def _balance(client, H, eid):
    return (await client.get(f"/api/payroll/balance/{eid}", headers=H)).json()["balance"]


async def _till(client, H):
    return (await client.post("/api/cash/accounts", json={"name": "Till"}, headers=H)).json()["id"]


async def _clean(db, org):
    db.expire_all()
    assert await reconcile.find_mismatches(db, org_id=org) == []


async def test_draft_is_accrued_then_paid(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Ann", 1000)
    run = await _draft(client, H, eid)
    assert await _balance(client, H, eid) == pytest.approx(0)          # a draft posts nothing
    r = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accrued" and r.json()["gross_total"] == 1000
    assert await _status(client, H, run) == "accrued"
    assert await _balance(client, H, eid) == pytest.approx(1000)
    await _clean(db, org)
    r = await client.post(f"/api/payroll/runs/{run}/pay", json={"account_id": await _till(client, H)}, headers=H)
    assert r.status_code == 200, r.text
    assert await _status(client, H, run) == "paid"
    assert await _balance(client, H, eid) == pytest.approx(0)
    await _clean(db, org)


async def test_current_month_draft_cannot_be_accrued(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Ben")
    today = today_in(Organisation.__table__.c.timezone.default.arg)
    run = await _draft(client, H, eid, (today.replace(day=1).isoformat(), today.isoformat()))
    r = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)
    assert r.status_code == 400 and "month" in r.json()["detail"], r.text
    assert await _status(client, H, run) == "draft"
    assert await _balance(client, H, eid) == pytest.approx(0)
    await _clean(db, org)


async def test_double_accrue_posts_once(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Cat", 1000)
    run = await _draft(client, H, eid)
    key = {**H, "Idempotency-Key": f"acc-{uuid.uuid4().hex}"}
    first = await client.post(f"/api/payroll/runs/{run}/accrue", headers=key)
    again = await client.post(f"/api/payroll/runs/{run}/accrue", headers=key)     # the same click, retried
    assert first.status_code == 200 and again.status_code == 200 and again.json() == first.json()
    second = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)       # a second click
    assert second.status_code == 409, second.text
    assert await _balance(client, H, eid) == pytest.approx(1000)
    await _clean(db, org)


async def test_draft_not_accrued_over_an_existing_accrual(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Dan", 1000)
    run = await _draft(client, H, eid)
    r = await client.post("/api/payroll/calculation/accrue", json={"employee_id": eid, "month": "2026-06"}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)
    assert r.status_code == 409, r.text
    assert await _status(client, H, run) == "draft"
    assert await _balance(client, H, eid) == pytest.approx(1000)
    await _clean(db, org)


async def test_discard_a_draft(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Eve", 1000)
    run = await _draft(client, H, eid)
    r = await client.delete(f"/api/payroll/runs/{run}", headers=H)
    assert r.status_code == 200, r.text
    assert await _status(client, H, run) is None
    assert (await client.delete(f"/api/payroll/runs/{run}", headers=H)).status_code == 404
    # an accrued run carries postings: it is voided, never discarded
    again = await _draft(client, H, eid)
    assert (await client.post(f"/api/payroll/runs/{again}/accrue", headers=H)).status_code == 200
    r = await client.delete(f"/api/payroll/runs/{again}", headers=H)
    assert r.status_code == 409, r.text
    assert await _status(client, H, again) == "accrued"
    assert await _balance(client, H, eid) == pytest.approx(1000)
    await _clean(db, org)


async def test_another_shop_cannot_accrue_or_discard(client, db):
    H, org, _ = await _register(client)
    other, _, _ = await _register(client)
    eid, _ = await _person(client, H, "Fay", 1000)
    run = await _draft(client, H, eid)
    assert (await client.post(f"/api/payroll/runs/{run}/accrue", headers=other)).status_code == 404
    assert (await client.delete(f"/api/payroll/runs/{run}", headers=other)).status_code == 404
    assert await _status(client, H, run) == "draft"
    assert await _balance(client, H, eid) == pytest.approx(0)


async def test_accrue_and_discard_need_the_accrue_right_and_not_your_own_pay(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Gus", 1000)
    no_accrue = await _role(client, H, "Payroll viewer", permissions={"can_accrue_payroll": False})
    _, V = await _person(client, H, "Viewer", role_id=no_accrue)
    run = await _draft(client, H, eid)
    assert (await client.post(f"/api/payroll/runs/{run}/accrue", headers=V)).status_code == 403
    assert (await client.delete(f"/api/payroll/runs/{run}", headers=V)).status_code == 403
    assert await _status(client, H, run) == "draft"
    # a manager can't accrue their own draft (the owner made it for them)
    mgr_role = await _role(client, H, "Payroll mgr")
    mgr, M = await _person(client, H, "Mgr", 500, role_id=mgr_role)
    mine = await _draft(client, H, mgr)
    assert (await client.post(f"/api/payroll/runs/{mine}/accrue", headers=M)).status_code == 403
    assert await _status(client, H, mine) == "draft"
    # the manager can accrue someone else's
    assert (await client.post(f"/api/payroll/runs/{run}/accrue", headers=M)).status_code == 200
    assert await _balance(client, H, mgr) == pytest.approx(0)


# ── review fixes ──────────────────────────────────────────────────────────────
async def test_flagged_time_blocks_accruing_a_draft(client, db):
    from datetime import datetime, timedelta

    from backend.models import TimeEntry
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Hal", 1000)
    run = await _draft(client, H, eid)
    start = datetime.fromisoformat("2026-06-05T09:00:00")
    db.add(TimeEntry(org_id=org, employee_id=eid, started_at=start, ended_at=start + timedelta(hours=12),
                     duration_sec=12 * 3600, cost_rate=20, state="stopped", source="manual", needs_review=True))
    await db.commit()
    r = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "Hal" in detail["message"] and detail["flagged"][0]["date"] == "2026-06-05", detail
    assert await _status(client, H, run) == "draft"
    assert await _balance(client, H, eid) == pytest.approx(0)


async def test_a_bonus_or_penalty_on_the_draft_needs_that_right(client, db):
    H, org, _ = await _register(client)
    eid, _ = await _person(client, H, "Ida", 1000)
    r = await client.post("/api/payroll/run", headers=H, json={
        "employee_id": eid, "period_start": PAST[0], "period_end": PAST[1],
        "base_salary": 1000, "bonus": 50, "penalty": 20, "draft": True})
    assert r.status_code == 201, r.text
    run = r.json()["id"]
    _, NB = await _person(client, H, "No bonus", role_id=await _role(
        client, H, "No bonus", permissions={"can_create_bonuses": False}))
    _, NP = await _person(client, H, "No penalty", role_id=await _role(
        client, H, "No penalty", permissions={"can_create_penalties": False}))
    assert (await client.post(f"/api/payroll/runs/{run}/accrue", headers=NB)).status_code == 403
    assert (await client.post(f"/api/payroll/runs/{run}/accrue", headers=NP)).status_code == 403
    assert await _status(client, H, run) == "draft"
    r = await client.post(f"/api/payroll/runs/{run}/accrue", headers=H)
    assert r.status_code == 200 and r.json()["gross_total"] == 1030, r.text
    assert await _balance(client, H, eid) == pytest.approx(1030)
    await _clean(db, org)


async def test_payroll_scope_limits_accrue_and_discard(client, db):
    H, org, _ = await _register(client)
    inside, _ = await _person(client, H, "Inside", 100)
    outside, _ = await _person(client, H, "Outside", 200)
    _, M = await _person(client, H, "Mgr", role_id=await _role(
        client, H, "Mgr selected", payroll_scope="selected", payroll_employee_ids=[inside]))
    theirs, mine = await _draft(client, H, outside), await _draft(client, H, inside)
    assert (await client.post(f"/api/payroll/runs/{theirs}/accrue", headers=M)).status_code == 403
    assert (await client.delete(f"/api/payroll/runs/{theirs}", headers=M)).status_code == 403
    assert await _status(client, H, theirs) == "draft"
    assert await _balance(client, H, outside) == pytest.approx(0)
    assert (await client.post(f"/api/payroll/runs/{mine}/accrue", headers=M)).status_code == 200
    assert await _balance(client, H, inside) == pytest.approx(100)
