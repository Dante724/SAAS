"""Payment gateway seam (Phase 2A).

A PaymentIntent is created for an order/invoice and the customer is sent to a
hosted checkout. On success (Stripe webhook, or the simulated confirm endpoint)
the intent is reconciled into the existing cash system exactly like a manual
payment: a Transaction is posted to the target Account and a Payment row is
written against the invoice.

When STRIPE_SECRET_KEY is set the StripeGateway creates a real Checkout Session;
otherwise the SimulatedGateway returns a local confirm URL so the whole flow is
testable end-to-end without keys. Real charges go live the moment the key is set.
"""
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.models import Account, Invoice, Order, Payment, PaymentIntent
from backend.services.currency import format_money, group_amount, symbol_for
from backend.services.money import minor_units, q2
from backend.services.payment_guard import LivePaymentsRefused
from backend.services.dates import now_utc

log = logging.getLogger("tekly.payments")


# ── Gateways ─────────────────────────────────────────────────────────────────
class PaymentGateway:
    name = "base"

    def __init__(self, creds: Optional[dict] = None):
        # 144jn: per-shop credentials (Stripe/Square/SumUp keys of THIS org).
        self.creds = creds or {}

    def keys(self) -> dict:
        """The keys a call will actually send: the shop's, blanks filled from the operator env,
        always through the live-money guard (review S6)."""
        from backend.services import org_creds
        return org_creds.with_env_defaults(self.name, self.creds)

    async def create_checkout(self, *, intent: PaymentIntent, description: str) -> dict:
        raise NotImplementedError


class SimulatedGateway(PaymentGateway):
    name = "simulated"

    async def create_checkout(self, *, intent: PaymentIntent, description: str) -> dict:
        # No external call: hand back a local URL that the test/dev confirms.
        ref = f"sim_{intent.id[:12]}"
        return {"provider_ref": ref,
                "checkout_url": f"/api/payments/intents/{intent.id}/simulate-pay",
                "status": "pending"}


def _return_url(configured: str, intent: PaymentIntent) -> str:
    """Where a hosted checkout sends the customer back. A shop's or operator's own URL gets
    ?intent=…; by default it's the customer's pay page, which confirms with the provider."""
    if configured:
        return configured + ("&" if "?" in configured else "?") + "intent=" + intent.id
    return f"{settings.public_base}/pay/{intent.id}"


class StripeGateway(PaymentGateway):
    name = "stripe"

    async def create_checkout(self, *, intent: PaymentIntent, description: str) -> dict:
        # Stripe's SDK is sync; call its REST API directly via httpx to stay async
        # and avoid a hard dependency. Amounts are in the smallest currency unit.
        import httpx
        amount_minor = minor_units(intent.amount, intent.currency)
        c = self.keys()
        data = {
            "mode": "payment",
            "success_url": _return_url(c.get("success_url") or settings.STRIPE_SUCCESS_URL, intent),
            "cancel_url": _return_url(c.get("cancel_url") or settings.STRIPE_CANCEL_URL, intent),
            "client_reference_id": intent.id,
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": intent.currency,
            "line_items[0][price_data][unit_amount]": str(amount_minor),
            "line_items[0][price_data][product_data][name]": description[:120] or "Payment",
            "metadata[intent_id]": intent.id,
            "metadata[org_id]": intent.org_id,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.stripe.com/v1/checkout/sessions",
                data=data, auth=(c.get("secret_key") or "", ""))
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Stripe {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        return {"provider_ref": body.get("id"), "checkout_url": body.get("url"), "status": "pending"}


class SquareGateway(PaymentGateway):
    """Square Payment Links (quick pay). provider_ref stores the Square ORDER id
    so the payment webhook (which carries order_id) can find the intent."""
    name = "square"

    @staticmethod
    def base_url(env: str | None = None) -> str:
        env = env or settings.SQUARE_ENV
        return ("https://connect.squareup.com" if env == "production"
                else "https://connect.squareupsandbox.com")

    async def create_checkout(self, *, intent: PaymentIntent, description: str) -> dict:
        import httpx
        c = self.keys()
        amount_minor = minor_units(intent.amount, intent.currency)
        payload = {
            "idempotency_key": intent.id,
            "quick_pay": {
                "name": (description or "Payment")[:120],
                "price_money": {"amount": amount_minor, "currency": intent.currency.upper()},
                "location_id": c.get("location_id"),
            },
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.base_url(c.get('env'))}/v2/online-checkout/payment-links",
                json=payload,
                headers={"Authorization": f"Bearer {c.get('access_token')}",
                         "Square-Version": "2024-06-04"})
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Square {resp.status_code}: {resp.text[:200]}")
        link = resp.json().get("payment_link") or {}
        return {"provider_ref": link.get("order_id") or link.get("id"),
                "provider_link_id": link.get("id"),     # needed to delete the link later
                "checkout_url": link.get("url"), "status": "pending"}


