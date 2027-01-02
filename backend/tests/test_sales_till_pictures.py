"""The counter's pictures: small ones and the group's name in the list, the whole photo one at a time, and
what it says when the branch in the top bar can't sell."""
import base64
import io
import json

import pytest
from PIL import Image
from sqlalchemy import update

from backend.tests import secfix_c_helpers as C
from backend.tests.test_sales_till import SELL, branch, ok


def photo():
    out = io.BytesIO()
    Image.effect_noise((600, 600), 80).convert("RGB").save(out, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


async def with_photo(db, pid, **k):
    from backend.models import Part
    img = photo()
    await db.execute(update(Part).where(Part.id == pid).values(image_data=img, **k))
    await db.commit()
    return img


@pytest.mark.asyncio
async def test_the_list_carries_the_group_and_only_a_small_picture(client, db):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, qty=5)
    img = await with_photo(db, pid, category="Batteries")
    got = next(x for x in ok(await client.get("/api/sales/items", headers=H))["items"] if x["id"] == pid)
    assert got["category"] == "Batteries"
    assert got["image_data"].startswith("data:image/") and len(got["image_data"]) < len(img) / 10
    assert ok(await client.get(f"/api/sales/items/{pid}/photo", headers=H))["image_data"] == img


@pytest.mark.asyncio
async def test_tiles_get_a_sharper_photo_after_the_list(client, db):
    from backend.routers import catalog_products as cp

    def size(url):
        return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size
    H, org, loc = await C.shop(client)
    pid, other, bare = [await C.product(client, H, loc, qty=5, name=n) for n in ("Keyboard", "Glue", "Case")]
    img = await with_photo(db, pid)
    await with_photo(db, other)
    row = next(x for x in ok(await client.get("/api/sales/items", headers=H))["items"] if x["id"] == pid)

    async def photos(h, *ids):
        return ok(await client.get(f"/api/sales/items/photos?ids={','.join(ids)}", headers=h))["photos"]
    got = await photos(H, pid, other, bare, "nothing")
    assert set(got) == {pid, other}
    assert size(row["image_data"]) == (96, 96) and size(got[pid]) == (320, 320)
    assert len(got[pid]) < len(img) / 2
    assert await photos(H, pid) == {pid: got[pid]}
    # a changed photo is made again, and a full store is emptied without losing this answer
    cp._TILES.update({str(n): ((0, ""), None) for n in range(1_600)})
    await with_photo(db, pid)
    again = await photos(H, pid, other)
    assert set(again) == {pid, other} and again[pid] != got[pid] and len(cp._TILES) < 1_600
    # not another shop's, and only for who may sell
    theirs, _, _ = await C.shop(client, "Other")
    assert await photos(theirs, pid) == {}
    h, _ = await C.staff(client, H, await C.role(db, org, **{**SELL, "can_create_sales": False}), location_id=loc)
    assert (await client.get(f"/api/sales/items/photos?ids={pid}", headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_a_photo_is_shown_to_who_may_sell_in_that_shop(client, db):
    H, org, loc = await C.shop(client)
    pid, bare = await C.product(client, H, loc, qty=5), await C.product(client, H, loc, qty=5, name="Case")
    await with_photo(db, pid)
    assert (await client.get(f"/api/sales/items/{bare}/photo", headers=H)).status_code == 404
    other, _, _ = await C.shop(client, "Other")
    assert (await client.get(f"/api/sales/items/{pid}/photo", headers=other)).status_code == 404
    for perms, want in ((SELL, 200), ({**SELL, "can_create_sales": False}, 403)):
        h, _ = await C.staff(client, H, await C.role(db, org, **perms), location_id=loc)
        assert (await client.get(f"/api/sales/items/{pid}/photo", headers=h)).status_code == want
    assert (await client.get(f"/api/sales/items/{pid}/photo")).status_code == 401


@pytest.mark.asyncio
async def test_the_till_says_why_it_doesnt_sell_from_the_branch_asked_for(client, db):
    from backend.models import Location, Role
    H, org, loc = await C.shop(client)
    second = await branch(db, org, "Airport")

    async def asked(h, at):
        return ok(await client.get(f"/api/sales/till?location_id={at}", headers=h))
    assert (await asked(H, second))["not_here"] is None
    rid = await C.role(db, org, **SELL)
    h, _ = await C.staff(client, H, rid, location_id=loc)
    await db.execute(update(Role).where(Role.id == rid).values(location_scope="selected", location_ids=json.dumps([loc])))
    await db.commit()
    t = await asked(h, second)
    assert t["not_here"] == {"id": second, "name": "Airport", "closed": False} and t["location"]["id"] == loc
    await db.execute(update(Location).where(Location.id == second).values(active=False))
    await db.commit()
    t = await asked(H, second)
    assert t["not_here"]["closed"] is True and t["location"]["id"] == loc
    # a branch that is not this shop's is not named
    _, _, theirs = await C.shop(client, "Other")
    assert (await asked(H, theirs))["not_here"] is None
