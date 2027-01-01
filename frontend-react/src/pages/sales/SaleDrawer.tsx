// One sale: what was sold, how it was paid, what came back, and what can still be done with it.
import { useCallback, useEffect, useRef, useState } from "react";
import Drawer from "../../components/Drawer";
import Dialog from "../../components/Dialog";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import { Badge } from "../../components/Card";
import { LoadFailed } from "../../components/Sheet";
import { M } from "../../components/Shell";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { alertDialog, approvalNeeded, managerApprovalDialog, promptDialog } from "../../lib/dialog";
import { fmtAt, useShopTz } from "../../lib/shopTime";
import PaymentBox from "./PaymentBox";
import { usePayment } from "./usePayment";
import ReturnSheet from "./ReturnSheet";
import { ReceiptDialog } from "./Receipt";
import { cash, qtyText, saleState, taxLabel, type Account, type SaleDetail, type Till } from "./types";

const H = "text-base font-semibold text-ink-primary";
const Row = ({ label, value, strong = false }: { label: React.ReactNode; value: React.ReactNode; strong?: boolean }) => (
  <div className={`flex items-baseline justify-between gap-4 text-sm ${strong ? "font-semibold text-ink-primary" : "text-ink-secondary"}`}><span className="min-w-0">{label}</span><span className="shrink-0 tabular-nums text-ink-primary">{value}</span></div>
);

/** The cashboxes of a sale's branch that money may go back out of. */
export async function refundAccounts(locationId: string | null | undefined, base?: string): Promise<Account[]> {
  const r = await api.get<{ items: Account[] }>(`/cash/accounts${locationId ? `?location_id=${locationId}` : ""}`);
  return (r.items || []).filter((a) => (!base || !a.currency_code || a.currency_code.toUpperCase() === base.toUpperCase())
    && (!a.allowed_actions || a.allowed_actions.includes("expense")));
}

