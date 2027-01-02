"""Money wording (owner, 22 Dec 2026): whole amounts never show .00 (229, not 229.00; 229.50 keeps
its cents), amounts are grouped (1,200), and customers see the shop's own money symbol."""
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend.models import Employee, InboxMessage, Order, Organisation, PaymentIntent
from backend.tests.test_split_payment import _box, _lines


async def _shop(client, db):
    r = await client.post("/api/auth/register", json={"org_name": "Wording", "name": "Owner",
                                                      "email": f"wm-{uuid.uuid4().hex[:8]}@t.dev",
                                                      "password": "pw-test-12345", "timezone": "UTC"})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    org = (await db.execute(select(Organisation).where(Organisation.id == r.json()["org_id"]))).scalar_one()
    org.currency, org.currency_code = "$", "USD"
    await db.commit()
    c = (await client.post("/api/clients", json={"name": "Dana", "phone": "+15550101010",
                                                 "email": "dana@example.com"}, headers=H)).json()
    return H, org, c["id"]


async def _job(client, H, cid, price, **extra):
    o = (await client.post("/api/orders", json={"client_id": cid, "complaint": "x", **extra}, headers=H)).json()
    r = await client.post(f"/api/orders/{o['id']}/lines", json={"kind": "custom", "line_type": "labour",
                                                                "description": "w", "qty": 1, "unit_price": price},
                          headers=H)
    assert r.status_code == 201, r.text
    return o["id"]


def _sent(out, needle):
    return [ln for ln in out.splitlines() if ln.startswith("[notify:") and needle in ln]


# ── Customer messages: the shop's symbol, no .00 ──
@pytest.mark.asyncio
async def test_estimate_message_shows_shop_money_without_cents(client, db, capsys):
    H, _org, cid = await _shop(client, db)
    oid = await _job(client, H, cid, 1200, is_estimate=True)
    capsys.readouterr()
    r = await client.post(f"/api/orders/{oid}/send-estimate", json={"channel": "sms"}, headers=H)
    assert r.status_code == 200, r.text
    lines = _sent(capsys.readouterr().out, "your estimate")
    assert lines and "for $1,200 is ready" in lines[0] and "1200.00" not in lines[0], lines


@pytest.mark.asyncio
async def test_invoice_message_shows_shop_money(client, db, capsys):
    H, _org, cid = await _shop(client, db)
    oid = await _job(client, H, cid, 229.5)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=H)).json()
    capsys.readouterr()
    r = await client.post(f"/api/finance/invoices/{inv['id']}/send", json={"channel": "sms"}, headers=H)
    assert r.status_code == 200, r.text
    lines = _sent(capsys.readouterr().out, "invoice")
    assert lines and "for $229.50" in lines[0], lines


@pytest.mark.asyncio
async def test_membership_messages_show_shop_money(client, db, monkeypatch):
    from backend.services import memberships as svc
    from backend.tests.test_memberships import _client_and_boat, _plan, _sell, _service
    H, org, _ = await _shop(client, db)
    told, alerts = [], []

    async def tell(db_, org_id, client_, key, title, body):
        told.append(body)
        return 1

    async def alert(db_, m, title, body):
        alerts.append(body)
    monkeypatch.setattr(svc, "tell_client", tell)
    monkeypatch.setattr(svc, "alert_manager", alert)
    oil = await _service(client, H, "Oil change", 80)
    plan = await _plan(client, H, oil)
    cid, boat = await _client_and_boat(client, H)
    m = await _sell(client, H, plan["id"], cid, boat, billing="monthly")
    acc = await _box(client, H, "Till", "cash")
    await client.post(f"/api/finance/invoices/{m['invoice_id']}/pay", headers=H,
                      json={"amount": 45, "method": "cash", "account_id": acc})
    nxt = svc.add_months(svc.org_today(org), 1)
    await svc.sweep(db, org, today=nxt)                               # month 2 due
    await svc.sweep(db, org, today=nxt + timedelta(days=8))           # reminder + paused alert
    await db.commit()
    money = [b for b in told if "45" in b]
    assert len(money) >= 2 and all("$45" in b and "45.00" not in b for b in money), told
    assert alerts and "$45 has been open" in alerts[0], alerts


def test_sense_agent_money_uses_shop_format():
    from backend.services.sense_agents import _money
    org = SimpleNamespace(currency="$", currency_code="USD")
    assert _money(org, 1200) == "$1,200"
    assert _money(org, 1250.5) == "$1,250.50"


