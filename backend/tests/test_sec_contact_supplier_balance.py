"""392 — supplier debt must not leak through a supplier's linked contact.

A supplier's balance (what the shop owes) mirrors onto its linked contact's balance and ledger. That
is supplier money: visible with the purchase-price OR the finance right, hidden from a role with
neither (even one that can open contacts). An ordinary customer's balance is contact money and never
changes for anyone. Checked across every contact exit that carries the figure: the list, the detail,
the balance/ledger route, the CSV export and the merge preview.
"""
import csv
import io

import pytest

from backend.services.permissions import ALL_CODES
from backend.tests.test_sec_cost_leak_sweep import _login

pytestmark = pytest.mark.asyncio

_SUP_BAL = -9200.0      # the contact mirror of a 9200 supplier debt (negative = we owe)
_CUST_BAL = 500.0       # an ordinary customer who owes the shop


async def _seed(client, tenant, db):
    from datetime import datetime

    from backend.models import Client, ClientLedgerEntry, Supplier
    org = (await client.get("/api/auth/me", headers=tenant)).json()["org_id"]
    now = datetime.utcnow()
    sup_c = Client(org_id=org, name="Acme Parts", is_supplier=True, balance=_SUP_BAL, created_at=now)
    db.add(sup_c)
    await db.flush()
    db.add(Supplier(org_id=org, name="Acme Parts", client_id=sup_c.id, balance=9200, currency="₹", lead_days=3))
    db.add(ClientLedgerEntry(org_id=org, client_id=sup_c.id, entry_type="po", amount=-9200,
                             note="PO on credit", ref_type="po", created_at=now))
    cust = Client(org_id=org, name="Jane Customer", balance=_CUST_BAL, created_at=now)
    db.add(cust)
    await db.commit()
    return org, sup_c.id, cust.id


def _base_perms():
    # client info + export + delete + asset-info + record-payment so a role can reach every exit
    # under test (list, CSV, merge preview, the asset page, posting a balance movement). Correcting a
    # supplier's balance settles their bill, so it needs the right to record expenses too.
    return {"can_view_client_info": True, "can_export_clients": True, "can_delete_clients": True,
            "can_view_asset_info": True, "can_make_client_payments": True,
            "can_create_expenses": True}


async def _roles(client, db, org):
    base = _base_perms()
    return {
        "neither": await _login(client, db, org, "neither", base),
        "finance": await _login(client, db, org, "finance", {**base, "can_view_finance": True}),
        "price": await _login(client, db, org, "price", {**base, "can_view_purchase_price": True}),
    }


def _row(items, cid):
    return next(it for it in items if it["id"] == cid)


async def test_contact_list_hides_supplier_mirror_balance(client, tenant, db):
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)

    for who, h in roles.items():
        items = (await client.get("/api/clients?limit=200", headers=h)).json()["items"]
        sup, cust = _row(items, sup_id), _row(items, cust_id)
        assert cust["balance"] == _CUST_BAL, f"{who}: an ordinary customer balance changed"
        if who == "neither":
            assert sup["balance"] is None, "supplier debt leaked to a neither-right role (list)"
        else:
            assert sup["balance"] == _SUP_BAL, f"{who} should see the supplier balance in the list"

    # the owner sees it too
    owner_items = (await client.get("/api/clients?limit=200", headers=tenant)).json()["items"]
    assert _row(owner_items, sup_id)["balance"] == _SUP_BAL


async def test_contact_detail_hides_mirror_and_supplier_facet(client, tenant, db):
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)

    for who, h in roles.items():
        sup = (await client.get(f"/api/clients/{sup_id}", headers=h)).json()
        cust = (await client.get(f"/api/clients/{cust_id}", headers=h)).json()
        assert cust["balance"] == _CUST_BAL, f"{who}: ordinary customer balance changed (detail)"
        if who == "neither":
            assert sup["balance"] is None, "supplier mirror balance leaked (detail)"
            assert (sup.get("supplier") or {}).get("balance") is None, "supplier facet balance leaked (detail)"
        else:
            assert sup["balance"] == _SUP_BAL
            assert sup["supplier"]["balance"] == 9200.0


async def test_contact_balance_route_hides_ledger_for_supplier(client, tenant, db):
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)

    for who, h in roles.items():
        sup = (await client.get(f"/api/clients/{sup_id}/balance", headers=h)).json()
        cust = (await client.get(f"/api/clients/{cust_id}/balance", headers=h)).json()
        assert cust["balance"] == _CUST_BAL, f"{who}: ordinary customer balance changed (ledger)"
        if who == "neither":
            assert sup["balance"] is None, "supplier balance leaked via the ledger route"
            assert sup["entries"] == [], "supplier ledger entries leaked to a neither-right role"
        else:
            assert sup["balance"] == _SUP_BAL
            assert len(sup["entries"]) >= 1, f"{who} should see the supplier ledger entries"


