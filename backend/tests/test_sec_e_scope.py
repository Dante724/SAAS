"""Security fix wave, PR E: access inside one shop (location and own-record limits).

Ports of the isolation review's exploits (docs/audits/security-2026-11-14/isolation.md M1-M4, ML3,
L1): each test asserts the exploit is blocked AND the legitimate path still works.

Cast (fixture `two_branches`):
- the owner (unrestricted), branch L1 (the first location) and branch L2;
- M: a branch manager limited to L1, every right (legacy permissions {} = all on);
- T: a technician limited to their own jobs and their own contacts (every right);
- Z: a role with every right switched off;
- O1: a job at L1 assigned to M, invoiced; O2: a job at L2 for "Secret Branch2 Customer", invoiced
  by the owner; O2b: a second, uninvoiced L2 job.
"""
import ast
import json
import pathlib
import uuid

import pytest
from sqlalchemy import func, select

from backend.models import (
    AuditLog,
    ChatMessage,
    ChatThread,
    Client,
    Employee,
    Invoice,
    Lead,
    Order,
    OrderLine,
    Organisation,
    PaymentIntent,
    Role,
    StaffNotification,
    TimeEntry,
)
from backend.services.auth import hash_password

PW = "pw-scope-12345"


async def _login(client, email, pw=PW):
    r = await client.post("/api/auth/token", data={"username": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _person(client, db, org_id, loc, role_id, name):
    email = f"{name.lower()}-{uuid.uuid4().hex[:8]}@scope-e.test"
    emp = Employee(org_id=org_id, location_id=loc, role_id=role_id, name=name, email=email,
                   password_hash=hash_password(PW), active=True)
    db.add(emp)
    await db.commit()
    return emp.id, await _login(client, email), email


async def _role(db, org_id, name, **cols):
    cols.setdefault("permissions", {})
    r = Role(org_id=org_id, name=f"{name}-{uuid.uuid4().hex[:4]}", **cols)
    db.add(r)
    await db.commit()
    return r.id


async def _job(client, H, cid, loc, price=100):
    r = await client.post("/api/orders", headers=H, json={"client_id": cid, "location_id": loc, "complaint": "screen"})
    assert r.status_code in (200, 201), r.text
    oid = r.json()["id"]
    r = await client.post(f"/api/orders/{oid}/lines", headers=H, json={
        "line_type": "labour", "kind": "service", "description": "Fix", "qty": 1, "unit_price": price})
    assert r.status_code in (200, 201), r.text
    return oid


async def _invoice(client, H, *oids):
    r = await client.post("/api/finance/invoices", headers=H, json={"order_ids": list(oids)})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


@pytest.fixture
async def two_branches(client, tenant, db):
    H = tenant
    me = (await client.get("/api/auth/me", headers=H)).json()
    org_id, owner_id = me["org_id"], me["id"]
    l1 = (await client.get("/api/staff/locations", headers=H)).json()["items"][0]["id"]
    r = await client.post("/api/staff/locations", headers=H, json={"name": "Branch 2"})
    assert r.status_code == 201, r.text
    l2 = r.json()["id"]

    m_role = await _role(db, org_id, "Branch1", location_scope="selected", location_ids=json.dumps([l1]))
    t_role = await _role(db, org_id, "Own", order_scope="own", contact_scope="own")
    z_role = await _role(db, org_id, "Nothing", perms_explicit=True)
    m_id, M, m_email = await _person(client, db, org_id, l1, m_role, "Manny")
    t_id, T, t_email = await _person(client, db, org_id, l1, t_role, "Tina")
    z_id, Z, _ = await _person(client, db, org_id, l1, z_role, "Zed")

    secret = (await client.post("/api/clients", headers=H, json={"name": "Secret Branch2 Customer",
                                                                  "phone": "+15550002222"})).json()["id"]
    c1 = (await client.post("/api/clients", headers=H, json={"name": "Branch1 Customer"})).json()["id"]
    o2 = await _job(client, H, secret, l2)
    o2b = await _job(client, H, secret, l2)
    o1 = await _job(client, H, c1, l1)
    r = await client.patch(f"/api/orders/{o1}/assign", headers=H, json={"assigned_to_id": m_id})
    assert r.status_code == 200, r.text
    inv2 = await _invoice(client, H, o2)
    inv1 = await _invoice(client, H, o1)
    return {"H": H, "org": org_id, "owner": owner_id, "l1": l1, "l2": l2,
            "M": M, "m_id": m_id, "m_email": m_email, "m_role": m_role,
            "T": T, "t_id": t_id, "t_email": t_email, "Z": Z, "z_id": z_id,
            "secret": secret, "c1": c1, "o1": o1, "o2": o2, "o2b": o2b, "inv1": inv1, "inv2": inv2}


# 1 ─ M1: the invoice list and its customer-name search keep to the viewer's branch
@pytest.mark.asyncio
async def test_invoice_list_and_search_hide_other_branch(client, two_branches):
    s = two_branches
    r = await client.get("/api/finance/invoices", headers=s["M"])
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert s["inv2"] not in ids and s["inv1"] in ids
    assert "Secret Branch2" not in r.text
    r = await client.get("/api/finance/invoices?search=Secret", headers=s["M"])
    assert r.json()["total"] == 0 and r.json()["items"] == []
    # the owner still sees both; a branch filter for the other branch is refused, not emptied
    r = await client.get("/api/finance/invoices", headers=s["H"])
    assert {s["inv1"], s["inv2"]} <= {i["id"] for i in r.json()["items"]}
    assert (await client.get(f"/api/finance/invoices?location_id={s['l2']}", headers=s["M"])).status_code == 403
    assert (await client.get(f"/api/finance/invoices?location_id={s['l1']}", headers=s["M"])).status_code == 200
    # own-jobs technician: only invoices for jobs assigned to them or nobody
    r = await client.get("/api/finance/invoices", headers=s["T"])
    t_ids = {i["id"] for i in r.json()["items"]}
    assert s["inv1"] not in t_ids          # O1 is assigned to M


# 2 ─ M1: every single-invoice route refuses another branch's invoice, with a plain message
@pytest.mark.asyncio
async def test_invoice_detail_print_render_einvoice_send_pay_refused_other_branch(client, two_branches):
    s = two_branches
    H, M, inv2 = s["H"], s["M"], s["inv2"]
    assert (await client.post(f"/api/finance/invoices/{inv2}/einvoice", headers=H)).status_code == 200
    calls = [
        ("GET", f"/api/finance/invoices/{inv2}", None),
        ("GET", f"/api/print/invoices/{inv2}", None),
        ("GET", f"/api/finance/invoices/{inv2}/einvoice.xml", None),
        ("POST", f"/api/finance/invoices/{inv2}/einvoice", None),
        ("PATCH", f"/api/finance/invoices/{inv2}/einvoice", {"status": "cleared"}),
        ("POST", f"/api/finance/invoices/{inv2}/send", {"channel": "email", "to": "x@example.com"}),
        ("POST", f"/api/finance/invoices/{inv2}/pay", {"method": "balance", "amount": 1}),
        ("PATCH", f"/api/finance/invoices/{inv2}", {"display_mode": "simplified"}),
        ("DELETE", f"/api/finance/invoices/{inv2}", None),
    ]
    for method, url, body in calls:
        r = await client.request(method, url, headers=M, json=body)
        assert r.status_code == 403, (method, url, r.status_code, r.text)
        assert "Secret" not in r.text
    r = await client.get(f"/api/finance/invoices/{inv2}", headers=M)
    assert "branch" in r.text.lower() or "access" in r.text.lower()
    # the owner: every read and write still works
    for method, url, body in calls[:3] + calls[7:8]:
        r = await client.request(method, url, headers=H, json=body)
        assert r.status_code == 200, (method, url, r.status_code, r.text)
    # M keeps full use of their own branch's invoice
    assert (await client.get(f"/api/finance/invoices/{s['inv1']}", headers=M)).status_code == 200
    assert (await client.get(f"/api/print/invoices/{s['inv1']}", headers=M)).status_code == 200
    assert (await client.patch(f"/api/finance/invoices/{s['inv1']}", headers=M,
                               json={"display_mode": "simplified"})).status_code == 200


# 3 ─ M2: a job id in the body can't be billed from outside its branch
@pytest.mark.asyncio
async def test_create_invoice_with_body_order_id_out_of_scope(client, db, two_branches):
    s = two_branches
    for body in ({"order_ids": [s["o2b"]]}, {"order_id": s["o2b"]}):
        r = await client.post("/api/finance/invoices", headers=s["M"], json=body)
        assert r.status_code == 403, (body, r.text)
    n = (await db.execute(select(func.count()).select_from(Invoice).where(
        Invoice.order_id == s["o2b"]))).scalar()
    assert n == 0
    # unknown ids are still dropped silently (today's behaviour), and an in-scope job bills fine
    o1b = await _job(client, s["H"], s["c1"], s["l1"])
    r = await client.post("/api/finance/invoices", headers=s["M"], json={"order_ids": [o1b, "nope"]})
    assert r.status_code == 201, r.text


# 4 ─ M2: attaching another branch's job, and crediting another branch's invoice
@pytest.mark.asyncio
async def test_attach_order_from_other_branch_refused(client, two_branches):
    s = two_branches
    r = await client.post(f"/api/finance/invoices/{s['inv1']}/orders", headers=s["M"], json={"order_id": s["o2b"]})
    assert r.status_code == 403, r.text
    r = await client.get(f"/api/finance/invoices/{s['inv1']}", headers=s["M"])
    assert [o["id"] for o in r.json()["orders"]] == [s["o1"]]


@pytest.mark.asyncio
async def test_credit_note_on_other_branch_invoice_refused(client, two_branches):
    s = two_branches
    body = {"invoice_id": s["inv2"], "reason": "x", "lines": [{"description": "Refund", "qty": 1, "unit_price": 5}]}
    r = await client.post("/api/finance/credit-notes", headers=s["M"], json=body)
    assert r.status_code == 403, r.text
    r = await client.post("/api/finance/credit-notes", headers=s["H"], json=body)
    assert r.status_code == 201, r.text


# 5 ─ M2: pay links
@pytest.mark.asyncio
async def test_checkout_pay_link_for_other_branch_order_refused(client, db, two_branches):
    s = two_branches
    r = await client.post("/api/payments/checkout", headers=s["M"], json={"order_id": s["o2b"], "amount": 10})
    assert r.status_code == 403, r.text
    n = (await db.execute(select(func.count()).select_from(PaymentIntent).where(
        PaymentIntent.order_id == s["o2b"]))).scalar()
    assert n == 0
    r = await client.post("/api/payments/checkout", headers=s["H"], json={"order_id": s["o2b"], "amount": 10})
    assert r.status_code == 201, r.text
    link = r.json()["id"]
    r = await client.get("/api/payments/intents", headers=s["M"])
    assert link not in {i["id"] for i in r.json()["items"]}
    assert (await client.get(f"/api/payments/intents/{link}", headers=s["M"])).status_code == 403
    assert (await client.post(f"/api/payments/intents/{link}/revoke", headers=s["M"])).status_code == 403
    assert (await client.get(f"/api/payments/intents/{link}", headers=s["H"])).status_code == 200
    r = await client.post("/api/payments/checkout", headers=s["M"], json={"order_id": s["o1"], "amount": 10})
    assert r.status_code == 201, r.text


# 6 ─ M2: timers and manual time on another branch's job
@pytest.mark.asyncio
async def test_timer_start_switch_manual_on_other_branch_job_refused(client, db, two_branches):
    s = two_branches
    M, o2 = s["M"], s["o2"]
    lines_before = (await db.execute(select(func.count()).select_from(OrderLine).where(
        OrderLine.order_id == o2))).scalar()
    r = await client.post("/api/timeclock/start", headers=M, json={"order_id": o2})
    assert r.status_code == 403, r.text
    r = await client.post("/api/timeclock/switch", headers=M, json={"order_id": o2})
    assert r.status_code == 403, r.text
    r = await client.post("/api/timeclock/entries", headers=M, json={
        "order_id": o2, "started_at": "2026-11-10T09:00:00Z", "duration_min": 30})
    assert r.status_code == 403, r.text
    assert (await client.get(f"/api/timeclock/entries?order_id={o2}", headers=M)).status_code == 403
    n = (await db.execute(select(func.count()).select_from(TimeEntry).where(TimeEntry.order_id == o2))).scalar()
    assert n == 0
    lines_after = (await db.execute(select(func.count()).select_from(OrderLine).where(
        OrderLine.order_id == o2))).scalar()
    assert lines_after == lines_before
    # their own branch's job still times fine
    r = await client.post("/api/timeclock/start", headers=M, json={"order_id": s["o1"]})
    assert r.status_code == 201, r.text


# 7 ─ a technician on a line of someone else's job keeps timing their own line (My Work)
@pytest.mark.asyncio
async def test_timer_on_own_line_of_someone_elses_job_allowed(client, db, two_branches):
    s = two_branches
    o3 = await _job(client, s["H"], s["c1"], s["l1"])
    await client.patch(f"/api/orders/{o3}/assign", headers=s["H"], json={"assigned_to_id": s["owner"]})
    line = (await db.execute(select(OrderLine).where(OrderLine.order_id == o3))).scalars().first()
    line.technician_id = s["t_id"]
    await db.commit()
    r = await client.post("/api/timeclock/start", headers=s["T"], json={"order_line_id": line.id})
    assert r.status_code == 201, r.text
    r = await client.post("/api/timeclock/start?switch=true", headers=s["T"],
                          json={"order_id": o3, "order_line_id": line.id})
    assert r.status_code == 201, r.text
    # the line is the grant: the bare job (not theirs) is still refused
    r = await client.post("/api/timeclock/start?switch=true", headers=s["T"], json={"order_id": o3})
    assert r.status_code == 403, r.text


# 8 ─ M2: memberships routes on another branch's job, and a client outside "own contacts"
@pytest.mark.asyncio
async def test_memberships_order_routes_respect_record_scope(client, two_branches):
    s = two_branches
    M, o2 = s["M"], s["o2"]
    assert (await client.get(f"/api/memberships/order/{o2}", headers=M)).status_code == 403
    assert (await client.post(f"/api/memberships/order/{o2}/apply", headers=M)).status_code == 403
    assert (await client.post(f"/api/memberships/order/{o2}/snooze", headers=M)).status_code == 403
    r = await client.post("/api/memberships", headers=M, json={
        "plan_id": "any", "client_id": s["secret"], "order_id": o2})
    assert r.status_code == 403, r.text
    assert (await client.get(f"/api/memberships/for?client_id={s['secret']}", headers=s["T"])).status_code == 403
    assert (await client.get(f"/api/memberships/order/{s['o1']}", headers=M)).status_code == 200
    assert (await client.get(f"/api/memberships/for?client_id={s['secret']}", headers=s["H"])).status_code == 200


async def _thread(db, org, client_id=None, phone=None, body="hello there", order_id=None):
    t = ChatThread(org_id=org, channel="sms", contact_phone=phone or f"+1555{uuid.uuid4().int % 10**7:07d}",
                   client_id=client_id, order_id=order_id, status="new", is_spam=False)
    db.add(t)
    await db.flush()
    db.add(ChatMessage(thread_id=t.id, direction="in", body=body, status="received"))
    await db.commit()
    return t.id


# 9 ─ ML3: chats need "See customer chats" and follow contact and job scope
@pytest.mark.asyncio
async def test_chats_need_right_and_scope(client, db, two_branches):
    s = two_branches
    secret_thread = await _thread(db, s["org"], client_id=s["secret"], body="my secret message")
    mine = Client(org_id=s["org"], name="Tina's client", manager_id=s["t_id"])
    db.add(mine)
    await db.commit()
    mine_thread = await _thread(db, s["org"], client_id=mine.id)
    unknown = await _thread(db, s["org"])
    branch2_job_thread = await _thread(db, s["org"], order_id=s["o2"])

    Z, T, M = s["Z"], s["T"], s["M"]
    assert (await client.get("/api/chats/threads", headers=Z)).status_code == 403
    assert (await client.get(f"/api/chats/threads/{mine_thread}/messages", headers=Z)).status_code == 403

    r = await client.get("/api/chats/threads", headers=T)
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert mine_thread in ids and secret_thread not in ids and unknown not in ids
    assert r.json()["counts"]["all"] == len([i for i in r.json()["items"]])
    assert (await client.get(f"/api/chats/threads/{secret_thread}/messages", headers=T)).status_code == 403
    r = await client.post(f"/api/chats/threads/{secret_thread}/send", headers=T, json={"body": "hi"})
    assert r.status_code == 403, r.text
    assert (await client.get(f"/api/chats/threads/{mine_thread}/messages", headers=T)).status_code == 200

    # branch desk: unknown numbers stay visible (E3), another branch's job thread doesn't
    r = await client.get("/api/chats/threads", headers=M)
    ids = {i["id"] for i in r.json()["items"]}
    assert unknown in ids and secret_thread in ids and branch2_job_thread not in ids
    r = await client.get("/api/chats/threads", headers=s["H"])
    assert {secret_thread, mine_thread, unknown, branch2_job_thread} <= {i["id"] for i in r.json()["items"]}


# 10 ─ ML3: inquiries need "See inquiries" and follow location and contact scope
@pytest.mark.asyncio
async def test_leads_need_right_and_scope(client, db, two_branches):
    s = two_branches
    l1_lead = Lead(org_id=s["org"], location_id=s["l1"], name="Branch1 lead", phone="+15550001", manager_id=s["owner"])
    l2_lead = Lead(org_id=s["org"], location_id=s["l2"], name="Branch2 lead", phone="+15550002", manager_id=s["owner"])
    tinas = Lead(org_id=s["org"], location_id=s["l1"], name="Tina lead", phone="+15550003", manager_id=s["t_id"])
    pool = Lead(org_id=s["org"], location_id=s["l1"], name="Pool lead", phone="+15550004")
    db.add_all([l1_lead, l2_lead, tinas, pool])
    await db.commit()

    Z, M, T = s["Z"], s["M"], s["T"]
    for url in ("/api/leads/board", "/api/leads", f"/api/leads/{l1_lead.id}", f"/api/feed/lead/{l1_lead.id}"):
        assert (await client.get(url, headers=Z)).status_code == 403, url

    names = {c["name"] for c in (await client.get("/api/leads", headers=M)).json()["items"]}
    assert "Branch2 lead" not in names and "Branch1 lead" in names
    board = (await client.get("/api/leads/board", headers=M)).json()
    assert "Branch2 lead" not in json.dumps(board)
    assert (await client.get(f"/api/leads/{l2_lead.id}", headers=M)).status_code == 403
    assert (await client.get(f"/api/feed/lead/{l2_lead.id}", headers=M)).status_code == 403
    assert (await client.patch(f"/api/leads/{l2_lead.id}", headers=M, json={"name": "x"})).status_code == 403

    names = {c["name"] for c in (await client.get("/api/leads", headers=T)).json()["items"]}
    assert names == {"Tina lead", "Pool lead"}
    assert (await client.get(f"/api/leads/{l1_lead.id}", headers=T)).status_code == 403
    assert (await client.get(f"/api/leads/{tinas.id}", headers=T)).status_code == 200

    names = {c["name"] for c in (await client.get("/api/leads", headers=s["H"])).json()["items"]}
    assert {"Branch1 lead", "Branch2 lead", "Tina lead", "Pool lead"} <= names


PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
       "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


# 11 ─ L1: a photo of a hidden job can't be opened by its id
@pytest.mark.asyncio
async def test_media_blob_of_hidden_job_refused(client, two_branches):
    s = two_branches
    H, M = s["H"], s["M"]
    bid = (await client.post("/api/media", headers=H, json={"data": PNG, "name": "p.png"})).json()["id"]
    r = await client.patch(f"/api/orders/{s['o2']}/intake-photos", headers=H, json={"photos": [bid]})
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/media/{bid}", headers=M)).status_code == 403
    assert (await client.get(f"/api/media/{bid}", headers=H)).status_code == 200
    # re-attaching the id to their own job doesn't hand it over (the first owner keeps it)
    await client.patch(f"/api/orders/{s['o1']}/intake-photos", headers=M, json={"photos": [bid]})
    assert (await client.get(f"/api/media/{bid}", headers=M)).status_code == 403
    # an unattached upload (a product image, a logo) stays shop-wide, as today
    other = (await client.post("/api/media", headers=H, json={"data": PNG, "name": "logo.png"})).json()["id"]
    assert (await client.get(f"/api/media/{other}", headers=M)).status_code == 200
    # a photo on their own job opens
    own = (await client.post("/api/media", headers=M, json={"data": PNG, "name": "o1.png"})).json()["id"]
    await client.patch(f"/api/orders/{s['o1']}/intake-photos", headers=M, json={"photos": [own]})
    assert (await client.get(f"/api/media/{own}", headers=M)).status_code == 200


# 12 ─ M3 (built by PR L, proven here): pay is hidden in the audit list and SIEM export
@pytest.mark.asyncio
async def test_audit_log_hides_pay_without_right(client, db, two_branches):
    s = two_branches
    no_pay = await _role(db, s["org"], "Settings", perms_explicit=True,
                         permissions={"can_manage_settings": True, "can_manage_employees": True})
    with_pay = await _role(db, s["org"], "PaySettings", perms_explicit=True,
                           permissions={"can_manage_settings": True, "can_view_pay_in_activity_log": True})
    _, NP, _ = await _person(client, db, s["org"], s["l1"], no_pay, "Nopay")
    _, WP, _ = await _person(client, db, s["org"], s["l1"], with_pay, "Withpay")
    r = await client.patch(f"/api/staff/employees/{s['t_id']}", headers=s["H"],
                           json={"wage_type": "hourly", "wage_value": 7654.32})
    assert r.status_code == 200, r.text
    # The amount has a decimal point so it can't turn up by chance inside a random id or number
    # elsewhere in the log (CI once matched "98765" inside "269058798765").
    for path in ("/api/compliance/audit", "/api/siem/audit.ndjson"):
        r = await client.get(path, headers=NP)
        assert r.status_code == 200, r.text
        assert "7654.32" not in r.text
        r = await client.get(path, headers=WP)
        assert "7654.32" in r.text


# 13 ─ M3/E8 (location filter built by PR L): a branch manager doesn't see the other branch's rows
@pytest.mark.asyncio
async def test_audit_log_filtered_by_location(client, two_branches):
    s = two_branches
    r = await client.get(f"/api/compliance/audit?entity_id={s['o2']}", headers=s["H"])
    assert r.json()["items"], "the owner sees O2's rows"
    r = await client.get(f"/api/compliance/audit?entity_id={s['o2']}", headers=s["M"])
    assert r.status_code == 200 and r.json()["items"] == []
    r = await client.get(f"/api/compliance/audit?entity_id={s['o1']}", headers=s["M"])
    assert r.json()["items"]


# 14 ─ M4: whole-shop exports need the right, a fresh confirmation, keep to the scope, tell the owner
@pytest.mark.asyncio
async def test_bulk_and_gdpr_export_need_right_step_up_scope_and_notify(client, db, two_branches):
    s = two_branches
    no_export = await _role(db, s["org"], "OwnSettings", perms_explicit=True, contact_scope="own",
                            permissions={"can_manage_settings": True, "can_export_clients": False,
                                         "can_export_whole_shop": False})
    _, X, _ = await _person(client, db, s["org"], s["l1"], no_export, "Xen")
    for url in ("/api/bulk/clients", "/api/compliance/gdpr/export-org"):
        assert (await client.get(url, headers=X)).status_code == 403, url

    M = s["M"]
    for url in ("/api/bulk/clients", "/api/compliance/gdpr/export-org"):
        r = await client.get(url, headers=M)
        assert r.status_code == 403, (url, r.text)
        assert "step_up_required" in r.text
    r = await client.post("/api/auth/step-up", headers=M, json={"password": "wrong-password"})
    assert r.status_code in (401, 403), r.text
    r = await client.post("/api/auth/step-up", headers=M, json={"password": PW})
    assert r.status_code == 200, r.text
    SU = {**M, "X-Step-Up": r.json()["step_up_token"]}

    r = await client.get("/api/bulk/clients", headers=SU)
    assert r.status_code == 200, r.text
    names = {c["name"] for c in r.json()["items"]}
    assert "Branch1 Customer" in names and "Secret Branch2 Customer" not in names
    r = await client.get("/api/compliance/gdpr/export-org", headers=SU)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {o["id"] for o in body["orders"]} == {s["o1"]}
    assert "Secret Branch2" not in r.text
    r = await client.get("/api/bulk/employees", headers=SU)
    assert r.status_code == 200, r.text

    bells = (await db.execute(select(StaffNotification).where(
        StaffNotification.employee_id == s["owner"], StaffNotification.kind == "security.export"))).scalars().all()
    assert bells and "Manny" in bells[0].title + (bells[0].body or "")
    logged = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == s["org"], AuditLog.action == "export.whole_shop"))).scalars().all()
    assert len(logged) >= 2 and all(r.actor_id == s["m_id"] for r in logged)

    # the step-up token belongs to M's session: it's not a sign-in, and not someone else's
    tok = SU["X-Step-Up"]
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})).status_code == 401
    assert (await client.get("/api/bulk/clients", headers={**s["H"], "X-Step-Up": tok})).status_code == 403
    # the owner: everything, after the same one prompt
    owner_email = (await client.get("/api/auth/me", headers=s["H"])).json()["email"]
    assert owner_email
    r = await client.post("/api/auth/step-up", headers=s["H"], json={"password": "pw-test-12345"})
    assert r.status_code == 200, r.text
    r = await client.get("/api/bulk/clients", headers={**s["H"], "X-Step-Up": r.json()["step_up_token"]})
    assert "Secret Branch2 Customer" in {c["name"] for c in r.json()["items"]}