@pytest.mark.asyncio
async def test_po_message_to_supplier_leaves_out_the_total(client, db):
    H, org, _ = await _shop(client, db)
    sid = (await client.post("/api/suppliers", json={"name": "Acme", "email": "acme@example.com"},
                             headers=H)).json()["id"]
    loc = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    pid = (await client.post("/api/inventory/parts", json={"name": "Screen", "sku": "SCR-1"}, headers=H)).json()["id"]
    po = (await client.post("/api/inventory/po", headers=H, json={
        "supplier_id": sid, "location_id": loc, "lines": [{"part_id": pid, "qty_ordered": 4, "unit_cost": 300}]})).json()
    r = await client.post(f"/api/inventory/po/{po['po_id']}/send", headers=H, json={"channel": "email"})
    assert r.status_code == 200 and r.json()["logged"], r.text
    bodies = (await db.execute(select(InboxMessage.body).where(InboxMessage.org_id == org.id))).scalars().all()
    # The saved copy is readable by staff without the purchase-price right, so it carries no money.
    assert any("4 x Screen" in b for b in bodies), bodies
    assert not any("1,200" in b or "1200" in b or "total" in b.lower() for b in bodies), bodies


@pytest.mark.asyncio
async def test_payment_push_shows_money_symbol(client, db, monkeypatch):
    from backend.services import payments, push
    H, org, cid = await _shop(client, db)
    oid = await _job(client, H, cid, 12)
    me = (await db.execute(select(Employee).where(Employee.org_id == org.id))).scalars().first()
    o = (await db.execute(select(Order).where(Order.id == oid))).scalar_one()
    o.assigned_to_id = me.id
    intent = PaymentIntent(org_id=org.id, order_id=oid, provider="stripe", amount=12, currency="usd",
                           status="created")
    db.add(intent)
    await db.commit()
    seen = []
    real = push.notify

    async def spy(db_, **kw):
        seen.append(kw)
        return await real(db_, **kw)
    monkeypatch.setattr(push, "notify", spy)
    await payments.mark_succeeded(db, intent)
    paid = [k["body"] for k in seen if k.get("kind") == "payment.received"]
    assert paid == ["$12 paid"], seen


# ── Staff messages: grouped, no .00 ──
@pytest.mark.asyncio
async def test_overpay_error_shows_whole_balance(client, db):
    H, _org, cid = await _shop(client, db)
    oid = await _job(client, H, cid, 1200)
    acc = await _box(client, H, "Till", "cash")
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": acc, "amount": 1500},
                          headers=H)
    assert r.status_code == 400 and "The balance due is 1,200." in r.json()["detail"], r.text


@pytest.mark.asyncio
async def test_split_payments_error_is_grouped_without_cents(client, db):
    H, _org, _ = await _shop(client, db)
    cash = await _box(client, H, "Till", "cash")
    card = await _box(client, H, "Card", "card")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 2000}, {"account_id": card, "amount": 2500}]}, headers=H)
    assert r.status_code == 400, r.text
    assert "add up to 4,500, but 5,000 is due" in r.json()["detail"], r.text


@pytest.mark.asyncio
async def test_cash_received_error_keeps_real_cents(client, db):
    H, _org, _ = await _shop(client, db)
    cash = await _box(client, H, "Till", "cash")
    r = await client.post("/api/sales", json={"lines": _lines(), "payments": [
        {"account_id": cash, "amount": 5000, "cash_tendered": 4999.5}]}, headers=H)
    assert r.status_code == 400, r.text
    assert "(4,999.50) is less than the 5,000" in r.json()["detail"], r.text


@pytest.mark.asyncio
async def test_closing_a_cashbox_that_holds_money_shows_whole_amount(client, db):
    H, _org, cid = await _shop(client, db)
    acc = await _box(client, H, "Till", "cash")
    oid = await _job(client, H, cid, 300)
    assert (await client.post(f"/api/cash/orders/{oid}/pay", json={"method": "cash", "account_id": acc,
                                                                    "amount": 300}, headers=H)).status_code in (200, 201)
    r = await client.delete(f"/api/cash/accounts/{acc}", headers=H)
    assert r.status_code == 409 and "still holds 300. Transfer" in r.json()["detail"], r.text
