import { humanize } from "../../lib/humanize";
import { useEffect, useRef, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { promptDialog } from "../../lib/dialog";
import ControlButton from "../../components/ControlButton";
import { useVisibleInterval } from "../../hooks/useVisibleInterval";
import { useMe } from "../../context/Me";
import { NO_CUSTOMER } from "../../lib/noCustomer";
import { statusPill } from "../orders/look";
import { Bar, Panel, Stat, STRIP, TEXT_BTN, hm } from "./parts";
import { clockName, isJob, liveSec, pauseJob, startJob, useClockChanged, type ClockEntry } from "../../lib/jobClock";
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
  can_open?: boolean;      // false: only a line on it is mine, and my role shows my own jobs only
};
// `orders` holds the first jobs only (most urgent first); `orders_total` counts them all.
type Work = { today_seconds: number; week_seconds: number; running?: ClockEntry[]; paused?: ClockEntry[]; lines: MyLine[]; orders: BayOrder[]; orders_total?: number };
type Entry = { id: string; can_open?: boolean; order_id?: string | null; order_number?: string; task_title?: string | null; line_description?: string; category?: string; duration_min?: number; started_at?: string; state?: string; shared?: boolean; disputed?: boolean; dispute_note?: string };

const hoursText = (h?: number) => hm((h || 0) * 60);
/** What an entry was for; the server's word for a kind of time ("admin") reads as a word. */
const entryName = (e: Entry) => e.order_number || e.task_title || humanize(e.category || "time");

/** A job's name and item: opens it, or just says it when the role can't open that job. */
function JobLink({ to, children }: { to: string | null; children: React.ReactNode }) {
  const cls = "min-w-0 flex-1 basis-0";
  return to ? <Link to={to} className={`group ${cls}`}>{children}</Link> : <div className={cls}>{children}</div>;
}