class SumUpGateway(PaymentGateway):
    """SumUp hosted checkout. provider_ref stores the checkout id, which the
    refresh poll uses to confirm payment (SumUp has no signed webhook here)."""
    name = "sumup"

    async def create_checkout(self, *, intent: PaymentIntent, description: str) -> dict:
        import httpx
        c = self.keys()
        payload = {
            "checkout_reference": intent.id,
            "amount": q2(intent.amount),
            "currency": intent.currency.upper(),
            "merchant_code": c.get("merchant_code"),
            "description": (description or "Payment")[:120],
            "hosted_checkout": {"enabled": True},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post("https://api.sumup.com/v0.1/checkouts", json=payload,
                                     headers={"Authorization": f"Bearer {c.get('api_key')}"})
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"SumUp {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        url = (body.get("hosted_checkout_url")
               or (body.get("hosted_checkout") or {}).get("url"))
        return {"provider_ref": body.get("id"), "checkout_url": url, "status": "pending"}


PROVIDERS = ("stripe", "square", "sumup", "simulated")


_GW_CLASSES = {"stripe": StripeGateway, "square": SquareGateway,
               "sumup": SumUpGateway, "simulated": SimulatedGateway}


def _configured(provider: str, creds: dict) -> bool:
    if provider == "stripe":
        return bool(creds.get("secret_key"))
    if provider == "square":
        return bool(creds.get("access_token") and creds.get("location_id"))
    if provider == "sumup":
        return bool(creds.get("api_key") and creds.get("merchant_code"))
    return provider == "simulated"


async def _all_creds(db: AsyncSession, org_id: str) -> dict:
    """This shop's OWN creds for every keyed gateway — never the operator-wide env keys, or a shop
    without keys took its customers' money into the operator's Stripe/Square/SumUp account (B7).
    A provider whose live keys are refused here (F4) is left unconfigured, with the reason kept
    for resolve_gateway."""
    from backend.services import org_creds
    from backend.services.payment_guard import LivePaymentsRefused
    out = {}
    for p in ("stripe", "square", "sumup"):
        try:
            out[p] = await org_creds.effective(db, org_id, p, own_only=True)
        except LivePaymentsRefused as e:
            out[p] = {"_refused": str(e)}
    return out


def _refusal(creds: dict) -> Optional[str]:
    return next((c["_refused"] for c in creds.values() if c.get("_refused")), None)


async def available_gateways_org(db: AsyncSession, org_id: str) -> dict:
    creds = await _all_creds(db, org_id)
    return {"stripe": _configured("stripe", creds["stripe"]),
            "square": _configured("square", creds["square"]),
            "sumup": _configured("sumup", creds["sumup"]),
            "simulated": True}


