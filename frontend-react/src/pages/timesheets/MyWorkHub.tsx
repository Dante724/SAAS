import { humanize } from "../../lib/humanize";
import { buttonClass } from "../../components/Button";
import { useEffect, useState, useCallback } from "react";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { promptDialog } from "../../lib/dialog";
import { clockName, isJob, pauseJob, startJob, useClockChanged, type ClockEntry } from "../../lib/jobClock";
import { fmtServerTime } from "../../lib/serverTime";
import BayChecklist from "./BayChecklist";
import { autoPrintIfClosed } from "../../lib/autoPrint";
import { auditLine } from "../../lib/auditLine";

// 144az — the technician's own shop-floor view: live job timer, today/week clocked hours,
// my assigned open service lines (booked vs actual + one-tap clock-in), and my recent time
// entries with a dispute flag. Backend: /timeclock/my-work, /start, /stop, /entries,
// /entries/{id}/dispute, /entries/{id}/audit.
type MyLine = { order_id: string; order_number?: string; line_id: string; description?: string; booked_hours?: number; actual_hours?: number; running?: boolean };
type BayOrder = {
  order_id: string; order_number?: string;
  status: string; status_label?: string; status_color?: string | null;
  next_status?: string | null; next_label?: string | null;
  checklist_done: number; checklist_total: number;
  client?: string | null; device?: string | null; lines: MyLine[];
};
// `orders` holds the first jobs only (most urgent first); `orders_total` counts them all.
type Work = { today_seconds: number; week_seconds: number; running?: ClockEntry[]; paused?: ClockEntry[]; lines: MyLine[]; orders: BayOrder[]; orders_total?: number };
type Entry = { id: string; order_number?: string; line_description?: string; category?: string; duration_min?: number; started_at?: string; state?: string; shared?: boolean; disputed?: boolean; dispute_note?: string };

const hm = (s: number) => { const m = Math.floor((s || 0) / 60); return `${Math.floor(m / 60)}h ${m % 60}m`; };
const hmMin = (min?: number) => { const m = Math.round(min || 0); return `${Math.floor(m / 60)}h ${m % 60}m`; };

