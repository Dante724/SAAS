"""P3-07: the source is captured with nobody typing it.

- booking links and web forms: utm tags, mapped to the shop's own lists;
- calls to one of the shop's tracking numbers;
- four optional buttons on the self check-in (no extra step), no source when none is tapped;
- "medium" stays hidden unless the shop turns it on; the settings need "Manage settings";
- migration mk02 (appointments), safe downgrade.
"""
import sqlite3
import uuid
from datetime import timedelta

from sqlalchemy import select

from backend.models import Appointment, Client, Lead, Order, Organisation
from backend.services import marketing_source as mk
from backend.services.dates import now_utc
from backend.tests.test_opd_telephony import (  # noqa: F401 — fake_twilio is a fixture
    NUMBER,
    connect,
    enable_contacts,
    fake_twilio,
    inbound,
    limited,
    org_of,
    post_signed,
)
from backend.tests.test_self_checkin import _body, _setup
from backend.tests.test_tk01_migration import _alembic
from backend.tests.test_tk02_migration import _insert

WK = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


async def _org(db):
    return (await db.execute(select(Organisation))).scalars().first()


async def _fresh(db, model, rid):
    db.expire_all()
    return (await db.execute(select(model).where(model.id == rid))).scalar_one()


async def _seed_lists(client, h):
    await client.get("/api/directories", headers=h)          # the shop's lists exist from first use


async def _campaigns(client, h, *values):
    await _seed_lists(client, h)
    did = (await client.get("/api/directories/by-key/campaign/items", headers=h)).json()["directory_id"]
    for v in values:
        r = await client.post(f"/api/directories/{did}/items", json={"value": v}, headers=h)
        assert r.status_code in (200, 201), r.text


# ── utm mapping ──────────────────────────────────────────────────────────────
async def test_utm_tags_map_to_the_shops_own_list(client, tenant, db):
    await _campaigns(client, tenant, "Spring")
    org = await _org(db)
    assert (await mk.from_utm(db, org.id, "google", None, "CPC"))["source"] == "Google search"
    got = await mk.from_utm(db, org.id, "gmb", "spring", "cpc")
    assert got == {"source": "Google Maps", "campaign": "Spring", "medium": "cpc"}
    assert (await mk.from_utm(db, org.id, "YELP"))["source"] == "Yelp"
    # a source nobody set up is "Other": a link anyone can type must not decide what sticks
    assert (await mk.from_utm(db, org.id, "nextdoor"))["source"] == "Other"
    assert (await mk.from_utm(db, org.id, "Free\u202emoney\x00"))["source"] == "Other"
    assert (await mk.from_utm(db, org.id, None, "spring"))["source"] is None        # no source, nothing


async def test_a_campaign_the_shop_has_not_set_up_is_dropped(client, tenant, db):
    await _campaigns(client, tenant, "Spring")
    org = await _org(db)
    got = await mk.from_utm(db, org.id, "google", "Free iPhones!!", "cpc")
    assert got == {"source": "Google search", "campaign": None, "medium": "cpc"}


async def test_control_characters_never_reach_a_stored_value(client, tenant, db):
    await _campaigns(client, tenant, "Spring promo")
    org = await _org(db)
    got = await mk.from_utm(db, org.id, "goo\x00gle", "Spring\u202e\n promo", "c\tpc")
    assert got == {"source": "Google search", "campaign": "Spring promo", "medium": "cpc"}


async def test_a_campaign_on_the_shops_list_is_spelled_its_way(client, tenant, db):
    await _seed_lists(client, tenant)
    did = (await client.get("/api/directories/by-key/campaign/items", headers=tenant)).json()["directory_id"]
    await client.post(f"/api/directories/{did}/items", json={"value": "Spring Promo"}, headers=tenant)
    org = await _org(db)
    assert (await mk.from_utm(db, org.id, "fb", "spring_promo"))["campaign"] == "Spring Promo"


# ── booking links and web forms ──────────────────────────────────────────────
async def _booking_setup(client, h):
    slug = (await client.get("/api/staff/public-pages", headers=h)).json()["slug"]
    loc = (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]
    wh = {k: {"open": "09:00", "close": "18:00"} for k in WK}
    await client.put(f"/api/staff/locations/{loc}", json={"name": "Main", "working_hours": wh}, headers=h)
    return slug


async def _book(client, slug, **kw):
    day = (now_utc().date() + timedelta(days=7)).isoformat()
    r = await client.post(f"/api/public/appointment/{slug}", json={
        "name": "Bea", "phone": kw.pop("phone", f"+1555{uuid.uuid4().int % 10**7:07d}"), "date": day,
        "time": kw.pop("time", "10:00"), **kw})
    assert r.status_code == 201, r.text
    return r.json()["appointment_id"]


