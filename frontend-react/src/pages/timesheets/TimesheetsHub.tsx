import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import { humanize } from "../../lib/humanize";
import { laborText } from "../../lib/labor";
import TeklySelect from "../../components/TeklySelect";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMe } from "../../context/Me";
import { useVisibleInterval } from "../../hooks/useVisibleInterval";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import Drawer from "../../components/Drawer";
import DateField from "../../components/DateField";
import { api } from "../../api/client";
import { money } from "../orders/types";
import { confirmDialog } from "../../lib/dialog";
import { isoDate, isoDateTimeLocal } from "../../lib/localDate";
import { EmployeeHours } from "../company/CompanyHub";
import { fmtServerTime } from "../../lib/serverTime";
import { loadFailed } from "../../lib/notice";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { useMedia } from "../../hooks/useMedia";
import { Avatar } from "../orders/look";
import { INPUT, LABEL, TAG } from "../orders/jobSheet";
import { Panel, Stat, STRIP, TEXT_BTN, hm, onClock, type OnClock } from "./parts";
import { useClientSort } from "../../components/Table";
import NeedsReviewList, { EditFlagged, flaggedFrom, type Flagged } from "./NeedsReviewList";
import PrintExportMenu from "./PrintExportMenu";

// Timesheets — React port of legacy timesheets.js. Per-employee grid + approve,
// manual entry add/void/reopen, and a live "who's on the clock" roster.
// Endpoints: /timeclock/timesheet, /timesheet/approve, /entries(+/{id}, /reopen), /roster.
type Entry = {
  id: string; started_at?: string; ended_at?: string; order_id?: string | null; order_number?: string; category?: string; duration_min?: number; billable?: boolean; state?: string; note?: string; shared?: boolean;
  // PR D: a Request is time the person logged or changed themself (or the API's), waiting for a manager.
  disputed?: boolean; dispute_note?: string | null; can_open?: boolean;
  request?: boolean; request_reason?: string | null; created_by_name?: string | null; self_approved?: boolean;
  original_started_at?: string | null; original_ended_at?: string | null;
};
type Sheet = { total_hours?: number; straight_hours?: number; overtime_hours?: number; billable_sec?: number; utilization?: number; labor_cost?: number; entry_count?: number; approved_count?: number; entries?: Entry[] };