export default function MyWorkHub() {
  const [w, setW] = useState<Work | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [flash, setFlashRaw] = useState("");
  const [flashErr, setFlashErr] = useState(false);
  const setFlash = (m: string) => { setFlashErr(false); setFlashRaw(m); };
  const fail = (m: string) => { setFlashErr(true); setFlashRaw(m); };
  const [auditFor, setAuditFor] = useState<string | null>(null);
  const [audit, setAudit] = useState<any[]>([]);
  const [openChecklist, setOpenChecklist] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [mw, es] = await Promise.all([
        api.get<Work>("/timeclock/my-work"),
        api.get<any>("/timeclock/entries?limit=20"),
      ]);
      setW(mw); setEntries((es.items || es || []).slice(0, 20));
    } catch (e: any) { fail(e.message || "Could not load"); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useClockChanged(load);     // also paused or resumed from the clock at the top

  async function clockIn(l: MyLine) {
    try { const m = await startJob({ order_id: l.order_id, order_line_id: l.line_id }, l.order_number || l.description || "the job"); if (m) setFlash(m); }
    catch (e: any) { fail(e.message || "Could not start"); }
  }
  async function resume(e: ClockEntry) {
    try { const m = await startJob({ order_id: e.order_id, order_line_id: e.order_line_id, task_id: e.task_id }, clockName(e)); if (m) setFlash(m); }
    catch (err: any) { fail(err.message || "Could not start"); }
  }
  async function stop(e: ClockEntry) {
    try {
      if (isJob(e)) await pauseJob(e.id); else { await api.post(`/timeclock/entries/${e.id}/stop`, {}); load(); }
      setFlash(isJob(e) ? `Paused ${clockName(e)}` : "Timer stopped");
    }
    catch (e: any) { fail(e.message || "Could not stop"); }
  }
  async function advance(o: BayOrder) {
    if (!o.next_status) return;
    try { const r = await api.patch<any>(`/orders/${o.order_id}/status`, { status: o.next_status }); void autoPrintIfClosed(o.order_id, r); setFlash(`${o.order_number} → ${o.next_label}`); load(); }
    catch (e: any) { fail(e.message || "Could not advance"); }  // surfaces 409 gate messages (checklist/comment/payment)
  }
  async function dispute(e: Entry) {
    const note = await promptDialog("What's wrong with these hours?", { defaultValue: e.dispute_note || "" });
    if (note === null) return;
    try { await api.post(`/timeclock/entries/${e.id}/dispute`, { note }); setFlash("Flagged for your manager"); load(); }
    catch (err: any) { fail(err.message || "Could not flag"); }
  }
  async function showAudit(id: string) {
    if (auditFor === id) { setAuditFor(null); return; }
    try { const r = await api.get<any>(`/timeclock/entries/${id}/audit`); setAudit(r.items || []); setAuditFor(id); }
    catch (e: any) { fail(e.message || "Could not load history"); }
  }

  const card = "bg-white rounded-2xl border border-slate-200/90 shadow-sm";
  const jobs = w?.orders_total ?? (w?.orders || []).length;
  return (
    <Shell title="My work">
      <div className="flex-1 overflow-y-auto p-6">
      <div className="space-y-5">
        {flash && <div role={flashErr ? "alert" : "status"} className={`text-xs font-semibold rounded-lg px-3 py-2 border ${flashErr ? "text-rose-700 bg-rose-50 border-rose-200" : "text-emerald-700 bg-emerald-50 border-emerald-200"}`}>{flash}</div>}

        {/* live timer + totals */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className={`${card} p-4`}>
            <div className="text-xs font-semibold text-ink-tertiary">On the clock</div>
            {(w?.running || []).map((e) => (
              <div key={e.id} className="mt-1 flex items-center justify-between gap-2">
                <span className="min-w-0 flex items-center gap-1.5 text-sm font-semibold text-emerald-700"><span className="shrink-0 w-2 h-2 rounded-full bg-emerald-500 animate-pulse" /><span className="truncate">{clockName(e)}</span></span>
                <button onClick={() => stop(e)} className={buttonClass("success", "sm")}>{isJob(e) ? "Pause" : "Stop"}</button>
              </div>
            ))}
            {!w?.running?.length && <div className="mt-1 text-sm text-ink-tertiary">Not clocked in</div>}
            {(w?.paused || []).map((e) => (
              <div key={e.id} className="mt-1 flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-sm text-ink-secondary">{clockName(e)} · Paused</span>
                <button onClick={() => resume(e)} className={buttonClass("secondary", "sm")}>Resume</button>
              </div>
            ))}
          </div>
          <div className={`${card} p-4`}><div className="text-xs font-semibold text-ink-tertiary">Today</div><div className="mt-1 text-xl font-semibold tabular-nums text-ink-primary">{hm(w?.today_seconds || 0)}</div></div>
          <div className={`${card} p-4`}><div className="text-xs font-semibold text-ink-tertiary">This week</div><div className="mt-1 text-xl font-semibold tabular-nums text-ink-primary">{hm(w?.week_seconds || 0)}</div></div>
        </div>

        {/* my bay — one card per job: status + one-tap advance + checklist + clock-in */}
        <div className={card}>
          <div className="px-4 py-2.5 border-b border-slate-200 flex items-center gap-2"><M n="engineering" c="text-primary text-sm" /><h3 className="text-xs font-semibold text-ink-primary">My bay</h3><span className="ml-auto text-xs text-ink-tertiary font-semibold">{jobs} job{jobs === 1 ? "" : "s"}</span></div>
          {(w?.orders || []).length === 0 ? (
            <p className="p-4 text-xs text-ink-tertiary">Nothing assigned to you on open work orders.</p>
          ) : (
            <div className="divide-y divide-slate-100">
              {w!.orders.map((o) => {
                const pct = o.checklist_total > 0 ? Math.round((o.checklist_done / o.checklist_total) * 100) : 0;
                return (
                  <div key={o.order_id} className="p-3.5 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-ink-primary font-mono">{o.order_number}</span>
                          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-xs font-semibold text-white" style={{ backgroundColor: o.status_color || "#64748b" }}>{o.status_label}</span>
                        </div>
                        <div className="text-xs text-ink-tertiary truncate">{[o.client, o.device].filter(Boolean).join(" · ") || "—"}</div>
                      </div>
                      {o.next_status
                        ? <button onClick={() => advance(o)} className="hit44 flex-none flex items-center gap-1 px-2.5 min-h-8 py-1 rounded-xl text-xs font-semibold text-white bg-primary hover:opacity-90 shadow-clay-sm"><M n="arrow_forward" c="text-sm" />{o.next_label}</button>
                        : <span className="flex-none text-xs font-semibold text-ink-tertiary ">Final</span>}
                    </div>

                    {o.checklist_total > 0 && (
                      <>
                        <button onClick={() => setOpenChecklist(openChecklist === o.order_id ? null : o.order_id)}
                          className="w-full flex items-center gap-2 group" aria-expanded={openChecklist === o.order_id}>
                          <div className="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden"><div className="h-full rounded-full bg-emerald-500" style={{ width: `${pct}%` }} /></div>
                          <span className="text-xs font-semibold text-ink-tertiary tabular-nums flex-none group-hover:text-primary">{o.checklist_done}/{o.checklist_total} checks</span>
                          <M n={openChecklist === o.order_id ? "expand_less" : "expand_more"} c="text-[14px] text-ink-tertiary group-hover:text-primary" />
                        </button>
                        {openChecklist === o.order_id && (
                          <div className="rounded-xl bg-slate-50/70 border border-slate-200/70 p-2.5">
                            <BayChecklist orderId={o.order_id} onChange={load} />
                          </div>
                        )}
                      </>
                    )}

                    <div className="space-y-1">
                      {o.lines.map((l) => {
                        const eff = (l.booked_hours || 0) > 0 && (l.actual_hours || 0) > 0 ? Math.round((l.booked_hours! / l.actual_hours!) * 100) : null;
                        return (
                          <div key={l.line_id} className="flex items-center justify-between gap-2 rounded-lg bg-slate-50/60 px-2.5 py-1.5">
                            <div className="min-w-0">
                              <div className="text-xs font-semibold text-ink-primary truncate">{l.description || "Service"}</div>
                              <div className="text-xs text-ink-tertiary tabular-nums">booked {l.booked_hours || 0}h · actual {l.actual_hours || 0}h{eff !== null ? ` · ${eff}%` : ""}</div>
                            </div>
                            {l.running
                              ? <span className="flex-none flex items-center gap-1 text-xs font-semibold text-emerald-700"><span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />running</span>
                              : <button onClick={() => clockIn(l)} className="flex-none flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-semibold text-emerald-700 border border-emerald-200 hover:bg-emerald-50"><M n="play_arrow" c="text-[12px]" />clock in</button>}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
              {jobs > w!.orders.length && (
                <p className="p-3.5 text-xs text-ink-tertiary">Showing your {w!.orders.length} most urgent jobs. The other {jobs - w!.orders.length} are in Work orders.</p>
              )}
            </div>
          )}
        </div>

        {/* my recent entries + dispute */}
        <div className={card}>
          <div className="px-4 py-2.5 border-b border-slate-200 flex items-center gap-2"><M n="history" c="text-primary text-sm" /><h3 className="text-xs font-semibold text-ink-primary">My recent time</h3></div>
          {entries.length === 0 ? <EmptyState size="section" icon={<M n="history" c="text-lg" />} title="No time logged yet." /> : (
            <div className="divide-y divide-slate-100">
              {entries.map((e) => (
                <div key={e.id} className="p-3.5">
                  <div className="flex items-center justify-between">
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-ink-primary truncate">{e.order_number || e.category || "time"}{e.line_description ? ` · ${e.line_description}` : ""}</div>
                      <div className="text-xs text-ink-tertiary tabular-nums">{hmMin(e.duration_min)}{e.shared ? " · Shared time" : ""} · {humanize(e.state)}{e.disputed ? " · Disputed" : ""}</div>
                    </div>
                    <div className="flex items-center gap-2 flex-none">
                      <button onClick={() => showAudit(e.id)} className="text-xs font-semibold text-ink-secondary hover:text-primary">History</button>
                      {!e.disputed && e.state !== "void" && <button onClick={() => dispute(e)} className="text-xs font-semibold text-amber-700 hover:text-amber-800">Dispute</button>}
                    </div>
                  </div>
                  {auditFor === e.id && (
                    <div className="mt-2 ml-1 border-l-2 border-slate-200 pl-3 space-y-1">
                      {audit.length === 0 ? <div className="text-xs text-ink-tertiary">No history.</div> : audit.map((a, i) => (
                        <div key={i} className="text-xs text-ink-tertiary tabular-nums">
                          <b className="text-ink-secondary">{auditLine(a)}</b> · {a.actor} · {fmtServerTime(a.at)}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
      </div>
    </Shell>
  );
}
