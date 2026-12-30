import { Fragment, useEffect, useState } from "react";
import { theadRowClass } from "../../components/Table";
import { api } from "../../api/client";
import Button from "../../components/Button";
import EmptyState from "../../components/EmptyState";
import Shell, { M } from "../../components/Shell";
import { useMe } from "../../context/Me";
import { loadFailed, showNotice } from "../../lib/notice";
import AllChanges from "./AllChanges";
import { knownShopTz, useShopTz } from "../../lib/shopTime";

// The one Activity log: bulk changes (with Undo) on top, then All changes (every change to every
// record, which used to be a report in Reports). P2-01: the Activity log of bulk changes. One row per run ("Changed status to Ready on 38 work
// orders"), a link that shows the rows it changed, and Undo while the 24-hour window is open.
// Everyone sees their own runs; people who may manage settings see the whole shop's.

export type Run = {
  id: string; title: string; action: string; count: number; skipped_count: number; silent: boolean;
  actor_name?: string | null; created_at: string | null; undoable: boolean; undo_until: string | null;
  can_undo: boolean; undo_blocked_reason: string | null; undone_at: string | null; undone_by_name?: string | null;
  undo_result?: { restored: number; skipped: { id: string; reason: string }[]; message: string } | null;
};
type Row = {
  entity_id: string; label: string; client_name?: string | null; old_label?: string | null; new_label?: string | null;
  outcome: "done" | "skipped"; reason?: string | null; undo_outcome?: string | null; undo_reason?: string | null;
};

const FIRST = 5;   // bulk changes shown before "Show all"

// On the shop's clock (like All changes below), not this computer's; the computer's until the
// shop's timezone has loaded.
const when = (iso: string | null) => {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return "";
  const tz = knownShopTz();
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", ...(tz ? { timeZone: tz } : {}) });
};

export function runNote(r: Run): string {
  if (r.undone_at) return `Undone${r.undone_by_name ? ` by ${r.undone_by_name}` : ""}${r.undo_result ? `: ${r.undo_result.message}` : ""}`;
  if (r.can_undo && r.undo_until) return `Undo possible until ${when(r.undo_until)}`;
  return r.undo_blocked_reason || "";
}

