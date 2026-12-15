"""A big shop for speed tests: one org with ~10,000 work orders over two years.

Rows are written straight to the tables (bulk inserts, no API calls), so seeding takes seconds.
The mix covers every term the money reports read: lines with and without tax (included and
imposed), part lines with costs, closed / open / dropped / deleted jobs and estimates, issued
invoices sent before or after the job closed, invoices billing two jobs, the drafts a payment makes,
payments, prepayments and refunds (some over the bill), credit notes, restocked returns, counter
sales with till returns, manual invoices, clocked time and commission, and expenses.

Deterministic: the same `seed` gives the same rows (ids included), so two runs can be compared.
Used by test_g4_speed.py, and by backend/scripts/bench_big_shop.py for timings.
"""
import random
import uuid
from datetime import datetime, timedelta

from sqlalchemy import insert, select, text

from backend.models import (
    Account,
    Client,
    ClientReturn,
    ClientReturnLine,
    CreditNote,
    Employee,
    EmployeeBalanceLedger,
    Expense,
    Invoice,
    InvoiceLine,
    InvoiceOrder,
    Location,
    Order,
    OrderLine,
    OrderStatus,
    Part,
    Payment,
    Refund,
    Sale,
    StockLevel,
    TimeEntry,
    Transaction,
)


def _bulk(rows_by_model: dict):
    """(model, rows) in insertion (FK) order."""
    return [(m, rows) for m, rows in rows_by_model.items() if rows]


