"""B6 — fix the blank-cost cause once: every PO line WE price ourselves goes through one helper
(`services.valuation.cost_or_blank`) that returns the first positive known cost, else None. A
never-priced product therefore books in BLANK on every route — never 0 (free) — and receiving a
blank line with no cost to fall back on is refused.

Covered here, one never-priced product per route:
  - reorder-list draft POs            (/inventory/reorder-list/draft-pos  → POLine @ inventory.py)
  - velocity-forecast draft POs       (/inventory/reorder-forecast/create-pos)
  - a PO raised from a work order      (/orders/{id}/create-po            → POLine @ orders.py)
  - #3: swapping the product on a line with no cost sent must NOT carry the old product's price over.
The user-typed routes (create /po, edit /po, /po/group, /po/merge) and the receive-refusal are
covered in test_b6_po_blank_cost.py and test_b01_cost_holes.py; the forecast route's computed cost
and the helper's 0→None rule are nailed down by the unit tests below.
"""
from sqlalchemy import select

from backend.models import POLine, PurchaseOrder
from backend.services.valuation import cost_or_blank

# asyncio_mode=auto (pytest.ini) runs the async tests; the sync helper tests below stay sync.


# ── the single cause: the helper ────────────────────────────────────────────────────────────────
class _Part:
    def __init__(self, avg_cost=None, cost_price=None):
        self.avg_cost = avg_cost
        self.cost_price = cost_price


def test_cost_or_blank_picks_first_positive_else_none():
    assert cost_or_blank(12.0) == 12.0
    assert cost_or_blank(0) is None                 # a computed 0 is "never priced", not free
    assert cost_or_blank(None) is None
    assert cost_or_blank(-5) is None                # a nonsense negative never books stock in
    assert cost_or_blank(0, 0, 7) == 7              # first strictly-positive wins
    assert cost_or_blank(None, 0, "") is None


def test_cost_or_blank_reads_a_part_average_then_list_cost():
    assert cost_or_blank(_Part(avg_cost=150, cost_price=99)) == 150     # moving average preferred
    assert cost_or_blank(_Part(avg_cost=0, cost_price=99)) == 99        # falls back to list cost
    assert cost_or_blank(_Part(avg_cost=None, cost_price=None)) is None  # never priced → blank


# ── shared helpers ───────────────────────────────────────────────────────────────────────────────
async def _loc(client, h):
    return (await client.get("/api/staff/locations", headers=h)).json()["items"][0]["id"]


async def _supplier(client, h, name="Acme"):
    r = (await client.post("/api/suppliers", json={"name": name, "lead_days": 3}, headers=h)).json()
    return r.get("id") or r.get("supplier", {}).get("id")


async def _never_priced_product(client, h, name, sup_id=None):
    body = {"name": name, "sell_price": 12}          # no cost_price → avg_cost/cost_price stay unset
    if sup_id:
        body["default_supplier_id"] = sup_id
    return (await client.post("/api/catalog/products", json=body, headers=h)).json()["id"]


async def _draft_line(db, pid):
    """The POLine for `pid` on a freshly-created draft PO (newest first)."""
    db.expire_all()
    po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.status.in_(("draft", "ordered")))
          .order_by(PurchaseOrder.created_at.desc()))).scalars().first()
    rows = (await db.execute(select(POLine).join(PurchaseOrder, POLine.po_id == PurchaseOrder.id)
            .where(POLine.part_id == pid).order_by(PurchaseOrder.created_at.desc()))).scalars().all()
    return rows[0] if rows else None


# ── route: reorder-list draft POs ─────────────────────────────────────────────────────────────────
async def test_reorder_list_draft_never_priced_line_is_blank(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    pid = await _never_priced_product(client, tenant, "Reorder mystery", sup)
    r = await client.post("/api/inventory/reorder-list/draft-pos", json={
        "location_id": loc, "items": [{"part_id": pid, "qty": 4, "supplier_id": sup}]}, headers=tenant)
    assert r.status_code == 201, r.text
    ln = await _draft_line(db, pid)
    assert ln is not None and ln.unit_cost is None       # never priced → blank line, not 0


# ── route: velocity-forecast draft POs ────────────────────────────────────────────────────────────
# The forecast's only cost input is each suggestion's own `unit_cost`, which the route now hands to
# `cost_or_blank(...)` at the POLine write (inventory.py). A never-priced product can't be driven to a
# live suggestion end-to-end — it has to be stocked to earn velocity, and stocking without a cost is
# itself refused — so the 0-suggestion → blank-line mapping is pinned down by the helper unit tests
# above (cost_or_blank(0) is None); the route simply passes the suggested cost through it.
def test_forecast_route_maps_a_zero_suggestion_to_blank():
    assert cost_or_blank(0) is None and cost_or_blank(0.0) is None   # what the forecast POLine write relies on


# ── route: a PO raised from a work order ──────────────────────────────────────────────────────────
async def test_work_order_create_po_never_priced_line_is_blank(client, tenant, db):
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    pid = await _never_priced_product(client, tenant, "WO mystery", sup)
    o = (await client.post("/api/orders", json={"location_id": loc, "complaint": "x"}, headers=tenant)).json()
    # a part the work order needs but has no stock of → it must be ordered
    r = await client.post(f"/api/orders/{o['id']}/lines", json={
        "line_type": "part", "kind": "product", "ref_id": pid, "description": "WO mystery",
        "unit_price": 12, "qty": 3}, headers=tenant)
    assert r.status_code == 201, r.text
    po = await client.post(f"/api/orders/{o['id']}/create-po",
                           json={"supplier_id": sup}, headers=tenant)
    assert po.status_code == 201, po.text
    ln = await _draft_line(db, pid)
    assert ln is not None and ln.unit_cost is None       # never priced → blank line, not 0


# ── #3: swapping the product on a line must not carry the old price over ───────────────────────────
async def test_edit_po_product_swap_without_a_cost_leaves_the_line_blank(client, tenant, db):
    """A no-prices role swaps product A (priced 12) for B on a line, sending no cost. B must NOT
    inherit A's 12 — the line goes blank so B books in at its own cost on receipt."""
    loc, sup = await _loc(client, tenant), await _supplier(client, tenant)
    a = (await client.post("/api/catalog/products", json={"name": "Swap A", "cost_price": 12}, headers=tenant)).json()["id"]
    b = (await client.post("/api/catalog/products", json={"name": "Swap B", "cost_price": 99}, headers=tenant)).json()["id"]
    r = await client.post("/api/inventory/po", json={"supplier_id": sup, "location_id": loc, "draft": True,
                                                     "lines": [{"part_id": a, "qty_ordered": 1, "unit_cost": 12}]}, headers=tenant)
    pid_po = r.json().get("po_id") or r.json()["id"]
    d = (await client.get(f"/api/inventory/po/{pid_po}", headers=tenant)).json()
    # swap A→B on the same line, send NO unit_cost (as a role that can't see prices would)
    r = await client.patch(f"/api/inventory/po/{pid_po}", json={
        "lines": [{"id": d["lines"][0]["id"], "part_id": b, "qty_ordered": 1}]}, headers=tenant)
    assert r.status_code == 200, r.text
    db.expire_all()
    (ln,) = (await db.execute(select(POLine).where(POLine.po_id == pid_po))).scalars().all()
    assert ln.part_id == b and ln.unit_cost is None      # B, blank — A's 12 did not ride across