export default function ActivityLogPage() {
  const { can } = useMe();
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [open, setOpen] = useState<Record<string, Row[] | "loading">>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [allRuns, setAllRuns] = useState(false);
  useShopTz();   // re-render with the shop's clock once its timezone has loaded

  const load = () => api.get<{ items: Run[] }>("/bulk-runs?limit=100").then((r) => setRuns(r.items || [])).catch((e) => { setRuns([]); loadFailed("the activity log")(e); });
  useEffect(() => { load(); }, []);

  function toggle(id: string) {
    if (open[id]) { setOpen((o) => { const n = { ...o }; delete n[id]; return n; }); return; }
    setOpen((o) => ({ ...o, [id]: "loading" }));
    api.get<{ rows: Row[] }>(`/bulk-runs/${id}`).then((r) => setOpen((o) => ({ ...o, [id]: r.rows || [] })))
      .catch((e) => { setOpen((o) => { const n = { ...o }; delete n[id]; return n; }); loadFailed("the rows")(e); });
  }
  async function undo(r: Run) {
    setBusy(r.id);
    try {
      const res = await api.post<{ message: string }>(`/bulk-runs/${r.id}/undo`, {});
      showNotice(res.message);
      setOpen((o) => { const n = { ...o }; delete n[r.id]; return n; });
      await load();
    } catch (e: any) { showNotice(e?.message || "Couldn't undo the change."); }
    finally { setBusy(null); }
  }

  return (
    <Shell title="Activity log">
      <div className="flex-1 overflow-y-auto p-6 space-y-4">
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card">
          <div className="px-5 py-4 border-b border-slate-100 flex items-center gap-3">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-ink-primary">Bulk changes</h2>
              <p className="text-xs text-ink-tertiary">Changes made to many work orders at once. Undo is possible for 24 hours.</p>
            </div>
          </div>
          {runs === null && <p className="px-5 py-6 text-xs text-ink-tertiary">Loading…</p>}
          {runs && runs.length === 0 && <EmptyState size="section" icon={<M n="history" c="text-lg" />} title="No bulk changes yet." />}
          {runs && runs.length > 0 && (
            <ul className="divide-y divide-slate-100" aria-label="Bulk changes">
              {(allRuns ? runs : runs.slice(0, FIRST)).map((r) => {
                const rows = open[r.id];
                return (
                  <li key={r.id} className="px-5 py-3.5" data-testid="run">
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <p className="text-sm font-semibold text-ink-primary">{r.title}
                          {r.skipped_count > 0 && <span className="font-medium text-ink-tertiary"> · {r.skipped_count} skipped</span>}
                          {r.silent && <span className="ml-2 align-middle px-1.5 py-0.5 rounded-md bg-slate-100 text-xs font-medium text-ink-secondary">No customer messages</span>}
                        </p>
                        <p className="text-xs text-ink-tertiary">{[r.actor_name, when(r.created_at)].filter(Boolean).join(" · ")}{runNote(r) && <> · <span className={r.undone_at ? "text-ink-secondary" : ""}>{runNote(r)}</span></>}</p>
                        {(r.count + r.skipped_count) > 0 && (
                          <button onClick={() => toggle(r.id)} aria-expanded={!!rows} className="text-xs font-semibold text-primary hover:underline">
                            {rows ? "Hide the rows" : `Show the ${r.count + r.skipped_count} row${r.count + r.skipped_count === 1 ? "" : "s"}`}
                          </button>
                        )}
                      </div>
                      {r.undoable || r.undo_blocked_reason ? (
                        <Button size="sm" variant="secondary" icon={<M n="undo" c="text-sm" />} disabled={!r.can_undo} busy={busy === r.id}
                          title={r.can_undo ? undefined : (r.undo_blocked_reason || undefined)} onClick={() => undo(r)}>Undo</Button>
                      ) : null}
                    </div>
                    {rows === "loading" && <p className="mt-2 text-xs text-ink-tertiary">Loading the rows…</p>}
                    {Array.isArray(rows) && (
                      <div className="mt-3 rounded-xl border border-slate-200 overflow-hidden">
                        <table className="w-full text-xs">
                          <thead><tr className={theadRowClass}>
                            <th className="text-left font-semibold px-3 py-2">Work order</th><th className="text-left font-semibold px-3 py-2">Customer</th>
                            <th className="text-left font-semibold px-3 py-2">Before</th><th className="text-left font-semibold px-3 py-2">After</th>
                            <th className="text-left font-semibold px-3 py-2">Result</th></tr></thead>
                          <tbody className="divide-y divide-slate-100">
                            {rows.map((x) => (
                              <Fragment key={x.entity_id}>
                                <tr>
                                  <td className="px-3 py-2 font-medium text-primary tabular-nums">{x.label}</td>
                                  <td className="px-3 py-2 text-ink-secondary">{x.client_name || "—"}</td>
                                  <td className="px-3 py-2 text-ink-secondary">{x.old_label || "—"}</td>
                                  <td className="px-3 py-2 text-ink-primary">{x.outcome === "done" ? (x.new_label || "—") : "—"}</td>
                                  <td className="px-3 py-2 text-ink-secondary">
                                    {x.outcome === "skipped" ? <>Skipped: {x.reason}</> : x.undo_outcome === "restored" ? "Changed, then undone" : x.undo_outcome === "skipped" ? <>Changed; not undone: {x.undo_reason}</> : "Changed"}
                                  </td>
                                </tr>
                              </Fragment>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {runs && runs.length > FIRST && (
            <div className="px-5 py-3 border-t border-slate-100">
              <button type="button" onClick={() => setAllRuns((v) => !v)} aria-expanded={allRuns} className="text-xs font-semibold text-primary hover:underline">
                {allRuns ? "Show fewer" : `Show all ${runs.length} bulk changes`}
              </button>
            </div>
          )}
        </div>
        {can("can_view_reports") && <AllChanges />}
      </div>
    </Shell>
  );
}
