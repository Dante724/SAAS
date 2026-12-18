"""QA 2026-12-18 M1: with "allow more than one booking at the same time" on, a time the chosen
person already holds was still offered, and booking it was then refused with 409."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select


async def _shop(client, tenant, db, allow_multiple=True):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation))).scalars().first()
    org.appointment_enabled = True
    org.appointment_allow_multiple = allow_multiple
    org.book_show_employee_step = True
    await db.commit()
    r = await client.post("/api/staff/employees", json={
        "name": "Ben QA", "email": "ben-qa1218@test.dev", "password": "pw-ben-qa-12345"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    ben = r.json()["id"]
    for i in range(1, 15):
        d = (date.today() + timedelta(days=i)).isoformat()
        slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}&employee_id={ben}")
                 ).json().get("slots") or []
        if slots:
            return org, ben, d, slots[0]
    raise AssertionError("no bookable day")


async def _book(client, org, d, t, n, emp=None):
    body = {"name": f"Visitor {n}", "phone": f"+1555020{n}", "date": d, "time": t}
    if emp:
        body["employee_id"] = emp
    return await client.post(f"/api/public/appointment/{org.id}", json=body)


@pytest.mark.asyncio
async def test_a_time_the_chosen_person_holds_is_no_longer_offered(client, tenant, db):
    org, ben, d, t = await _shop(client, tenant, db)
    assert (await _book(client, org, d, t, 1, ben)).status_code == 201

    slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}&employee_id={ben}")).json()["slots"]
    assert t not in slots
    days = (await client.get(f"/api/public/appointment/{org.id}/days?start={d}&days=1&employee_id={ben}")
            ).json()["days"]
    assert days[0]["free"] == len(slots)
    assert (await _book(client, org, d, t, 2, ben)).status_code == 409

    # "allow multiple" still lets someone else share that time
    from backend.services.booking_slots import bookable_staff
    other = next(e for e in await bookable_staff(db, org) if e != ben)
    other_slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}&employee_id={other}")
                   ).json()["slots"]
    assert t in other_slots
    assert (await _book(client, org, d, t, 3, other)).status_code == 201


@pytest.mark.asyncio
async def test_one_booking_per_time_hides_a_time_someone_else_holds_for_the_chosen_person(client, tenant, db):
    """With one booking per time, the list for a chosen person matches the shop-wide check on submit."""
    org, ben, d, t = await _shop(client, tenant, db, allow_multiple=False)
    from backend.services.booking_slots import bookable_staff
    other = next(e for e in await bookable_staff(db, org) if e != ben)
    assert (await _book(client, org, d, t, 1, other)).status_code == 201

    slots = (await client.get(f"/api/public/appointment/{org.id}/slots?date={d}&employee_id={ben}")).json()["slots"]
    assert t not in slots
    assert (await _book(client, org, d, t, 2, ben)).status_code == 409
