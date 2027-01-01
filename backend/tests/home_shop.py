"""A small shop for the Home tests, written straight to the database at a fixed moment: nothing here
depends on the day, hour or zone the tests run in."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.models import (
    Account,
    Client,
    Employee,
    Invoice,
    Location,
    Order,
    OrderLine,
    OrderStatusLog,
    Organisation,
    Payment,
    Role,
)
from backend.services.auth import hash_password

# a Wednesday, noon in Los Angeles
NOW = datetime(2026, 6, 10, 19, 0)
TZ = "America/Los_Angeles"
PW = "pw-home-shop-12345"


def freeze(monkeypatch, at: datetime = NOW):
    """Stop the clock every date rule reads (services/dates) at `at` (naive UTC)."""
    monkeypatch.setattr("backend.services.dates._clock", lambda: at.replace(tzinfo=timezone.utc))


class Shop:
    def __init__(self, client, db, owner):
        self.client, self.db, self.owner = client, db, owner

    async def open(self, tz: str = TZ):
        me = (await self.client.get("/api/auth/me", headers=self.owner)).json()
        self.org_id, self.owner_id = me["org_id"], me["id"]
        org = (await self.db.execute(select(Organisation).where(Organisation.id == self.org_id))).scalar_one()
        org.timezone = tz
        self.main = (await self.db.execute(select(Location.id).where(
            Location.org_id == self.org_id).order_by(Location.created_at))).scalars().first()
        await self.db.commit()
        await self.client.get("/api/statuses", headers=self.owner)        # the default statuses
        return self

    async def add(self, *rows):
        self.db.add_all(rows)
        await self.db.commit()
        return rows[0].id

    async def branch(self, name: str, tz: str = "UTC") -> str:
        return await self.add(Location(org_id=self.org_id, name=name, timezone=tz))

    async def customer(self, name: str = "Cy") -> str:
        return await self.add(Client(org_id=self.org_id, name=name))

    async def job(self, *, at: str = None, price: float = 0, status: str = "new", client_id=None, **kw) -> str:
        """A work order; `price` adds one untaxed line of that much."""
        made = kw.pop("created_at", NOW - timedelta(days=1))
        if kw.get("is_estimate") and status in ("est_sent", "est_pending"):
            kw.setdefault("estimate_shared_revision", 1)      # as moving it there by hand records
        o = Order(org_id=self.org_id, order_number=f"H-{uuid.uuid4().hex[:6]}", location_id=at or self.main,
                  status=status, created_at=made, total=price, client_id=client_id,
                  **{"complaint": "x", "is_estimate": False, "archived": False, "status_entered_at": made, **kw})
        self.db.add(o)
        await self.db.flush()
        if price:
            self.db.add(OrderLine(org_id=self.org_id, order_id=o.id, line_type="labour", kind="service",
                                  description="Fix", qty=1, unit_price=price, total=price))
        await self.db.commit()
        return o.id

    async def line(self, order_id: str, name: str, price: float, *, part: bool = False, tax: float = 0, **kw):
        """One more line on a job, `price` before tax; the job's total follows."""
        gross = price * (1 + tax / 100)
        (await self.db.get(Order, order_id)).total += gross
        return await self.add(OrderLine(**{
            "org_id": self.org_id, "order_id": order_id, "line_type": "part" if part else "labour",
            "kind": "product" if part else "service", "description": name, "qty": 1, "unit_price": price,
            "tax_rate": tax, "total": gross, **kw}))

    async def finished(self, when: datetime = NOW - timedelta(hours=1), **kw) -> str:
        return await self.job(status=kw.pop("status", "done"), closed_at=when, **kw)

    async def invoice(self, *, order_id=None, total: float = 100, due=NOW - timedelta(days=2), status="issued", **kw):
        """Made and sent just now unless told otherwise: a job earns on the day it is first billed or
        closed, whichever comes first (services/revenue)."""
        return await self.add(Invoice(org_id=self.org_id, invoice_number=f"I-{uuid.uuid4().hex[:6]}", status=status,
                                      order_id=order_id, total=total, due_at=due,
                                      **{"created_at": NOW, "sent_at": NOW, "amount_paid": 0, "credited": 0, **kw}))

    async def pay(self, amount: float, *, order_id=None, invoice_id=None, when=NOW - timedelta(hours=1), **kw):
        return await self.add(Payment(org_id=self.org_id, order_id=order_id, invoice_id=invoice_id, amount=amount,
                                      paid_at=when, **{"method": "cash", "kind": "payment", **kw}))

    async def cashbox(self, **kw) -> str:
        return await self.add(Account(org_id=self.org_id, **{"name": f"Till {uuid.uuid4().hex[:4]}",
                                                             "payment_option": "cash", "balance": 0, **kw}))

    async def person(self, *, name: str = "Pat", **role):
        """(headers, employee id) of a teammate whose role is `role`."""
        r = Role(org_id=self.org_id, name=f"R-{uuid.uuid4().hex[:6]}", perms_explicit=True,
                 **{"permissions": {}, **role})
        self.db.add(r)
        await self.db.flush()
        email = f"p-{uuid.uuid4().hex[:8]}@home.test"
        eid = await self.add(Employee(org_id=self.org_id, role_id=r.id, name=name, email=email,
                                      password_hash=hash_password(PW), active=True))
        tok = (await self.client.post("/api/auth/token", data={"username": email, "password": PW})).json()
        return {"Authorization": f"Bearer {tok['access_token']}"}, eid

    async def get(self, url: str, H=None, status: int = 200):
        r = await self.client.get(url, headers=H or self.owner)
        assert r.status_code == status, f"{url}: {r.status_code} {r.text[:300]}"
        assert "/api/home/" not in url or '"error":true' not in r.text, r.text       # a figure that failed
        return r.json()

    async def moves(self, order_id: str, *steps):
        """The job's status history: (when, from, to) each."""
        await self.add(*[OrderStatusLog(order_id=order_id, org_id=self.org_id, changed_at=at, from_status=a,
                                        to_status=b) for at, a, b in steps])

    async def home(self, H=None, q: str = ""):
        return await self.get("/api/reports/company-dashboard" + q, H)

    async def feed(self, H=None, q: str = "") -> dict:
        return {i["key"]: i for i in (await self.get("/api/reports/home-feed" + q, H))["items"]}
