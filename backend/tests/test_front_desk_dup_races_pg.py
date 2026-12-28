"""Front-desk duplicate races on Postgres (confirmed in the pre-launch re-test, WO-00009 +
WO-00010 from one inquiry).

Two races that only bite under real row-level concurrency:

1. Converting the SAME inquiry twice at once made TWO work orders and TWO contacts, because
   neither request saw the other's uncommitted ``converted_order_id``. convert_lead now locks
   the inquiry row (``SELECT ... FOR UPDATE``) first, so the loser waits, re-reads the committed
   ``converted_order_id`` and is refused (409) instead of opening a second job.

2. Converting two DIFFERENT inquiries that carry the SAME phone at once made TWO contacts,
   because each ``find_client`` ran before the other committed. The find-or-create now serialises
   on a per-shop+number advisory lock (``call_contacts._lock_number``), so the second convert
   finds the first's contact and reuses it.

Postgres only: SQLite ignores ``FOR UPDATE`` / advisory locks and serialises every writer, so the
race cannot occur there (the single-threaded behaviour is covered in test_wsc_inquiries.py).
"""
import asyncio
import os

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import Client, Employee, Lead, Order, Organisation
from backend.services.leads import convert_lead

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="Postgres row/advisory locks")
WAIT = 15


async def _lead(client, tenant, *, phone, name="Convert Me") -> str:
    r = await client.post("/api/leads", json={
        "name": name, "phone": phone, "inquiry": "Battery drains"}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _ids(db) -> tuple[str, str]:
    org_id = (await db.execute(select(Organisation.id))).scalars().first()
    actor_id = (await db.execute(select(Employee.id).where(Employee.org_id == org_id)
                                 .order_by(Employee.created_at))).scalars().first()
    return org_id, actor_id


async def _convert(Session, org_id, lead_id, actor_id) -> dict:
    """convert_lead in its own session (it commits internally). A refused convert comes back as
    {"error": <status>} so gather() doesn't blow up on the loser's 409."""
    async with Session() as s:
        lead = (await s.execute(select(Lead).where(Lead.id == lead_id))).scalar_one()
        actor = (await s.execute(select(Employee).where(Employee.id == actor_id))).scalar_one()
        try:
            return await convert_lead(s, org_id, lead, actor=actor)
        except HTTPException as e:
            await s.rollback()
            return {"error": e.status_code}


async def _counts(Session, org_id) -> tuple[int, int]:
    async with Session() as s:
        orders = (await s.execute(select(Order.id).where(Order.org_id == org_id))).scalars().all()
        clients = (await s.execute(select(Client.id).where(Client.org_id == org_id))).scalars().all()
    return len(orders), len(clients)


@pg_only
@pytest.mark.asyncio
async def test_two_concurrent_converts_of_one_inquiry_make_one_job(client, tenant, db):
    org_id, actor_id = await _ids(db)
    lead_id = await _lead(client, tenant, phone="+14155550122")
    Session = async_sessionmaker(db.bind, expire_on_commit=False)

    r1, r2 = await asyncio.wait_for(asyncio.gather(
        _convert(Session, org_id, lead_id, actor_id),
        _convert(Session, org_id, lead_id, actor_id)), WAIT)

    wins = [r for r in (r1, r2) if r.get("ok")]
    assert len(wins) == 1, ("exactly one convert should win", r1, r2)
    assert any(r.get("error") == 409 for r in (r1, r2)), ("the loser should be refused", r1, r2)
    orders, clients = await _counts(Session, org_id)
    assert orders == 1, f"one inquiry → one job, got {orders}"
    assert clients == 1, f"one inquiry → one contact, got {clients}"


@pg_only
@pytest.mark.asyncio
async def test_two_concurrent_converts_same_phone_share_one_contact(client, tenant, db):
    org_id, actor_id = await _ids(db)
    phone = "+14155550199"
    lead1 = await _lead(client, tenant, phone=phone, name="Alex")
    lead2 = await _lead(client, tenant, phone=phone, name="Alex (again)")
    Session = async_sessionmaker(db.bind, expire_on_commit=False)

    r1, r2 = await asyncio.wait_for(asyncio.gather(
        _convert(Session, org_id, lead1, actor_id),
        _convert(Session, org_id, lead2, actor_id)), WAIT)

    assert r1.get("ok") and r2.get("ok"), ("two distinct inquiries both convert", r1, r2)
    orders, clients = await _counts(Session, org_id)
    assert orders == 2, f"two inquiries → two jobs, got {orders}"
    assert clients == 1, f"same phone → one shared contact, got {clients}"
