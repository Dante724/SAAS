import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { PayAccount } from "../../components/AccountPicker";
import { buttonClass } from "../../components/Button";
import TeklySelect from "../../components/TeklySelect";

const NO_MONEY = "none";
const FIELD = "glass-input rounded-xl px-3 py-2 text-sm";

/** Add credit to a customer. It always asks which cashbox the money went into: without that the
 *  customer had credit no cashbox had received, and the drawer came up over at closing. */
export default function AddCredit({ clientId, onAdded, onCancel }: { clientId: string; onAdded: () => void | Promise<unknown>; onCancel: () => void }) {
  const [amount, setAmount] = useState("");
  const [into, setInto] = useState("");
  const [accounts, setAccounts] = useState<PayAccount[]>([]);
  const [listed, setListed] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<{ items: PayAccount[] }>("/cash/accounts").then((r) => setAccounts(r.items || [])).catch(() => setListed(false));
  }, []);

  async function add() {
    const n = Number(amount);
    if (!amount || isNaN(n) || n <= 0) { setErr("Enter an amount greater than 0."); return; }
    if (!into) { setErr("Choose where the money went."); return; }
    setBusy(true); setErr(null);
    try {
      await api.post(`/clients/${clientId}/balance`, { kind: "advance", amount: n, note: "Advance / credit", account_id: into === NO_MONEY ? null : into });
      await onAdded();
    } catch (e: any) { setErr(e.message || "Couldn't add the credit. Check the amount and try again."); setBusy(false); }
  }

  return (
    <form className="w-full space-y-2" onSubmit={(e) => { e.preventDefault(); add(); }}
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onCancel(); } }}>
      <div className="flex flex-wrap items-center gap-2">
        <input autoFocus aria-label="Credit amount" value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" placeholder="Amount" className={`${FIELD} w-28 tabular-nums`} />
        <TeklySelect aria-label="Where the money went" value={into} onChange={(e) => setInto(e.target.value)} className={`${FIELD} flex-1 min-w-[11rem]`}>
          <option value="" disabled>Where did the money go?</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.name || "Cashbox"}</option>)}
          <option value={NO_MONEY}>No money received</option>
        </TeklySelect>
      </div>
      {into === NO_MONEY && <p className="text-xs text-ink-tertiary">They can spend this credit in the shop. It can't be paid out.</p>}
      {!listed && <p className="text-xs text-ink-tertiary">The cashboxes didn't load. To record money received, ask someone who takes payments.</p>}
      {err && <p role="alert" className="text-xs text-rose-600">{err}</p>}
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy} className={buttonClass("primary", "md")}>Add</button>
        <button type="button" onClick={onCancel} className="h-9 px-3 rounded-xl text-xs font-semibold text-ink-tertiary hover:text-ink-primary">Cancel</button>
      </div>
    </form>
  );
}
