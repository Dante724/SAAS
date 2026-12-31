"""A recommendation's price is shown to the roles that see item prices. Everyone else can still add,
change, send and remove one, and the price stays what it was."""
import pytest
from sqlalchemy import select

from backend.models import Recommendation
from backend.tests import secfix_c_helpers as C

pytestmark = pytest.mark.asyncio
RIGHTS = dict(can_recommend=True, can_publish_recommend=True, can_approve_rec_for_customer=True, can_edit_tickets=True,
              can_view_all_orders=True)
PRICE_KEYS = {"unit_price", "line_total"}


async def _setup(client, db):
    H, org, loc = await C.shop(client)
    oid, cid = await C.job(client, H, loc)
    S, _ = await C.staff(client, H, await C.role(db, org, **RIGHTS), location_id=loc)
    return H, S, org, loc, oid, cid


async def _add(client, H, oid, **kw):
    r = await client.post(f"/api/orders/{oid}/recommendations", json={"title": "New battery", **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


async def _price(db, rid):
    db.expire_all()
    return float((await db.execute(select(Recommendation.unit_price).where(Recommendation.id == rid))).scalar())


async def _list(client, H, oid):
    r = await client.get(f"/api/orders/{oid}/recommendations", headers=H)
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def test_no_reply_carries_the_price_to_a_role_without_prices(client, db):
    H, S, _, _, oid, _ = await _setup(client, db)
    rid = (await _add(client, H, oid, unit_price=3500, qty=2))["id"]
    base = f"/api/orders/{oid}/recommendations"
    replies = [*(await _list(client, S, oid)),
               (await client.patch(f"{base}/{rid}", json={"urgency": "now"}, headers=S)).json(),
               (await client.post(f"{base}/{rid}/publish", json={}, headers=S)).json(),
               (await client.post(f"{base}/{rid}/unpublish", json={}, headers=S)).json(),
               (await client.post(f"{base}/{rid}/approve-for-customer", json={"how": "phone"}, headers=S)).json()]
    for body in replies:
        assert body["id"] == rid and body["priced"] is True
        assert not PRICE_KEYS & set(body)
    assert "3500" not in str(replies) and "7000" not in str(replies)
    owner = (await _list(client, H, oid))[0]
    assert owner["unit_price"] == 3500 and owner["line_total"] == 7000 and owner["status"] == "approved"


@pytest.mark.parametrize("sent", [{}, {"unit_price": 0}, {"unit_price": 12}])
async def test_a_save_leaves_the_price_they_are_not_shown(client, db, sent):
    H, S, _, _, oid, _ = await _setup(client, db)
    rid = (await _add(client, H, oid, unit_price=3500))["id"]
    r = await client.patch(f"/api/orders/{oid}/recommendations/{rid}", json={"note": "Swollen", "qty": 2, **sent}, headers=S)
    assert r.status_code == 200, r.text
    assert await _price(db, rid) == 3500


async def test_one_added_without_a_price_says_so_and_can_be_priced_and_removed(client, db):
    H, S, _, _, oid, _ = await _setup(client, db)
    made = await _add(client, S, oid)
    assert made["priced"] is False and not PRICE_KEYS & set(made)
    r = await client.patch(f"/api/orders/{oid}/recommendations/{made['id']}", json={"unit_price": 900}, headers=H)
    assert r.json()["unit_price"] == 900 and r.json()["priced"] is True
    r = await client.delete(f"/api/orders/{oid}/recommendations/{made['id']}", headers=S)
    assert r.status_code == 204, r.text


async def test_a_catalog_item_keeps_its_catalog_price(client, db):
    H, S, _, loc, oid, _ = await _setup(client, db)
    pid = await C.product(client, H, loc, price=45)
    made = await _add(client, S, oid, kind="product", ref_id=pid)
    assert made["priced"] is True and await _price(db, made["id"]) == 45


async def test_work_put_off_last_time_keeps_its_price(client, db):
    H, S, _, loc, oid, cid = await _setup(client, db)
    rid = (await _add(client, H, oid, unit_price=3500))["id"]
    row = (await db.execute(select(Recommendation).where(Recommendation.id == rid))).scalar_one()
    row.status, row.decline_reason = "declined", "not_now"
    await db.commit()
    later, _ = await C.job(client, H, loc, client_id=cid)
    made = await _add(client, S, later)
    assert made["priced"] is True and await _price(db, made["id"]) == 3500


async def test_another_product_brings_its_own_price(client, db):
    H, S, _, loc, oid, _ = await _setup(client, db)
    first, other = [await C.product(client, H, loc, price=n, name=f"Part {n}") for n in (45, 99)]
    base = f"/api/orders/{oid}/recommendations"
    rid = (await _add(client, H, oid, kind="product", ref_id=first, unit_price=40))["id"]
    r = await client.patch(f"{base}/{rid}", json={"ref_id": first, "kind": "product", "title": "Same one"}, headers=S)
    assert r.status_code == 200 and await _price(db, rid) == 40          # the same product keeps the price it was given
    r = await client.patch(f"{base}/{rid}", json={"ref_id": other, "title": "Other", "unit_price": 1}, headers=S)
    assert r.status_code == 200 and "unit_price" not in r.json()
    assert await _price(db, rid) == 99
    custom = (await _add(client, H, oid, unit_price=10))["id"]
    await client.patch(f"{base}/{custom}", json={"kind": "product", "ref_id": first}, headers=S)
    assert await _price(db, custom) == 45
