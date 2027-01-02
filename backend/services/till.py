"""The counter (Sales page): which branch sells, the cashboxes it may take money into, what it sells
at what price, and the list of sales with its totals.

One rule each, used by the screen and by the sale itself, so what the till offers is what it accepts."""
from __future__ import annotations

from datetime import date as date_cls
from typing import Callable, Optional

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select

from backend.models import (
    Account,
    CashShift,
    Client,
    ClientReturn,
    Employee,
    GiftCardLedger,
    Location,
    Organisation,
    Part,
    PriceType,
    PriceTypeItem,
    PriceTypeTier,
    Refund,
    Sale,
    SaleLine,
    Service,
    StockLevel,
    TerminalCharge,
    Transaction,
    Warehouse,
)
from backend.services import scoping, warehouses
from backend.services.auth import has_perm
from backend.services.money import ZERO_DECIMAL, q2
from backend.services.search_match import words_match

ITEM_KINDS = ("product", "service")
SALE_STATUSES = ("paid", "unpaid", "refunded", "deleted")


# ── where ────────────────────────────────────────────────────────────────────────────────────────
async def _sells_in(db, current) -> Callable[[str], bool]:
    """May this person sell in a branch? Their own one, or one where they reach the stock: the branch is
    listed on their role, or an open warehouse in it is (a role's list holds ids of either)."""
    role, reach = await scoping.role_for(db, current), await warehouses.reach(db, current)
    stocked: set = set()
    if reach is not None and not reach.all_access:
        stocked = set(reach.locations) | set((await db.execute(select(Warehouse.location_id).where(
            Warehouse.org_id == current.org_id, Warehouse.id.in_(reach.warehouses), Warehouse.kind == "product",
            Warehouse.active == True, Warehouse.deleted_at.is_(None)))).scalars().all())  # noqa: E712

    def ok(location_id: str) -> bool:
        return scoping.may_use_location(role, location_id) and (
            reach is None or reach.all_access or location_id == current.location_id or location_id in stocked)
    return ok


async def branches(db, current) -> list[Location]:
    """The open branches this person may sell in, the first one created first."""
    may = await _sells_in(db, current)
    rows = (await db.execute(select(Location).where(
        Location.org_id == current.org_id, Location.active == True)  # noqa: E712
        .order_by(Location.created_at, Location.id))).scalars().all()
    return [x for x in rows if may(x.id)]


async def cant_sell_at(db, current, wanted: Optional[str], places: list) -> Optional[dict]:
    """The branch that was asked for and can't be sold in (closed, or not this person's), so the counter can
    say why it sells from another one. None when it can, or is no branch of this shop."""
    if not wanted or wanted in {x.id for x in places}:
        return None
    row = (await db.execute(select(Location.name, Location.active).where(
        Location.id == wanted, Location.org_id == current.org_id))).one_or_none()
    return {"id": wanted, "name": row.name, "closed": row.active is False} if row else None


async def selling_branch(db, current, wanted: Optional[str] = None) -> str:
    """The branch a sale is made in: the one asked for when this person may use it, else their own,
    else the first they may use."""
    if wanted:
        known = (await db.execute(select(Location.name, Location.active).where(
            Location.id == wanted, Location.org_id == current.org_id))).one_or_none()
        if known is None:
            raise HTTPException(404, "Branch not found")
        if not (await _sells_in(db, current))(wanted):
            raise HTTPException(403, "Your role is not allowed to sell in this branch")
        if known.active is False:
            raise HTTPException(409, f"{known.name} is closed, so nothing can be sold there.")
        return wanted
    mine = [x.id for x in await branches(db, current)]
    if not mine:
        raise HTTPException(400, "No location is set up for this sale")
    return current.location_id if current.location_id in mine else mine[0]


