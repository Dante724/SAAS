import { useEffect, useState } from "react";
import { buttonClass } from "../../components/Button";
import Dialog from "../../components/Dialog";
import { api } from "../../api/client";

export type MergeItem = { id: string; name: string; number?: string | null; owner_name?: string | null };
type Preview = { jobs: number; other_records: number; fills: string[]; different_owners: boolean };

// Join items that are really one: pick the one to keep, see what moves, merge. It can be undone.
export default function MergeItemsDialog({ items, onClose, onMerged }: { items: MergeItem[]; onClose: () => void; onMerged: (logId: string) => void }) {
  const [keep, setKeep] = useState(items[0].id);
  const [p, setP] = useState<Preview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const body = { target_id: keep, source_ids: items.filter((x) => x.id !== keep).map((x) => x.id) };
  useEffect(() => {
    let live = true;
    setP(null); setErr("");
    api.post<Preview>("/assets/merge/preview", body).then((r) => { if (live) setP(r); })
      .catch((e: any) => { if (live) setErr(e?.message || "Couldn't check these items. Try again."); });
    return () => { live = false; };
  }, [keep]);   // eslint-disable-line react-hooks/exhaustive-deps
  async function merge() {
    setBusy(true); setErr("");
    try { onMerged((await api.post<{ merge_log_id: string }>("/assets/merge", body)).merge_log_id); }
    catch (e: any) { setErr(e?.message || "Couldn't merge. Nothing was changed."); setBusy(false); }
  }
  return (
    <Dialog title={`Merge ${items.length} items`} label="Merge items" sub="All jobs and history move to the item you keep."
      onClose={busy ? () => {} : onClose}
      footer={<>
        <button onClick={merge} disabled={busy || !p} className={buttonClass("primary", "md")}>{busy ? "Merging…" : "Merge"}</button>
        <button onClick={onClose} disabled={busy} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
      <div className="space-y-4 text-sm">
        <fieldset className="space-y-1.5">
          <legend className="mb-1.5 text-xs font-medium text-ink-secondary">Keep this one</legend>
          {items.map((x) => (
            <label key={x.id} className={`flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 ${keep === x.id ? "border-primary/40 bg-primary/5" : "border-slate-200 hover:bg-slate-50"}`}>
              <input type="radio" name="keep" checked={keep === x.id} onChange={() => setKeep(x.id)} disabled={busy} className="accent-primary" />
              <span className="min-w-0"><span className="block truncate font-semibold text-ink-primary">{x.name}</span>
                <span className="block truncate text-xs text-ink-tertiary">{[x.number, x.owner_name].filter(Boolean).join(" · ")}</span></span>
            </label>
          ))}
        </fieldset>
        {!p && !err && <p className="text-xs text-ink-tertiary">Checking what moves…</p>}
        {p && <p className="text-xs text-ink-secondary">{p.jobs} job{p.jobs === 1 ? "" : "s"} will move. Empty details are filled in from the others, and their old numbers still find this item. You can undo this.</p>}
        {p?.different_owners && <p className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">These items have different owners. The owner of the item you keep stays.</p>}
        {err && <p role="alert" className="text-xs font-semibold text-status-overdue-ink">{err}</p>}
      </div>
    </Dialog>
  );
}