export default function SaleDrawer({ id, onClose, onChanged, onFlash }: { id: string; onClose: () => void; onChanged: () => void; onFlash: (m: string) => void }) {
  const { can, me } = useMe();
  const tz = useShopTz();
  const [sale, setSale] = useState<SaleDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [open, setOpen] = useState<"" | "pay" | "return" | "receipt">("");
  const [payBack, setPayBack] = useState<{ id: string; amount: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    setFailed(false);
    return api.get<SaleDetail>(`/sales/${id}`).then(setSale).catch(() => setFailed(true));
  }, [id]);
  useEffect(() => { void load(); }, [load]);
  const mayList = can("can_take_payments") || can("can_view_finance");
  const mayReturn = can("can_create_returns");
  const place = sale?.location_id, loaded = !!sale;
  useEffect(() => {
    if (!loaded || !mayReturn || !mayList) return;
    refundAccounts(place, me?.currency_code || undefined).then(setAccounts).catch(() => setAccounts([]));
  }, [loaded, place, mayList, mayReturn, me?.currency_code]);
  const changed = () => { void load(); onChanged(); };

  async function remove() {
    if (!sale) return;
    const reason = await promptDialog(`Delete sale ${sale.sale_number}? The items go back in stock and the money leaves the cashbox. Why is it being deleted?`,
      { title: "Delete sale", placeholder: "Reason", confirmLabel: "Delete" });
    if (reason === null) return;
    setBusy(true);
    try {
      await api.del(`/sales/${sale.id}${reason.trim() ? `?reason=${encodeURIComponent(reason.trim())}` : ""}`);
      onFlash(`Sale ${sale.sale_number} deleted`); changed();
    } catch (e: any) { await alertDialog(e.message || "Couldn't delete the sale"); } finally { setBusy(false); }
  }

  const state = sale && saleState(sale);
  const live = !!sale && !sale.voided_at;
  const returnable = !!sale && sale.lines.some((l) => l.returnable > 0), came = (sale?.returns || []).length > 0;
  const discounted = (sale?.discount || 0) > 0.004;
  const footer = sale && live ? (<>
    {!sale.paid && can("can_take_payments") && <ControlButton variant="main" onClick={() => setOpen("pay")} className="tabular-nums max-sm:h-11">Take payment {cash(sale.due)}</ControlButton>}
    {sale.paid && returnable && mayReturn && <ControlButton variant="main" onClick={() => setOpen("return")} className="max-sm:h-11">Return items</ControlButton>}
    <ControlButton onClick={() => setOpen("receipt")} icon={<M n="receipt_long" c="text-base" />} className="max-sm:h-11">Receipt</ControlButton>
    {can("can_delete_sales") && <ControlButton onClick={remove} disabled={busy || came} title={came ? "Items came back from this sale, so it can't be deleted" : undefined} className="enabled:text-rose-600 max-sm:h-11">Delete</ControlButton>}
  </>) : undefined;

  return (
    <Drawer size="form" label="Sale" onClose={onClose} footer={footer}
      title={sale ? `Sale ${sale.sale_number}` : "Sale"}
      sub={sale ? [fmtAt(sale.created_at, tz), sale.seller_name && `sold by ${sale.seller_name}`, sale.location_name].filter(Boolean).join(", ") : failed ? undefined : "Loading…"}>
      {failed && !sale && <LoadFailed what="this sale" onRetry={load} />}
      {sale && state && (
        <div className="space-y-7">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-lg font-semibold tabular-nums text-ink-primary">{cash(sale.total)}</span>
            <Badge tone={state.tone}>{state.label}</Badge>
            {(sale.refunded || 0) > 0 && <span className="text-sm tabular-nums text-ink-secondary">{cash(sale.refunded)} given back</span>}
            {sale.client_name && <span className="ml-auto text-sm font-medium text-ink-primary max-sm:ml-0 max-sm:basis-full">{sale.client_name}</span>}
          </div>
          {sale.voided_at && <p className="text-sm text-ink-secondary">Deleted {fmtAt(sale.voided_at, tz)}{sale.voided_by ? ` by ${sale.voided_by}` : ""}{sale.void_reason ? `: ${sale.void_reason}` : ""}. The items went back in stock and the money was taken back out.</p>}

          <section aria-label="Items">
            <h3 className={H}>Items</h3>
            <ul className="mt-2 divide-y divide-[rgb(var(--c-hairline))] border-y border-hairline">
              {sale.lines.map((l) => (
                <li key={l.id} className="flex items-start gap-4 py-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium text-ink-primary">{l.description || "Item"}</div>
                    <div className="text-xs tabular-nums text-ink-tertiary">{qtyText(l.qty)} × {cash(l.unit_price)}{l.discount ? `, ${qtyText(l.discount)}% off` : ""}{l.returned ? `, ${qtyText(l.returned)} returned` : ""}</div>
                    {(l.serials || []).length > 0 && <div className="font-mono text-xs text-ink-tertiary">{l.serials!.join(", ")}</div>}
                  </div>
                  <span className="text-sm font-medium tabular-nums text-ink-primary">{cash(l.total)}</span>
                </li>))}
            </ul>
            <div className="ml-auto mt-3 max-w-xs space-y-1.5">
              {(discounted || !!sale.tax) && <Row label="Items" value={cash(sale.subtotal)} />}
              {discounted && <Row label="Discount" value={`−${cash(sale.discount)}`} />}
              {(sale.tax_lines || []).map((t) => <Row key={`${t.name}${t.rate}${t.included}`} label={taxLabel(t.name, t.rate, t.included)} value={cash(t.amount)} />)}
              <Row label="Total" value={cash(sale.total)} strong />
              {sale.profit != null && live && <Row label={came ? "Profit before returns" : "Profit on this sale"} value={cash(sale.profit)} />}
            </div>
          </section>

          <section aria-label="Payment">
            <h3 className={H}>Payment</h3>
            <div className="mt-2 space-y-1.5">
              {sale.gift_card > 0 && <Row label="Gift card" value={cash(sale.gift_card)} />}
              {(sale.payments || []).map((p) => <Row key={p.account_id} label={p.account_name} value={cash(p.amount)} />)}
              {live && !sale.paid && <Row label="Still to pay" value={cash(sale.due)} strong />}
              {sale.paid && !sale.gift_card && !(sale.payments || []).length && <p className="text-sm text-ink-secondary">{sale.voided_at ? "The payment was taken back out." : "Nothing was due."}</p>}
            </div>
          </section>

          {came && (
            <section aria-label="Returns">
              <h3 className={H}>Returns</h3>
              <ul className="mt-2 divide-y divide-[rgb(var(--c-hairline))] border-y border-hairline">
                {sale.returns!.map((r) => (
                  <li key={r.id} className="flex items-start gap-4 py-2.5">
                    <div className="min-w-0 flex-1">
                      <div className="text-sm text-ink-primary">{fmtAt(r.created_at, tz)}{r.by ? `, ${r.by}` : ""}</div>
                      <div className="text-xs text-ink-tertiary">{[r.reason, ...r.refunds.map((x) => `${cash(x.amount)} from ${x.account_name}${x.voided ? " (deleted)" : ""}`)].filter(Boolean).join(", ")}</div>
                      {r.to_pay > 0 && <div className="mt-1 flex flex-wrap items-center gap-x-3 text-label text-amber-800"><span className="tabular-nums">{cash(r.to_pay)} still to give back</span>
                        {mayReturn && accounts.length > 0 && <button type="button" onClick={() => setPayBack({ id: r.id, amount: r.to_pay })} className="hit44 font-medium text-primary hover:underline">Give it back</button>}</div>}
                    </div>
                    <span className="text-sm font-medium tabular-nums text-ink-primary">−{cash(r.amount || 0)}</span>
                  </li>))}
              </ul>
            </section>)}
        </div>)}
      {open === "pay" && sale && <PaySale sale={sale} onClose={() => setOpen("")} onPaid={(m) => { setOpen("receipt"); onFlash(m); changed(); }} />}
      {open === "return" && sale && <ReturnSheet saleId={sale.id} accounts={accounts} onClose={() => setOpen("")} onDone={(m) => { setOpen(""); onFlash(m); changed(); }} />}
      {open === "receipt" && sale && <ReceiptDialog saleId={sale.id} number={sale.sale_number} onClose={() => setOpen("")} onFlash={onFlash} />}
      {payBack && sale && <GiveBack sale={sale} ret={payBack} accounts={accounts} onClose={() => setPayBack(null)} onDone={(m) => { setPayBack(null); onFlash(m); changed(); }} />}
    </Drawer>
  );
}

