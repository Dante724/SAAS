"""Invoice payment reminders (dunning): the engine.

Extends the notification-rule engine (services/notification_rules) rather than forking it. A rule
with anchor="invoice_due" (module="invoice", event="invoice_due") fires a fixed signed number of
days from an invoice's due date, for as long as the invoice stays unpaid. `queue_invoice_reminders`
is the invoice counterpart of `queue_reminders`: it finds eligible invoices, works out each rule's
send time, and claims a row in the `invoice_reminder_sends` dedupe ledger in the same transaction,
so two concurrent sweeps can never both queue the same reminder (the loser hits the unique
constraint and rolls back its savepoint). Dispatch stays `run_due`.

Phase 0: 4 email-only starter rules (0 / +3 / +7 / +14 days), polite and opt-out-honouring; a B2B
net-30 preset is defined for the Settings UI but ships off. Honest CTA only: a "View invoice" link
to the existing public track page. An invoice with no order (so no track link) is suppressed rather
than sent a dead link.

send_time_of_day is treated as a server/org-local naive wall clock: there is no per-org timezone
column in scope, consistent with the acknowledged-imperfect behaviour of shift_into_working_hours.
"""
import logging
from datetime import datetime, time, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.models import (
    Client,
    Invoice,
    InvoiceReminderSend,
    NotificationLog,
    NotificationRule,
    NotificationTemplate,
    Order,
    Organisation,
)
from backend.services.dates import now_utc
from backend.services.invoicing import VOID_STATUSES, balance_due

logger = logging.getLogger("tekly.notifications")

# An invoice in one of these statuses, with a due date and a balance above any threshold, is a
# candidate. "paid" and the VOID_STATUSES are excluded here, so a settled invoice never queues a
# new reminder (cancel-on-pay handles rows already scheduled).
CANDIDATE_STATUSES = ("sent", "issued", "overdue", "partial")

# Only fire an occurrence whose scheduled moment is recent. This is what stops a backlog burst when
# a shop first turns reminders on over invoices that are already weeks overdue: their 0/+3/+7/+14
# moments are all in the past, outside this window, so none of them fire. Comfortably wider than the
# outbox's 24h send-lateness cutoff so a queued row still has time to go out.
CATCHUP_WINDOW = timedelta(days=2)


# ── Starter rules + templates (copy: Stripe-light house voice, plain words, "Customer") ──────────
# Email-only, tone escalating friendly → reminder → firm → final. No "Pay now": the link is the
# existing read-only public track page. {First Name} falls back to "there" when the customer has no
# name on file.
STARTER_INVOICE_RULES = [
    {
        "offset_days": 0, "tone": "friendly",
        "subject": "Invoice {Invoice Number} is due today",
        "body": ("Hi {First Name}, this is a friendly reminder that invoice {Invoice Number} "
                 "for {Balance} is due today.\n\nYou can view it here: {Invoice Link}\n\n"
                 "If you have already paid, thank you, and please ignore this message."),
    },
    {
        "offset_days": 3, "tone": "reminder",
        "subject": "Invoice {Invoice Number} is 3 days past due",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} was due on "
                 "{Invoice Due Date} and is now 3 days past due.\n\nYou can view it here: "
                 "{Invoice Link}\n\nIf you have already sent payment, thank you."),
    },
    {
        "offset_days": 7, "tone": "firm",
        "subject": "Invoice {Invoice Number} is a week overdue",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} is now a week overdue. "
                 "Please settle it when you can, or reply to this message and we will find a time "
                 "that works.\n\nView the invoice: {Invoice Link}"),
    },
    {
        "offset_days": 14, "tone": "final",
        "subject": "Invoice {Invoice Number} is two weeks overdue",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} is now two weeks overdue. "
                 "Please get in touch so we can settle it together.\n\nView the invoice: "
                 "{Invoice Link}"),
    },
]

