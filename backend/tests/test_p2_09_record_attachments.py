"""P2-09: files on money records (transactions and expenses).

- Inline upload only: the attach body takes the file itself, never a blob id.
- record_attachments decides who opens the file: finance viewers who can see the record. Checked
  before every other media rule (a fresh upload is otherwise open to the shop for 24 h), and it
  fails closed.
- At most 10 files per record (counted under a lock on the record), 10 MB each, photos shrunk.
- Isolation trio: another shop (404), a role without finance (403), a role scoped away from the
  record's cashbox or location (403).
"""
import asyncio
import base64
import io
import uuid

from PIL import Image
from sqlalchemy import func, select

from backend.models import AuditLog, Employee, Expense, Location, MediaBlob, RecordAttachment, Role, Transaction
from backend.services.auth import hash_password

PW = "pw-p209-staff-12345"
PDF = "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4 receipt 12.50").decode()


def _png(w=40, h=30) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def _me(client, h):
    return (await client.get("/api/auth/me", headers=h)).json()


async def _staff(client, h, db, perms, **role_cols):
    me = await _me(client, h)
    role = Role(org_id=me["org_id"], name=f"R-{uuid.uuid4().hex[:6]}", permissions=perms,
                perms_explicit=True, **role_cols)
    db.add(role)
    await db.flush()
    email = f"p209-{uuid.uuid4().hex[:8]}@p209.test"
    db.add(Employee(org_id=me["org_id"], location_id=me["location_id"], role_id=role.id, name="Staff",
                    email=email, password_hash=hash_password(PW), active=True))
    await db.commit()
    r = await client.post("/api/auth/token", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _other_shop(client):
    r = await client.post("/api/auth/register", json={
        "org_name": "Other", "name": "O", "email": f"o-{uuid.uuid4().hex[:6]}@t.dev", "password": "pw-test-12345"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _txn(client, h, kind="expense", amount=12.5, name="Till"):
    r = await client.post("/api/cash/accounts", json={"name": name, "payment_option": "cash"}, headers=h)
    aid = r.json().get("id") or (await client.get("/api/cash/accounts", headers=h)).json()["items"][-1]["id"]
    if kind == "expense":   # an account needs money before it pays out
        await client.post("/api/cash/transactions", headers=h, json={"account_id": aid, "txn_type": "income", "amount": 500})
    r = await client.post("/api/cash/transactions", headers=h, json={
        "account_id": aid, "txn_type": kind, "amount": amount, "comment": "Parts from wholesaler"})
    assert r.status_code == 201, r.text
    items = (await client.get(f"/api/cash/transactions?account_id={aid}", headers=h)).json()["items"]
    return aid, [t for t in items if t["txn_type"] == kind][0]["id"]


async def _expense(client, h, **extra):
    r = await client.post("/api/finance/expenses", headers=h, json={"description": "Glue", "amount": 9.99, **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _attach(client, h, rtype, rid, data=PDF, name="receipt.pdf"):
    return await client.post(f"/api/finance/attachments/{rtype}/{rid}", headers=h, json={"data": data, "name": name})


# ── the basics ───────────────────────────────────────────────────────────────────────────────

async def test_attach_list_open_and_remove_on_a_transaction(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    r = await _attach(client, tenant, "transaction", tid)
    assert r.status_code == 201, r.text
    items = (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tenant)).json()["items"]
    assert len(items) == 1 and items[0]["name"] == "receipt.pdf"
    got = await client.get(items[0]["url"], headers=tenant)
    assert got.status_code == 200 and got.content.startswith(b"%PDF")
    # the ledger shows the count, the edit screen the files
    listed = (await client.get(f"/api/cash/transactions?account_id={aid}", headers=tenant)).json()["items"]
    assert [t["attachment_count"] for t in listed if t["id"] == tid] == [1]
    assert len((await client.get(f"/api/cash/transactions/{tid}", headers=tenant)).json()["attachments"]) == 1
    # media_blobs is not given an owner: record_attachments is the only scope
    blob = (await db.execute(select(MediaBlob).where(MediaBlob.id == items[0]["url"].rsplit("/", 1)[1]))).scalar_one()
    assert blob.order_id is None and blob.client_id is None
    # remove: the file goes, bytes and all
    r = await client.delete(f"/api/finance/attachments/{items[0]['id']}", headers=tenant)
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tenant)).json()["items"] == []
    assert (await client.get(items[0]["url"], headers=tenant)).status_code == 404


async def test_adding_and_removing_a_file_is_in_the_audit_log(client, tenant, db):
    """A receipt is evidence for the books: who added it and who took it off stays on record."""
    _, tid = await _txn(client, tenant)
    r = await _attach(client, tenant, "transaction", tid, name="till-slip.pdf")
    att = r.json()["id"]
    await client.delete(f"/api/finance/attachments/{att}", headers=tenant)
    rows = (await db.execute(select(AuditLog).where(AuditLog.entity_id == tid,
                                                    AuditLog.action.like("finance.attachment_%")))).scalars().all()
    acts = sorted(a.action for a in rows)
    assert acts == ["finance.attachment_added", "finance.attachment_removed"]
    assert all(a.entity_type == "transaction" and (a.diff or {}).get("name") == "till-slip.pdf" for a in rows)


async def test_attaching_never_changes_the_money(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    before = await db.get(Transaction, tid)
    snap = (before.amount, before.actual_date, before.account_id, before.status)
    bal = (await client.get("/api/cash/accounts", headers=tenant)).json()["items"]
    assert (await _attach(client, tenant, "transaction", tid)).status_code == 201
    db.expire_all()
    after = await db.get(Transaction, tid)
    assert (after.amount, after.actual_date, after.account_id, after.status) == snap
    assert (await client.get("/api/cash/accounts", headers=tenant)).json()["items"] == bal


async def test_upload_is_inline_only_never_by_blob_id(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    up = await client.post("/api/media", json={"data": PDF, "name": "x.pdf"}, headers=tenant)
    bid = up.json()["id"]
    for body in ({"blob_id": bid}, {"data": PDF, "blob_id": bid}, {"id": bid, "data": PDF}):
        r = await client.post(f"/api/finance/attachments/transaction/{tid}", headers=tenant, json=body)
        assert r.status_code == 422, (body, r.status_code)
    assert (await db.execute(select(func.count()).select_from(RecordAttachment))).scalar_one() == 0


async def test_ten_files_per_record_and_the_eleventh_is_refused(client, tenant, db):
    eid = await _expense(client, tenant)
    for i in range(10):
        assert (await _attach(client, tenant, "expense", eid, name=f"r{i}.pdf")).status_code == 201
    r = await _attach(client, tenant, "expense", eid, name="r10.pdf")
    assert r.status_code == 409 and "10 files" in r.text
    n = (await db.execute(select(func.count()).select_from(RecordAttachment).where(
        RecordAttachment.record_id == eid))).scalar_one()
    assert n == 10


async def test_uploads_at_once_never_pass_ten(client, tenant, db):
    eid = await _expense(client, tenant)
    for i in range(8):
        assert (await _attach(client, tenant, "expense", eid, name=f"r{i}.pdf")).status_code == 201
    results = await asyncio.gather(*[_attach(client, tenant, "expense", eid, name=f"x{i}.pdf") for i in range(4)])
    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 2, codes
    assert all(c in (201, 409, 503) for c in codes), codes
    n = (await db.execute(select(func.count()).select_from(RecordAttachment).where(
        RecordAttachment.record_id == eid))).scalar_one()
    assert n == 10


async def test_a_file_over_10_mb_is_refused(client, tenant, db):
    eid = await _expense(client, tenant)
    big = "data:application/pdf;base64," + base64.b64encode(b"%PDF" + b"0" * (10 * 1024 * 1024)).decode()
    r = await _attach(client, tenant, "expense", eid, data=big)
    assert r.status_code == 413 and "10 MB" in r.text
    assert (await db.execute(select(func.count()).select_from(RecordAttachment))).scalar_one() == 0


async def test_photos_are_shrunk_by_the_image_pipeline(client, tenant, db):
    eid = await _expense(client, tenant)
    r = await _attach(client, tenant, "expense", eid, data=_png(4000, 300), name="receipt.png")
    assert r.status_code == 201, r.text
    url = r.json()["items"][0]["url"]
    raw = (await client.get(url, headers=tenant)).content
    with Image.open(io.BytesIO(raw)) as im:
        assert max(im.size) <= 2000


# ── only finance viewers open the files ──────────────────────────────────────────────────────

async def test_only_finance_viewers_open_attachments_even_right_after_upload(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    url = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]["url"]
    tech = await _staff(client, tenant, db, {"can_view_stock": True, "can_create_expenses": True})
    r = await client.get(url, headers=tech)
    assert r.status_code == 403 and b"%PDF" not in r.content       # not "a fresh upload, open to all"
    assert (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tech)).status_code == 403
    finance = await _staff(client, tenant, db, {"can_view_finance": True})
    assert (await client.get(url, headers=finance)).status_code == 200


async def test_a_file_whose_record_is_gone_does_not_open(client, tenant, db):
    eid = await _expense(client, tenant)
    url = (await _attach(client, tenant, "expense", eid)).json()["items"][0]["url"]
    await db.delete(await db.get(Expense, eid))
    await db.commit()
    assert (await client.get(url, headers=tenant)).status_code == 404     # fails closed, owner too


async def test_the_check_fails_closed_when_it_cannot_decide(client, tenant, db, monkeypatch):
    eid = await _expense(client, tenant)
    url = (await _attach(client, tenant, "expense", eid)).json()["items"][0]["url"]
    from backend.services import record_attachments as ra

    async def boom(*a, **k):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(ra, "load_parent", boom)
    r = await client.get(url, headers=tenant)
    assert r.status_code == 403 and b"%PDF" not in r.content


# ── isolation trio ───────────────────────────────────────────────────────────────────────────

async def test_isolation_another_shop_gets_404_everywhere(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    eid = await _expense(client, tenant)
    url = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]["url"]
    att = (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tenant)).json()["items"][0]["id"]
    other = await _other_shop(client)
    for rtype, rid in (("transaction", tid), ("expense", eid)):
        assert (await client.get(f"/api/finance/attachments/{rtype}/{rid}", headers=other)).status_code == 404
        assert (await _attach(client, other, rtype, rid)).status_code == 404
    assert (await client.get(url, headers=other)).status_code == 404
    assert (await client.delete(f"/api/finance/attachments/{att}", headers=other)).status_code == 404
    assert (await client.get(f"/api/finance/expenses/{eid}", headers=other)).status_code == 404
    assert (await db.execute(select(func.count()).select_from(RecordAttachment))).scalar_one() == 1


async def test_isolation_a_role_without_finance_gets_403(client, tenant, db):
    aid, tid = await _txn(client, tenant)
    att = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]
    tech = await _staff(client, tenant, db, {"can_view_stock": True})
    assert (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tech)).status_code == 403
    assert (await _attach(client, tech, "transaction", tid)).status_code == 403
    assert (await client.delete(f"/api/finance/attachments/{att['id']}", headers=tech)).status_code == 403
    assert (await client.get(att["url"], headers=tech)).status_code == 403


async def test_isolation_a_role_scoped_away_from_the_record_gets_403(client, tenant, db):
    aid, tid = await _txn(client, tenant, name="Till A")
    bid, _ = await _txn(client, tenant, name="Till B")
    url = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]["url"]
    only_b = await _staff(client, tenant, db, {"can_view_finance": True}, account_ids=[bid])
    assert (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=only_b)).status_code == 403
    assert (await _attach(client, only_b, "transaction", tid)).status_code == 403
    assert (await client.get(url, headers=only_b)).status_code == 403
    # an expense in a location the role doesn't cover
    me = await _me(client, tenant)
    loc = Location(org_id=me["org_id"], name="Branch 2")
    db.add(loc)
    await db.commit()
    eid = await _expense(client, tenant, location_id=loc.id)
    eurl = (await _attach(client, tenant, "expense", eid)).json()["items"][0]["url"]
    home = await _staff(client, tenant, db, {"can_view_finance": True, "can_create_expenses": True},
                        location_scope="selected", location_ids=f'["{me["location_id"]}"]')
    assert (await client.get(f"/api/finance/attachments/expense/{eid}", headers=home)).status_code == 403
    assert (await client.get(eurl, headers=home)).status_code == 403
    assert eid not in [e["id"] for e in (await client.get("/api/finance/expenses", headers=home)).json()["items"]]


