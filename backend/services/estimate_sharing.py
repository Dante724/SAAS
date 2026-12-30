"""When a customer has been given an estimate, and so may answer it.

An estimate the shop is still writing can't be approved (public._open_to_answer). It can once the
customer really has it: its link went out in a message or on paper. Every way out calls ``given``
with the text at the moment it goes out, and the link in the text says which estimate it is, so a
new kind of message needs no rule of its own. A message that failed, or waits to be sent, gives
nothing. Reading an estimate in the customer portal is not being given it.
"""
import re
from typing import Optional

from sqlalchemy import or_, select, update

from backend.models import Order

_LINK = re.compile(r"/track/([A-Za-z0-9_-]{8,})")


async def given(db, org_id: str, text: Optional[str], *, order_id: Optional[str] = None,
                how: Optional[str] = None) -> list[str]:
    """`text` reached the customer: mark each estimate whose link is in it as shared, in the version
    it has now. `order_id`: the job a message is about, which a customer portal link in it opens.
    `how`: a line for the job's activity, where nothing else says it. Returns the ids of the
    estimates in the text. The caller commits."""
    text = text or ""
    which = [Order.public_token == t for t in list(dict.fromkeys(_LINK.findall(text)))[:200]]
    if order_id and "/portal/" in text:
        which.append(Order.id == order_id)
    if not which:
        return []
    rows = (await db.execute(select(Order.id, Order.estimate_revision, Order.estimate_shared_revision).where(
        Order.org_id == org_id, Order.is_estimate == True, or_(*which)))).all()  # noqa: E712
    for oid, revision, shared in rows:
        if shared == (revision or 1):
            continue
        # updated_at stays: nobody edited the job, so a form open on it can still be saved
        await db.execute(update(Order).where(Order.id == oid).values(
            estimate_shared_revision=revision or 1, updated_at=Order.updated_at))
        if how:
            from backend.routers.feed import log_system_event
            await log_system_event(db, org_id, "order", oid, how)
    return [r.id for r in rows]


async def given_by_staff(db, current, text: Optional[str], *, order_id: Optional[str] = None,
                         how: Optional[str] = None) -> bool:
    """The same for something a person sent or printed themselves: a draft also becomes Sent. That is
    its own step, after the sharing is saved: when the shop's status rules say no, the customer can
    still answer. Automatic messages and prints never change a status. Commits."""
    ids = await given(db, current.org_id, text, order_id=order_id, how=how)
    if not ids:
        return False
    await db.commit()
    from backend.routers.orders import _move_to_sent
    for oid in ids:
        if (order := (await db.execute(select(Order).where(Order.id == oid))).scalar_one_or_none()) is not None:
            await _move_to_sent(db, current, order)
    return True
