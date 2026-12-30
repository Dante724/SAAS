"""A Stripe-billed shop whose renewal failed (sub_status past_due / unpaid).

services/billing.state promises a past_due shop full access for PAST_DUE_GRACE_DAYS (14) from
past_due_since, then read-only: every record readable and exportable, the owner able to pay. The
lapse rule (services/org_live, sub_end + SUB_LAPSE_GRACE_DAYS) used to lock such a shop out
entirely from day 8. Now, for these shops:

- past_due inside its 14 days: live (background jobs, public pages) and fully usable;
- after that, or unpaid: not live (nothing sent, no new public bookings), but staff may still
  sign in read-only; public-API keys stay refused, as they were for a lapsed shop.

Admin suspension, custom-billed shops, trials and every other status keep the lapse rule.
"""
import uuid
from datetime import date, timedelta
from itertools import product
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import Organisation
from backend.services import billing, org_live
from backend.services.auth import assert_org_active
from backend.services.dates import platform_today

pytestmark = pytest.mark.asyncio

TODAY = date(2026, 11, 14)
GRACE = billing.PAST_DUE_GRACE_DAYS


def _org(status="past_due", since_days=None, end_days=None, mode="stripe", admin="active", active=True):
    return SimpleNamespace(
        sub_status=status, billing_mode=mode, admin_status=admin, active=active, suspend_message=None,
        past_due_since=None if since_days is None else TODAY - timedelta(days=since_days),
        sub_end=None if end_days is None else TODAY - timedelta(days=end_days),
        plan="shop", trial_ends_at=None, billing_period_end=None)


# ── The rule, on a loaded shop ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("day", [0, 1, 7, 8, 10, GRACE])
async def test_past_due_inside_its_grace_is_live_even_with_the_term_lapsed(day):
    org = _org(since_days=day, end_days=day)          # the renewal failed on the term's last day
    assert billing.state(org, TODAY).read_only is False
    assert org_live.off_reason(org, TODAY) is None
    assert org_live.org_is_live(org, TODAY) is True
    assert_org_active(org, TODAY)                                   # API keys: open
    assert_org_active(org, TODAY, read_only_ok=True)                # staff: open


@pytest.mark.parametrize("org", [
    _org(since_days=GRACE + 1, end_days=GRACE + 1),
    _org(since_days=90, end_days=90),
    _org(status="unpaid", end_days=30),
    _org(status="unpaid", end_days=-10),          # term still running
    _org(status="unpaid"),                        # no term end recorded
    _org(since_days=GRACE + 1, end_days=-5),
], ids=["past_due_d15", "past_due_d90", "unpaid", "unpaid_term_running", "unpaid_no_term",
        "past_due_d15_term_running"])
async def test_after_grace_or_unpaid_it_is_held_read_only(org):
    assert billing.state(org, TODAY).read_only is True
    assert org_live.off_reason(org, TODAY) == "unpaid"
    assert org_live.org_is_live(org, TODAY) is False
    assert org_live.may_sign_in(org, TODAY) is True
    assert_org_active(org, TODAY, read_only_ok=True)                # staff sign in, read-only
    with pytest.raises(HTTPException) as e:                         # API keys: refused, as before
        assert_org_active(org, TODAY)
    assert e.value.status_code == 403


@pytest.mark.parametrize("org,reason", [
    (_org(since_days=3, end_days=3, admin="suspended"), "suspended"),          # always fully locked
    (_org(status="unpaid", admin="suspended"), "suspended"),
    (_org(since_days=3, end_days=8, mode="custom"), "lapsed"),                 # custom: lapse rule
    (_org(status="unpaid", end_days=8, mode="custom"), "lapsed"),
    (_org(status="unpaid", end_days=3, mode="custom"), None),
    (_org(status="trial", end_days=8), "lapsed"),
    (_org(status="active", end_days=8), "lapsed"),
    (_org(status="churned", end_days=8), "lapsed"),
    (_org(status="churned", end_days=3), None),
    (_org(since_days=None, end_days=8), "lapsed"),     # past_due with no start date: lapse rule
    (_org(since_days=None, end_days=3), None),
], ids=["susp_grace", "susp_unpaid", "custom_past_due", "custom_unpaid_lapsed", "custom_unpaid_in_grace",
        "trial", "active", "churned", "churned_grace", "no_since_lapsed", "no_since_grace"])