async def test_older_transactions_files_need_the_any_period_right(client, tenant, db):
    """Review 2: the ledger's date floor applies to a transaction's files too (list, attach, open,
    delete), so a today-only role can't reach older money movements through them."""
    from datetime import timedelta

    from backend.services.dates import now_utc
    _, tid = await _txn(client, tenant)
    att = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]
    t = (await db.execute(select(Transaction).where(Transaction.id == tid))).scalar_one()
    t.actual_date = now_utc().replace(tzinfo=None) - timedelta(days=3)
    await db.commit()
    today_only = await _staff(client, tenant, db, {"can_view_finance": True, "can_correct_transactions": True})
    assert (await client.get(f"/api/finance/attachments/transaction/{tid}", headers=today_only)).status_code == 403
    assert (await _attach(client, today_only, "transaction", tid)).status_code == 403
    assert (await client.get(att["url"], headers=today_only)).status_code == 403
    assert (await client.delete(f"/api/finance/attachments/{att['id']}", headers=today_only)).status_code == 403
    any_period = await _staff(client, tenant, db, {"can_view_finance": True, "can_view_cashflow_any_period": True})
    assert (await client.get(att["url"], headers=any_period)).status_code == 200


async def test_removing_a_file_needs_correct_transactions_and_respects_the_accounting_lock(client, tenant, db):
    """Review 3: a receipt is evidence. Taking one off needs "Correct account transactions", and a
    transaction already sent to QuickBooks keeps its files."""
    from backend.models import IntegrationMapping
    _, tid = await _txn(client, tenant)
    att = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]
    viewer = await _staff(client, tenant, db, {"can_view_finance": True})
    r = await client.delete(f"/api/finance/attachments/{att['id']}", headers=viewer)
    assert r.status_code == 403 and "Correct account transactions" in r.text
    eid = await _expense(client, tenant)
    eatt = (await _attach(client, tenant, "expense", eid)).json()["items"][0]
    clerk = await _staff(client, tenant, db, {"can_view_finance": True, "can_create_expenses": True})
    assert (await client.delete(f"/api/finance/attachments/{eatt['id']}", headers=clerk)).status_code == 403
    me = await _me(client, tenant)
    db.add(IntegrationMapping(org_id=me["org_id"], integration="qbo", entity_type="transaction", local_id=tid,
                              remote_id="Q-9"))
    await db.commit()
    r = await client.delete(f"/api/finance/attachments/{att['id']}", headers=tenant)
    assert r.status_code == 409 and "Already sent to QuickBooks" in r.text
    assert len((await client.get(f"/api/finance/attachments/transaction/{tid}", headers=tenant)).json()["items"]) == 1