async def resolve_gateway(db: AsyncSession, org_id: str, provider: str | None = None) -> PaymentGateway:
    """Pick THIS shop's gateway, built with THIS shop's own credentials."""
    creds = await _all_creds(db, org_id)
    if provider and provider != "auto":
        cls = _GW_CLASSES.get(provider)
        if not cls:
            raise RuntimeError(f"Unknown payment provider '{provider}'")
        if (creds.get(provider) or {}).get("_refused"):
            raise RuntimeError(creds[provider]["_refused"])   # F4: live keys outside production
        if provider != "simulated" and not _configured(provider, creds.get(provider, {})):
            raise RuntimeError(f"Payment provider '{provider}' is not configured for this shop")
        if provider == "simulated" and settings.is_deployed:
            raise RuntimeError("The simulated payment provider is for testing only. "
                               "Connect Stripe, Square or SumUp in Settings › Payments.")
        return cls(creds.get(provider, {}))
    for name in ("stripe", "square", "sumup"):
        if _configured(name, creds[name]):
            return _GW_CLASSES[name](creds[name])
    if _refusal(creds):
        raise RuntimeError(_refusal(creds))   # F4: never fall back to a fake checkout silently
    if settings.is_deployed:
        # A real deploy never hands customers a simulated checkout: it 403s and can't be paid.
        raise RuntimeError("No payment provider is set up for this shop. "
                           "Connect Stripe, Square or SumUp in Settings › Payments.")
    return SimulatedGateway()


async def gateway_name_org(db: AsyncSession, org_id: str, provider: str | None = None) -> str:
    try:
        return (await resolve_gateway(db, org_id, provider)).name
    except RuntimeError:
        return "unconfigured"


async def org_provider(db: AsyncSession, org_id: str) -> str:
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    return (org.payment_provider if org else None) or "auto"


# ── Intent creation ──────────────────────────────────────────────────────────
async def create_intent(db: AsyncSession, *, org_id: str, order_id: Optional[str],
                        amount: float, account_id: Optional[str],
                        currency: Optional[str] = None,
                        invoice_id: Optional[str] = None) -> PaymentIntent:
    # Stored money is always in the org's base currency, so that's what a checkout must charge.
    # Hard-coding "usd" turned an INR 5,000 balance into a $5,000 checkout.
    from backend.models import Organisation
    org = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    base_code = ((org.currency_code if org else None) or "usd").lower()
    currency = (currency or base_code).lower()
    if (order_id or invoice_id) and currency != base_code:
        # The order (and its invoice) is priced in the base currency: charging the same number
        # in another currency would take the wrong amount.
        from fastapi import HTTPException
        raise HTTPException(422, f"Payment links for a job or invoice are in {base_code.upper()}, "
                                 "the shop's own currency.")
    # A stand-alone invoice (a membership period) can be paid by link too; mark_succeeded already
    # posts to intent.invoice_id when there's no order.
    description = "Teckli payment"
    if invoice_id:
        inv = (await db.execute(select(Invoice).where(
            Invoice.id == invoice_id, Invoice.org_id == org_id))).scalar_one_or_none()
        if not inv:
            from fastapi import HTTPException
            raise HTTPException(404, "Invoice not found")
        description = f"Invoice {inv.invoice_number}"
    if order_id:
        o = (await db.execute(select(Order).where(
            Order.id == order_id, Order.org_id == org_id))).scalar_one_or_none()
        if not o:
            from fastapi import HTTPException
            raise HTTPException(404, "Order not found")
        from backend.services.order_money import refuse_archived
        refuse_archived(o)
        description = f"Order {o.order_number}"
        from backend.services.order_money import primary_invoice
        inv = await primary_invoice(db, order_id)
        invoice_id = inv.id if inv else None
    gw = await resolve_gateway(db, org_id, await org_provider(db, org_id))
    intent = PaymentIntent(
        org_id=org_id, order_id=order_id, invoice_id=invoice_id, account_id=account_id,
        provider=gw.name, amount=q2(amount), currency=currency, status="created")
    db.add(intent)
    await db.flush()
    import httpx
    try:
        res = await gw.create_checkout(intent=intent, description=description)
    except httpx.HTTPError as e:
        # A timeout or dropped connection used to escape as a 500; the caller turns this into a 502.
        log.warning("checkout with %s failed: %s", gw.name, type(e).__name__)
        raise RuntimeError(f"Couldn't reach {gw.name.title()} right now. Try again in a minute.") from e
    except LivePaymentsRefused as e:   # F4: an env default filled in a live key or production env
        raise RuntimeError(str(e)) from e
    intent.provider_ref = res["provider_ref"]
    intent.provider_link_id = res.get("provider_link_id")
    intent.checkout_url = res["checkout_url"]
    intent.status = res["status"]
    await db.commit()
    await db.refresh(intent)
    return intent