# 15 ─ the step-up prompt: 5 wrong 2-step codes lock it (checked before the code), not a session
@pytest.mark.asyncio
async def test_step_up_limits(client, db, two_branches):
    from backend.services.crypto import encrypt
    from backend.services.mfa import new_secret, totp
    s = two_branches
    secret = new_secret()
    emp = (await db.execute(select(Employee).where(Employee.id == s["m_id"]))).scalar_one()
    emp.mfa_enabled, emp.mfa_secret = True, encrypt(secret)
    await db.commit()
    M = s["M"]
    # 2-step on: the password alone isn't enough
    r = await client.post("/api/auth/step-up", headers=M, json={"password": PW})
    assert r.status_code in (401, 403), r.text
    # 5 tries per 15 minutes, every try counted before the answer is checked
    for _ in range(4):
        r = await client.post("/api/auth/step-up", headers=M, json={"code": "000000"})
        assert r.status_code in (401, 403), r.text
    r = await client.post("/api/auth/step-up", headers=M, json={"code": totp(secret)})
    assert r.status_code == 429, r.text            # locked: even the right code isn't checked
    # someone else isn't affected, and a right answer gives a token that is never a session
    r = await client.post("/api/auth/step-up", headers=s["T"], json={"password": PW})
    assert r.status_code == 200, r.text
    tok = r.json()["step_up_token"]
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})).status_code == 401