async def test_stored_bytes_are_erased_only_after_the_removal_commits(client, tenant, db, monkeypatch):
    """Review 3: erase after commit, so a removal that rolls back never leaves a dangling file."""
    from backend.services import record_attachments as ra
    _, tid = await _txn(client, tenant)
    att = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]
    seen = {}
    real = ra.erase_bytes

    async def spy(session, gone):
        seen["in_txn"] = session.in_transaction()
        seen["called"] = True
        return await real(session, gone)
    monkeypatch.setattr(ra, "erase_bytes", spy)
    r = await client.delete(f"/api/finance/attachments/{att['id']}", headers=tenant)
    assert r.status_code == 200, r.text
    assert seen == {"in_txn": False, "called": True}

    # and a removal that fails before commit erases nothing
    att = (await _attach(client, tenant, "transaction", tid)).json()["items"][0]
    seen.clear()

    async def boom(*a, **k):
        raise RuntimeError("audit down")
    monkeypatch.setattr(ra, "_log", boom)
    assert (await client.delete(f"/api/finance/attachments/{att['id']}", headers=tenant)).status_code == 500
    assert seen == {}
    assert (await client.get(att["url"], headers=tenant)).status_code == 200   # still there, bytes and all


async def test_only_photos_and_pdfs_are_accepted_by_their_content(client, tenant, db):
    """Review 7: the bytes decide the type. An SVG or HTML page dressed up as a PDF or a PNG is
    refused, and a real PDF sent as image/png is stored as a PDF."""
    _, tid = await _txn(client, tenant)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    html = b"<html><script>alert(1)</script></html>"
    for raw, claimed, name in ((svg, "image/svg+xml", "x.svg"), (svg, "image/png", "x.png"),
                               (html, "application/pdf", "x.pdf"), (b"PK\x03\x04zip", "application/pdf", "a.pdf")):
        data = f"data:{claimed};base64," + base64.b64encode(raw).decode()
        r = await _attach(client, tenant, "transaction", tid, data=data, name=name)
        assert r.status_code == 415 and "Only photos" in r.text, (name, r.text)
    eid_r = await client.post("/api/finance/expenses", headers=tenant, json={
        "description": "Glue", "amount": 9.99, "receipt": {"data": "data:image/jpeg;base64,"
                                                           + base64.b64encode(svg).decode(), "name": "r.jpg"}})
    assert eid_r.status_code == 415
    assert (await db.execute(select(func.count()).select_from(RecordAttachment))).scalar_one() == 0
    disguised = "data:image/png;base64," + base64.b64encode(b"%PDF-1.4 real pdf").decode()
    r = await _attach(client, tenant, "transaction", tid, data=disguised, name="scan.png")
    assert r.status_code == 201, r.text
    assert r.json()["items"][0]["mime"] == "application/pdf"


