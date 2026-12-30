import { useCallback, useEffect, useState } from "react";
import TeklySelect from "../../../components/TeklySelect";
import ControlButton from "../../../components/ControlButton";
import AccountPicker, { accountsFor, type PayAccount, type PaymentOption } from "../../../components/AccountPicker";
import { api } from "../../../api/client";
import { selectOnFocus } from "../../../lib/numberField";
import { currencySymbol, symbolGap } from "../types";

/** What is typed in the Prepayment line. `bad`: the box holds something that isn't a number. */
export type Prepay = { amount: string; bad: boolean; method: PaymentOption; accountId: string };
export const NO_PREPAY: Prepay = { amount: "", bad: false, method: "cash", accountId: "" };

/** What to send with the job: nothing (null), the money, or what is wrong with it (a sentence). */
export function prepayBody(p: Prepay): null | string | { amount: number; method: string; account_id: string } {
  const amount = Number(p.amount);
  if (p.bad || amount < 0) return "Enter the prepayment as an amount above zero, or clear it.";
  if (!amount) return null;
  if (!p.accountId) return "Choose where the prepayment goes, or clear the amount.";
  return { amount, method: p.method, account_id: p.accountId };
}

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";
const THIRD = "col-span-1 min-w-0 sm:col-span-2";

/** The last line of a new work order: money the customer pays now. Method and cashbox show once there is an amount. */
export default function Prepayment({ value, onChange, currency }: { value: Prepay; onChange: (f: (p: Prepay) => Prepay) => void; currency?: string }) {
  const [accounts, setAccounts] = useState<PayAccount[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [here, setHere] = useState<string | null>(null);   // the location a new job gets: its own cashbox comes first
  const load = useCallback(() => {
    setFailed(false);
    api.get<{ items: PayAccount[] }>("/cash/accounts").then((r) => setAccounts(r.items || [])).catch(() => setFailed(true));
  }, []);
  useEffect(load, [load]);
  useEffect(() => {
    api.get<{ items?: { id: string; active?: boolean }[] }>("/staff/locations").then((r) => setHere((r.items || []).find((l) => l.active !== false)?.id || null)).catch(() => { /* only decides which cashbox is offered first */ });
  }, []);

  const on = value.bad || Number(value.amount) !== 0;
  const setAccount = useCallback((accountId: string) => onChange((p) => ({ ...p, accountId })), [onChange]);
  const none = !!accounts && !accountsFor(accounts, value.method).length;
  const symbol = currencySymbol() + symbolGap(currencySymbol());
  const picker = accounts && <AccountPicker id="prepay-account" accounts={accounts} paymentOption={value.method} locationId={here} value={value.accountId} onChange={setAccount}
    onCreated={(a) => setAccounts((cur) => [...(cur || []), a])} selectClassName={INPUT} />;

  return (
    <div data-field="prepay" className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-6">
      {/* The box stays the same element when the rest appears, so the cursor stays in it. */}
      <div className={THIRD}>
        {on && <label htmlFor="prepay-amount" className={LABEL}>{currency ? `Amount (${currency})` : "Amount"}</label>}
        <div className="relative">
          <span aria-hidden className={`pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 whitespace-pre text-sm max-sm:text-base ${on ? "text-ink-primary" : "text-ink-tertiary"}`}>{symbol}</span>
          <input id="prepay-amount" type="number" inputMode="decimal" min={0} step="any" placeholder="0" aria-label={on ? undefined : "Prepayment amount"} aria-describedby="prepay-note"
            value={value.amount} onFocus={selectOnFocus} onWheel={(e) => e.currentTarget.blur() /* scrolling the form must not change the money */} onChange={(e) => { const { value: amount, validity } = e.target; onChange((p) => ({ ...p, amount, bad: !!validity?.badInput })); }}
            style={{ paddingLeft: `calc(.8rem + ${symbol.length}ch)` }} className={`${INPUT} tabular-nums`} />
        </div>
      </div>
      {on && <div className={THIRD}>
        <label htmlFor="prepay-method" className={LABEL}>Method</label>
        <TeklySelect id="prepay-method" value={value.method} onChange={(e) => { const method = e.target.value as PaymentOption; onChange((p) => ({ ...p, method, accountId: "" })); }} className={INPUT}>
          <option value="cash">Cash</option><option value="cashless">Cashless / UPI</option><option value="card">Card</option></TeklySelect>
      </div>}
      {on && (none ? <div className="col-span-full">{picker}</div>
        : <div className="col-span-full min-w-0 sm:col-span-2">
          <label htmlFor="prepay-account" className={LABEL}>Goes into</label>
          {picker || (failed ? <ControlButton className="max-sm:h-11" onClick={load}>Couldn't load, try again</ControlButton>
            : <input id="prepay-account" readOnly value="Loading…" className={INPUT} />)}
        </div>)}
      <p id="prepay-note" className={`text-label text-ink-tertiary ${on ? "col-span-full" : "col-span-1 self-center sm:col-span-4"}`}>
        {on ? "Recorded when you create the work order. It comes off the total." : "Optional. Money the customer pays now."}</p>
    </div>
  );
}
