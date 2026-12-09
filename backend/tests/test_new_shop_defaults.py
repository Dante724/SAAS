"""F8 (W1-08a): a new shop whose sign-up sent no country started in Indian rupees (₹, INR), so a
US shop saw ₹ in its first minute. A shop with a country gets that country's currency; with no
country and no region it gets the neutral REGION_DEFAULTS["other"] (USD, $), like the model."""
import uuid

import pytest
from sqlalchemy import select

from backend.models import Organisation


async def _register(client, **extra):
    r = await client.post("/api/auth/register", json={
        "org_name": "Defaults Co", "name": "Owner", "email": f"d-{uuid.uuid4().hex[:8]}@t.dev",
        "password": "pw-test-12345", **extra})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return H, r.json()["org_id"]


@pytest.mark.asyncio
async def test_new_org_without_country_is_usd(client):
    H, _ = await _register(client)
    me = (await client.get("/api/auth/me", headers=H)).json()
    assert me["currency_code"] == "USD" and me["currency"] == "$"
    co = (await client.get("/api/staff/company", headers=H)).json()
    assert co["currency_code"] == "USD" and co["currency"] == "$"


@pytest.mark.asyncio
async def test_signup_gb_gives_gbp_pound(client):
    H, _ = await _register(client, country="GB")
    co = (await client.get("/api/staff/company", headers=H)).json()
    assert co["currency_code"] == "GBP" and co["currency"] == "£"


@pytest.mark.asyncio
async def test_signup_india_still_gets_rupees(client):
    H, _ = await _register(client, country="IN")
    co = (await client.get("/api/staff/company", headers=H)).json()
    assert co["currency_code"] == "INR" and co["currency"] == "₹"


@pytest.mark.asyncio
async def test_model_default_is_not_inr(db):
    org = Organisation(name="Bare")
    db.add(org)
    await db.flush()
    assert org.currency_code == "USD" and org.currency == "$"
    await db.rollback()


@pytest.mark.asyncio
async def test_me_derives_symbol_when_blank(client, db):
    H, org_id = await _register(client, country="GB")
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one()
    org.currency = ""
    await db.commit()
    assert (await client.get("/api/auth/me", headers=H)).json()["currency"] == "£"


def test_lookup_never_assumes_inr():
    """A shop with no stored code is not an INR shop: INR must not resolve to its base."""
    from backend.services.currency import _lookup
    org = Organisation(name="Legacy", currency_code=None, currency=None, currencies_json=[])
    assert _lookup(org, "INR") is None


# ── F9 (W1-08b): the timezone default, split out because it moves the shop's day boundaries ──

@pytest.mark.asyncio
async def test_new_org_without_country_is_utc(client):
    H, _ = await _register(client)
    assert (await client.get("/api/staff/company", headers=H)).json()["timezone"] == "UTC"


@pytest.mark.asyncio
async def test_signup_gb_gives_london_time(client):
    H, _ = await _register(client, country="GB")
    assert (await client.get("/api/staff/company", headers=H)).json()["timezone"] == "Europe/London"


@pytest.mark.asyncio
async def test_model_timezone_default_is_utc(db):
    org = Organisation(name="Bare")
    db.add(org)
    await db.flush()
    assert org.timezone == "UTC"
    await db.rollback()
