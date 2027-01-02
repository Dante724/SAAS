"""Email a purchase order to its supplier, through the same provider the shop's customer messages use
(connected mailbox or SMTP), with an honest result: sent | no_contact | not_set_up | failed."""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import InboxMessage, InboxThread, Location, Organisation, Part, POLine, PurchaseOrder, Supplier
from backend.services.dates import now_utc

logger = logging.getLogger(__name__)


async def _po_text(db: AsyncSession, po: PurchaseOrder, supplier: Supplier) -> tuple[str, str]:
    """(subject, body). No prices: the text is kept in the supplier's thread, which staff without the
    purchase price right can read."""
    shop = (await db.execute(select(Organisation.name).where(Organisation.id == po.org_id))).scalar_one_or_none() or ""
    loc = (await db.execute(select(Location).where(
        Location.id == po.location_id, Location.org_id == po.org_id))).scalar_one_or_none()
    rows = (await db.execute(select(POLine.qty_ordered, Part.name, Part.sku).join(Part, Part.id == POLine.part_id)
                             .where(POLine.po_id == po.id, Part.org_id == po.org_id).order_by(Part.name))).all()
    items = [f"- {float(qty or 0):g} x {name}{f' (SKU {sku})' if sku else ''}" for qty, name, sku in rows]
    address = ", ".join((loc.address or "").split("\n")).strip(" ,") if loc else ""
    where = ", ".join(x for x in ((loc.name if loc else ""), address) if x)
    body = "\n".join([f"Hello {supplier.contact_name or supplier.name},", "",
                      f"Please send us these parts for purchase order {po.po_number}:", "", *items, "",
                      *([f"Deliver to: {where}", ""] if where else []), "Thank you,", shop])
    return f"Purchase order {po.po_number}" + (f" from {shop}" if shop else ""), body


async def email_po(db: AsyncSession, po: PurchaseOrder, supplier: Supplier, *, actor_id: str) -> dict:
    return await send_po(db, po, supplier, channel="email", actor_id=actor_id)


_CHANNEL = {"email": ("email", "Emailed to {to}.", "The email to {to} didn't go out."),
            "sms": ("text messaging", "Texted to {to}.", "The text to {to} didn't go out."),
            "whatsapp": ("WhatsApp", "Sent to {to} on WhatsApp.", "The WhatsApp message to {to} didn't go out.")}


async def send_po(db: AsyncSession, po: PurchaseOrder, supplier: Supplier, *, channel: str, actor_id: str) -> dict:
    """Send the PO and keep a copy in the supplier's thread. Never raises on a provider failure; the
    caller commits, and must have saved the PO first so a failed email can't undo it."""
    from backend.services.customer_messages import transport
    to = ((supplier.email if channel == "email" else supplier.phone) or "").strip()
    if not to:
        return {"status": "no_contact", "to": None, "message": f"Nothing was sent: {supplier.name} has no "
                + ("email address." if channel == "email" else "phone number.")}
    subject, body = await _po_text(db, po, supplier)
    status, error = await transport(db, po.org_id, channel, recipient=to, subject=subject, body=body)
    if status == "failed":
        logger.warning("PO %s not sent to its supplier: %s", po.id, error)
    if supplier.client_id:
        thread = (await db.execute(select(InboxThread).where(
            InboxThread.org_id == po.org_id, InboxThread.client_id == supplier.client_id,
            InboxThread.channel == channel).order_by(InboxThread.last_message_at.desc()))).scalars().first()
        if not thread:
            thread = InboxThread(org_id=po.org_id, channel=channel, client_id=supplier.client_id, handle=to,
                                 status="open", unread=False, last_message_at=now_utc())
            db.add(thread)
            await db.flush()
        db.add(InboxMessage(org_id=po.org_id, thread_id=thread.id, direction="outbound",
                            body=f"{subject}\n\n{body}", author_id=actor_id, delivered=status == "sent"))
        thread.last_message_at = now_utc()
    name, done, failed = _CHANNEL[channel]
    message = {"sent": done.format(to=to),
               "not_set_up": f"Nothing was sent: {name} isn't set up. Connect it in Settings › Integrations.",
               "failed": f"{failed.format(to=to)} Contact the supplier yourself."}[status]
    return {"status": status, "to": to, "message": message}
