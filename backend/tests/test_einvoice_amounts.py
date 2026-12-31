"""The e-invoice adds up: its lines, before tax, to the document's line total; each rate's lines to
its taxable amount; and everything to what the customer pays."""
import random
import xml.etree.ElementTree as ET

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import Client, Invoice, Location, Order, OrderLine, Organisation, Tax
from backend.routers.orders import _calc_line, _recalc_order
from backend.services.einvoice import build_ubl
from backend.services.invoice_money import new_invoice

pytestmark = pytest.mark.asyncio
NS = {"a": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
      "b": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"}


async def _shop(db):
    org = (await db.execute(select(Organisation).order_by(Organisation.created_at.desc()))).scalars().first()
    client = Client(org_id=org.id, name="Acme", phone="+15550001")
    db.add(client)
    await db.flush()
    return org, client


async def _job(db, org, client, n, lines):
    where = (await db.execute(select(Location.id).where(Location.org_id == org.id))).scalars().first()
    order = Order(org_id=org.id, client_id=client.id, location_id=where, order_number=f"WO-E{n}", complaint="Repair", status="new")
    db.add(order)
    await db.flush()
    out = []
    for kw in lines:
        line = OrderLine(order_id=order.id, kind="custom",
                         **{"line_type": "part", "description": "Part", "qty": 1, "unit_price": 0, "discount": 0, "discount_type": "pct",
                            "tax_rate": 0, "tax_mode": "imposed", **kw})
        line.total = _calc_line(line)
        db.add(line)
        out.append(line)
    await db.flush()
    await _recalc_order(db, order)
    return order, out


async def _read(db, inv):
    """The file's figures, after checking that they add up."""
    root = ET.fromstring(await build_ubl(db, inv.org_id, inv))

    def num(node, path):
        found = node.findall("/".join(f"{p[0]}:{p[1:]}" for p in path.split("/")), NS)
        return [round(float(f.text), 6) for f in found]

    def one(node, path):
        return (num(node, path) or [0.0])[0]
    lines = [{"net": one(x, "bLineExtensionAmount"), "qty": one(x, "bInvoicedQuantity"),
              "price": one(x, "aPrice/bPriceAmount"), "rate": one(x, "aItem/aClassifiedTaxCategory/bPercent")}
             for x in root.findall("a:InvoiceLine", NS)]
    taxes = [{"taxable": one(x, "bTaxableAmount"), "tax": one(x, "bTaxAmount"), "rate": one(x, "aTaxCategory/bPercent")}
             for x in root.findall("a:TaxTotal/a:TaxSubtotal", NS)]
    offs = [{"amount": one(x, "bAmount"), "rate": one(x, "aTaxCategory/bPercent")} for x in root.findall("a:AllowanceCharge", NS)]
    doc = {k: one(root, f"aLegalMonetaryTotal/b{v}") for k, v in {
        "lines": "LineExtensionAmount", "net": "TaxExclusiveAmount", "gross": "TaxInclusiveAmount",
        "off": "AllowanceTotalAmount", "rounding": "PayableRoundingAmount", "pay": "PayableAmount"}.items()}
    tax = one(root, "aTaxTotal/bTaxAmount")

    def same(a, b, by=0.001):
        assert abs(a - b) <= by, (a, b, lines, taxes, offs, doc, tax)
    assert lines
    for ln in lines:
        assert ln["price"] >= 0
        same(ln["qty"] * ln["price"], ln["net"], 0.02)
    same(sum(ln["net"] for ln in lines), doc["lines"])
    same(sum(o["amount"] for o in offs), doc["off"])
    same(doc["lines"] - doc["off"], doc["net"])
    same(sum(t["taxable"] for t in taxes), doc["net"])
    same(sum(t["tax"] for t in taxes), tax)
    same(doc["net"] + tax, doc["gross"])
    same(doc["gross"] + doc["rounding"], doc["pay"])
    same(doc["pay"], float(inv.total))
    same(tax, float(inv.tax))
    assert {ln["rate"] for ln in lines} == {t["rate"] for t in taxes} and len(taxes) == len({t["rate"] for t in taxes})
    for t in taxes:
        assert t["rate"] > 0 or t["tax"] == 0
        assert abs(t["taxable"] * t["rate"] / 100 - t["tax"]) < 1       # BR-S-09
        same(sum(ln["net"] for ln in lines if ln["rate"] == t["rate"])
             - sum(o["amount"] for o in offs if o["rate"] == t["rate"]), t["taxable"])
        # typed amounts can need a rate with more decimals than the file shows
        same(t["taxable"] * t["rate"] / 100, t["tax"], 0.05 + 0.0051 * abs(t["taxable"]) / 100 + 0.01 * len(lines) * 8)
    return lines, taxes, doc


async def test_tax_added_on_top_is_not_in_the_line(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 1, [{"unit_price": 1000, "tax_rate": 18}])
    lines, taxes, doc = await _read(db, await new_invoice(db, org_id=org.id, orders=[order]))
    assert lines == [{"net": 1000, "qty": 1, "price": 1000, "rate": 18}]
    assert taxes == [{"taxable": 1000, "tax": 180, "rate": 18}] and doc["pay"] == 1180


async def test_vat_in_the_price_and_two_rates(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 2, [{"unit_price": 120, "tax_rate": 20, "tax_mode": "included"},
                                               {"unit_price": 50, "qty": 2, "tax_rate": 5}, {"unit_price": 10}])
    lines, taxes, doc = await _read(db, await new_invoice(db, org_id=org.id, orders=[order]))
    assert sorted((ln["net"], ln["rate"]) for ln in lines) == [(10, 0), (100, 5), (100, 20)]
    assert sorted((t["rate"], t["tax"]) for t in taxes) == [(0, 0), (5, 5), (20, 20)] and doc["pay"] == 235


async def test_a_discount_is_shown(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 3, [{"unit_price": 200, "tax_rate": 10}])
    _, taxes, doc = await _read(db, await new_invoice(db, org_id=org.id, orders=[order], discount_pct=25))
    assert (doc["lines"], doc["off"], doc["net"], doc["pay"]) == (200, 50, 150, 165)
    assert taxes == [{"taxable": 150, "tax": 15, "rate": 10}]


async def test_an_amount_typed_by_hand_is_one_line(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 4, [{"unit_price": 200, "tax_rate": 10}])
    for orders in ([order], []):
        inv = await new_invoice(db, org_id=org.id, orders=orders, client_id=client.id, subtotal=75, tax=15)
        lines, taxes, _ = await _read(db, inv)
        assert [ln["net"] for ln in lines] == [75] and taxes == [{"taxable": 75, "tax": 15, "rate": 20}]
        if orders:
            inv.status = "cancelled"
        await db.flush()


async def test_a_rounded_job_total(tenant, db):
    org, client = await _shop(db)
    org.rounding_enabled = True
    order, _ = await _job(db, org, client, 5, [{"unit_price": 99.7, "tax_rate": 10}, {"unit_price": 3.62}])
    inv = await new_invoice(db, org_id=org.id, orders=[order])
    lines, _, doc = await _read(db, inv)
    assert len(lines) == 2 and doc["pay"] == float(order.total) and doc["rounding"]


@pytest.mark.parametrize("amount,tax,rate", [(19.99, 4.00, 20), (4.99, 1.00, 20), (12.5, 0.91, 7.25), (100, 8.88, 8.875),
                                             (100000, 3, 0.003), (3, 0.01, 0.3)])
async def test_a_typed_invoice_has_a_real_rate(tenant, db, amount, tax, rate):
    org, client = await _shop(db)
    db.add_all([Tax(org_id=org.id, name=f"T{r}", rate=r) for r in (7.25, 8.875)])
    inv = await new_invoice(db, org_id=org.id, orders=[], client_id=client.id, subtotal=amount, tax=tax)
    _, taxes, _ = await _read(db, inv)
    assert taxes == [{"taxable": amount, "tax": tax, "rate": rate}]


async def test_a_large_blended_invoice(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 6, [{"unit_price": 100000, "tax_rate": 20}, {"unit_price": 77777.77, "tax_rate": 5}])
    await _read(db, await new_invoice(db, org_id=org.id, orders=[order], discount=1234.56))


async def test_a_job_and_a_line_added_by_hand_stay_listed(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 7, [{"unit_price": 100, "tax_rate": 20}])
    lines, _, _ = await _read(db, await new_invoice(
        db, org_id=org.id, orders=[order], free_lines=[{"description": "Call-out", "qty": 1, "unit_price": 10}]))
    assert len(lines) == 2


async def test_more_taken_off_than_the_work_is_refused(tenant, db):
    org, client = await _shop(db)
    order, _ = await _job(db, org, client, 8, [{"unit_price": 100, "tax_rate": 20}, {"unit_price": -150, "line_type": "fee"}])
    inv = await new_invoice(db, org_id=org.id, orders=[order])
    with pytest.raises(HTTPException) as e:
        await build_ubl(db, org.id, inv)
    assert e.value.status_code == 422


@pytest.mark.parametrize("other", [0, 5, 20])
@pytest.mark.parametrize("mode", ["imposed", "included"])
@pytest.mark.parametrize("part", [1, 0.9, 0.5])
async def test_a_refund_on_a_discounted_invoice(client, tenant, db, other, mode, part):
    from backend.tests.test_g2_refund_invoice_matrix import _job as api_job
    from backend.tests.test_g2_refund_invoice_matrix import _pay, _refund, _till
    till = await _till(client, tenant)
    oid, _ = await api_job(client, tenant, mode=mode, lines=(33.33,))
    r = await client.post(f"/api/orders/{oid}/lines", headers=tenant, json={
        "line_type": "labour", "kind": "service", "description": "Two", "qty": 1, "unit_price": 66.67,
        "tax_rate": other, "tax_mode": mode})
    assert r.status_code < 300, r.text
    inv_id = (await client.post("/api/finance/invoices", headers=tenant, json={"order_id": oid, "discount_pct": 10})).json()["id"]

    async def stored():
        db.expire_all()
        return (await db.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    paid = float((await stored()).total)
    await _pay(client, tenant, inv_id, till, paid)
    await _refund(client, tenant, oid, till, round(paid * part, 2))
    _, taxes, _ = await _read(db, await stored())
    assert {t["rate"] for t in taxes} <= {0, other, 20}      # the work's own rates, never a made-up one


async def test_long_quantities_are_written_in_full(tenant, db):
    org, client = await _shop(db)
    for n, qty in enumerate((1000000, 1234.5678)):
        order, _ = await _job(db, org, client, f"9{n}", [{"unit_price": 0.37, "qty": qty, "tax_rate": 20}])
        inv = await new_invoice(db, org_id=org.id, orders=[order])
        lines, _, _ = await _read(db, inv)
        assert lines[0]["qty"] == qty and "e+" not in await build_ubl(db, org.id, inv)


@pytest.mark.parametrize("seed", range(4))
async def test_any_invoice_adds_up(tenant, db, seed):
    rng = random.Random(seed)
    org, client = await _shop(db)
    for n in range(40):
        org.rounding_enabled = rng.random() < 0.2
        jobs = []
        for j in range(rng.choice([1, 1, 1, 2, 3])):
            kit = {"bundle_group_id": f"g{n}{j}", "bundle_name": "Kit", "bundle_print_mode": "one_line"}
            jobs.append(await _job(db, org, client, f"{seed}-{n}-{j}", [{
                "qty": rng.choice([1, 1, 2, 3, 7, 0.5]), "unit_price": round(rng.uniform(0, 500), 2),
                "discount": rng.choice([0, 0, 10, 33.3, 100]), "tax_rate": rng.choice([0, 5, 8.25, 20]),
                "tax_mode": rng.choice(["imposed", "included"]), **(kit if rng.random() < 0.3 else {})}
                for _ in range(rng.randint(1, 6))]))
        how = {"discount_pct": rng.choice([0, 7.5, 50])} if rng.random() < 0.3 else {}
        if not how and rng.random() < 0.2:
            how = {"discount": 1}
        if len(jobs) == 1 and rng.random() < 0.3:
            how["lines"] = jobs[0][1][::2]
        elif rng.random() < 0.2:
            how["free_lines"] = [{"description": "Call-out", "qty": 2, "unit_price": 12.35}]
        inv = await new_invoice(db, org_id=org.id, orders=[o for o, _ in jobs], **how)
        for mode in ("detailed", "simplified", "one_line"):
            inv.display_mode = mode
            await _read(db, inv)
    assert isinstance(inv, Invoice)
