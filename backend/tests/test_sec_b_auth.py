"""Security fix wave PR B (accounts): 2-step and password re-check lockouts, sign out everywhere,
and the Teckli Go payment PIN checked by the server.

Probes (security review 2026-11-14, auth.md), each rebuilt to assert the exploit is BLOCKED:
- M1  the login 2-step cap was checked only after the code: a right code still got in at the cap.
- M2  /api/mfa/disable checked the password with no limit: a stolen session could guess it.

Owner decisions (secfix-RULES 4, owner calls B2/B3): about 5 tries per code with back-off, the lock
is checked before the code, and nothing but a right code resets it; the Go PIN window slides with
the app's 5-minute idle rule.
"""
import time
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from backend.models import AuthSession, Employee, PushSubscription
from backend.services import crypto, mfa, ratelimit

PW = "pw-test-12345"   # the conftest tenant's password


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    monkeypatch.setattr(ratelimit, "_redis", False)
    monkeypatch.setattr(ratelimit, "_aredis", False)
    monkeypatch.setattr(ratelimit, "_aredis_retry_at", 1e18)
    ratelimit._HITS.clear()
    yield
    ratelimit._HITS.clear()


@pytest.fixture
def mails(monkeypatch):
    sent = []

    async def _send(to, subject, body, *a, **k):
        sent.append((to, subject, body))
        return True
    from backend.services import notifications
    monkeypatch.setattr(notifications, "send_direct_email", _send)
    return sent


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _owner(client, db, *, with_mfa=False):
    """A fresh shop; returns (headers, employee row, email, secret-or-None)."""
    email = f"own-{uuid.uuid4().hex[:8]}@secb.test"
    r = await client.post("/api/auth/register", json={
        "org_name": "B Shop", "name": "Owner", "email": email, "password": PW})
    assert r.status_code == 201, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    emp = await db.get(Employee, r.json()["employee_id"])
    secret = None
    if with_mfa:
        secret = mfa.new_secret()
        emp.mfa_enabled, emp.mfa_secret = True, crypto.encrypt(secret)
        await db.commit()
    return h, emp, email, secret


async def _login(client, email, pw=PW, code=None, headers=None):
    data = {"username": email, "password": pw}
    if code is not None:
        data["client_secret"] = code
    return await client.post("/api/auth/token", data=data, headers=headers or {})


async def _fresh(db, emp_id):
    db.expire_all()
    return await db.get(Employee, emp_id)


# ── Probe M1: the 2-step lock is checked before the code ────────────────────────────────────────
@pytest.mark.asyncio
async def test_mfa_lock_is_checked_before_the_code(client, db, monkeypatch, mails):
    _, emp, email, secret = await _owner(client, db, with_mfa=True)
    codes = [(await _login(client, email, code="000000")).status_code for _ in range(7)]
    assert codes == [401] * 5 + [429] * 2
    # A new 30-second step and the RIGHT code: still refused while locked (it used to get in).
    t1 = time.time() + 30
    monkeypatch.setattr(mfa.time, "time", lambda: t1)
    r = await _login(client, email, code=mfa.totp(secret, at=int(t1)))
    assert r.status_code == 429, r.text
    assert "authenticator" in r.json()["detail"] and "recovery code" in r.json()["detail"]
    # The person is told by email once, at the first lock.
    assert len(mails) == 1 and "Someone tried to sign in" in mails[0][1]
    # The lock runs out: the right code works and only that resets the count.
    e = await _fresh(db, emp.id)
    assert e.mfa_fail_count == 5
    e.mfa_locked_until = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    r = await _login(client, email, code=mfa.totp(secret, at=int(t1)))
    assert r.status_code == 200, r.text
    e = await _fresh(db, emp.id)
    assert e.mfa_fail_count == 0 and e.mfa_locked_until is None


