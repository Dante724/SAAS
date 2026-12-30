// The Billing tab of an open job: what is still to pay, the money that came in and went back, the
// job's invoices, and asking for a deposit. Everything works without online payments.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import AccountPicker, { accountsFor, pickDefaultAccount, type PayAccount, type PaymentOption } from "../../components/AccountPicker";
import AutoPrintPicker from "../../components/AutoPrintPicker";
import { Badge } from "../../components/Card";
import CardPaymentsList from "../../components/CardPaymentsList";
import ControlButton from "../../components/ControlButton";
import Dialog from "../../components/Dialog";
import ReaderCharge from "../../components/ReaderCharge";
import SendMenu, { type SendWay } from "../../components/SendMenu";
import { M } from "../../components/Shell";
import TeklySelect from "../../components/TeklySelect";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { useCurrencies } from "../../hooks/useCurrencies";
import { useCardReaders } from "../../lib/cardReaders";
import type { Flash } from "../../lib/delivery";
import { approvalNeeded, managerApprovalDialog } from "../../lib/dialog";
import { humanize } from "../../lib/humanize";
import { saveFailed } from "../../lib/notice";
import { selectOnFocus } from "../../lib/numberField";
import { fmtAt, useShopTz } from "../../lib/shopTime";
import { sendInvoice } from "../invoices/billing";
import { CheckoutOffer } from "../memberships/WOPlan";
import { BillSection, INPUT, LABEL } from "./jobSheet";
import { isStaleOrder, patchOrderHeader } from "./orderVersion";
import { currencySymbol, money, symbolGap } from "./types";

// Payment-link status, in words, for the row under the buttons.
const LINK_STATUS: Record<string, string> = {
  created: "ready", active: "ready", open: "ready", pending: "waiting for the customer", requires_payment_method: "waiting for the customer",
  processing: "processing", paid: "paid", succeeded: "paid", expired: "expired", revoked: "revoked", canceled: "cancelled", cancelled: "cancelled",
};
const linkStatusLabel = (st?: string) => (st ? LINK_STATUS[st] || humanize(st).toLowerCase() : "ready");
const PAY_KIND: Record<string, string> = { payment: "Payment", pay: "Payment", prepayment: "Prepayment", prepay: "Prepayment", deposit: "Prepayment", refund: "Payout" };
const PAY_METHOD: Record<string, string> = { cash: "Cash", cashless: "Cashless / UPI", upi: "UPI", card: "Card", bank: "Bank transfer", bank_transfer: "Bank transfer", transfer: "Bank transfer", gift_card: "Gift card", giftcard: "Gift card", loyalty: "Loyalty points", coupon: "Coupon", online: "Online", link: "Payment link" };
const METHODS: [PaymentOption, string][] = [["cash", "Cash"], ["cashless", "Cashless / UPI"], ["card", "Card"]];
const REFUND_RIGHT: Record<PaymentOption, string> = { cash: "can_refund_cash", cashless: "can_refund_cashless", card: "can_refund_card_payments" };

type PaymentRow = { id: string; kind?: string; method?: string | null; amount?: number; account?: string | null; by?: string | null; comment?: string | null; paid_at?: string | null };
type InvoiceRow = { id: string; invoice_number?: string; total?: number; status?: string };
type Money = { invoices: InvoiceRow[]; payments: PaymentRow[]; whole?: string | null; billed_lines?: Record<string, string> };
type PayCtx = { order_total: number; already_paid: number; prepaid: number; remaining: number; location_id?: string | null; accounts_by_method: Record<string, PayAccount[]>;
  payout_max?: number; payout_keeps_total?: number };
type JobLine = { id: string; description?: string; qty?: number; total?: number; kind?: string };
type Kind = "pay" | "prepay" | "payout";

// Every account from the payment context in one list, each tagged with the method it sits under.
const ctxAccounts = (c: PayCtx | null): PayAccount[] =>
  c ? Object.entries(c.accounts_by_method || {}).flatMap(([k, list]) => (list || []).map((a) => ({ ...a, payment_option: a.payment_option || k }))) : [];
const NO_MONEY: Money = { invoices: [], payments: [] };
const TOUCH = "max-sm:h-11";
const TEXT_LINK = "hit44 rounded text-sm font-medium";