async def test_everything_else_keeps_its_rule(org, reason):
    assert org_live.off_reason(org, TODAY) == reason
    if reason in ("suspended", "lapsed"):
        assert org_live.may_sign_in(org, TODAY) is False
        with pytest.raises(HTTPException):
            assert_org_active(org, TODAY, read_only_ok=True)


async def test_the_owner_banner_follows_billing_not_the_term_date():
    """lapse_info drives the "renew by <date>" banner; for these shops the billing banner (failed
    payment, then read-only) is the right one, so lapse_info stays quiet."""
    for org in (_org(since_days=10, end_days=10), _org(since_days=20, end_days=20), _org(status="unpaid", end_days=30)):
        assert org_live.lapse_info(org, TODAY) == {"lapsed": False, "sub_end": org.sub_end.isoformat(),
                                                   "grace_ends_at": None}
    custom = _org(since_days=3, end_days=3, mode="custom")
    assert org_live.lapse_info(custom, TODAY)["lapsed"] is True


# ── The same rule in SQL ─────────────────────────────────────────────────────────────────────────
async def test_sql_clause_agrees_with_the_python_rule(db):
    today = platform_today()
    orgs = []
    for status, mode, since, end, admin, active in product(
            ("past_due", "unpaid", "active", "trial", "churned", None),
            ("stripe", "custom", None, "other"),
            (None, 0, GRACE, GRACE + 1),
            (None, -3, 0, 7, 8, 40),
            ("active", "suspended"),
            (True, False)):
        if admin == "suspended" and (end not in (None, 8) or since not in (None, GRACE + 1)):
            continue                                  # keep the matrix small; suspension is one check
        orgs.append(Organisation(
            name=f"PD {len(orgs)}", sub_status=status, billing_mode=mode, admin_status=admin, active=active,
            past_due_since=None if since is None else today - timedelta(days=since),
            sub_end=None if end is None else today - timedelta(days=end)))
    db.add_all(orgs)
    await db.commit()
    ids = [o.id for o in orgs]
    live = set((await db.execute(select(Organisation.id).where(
        Organisation.id.in_(ids), org_live.live_org_clause()))).scalars().all())
    wrong = [(o.sub_status, o.billing_mode, o.past_due_since, o.sub_end, o.admin_status, o.active)
             for o in orgs if (o.id in live) is not org_live.org_is_live(o)]
    assert wrong == []
    assert any(o.id in live and o.sub_end < today - timedelta(days=7) for o in orgs if o.sub_end)


# ── End to end ───────────────────────────────────────────────────────────────────────────────────
async def _register(client):
    email = f"pd-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Dunning Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return email, h, r.json()["org_id"]


async def _set(db, org_id, **fields):
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id)
                            .execution_options(populate_existing=True))).scalar_one()
    for k, v in fields.items():
        setattr(org, k, v)
    await db.commit()


async def _login(client, email):
    return await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})


async def _api_key(client, h):
    r = await client.post("/api/api-keys", json={"name": "k", "scopes": ["read", "write"],
                                                 "password": "pw-test-12345"}, headers=h)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['key']}"}


async def _past_due(db, org_id, days):
    day = platform_today() - timedelta(days=days)
    await _set(db, org_id, sub_status="past_due", billing_mode="stripe", plan="pro",
               stripe_subscription_id="sub_pd", stripe_customer_id=f"cus_{org_id[:8]}",
               past_due_since=day, sub_end=day)


