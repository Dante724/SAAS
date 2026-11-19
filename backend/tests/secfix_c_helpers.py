"""Shared setup for the security fix wave PR C1 tests (money at the till): a shop, staff in roles
with exact rights, a PIN, cashboxes, paid and closed jobs, invoices and credit notes."""
import uuid

from sqlalchemy import select

PW = "pw-test-12345"
GOOD_PIN = "4826"


async def shop(client, name="C1 Co"):
    """A fresh shop: (owner headers, org_id, location_id)."""
    r = await client.post("/api/auth/register", json={
        "org_name": name, "name": "Owner", "email": f"c1-{uuid.uuid4().hex[:8]}@t.dev", "password": PW})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    loc = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    return H, r.json()["org_id"], loc


async def role(db, org_id, name="Desk", cap=None, **perms):
    """An explicit (default-deny) role holding exactly `perms`."""
    from backend.models import Role
    r = Role(org_id=org_id, name=f"{name} {uuid.uuid4().hex[:4]}", perms_explicit=True,
             permissions={k: bool(v) for k, v in perms.items()}, max_discount_pct=cap)
    db.add(r)
    await db.commit()
    return r.id


async def staff(client, H, role_id, *, pin=None, name="Staff", location_id=None):
    """A person in a role, signed in: (headers, employee_id)."""
    email = f"st-{uuid.uuid4().hex[:8]}@t.dev"
    body = {"name": name, "email": email, "password": PW, "role_id": role_id}
    if location_id:
        body["location_id"] = location_id
    r = await client.post("/api/staff/employees", json=body, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert tok.status_code == 200, tok.text
    S = {"Authorization": f"Bearer {tok.json()['access_token']}"}
    if pin:
        r = await client.post("/api/auth/pin", json={"pin": pin, "password": PW}, headers=S)
        assert r.status_code == 200, r.text
    return S, (await client.get("/api/auth/me", headers=S)).json()["id"]


async def owner_pin(client, H, pin=GOOD_PIN):
    r = await client.post("/api/auth/pin", json={"pin": pin, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return (await client.get("/api/auth/me", headers=H)).json()["id"]


async def account(client, H, name, option="cash", **extra):
    r = await client.post("/api/cash/accounts", json={"name": name, "payment_option": option, **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def balance(client, H, aid):
    return next(a for a in (await client.get("/api/cash/accounts", headers=H)).json()["items"]
                if a["id"] == aid)["balance"]


async def product(client, H, loc, price=30.0, cost=10.0, qty=10, name="Cable"):
    pid = (await client.post("/api/inventory/parts", headers=H, json={
        "name": name, "sku": "C1-" + uuid.uuid4().hex[:6], "sell_price": price, "cost_price": cost})).json()["id"]
    if qty:
        r = await client.post(f"/api/inventory/parts/{pid}/adjust", headers=H,
                              json={"location_id": loc, "qty": qty, "movement_type": "receive"})
        assert r.status_code in (200, 201), r.text
    return pid


async def on_hand(db, pid, loc):
    from backend.services import stock_rows
    db.expire_all()
    return float((await stock_rows.totals(db, pid, loc))[0])


async def sales_count(db, org_id):
    from sqlalchemy import func

    from backend.models import Sale
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(Sale).where(Sale.org_id == org_id))).scalar()


async def status_key(client, H, group):
    sts = (await client.get("/api/statuses", headers=H)).json()
    for s in (sts.get("items", sts) if isinstance(sts, dict) else sts):
        if s.get("status_group") == group:
            return s["key"]


async def job(client, H, loc, amount=100.0, client_id=None):
    """A job with one service line: (order_id, client_id)."""
    cid = client_id or (await client.post("/api/clients", json={"name": "Cara"}, headers=H)).json()["id"]
    o = (await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x"},
                           headers=H)).json()
    r = await client.post(f"/api/orders/{o['id']}/lines", json={
        "kind": "service", "line_type": "labour", "description": "Repair", "qty": 1, "unit_price": amount},
        headers=H)
    assert r.status_code in (200, 201), r.text
    return o["id"], cid


async def pay(client, H, oid, acc, amount, method="cash"):
    r = await client.post(f"/api/cash/orders/{oid}/pay", json={"method": method, "account_id": acc,
                                                               "amount": amount}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()


async def close(client, H, oid):
    r = await client.patch(f"/api/orders/{oid}/status", json={"status": await status_key(client, H, "closed")},
                           headers=H)
    assert r.status_code == 200, r.text


async def invoice_of(db, oid):
    from backend.models import Invoice
    db.expire_all()
    return (await db.execute(select(Invoice.id).where(Invoice.order_id == oid)
                             .order_by(Invoice.created_at))).scalars().first()


async def credit_note(client, H, cid, iid, amount):
    cn = await client.post("/api/finance/credit-notes", headers=H, json={
        "client_id": cid, "invoice_id": iid, "reason": "Goodwill",
        "lines": [{"description": "Goodwill", "qty": 1, "unit_price": amount}]})
    assert cn.status_code == 201, cn.text
    return await client.post(f"/api/finance/credit-notes/{cn.json()['id']}/issue", headers=H)


async def client_balance(db, cid):
    from backend.models import Client
    db.expire_all()
    return float((await db.execute(select(Client.balance).where(Client.id == cid))).scalar() or 0)


def code_of(r):
    d = r.json().get("detail")
    return d.get("code") if isinstance(d, dict) else None
