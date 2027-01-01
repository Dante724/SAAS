// Record a processor's deposit: what it was made of, what was kept back, what landed in the bank.
import { useEffect, useRef, useState } from "react";
import Dialog from "../../components/Dialog";
import ControlButton from "../../components/ControlButton";
import DateField from "../../components/DateField";
import { api, idempotencyKey } from "../../api/client";
import { INPUT, LABEL } from "../orders/jobSheet";
import { money } from "../orders/types";
import { BODY, HEAD, LoadFailed, TABLE } from "../../components/Sheet";
import { Panel } from "../timesheets/parts";
import { useMe } from "../../context/Me";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { fmtDay } from "../../lib/serverTime";

export default function PayoutDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [gross, setGross] = useState(""), [fee, setFee] = useState(""), [reference, setReference] = useState(""), [day, setDay] = useState("");
  const [err, setErr] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const sending = useRef(false);
  // One key for this payout until it goes through: a retry after a failure is recorded once.
  const key = useRef(idempotencyKey());
  const g = Number(gross), f = fee.trim() ? Number(fee) : 0;
  async function save() {
    if (sending.current) return;
    if (!gross.trim() || !(g > 0)) { setErr("Enter the card and online sales in this deposit."); return; }
    if (!(f >= 0) || f > g) { setErr("The fee can't be more than the sales."); return; }
    sending.current = true; setBusy(true); setErr(null);
    try {
      await api.postOnce("/finance/payouts", { gross_amount: g, fee_amount: f, reference: reference.trim() || undefined, payout_date: day || undefined }, key.current);
      onSaved();
    } catch (e: any) { setErr(`The payout wasn't recorded. ${e?.message || "Try again."}`); }
    finally { sending.current = false; setBusy(false); }
  }
  return (
    <Dialog size="form" title="Record payout" sub="A deposit from your card or online payments company." onClose={onClose}
      footer={<><ControlButton variant="main" onClick={save} busy={busy}>Record payout</ControlButton><ControlButton onClick={onClose}>Cancel</ControlButton></>}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="grid grid-cols-2 gap-3">
          <label><span className={LABEL}>Sales in this deposit</span><input autoFocus type="number" inputMode="decimal" min="0" step="0.01" value={gross} onChange={(e) => setGross(e.target.value)} className={`${INPUT} tabular-nums`} placeholder="0.00" /></label>
          <label><span className={LABEL}>Fee kept back</span><input type="number" inputMode="decimal" min="0" step="0.01" value={fee} onChange={(e) => setFee(e.target.value)} className={`${INPUT} tabular-nums`} placeholder="0.00" /></label>
        </div>
        <div><span className={LABEL}>Date</span><DateField mode="date" value={day} onChange={setDay} placeholder="Today" /></div>
        <label className="block"><span className={LABEL}>Reference</span><input value={reference} onChange={(e) => setReference(e.target.value)} maxLength={200} className={INPUT} placeholder="Payout ID from your statement" /></label>
        <p className="flex justify-between border-t border-hairline pt-3 text-sm"><span className="text-ink-secondary">Lands in the bank</span><span className="font-semibold tabular-nums text-ink-primary">{money(g > 0 && f >= 0 && f <= g ? g - f : 0, undefined, true)}</span></p>
        {err && <p role="alert" className="text-label text-rose-600">{err}</p>}
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}

type Payout = { id: string; payout_date?: string | null; gross_amount: number; fee_amount: number; net_amount: number; reference?: string | null };

/** What has been recorded, newest first, so a wrong one can be found and deleted. */
export function Payouts({ tick, onChanged }: { /** Changes when one was recorded. */ tick: number; onChanged: () => void }) {
  const { can } = useMe();
  const [rows, setRows] = useState<Payout[] | null>(null), [failed, setFailed] = useState(false);
  const load = () => api.get<{ items: Payout[] }>("/finance/payouts?limit=200").then((r) => { setRows(r.items || []); setFailed(false); }).catch(() => setFailed(true));
  useEffect(() => { void load(); }, [tick]); // eslint-disable-line react-hooks/exhaustive-deps
  async function remove(p: Payout) {
    if (!(await confirmDialog(`Delete the payout of ${money(p.net_amount, undefined, true)} from ${fmtDay(p.payout_date) || "no date"}?`, { title: "Delete payout", confirmLabel: "Delete" }))) return;
    try { await api.del(`/finance/payouts/${p.id}`); await load(); onChanged(); }
    catch (e: any) { alertDialog(e?.message || "The payout wasn't deleted."); }
  }
  if (!failed && !rows?.length) return null;   // none recorded: the page's first button says how
  const mayDelete = can("can_delete_transactions");
  return (
    <Panel title="Payouts">
      {failed ? <LoadFailed what="the payouts" onRetry={load} className="px-4 py-4" /> : (
        <div className="sheet-table sheet-tight overflow-x-auto">
          <table className={`${TABLE} phone-rows sm:min-w-[620px]`}>
            <thead><tr className={HEAD}><th>Date</th><th>Reference</th><th className="text-right">Sales</th><th className="text-right">Fee</th><th className="text-right">Into the bank</th>{mayDelete && <th><span className="sr-only">Actions</span></th>}</tr></thead>
            <tbody className={BODY}>
              {rows!.map((p) => (
                <tr key={p.id}>
                  <td className="p-main whitespace-nowrap font-medium text-ink-primary">{fmtDay(p.payout_date) || "—"}</td>
                  <td className="p-sub">{p.reference || "—"}</td>
                  <td className="p-none text-right tabular-nums">{money(p.gross_amount)}</td>
                  <td data-label="Fee" className="p-side text-right tabular-nums">{money(p.fee_amount)}</td>
                  <td className="p-amt whitespace-nowrap text-right font-medium tabular-nums text-ink-primary">{money(p.net_amount)}</td>
                  {mayDelete && <td className="p-act text-right"><button type="button" onClick={() => remove(p)} className="hit44 text-label font-medium text-rose-600 hover:underline">Delete</button></td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
