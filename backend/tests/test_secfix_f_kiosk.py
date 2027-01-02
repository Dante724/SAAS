"""Security wave PR F (audit public.md F3): kiosk check-in points and public-triggered texts.

A kiosk point used to skip every per-IP cap, so one IP could check in 30 new numbers every five
minutes (each one a text billed to the shop) and fill the day's queue (probe
``test_kiosk_point_one_ip_many_numbers``).

Owner call F1 (raised when approving #262): an UNPAIRED kiosk keeps working with a ceiling of 30 new
numbers per 10 minutes and 200 per day per IP. The tablet pairs itself the first time staff open the kiosk page while signed in
to Teckli; a paired tablet has today's kiosk behaviour. (F2: no proof-of-work / CAPTCHA now.)
Owner call F3: a shop with a country set texts only numbers from that country; a shop without
one texts as today. Public-triggered texts have a daily budget per shop (200).
"""
import uuid

import pytest
from sqlalchemy import func, select

from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.models import NotificationLog, Organisation
from backend.tests.test_self_checkin import _body, _register, _setup

pytestmark = pytest.mark.asyncio

KIOSK_MSG = ("Lots of check-ins from this tablet just now. Please ask at the counter. "
             "Staff: open this page once while signed in to Teckli to keep it running.")


async def _kiosk(client, h):
    s = await _setup(client, h)
    p = s["point"]
    r = await client.put(f"/api/checkins/points/{p['id']}", json={**p, "kiosk": True}, headers=h)
    assert r.status_code == 200, r.text
    s["point"] = r.json()
    return s


async def _pair(client, s, h):
    r = await client.post(f"/api/public/checkin/{s['token']}/pair", headers=h)
    assert r.status_code == 200, r.text
    return {"X-Kiosk-Device": r.json()["device_secret"]}


def _phones(n, prefix="020"):
    return [f"+1 555 {prefix} {i:04d}" for i in range(n)]


