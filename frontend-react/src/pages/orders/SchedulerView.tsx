import { useState, useEffect, useCallback, useMemo } from "react";
import { M } from "../../components/Shell";
import { Order } from "./types";
import { api } from "../../api/client";
import WODrawer from "./WODrawer";

type WorkingHours = Record<string, { open?: string; close?: string; closed?: boolean }>;

type Status = { id: string; name?: string; key?: string; status_group?: string; color?: string };
type SchedulerViewProps = {
  statuses: Status[];
  allOrders: Order[];
  pill: (status?: string, st?: Status) => React.ReactNode;
  PILL: Record<string, [string, string]>;
  norm: (s?: string) => string;
  stOf: (o: Order) => Status | undefined;
  onRefetch: () => void;
  onCreate: (prefill: { assigneeId?: string; scheduledFor?: string }) => void;
};

export default function SchedulerView({ allOrders, PILL, norm, stOf, onRefetch, onCreate }: SchedulerViewProps) {
  const [schedMode, setSchedMode] = useState<"day" | "week" | "month" | "techs">("week");
  const [anchor, setAnchor] = useState<Date>(() => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; });
  const [sched, setSched] = useState<any[] | null>(null);
  const [slideOrder, setSlideOrder] = useState<Order | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [resizing, setResizing] = useState<{ id: string; startY: number; startDur: number } | null>(null);
  const [workingHours, setWorkingHours] = useState<WorkingHours | null>(null);
  type TechWorkload = { employee_id: string; name: string; scheduled_count: number; scheduled_minutes: number; daily_capacity_minutes: number; utilization_pct: number; skills: string[] };
  const [workload, setWorkload] = useState<TechWorkload[]>([]);
  const [workloadTick, setWorkloadTick] = useState(0);

  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const locs = r.items || r || [];
      const active = locs.find((l: any) => l.active !== false);
      if (active?.working_hours) setWorkingHours(active.working_hours);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    const dateStr = isoD(anchor);
    api.get<{ technicians: TechWorkload[] }>(`/orders/scheduler/workload?date_str=${dateStr}`).then((r) => setWorkload(r.technicians || [])).catch(() => setWorkload([]));
  }, [anchor, workloadTick]);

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

  const isOutsideHours = (d: Date, hour: number) => {
    if (!workingHours) return false;
    const dayKey = DAY_KEYS[d.getDay()];
    const day = workingHours[dayKey];
    if (!day) return false;
    if (day.closed) return true;
    const openH = day.open ? parseInt(day.open.split(":")[0], 10) : 9;
    const closeH = day.close ? parseInt(day.close.split(":")[0], 10) : 18;
    const closeM = day.close ? parseInt(day.close.split(":")[1] || "0", 10) : 0;
    const closeTotal = closeH * 60 + closeM;
    const slotTotal = hour * 60;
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
    setSched(null);
    api.get<any>(`/orders/scheduler/range?from_str=${isoD(from)}&to_str=${isoD(to)}`).then((r) => setSched(r.items || [])).catch(() => setSched([]));
  }, [schedMode, anchor]);

  const list = sched || [];
  const sameDay = (iso: string, d: Date) => { const x = new Date(iso); return x.getFullYear() === d.getFullYear() && x.getMonth() === d.getMonth() && x.getDate() === d.getDate(); };
  const hhmm = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const step = (n: number) => setAnchor((a) => { const d = new Date(a); if (schedMode === "day") d.setDate(d.getDate() + n); else if (schedMode === "month") d.setMonth(d.getMonth() + n); else d.setDate(d.getDate() + n * 7); return d; });
  const dayItems = (d: Date) => list.filter((o) => o.scheduled_for && sameDay(o.scheduled_for, d)).sort((a, b) => a.scheduled_for.localeCompare(b.scheduled_for));
  const openCard = (o: any) => setSlideOrder(allOrders.find((x) => x.id === o.id) || o);

  const reschedule = useCallback(async (orderId: string, newDate: Date) => {
    const order = list.find((o) => o.id === orderId);
    if (!order) return;
    const oldDt = new Date(order.scheduled_for);
    const newDt = new Date(newDate);
    newDt.setHours(oldDt.getHours(), oldDt.getMinutes(), 0, 0);
    const scheduled_for = newDt.toISOString();
    setSched((prev) => (prev || []).map((o) => o.id === orderId ? { ...o, scheduled_for } : o));
    try {
      await api.patch(`/orders/${orderId}/schedule`, { scheduled_for });
      onRefetch(); setWorkloadTick((t) => t + 1);
    } catch {
      setSched((prev) => (prev || []).map((o) => o.id === orderId ? { ...o, scheduled_for: order.scheduled_for } : o));
    }
  }, [list, onRefetch]);

  const updateDuration = useCallback(async (orderId: string, durationMin: number) => {
    const clamped = Math.max(15, Math.min(480, Math.round(durationMin / 15) * 15));
    setSched((prev) => (prev || []).map((o) => o.id === orderId ? { ...o, duration_min: clamped } : o));
    try {
      await api.patch(`/orders/${orderId}/schedule`, { duration_min: clamped });
      onRefetch(); setWorkloadTick((t) => t + 1);
    } catch {
      onRefetch();
    }
  }, [onRefetch]);

  const onDragStart = (e: React.DragEvent, orderId: string) => {
    setDragId(orderId);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", orderId);
    if (e.currentTarget instanceof HTMLElement) e.currentTarget.style.opacity = "0.5";
  };
  const onDragEnd = (e: React.DragEvent) => {
    setDragId(null); setDropTarget(null);
    if (e.currentTarget instanceof HTMLElement) e.currentTarget.style.opacity = "1";
  };
  const onDragOver = (e: React.DragEvent, dateKey: string) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; setDropTarget(dateKey); };
  const onDragLeave = () => setDropTarget(null);
  const onDrop = (e: React.DragEvent, targetDate: Date) => {
    e.preventDefault();
    const orderId = e.dataTransfer.getData("text/plain");
    if (orderId) reschedule(orderId, targetDate);
    setDragId(null); setDropTarget(null);
  };

  useEffect(() => {
    if (!resizing) return;
    const onMove = (e: MouseEvent) => {
      if (!resizing) return;
      const dy = e.clientY - resizing.startY;
      const newDur = resizing.startDur + Math.round(dy / 2);
      const clamped = Math.max(15, Math.min(480, Math.round(newDur / 15) * 15));
      setSched((prev) => (prev || []).map((o) => o.id === resizing.id ? { ...o, duration_min: clamped } : o));
    };
    const onUp = () => {
      if (resizing) {
        const order = list.find((o) => o.id === resizing.id);
        if (order) updateDuration(resizing.id, order.duration_min || 60);
      }
      setResizing(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => { window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); };
  }, [resizing, list, updateDuration]);

  const durLabel = (min: number) => min >= 60 ? `${Math.floor(min / 60)}h${min % 60 ? ` ${min % 60}m` : ""}` : `${min}m`;

  const WorkloadBar = ({ techId }: { techId: string }) => {
    const w = workload.find((t) => t.employee_id === techId);
    if (!w) return null;
    const pct = Math.min(w.utilization_pct, 100);
    const color = w.utilization_pct > 90 ? "bg-red-500" : w.utilization_pct > 70 ? "bg-amber-500" : "bg-emerald-500";
    return (
      <div className="mt-1 flex items-center gap-1.5" title={`${w.scheduled_minutes} of ${w.daily_capacity_minutes} min`}>
        <div className="flex-1 h-1.5 rounded-full bg-slate-200 overflow-hidden">
          <div className={`h-full rounded-full ${color} transition-all`} style={{ width: `${pct}%` }} />
        </div>
        <span className={`text-[10px] font-bold tabular-nums ${w.utilization_pct > 90 ? "text-red-600" : "text-ink-tertiary"}`}>{w.utilization_pct}%</span>
      </div>
    );
  };

  const totalMinutes = workload.reduce((s, t) => s + t.scheduled_minutes, 0);
  const totalCapacity = workload.reduce((s, t) => s + t.daily_capacity_minutes, 0);
  const overCapacity = totalCapacity > 0 && totalMinutes > totalCapacity;

  const DragCard = ({ o, showTime = true, compact = false }: { o: any; showTime?: boolean; compact?: boolean }) => {
    const key = norm(o.status); const [cls, dot] = PILL[key] || ["bg-slate-100 text-slate-700", "bg-slate-500"];
    const dur = o.duration_min || 60;
    return (
      <div
        draggable
        onDragStart={(e) => onDragStart(e, o.id)}
        onDragEnd={onDragEnd}
        className={`group/card relative w-full text-left bg-white rounded-lg border shadow-clay-sm hover:border-primary/40 transition-colors select-none ${dragId === o.id ? "border-primary/60 ring-1 ring-primary/20" : "border-slate-200/80"} ${compact ? "p-1" : "p-2"} cursor-grab active:cursor-grabbing`}
      >
        <button onClick={() => openCard(o)} className="w-full text-left">
          <div className="flex items-center justify-between gap-1">
            <span className={`font-mono font-bold text-primary truncate ${compact ? "text-[10px]" : "text-[11px]"}`}>{o.order_number || o.id?.slice(0, 6)}</span>
            {showTime && <span className={`font-semibold text-ink-tertiary flex-shrink-0 ${compact ? "text-[10px]" : "text-[11px]"}`}>{hhmm(o.scheduled_for)}</span>}
          </div>
          {!compact && <div className="text-[11px] font-bold text-ink-primary truncate">{o.client_name || "Walk-in"}</div>}
          <div className={`flex items-center justify-between gap-1 ${compact ? "" : "mt-1"}`}>
            <span className={`px-1.5 py-0.5 rounded-full font-semibold inline-flex items-center gap-1 ${cls} ${compact ? "text-[10px]" : "text-[11px]"}`}><span className={`w-1 h-1 rounded-full ${dot}`} />{stOf(o)?.name || (o.status || "").replace(/_/g, " ")}</span>
            {!compact && o.assigned_to_name && <span className="text-[11px] text-ink-tertiary truncate">{o.assigned_to_name}</span>}
          </div>
          {!compact && <div className="mt-1 flex items-center gap-1 text-[10px] text-ink-tertiary"><M n="schedule" c="text-xs" />{durLabel(dur)}</div>}
        </button>
        {!compact && (
          <div
            onMouseDown={(e) => { e.preventDefault(); e.stopPropagation(); setResizing({ id: o.id, startY: e.clientY, startDur: dur }); }}
            className="absolute bottom-0 left-2 right-2 h-2 cursor-ns-resize flex items-center justify-center opacity-0 group-hover/card:opacity-100 transition-opacity"
          >
            <div className="w-8 h-0.5 rounded-full bg-slate-300" />
          </div>
        )}
      </div>
    );
  };

  const [rFrom] = schedRange();
  const label = schedMode === "day" ? anchor.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" })
    : schedMode === "month" ? anchor.toLocaleDateString([], { month: "long", year: "numeric" })
      : `${monday(anchor).toLocaleDateString([], { day: "numeric", month: "short" })} - ${(() => { const e = new Date(monday(anchor)); e.setDate(e.getDate() + 6); return e.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }); })()}`;
  const weekDays = Array.from({ length: 7 }, (_, i) => { const d = new Date(monday(anchor)); d.setDate(d.getDate() + i); return d; });
  const MODES: [typeof schedMode, string][] = [["day", "Day"], ["week", "Week"], ["month", "Month"], ["techs", "Techs"]];

  const handleEmptyClick = (date: Date, techId?: string, _techName?: string) => {
    const scheduledFor = `${isoD(date)}T09:00:00`;
    onCreate({ assigneeId: techId, scheduledFor });
  };

  const nWeeks = monthWeeks();

  return (
    <div>
      <div className="flex items-center gap-2 mb-3 flex-wrap">
        <div className="flex items-center bg-slate-100 p-0.5 rounded-lg border border-slate-200/70 text-xs">
          {MODES.map(([m, l]) => <button key={m} onClick={() => setSchedMode(m)} className={`px-2.5 py-1 rounded-md font-semibold ${schedMode === m ? "bg-white text-ink-primary shadow-xs" : "text-ink-tertiary hover:text-ink-primary"}`}>{l}</button>)}
        </div>
        <button aria-label="Previous" onClick={() => step(-1)} className="w-8 h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 flex items-center justify-center text-ink-secondary"><M n="chevron_left" c="text-base" /></button>
        <button onClick={() => { const d = new Date(); d.setHours(0, 0, 0, 0); setAnchor(d); }} className="px-3 h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-ink-secondary">Today</button>
        <button aria-label="Next" onClick={() => step(1)} className="w-8 h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 flex items-center justify-center text-ink-secondary"><M n="chevron_right" c="text-base" /></button>
        <span className="text-sm font-bold text-ink-primary ml-1">{label}</span>
        {sched === null && <span className="text-xs text-ink-tertiary ml-2">Loading...</span>}
        <span className="ml-auto text-[11px] font-semibold text-ink-tertiary">{list.length} scheduled</span>
      </div>

      {overCapacity && (
        <div className="mb-3 px-3 py-2 rounded-xl border border-red-200 bg-red-50 flex items-center gap-2">
          <M n="warning" c="text-base text-red-600" />
          <span className="text-xs font-semibold text-red-700">Over capacity: {durLabel(totalMinutes)} scheduled vs {durLabel(totalCapacity)} available</span>
        </div>
      )}

      {/* DAY — time-grid with tech columns */}
      {schedMode === "day" && (() => {
        const items = dayItems(anchor);
        const START_HOUR = bizHours.start, END_HOUR = bizHours.end, SLOT_MIN = 30;
        const slots = Array.from({ length: (END_HOUR - START_HOUR) * 60 / SLOT_MIN }, (_, i) => {
          const totalMin = START_HOUR * 60 + i * SLOT_MIN;
          const h = Math.floor(totalMin / 60), m = totalMin % 60;
          return { h, m, label: `${String(h % 12 || 12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`, totalMin };
        });
        const SLOT_H = 42;
        const totalGridH = slots.length * SLOT_H;
        const techMap = new Map<string, string>();
        techMap.set("__un", "Not assigned");
        items.forEach((o) => { const id = o.assigned_to_id || "__un"; if (!techMap.has(id)) techMap.set(id, o.assigned_to_name || "Unassigned"); });
        const techs = [...techMap.entries()];
        const topOf = (iso: string) => { const d = new Date(iso); const min = d.getHours() * 60 + d.getMinutes(); return ((min - START_HOUR * 60) / SLOT_MIN) * SLOT_H; };
        const heightOf = (dur: number) => Math.max((dur / SLOT_MIN) * SLOT_H, SLOT_H * 0.6);
        return (
          <div className="overflow-x-auto">
            <div className="min-w-[600px]">
              <div className="grid sticky top-0 z-10 bg-white border-b border-slate-200/70" style={{ gridTemplateColumns: `64px repeat(${techs.length}, 1fr)` }}>
                <div className="px-1 py-2 text-[11px] font-bold text-ink-tertiary" />
                {techs.map(([tid, tname]) => (
                  <div key={tid} className="px-2 py-2 text-center border-l border-slate-200/60">
                    <div className="flex items-center justify-center gap-1.5">
                      {tid !== "__un" && <span className="w-6 h-6 rounded-full bg-primary grid place-items-center text-white text-[10px] font-bold flex-shrink-0">{(tname || "?").slice(0, 2).toUpperCase()}</span>}
                      {tid === "__un" && <M n="person_off" c="text-base text-ink-tertiary" />}
                      <span className="text-xs font-bold text-ink-primary truncate">{tname}</span>
                    </div>
                    {tid !== "__un" && <WorkloadBar techId={tid} />}
                  </div>
                ))}
              </div>
              <div className="grid" style={{ gridTemplateColumns: `64px repeat(${techs.length}, 1fr)` }}>
                <div className="relative" style={{ height: totalGridH }}>
                  {slots.map((s, i) => (
                    <div key={i} className="absolute right-0 left-0 flex items-start justify-end pr-2" style={{ top: i * SLOT_H }}>
                      <span className="text-[11px] tabular-nums font-semibold text-ink-tertiary -mt-1.5">{s.label}</span>
                    </div>
                  ))}
                </div>
                {techs.map(([tid]) => {
                  const techItems = items.filter((o) => (o.assigned_to_id || "__un") === tid);
                  return (
                    <div key={tid} className="relative border-l border-slate-200/60" style={{ height: totalGridH }}>
                      {slots.map((s, i) => {
                        const outside = isOutsideHours(anchor, s.h);
                        return (
                          <div key={i}
                            onClick={() => { const scheduledFor = `${isoD(anchor)}T${String(START_HOUR + Math.floor((i * SLOT_MIN) / 60)).padStart(2, "0")}:${String((i * SLOT_MIN) % 60).padStart(2, "0")}:00`; onCreate({ assigneeId: tid === "__un" ? undefined : tid, scheduledFor }); }}
                            className={`absolute left-0 right-0 border-t border-slate-100 hover:bg-primary/5 cursor-pointer transition-colors ${outside ? "bg-slate-50/80" : ""}`}
                            style={{ top: i * SLOT_H, height: SLOT_H }}
                          >
                            {outside && <div className="absolute inset-0 bg-[repeating-linear-gradient(45deg,transparent,transparent_4px,rgba(148,163,184,0.08)_4px,rgba(148,163,184,0.08)_8px)]" />}
                          </div>
                        );
                      })}
                      {techItems.map((o) => {
                        const dur = o.duration_min || 60;
                        const top = topOf(o.scheduled_for);
                        const h = heightOf(dur);
                        const key = norm(o.status); const [cls, dot] = PILL[key] || ["bg-slate-100 text-slate-700", "bg-slate-500"];
                        return (
                          <div key={o.id} className="absolute left-1 right-1 z-[5]" style={{ top, height: h }}>
                            <button onClick={() => openCard(o)} className={`w-full h-full text-left rounded-lg border shadow-clay-sm overflow-hidden px-1.5 py-1 ${cls} border-current/10 hover:ring-1 hover:ring-primary/30`}>
                              <div className="flex items-center gap-1">
                                <span className="font-mono font-bold text-[10px] truncate">{o.order_number || o.id?.slice(0, 6)}</span>
                                <span className="text-[10px] font-semibold flex-shrink-0">{hhmm(o.scheduled_for)}</span>
                              </div>
                              {h > SLOT_H * 0.8 && <div className="text-[10px] font-bold truncate">{o.client_name || "Walk-in"}</div>}
                              {h > SLOT_H * 1.2 && (
                                <div className="flex items-center gap-1 mt-0.5">
                                  <span className={`w-1.5 h-1.5 rounded-full ${dot} flex-shrink-0`} />
                                  <span className="text-[10px] font-semibold truncate">{stOf(o)?.name || o.status}</span>
                                </div>
                              )}
                              {h > SLOT_H * 1.5 && <div className="text-[10px] mt-0.5 opacity-70">{durLabel(dur)}</div>}
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        );
      })()}

      {/* WEEK */}
      {schedMode === "week" && (
        <div className="grid grid-cols-7 gap-2">
          {weekDays.map((d) => {
            const items = dayItems(d); const isToday = d.getTime() === today.getTime();
            const isPast = d.getTime() < today.getTime();
            const dayOff = isDayOff(d);
            const dateKey = isoD(d);
            const isDropHere = dropTarget === dateKey && dragId !== null;
            return (
              <div key={d.toISOString()}
                onDragOver={(e) => onDragOver(e, dateKey)} onDragLeave={onDragLeave} onDrop={(e) => onDrop(e, d)}
                className={`rounded-2xl border flex flex-col min-h-[200px] transition-colors ${isDropHere ? "border-primary bg-primary/10 ring-2 ring-primary/30" : isToday ? "border-primary/40 bg-primary/5 ring-1 ring-primary/20" : dayOff ? "border-slate-200/50 bg-slate-100/50" : isPast ? "border-slate-200/50 bg-slate-50/30" : "border-slate-200/70 bg-slate-50/60"}`}>
                <div className={`px-2.5 py-2 border-b text-center ${isToday ? "border-primary/30" : "border-slate-200/70"}`}>
                  <div className={`text-[11px] font-bold ${isPast && !isToday ? "text-ink-tertiary/50" : "text-ink-tertiary"}`}>{d.toLocaleDateString([], { weekday: "short" })}</div>
                  <div className={`text-sm font-bold ${isToday ? "text-primary" : isPast ? "text-ink-tertiary/60" : "text-ink-primary"}`}>{d.getDate()}</div>
                  {dayOff && items.length === 0 && <div className="text-[10px] font-semibold mt-0.5 text-ink-tertiary/60">Closed</div>}
                  {items.length > 0 && <div className={`text-[10px] font-semibold mt-0.5 ${isToday ? "text-primary/70" : "text-ink-tertiary"}`}>{items.length} job{items.length !== 1 ? "s" : ""}</div>}
                </div>
                <div className="p-1.5 space-y-1.5 overflow-y-auto flex-1">
                  {items.length === 0 && (
                    <button onClick={() => handleEmptyClick(d)} className="w-full h-full min-h-[60px] text-[11px] text-ink-tertiary text-center py-3 rounded-lg border border-dashed border-slate-200 hover:border-primary/40 hover:text-primary hover:bg-primary/5 transition-colors flex items-center justify-center gap-0.5">
                      <M n="add" c="text-xs" />
                    </button>
                  )}
                  {items.map((o) => <DragCard key={o.id} o={o} />)}
                  {items.length > 0 && (
                    <button onClick={() => handleEmptyClick(d)} className="w-full text-[11px] text-ink-tertiary py-1.5 text-center rounded-lg border border-dashed border-transparent hover:border-primary/30 hover:text-primary transition-colors flex items-center justify-center gap-0.5 opacity-0 hover:opacity-100">
                      <M n="add" c="text-xs" />
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* MONTH */}
      {schedMode === "month" && (
        <div>
          <div className="grid grid-cols-7 gap-1 mb-1">
            {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((w) => <div key={w} className="text-[11px] font-bold text-ink-tertiary text-center py-1">{w}</div>)}
          </div>
          <div className="grid grid-cols-7 gap-1">
            {Array.from({ length: nWeeks * 7 }, (_, i) => { const d = new Date(rFrom); d.setDate(d.getDate() + i); return d; }).map((d) => {
              const items = dayItems(d); const inMonth = d.getMonth() === anchor.getMonth(); const isToday = d.getTime() === today.getTime();
              const dayOff = isDayOff(d);
              const dateKey = isoD(d);
              const isDropHere = dropTarget === dateKey && dragId !== null;
              return (
                <div key={d.toISOString()}
                  onDragOver={(e) => onDragOver(e, dateKey)} onDragLeave={onDragLeave} onDrop={(e) => onDrop(e, d)}
                  onClick={() => { if (items.length === 0) handleEmptyClick(d); }}
                  className={`rounded-lg border p-1 min-h-[92px] transition-colors ${items.length === 0 && !isDropHere ? "cursor-pointer hover:border-primary/40 hover:bg-primary/5" : ""} ${isDropHere ? "border-primary bg-primary/10 ring-2 ring-primary/30" : isToday ? "border-primary/40 bg-primary/5" : dayOff && inMonth ? "border-slate-200/50 bg-slate-100/50" : inMonth ? "border-slate-200/70 bg-white" : "border-slate-100 bg-slate-50/40"}`}>
                  <div className={`text-[11px] font-bold mb-1 ${isToday ? "text-primary" : inMonth ? "text-ink-secondary" : "text-ink-tertiary"}`}>{d.getDate()}</div>
                  <div className="space-y-0.5">
                    {items.slice(0, 3).map((o) => {
                      const k = norm(o.status); const [cls2] = PILL[k] || ["bg-slate-100 text-slate-700"];
                      return (
                        <div key={o.id} draggable onDragStart={(e) => onDragStart(e, o.id)} onDragEnd={onDragEnd} className="cursor-grab active:cursor-grabbing">
                          <button onClick={(e) => { e.stopPropagation(); openCard(o); }} className={`w-full text-left truncate rounded px-1 py-0.5 text-[11px] font-semibold ${cls2} hover:ring-1 hover:ring-primary/30`}>{hhmm(o.scheduled_for)} {o.order_number || o.client_name || ""}</button>
                        </div>
                      );
                    })}
                    {items.length > 3 && <div className="text-[11px] text-ink-tertiary px-1">+{items.length - 3} more</div>}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* TECHS */}
      {schedMode === "techs" && (() => {
        const techMap = new Map<string, string>();
        list.forEach((o) => { const id = o.assigned_to_id || "__un"; techMap.set(id, o.assigned_to_name || "Unassigned"); });
        const techs = [...techMap.entries()];
        if (techs.length === 0) return <div className="text-xs text-ink-tertiary py-8 text-center">No scheduled work orders this week.</div>;
        return (
          <div className="overflow-x-auto">
            <div className="min-w-[900px]">
              <div className="grid" style={{ gridTemplateColumns: "160px repeat(7, 1fr)" }}>
                <div className="px-2 py-2 text-[11px] font-bold text-ink-tertiary">Technician</div>
                {weekDays.map((d) => { const isToday = d.getTime() === today.getTime(); return <div key={d.toISOString()} className={`px-2 py-2 text-center border-l border-slate-200/60 ${isToday ? "bg-primary/5" : ""}`}><div className="text-[11px] font-bold text-ink-tertiary">{d.toLocaleDateString([], { weekday: "short" })}</div><div className={`text-xs font-bold ${isToday ? "text-primary" : "text-ink-primary"}`}>{d.getDate()}</div></div>; })}
              </div>
              {techs.map(([tid, tname]) => (
                <div key={tid} className="grid border-t border-slate-200/60" style={{ gridTemplateColumns: "160px repeat(7, 1fr)" }}>
                  <div className="px-2 py-2 text-xs font-bold text-ink-primary">
                    <div className="flex items-center gap-1.5"><span className="w-6 h-6 rounded-full bg-primary grid place-items-center text-white text-[11px] font-bold flex-shrink-0">{(tname || "?").slice(0, 2).toUpperCase()}</span><span className="truncate">{tname}</span></div>
                    {tid !== "__un" && <WorkloadBar techId={tid} />}
                  </div>
                  {weekDays.map((d) => {
                    const items = dayItems(d).filter((o) => (o.assigned_to_id || "__un") === tid);
                    const isToday = d.getTime() === today.getTime();
                    const dateKey = `${isoD(d)}_${tid}`;
                    const isDropHere = dropTarget === dateKey && dragId !== null;
                    return (
                      <div key={d.toISOString()}
                        onDragOver={(e) => onDragOver(e, dateKey)} onDragLeave={onDragLeave} onDrop={(e) => onDrop(e, d)}
                        onClick={() => { if (items.length === 0) handleEmptyClick(d, tid === "__un" ? undefined : tid, tid === "__un" ? undefined : tname); }}
                        className={`px-1 py-1 border-l border-slate-200/60 space-y-1 min-h-[54px] transition-colors ${items.length === 0 ? "cursor-pointer hover:bg-primary/5" : ""} ${isDropHere ? "bg-primary/10 ring-2 ring-primary/30" : isToday ? "bg-primary/5" : ""}`}>
                        {items.length === 0 && <div className="w-full h-full min-h-[40px] rounded border border-dashed border-transparent hover:border-primary/30 flex items-center justify-center"><M n="add" c="text-xs text-slate-300 hover:text-primary/40" /></div>}
                        {items.map((o) => <DragCard key={o.id} o={o} compact />)}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        );
      })()}

      {slideOrder && <WODrawer order={slideOrder} onClose={() => setSlideOrder(null)} onChanged={() => { onRefetch(); setWorkloadTick((t) => t + 1); }} />}
    </div>
  );
}