@pytest.mark.asyncio
async def test_wrong_code_says_how_many_tries_are_left(client, db):
    _, _, email, _ = await _owner(client, db, with_mfa=True)
    r = await _login(client, email, code="000000")
    assert r.status_code == 401 and r.headers.get("x-mfa-required") == "1"
    assert "4 tries left" in r.json()["detail"]
    # No code at all is the normal first step of a 2-step sign-in: it costs nothing.
    r = await _login(client, email)
    assert r.status_code == 401 and r.headers.get("x-mfa-required") == "1"
    assert "3 tries left" in (await _login(client, email, code="111111")).json()["detail"]


@pytest.mark.asyncio
async def test_mfa_resend_does_not_reset(client, db, monkeypatch):
    """TOTP has no resend; its equivalents (a new code, a new password stage, a step-up) all
    share one count, and only a right code resets it."""
    h, emp, email, secret = await _owner(client, db, with_mfa=True)
    t0 = time.time()
    monkeypatch.setattr(mfa.time, "time", lambda: t0)
    ok = await _login(client, email, code=mfa.totp(secret, at=int(t0)))
    assert ok.status_code == 200
    sh = {"Authorization": f"Bearer {ok.json()['access_token']}"}
    for _ in range(4):
        assert (await _login(client, email, code="000000")).status_code == 401
    t1 = t0 + 30                                   # a new code on the phone
    monkeypatch.setattr(mfa.time, "time", lambda: t1)
    r = await client.post("/api/auth/step-up", headers=sh, json={"code": "000000"})   # the 5th miss
    assert r.status_code in (401, 403, 429), r.text
    r = await _login(client, email, code=mfa.totp(secret, at=int(t1)))
    assert r.status_code == 429, r.text


def test_mfa_backoff_doubles():
    from backend.services.lockout import MFA_TRIES, lock_for
    assert MFA_TRIES == 5
    assert lock_for(4) is None
    assert lock_for(5) == timedelta(minutes=15)
    assert lock_for(10) == timedelta(minutes=30)
    assert lock_for(15) == timedelta(minutes=60)
    assert lock_for(500) == timedelta(hours=24)


# ── Probe M2: re-checking the password is not an unthrottled oracle ──────────────────────────────
@pytest.mark.asyncio
async def test_mfa_disable_password_recheck_locks_and_signs_out(client, db, mails):
    h, emp, _, _ = await _owner(client, db, with_mfa=True)
    db.add(PushSubscription(org_id=emp.org_id, employee_id=emp.id, endpoint="https://fcm.googleapis.com/fcm/send/b1",
                            p256dh="k", auth="a"))
    await db.commit()
    codes = [(await client.post("/api/mfa/disable", headers=h, json={"password": f"guess-{i}"})).status_code
             for i in range(40)]
    assert codes[:5] == [403] * 4 + [429], codes[:6]
    assert set(codes[5:]) == {401}, "signed out everywhere after the 5th wrong password"
    # The right password with the old token gets nowhere, and 2-step stays on.
    assert (await client.post("/api/mfa/disable", headers=h, json={"password": PW})).status_code == 401
    e = await _fresh(db, emp.id)
    assert e.mfa_enabled is True and e.pw_locked_until is not None
    assert (await db.execute(select(PushSubscription).where(PushSubscription.employee_id == emp.id))).first() is None
    assert len([m for m in mails if "password" in m[1].lower() or "password" in m[2].lower()]) == 1


@pytest.mark.asyncio
async def test_password_recheck_says_tries_left(client, db):
    h, emp, _, _ = await _owner(client, db)
    r = await client.post("/api/mfa/disable", headers=h, json={"password": "nope"})
    assert r.status_code == 403 and "4 tries left" in r.json()["detail"]