ONLINE_ACCOUNT_NAME = "Online payments"


async def online_account(db: AsyncSession, org_id: str) -> Account:
    """Where card money taken online lands when the link names no account. Audit FIN-15: this was
    "the first active account", often the cash till, whose balance then held card money that was
    never in the drawer. Now: a card or cashless account (company-wide first); with none, an
    "Online payments" card account is made for it, never a cash till."""
    from sqlalchemy import case
    acc = (await db.execute(select(Account).where(
        Account.org_id == org_id, Account.active == True,  # noqa: E712
        Account.payment_option.in_(("card", "cashless")))
        .order_by(case((Account.name == ONLINE_ACCOUNT_NAME, 0), else_=1),
                  case((Account.payment_option == "card", 0), else_=1),
                  Account.is_company.desc(), Account.created_at, Account.id))).scalars().first()
    if acc is None:
        acc = Account(org_id=org_id, name=ONLINE_ACCOUNT_NAME, icon="card", payment_option="card",
                      is_company=True)
        db.add(acc)
        await db.flush()
    return acc


# ── Reconciliation (shared by Stripe webhook + simulated confirm) ────────────
def _paid_money(intent: PaymentIntent) -> str:
    """`$12`, `₹1,250.50`: the intent's own currency, no .00 on whole amounts."""
    code = (intent.currency or "").upper()
    return format_money(intent.amount, symbol_for(code, code), code)


async def mark_succeeded(db: AsyncSession, intent: PaymentIntent) -> PaymentIntent:
    """Idempotently reconcile a succeeded intent into the cash system. The customer already paid,
    into the link's account or the online account: no cashier picked it, so a restricted staff
    request that happens to settle it isn't refused (re-review money N4)."""
    from backend.routers.cash import system_posting
    with system_posting(db):
        return await _mark_succeeded(db, intent)