# B2B net-30 preset: available from the Settings card, ships off. The group is tagged preset so the
# UI can show and remove it as one set.
B2B_NET30_RULES = [
    {
        "offset_days": 30, "tone": "reminder",
        "subject": "Invoice {Invoice Number} is now due",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} reached its net-30 due "
                 "date on {Invoice Due Date}.\n\nYou can view it here: {Invoice Link}"),
    },
    {
        "offset_days": 37, "tone": "firm",
        "subject": "Invoice {Invoice Number} is a week past its due date",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} is a week past its "
                 "net-30 due date. Please arrange payment, or reply so we can sort out timing."
                 "\n\nView the invoice: {Invoice Link}"),
    },
    {
        "offset_days": 45, "tone": "final",
        "subject": "Invoice {Invoice Number} is more than two weeks past due",
        "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} is more than two weeks "
                 "past its net-30 due date. Please get in touch so we can settle it.\n\n"
                 "View the invoice: {Invoice Link}"),
    },
]


def _first_name(client: Optional[Client]) -> str:
    name = (getattr(client, "name", None) or "").strip()
    return name.split()[0] if name else "there"


def _parse_hhmm(s: Optional[str]) -> time:
    try:
        h, m = str(s or "09:00").split(":")
        return time(int(h) % 24, int(m) % 60)
    except Exception:
        return time(9, 0)


def _money(org: Optional[Organisation], amount: float) -> str:
    from backend.services import currency as _cur
    code = (getattr(org, "currency_code", None) if org else None) or ""
    sym = (getattr(org, "currency", None) if org else None) or _cur.symbol_for(code, "")
    return _cur.format_money(amount, sym, code)


def _public_link(order: Optional[Order]) -> Optional[str]:
    """The read-only public invoice/track page for the invoice's order, or None when there is no
    order (a direct invoice) or no token yet, in which case the reminder is suppressed, never sent
    a dead link."""
    if order is None:
        return None
    from backend.routers.documents import _track_url
    url = _track_url(order)
    return url if url and url != "—" else None


def _scheduled_at(inv: Invoice, rule: NotificationRule) -> datetime:
    """The wall-clock moment this rule wants to send for this invoice: the due date shifted by the
    signed offset, at send_time_of_day. Working-hours-only rules are pushed into the window."""
    from backend.services.notification_rules import shift_into_working_hours
    base_day = inv.due_at.date() + timedelta(days=int(rule.offset_days or 0))
    sched = datetime.combine(base_day, _parse_hhmm(rule.send_time_of_day))
    if rule.working_hours_only:
        sched = shift_into_working_hours(sched)
    return sched


def _effective_max(rule: NotificationRule) -> Optional[int]:
    if rule.max_sends is not None:
        return int(rule.max_sends)
    return 1 if (rule.repeat_mode or "once") == "once" else None


def _occurrence(inv: Invoice, rule: NotificationRule, now: datetime) -> Optional[datetime]:
    """The single occurrence to consider this tick: the latest scheduled moment that is due now and
    still inside the catch-up window. A `once` rule has one occurrence (the offset day); a
    `repeating` rule steps by repeat_interval_days from it. None when nothing is due (or the only
    due moment is too old to chase)."""
    first = _scheduled_at(inv, rule)
    if (rule.repeat_mode or "once") != "repeating" or not rule.repeat_interval_days:
        occ = first
    else:
        step = timedelta(days=int(rule.repeat_interval_days))
        occ = first
        # Walk forward to the most recent occurrence that is not in the future.
        while occ + step <= now:
            occ = occ + step
    if occ <= now and occ > now - CATCHUP_WINDOW:
        return occ
    return None


def _suppressed(inv: Invoice, rule: NotificationRule, client: Optional[Client],
                order: Optional[Order], now: datetime) -> Optional[str]:
    """A skip reason, or None when the reminder may send. Order matters only for readability; each
    branch is independent."""
    from backend.services.notifications import channel_consented
    if inv.reminders_opted_out:
        return "opted out"
    if inv.reminders_paused_until and now.date() < inv.reminders_paused_until:
        return "paused"
    if inv.payment_promise_date and now.date() <= inv.payment_promise_date:
        return "promise to pay"
    if (inv.status or "") == "partial" and rule.suppress_on_partial:
        return "partial"
    if balance_due(inv) < float(rule.min_balance_threshold or 0):
        return "below threshold"
    if not channel_consented(client, rule.channel):
        return "no consent"
    recipient = (client.email if rule.channel == "email" else client.phone) if client else None
    if not recipient:
        return f"no {rule.channel} on file"
    if _public_link(order) is None:
        return "no_public_link"
    return None


