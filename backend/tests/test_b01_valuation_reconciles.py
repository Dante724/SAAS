"""Launch blocker B-01: one costing basis for stock value and for cost-of-sale / write-off.

Stock on the shelf used to be valued at the moving-average cost while sales and write-offs
drew each FIFO batch's own cost, so the Stock valuation report never matched the batch ledger
(a deep test saw the report say 2,325 where the batches held 2,050). It must reconcile exactly.

Separately, a stock-in line with the cost left blank silently recorded those units as free
(cost 0) — never again: a blank cost takes the product's last known cost (with a warning), or is
refused when there is nothing to fall back on. An explicit 0 (free stock entered on purpose) stays.
"""
import uuid

from sqlalchemy import select

from backend.models import Part, StockItemBatch


async def _setup(client):
    email = f"b01-{uuid.uuid4().hex[:8]}@test.dev"
    r = await client.post("/api/auth/register", json={
        "org_name": "Ledger Co", "name": "Owner", "email": email, "password": "pw-test-12345"})
    assert r.status_code == 201, r.text
    H = {"Authorization": f"Bearer {r.json()['access_token']}"}
    locs = (await client.get("/api/staff/locations", headers=H)).json()
    loc = (locs if isinstance(locs, list) else locs["items"])[0]["id"]
    await client.post("/api/cash/accounts", json={"name": "Till", "payment_option": "cash"}, headers=H)
    acc = (await client.get("/api/cash/accounts", headers=H)).json()["items"][0]["id"]
    return H, loc, acc


async def _ledger_total(db, part_id) -> float:
    """What the batch ledger holds on hand: sum(qty_remaining * unit_cost) over live layers."""
    batches = (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == part_id))).scalars().all()
    return round(sum(float(b.qty_remaining or 0) * float(b.unit_cost or 0) for b in batches), 2)


async def _valuation_total(client, H) -> float:
    r = await client.get("/api/reports/run/stock_valuation?date_from=2026-01-01&date_to=2100-01-01", headers=H)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    total = next(row for row in rows if row[0] == "TOTAL")
    return float(total[3])


async def test_stock_valuation_reconciles_with_the_batch_ledger(client, db):
    """Receive two cost layers, sell some and write some off (both draw FIFO), then the Stock
    valuation report's total equals the batch ledger total to the cent."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Widget", "sell_price": 300, "cost_price": 100}, headers=H)).json()["id"]

    # Two layers at different costs → moving average (125) drifts from the real layer mix.
    for price in (100, 150):
        r = await client.post("/api/inventory/postings", json={
            "location_id": loc, "lines": [{"part_id": pid, "qty": 10, "purchase_price": price}]}, headers=H)
        assert r.status_code == 201, r.text

    # Sell 5 (FIFO draws the 100 layer) and write off 3 (also FIFO from the 100 layer).
    r = await client.post("/api/sales", json={"account_id": acc, "lines": [
        {"kind": "product", "ref_id": pid, "description": "Widget", "qty": 5, "unit_price": 300}]}, headers=H)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/inventory/parts/{pid}/adjust", json={
        "location_id": loc, "qty": 3, "movement_type": "writeoff"}, headers=H)
    assert r.status_code == 200, r.text

    ledger = await _ledger_total(db, pid)
    assert ledger == 1700.0, ledger   # 2 left @100 + 10 @150
    assert await _valuation_total(client, H) == ledger


async def test_blank_cost_on_stock_in_takes_last_known_cost_not_zero(client, db):
    """A posting line with the cost left out falls back to the product's last known cost and warns —
    it never books the units as free."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Cable", "sell_price": 30, "cost_price": 12}, headers=H)).json()["id"]

    r = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 4}]}, headers=H)   # no purchase_price
    assert r.status_code == 201, r.text
    assert r.json().get("warnings"), r.json()

    batches = (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == pid))).scalars().all()
    assert batches and all(float(b.unit_cost) == 12.0 for b in batches), [float(b.unit_cost) for b in batches]
    assert await _ledger_total(db, pid) == 48.0


