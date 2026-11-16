"""A6 — Gmail/Outlook email connector endpoints (gated OAuth seam).

PR F (audit public.md F5): the OAuth state is a one-time value bound to the person, session and
browser that pressed Connect (services/oauth_state); the callback refuses it from anywhere else."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import EmailConnection, Employee
from backend.services.audit import record as audit_record
from backend.services.auth import get_current_employee, require_perm
from backend.services.email_oauth import authorize_url, exchange_code, provider_configured
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/integrations/email", tags=["integrations"])


@router.get("/status")
async def email_status(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    rows = (await db.execute(select(EmailConnection).where(
        EmailConnection.org_id == current.org_id))).scalars().all()
    return {"providers": {
        "gmail": {"configured": provider_configured("gmail")},
        "outlook": {"configured": provider_configured("outlook")}},
        "accounts": [{"id": r.id, "provider": r.provider, "email": r.email_address,
                      "sender_name": r.sender_name, "connected": r.connected,
                      "is_default": r.is_default} for r in rows]}


class ConnectIn(BaseModel):
    provider: str            # gmail|outlook
    sender_name: str | None = None


@router.post("/connect")
async def email_connect(
    data: ConnectIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Begin OAuth: returns the provider authorize URL. Gated — 400 if the
    provider's client credentials aren't configured on the server."""
    if data.provider not in ("gmail", "outlook"):
        raise HTTPException(422, "provider must be gmail|outlook")
    if not provider_configured(data.provider):
        raise HTTPException(400, f"{data.provider} OAuth is not configured on this server")
    from backend.services import oauth_state
    conn = EmailConnection(org_id=current.org_id, provider=data.provider,
                           sender_name=data.sender_name, connected=False)
    db.add(conn)
    await db.flush()
    state = await oauth_state.begin(db, request, response, current, data.provider, conn.id)
    await audit_record(db, org_id=current.org_id, actor_id=current.id, action="email_integration.connect_start",
                       entity_type="email_connection", entity_id=conn.id, diff={"provider": data.provider})
    await db.commit()
    return {"authorize_url": authorize_url(data.provider, state)}


@router.get("/callback")
async def email_callback(
    request: Request,
    response: Response,
    state: str = Query(..., max_length=200),
    code: str = Query(..., max_length=2000),
    db: AsyncSession = Depends(get_db),
):
    """OAuth redirect target. Exchanges the code and marks the account connected.
    Unauthenticated by design (the provider's redirect has no Bearer token): the one-time state
    names the person and shop, and only the browser that pressed Connect may use it (PR F)."""
    from backend.services import oauth_state
    st = await oauth_state.consume(db, request, state)
    conn = (await db.execute(select(EmailConnection).where(
        EmailConnection.id == st.target_id, EmailConnection.org_id == st.org_id))).scalar_one_or_none()
    if not conn or conn.provider != st.provider:
        await db.commit()
        raise HTTPException(400, oauth_state.OAUTH_MESSAGE)
    from datetime import timedelta
    from backend.services.crypto import encrypt as _enc
    from backend.services.email_oauth import fetch_email
    tok = await exchange_code(conn.provider, code)
    access = tok.get("access_token")
    conn.access_token = _enc(access)
    if tok.get("refresh_token"):
        conn.refresh_token = _enc(tok["refresh_token"])
    conn.token_expires_at = now_utc() + timedelta(seconds=int(tok.get("expires_in", 3600)))
    # read the account's own address from the provider (best-effort)
    if access and not conn.email_address:
        conn.email_address = await fetch_email(conn.provider, access)
    conn.connected = True
    conn.state_nonce = None
    # first connected account becomes default
    others = (await db.execute(select(EmailConnection).where(
        EmailConnection.org_id == conn.org_id, EmailConnection.connected == True))).scalars().all()  # noqa: E712
    if not any(o.is_default for o in others if o.id != conn.id):
        conn.is_default = True
    # the person who pressed Connect (the state names them)
    await audit_record(db, org_id=conn.org_id, actor_id=st.employee_id, action="email_integration.connected",
                       entity_type="email_connection", entity_id=conn.id, diff={"provider": conn.provider})
    await db.commit()
    oauth_state.clear_cookie(response, st.provider)
    return {"ok": True, "provider": conn.provider, "connected": True}


