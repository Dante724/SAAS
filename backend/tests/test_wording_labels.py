"""Plain wording (owner rules): no raw keys in text people read, "work orders" not "tickets",
"Labor" for US shops and "Labour" everywhere else, cash accounts are called "cashbox"."""
from datetime import timedelta

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.asyncio


async def _set_country(db, org_id, country):
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one()
    org.country = country
    await db.commit()


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
async def test_labor_word_follows_shop_country():
    from backend.services.wording import labor_word
    assert labor_word("US") == "Labor"
    assert labor_word("us") == "Labor"
    assert labor_word("US", lower=True) == "labor"
    assert labor_word("GB") == "Labour"
    assert labor_word(None) == "Labour"
    assert labor_word("", lower=True) == "labour"


async def test_doc_and_key_words_are_plain():
    from backend.services.wording import doc_name, humanize
    assert doc_name("order") == "work order"
    assert doc_name("po") == "purchase order"
    assert doc_name("credit_note") == "credit note"
    assert doc_name("purchase_return") == "purchase return"
    assert doc_name("write_off") == "write-off"
    assert doc_name("invoice") == "invoice"
    assert humanize("in_transit") == "in transit"
    assert humanize("written_off") == "written off"
    assert humanize(None) == ""


async def test_time_entry_audit_text_reads_plainly():
    from backend.services.wording import time_entry_audit_text as t
    assert t("edit", "needs_review", "True", "False") == "Confirmed"
    assert t("confirm", "needs_review", "True", "False") == "Confirmed"
    assert t("edit", "needs_review", "False", "True") == "Marked for review"
    assert t("approve", "state", "stopped", "approved") == "Approved"
    assert t("reopen", "state", "approved", "stopped") == "Reopened"
    assert t("void", "state", "stopped", "void") == "Voided"
    assert t("dispute", "disputed", "False", "disputed") == "Disputed"
    assert t("resolve_dispute", "disputed", "True", "False") == "Dispute resolved"
    assert t("edit", "started_at", "2026-12-24 09:00:00", "2026-12-24 09:30:00") == \
        "Changed start from 24 Dec, 09:00 to 24 Dec, 09:30"
    assert t("edit", "ended_at", "2026-12-24T17:00:00", "2026-12-24T18:15:00") == \
        "Changed end from 24 Dec, 17:00 to 24 Dec, 18:15"
    assert t("edit", "billable", "True", "False") == "Changed billable from yes to no"
    assert t("edit", "category", "admin", "job") == "Changed type from admin to job"
    assert t("edit", "note", "orig", "fixed") == "Changed note from orig to fixed"
    assert t("create", None, None, "2026-09-01T09:00:00→2026-09-01T11:00:00").startswith("Added")
    for raw in ("True", "False", "needs_review", "approved", "2026-"):
        assert raw not in t("edit", "needs_review", "True", "False")


# ── 1. Labor / Labour ────────────────────────────────────────────────────────────────────────────
async def test_kit_print_warning_says_labor_for_us_and_labour_elsewhere():
    from backend.services.kit_print import itemise_warning
    us = itemise_warning("US", None)
    assert "parts and labor separately" in us and "labour" not in us
    gb_auto = itemise_warning("GB", "auto")
    assert "labour" in gb_auto
    us_auto = itemise_warning("US", "auto")
    assert "labor" in us_auto and "labour" not in us_auto


async def _job_with_time(client, h, db):
    from backend.models import TimeEntry
    from backend.services.dates import now_utc
    me = await _me(client, h)
    cid = (await client.post("/api/clients", json={"name": "T"}, headers=h)).json()["id"]
    oid = (await client.post("/api/orders", json={"complaint": "x", "client_id": cid}, headers=h)).json()["id"]
    st = now_utc() - timedelta(hours=2)
    db.add(TimeEntry(org_id=me["org_id"], employee_id=me["id"], order_id=oid, started_at=st,
                     ended_at=st + timedelta(hours=1), duration_sec=3600, billable=True,
                     billable_rate=50, state="stopped"))
    await db.commit()
    return oid, me


async def _labour_lines(client, h, oid):
    lines = (await client.get(f"/api/orders/{oid}", headers=h)).json()["lines"]
    return [ln for ln in lines if ln["line_type"] == "labour"]


@pytest.mark.parametrize("country,word", [("US", "Labor"), ("GB", "Labour")])
async def test_billed_tracked_time_line_uses_shop_spelling(client, tenant, db, country, word):
    oid, me = await _job_with_time(client, tenant, db)
    await _set_country(db, me["org_id"], country)
    r = await client.post(f"/api/timeclock/order/{oid}/bill", json={}, headers=tenant)
    assert r.status_code == 200, r.text
    descs = [ln["description"] for ln in await _labour_lines(client, tenant, oid)]
    assert descs == [f"{word} (tracked time)"]