async def seed_big_shop(db, org_id: str, *, jobs: int = 10_000, seed: int = 7,
                        now: datetime | None = None) -> dict:
    """Fill org `org_id` (an org made by /api/auth/register) with `jobs` work orders over the two
    years before `now`. Returns a few counts."""
    rnd = random.Random(seed)
    ids = random.Random(seed + 1)

    def uid() -> str:
        return str(uuid.UUID(int=ids.getrandbits(128), version=4))

    now = now or datetime.utcnow().replace(microsecond=0)
    start = now - timedelta(days=730)
    loc0 = (await db.execute(select(Location.id).where(Location.org_id == org_id))).scalars().first()
    emp0 = (await db.execute(select(Employee.id).where(Employee.org_id == org_id))).scalars().first()
    sts = (await db.execute(select(OrderStatus.key, OrderStatus.status_group).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == "work_order"))).all()
    by_group: dict = {}
    for k, g in sts:
        by_group.setdefault(g, []).append(k)
    closed_keys, dropped_keys = by_group["closed"], by_group["dropped"]
    open_keys = [k for g, ks in by_group.items() if g not in ("closed", "dropped") for k in ks]
    acct = (await db.execute(select(Account.id).where(Account.org_id == org_id))).scalars().first()

    R: dict = {m: [] for m in (Location, Employee, Client, Part, StockLevel, Account, Order, OrderLine,
                               Invoice, InvoiceOrder, InvoiceLine, Payment, CreditNote, Sale, ClientReturn,
                               ClientReturnLine, Refund, TimeEntry, EmployeeBalanceLedger,
                               Transaction, Expense)}
    if acct is None:
        acct = uid()
        R[Account].append({"id": acct, "org_id": org_id, "name": "Till", "payment_option": "cash"})
    locs = [loc0]
    for i in range(2):
        lid = uid()
        locs.append(lid)
        R[Location].append({"id": lid, "org_id": org_id, "name": f"Branch {i + 2}"})
    emps = [emp0]
    for i in range(5):
        eid = uid()
        emps.append(eid)
        R[Employee].append({"id": eid, "org_id": org_id, "name": f"Tech {i + 1}",
                            "email": f"tech{i}-{org_id[:8]}@big.test", "password_hash": "x"})
    clients = []
    for i in range(1500):
        cid = uid()
        clients.append(cid)
        R[Client].append({"id": cid, "org_id": org_id, "name": f"Client {i}"})
    parts = []
    for i in range(300):
        pid = uid()
        cost = round(rnd.uniform(2, 120), 2)
        parts.append((pid, cost))
        R[Part].append({"id": pid, "org_id": org_id, "name": f"Part {i}", "cost_price": cost,
                        "sell_price": round(cost * 1.8, 2), "min_stock": rnd.choice([0, 0, 2, 5])})
        R[StockLevel].append({"id": uid(), "org_id": org_id, "part_id": pid, "location_id": rnd.choice(locs),
                              "qty_available": rnd.randint(0, 20)})

    inv_n = cn_n = 0

    def when(lo: datetime, days: float) -> datetime:
        return min(now - timedelta(minutes=5), lo + timedelta(seconds=int(days * 86400)))

    def invoice(order_id, at, total, sub, tax, *, sent, status, client_id):
        nonlocal inv_n
        inv_n += 1
        iid = uid()
        R[Invoice].append({"id": iid, "org_id": org_id, "invoice_number": f"INV-{inv_n:06d}",
                           "order_id": order_id, "client_id": client_id, "status": status,
                           "subtotal": sub, "discount": 0.0, "tax": tax, "total": total,
                           "amount_paid": total if status == "paid" else 0.0, "credited": 0.0,
                           "issued_at": at if sent else None, "sent_at": at if sent else None,
                           "created_at": at})
        return iid

    prev_order = None
    for n in range(jobs):
        oid = uid()
        created = start + timedelta(seconds=rnd.randint(0, 730 * 86400 - 3600))
        roll = rnd.random()
        estimate = roll < 0.02
        archived = 0.02 <= roll < 0.03
        kind = "open" if roll > 0.90 else ("dropped" if roll > 0.85 else "closed")
        status = rnd.choice(closed_keys if kind == "closed" else dropped_keys if kind == "dropped" else open_keys)
        closed_at = when(created, rnd.uniform(0.1, 12)) if kind != "open" else None
        loc = rnd.choice(locs)
        client = rnd.choice(clients)
        tech = rnd.choice(emps)
        # lines
        gross = sub = tax = 0.0
        part_lines = []
        for _ in range(rnd.randint(1, 5)):
            rate = rnd.choice([0, 0, 10, 20, 7.5])
            mode = rnd.choice(["imposed", "included"])
            qty = rnd.choice([1, 1, 1, 2, 3])
            if rnd.random() < 0.5:
                pid, cost = rnd.choice(parts)
                price = round(cost * rnd.uniform(1.2, 2.5), 2)
                line = {"line_type": "part", "kind": "product", "ref_id": pid, "cost_price": cost,
                        "pending_stock": qty if kind == "dropped" and rnd.random() < 0.5 else 0.0}
                part_lines.append((pid, qty))
            else:
                price = round(rnd.uniform(15, 250), 2)
                line = {"line_type": "labour", "kind": "service", "ref_id": None, "cost_price": 0.0,
                        "pending_stock": 0.0}
            net = round(price * qty, 2)
            total = round(net * (1 + rate / 100), 2) if mode == "imposed" else net
            gross += total
            sub += round(total / (1 + rate / 100), 2)
            tax += round(total - total / (1 + rate / 100), 2)
            R[OrderLine].append({"id": uid(), "org_id": org_id, "order_id": oid, "description": "Line",
                                 "qty": qty, "unit_price": price, "tax_rate": rate, "tax_mode": mode,
                                 "total": total, "technician_id": tech, "created_at": created, **line})
        gross, sub, tax = round(gross, 2), round(sub, 2), round(tax, 2)
        paid = 0.0
        written_off = 0.0
        R[Order].append({"id": oid, "org_id": org_id, "order_number": f"WO-{n + 1:06d}", "client_id": client,
                         "location_id": loc, "assigned_to_id": tech, "status": status, "is_estimate": estimate,
                         "archived": archived, "priority": 1 if rnd.random() < 0.05 else 0,
                         "total": gross, "tax": tax, "created_at": created, "updated_at": created,
                         "closed_at": closed_at, "written_off": 0.0,
                         "due_at": created + timedelta(days=3), "barcode": uid().replace("-", "")[:12].upper()})
        if estimate:
            continue
        # invoices: issued (sent) before or after the close, a draft a payment made, or none
        inv_id = None
        r2 = rnd.random()
        if r2 < 0.55:
            sent_at = when(created, rnd.uniform(0, 15))
            inv_id = invoice(oid, sent_at, gross, sub, tax, sent=True, client_id=client,
                             status=rnd.choice(["paid", "paid", "issued", "partial"]))
            if prev_order and rnd.random() < 0.08:   # this invoice bills a second job too
                R[InvoiceOrder].append({"id": uid(), "org_id": org_id, "invoice_id": inv_id, "order_id": prev_order})
                R[InvoiceOrder].append({"id": uid(), "org_id": org_id, "invoice_id": inv_id, "order_id": oid})
            if rnd.random() < 0.01:   # a cancelled one beside it
                invoice(oid, sent_at, gross, sub, tax, sent=True, status="cancelled", client_id=client)
        elif r2 < 0.75:
            inv_id = invoice(oid, created, gross, sub, tax, sent=False, status="paid", client_id=client)
        # payments
        if rnd.random() < 0.8:
            if rnd.random() < 0.2:
                dep = round(gross * 0.3, 2)
                paid += dep
                R[Payment].append({"id": uid(), "org_id": org_id, "order_id": oid, "invoice_id": None,
                                   "kind": "prepayment", "method": "cash", "amount": dep,
                                   "paid_at": when(created, 0.01)})
            rest = round(gross - paid + (rnd.choice([0, 0, 0, 0, 5]) if rnd.random() < 0.1 else 0), 2)
            if kind == "dropped" and rnd.random() < 0.6:
                rest = round(rest * 0.4, 2)
            if rest > 0:
                paid += rest
                R[Payment].append({"id": uid(), "org_id": org_id, "order_id": oid, "invoice_id": inv_id,
                                   "kind": "payment", "method": rnd.choice(["cash", "card", "card", "balance"]),
                                   "amount": rest, "paid_at": when(closed_at or created, rnd.uniform(0, 3))})
            if rnd.random() < 0.04:
                back = round(min(paid, rnd.uniform(5, 60)), 2)
                R[Payment].append({"id": uid(), "org_id": org_id, "order_id": oid, "invoice_id": None,
                                   "kind": "refund", "method": "cash", "amount": back,
                                   "paid_at": when(closed_at or created, rnd.uniform(1, 60))})
                paid -= back
        if kind == "dropped":
            written_off = round(max(0.0, gross - paid), 2)
            R[Order][-1]["written_off"] = written_off
        # credit notes on issued invoices
        if inv_id and rnd.random() < 0.03:
            cn_n += 1
            cs = round(sub * 0.2, 2)
            ct = round(tax * 0.2, 2)
            R[CreditNote].append({"id": uid(), "org_id": org_id, "number": f"CN-{cn_n:05d}", "client_id": client,
                                  "invoice_id": inv_id, "status": rnd.choice(["issued", "issued", "draft"]),
                                  "subtotal": cs, "tax_total": ct, "total": round(cs + ct, 2),
                                  "issued_at": when(closed_at or created, rnd.uniform(1, 30)),
                                  "created_at": when(closed_at or created, rnd.uniform(0, 1))})
            for inv in reversed(R[Invoice]):
                if inv["id"] == inv_id:
                    inv["credited"] = round(cs + ct, 2)
                    break
        # restocked returns of parts on the job
        if part_lines and kind == "closed" and rnd.random() < 0.02:
            rid = uid()
            R[ClientReturn].append({"id": rid, "org_id": org_id, "order_id": oid, "client_id": client,
                                    "location_id": loc, "created_at": when(closed_at, 2)})
            pid, qty = part_lines[0]
            R[ClientReturnLine].append({"id": uid(), "org_id": org_id, "return_id": rid, "part_id": pid,
                                        "qty": 1, "restock": rnd.random() < 0.8})
        # clocked time and commission
        if rnd.random() < 0.5:
            started = when(created, rnd.uniform(0, 2))
            secs = rnd.randint(600, 4 * 3600)
            R[TimeEntry].append({"id": uid(), "org_id": org_id, "employee_id": tech, "order_id": oid,
                                 "started_at": started, "ended_at": started + timedelta(seconds=secs),
                                 "duration_sec": secs, "cost_rate": rnd.choice([15, 20, 25]),
                                 "state": rnd.choice(["stopped", "approved", "void"]), "source": "timer"})
        if kind == "closed" and rnd.random() < 0.5:
            R[EmployeeBalanceLedger].append({"id": uid(), "org_id": org_id, "employee_id": tech,
                                             "entry_type": "commission", "amount": round(gross * 0.05, 2),
                                             "ref_type": "order", "ref_id": oid, "created_at": closed_at})
        prev_order = oid

    # counter sales, some with a till return or a card refund
    for i in range(2000):
        sid = uid()
        at = start + timedelta(seconds=rnd.randint(0, 730 * 86400 - 3600))
        total = round(rnd.uniform(5, 300), 2)
        stax = round(total * rnd.choice([0, 0.0909, 0.1667]), 2)
        R[Sale].append({"id": sid, "org_id": org_id, "location_id": rnd.choice(locs), "sale_number": f"S-{i + 1:05d}",
                        "seller_id": rnd.choice(emps), "total": total, "total_cost": round(total * 0.45, 2),
                        "tax": stax, "paid": True, "created_at": at,
                        "voided_at": at + timedelta(hours=1) if rnd.random() < 0.02 else None})
        if rnd.random() < 0.03:
            R[ClientReturn].append({"id": uid(), "org_id": org_id, "sale_id": sid, "location_id": R[Sale][-1]["location_id"],
                                    "amount": round(total * 0.5, 2), "tax": round(stax * 0.5, 2),
                                    "cost": round(total * 0.2, 2), "created_at": when(at, 3)})
        if rnd.random() < 0.01:
            R[Transaction].append({"id": uid(), "org_id": org_id, "account_id": acct, "txn_type": "refund",
                                   "amount": -round(total * 0.3, 2), "ref_type": "sale", "ref_id": sid,
                                   "actual_date": when(at, 1), "created_at": when(at, 1), "status": "active"})
    # goods returned at the counter with a cash refund and no job
    for _ in range(60):
        rid = uid()
        at = start + timedelta(seconds=rnd.randint(0, 730 * 86400 - 3600))
        R[ClientReturn].append({"id": rid, "org_id": org_id, "location_id": rnd.choice(locs), "created_at": at})
        R[Refund].append({"id": uid(), "org_id": org_id, "return_id": rid, "account_id": acct,
                          "amount": round(rnd.uniform(5, 80), 2), "created_at": at})
    # manual invoices (bill no job), with a costed product line on some
    for _ in range(150):
        at = start + timedelta(seconds=rnd.randint(0, 730 * 86400 - 3600))
        sub = round(rnd.uniform(20, 900), 2)
        tx = round(sub * 0.1, 2)
        iid = invoice(None, at, round(sub + tx, 2), sub, tx, sent=True, client_id=rnd.choice(clients),
                      status=rnd.choice(["issued", "paid", "draft"]))
        R[InvoiceLine].append({"id": uid(), "org_id": org_id, "invoice_id": iid, "kind": "custom",
                               "description": "Service", "qty": 1, "unit_price": sub, "total": sub})
    # expenses
    for i in range(400):
        at = start + timedelta(seconds=rnd.randint(0, 730 * 86400 - 3600))
        R[Transaction].append({"id": uid(), "org_id": org_id, "account_id": acct, "txn_type": "expense",
                               "amount": -round(rnd.uniform(10, 500), 2), "ref_type": None, "ref_id": None,
                               "actual_date": at, "created_at": at, "status": "active"})
        if i % 4 == 0:
            R[Expense].append({"id": uid(), "org_id": org_id, "amount": round(rnd.uniform(10, 300), 2),
                               "expense_date": at.date(), "description": "Rent", "created_at": at})

    for model, rows in _bulk(R):
        keys = set().union(*(r.keys() for r in rows))
        rows = [{k: r.get(k) for k in keys} for r in rows]
        for i in range(0, len(rows), 2000):
            await db.execute(insert(model.__table__), rows[i:i + 2000])
    await db.commit()
    if db.bind.dialect.name == "postgresql":
        # a live database has planner statistics (autovacuum); a freshly loaded one has none, and
        # Postgres then plans for a handful of rows
        await db.execute(text("ANALYZE"))
        await db.commit()
    return {"orders": len(R[Order]), "lines": len(R[OrderLine]), "invoices": len(R[Invoice]),
            "payments": len(R[Payment]), "credit_notes": len(R[CreditNote]), "sales": len(R[Sale]),
            "now": now}