/** Payment for a sale saved to pay later, into its own branch's cashboxes. */
export function PaySale({ sale, onClose, onPaid }: { sale: Pick<SaleDetail, "id" | "sale_number" | "due" | "location_id">; onClose: () => void; onPaid: (m: string, change: number | null) => void }) {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [picked, setPicked] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const due = sale.due || 0;
  const pay = usePayment(accounts || [], picked, due);
  const sent = useRef({ sig: "", key: "" });   // the key belongs to one request: another split is a new one
  const load = () => { setErr(null); api.get<Till>(`/sales/till${sale.location_id ? `?location_id=${sale.location_id}` : ""}`)
    .then((t) => { setAccounts(t.accounts || []); setPicked(t.account_id || ""); }).catch((e) => setErr(e.message || "Couldn't load the cashboxes")); };
  useEffect(load, [sale.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  const off = busy || !picked || pay.short || pay.bad;
  async function submit() {
    if (off) return;
    const body = pay.body(), sig = JSON.stringify(body);
    if (sent.current.sig !== sig) sent.current = { sig, key: idempotencyKey() };
    setBusy(true); setErr(null);
    try {
      const r = await api.postOnce<{ due: number; change_due: number | null }>(`/sales/${sale.id}/pay`, body, sent.current.key);
      onPaid(`Sale ${sale.sale_number} paid, ${cash(r.due)}${r.change_due ? `. Give ${cash(r.change_due)} change` : ""}`, r.change_due);
    } catch (e: any) { setErr(e.message || "Couldn't take the payment"); } finally { setBusy(false); }
  }
  return (
    <Dialog size="form" z={70} title="Take payment" sub={`Sale ${sale.sale_number}`} onClose={onClose}
      footer={<><ControlButton variant="main" onClick={submit} busy={busy} disabled={off} className="tabular-nums max-sm:h-11">Take payment {cash(due)}</ControlButton><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></>}>
      <div className="mb-4 flex items-baseline justify-between"><span className="text-sm font-medium text-ink-primary">To pay</span><span className="text-lg font-semibold tabular-nums text-ink-primary">{cash(due)}</span></div>
      {accounts && accounts.length === 0 && <p className="text-sm text-amber-800">This branch has no cashbox you can take money into.</p>}
      {!!accounts?.length && <PaymentBox pay={pay} picked={picked} onPick={setPicked} due={due} disabled={busy} onEnter={submit} />}
      {err && <p role="alert" className="mt-3 text-label text-rose-600">{err}</p>}
    </Dialog>
  );
}

/** Money of a return whose refund was deleted: pay it out again. */
function GiveBack({ sale, ret, accounts, onClose, onDone }: { sale: SaleDetail; ret: { id: string; amount: number }; accounts: Account[]; onClose: () => void; onDone: (m: string) => void }) {
  const [from, setFrom] = useState((accounts.find((a) => a.id === sale.account_id) || accounts[0])?.id || "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sent = useRef({ sig: "", key: "" });
  async function submit() {
    const body: Record<string, unknown> = { account_id: from, amount: ret.amount, return_id: ret.id, reason: "Paid back for returned items" };
    if (sent.current.sig !== from) sent.current = { sig: from, key: idempotencyKey() };
    setBusy(true); setErr(null);
    try {
      try { await api.postOnce("/returns/refunds", body, sent.current.key); }
      catch (e) {
        const need = approvalNeeded(e);
        if (!need) throw e;
        const id = await managerApprovalDialog({ message: need.message, action: need.action, body: { sale_id: sale.id, account_id: from, lines: [{ line_id: ret.id, qty: 1 }] } });
        if (!id) return;
        sent.current = { sig: from, key: idempotencyKey() };
        await api.postOnce("/returns/refunds", { ...body, approval_id: id }, sent.current.key);
      }
      onDone(`${cash(ret.amount)} given back on sale ${sale.sale_number}`);
    } catch (e: any) { setErr(e.message || "Couldn't give the money back"); } finally { setBusy(false); }
  }
  return (
    <Dialog size="form" z={70} title="Give the money back" sub={`Sale ${sale.sale_number}`} onClose={onClose}
      footer={<><ControlButton variant="main" onClick={submit} busy={busy} disabled={!from} className="tabular-nums max-sm:h-11">Give back {cash(ret.amount)}</ControlButton><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></>}>
      <label htmlFor="give-back-from" className="mb-1 block text-label text-ink-secondary">Refund from</label>
      <TeklySelect id="give-back-from" value={from} onChange={(e) => setFrom(e.target.value)} className="glass-input w-full">{accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</TeklySelect>
      {err && <p role="alert" className="mt-3 text-label text-rose-600">{err}</p>}
    </Dialog>
  );
}