# ── P2-10: one-step receipt, missing receipts ────────────────────────────────────────────────

async def test_receipt_and_expense_in_one_step(client, tenant, db):
    tech = await _staff(client, tenant, db, {"can_create_expenses": True})
    r = await client.post("/api/finance/expenses", headers=tech, json={
        "description": "Screws", "amount": 4.2, "receipt": {"data": _png(), "name": "r.png"}})
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    assert r.json()["attachment_id"]
    d = (await client.get(f"/api/finance/expenses/{eid}", headers=tenant)).json()
    assert len(d["attachments"]) == 1
    # the technician who took it can't open it back: finance only
    assert (await client.get(d["attachments"][0]["url"], headers=tech)).status_code == 403
    # a bad receipt saves nothing at all
    big = "data:image/png;base64," + base64.b64encode(b"0" * (10 * 1024 * 1024 + 10)).decode()
    r = await client.post("/api/finance/expenses", headers=tech, json={
        "description": "Too big", "amount": 1, "receipt": {"data": big}})
    assert r.status_code == 413
    assert (await db.execute(select(func.count()).select_from(Expense).where(Expense.description == "Too big"))).scalar_one() == 0


async def test_missing_receipts_lists_paid_out_money_without_a_file(client, tenant, db):
    aid, with_file = await _txn(client, tenant)
    await _attach(client, tenant, "transaction", with_file)
    r = await client.post("/api/cash/transactions", headers=tenant, json={
        "account_id": aid, "txn_type": "expense", "amount": 7, "comment": "No slip"})
    assert r.status_code == 201
    e_bare = await _expense(client, tenant)
    e_file = await _expense(client, tenant)
    await _attach(client, tenant, "expense", e_file)
    r = await client.get("/api/finance/missing-receipts", headers=tenant)
    assert r.status_code == 200, r.text
    got = {(i["kind"], i["id"]) for i in r.json()["items"]}
    assert ("expense", e_bare) in got and ("expense", e_file) not in got
    assert ("transaction", with_file) not in got
    assert any(i["kind"] == "transaction" and i["description"] == "No slip" for i in r.json()["items"])
    # income never shows up as a missing receipt
    assert all(i["kind"] != "transaction" or i["amount"] > 0 for i in r.json()["items"])
    # the expense list filter agrees
    ids = [e["id"] for e in (await client.get("/api/finance/expenses?missing_receipt=true", headers=tenant)).json()["items"]]
    assert e_bare in ids and e_file not in ids
    tech = await _staff(client, tenant, db, {"can_create_expenses": True})
    assert (await client.get("/api/finance/missing-receipts", headers=tech)).status_code == 403


