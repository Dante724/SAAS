"""Re-check 24 Dec 2026: Home's "needs you" items link to a page; a role that can't open that page
(payroll only and Inquiries, for one) no longer gets the item. The owner still does."""
import uuid

import pytest

from backend.models import Employee, Lead, Role
from backend.services.auth import hash_password

PW = "pw-home-feed-12345"


@pytest.mark.asyncio
async def test_home_feed_drops_items_the_role_cannot_open(client, tenant, db):
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    org = me["org_id"]
    db.add(Lead(org_id=org, name="Walk-in Wanda", status="new"))
    role = Role(org_id=org, name=f"payroll-{uuid.uuid4().hex[:4]}", perms_explicit=True,
                permissions={"can_view_payroll": True, "can_manage_payroll": True})
    db.add(role)
    await db.commit()
    email = f"pay-{uuid.uuid4().hex[:6]}@home.test"
    db.add(Employee(org_id=org, role_id=role.id, name="Pat", email=email,
                    password_hash=hash_password(PW), active=True))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": email, "password": PW})).json()["access_token"]
    P = {"Authorization": f"Bearer {tok}"}

    owner_keys = {i["key"] for i in (await client.get("/api/reports/home-feed", headers=tenant)).json()["items"]}
    assert "inquiries" in owner_keys
    keys = {i["key"] for i in (await client.get("/api/reports/home-feed", headers=P)).json()["items"]}
    assert "inquiries" not in keys
    assert "unpaid" not in keys