async def _mark_succeeded(db: AsyncSession, intent: PaymentIntent) -> PaymentIntent:
    if intent.status == "succeeded" and intent.payment_id:
        return intent  # already reconciled
    # Claim the intent atomically before posting anything: the Stripe webhook, Square webhook and
    # the public /refresh can all land concurrently, and a plain status check let two of them both
    # post a Transaction + Payment (double amount_paid). The conditional UPDATE row-locks on
    # Postgres, so the loser re-evaluates "payment_id IS NULL" after the winner commits.
    was_canceled = intent.status == "canceled"
    from sqlalchemy import update as _upd
    claimed = await db.execute(_upd(PaymentIntent)
        .where(PaymentIntent.id == intent.id, PaymentIntent.payment_id.is_(None),
               PaymentIntent.status != "processing")
        .values(status="processing").execution_options(synchronize_session=False))
    if claimed.rowcount == 0:
        await db.refresh(intent)
        return intent

    account = None
    if intent.account_id:
        account = (await db.execute(select(Account).where(
            Account.id == intent.account_id, Account.org_id == intent.org_id))).scalar_one_or_none()
    if not account:
        account = await online_account(db, intent.org_id)

    # Order -> Invoice -> Client, taken before the cashbox posting below (M22): a link settling
    # on a job held the till and the job, then wrote the shared invoice that Record payment was
    # holding while it waited for the same till. FOR UPDATE is a no-op on SQLite.
    from backend.services.invoice_money import lock_invoices_of, lock_order
    inv = None
    order = (await db.execute(select(Order).where(Order.id == intent.order_id))).scalar_one_or_none() \
        if intent.order_id else None
    if order is not None:
        await lock_order(db, order.id)
        await db.refresh(order)     # its customer may have been added while this waited for the lock
    if intent.invoice_id:
        inv = (await db.execute(select(Invoice).where(Invoice.id == intent.invoice_id)
                                .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    elif order is not None:
        await lock_invoices_of(db, order.id)

    # post income to the cashbox (reuse the canonical transaction poster)
    if account:
        from backend.models import CashFlowItem
        from backend.routers.cash import post_transaction
        sales = (await db.execute(select(CashFlowItem).where(
            CashFlowItem.org_id == intent.org_id, CashFlowItem.name == "Sales"))).scalar_one_or_none()
        # The provider has already captured this money, so it is never refused here. A till held
        # in another currency is a setup mistake that staff paths now reject; flag it loudly.
        from backend.routers.cash import _org_base_code
        base = await _org_base_code(db, intent.org_id)
        if account.currency_code and account.currency_code.upper() != base.upper():
            log.warning("online payment %s posted to %s account %s (org base %s) — check the till",
                        intent.id, account.currency_code, account.id, base)
        await post_transaction(db, intent.org_id, account.id, "invoice_payment", abs(intent.amount),
                               cash_flow_item_id=sales.id if sales else None,
                               comment=f"Online payment ({intent.provider})",
                               # a link for an invoice with no job names the invoice, so the cash
                               # leg can be traced to the payment sent to QuickBooks (P2-07)
                               ref_type="order" if intent.order_id or not intent.invoice_id else "invoice",
                               ref_id=intent.order_id or intent.invoice_id, native_amount=True)

    # Where the money lands (services/invoice_money): a link for an invoice pays that invoice up to
    # its balance (split across the jobs it bills); a link for a job goes to the job's invoices by
    # their balances. The provider already captured it, so anything over is held on the job (or
    # on the invoice when there's no job) rather than refused.
    from backend.services import invoice_money as im
    from backend.services.invoicing import balance_due as invoice_balance
    # The intent knows its shop: a link paid with no job, invoice or cash box still belongs to it (DB-01).
    fields = dict(org_id=intent.org_id, method="online", account_id=account.id if account else None,
                  reference=f"{intent.provider}:{intent.provider_ref}")
    amount = q2(intent.amount)
    billed: list = []
    if inv:
        take = q2(min(amount, invoice_balance(inv)))
        pays = await im.apply_payment_to_invoice(db, inv, take, **fields) if take > 0 else []
        billed = list(pays)     # paid against the invoice; anything over (below) is client credit
        if amount > take:
            held_on = order.id if order else inv.order_id
            rest = Payment(invoice_id=None if held_on else inv.id, order_id=held_on, client_id=inv.client_id,
                           kind="payment", amount=q2(amount - take), **fields)
            db.add(rest)
            if not held_on:     # no job to hold it on: it's an overpayment on the invoice itself
                from backend.services.money import add_to_column
                await add_to_column(db, inv, "amount_paid", float(rest.amount))
            pays.append(rest)
            im.one_payment(*pays)
    elif order:
        pays = await im.apply_order_payment(db, order, amount, **fields)
    else:
        pays = [Payment(kind="payment", amount=amount, **fields)]
        db.add(pays[0])
    await db.flush()
    pay = pays[0]
    if not inv and pay.invoice_id:
        inv = (await db.execute(select(Invoice).where(Invoice.id == pay.invoice_id))).scalar_one()
        intent.invoice_id = inv.id
    intent.payment_id = pay.id
    intent.status = "succeeded"
    intent.updated_at = now_utc()
    # The client paid online: reflect it on their balance like every in-store payment path does
    # (it was never posted, so the client kept showing the full amount owed).
    _client_id = (inv.client_id if inv else None) or (order.client_id if order else None)
    if _client_id:
        from backend.services.ledger import post_contact_ledger
        await post_contact_ledger(db, intent.org_id, _client_id, "income", -abs(intent.amount),
                                  note=f"Online payment ({intent.provider})", ref_type="payment",
                                  ref_id=pay.id)
        if billed:     # the invoice's own lines are billed as they are paid (B3 recheck)
            from backend.services.ledger import charge_jobless_invoice_money
            await charge_jobless_invoice_money(db, intent.org_id, inv, billed)
    job_ids = list(dict.fromkeys(p.order_id for p in pays if p.order_id))
    from backend.services.order_money import cancel_open_pay_links
    for _ord in (await db.execute(select(Order).where(Order.id.in_(job_ids)))).scalars().all() if job_ids else []:
        await db.flush()
        await cancel_open_pay_links(db, _ord)

    # The provider took money on a link we had already revoked (the customer paid an old link,
    # possibly on top of a newer one). It's recorded, since it was captured, but staff must look.
    if was_canceled and intent.order_id:
        log.warning("payment %s captured on revoked pay link %s", pay.id, intent.id)
        try:
            from backend.routers.feed import log_system_event
            await log_system_event(db, intent.org_id, "order", intent.order_id,
                                   f"Paid on a cancelled payment link ({intent.provider}, {group_amount(intent.amount)}). "
                                   "Check for a double payment and refund if needed.")
        except Exception:
            log.exception("could not flag payment %s on revoked link", pay.id)

    # Build 144w: workflow automations for payment_received (best-effort).
    if intent.order_id:
        try:
            from backend.services import automation as _auto
            _o = (await db.execute(select(Order).where(Order.id == intent.order_id))).scalar_one_or_none()
            if _o:
                await _auto.run(db, intent.org_id, "payment_received", order=_o)
        except Exception:
            pass

    # Build 144z: reflect the money in QuickBooks (no-op unless QBO is connected).
    # Push in dependency order so the invoice's customer and the invoice exist first.
    try:
        from backend.services import qbo as _qbo
        await _qbo.autosync(db, intent.org_id, [
            ("contact", inv.client_id if inv else None),
            ("invoice", inv.id if inv else None),
            ("payment", pay.id)])
    except Exception:
        pass

    # Loyalty: earn points for the paying client (program on when earn_rate > 0)
    try:
        from backend.models import Client, LoyaltyLedger, Organisation
        org = (await db.execute(select(Organisation).where(Organisation.id == intent.org_id))).scalar_one_or_none()
        client_id = inv.client_id if inv else None
        if org and org.loyalty_earn_rate > 0 and client_id:
            pts = q2(intent.amount * org.loyalty_earn_rate)
            db.add(LoyaltyLedger(org_id=intent.org_id, client_id=client_id, points=pts,
                                 ref_type="payment", ref_id=pay.id,
                                 note=f"Earned on payment ({intent.provider})"))
            # auto-tier from lifetime earned points
            earned = await lifetime_earned_points(db, intent.org_id, client_id)
            cl = (await db.execute(select(Client).where(Client.id == client_id))).scalar_one_or_none()
            if cl:
                lifetime = float(earned) + pts
                cl.loyalty_tier = "gold" if lifetime >= 2000 else ("silver" if lifetime >= 500 else "standard")
    except Exception:
        pass

    # fire a webhook so external systems hear about the payment
    try:
        from backend.services.webhooks import emit_event
        await emit_event(db, intent.org_id, "payment.recorded", {
            "intent_id": intent.id, "order_id": intent.order_id, "amount": intent.amount,
            "provider": intent.provider, "payment_id": pay.id})
    except Exception:
        pass

    # notify the assigned technician that payment landed
    try:
        if intent.order_id:
            o = (await db.execute(select(Order).where(Order.id == intent.order_id))).scalar_one_or_none()
            if o and o.assigned_to_id:
                from backend.services.push import notify
                await notify(db, org_id=intent.org_id, employee_id=o.assigned_to_id,
                             kind="payment.received", title=f"Payment received · {o.order_number}",
                             body=f"{_paid_money(intent)} paid",
                             deep_link=f"/tech#/order/{o.id}", commit=False)
    except Exception:
        pass

    from backend.services.notification_rules import queue_payment_received
    from backend.services.push import dispatch_deferred
    _pushes: list = []
    await queue_payment_received(db, intent.org_id, job_ids, push_later=_pushes)   # WO-08: saved with it
    await db.commit()
    await db.refresh(intent)
    await dispatch_deferred(db, _pushes)
    return intent


# ── Provider status refresh (poll; used where no signed webhook exists) ─────
async def refresh_intent(db: AsyncSession, intent: PaymentIntent) -> PaymentIntent:
    """Poll the provider for the intent's status; reconcile on paid. The public pay page calls
    this, so a provider that's down leaves the status as it was instead of a 500."""
    import httpx
    try:
        return await _refresh_intent(db, intent)
    except httpx.HTTPError as e:
        log.warning("status poll for intent %s failed: %s", intent.id, type(e).__name__)
        return intent


async def _refresh_intent(db: AsyncSession, intent: PaymentIntent) -> PaymentIntent:
    if intent.status == "succeeded":
        return intent
    from backend.services import org_creds
    from backend.services.payment_guard import LivePaymentsRefused
    try:
        return await _poll_provider(db, intent, org_creds)
    except LivePaymentsRefused:
        return intent   # F4: live keys on a non-production server; nothing to poll


async def _poll_provider(db: AsyncSession, intent: PaymentIntent, org_creds) -> PaymentIntent:
    if intent.provider == "sumup" and intent.provider_ref:
        c = await org_creds.effective(db, intent.org_id, "sumup", own_only=True)
        if c.get("api_key"):
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"https://api.sumup.com/v0.1/checkouts/{intent.provider_ref}",
                                     headers={"Authorization": f"Bearer {c['api_key']}"})
            if r.status_code == 200 and (r.json().get("status") or "").upper() == "PAID":
                return await mark_succeeded(db, intent)
    if intent.provider == "square" and intent.provider_ref:
        c = await org_creds.effective(db, intent.org_id, "square", own_only=True)
        if c.get("access_token"):
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"{SquareGateway.base_url(c.get('env'))}/v2/orders/{intent.provider_ref}",
                                     headers={"Authorization": f"Bearer {c['access_token']}",
                                              "Square-Version": "2024-06-04"})
            if r.status_code == 200 and (r.json().get("order") or {}).get("state") == "COMPLETED":
                return await mark_succeeded(db, intent)
    if intent.provider == "stripe" and intent.provider_ref:
        # B7: a shop that hasn't added the webhook in Stripe still sees its links flip to paid when
        # the customer lands back on the pay page. Same checks as the webhook: amount and currency.
        c = await org_creds.effective(db, intent.org_id, "stripe", own_only=True)
        if c.get("secret_key"):
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"https://api.stripe.com/v1/checkout/sessions/{intent.provider_ref}",
                                     auth=(c["secret_key"], ""))
            body = r.json() if r.status_code == 200 else {}
            if body.get("payment_status") == "paid":
                if body.get("amount_total") is not None and \
                        int(body["amount_total"]) != minor_units(intent.amount, intent.currency):
                    log.warning("Stripe session amount mismatch for intent %s", intent.id)
                    return intent
                if (body.get("currency") or intent.currency or "").lower() != (intent.currency or "").lower():
                    log.warning("Stripe session currency mismatch for intent %s", intent.id)
                    return intent
                return await mark_succeeded(db, intent)
    return intent


async def lifetime_earned_points(db, org_id: str, client_id: str) -> float:
    """Points a client has earned, for the tier. Points given back when a redemption line is
    removed (ref_type "order", positive) were earned once already, so they don't count again
    (re-review money N8)."""
    from sqlalchemy import func as _f
    from sqlalchemy import or_
    from backend.models import LoyaltyLedger
    earned = (await db.execute(select(_f.coalesce(_f.sum(LoyaltyLedger.points), 0.0)).where(
        LoyaltyLedger.org_id == org_id, LoyaltyLedger.client_id == client_id, LoyaltyLedger.points > 0,
        or_(LoyaltyLedger.ref_type.is_(None), LoyaltyLedger.ref_type != "order")))).scalar_one()
    return float(earned or 0)
