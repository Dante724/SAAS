"""When a customer has been given an estimate, and so may answer it.

An estimate the shop is still writing can't be approved (public._open_to_answer). It can once the
customer really has it: its link went out in a message or on paper. Every way out calls ``given``
with the text at the moment it goes out, and the link in the text says which estimate it is, so a
new kind of message needs no rule of its own. A message that failed, or waits to be sent, gives
nothing. Reading an estimate in the customer portal is not being given it.
"""
import logging
import re
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Employee, Order

log = logging.getLogger("tekly.estimate_sharing")
_LINK = re.compile(r"/track/([A-Za-z0-9_-]{8,})")


async def given(db, org_id: str, text: Optional[str], *, order_id: Optional[str] = None,
                how: Optional[str] = None) -> list[str]:
    """`text` reached the customer: mark each estimate whose link is in it as shared, in the version
    it has now. `order_id`: the job a message is about, which a customer portal link in it opens.
    `how`: a line for the job's activity, where nothing else says it. Returns the ids of the
    estimates in the text. The caller commits.

    The message or the paper is already out, so this never raises (a request that failed now would
    be sent again) and undoes only itself: what goes wrong is logged."""
    try:
        async with db.begin_nested():
            return await _record(db, org_id, text, order_id, how)
    except Exception:  # noqa: BLE001
        log.exception("an estimate that went out could not be marked as shared")
        return []


async def _record(db, org_id: str, text: Optional[str], order_id: Optional[str], how: Optional[str]) -> list[str]:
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
                         how: Optional[str] = None) -> None:
    """The same for something a person sent or printed themselves: a draft also becomes Sent. That is
    its own step, after the sharing is saved: when the shop's status rules say no, the customer can
    still answer. Automatic messages and prints never change a status.

    The message or the paper is already out, so nothing here may fail the request: pressing the button
    again would send it twice. Commits what the caller has done, then works in sessions of its own."""
    org_id, who = current.org_id, current.id
    try:
        await db.commit()       # its locks are let go before another session writes
    except Exception:  # noqa: BLE001
        log.exception("saving before an estimate is marked as shared failed")
        await db.rollback()
    ids = []
    try:
        async with _own_session(db) as own:
            ids = await given(own, org_id, text, order_id=order_id, how=how)
            await own.commit()
    except Exception:  # noqa: BLE001
        log.exception("an estimate that went out could not be marked as shared")
        return
    for oid in ids:
        await move_to_sent(db, org_id, who, oid)


async def move_to_sent(db, org_id: str, who: str, order_id: str) -> None:
    """A shared draft becomes Sent, if this person may change its status and the shop's rules allow it.
    In a session of its own, so a refusal undoes nothing else and leaves the next estimate its turn."""
    from backend.routers.orders import _move_to_sent
    try:
        async with _own_session(db) as own:
            person = await own.get(Employee, who)
            if person is not None and person.org_id == org_id:
                await _move_to_sent(own, person, order_id)
    except HTTPException:       # the rules say no: only the status stays as it was
        pass
    except Exception:  # noqa: BLE001
        log.exception("estimate %s was shared but could not be moved to Sent", order_id)


@asynccontextmanager
async def _own_session(db):
    """A second session on the same database, acting for the same person (auth.get_current_employee)."""
    async with AsyncSession(db.bind, expire_on_commit=False) as own:
        own.info.update({k: v for k, v in db.info.items()
                         if k in ("tenant_org", "actor_id", "auth_sid", "allowed_accounts")})
        yield own