@pytest.mark.asyncio
async def test_password_recheck_lockout_shared_with_login(client, db, mails):
    h, emp, email, _ = await _owner(client, db)
    for _ in range(3):
        assert (await _login(client, email, pw="wrong-pass")).status_code == 401
    me = emp.id
    r = await client.patch(f"/api/staff/employees/{me}", headers=h,
                           json={"email": f"n-{uuid.uuid4().hex[:6]}@secb.test", "current_password": "x1"})
    assert r.status_code == 403 and "1 try left" in r.json()["detail"], r.text
    r = await client.patch(f"/api/staff/employees/{me}", headers=h,
                           json={"email": f"n-{uuid.uuid4().hex[:6]}@secb.test", "current_password": "x2"})
    assert r.status_code == 429 and r.headers.get("x-signed-out") == "1", r.text
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401
    # Signing in again works (login isn't locked by this), and a success resets the count; the
    # re-check itself waits out the lock.
    ok = await _login(client, email)
    assert ok.status_code == 200, ok.text
    h2 = {"Authorization": f"Bearer {ok.json()['access_token']}"}
    r = await client.post(f"/api/staff/employees/{me}/password", headers=h2,
                          json={"password": "new-pass-123456", "current_password": PW})
    assert r.status_code == 429 and "minutes" in r.json()["detail"]
    e = await _fresh(db, me)
    e.pw_locked_until = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    r = await client.post(f"/api/staff/employees/{me}/password", headers=h2,
                          json={"password": "new-pass-123456", "current_password": PW})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_login_typos_alone_never_sign_anyone_out(client, db):
    h, emp, email, _ = await _owner(client, db)
    for _ in range(6):
        assert (await _login(client, email, pw="wrong-pass")).status_code == 401
    assert (await client.get("/api/auth/me", headers=h)).status_code == 200
    assert (await _login(client, email)).status_code == 200       # and login itself isn't locked
    e = await _fresh(db, emp.id)
    assert e.pw_fail_count == 0 and e.pw_locked_until is None     # a success resets it


@pytest.mark.asyncio
async def test_pin_set_uses_the_shared_password_counter(client, db):
    h, emp, _, _ = await _owner(client, db)
    codes = [(await client.post("/api/auth/pin", headers=h, json={"pin": "2580", "password": "guess"})).status_code
             for _ in range(5)]
    assert codes == [403] * 4 + [429]
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401


# ── L2: sign out everywhere also forgets push subscriptions ───────────────────────────────────────
async def _push(db, emp):
    db.add(PushSubscription(org_id=emp.org_id, employee_id=emp.id,
                            endpoint=f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4().hex}", p256dh="k", auth="a"))
    await db.commit()


async def _subs(db, emp_id):
    db.expire_all()
    return (await db.execute(select(PushSubscription).where(PushSubscription.employee_id == emp_id))).all()


@pytest.mark.asyncio
async def test_logout_all_removes_push_subscriptions(client, db):
    h, emp, _, _ = await _owner(client, db)
    await _push(db, emp)
    assert (await client.post("/api/auth/logout-all-devices", headers=h)).status_code == 200
    assert await _subs(db, emp.id) == []


@pytest.mark.asyncio
async def test_password_reset_removes_push_subscriptions(client, db):
    from backend.services import tokens as _tok
    _, emp, _, _ = await _owner(client, db)
    await _push(db, emp)
    raw = await _tok.issue(db, employee_id=emp.id, kind="reset")
    await db.commit()
    r = await client.post("/api/auth/password/reset", json={"token": raw, "new_password": "brand-new-pw-123"})
    assert r.status_code == 200, r.text
    assert await _subs(db, emp.id) == []


@pytest.mark.asyncio
async def test_staff_password_set_removes_push_subscriptions(client, db):
    h, emp, _, _ = await _owner(client, db)
    await _push(db, emp)
    r = await client.post(f"/api/staff/employees/{emp.id}/password", headers=h,
                          json={"password": "brand-new-pw-123", "current_password": PW})
    assert r.status_code == 200, r.text
    assert await _subs(db, emp.id) == []


@pytest.mark.asyncio
async def test_admin_sign_out_all_removes_push_subscriptions(client, db):
    h, owner, _, _ = await _owner(client, db)
    email = f"t-{uuid.uuid4().hex[:6]}@secb.test"
    r = await client.post("/api/staff/employees", headers=h, json={"name": "Tech", "email": email, "password": PW})
    assert r.status_code == 201, r.text
    tech = await db.get(Employee, r.json()["id"])
    await _push(db, tech)
    r = await client.post(f"/api/staff/employees/{tech.id}/sessions/sign-out-all", headers=h)
    assert r.status_code == 200, r.text
    assert await _subs(db, tech.id) == []


# ── L1 / owner call B3: the Go payment PIN is checked by the server ────────────────────────────────
GO = {"X-Tekly-Client": "go"}


async def _go_owner_with_pin(client, db):
    h, emp, email, _ = await _owner(client, db)
    assert (await client.post("/api/auth/pin", headers=h, json={"pin": "2580", "password": PW})).status_code == 200
    r = await _login(client, email, headers=GO)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}", **GO}, h, emp.id


