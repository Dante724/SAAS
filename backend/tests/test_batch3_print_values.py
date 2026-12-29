"""Batch 3 (Orderry parity HIGH) — printed-VALUE correctness.

Red-first regressions for three printout money/date bugs:

- H-20: printed invoice totals don't reconcile — "Subtotal" is shown net of the discount and the
  discount is then listed again below the tax, so Subtotal + Tax + Discount ≠ Total.
- H-29: printed job-document dates are rendered in UTC, so late-evening / after-midnight prints
  are a calendar day off from what the shop (and the sales receipt) show.
- H-61: printed "Paid"/"Balance due" are wrong — a deposit taken on the job is ignored (printed
  Paid 0), and on the invoice PDF issued credit notes are added into "Paid".
"""
from datetime import datetime

import pytest
from sqlalchemy import select

from backend.models import Order, Organisation


class _FakeInv:
    """A stand-in invoice carrying just the fields the printed totals block reads."""
    def __init__(self, *, total, discount=0.0, tax=0.0, amount_paid=0.0, credited=0.0):
        self.total = total
        self.discount = discount
        self.tax = tax
        self.amount_paid = amount_paid
        self.credited = credited


def _rows():
    from backend.services.invoicing import invoice_total_rows
    return invoice_total_rows


# ── H-20: the printed totals must reconcile top to bottom ────────────────────
def test_h20_invoice_totals_reconcile_with_discount_and_tax():
    # gross lines 1000, 100 discount, 18% tax on the 900 net → tax 162, total 1062.
    inv = _FakeInv(total=1062.0, discount=100.0, tax=162.0)
    taxes = {"rows": [{"name": "GST", "rate": 18.0, "mode": "imposed", "amount": 162.0}],
             "total": 162.0, "imposed": 162.0, "imposed_by_order": {}}
    out = _rows()(inv, taxes)
    labels = [r[0] for r in out]
    amounts = {r[0]: r[1] for r in out}

    assert "Subtotal" in labels and "Total" in labels
    # Subtotal is the GROSS (pre-discount) figure, discount is a subtraction, tax adds on top.
    assert amounts["Subtotal"] == pytest.approx(1000.0)
    disc = next(a for lbl, a in out if lbl == "Discount")
    assert disc < 0                              # shown as a subtraction, not added
    # Everything that is added/subtracted in the column must sum to Total (included taxes excluded).
    imposed_tax = sum(a for lbl, a in out
                      if lbl not in ("Subtotal", "Discount", "Total", "Paid", "Credit", "Balance due")
                      and "(included)" not in lbl)
    assert amounts["Subtotal"] + disc + imposed_tax == pytest.approx(amounts["Total"])


# ── H-61: credit notes are not payments on the printed invoice ───────────────
def test_h61_invoice_paid_excludes_credit_notes():
    inv = _FakeInv(total=9400.0, amount_paid=6730.0, credited=2670.0)
    taxes = {"rows": [], "total": 0.0, "imposed": 0.0, "imposed_by_order": {}}
    out = _rows()(inv, taxes)
    amounts = {r[0]: r[1] for r in out}
    assert amounts["Paid"] == pytest.approx(6730.0)          # not 6730+2670
    assert "Credit" in amounts and amounts["Credit"] == pytest.approx(2670.0)
    assert amounts["Balance due"] == pytest.approx(0.0)      # 9400 − 6730 − 2670


# ── H-29: printed job dates follow the shop's clock ──────────────────────────
@pytest.mark.asyncio
async def test_h29_printed_order_date_in_shop_timezone(client, tenant, db):
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15559"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=tenant)).json()["id"]
    order = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    org = (await db.execute(select(Organisation).where(Organisation.id == order.org_id))).scalar_one()
    org.timezone = "Asia/Kolkata"                 # +05:30
    # 2026-12-27 20:00 UTC == 2026-12-28 01:30 IST → the printed date must read 28 December.
    order.created_at = datetime(2026, 12, 27, 20, 0, 0, 123)
    await db.commit()

    r = await client.post("/api/documents/print-view", headers=tenant,
                          json={"body_html": "D=[{Order Created Date}]", "doc_type": "work_order", "order_id": oid})
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    assert "28 December 2026" in html, html
    assert "27 December 2026" not in html


# ── H-61: a deposit on the job shows on the printed work-order receipt ────────
@pytest.mark.asyncio
async def test_h61_order_receipt_counts_job_deposit(client, tenant, db):
    from backend.models import Payment
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15559"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"client_id": cid}, headers=tenant)).json()["id"]
    await client.post(f"/api/orders/{oid}/lines", headers=tenant,
                      json={"line_type": "labour", "description": "Fix", "qty": 1, "unit_price": 100})
    order = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    # A 40 deposit taken on the job before any invoice exists — exactly what the app counts as
    # paid (order_money.net_paid), but the receipt only summed Invoice.amount_paid → printed 0.
    db.add(Payment(org_id=order.org_id, order_id=oid, client_id=cid, kind="prepayment",
                   method="cash", amount=40))
    await db.commit()

    r = await client.post("/api/documents/print-view", headers=tenant,
                          json={"body_html": "PAID=[{Paid}] BAL=[{Order Balance Due}]",
                                "doc_type": "work_order", "order_id": oid})
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    # 40 taken on the job → printed Paid 40, Balance 60 (not Paid 0 / Balance 100).
    assert "PAID=[" in html
    import re
    paid = re.search(r"PAID=\[([^\]]*)\]", html).group(1)
    bal = re.search(r"BAL=\[([^\]]*)\]", html).group(1)
    assert "40" in paid, f"paid={paid!r}"
    assert "60" in bal, f"balance={bal!r}"
