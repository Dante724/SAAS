import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import Button from "../../components/Button";
import { M } from "../../components/Shell";

// P2-02: every work-order bulk action opens this preview first. The server does a dry run with the
// same checks as the real run and nothing changes until "Change N work orders" is pressed:
//   "38 will change, 2 skipped (Already Ready)"  ·  "This will text 38 customers"
// "Change without messaging customers" turns off customer messages for this run only. Archiving
// more than the server's limit asks for the count to be typed back (confirm_count).

export type BulkAction = "set_status" | "assign" | "set_priority" | "create_invoice" | "group_invoice" | "archive" | "restore";

export type BulkRequest = {
  action: BulkAction;
  value?: string;
  title: string;            // "Set status to Ready", "Assign to Anna"
  reason?: string;          // a dropped status's cancellation reason
};

export type BulkPreviewResult = {
  will_change: number;
  total: number;
  skipped: { id: string; reason: string }[];
  skipped_by_reason: { reason: string; count: number }[];
  summary: string;
  messages: { customers: number; by_channel: Record<string, number>; text: string };
  refund?: { amount: number; jobs: number; text: string } | null;
  undoable: boolean;
  needs_confirm_count: boolean;
};

export type BulkRunResult = { ok?: boolean; updated: number; skipped: { id: string; reason: string }[]; message?: string; run_id?: string; undoable?: boolean; undo_until?: string | null };