@pytest.mark.asyncio
async def test_step_up_with_two_step_code_once(client, db, two_branches):
    from backend.services.crypto import encrypt
    from backend.services.mfa import new_secret, totp
    s = two_branches
    secret = new_secret()
    emp = (await db.execute(select(Employee).where(Employee.id == s["m_id"]))).scalar_one()
    emp.mfa_enabled, emp.mfa_secret = True, encrypt(secret)
    await db.commit()
    code = totp(secret)
    r = await client.post("/api/auth/step-up", headers=s["M"], json={"code": code})
    assert r.status_code == 200, r.text
    r = await client.post("/api/auth/step-up", headers=s["M"], json={"code": code})
    assert r.status_code == 401, r.text            # each code works once
    rows = (await db.execute(select(AuditLog).where(AuditLog.action == "auth.step_up",
                                                    AuditLog.actor_id == s["m_id"]))).scalars().all()
    assert len(rows) == 1


# 16 ─ the E routers load jobs and invoices through the shared scope helpers
E_ROUTERS = ("finance", "payments", "timeclock", "memberships", "chats", "leads", "media", "printing",
             "documents", "credit_notes")
RAW = ("select(Order).where(Order.id == data.", "select(Order).where(Order.id.in_(",
       "select(Invoice).where(Invoice.id ==")