async def test_missing_receipts_pages_in_the_database(client, tenant, db, monkeypatch):
    """Review 8: the page is picked in SQL (newest first, across both kinds), so a shop with
    thousands of bare expenses never loads them all; pages don't overlap and total is exact."""
    from datetime import date, timedelta
    aid, _ = await _txn(client, tenant)
    for i in range(4):
        await _expense(client, tenant, expense_date=(date.today() - timedelta(days=10 + i)).isoformat())
    for i in range(3):
        r = await client.post("/api/cash/transactions", headers=tenant, json={
            "account_id": aid, "txn_type": "expense", "amount": 1 + i, "comment": f"slip {i}"})
        assert r.status_code == 201
    full = (await client.get("/api/finance/missing-receipts?limit=100", headers=tenant)).json()
    assert full["total"] == len(full["items"]) == 8      # 4 expenses + 3 slips + the helper's expense txn
    dates = [i["date"] for i in full["items"]]
    assert dates == sorted(dates, reverse=True)
    seen = []
    for skip in (0, 3, 6):
        page = (await client.get(f"/api/finance/missing-receipts?skip={skip}&limit=3", headers=tenant)).json()
        assert page["total"] == 8
        seen += [(i["kind"], i["id"]) for i in page["items"]]
    assert seen == [(i["kind"], i["id"]) for i in full["items"]]
    # only the page's rows are loaded, never every expense
    loaded = []
    from sqlalchemy import event
    engine = db.bind     # the test engine the app's sessions use too

    def count_rows(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith("SELECT EXPENSES."):
            loaded.append(statement)
    event.listen(engine.sync_engine, "before_cursor_execute", count_rows)
    try:
        page = (await client.get("/api/finance/missing-receipts?skip=4&limit=2", headers=tenant)).json()   # two expenses
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_rows)
    assert len(page["items"]) == 2 and loaded and all(" IN " in s.upper() for s in loaded)
