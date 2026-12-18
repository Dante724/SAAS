import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button";
import { Field, Input, Select } from "../../components/Field";
import { needsPermission } from "../../components/permissionText";
import { api, idempotencyKey } from "../../api/client";
import { dialogLook } from "../../lib/dialog";
import { currencySymbol } from "../orders/types";

/* Payroll calculation › an open row › "Add bonus or penalty": one manual bonus or penalty for the
   month on screen (POST /payroll/adjustment). A type the role may not add stays in the list,
   greyed, with the reason under it. When the server refuses (a month already confirmed or paid,
   your own pay), its sentence shows here and the dialog stays open. */

export type AdjustKind = "bonus" | "penalty";
export const NO_BONUS = needsPermission("Create bonuses", "Adding a bonus");
export const NO_PENALTY = needsPermission("Create penalties", "Adding a penalty");

export default function AdjustmentDialog({ employeeId, name, month, mayBonus, mayPenalty, onDone, onClose }: {
  employeeId: string; name: string; month: string; mayBonus: boolean; mayPenalty: boolean;
  onDone: () => void; onClose: () => void;
}) {
  const [kind, setKind] = useState<AdjustKind>(mayBonus ? "bonus" : "penalty");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Enter submits the form even while the button is disabled: the ref stops a second send, and
  // one key per open dialog makes a retry after a timeout come back as the same entry.
  const busyRef = useRef(false);
  const key = useRef(idempotencyKey());
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  async function save() {
    if (busyRef.current) return;
    const n = Number(amount);
    if (!(n > 0)) { setErr("Enter an amount above zero."); return; }
    busyRef.current = true; setBusy(true); setErr(null);
    try {
      await api.postOnce("/payroll/adjustment", { employee_id: employeeId, kind, amount: n, note: note.trim() || undefined, month }, key.current);
      onDone();
    } catch (e: any) {
      setErr(e?.message || "Couldn't add it. Try again.");
      key.current = idempotencyKey();   // refused: a changed retry is a new request
      busyRef.current = false; setBusy(false);
    }
  }

  const { overlay, scrim, card, footer } = dialogLook;
  const title = `Add a bonus or penalty for ${name}`;
  const lock = !mayBonus ? NO_BONUS : !mayPenalty ? NO_PENALTY : null;
  return (
    <div className={overlay}>
      <div className={scrim} aria-hidden="true" onClick={onClose} />
      <div className={card} role="dialog" aria-modal="true" aria-labelledby="pay-adjust-title">
        <h3 id="pay-adjust-title" className="text-sm font-semibold text-ink-primary">{title}</h3>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <Field label="Type" htmlFor="pay-adjust-kind" hint={lock}>
            <Select id="pay-adjust-kind" value={kind} onChange={(e) => setKind(e.target.value as AdjustKind)}>
              <option value="bonus" disabled={!mayBonus}>Bonus</option>
              <option value="penalty" disabled={!mayPenalty}>Penalty</option>
            </Select>
          </Field>
          <Field label={`Amount (${currencySymbol()})`} htmlFor="pay-adjust-amount">
            <Input id="pay-adjust-amount" type="number" min={0} step="0.01" inputMode="decimal" autoFocus
              className="tabular-nums" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </Field>
          <Field label="Reason" htmlFor="pay-adjust-note">
            <Input id="pay-adjust-note" maxLength={200} placeholder={kind === "bonus" ? "Like: great reviews this month" : "Like: late three times"}
              value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
        </form>
        {err && <p role="alert" className="rounded-xl text-xs px-3 py-2 border bg-rose-50 border-rose-100 text-rose-700">{err}</p>}
        <div className={footer}>
          <Button variant="primary" onClick={() => void save()} busy={busy}>{busy ? "Adding…" : kind === "bonus" ? "Add bonus" : "Add penalty"}</Button>
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </div>
    </div>
  );
}