# function -> why a raw load is fine there (it is org-scoped and not a scope decision)
ALLOWED = {
    ("finance", "_record_payment"): "re-reads the invoice under lock after require_invoice",
    ("finance", "attach_order"): "re-reads the invoice after the attach",
    ("timeclock", "my_work"): "jobs of the lines assigned to the caller: the line assignment is the grant",
    ("memberships", "sell_membership"): "re-reads the job after require_order",
    ("memberships", "cancel_membership"): "the membership period's own invoice",
    ("memberships", "switch_billing"): "the membership period's own invoice",
    ("documents", "preview_template"): "an explicit order_id goes through _guard_order; samples are scoped",
    ("documents", "print_view"): "an explicit order_id goes through _guard_order; samples are scoped",
    ("documents", "_resolve_credit_note"): "the invoice of a credit note already loaded",
}


def _raw_loads(name):
    src = (pathlib.Path(__file__).resolve().parents[1] / "routers" / f"{name}.py").read_text()
    tree = ast.parse(src)
    hits = []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            text = ast.get_source_segment(src, fn) or ""
            flat = " ".join(text.split()).replace("( ", "(")
            for pat in RAW:
                if pat in flat and (name, fn.name) not in ALLOWED:
                    hits.append((name, fn.name, pat))
    return hits