const ABSENCE: Record<string, string> = { day_off: "Day off", vacation: "Vacation", sick: "Sick" };
/** "09:30" as the clock reads it everywhere else here: 9:30 AM. */
const shiftTime = (hhmm?: string | null) => (hhmm ? new Date(`2000-01-01T${hhmm}`).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
function weekAgo() { const d = new Date(); d.setDate(d.getDate() - 6); return isoDate(d); }
const today = () => isoDate();
const STATE: Record<string, [string, string]> = {
  logged: ["Logged", "bg-slate-100 text-ink-secondary"], stopped: ["Stopped", "bg-slate-100 text-ink-secondary"],
  running: ["Running", "bg-blue-100 text-blue-900"], approved: ["Approved", "bg-green-100 text-green-900"], void: ["Void", "bg-slate-100 text-ink-tertiary"],
};
const stateTag = (e: Entry) => {
  const [label, cls] = STATE[e.state || "logged"] || [humanize(e.state || ""), STATE.logged[1]];
  return <span className="inline-flex flex-wrap items-center gap-1.5"><span className={`${TAG} ${cls}`}>{label}</span>{e.request && <span className={`${TAG} bg-amber-100 text-amber-900`}>Request</span>}{e.disputed && <span className={`${TAG} bg-rose-100 text-rose-800`}>Disputed</span>}</span>;
};
const entryFor = (e: Entry) => e.order_id && e.order_number && e.can_open !== false
  ? <Link to={`/orders?open=${encodeURIComponent(e.order_id)}`} className="font-medium tabular-nums text-primary hover:underline">{e.order_number}</Link>
  : e.order_number || humanize(e.category || "") || "—";
// Hours as "Xh Ym" (0.0111h is "0h 1m"), never a long decimal.
const hrs = (h?: number | null) => hm((Number(h) || 0) * 60);
const clock = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");

/** The grey line under an entry: who added it, why, and what the clock said before a hand edit. */
export function entryNote(e: Entry): string {
  const bits: string[] = [];
  if (e.disputed && e.dispute_note) bits.push(`Disputed: ${e.dispute_note}`);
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
  const [sheetErr, setSheetErr] = useState(false);
  const phone = useMedia("(max-width: 639px)");
  const [roster, setRoster] = useState<OnClock[] | null>(null);
  const [rosterErr, setRosterErr] = useState(false);
  const [add, setAdd] = useState(false);
  const [edit, setEdit] = useState<Entry | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // Build 73 (FE) — planned shifts/absences (WorkSchedule) + plan-vs-actual compare.
  const [sched, setSched] = useState<any[] | null>(null);
  const [schedErr, setSchedErr] = useState(false);
  const [cmp, setCmp] = useState<any | null>(null);
  const [addSched, setAddSched] = useState(false);
  // Decision 6: what a refused approval says needs a manager's review first (null = nothing).
  const [review, setReview] = useState<{ key: number; items: Flagged[] } | null>(null);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 4000); };

  useEffect(() => { api.get<any>("/staff/employees").then((r) => setEmps(r.items || r || [])).catch(loadFailed("the staff list")); }, []);
  // Open on the signed-in person (the server shows anyone their own time; someone else's only with
  // payroll rights). Until they pick someone, a late-arriving "me" still moves the default to them.
  const picked = useRef(false);
  useEffect(() => { if (!picked.current) setEmpId(defaultEmployee(emps, me?.id)); }, [emps, me?.id]);
  const pickEmp = (id: string) => { picked.current = true; setEmpId(id); };
  // Without payroll rights the server refuses anyone else's timesheet: list only themself.
  const mayViewOthers = !!me && can("can_manage_payroll");      // not before we know who is signed in
  // A notice about someone's hours opens that person on that day (?employee=…&on=YYYY-MM-DD).
  const [params, setParams] = useSearchParams();
  const wantEmp = params.get("employee"), wantDay = params.get("on");
  useEffect(() => {
    if (!wantEmp || !me) return;
    setParams({}, { replace: true });
    if (wantEmp !== me.id && !mayViewOthers) return;      // a link passed on to someone who may not see them
    picked.current = true; setTopTab("timesheet"); setEmpId(wantEmp);
    if (wantDay && /^\d{4}-\d\d-\d\d$/.test(wantDay)) { setFrom(wantDay); setTo(wantDay); }
  }, [wantEmp, wantDay, me?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // Approve range and Add shift / absence are left out for a role without the right (like Orderry).
  const mayApprove = can("can_approve_time");
  // Nobody but the owner approves their own hours: the server refuses it.
  const mayApproveThis = mayApprove && (empId !== me?.id || !!me?.is_owner || !!me?.is_shop_owner);
  const mayPlan = can("can_manage_staff");
  const empChoices = !mayViewOthers && me?.id && emps.some((e) => e.id === me.id) ? emps.filter((e) => e.id === me.id) : emps;
  // Loads always ask for the person and dates on screen now, also when an approval or an edit that
  // began for someone else finishes late; and a slower answer never lands on a newer one.
  const shown = useRef({ empId, from, to });
  shown.current = { empId, from, to };
  const asked = useRef(0);
  const load = () => {
    const { empId, from, to } = shown.current;
    if (!empId) return;
    const n = ++asked.current;
    api.get<Sheet>(`/timeclock/timesheet?employee_id=${empId}&date_from=${from}&date_to=${to}`)
      .then((r) => { if (n === asked.current) { setSheet(r); setSheetErr(false); } }).catch(() => { if (n === asked.current) { setSheet(null); setSheetErr(true); } });
  };
  // Who is on the clock is for people who manage time; the server refuses it to anyone else.
  const loadRoster = () => { if (mayViewOthers) api.get<any>("/timeclock/roster").then((r) => { setRoster(onClock(r)); setRosterErr(false); }).catch(() => setRosterErr(true)); };
  useEffect(() => { setSheet(null); setSheetErr(false); load(); }, [empId, from, to]); // eslint-disable-line react-hooks/exhaustive-deps
  useVisibleInterval(loadRoster, 30000, mayViewOthers);
  const askedSched = useRef(0);
  const loadSched = () => {
    const { empId, from, to } = shown.current;
    if (!empId) return;
    const n = ++askedSched.current, q = `employee_id=${empId}&date_from=${from}&date_to=${to}`;
    api.get<any>(`/schedules?${q}`).then((r) => { if (n === askedSched.current) { setSched(r.items || []); setSchedErr(false); } }).catch(() => { if (n === askedSched.current) setSchedErr(true); });
    // Planned against worked is refused without payroll rights, so it isn't asked for.
    if (mayViewOthers) api.get<any>(`/schedules/compare?${q}`).then((r) => { if (n === askedSched.current) setCmp(r); }).catch(() => { if (n === askedSched.current) setCmp(null); });
  };
  useEffect(() => { setSched(null); setSchedErr(false); setCmp(null); loadSched(); }, [empId, from, to, mayViewOthers]); // eslint-disable-line
  async function delSched(id: string) { if (!(await confirmDialog("Remove this from the plan?", { danger: true, confirmLabel: "Remove" }))) return; try { await api.del(`/schedules/${id}`); loadSched(); } catch (e: any) { flash(e.message); } }

  async function approve() {
    const mine = () => shown.current.empId === empId && shown.current.from === from && shown.current.to === to;
    try { await api.post("/timeclock/timesheet/approve", { employee_id: empId, date_from: from, date_to: to }); setReview(null); flash("Timesheet approved"); load(); }
    catch (e: any) { const f = flaggedFrom(e); if (!f) flash(e.message); else if (mine()) setReview({ key: Date.now(), items: f }); }
  }
  useEffect(() => { setReview(null); }, [empId, from, to]);
  async function voidEntry(id: string) { if (!(await confirmDialog("Void this entry?", { danger: true, confirmLabel: "Void" }))) return; try { await api.del(`/timeclock/entries/${id}`); load(); } catch (e: any) { flash(e.message); } }
  async function reopen(id: string) { try { await api.post(`/timeclock/entries/${id}/reopen`, {}); load(); } catch (e: any) { flash(e.message); } }

  async function settle(id: string) { try { await api.post(`/timeclock/entries/${id}/resolve-dispute`, {}); flash("Dispute settled"); load(); } catch (e: any) { flash(e.message); } }

  // Someone else's hours are changed with the right to approve time; your own become a request.
  const mayEdit = empId === me?.id || mayApprove;
  // Approved time is opened again by someone who manages payroll; void time has nothing left to do.
  const rowAction = (e: Entry) => (
    <span className="inline-flex items-center justify-end gap-4">
      {e.disputed && mayViewOthers && <button onClick={() => settle(e.id)} className={TEXT_BTN}>Settle</button>}
      {e.state === "approved" && mayViewOthers && <button onClick={() => reopen(e.id)} className={TEXT_BTN}>Reopen</button>}
      {e.state !== "approved" && e.state !== "void" && <>
        {e.state !== "running" && mayEdit && <button onClick={() => setEdit(e)} className={TEXT_BTN}>Edit</button>}
        <button onClick={() => voidEntry(e.id)} className="hit44 text-label font-medium text-rose-700 hover:underline">Void</button>
      </>}
    </span>
  );
  const entryColDefs: ColumnDef<Entry>[] = [
    { key: "started_at", label: "Started", sortField: "started_at", width: 148, render: (e) => <span className="whitespace-nowrap text-ink-secondary">{fmtServerTime(e.started_at) || "—"}</span> },
    { key: "for", label: "For", width: 160, render: (e) => <><span className="font-medium text-ink-primary">{entryFor(e)}</span>{!e.billable && <span className="ml-2 text-xs text-ink-tertiary">Not billable</span>}
      {entryNote(e) && <span className="mt-0.5 block text-xs text-ink-tertiary">{entryNote(e)}</span>}</> },
    { key: "duration", label: "Duration", sortField: "duration_min", num: true, width: 90, render: (e) => <><span className="font-medium text-ink-primary">{hm(e.duration_min)}</span>{e.shared && <span className="block text-xs text-ink-tertiary">Shared time</span>}</> },
    { key: "state", label: "State", width: 180, render: stateTag },
    { key: "actions", label: <span className="sr-only">Actions</span>, width: 155, resizable: false, draggable: false, cellClassName: "text-right whitespace-nowrap !overflow-visible", render: (e) => <span className="relative z-[1] inline-block translate-x-9">{rowAction(e)}</span> },
  ];
  const eSort = useClientSort<Entry>();
  const eColPrefs = useColumnPrefs("timesheet-entries", entryColDefs);

  const worked = sheet?.total_hours || 0, charged = (sheet?.billable_sec || 0) / 3600, planned = cmp?.planned_hours || 0;
  const gap = worked - planned;         // against the same hours the tile above shows
  const none = "\u00a0";
  const timed = worked * 60 >= 1;       // under a minute reads "0h 0m": no shares to draw
  const noEntries = <p className="py-8 text-center text-sm text-ink-tertiary">No time in these dates.</p>;
  const sheetFailed = <p className="p-4 text-sm text-rose-700">Couldn't load this timesheet. <button onClick={load} className="font-medium underline">Try again</button></p>;
  const rows = eSort.sorted(sheet?.entries || [], (row, field) => row[field as keyof Entry]);

  return (
    <Shell title="Timesheets">
      <Tabs label="Timesheet sections" className="px-4 pt-4 sm:px-6" value={topTab} onChange={setTopTab}
        tabs={([["timesheet", "Timesheet"], ["hours", "Employee hours"]] as [typeof topTab, string][]).map(([id, label]) => ({ id, label }))} />
      {topTab === "hours" ? (
        <div className="flex-1 overflow-y-auto p-4 sm:px-6"><EmployeeHours /></div>
      ) : (
      <div className="flex-1 space-y-4 overflow-y-auto p-4 sm:px-6">
        <div className="flex flex-wrap items-center gap-2.5">
          {mayApproveThis && <button onClick={approve} className={controlClass("main", false, "max-sm:h-11")}>Approve range</button>}
          <button onClick={() => setAdd(true)} className={controlClass("plain", false, "max-sm:h-11")}><M n="add" c="text-base" />Add entry</button>
          <PrintExportMenu from={from} to={to} onError={flash} />
          <div data-filters className="form-sheet ml-auto flex flex-wrap items-center gap-2.5 max-sm:ml-0 max-sm:grid max-sm:w-full max-sm:grid-cols-2">
            <span className="w-44 max-sm:col-span-2 max-sm:w-full"><TeklySelect value={empId} onChange={(e) => pickEmp(e.target.value)} aria-label="Employee" className={INPUT}>{empChoices.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></span>
            <span className="flex items-center gap-2 max-sm:min-w-0 max-sm:flex-col max-sm:items-stretch max-sm:gap-1.5"><span className="text-label text-ink-tertiary">From</span><DateField mode="date" value={from} onChange={setFrom} label="From" className="w-40 max-sm:w-full" /></span>
            <span className="flex items-center gap-2 max-sm:min-w-0 max-sm:flex-col max-sm:items-stretch max-sm:gap-1.5"><span className="text-label text-ink-tertiary">To</span><DateField mode="date" value={to} onChange={setTo} label="To" className="w-40 max-sm:w-full" /></span>
          </div>
        </div>

        {review && <NeedsReviewList key={review.key} items={review.items} onDone={() => { setReview(null); flash("All reviewed. Approve the range again."); load(); }} />}

        <div className={`${STRIP} grid-cols-2 lg:grid-cols-4`}>
          <Stat label="Hours worked" value={sheet ? hrs(worked) : none} note={planned > 0 ? `of ${hrs(planned)} planned` : undefined}
            bar={planned > 0 ? [{ share: worked / planned, cls: "bg-blue-500" }] : undefined} />
          <Stat label="Regular hours" value={sheet ? hrs(sheet.straight_hours) : none} note={sheet ? `${hrs(sheet.overtime_hours)} overtime` : undefined}
            bar={timed ? [{ share: (sheet?.straight_hours || 0) / worked, cls: "bg-blue-500" }, { share: (sheet?.overtime_hours || 0) / worked, cls: "bg-amber-500" }] : []} />
          <Stat label="Charged to jobs" value={sheet ? hrs(charged) : none} note={timed ? `${Math.round((sheet?.utilization || 0) * 100)}% of hours` : undefined}
            bar={timed ? [{ share: sheet?.utilization || 0, cls: "bg-emerald-500" }] : []} />
          <Stat label={laborText("Labor cost")} value={sheet ? money(sheet.labor_cost) : none} note={timed && sheet?.labor_cost ? `${money(sheet.labor_cost / worked)} an hour` : undefined} />
        </div>

        <div className={`grid items-start gap-4 ${mayViewOthers ? "xl:grid-cols-[minmax(0,1fr)_340px]" : ""}`}>
          <Panel title="Entries" note={sheet ? sheet.entry_count ? `${sheet.approved_count ?? 0} of ${sheet.entry_count} approved` : undefined : undefined}>
            {phone ? (
              <ul className="divide-y divide-hairline">
                {sheetErr ? <li>{sheetFailed}</li> : !sheet ? <li className="p-4 text-sm text-ink-tertiary">Loading entries…</li> : rows.length === 0 && <li>{noEntries}</li>}
                {rows.map((e) => (
                  <li key={e.id} className="px-4 py-3">
                    <div className="flex items-baseline justify-between gap-3 text-sm font-medium text-ink-primary"><span className="truncate">{entryFor(e)}</span><span className="tabular-nums">{hm(e.duration_min)}</span></div>
                    <p className="mt-0.5 text-xs text-ink-tertiary">{[fmtServerTime(e.started_at), !e.billable && "Not billable", e.shared && "Shared time", entryNote(e)].filter(Boolean).join(" · ")}</p>
                    <div className="mt-2 flex items-center justify-between gap-3">{stateTag(e)}{rowAction(e)}</div>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="sheet-table">
                <DataTable<Entry>
                  columns={eColPrefs.columns}
                  columnWidths={eColPrefs.columnWidths}
                  onResize={eColPrefs.onResize}
                  onReorder={eColPrefs.onReorder}
                  allColumns={eColPrefs.allColumns}
                  hidden={eColPrefs.hidden}
                  onToggleColumn={eColPrefs.toggleColumn}
                  rows={rows}
                  rowKey={(e) => e.id}
                  sort={eSort.sort}
                  onSort={eSort.onSort}
                  loading={sheet == null && !sheetErr}
                  error={sheetErr ? sheetFailed : undefined}
                  emptyState={noEntries}
                />
              </div>
            )}
          </Panel>

          {mayViewOthers && (
            <Panel title="On the clock now" note={roster?.length || undefined}>
              {!roster ? <p className="p-4 text-sm text-ink-tertiary">{rosterErr ? "Couldn't load who is on the clock." : "Loading…"}</p> : roster.length === 0 ? <p className="p-4 text-sm text-ink-tertiary">Nobody is clocked in.</p> : (
                <ul className="divide-y divide-hairline">
                  {roster.map((r) => (
                    <li key={r.employee_id} className="flex items-center gap-2.5 px-4 py-3">
                      <Avatar personId={r.employee_id} name={r.employee_name} size={28} />
                      <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{r.employee_name}</span><span className="block truncate text-xs text-ink-tertiary">{r.doing}</span></span>
                      <span className="text-sm font-medium tabular-nums text-emerald-700">{hm((r.elapsed_sec || 0) / 60)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          )}
        </div>

        <Panel title="Planned shifts"
          note={sheet && planned > 0 ? <span className="tabular-nums">{hrs(planned)} planned, {hrs(worked)} worked{Math.abs(gap) * 60 >= 1 ? <>, <span className={`font-medium ${gap < 0 ? "text-rose-700" : "text-amber-800"}`}>{hrs(Math.abs(gap))} {gap < 0 ? "under" : "over"}</span></> : null}</span> : undefined}
          action={mayPlan && <button onClick={() => setAddSched(true)} className={controlClass("plain", false, "max-sm:h-11")}><M n="add" c="text-base" />Add shift / absence</button>}>
          {schedErr ? <p className="p-4 text-sm text-rose-700">Couldn't load the planned shifts. <button onClick={loadSched} className="font-medium underline">Try again</button></p>
            : sched == null ? <p className="p-4 text-sm text-ink-tertiary">Loading planned shifts…</p>
            : sched.length === 0 ? <p className="p-4 text-sm text-ink-tertiary">{mayPlan ? "No planned shifts in these dates. Add one to compare it with the hours worked." : "No planned shifts in these dates."}</p>
            : (
            <ul className="divide-y divide-hairline">
              {sched.map((w) => (
                <li key={w.id} className="flex min-h-[46px] flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-sm">
                  <span className="w-28 tabular-nums text-ink-secondary">{new Date(`${String(w.day).slice(0, 10)}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}</span>
                  {w.kind === "shift"
                    ? <><span className="font-medium tabular-nums text-ink-primary">{shiftTime(w.start)} to {shiftTime(w.end)}</span><span className="tabular-nums text-ink-tertiary">{hrs(w.planned_hours)}</span></>
                    : <span className={`${TAG} bg-amber-100 text-amber-900`}>{ABSENCE[w.kind] || humanize(w.kind)}</span>}
                  {w.note && <span className="min-w-0 truncate text-ink-tertiary">{w.note}</span>}
                  {mayPlan && <button aria-label="Remove" onClick={() => delSched(w.id)} title="Remove" className="hit44 ml-auto grid h-7 w-7 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-700"><M n="close" c="text-base" /></button>}
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
      )}
      {edit && <EditFlagged item={{ kind: "time_entry", id: edit.id, employee_id: empId, employee_name: emps.find((x) => x.id === empId)?.name || "", date: isoDate(new Date(edit.started_at || Date.now())),
        reason: edit.disputed ? `Disputed${edit.dispute_note ? `: ${edit.dispute_note}` : ""}` : "", started_at: edit.started_at, ended_at: edit.ended_at }} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); flash("Entry saved"); load(); }} />}
      {add && <ManualEntryDrawer employees={empChoices} defaultEmp={empId} onClose={() => setAdd(false)} onDone={() => { setAdd(false); load(); }} />}
      {addSched && <ScheduleDrawer employees={emps} defaultEmp={empId} onClose={() => setAddSched(false)} onDone={() => { setAddSched(false); loadSched(); }} />}
      {toast && <div role="status" className="fixed bottom-6 left-1/2 z-[70] -translate-x-1/2 rounded-md bg-ink-primary px-4 py-2.5 text-sm font-medium text-white shadow-clay-drawer">{toast}</div>}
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
  const fld = INPUT, lbl = LABEL;
  return (
    <Drawer size="sm" title="Add time entry" label="Add time entry" onClose={onClose}
      footer={<><button onClick={save} disabled={busy} className={controlClass("main", false, "max-sm:h-11")}>{busy ? "Saving…" : "Add entry"}</button><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></>}>
          <div className="form-sheet space-y-4">
          {err && <p role="alert" className="text-label font-medium text-rose-700">{err}</p>}
          <div><label className={lbl}>Employee</label><TeklySelect aria-label="Employee" value={f.employee_id} onChange={(e) => set("employee_id", e.target.value)} className={fld}>{employees.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
          <div className="grid grid-cols-2 gap-3">
            <div><label className={lbl}>Category</label><TeklySelect aria-label="Category" value={f.category} onChange={(e) => set("category", e.target.value)} className={fld}><option value="job">Job</option><option value="admin">Admin</option><option value="break">Break</option></TeklySelect></div>
            <div><label className={lbl}>Duration (min)</label><input type="number" min={0} aria-label="Duration in minutes" value={f.duration_min} onChange={(e) => set("duration_min", Number(e.target.value))} className={fld} /></div>
          </div>
          <div><label className={lbl}>Started at</label><DateField mode="datetime" value={f.started_at} onChange={(v) => set("started_at", v)} label="Started at" /></div>
          <label className="flex items-center gap-2 text-sm text-ink-primary max-sm:min-h-11"><input type="checkbox" checked={f.billable} onChange={(e) => set("billable", e.target.checked)} className="accent-primary" />Billable</label>
          <div><label className={lbl}>Note</label><textarea aria-label="Note" value={f.note} onChange={(e) => set("note", e.target.value)} rows={2} className={fld} /></div>
          <div><label htmlFor="me-reason" className={lbl}>Why are you adding this?</label><input id="me-reason" value={f.reason} onChange={(e) => set("reason", e.target.value)} maxLength={500} placeholder="e.g. forgot to start the timer" className={fld} />
            <p className="mt-1 text-xs text-ink-tertiary">Time you add for yourself waits for a manager to confirm it.</p></div>
          </div>
    </Drawer>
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
  const fld = INPUT, lbl = LABEL;
  return (
    <Drawer size="sm" title="Add planned shift" label="Add planned shift" onClose={onClose}
      footer={<><button onClick={save} disabled={busy} className={controlClass("main", false, "max-sm:h-11")}>{busy ? "Saving…" : "Add to schedule"}</button><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></>}>
          <div className="form-sheet space-y-4">
          {err && <p role="alert" className="text-label font-medium text-rose-700">{err}</p>}
          <div><label className={lbl}>Employee</label><TeklySelect aria-label="Employee" value={f.employee_id} onChange={(e) => set("employee_id", e.target.value)} className={fld}>{employees.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
          <div className="grid grid-cols-2 gap-3">
            <div><label className={lbl}>Day</label><DateField mode="date" value={f.day} onChange={(v) => set("day", v)} label="Day" /></div>
            <div><label className={lbl}>Type</label><TeklySelect aria-label="Type" value={f.kind} onChange={(e) => set("kind", e.target.value)} className={fld}><option value="shift">Shift</option><option value="day_off">Day off</option><option value="vacation">Vacation</option><option value="sick">Sick</option></TeklySelect></div>
          </div>
          {isShift && (
            <div className="grid grid-cols-2 gap-3">
              <div><label className={lbl}>Start</label><DateField mode="time" value={f.start} onChange={(v) => set("start", v)} label="Start" /></div>
              <div><label className={lbl}>End</label><DateField mode="time" value={f.end} onChange={(v) => set("end", v)} label="End" /></div>
            </div>
          )}
          <div><label className={lbl}>Note</label><input aria-label="Note" value={f.note} onChange={(e) => set("note", e.target.value)} placeholder="Optional" className={fld} /></div>
          </div>
    </Drawer>
  );
}