/** "Cash, Front desk till, Priya Patel, Dec 28, 9:12 AM", after the reason or comment when there is one. */
function PaymentNote({ p }: { p: PaymentRow }) {
  const tz = useShopTz();   // the shop's clock, as in the Activity beside it
  const how = p.method ? PAY_METHOD[p.method] || humanize(p.method) : "";
  const account = p.account && p.account.toLowerCase() !== how.toLowerCase() ? p.account : "";
  const said = p.comment?.trim().replace(/[.\s]+$/, "");
  const [from, when] = [[how, account].filter(Boolean).join(", "), fmtAt(p.paid_at, tz)];
  return (
    <p className="mt-0.5 break-words text-label text-ink-tertiary">
      {said && `${said}. `}{from}{p.by && <span className="max-sm:hidden">{from && ", "}{p.by}</span>}{when && `${from || p.by ? ", " : ""}${when}`}
    </p>
  );
}

export default function BillingTab({ orderId, customer, lines = [], total, paid: paidSaved, writtenOff = 0, nothingDone = false, deposit, currencyCode, fxRate, currencySymbol: docSymbol, onCurrencyChange, onFlash, onChanged, askPay, onAsked, takesAdvance = false, isEstimate = false }: {
  orderId: string; customer?: string | null; lines?: JobLine[]; total?: number;
  /** Paid so far as the job says it: shown until the list has loaded, or when this role can't see the list. */ paid?: number | null;
  writtenOff?: number; nothingDone?: boolean; deposit?: number; currencyCode?: string; fxRate?: number; currencySymbol?: string;
  onCurrencyChange?: (code: string, rate: number, symbol: string) => void; onFlash: Flash; onChanged?: () => void;
  /** The job just moved to an "Ask for payment" status: open Take payment if money is owed. */ askPay?: boolean; onAsked?: () => void;
  /** An open work order (not an estimate) can take money before its work is priced. */ takesAdvance?: boolean; isEstimate?: boolean;
}) {
  const { base, opts: curOpts, multi: multiCurrency } = useCurrencies();
  const { can } = useMe();
  const changeCurrency = async (code: string) => {
    try {
      const r = await patchOrderHeader<any>(orderId, `/orders/${orderId}/currency`, { currency_code: code || (base?.code ?? "") });
      onCurrencyChange?.(r.currency_code, r.fx_rate, r.symbol);
      onFlash(`Document currency: ${r.currency_code}`);
    } catch (e: any) { onFlash(e.message || "That didn't go through. Try again."); if (isStaleOrder(e)) onChanged?.(); }
  };
  // fxRate is display-per-base (order snapshot); converted display = base amount × fxRate.
  const isForeign = !!(currencyCode && base && currencyCode !== base.code && fxRate);
  const conv = (amt: number) => (isForeign && fxRate ? amt * fxRate : amt);
  const [data, setData] = useState<Money | null>(null);
  const [failed, setFailed] = useState(false);
  // Money rights, as the server checks them: a deposit asks for money and a gift card pays (Take
  // payments; discount rights still cover the gift card); points and coupons are discounts.
  const seeInvoices = can("can_view_invoices");
  const mayPay = can("can_take_payments"), mayDiscount = can("can_discount_no_approval");
  const mayGift = mayPay || mayDiscount;
  const payoutMethods = can("can_create_returns") && (can("can_make_client_payments") || can("can_view_finance"))
    ? METHODS.filter(([k]) => can(REFUND_RIGHT[k])) : [];

  const load = () => {
    if (!seeInvoices) { setData(NO_MONEY); return Promise.resolve(); }
    return api.get<Money>(`/cash/orders/${orderId}/invoices`)
      .then((r) => { setFailed(false); setData({ ...r, invoices: r?.invoices || [], payments: r?.payments || [] }); })
      .catch(() => setFailed(true));
  };
  useEffect(() => { setData(null); void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [orderId, seeInvoices]);
  const saved = () => { void load(); onChanged?.(); };

  const [sendingInv, setSendingInv] = useState<string | null>(null);
  async function sendInv(id: string, way?: SendWay) {
    setSendingInv(id);
    try { const r = await sendInvoice(id, way); onFlash(r.text, r.tone); saved(); } catch (e: any) { onFlash(e.message || "Couldn't send the invoice", "warn"); }
    finally { setSendingInv(null); }
  }

  // Points, a coupon or a gift card against this job.
  const [rwPts, setRwPts] = useState(""); const [rwCoupon, setRwCoupon] = useState(""); const [rwGift, setRwGift] = useState(""); const [rwBusy, setRwBusy] = useState(false);
  async function redeem(kind: "loyalty" | "coupon" | "gift") {
    setRwBusy(true);
    try {
      if (kind === "loyalty") { await api.post(`/orders/${orderId}/redeem-loyalty`, { points: Number(rwPts) }); setRwPts(""); onFlash("Points used"); }
      else if (kind === "coupon") { await api.post(`/orders/${orderId}/apply-coupon`, { code: rwCoupon.trim() }); setRwCoupon(""); onFlash("Coupon used"); }
      else { await api.post(`/orders/${orderId}/redeem-giftcard`, { code: rwGift.trim() }); setRwGift(""); onFlash("Gift card used"); }
      saved();
    } catch (e: any) { onFlash(e.message || "That didn't go through. Try again."); } finally { setRwBusy(false); }
  }

  // Deposit request: PATCH /orders/{id}/deposit (an amount, or a share of the total). The customer
  // pays it through the payment link or portal; this only records what to ask for.
  const [dep, setDep] = useState(deposit || 0);
  useEffect(() => { setDep(deposit || 0); }, [deposit]);
  const [depInput, setDepInput] = useState("");
  const [depBusy, setDepBusy] = useState(false);
  async function requestDeposit(body: { percent?: number; amount?: number }) {
    setDepBusy(true);
    try { const r = await patchOrderHeader<{ deposit_amount: number }>(orderId, `/orders/${orderId}/deposit`, body); setDep(r.deposit_amount); setDepInput(""); onFlash(r.deposit_amount > 0 ? `Deposit set: ${money(r.deposit_amount)}` : "Deposit cleared"); }
    catch (e: any) { onFlash(e.message || "Could not set deposit"); if (isStaleOrder(e)) onChanged?.(); } finally { setDepBusy(false); }
  }

  const [link, setLink] = useState<null | { intent_id: string; url: string; status?: string }>(null);
  const createLink = async (regen = false) => {
    try {
      const r = await api.post<any>(`/orders/${orderId}/payment-link${regen ? "?regenerate=true" : ""}`);
      setLink({ intent_id: r.intent_id, url: r.url, status: r.status });
      onFlash(regen ? "New link made. The old one no longer works." : "Payment link ready");
    } catch (e: any) { onFlash(`Cannot create link: ${e.message}`); }
  };
  const copyLink = () => { if (link) { navigator.clipboard?.writeText(link.url).then(() => onFlash("Link copied")).catch(saveFailed("copy the link")); } };
  const revokeLink = async () => {
    if (!link) return;
    try { await api.post(`/payments/intents/${link.intent_id}/revoke`, {}); setLink(null); onFlash("Link revoked"); }
    catch (e: any) { onFlash(e.message || "That didn't go through. Try again."); }
  };

  const [win, setWin] = useState<{ kind: Kind; ctx: PayCtx } | null>(null);
  const [invoicing, setInvoicing] = useState(false);
  const openPay = async (kind: Kind, onlyIfOwed = false) => {
    try {
      const ctx = await api.get<PayCtx>(`/cash/orders/${orderId}/payment-context`);
      if (onlyIfOwed && !(Number(ctx.remaining) > 0.005)) return;   // paid up: nothing to ask for
      setWin({ kind, ctx });
    } catch (e: any) { onFlash(`Cannot open payment: ${e.message}`); }
  };
  // Asked once per status change; Cancel or the close button leaves it unpaid.
  useEffect(() => { if (askPay) { onAsked?.(); if (mayPay) void openPay("pay", true); } /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [askPay]);

  // Net of money back, like the server's balance (services/order_money), so a refunded job isn't "Paid in full".
  const paid = data && seeInvoices ? data.payments.reduce((s, p) => s + (p.kind === "refund" ? -Math.abs(p.amount || 0) : (p.amount || 0)), 0) : paidSaved || 0;
  // A dropped job's unpaid part was written off (orders.written_off), so it isn't owed any more.
  const t = total ?? 0; const due = Math.max(t - paid - (writtenOff || 0), 0);
  const settled = t > 0 && due <= 0;   // fully paid: no payment or deposit actions to offer
  const state = t <= 0 ? "empty" : !settled ? "due" : writtenOff > 0 ? "written_off" : "paid";
  const pct = (n: number) => (t > 0 ? Math.min(100, Math.max(0, (n / t) * 100)) : 0);
  // The server says how much can go back: money a gift card paid, or credit already spent, can't.
  const [mostBack, setMostBack] = useState(0);
  const asksBack = !!data && payoutMethods.length > 0 && paid > 0.004;
  useEffect(() => {
    if (!asksBack) { setMostBack(0); return; }
    let live = true;
    api.get<PayCtx>(`/cash/orders/${orderId}/payment-context`).then((r) => { if (live) setMostBack(Number(r?.payout_max) || 0); }).catch(() => { if (live) setMostBack(0); });
    return () => { live = false; };
  }, [orderId, asksBack, data, total]);
  const canPayOut = asksBack && mostBack > 0.004;
  const first = customer?.trim().split(/\s+/)[0] || "The customer";
  const beside = state === "due" ? `${money(paid)} of ${money(t)} paid${writtenOff > 0 && !nothingDone ? `, ${money(writtenOff)} written off` : ""}`
    : state === "empty" ? (paid > 0 ? `${money(paid)} paid in advance` : "Nothing to pay yet")
    : state === "written_off" ? (nothingDone ? "Nothing was done, so nothing is owed" : `${money(writtenOff)} written off`) : "";
  const canLink = state === "due" && can("can_create_payment_links") && !link;
  const advance = state === "empty" && takesAdvance && mayPay;

  const billed = data?.billed_lines || {};
  const openLines = lines.filter((l) => l.kind !== "refund" && !billed[l.id]);
  const canInvoice = !isEstimate && can("can_create_invoices") && !data?.whole && openLines.length > 0;

  return (
    <div className="pb-2">
      <section aria-label="Balance">
        <div className="text-label text-ink-tertiary">{state === "paid" ? "Paid in full" : "Still to pay"}</div>
        <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-4">
          <span className="text-lg font-semibold tabular-nums text-ink-primary">{money(state === "paid" ? t : due)}</span>
          {beside && <span className="text-label tabular-nums text-ink-secondary">{beside}</span>}
        </div>
        {state !== "paid" && (
          <div className="mt-2.5 flex h-[3px] overflow-hidden rounded-full bg-slate-200" role="img" aria-label={state === "due" ? `${money(paid)} of ${money(t)} paid` : beside}>
            <div className="h-full bg-emerald-600" style={{ width: `${pct(paid)}%` }} />
            {writtenOff > 0 && <div className="h-full bg-slate-300" style={{ width: `${pct(writtenOff)}%` }} />}
          </div>
        )}
        {isForeign && (
          <p className="mt-2 text-label tabular-nums text-ink-secondary">≈ {money(conv(due), docSymbol)} {currencyCode} <span className="text-ink-tertiary">(1 {currencyCode} = {fxRate && (1 / fxRate).toFixed(4)} {base?.code})</span></p>
        )}
        {multiCurrency && (
          <div className="mt-4 max-w-[220px]">
            <label htmlFor={`wo-currency-${orderId}`} className={LABEL}>Currency</label>
            <TeklySelect id={`wo-currency-${orderId}`} value={currencyCode || base?.code || ""} onChange={(e) => changeCurrency(e.target.value)} className={INPUT}>
              {curOpts.map(([c, l]) => <option key={c} value={c}>{l}</option>)}
            </TeklySelect>
          </div>
        )}
        <div className="mt-5 grid grid-cols-2 gap-2.5 empty:hidden sm:flex sm:flex-wrap">
          {state === "due" && mayPay && <ControlButton variant="main" className={TOUCH} icon={<M n="credit_card" c="text-base" />} onClick={() => openPay("pay")}>Take payment</ControlButton>}
          {((state === "due" && mayPay && !isEstimate) || advance) && <ControlButton variant={advance ? "main" : "plain"} className={TOUCH} icon={<M n="savings" c={`text-base ${advance ? "" : "text-ink-tertiary"}`} />} onClick={() => openPay("prepay")}>Prepayment</ControlButton>}
          {canPayOut && <ControlButton className={TOUCH} icon={<M n="undo" c="text-base text-ink-tertiary" />} onClick={() => openPay("payout")}>Payout</ControlButton>}
          {canLink && <ControlButton className={TOUCH} icon={<M n="link" c="text-base text-ink-tertiary" />} onClick={() => createLink(false)}>Payment link</ControlButton>}
        </div>
        {advance && paid <= 0 && <p className="mt-3 text-label text-ink-tertiary">You can take money before the work is priced. It comes off the total later.</p>}
        {link && (
          <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <span className="text-ink-secondary">Payment link, {linkStatusLabel(link.status)}</span>
            <button type="button" onClick={copyLink} title="Copy the payment link" className={`${TEXT_LINK} text-primary hover:underline`}>Copy</button>
            <button type="button" onClick={() => createLink(true)} title="Make a new link (the old one stops working)" className={`${TEXT_LINK} text-primary hover:underline`}>New link</button>
            <button type="button" onClick={revokeLink} title="Stop this link working" className={`${TEXT_LINK} text-rose-700 hover:underline`}>Revoke</button>
          </div>
        )}
      </section>

      {/* Without "View invoices" the job's payments and invoices are simply not listed. */}
      {seeInvoices && failed && !data && (
        <div role="alert" className="mt-8">
          <p className="text-sm leading-[22px] text-ink-secondary">This job's payments and invoices didn't load.</p>
          <ControlButton className={`mt-3 ${TOUCH}`} onClick={load}>Try again</ControlButton>
        </div>
      )}
      {seeInvoices && !data && !failed && <div role="status" aria-label="Loading payments" className="mt-8 flex flex-col gap-3"><span className="sk block h-4 w-24" /><span className="sk block h-3.5 w-2/3" /></div>}
      {seeInvoices && data && (
        <BillSection title="Payments">
          {data.payments.length === 0 ? <p className="pt-3.5 text-sm leading-[22px] text-ink-secondary">No payments yet.</p> : (
            <ul>
              {data.payments.map((p) => {
                const out = p.kind === "refund";
                return (
                  <li key={p.id} className="flex items-start justify-between gap-4 border-b border-hairline py-3.5">
                    <div className="min-w-0">
                      <p className="text-sm font-medium leading-[22px] text-ink-primary">{(p.kind && (PAY_KIND[p.kind] || humanize(p.kind))) || "Payment"}</p>
                      <PaymentNote p={p} />
                    </div>
                    <span className={`shrink-0 text-sm font-medium leading-[22px] tabular-nums ${out ? "text-rose-700" : "text-ink-primary"}`}>{out ? "−" : ""}{money(Math.abs(p.amount || 0))}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </BillSection>
      )}
      <CardPaymentsList orderId={orderId} reloadKey={data?.payments.length} onChanged={saved} />

      {seeInvoices && data && !(isEstimate && !data.invoices.length) && (
        <BillSection title="Invoices">
          {data.invoices.length > 0 && (
            <ul>
              {data.invoices.map((i) => (
                <li key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-hairline py-3.5">
                  <span className="text-sm font-medium text-ink-primary">{i.invoice_number}</span>
                  <Badge tone={/(paid|settled)/i.test(i.status || "") ? "success" : "info"} size="sm">{humanize(i.status)}</Badge>
                  <span className="ml-auto text-sm font-medium tabular-nums text-ink-primary">{money(i.total)}</span>
                  {!/(cancel|void)/i.test(i.status || "") && <SendMenu sheet primary={false} label="Send invoice" busy={sendingInv === i.id} onSend={(w) => sendInv(i.id, w)} />}
                </li>
              ))}
            </ul>
          )}
          {data.invoices.length === 0 && (
            <p className="pt-3.5 text-sm leading-[22px] text-ink-secondary">
              {!lines.length ? "Add work or parts first, then you can invoice them." : canInvoice ? "No invoices yet. Invoice the whole job, or choose some of the lines." : "No invoices yet."}</p>
          )}
          {canInvoice && <ControlButton className={`mt-3 ${TOUCH}`} icon={<M n="add" c="text-base text-ink-tertiary" />} onClick={() => setInvoicing(true)}>Invoice</ControlButton>}
        </BillSection>
      )}

      {/* Without "Take payments" the deposit request is left out (22 Dec 2026, like Orderry). */}
      {mayPay && (state === "due" || (state === "empty" && dep > 0)) && (
        <BillSection title="Deposit request" note={`${first} can pay it from the payment link.`}>
          {dep > 0 && (
            <p className="flex flex-wrap items-center gap-x-4 pt-3.5 text-sm text-ink-primary">
              <span className="font-medium tabular-nums">{money(conv(dep), isForeign ? docSymbol : undefined)} requested</span>
              <button type="button" disabled={depBusy} onClick={() => requestDeposit({ amount: 0 })} className={`${TEXT_LINK} text-rose-700 hover:underline disabled:opacity-50`}>Clear</button>
            </p>
          )}
          {state === "due" && (
            <form className="flex flex-wrap gap-2.5 pt-3.5" onSubmit={(e) => { e.preventDefault(); if (Number(depInput) > 0) void requestDeposit({ amount: Number(depInput) }); }}>
              <input value={depInput} onChange={(e) => setDepInput(e.target.value)} inputMode="decimal" placeholder="Amount" aria-label="Deposit amount" className="glass-input w-[132px] tabular-nums text-ink-primary max-sm:w-full" />
              {[25, 50, 100].map((n) => <ControlButton key={n} className={`${TOUCH} max-sm:flex-1`} disabled={depBusy} onClick={() => requestDeposit({ percent: n })}>{n}%</ControlButton>)}
              <ControlButton type="submit" className={`${TOUCH} max-sm:flex-1`} disabled={depBusy || !(Number(depInput) > 0)}>Request</ControlButton>
            </form>
          )}
        </BillSection>
      )}

      {/* Points and coupons need the discount right; a gift card needs that or Take payments. What the
          role can't use is left out, and the section too when nothing is left (22 Dec 2026, like Orderry). */}
      {state === "due" && mayGift && (
        <BillSection title={mayDiscount ? "Points, coupons and gift cards" : "Gift cards"}>
          <div className="grid gap-2.5 pt-3.5 sm:grid-cols-3">
            {mayDiscount && <Redeem label="Loyalty points" hint="Points" use="Use points" type="number" value={rwPts} onChange={setRwPts} busy={rwBusy} onUse={() => redeem("loyalty")} />}
            {mayDiscount && <Redeem label="Coupon code" hint="Coupon code" use="Use coupon" value={rwCoupon} onChange={setRwCoupon} busy={rwBusy} onUse={() => redeem("coupon")} />}
            <Redeem label="Gift card" hint="Gift card" use="Use gift card" value={rwGift} onChange={setRwGift} busy={rwBusy} onUse={() => redeem("gift")} />
          </div>
        </BillSection>
      )}

      {/* Portaled to <body>: inside the drawer the header painted over the scrim as a white strip. */}
      {win && createPortal(
        <MoneyWindow key={win.kind} orderId={orderId} kind={win.kind} ctx={win.ctx} customer={customer} priced={t > 0}
          methods={win.kind === "payout" ? payoutMethods : METHODS} paidBy={data?.payments.find((p) => p.kind !== "refund")?.method}
          foreign={isForeign && base?.code ? { base: base.code, text: (n) => `≈ ${money(conv(n), docSymbol)} ${currencyCode} at the document rate` } : undefined}
          onClose={() => setWin(null)} onFlash={onFlash} onSaved={(text) => { setWin(null); onFlash(text); saved(); }}
          onReload={() => { onChanged?.(); void openPay("pay"); }} onReaderPaid={saved} />
      , document.body)}
      {invoicing && createPortal(
        <InvoiceWindow orderId={orderId} lines={openLines} billed={Object.keys(billed).length} onClose={() => setInvoicing(false)}
          onSaved={(text) => { setInvoicing(false); onFlash(text); saved(); }} />
      , document.body)}
    </div>
  );
}

function Redeem({ label, hint, use, value, onChange, onUse, busy, type }: { label: string; hint: string; use: string; value: string; onChange: (v: string) => void; onUse: () => void; busy: boolean; type?: string }) {
  return (
    <form className="flex min-w-0 gap-2" onSubmit={(e) => { e.preventDefault(); if (value.trim()) onUse(); }}>
      <input value={value} type={type} min={type ? 0 : undefined} onChange={(e) => onChange(e.target.value)} placeholder={hint} aria-label={label} className="glass-input min-w-0 flex-1 text-ink-primary" />
      <ControlButton type="submit" className={TOUCH} aria-label={use} disabled={busy || !value.trim()}>Use</ControlButton>
    </form>
  );
}

const Star = () => <span className="text-rose-600" aria-hidden> *</span>;

/** Take payment, Prepayment or Payout: how much, how, which cashbox, and why. */
function MoneyWindow({ orderId, kind, ctx, customer, priced, methods, paidBy, foreign, onClose, onFlash, onSaved, onReload, onReaderPaid }: {
  orderId: string; kind: Kind; ctx: PayCtx; customer?: string | null; priced: boolean; methods: [PaymentOption, string][];
  /** How the customer last paid: money goes back the same way first. */ paidBy?: string | null;
  /** A job in another currency: the amount is typed in the shop's own. */ foreign?: { base: string; text: (n: number) => string };
  onClose: () => void; onFlash: Flash; onSaved: (text: string) => void; onReload: () => void; onReaderPaid: () => void;
}) {
  const { can } = useMe();
  const out = kind === "payout";
  const [accounts, setAccounts] = useState(() => ctxAccounts(ctx));
  const [amount, setAmount] = useState(kind === "pay" ? String(ctx.remaining) : "");
  const [method, setMethod] = useState<PaymentOption>(() => (methods.some(([k]) => k === paidBy) && out ? paidBy as PaymentOption : methods[0][0]));
  const [account, setAccount] = useState(() => pickDefaultAccount(accountsFor(ctxAccounts(ctx), method), ctx.location_id));
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [onReader, setOnReader] = useState(false);   // card taken on a reader instead of recorded by hand
  const cardReaders = useCardReaders();   // off: card is only recorded by hand
  // Busy guard: the ref blocks a second click landing before React re-renders the disabled button.
  const [busy, setBusy] = useState(false); const busyRef = useRef(false);
  // One key per window: a second click (or a retry) gets the first answer back from the server
  // instead of posting the money again.
  const key = useRef(idempotencyKey());
  // Focus once the window is in the page, after its opener let go of it.
  const amountRef = useRef<HTMLInputElement>(null);
  useEffect(() => { amountRef.current?.focus(); }, []);

  const n = parseFloat(amount);
  const most = ctx.payout_max ?? Math.max(0, ctx.already_paid || 0);
  const offTotal = out && ctx.payout_keeps_total != null && n > ctx.payout_keeps_total + 0.004 && n <= most + 0.004
    ? Math.round((n - ctx.payout_keeps_total) * 100) / 100 : 0;
  const symbol = currencySymbol() + symbolGap(currencySymbol());
  const none = !accountsFor(accounts, method).length;
  const verb = out ? "Pay out" : "Take";
  const who = customer?.trim();

  async function save() {
    if (busyRef.current) return;
    if (!(n > 0)) { setErr("Enter an amount above zero."); amountRef.current?.focus(); return; }
    if (out && n > most + 0.004) { setErr(`At most ${money(most)} can be paid out on this job.`); amountRef.current?.focus(); return; }
    if (out && !text.trim()) { setErr("Say why the money is going back."); return; }
    busyRef.current = true; setBusy(true); setErr("");
    try {
      if (out) {
        const body = { order_id: orderId, account_id: account, amount: n, reason: text.trim() };
        try { await api.postOnce("/returns/refunds", body, key.current); }
        catch (e) {
          // Cash back for money paid another way needs a manager's PIN, as at the till.
          const need = approvalNeeded(e);
          if (!need) throw e;
          const id = await managerApprovalDialog({ message: need.message, action: need.action, body });
          if (!id) return;
          key.current = idempotencyKey();
          await api.postOnce("/returns/refunds", { ...body, approval_id: id }, key.current);
        }
        onSaved(`${money(n)} paid out`);
      } else {
        const body = { amount: n, account_id: account, method, ...(kind === "prepay" && text.trim() ? { comment: text.trim() } : {}) };
        await api.postOnce(`/cash/orders/${orderId}/${kind}`, body, key.current);
        onSaved(kind === "prepay" ? "Prepayment recorded" : "Payment recorded");
      }
    } catch (e: any) { setErr(e.message || "That didn't go through. Try again."); }
    finally { busyRef.current = false; setBusy(false); }
  }

  const picker = <AccountPicker id="wo-pay-account" accounts={accounts} paymentOption={method} locationId={ctx.location_id} value={account} onChange={setAccount}
    onCreated={(a) => setAccounts((cur) => [...cur, { ...a, payment_option: a.payment_option || method }])} selectClassName={`${INPUT} truncate pr-9`} />;
  return (<>
    <Dialog size="form" onClose={onClose}
      title={kind === "pay" ? "Take payment" : `${out ? "Payout to" : "Prepayment from"} ${who || "the customer"}`}
      sub={out ? `Money going back to the customer. ${most + 0.004 < ctx.already_paid ? `${money(most)} is the most you can pay out.` : `They have paid ${money(most)}, so that is the most you can pay out.`}`
        : kind === "prepay" ? (priced ? "It comes off the total when they pay the rest." : "Nothing is priced yet. It comes off the total later.")
        : <>Still to pay <span className="font-medium tabular-nums text-ink-primary">{money(ctx.remaining)}</span></>}
      footer={<>
        <ControlButton variant="main" className={TOUCH} busy={busy} disabled={!account || !(n > 0) || (out && !text.trim())} onClick={save}>
          {busy ? "Recording…" : n > 0 ? `${verb} ${money(n)}` : kind === "pay" ? "Take payment" : out ? "Pay out" : "Take prepayment"}</ControlButton>
        <ControlButton className={TOUCH} onClick={onClose}>Cancel</ControlButton>
      </>}>
      {kind === "pay" && <CheckoutOffer orderId={orderId} onJoined={() => { onClose(); onReload(); onFlash("Plan added to this job"); }} />}
      <div>
        <label htmlFor="wo-pay-amount" className={LABEL}>{foreign ? `Amount (${foreign.base})` : "Amount"}<Star /></label>
        <div className="relative">
          <span aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 whitespace-pre text-sm text-ink-primary max-sm:text-base">{symbol}</span>
          <input ref={amountRef} id="wo-pay-amount" type="number" inputMode="decimal" min={0} step="any" required value={amount} onFocus={selectOnFocus}
            onWheel={(e) => e.currentTarget.blur() /* scrolling must not change the money */} onChange={(e) => { setAmount(e.target.value); setErr(""); }}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void save(); } }}
            style={{ paddingLeft: `calc(.8rem + ${symbol.length}ch)` }} className={`${INPUT} tabular-nums`} />
        </div>
        {foreign && n > 0 && <p className="mt-1.5 text-label tabular-nums text-ink-tertiary">{foreign.text(n)}</p>}
        {offTotal > 0 && <p className="mt-1.5 text-label text-amber-800">{money(offTotal)} of this also comes off the job's total.</p>}
      </div>
      <div className="grid grid-cols-2 gap-4">
        <div className="min-w-0">
          <label htmlFor="wo-pay-method" className={LABEL}>Method</label>
          <TeklySelect id="wo-pay-method" value={method} className={INPUT}
            onChange={(e) => { const m = e.target.value as PaymentOption; setMethod(m); setAccount(pickDefaultAccount(accountsFor(accounts, m), ctx.location_id)); }}>
            {methods.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </TeklySelect>
        </div>
        {!none && <div className="min-w-0"><label htmlFor="wo-pay-account" className={LABEL}>{out ? "Pay from" : "Goes into"}</label>{picker}</div>}
      </div>
      {none && picker}
      {kind !== "pay" && (
        <div>
          <label htmlFor="wo-pay-text" className={LABEL}>{out ? <>Reason<Star /></> : "Comment"}</label>
          <input id="wo-pay-text" value={text} onChange={(e) => { setText(e.target.value); setErr(""); }} maxLength={200} required={out} placeholder={out ? undefined : "Optional"} className={INPUT} />
        </div>
      )}
      {cardReaders && kind === "pay" && method === "card" && can("can_take_card_payments") && (
        <ControlButton className={TOUCH} icon={<M n="contactless" c="text-base text-ink-tertiary" />} onClick={() => setOnReader(true)} disabled={!(n > 0)}>Charge on reader</ControlButton>
      )}
      {/* What prints by itself is chosen where it happens. Shop-wide, kept until changed. */}
      {kind === "pay" && (
        <div className="flex items-center justify-between gap-3 border-t border-hairline pt-3.5">
          <span className="text-label text-ink-secondary">Print automatically when any job closes <span className="text-ink-tertiary">(shop setting)</span></span>
          <AutoPrintPicker event="close" />
        </div>
      )}
      {err && <p role="alert" className="text-label text-rose-700">{err}</p>}
    </Dialog>
    {cardReaders && onReader && <ReaderCharge orderId={orderId} amount={n || 0} accountId={account || undefined}
      onApproved={() => { onFlash("Card payment approved"); onReaderPaid(); }}
      onClose={(c) => { setOnReader(false); if (c?.status === "succeeded") onClose(); }} />}
  </>);
}

/** + Invoice: the whole job, or only the ticked lines. Lines already on an invoice aren't offered. */
function InvoiceWindow({ orderId, lines, billed, onClose, onSaved }: { orderId: string; lines: JobLine[]; billed: number; onClose: () => void; onSaved: (text: string) => void }) {
  const [picked, setPicked] = useState(() => new Set(lines.map((l) => l.id)));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const all = picked.size === lines.length;
  const toggle = (id: string) => setPicked((p) => { const s = new Set(p); if (s.has(id)) s.delete(id); else s.add(id); return s; });
  async function create() {
    setBusy(true); setErr("");
    try {
      // The whole job gets the invoice that follows it: work added later is on it too.
      const r = all && !billed ? await api.post<{ invoice_number?: string }>("/finance/invoices", { order_id: orderId })
        : await api.post<{ invoice_number?: string }>(`/cash/orders/${orderId}/invoices`, { line_ids: lines.filter((l) => picked.has(l.id)).map((l) => l.id) });
      onSaved(r?.invoice_number ? `Invoice ${r.invoice_number} created` : "Invoice created");
    } catch (e: any) { setErr(e.message || "The invoice wasn't created. Try again."); }
    finally { setBusy(false); }
  }
  return (
    <Dialog size="form" title="Invoice" onClose={onClose}
      sub={billed ? "What isn't on an invoice yet. Untick anything to leave for later." : "The whole job is ticked. Untick anything to leave for later."}
      footer={<>
        <ControlButton variant="main" className={TOUCH} busy={busy} disabled={!picked.size} onClick={create}>{busy ? "Creating…" : "Create invoice"}</ControlButton>
        <ControlButton className={TOUCH} onClick={onClose}>Cancel</ControlButton>
      </>}>
      <ul className="-my-1">
        {lines.map((l) => (
          <li key={l.id} className="border-b border-hairline last:border-0">
            <label className="flex min-h-[44px] cursor-pointer items-center gap-3 py-2">
              <input type="checkbox" checked={picked.has(l.id)} onChange={() => toggle(l.id)} className="h-4 w-4 shrink-0 accent-primary" />
              <span className="min-w-0 flex-1 break-words text-sm text-ink-primary">{l.description || "Line"}{(l.qty || 1) !== 1 && <span className="text-ink-tertiary"> × {l.qty}</span>}</span>
              {l.total != null && <span className="shrink-0 text-sm font-medium tabular-nums text-ink-primary">{money(l.total)}</span>}
            </label>
          </li>
        ))}
      </ul>
      {err && <p role="alert" className="text-label text-rose-700">{err}</p>}
    </Dialog>
  );
}