async def test_blank_cost_with_no_known_cost_is_refused(client, db):
    """When there's no previous cost to fall back on, a blank cost is rejected rather than silently
    booked at 0 (which made COGS and margins nonsense)."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Mystery", "sell_price": 10}, headers=H)).json()["id"]   # no cost_price

    r = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 2}]}, headers=H)   # no purchase_price
    assert r.status_code == 422, r.text
    # nothing posted
    assert not (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == pid))).scalars().all()


async def test_preview_reports_the_last_cost_a_blank_row_would_use(client, db):
    """The posting review shows the cost that will really be booked: preview hands back the matched
    product's last known cost so a blank row can display it (and warn), and None for a new product
    that has nothing to fall back on."""
    H, loc, acc = await _setup(client)
    known = (await client.post("/api/catalog/products", json={
        "name": "Known", "sku": "KN-1", "sell_price": 30, "cost_price": 12}, headers=H)).json()["id"]
    assert (await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": known, "qty": 2, "purchase_price": 18}]}, headers=H)).status_code == 201

    r = await client.post("/api/inventory/postings/preview", json={"rows": [
        {"code": "KN-1", "qty": 1},                 # blank cost on an existing product
        {"name": "Brand New Thing", "qty": 1}]}, headers=H)   # new product, nothing to fall back on
    assert r.status_code == 200, r.text
    rows = {row["match_status"]: row for row in r.json()["rows"]}
    assert rows["matched"]["last_cost"] == 18.0     # the receipt moved the average to 18
    assert rows["new"]["last_cost"] is None


async def _no_price_headers(client, db, H):
    """A staff member who may manage inventory but may NOT see purchase prices."""
    from backend.models import Employee, Role
    from backend.services.auth import hash_password
    org_id = (await client.get("/api/auth/me", headers=H)).json()["org_id"]
    role = Role(org_id=org_id, name=f"Stock {uuid.uuid4().hex[:4]}", perms_explicit=True,
                permissions={"can_manage_inventory": True, "can_view_inventory": True,
                             "can_view_purchase_price": False})
    db.add(role)
    await db.flush()
    email = f"np-{uuid.uuid4().hex[:6]}@test.dev"
    db.add(Employee(org_id=org_id, name="Stock hand", email=email,
                    password_hash=hash_password("pw-123456789"), active=True, role_id=role.id))
    await db.commit()
    tok = (await client.post("/api/auth/token",
                             data={"username": email, "password": "pw-123456789"})).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def test_preview_hides_the_amount_but_keeps_the_last_cost_flag_for_a_no_price_role(client, db):
    """MUST FIX 1 — the cost-redaction middleware strips last_cost (an amount) from the preview for a
    role that can't see prices. has_last_cost is a yes/no, not an amount, so it survives: the review
    can still tell that role "the last cost will be used" (without the number) and let a typed cost
    post. If the flag were redacted too, Post would stay disabled and the role could never post."""
    H, loc, acc = await _setup(client)
    known = (await client.post("/api/catalog/products", json={
        "name": "Knob", "sku": "KB-1", "sell_price": 30, "cost_price": 12}, headers=H)).json()["id"]
    assert (await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": known, "qty": 2, "purchase_price": 18}]},
        headers=H)).status_code == 201

    NP = await _no_price_headers(client, db, H)
    r = await client.post("/api/inventory/postings/preview", json={"rows": [
        {"code": "KB-1", "qty": 1},               # blank cost on an existing product
        {"name": "Totally New", "qty": 1}]}, headers=NP)
    assert r.status_code == 200, r.text
    rows = {row["match_status"]: row for row in r.json()["rows"]}
    # The amount is gone for this role, but the yes/no flag stays — so the review knows a fallback exists.
    assert rows["matched"].get("last_cost") is None
    assert rows["matched"]["has_last_cost"] is True
    assert rows["new"]["has_last_cost"] is False


async def test_explicit_zero_cost_is_still_allowed(client, db):
    """Free stock entered on purpose (cost 0) is kept — the rule is against silent zeros, not zeros."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Freebie", "sell_price": 5, "cost_price": 2}, headers=H)).json()["id"]

    r = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 3, "purchase_price": 0}]}, headers=H)
    assert r.status_code == 201, r.text
    batches = (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == pid))).scalars().all()
    assert batches and all(float(b.unit_cost) == 0.0 for b in batches)


