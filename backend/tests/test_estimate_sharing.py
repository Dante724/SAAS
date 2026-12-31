"""An estimate the shop gave to the customer is the customer's to answer, whichever way it went out;
one that didn't go out, or was only looked at, is not."""
import pytest
from sqlalchemy import select, update

from backend.models import DocumentTemplate, NotificationRule, NotificationTemplate, Order, OrderStatus
from backend.services import notification_rules as nr
from backend.tests.test_create_job_rules import _answerable, _estimate, _org, _status

pytestmark = pytest.mark.asyncio

APPROVE = "<p>{Order Number}</p>{Approve Button}"


@pytest.fixture
def outbox_sends(monkeypatch):
    """What the shop's provider answers; every message reaches it."""
    answer = {"status": "sent"}

    async def send(*a, **k):
        return dict(answer)
    monkeypatch.setattr(nr, "_send", send)
    return answer


async def _tpl(db, body, doc_type="estimate", **more):
    t = DocumentTemplate(org_id=(await _org(db)).id, name="Paper", doc_type=doc_type, body_html=body, active=True, **more)
    db.add(t)
    await db.commit()
    return t.id


async def _accepts(client, tok):
    r = await client.post(f"/api/public/track/{tok}/respond", json={"decision": "accept", "name": "A"})
    return r.status_code == 200


# ── From the phone ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("channel", ["sms", "whatsapp"])
async def test_a_text_from_the_phone_shares_it_once_it_is_sent(client, tenant, db, channel):
    oid, tok = await _estimate(client, tenant)
    cid = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["client"]["id"]
    await client.post(f"/api/mobile/clients/{cid}/whatsapp-consent", json={"granted": True}, headers=tenant)

    async def opened(text):
        r = await client.post("/api/mobile/messages", json={"order_id": oid, "channel": channel, "body": text}, headers=tenant)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    async def mark(hid, state):
        assert (await client.patch(f"/api/mobile/messages/{hid}", json={"state": state}, headers=tenant)).status_code == 200
    link = f"Your estimate: https://shop.test/track/{tok}"
    await mark(await opened(link), "cancelled")
    await mark(await opened("We are working on it"), "sent")
    hid = await opened(link)
    assert not await _answerable(client, tok) and await _status(client, tenant, oid) == "est_draft"
    await mark(hid, "sent")
    assert await _status(client, tenant, oid) == "est_sent" and await _accepts(client, tok)


async def test_a_chat_message_with_the_link_shares_it(client, tenant, monkeypatch):
    from backend.routers import chats
    oid, tok = await _estimate(client, tenant)
    tid = (await client.post("/api/chats/threads", json={"channel": "whatsapp", "contact_phone": "+14165550100"}, headers=tenant)).json()["id"]
    real = {"simulated": True}

    async def send(*a, **k):
        return {"status": "sent"}, real["simulated"]
    monkeypatch.setattr(chats, "_transport", send)
    body = {"body": f"https://shop.test/track/{tok}"}
    await client.post(f"/api/chats/threads/{tid}/send", json=body, headers=tenant)
    assert not await _answerable(client, tok)       # no provider: nothing left the shop
    real["simulated"] = False
    r = await client.post(f"/api/chats/threads/{tid}/send", json=body, headers=tenant)
    assert r.json()["status"] == "sent" and await _status(client, tenant, oid) == "est_sent" and await _accepts(client, tok)


async def _campaign(client, H, tok):
    c = await client.post("/api/comms/campaigns", json={"name": "A", "channel": "sms", "body": f"/track/{tok}", "segment": "all"}, headers=H)
    assert c.status_code == 201, c.text
    return f"/api/comms/campaigns/{c.json()['id']}/send"


async def test_a_campaign_with_the_link_shares_it_once_a_message_went_out(client, tenant, monkeypatch):
    from backend.services import notifications
    said = []

    class Provider:
        async def send(self, **k):
            got = said.pop(0)
            if got is None:
                raise TimeoutError
            return {"status": got, "error": None}
    monkeypatch.setattr(notifications, "_adapter_for", lambda *a, **k: Provider())
    oid, tok = await _estimate(client, tenant)
    await client.post("/api/clients", json={"name": "Bo", "phone": "+14165550101"}, headers=tenant)
    send = await _campaign(client, tenant, tok)
    said[:] = ["failed", None]
    r = await client.post(send, headers=tenant)
    assert r.status_code == 502 and "wasn't sent" in r.json()["detail"] and not await _answerable(client, tok)
    said[:] = ["failed", "sent"]        # it can be sent again: nobody had it
    r = await client.post(send, headers=tenant)
    assert r.json()["recipients"] == 1 and await _answerable(client, tok)