# ── Probe (public.md F3) ───────────────────────────────────────────────────────────────────────
async def test_unpaired_kiosk_one_ip_many_numbers_capped(client, tenant, monkeypatch):
    """PROBE test_kiosk_point_one_ip_many_numbers: new numbers from one IP at an unpaired kiosk used
    to be unlimited (each one a check-in and a text). Owner (approval of #262): 30 per 10 minutes;
    the 31st is refused with a plain message. (The flood guard of 30 tries per 5 minutes is lifted
    here so the ceiling itself is what answers.)"""
    from backend.routers import checkin_public
    monkeypatch.setattr(checkin_public, "MAX_TRIES_PER_IP", 1000)
    s = await _kiosk(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    codes, last = [], None
    for ph in _phones(34):
        last = await client.post(url, json=_body(s, phone=ph))
        codes.append(last.status_code)
    assert codes[:30] == [201] * 30, codes
    assert set(codes[30:]) == {429}, codes
    assert last.json()["detail"] == KIOSK_MSG


async def test_kiosk_ceiling_defaults_follow_the_owner():
    assert settings.KIOSK_UNPAIRED_PHONES_PER_10MIN == 30
    assert settings.KIOSK_UNPAIRED_PHONES_PER_DAY == 200


async def test_paired_kiosk_keeps_todays_behaviour(client, tenant):
    s = await _kiosk(client, tenant)
    dev = await _pair(client, s, tenant)
    url = f"/api/public/checkin/{s['token']}"
    codes = [(await client.post(url, json=_body(s, phone=ph), headers=dev)).status_code for ph in _phones(30)]
    assert codes == [201] * 30


async def test_unpaired_kiosk_daily_ceiling(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "KIOSK_UNPAIRED_PHONES_PER_10MIN", 100)
    monkeypatch.setattr(settings, "KIOSK_UNPAIRED_PHONES_PER_DAY", 4)
    s = await _kiosk(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    codes = [(await client.post(url, json=_body(s, phone=ph))).status_code for ph in _phones(6)]
    assert codes == [201] * 4 + [429] * 2


async def test_unpaired_kiosk_same_number_again_is_not_a_new_number(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "KIOSK_UNPAIRED_PHONES_PER_10MIN", 10)
    s = await _kiosk(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    for ph in _phones(10):
        assert (await client.post(url, json=_body(s, phone=ph))).status_code == 201
    # a number already seen from this tablet is not a new number: the ceiling doesn't count it
    again = await client.post(url, json=_body(s, phone=_phones(1)[0], issue="Also the wipers"))
    assert again.status_code == 201, again.text


async def test_non_kiosk_point_unchanged(client, tenant):
    s = await _setup(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    codes = [(await client.post(url, json=_body(s, phone=ph))).status_code for ph in _phones(6)]
    assert codes == [201] * 5 + [429]


# ── Pairing ────────────────────────────────────────────────────────────────────────────────────
async def test_auto_pair_with_staff_session(client, tenant):
    s = await _kiosk(client, tenant)
    url = f"/api/public/checkin/{s['token']}/pair"
    assert (await client.post(url)).status_code == 401
    other = await _register(client)
    assert (await client.post(url, headers=other)).status_code == 404
    r = await client.post(url, headers=tenant)
    assert r.status_code == 200, r.text
    secret = r.json()["device_secret"]
    assert len(secret) >= 32
    from backend.models import CheckinDevice
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(CheckinDevice).where(CheckinDevice.point_id == s["point"]["id"])
                                 .execution_options(skip_tenant_filter=True))).scalars().all()
    assert len(rows) == 1 and rows[0].via == "session" and rows[0].secret_hash != secret
    assert rows[0].paired_by_id and rows[0].revoked_at is None


async def test_pair_needs_a_kiosk_point(client, tenant):
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}/pair", headers=tenant)
    assert r.status_code == 409


async def test_device_secret_bound_to_point(client, tenant, monkeypatch):
    monkeypatch.setattr(settings, "KIOSK_UNPAIRED_PHONES_PER_10MIN", 10)
    a = await _kiosk(client, tenant)
    dev = await _pair(client, a, tenant)
    other = await _register(client)
    b = await _kiosk(client, other)
    url = f"/api/public/checkin/{b['token']}"
    codes = [(await client.post(url, json=_body(b, phone=ph), headers=dev)).status_code for ph in _phones(12)]
    assert codes == [201] * 10 + [429] * 2     # a secret from point A counts as unpaired at B


async def test_rotate_point_revokes_devices(client, tenant):
    s = await _kiosk(client, tenant)
    dev = await _pair(client, s, tenant)
    r = await client.post(f"/api/checkins/points/{s['point']['id']}/rotate", headers=tenant)
    assert r.status_code == 200
    from backend.models import CheckinDevice
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(CheckinDevice).execution_options(skip_tenant_filter=True).where(
            CheckinDevice.secret_hash.is_not(None), CheckinDevice.point_id == s["point"]["id"]))).scalar_one()
    assert row.revoked_at is not None
    assert dev


async def test_kiosk_flag_off_revokes_devices(client, tenant):
    s = await _kiosk(client, tenant)
    await _pair(client, s, tenant)
    p = s["point"]
    r = await client.put(f"/api/checkins/points/{p['id']}", json={**p, "kiosk": False}, headers=tenant)
    assert r.status_code == 200
    from backend.models import CheckinDevice
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(CheckinDevice).execution_options(skip_tenant_filter=True).where(
            CheckinDevice.point_id == p["id"]))).scalar_one()
    assert row.revoked_at is not None