async def test_blank_cost_uses_the_precommit_average_even_after_an_earlier_line_moved_it(client, db):
    """B3: two lines for the same product in one post — a typed line first, then a blank line. The
    blank line must book the average as it stood BEFORE the post (the figure the review showed), not
    the average the first line has just moved. The server reads the fall-back once, up front, so the
    booked cost and the review stay in step."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Hinge", "sku": "HNG-1", "sell_price": 50, "cost_price": 100}, headers=H)).json()["id"]
    # Seed one layer so the moving average is a clean 100.
    assert (await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 10, "purchase_price": 100}]},
        headers=H)).status_code == 201

    # The review shows a blank row would book 100 (the current average).
    pv = await client.post("/api/inventory/postings/preview", json={
        "rows": [{"code": "HNG-1", "qty": 5}]}, headers=H)
    assert pv.status_code == 200 and pv.json()["rows"][0]["last_cost"] == 100.0, pv.text

    # One post, two lines: a typed line that moves the average, then a blank line.
    r = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [
            {"part_id": pid, "qty": 7, "purchase_price": 200},   # moves the average up toward ~141
            {"part_id": pid, "qty": 5},                           # blank — must use 100, not ~141
        ]}, headers=H)
    assert r.status_code == 201, r.text

    batches = (await db.execute(select(StockItemBatch).where(StockItemBatch.part_id == pid))).scalars().all()
    shape = [(float(b.qty_remaining), float(b.unit_cost)) for b in batches]
    blank = [b for b in batches if float(b.qty_remaining) == 5.0]
    assert blank and float(blank[0].unit_cost) == 100.0, shape   # the pre-post average, not the moved one
    # the warning reports the same figure the review showed
    w = next(w for w in r.json()["warnings"] if w["reason"] == "cost_defaulted")
    assert w["avg_cost"] == 100.0, w


async def test_blank_cost_warning_keeps_the_amount_out_of_the_message_and_hides_it_for_a_no_price_role(client, db):
    """B5: the fall-back warning must not leak the cost to a role that can't see prices. The amount
    lives in a redactable `avg_cost` field, never in the free-text message (which the cost middleware
    can't scrub), so the words are safe for everyone and the number is stripped for that role."""
    H, loc, acc = await _setup(client)
    pid = (await client.post("/api/catalog/products", json={
        "name": "Grip", "sku": "GRP-1", "sell_price": 40, "cost_price": 73}, headers=H)).json()["id"]

    # Owner (may see prices): the number is in the field, and the message carries no digits.
    r = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 2}]}, headers=H)
    assert r.status_code == 201, r.text
    w = next(w for w in r.json()["warnings"] if w["reason"] == "cost_defaulted")
    assert w["avg_cost"] == 73.0
    assert not any(ch.isdigit() for ch in w["message"]), w["message"]

    # No-price role: the amount field is stripped by the middleware; the safe message stays.
    NP = await _no_price_headers(client, db, H)
    r2 = await client.post("/api/inventory/postings", json={
        "location_id": loc, "lines": [{"part_id": pid, "qty": 1}]}, headers=NP)
    assert r2.status_code == 201, r2.text
    w2 = next(w for w in r2.json()["warnings"] if w["reason"] == "cost_defaulted")
    assert "avg_cost" not in w2, w2
    assert not any(ch.isdigit() for ch in w2["message"]), w2["message"]
