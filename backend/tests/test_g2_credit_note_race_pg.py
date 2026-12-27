"""Two credit notes issued on the same invoice at the same moment: the second waits for the first
and then sees what it credited, so together they never credit more than the invoice.

Postgres only (real row locks); SQLite serialises every writer, so the race can't happen there.
Two shapes: an invoice billing a job (the job is locked first) and one billing no job.
"""
import asyncio
import os

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload

from backend.models import Client, CreditNote, CreditNoteLine, Invoice, Location, Order, Organisation
from backend.services import credit_notes

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="Postgres row locks")
WAIT = 10
SETTLE = 0.5


async def _shop(db, *, with_job: bool):
    org = Organisation(name="Credit Race Co")
    db.add(org)
    await db.flush()
    loc = Location(org_id=org.id, name="Main")
    cl = Client(org_id=org.id, name="Same client")
    db.add_all([loc, cl])
    await db.flush()
    oid = None
    if with_job:
        o = Order(org_id=org.id, order_number="CR-1", location_id=loc.id, client_id=cl.id, status="new", total=100)
        db.add(o)
        await db.flush()
        oid = o.id
    inv = Invoice(org_id=org.id, invoice_number="INV-CR-1", client_id=cl.id, order_id=oid,
                  subtotal=100, tax=0, discount=0, total=100, amount_paid=0, credited=0, status="issued")
    db.add(inv)
    await db.flush()
    notes = []
    for _ in range(2):
        cn = CreditNote(org_id=org.id, client_id=cl.id, invoice_id=inv.id, status="draft",
                        subtotal=60, tax_total=0, total=60)
        cn.lines.append(CreditNoteLine(description="Goodwill", qty=1, unit_price=60, tax_rate=0, net=60, tax=0, total=60))
        db.add(cn)
        await db.flush()
        notes.append(cn.id)
    await db.commit()
    return inv.id, notes


async def _issue(Session, cn_id, held=None, go=None):
    async with Session() as s:
        cn = (await s.execute(select(CreditNote).where(CreditNote.id == cn_id)
                              .options(selectinload(CreditNote.lines)))).scalar_one()
        try:
            await credit_notes.issue(s, cn, None)
        except HTTPException as e:
            await s.rollback()
            return e.status_code
        if held:
            held.set()
            await asyncio.wait_for(go.wait(), WAIT)
        await s.commit()
        return 200


@pg_only
@pytest.mark.asyncio
@pytest.mark.parametrize("with_job", [True, False])
async def test_two_credit_notes_at_once_never_credit_more_than_the_invoice(db, with_job):
    iid, (a_id, b_id) = await _shop(db, with_job=with_job)
    Session = async_sessionmaker(db.bind, expire_on_commit=False)
    held, go = asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(_issue(Session, a_id, held, go))
    await asyncio.wait_for(held.wait(), WAIT)        # A has credited 60, not committed yet
    second = asyncio.create_task(_issue(Session, b_id))
    await asyncio.sleep(SETTLE)
    assert not second.done(), "B must wait for A's lock"
    go.set()
    a, b = await asyncio.wait_for(asyncio.gather(first, second), WAIT)
    assert (a, b) == (200, 422)
    async with Session() as s:
        credited = (await s.execute(select(Invoice.credited).where(Invoice.id == iid))).scalar_one()
        issued = (await s.execute(select(CreditNote.id).where(
            CreditNote.invoice_id == iid, CreditNote.status == "issued"))).scalars().all()
    assert float(credited) == 60 and len(issued) == 1
