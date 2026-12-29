"""H-50: an online booking must not throw away the visitor's phone and email.

Orderry rule: an online booking creates or links a client carrying the phone AND email the
visitor typed, so the job made from the booking can reach the customer. Before the fix the
public form crammed the contact into `note` and never set the structured fields, so the client
made at convert time had neither email (and often no phone).
"""
import uuid

from backend.models import Appointment, Client, Order
from backend.tests.test_p3_marketing_capture import _book, _booking_setup, _fresh


async def test_a_new_client_from_a_booking_keeps_phone_and_email(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    phone = f"+1555{uuid.uuid4().int % 10**7:07d}"
    aid = await _book(client, slug, phone=phone, email="bea@example.com")

    # the typed email is kept structured on the booking, not only inside `note`
    appt = await _fresh(db, Appointment, aid)
    assert appt.client_email == "bea@example.com"
    assert appt.client_phone == phone

    r = await client.post(f"/api/appointments/{aid}/to-order", headers=tenant)
    assert r.status_code == 201, r.text
    c = await _fresh(db, Client, r.json()["client_id"])
    assert c.phone == phone
    assert c.email == "bea@example.com"       # the job can actually reach the customer


async def test_convert_matches_an_existing_client_by_normalised_phone_and_backfills_email(client, tenant, db):
    slug = await _booking_setup(client, tenant)
    # a contact already on file, phone stored with the shop's own formatting and no email yet
    cid = (await client.post("/api/clients",
                             json={"name": "Bea", "phone": "+1 555 012 3456"},
                             headers=tenant)).json()["id"]
    # the visitor types the same number unformatted, plus an email
    aid = await _book(client, slug, phone="+15550123456", email="bea@example.com")

    r = await client.post(f"/api/appointments/{aid}/to-order", headers=tenant)
    assert r.status_code == 201, r.text
    # no duplicate contact: the job links the client already on file
    assert r.json()["client_id"] == cid
    o = await _fresh(db, Order, r.json()["order_id"])
    assert o.client_id == cid
    c = await _fresh(db, Client, cid)
    assert c.email == "bea@example.com"       # the missing email is backfilled, phone left as-is
    assert c.phone == "+1 555 012 3456"