const newKey = () => (globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`);
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export default function BulkPreview({ ids, req, onClose, onDone, labelOf = (id) => id.slice(0, 8) }: {
  ids: string[]; req: BulkRequest; onClose: () => void; onDone: (r: BulkRunResult) => void; labelOf?: (id: string) => string;
}) {
  const [p, setP] = useState<BulkPreviewResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [silent, setSilent] = useState(false);
  const [reason, setReason] = useState(req.reason || "");
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [showSkipped, setShowSkipped] = useState(false);
  const key = useMemo(newKey, []);            // one Idempotency-Key per opened preview: a double tap runs once
  const body = { order_ids: ids, action: req.action, value: req.value, reason: req.reason };

  useEffect(() => {
    api.post<BulkPreviewResult>("/orders/bulk/preview", body).then(setP).catch((e: any) => setErr(e?.message || "Couldn't check the selected work orders."));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const isArchive = req.action === "archive";
  const countOk = !p?.needs_confirm_count || typed.trim() === String(ids.length);
  const blocked = !p ? "Checking…" : p.will_change === 0 ? "Nothing to change: every selected work order is skipped." : !countOk ? `Type ${ids.length} to confirm.` : null;

  async function run() {
    if (!p || blocked) return;
    setBusy(true); setErr(null);
    try {
      const r = await api.postOnce<BulkRunResult>("/orders/bulk", {
        ...body, silent, reason: isArchive ? reason : req.reason,
        confirm_count: p.needs_confirm_count ? Number(typed.trim()) : undefined, refund: isArchive ? true : undefined,
      }, key);
      onDone(r);
    } catch (e: any) { setErr(e?.message || "Couldn't make the change. Nothing was changed."); setBusy(false); }
  }

  return (
    <div className="fixed inset-0 z-[150] flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-labelledby="bulk-preview-title">
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={() => !busy && onClose()} />
      <div className="relative bg-white rounded-2xl shadow-menu border border-slate-200 w-full max-w-md p-5 space-y-4">
        <div className="space-y-1">
          <h3 id="bulk-preview-title" className="text-sm font-semibold text-ink-primary">{req.title}</h3>
          <p className="text-xs text-ink-tertiary">{plural(ids.length, "work order")} selected</p>
        </div>

        {!p && !err && <p className="text-xs text-ink-tertiary" aria-live="polite">Checking the selected work orders…</p>}
        {p && (
          <div className="space-y-3">
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-3 space-y-1.5" data-testid="bulk-summary">
              <p className="text-sm font-semibold text-ink-primary tabular-nums">
                {p.will_change} will change{p.skipped.length ? <span className="font-medium text-ink-secondary">, {p.skipped.length} skipped</span> : null}
              </p>
              {p.skipped_by_reason.length > 0 && (
                <ul className="text-xs text-ink-secondary space-y-0.5">
                  {p.skipped_by_reason.slice(0, 3).map((s) => <li key={s.reason} className="flex gap-1.5"><span className="tabular-nums text-ink-tertiary">{s.count}×</span>{s.reason}</li>)}
                </ul>
              )}
              {p.skipped.length > 0 && (
                <button type="button" className="text-xs font-semibold text-primary hover:underline" onClick={() => setShowSkipped((v) => !v)} aria-expanded={showSkipped}>
                  {showSkipped ? "Hide skipped" : `Show the ${plural(p.skipped.length, "skipped one")}`}
                </button>
              )}
              {showSkipped && (
                <ul className="max-h-32 overflow-y-auto text-2xs text-ink-tertiary space-y-0.5">
                  {p.skipped.map((s) => <li key={s.id} className="truncate">{labelOf(s.id)} · {s.reason}</li>)}
                </ul>
              )}
            </div>

            {p.messages.customers > 0 && (
              <div className="space-y-2">
                <p className={`flex items-start gap-2 text-xs ${silent ? "text-ink-tertiary line-through" : "text-ink-primary font-medium"}`} data-testid="bulk-messages">
                  <M n="send" c="text-sm text-ink-tertiary" />{p.messages.text}
                </p>
                <label className="flex items-center gap-2 text-xs text-ink-secondary cursor-pointer select-none">
                  <input type="checkbox" className="accent-primary" checked={silent} onChange={(e) => setSilent(e.target.checked)} />
                  Change without messaging customers
                </label>
              </div>
            )}

            {p.refund && (
              <p className="flex items-start gap-2 text-xs text-ink-primary font-medium" data-testid="bulk-refund">
                <M n="payments" c="text-sm text-ink-tertiary" />{p.refund.text}
              </p>
            )}

            {isArchive && (
              <label className="block space-y-1"><span className="text-2xs font-semibold text-ink-secondary">Reason (optional)</span>
                <input value={reason} onChange={(e) => setReason(e.target.value)} className="glass-input w-full rounded-xl px-3 py-2 text-sm" placeholder="Why are they being archived?" />
              </label>
            )}

            {p.needs_confirm_count && (
              <label className="block space-y-1"><span className="text-2xs font-semibold text-ink-secondary">Type {ids.length} to confirm</span>
                <input value={typed} onChange={(e) => setTyped(e.target.value)} inputMode="numeric" autoFocus className="glass-input w-full rounded-xl px-3 py-2 text-sm tabular-nums" aria-label={`Type ${ids.length} to confirm`} />
              </label>
            )}

            <p className="flex items-center gap-1.5 text-2xs text-ink-tertiary">
              <M n={p.undoable ? "undo" : "lock"} c="text-xs" />
              {p.undoable ? "You can undo this for 24 hours." : p.refund ? "This can't be undone, because it gives money back. Check the list before you go on." : "This can't be undone. Check the list before you go on."}
            </p>
          </div>
        )}
        {err && <p role="alert" className="text-xs text-status-overdue-ink">{err}</p>}

        <div className="flex flex-wrap items-center gap-2">
          <Button variant={isArchive ? "dangerSolid" : "primary"} disabled={!!blocked} busy={busy} onClick={run} title={blocked || undefined}>
            {p ? (isArchive ? `Archive ${plural(p.will_change, "work order")}` : `Change ${plural(p.will_change, "work order")}`) : "Change"}
          </Button>
          <Button variant="secondary" disabled={busy} onClick={onClose}>Cancel</Button>
          {blocked && p && <span className="text-2xs text-ink-tertiary">{blocked}</span>}
        </div>
      </div>
    </div>
  );
}
