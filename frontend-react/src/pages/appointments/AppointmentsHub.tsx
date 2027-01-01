import { useMoves } from "../../lib/moves";
import { useEffect, useState, useRef } from "react";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import ControlButton from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import CalendarGrid, { CalendarHint, type CalColumn, type Visit } from "./CalendarGrid";
import { statusPill } from "../orders/look";
import { LABEL, Value } from "../orders/jobSheet";
import Drawer from "../../components/Drawer";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import DateField from "../../components/DateField";
import { api, getLocationScope } from "../../api/client";
import { loadFailed, saveFailed } from "../../lib/notice";
import { clickable } from "../../lib/clickable";
import { useClientSearch } from "../../hooks/useClientSearch";
import { fmtDay, wallDate } from "../../lib/serverTime";
import { useMe } from "../../context/Me";

type Appointment = { id: string; client_name?: string; service_name?: string; employee_id?: string | null; employee_name?: string; scheduled_for?: string; ends_at?: string; duration_min?: number; status?: string; note?: string; order_id?: string | null };
type Emp = { id: string; name: string };
type Service = { id: string; name?: string; duration_min?: number };
type ClientLite = { id: string; name: string; phone?: string };
type DayHours = { open?: string; close?: string; closed?: boolean };
type Loc = { id: string; active?: boolean; working_hours?: Record<string, DayHours> | null };

// Appointment status keys match the backend (booked|done|canceled|no_show). Changing status
// fires the org's appointment notification rules server-side (confirm / cancel / no-show / done).
// The work order's status tones: booked blue, done green, canceled and missed grey.
const PILL_KEY: Record<string, string> = { booked: "new", done: "ready", canceled: "delivered", no_show: "delivered" };
const STATUS_LABEL: Record<string, string> = { booked: "Booked", done: "Done", canceled: "Canceled", no_show: "No-show" };
// scheduled_for / ends_at are shop wall-clock times: read them with wallDate, never new Date(iso).
const dayKey = (iso?: string) => { const d = wallDate(iso); return d ? d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }) : "Unscheduled"; };
const time = (iso?: string) => { const d = wallDate(iso); return d ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "—"; };
const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const todayYmd = () => ymd(new Date());
const addDays = (day: string, n: number) => { const d = wallDate(`${day}T00:00`) || new Date(); d.setDate(d.getDate() + n); return ymd(d); };
/** "Thu, Oct 30, 2026" for a "YYYY-MM-DD" shop day. */
const dayLabel = (day: string) => { const d = wallDate(`${day}T00:00`); return d ? `${d.toLocaleDateString([], { weekday: "short" })}, ${fmtDay(day)}` : ""; };
const WEEKDAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];   // Date.getDay() → working_hours key
const hourOf = (hm?: string) => { const m = /^(\d{1,2}):(\d{2})/.exec(hm || ""); return m ? { h: Number(m[1]), m: Number(m[2]) } : null; };
const fmtHm = (hm: string) => { const t = hourOf(hm); if (!t) return hm; const d = new Date(2000, 0, 1, t.h, t.m); return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };

/** The scheduler's hour rows for a day: the location's opening hours for that weekday, or 09:00–17:00
 *  (the server's default booking window) when the day is closed or no hours are saved — always
 *  widened so no appointment falls outside. */
function dayWindow(loc: Loc | null | undefined, day: string, appts: { scheduled_for?: string; duration_min?: number }[]) {
  const wd = wallDate(`${day}T00:00`);
  const dh = wd && loc?.working_hours ? loc.working_hours[WEEKDAY_KEYS[wd.getDay()]] : undefined;
  const closed = !!dh?.closed;
  const o = !closed ? hourOf(dh?.open) : null; const c = !closed ? hourOf(dh?.close) : null;
  let first = 9, last = 16, open: { open: string; close: string } | null = null;
  if (o && c && (c.h * 60 + c.m) > (o.h * 60 + o.m)) {
    first = o.h; last = c.m > 0 ? c.h : c.h - 1; open = { open: dh!.open!, close: dh!.close! };
  }
  for (const a of appts) {
    const d = wallDate(a.scheduled_for); if (!d) continue;
    const end = d.getHours() * 60 + d.getMinutes() + (a.duration_min || 60);      // to its end, or to midnight
    first = Math.min(first, d.getHours()); last = Math.max(last, Math.min(23, Math.ceil(end / 60) - 1));
  }
  return { hours: Array.from({ length: last - first + 1 }, (_, i) => first + i), closed, open };
}