def test_scope_helper_usage():
    hits = [h for name in E_ROUTERS for h in _raw_loads(name)]
    assert not hits, f"load jobs/invoices through services.scoping (require_order/require_invoice): {hits}"


# ── nothing breaks: the cross-location flows ─────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_multi_location_role_and_consolidated_invoice(client, db, two_branches):
    s = two_branches
    both = await _role(db, s["org"], "Both", location_scope="selected", location_ids=json.dumps([s["l1"], s["l2"]]))
    _, B, _ = await _person(client, db, s["org"], s["l1"], both, "Bo")
    ids = {i["id"] for i in (await client.get("/api/finance/invoices", headers=B)).json()["items"]}
    assert {s["inv1"], s["inv2"]} <= ids
    # an invoice billing a job at each branch: M reads, sends and takes payment; can't edit or cancel
    o1c = await _job(client, s["H"], s["c1"], s["l1"])
    o2c = await _job(client, s["H"], s["secret"], s["l2"])
    both_inv = await _invoice(client, s["H"], o1c, o2c)
    M = s["M"]
    assert (await client.get(f"/api/finance/invoices/{both_inv}", headers=M)).status_code == 200
    assert both_inv in {i["id"] for i in (await client.get("/api/finance/invoices", headers=M)).json()["items"]}
    r = await client.patch(f"/api/finance/invoices/{both_inv}", headers=M, json={"display_mode": "simplified"})
    assert r.status_code == 403, r.text
    assert (await client.delete(f"/api/finance/invoices/{both_inv}", headers=M)).status_code == 403
    assert (await client.patch(f"/api/finance/invoices/{both_inv}", headers=B,
                               json={"display_mode": "simplified"})).status_code == 200