@pytest.mark.parametrize("country,word", [("US", "Labor"), ("GB", "Labour")])
async def test_auto_billed_time_line_uses_same_phrase(client, tenant, db, country, word):
    me = await _me(client, tenant)
    await _set_country(db, me["org_id"], country)
    await client.put("/api/staff/company", json={"name": "Shop", "clock_labour_billing": True}, headers=tenant)
    cid = (await client.post("/api/clients", json={"name": "R"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"complaint": "x", "client_id": cid}, headers=tenant)).json()["id"]
    r = await client.post("/api/timeclock/entries", json={
        "employee_id": me["id"], "order_id": oid, "category": "job",
        "started_at": "2026-08-01T09:00:00", "ended_at": "2026-08-01T11:00:00"}, headers=tenant)
    assert r.status_code == 201, r.text
    descs = [ln["description"] for ln in await _labour_lines(client, tenant, oid)]
    assert descs == [f"{word} (tracked time)"]


async def test_payroll_attendance_refusal_uses_shop_spelling(client, tenant, db):
    me = await _me(client, tenant)
    await _set_country(db, me["org_id"], "US")
    from backend.models import Employee
    emp = Employee(org_id=me["org_id"], name="Hourly Hal", email="hal-wording@example.test",
                   hourly_basis="labour", active=True, password_hash="x")
    db.add(emp)
    await db.commit()
    r = await client.post("/api/payroll/attendance-wages", json={
        "employee_id": emp.id, "date_from": "2026-12-01", "date_to": "2026-12-15"}, headers=tenant)
    assert r.status_code == 409, r.text
    assert "labor hours" in r.json()["detail"] and "labour" not in r.json()["detail"]


# ── 2. Time-entry history ────────────────────────────────────────────────────────────────────────
async def test_time_entry_history_has_plain_text(client, tenant):
    r = await client.post("/api/timeclock/entries", json={
        "category": "admin", "started_at": "2026-09-01T09:00:00", "ended_at": "2026-09-01T11:00:00",
        "note": "orig"}, headers=tenant)
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    r = await client.patch(f"/api/timeclock/entries/{eid}", json={"started_at": "2026-09-01T09:30:00"},
                           headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/timeclock/entries/{eid}/approve", headers=tenant)).status_code == 200
    trail = (await client.get(f"/api/timeclock/entries/{eid}/audit", headers=tenant)).json()["items"]
    texts = [a["text"] for a in trail]
    assert texts[0].startswith("Added")
    assert "Changed start from 1 Sep, 09:00 to 1 Sep, 09:30" in texts
    assert "Approved" in texts
    assert all("action" in a and "old" in a and "new" in a for a in trail)   # kept for compatibility
    for t in texts:
        assert "_" not in t and "True" not in t and "False" not in t


# ── 3. Numbering ─────────────────────────────────────────────────────────────────────────────────
async def test_numbering_errors_use_document_names(client, tenant):
    cid = (await client.post("/api/clients", json={"name": "N"}, headers=tenant)).json()["id"]
    r = await client.post("/api/orders", json={"complaint": "x", "client_id": cid}, headers=tenant)
    assert r.status_code in (200, 201), r.text
    r = await client.put("/api/settings/numbering", json={
        "doc_type": "order", "template": "WO-{C:5}", "begins_from": 1}, headers=tenant)
    assert r.status_code == 422, r.text
    assert "Start work order numbering from" in r.json()["detail"]
    r = await client.put("/api/settings/numbering", json={
        "doc_type": "nope", "template": "X-{C:5}"}, headers=tenant)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "doc_type" not in detail and "credit_note" not in detail and "credit note" in detail


# ── 4. Raw status keys ───────────────────────────────────────────────────────────────────────────
async def test_send_message_names_the_missing_contact(client, tenant):
    cid = (await client.post("/api/clients", json={"name": "No Phone"}, headers=tenant)).json()["id"]
    oid = (await client.post("/api/orders", json={"complaint": "x", "client_id": cid}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/orders/{oid}/notify", json={"channel": "sms", "body": "hi"}, headers=tenant)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "No phone number on file for this customer"


# ── 5. Permission labels ─────────────────────────────────────────────────────────────────────────
async def test_permission_labels_say_work_orders():
    from backend.services.permissions import CATALOG
    labels = {k: v for items in CATALOG.values() for k, v in items}
    assert labels["can_create_tickets"] == "Create work orders"
    assert labels["can_transfer_tickets"] == "Transfer work orders"
    assert labels["can_delete_tickets"] == "Delete work orders"
    assert labels["can_edit_closed_ticket"] == "Edit closed work orders"
    assert not any("ticket" in v.lower() for v in labels.values())


# ── 6. Cashbox ───────────────────────────────────────────────────────────────────────────────────
async def test_missing_cashbox_says_cashbox(client, tenant):
    r = await client.put("/api/cash/accounts/nope", json={"name": "X"}, headers=tenant)
    assert r.status_code == 404
    assert r.json()["detail"] == "Cashbox not found"
    sup = (await client.post("/api/suppliers", json={"name": "Parts Co"}, headers=tenant)).json()["id"]
    r = await client.post(f"/api/suppliers/{sup}/pay", json={"amount": 5, "account_id": "nope"}, headers=tenant)
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Cashbox not found"
