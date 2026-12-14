"""A credit note on an invoice that bills no job. Nothing reaches the customer's ledger for such
an invoice until it is paid (ledger.charge_jobless_invoice_money), so a credit note that lowers
what the invoice still owes must not also add that amount to the customer's credit: only the part
beyond what is still owed (money already paid for it) becomes credit. Cancelling the note takes
back exactly what it gave."""
import pytest


async def _setup(client, h, paid):
    cid = (await client.post("/api/clients", json={"name": "Jobless"}, headers=h)).json()["id"]
    till = (await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"},
                              headers=h)).json()["id"]
    r = await client.post("/api/finance/invoices", headers=h, json={
        "client_id": cid, "lines": [{"description": "Repair", "qty": 1, "unit_price": 100}]})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    if paid:
        r = await client.post(f"/api/finance/invoices/{iid}/pay",
                              json={"method": "cash", "amount": paid, "account_id": till}, headers=h)
        assert r.status_code == 200, r.text
    return cid, iid, till


async def _note(client, h, cid, iid, amount):
    r = await client.post("/api/finance/credit-notes", headers=h, json={
        "client_id": cid, "invoice_id": iid, "reason": "Goodwill",
        "lines": [{"description": "Goodwill", "qty": 1, "unit_price": amount}]})
    assert r.status_code == 201, r.text
    cn = r.json()["id"]
    r = await client.post(f"/api/finance/credit-notes/{cn}/issue", headers=h)
    assert r.status_code == 200, r.text
    return cn


async def _state(client, h, cid, iid):
    bal = (await client.get(f"/api/clients/{cid}/balance", headers=h)).json()["balance"]
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=h)).json()
    owed = max(0.0, float(inv["total"]) - float(inv["amount_paid"]) - float(inv.get("credited") or 0))
    return float(bal), owed


@pytest.mark.asyncio
@pytest.mark.parametrize("paid, balance_after, owed_after", [
    (0, 0, 70),         # nothing paid: the invoice owes 70, no credit on top
    (50, 0, 20),        # 50 paid: owes 20, still no credit
    (100, -30, 0),      # paid in full: the 30 comes back as credit, once
])
async def test_a_credit_note_on_a_jobless_invoice_credits_once(client, tenant, paid, balance_after, owed_after):
    cid, iid, till = await _setup(client, tenant, paid)
    cn = await _note(client, tenant, cid, iid, 30)
    assert await _state(client, tenant, cid, iid) == (pytest.approx(balance_after), pytest.approx(owed_after))
    # paying what the invoice still owes leaves the customer square
    if owed_after:
        r = await client.post(f"/api/finance/invoices/{iid}/pay",
                              json={"method": "cash", "amount": owed_after, "account_id": till}, headers=tenant)
        assert r.status_code == 200, r.text
        assert await _state(client, tenant, cid, iid) == (pytest.approx(0), pytest.approx(0))
    # cancelling the note takes back what it gave: what was paid stands, the rest is owed again
    assert (await client.post(f"/api/finance/credit-notes/{cn}/cancel", headers=tenant)).status_code == 200
    bal, owed = await _state(client, tenant, cid, iid)
    assert (bal, owed) == (pytest.approx(0), pytest.approx(100 - paid - owed_after))
