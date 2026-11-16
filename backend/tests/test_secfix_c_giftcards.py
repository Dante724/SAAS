"""Security fix wave, PR C1 (logic F6): every employee could list every gift-card code and spend
any of them at the POS; codes were 24 bits.

Now codes are stored only as a keyed hash (one indexed lookup, so redeeming isn't slower), the last
four characters, and an encrypted copy for the owner's export. Staff see "GC-…1A2B". Listing needs
"Take payments" or finance. New codes carry 80 bits. Too many wrong full-format codes are slowed
down, while a half-typed code at the till never counts."""
import csv
import importlib.util
import io
import pathlib
import re

import pytest
from sqlalchemy import select

from backend.tests import secfix_c_helpers as C

CASHIER = {"can_create_sales": True, "can_sell_services": True}
DESK = {**CASHIER, "can_take_payments": True, "can_view_finance": True, "can_set_discount": True,
        "can_discount_no_approval": True, "can_create_tickets": True}
NEW_CODE = re.compile(r"^GC-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$")


async def _card(client, H, cid, value=200.0, acc=None, key=None):
    body = {"client_id": cid, "value": value}
    if acc:
        body["account_id"] = acc
    h = {**H, "Idempotency-Key": key} if key else H
    r = await client.post("/api/giftcards", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def _setup(client, db):
    H, org, loc = await C.shop(client)
    till = await C.account(client, H, "Till")
    cid = (await client.post("/api/clients", json={"name": "Vera Victim"}, headers=H)).json()["id"]
    return H, org, loc, till, cid


# ── the probe ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_tech_lists_and_spends_gift_cards(client, db):
    H, org, loc, till, cid = await _setup(client, db)
    card = await _card(client, H, cid, acc=till)
    full = card["code_full"]
    rid = await C.role(db, org, "Tech", **CASHIER)
    T, _ = await C.staff(client, H, rid, location_id=loc)
    r = await client.get("/api/giftcards", headers=T)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Your role can't look up gift cards. Ask someone who takes payments."
    r = await client.get(f"/api/giftcards/{full}", headers=T)
    assert r.status_code == 403, r.text
    # someone who may list sees masked codes only
    drid = await C.role(db, org, "Desk", **DESK)
    D, _ = await C.staff(client, H, drid, location_id=loc)
    items = (await client.get("/api/giftcards", headers=D)).json()["items"]
    assert items and all(full not in str(i) for i in items)
    assert items[0]["code"] == "GC-…" + full[-4:] and len(items[0]["code_last4"]) == 4
    # what the tech could have harvested is the masked text, which spends nothing
    r = await client.post("/api/sales", json={"gift_card_code": items[0]["code"], "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 200}]}, headers=T)
    assert r.status_code == 404, r.text


# ── issuing ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_new_codes_are_long_shown_once_and_never_stored_plain(client, db):
    from backend.models import AuditLog, GiftCard, IdempotencyRecord, Transaction
    H, org, loc, till, cid = await _setup(client, db)
    card = await _card(client, H, cid, acc=till, key="gc-issue-1")
    full = card["code_full"]
    assert NEW_CODE.match(full), full
    assert card["shown_once"] is True and card["code"] == full and card["code_last4"] == full[-4:]
    again = await client.post("/api/giftcards", json={"client_id": cid, "value": 200, "account_id": till},
                              headers={**H, "Idempotency-Key": "gc-issue-1"})
    assert again.status_code == 201 and "code_full" not in again.json() and again.json()["id"] == card["id"]
    g = (await db.execute(select(GiftCard).where(GiftCard.id == card["id"]))).scalar_one()
    assert g.code is None and g.code_hash and len(g.code_hash) == 64 and g.code_last4 == full[-4:]
    for rec in (await db.execute(select(IdempotencyRecord))).scalars():
        assert full not in str(rec.response)
    for t in (await db.execute(select(Transaction).where(Transaction.org_id == org))).scalars():
        assert full not in (t.comment or "")
    promo = await _card(client, H, cid)
    for row in (await db.execute(select(AuditLog).where(AuditLog.org_id == org))).scalars():
        assert promo["code_full"] not in str(row.diff or "") + str(row.after or "")


@pytest.mark.asyncio
async def test_redeem_at_the_pos_on_a_job_and_give_back_with_any_typing(client, db):
    H, org, loc, till, cid = await _setup(client, db)
    full = (await _card(client, H, cid, acc=till))["code_full"]
    sloppy = full.lower().replace("-", " ")
    r = await client.post("/api/sales", json={"client_id": cid, "gift_card_code": sloppy, "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 50}]}, headers=H)
    assert r.status_code == 201 and r.json()["gift_card"] == 50, r.text
    oid, _ = await C.job(client, H, loc, 80, client_id=cid)
    r = await client.post(f"/api/orders/{oid}/redeem-giftcard", json={"code": full.replace("-", "")}, headers=H)
    assert r.status_code == 200 and r.json()["redeemed"] == 80, r.text
    r = await client.post(f"/api/orders/{oid}/giftcard-refund", json={"code": full.lower(), "amount": 30}, headers=H)
    assert r.status_code == 200 and r.json()["returned"] == 30, r.text
    from backend.models import ClientLedgerEntry, Payment
    for p in (await db.execute(select(Payment).where(Payment.order_id == oid))).scalars():
        assert full not in (p.reference or "")
    for e in (await db.execute(select(ClientLedgerEntry).where(ClientLedgerEntry.client_id == cid))).scalars():
        assert full not in (e.note or "")


@pytest.mark.asyncio
async def test_a_legacy_six_character_code_still_redeems(client, db):
    from backend.models import GiftCard
    H, org, loc, till, cid = await _setup(client, db)
    db.add(GiftCard(org_id=org, code="GC-A1B2C3", initial_value=40, balance=40, client_id=cid))
    await db.commit()
    g = (await db.execute(select(GiftCard).where(GiftCard.org_id == org))).scalar_one()
    assert g.code is None and g.code_last4 == "B2C3"
    r = await client.post("/api/sales", json={"client_id": cid, "gift_card_code": "gc-a1b2c3", "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 40}]}, headers=H)
    assert r.status_code == 201 and r.json()["gift_card"] == 40, r.text


@pytest.mark.asyncio
async def test_wrong_full_codes_are_slowed_down_but_typing_never_is(client, db):
    H, org, loc, till, cid = await _setup(client, db)
    await _card(client, H, cid, acc=till)
    line = [{"kind": "service", "description": "Svc", "qty": 1, "unit_price": 5}]
    for partial in ("G", "GC", "GC-AB", "GC-ABCD-EF", "GC-ABCD-EFGH-JK") * 5:
        q = await client.post("/api/sales/quote", json={"gift_card_code": partial, "lines": line}, headers=H)
        assert q.status_code == 200, q.text
    for i in range(10):
        bad = f"GC-AAAA-BBBB-CCCC-{i:04d}"
        q = await client.post("/api/sales/quote", json={"gift_card_code": bad, "lines": line}, headers=H)
        assert q.status_code == 200 and "gift_card" in q.json()["problems"], (i, q.text)
    q = await client.post("/api/sales/quote", json={"gift_card_code": "GC-AAAA-BBBB-CCCC-9999", "lines": line},
                          headers=H)
    assert q.status_code == 429, q.text
    assert "wait 10 minutes" in q.json()["detail"]


@pytest.mark.asyncio
async def test_a_sale_with_no_customer_is_bound_to_the_cards_customer(client, db):
    from backend.models import AuditLog, Sale
    H, org, loc, till, cid = await _setup(client, db)
    full = (await _card(client, H, cid, acc=till))["code_full"]
    r = await client.post("/api/sales", json={"gift_card_code": full, "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 10}]}, headers=H)
    assert r.status_code == 201, r.text
    assert (await db.execute(select(Sale.client_id).where(Sale.id == r.json()["id"]))).scalar() == cid
    # another customer may use it (owner call C7), and it is logged
    other = (await client.post("/api/clients", json={"name": "Otto"}, headers=H)).json()["id"]
    r = await client.post("/api/sales", json={"client_id": other, "gift_card_code": full, "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 10}]}, headers=H)
    assert r.status_code == 201, r.text
    row = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                   AuditLog.action == "giftcard.used_by_other"))).scalars().first()
    assert row is not None and "Vera Victim" in (row.reason or "") and "Otto" in (row.reason or "")


@pytest.mark.asyncio
async def test_only_the_owner_exports_full_codes(client, db):
    from backend.models import AuditLog
    H, org, loc, till, cid = await _setup(client, db)
    full = (await _card(client, H, cid, acc=till))["code_full"]
    mrid = await C.role(db, org, "Manager", **{**DESK, "can_manage_settings": True})
    M, _ = await C.staff(client, H, mrid, location_id=loc)
    assert (await client.get("/api/giftcards/export.csv", headers=M)).status_code == 403
    r = await client.get("/api/giftcards/export.csv", headers=H)
    assert r.status_code == 200, r.text
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][0] == "Code" and any(full == row[0] for row in rows[1:])
    row = (await db.execute(select(AuditLog).where(AuditLog.org_id == org,
                                                   AuditLog.action == "giftcard.codes_exported"))).scalars().first()
    assert row is not None and row.diff == {"count": 1}
    # a role given the right may export too
    erid = await C.role(db, org, "Books", **{**DESK, "can_export_gift_card_codes": True})
    E, _ = await C.staff(client, H, erid, location_id=loc)
    assert (await client.get("/api/giftcards/export.csv", headers=E)).status_code == 200


# ── the c1a3 migration ───────────────────────────────────────────────────────────────────────────
def _c1a3():
    p = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "c1a3_giftcard_code_hash.py"
    spec = importlib.util.spec_from_file_location("c1a3", p)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    return mig


def test_mask_text_rule():
    mig = _c1a3()
    assert mig.mask("Gift card GC-A1B2C3 sold") == "Gift card GC-…B2C3 sold"
    assert mig.mask("Gift card GC-ABCD-EFGH-JKMN-PQRS on W-1") == "Gift card GC-…PQRS on W-1"
    assert mig.mask("Nothing here") == "Nothing here"
    assert mig.mask(None) is None


@pytest.mark.asyncio
async def test_the_backfill_hashes_codes_and_masks_their_copies(client, db):
    """The migration's own backfill against legacy rows (written with Core, as the old image did)."""
    from backend.models import ClientLedgerEntry, GiftCard, Payment, Transaction
    from backend.services import giftcards
    H, org, loc, till, cid = await _setup(client, db)
    oid, _ = await C.job(client, H, loc, 50, client_id=cid)
    gid = "legacy-gc-1"
    await db.execute(GiftCard.__table__.insert().values(id=gid, org_id=org, code="GC-0F1E2D", initial_value=50,
                                                        balance=50, client_id=cid, active=True))
    await db.execute(Payment.__table__.insert().values(id="legacy-pay-1", org_id=org, order_id=oid, client_id=cid,
                                                       method="gift_card", kind="payment", amount=5,
                                                       reference="Gift card GC-0F1E2D"))
    await db.execute(Transaction.__table__.insert().values(id="legacy-txn-1", org_id=org, account_id=till,
                                                           amount=50, txn_type="income",
                                                           comment="Gift card GC-0F1E2D sold"))
    await db.execute(ClientLedgerEntry.__table__.insert().values(id="legacy-led-1", org_id=org, client_id=cid,
                                                                 entry_type="adjustment", amount=-5,
                                                                 note="Gift card GC-0F1E2D on W-1"))
    await db.commit()
    mig = _c1a3()
    await db.run_sync(lambda s: mig.backfill(s.connection()))
    await db.commit()
    db.expire_all()
    g = (await db.execute(select(GiftCard).where(GiftCard.id == gid))).scalar_one()
    assert g.code is None and g.code_last4 == "1E2D"
    assert g.code_hash == giftcards.code_hash(org, "GC-0F1E2D")
    assert (await db.execute(select(Payment.reference).where(Payment.id == "legacy-pay-1"))).scalar() == "Gift card GC-…1E2D"
    assert (await db.execute(select(Transaction.comment).where(Transaction.id == "legacy-txn-1"))).scalar() \
        == "Gift card GC-…1E2D sold"
    assert (await db.execute(select(ClientLedgerEntry.note).where(ClientLedgerEntry.id == "legacy-led-1"))).scalar() \
        == "Gift card GC-…1E2D on W-1"
    # and it still redeems by the code the customer holds
    r = await client.post("/api/sales", json={"client_id": cid, "gift_card_code": "GC-0F1E2D", "lines": [
        {"kind": "service", "description": "Svc", "qty": 1, "unit_price": 5}]}, headers=H)
    assert r.status_code == 201 and r.json()["gift_card"] == 5, r.text


@pytest.mark.asyncio
async def test_postgres_trigger_resolves_a_gift_card_line_through_the_hash(client, db):
    from sqlalchemy import text

    from backend.models import GiftCard
    if db.get_bind().dialect.name != "postgresql":
        pytest.skip("the fill_line_role trigger is Postgres only")
    H, org, loc, till, cid = await _setup(client, db)
    db.add(GiftCard(org_id=org, code="GC-77AA88", initial_value=10, balance=10, client_id=cid))
    await db.commit()
    gid = (await db.execute(select(GiftCard.id).where(GiftCard.org_id == org))).scalar()
    oid, _ = await C.job(client, H, loc, 50, client_id=cid)
    await db.execute(text(
        "INSERT INTO order_lines (id, order_id, org_id, line_type, kind, description, qty, unit_price, cost_price, "
        "work_share, pending_stock, warranty_days, discount, discount_type, discount_paid_by, tax_rate, tax_mode, total, "
        "booked_hours) "
        "VALUES ('gc-line-1', :o, :g, 'fee', 'custom', 'Gift card gc-77aa88', 1, -10, 0, 0, 0, 0, 0, 'pct', 'shop', "
        "0, 'none', -10, 0)"), {"o": oid, "g": org})
    await db.commit()
    row = (await db.execute(text("SELECT line_role, ref_id FROM order_lines WHERE id = 'gc-line-1'"))).one()
    assert row == ("giftcard", gid)