async def test_a_campaign_with_no_provider_set_up_gives_nothing(client, tenant):
    oid, tok = await _estimate(client, tenant)
    r = await client.post(await _campaign(client, tenant, tok), headers=tenant)
    assert r.json()["recipients"] == 1 and not await _answerable(client, tok)


# ── On paper ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body", [APPROVE, "{Tracking URL}", "{Public Page QR Code}"])
async def test_printing_it_with_its_link_shares_it(client, tenant, db, body):
    oid, tok = await _estimate(client, tenant)
    r = await client.get(f"/api/documents/render/{oid}/{await _tpl(db, body)}", headers=tenant)
    assert r.status_code == 200, r.text
    assert await _status(client, tenant, oid) == "est_sent" and await _accepts(client, tok)


async def test_the_built_in_estimate_is_such_a_document(client, tenant):
    oid, tok = await _estimate(client, tenant)
    ts = (await client.get("/api/documents/templates", headers=tenant)).json()["items"]
    t = next(t for t in ts if t["doc_type"] == "estimate" and t["is_default"])
    assert "Approve online" in (await client.get(f"/api/documents/render/{oid}/{t['id']}", headers=tenant)).json()["html"]
    assert await _accepts(client, tok)


@pytest.mark.parametrize("batch", [False, True])
async def test_an_invoice_for_it_printed_with_the_pay_link_shares_it(client, tenant, db, batch):
    oid, tok = await _estimate(client, tenant)
    inv = (await client.post("/api/finance/invoices", json={"order_id": oid}, headers=tenant)).json()["id"]
    tid = await _tpl(db, "{Invoice Payment URL}", "invoice")
    r = await (client.post("/api/documents/render-invoice-batch", json={"template_id": tid, "invoice_ids": [inv]}, headers=tenant) if batch
               else client.get(f"/api/documents/render-invoice/{inv}/{tid}", headers=tenant))
    assert r.status_code == 200 and f"/track/{tok}" in r.json()["html"]
    assert await _answerable(client, tok)


@pytest.mark.parametrize("body,kind", [("<p>{Order Number} {Total Amount}</p>", "estimate"), ("{Public Page QR Code}", "label")])
async def test_paper_without_the_link_or_a_label_does_not(client, tenant, db, body, kind):
    oid, tok = await _estimate(client, tenant)
    assert (await client.get(f"/api/documents/render/{oid}/{await _tpl(db, body, kind)}", headers=tenant)).status_code == 200
    assert not await _answerable(client, tok) and await _status(client, tenant, oid) == "est_draft"


async def test_looking_at_a_template_never_shares(client, tenant):
    oid, tok = await _estimate(client, tenant)
    page = {"body_html": APPROVE, "doc_type": "estimate"}
    for url, more in (("preview", {}), ("preview", {"order_id": oid}), ("print-view", {}), ("print-view", {"order_id": oid}),
                      ("print-view", {"printed": True})):      # the last: a sample, not a job somebody chose
        r = await client.post(f"/api/documents/{url}", json={**page, **more}, headers=tenant)
        assert f"/track/{tok}" in r.json()["html"]
    assert not await _answerable(client, tok)
    r = await client.post("/api/documents/print-view", json={**page, "order_id": oid, "printed": True}, headers=tenant)   # Teckli Go's Print
    assert r.status_code == 200 and await _status(client, tenant, oid) == "est_sent" and await _accepts(client, tok)


async def test_an_automatic_print_shares_it_and_leaves_the_status(client, tenant, db):
    oid, tok = await _estimate(client, tenant)
    await _tpl(db, APPROVE, auto_print_on="create")
    docs = (await client.post(f"/api/documents/auto-print/{oid}?event=create", headers=tenant)).json()["docs"]
    assert docs and await _status(client, tenant, oid) == "est_draft" and await _accepts(client, tok)


