// The work orders calendar: Day by person, Week and Month by date, and Technicians by person and date.
// A job is the same block in all of them, in its status colour; it moves by dragging it.
import { NO_CUSTOMER } from "../../lib/noCustomer";
import { useState, useEffect, useMemo } from "react";
import { M } from "../../components/Shell";
import { controlClass } from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import CalendarGrid, { type CalColumn, type Visit } from "../appointments/CalendarGrid";
import { Order } from "./types";
import { api, getLocationScope } from "../../api/client";
import { clickable } from "../../lib/clickable";
import { loadFailed, saveFailed } from "../../lib/notice";
import { useMoves } from "../../lib/moves";
import { useMedia } from "../../hooks/useMedia";
import { Avatar, statusTone } from "./look";

type WorkingHours = Record<string, { open?: string; close?: string; closed?: boolean }>;

type Status = { id: string; name?: string; key?: string; status_group?: string; color?: string };
type SchedulerViewProps = {
  allOrders: Order[];
  /** The page's search and Filter menu. The range endpoint takes only dates, so they apply here. */
  filters: { q: string; assignee: string; priority: string; status?: string | null; /** the chosen technician, who may have left since */ assigneeName?: string };
  stOf: (o: Order) => Status | undefined;
  onOpen: (o: Order) => void;
  onRefetch: () => void;
  /** Changes when jobs change elsewhere on the page, so the calendar reads them again. */
  refreshKey: number;
  /** Left out for a role that can't create jobs: the empty slots are then not clickable. */
  onCreate?: (prefill: { assigneeId?: string; scheduledFor?: string }) => void;
  /** Changing a job's time, and handing it to someone else: two separate rights. */
  canMove?: boolean;
  canAssign?: boolean;
};
type Job = { id: string; order_number?: string; status?: string; priority?: number; client_name?: string | null; scheduled_for: string; duration_min?: number; assigned_to_id?: string | null; assigned_to_name?: string | null };
type Person = { id: string; name: string; in_assignees?: boolean; active?: boolean };
const NOBODY = "__un";

