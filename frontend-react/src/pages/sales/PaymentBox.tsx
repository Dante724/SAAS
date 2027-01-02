// "Paid by": the cashboxes as buttons, the cash handed over, and a second way to pay when one isn't enough.
import { M } from "../../components/Shell";
import TeklySelect from "../../components/TeklySelect";
import type { Payment } from "./usePayment";
import { quickCash } from "./quickCash";
import { cash, type Account } from "./types";

const ICON: Record<string, string> = { cash: "payments", card: "credit_card", cashless: "account_balance" };
const LINK = "hit44 text-label font-medium text-primary hover:underline";
const CHOSEN = "bg-blue-50 text-primary shadow-[0_0_0_1px_rgb(var(--c-primary-text))]", CHOICE = "bg-white text-ink-primary shadow-control hover:bg-slate-50";
const AMOUNT = "glass-input w-28 text-right tabular-nums";

export default function PaymentBox({ pay, picked, onPick, due, disabled, onEnter }: {
  pay: Payment; picked: string; onPick: (id: string) => void; due: number; disabled?: boolean; onEnter?: () => void;
}) {
  const pick = (id: string) => { onPick(id); pay.moved(id); };
  const name = (id: string) => pay.accounts.find((a) => a.id === id)?.name || "That cashbox";
  // One cash drawer and one card machine read "Cash" and "Card"; the cashbox's own name is in the tip.
  const only = (a: Account) => pay.accounts.filter((x) => x.payment_option === a.payment_option).length === 1;
  const short = (a: Account) => (a.payment_option === "cash" && only(a) ? "Cash" : a.payment_option === "card" && only(a) ? "Card" : a.name || "");
  const toPay = pay.rows.length ? pay.rest : due;
  const options = (list: Account[]) => list.map((a) => <option key={a.id} value={a.id}>{a.name}</option>);
  return (
    <div className="form-sheet space-y-2.5">
      <div>
        <div className="mb-1.5 flex items-center justify-between gap-3"><span id="paid-by" className="text-label text-ink-secondary">Paid by</span>
          {pay.canSplit && <button type="button" disabled={disabled} onClick={pay.addRow} className={LINK}>{pay.rows.length ? "Add another payment" : "Split payment"}</button>}</div>
        {pay.accounts.length > 4
          ? <TeklySelect aria-label="Paid by" value={picked} disabled={disabled} onChange={(e) => pick(e.target.value)} className="glass-input w-full">{options(pay.accounts)}</TeklySelect>
          : <div role="radiogroup" aria-labelledby="paid-by" className={`grid gap-2 ${pay.accounts.length % 2 === 0 ? "grid-cols-2" : "grid-cols-3"}`}>
              {pay.accounts.map((a) => (
                <button key={a.id} type="button" role="radio" aria-checked={a.id === picked} title={a.name} aria-label={short(a) === a.name ? a.name : `${short(a)}, ${a.name}`} disabled={disabled} onClick={() => pick(a.id)}
                  className={`flex min-h-[56px] min-w-0 flex-col items-center justify-center gap-1 rounded-lg px-1.5 py-1.5 text-label font-medium transition-colors disabled:opacity-60 ${a.id === picked ? CHOSEN : CHOICE}`}>
                  <M n={ICON[a.payment_option || "cash"] || "payments"} c="text-lg" /><span className="line-clamp-2 w-full break-words text-center leading-4">{short(a)}</span>
                </button>))}
            </div>}
      </div>
      {pay.isCash && (
        <div className="flex items-center justify-between gap-3">
          <label htmlFor="pay-cash" className="text-label text-ink-secondary">Cash received</label>
          <input id="pay-cash" type="number" min={0} step="any" inputMode="decimal" value={pay.cashGiven} disabled={disabled} className={AMOUNT}
            onChange={(e) => pay.setCashGiven(e.target.value)} placeholder={cash(pay.split ? Math.max(pay.rest, 0) : due)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.defaultPrevented) { e.preventDefault(); onEnter?.(); } }} />
        </div>)}
      {pay.isCash && toPay > 0 && (
        <div role="group" aria-label="Cash received, quick amounts" className="flex gap-2">
          {quickCash(toPay, pay.account?.currency_code).map((n, i) => {
            const on = pay.cashGiven !== "" && Number(pay.cashGiven) === n;
            return <button key={n} type="button" aria-pressed={on} title={i ? undefined : "Exact amount"} disabled={disabled || !pay.ready} onClick={() => pay.setCashGiven(on ? "" : String(n))}
              className={`hit44 h-[34px] min-w-0 flex-1 truncate rounded-md px-2 text-sm font-medium tabular-nums transition-colors max-sm:h-11 ${disabled ? "opacity-60" : ""} ${on ? CHOSEN : CHOICE}`}>{cash(n)}</button>;
          })}
        </div>)}
      {pay.auto && (
        <div data-testid="split-auto" className="flex items-center justify-between gap-3">
          <span className="text-label tabular-nums text-ink-secondary">{cash(pay.extras[0]?.amount)} left, paid by</span>
          <div className="w-40"><TeklySelect aria-label="Pay the rest by" value={pay.autoId} onChange={(e) => pay.setAutoPick(e.target.value)} className="glass-input w-full">{options(pay.others)}</TeklySelect></div>
        </div>)}
      {pay.rows.length > 0 && (
        <div className="space-y-2">
          <div data-testid="split-rest" className="flex items-center justify-between text-label"><span className="text-ink-secondary">{pay.account?.name} takes the rest</span><span className="font-medium tabular-nums text-ink-primary">{cash(Math.max(pay.rest, 0))}</span></div>
          {pay.rows.map((r) => (
            <div key={r.key} className="flex items-center gap-2">
              <div className="min-w-0 flex-1"><TeklySelect aria-label="Also paid by" value={r.accountId} className="glass-input w-full"
                onChange={(e) => pay.setRows((rs) => rs.map((x) => x.key === r.key ? { ...x, accountId: e.target.value } : x))}>
                {options(pay.accounts.filter((a) => a.id === r.accountId || (a.id !== picked && !pay.rows.some((x) => x.key !== r.key && x.accountId === a.id))))}
              </TeklySelect></div>
              <input aria-label="Amount of this payment" type="number" min={0} step="any" inputMode="decimal" value={r.amount} placeholder="0" className={AMOUNT}
                onChange={(e) => pay.setRows((rs) => rs.map((x) => x.key === r.key ? { ...x, amount: e.target.value } : x))} />
              <button type="button" aria-label="Remove this payment" onClick={() => pay.setRows((rs) => rs.filter((x) => x.key !== r.key))} className="hit44 grid h-[34px] w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="close" c="text-base" /></button>
            </div>))}
          {pay.covered && <p role="alert" className="text-label text-rose-600">The other payments already cover the total. Lower one or remove it, so {pay.account?.name} takes the rest.</p>}
          {pay.dup && <p role="alert" className="text-label text-rose-600">{name(pay.dup)} is chosen twice. Put that amount on one line, or pick another cashbox.</p>}
        </div>)}
      {pay.short && !pay.auto && <p role="alert" className="text-label text-rose-600">{pay.split ? `Cash received is less than the cash part (${cash(pay.rest)}).` : "Cash received is less than the total."}</p>}
      {pay.change != null && pay.change > 0 && <div data-testid="change-due" className="flex items-baseline justify-between"><span className="text-sm font-medium text-ink-primary">Change</span><span className="text-xl font-semibold tabular-nums text-emerald-700">{cash(pay.change)}</span></div>}
      {pay.account?.drawer_closed && <p className="text-label text-amber-800">The cash drawer is closed, so its count won't include this cash. Open it on the Cash page first.</p>}
    </div>
  );
}