export default function MyWorkHub() {
  const [w, setW] = useState<Work | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [flash, setFlashRaw] = useState("");
  const [flashErr, setFlashErr] = useState(false);
  const [loadErr, setLoadErr] = useState(false);
  const setFlash = (m: string) => { setFlashErr(false); setFlashRaw(m); };
  const fail = (m: string) => { setFlashErr(true); setFlashRaw(m); };
  const [auditFor, setAuditFor] = useState<string | null>(null);
  const [audit, setAudit] = useState<any[]>([]);
  const [openChecklist, setOpenChecklist] = useState<string | null>(null);

  const { me, can } = useMe();
  const mine = me?.id;
  const loadedAt = useRef(Date.now());
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 15000); return () => clearInterval(t); }, []);   // running times keep counting

  const asked = useRef(0), have = useRef(false);
  const load = useCallback(async (quiet = false) => {
    if (!mine) return;
    const n = ++asked.current;      // a slow refresh never lands on what was loaded after it
    try {
      const [mw, es] = await Promise.all([
        api.get<Work>("/timeclock/my-work"),
        // Only my own: without the name a manager gets the whole team's.
        api.get<any>(`/timeclock/entries?limit=20&employee_id=${encodeURIComponent(mine)}`),
      ]);
      if (n !== asked.current) return;
      have.current = true; setLoadErr(false); loadedAt.current = Date.now(); setW(mw); setEntries((es.items || es || []).slice(0, 20));
    } catch (e: any) { if (n !== asked.current) return; if (!have.current) setLoadErr(true); else if (!quiet) fail(e.message || "Could not load"); }
  }, [mine]);
  const reload = useCallback(() => { load(true); }, [load]);
  useVisibleInterval(reload, 60000, !!mine);      // now, then every minute: the totals and the jobs stay right while the page is left open
  useClockChanged(reload);     // also paused or resumed from the clock at the top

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
    try { const r = await api.patch<any>(`/orders/${o.order_id}/status`, { status: o.next_status }); void autoPrintIfClosed(o.order_id, r); setFlash(`${o.order_number} moved to ${o.next_label}`); load(); }
    catch (e: any) { fail(e.message || "Could not advance"); }  // surfaces 409 gate messages (checklist/comment/payment)
  }
  async function dispute(e: Entry) {
    const note = await promptDialog("What's wrong with these hours? Your note shows on the timesheet.", { title: "Dispute these hours", confirmLabel: "Send", defaultValue: e.dispute_note || "" });
    if (note === null) return;
    try { const r = await api.post<{ told?: number }>(`/timeclock/entries/${e.id}/dispute`, { note }); setFlash(r?.told ? "Sent to your manager" : "Marked as disputed on the timesheet"); load(); }
    catch (err: any) { fail(err.message || "Could not flag"); }
  }
  async function showAudit(id: string) {
    if (auditFor === id) { setAuditFor(null); return; }
    try { const r = await api.get<any>(`/timeclock/entries/${id}/audit`); setAudit(r.items || []); setAuditFor(id); }
    catch (e: any) { fail(e.message || "Could not load history"); }
  }

  const jobs = w?.orders_total ?? (w?.orders || []).length;
  const since = (Date.now() - loadedAt.current) / 1000;
  const running = w?.running || [], paused = w?.paused || [];
  const openJob = (id: string) => `/orders?open=${encodeURIComponent(id)}`;
  return (
    <Shell title="My work">
      <div className="flex-1 overflow-y-auto p-4 sm:p-6">
      <div className="space-y-4">
        {flash && <p role={flashErr ? "alert" : "status"} className={`text-label font-medium ${flashErr ? "text-rose-700" : "text-emerald-700"}`}>{flash}</p>}

        <div className={`${STRIP} grid-cols-2 lg:grid-cols-[2fr_1fr_1fr]`}>
          <div className="min-w-0 bg-white px-4 pb-3.5 pt-3 max-lg:col-span-2 max-sm:px-3">
            <span className="block text-label text-ink-tertiary">On the clock</span>
            {!running.length && !paused.length && <span className="mt-0.5 block text-lg font-semibold text-ink-primary">{w ? "Not clocked in" : "\u00a0"}</span>}
            {running.map((e) => (
              <div key={e.id} className="mt-1 flex min-h-[34px] items-center gap-3">
                <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
                <span className="min-w-0 truncate text-sm font-medium text-ink-primary">{clockName(e)}</span>
                <span className="text-sm tabular-nums text-emerald-700">{hm(liveSec(e, { running }, since) / 60)}</span>
                <ControlButton onClick={() => stop(e)} className="ml-auto max-sm:h-11">{isJob(e) ? "Pause" : "Stop"}</ControlButton>
              </div>
            ))}
            {paused.map((e) => (
              <div key={e.id} className="mt-1 flex min-h-[34px] items-center gap-3">
                <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-slate-300" />
                <span className="min-w-0 truncate text-sm font-medium text-ink-primary">{clockName(e)}</span>
                <span className="text-sm text-ink-tertiary">Paused</span>
                <ControlButton onClick={() => resume(e)} className="ml-auto max-sm:h-11">Resume</ControlButton>
              </div>
            ))}
          </div>
          <Stat label="Today" value={w ? hm(w.today_seconds / 60) : "\u00a0"} note="On jobs" />
          <Stat label="This week" value={w ? hm(w.week_seconds / 60) : "\u00a0"} note="On jobs" />
        </div>

        <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
        <Panel title="My bay" note={w ? `${jobs} job${jobs === 1 ? "" : "s"}` : undefined}>
          {!w ? <p className="p-4 text-sm text-ink-tertiary">{loadErr ? <>Couldn't load your jobs. <button onClick={reload} className="font-medium text-primary underline">Try again</button></> : "Loading your jobs…"}</p>
            : w.orders.length === 0 ? <EmptyState size="section" icon={<M n="engineering" c="text-lg" />} title="No open jobs for you" body="Work orders given to you show here." />
            : (
            <div className="divide-y divide-hairline">
              {w.orders.map((o) => (
                <article key={o.order_id} aria-label={o.order_number || "Job"} className="px-4 py-3.5">
                  <div className="flex flex-wrap items-start gap-x-2.5 gap-y-3">
                    <JobLink to={o.can_open === false ? null : openJob(o.order_id)}>
                      <span className={`block truncate text-sm font-medium group-hover:underline ${o.client ? "text-ink-primary" : "text-ink-secondary"}`}>{o.client || NO_CUSTOMER}</span>
                      <span className="mt-0.5 block truncate text-label text-ink-secondary"><span className={`font-medium tabular-nums ${o.can_open === false ? "text-ink-primary" : "text-primary"}`}>{o.order_number}</span>{o.device && <span className="ml-2">{o.device}</span>}</span>
                    </JobLink>
                    <span className="flex shrink-0 items-center sm:h-[34px]">{statusPill(o.status, { name: o.status_label, color: o.status_color || undefined }, true)}</span>
                    {o.next_status && o.can_open !== false && can("can_edit_tickets") && <ControlButton onClick={() => advance(o)} className="max-sm:h-11 max-sm:w-full">Move to {o.next_label}</ControlButton>}
                  </div>

                  {o.lines.length > 0 && <ul className="mt-2.5">
                    {o.lines.map((l) => {
                      const booked = l.booked_hours || 0, actual = l.actual_hours || 0, over = booked > 0 && actual > booked;
                      return (
                        <li key={l.line_id} className="flex min-h-[46px] items-center gap-4 border-t border-hairline py-1.5">
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm text-ink-primary">{l.description || "Service"}</p>
                            <p className={`text-xs tabular-nums ${over ? "font-medium text-rose-700" : "text-ink-tertiary"}`}>{booked ? `${hoursText(actual)} of ${hoursText(booked)} booked` : actual ? hoursText(actual) : "No time yet"}</p>
                          </div>
                          {booked > 0 && <Bar className="w-24 max-sm:hidden" parts={[{ share: actual / booked, cls: over ? "bg-rose-500" : "bg-emerald-500" }]} />}
                          {l.running
                            ? <span className="inline-flex h-[34px] shrink-0 items-center gap-1.5 text-sm font-medium text-emerald-700"><span aria-hidden className="h-2 w-2 rounded-full bg-emerald-500" />Running</span>
                            : <ControlButton onClick={() => clockIn(l)} aria-label={`Clock in on ${l.description || "service"}, ${o.order_number}`} className="max-sm:h-11" icon={<M n="play_arrow" c="text-base text-emerald-700" />}>Clock in</ControlButton>}
                        </li>
                      );
                    })}
                  </ul>}

                  {o.checklist_total > 0 && o.can_open !== false && (
                    <div className="border-t border-hairline pt-1.5">
                      <button onClick={() => setOpenChecklist(openChecklist === o.order_id ? null : o.order_id)} aria-expanded={openChecklist === o.order_id}
                        className="hit44 group flex h-[34px] w-full items-center gap-3 text-label text-ink-secondary">
                        <span className="tabular-nums group-hover:text-primary">{o.checklist_done} of {o.checklist_total} checks</span>
                        <Bar className="flex-1" parts={[{ share: o.checklist_done / o.checklist_total, cls: "bg-emerald-500" }]} />
                        <M n={openChecklist === o.order_id ? "expand_less" : "expand_more"} c="text-base text-ink-tertiary" />
                      </button>
                      {openChecklist === o.order_id && <BayChecklist orderId={o.order_id} onChange={load} />}
                    </div>
                  )}
                </article>
              ))}
              {jobs > w.orders.length && (
                <p className="px-4 py-3 text-label text-ink-tertiary">Showing your {w.orders.length} most urgent jobs. The other {jobs - w.orders.length} are in <Link to="/orders" className="font-medium text-primary hover:underline">Work orders</Link>.</p>
              )}
            </div>
          )}
        </Panel>

        <Panel title="My recent time">
          {w && entries.length === 0 ? <EmptyState size="section" icon={<M n="history" c="text-lg" />} title="No time logged yet" body="Clock in on a job and it shows here." /> : (
            <ul className="divide-y divide-hairline">
              {entries.map((e) => (
                <li key={e.id} className="px-4 py-3">
                  <div className="flex items-baseline gap-3">
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink-primary">{e.order_id && e.can_open !== false ? <Link to={openJob(e.order_id)} className="text-primary hover:underline">{entryName(e)}</Link> : entryName(e)}{e.line_description && <span className="font-normal text-ink-secondary"> {e.line_description}</span>}</span>
                    <span className="shrink-0 text-sm font-medium tabular-nums text-ink-primary">{hm(e.duration_min)}</span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <span className="min-w-0 flex-1 text-xs text-ink-tertiary">{[fmtServerTime(e.started_at), e.shared && "Shared time", humanize(e.state)].filter(Boolean).join(" · ")}{e.disputed && <span className="font-medium text-amber-800"> · Disputed</span>}</span>
                    <button onClick={() => showAudit(e.id)} aria-expanded={auditFor === e.id} className={TEXT_BTN}>History</button>
                    {!e.disputed && e.state !== "void" && <button onClick={() => dispute(e)} className={TEXT_BTN}>Dispute</button>}
                  </div>
                  {auditFor === e.id && (
                    <ul className="mt-2 space-y-1.5 border-t border-hairline pt-2 text-xs text-ink-tertiary">
                      {audit.length === 0 ? <li>No changes.</li> : audit.map((a, i) => (
                        <li key={i}><span className="font-medium text-ink-secondary">{auditLine(a)}</span> by {a.actor}, {fmtServerTime(a.at)}</li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Panel>
        </div>
      </div>
      </div>
    </Shell>
  );
}
