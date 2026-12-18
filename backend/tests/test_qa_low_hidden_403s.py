"""QA low #10: limited roles got 403s nobody saw on screens they may open: the morning brief (only
for the people the owner chose) and the currency list (job and customer forms need it). Both now
answer quietly, without showing anything the caller may not see."""
import pytest

from backend.tests import secfix_c_helpers as C
from backend.tests.test_sense_sprint1 import _register, _staff


@pytest.mark.asyncio
async def test_brief_for_someone_not_chosen_is_off_not_refused(client):
    H, _ = await _register(client)
    T = await _staff(client, H, {"can_view_finance": False, "can_create_tickets": True})
    r = await client.get("/api/sense/brief", headers=T)
    assert r.status_code == 200, r.text
    assert r.json() == {"enabled": False}


@pytest.mark.asyncio
async def test_currency_list_is_readable_without_finance_but_hides_account_use(client, db):
    H, org, loc = await C.shop(client)
    base = (await client.get("/api/finance/currencies", headers=H)).json()["base"]["code"]
    sec = "EUR" if base != "EUR" else "GBP"
    assert (await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": 1.1})).status_code == 201
    rid = await C.role(db, org, "Desk", can_view_finance=False, can_create_tickets=True)
    D, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.get("/api/finance/currencies", headers=D)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["base"]["code"] == base
    assert [(i["code"], i["rate"]) for i in body["items"]] == [(sec, 1.1)]
    assert all("in_use" not in i for i in body["items"])         # which cashboxes hold it: finance only
    # finance roles still see it; changing and the rate history stay locked
    assert "in_use" in (await client.get("/api/finance/currencies", headers=H)).json()["items"][0]
    cid = body["items"][0]["id"]
    assert (await client.get(f"/api/finance/currencies/{cid}/history", headers=D)).status_code == 403
    assert (await client.patch(f"/api/finance/currencies/{cid}", headers=D, json={"rate": 9})).status_code == 403