async def test_page_says_whether_the_device_is_paired(client, tenant):
    s = await _kiosk(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    assert (await client.get(url)).json()["point"]["paired"] is False
    dev = await _pair(client, s, tenant)
    assert (await client.get(url, headers=dev)).json()["point"]["paired"] is True


# ── Public texts: budget and country (owner call F3) ───────────────────────────────────────────
class _FakeSms:
    sent: list = []

    async def send(self, recipient, subject, body):
        _FakeSms.sent.append(recipient)
        return {"status": "sent"}


@pytest.fixture
def texting(monkeypatch):
    from backend.services import notifications, org_creds
    _FakeSms.sent = []

    async def creds(db, org_id, kind, **kw):
        return {"account_sid": "AC1", "auth_token": "t", "from_number": "+15550000000"}
    monkeypatch.setattr(org_creds, "effective", creds)
    monkeypatch.setattr(notifications, "_adapter_for", lambda channel, c: _FakeSms())
    return _FakeSms


async def _set_country(h, client, org_country=None):
    me = (await client.get("/api/auth/me", headers=h)).json()
    async with AsyncSessionLocal() as db:
        org = await db.get(Organisation, me["org_id"])
        org.country = org_country
        await db.commit()
    return me["org_id"]


async def test_public_sms_budget_per_shop(client, tenant, texting, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_SMS_DAILY_CAP", 3)
    s = await _kiosk(client, tenant)
    dev = await _pair(client, s, tenant)
    url = f"/api/public/checkin/{s['token']}"
    out = [await client.post(url, json=_body(s, phone=ph), headers=dev) for ph in _phones(5)]
    assert [r.status_code for r in out] == [201] * 5
    assert [r.json()["texted"] for r in out] == [True, True, True, False, False]
    async with AsyncSessionLocal() as db:
        skipped = (await db.execute(select(NotificationLog).where(
            NotificationLog.status == "skipped", NotificationLog.trigger_event == "checkin_created")
            .execution_options(skip_tenant_filter=True))).scalars().all()
    assert len(skipped) == 2 and {r.error for r in skipped} == {"daily public text budget"}


async def test_sms_only_to_shop_country(client, tenant, texting):
    await _set_country(tenant, client, org_country="GB")
    s = await _setup(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    us = await client.post(url, json=_body(s, phone="+1 555 030 0001"))
    assert us.status_code == 201 and us.json()["texted"] is False
    gb = await client.post(url, json=_body(s, phone="+44 7700 900123"))
    assert gb.status_code == 201 and gb.json()["texted"] is True
    local = await client.post(url, json=_body(s, phone="07700 900124"))
    assert local.status_code == 201 and local.json()["texted"] is True
    async with AsyncSessionLocal() as db:
        n = (await db.execute(select(func.count()).select_from(NotificationLog).where(
            NotificationLog.error == "not the shop's country").execution_options(skip_tenant_filter=True))).scalar()
    assert n == 1


async def test_no_country_set_texts_any_number(client, tenant, texting):
    await _set_country(tenant, client)
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s, phone="+44 7700 900125"))
    assert r.status_code == 201 and r.json()["texted"] is True


async def test_suspended_shop_sends_no_sms(client, tenant, texting, db):
    from backend.models import Checkin
    from backend.services import checkin as svc
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s))
    assert r.json()["texted"] is True
    me = (await client.get("/api/auth/me", headers=tenant)).json()
    org = await db.get(Organisation, me["org_id"])
    org.admin_status = "suspended"
    await db.commit()
    c = (await db.execute(select(Checkin).where(Checkin.org_id == me["org_id"])
                          .execution_options(skip_tenant_filter=True))).scalars().first()
    assert await svc.text_customer(db, c, "+1 555 014 2290", "hi", "checkin_called") == "skipped"


def test_in_shop_country():
    from backend.services.phones import in_shop_country
    assert in_shop_country("+44 7700 900123", None) is True
    assert in_shop_country("+44 7700 900123", "GB") is True
    assert in_shop_country("07700 900123", "GB") is True
    assert in_shop_country("+1 555 030 0001", "GB") is False
    assert in_shop_country("+1 555 030 0001", "CA") is True
    assert in_shop_country("+1 555 030 0001", "XX") is True    # unknown country: as today
    assert in_shop_country("0044 7700 900123", "GB") is True
    assert in_shop_country(str(uuid.uuid4().int)[:3], "GB") is False
