"""Build 144ae — Gmail send wiring (send-only since 2026-11-16; inbox reading archived)."""
import pytest

from backend.models import EmailConnection
from backend.services import email_oauth, notifications


async def _org_id(client, tenant):
    return (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]


async def _connected_gmail(db, org_id, address="shop@gmail.com"):
    c = EmailConnection(org_id=org_id, provider="gmail", email_address=address,
                        connected=True, access_token="enc", is_default=True)
    db.add(c)
    await db.commit()
    return c


@pytest.mark.asyncio
async def test_notifications_prefer_connected_gmail(monkeypatch, db, client, tenant):
    org_id = await _org_id(client, tenant)
    await _connected_gmail(db, org_id)

    sent = []

    async def fake_send(conn, *, recipient, subject, body, html=False, **kw):   # kw: message_id (NTF-05)
        sent.append({"to": recipient, "subject": subject})
        return {"status": "sent", "error": None}

    # the connected-account path used by dispatch
    monkeypatch.setattr(email_oauth, "send_via_connection", fake_send)

    # Clear the default rules seeded on org creation (build 144ah): order-create dispatches the
    # legacy template path only when NO rule matched, and a seeded order_created rule would
    # otherwise intercept it — so the connected-Gmail template below would never fire.
    from sqlalchemy import delete as _delete

    from backend.models import NotificationRule
    await db.execute(_delete(NotificationRule).where(NotificationRule.org_id == org_id))
    await db.commit()

    # a client with an email + an "email" notification template on order create
    loc = (await client.get("/api/staff/locations", headers=tenant)).json()["items"][0]["id"]
    cid = (await client.post("/api/clients", json={"name": "Mia", "email": "mia@x.com"}, headers=tenant)).json()["id"]
    await client.post("/api/notifications/templates", json={
        "name": "Welcome", "channel": "email", "trigger_event": "order_created",
        "body_template": "Hi {client_name}, order {order_number} received."}, headers=tenant)
    await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"}, headers=tenant)
    assert sent == []           # audit NTF-02: queued in the outbox, never sent inside the request
    from backend.services import notification_rules as nr
    await nr.run_due(db, org_id=org_id)

    assert sent and sent[0]["to"] == "mia@x.com", "email was not sent through the connected Gmail account"


@pytest.mark.asyncio
async def test_gmail_connect_asks_send_only_no_restricted_read_scope():
    """Owner 2026-11-16: send-only Gmail. gmail.readonly is a Google *restricted* scope
    (yearly paid CASA audit), so Teckli no longer requests it. Inbox reading is archived
    at git tag archive/gmail-inbox-read and can be restored later."""
    scopes = email_oauth.GMAIL_SCOPE.split()
    assert "https://www.googleapis.com/auth/gmail.send" in scopes
    assert not any("gmail.readonly" in s or "gmail.modify" in s or "mail.google.com" in s for s in scopes)
    assert not hasattr(email_oauth, "list_recent")


@pytest.mark.asyncio
async def test_inbox_poll_endpoint_removed(client, tenant):
    r = await client.post("/api/integrations/email/poll", headers=tenant)
    assert r.status_code in (404, 405)