@pytest.mark.asyncio
async def test_job_moved_between_branches_takes_its_invoice_along(client, two_branches):
    s = two_branches
    assert (await client.get(f"/api/finance/invoices/{s['inv2']}", headers=s["M"])).status_code == 403
    r = await client.post(f"/api/orders/{s['o2']}/transfer", headers=s["H"], json={"location_id": s["l1"]})
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/finance/invoices/{s['inv2']}", headers=s["M"])).status_code == 200


@pytest.mark.asyncio
async def test_new_view_rights_follow_todays_access(db, two_branches):
    from backend.services.permissions import role_allows
    s = two_branches
    legacy = (await db.execute(select(Role).where(Role.id == s["m_role"]))).scalar_one()
    assert role_allows(legacy, "can_view_chats") and role_allows(legacy, "can_view_leads")
    replier = Role(org_id=s["org"], name="r", perms_explicit=True, permissions={"can_reply_customer": True})
    assert role_allows(replier, "can_view_chats") and not role_allows(replier, "can_view_leads")
    desk = Role(org_id=s["org"], name="d", perms_explicit=True, permissions={"can_create_tickets": True})
    assert role_allows(desk, "can_view_leads") and not role_allows(desk, "can_view_chats")
    off = Role(org_id=s["org"], name="o", perms_explicit=True,
               permissions={"can_reply_customer": True, "can_view_chats": False})
    assert not role_allows(off, "can_view_chats")