async def test_a_print_does_not_make_an_open_form_stale(client, tenant, db):
    oid, _ = await _estimate(client, tenant)
    await _tpl(db, APPROVE, auto_print_on="create")
    before = (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["updated_at"]
    await client.post(f"/api/documents/auto-print/{oid}?event=create", headers=tenant)
    db.expunge_all()
    assert (await db.get(Order, oid)).estimate_shared_revision == 1
    assert (await client.get(f"/api/orders/{oid}", headers=tenant)).json()["updated_at"] == before


# ── Recommended work, and messages that send themselves ──────────────────────
@pytest.mark.parametrize("all_at_once", [False, True])
async def test_publishing_recommended_work_shares_the_estimate_it_is_on(client, tenant, monkeypatch, all_at_once):
    from backend.services import customer_messages as cm
    answer = ["failed"]

    async def send(*a, **k):
        return answer[0], None
    monkeypatch.setattr(cm, "transport", send)
    oid, tok = await _estimate(client, tenant)
    for expected in (False, True):
        rec = (await client.post(f"/api/orders/{oid}/recommendations", json={"title": "Screen", "unit_price": 10}, headers=tenant)).json()
        r = await client.post(f"/api/orders/{oid}/recommendations/" + ("publish-all" if all_at_once else f"{rec['id']}/publish"), headers=tenant)
        assert r.status_code == 200, r.text
        assert await _answerable(client, tok) is expected
        answer[0] = "sent"
    assert await _status(client, tenant, oid) == "est_sent" and await _accepts(client, tok)


@pytest.mark.parametrize("words,shared", [("{Public Order URL}", True), ("See it here: {portal_link}", True), ("It is {status}", False)])
async def test_an_automatic_message_shares_it_when_it_has_gone_out(client, tenant, db, outbox_sends, words, shared):
    oid, tok = await _estimate(client, tenant)
    org = (await _org(db)).id
    for r in (await db.execute(select(NotificationRule).where(NotificationRule.org_id == org))).scalars():
        r.active = False
    t = NotificationTemplate(org_id=org, name="Moved", channel="sms", trigger_event="none", body_template=words)
    db.add(t)
    await db.flush()
    db.add(NotificationRule(org_id=org, module="order", scope="client", event="status_changed", channel="sms",
                            template_id=t.id, active=True))
    await db.commit()
    await client.patch(f"/api/orders/{oid}/status", json={"status": "est_draft"}, headers=tenant)      # already there: nothing
    res = await nr.evaluate(db, org_id=org, order_id=oid, event="status_changed", status_key="est_draft")
    assert res["queued"] == 1 and not await _answerable(client, tok)         # queued isn't sent
    outbox_sends.update(status="failed", error="busy")
    assert (await nr.run_due(db, org_id=org))["retrying"] == 1 and not await _answerable(client, tok)
    from datetime import timedelta
    outbox_sends.update(status="sent", error=None)
    assert (await nr.run_due(db, org_id=org, now=nr.now_utc() + timedelta(minutes=5)))["sent"] == 1
    assert await _answerable(client, tok) is shared and await _status(client, tenant, oid) == "est_draft"


async def test_a_message_that_goes_out_on_a_later_try_shares_it(client, tenant, db, outbox_sends):
    from datetime import timedelta
    oid, tok = await _estimate(client, tenant)
    outbox_sends.update(status="failed", error="busy")
    r = await client.post(f"/api/orders/{oid}/notify", json={"channel": "sms", "body": f"https://shop.test/track/{tok}"}, headers=tenant)
    assert r.json()["status"] == "retrying" and not await _answerable(client, tok)
    outbox_sends.update(status="sent", error=None)
    await nr.run_due(db, org_id=(await _org(db)).id, now=nr.now_utc() + timedelta(minutes=5))
    assert await _accepts(client, tok)


async def test_a_new_version_is_shared_by_the_next_message_with_its_link(client, tenant, db):
    oid, tok = await _estimate(client, tenant)
    tid = await _tpl(db, APPROVE)
    await client.get(f"/api/documents/render/{oid}/{tid}", headers=tenant)
    await client.post(f"/api/orders/{oid}/estimate/revisions", json={}, headers=tenant)
    assert not await _answerable(client, tok)
    await client.get(f"/api/documents/render/{oid}/{tid}", headers=tenant)
    assert await _accepts(client, tok)


async def test_another_shops_link_shares_nothing(client, tenant, db):
    from backend.services.estimate_sharing import given
    oid, tok = await _estimate(client, tenant)
    assert await given(db, "another-shop", f"/track/{tok} /portal/x", order_id=oid) == []
    await db.commit()
    assert not await _answerable(client, tok)


# ── What happens after it went out never fails the request ───────────────────
async def _sent_needs_a_comment(db):
    await db.execute(update(OrderStatus).where(OrderStatus.key == "est_sent").values(require_comment=True))
    await db.commit()


def _broken(monkeypatch, name):
    from backend.routers import orders

    async def fail(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(orders, name, fail)


@pytest.mark.parametrize("why", ["rule", "error"])
async def test_a_text_with_two_estimates_goes_out_once_when_neither_can_move(client, tenant, db, monkeypatch, why):
    texts = []

    async def send(*a, **k):
        texts.append(1)
        return {"status": "sent"}
    monkeypatch.setattr(nr, "_send", send)
    (a, ta), (b, tb) = [await _estimate(client, tenant) for _ in range(2)]
    if why == "rule":
        await _sent_needs_a_comment(db)
    else:
        _broken(monkeypatch, "_apply_status_change")
    r = await client.post(f"/api/orders/{a}/notify", json={"channel": "sms", "body": f"/track/{ta} and /track/{tb}"}, headers=tenant)
    assert r.status_code == 200 and r.json()["ok"] is True and len(texts) == 1
    for oid, tok in ((a, ta), (b, tb)):
        assert await _status(client, tenant, oid) == "est_draft" and await _answerable(client, tok)


@pytest.mark.parametrize("why", ["rule", "error", "first one only"])
async def test_a_batch_of_invoices_prints_when_estimates_cannot_move(client, tenant, db, monkeypatch, why):
    tid, made, invs = await _tpl(db, "{Invoice Payment URL}", "invoice"), [], []
    for _ in range(3):
        made.append(await _estimate(client, tenant))
        invs.append((await client.post("/api/finance/invoices", json={"order_id": made[-1][0]}, headers=tenant)).json()["id"])
    if why == "rule":
        await _sent_needs_a_comment(db)
    elif why == "error":
        _broken(monkeypatch, "_apply_status_change")
    else:
        from fastapi import HTTPException

        from backend.routers import orders
        real, seen = orders._apply_status_change, []

        async def once(*a, **k):
            seen.append(1)
            if len(seen) == 1:
                raise HTTPException(409, "no")
            return await real(*a, **k)
        monkeypatch.setattr(orders, "_apply_status_change", once)
    r = await client.post("/api/documents/render-invoice-batch", json={"template_id": tid, "invoice_ids": invs}, headers=tenant)
    assert r.status_code == 200 and r.json()["count"] == 3, r.text
    now = [await _status(client, tenant, oid) for oid, _ in made]
    assert sorted(now) == (["est_draft", "est_sent", "est_sent"] if why == "first one only" else ["est_draft"] * 3)
    assert all([await _answerable(client, tok) for _, tok in made])


@pytest.mark.parametrize("way", ["notify", "thread", "campaign"])
async def test_a_message_that_went_out_is_never_an_error_when_sharing_fails(client, tenant, monkeypatch, outbox_sends, way):
    from backend.services import customer_messages, estimate_sharing, notifications

    async def fail(*a, **k):
        raise RuntimeError("boom")

    async def sent(*a, **k):
        return "sent", None

    class Provider:
        async def send(self, **k):
            return {"status": "sent"}
    monkeypatch.setattr(estimate_sharing, "_record", fail)
    monkeypatch.setattr(customer_messages, "transport", sent)
    oid, tok = await _estimate(client, tenant)
    if way == "campaign":
        monkeypatch.setattr(notifications, "_adapter_for", lambda *a, **k: Provider())
        r = await client.post(await _campaign(client, tenant, tok), headers=tenant)
    else:
        r = await client.post(f"/api/orders/{oid}/{way}", json={"channel": "sms", "body": f"/track/{tok}"}, headers=tenant)
    assert r.status_code in (200, 201), r.text


# ── Who may move it, and which ones move ─────────────────────────────────────
async def test_printing_moves_nothing_for_someone_who_cannot_change_a_status(client, tenant, db):
    from backend.tests.test_sec_e_scope import _person as _staff
    from backend.tests.test_sec_e_scope import _role
    from backend.tests.test_wo_visibility_campaign_right import _shop
    org, loc = await _shop(client, tenant)
    tid = await _tpl(db, APPROVE)
    for rights, after in (({}, "est_draft"), ({"can_edit_tickets": True}, "est_sent")):
        oid, tok = await _estimate(client, tenant)
        rid = await _role(db, org, f"Role {after}", permissions={"can_view_tickets": True, "can_edit_tickets": False, **rights})
        _, kim, _ = await _staff(client, db, org, loc, rid, f"Kim {after}")
        assert (await client.get(f"/api/documents/render/{oid}/{tid}", headers=kim)).status_code == 200
        assert await _status(client, tenant, oid) == after and await _answerable(client, tok)
        own = await client.patch(f"/api/orders/{oid}/status", json={"status": "est_sent"}, headers=kim)
        assert own.status_code == (200 if rights else 403)


async def test_an_archived_draft_stays_a_draft_when_printed(client, tenant, db):
    oid, tok = await _estimate(client, tenant)
    tid = await _tpl(db, APPROVE)
    await db.execute(update(Order).where(Order.id == oid).values(archived=True))
    await db.commit()
    assert (await client.get(f"/api/documents/render/{oid}/{tid}", headers=tenant)).status_code == 200
    db.expunge_all()
    o = await db.get(Order, oid)
    assert (o.status, o.estimate_shared_revision) == ("est_draft", 1)