async def test_contact_csv_blanks_supplier_balance(client, tenant, db):
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)

    def _by_name(text):
        rows = list(csv.reader(io.StringIO(text)))
        head = rows[0]
        bi, ni = head.index("balance"), head.index("name")
        return {r[ni]: r[bi] for r in rows[1:]}

    neither = _by_name((await client.get("/api/clients/export/csv", headers=roles["neither"])).text)
    assert neither["Acme Parts"] == "", "supplier balance leaked into the CSV for a neither-right role"
    assert neither["Jane Customer"] != "", "an ordinary customer balance was wrongly blanked in the CSV"

    finance = _by_name((await client.get("/api/clients/export/csv", headers=roles["finance"])).text)
    assert finance["Acme Parts"] not in ("", "0", "0.00"), "finance should see the supplier balance in the CSV"


async def test_merge_preview_hides_supplier_balance(client, tenant, db):
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)
    body = {"target_id": cust_id, "source_ids": [sup_id]}   # merge the supplier contact into the customer

    nei = (await client.post("/api/clients/merge/preview", headers=roles["neither"], json=body)).json()
    assert nei["target"]["balance"] == _CUST_BAL, "ordinary target balance changed in the merge preview"
    assert nei["sources"][0]["balance"] is None, "supplier source balance leaked in the merge preview"
    assert nei["result_balance"] is None, "merge result leaked the hidden supplier balance through the total"

    fin = (await client.post("/api/clients/merge/preview", headers=roles["finance"], json=body)).json()
    assert fin["sources"][0]["balance"] == _SUP_BAL, "finance should see the supplier balance in the preview"
    assert fin["result_balance"] == _CUST_BAL + _SUP_BAL


async def test_asset_owner_balance_hidden_for_supplier(client, tenant, db):
    """GET /api/assets/{id} shows the owner's balance inline. When the owner is a supplier it's
    supplier money (hidden from a neither-right role); and it's contact info, hidden without that right."""
    from datetime import datetime

    from backend.models import Device
    org, sup_id, cust_id = await _seed(client, tenant, db)
    now = datetime.utcnow()
    dev_sup = Device(org_id=org, client_id=sup_id, owner_type="client", created_at=now)
    dev_cust = Device(org_id=org, client_id=cust_id, owner_type="client", created_at=now)
    db.add_all([dev_sup, dev_cust])
    await db.commit()
    roles = await _roles(client, db, org)

    for who, h in roles.items():
        sup_a = (await client.get(f"/api/assets/{dev_sup.id}", headers=h)).json()
        cust_a = (await client.get(f"/api/assets/{dev_cust.id}", headers=h)).json()
        assert cust_a["client_balance"] == _CUST_BAL, f"{who}: an ordinary owner balance changed (asset)"
        if who == "neither":
            assert sup_a["client_balance"] is None, "supplier owner balance leaked via the asset page"
        else:
            assert sup_a["client_balance"] == _SUP_BAL

    # a role that can open assets but has no contact-info right sees no owner balance at all
    no_info = await _login(client, db, org, "noinfo", {"can_view_asset_info": True})
    ni = (await client.get(f"/api/assets/{dev_cust.id}", headers=no_info)).json()
    assert ni["client_balance"] is None, "the owner balance showed without the contact-info right"


async def test_move_balance_return_hidden_for_supplier(client, tenant, db):
    """POST /api/clients/{id}/balance returns the new balance; for a supplier-linked contact it's
    supplier money. The route nulls it for a neither-right viewer (so a replay is gated by the caller
    too, not by who first recorded it)."""
    org, sup_id, cust_id = await _seed(client, tenant, db)
    roles = await _roles(client, db, org)

    # Distinct amounts so the "same movement twice in a few seconds" double-click guard never fires.
    for i, (who, h) in enumerate(roles.items()):
        r = await client.post(f"/api/clients/{sup_id}/balance", headers=h,
                              json={"kind": "adjustment", "amount": 10 + i})
        assert r.status_code < 400, (who, r.text)
        bal = r.json().get("balance")
        if who == "neither":
            assert bal is None, "move_balance returned a supplier balance to a neither-right role"
        else:
            assert bal is not None, f"{who} should get the balance back"

    rc = await client.post(f"/api/clients/{cust_id}/balance", headers=roles["neither"],
                           json={"kind": "adjustment", "amount": 10})
    assert rc.json().get("balance") is not None, "an ordinary customer's returned balance was wrongly hidden"