@router.post("/{conn_id}/default")
async def email_set_default(
    conn_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Make this connected account the default sender for the org."""
    conn = (await db.execute(select(EmailConnection).where(
        EmailConnection.id == conn_id, EmailConnection.org_id == current.org_id))).scalar_one_or_none()
    if not conn:
        raise HTTPException(404, "Connection not found")
    if not conn.connected:
        raise HTTPException(400, "Connect this account before making it the default")
    rows = (await db.execute(select(EmailConnection).where(
        EmailConnection.org_id == current.org_id))).scalars().all()
    for r in rows:
        r.is_default = (r.id == conn_id)
    await audit_record(db, org_id=current.org_id, actor_id=current.id, action="email_integration.default",
                       entity_type="email_connection", entity_id=conn_id)
    await db.commit()
    return {"ok": True, "default_id": conn_id}


@router.delete("/{conn_id}")
async def email_disconnect(
    conn_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    conn = (await db.execute(select(EmailConnection).where(
        EmailConnection.id == conn_id, EmailConnection.org_id == current.org_id))).scalar_one_or_none()
    if not conn:
        raise HTTPException(404, "Connection not found")
    was_default = conn.is_default
    await db.delete(conn)
    await db.flush()
    # if we removed the default, promote another connected account
    if was_default:
        nxt = (await db.execute(select(EmailConnection).where(
            EmailConnection.org_id == current.org_id,
            EmailConnection.connected == True))).scalars().first()  # noqa: E712
        if nxt:
            nxt.is_default = True
    await audit_record(db, org_id=current.org_id, actor_id=current.id, action="email_integration.disconnect",
                       entity_type="email_connection", entity_id=conn_id, diff={"provider": conn.provider})
    await db.commit()
    return {"ok": True}


class TestSendIn(BaseModel):
    to: str
    subject: str = "Tekly test email"
    body: str = "This is a test message sent from your connected account via Tekly."


@router.post("/{conn_id}/test")
async def email_test_send(
    conn_id: str, data: TestSendIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Build 144ae: send a test email through a connected Gmail/Outlook account so
    the shop can confirm outbound works before relying on it for notifications."""
    from backend.services.email_oauth import send_via_connection
    conn = (await db.execute(select(EmailConnection).where(
        EmailConnection.id == conn_id, EmailConnection.org_id == current.org_id))).scalar_one_or_none()
    if not conn:
        raise HTTPException(404, "Email account not found")
    res = await send_via_connection(conn, recipient=data.to, subject=data.subject, body=data.body)
    await db.commit()   # persist any token refresh
    return res


@router.post("/poll")
async def email_poll(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    """Build 144ae: pull recent messages from the org's connected Gmail inbox(es)
    into Chats as email threads (C4: the old /api/inbox store had no screen). Idempotent
    (de-duped by Gmail message id). Intended for a scheduled task. No-op unless a Gmail
    account granted read access."""
    from backend.services import chat_status as cs
    from backend.services.email_oauth import list_recent

    conns = (await db.execute(select(EmailConnection).where(
        EmailConnection.org_id == current.org_id, EmailConnection.provider == "gmail",
        EmailConnection.connected == True))).scalars().all()  # noqa: E712
    ingested = 0
    for conn in conns:
        stored = []
        for m in await list_recent(conn):
            name = (m.get("from_name") or "").split("<")[0].strip().strip('"') or None
            body = (m.get("subject", "") + "\n\n" + m.get("body", "")).strip()
            thread, msg = await cs.ingest_inbound(db, current.org_id, channel="email", handle=m["from"],
                                                  body=body, name=name, external_id=m["message_id"])
            if msg is not None:
                stored.append((thread, body))
                ingested += 1
        await db.commit()   # persist token refresh + threads per connection
        for thread, body in stored:
            await cs.notify_inbound(db, current.org_id, thread, body)
    return {"ingested": ingested}