export default function SchedulerView({ allOrders, filters, stOf, onOpen, onRefetch, refreshKey, onCreate, canMove = true, canAssign = true }: SchedulerViewProps) {
  const [schedMode, setSchedMode] = useState<"day" | "week" | "month" | "techs">("week");
  const [anchor, setAnchor] = useState<Date>(() => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; });
  const [sched, setSched] = useState<Job[] | null>(null);
  const [drag, setDrag] = useState<Job | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const moves = useMoves<Job>();
  const phone = useMedia("(max-width: 639px)");
  const [workingHours, setWorkingHours] = useState<WorkingHours | null>(null);
  type TechWorkload = { employee_id: string; name: string; scheduled_count: number; scheduled_minutes: number; daily_capacity_minutes: number; utilization_pct: number; location_id?: string | null };
  const [workload, setWorkload] = useState<TechWorkload[]>([]);

  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const locs = r.items || r || [];
      const active = locs.find((l: any) => l.active !== false);
      if (active?.working_hours) setWorkingHours(active.working_hours);
    }).catch(loadFailed("the opening hours"));
  }, []);

  useEffect(() => {
    const dateStr = isoD(anchor);
    api.get<{ technicians: TechWorkload[] }>(`/orders/scheduler/workload?date_str=${dateStr}`).then((r) => setWorkload(r.technicians || [])).catch(() => setWorkload([]));
  }, [anchor, refreshKey]);

  useEffect(() => { api.get<any>("/staff/employees").then((r) => setPeople((r.items || r || []).filter((e: Person) => e.in_assignees !== false && e.active !== false))).catch(() => setPeople([])); }, []);

  const DAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
  const bizHours = useMemo(() => {
    if (!workingHours) return { start: 9, end: 18 };
    let earliest = 24, latest = 0;
    for (const day of Object.values(workingHours)) {
      if (day.closed) continue;
      const openH = day.open ? parseInt(day.open.split(":")[0], 10) : 9;
      const closeH = day.close ? parseInt(day.close.split(":")[0], 10) + (parseInt(day.close.split(":")[1] || "0", 10) > 0 ? 1 : 0) : 18;
      earliest = Math.min(earliest, openH);
      latest = Math.max(latest, closeH);
    }
    if (earliest >= latest) return { start: 9, end: 18 };
    return { start: earliest, end: latest };
  }, [workingHours]);

  const isDayOff = (d: Date) => {
    if (!workingHours) return false;
    const dayKey = DAY_KEYS[d.getDay()];
    return workingHours[dayKey]?.closed === true;
  };

  const isOutsideHours = (d: Date, slotTotal: number) => {
    if (!workingHours) return false;
    const dayKey = DAY_KEYS[d.getDay()];
    const day = workingHours[dayKey];
    if (!day) return false;
    if (day.closed) return true;
    const openH = day.open ? parseInt(day.open.split(":")[0], 10) : 9;
    const closeH = day.close ? parseInt(day.close.split(":")[0], 10) : 18;
    const closeM = day.close ? parseInt(day.close.split(":")[1] || "0", 10) : 0;
    const closeTotal = closeH * 60 + closeM;
    return slotTotal < openH * 60 || slotTotal >= closeTotal;
  };

  const monday = (d: Date) => { const x = new Date(d); x.setHours(0, 0, 0, 0); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };
  const isoD = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  function schedRange(): [Date, Date] {
    if (schedMode === "day") return [anchor, anchor];
    if (schedMode === "month") {
      const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
      const gridStart = monday(first);
      const last = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0);
      const lastMonday = monday(last);
      const gridEnd = new Date(lastMonday); gridEnd.setDate(gridEnd.getDate() + 6);
      return [gridStart, gridEnd];
    }
    const ws = monday(anchor); const we = new Date(ws); we.setDate(we.getDate() + 6);
    return [ws, we];
  }

  const monthWeeks = () => {
    if (schedMode !== "month") return 6;
    const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
    const gridStart = monday(first);
    const last = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0);
    const days = Math.round((last.getTime() - gridStart.getTime()) / 86400000) + 1;
    return Math.min(Math.ceil(days / 7), 6);
  };

  useEffect(() => {
    const [from, to] = schedRange();
    let live = true;
    api.get<any>(`/orders/scheduler/range?from_str=${isoD(from)}&to_str=${isoD(to)}`).then((r) => { if (live && !moves.busy()) setSched(r.items || []); })
      .catch((e) => { if (live) { setSched([]); loadFailed("the schedule")(e); } });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schedMode, anchor, refreshKey]);
  useEffect(() => { setSched(null); }, [schedMode, anchor]);

  const needle = filters.q.toLowerCase();
  const list = (sched || []).filter((o) =>
    (!needle || `${o.order_number || ""} ${o.client_name || ""}`.toLowerCase().includes(needle))
    && (!filters.assignee || (filters.assignee === "__none" ? !o.assigned_to_id : o.assigned_to_id === filters.assignee))
    && (!filters.status || (o.status || "").toLowerCase().replace(/\s+/g, "_") === filters.status)
    && (!filters.priority || (filters.priority === "urgent" ? (o.priority || 0) >= 1 : String(o.priority || 0) === filters.priority)));
  const sameDay = (iso: string, d: Date) => { const x = new Date(iso); return x.getFullYear() === d.getFullYear() && x.getMonth() === d.getMonth() && x.getDate() === d.getDate(); };
  const hhmm = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const step = (n: number) => setAnchor((a) => { const d = new Date(a); if (schedMode === "day") d.setDate(d.getDate() + n); else if (schedMode === "month") return new Date(a.getFullYear(), a.getMonth() + n, 1); // the 31st has no twin in every month
     else d.setDate(d.getDate() + n * 7); return d; });
  const dayItems = (d: Date) => list.filter((o) => o.scheduled_for && sameDay(o.scheduled_for, d)).sort((a, b) => a.scheduled_for.localeCompare(b.scheduled_for));
  const openCard = (o: any) => onOpen(allOrders.find((x) => x.id === o.id) || o);

  // The card moves at once; the server's answer (or its refusal, which puts the card back) follows.
  const save = (o: Job, change: Partial<Job>, what: string) => {
    setSched((prev) => (prev || []).map((x) => (x.id === o.id ? { ...x, ...change } : x)));
    const { assigned_to_name: _name, ...sent } = change;
    if ("assigned_to_id" in sent) sent.assigned_to_id = sent.assigned_to_id || "";     // "" = nobody
    // Each change holds only its own fields, so every refusal is told, also when a later change went through.
    moves.run(o, async (saved) => {
      try { await api.patch(`/orders/${o.id}/schedule`, sent); } catch (e) { saveFailed(what)(e); throw e; }
      return { ...saved, ...change };
    }, (kept) => {
      setSched((prev) => (prev || []).map((x) => (x.id === o.id ? kept : x)));
      onRefetch();
    });
  };
  // Scheduled times are the shop's own clock with no zone; a UTC time would shift for a browser elsewhere.
  const wall = (d: Date, minute: number) => `${isoD(d)}T${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}:00`;
  const minuteOf = (iso: string) => { const d = new Date(iso); return d.getHours() * 60 + d.getMinutes(); };
  const personOf = (o: { assigned_to_id?: string | null }) => o.assigned_to_id || NOBODY;
  const nameOf = (id: string) => columnsOf.find(([x]) => x === id)?.[1];
  const moveTo = (o: Job, d: Date, minute = minuteOf(o.scheduled_for), person = personOf(o)) => {
    const at = wall(d, minute), change: Partial<Job> = {};
    if (at !== o.scheduled_for.slice(0, 19)) change.scheduled_for = at;
    if (person !== personOf(o)) { change.assigned_to_id = person === NOBODY ? null : person; change.assigned_to_name = person === NOBODY ? null : nameOf(person); }
    if (Object.keys(change).length) save(o, change, "move the job");
  };
  const takes = (o: Job, person: string) => canMove && (person === personOf(o) || (canAssign && (person === NOBODY || !people.length || people.some((p) => p.id === person))));
  /** What a date (or a person's date) needs to have a job dropped on it. */
  const drop = (key: string, d: Date, person?: string) => ({
    onDragOver: (e: React.DragEvent) => { if (!drag || (person && !takes(drag, person))) return; e.preventDefault(); if (dropTarget !== key) setDropTarget(key); },
    onDragLeave: (e: React.DragEvent) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDropTarget((k) => (k === key ? null : k)); },
    onDrop: (e: React.DragEvent) => { e.preventDefault(); const o = drag; setDrag(null); setDropTarget(null); if (o && (!person || takes(o, person))) moveTo(o, d, undefined, person); },
  });

  // Everyone who can be given a job, and anyone who already has one here. Nobody comes first.
  const columnsOf: [string, string][] = (() => {
    const all = new Map<string, string>([[NOBODY, "Unassigned"]]);
    [...people].sort((a, b) => a.name.localeCompare(b.name)).forEach((p) => all.set(p.id, p.name));
    (sched || []).forEach((o) => { if (o.assigned_to_id && !all.has(o.assigned_to_id)) all.set(o.assigned_to_id, o.assigned_to_name || "Former staff"); });
    const only = filters.assignee === "__none" ? NOBODY : filters.assignee;
    if (only && !all.has(only)) all.set(only, filters.assigneeName || "Former staff");
    return [...all].filter(([id]) => !only || id === only);
  })();

  const durLabel = (min: number) => min >= 60 ? `${Math.floor(min / 60)}h${min % 60 ? ` ${min % 60}m` : ""}` : `${min}m`;

  const WorkloadBar = ({ techId }: { techId: string }) => {
    const w = workload.find((t) => t.employee_id === techId);
    if (!w) return null;
    const over = w.utilization_pct > 90, color = over ? "bg-rose-500" : w.utilization_pct > 70 ? "bg-amber-500" : "bg-emerald-500";
    return (
      <div className="mt-1.5 flex items-center gap-2">
        <span aria-hidden className="h-1 min-w-6 flex-1 overflow-hidden rounded-full bg-slate-200"><span className={`block h-full rounded-full ${color}`} style={{ width: `${Math.min(w.utilization_pct, 100)}%` }} /></span>
        <span className={`whitespace-nowrap text-xs tabular-nums ${over ? "font-medium text-rose-700" : "text-ink-tertiary"}`}>{durLabel(w.scheduled_minutes)} of {durLabel(w.daily_capacity_minutes)}{getLocationScope() && ", all locations"}</span>
      </div>
    );
  };

  // A bar is a person's whole day, wherever they work; the total is the chosen branch's own people,
  // and those with no branch of their own who have a job there that day.
  const branch = getLocationScope(), team = workload.filter((t) => !branch || t.location_id === branch || (!t.location_id && (sched || []).some((o) => o.assigned_to_id === t.employee_id)));
  const totalMinutes = team.reduce((s, t) => s + t.scheduled_minutes, 0);
  const totalCapacity = team.reduce((s, t) => s + t.daily_capacity_minutes, 0);
  const overCapacity = totalCapacity > 0 && totalMinutes > totalCapacity;

  const who = (o: Job) => o.client_name || NO_CUSTOMER;
  const look = (o: Job) => { const t = statusTone(o.status, stOf(o as unknown as Order)); return { cls: t.cls, style: t.style, dot: <span aria-hidden className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full align-middle ${t.dotCls}`} style={t.dotStyle} />, status: stOf(o as unknown as Order)?.name || o.status || "" }; };
  const aria = (o: Job) => [who(o), o.order_number, look(o).status, o.assigned_to_name].filter(Boolean).join(", ");
  const flag = (o: Job) => (o.priority || 0) >= 1 && <M n="flag" c="ml-auto shrink-0 text-sm text-rose-600" />;
  const dragProps = (o: Job) => ({
    draggable: canMove,
    onDragStart: (e: React.DragEvent) => { e.stopPropagation(); if (e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", o.id); } setDrag(o); },
    onDragEnd: () => { setDrag(null); setDropTarget(null); },
  });
  /** One job on a date: the full block in Week, two lines by technician, one line in Month. */
  const block = (o: Job, size: "full" | "short" | "line") => {
    const l = look(o);
    return (
      <div key={o.id} {...clickable((e) => { e.stopPropagation(); openCard(o); })} {...dragProps(o)} aria-label={`${hhmm(o.scheduled_for)}, ${aria(o)}`} title={size === "full" ? undefined : `${hhmm(o.scheduled_for)} ${aria(o)}`}
        className={`min-w-0 rounded-md text-left text-xs leading-4 transition-shadow hover:shadow-control ${l.cls} ${size === "line" ? "px-1.5 py-0.5" : "px-2 py-1.5"} ${canMove ? "cursor-grab active:cursor-grabbing" : "cursor-pointer"} ${drag?.id === o.id ? "opacity-40" : ""}`} style={l.style}>
        {size === "line" ? <div className="truncate"><span className="tabular-nums">{hhmm(o.scheduled_for)}</span> <span className="font-medium">{who(o)}</span></div> : <>
          <div className="flex items-center gap-1"><span className="truncate tabular-nums">{hhmm(o.scheduled_for)}{size === "full" && ` · ${durLabel(o.duration_min || 60)}`}</span>{flag(o)}</div>
          <div className="truncate text-label font-medium">{who(o)}</div>
          {size === "full" && <>
            <div className="truncate tabular-nums">{o.order_number || o.id.slice(0, 6)}</div>
            <div className="truncate">{l.dot}{l.status}</div>
            {o.assigned_to_name && <div className="mt-1 flex min-w-0 items-center gap-1.5"><Avatar personId={o.assigned_to_id} name={o.assigned_to_name} size={18} /><span className="truncate">{o.assigned_to_name}</span></div>}
          </>}
        </>}
      </div>
    );
  };
  const openDay = (d: Date) => { setAnchor(d); setSchedMode("day"); };

  const [rFrom] = schedRange();
  const label = schedMode === "day" ? anchor.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" })
    : schedMode === "month" ? anchor.toLocaleDateString([], { month: "long", year: "numeric" })
      : `${monday(anchor).toLocaleDateString([], { day: "numeric", month: "short" })} – ${(() => { const e = new Date(monday(anchor)); e.setDate(e.getDate() + 6); return e.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }); })()}`;
  const weekDays = Array.from({ length: 7 }, (_, i) => { const d = new Date(monday(anchor)); d.setDate(d.getDate() + i); return d; });
  const MODES: [typeof schedMode, string][] = [["day", "Day"], ["week", "Week"], ["month", "Month"], ["techs", "Technicians"]];

  const handleEmptyClick = (date: Date, techId?: string) => {
    const scheduledFor = `${isoD(date)}T09:00:00`;
    onCreate?.({ assigneeId: techId, scheduledFor });
  };

  const tall = "max(420px, calc(100vh - 326px))";   // the page's own head, so the calendar ends with the screen
  const fmtLong = (d: Date) => d.toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" });
  const nWeeks = monthWeeks();
  const arrow = controlClass("plain", false, "w-[34px] !px-0 max-sm:h-11 max-sm:w-11");

  return (
    <div>
      <div className="mb-3.5 flex flex-wrap items-center gap-2.5">
        <ViewSwitch label="Calendar" value={schedMode} onChange={setSchedMode} views={MODES.map(([id, label]) => ({ id, label }))} />
        <button aria-label="Previous" onClick={() => step(-1)} className={arrow}><M n="chevron_left" c="text-base" /></button>
        <button onClick={() => { const d = new Date(); d.setHours(0, 0, 0, 0); setAnchor(d); }} className={controlClass("plain", false, "max-sm:h-11")}>Today</button>
        <button aria-label="Next" onClick={() => step(1)} className={arrow}><M n="chevron_right" c="text-base" /></button>
        <span className="ml-1 text-sm font-medium text-ink-primary">{label}</span>
        {sched === null && <span className="ml-2 text-label text-ink-tertiary">Loading…</span>}
        <span className="ml-auto text-label tabular-nums text-ink-tertiary">{list.length} scheduled</span>
      </div>

      {schedMode === "day" && overCapacity && (
        <p className="mb-3 flex items-center gap-2 text-label font-medium text-rose-700"><M n="warning" c="text-base" />Over capacity: {durLabel(totalMinutes)} scheduled, {durLabel(totalCapacity)} available</p>
      )}

      {schedMode === "day" && (() => {
        const items = dayItems(anchor);
        // Opening hours, stretched when a job sits outside them so none is left off the grid.
        const first = Math.min(bizHours.start, ...items.map((o) => Math.floor(minuteOf(o.scheduled_for) / 60)));
        const last = Math.min(24, Math.max(bizHours.end, ...items.map((o) => Math.ceil((minuteOf(o.scheduled_for) + (o.duration_min || 60)) / 60))));
        const columns: CalColumn[] = columnsOf.map(([id, name]) => ({
          id, title: name, icon: <Avatar personId={id === NOBODY ? null : id} name={id === NOBODY ? "" : name} size={24} />,
          extra: id === NOBODY ? undefined : <WorkloadBar techId={id} />,
          visits: items.filter((o) => personOf(o) === id) as Visit[],
        }));
        const job = (v: Visit) => v as Job;
        return (
          <CalendarGrid label={`Jobs on ${fmtLong(anchor)}`} columns={columns} hours={Array.from({ length: last - first }, (_, i) => first + i)} maxHeight={tall}
            movable={() => canMove} accepts={(v, id) => takes(job(v), id)} closedAt={(min) => isOutsideHours(anchor, min)}
            look={(v) => { const o = job(v), l = look(o); return { cls: l.cls, style: l.style, title: who(o), aria: aria(o), lines: [<span className="tabular-nums">{o.order_number}</span>, <>{l.dot}{l.status}</>, durLabel(o.duration_min || 60)] }; }}
            onOpen={(v) => openCard(v)} onMove={(v, id, min) => moveTo(job(v), anchor, min, id)}
            onResize={canMove ? (v, min) => save(job(v), { duration_min: min }, "change the length of the job") : undefined}
            onAdd={onCreate && ((id, min) => onCreate({ assigneeId: id === NOBODY ? undefined : id, scheduledFor: wall(anchor, min) }))} />
        );
      })()}

      {/* Seven columns; on a phone the same days follow each other down the page. */}
      {schedMode === "week" && (
        <div className="overflow-x-auto rounded-lg bg-white shadow-control">
          <div className="grid sm:min-w-[840px] sm:grid-cols-7" style={phone ? undefined : { minHeight: tall }}>
            {weekDays.map((d) => {
              const items = dayItems(d), isToday = d.getTime() === today.getTime(), dayOff = isDayOff(d), key = isoD(d), here = !!drag && dropTarget === key;
              return (
                <section key={key} aria-label={fmtLong(d)} {...drop(key, d)}
                  className={`flex min-w-0 flex-col border-hairline transition-colors max-sm:border-t max-sm:first:border-t-0 sm:border-l sm:first:border-l-0 ${here ? "bg-blue-50 ring-2 ring-inset ring-primary" : dayOff ? "bg-slate-50" : ""}`}>
                  <div className="flex items-center gap-2 border-hairline px-3 py-2.5 sm:border-b">
                    <button type="button" onClick={() => openDay(d)} title="Open this day" className="hit44 min-w-0 flex-1 text-left max-sm:flex max-sm:items-baseline max-sm:gap-2">
                      <span className={`block truncate text-sm font-medium hover:underline ${isToday ? "text-primary" : "text-ink-primary"}`}>{d.toLocaleDateString([], { weekday: "short" })} {d.getDate()}</span>
                      <span className="block truncate text-xs text-ink-tertiary">{items.length ? `${items.length} job${items.length === 1 ? "" : "s"}` : dayOff ? "Closed" : "No jobs"}</span>
                    </button>
                    {onCreate && <button type="button" aria-label={`Add a job on ${fmtLong(d)}`} title="Add a job" onClick={() => handleEmptyClick(d)} className="hit44 grid h-7 w-7 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="add" c="text-base" /></button>}
                  </div>
                  <div className="flex flex-1 flex-col gap-1.5 p-2 max-sm:px-3 max-sm:pb-3 max-sm:pt-0 max-sm:empty:hidden">{items.map((o) => block(o, "full"))}</div>
                </section>
              );
            })}
          </div>
        </div>
      )}

      {schedMode === "month" && (
        <div className="overflow-hidden rounded-lg bg-white shadow-control">
          <div className="grid grid-cols-7">
            {weekDays.map((d, i) => <div key={i} className={`truncate px-2.5 py-2.5 text-label font-medium text-ink-tertiary max-sm:px-0 max-sm:text-center ${i ? "border-l border-hairline max-sm:border-l-0" : ""}`}>{d.toLocaleDateString([], { weekday: "short" })}</div>)}
            {Array.from({ length: nWeeks * 7 }, (_, i) => { const d = new Date(rFrom); d.setDate(d.getDate() + i); return d; }).map((d, i) => {
              const items = dayItems(d), inMonth = d.getMonth() === anchor.getMonth(), isToday = d.getTime() === today.getTime(), key = isoD(d), here = !!drag && dropTarget === key;
              const cell = `min-w-0 border-t border-hairline ${i % 7 ? "border-l" : ""}`, num = isToday ? "font-semibold text-primary" : inMonth ? "text-ink-secondary" : "text-ink-tertiary";
              // A phone has no room for names: the day shows a dot per job and opens the day itself.
              if (phone) return (
                <button key={key} type="button" onClick={() => openDay(d)} aria-label={`${fmtLong(d)}, ${items.length} job${items.length === 1 ? "" : "s"}`} className={`${cell} flex h-14 flex-col items-center gap-1.5 pt-2 text-sm tabular-nums ${num} ${isToday ? "bg-blue-50" : ""}`}>
                  {d.getDate()}
                  <span aria-hidden className="flex gap-0.5">{items.slice(0, 4).map((o) => { const t = statusTone(o.status, stOf(o as unknown as Order)); return <span key={o.id} className={`h-1.5 w-1.5 rounded-full ${t.dotCls}`} style={t.dotStyle} />; })}</span>
                </button>
              );
              const free = onCreate && items.length === 0;
              return (
                <div key={key} {...drop(key, d)} aria-label={free ? `Add a job on ${fmtLong(d)}` : undefined} {...clickable(free && (() => handleEmptyClick(d)))}
                  className={`group ${cell} min-h-[106px] p-1.5 transition-colors ${here ? "bg-blue-50 ring-2 ring-inset ring-primary" : free ? "cursor-pointer hover:bg-slate-50" : ""} ${!here && (isDayOff(d) || !inMonth) ? "bg-slate-50" : ""}`}>
                  <div className={`mb-1 flex items-center justify-between px-1 text-label tabular-nums ${num}`}>{d.getDate()}{free && <M n="add" c="text-sm text-ink-tertiary opacity-0 group-hover:opacity-100" />}</div>
                  <div className="space-y-1">
                    {items.slice(0, 3).map((o) => block(o, "line"))}
                    {items.length > 3 && <button type="button" onClick={() => openDay(d)} className="hit44 px-1.5 text-xs font-medium text-primary hover:underline">{items.length - 3} more</button>}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {schedMode === "techs" && (
        <div className="overflow-auto rounded-lg bg-white shadow-control" style={{ maxHeight: tall }}>
          <div className="min-w-[980px]">
            <div className="sticky top-0 z-20 grid bg-white" style={{ gridTemplateColumns: "190px repeat(7, minmax(0, 1fr))" }}>
              <div className="sticky left-0 bg-white px-3 py-2.5 text-label font-medium text-ink-tertiary">Technician</div>
              {weekDays.map((d) => <div key={isoD(d)} className={`truncate border-l border-hairline px-3 py-2.5 text-label font-medium ${d.getTime() === today.getTime() ? "text-primary" : "text-ink-tertiary"}`}>{d.toLocaleDateString([], { weekday: "short" })} {d.getDate()}</div>)}
            </div>
            {columnsOf.map(([tid, name]) => {
              const week = weekDays.flatMap(dayItems).filter((o) => personOf(o) === tid);
              return (
                <div key={tid} className="grid border-t border-hairline" style={{ gridTemplateColumns: "190px repeat(7, minmax(0, 1fr))" }}>
                  <div className="sticky left-0 z-10 flex min-w-0 items-start gap-2 bg-white px-3 py-2.5">
                    <Avatar personId={tid === NOBODY ? null : tid} name={tid === NOBODY ? "" : name} size={24} />
                    <span className="min-w-0"><span className="block truncate text-sm font-medium text-ink-primary">{name}</span><span className="block truncate text-xs text-ink-tertiary">{week.length ? `${week.length} job${week.length === 1 ? "" : "s"} · ${durLabel(week.reduce((n, o) => n + (o.duration_min || 60), 0))}` : "No jobs"}</span></span>
                  </div>
                  {weekDays.map((d) => {
                    const items = week.filter((o) => sameDay(o.scheduled_for, d)), key = `${isoD(d)}_${tid}`, here = !!drag && dropTarget === key, free = onCreate && items.length === 0;
                    return (
                      <div key={key} {...drop(key, d, tid)} aria-label={free ? `Add a job for ${name} on ${fmtLong(d)}` : undefined} {...clickable(free && (() => handleEmptyClick(d, tid === NOBODY ? undefined : tid)))}
                        className={`group min-h-[60px] min-w-0 space-y-1 border-l border-hairline p-1.5 transition-colors ${here ? "bg-blue-50 ring-2 ring-inset ring-primary" : isDayOff(d) ? "bg-slate-50" : ""} ${free ? "grid cursor-pointer place-items-center hover:bg-slate-50" : ""}`}>
                        {free && <M n="add" c="text-base text-ink-tertiary opacity-0 group-hover:opacity-100" />}
                        {items.map((o) => block(o, "short"))}
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