async def _job(client, h):
    cid = (await client.post("/api/clients", headers=h, json={"name": "Pat Pin", "phone": "5550002222"})).json()["id"]
    return (await client.post("/api/orders", headers=h, json={"client_id": cid, "complaint": "screen"})).json()["id"]


async def _pay(client, h, oid):
    return await client.post(f"/api/orders/{oid}/payment-link", headers=h, json={"amount": 10})


@pytest.mark.asyncio
async def test_payment_needs_server_pin_on_go_session(client, db):
    gh, web, emp_id = await _go_owner_with_pin(client, db)
    oid = await _job(client, web)
    r = await _pay(client, gh, oid)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "pin_required", r.text
    assert "PIN" in r.json()["detail"]["message"]
    assert (await client.post("/api/auth/pin/verify", headers=gh, json={"pin": "2580"})).status_code == 200
    r = await _pay(client, gh, oid)
    assert r.status_code != 403, r.text
    # Idle past the window (no request for 5 minutes): asked again.
    db.expire_all()
    row = (await db.execute(select(AuthSession).where(AuthSession.employee_id == emp_id, AuthSession.client == "go"))).scalar_one()
    row.pin_fresh_until = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    r = await _pay(client, gh, oid)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "pin_required"
    # A web session is unaffected (no PIN screen there).
    assert (await _pay(client, web, oid)).status_code != 403


@pytest.mark.asyncio
async def test_go_pin_window_slides_with_use(client, db):
    from backend.services import stepup
    gh, _, emp_id = await _go_owner_with_pin(client, db)
    assert (await client.post("/api/auth/pin/verify", headers=gh, json={"pin": "2580"})).status_code == 200
    db.expire_all()
    row = (await db.execute(select(AuthSession).where(AuthSession.employee_id == emp_id, AuthSession.client == "go"))).scalar_one()
    # 4 minutes later, a request: the window moves forward to 5 minutes from now.
    rid = row.id
    row.pin_fresh_until = datetime.utcnow() + timedelta(minutes=1)
    await db.commit()
    assert (await client.get("/api/auth/me", headers=gh)).status_code == 200
    db.expire_all()
    row = await db.get(AuthSession, rid)
    assert row.pin_fresh_until > datetime.utcnow() + stepup.PIN_IDLE - timedelta(seconds=5)


@pytest.mark.asyncio
async def test_go_without_a_pin_is_unchanged(client, db):
    h, emp, email, _ = await _owner(client, db)
    r = await _login(client, email, headers=GO)
    gh = {"Authorization": f"Bearer {r.json()['access_token']}", **GO}
    oid = await _job(client, h)
    assert (await _pay(client, gh, oid)).status_code != 403


@pytest.mark.asyncio
async def test_activation_code_cannot_be_replayed_at_sign_in(client, db, monkeypatch):
    """Audit L4: the code that turned 2-step on is spent; the same 30-second code can't then sign in.
    (Why tests that activate and then sign in use the next code.)"""
    h, emp, email, _ = await _owner(client, db)
    t0 = time.time()
    monkeypatch.setattr(mfa.time, "time", lambda: t0)
    secret = (await client.post("/api/mfa/enroll", headers=h)).json()["secret"]
    code = mfa.totp(secret, at=int(t0))
    assert (await client.post("/api/mfa/activate", headers=h, json={"code": code})).status_code == 200
    assert (await _login(client, email, code=code)).status_code == 401
    t1 = t0 + 30
    monkeypatch.setattr(mfa.time, "time", lambda: t1)
    assert (await _login(client, email, code=mfa.totp(secret, at=int(t1)))).status_code == 200
