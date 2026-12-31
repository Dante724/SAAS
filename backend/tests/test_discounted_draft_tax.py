"""A draft invoice with a discount follows its jobs: the tax is always the tax on what is left after
the discount, the same as on an invoice made for the job as it is now."""
import random

import pytest
from sqlalchemy import select

from backend.models import Client, Location, Order, OrderLine, Organisation
from backend.routers.orders import _calc_line, _recalc_order
from backend.services.invoice_money import attach_order, detach_order, freeze_lines, new_invoice

pytestmark = pytest.mark.asyncio


async def _shop(db):
    org = (await db.execute(select(Organisation).order_by(Organisation.created_at.desc()))).scalars().first()
    client = Client(org_id=org.id, name="Acme", phone="+15550001")
    db.add(client)
    await db.flush()
    return org, client


async def _add(db, order, price, rate, mode="imposed", **kw):
    line = OrderLine(order_id=order.id, **{"line_type": "part", "kind": "custom", "description": "Part", "qty": 1,
                     "unit_price": price, "discount": 0, "discount_type": "pct", "tax_rate": rate, "tax_mode": mode, **kw})
    line.total = _calc_line(line)
    db.add(line)
    await db.flush()
    await _recalc_order(db, order)
    return line


async def _job(db, org, client, n, *lines):
    where = (await db.execute(select(Location.id).where(Location.org_id == org.id))).scalars().first()
    order = Order(org_id=org.id, client_id=client.id, location_id=where, order_number=f"WO-D{n}", complaint="Repair", status="new")
    db.add(order)
    await db.flush()
    return order, [await _add(db, order, *ln) for ln in lines]


def _is(inv, subtotal, discount, tax, total):
    assert [float(inv.subtotal), float(inv.discount), float(inv.tax), float(inv.total)] == [subtotal, discount, tax, total]


@pytest.mark.parametrize("mode,first,then", [("imposed", (100, 10, 18, 108), (150, 10, 28, 168)),
                                             ("included", (100, 10, 18, 108), (150, 10, 28, 168))])
async def test_the_job_grows_and_shrinks(tenant, db, mode, first, then):
    org, client = await _shop(db)
    up = 1.2 if mode == "included" else 1
    order, _ = await _job(db, org, client, 1, (100 * up, 20, mode))
    inv = await new_invoice(db, org_id=org.id, orders=[order], discount_pct=10)
    _is(inv, *first)
    await _recalc_order(db, order)          # an edit that changes no price
    _is(inv, *first)
    line = await _add(db, order, 50 * up, 20, mode)
    _is(inv, *then)
    await db.delete(line)
    await db.flush()
    await _recalc_order(db, order)
    _is(inv, *first)


async def test_untaxed_work_added(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 2, (100, 20))
    inv = await new_invoice(db, org_id=org.id, orders=[order], discount_pct=10)
    await _add(db, order, 50, 0)
    _is(inv, 150, 10, 18.67, 158.67)        # 20 of tax, less the discount's share of it


async def test_an_invoice_that_lists_its_lines(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 3, (100, 20))
    inv = await new_invoice(db, org_id=org.id, orders=[order], discount_pct=10)
    await freeze_lines(db, inv)             # paid once, then the payment was taken back
    await _recalc_order(db, order)
    _is(inv, 100, 10, 18, 108)


async def test_jobs_added_and_removed(tenant, db):
    org, client = await _shop(db)
    a, _ = await _job(db, org, client, 4, (100, 20))
    b, _ = await _job(db, org, client, 5, (60, 5))
    inv = await new_invoice(db, org_id=org.id, orders=[a], discount_pct=50)
    _is(inv, 100, 50, 10, 60)
    await attach_order(db, inv, b)
    _is(inv, 160, 50, 15.81, 125.81)        # 23 of tax on 160, less 50/160 of it
    await detach_order(db, inv, a.id)
    _is(inv, 60, 50, 0.5, 10.5)


async def test_an_amount_typed_by_hand_is_kept(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 6, (100, 20))
    inv = await new_invoice(db, org_id=org.id, orders=[order], subtotal=75, discount_pct=10, tax_pct=20)
    _is(inv, 75, 7.5, 13.5, 81)
    await _recalc_order(db, order)
    _is(inv, 75, 7.5, 13.5, 81)
    await _add(db, order, 50, 20)
    _is(inv, 125, 7.5, 23.5, 141)


async def test_a_tax_typed_by_hand_is_kept(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 7, (100, 0))
    inv = await new_invoice(db, org_id=org.id, orders=[order], discount_pct=10, tax_pct=8)
    _is(inv, 100, 10, 7.2, 97.2)
    await _recalc_order(db, order)
    _is(inv, 100, 10, 7.2, 97.2)
    other, _ = await _job(db, org, client, 8, (60, 0))
    await attach_order(db, inv, other)
    _is(inv, 160, 10, 7.2, 157.2)
    await detach_order(db, inv, other.id)
    _is(inv, 100, 10, 7.2, 97.2)
    same, _ = await _job(db, org, client, 9, (100, 20))
    typed = await new_invoice(db, org_id=org.id, orders=[same], subtotal=100, discount_pct=10)
    await _recalc_order(db, same)
    _is(typed, 100, 10, 0, 90)


async def test_a_job_leaves_an_invoice_that_lists_lines(tenant, db):
    org, client = await _shop(db)
    a, _ = await _job(db, org, client, 10, (100, 20))
    b, _ = await _job(db, org, client, 11, (60, 5))
    inv = await new_invoice(db, org_id=org.id, orders=[a, b], discount_pct=10)
    await freeze_lines(db, inv)
    _is(inv, 160, 16, 20.7, 164.7)
    await detach_order(db, inv, a.id)
    _is(inv, 60, 16, 2.2, 46.2)


async def test_listed_lines_beside_a_whole_job(tenant, db):
    org, client = await _shop(db)
    a, _ = await _job(db, org, client, 12, (100, 20))
    b, _ = await _job(db, org, client, 13, (60, 20))
    inv = await new_invoice(db, org_id=org.id, orders=[a], discount_pct=10)
    await freeze_lines(db, inv)
    await attach_order(db, inv, b)
    _is(inv, 160, 10, 30, 180)
    await _recalc_order(db, a)
    _is(inv, 160, 10, 30, 180)


@pytest.mark.parametrize("seed", range(3))
async def test_always_the_tax_on_what_is_left(tenant, db, seed):
    rng = random.Random(seed)
    org, client = await _shop(db)
    for n in range(12):
        rate, mode = rng.choice([5, 8.25, 20]), rng.choice(["imposed", "included"])
        order, lines = await _job(db, org, client, f"{seed}-{n}", (rng.randint(50, 900), rate, mode))
        inv = await new_invoice(db, org_id=org.id, orders=[order], discount_pct=rng.choice([5, 12.5, 40]))
        off = float(inv.discount)
        for _ in range(5):
            if len(lines) > 1 and rng.random() < 0.4:
                await db.delete(lines.pop())
                await db.flush()
                await _recalc_order(db, order)
            else:
                lines.append(await _add(db, order, round(rng.uniform(1, 300), 2), rate, mode))
            left = float(inv.subtotal) - off
            assert float(inv.discount) == off
            assert abs(float(inv.tax) - left * rate / 100) <= 0.01 * len(lines) + 0.005
            assert abs(float(inv.subtotal) + float(order.tax) - float(order.total)) < 0.01
            assert abs(float(inv.total) - (left + float(inv.tax))) < 0.01
