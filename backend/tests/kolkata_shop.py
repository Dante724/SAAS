"""F9: new shops used to start on Asia/Kolkata time; with no country they now start on UTC. Tests
written around Kolkata's +05:30 day boundaries keep that clock by asking for it at sign-up, the
way a real Indian shop gets it (from its country)."""
import uuid

import pytest_asyncio

KOLKATA = "Asia/Kolkata"


async def register(client, **extra):
    """Sign up a shop on Kolkata time: (auth headers, org_id)."""
    r = await client.post("/api/auth/register", json={
        "org_name": "Test Co", "name": "Admin", "email": f"admin-{uuid.uuid4().hex[:8]}@test.dev",
        "password": "pw-test-12345", "timezone": KOLKATA, **extra})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["org_id"]


@pytest_asyncio.fixture
async def tenant(client):
    """The conftest `tenant`, but on Kolkata time (import it into a test module to override)."""
    return (await register(client))[0]
