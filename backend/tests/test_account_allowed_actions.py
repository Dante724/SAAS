"""Audit bug (Dec 22): a cashbox's "Access" tab (Settings › Cash accounts) showed six ticks, but
nothing saved them and nothing obeyed them. Now each cashbox keeps its allowed actions:

- income / expense: manual money in or out of this cashbox
- transfer_in / transfer_out: a transfer into or out of it
- balance / transactions: staff who don't set up cashboxes see its balance and its rows only when
  ticked (whoever manages cashboxes always sees them, or nobody could fix the setting)

A cashbox saved before this has no list and allows everything, as before.
"""
import uuid

import pytest

ALL = ["balance", "transactions", "income", "transfer_in", "expense", "transfer_out"]


async def _staff(client, H, perms):
    rid = (await client.post("/api/settings/rbac/roles", json={
        "name": f"R-{uuid.uuid4().hex[:4]}", "permissions": perms}, headers=H)).json()["id"]
    email = f"aa-{uuid.uuid4().hex[:8]}@t.dev"
    r = await client.post("/api/staff/employees", json={
        "name": "Tm", "email": email, "password": "pw-test-12345", "role_id": rid}, headers=H)
    assert r.status_code == 201, r.text
    tok = await client.post("/api/auth/token", data={"username": email, "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


async def _box(client, h, name, actions=None):
    body = {"name": name, "payment_option": "cash", "is_company": True}
    if actions is not None:
        body["allowed_actions"] = actions
    r = await client.post("/api/cash/accounts", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _txn(client, h, acc, kind, amount=10):
    return await client.post("/api/cash/transactions",
                             json={"account_id": acc, "txn_type": kind, "amount": amount}, headers=h)


@pytest.mark.asyncio
async def test_actions_are_saved_and_read_back(client, tenant):
    a = await _box(client, tenant, "Safe", ["balance", "income"])
    assert a["allowed_actions"] == ["balance", "income"]
    r = await client.put(f"/api/cash/accounts/{a['id']}", json={
        "name": "Safe", "payment_option": "cash", "is_company": True,
        "allowed_actions": ["transactions", "expense"]}, headers=tenant)
    assert r.status_code == 200, r.text
    listed = {x["id"]: x for x in (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]}
    assert listed[a["id"]]["allowed_actions"] == ["transactions", "expense"]


@pytest.mark.asyncio
async def test_an_old_cashbox_allows_everything(client, tenant):
    a = await _box(client, tenant, "Old till")          # no list sent, like every cashbox until now
    assert a["allowed_actions"] == ALL
    assert (await _txn(client, tenant, a["id"], "income")).status_code == 201
    assert (await _txn(client, tenant, a["id"], "expense")).status_code == 201


@pytest.mark.asyncio
async def test_unknown_action_is_refused(client, tenant):
    r = await client.post("/api/cash/accounts", json={
        "name": "X", "payment_option": "cash", "allowed_actions": ["income", "launch"]}, headers=tenant)
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_income_and_expense_follow_the_ticks(client, tenant):
    a = await _box(client, tenant, "In only", ["balance", "transactions", "income"])
    assert (await _txn(client, tenant, a["id"], "income")).status_code == 201
    r = await _txn(client, tenant, a["id"], "expense")
    assert r.status_code == 403, r.text
    assert "expense" in r.json()["detail"].lower()
    b = await _box(client, tenant, "Out only", ["expense"])
    assert (await _txn(client, tenant, b["id"], "income")).status_code == 403


@pytest.mark.asyncio
async def test_transfers_follow_the_ticks(client, tenant):
    src = await _box(client, tenant, "No out", ["income", "transfer_in"])
    dst = await _box(client, tenant, "No in", ["income", "transfer_out"])
    await _txn(client, tenant, src["id"], "income", 100)
    await _txn(client, tenant, dst["id"], "income", 100)
    out = await client.post("/api/cash/transfer", json={
        "from_account_id": src["id"], "to_account_id": dst["id"], "amount": 5}, headers=tenant)
    assert out.status_code == 403, out.text          # src can't send, dst can't receive
    back = await client.post("/api/cash/transfer", json={
        "from_account_id": dst["id"], "to_account_id": src["id"], "amount": 5}, headers=tenant)
    assert back.status_code == 201, back.text        # dst may send, src may receive


@pytest.mark.asyncio
async def test_staff_see_balance_and_rows_only_when_ticked(client, tenant):
    hidden = await _box(client, tenant, "Owner safe", ["income"])
    shown = await _box(client, tenant, "Front till", ALL)
    await _txn(client, tenant, hidden["id"], "income", 70)
    await _txn(client, tenant, shown["id"], "income", 30)
    staff = await _staff(client, tenant, {"can_view_finance": True})

    items = {x["id"]: x for x in (await client.get("/api/cash/accounts", headers=staff)).json()["items"]}
    assert "balance" not in items[hidden["id"]]
    assert items[shown["id"]]["balance"] == 30

    assert (await client.get(f"/api/cash/transactions?account_id={hidden['id']}", headers=staff)).status_code == 403
    rows = (await client.get("/api/cash/transactions?limit=200", headers=staff)).json()["items"]
    ids = {r["account_id"] for r in rows}
    assert hidden["id"] not in ids and shown["id"] in ids

    # whoever sets up cashboxes still sees everything
    own = {x["id"]: x for x in (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]}
    assert own[hidden["id"]]["balance"] == 70
    assert (await client.get(f"/api/cash/transactions?account_id={hidden['id']}", headers=tenant)).status_code == 200