export default function AppointmentsHub() {
  // Booking, status, moving and converting need "Create work orders" (the server's rule); without it the
  // bookings show and the actions don't (re-check 24 Dec 2026).
  const { can } = useMe();
  const edit = can("can_create_tickets");
  const [rows, setRows] = useState<Appointment[] | null>(null);
  const [emps, setEmps] = useState<Emp[]>([]);
  const [services, setServices] = useState<Service[]>([]);
  const [drawer, setDrawer] = useState(false);
  const [f, setF] = useState<any>({ client_name: "", service_id: "", employee_id: "", scheduled_for: "", duration_min: 60, note: "" });
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), m.startsWith("Couldn't") ? 5000 : 2200); };
  const [view, setView] = useState<"agenda" | "scheduler">("agenda");
  const [span, setSpan] = useState<"day" | "week">("day");
  // Only a booked visit moves: a done, canceled or missed one already happened.
  const movable = (b: Visit) => edit && (b.status || "booked") === "booked";
  // The scheduler's day ("YYYY-MM-DD", shop wall-clock). Shared by both views so switching keeps it.
  const [day, setDay] = useState(todayYmd);
  const [dayRows, setDayRows] = useState<Appointment[] | null>(null);
  const [locs, setLocs] = useState<Loc[]>([]);
  // Client picker: search existing clients, or keep the typed name as a new walk-in.
  const [clientQ, setClientQ] = useState(""); const [clientOpen, setClientOpen] = useState(false);
  const clientResults = useClientSearch<ClientLite>(clientQ, clientOpen && !f.client_id, 6);
  const [customTime, setCustomTime] = useState(false);
  // New-appointment availability: pick a day → show real open slots from the schedule engine (legacy /appointments/availability).
  const [bkDate, setBkDate] = useState("");
  const [slots, setSlots] = useState<{ start: string; end: string; start_iso: string }[] | null>(null);
  const [slotMsg, setSlotMsg] = useState("");
  useEffect(() => {
    if (!drawer || !bkDate) { setSlots(null); setSlotMsg(""); return; }
    setSlots(null); setSlotMsg("");
    const p = new URLSearchParams({ date_str: bkDate, duration_min: String(Number(f.duration_min) || 60) });
    if (f.employee_id) p.set("employee_id", f.employee_id);
    if (f.service_id) p.set("service_id", f.service_id);
    api.get<any>(`/appointments/availability?${p}`).then((r) => {
      setSlots(r.slots || []);
      setSlotMsg(r.reason || (!r.slots?.length ? "No open slots this day" : ""));
    }).catch(() => { setSlots([]); setSlotMsg("Couldn't load slots"); });
  }, [drawer, bkDate, f.employee_id, f.service_id, f.duration_min]);
  /** Move a visit to a time ("YYYY-MM-DDTHH:MM:SS", the shop's clock) and, on the day view, to a person ("" = nobody). */
  const moves = useMoves<Visit>();
  function moveVisit(v: Visit, at: string, person?: string) {
    const samePerson = person === undefined || person === (v.employee_id || "");
    // Dropped where it was: nothing changes, and nobody is messaged.
    if (!v.scheduled_for || (v.scheduled_for.slice(0, 16) === at.slice(0, 16) && samePerson)) return;
    const put = (to: Visit) => (cur: Appointment[] | null) => cur && cur.map((x) => x.id === v.id ? { ...x, ...to } : x);
    const next: Visit = { ...v, scheduled_for: at, ...(samePerson ? {} : { employee_id: person || null, employee_name: emps.find((e) => e.id === person)?.name }) };
    setRows(put(next)); setDayRows(put(next));     // shown at once, put back if the server refuses
    const change: Partial<Visit> = { scheduled_for: at, ...(samePerson ? {} : { employee_id: next.employee_id, employee_name: next.employee_name }) };
    // A refusal is told at once: a later move that goes through doesn't carry this one's person.
    moves.run(v, async (saved) => {
      try { await api.patch(`/appointments/${v.id}`, { scheduled_for: at, ...(samePerson ? {} : { employee_id: person }) }); } catch (e) { saveFailed("move the appointment")(e); throw e; }
      return { ...saved, ...change };
    }, (saved, err) => {
      setRows(put(saved)); setDayRows(put(saved));
      if (!err) flash(`Moved to ${dayLabel(at.slice(0, 10)).split(",").slice(0, 2).join(",")}, ${time(at)}`);
      load();
    });
  }

  // Appointment detail drawer (open an appointment → see details, change status, reschedule, convert).
  const [sel, setSel] = useState<Appointment | null>(null);
  const [selBusy, setSelBusy] = useState(false);
  const [reDate, setReDate] = useState(""); const [reTime, setReTime] = useState(""); const [reEmp, setReEmp] = useState("");
  /** Open a visit with its own date, time and person in the Move fields. */
  function openVisit(b: Visit) {
    setSel(b as Appointment); setReDate((b.scheduled_for || "").slice(0, 10)); setReTime((b.scheduled_for || "").slice(11, 16)); setReEmp(b.employee_id || "");
  }
  const changed = !!sel && (`${reDate}T${reTime}` !== (sel.scheduled_for || "").slice(0, 16) || reEmp !== (sel.employee_id || ""));
  async function setStatus(s: string) {
    if (!sel) return; setSelBusy(true);
    try { await api.patch(`/appointments/${sel.id}`, { status: s }); setSel({ ...sel, status: s }); flash(`Marked ${STATUS_LABEL[s] || s}`); load(); }
    catch (e: any) { flash(e.message || "Failed"); } finally { setSelBusy(false); }
  }
  const again = sel?.status === "canceled" || sel?.status === "no_show";      // moving one of these books it again
  async function reschedule() {
    if (!sel || (!changed && !again)) return;
    if (!reDate || !reTime) { flash("Pick a new date and time"); return; }
    setSelBusy(true);
    try {
      const at = `${reDate}T${reTime.slice(0, 5)}:00`;      // the shop's own clock, as picked
      const r = await api.patch<{ scheduled_for: string; ends_at?: string }>(`/appointments/${sel.id}`, { scheduled_for: at, ...(reEmp === (sel.employee_id || "") ? {} : { employee_id: reEmp }), ...(again ? { status: "booked" } : {}) });
      const end = wallDate(at); end?.setMinutes(end.getMinutes() + (sel.duration_min || 60));
      setSel({ ...sel, status: again ? "booked" : sel.status, scheduled_for: r?.scheduled_for || at, ends_at: end ? `${ymd(end)}T${pad(end.getHours())}:${pad(end.getMinutes())}:00` : undefined,
        employee_id: reEmp || null, employee_name: reEmp ? emps.find((e) => e.id === reEmp)?.name || sel.employee_name : undefined });
      flash(again ? "Booked again" : "Moved"); load();
    } catch (e: any) { flash(`Couldn't ${again ? "book" : "move"} it: ${e.message}`); } finally { setSelBusy(false); }
  }
  async function convert(record: "work_order" | "estimate") {
    if (!sel) return; setSelBusy(true);
    try {
      const r = await api.post<any>(`/appointments/${sel.id}/to-order?record=${record}`, {});
      flash(`Converted to ${record === "estimate" ? "estimate" : "work order"} ${r.order_number || ""}`.trim());
      setSel({ ...sel, order_id: r.order_id, status: "done" }); load();
    } catch (e: any) { flash(e.message || "Convert failed"); } finally { setSelBusy(false); }
  }

  // The agenda lists every appointment; the scheduler asks the server for one day (?date_str=YYYY-MM-DD).
  // A reply that arrives late (another day is open by now, or a move is still being saved) is ignored,
  // and a failed one keeps what is on screen instead of showing an empty calendar.
  const now = useRef({ day, view }); now.current = { day, view };
  const asked = useRef(0), askedDay = useRef(0);
  function loadDay(d = now.current.day) {
    const n = ++askedDay.current;
    api.get<{ items: Appointment[] }>(`/appointments?date_str=${d}`)
      .then((r) => { if (n === askedDay.current && d === now.current.day && !moves.busy()) setDayRows((r.items || []).filter((b) => b.scheduled_for?.slice(0, 10) === d)); })
      .catch((e) => { if (n !== askedDay.current) return; setDayRows((cur) => cur || []); loadFailed("this day's appointments")(e); });
  }
  function load() {
    const n = ++asked.current;
    api.get<{ items: Appointment[] }>("/appointments")
      .then((r) => { if (n === asked.current && !moves.busy()) setRows(r.items || []); })
      .catch((e) => { setRows((cur) => cur || []); if (n === asked.current) loadFailed("the appointments")(e); });
    if (now.current.view === "scheduler") loadDay();
  }
  useEffect(() => {
    load(); api.get<any>("/staff/employees").then((r) => setEmps(r.items || r || [])).catch(loadFailed("the staff list")); api.get<{ items: Service[] }>("/catalog/services").then((r) => setServices(r.items || [])).catch(loadFailed("services"));
    api.get<any>("/staff/locations").then((r) => setLocs(r.items || r || [])).catch(() => setLocs([]));
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (view === "scheduler") { setDayRows(null); loadDay(day); } }, [view, day]);  // eslint-disable-line react-hooks/exhaustive-deps
  const scopeId = getLocationScope();
  const loc = locs.find((l) => l.id === scopeId) || locs.find((l) => l.active !== false) || locs[0] || null;

  const blank = { client_id: "", client_name: "", service_id: "", employee_id: "", scheduled_for: "", duration_min: 60, note: "" };
  function openNew(prefillDay = day) {
    setF(blank); setClientQ(""); setClientOpen(false); setCustomTime(false); setBkDate(prefillDay); setDrawer(true);
  }
  function pickDate(d: string) {
    setBkDate(d);
    if (f.scheduled_for && f.scheduled_for.slice(0, 10) !== d) setF({ ...f, scheduled_for: "" });
  }

  async function create() {
    if (!f.scheduled_for) { flash("Pick a date and a time"); return; }
    setBusy(true);
    try {
      await api.post("/appointments", { client_id: f.client_id || null, client_name: f.client_name || null, service_id: f.service_id || null, employee_id: f.employee_id || null, scheduled_for: f.scheduled_for, duration_min: Number(f.duration_min) || null, note: f.note || null });
      setDrawer(false); setF(blank); setClientQ(""); setCustomTime(false); setBkDate(""); setSlots(null); load(); flash("Appointment created");
    } catch (e: any) { flash(`Failed: ${e.message}`); } finally { setBusy(false); }
  }

  const groups: Record<string, Appointment[]> = {};
  (rows || []).forEach((b) => { const k = dayKey(b.scheduled_for); (groups[k] ||= []).push(b); });
  const inp = "glass-input block w-full text-ink-primary";

  return (
    <Shell title="Appointments">
      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
        <div className="flex flex-wrap items-center gap-2.5">
          {edit && <ControlButton variant="main" aria-label="New appointment" onClick={() => openNew()} icon={<M n="add" c="text-base" />} className="max-sm:h-11">Appointment</ControlButton>}
          <ViewSwitch label="View" value={view} onChange={setView} views={[{ id: "agenda", label: "Agenda", icon: "table_rows" }, { id: "scheduler", label: "Scheduler", icon: "calendar_month" }]} />
        </div>
        {!rows && view === "agenda" && <p className="text-xs text-ink-tertiary">Loading…</p>}
        {view === "scheduler" && (() => {
          const week = span === "week";
          const back = ((wallDate(`${day}T00:00`) || new Date()).getDay() + 6) % 7;      // days since Monday
          const days = week ? Array.from({ length: 7 }, (_, i) => addDays(day, i - back)) : [day];
          const source = week ? rows : dayRows;
          const list = (source || []).filter((b) => b.scheduled_for && days.includes(b.scheduled_for.slice(0, 10)));
          const wins = days.map((d) => dayWindow(loc, d, list.filter((b) => b.scheduled_for!.slice(0, 10) === d)));
          const from = Math.min(...wins.map((w) => w.hours[0])), to = Math.max(...wins.map((w) => w.hours[w.hours.length - 1]));
          const hours = Array.from({ length: to - from + 1 }, (_, i) => from + i);
          const win = wins[0];
          const people = new Map(emps.map((e) => [e.id, e.name]));
          list.forEach((b) => { if (b.employee_id && !people.has(b.employee_id)) people.set(b.employee_id, b.employee_name || "Staff"); });
          const columns: CalColumn[] = week
            ? days.map((d, i) => {
              const at = wallDate(`${d}T00:00`)!;
              return { id: d, title: at.toLocaleDateString([], { weekday: "short", day: "numeric" }), today: d === todayYmd(), sub: wins[i].closed ? "Closed" : undefined, visits: list.filter((b) => b.scheduled_for!.slice(0, 10) === d) };
            })
            : [{ id: "", title: "Unassigned", visits: list.filter((b) => !b.employee_id) },
              ...[...people].map(([id, name]) => ({ id, title: name, shut: !emps.some((e) => e.id === id), visits: list.filter((b) => b.employee_id === id) }))];
          const at = (d: string, min: number) => `${d}T${pad(Math.floor(min / 60))}:${pad(min % 60)}:00`;
          return (
            <div>
              {/* The calendar's own controls: where you are on the left, how it is shown on the right. */}
              <div className="mb-3.5 flex flex-wrap items-center gap-x-4 gap-y-2.5">
                <div role="group" aria-label="Change the date" className="flex items-center gap-2">
                  <ControlButton aria-label={week ? "Previous week" : "Previous day"} onClick={() => setDay(addDays(day, week ? -7 : -1))} className="w-[34px] !px-0 max-sm:h-11 max-sm:w-11"><M n="chevron_left" c="text-base" /></ControlButton>
                  <ControlButton onClick={() => setDay(todayYmd())} disabled={day === todayYmd()} className="max-sm:h-11">Today</ControlButton>
                  <ControlButton aria-label={week ? "Next week" : "Next day"} onClick={() => setDay(addDays(day, week ? 7 : 1))} className="w-[34px] !px-0 max-sm:h-11 max-sm:w-11"><M n="chevron_right" c="text-base" /></ControlButton>
                </div>
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <h2 className="text-base font-semibold text-ink-primary" data-testid="scheduler-day">{week ? `${fmtDay(days[0])} to ${fmtDay(days[6])}` : dayLabel(day)}</h2>
                  {!week && <span className="text-label text-ink-tertiary">{win.closed ? "Closed" : win.open ? `Open ${fmtHm(win.open.open)}–${fmtHm(win.open.close)}` : "No opening hours saved"}</span>}
                </div>
                <div className="ml-auto flex items-center gap-2.5 max-sm:ml-0">
                  <div className="form-sheet"><DateField mode="date" value={day} onChange={(v) => v && setDay(v)} className="w-40" label="Jump to date" /></div>
                  <ViewSwitch label="Show" value={span} onChange={setSpan} views={[{ id: "day", label: "Day" }, { id: "week", label: "Week" }]} />
                </div>
              </div>
              {!source && <p className="py-6 text-label text-ink-tertiary">Loading…</p>}
              {source && !week && list.length === 0 && (
                <div className="rounded-lg bg-white px-6 py-14 text-center shadow-control">
                  <p className="text-sm font-medium text-ink-primary">No appointments on this day</p>
                  <p className="mt-0.5 text-label text-ink-tertiary">{win.closed ? "The shop is closed this day." : "The day is open for bookings."}</p>
                  {edit && <ControlButton onClick={() => openNew(day)} className="mt-4">Book on this day</ControlButton>}
                </div>
              )}
              {source && (week || list.length > 0) && (<>
                <CalendarGrid label={week ? "Appointments this week" : "Appointments this day"} columns={columns} hours={hours} movable={movable}
                  onOpen={(v) => openVisit(v)}
                  onMove={(v, col, min) => void (week ? moveVisit(v, at(col, min)) : moveVisit(v, at(day, min), col))} />
                {list.some(movable) && <div className="mt-2.5"><CalendarHint /></div>}</>
              )}
            </div>
          );
        })()}
        {view === "agenda" && rows?.length === 0 && <div className="rounded-lg bg-white shadow-control"><EmptyState size="section" icon={<M n="calendar_month" c="text-lg" />} title="No appointments yet" body={edit ? "Create an appointment or wait for online requests." : "Online requests and bookings show here."} action={edit ? <button onClick={() => openNew()} className={buttonClass("secondary", "sm")}>New appointment</button> : undefined} /></div>}
        {view === "agenda" && Object.entries(groups).map(([day, list]) => (
          <div key={day}>
            <h2 className="mb-2.5 text-base font-semibold text-ink-primary">{day}</h2>
            <div className="divide-y divide-hairline overflow-hidden rounded-lg bg-white shadow-control">
              {list.map((b) => {
                const st = (b.status || "booked").toLowerCase();
                return (
                  <div key={b.id} {...clickable(() => openVisit(b))} className="px-4 py-3 flex items-center gap-4 hover:bg-slate-50 transition-colors cursor-pointer">
                    <div className="w-20 shrink-0"><div className="text-sm font-medium tabular-nums text-ink-primary">{time(b.scheduled_for)}</div>{b.duration_min && <div className="text-xs text-ink-tertiary">{b.duration_min} min</div>}</div>
                    <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium text-ink-primary">{b.client_name || "Walk-in"}</div><div className="truncate text-label text-ink-tertiary">{[b.service_name || "Appointment", b.employee_name].filter(Boolean).join(", ")}</div></div>
                    {b.order_id && <span className="text-label text-ink-tertiary max-sm:hidden">Work order created</span>}
                    {statusPill(PILL_KEY[st] || "delivered", { name: STATUS_LABEL[st] || st })}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {drawer && (
        <Drawer title="New appointment" label="New appointment" onClose={() => setDrawer(false)} size="form" z={50}
          footer={<><ControlButton variant="main" className="max-sm:h-11" onClick={create} busy={busy}>{busy ? "Creating…" : "Create appointment"}</ControlButton><ControlButton className="max-sm:h-11" onClick={() => setDrawer(false)}>Cancel</ControlButton></>}>
            <div className="form-sheet space-y-4">
              <div className="relative">
                <label className="mb-1.5 block text-label font-medium text-ink-secondary">Customer</label>
                {f.client_id ? (
                  <div className="glass-input flex items-center justify-between text-ink-primary">
                    <span className="flex items-center gap-1.5"><M n="person" c="text-sm text-ink-tertiary" />{f.client_name}</span>
                    <button type="button" onClick={() => { setF({ ...f, client_id: "", client_name: "" }); setClientQ(""); setClientOpen(true); }} className="hit44 text-sm font-medium text-primary hover:underline">Change</button>
                  </div>
                ) : (
                  <>
                    <input value={clientQ} autoComplete="off" role="combobox" aria-expanded={clientOpen} aria-label="Customer"
                      onChange={(e) => { setClientQ(e.target.value); setF({ ...f, client_id: "", client_name: e.target.value }); setClientOpen(true); }}
                      onFocus={() => setClientOpen(true)} onBlur={() => setTimeout(() => setClientOpen(false), 150)}
                      onKeyDown={(e) => { if (e.key === "Escape" && clientOpen) { e.stopPropagation(); setClientOpen(false); } }}
                      className={inp} placeholder="Search contacts, or type a walk-in name" />
                    {clientOpen && (clientResults.length > 0 || clientQ.trim()) && (
                      <div role="listbox" className="absolute z-20 left-0 right-0 mt-1 bg-white border border-slate-200 rounded-xl shadow-clay-drawer p-1.5 max-h-64 overflow-y-auto">
                        {!clientQ.trim() && <div className="px-2.5 pt-1 pb-0.5 text-xs text-ink-tertiary">Recent contacts</div>}
                        {clientResults.map((r) => (
                          <button key={r.id} type="button" role="option" aria-selected={false} onMouseDown={(e) => { e.preventDefault(); setF({ ...f, client_id: r.id, client_name: r.name }); setClientQ(r.name); setClientOpen(false); }}
                            className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-blue-50/60 text-sm"><span className="font-semibold text-ink-primary">{r.name}</span>{r.phone && <span className="text-ink-tertiary font-mono text-xs">{r.phone}</span>}</button>
                        ))}
                        {clientQ.trim() && (
                          <button type="button" onMouseDown={(e) => { e.preventDefault(); setClientOpen(false); }} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-xs text-ink-secondary"><M n="person_add" c="text-sm" />Use "{clientQ.trim()}" as a walk-in</button>
                        )}
                      </div>
                    )}
                  </>
                )}
              </div>
              <div><label htmlFor="new-service" className="mb-1.5 block text-label font-medium text-ink-secondary">Service</label><TeklySelect id="new-service" value={f.service_id} onChange={(e) => { const s = services.find((x) => x.id === e.target.value); setF({ ...f, service_id: e.target.value, duration_min: s?.duration_min || f.duration_min }); }} className={`${inp} appearance-none`}><option value="">No service</option>{services.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</TeklySelect></div>
              <div><label htmlFor="new-specialist" className="mb-1.5 block text-label font-medium text-ink-secondary">Specialist</label><TeklySelect id="new-specialist" value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })} className={`${inp} appearance-none`}><option value="">Unassigned</option>{emps.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</TeklySelect></div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className="mb-1.5 block text-label font-medium text-ink-secondary">Date</label><DateField mode="date" value={bkDate} onChange={pickDate} label="Date" /></div>
                <div><label className="mb-1.5 block text-label font-medium text-ink-secondary">Duration (min)</label><input type="number" value={f.duration_min} onChange={(e) => setF({ ...f, duration_min: e.target.value })} className={`${inp} tabular-nums`} /></div>
              </div>
              {bkDate && (
                <div>
                  <label className="mb-1.5 block text-label font-medium text-ink-secondary">Available slots</label>
                  {slots === null && <div className="py-1 text-sm text-ink-tertiary">Loading slots…</div>}
                  {slots && slots.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {slots.map((s) => {
                        const on = f.scheduled_for === s.start_iso;
                        return <button key={s.start_iso} onClick={() => setF({ ...f, scheduled_for: s.start_iso })}
                          className={`hit44 h-[34px] rounded-md px-3 text-sm font-medium tabular-nums max-sm:h-11 ${on ? "bg-primary text-white shadow-control-main" : "bg-white text-ink-primary shadow-control hover:bg-slate-50"}`}>{s.start}–{s.end}</button>;
                      })}
                    </div>
                  )}
                  {slots && slots.length === 0 && <div className="py-1 text-sm text-amber-800">{slotMsg}</div>}
                  {!customTime ? (
                    <button type="button" onClick={() => setCustomTime(true)} className="hit44 mt-2.5 text-sm font-medium text-primary hover:underline">Custom time</button>
                  ) : (
                    <div className="mt-2 flex items-center gap-2">
                      <span className="text-label font-medium text-ink-secondary">Custom time</span>
                      <DateField mode="time" value={f.scheduled_for ? f.scheduled_for.slice(11, 16) : ""} onChange={(t) => setF({ ...f, scheduled_for: t ? `${bkDate}T${t}` : "" })} className="w-32" label="Custom time" />
                    </div>
                  )}
                </div>
              )}
              {!bkDate && <p className="text-sm text-ink-tertiary">Pick a date to see open times.</p>}
              <div><label className="mb-1.5 block text-label font-medium text-ink-secondary">Note</label><textarea value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} className={`${inp} !h-20 resize-none py-2`} placeholder="Optional…" /></div>
            </div>
        </Drawer>
      )}
      {sel && (
        <Drawer title={sel.client_name || "Walk-in"} label={`Appointment for ${sel.client_name || "a walk-in"}`} onClose={() => setSel(null)} size="form" z={55}
          sub={<span className="flex flex-wrap items-center gap-x-2.5 gap-y-1">{statusPill(PILL_KEY[sel.status || "booked"] || "delivered", { name: STATUS_LABEL[sel.status || "booked"] || sel.status }, true)}<span>{dayKey(sel.scheduled_for)}, {time(sel.scheduled_for)}</span></span>}
          footer={!sel.order_id && (edit || can("can_create_estimates")) ? <>
            {edit && <ControlButton variant="main" className="max-sm:h-11" disabled={selBusy} onClick={() => convert("work_order")}>Create work order</ControlButton>}
            {can("can_create_estimates") && <ControlButton variant={edit ? "plain" : "main"} className="max-sm:h-11" disabled={selBusy} onClick={() => convert("estimate")}>Create estimate</ControlButton>}
          </> : undefined}>
          <div className="form-sheet">
            <div className="grid grid-cols-2 gap-x-4 gap-y-4 pb-5 sm:grid-cols-4">
              <Value label="Service">{sel.service_name || "Not set"}</Value>
              <Value label="Specialist">{sel.employee_name || "Unassigned"}</Value>
              <Value label="Time">{time(sel.scheduled_for)}{sel.ends_at ? ` to ${time(sel.ends_at)}` : ""}</Value>
              <Value label="Duration">{sel.duration_min ? `${sel.duration_min} min` : "Not set"}</Value>
              {sel.note && <Value label="Note" className="col-span-full"><span className="whitespace-pre-line break-words">{sel.note}</span></Value>}
            </div>
            {sel.order_id && <p className="border-t border-hairline py-4 text-sm text-ink-secondary">Linked to a work order or estimate.</p>}
            {edit && <section aria-label="Status" className="border-t border-hairline py-5">
              <h3 className="text-base font-semibold text-ink-primary">Status</h3>
              <p className="mb-3 text-label text-ink-tertiary">The customer is told when it changes, if that message is on.</p>
              <div className="flex flex-wrap gap-2">
                {["booked", "done", "canceled", "no_show"].map((st) => (
                  <button key={st} type="button" aria-pressed={(sel.status || "booked") === st} disabled={selBusy} onClick={() => setStatus(st)}
                    className={`hit44 h-[34px] rounded-md px-3 text-sm font-medium disabled:opacity-60 max-sm:h-11 ${(sel.status || "booked") === st ? "bg-blue-50 text-primary ring-1 ring-primary" : "bg-white text-ink-primary shadow-control hover:bg-slate-50"}`}>{STATUS_LABEL[st]}</button>
                ))}
              </div>
            </section>}
            {edit && <section aria-label={again ? "Book again" : "Move"} className="border-t border-hairline py-5">
              <h3 className="mb-3 text-base font-semibold text-ink-primary">{again ? "Book it again" : "Move it"}</h3>
              <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-3">
                <div><span className={LABEL}>Date</span><DateField mode="date" value={reDate} onChange={setReDate} label="New date" /></div>
                <div><span className={LABEL}>Time</span><DateField mode="time" value={reTime} onChange={setReTime} label="New time" /></div>
                <div className="max-sm:col-span-2"><label htmlFor="move-to" className={LABEL}>Specialist</label>
                  <TeklySelect id="move-to" value={reEmp} onChange={(e) => setReEmp(e.target.value)} className={`${inp} appearance-none`}>
                    <option value="">Unassigned</option>
                    {sel.employee_id && !emps.some((e) => e.id === sel.employee_id) && <option value={sel.employee_id}>{sel.employee_name || "Staff"}</option>}
                    {emps.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                  </TeklySelect></div>
              </div>
              <ControlButton className="mt-3.5 max-sm:h-11" disabled={selBusy || (!changed && !again)} onClick={reschedule}>{again ? "Book again" : "Move"}</ControlButton>
            </section>}
          </div>
        </Drawer>
      )}
      {toast && <div role="status" className="fixed bottom-20 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-clay-drawer z-[70]">{toast}</div>}
    </Shell>
  );
}