@pytest.mark.asyncio
async def test_owner_is_unrestricted(client, db, two_branches):
    s = two_branches
    org = (await db.execute(select(Organisation).where(Organisation.id == s["org"]))).scalar_one()
    assert org.owner_id == s["owner"]
    for url in (f"/api/finance/invoices/{s['inv2']}", f"/api/memberships/order/{s['o2']}",
                "/api/chats/threads", "/api/leads"):
        assert (await client.get(url, headers=s["H"])).status_code == 200, url
    o = (await db.execute(select(Order).where(Order.id == s["o2"]))).scalar_one()
    assert o.location_id == s["l2"]


# T0 ─ the shared helper is today's rule, moved: the old can_view_order (frozen copy) agrees with
# order_visible and with the SQL filter, for random roles over a spread of jobs
def _old_can_view_order(role, me, order) -> bool:
    from backend.services.scoping import _ids
    if not role:
        return True
    if (role.order_scope or "all") == "own" and order.assigned_to_id not in (me, None):
        return False
    if (role.location_scope or "all") == "selected" and order.location_id not in _ids(role.location_ids):
        return False
    if order.status in _ids(getattr(role, "hidden_status_keys", None)):
        return False
    return True


@pytest.mark.asyncio
async def test_t0_parity_with_old_rules(db, two_branches):
    import random
    from types import SimpleNamespace

    from backend.services import scoping
    s = two_branches
    rng = random.Random(1115)
    orders = (await db.execute(select(Order).where(Order.org_id == s["org"]))).scalars().all()
    people = [s["m_id"], s["t_id"], s["owner"], None]
    for i, o in enumerate(orders):          # spread assignment, branch and status
        o.assigned_to_id = people[i % len(people)]
        o.location_id = [s["l1"], s["l2"]][i % 2]
        o.status = ["new", "in_progress", "done"][i % 3]
    await db.commit()
    for _ in range(40):
        role = SimpleNamespace(
            order_scope=rng.choice(["all", "own", None]), contact_scope="all",
            location_scope=rng.choice(["all", "selected"]),
            location_ids=rng.choice([json.dumps([s["l1"]]), json.dumps([]), [s["l2"]], json.dumps([s["l1"], s["l2"]]), None]),
            hidden_status_keys=rng.choice([None, [], ["done"], ["new", "in_progress"]]))
        me = rng.choice(people[:3])
        cur = SimpleNamespace(id=me)
        want = {o.id for o in orders if _old_can_view_order(role, me, o)}
        assert {o.id for o in orders if scoping.order_visible(scoping.scope_of_role(role, me), o)} == want
        got = set((await db.execute(scoping.scope_orders(
            select(Order.id).where(Order.org_id == s["org"]), role, cur))).scalars().all())
        assert got == want, role
    assert scoping.order_visible(scoping.scope_of_role(None, "x"), orders[0])