@pytest.mark.parametrize("days", [8, GRACE])
async def test_past_due_day_8_to_14_has_normal_service(client, db, days):
    email, h, org_id = await _register(client)
    key = await _api_key(client, h)
    await _past_due(db, org_id, days)

    me = await client.get("/api/auth/me", headers=h)
    assert me.status_code == 200
    assert me.json()["billing"]["read_only"] is False and me.json()["subscription"]["lapsed"] is False
    assert (await _login(client, email)).status_code == 200
    assert (await client.post("/api/auth/refresh", headers=h)).status_code != 403
    assert (await client.post("/api/clients", json={"name": "Open"}, headers=h)).status_code == 201
    assert (await client.get("/api/v1/contacts", headers=key)).status_code == 200
    assert (await client.get(f"/api/public/appointment/{org_id}")).status_code == 200
    assert await org_live.org_id_is_live(db, org_id) is True


@pytest.mark.parametrize("hold", ["past_due_d15", "unpaid"])
async def test_after_grace_staff_sign_in_read_and_export_but_cannot_change(client, db, hold):
    email, h, org_id = await _register(client)
    made = (await client.post("/api/clients", json={"name": "Before"}, headers=h)).json()
    key = await _api_key(client, h)
    if hold == "unpaid":
        await _past_due(db, org_id, 30)
        await _set(db, org_id, sub_status="unpaid", past_due_since=None)
    else:
        await _past_due(db, org_id, GRACE + 1)

    me = await client.get("/api/auth/me", headers=h)
    assert me.status_code == 200, me.text
    assert me.json()["billing"]["read_only"] is True
    assert me.json()["subscription"]["lapsed"] is False        # the billing banner, not "renew by"
    login = await _login(client, email)
    assert login.status_code == 200, login.text
    h2 = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await client.post("/api/auth/refresh", headers=h2)).status_code == 200

    for path in ("/api/clients", f"/api/clients/{made['id']}", "/api/clients/export/csv",
                 "/api/catalog/products/export", "/api/billing"):
        assert (await client.get(path, headers=h2)).status_code == 200, path
    w = await client.post("/api/clients", json={"name": "After"}, headers=h2)
    assert w.status_code == 402 and w.headers.get("X-Billing-Read-Only") == "1"
    assert (await client.put(f"/api/clients/{made['id']}", json={"name": "x"}, headers=h2)).status_code == 402
    assert (await client.delete(f"/api/clients/{made['id']}", headers=h2)).status_code == 402

    # Public-API keys: refused outright, as a lapsed shop's were (no more access than before).
    assert (await client.get("/api/v1/contacts", headers=key)).status_code == 403
    assert (await client.post("/api/v1/contacts", json={"name": "K"}, headers=key)).status_code == 403
    # Not live: no new public bookings, no background sending.
    assert (await client.get(f"/api/public/appointment/{org_id}")).status_code == 403
    assert await org_live.org_id_is_live(db, org_id) is False


async def test_paying_reopens_everything(client, db):
    _email, h, org_id = await _register(client)
    await _past_due(db, org_id, GRACE + 3)
    assert (await client.post("/api/clients", json={"name": "No"}, headers=h)).status_code == 402
    await _set(db, org_id, sub_status="active", past_due_since=None,
               sub_end=platform_today() + timedelta(days=30))
    assert (await client.post("/api/clients", json={"name": "Yes"}, headers=h)).status_code == 201
    assert await org_live.org_id_is_live(db, org_id) is True


async def test_suspension_still_locks_a_past_due_shop_out(client, db):
    email, h, org_id = await _register(client)
    await _past_due(db, org_id, 3)
    await _set(db, org_id, admin_status="suspended")
    assert (await client.get("/api/auth/me", headers=h)).status_code == 403
    assert (await _login(client, email)).status_code == 403
    assert await org_live.org_id_is_live(db, org_id) is False
