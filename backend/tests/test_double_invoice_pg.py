"""F4 on Postgres: two people invoicing the same jobs at once make ONE invoice, and never deadlock.

new_invoice() locks the jobs (sorted by id) and only then checks what is already billed, so the
second request waits for the first, then sees its invoice and is refused (AlreadyInvoiced). The
two requests below name the same jobs in opposite orders: locking in the given order deadlocked
(40P01); sorted locking queues them instead.

Postgres only: SQLite serialises every writer and can answer SQLITE_BUSY instead of waiting, so
the SQLite suite tests the logic (test_orders_bulk_fixes.py) and this file the locking.
"""
import asyncio
import os

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import Client, Invoice, InvoiceOrder, Location, Order, Organisation
from backend.services.invoice_money import AlreadyInvoiced, new_invoice

_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
pg_only = pytest.mark.skipif(not _URL.startswith("postgresql"), reason="Postgres row locks")
WAIT = 10
SETTLE = 0.5


async def _shop(db) -> tuple[str, list[str]]:
    org = Organisation(name="Race Co")
    db.add(org)
    await db.flush()
    loc = Location(org_id=org.id, name="Main")
    cl = Client(org_id=org.id, name="Same client")
    db.add_all([loc, cl])
    await db.flush()
    ids = []
    for i in range(3):
        o = Order(org_id=org.id, order_number=f"R-{i}", location_id=loc.id, client_id=cl.id, status="new",
                  total=100)
        db.add(o)
        await db.flush()
        ids.append(o.id)
    await db.commit()
    return org.id, ids


async def _invoice(Session, org_id, ids, held: asyncio.Event | None = None, go: asyncio.Event | None = None):
    """new_invoice for these jobs in this order, in its own session; optionally hold the
    transaction open (locks held) until ``go``."""
    async with Session() as s:
        orders = [(await s.execute(select(Order).where(Order.id == i))).scalar_one() for i in ids]
        try:
            inv = await new_invoice(s, org_id=org_id, orders=orders)
        except AlreadyInvoiced:
            await s.rollback()
            return None
        if held:
            held.set()
            await asyncio.wait_for(go.wait(), WAIT)
        await s.commit()
        return inv.id


@pg_only
@pytest.mark.asyncio
async def test_two_concurrent_group_invoices_make_one_invoice(db):
    org_id, ids = await _shop(db)
    Session = async_sessionmaker(db.bind, expire_on_commit=False)
    held, go = asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(_invoice(Session, org_id, ids, held, go))
    await asyncio.wait_for(held.wait(), WAIT)               # A holds the jobs, invoice not committed
    second = asyncio.create_task(_invoice(Session, org_id, list(reversed(ids))))   # B: opposite order
    await asyncio.sleep(SETTLE)
    assert not second.done(), "B must wait for A's locks, not read past them"
    go.set()
    a, b = await asyncio.wait_for(asyncio.gather(first, second), WAIT)
    assert a and b is None
    async with Session() as s:
        n = (await s.execute(select(Invoice.id).join(InvoiceOrder, InvoiceOrder.invoice_id == Invoice.id)
                             .where(InvoiceOrder.order_id.in_(ids)).distinct())).scalars().all()
    assert n == [a]


@pg_only
@pytest.mark.asyncio
async def test_overlapping_runs_in_reverse_order_do_not_deadlock(db):
    """Two runs over overlapping jobs, each naming them in a different order, started together:
    both finish (no 40P01), and every job is billed once."""
    org_id, ids = await _shop(db)
    Session = async_sessionmaker(db.bind, expire_on_commit=False)
    runs = [_invoice(Session, org_id, ids[:2]), _invoice(Session, org_id, [ids[2], ids[1]]),
            _invoice(Session, org_id, list(reversed(ids)))]
    results = await asyncio.wait_for(asyncio.gather(*runs), WAIT)
    made = [r for r in results if r]
    assert made, results
    async with Session() as s:
        rows = (await s.execute(select(InvoiceOrder.order_id).where(InvoiceOrder.order_id.in_(ids)))).scalars().all()
    assert sorted(rows) == sorted(set(rows)), "a job is on two invoices"