def _render(org: Optional[Organisation], inv: Invoice, client: Optional[Client],
            order: Optional[Order], tmpl: dict) -> tuple[str, str]:
    """Fill a starter template's subject + body for this invoice. Pure string substitution over a
    fixed, safe variable set. The body goes out over email/SMS, never into the app DOM."""
    link = _public_link(order) or ""
    due = inv.due_at.strftime("%d %B %Y") if inv.due_at else ""
    values = {
        "{First Name}": _first_name(client),
        "{Invoice Number}": inv.invoice_number or "",
        "{Balance}": _money(org, balance_due(inv)),
        "{Invoice Due Date}": due,
        "{Invoice Link}": link,
    }
    def fill(s: str) -> str:
        for k, v in values.items():
            s = s.replace(k, v)
        return s
    return fill(tmpl.get("subject", "")), fill(tmpl.get("body", ""))


def _template_for(rule: NotificationRule) -> dict:
    """The starter/preset copy for a rule, matched by offset. Falls back to a plain line so a rule
    a shop built by hand (no matching template) still sends something honest."""
    for t in (*STARTER_INVOICE_RULES, *B2B_NET30_RULES):
        if int(t["offset_days"]) == int(rule.offset_days or 0):
            return t
    return {"subject": "Invoice {Invoice Number}",
            "body": ("Hi {First Name}, invoice {Invoice Number} for {Balance} is outstanding. "
                     "View it here: {Invoice Link}")}


async def seed_invoice_reminder_rules(db: AsyncSession, org_id: str) -> int:
    """Idempotent, same shape as seed_default_rules: seed the 4 starter invoice rules for an org
    only when it has none yet. Re-running, or an org that already configured invoice reminders, is
    never touched. Caller commits. Returns the number of rules created."""
    existing = (await db.execute(select(func.count()).select_from(NotificationRule).where(
        NotificationRule.org_id == org_id, NotificationRule.module == "invoice"))).scalar() or 0
    if existing:
        return 0
    for spec in STARTER_INVOICE_RULES:
        db.add(NotificationRule(
            org_id=org_id, module="invoice", scope="client", event="invoice_due",
            anchor="invoice_due", channel="email", offset_days=spec["offset_days"],
            repeat_mode="once", max_sends=1, active=True))
    return len(STARTER_INVOICE_RULES)


async def _rule_tmpl(db: AsyncSession, org_id: str, rule: NotificationRule) -> dict:
    """The copy a rule sends: the owner's own wording when they edited it (rule.template_id points
    at a NotificationTemplate), otherwise the built-in starter/preset copy matched by offset."""
    if rule.template_id:
        t = (await db.execute(select(NotificationTemplate).where(
            NotificationTemplate.id == rule.template_id,
            NotificationTemplate.org_id == org_id))).scalar_one_or_none()
        if t and (t.body_template or "").strip():
            return {"subject": t.subject or "", "body": t.body_template or ""}
    return _template_for(rule)


async def _build_log(org_id: str, inv: Invoice, rule: NotificationRule, client: Optional[Client],
                     org: Optional[Organisation], order: Optional[Order],
                     sched: datetime, tmpl: Optional[dict] = None) -> NotificationLog:
    """Factored out so the claim+log path has one seam to fail in tests (the error-leaves-no-ledger
    case). Pure: builds the row, adds nothing."""
    subject, body = _render(org, inv, client, order, tmpl or _template_for(rule))
    recipient = (client.email if rule.channel == "email" else client.phone) if client else None
    return NotificationLog(
        org_id=org_id, scope="client", channel=rule.channel, trigger_event="invoice_due",
        rule_id=rule.id, invoice_id=inv.id, client_id=inv.client_id, recipient=recipient,
        subject=subject, body=body, send_at=sched, status="scheduled", is_html=False)


