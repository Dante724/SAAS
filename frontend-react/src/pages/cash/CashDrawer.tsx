// 144bc: the cash drawer (shift). It belongs to one location: the chosen cashbox's, else the branch
// picked at the top, else the shop's first one.
import { useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import Dialog from "../../components/Dialog";
import ControlButton from "../../components/ControlButton";
import { Badge } from "../../components/Card";
import { LoadFailed } from "../../components/Sheet";
import { api, getLocationScope, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import { INPUT, LABEL } from "../orders/jobSheet";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { Panel } from "../timesheets/parts";
import DenomCountModal from "./DenomCountModal";
import ShiftHistoryModal from "./ShiftHistoryModal";

type Movement = { direction: string; amount: number; note: string };
type Shift = { open: boolean; id?: string; opening_float?: number; opened_by?: string | null;
               opened_at?: string | null; movements?: Movement[] };

export default function CashDrawer({ sym, currencyCode, locationId, onMoved }: { sym?: string; currencyCode?: string; locationId?: string | null; onMoved?: () => void }) {
  const { can } = useMe();
  const [places, setPlaces] = useState<{ id: string; name?: string }[] | null>(null);
  const [shift, setShift] = useState<Shift | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState<null | "open" | "close">(null);
  const [moving, setMoving] = useState<null | "in" | "out">(null);
  const [history, setHistory] = useState(false);
  const loc = locationId || getLocationScope() || places?.[0]?.id || "";
  const at = useRef(loc); at.current = loc;

  async function load(id: string) {
    if (!id) return;
    try { const s = await api.get<Shift>(`/finance/shifts/current?location_id=${encodeURIComponent(id)}`); if (at.current === id) { setShift(s); setFailed(false); } }
    catch { if (at.current === id) { setShift(null); setFailed(true); } }
  }
  const loadPlaces = () => api.get<{ items: { id: string; name?: string }[] }>("/staff/locations")
    .then((r) => setPlaces(r.items || [])).catch(() => { setPlaces([]); if (!at.current) setFailed(true); });
  useEffect(() => { loadPlaces(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setShift(null); load(loc); }, [loc]); // eslint-disable-line react-hooks/exhaustive-deps
  const retry = () => { setFailed(false); loadPlaces(); load(loc); };

  async function doOpen(denoms: Record<string, number>, total: number) {
    setBusy(true);
    try {
      await api.post("/finance/shifts/open",
        Object.keys(denoms).length ? { location_id: loc, denoms } : { location_id: loc, opening_float: total });
      setCount(null); await load(loc);
    } catch (e: any) { await alertDialog(e?.message || "Could not open the drawer"); } finally { setBusy(false); }
  }

  async function doClose(denoms: Record<string, number>, total: number) {
    if (!shift?.id) return;
    // A closed drawer can't be opened again, so an empty count is asked about first.
    if (total === 0 && !(await confirmDialog("You counted nothing in the drawer. Close it with no cash in it?", { title: "Close with no cash?", confirmLabel: "Close drawer" }))) return;
    setBusy(true);
    try {
      const r = await api.post<any>(`/finance/shifts/${shift.id}/close`,
        Object.keys(denoms).length ? { denoms } : { closing_float: total });
      setCount(null);
      if (r.expected_cash != null) {
        const d = r.discrepancy as number;
        if (d === 0) {
          await alertDialog(`You counted ${money(total, sym)}, exactly what was expected.`, "Drawer balanced");
        } else {
          let msg = `Expected ${money(r.expected_cash, sym)}, you counted ${money(total, sym)}. That is ${money(Math.abs(d), sym)} ${d > 0 ? "over" : "short"}.`;
          const n = r.explanation?.movements?.length;
          if (n) msg += `\n\nThere ${n === 1 ? "was 1 pay-in or pay-out" : `were ${n} pay-ins and pay-outs`} while it was open. Check their notes first.`;
          await alertDialog(msg, `Drawer closed, ${d > 0 ? "over" : "short"}`);
        }
      } else {
        await alertDialog("Drawer closed. A manager will review the count.", "Closed");
      }
      await load(loc);
    } catch (e: any) { await alertDialog(e?.message || "Could not close the drawer"); } finally { setBusy(false); }
  }

  if (failed) return <Panel title="Cash drawer"><LoadFailed what="the cash drawer" onRetry={retry} className="px-4 py-4" /></Panel>;
  if (!shift) return null;

  const where = (places?.length || 0) > 1 ? places!.find((p) => p.id === loc)?.name : undefined;
  const moves = shift.movements || [];
  const net = moves.reduce((s, m) => s + (m.direction === "in" ? m.amount : -m.amount), 0);
  const mayUse = can("can_view_cashbox");
  return (
    <section aria-label="Cash drawer" className="rounded-lg bg-white shadow-control">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3">
        <div className="min-w-0 flex-1 max-sm:basis-full">
          <h2 className="flex flex-wrap items-center gap-2 text-base font-semibold text-ink-primary">{shift.open ? "Drawer open" : "Cash drawer closed"}
            {shift.open && <Badge tone="success" size="sm" dot>Open</Badge>}{where && <span className="text-label font-normal text-ink-tertiary">{where}</span>}</h2>
          <p className="text-label text-ink-tertiary">{shift.open ? <>Opened with {money(shift.opening_float, sym)}{shift.opened_by ? ` by ${shift.opened_by}` : ""}</> : "Open the drawer to start taking cash and tracking the till."}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {shift.open ? (<>
            {mayUse && <ControlButton variant="main" onClick={() => setCount("close")} disabled={busy} icon={<M n="lock" c="text-base" />}>Close drawer</ControlButton>}
            {mayUse && <ControlButton onClick={() => setMoving("in")} disabled={busy} icon={<M n="add" c="text-base text-emerald-700" />}>Pay in</ControlButton>}
            {mayUse && can("can_create_expenses") && <ControlButton onClick={() => setMoving("out")} disabled={busy} icon={<M n="remove" c="text-base text-rose-600" />}>Pay out</ControlButton>}
          </>) : mayUse && <ControlButton variant="main" onClick={() => setCount("open")} disabled={busy || !loc} icon={<M n="lock_open" c="text-base" />}>Open drawer</ControlButton>}
          {can("can_view_finance") && <ControlButton onClick={() => setHistory(true)} icon={<M n="history" c="text-base text-ink-tertiary" />}>History</ControlButton>}
        </div>
      </div>
      {shift.open && moves.length > 0 && (
        <ul className="divide-y divide-[rgb(var(--c-hairline))] border-t border-hairline text-sm">
          {moves.map((m, i) => (
            <li key={i} className="flex items-center justify-between gap-4 px-4 py-2">
              <span className="min-w-0 truncate text-ink-secondary">{m.direction === "in" ? "Pay in" : "Pay out"} · {m.note}</span>
              <span className={`font-medium tabular-nums ${m.direction === "in" ? "text-emerald-700" : "text-rose-600"}`}>{m.direction === "in" ? "+" : "−"}{money(m.amount, sym)}</span>
            </li>
          ))}
          <li className="flex items-center justify-between gap-4 px-4 py-2 font-medium text-ink-primary"><span>Net paid in and out</span><span className="tabular-nums">{net > 0 ? "+" : ""}{money(net, sym)}</span></li>
        </ul>
      )}
      {count && <DenomCountModal key={count} title={count === "open" ? "Open drawer: count the till" : "Close drawer: count the till"} currencyCode={currencyCode} sym={sym}
        confirmLabel={count === "open" ? "Open drawer" : "Close drawer"} busy={busy} onConfirm={count === "open" ? doOpen : doClose} onCancel={() => setCount(null)} />}
      {moving && shift.id && <MoveDialog shiftId={shift.id} direction={moving} sym={sym} onClose={() => setMoving(null)} onSaved={() => { setMoving(null); load(loc); onMoved?.(); }} />}
      {history && <ShiftHistoryModal sym={sym} locationId={loc} onClose={() => setHistory(false)} />}
    </section>
  );
}

/** Cash put into or taken out of the open drawer: how much, and why (it goes on the slip). */
function MoveDialog({ shiftId, direction, sym, onClose, onSaved }: { shiftId: string; direction: "in" | "out"; sym?: string; onClose: () => void; onSaved: () => void }) {
  const [amount, setAmount] = useState(""), [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const sending = useRef(false), key = useRef(idempotencyKey());
  const label = direction === "in" ? "Pay in" : "Pay out";
  async function save() {
    if (sending.current) return;
    const n = Number(amount);
    if (!(n > 0)) { setErr("Enter an amount above zero."); return; }
    if (!note.trim()) { setErr("Say what it was for. It goes on the slip."); return; }
    sending.current = true; setBusy(true); setErr(null);
    try { await api.postOnce(`/finance/shifts/${shiftId}/movement`, { direction, amount: n, note: note.trim() }, key.current); onSaved(); }
    catch (e: any) { setErr(e?.message || "It wasn't saved. Try again."); }
    finally { sending.current = false; setBusy(false); }
  }
  return (
    <Dialog size="form" title={label} sub={direction === "in" ? "Cash you put into the drawer." : "Cash you take out of the drawer."} onClose={onClose}
      footer={<><ControlButton variant="main" onClick={save} busy={busy}>{label}</ControlButton><ControlButton onClick={onClose}>Cancel</ControlButton></>}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <label className="block"><span className={LABEL}>Amount{sym ? ` (${sym})` : ""}</span><input autoFocus type="number" inputMode="decimal" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0.00" className={`${INPUT} tabular-nums`} /></label>
        <label className="block"><span className={LABEL}>Reason</span><input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder={direction === "in" ? "Like: change top-up" : "Like: bank run, supplier paid in cash"} className={INPUT} /></label>
        {err && <p role="alert" className="text-label text-rose-600">{err}</p>}
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}
