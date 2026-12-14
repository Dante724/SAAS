"""A stock posting, a bulk posting commit, a supplier return and a write-off sent twice with the
same Idempotency-Key (a double click, or a retry after a lost answer) move stock once and the
retry gets the first answer back. A new key is a new document, so a second real posting works."""
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import PurchaseReturn, WriteOff
from backend.tests.test_qa_f2_stock import _on_hand
from backend.tests.test_writeoff_edit_restores_layers import _loc, _part, _receive

pytestmark = pytest.mark.asyncio


def _key():
    return {"Idempotency-Key": str(uuid.uuid4())}


async def _twice(client, h, path, body, ok=201):
    key = _key()
    a = await client.post(path, json=body, headers={**h, **key})
    b = await client.post(path, json=body, headers={**h, **key})
    assert (a.status_code, b.status_code) == (ok, ok), (a.text, b.text)
    assert a.json() == b.json()
    c = await client.post(path, json=body, headers={**h, **_key()})     # a genuine second one
    assert c.status_code == ok, c.text
    return a.json(), c.json()


async def test_a_repeated_posting_receives_once(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    await _twice(client, tenant, "/api/inventory/postings",
                 {"location_id": loc, "lines": [{"part_id": pid, "qty": 3, "purchase_price": 10}]})
    assert await _on_hand(db, pid) == 6


async def test_a_repeated_posting_commit_receives_once(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    await _twice(client, tenant, "/api/inventory/postings/commit",
                 {"location_id": loc, "rows": [{"part_id": pid, "qty": 4, "purchase_price": 10}]})
    assert await _on_hand(db, pid) == 8


async def test_a_repeated_supplier_return_takes_stock_once(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    assert (await _receive(client, tenant, loc, pid, 10, 4)).status_code == 200
    a, c = await _twice(client, tenant, "/api/stock-docs/returns", {"location_id": loc, "lines": [{"part_id": pid, "qty": 2}]})
    assert a["id"] != c["id"]
    assert await _on_hand(db, pid) == 6
    db.expire_all()
    assert (await db.execute(select(func.count()).select_from(PurchaseReturn).where(
        PurchaseReturn.id.in_([a["id"], c["id"]])))).scalar_one() == 2


async def test_a_repeated_write_off_takes_stock_once(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    assert (await _receive(client, tenant, loc, pid, 10, 4)).status_code == 200
    a, c = await _twice(client, tenant, "/api/stock-docs/write-offs", {"location_id": loc, "lines": [{"part_id": pid, "qty": 3}]})
    assert await _on_hand(db, pid) == 4
    db.expire_all()
    assert (await db.execute(select(func.count()).select_from(WriteOff).where(
        WriteOff.id.in_([a["id"], c["id"]])))).scalar_one() == 2


async def test_the_same_key_with_a_different_body_is_refused(client, tenant, db):
    loc, pid = await _loc(client, tenant), await _part(client, tenant)
    key = _key()
    body = {"location_id": loc, "lines": [{"part_id": pid, "qty": 1, "purchase_price": 10}]}
    assert (await client.post("/api/inventory/postings", json=body, headers={**tenant, **key})).status_code == 201
    body["lines"][0]["qty"] = 5
    r = await client.post("/api/inventory/postings", json=body, headers={**tenant, **key})
    assert r.status_code == 422, r.text
    assert await _on_hand(db, pid) == 1