async def queue_invoice_reminders(db: AsyncSession, *, org_id: str,
                                  now: Optional[datetime] = None) -> int:
    """Queue due invoice-payment reminders for one shop. Idempotent: the unique ledger row claimed
    in the same transaction guarantees one send per (invoice, rule, period), even across two
    concurrent sweeps. Caller may also commit; this commits its own work like queue_reminders."""
    from backend.services import audit
    from backend.services.billing import org_has_feature
    if not await org_has_feature(db, org_id, "notification_rules"):   # Shop plan and up
        return 0
    now = now or now_utc()
    # Light up existing tenants without a migration backfill: an org with zero invoice rules gets
    # the 4 starters on its first sweep; one that already has them is untouched.
    await seed_invoice_reminder_rules(db, org_id)
    rules = (await db.execute(select(NotificationRule).where(
        NotificationRule.org_id == org_id, NotificationRule.module == "invoice",
        NotificationRule.event == "invoice_due", NotificationRule.active == True))).scalars().all()  # noqa: E712
    if not rules:
        await db.commit()
        return 0

    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    invoices = (await db.execute(select(Invoice).where(
        Invoice.org_id == org_id, Invoice.due_at.isnot(None),
        Invoice.status.in_(CANDIDATE_STATUSES))
        .options(selectinload(Invoice.client), selectinload(Invoice.order)))).scalars().all()

    queued = 0
    for rule in rules:
        eff_max = _effective_max(rule)
        tmpl = await _rule_tmpl(db, org_id, rule)
        for inv in invoices:
            if (inv.status or "") in VOID_STATUSES:
                continue
            if balance_due(inv) <= 0:
                continue
            sched = _occurrence(inv, rule, now)
            if sched is None:
                continue
            client, order = inv.client, inv.order
            if _suppressed(inv, rule, client, order, now):
                continue
            if eff_max is not None:
                sent_so_far = (await db.execute(select(func.count()).select_from(InvoiceReminderSend).where(
                    InvoiceReminderSend.invoice_id == inv.id,
                    InvoiceReminderSend.rule_id == rule.id))).scalar() or 0
                if sent_so_far >= eff_max:
                    continue
            period_key = sched.date().isoformat()
            try:
                async with db.begin_nested():
                    ledger = InvoiceReminderSend(org_id=org_id, invoice_id=inv.id, rule_id=rule.id,
                                                 period_key=period_key)
                    db.add(ledger)
                    await db.flush()   # the unique constraint fires here if another sweep claimed it
                    log = await _build_log(org_id, inv, rule, client, org, order, sched, tmpl)
                    db.add(log)
                    await db.flush()
                    ledger.notification_log_id = log.id
            except IntegrityError:
                continue   # already claimed this (invoice, rule, period): nothing to do
            except Exception:  # noqa: BLE001: a bad invoice must not stop the rest, and must leave no ledger ghost
                logger.exception("invoice reminder not queued (org=%s inv=%s rule=%s)", org_id, inv.id, rule.id)
                continue
            inv.last_reminder_sent_at = now
            inv.reminder_count_sent = (inv.reminder_count_sent or 0) + 1
            await audit.record(db, org_id=org_id, actor_id=None, action="invoice_reminder.queued",
                               entity_type="invoice_reminder", entity_id=inv.id,
                               diff={"rule_id": rule.id, "channel": rule.channel,
                                     "period_key": period_key, "offset_days": rule.offset_days})
            queued += 1
    await db.commit()
    return queued


async def cancel_invoice_reminders(db: AsyncSession, inv: Invoice, *, reason: str = "Invoice paid") -> int:
    """Skip every still-scheduled invoice reminder for this invoice. Called the moment an invoice is
    settled (paid or voided) from the shared payment choke points, so a reminder scheduled for
    tomorrow never fires after today's payment. Does not commit (shares the caller's transaction)."""
    logs = (await db.execute(select(NotificationLog).where(
        NotificationLog.invoice_id == inv.id, NotificationLog.trigger_event == "invoice_due",
        NotificationLog.status == "scheduled"))).scalars().all()
    for log in logs:
        log.status, log.error = "skipped", reason
    return len(logs)


async def on_invoice_settled(db: AsyncSession, inv: Invoice) -> None:
    """Cancel-on-pay hook. When an invoice is fully covered (balance <= 0) or voided, cancel its
    scheduled reminders. Wired into the central settle path so cash, finance and credit-note
    payments all cancel, not only the online-card path (the dominant path for these shops is cash)."""
    if balance_due(inv) <= 0 or (inv.status or "") in VOID_STATUSES:
        await cancel_invoice_reminders(db, inv)
