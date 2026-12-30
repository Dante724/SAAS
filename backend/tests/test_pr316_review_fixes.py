"""PR 316 review fixes.

- The last hand-written refusals ("Your role does not allow this action (can_…)") name the right in
  plain words and carry the code in X-Missing-Permission, like every other refusal.
- Customer feedback settings only take a trigger status from the caller's own shop.
"""
import uuid

import pytest

from backend.tests.test_qa1213_settings_team import _staff


def _plain(r, code, label):
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert "can_" not in detail
    assert label in detail
    assert r.headers.get("x-missing-permission") == code


@pytest.mark.asyncio
async def test_payment_context_refusal_is_plain(client, tenant):
    tech = await _staff(client, tenant, {"can_take_payments": False, "can_view_finance": False})
    r = await client.get(f"/api/cash/orders/{uuid.uuid4()}/payment-context", headers=tech)
    from backend.services.auth import permission_label
    _plain(r, "can_take_payments", permission_label("can_take_payments"))


@pytest.mark.asyncio
async def test_card_readers_refusal_is_plain(client, tenant, monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "CARD_READERS_ENABLED", True)
    tech = await _staff(client, tenant, {"can_take_card_payments": False, "can_manage_terminals": False})
    r = await client.get("/api/payments/terminal/readers", headers=tech)
    from backend.services.auth import permission_label
    _plain(r, "can_take_card_payments", permission_label("can_take_card_payments"))


@pytest.mark.asyncio
async def test_reorder_draft_refusal_is_plain(client, tenant):
    tech = await _staff(client, tenant, {"can_manage_inventory": True, "can_create_purchase_orders": False})
    r = await client.post("/api/inventory/reorder-list/draft-pos",
                          json={"location_id": str(uuid.uuid4()), "items": [{"part_id": str(uuid.uuid4()), "qty": 1}]},
                          headers=tech)
    from backend.services.auth import permission_label
    _plain(r, "can_create_purchase_orders", permission_label("can_create_purchase_orders"))


def test_no_hand_written_permission_refusals_left():
    """Every refusal goes through permission_refused / assert_perm, never a hand-built message."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "routers"
    hits = [f"{p.name}:{i}" for p in root.glob("*.py")
            for i, line in enumerate(p.read_text().splitlines(), 1)
            if "does not allow this action" in line]
    assert hits == [], hits


async def _other_shop(client):
    email = f"admin-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Other Co", "name": "Admin", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _a_status(client, h):
    items = (await client.get("/api/statuses?record_type=work_order", headers=h)).json()
    items = items.get("items", items) if isinstance(items, dict) else items
    assert items, "a new shop has statuses"
    return items[0]["id"]


@pytest.mark.asyncio
async def test_feedback_trigger_status_must_be_this_shops(client, tenant):
    theirs = await _a_status(client, await _other_shop(client))
    r = await client.put("/api/feedback/settings", json={"trigger_status_id": theirs, "active": True}, headers=tenant)
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "That status isn't one of this shop's statuses"
    s = (await client.get("/api/feedback/settings", headers=tenant)).json()["settings"]
    assert s is None or s["trigger_status_id"] != theirs


@pytest.mark.asyncio
async def test_feedback_trigger_status_of_own_shop_or_none_saves(client, tenant):
    mine = await _a_status(client, tenant)
    r = await client.put("/api/feedback/settings", json={"trigger_status_id": mine}, headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get("/api/feedback/settings", headers=tenant)).json()["settings"]["trigger_status_id"] == mine
    r = await client.put("/api/feedback/settings", json={"trigger_status_id": None}, headers=tenant)
    assert r.status_code == 200, r.text
