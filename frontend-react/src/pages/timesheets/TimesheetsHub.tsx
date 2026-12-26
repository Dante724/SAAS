import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import PageSummary from "../../components/PageSummary";
import { useEffect, useRef, useState } from "react";
import { useMe } from "../../context/Me";
import { useVisibleInterval } from "../../hooks/useVisibleInterval";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import DateField from "../../components/DateField";
import { api } from "../../api/client";
import { money } from "../orders/types";
import { confirmDialog } from "../../lib/dialog";
import { isoDate, isoDateTimeLocal } from "../../lib/localDate";
import { EmployeeHours } from "../company/CompanyHub";
import { fmtServerTime } from "../../lib/serverTime";
import { loadFailed } from "../../lib/notice";
import { buttonClass } from "../../components/Button";
import { theadRowClass } from "../../components/Table";
import NeedsReviewList, { flaggedFrom, type Flagged } from "./NeedsReviewList";
import PrintExportMenu from "./PrintExportMenu";
import { Badge } from "../../components/Card";
import { needsPermission } from "../../components/permissionText";

// QA 12-13 P2: shown greyed with the reason, not hidden, for someone whose role lacks them.
const NO_APPROVE = needsPermission("Approve staff hours", "Approving a range");
const NO_SHIFTS = needsPermission("Manage staff schedules and resources", "Adding shifts and absences");

// Timesheets — React port of legacy timesheets.js. Per-employee grid + approve,
// manual entry add/void/reopen, and a live "who's on the clock" roster.
// Endpoints: /timeclock/timesheet, /timesheet/approve, /entries(+/{id}, /reopen), /roster.
type Entry = {
  id: string; started_at?: string; ended_at?: string; order_number?: string; category?: string; duration_min?: number; billable?: boolean; state?: string; note?: string;
  // PR D: a Request is time the person logged or changed themself (or the API's), waiting for a manager.
  request?: boolean; request_reason?: string | null; created_by_name?: string | null; self_approved?: boolean;
  original_started_at?: string | null; original_ended_at?: string | null;
};
type Sheet = { total_hours?: number; straight_hours?: number; overtime_hours?: number; billable_sec?: number; utilization?: number; labor_cost?: number; entry_count?: number; approved_count?: number; entries?: Entry[] };

function weekAgo() { const d = new Date(); d.setDate(d.getDate() - 6); return isoDate(d); }
const today = () => isoDate();
const STATE_LABEL: Record<string, string> = { logged: "Logged", running: "Running", approved: "Approved", stopped: "Stopped" };
const hm = (min?: number) => { const m = Math.round(min || 0); return `${Math.floor(m / 60)}h ${m % 60}m`; };
// Hours as "Xh Ym" (0.0111h → "0h 1m"), never a long decimal. Negative values keep their sign.
const hrs = (h?: number | null) => { const v = Number(h) || 0; return `${v < 0 ? "-" : ""}${hm(Math.abs(v) * 60)}`; };
const clock = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");

/** The grey line under an entry: who added it, why, and what the clock said before a hand edit. */
export function entryNote(e: Entry): string {
  const bits: string[] = [];
  if (e.created_by_name) bits.push(`Added by ${e.created_by_name}`);
  else if (e.self_approved) bits.push("Self-approved");
  if (e.request_reason) bits.push(`"${e.request_reason}"`);
  const moved = e.original_started_at && (e.original_started_at !== e.started_at || e.original_ended_at !== e.ended_at);
  if (moved) bits.push(`Clock said ${clock(e.original_started_at)}–${clock(e.original_ended_at)}`);
  return bits.join(" · ");
}

/** Whose timesheet opens first: the signed-in person's own; the first in the list only if they
 *  aren't in it (an owner account with no staff row, say). */
export function defaultEmployee(emps: { id: string }[], meId?: string | null): string {
  if (meId && emps.some((e) => e.id === meId)) return meId;
  return emps[0]?.id || "";
}

