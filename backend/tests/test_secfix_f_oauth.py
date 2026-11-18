"""Security wave PR F (audit public.md F5): OAuth callbacks are bound to the browser that started them.

The Gmail / Outlook and QuickBooks callbacks trusted the ``state`` alone, so a shop admin could
start "Connect", hand the provider URL (with its valid state) to someone else, and attach that
person's mailbox or QuickBooks company to their own shop. Now the state is a random one-time value
kept server-side (``oauth_states``), bound to the person, their shop, their signed-in session and a
cookie set on the browser that pressed Connect; it lasts 10 minutes and works once.
Redirect URIs are unchanged; the staff screens don't change.
"""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.models import EmailConnection, OAuthState, QboConnection
from main import app

pytestmark = pytest.mark.asyncio

OAUTH_MSG = ("This connection link has expired or was opened in a different browser. "
             "Go back to Settings › Integrations and press Connect again.")


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setattr(settings, "GMAIL_CLIENT_ID", "gid")
    monkeypatch.setattr(settings, "GMAIL_CLIENT_SECRET", "gsecret")
    monkeypatch.setattr(settings, "QBO_CLIENT_ID", "cid")
    monkeypatch.setattr(settings, "QBO_CLIENT_SECRET", "csecret")

    async def exchange(provider, code):
        return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    async def fetch(provider, access):
        return "victim@example.com"

    async def qbo_exchange(code):
        return {"access_token": "qbo-at", "refresh_token": "qbo-rt", "expires_in": 3600}
    monkeypatch.setattr("backend.routers.integrations_email.exchange_code", exchange)
    monkeypatch.setattr("backend.services.email_oauth.fetch_email", fetch)
    monkeypatch.setattr("backend.services.qbo._exchange_code", qbo_exchange)


def _state(url):
    return parse_qs(urlparse(url).query)["state"][0]


async def _email_start(client, tenant):
    r = await client.post("/api/integrations/email/connect", json={"provider": "gmail"}, headers=tenant)
    assert r.status_code == 200, r.text
    return _state(r.json()["authorize_url"])


async def _qbo_start(client, tenant):
    r = await client.get("/api/integrations/qbo/connect", headers=tenant)
    assert r.status_code == 200, r.text
    return _state(r.json()["auth_url"])


def _other_browser():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _email_rows():
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(EmailConnection).execution_options(skip_tenant_filter=True))).scalars().all()


# ── The cross-browser attack ────────────────────────────────────────────────────────────────────
async def test_email_callback_from_another_browser_refused(client, tenant, providers):
    state = await _email_start(client, tenant)
    async with _other_browser() as victim:
        r = await victim.get(f"/api/integrations/email/callback?state={state}&code=victim-code")
    assert r.status_code == 400 and r.json()["detail"] == OAUTH_MSG
    assert not any(c.connected for c in await _email_rows())


async def test_qbo_callback_from_another_browser_refused(client, tenant, providers):
    state = await _qbo_start(client, tenant)
    async with _other_browser() as victim:
        r = await victim.get(f"/api/integrations/qbo/callback?code=ac&realmId=R1&state={state}")
    assert r.status_code == 400 and r.json()["detail"] == OAUTH_MSG
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(QboConnection).execution_options(skip_tenant_filter=True))).scalars().all()
    assert not any(c.connected for c in rows)


# ── The same browser still connects (as today) ─────────────────────────────────────────────────
async def test_email_callback_same_browser_connects(client, tenant, providers):
    state = await _email_start(client, tenant)
    r = await client.get(f"/api/integrations/email/callback?state={state}&code=c")
    assert r.status_code == 200 and r.json()["connected"] is True
    rows = [c for c in await _email_rows() if c.connected]
    assert len(rows) == 1 and rows[0].email_address == "victim@example.com"


async def test_state_single_use(client, tenant, providers):
    state = await _email_start(client, tenant)
    assert (await client.get(f"/api/integrations/email/callback?state={state}&code=c")).status_code == 200
    again = await client.get(f"/api/integrations/email/callback?state={state}&code=c")
    assert again.status_code == 400 and again.json()["detail"] == OAUTH_MSG
    q = await _qbo_start(client, tenant)
    assert (await client.get(f"/api/integrations/qbo/callback?code=ac&realmId=R1&state={q}")).status_code == 200
    assert (await client.get(f"/api/integrations/qbo/callback?code=ac&realmId=R1&state={q}")).status_code == 400


async def test_state_expires_after_10_min(client, tenant, providers):
    state = await _email_start(client, tenant)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(OAuthState).execution_options(skip_tenant_filter=True))).scalars().one()
        row.expires_at = row.expires_at - timedelta(minutes=11)
        await db.commit()
    r = await client.get(f"/api/integrations/email/callback?state={state}&code=c")
    assert r.status_code == 400 and r.json()["detail"] == OAUTH_MSG


async def test_state_stored_hashed_with_the_person_and_session(client, tenant, providers):
    state = await _email_start(client, tenant)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(OAuthState).execution_options(skip_tenant_filter=True))).scalars().one()
    assert row.state_hash != state and len(row.state_hash) == 64
    assert row.provider == "gmail" and row.employee_id and row.session_sid and row.target_id
    assert (row.expires_at - row.created_at) == timedelta(minutes=10)


async def test_state_bound_to_session(client, tenant, providers):
    state = await _email_start(client, tenant)
    assert (await client.post("/api/auth/logout", headers=tenant)).status_code == 204
    r = await client.get(f"/api/integrations/email/callback?state={state}&code=c")
    assert r.status_code == 400 and r.json()["detail"] == OAUTH_MSG


async def test_state_bound_to_an_active_person(client, tenant, providers):
    from backend.models import Employee
    state = await _qbo_start(client, tenant)
    async with AsyncSessionLocal() as db:
        st = (await db.execute(select(OAuthState).execution_options(skip_tenant_filter=True))).scalars().one()
        emp = (await db.execute(select(Employee).where(Employee.id == st.employee_id)
                                .execution_options(skip_tenant_filter=True))).scalar_one()
        emp.active = False
        await db.commit()
    r = await client.get(f"/api/integrations/qbo/callback?code=ac&realmId=R1&state={state}")
    assert r.status_code == 400


async def test_unknown_or_old_style_state_refused(client, tenant, providers):
    r = await client.get("/api/integrations/email/callback?state=abc:def&code=c")
    assert r.status_code == 400
    r = await client.get("/api/integrations/qbo/callback?code=ac&realmId=R1&state=a:b:c")
    assert r.status_code == 400
