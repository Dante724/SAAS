"""Repeating tasks, comments, task templates, delivery addresses and contact numbers."""
import json

import pytest

T = "/api/tasks"


async def _task(client, h, **body):
    r = await client.post(T, json={"title": "Water the plants", **body}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _series(client, h):
    r = (await client.get(f"{T}?limit=200", headers=h)).json()
    return [t for t in (r["items"] if isinstance(r, dict) else r) if t["title"] == "Water the plants"]


async def _done(client, h, tid, status="done"):
    r = await client.patch(f"{T}/{tid}", json={"status": status}, headers=h)
    assert r.status_code == 200, r.text


async def _next(client, h, first):
    await _done(client, h, first["id"])
    made = [t for t in await _series(client, h) if t.get("recurrence_parent_id") == first["id"]]
    assert len(made) == 1, made
    return made[0]


# Tuesday 5 January 2027, 6 pm in New York (23:00 UTC). Weekdays count from Sunday.
@pytest.mark.parametrize("rule,due", [
    ({"frequency": "daily", "interval": 2}, "2027-01-07T23:00"),
    ({"frequency": "weekly", "interval": 1, "weekdays": [2, 4]}, "2027-01-07T23:00"),   # Thursday
    ({"frequency": "weekly", "interval": 1, "weekdays": [0]}, "2027-01-10T23:00"),      # Sunday
    ({"frequency": "weekly", "interval": 1, "weekdays": [1]}, "2027-01-11T23:00"),      # Monday
    ({"frequency": "monthly", "interval": 1}, "2027-02-05T23:00"),
    ({"frequency": "monthly", "interval": 6}, "2027-07-05T22:00"),                      # still 6 pm, in summer time
    ({"frequency": "yearly", "interval": 1}, "2028-01-05T23:00"),
])
@pytest.mark.asyncio
async def test_the_next_one_is_due_on_the_shops_clock(client, tenant, rule, due):
    r = await client.put("/api/staff/company", json={"timezone": "America/New_York"}, headers=tenant)
    assert r.status_code == 200, r.text
    first = await _task(client, tenant, due_at="2027-01-05T23:00:00Z", recurrence_rule=json.dumps(rule))
    assert (await _next(client, tenant, first))["due_at"][:16] == due


@pytest.mark.asyncio
async def test_a_31st_lands_on_the_last_day_of_a_short_month(client, tenant):
    first = await _task(client, tenant, due_at="2027-01-31T12:00:00Z",
                        recurrence_rule='{"frequency": "monthly", "interval": 1}')
    assert (await _next(client, tenant, first))["due_at"][:10] == "2027-02-28"


@pytest.mark.asyncio
async def test_an_end_date_ends_it_and_the_task_can_still_be_finished(client, tenant):
    first = await _task(client, tenant, due_at="2027-01-05T12:00:00Z",
                        recurrence_rule='{"frequency": "weekly", "interval": 1, "end_date": "2027-01-10"}')
    await _done(client, tenant, first["id"])
    assert len(await _series(client, tenant)) == 1


@pytest.mark.asyncio
async def test_finishing_the_same_task_twice_makes_one_next_task(client, tenant):
    first = await _task(client, tenant, due_at="2027-01-05T12:00:00Z",
                        recurrence_rule='{"frequency": "daily", "interval": 1}')
    await _next(client, tenant, first)
    await _done(client, tenant, first["id"], "todo")
    await _next(client, tenant, first)


@pytest.mark.asyncio
async def test_repeating_can_be_taken_off_and_a_bad_rule_is_refused(client, tenant):
    first = await _task(client, tenant, recurrence_rule='{"frequency": "daily", "interval": 1}')
    url = f"{T}/{first['id']}"
    for bad in ('{"frequency": "hourly"}', "nonsense", '{"frequency": "weekly", "weekdays": [9]}', "[]"):
        assert (await client.patch(url, json={"recurrence_rule": bad}, headers=tenant)).status_code == 422
    r = await client.patch(url, json={"recurrence_rule": ""}, headers=tenant)
    assert r.json()["recurrence_rule"] is None
    await _done(client, tenant, first["id"])
    assert len(await _series(client, tenant)) == 1


@pytest.mark.asyncio
async def test_formatted_words_are_cleaned_and_give_way_to_newer_plain_ones(client, tenant):
    t = await _task(client, tenant, description="Bold",
                    description_html='<p><strong>Bold</strong><img src=x onerror="alert(1)"></p><script>alert(1)</script>')
    assert "<strong>Bold</strong>" in t["description_html"]
    assert "script" not in t["description_html"] and "onerror" not in t["description_html"]
    checks = '<ul data-type="taskList"><li data-checked="true" data-type="taskItem"><div><p>One</p></div></li></ul>'
    r = await client.patch(f"{T}/{t['id']}", json={"description": "One", "description_html": checks}, headers=tenant)
    assert 'data-checked="true"' in r.json()["description_html"]
    r = await client.patch(f"{T}/{t['id']}", json={"description": "Typed on a phone"}, headers=tenant)
    assert r.json()["description"] == "Typed on a phone" and r.json()["description_html"] is None


@pytest.mark.asyncio
async def test_editing_an_internal_comment_keeps_it_internal(client, tenant):
    t = await _task(client, tenant)
    url = f"{T}/{t['id']}"
    await client.post(f"{url}/comments", json={"body": "Costs more than we said", "is_private": True}, headers=tenant)

    async def comment():
        feed = (await client.get(f"{url}/feed", headers=tenant)).json()["items"]
        return next((f for f in feed if f["kind"] == "comment"), None)
    c = await comment()
    assert c["is_private"] is True
    r = await client.patch(f"{url}/comments/{c['id']}", json={"body": "Costs more"}, headers=tenant)
    assert r.status_code == 200, r.text
    c = await comment()
    assert c["body"] == "Costs more" and c["is_private"] is True and c["edited_at"]
    for to, private in (("client", False), ("private", True)):
        await client.patch(f"{url}/comments/{c['id']}/visibility", json={"visibility": to}, headers=tenant)
        assert (await comment())["is_private"] is private
    await client.delete(f"{url}/comments/{c['id']}", headers=tenant)
    assert await comment() is None


@pytest.mark.asyncio
async def test_a_template_makes_a_task(client, tenant):
    r = await client.post("/api/task-templates", json={"name": "Closing", "title": "Water the plants", "priority": 1,
                                                       "description_html": "<p>x</p><script>1</script>"}, headers=tenant)
    assert r.status_code == 201 and "script" not in r.json()["description_html"]
    made = await client.post(f"/api/task-templates/{r.json()['id']}/apply", headers=tenant)
    assert made.status_code == 201, made.text
    assert made.json()["title"] == "Water the plants" and made.json()["priority"] == 1


@pytest.mark.asyncio
async def test_delivery_addresses_of_a_contact_and_contact_numbers(client, tenant):
    async def contact(name):
        r = await client.post("/api/clients", json={"name": name}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]
    a, b = await contact("Asha"), await contact("Ben")
    url = f"/api/clients/{a}/delivery-addresses"
    for label in ("Home", "Office"):
        r = await client.post(url, json={"label": label, "city": "Pune", "is_default": True}, headers=tenant)
        assert r.status_code == 201, r.text
    items = (await client.get(url, headers=tenant)).json()["items"]
    assert {i["label"]: i["is_default"] for i in items} == {"Home": False, "Office": True}
    assert (await client.get("/api/clients/nobody/delivery-addresses", headers=tenant)).status_code == 404
    assert (await client.post("/api/clients/nobody/delivery-addresses", json={"label": "x"}, headers=tenant)).status_code == 404
    assert (await client.delete(f"/api/clients/{b}/delivery-addresses/{items[0]['id']}", headers=tenant)).status_code == 404
    assert (await client.delete(f"{url}/{items[0]['id']}", headers=tenant)).status_code == 200
    numbers = [(await client.get(f"/api/clients/{c}", headers=tenant)).json()["client_number"] for c in (a, b)]
    assert numbers[1] == numbers[0] + 1


@pytest.mark.asyncio
async def test_older_screens_that_send_none_of_the_new_fields_still_save(client, tenant):
    r = await client.post("/api/inventory/parts", json={"name": "Screen", "sell_price": 10}, headers=tenant)
    assert r.status_code == 201, r.text
    got = (await client.get(f"/api/inventory/parts/{r.json()['id']}", headers=tenant)).json()
    assert got["track_inventory"] is True
    r = await client.post("/api/finance/expenses", json={"description": "Tea", "amount": 3, "status": "paid"}, headers=tenant)
    assert r.status_code == 201, r.text
    listed = (await client.get("/api/finance/expenses", headers=tenant)).json()
    assert [e["status"] for e in listed["items"] if e["description"] == "Tea"] == ["paid"]
    r = await client.post("/api/finance/expenses", json={"description": "Tea", "amount": 3, "status": "maybe"}, headers=tenant)
    assert r.status_code == 422
