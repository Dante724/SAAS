"""Tester bugs from the 2026-12-13 shop-owner QA: jobs, documents, booking and the first-jobs race."""
import pytest


async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _job(client, h, **extra):
    loc = await _loc(client, h)
    cid = (await client.post("/api/clients", json={"name": "C", "phone": "+15550101"}, headers=h)).json()["id"]
    r = await client.post("/api/orders", json={"client_id": cid, "location_id": loc, "complaint": "x", **extra},
                          headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_reopened_job_counts_as_open_again(client, tenant):
    """Bug 9: reopening kept closed_at, so the job stayed 'closed' in Reports and never went overdue."""
    o = await _job(client, tenant, due_at="2020-01-01T10:00:00")

    assert (await client.patch(f"/api/orders/{o['id']}/status", json={"status": "done"},
                               headers=tenant)).status_code == 200
    closed = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert closed["closed_at"]
    assert closed["overdue_by_date"] is False

    assert (await client.patch(f"/api/orders/{o['id']}/status", json={"status": "in_repair"},
                               headers=tenant)).status_code == 200
    reopened = (await client.get(f"/api/orders/{o['id']}", headers=tenant)).json()
    assert reopened["closed_at"] is None
    assert reopened["overdue_by_date"] is True


@pytest.mark.asyncio
async def test_a_new_shop_can_print_a_work_order_and_invoice_from_a_job(client, tenant):
    """Bug 8: a new shop's job offered only Estimate, Sales receipt and labels, with no Work order or Invoice."""
    o = await _job(client, tenant)
    items = (await client.get(f"/api/documents/templates?order_id={o['id']}", headers=tenant)).json()["items"]
    by_type = {t["doc_type"]: t for t in items}
    assert "work_order" in by_type and "invoice" in by_type, sorted(by_type)
    for kind in ("work_order", "invoice"):
        r = await client.get(f"/api/documents/render/{o['id']}/{by_type[kind]['id']}", headers=tenant)
        assert r.status_code == 200, (kind, r.text[:300])
        assert o["order_number"] in r.text, kind
        assert "{" not in r.json()["html"].split("</style>")[-1], kind   # no unfilled {Variable}

    # Seeding is by type and runs once: listing again adds nothing.
    again = (await client.get("/api/documents/templates", headers=tenant)).json()["items"]
    assert sum(t["doc_type"] == "work_order" for t in again) == 1
    assert sum(t["doc_type"] == "invoice" for t in again) == 1


@pytest.mark.asyncio
async def test_a_shop_with_its_own_work_order_layout_gets_no_second_one(client, tenant):
    """Shops that already made their own Work order / Invoice layout (any name) aren't given another."""
    for name, kind in (("Our job sheet", "work_order"), ("Our bill", "invoice")):
        r = await client.post("/api/documents/templates", json={"name": name, "doc_type": kind,
                                                                "body_html": "<p>{Order Number}</p>"},
                              headers=tenant)
        assert r.status_code in (200, 201), r.text
    items = (await client.get("/api/documents/templates", headers=tenant)).json()["items"]
    assert [t["name"] for t in items if t["doc_type"] == "work_order"] == ["Our job sheet"]
    assert [t["name"] for t in items if t["doc_type"] == "invoice"] == ["Our bill"]
