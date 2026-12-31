"""392: a role with the profit right but NOT the purchase-price right sees Gross profit in the
sold-products and provided-services reports, but never the Cost or Markup % columns (markup = profit
÷ cost, which would hand back the cost). The rule lives in reports.COLUMN_PERMS and is applied by
_redact_columns to all three delivery paths — the on-screen run, the XLSX export and the CSV export —
so this checks every one.
"""
import csv
import io

import openpyxl
import pytest
from sqlalchemy import select

from backend.models import Employee, Organisation, Role
from backend.services.auth import hash_password

pytestmark = pytest.mark.asyncio


async def _cols_run(client, h, key):
    r = await client.get(f"/api/reports/run/{key}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["columns"]


async def _cols_csv(client, h, key):
    r = await client.get(f"/api/reports/export-csv/{key}", headers=h)
    assert r.status_code == 200, r.text
    return next(csv.reader(io.StringIO(r.text.splitlines()[0])))


async def _cols_xlsx(client, h, key):
    r = await client.get(f"/api/reports/export/{key}", headers=h)
    assert r.status_code == 200, r.text
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    for row in ws.iter_rows(values_only=True):
        if row and "Revenue" in row:
            return [c for c in row if c is not None]
    raise AssertionError("no header row in the XLSX export")


async def test_profit_but_no_price_role_gets_no_cost_or_markup_columns(client, tenant, db):
    org = (await db.execute(select(Organisation))).scalars().first()
    admin = (await db.execute(select(Employee).where(Employee.org_id == org.id))).scalars().first()
    # default-allow role with ONLY the purchase-price right denied: it keeps profit + export rights
    role = Role(org_id=org.id, name="ProfitNoPrice", permissions={"can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    db.add(Employee(org_id=org.id, location_id=admin.location_id, role_id=role.id, name="PnP",
                    email="pnp@rep.test", password_hash=hash_password("pw-rep-123456"), active=True))
    await db.commit()
    tok = (await client.post("/api/auth/token", data={"username": "pnp@rep.test", "password": "pw-rep-123456"})).json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}

    for key in ("sold_products", "provided_services"):
        for where, cols in (("run", await _cols_run(client, h, key)),
                            ("csv", await _cols_csv(client, h, key)),
                            ("xlsx", await _cols_xlsx(client, h, key))):
            assert "Cost" not in cols, (key, where, cols)
            assert "Markup %" not in cols, (key, where, cols)
            assert "Gross profit" in cols, (key, where, cols)   # the profit right still shows profit
            assert "Revenue" in cols, (key, where, cols)