export default function TimesheetsHub() {
  const { me, can } = useMe();
  const [topTab, setTopTab] = useState<"timesheet" | "hours">("timesheet");
  const [emps, setEmps] = useState<{ id: string; name: string }[]>([]);
  const [empId, setEmpId] = useState("");
  const [from, setFrom] = useState(weekAgo()); const [to, setTo] = useState(today());
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [roster, setRoster] = useState<any[]>([]);
  const [add, setAdd] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  // Build 73 (FE) — planned shifts/absences (WorkSchedule) + plan-vs-actual compare.
  const [sched, setSched] = useState<any[] | null>(null);
  const [cmp, setCmp] = useState<any | null>(null);
  const [addSched, setAddSched] = useState(false);
  // Decision 6: what a refused approval says needs a manager's review first (null = nothing).
  const [review, setReview] = useState<{ key: number; items: Flagged[] } | null>(null);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 1800); };

  useEffect(() => { api.get<any>("/staff/employees").then((r) => setEmps(r.items || r || [])).catch(loadFailed("the staff list")); }, []);
  // Open on the signed-in person (the server shows anyone their own time; someone else's only with
  // payroll rights). Until they pick someone, a late-arriving "me" still moves the default to them.
  const picked = useRef(false);
  useEffect(() => { if (!picked.current) setEmpId(defaultEmployee(emps, me?.id)); }, [emps, me?.id]);
  const pickEmp = (id: string) => { picked.current = true; setEmpId(id); };
  // Without payroll rights the server refuses anyone else's timesheet: list only themself.
  const mayViewOthers = can("can_manage_payroll");
  const mayApprove = can("can_approve_time");
  const mayPlan = can("can_manage_staff");
  const empChoices = !mayViewOthers && me?.id && emps.some((e) => e.id === me.id) ? emps.filter((e) => e.id === me.id) : emps;
  const load = () => { if (empId) api.get<Sheet>(`/timeclock/timesheet?employee_id=${empId}&date_from=${from}&date_to=${to}`).then(setSheet).catch(() => setSheet(null)); };
  const loadRoster = () => api.get<any>("/timeclock/roster").then((r) => setRoster(r.on_shift || [])).catch(() => setRoster([]));
  useEffect(() => { load(); }, [empId, from, to]);
  useVisibleInterval(loadRoster, 30000);
  const loadSched = () => {
    if (!empId) return;
    api.get<any>(`/schedules?employee_id=${empId}&date_from=${from}&date_to=${to}`).then((r) => setSched(r.items || [])).catch(() => setSched([]));
    api.get<any>(`/schedules/compare?employee_id=${empId}&date_from=${from}&date_to=${to}`).then(setCmp).catch(() => setCmp(null)); // compare is payroll-gated; null if denied
  };
  useEffect(() => { loadSched(); }, [empId, from, to]); // eslint-disable-line
  async function delSched(id: string) { try { await api.del(`/schedules/${id}`); loadSched(); } catch (e: any) { flash(e.message); } }

  async function approve() {
    try { await api.post("/timeclock/timesheet/approve", { employee_id: empId, date_from: from, date_to: to }); setReview(null); flash("Timesheet approved"); load(); }
    catch (e: any) { const f = flaggedFrom(e); if (f) setReview({ key: Date.now(), items: f }); else flash(e.message); }
  }
  useEffect(() => { setReview(null); }, [empId, from, to]);
  async function voidEntry(id: string) { if (!(await confirmDialog("Void this entry?", { danger: true, confirmLabel: "Void" }))) return; try { await api.del(`/timeclock/entries/${id}`); load(); } catch (e: any) { flash(e.message); } }
  async function reopen(id: string) { try { await api.post(`/timeclock/entries/${id}/reopen`, {}); load(); } catch (e: any) { flash(e.message); } }

  return (
    <Shell title="Timesheets">
      <Tabs label="Timesheet sections" className="px-6 pt-4" value={topTab} onChange={setTopTab}
        tabs={([["timesheet", "Timesheet"], ["hours", "Employee hours"]] as [typeof topTab, string][]).map(([id, label]) => ({ id, label }))} />
      {topTab === "hours" ? (
        <div className="flex-1 overflow-y-auto px-6 py-5"><EmployeeHours /></div>
      ) : (
      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
        {/* controls */}
        <div className="flex flex-wrap items-end gap-3">
          {/* 38px to line up with the date and employee boxes in this row. */}
          <button onClick={approve} disabled={!mayApprove} title={mayApprove ? undefined : NO_APPROVE} className={buttonClass("primary", "md", "!h-[38px]")}>Approve range</button>
          <button onClick={() => setAdd(true)} className={buttonClass("secondary", "md", "!h-[38px]")}><M n="add" c="text-sm" />Add entry</button>
          <PrintExportMenu from={from} to={to} onError={flash} />
          <div><label className="block text-[11px] font-bold text-ink-tertiary mb-1">Employee</label>
            <TeklySelect value={empId} onChange={(e) => pickEmp(e.target.value)} aria-label="Employee" className="glass-input rounded-lg px-3 py-2 text-sm font-semibold text-ink-primary">{empChoices.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
          <div><label className="block text-[11px] font-bold text-ink-tertiary mb-1">From</label><DateField mode="date" value={from} onChange={setFrom} className="w-40" /></div>
          <div><label className="block text-[11px] font-bold text-ink-tertiary mb-1">To</label><DateField mode="date" value={to} onChange={setTo} className="w-40" /></div>
        </div>

        {review && <NeedsReviewList key={review.key} items={review.items} onDone={() => { setReview(null); flash("All reviewed. Approve the range again."); load(); }} />}

        {/* summary */}
        <PageSummary stats={[
          { label: "Hours worked", value: hrs(sheet?.total_hours) },
          { label: "Regular / overtime", value: `${hrs(sheet?.straight_hours)} / ${hrs(sheet?.overtime_hours)}` },
          { label: "Charged to jobs", value: hm((sheet?.billable_sec || 0) / 60) },
          { label: "Share charged to jobs", value: (sheet?.total_hours || 0) > 0 ? `${Math.round((sheet?.utilization || 0) * 100)}%` : "—" },
          { label: "Labor cost", value: money(sheet?.labor_cost) },
        ]} />

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          {/* entries */}
          <div className="lg:col-span-2 bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="p-3.5 border-b border-slate-100 flex items-center justify-between"><span className="text-xs font-bold text-ink-primary ">Entries</span><span className="text-[11px] text-ink-tertiary">{sheet?.entry_count ?? 0} · {sheet?.approved_count ?? 0} approved</span></div>
            <table className="w-full text-left border-collapse text-xs">
              <thead><tr className={theadRowClass}><th className="text-left py-2.5 px-4">Started</th><th className="text-left py-2.5 px-4">For</th><th className="text-right py-2.5 px-4">Duration</th><th className="text-left py-2.5 px-4">State</th><th className="py-2.5 px-4"></th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {sheet == null && <SkeletonRows cols={5} />}
                {sheet?.entries?.length === 0 && <tr><td colSpan={5} className="py-6 text-center text-ink-tertiary">No entries in this range.</td></tr>}
                {sheet?.entries?.map((e) => (
                  <tr key={e.id} className="hover:bg-blue-50/30">
                    <td className="py-2.5 px-4 text-ink-secondary">{fmtServerTime(e.started_at) || "—"}</td>
                    <td className="py-2.5 px-4 font-semibold text-ink-primary">{e.order_number || e.category || "—"}{e.billable ? "" : <span className="ml-1 text-[11px] text-ink-tertiary">Not billable</span>}
                      {entryNote(e) && <div className="mt-0.5 text-2xs font-medium text-ink-tertiary">{entryNote(e)}</div>}</td>
                    <td className="py-2.5 px-4 text-right tabular-nums">{hm(e.duration_min)}</td>
                    <td className="py-2.5 px-4"><span className={`text-[11px]  font-bold px-1.5 py-0.5 rounded ${e.state === "approved" ? "bg-emerald-100 text-emerald-700" : e.state === "running" ? "bg-blue-100 text-primary" : "bg-slate-100 text-ink-secondary"}`}>{STATE_LABEL[e.state || "logged"] || (e.state ? e.state.charAt(0).toUpperCase() + e.state.slice(1).replace(/_/g, " ") : "")}</span>
                      {e.request && <Badge size="sm" className="ml-1.5">Request</Badge>}</td>
                    <td className="py-2.5 px-4 text-right whitespace-nowrap">{e.state === "approved" ? <button onClick={() => reopen(e.id)} className="text-primary font-semibold">Reopen</button> : <button onClick={() => voidEntry(e.id)} className="text-rose-600 font-semibold">Void</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* roster */}
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden h-fit">
            <div className="p-3.5 border-b border-slate-100 flex items-center gap-2"><span className="w-2 h-2 rounded-full bg-emerald-500" /><span className="text-xs font-bold text-ink-primary ">On the clock now</span></div>
            <div className="divide-y divide-slate-100">
              {roster.length === 0 && <div className="p-5 text-xs text-ink-tertiary">Nobody clocked in.</div>}
              {roster.map((r) => (
                <div key={r.employee_id} className="px-4 py-2.5 flex items-center justify-between text-xs">
                  <div><div className="font-bold text-ink-primary">{r.employee_name}</div><div className="text-[11px] text-ink-tertiary">{r.location_name}</div></div>
                  <span className="tabular-nums font-semibold text-emerald-700">{Math.floor((r.elapsed_sec || 0) / 3600)}h {Math.floor(((r.elapsed_sec || 0) % 3600) / 60)}m</span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Planned shifts (schedule) — the plan the clock-ins are measured against */}
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
          <div className="p-3.5 border-b border-slate-100 flex items-center justify-between">
            <div><span className="text-xs font-bold text-ink-primary ">Planned shifts</span><span className="text-[11px] text-ink-tertiary ml-2">what actual hours are measured against</span></div>
            <button onClick={() => setAddSched(true)} disabled={!mayPlan} title={mayPlan ? undefined : NO_SHIFTS}
              className="text-xs font-semibold text-primary flex items-center gap-1 disabled:text-ink-tertiary disabled:cursor-not-allowed"><M n="add" c="text-sm" />Add shift / absence</button>
          </div>
          {cmp && (
            <div className="grid grid-cols-3 divide-x divide-slate-100 border-b border-slate-100 text-center">
              <div className="py-3"><div className="text-[11px] font-bold text-ink-tertiary">Planned</div><div className="text-base font-bold text-ink-primary tabular-nums">{hrs(cmp.planned_hours)}</div></div>
              <div className="py-3"><div className="text-[11px] font-bold text-ink-tertiary">Actual</div><div className="text-base font-bold text-ink-primary tabular-nums">{hrs(cmp.actual_hours)}</div></div>
              <div className="py-3"><div className="text-[11px] font-bold text-ink-tertiary">Variance</div><div className={`text-base font-bold tabular-nums ${cmp.variance_hours < 0 ? "text-rose-600" : cmp.variance_hours > 0 ? "text-amber-600" : "text-emerald-600"}`}>{cmp.variance_hours > 0 ? "+" : ""}{hrs(cmp.variance_hours)}</div></div>
            </div>
          )}
          <div className="divide-y divide-slate-100 text-xs">
            {sched == null && <div className="p-5 text-ink-tertiary">Loading planned shifts…</div>}
            {sched?.length === 0 && <div className="p-6 text-center text-ink-tertiary">No planned shifts in this range. Add one to compare against actual hours.</div>}
            {sched?.map((w) => (
              <div key={w.id} className="px-4 py-2.5 flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <span className="tabular-nums text-ink-secondary w-28">{new Date(w.day).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}</span>
                  {w.kind === "shift"
                    ? <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-blue-50 text-primary border border-blue-200/60 tabular-nums">{w.start}–{w.end} · {hrs(w.planned_hours)}</span>
                    : <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-700 border border-amber-200/60 capitalize">{w.kind.replace(/_/g, " ")}</span>}
                  {w.note && <span className="text-ink-tertiary">{w.note}</span>}
                </div>
                <button aria-label="Remove" onClick={() => delSched(w.id)} title="Remove" className="text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>
              </div>
            ))}
          </div>
        </div>
      </div>
      )}
      {add && <ManualEntryDrawer employees={emps} defaultEmp={empId} onClose={() => setAdd(false)} onDone={() => { setAdd(false); load(); }} />}
      {addSched && <ScheduleDrawer employees={emps} defaultEmp={empId} onClose={() => setAddSched(false)} onDone={() => { setAddSched(false); loadSched(); }} />}
      {toast && <div className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-clay-drawer z-[70]">{toast}</div>}
    </Shell>
  );
}

function ManualEntryDrawer({ employees, defaultEmp, onClose, onDone }: { employees: { id: string; name: string }[]; defaultEmp: string; onClose: () => void; onDone: () => void }) {
  // QA 12-13 bug 27: a start of "now" ends in the future and is refused. Start the entry its
  // duration ago (so it ends now), and keep that true while the start hasn't been picked by hand.
  const ago = (min: number) => isoDateTimeLocal(new Date(Date.now() - (Number(min) || 0) * 60000));
  const [f, setF] = useState<any>({ employee_id: defaultEmp, category: "job", started_at: ago(60), duration_min: 60, billable: true, note: "", reason: "" });
  const startPicked = useRef(false);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: any) => setF((s: any) => {
    if (k === "started_at") startPicked.current = true;
    const next = { ...s, [k]: v };
    if (k === "duration_min" && !startPicked.current) next.started_at = ago(v);
    return next;
  });
  async function save() {
    if (!f.started_at) { setErr("Start time is required"); return; }
    setBusy(true); setErr(null);
    try { await api.post("/timeclock/entries", { employee_id: f.employee_id, category: f.category, started_at: new Date(f.started_at).toISOString(), duration_min: Number(f.duration_min) || 0, billable: f.billable, note: f.note || null, reason: f.reason.trim() || null }); onDone(); }
    catch (e: any) { setErr(e.message || "Could not add"); setBusy(false); }
  }
  const fld = "glass-input rounded-lg px-3 py-2 text-sm w-full";
  const lbl = "block text-[11px] font-bold text-ink-tertiary  mb-1";
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={onClose} />
      <div className="relative w-[460px] max-w-full bg-white h-full shadow-drawer flex flex-col">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-200"><h2 className="font-bold text-ink-primary">Add time entry</h2><button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary"><M n="close" c="text-base" /></button></div>
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          <div><label className={lbl}>Employee</label><TeklySelect value={f.employee_id} onChange={(e) => set("employee_id", e.target.value)} className={fld}>{employees.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
          <div className="grid grid-cols-2 gap-3">
            <div><label className={lbl}>Category</label><TeklySelect value={f.category} onChange={(e) => set("category", e.target.value)} className={fld}><option value="job">Job</option><option value="admin">Admin</option><option value="break">Break</option></TeklySelect></div>
            <div><label className={lbl}>Duration (min)</label><input type="number" min={0} value={f.duration_min} onChange={(e) => set("duration_min", Number(e.target.value))} className={fld} /></div>
          </div>
          <div><label className={lbl}>Started at</label><DateField mode="datetime" value={f.started_at} onChange={(v) => set("started_at", v)} /></div>
          <label className="flex items-center gap-2 text-xs font-medium text-ink-secondary"><input type="checkbox" checked={f.billable} onChange={(e) => set("billable", e.target.checked)} className="accent-primary" />Billable</label>
          <div><label className={lbl}>Note</label><textarea value={f.note} onChange={(e) => set("note", e.target.value)} rows={2} className={fld} /></div>
          <div><label htmlFor="me-reason" className={lbl}>Why are you adding this?</label><input id="me-reason" value={f.reason} onChange={(e) => set("reason", e.target.value)} maxLength={500} placeholder="e.g. forgot to start the timer" className={fld} />
            <p className="mt-1 text-2xs text-ink-tertiary">Time you add for yourself waits for a manager to confirm it.</p></div>
        </div>
        <div className="px-5 py-4 border-t border-slate-200 flex justify-start gap-2"><button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : "Add entry"}</button><button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button></div>
      </div>
    </div>
  );
}

// Build 73 (FE) — add a planned shift or absence (WorkSchedule). Manager-gated server-side.
function ScheduleDrawer({ employees, defaultEmp, onClose, onDone }: { employees: { id: string; name: string }[]; defaultEmp: string; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<any>({ employee_id: defaultEmp, day: isoDate(), kind: "shift", start: "09:00", end: "17:00", note: "" });
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: any) => setF((s: any) => ({ ...s, [k]: v }));
  const isShift = f.kind === "shift";
  async function save() {
    if (!f.employee_id) { setErr("Pick an employee"); return; }
    if (isShift && f.end <= f.start) { setErr("Shift end must be after start"); return; }
    setBusy(true); setErr(null);
    try {
      await api.post("/schedules", { employee_id: f.employee_id, day: f.day, kind: f.kind, start: isShift ? f.start : null, end: isShift ? f.end : null, note: f.note || null });
      onDone();
    } catch (e: any) { setErr(e.message || "Could not save (managers only)"); setBusy(false); }
  }
  const fld = "glass-input rounded-lg px-3 py-2 text-sm w-full";
  const lbl = "block text-[11px] font-bold text-ink-tertiary  mb-1";
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={onClose} />
      <div className="relative w-[460px] max-w-full bg-white h-full shadow-drawer flex flex-col">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-200"><h2 className="font-bold text-ink-primary">Add planned shift</h2><button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary"><M n="close" c="text-base" /></button></div>
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          <div><label className={lbl}>Employee</label><TeklySelect value={f.employee_id} onChange={(e) => set("employee_id", e.target.value)} className={fld}>{employees.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
          <div className="grid grid-cols-2 gap-3">
            <div><label className={lbl}>Day</label><DateField mode="date" value={f.day} onChange={(v) => set("day", v)} /></div>
            <div><label className={lbl}>Type</label><TeklySelect value={f.kind} onChange={(e) => set("kind", e.target.value)} className={fld}><option value="shift">Shift</option><option value="day_off">Day off</option><option value="vacation">Vacation</option><option value="sick">Sick</option></TeklySelect></div>
          </div>
          {isShift && (
            <div className="grid grid-cols-2 gap-3">
              <div><label className={lbl}>Start</label><DateField mode="time" value={f.start} onChange={(v) => set("start", v)} label="Start" /></div>
              <div><label className={lbl}>End</label><DateField mode="time" value={f.end} onChange={(v) => set("end", v)} label="End" /></div>
            </div>
          )}
          <div><label className={lbl}>Note</label><input value={f.note} onChange={(e) => set("note", e.target.value)} placeholder="Optional" className={fld} /></div>
        </div>
        <div className="px-5 py-4 border-t border-slate-200 flex justify-start gap-2"><button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : "Add to schedule"}</button><button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button></div>
      </div>
    </div>
  );
}
