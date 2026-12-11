import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import Button from "../../components/Button";
import { M } from "../../components/Shell";

// P2-03: the main undo. Right after a bulk change the result stays on screen with "Undo" until it is
// closed or another bulk change replaces it. The 24-hour undo in the Activity log is the safety net.

export type UndoRun = { runId: string; message: string; undoable: boolean };
type UndoResult = { restored: number; skipped: { id: string; reason: string }[]; message: string };

export default function UndoBar({ run, onClose, onUndone }: { run: UndoRun; onClose: () => void; onUndone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function undo() {
    setBusy(true); setErr(null);
    try {
      const r = await api.post<UndoResult>(`/bulk-runs/${run.runId}/undo`, {});
      setDone(r.message); onUndone();
    } catch (e: any) { setErr(e?.message || "Couldn't undo the change."); }
    finally { setBusy(false); }
  }

  return (
    <div role="status" aria-live="polite" className="fixed bottom-5 left-1/2 -translate-x-1/2 z-[120] w-[min(640px,calc(100vw-2rem))] bg-ink-primary text-white rounded-xl shadow-menu px-4 py-3 flex items-center gap-3 text-xs" data-testid="undo-bar">
      <M n={done ? "undo" : "check_circle"} c="text-sm text-white/80" />
      <span className="font-medium min-w-0 flex-1">{done || err || run.message}</span>
      {!done && run.undoable && (
        <Button size="sm" variant="secondary" busy={busy} onClick={undo} className="!bg-white !text-ink-primary !border-white">Undo</Button>
      )}
      <Link to="/activity" className="font-semibold text-white/80 hover:text-white underline-offset-2 hover:underline whitespace-nowrap">Activity log</Link>
      <button onClick={onClose} aria-label="Close" className="w-7 h-7 grid place-items-center rounded-lg text-white/70 hover:text-white hover:bg-white/10"><M n="close" c="text-sm" /></button>
    </div>
  );
}