async def test_a_booking_link_with_tags_flows_to_the_new_client_and_job(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    await _campaigns(client, tenant, "Spring")
    aid = await _book(client, slug, utm_source="google", utm_campaign="Spring", utm_medium="cpc")
    appt = await _fresh(db, Appointment, aid)
    assert (appt.source, appt.campaign, appt.medium) == ("Google search", "Spring", "cpc")
    r = await client.post(f"/api/appointments/{aid}/to-order", headers=tenant)
    assert r.status_code == 201, r.text
    c = await _fresh(db, Client, r.json()["client_id"])
    assert (c.source, c.campaign) == ("Google search", "Spring")
    o = await _fresh(db, Order, r.json()["order_id"])
    assert (o.source, o.campaign, o.medium) == ("Google search", "Spring", "cpc")


async def test_a_known_customer_keeps_their_source_but_the_job_gets_the_links(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "Bea", "phone": "+15550123456", "source": "Referral"},
                             headers=tenant)).json()["id"]
    aid = await _book(client, slug, phone="+15550123456", utm_source="facebook")
    assert (await _fresh(db, Client, cid)).source == "Referral"
    assert (await _fresh(db, Appointment, aid)).source == "Facebook"
    r = await client.post(f"/api/appointments/{aid}/to-order", headers=tenant)
    assert r.status_code == 201, r.text
    assert (await _fresh(db, Client, cid)).source == "Referral"
    assert (await _fresh(db, Order, r.json()["order_id"])).source == "Facebook"