# ── money ────────────────────────────────────────────────────────────────────────────────────────
async def rounder(db, org_id: str):
    """How this shop's money is rounded: to the cent, or to whole units in a currency without them."""
    code = (await db.execute(select(Organisation.currency_code).where(Organisation.id == org_id))).scalar()
    if (code or "").lower() not in ZERO_DECIMAL:
        return q2
    from decimal import ROUND_HALF_UP, Decimal
    return lambda v: float(Decimal(str(v or 0)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


async def cashboxes(db, current, location_id: str) -> list[dict]:
    """The cashboxes a sale in this branch may be paid into: its own and the shared ones, in the shop's
    currency, that take money in and that this role may use. Cash first, the branch's own first."""
    from backend.routers.cash import _org_base_code, account_actions
    from backend.services.refunds import tender_of
    base = (await _org_base_code(db, current.org_id)).upper()
    rows = (await db.execute(select(Account).where(
        Account.org_id == current.org_id, Account.active == True,  # noqa: E712
        or_(Account.location_id == location_id, Account.location_id.is_(None))))).scalars().all()
    shifts = (await db.execute(select(CashShift.closed_at).where(CashShift.location_id == location_id))).scalars().all()
    shut = bool(shifts) and all(shifts)          # this branch counts its drawer, and it is closed now
    order = {"cash": 0, "card": 1, "cashless": 2}
    use = [a for a in rows if scoping.account_allowed(db, a.id) and "income" in account_actions(a)
           and (a.currency_code or base).upper() == base]
    use.sort(key=lambda a: (order[tender_of(a)], a.location_id is None, (a.name or "").lower(), a.id))
    return [{"id": a.id, "name": a.name, "payment_option": tender_of(a), "location_id": a.location_id,
             "drawer_closed": shut and tender_of(a) == "cash"} for a in use]


async def may_see_totals(db, current) -> bool:
    """What was sold adds up to the shop's money: the same rights as Home's sales figure."""
    return await has_perm(db, current, "can_view_finance") and await has_perm(db, current, "can_view_reports")


async def may_see_profit(db, current) -> bool:
    return await has_perm(db, current, "can_see_profit") and await has_perm(db, current, "can_view_purchase_price")


# ── what is sold ─────────────────────────────────────────────────────────────────────────────────
async def counter_list(db, org_id: str, location_id: Optional[str]) -> Optional[PriceType]:
    """The price list chosen for this branch, or for counter sales in Settings; None = standard prices."""
    from backend.routers.pricing import _in_window
    chosen = (await db.execute(select(Location.price_type_id).where(
        Location.id == location_id, Location.org_id == org_id))).scalar() if location_id else None
    chosen = chosen or (await db.execute(select(Organisation.price_type_sales_id).where(
        Organisation.id == org_id))).scalar()
    if not chosen:
        return None
    pt = (await db.execute(select(PriceType).where(
        PriceType.id == chosen, PriceType.org_id == org_id, PriceType.active == True))).scalar_one_or_none()  # noqa: E712
    return pt if pt is not None and _in_window(pt) else None


async def prices(db, org_id: str, location_id: Optional[str], rows: list) -> list[float]:
    """The till price of each (kind, item, quantity): the chosen list's price, else the standard one."""
    from backend.routers.pricing import computed_price
    pt = await counter_list(db, org_id, location_id) if rows else None
    std = [float((it.sell_price if kind == "product" else it.price) or 0) for kind, it, _q in rows]
    if pt is None:
        return std
    fixed = {(k, i): float(p) for k, i, p in (await db.execute(select(
        PriceTypeItem.item_type, PriceTypeItem.item_id, PriceTypeItem.price).where(
        PriceTypeItem.price_type_id == pt.id, PriceTypeItem.item_id.in_([it.id for _k, it, _q in rows])))).all()}
    tiers = (await db.execute(select(PriceTypeTier.min_qty, PriceTypeTier.markup_pct).where(
        PriceTypeTier.price_type_id == pt.id).order_by(PriceTypeTier.min_qty))).all()
    out = []
    for (kind, it, qty), plain in zip(rows, std):
        if (kind, it.id) in fixed:
            out.append(fixed[(kind, it.id)])
            continue
        markup = pt.markup_pct
        for at, m in tiers:
            if float(qty or 0) >= float(at or 0):
                markup = m
        basis = (it.avg_cost or it.cost_price) if kind == "product" else it.cost_price
        out.append(computed_price(float(basis or 0), float(markup or 0)) or plain)
    return out


async def line_prices(db, org_id: str, location_id: Optional[str], lines) -> list[Optional[float]]:
    """The till price of each cart line at its quantity; None for a hand-typed one."""
    found = {}
    for kind, model in (("product", Part), ("service", Service)):
        ids = {li.ref_id for li in lines if li.kind == kind and li.ref_id}
        if ids:
            found.update({(kind, x.id): x for x in (await db.execute(select(model).where(
                model.org_id == org_id, model.id.in_(ids)))).scalars().all()})
    at = [i for i, li in enumerate(lines) if (li.kind, li.ref_id) in found]
    got = await prices(db, org_id, location_id, [
        (lines[i].kind, found[(lines[i].kind, lines[i].ref_id)], lines[i].qty) for i in at])
    out: list = [None] * len(lines)
    for i, p in zip(at, got):
        out[i] = p
    return out


async def product_rows(db, org_id: str, parts: list, location_id: str) -> list[dict]:
    """Products as the till shows them: its price, and the stock of the branch that sells, as far as
    the person can reach it (what the sale itself may take, stock_rows.totals)."""
    from backend.routers.catalog_products import _thumbnails
    from backend.services import bin_picks, stock_rows
    ids = [p.id for p in parts]
    if not ids:
        return []
    mine = warehouses.reach_clause(await warehouses.reach(db))
    have = StockLevel.qty_available if mine is None else case((mine, StockLevel.qty_available), else_=0)
    stock = {pid: (float(a or 0), float(r or 0)) for pid, a, r in (await db.execute(select(
        StockLevel.part_id, func.sum(have), func.sum(StockLevel.qty_reserved)).where(
        StockLevel.part_id.in_(ids), StockLevel.location_id == location_id).group_by(StockLevel.part_id))).all()}
    thumbs = await _thumbnails(db, ids)
    held = await bin_picks.bins_of(db, ids, location_id) if await bin_picks.enabled(db, org_id) else {}
    cost = await prices(db, org_id, location_id, [("product", p, 1) for p in parts])
    return [{"id": p.id, "kind": "product", "name": p.name, "sku": p.sku, "barcode": p.barcode, "code": p.code,
             "mpn": p.mpn, "category": p.category, "price": price, "sell_price": price, "uom": p.uom,
             "qty_available": stock.get(p.id, (0.0, 0.0))[0], "qty_reserved": stock.get(p.id, (0.0, 0.0))[1],
             "low_stock": stock_rows.is_tracked(p) and stock.get(p.id, (0.0, 0.0))[0] <= float(p.min_stock or 0),
             "track_inventory": stock_rows.is_tracked(p), "whole": stock_rows.is_counted(p.uom),
             "serialized": bool(p.serialized), "bins": held.get(p.id, []),
             "image_data": thumbs.get(p.id), "has_image": p.id in thumbs} for p, price in zip(parts, cost)]


async def tile_photos(db, org_id: str, ids: list[str]) -> dict:
    """{product id: photo} in the size of a tile, for this shop's products that have one."""
    from backend.routers.catalog_products import _thumbnails
    mine = (await db.execute(select(Part.id).where(Part.id.in_(ids), Part.org_id == org_id))).scalars().all()
    return await _thumbnails(db, list(mine), tiles=True)


async def service_rows(db, org_id: str, services: list, location_id: str) -> list[dict]:
    cost = await prices(db, org_id, location_id, [("service", s, 1) for s in services])
    return [{"id": s.id, "kind": "service", "name": s.name, "category": s.category, "price": price, "sell_price": price}
            for s, price in zip(services, cost)]


async def items(db, current, location_id: str, *, kind: Optional[str] = None, q: str = "",
                category_id: Optional[str] = None, ids: Optional[list] = None, skip: int = 0, limit: int = 24) -> dict:
    """What the counter can sell: products (each variant by itself), then services. `ids`: only these
    (a cart kept on the device, read again)."""
    from backend.routers.catalog_products import category_and_below
    from backend.services.product_codes import list_search
    from sqlalchemy.orm import defer
    text = " ".join((q or "").split())
    below = await category_and_below(db, current.org_id, category_id) if category_id else None
    services_ok = await has_perm(db, current, "can_sell_services")
    found, total, left = [], 0, limit
    for k, model in (("product", Part), ("service", Service)):
        if (kind and kind != k) or (k == "service" and not services_ok):
            continue
        sel = select(model).where(model.org_id == current.org_id, model.active == True)  # noqa: E712
        if text:
            sel = sel.where(list_search(current.org_id, text) if k == "product" else or_(
                words_match(Service.name, text), func.lower(Service.barcode) == text.lower()))
        if ids is not None:
            sel = sel.where(model.id.in_(ids))
        if below is not None:
            sel = sel.where(model.category_id.in_(below))
        n = (await db.execute(select(func.count()).select_from(sel.subquery()))).scalar() or 0
        if left > 0 and skip < total + n:
            if k == "product":
                sel = sel.options(defer(Part.image_data))
            got = (await db.execute(sel.order_by(func.lower(model.name), model.id)
                                    .offset(max(skip - total, 0)).limit(left))).scalars().all()
            found += await (product_rows if k == "product" else service_rows)(db, current.org_id, list(got), location_id)
            left -= len(got)
        total += n
    return {"items": found, "total": total, "skip": skip, "limit": limit}


# ── the list of sales ────────────────────────────────────────────────────────────────────────────
# Every condition on a sale's other rows is "its id is among these", never a look-up per sale: with no
# statistics to go by, a database ran that look-up over the whole table for each of 20,000 sales.
def _money_went_back(org_id: str):
    """This sale gave money back: out of a cashbox, onto a gift card, or through the card reader."""
    return or_(
        Sale.id.in_(select(ClientReturn.sale_id).join(Refund, Refund.return_id == ClientReturn.id).where(
            ClientReturn.org_id == org_id, ClientReturn.sale_id.is_not(None), Refund.voided_at.is_(None))),
        Sale.id.in_(select(GiftCardLedger.ref_id).where(
            GiftCardLedger.org_id == org_id, GiftCardLedger.ref_type == "sale_return", GiftCardLedger.ref_id.is_not(None))),
        Sale.id.in_(select(TerminalCharge.sale_id).where(
            TerminalCharge.org_id == org_id, TerminalCharge.sale_id.is_not(None), TerminalCharge.status == "succeeded",
            TerminalCharge.refunded_amount > 0)))


def status_cond(status: str, org_id: str):
    if status == "deleted":
        return Sale.voided_at.is_not(None)
    if status == "live":                # every sale that still counts
        return Sale.voided_at.is_(None)
    if status == "refunded":
        return and_(Sale.voided_at.is_(None), _money_went_back(org_id))
    return and_(Sale.voided_at.is_(None), Sale.paid == (status == "paid"))


async def sales_query(db, current, *, location_id=None, q="", date_from=None, date_to=None, seller_id=None,
                      account_id=None, client_id=None):
    """Every sale this person may see that fits the filters, whatever its status."""
    from backend.services.dates import range_edge, report_edge, shop_tzname
    sel = scoping.scope_sales(select(Sale).where(Sale.org_id == current.org_id), await scoping.role_for(db, current))
    if location_id:
        sel = sel.where(Sale.location_id == location_id)
    if date_from or date_to:
        tz = await shop_tzname(db, current.org_id, location_id)
        if date_from:
            sel = sel.where(Sale.created_at >= range_edge(date_from, tz, end=False))
        if date_to:
            sel = sel.where(Sale.created_at <= report_edge(date_to, tz, end=True))
    if seller_id:
        sel = sel.where(Sale.seller_id == seller_id)
    if client_id:
        sel = sel.where(Sale.client_id == client_id)
    if account_id:
        sel = sel.where(Sale.id.in_(select(Transaction.ref_id).where(
            Transaction.org_id == current.org_id, Transaction.account_id == account_id, Transaction.ref_type == "sale",
            Transaction.txn_type == "income", Transaction.ref_id.is_not(None))))
    text = " ".join((q or "").split())
    if text:
        sel = sel.where(or_(
            words_match(Sale.sale_number, text),
            Sale.client_id.in_(select(Client.id).where(Client.org_id == current.org_id, words_match(Client.name, text))),
            Sale.id.in_(select(SaleLine.sale_id).where(
                SaleLine.org_id == current.org_id, words_match(SaleLine.description, text)))))
    return sel


async def summary(db, current, sel) -> dict:
    """The strip over the list: how many sales of each kind, and with the right to see it, the money."""
    live, is_open = Sale.voided_at.is_(None), and_(Sale.voided_at.is_(None), Sale.paid == False)  # noqa: E712

    def n(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    def total(cond):
        return func.coalesce(func.sum(case((cond, Sale.total), else_=0)), 0)
    all_, n_live, n_open, n_back, amount, open_sum = (await db.execute(sel.with_only_columns(
        func.count(Sale.id), n(live), n(is_open), n(status_cond("refunded", current.org_id)), total(live), total(is_open)))).one()
    out = {"count": n_live, "paid": n_live - n_open, "unpaid": n_open, "refunds": n_back, "deleted": all_ - n_live}
    if await may_see_totals(db, current):
        # the few sales concerned are read once, and the shop's refunds once: joined to the filters again,
        # a database without statistics compared every refund with every sale
        async def ids(cond):
            return set((await db.execute(sel.where(cond).with_only_columns(Sale.id))).scalars().all())
        gift, back = 0.0, 0.0
        if n_open:
            on_card = (await db.execute(select(GiftCardLedger.ref_id, func.sum(GiftCardLedger.amount)).where(
                GiftCardLedger.org_id == current.org_id, GiftCardLedger.ref_type == "sale").group_by(GiftCardLedger.ref_id))).all()
            waiting = await ids(is_open) if on_card else set()
            gift = sum(float(v or 0) for sid, v in on_card if sid in waiting)
        if n_back:
            gave = await ids(status_cond("refunded", current.org_id))
            back = sum(v for sid, v in (await money_back(db, org_id=current.org_id)).items() if sid in gave)
        out |= {"amount": q2(amount), "due": q2(max(float(open_sum) + gift, 0)), "refunded": q2(back)}
    return out


async def money_back(db, sale_ids=None, *, org_id: Optional[str] = None) -> dict:
    """Per sale (these ids, or all of a shop), what has gone back to the customer: till returns out of a
    cashbox, the gift-card part put back on the card, and card reader refunds."""
    def of(model, col):
        return col.in_(sale_ids) if org_id is None else and_(model.org_id == org_id, col.is_not(None))
    out: dict = {}
    for stmt in (
        select(ClientReturn.sale_id, func.sum(Refund.amount)).join(ClientReturn, Refund.return_id == ClientReturn.id)
        .where(of(ClientReturn, ClientReturn.sale_id), Refund.voided_at.is_(None)).group_by(ClientReturn.sale_id),
        select(GiftCardLedger.ref_id, func.sum(GiftCardLedger.amount)).where(
            GiftCardLedger.ref_type == "sale_return", of(GiftCardLedger, GiftCardLedger.ref_id)).group_by(GiftCardLedger.ref_id),
        select(TerminalCharge.sale_id, func.sum(TerminalCharge.refunded_amount)).where(
            of(TerminalCharge, TerminalCharge.sale_id), TerminalCharge.status == "succeeded").group_by(TerminalCharge.sale_id),
    ):
        for sid, amt in (await db.execute(stmt)).all():
            out[sid] = out.get(sid, 0.0) + float(amt or 0)
    return {k: q2(v) for k, v in out.items() if v}


async def sale_rows(db, current, sales: list[Sale]) -> list[dict]:
    from backend.services.dates import utc_iso
    ids = [s.id for s in sales]
    if not ids:
        return []
    unpaid = [s.id for s in sales if not s.paid and not s.voided_at]
    gift: dict = dict((await db.execute(select(GiftCardLedger.ref_id, func.sum(GiftCardLedger.amount)).where(
        GiftCardLedger.ref_type == "sale", GiftCardLedger.ref_id.in_(ids)).group_by(GiftCardLedger.ref_id))).all())
    back = await money_back(db, ids)
    clients: dict = dict((await db.execute(select(Client.id, Client.name).where(
        Client.org_id == current.org_id, Client.id.in_({s.client_id for s in sales if s.client_id})))).all())
    people: dict = dict((await db.execute(select(Employee.id, Employee.name).where(
        Employee.org_id == current.org_id, Employee.id.in_({s.seller_id for s in sales})))).all())
    places: dict = dict((await db.execute(select(Location.id, Location.name).where(
        Location.org_id == current.org_id, Location.id.in_({s.location_id for s in sales})))).all())
    kinds: dict = {}      # how it was paid: cash, card, cashless. The cashboxes are in the sale itself.
    for sid, kind in (await db.execute(
            select(Transaction.ref_id, Account.payment_option).join(Account, Account.id == Transaction.account_id)
            .where(Transaction.org_id == current.org_id, Transaction.ref_type == "sale", Transaction.ref_id.in_(ids),
                   Transaction.txn_type == "income").order_by(Transaction.created_at, Transaction.id))).all():
        kinds.setdefault(sid, set()).add(kind if kind in ("card", "cashless") else "cash")
    what: dict = {}
    for sid, desc, kind, qty in (await db.execute(select(
            SaleLine.sale_id, SaleLine.description, SaleLine.kind, SaleLine.qty).where(SaleLine.sale_id.in_(ids)))).all():
        what.setdefault(sid, []).append(f"{desc or kind}" + (f" × {float(qty):g}" if float(qty) != 1 else ""))
    profit = await may_see_profit(db, current)
    out = []
    for s in sales:
        lines = sorted(what.get(s.id, []))
        by = kinds.get(s.id, set()) | ({"gift_card"} if float(gift.get(s.id) or 0) < 0 else set())
        row = {
            "id": s.id, "sale_number": s.sale_number, "client_id": s.client_id, "client_name": clients.get(s.client_id),
            "seller_id": s.seller_id, "seller_name": people.get(s.seller_id), "location_name": places.get(s.location_id),
            "items": (lines[0] if lines else "") + (f" and {len(lines) - 1} more" if len(lines) > 1 else ""),
            "kinds": [k for k in ("cash", "card", "cashless", "gift_card") if k in by], "total": s.total,
            "due": q2(max(float(s.total or 0) + float(gift.get(s.id) or 0), 0)) if s.id in unpaid else 0.0,
            "paid": s.paid, "created_at": utc_iso(s.created_at),
            "voided_at": utc_iso(s.voided_at), "void_reason": s.void_reason, "refunded": back.get(s.id, 0.0),
        }
        if profit:      # tax is owed on, not earned
            row |= {"total_cost": s.total_cost, "profit": q2(float(s.total) - float(s.tax or 0) - float(s.total_cost))}
        out.append(row)
    return out


async def today(db, current, location_id: Optional[str]) -> Optional[dict]:
    """"Sold today": the list for today and its total, for those who may see it."""
    from backend.services.dates import shop_today
    if not await may_see_totals(db, current):
        return None
    day: date_cls = await shop_today(db, current.org_id, location_id)
    got = await summary(db, current, await sales_query(
        db, current, location_id=location_id, date_from=day.isoformat(), date_to=day.isoformat()))
    return {"date": day.isoformat(), "count": got["count"], "amount": got["amount"]}


async def sent(db, current, key: str) -> dict:
    """What became of the sale sent with this key? Asked by a till that never got its answer. "none"
    is final: a request with this key that arrives later is refused (idempotency.settle). "other": it
    was made, but by somebody else, who has to sign in to be told about it."""
    from backend.services.idempotency import settle
    org_id, me = current.org_id, current.id
    state, reply = await settle(db, org_id, "sales.create", key)
    if state != "done":
        return {"state": state}
    found = (await db.execute(select(Sale.voided_at, Sale.seller_id).where(
        Sale.id == reply.get("id"), Sale.org_id == org_id))).one_or_none()
    if found is None:
        return {"state": "none"}
    if found.seller_id != me:
        return {"state": "other"}
    return {"state": "done", "sale": reply, "deleted": found.voided_at is not None}
