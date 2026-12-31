"""Invoice payment reminders — the Settings + per-invoice API.

Covers the permission gate (can_manage_payment_reminders is OPT_IN, so hidden app-wide until
granted), the Payment reminders settings endpoints (seed, edit copy, toggle, B2B preset), and the
invoice-drawer hold controls (opt out / pause / promise-to-pay). The engine itself is tested in
test_invoice_reminders_engine.py."""
import pytest

from backend.services.permissions import CATALOG, OPT_IN, TEMPLATES
from backend.tests.test_sec_e_scope import _person, _role, two_branches  # noqa: F401  (fixture)

SETTINGS = "/api/notifications/invoice-reminders"


def test_permission_is_in_the_invoices_group_and_opt_in():
    codes = {c for c, _ in CATALOG["Invoices"]}
    assert "can_manage_payment_reminders" in codes
    # OPT_IN: off for every role (even Manager/Partner/Specialist) until explicitly granted, so the
    # whole feature is hidden app-wide; Full access and the shop owner get it.
    assert "can_manage_payment_reminders" in OPT_IN
    assert TEMPLATES["Full access"].get("can_manage_payment_reminders") is True


@pytest.mark.asyncio
async def test_settings_hidden_without_permission(client, db, two_branches):
    s = two_branches
    biller = await _role(db, s["org"], "Biller", perms_explicit=True,
                         permissions={"can_view_invoices": True})
    _, B, _ = await _person(client, db, s["org"], s["l1"], biller, "Bee")
    # A role that can even see invoices still cannot reach the payment-reminder settings.
    assert (await client.get(SETTINGS, headers=B)).status_code == 403
    assert (await client.get(SETTINGS, headers=s["Z"])).status_code == 403


@pytest.mark.asyncio
async def test_owner_sees_four_starter_rules(client, two_branches):
    s = two_branches
    r = await client.get(SETTINGS, headers=s["H"])
    assert r.status_code == 200, r.text
    body = r.json()
    rules = body["items"]
    assert [x["offset_days"] for x in rules] == [0, 3, 7, 14]
    assert all(x["channel"] == "email" and x["active"] for x in rules)
    assert all(not x["has_custom"] for x in rules)          # built-in copy to start
    assert body["has_b2b_preset"] is False
    # Honest CTA: every starter body links to the invoice page, never a "pay now" charge.
    assert all("{Invoice Link}" in x["body"] for x in rules)


@pytest.mark.asyncio
async def test_invoice_rules_absent_from_generic_rules_payload(client, db, two_branches):
    s = two_branches
    await client.get(SETTINGS, headers=s["H"])              # seeds the 4 invoice rules
    reader = await _role(db, s["org"], "Reader", perms_explicit=True,
                         permissions={"can_view_invoices": True})
    _, R, _ = await _person(client, db, s["org"], s["l1"], reader, "Ray")
    seen = (await client.get("/api/notifications/rules", headers=R)).json()["items"]
    assert not any((x.get("module") or "order") == "invoice" for x in seen)
    # The owner, who can manage them, does see them in the same payload.
    owner_seen = (await client.get("/api/notifications/rules", headers=s["H"])).json()["items"]
    assert sum(1 for x in owner_seen if x.get("module") == "invoice") == 4


@pytest.mark.asyncio
async def test_edit_copy_and_toggle(client, two_branches):
    s = two_branches
    rules = (await client.get(SETTINGS, headers=s["H"])).json()["items"]
    first = rules[0]["id"]
    # Turn one off.
    r = await client.patch(f"{SETTINGS}/{first}", headers=s["H"], json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    # Give it the shop's own wording.
    body = "Hi {First Name}, invoice {Invoice Number} is due. View it: {Invoice Link}"
    r = await client.patch(f"{SETTINGS}/{first}", headers=s["H"],
                           json={"subject": "A quick note", "body": body})
    assert r.status_code == 200, r.text
    assert r.json()["has_custom"] is True
    assert r.json()["body"] == body and r.json()["subject"] == "A quick note"
    # Reset to the built-in copy.
    r = await client.patch(f"{SETTINGS}/{first}", headers=s["H"], json={"reset_copy": True})
    assert r.status_code == 200 and r.json()["has_custom"] is False
    # Empty body is refused.
    assert (await client.patch(f"{SETTINGS}/{first}", headers=s["H"],
                               json={"body": "   "})).status_code == 400


@pytest.mark.asyncio
async def test_b2b_preset_adds_three_off_rules_once(client, two_branches):
    s = two_branches
    await client.get(SETTINGS, headers=s["H"])
    r = await client.post(f"{SETTINGS}/b2b-preset", headers=s["H"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["has_b2b_preset"] is True
    b2b = [x for x in body["items"] if x["preset"] == "b2b_net30"]
    assert [x["offset_days"] for x in b2b] == [30, 37, 45]
    assert all(not x["active"] for x in b2b)                # ships off
    # Adding it again is a no-op conflict, never a duplicate set.
    assert (await client.post(f"{SETTINGS}/b2b-preset", headers=s["H"])).status_code == 409


@pytest.mark.asyncio
async def test_invoice_hold_controls(client, db, two_branches):
    s = two_branches
    inv = s["inv1"]
    url = f"/api/finance/invoices/{inv}/reminders"
    # A biller who can see the invoice cannot hold its reminders, and never sees the panel data.
    biller = await _role(db, s["org"], "Biller2", perms_explicit=True,
                         permissions={"can_view_invoices": True})
    _, B, _ = await _person(client, db, s["org"], s["l1"], biller, "Bob")
    assert (await client.patch(url, headers=B, json={"opted_out": True})).status_code == 403
    detail_b = (await client.get(f"/api/finance/invoices/{inv}", headers=B)).json()
    assert "reminders" not in detail_b                      # hidden app-wide

    # The owner can stop, pause and record a promise-to-pay.
    r = await client.patch(url, headers=s["H"], json={"opted_out": True})
    assert r.status_code == 200, r.text
    assert r.json()["reminders"]["opted_out"] is True
    r = await client.patch(url, headers=s["H"],
                           json={"opted_out": False, "promise_date": "2027-01-15"})
    assert r.status_code == 200
    rem = r.json()["reminders"]
    assert rem["opted_out"] is False and rem["promise_date"] == "2027-01-15"
    # Clearing the promise.
    r = await client.patch(url, headers=s["H"], json={"clear_promise": True})
    assert r.json()["reminders"]["promise_date"] is None
    # The detail payload carries the panel data for a manager.
    detail_h = (await client.get(f"/api/finance/invoices/{inv}", headers=s["H"])).json()
    assert "reminders" in detail_h and "count_sent" in detail_h["reminders"]
