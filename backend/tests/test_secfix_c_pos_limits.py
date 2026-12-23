"""Security fix wave, PR C1 (H3 / logic F1): the POS honoured neither "Edit price" nor "Set discount".

A cashier sold a 30 product for 0.01, at 100% off, or with a flat sale discount of the whole total.
Now the till works out the real discount against the list price: within the role's limit nothing
changes; over it, /quote says `approval` and /sales answers 403 `needs_approval` until a manager
approves the exact cart with their own PIN (one-time, five minutes)."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C

SELL = {"can_create_sales": True, "can_sell_services": True,
        "can_take_payments": True}   # QA 17 Dec 2026: putting money in the till needs "Take payments"
# What the old "Cashier" role stored: discounts and price edits explicitly off.
DENY = {**SELL, "can_set_discount": False, "can_edit_sale_price": False, "can_approve_discount": False}
# The same role after c1a1 (owner call C2): "may not discount" became "Needs approval".
APPROVAL = {**SELL, "can_set_discount": True, "can_discount_no_approval": False,
            "can_edit_sale_price": True, "can_edit_sale_price_no_approval": False, "can_approve_discount": False}
# May discount, can't approve: the default limit applies (owner call C1: the shop's threshold, else 25%).
ALLOW = {**SELL, "can_set_discount": True, "can_discount_no_approval": True,
         "can_edit_sale_price": True, "can_edit_sale_price_no_approval": True, "can_approve_discount": False}
MANAGER = {**ALLOW, "can_approve_discount": True}


def _sale(pid, *, price=30.0, discount=0.0, flat=0.0, acc=None, qty=1, client_id=None):
    body = {"lines": [{"kind": "product", "ref_id": pid, "description": "Cable", "qty": qty,
                       "unit_price": price, "discount": discount}], "discount": flat}
    if acc:
        body["account_id"] = acc
    if client_id:
        body["client_id"] = client_id
    return body


async def _setup(client, db, perms, cap=None):
    H, org, loc = await C.shop(client)
    pid = await C.product(client, H, loc, price=30.0)
    acc = await C.account(client, H, "Till")
    rid = await C.role(db, org, "Cashier", cap=cap, **perms)
    S, sid = await C.staff(client, H, rid, location_id=loc)
    return H, org, loc, pid, acc, S, sid


async def _approve(client, S, approver_id, body, *, pin=C.GOOD_PIN, action="sale.discount", reason="Loyal customer"):
    return await client.post("/api/manager-approvals", json={"action": action, "approver_id": approver_id, "pin": pin,
                                                     "reason": reason, "body": body}, headers=S)


# ── the probe ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_pos_price_and_discount_without_perm(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, DENY)
    exploits = [_sale(pid, price=0.01, acc=acc), _sale(pid, discount=100, acc=acc),
                _sale(pid, flat=30, acc=acc)]
    for body in exploits:
        r = await client.post("/api/sales", json=body, headers=S)
        assert r.status_code == 403, r.text
        assert C.code_of(r) in ("discount_denied", "price_denied"), r.text
    assert await C.sales_count(db, org) == 0
    assert await C.on_hand(db, pid, loc) == 10

    # migrated to "Needs approval": the same three ask for a manager, then go through with one
    rid = await C.role(db, org, "Cashier2", **APPROVAL)
    S2, _ = await C.staff(client, H, rid, location_id=loc)
    mrid = await C.role(db, org, "Manager", **MANAGER)
    _, mid = await C.staff(client, H, mrid, pin=C.GOOD_PIN, location_id=loc)
    for body in exploits:
        r = await client.post("/api/sales", json=body, headers=S2)
        assert r.status_code == 403 and C.code_of(r) == "needs_approval", r.text
        assert "manager" in r.json()["detail"]["message"].lower()
    assert await C.sales_count(db, org) == 0
    assert await C.on_hand(db, pid, loc) == 10
    for body in exploits:
        a = await _approve(client, S2, mid, body, action="sale.price" if body["lines"][0]["unit_price"] < 1 else
                           "sale.discount")
        assert a.status_code == 201, a.text
        r = await client.post("/api/sales", json={**body, "approval_id": a.json()["approval_id"]}, headers=S2)
        assert r.status_code == 201, r.text
    assert await C.sales_count(db, org) == 3


# ── normal till flows behave exactly as before ───────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_within_the_limit_nothing_changes(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    q = await client.post("/api/sales/quote", json=_sale(pid, discount=10), headers=S)
    assert q.status_code == 200 and "approval" not in q.json(), q.text
    assert (await client.post("/api/sales", json=_sale(pid, acc=acc), headers=S)).status_code == 201
    r = await client.post("/api/sales", json=_sale(pid, discount=10, acc=acc), headers=S)
    assert r.status_code == 201, r.text
    r = await client.post("/api/sales", json=_sale(pid, discount=25, acc=acc), headers=S)   # exactly the limit
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_over_the_default_limit_needs_a_pin_and_the_quote_says_so(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    q = await client.post("/api/sales/quote", json=_sale(pid, discount=30), headers=S)
    assert q.status_code == 200, q.text
    ap = q.json()["approval"]
    assert ap["needed"] is True and ap["requested_pct"] == pytest.approx(30) and ap["fingerprint"]
    assert "PIN" in ap["message"]
    r = await client.post("/api/sales", json=_sale(pid, discount=30, acc=acc), headers=S)
    assert r.status_code == 403, r.text
    d = r.json()["detail"]
    assert d["code"] == "needs_approval" and d["action"] == "sale.discount"
    assert d["requested_pct"] == pytest.approx(30) and d["max_pct"] == pytest.approx(25)
    assert d["message"] == "This discount (30%) is over your 25% limit. Ask a manager to enter their PIN."
    # a price below list is a discount too
    r = await client.post("/api/sales", json=_sale(pid, price=21, acc=acc), headers=S)
    assert r.status_code == 403 and C.code_of(r) == "needs_approval", r.text


@pytest.mark.asyncio
async def test_the_shops_own_threshold_is_the_default_limit(client, db):
    from backend.models import Organisation
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    o = (await db.execute(select(Organisation).where(Organisation.id == org))).scalar_one()
    o.discount_approval_pct = 15
    await db.commit()
    r = await client.post("/api/sales", json=_sale(pid, price=24, acc=acc), headers=S)    # 20% below list
    assert r.status_code == 403 and r.json()["detail"]["max_pct"] == pytest.approx(15), r.text
    assert (await client.post("/api/sales", json=_sale(pid, discount=15, acc=acc), headers=S)).status_code == 201


@pytest.mark.asyncio
async def test_a_role_cap_wins_and_the_owner_has_none(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW, cap=40)
    assert (await client.post("/api/sales", json=_sale(pid, discount=35, acc=acc), headers=S)).status_code == 201
    r = await client.post("/api/sales", json=_sale(pid, discount=45, acc=acc), headers=S)
    assert r.status_code == 403 and r.json()["detail"]["max_pct"] == pytest.approx(40)
    r = await client.post("/api/sales", json=_sale(pid, discount=100, acc=acc), headers=H)    # the owner
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_coupon_and_loyalty_do_not_count_towards_the_cap(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    r = await client.post("/api/coupons", json={"code": "HALF", "kind": "pct", "value": 50}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post("/api/sales", json={**_sale(pid, acc=acc), "coupon_code": "HALF"}, headers=S)
    assert r.status_code == 201, r.text
    assert r.json()["total"] == pytest.approx(15)


@pytest.mark.asyncio
async def test_a_price_above_list_needs_the_price_right(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, {**ALLOW, "can_edit_sale_price_no_approval": False})
    r = await client.post("/api/sales", json=_sale(pid, price=35, acc=acc), headers=S)
    assert r.status_code == 403, r.text
    d = r.json()["detail"]
    assert d["code"] == "needs_approval" and d["kind"] == "price" and d["action"] == "sale.price"
    rid = await C.role(db, org, "NoPrice", **{**ALLOW, "can_edit_sale_price": False,
                                              "can_edit_sale_price_no_approval": False})
    S2, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.post("/api/sales", json=_sale(pid, price=35, acc=acc), headers=S2)
    assert r.status_code == 403 and C.code_of(r) == "price_denied", r.text
    assert "list price" in r.json()["detail"]["message"]
    r = await client.post("/api/sales", json=_sale(pid, discount=5, acc=acc), headers=S2)
    assert r.status_code == 201, r.text        # a discount isn't a price change


@pytest.mark.asyncio
async def test_a_hand_typed_line_is_judged_by_its_own_discount_only(client, db):
    """Owner call C3: a custom line (no catalog item) has no list price."""
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    custom = {"lines": [{"kind": "service", "description": "Advice", "qty": 1, "unit_price": 1}], "account_id": acc}
    assert (await client.post("/api/sales", json=custom, headers=S)).status_code == 201
    custom["lines"][0]["discount"] = 50
    r = await client.post("/api/sales", json=custom, headers=S)
    assert r.status_code == 403 and r.json()["detail"]["requested_pct"] == pytest.approx(50), r.text


@pytest.mark.asyncio
async def test_a_price_list_price_is_the_list_price(client, db):
    from backend.models import Organisation, PriceType, PriceTypeItem
    H, org, loc, pid, acc, S, _ = await _setup(client, db, ALLOW)
    pt = PriceType(org_id=org, name="Members", markup_pct=0, active=True)
    db.add(pt)
    await db.flush()
    db.add(PriceTypeItem(org_id=org, price_type_id=pt.id, item_type="product", item_id=pid, price=20))
    o = (await db.execute(select(Organisation).where(Organisation.id == org))).scalar_one()
    o.price_type_sales_id = pt.id
    await db.commit()
    r = await client.post("/api/sales", json=_sale(pid, price=20, acc=acc), headers=S)     # 33% under standard
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_deny_role_gets_discount_denied_with_a_plain_message(client, db):
    H, org, loc, pid, acc, S, _ = await _setup(client, db, DENY)
    r = await client.post("/api/sales", json=_sale(pid, discount=5, acc=acc), headers=S)
    assert r.status_code == 403 and C.code_of(r) == "discount_denied", r.text
    assert r.json()["detail"]["message"] == "A discount needs the “Give discounts (jobs, the till, coupons)” permission, and a price below the list price is a discount. Ask a manager to ring up this sale."
    assert (await client.post("/api/sales", json=_sale(pid, acc=acc), headers=S)).status_code == 201


# ── approvals ────────────────────────────────────────────────────────────────────────────────────
async def _approval_setup(client, db):
    H, org, loc, pid, acc, S, sid = await _setup(client, db, ALLOW)
    mrid = await C.role(db, org, "Manager", **MANAGER)
    M, mid = await C.staff(client, H, mrid, pin=C.GOOD_PIN, location_id=loc, name="Marc")
    return H, org, loc, pid, acc, S, sid, M, mid


@pytest.mark.asyncio
async def test_an_approval_is_single_use_and_bound_to_the_cart(client, db):
    H, org, loc, pid, acc, S, sid, M, mid = await _approval_setup(client, db)
    body = _sale(pid, discount=40, acc=acc)
    a = await _approve(client, S, mid, body)
    assert a.status_code == 201, a.text
    assert a.json()["approval_id"] and a.json()["expires_at"]
    # the cart changed after approval: refused
    r = await client.post("/api/sales", json={**_sale(pid, discount=50, acc=acc), "approval_id": a.json()["approval_id"]},
                          headers=S)
    assert r.status_code == 409, r.text
    r = await client.post("/api/sales", json={**body, "approval_id": a.json()["approval_id"]}, headers=S)
    assert r.status_code == 201, r.text
    r = await client.post("/api/sales", json={**body, "approval_id": a.json()["approval_id"]}, headers=S)
    assert r.status_code == 409, r.text           # used
    # the tender doesn't change the cart: an approval survives a cash/card switch
    a = await _approve(client, S, mid, body)
    r = await client.post("/api/sales", json={**body, "cash_tendered": 50, "approval_id": a.json()["approval_id"]},
                          headers=S)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_an_approval_expires_after_five_minutes(client, db):
    from backend.models import ManagerApproval
    H, org, loc, pid, acc, S, sid, M, mid = await _approval_setup(client, db)
    body = _sale(pid, discount=40, acc=acc)
    a = (await _approve(client, S, mid, body)).json()
    row = (await db.execute(select(ManagerApproval).where(ManagerApproval.id == a["approval_id"]))).scalar_one()
    assert (row.expires_at - row.created_at) == timedelta(minutes=5)
    row.expires_at = row.created_at - timedelta(seconds=1)
    await db.commit()
    r = await client.post("/api/sales", json={**body, "approval_id": a["approval_id"]}, headers=S)
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_who_may_approve(client, db):
    H, org, loc, pid, acc, S, sid, M, mid = await _approval_setup(client, db)
    body = _sale(pid, discount=40, acc=acc)
    # not themself
    rid = await C.role(db, org, "SelfMgr", **MANAGER)
    M2, m2 = await C.staff(client, H, rid, pin="5937", location_id=loc)
    r = await _approve(client, M2, m2, body, pin="5937")
    assert r.status_code == 403, r.text
    # an approver without the right
    peer_rid = await C.role(db, org, "Peer", **ALLOW)
    _, peer = await C.staff(client, H, peer_rid, pin="5937", location_id=loc)
    assert (await _approve(client, S, peer, body, pin="5937")).status_code == 403
    # an approver whose own limit is below the request
    low_rid = await C.role(db, org, "Lead", cap=30, **{**ALLOW})
    _, low = await C.staff(client, H, low_rid, pin="5937", location_id=loc)
    r = await _approve(client, S, low, body, pin="5937")
    assert r.status_code == 403, r.text
    # an approver with no PIN
    _, nopin = await C.staff(client, H, (await C.role(db, org, "NoPin", **MANAGER)), location_id=loc)
    r = await _approve(client, S, nopin, body)
    assert r.status_code == 409 and "PIN" in r.json()["detail"], r.text
    # the owner approves anything
    oid = await C.owner_pin(client, H)
    assert (await _approve(client, S, oid, _sale(pid, discount=100, acc=acc))).status_code == 201
    # the list of approvers: never the caller, only people who can cover it, the owner always
    lst = await client.get("/api/manager-approvals/approvers", params={"action": "sale.discount", "pct": 40}, headers=S)
    assert lst.status_code == 200, lst.text
    ids = {p["id"] for p in lst.json()["items"]}
    assert mid in ids and oid in ids and sid not in ids and peer not in ids and low not in ids and nopin not in ids
    assert set(lst.json()["items"][0]) == {"id", "name"}


@pytest.mark.asyncio
async def test_wrong_pins_lock_that_approver_without_signing_them_out(client, db):
    from backend.models import Employee
    H, org, loc, pid, acc, S, sid, M, mid = await _approval_setup(client, db)
    body = _sale(pid, discount=40, acc=acc)
    before = (await db.execute(select(Employee.token_version).where(Employee.id == mid))).scalar()
    for _ in range(5):
        r = await _approve(client, S, mid, body, pin="1357")
        assert r.status_code == 403 and "didn't match" in r.json()["detail"], r.text
        assert "Marc" in r.json()["detail"]
    r = await _approve(client, S, mid, body)        # even the right PIN, now
    assert r.status_code == 429, r.text
    assert "Too many wrong PINs for Marc" in r.json()["detail"]
    db.expire_all()
    assert (await db.execute(select(Employee.token_version).where(Employee.id == mid))).scalar() == before
    assert (await client.get("/api/auth/me", headers=M)).status_code == 200


@pytest.mark.asyncio
def _shows_pin(text: str) -> bool:
    """True if the PIN is in `text` as itself. IDs and hashes are cut out first: a random UUID or
    hex hash can hold the same four digits by chance ('3cb46cd5-4826-…' failed CI once) without
    the PIN being stored."""
    import re
    text = re.sub(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "", text)
    text = re.sub(r"[0-9a-fA-F]{16,}", "", text)
    return C.GOOD_PIN in text


def test_the_pin_check_ignores_ids_but_still_finds_the_pin():
    assert not _shows_pin(f"{{'sale_id': '3cb46cd5-{C.GOOD_PIN}-44fd-9a90-f14fe4d56cd0'}}")
    assert not _shows_pin(f"sha256 ab12{C.GOOD_PIN}cd34ef56ab12cd34ef56")
    assert _shows_pin(f"{{'pin': '{C.GOOD_PIN}'}}")


async def test_the_pin_is_never_stored_and_the_log_names_both_people(client, db):
    from backend.models import AuditLog, IdempotencyRecord
    H, org, loc, pid, acc, S, sid, M, mid = await _approval_setup(client, db)
    body = _sale(pid, discount=40, acc=acc)
    a = await client.post("/api/manager-approvals", json={"action": "sale.discount", "approver_id": mid, "pin": C.GOOD_PIN,
                                                  "reason": "Regular", "body": body},
                          headers={**S, "Idempotency-Key": "c1-pin-key"})
    assert a.status_code == 201, a.text
    r = await client.post("/api/sales", json={**body, "approval_id": a.json()["approval_id"]},
                          headers={**S, "Idempotency-Key": "c1-sale-key"})
    assert r.status_code == 201, r.text
    for rec in (await db.execute(select(IdempotencyRecord))).scalars():
        assert not _shows_pin(str(rec.response or "") + " " + str(getattr(rec, "request_hash", "") or ""))
    rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                    AuditLog.action == "sale.discount_approved"))).scalars().all()
    assert len(rows) == 1 and rows[0].approver_id == mid and rows[0].actor_id == sid
    assert rows[0].reason == "Regular"
    for row in (await db.execute(select(AuditLog).where(AuditLog.org_id == org))).scalars():
        assert not _shows_pin(str(row.diff or "") + " " + str(row.after or ""))