async def test_a_public_booking_never_writes_to_a_client_matched_by_phone(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    await _campaigns(client, tenant, "Spring")
    cid = (await client.post("/api/clients", json={"name": "Bea", "phone": "+15550123457"}, headers=tenant)).json()["id"]
    aid = await _book(client, slug, phone="+15550123457", utm_source="facebook", utm_campaign="Spring")
    c = await _fresh(db, Client, cid)
    assert (c.source, c.campaign) == (None, None)              # only the booking has it...
    r = await client.post(f"/api/appointments/{aid}/to-order", headers=tenant)
    assert r.status_code == 201, r.text
    c = await _fresh(db, Client, cid)
    assert (c.source, c.campaign) == ("Facebook", "Spring")    # ...until staff convert it


async def test_a_booking_link_with_an_unknown_campaign_keeps_only_the_source(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    await _campaigns(client, tenant, "Spring")
    aid = await _book(client, slug, utm_source="google", utm_campaign="totally-made-up")
    appt = await _fresh(db, Appointment, aid)
    assert (appt.source, appt.campaign) == ("Google search", None)


async def test_a_booking_with_no_tags_changes_nothing(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    aid = await _book(client, slug)
    assert (await _fresh(db, Appointment, aid)).source is None


async def test_the_web_request_form_records_its_tags_or_website(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    await _campaigns(client, tenant, "Reel")
    r = await client.post(f"/api/public/appointment/{slug}/request", json={
        "name": "Ann", "phone": "+15550001111", "utm_source": "instagram", "utm_campaign": "Reel"})
    assert r.status_code == 201, r.text
    lead = await _fresh(db, Lead, r.json()["lead_id"])
    assert (lead.source, lead.marketing_source, lead.campaign) == ("web", "Instagram", "Reel")
    r = await client.post(f"/api/public/appointment/{slug}/request", json={"name": "Bo", "phone": "+15550002222"})
    assert (await _fresh(db, Lead, r.json()["lead_id"])).marketing_source == "Website"


# ── calls ────────────────────────────────────────────────────────────────────
async def _track(client, h, number=NUMBER, source="Google Maps", campaign="Listing"):
    r = await client.put("/api/marketing/settings", headers=h, json={
        "tracking_numbers": [{"number": number, "source": source, "campaign": campaign}]})
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_call_to_a_tracking_number_gives_the_new_contact_its_source(client, tenant, fake_twilio, db):
    await connect(client, tenant, forward="+14155550123")
    await enable_contacts(client, tenant)
    await _track(client, tenant)
    org = await org_of(client, tenant)
    r = await post_signed(client, f"/api/comms/twilio/voice?org_id={org}", inbound(to=NUMBER))
    assert r.status_code == 200
    c = (await db.execute(select(Client).where(Client.org_id == org))).scalar_one()
    assert (c.source, c.campaign, c.medium) == ("Google Maps", "Listing", "phone")


async def test_a_tracked_call_never_overwrites_a_known_callers_source(client, tenant, fake_twilio, db):
    await connect(client, tenant, forward="+14155550123")
    await enable_contacts(client, tenant)
    await _track(client, tenant)
    cid = (await client.post("/api/clients", json={"name": "Known", "phone": "+14155550100", "source": "Yelp"},
                             headers=tenant)).json()["id"]
    org = await org_of(client, tenant)
    await post_signed(client, f"/api/comms/twilio/voice?org_id={org}", inbound(to=NUMBER))
    assert (await _fresh(db, Client, cid)).source == "Yelp"


async def test_a_missed_call_to_a_tracking_number_opens_an_inquiry_with_its_source(client, tenant, fake_twilio, db):
    await connect(client, tenant)                      # no forwarding number: missed from the start
    await _track(client, tenant, source="Yelp", campaign=None)
    org = await org_of(client, tenant)
    await post_signed(client, f"/api/comms/twilio/voice?org_id={org}", inbound(to=NUMBER))
    lead = (await db.execute(select(Lead).where(Lead.org_id == org))).scalar_one()
    assert (lead.source, lead.marketing_source) == ("phone", "Yelp")


async def test_a_call_to_an_untracked_number_records_no_source(client, tenant, fake_twilio, db):
    await connect(client, tenant)
    await _track(client, tenant, number="+15559990000")
    org = await org_of(client, tenant)
    await post_signed(client, f"/api/comms/twilio/voice?org_id={org}", inbound(to=NUMBER))
    lead = (await db.execute(select(Lead).where(Lead.org_id == org))).scalar_one()
    assert lead.marketing_source is None


# ── the kiosk ────────────────────────────────────────────────────────────────
async def test_the_check_in_page_offers_four_buttons_from_the_shops_list(client, tenant):
    await _seed_lists(client, tenant)
    s = await _setup(client, tenant)
    opts = (await client.get(f"/api/public/checkin/{s['token']}")).json()["heard_options"]
    assert opts == ["Google search", "Google Maps", "Yelp", "Facebook"]     # not Walk-in: they're here


async def test_a_tapped_button_is_the_inquirys_source_otherwise_none(client, tenant, db):
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s, heard_from="Yelp"))
    assert r.status_code == 201, r.text
    assert (await db.execute(select(Lead.marketing_source).where(Lead.phone == "+1 555 014 2290"))).scalar_one() == "Yelp"
    r = await client.post(f"/api/public/checkin/{s['token']}",
                          json=_body(s, name="Al Ng", phone="+1 555 014 3300", issue="Grinding"))
    assert r.status_code == 201, r.text
    # being at the counter is the channel, not a source: a real one can still be recorded later
    lead = (await db.execute(select(Lead).where(Lead.phone == "+1 555 014 3300"))).scalar_one()
    assert (lead.source, lead.marketing_source) == ("walk_in", None)


async def test_a_button_tapped_when_updating_a_check_in_reaches_its_inquiry(client, tenant, db):
    s = await _setup(client, tenant)
    url = f"/api/public/checkin/{s['token']}"
    a = (await client.post(url, json=_body(s))).json()
    r = await client.post(url, json=_body(s, issue="Also the handbrake", status_token=a["status_token"],
                                          heard_from="Google Maps"))
    assert r.status_code == 201 and r.json()["updated"] is True, r.text
    assert (await db.execute(select(Lead.marketing_source))).scalar_one() == "Google Maps"


async def test_a_value_that_is_not_one_of_the_buttons_is_ignored(client, tenant, db):
    s = await _setup(client, tenant)
    r = await client.post(f"/api/public/checkin/{s['token']}", json=_body(s, heard_from="<script>"))
    assert r.status_code == 201, r.text
    assert (await db.execute(select(Lead.marketing_source))).scalar_one() is None


async def test_the_shop_can_pick_its_own_kiosk_buttons(client, tenant):
    r = await client.put("/api/marketing/settings", headers=tenant,
                         json={"kiosk_sources": ["Referral", "Instagram", "Referral", "TikTok", "Radio"]})
    assert r.status_code == 422                                   # at most four
    r = await client.put("/api/marketing/settings", headers=tenant,
                         json={"kiosk_sources": ["Referral", "Instagram", "Referral"]})
    assert r.json()["kiosk_buttons"] == ["Referral", "Instagram"]
    r = await client.put("/api/marketing/settings", headers=tenant, json={"reset_kiosk_sources": True})
    assert r.json()["kiosk_sources"] is None and len(r.json()["kiosk_buttons"]) == 4


# ── settings ─────────────────────────────────────────────────────────────────
async def test_medium_is_hidden_until_the_shop_turns_it_on(client, tenant):
    assert (await client.get("/api/marketing/settings", headers=tenant)).json()["show_medium"] is False
    r = await client.put("/api/marketing/settings", headers=tenant, json={"show_medium": True})
    assert r.status_code == 200 and r.json()["show_medium"] is True


async def test_changing_capture_settings_needs_manage_settings(client, tenant):
    h = await limited(client, tenant, f"l-{uuid.uuid4().hex[:6]}@x.dev")
    assert (await client.get("/api/marketing/settings", headers=h)).status_code == 200
    assert (await client.put("/api/marketing/settings", headers=h, json={"show_medium": True})).status_code == 403


# ── migration mk02 ───────────────────────────────────────────────────────────
def test_mk02_adds_and_removes_the_appointment_columns(tmp_path):
    path = tmp_path / "mk02.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "mk01")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "org", "name": "Shop"})
    _insert(con, "appointments", {"id": "a1", "org_id": "org", "client_name": "Bea",
                                  "scheduled_for": "2026-12-01 10:00:00"})
    con.commit()
    con.close()
    _alembic(url, "upgrade", "mk02")
    con = sqlite3.connect(path)
    assert {"source", "campaign", "medium"} <= {r[1] for r in con.execute("PRAGMA table_info('appointments')")}
    con.close()
    _alembic(url, "downgrade", "mk01")
    con = sqlite3.connect(path)
    assert "source" not in {r[1] for r in con.execute("PRAGMA table_info('appointments')")}
    assert [r[0] for r in con.execute("SELECT client_name FROM appointments")] == ["Bea"]
    con.close()
