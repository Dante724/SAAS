import { useRef, useState } from "react";
import Button from "../../components/Button";
import { Field, Input, Select } from "../../components/Field";
import { api, idempotencyKey } from "../../api/client";
import Dialog from "../../components/Dialog";
import { currencySymbol } from "../orders/types";

/* Payroll calculation › an open row › "Add bonus or penalty": one manual bonus or penalty for the
   month on screen (POST /payroll/adjustment). A type the role may not add is left out of the
   list (like Orderry). When the server refuses (a month already confirmed or paid,
   your own pay), its sentence shows here and the dialog stays open. */

export type AdjustKind = "bonus" | "penalty";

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

  const title = `Add a bonus or penalty for ${name}`;
  return (
    <Dialog size="sm" title={title} onClose={onClose}
      footer={<>
        <Button variant="primary" onClick={() => void save()} busy={busy}>{busy ? "Adding…" : kind === "bonus" ? "Add bonus" : "Add penalty"}</Button>
        <Button onClick={onClose}>Cancel</Button>
      </>}>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <Field label="Type" htmlFor="pay-adjust-kind">
            <Select id="pay-adjust-kind" value={kind} onChange={(e) => setKind(e.target.value as AdjustKind)}>
              {mayBonus && <option value="bonus">Bonus</option>}
              {mayPenalty && <option value="penalty">Penalty</option>}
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
    </Dialog>
  );
}
