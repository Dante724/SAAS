"""The one order stock is locked in.

Work that moves stock calls `hold` with every product it will touch, and where, before its first write
to any of them. The products are locked in id order, then their stock rows by product, location and
warehouse, so two requests naming the same products in a different line order queue up instead of
waiting for each other (Postgres breaks such a knot by failing one of them).

Order of everything else: the document being changed (job, sale, purchase order lines, transfer) and its
number come first, then the money it moves (the supplier, the tills in id order, the customer or the
supplier's contact: `hold_money`), then its products; cost layers, holds and serial units come after.

`stock_rows` asks `ensure` for the product it is about to touch, so a route that forgot is still covered
for its first product. One that then needs a product sorting before one it holds is out of order: `STRICT`
(the test run) refuses it, so such a route can't be added unseen.
"""
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from backend.services.after_commit import current_tx, undone

STRICT = False
_HELD = "stock_parts_held"


class OutOfOrder(RuntimeError):
    """A product was locked after one that sorts behind it: call `hold` with all of them first."""


def _held(db) -> dict:
    """{product id: the transaction or savepoint it was locked in}"""
    return db.info.setdefault(_HELD, {})


@event.listens_for(Session, "after_transaction_end")
def _released(session, transaction) -> None:
    if transaction.parent is None:
        session.info.pop(_HELD, None)


@event.listens_for(Session, "after_soft_rollback")
def _rolled_back(session, previous) -> None:
    held = session.info.get(_HELD) or {}      # a savepoint undone lets go of what was locked inside it only
    for part_id in [p for p, tx in held.items() if undone(tx, previous)]:
        del held[part_id]


async def hold_parts(db, part_ids, *, alone: bool = False) -> None:
    """Row-lock these products in id order. FOR NO KEY UPDATE: saving a line that points at a product
    doesn't have to wait. `alone` (a merge, a change of tracking) waits for those, too."""
    from backend.models import Part
    held = _held(db)
    ids = sorted({p for p in part_ids if p} - (set() if alone else set(held)))
    if not ids:
        return
    if STRICT and held and ids[0] < max(held) and not set(ids) <= set(held):
        raise OutOfOrder(f"{ids[0]} is locked after {max(held)}: hold every product before the first write")
    for i in range(0, len(ids), 500):
        await db.execute(select(Part.id).where(Part.id.in_(ids[i:i + 500])).order_by(Part.id)
                         .with_for_update(key_share=not alone))
    tx = current_tx(db)
    for part_id in ids:
        held.setdefault(part_id, tx)


async def hold(db, pairs, *, alone: bool = False) -> None:
    """Lock everything `pairs` ([(product id, location id or None), …]) will change, in the one order."""
    from backend.models import StockLevel
    pairs = {(p, lo) for p, lo in pairs if p}
    await hold_parts(db, {p for p, _lo in pairs}, alone=alone)
    want = sorted((p, lo) for p, lo in pairs if lo)
    for i in range(0, len(want), 500):
        chunk = want[i:i + 500]
        found = (await db.execute(select(StockLevel.id, StockLevel.part_id, StockLevel.location_id).where(
            StockLevel.part_id.in_({p for p, _lo in chunk}),
            StockLevel.location_id.in_({lo for _p, lo in chunk})))).all()
        ids = [r.id for r in found if (r.part_id, r.location_id) in set(chunk)]
        if ids:
            await db.execute(select(StockLevel.id).where(StockLevel.id.in_(ids)).order_by(
                StockLevel.part_id, StockLevel.location_id, StockLevel.warehouse_id, StockLevel.id).with_for_update())


async def hold_money(db, *, account_ids=(), supplier_id=None, client_id=None) -> None:
    """Lock the running balances this work will change, before its stock: counter sales take the till and the
    customer first, too, and a payment to a supplier takes the supplier, the till and then the supplier's
    contact, which carries the same debt."""
    from backend.models import Account, Client, Supplier
    contact = (await db.execute(select(Supplier.client_id).where(Supplier.id == supplier_id)
                                .with_for_update(key_share=True))).scalar_one_or_none() if supplier_id else None
    ids = sorted({a for a in account_ids if a})
    if ids:
        await db.execute(select(Account.id).where(Account.id.in_(ids)).order_by(Account.id).with_for_update(key_share=True))
    people = sorted({c for c in (contact, client_id) if c})
    if people:
        await db.execute(select(Client.id).where(Client.id.in_(people)).order_by(Client.id)
                         .with_for_update(key_share=True))


async def ensure(db, part_id) -> None:
    """The product about to be changed is held: nothing to do after `hold`."""
    if part_id and part_id not in _held(db):
        await hold_parts(db, [part_id])

