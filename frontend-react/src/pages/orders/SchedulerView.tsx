import { useState, useEffect } from "react";
import { M } from "../../components/Shell";
import { Order } from "./types";
import { api } from "../../api/client";
import WODrawer from "./WODrawer";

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

  const monday = (d: Date) => { const x = new Date(d); x.setHours(0, 0, 0, 0); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };
  const isoD = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  function schedRange(): [Date, Date] {
    if (schedMode === "day") return [anchor, anchor];
    if (schedMode === "month") {
      const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
      const gridStart = monday(first);
      const gridEnd = new Date(gridStart); gridEnd.setDate(gridEnd.getDate() + 41);
      return [gridStart, gridEnd];
    }
    const ws = monday(anchor); const we = new Date(ws); we.setDate(we.getDate() + 6);
    return [ws, we];
  }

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

  const Card = (o: any, showTime = true) => {
    const key = norm(o.status); const [cls, dot] = PILL[key] || ["bg-slate-100 text-slate-700", "bg-slate-500"];
    return (
      <button key={o.id} onClick={() => openCard(o)} className="w-full text-left bg-white rounded-lg border border-slate-200/80 shadow-clay-sm p-2 hover:border-primary/40 transition-colors">
        <div className="flex items-center justify-between gap-1">
          <span className="font-mono font-bold text-primary text-[11px] truncate">{o.order_number || o.id?.slice(0, 6)}</span>
          {showTime && <span className="text-[11px] font-semibold text-ink-tertiary flex-shrink-0">{hhmm(o.scheduled_for)}</span>}
        </div>
        <div className="text-[11px] font-bold text-ink-primary truncate">{o.client_name || "Walk-in"}</div>
        <div className="mt-1 flex items-center justify-between gap-1">
          <span className={`px-1.5 py-0.5 rounded-full text-[11px] font-semibold inline-flex items-center gap-1 ${cls}`}><span className={`w-1 h-1 rounded-full ${dot}`} />{stOf(o)?.name || (o.status || "").replace(/_/g, " ")}</span>
          {o.assigned_to_name && <span className="text-[11px] text-ink-tertiary truncate">{o.assigned_to_name}</span>}
        </div>
      </button>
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

      {/* DAY */}
      {schedMode === "day" && (
        <div className="max-w-2xl space-y-1.5">
          {dayItems(anchor).length === 0 && (
            <button onClick={() => handleEmptyClick(anchor)} className="w-full text-xs text-ink-tertiary py-8 text-center rounded-xl border-2 border-dashed border-slate-200 hover:border-primary/40 hover:text-primary hover:bg-primary/5 transition-colors">
              <M n="add" c="text-sm" /> Click to schedule a new order
            </button>
          )}
          {dayItems(anchor).map((o) => (
            <div key={o.id} className="flex items-stretch gap-2">
              <div className="w-16 flex-shrink-0 text-right text-[11px] tabular-nums font-semibold text-ink-tertiary pt-2">{hhmm(o.scheduled_for)}</div>
              <div className="flex-1">{Card(o, false)}</div>
            </div>
          ))}
          {dayItems(anchor).length > 0 && (
            <button onClick={() => handleEmptyClick(anchor)} className="w-full text-xs text-ink-tertiary py-3 text-center rounded-xl border-2 border-dashed border-slate-200 hover:border-primary/40 hover:text-primary hover:bg-primary/5 transition-colors flex items-center justify-center gap-1">
              <M n="add" c="text-sm" /> Add order
            </button>
          )}
        </div>
      )}

      {/* WEEK */}
      {schedMode === "week" && (
        <div className="grid grid-cols-7 gap-2">
          {weekDays.map((d) => {
            const items = dayItems(d); const isToday = d.getTime() === today.getTime();
            const isPast = d.getTime() < today.getTime();
            return (
              <div key={d.toISOString()} className={`rounded-2xl border flex flex-col min-h-[200px] max-h-[calc(100vh-340px)] ${isToday ? "border-primary/40 bg-primary/5 ring-1 ring-primary/20" : isPast ? "border-slate-200/50 bg-slate-50/40" : "border-slate-200/70 bg-slate-50/60"}`}>
                <div className={`px-2.5 py-2 border-b text-center ${isToday ? "border-primary/30" : "border-slate-200/70"}`}>
                  <div className={`text-[11px] font-bold ${isPast && !isToday ? "text-ink-tertiary/60" : "text-ink-tertiary"}`}>{d.toLocaleDateString([], { weekday: "short" })}</div>
                  <div className={`text-sm font-bold ${isToday ? "text-primary" : isPast ? "text-ink-tertiary" : "text-ink-primary"}`}>{d.getDate()}</div>
                  {items.length > 0 && <div className={`text-[10px] font-semibold mt-0.5 ${isToday ? "text-primary/70" : "text-ink-tertiary"}`}>{items.length} job{items.length !== 1 ? "s" : ""}</div>}
                </div>
                <div className="p-1.5 space-y-1.5 overflow-y-auto flex-1">
                  {items.length === 0 && (
                    <button onClick={() => handleEmptyClick(d)} className="w-full h-full min-h-[60px] text-[11px] text-ink-tertiary text-center py-3 rounded-lg border border-dashed border-slate-200 hover:border-primary/40 hover:text-primary hover:bg-primary/5 transition-colors flex items-center justify-center gap-0.5">
                      <M n="add" c="text-xs" />
                    </button>
                  )}
                  {items.map((o) => Card(o))}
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
            {Array.from({ length: 42 }, (_, i) => { const d = new Date(rFrom); d.setDate(d.getDate() + i); return d; }).map((d) => {
              const items = dayItems(d); const inMonth = d.getMonth() === anchor.getMonth(); const isToday = d.getTime() === today.getTime();
              return (
                <div key={d.toISOString()}
                  onClick={() => { if (items.length === 0) handleEmptyClick(d); }}
                  className={`rounded-lg border p-1 min-h-[92px] ${items.length === 0 ? "cursor-pointer hover:border-primary/40 hover:bg-primary/5" : ""} ${isToday ? "border-primary/40 bg-primary/5" : inMonth ? "border-slate-200/70 bg-white" : "border-slate-100 bg-slate-50/40"}`}>
                  <div className={`text-[11px] font-bold mb-1 ${isToday ? "text-primary" : inMonth ? "text-ink-secondary" : "text-ink-tertiary"}`}>{d.getDate()}</div>
                  <div className="space-y-0.5">
                    {items.slice(0, 3).map((o) => {
                      const key = norm(o.status); const [cls] = PILL[key] || ["bg-slate-100 text-slate-700"];
                      return <button key={o.id} onClick={(e) => { e.stopPropagation(); openCard(o); }} className={`w-full text-left truncate rounded px-1 py-0.5 text-[11px] font-semibold ${cls}`}>{hhmm(o.scheduled_for)} {o.order_number || o.client_name || ""}</button>;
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
                  <div className="px-2 py-2 text-xs font-bold text-ink-primary flex items-center gap-1.5"><span className="w-6 h-6 rounded-full bg-primary grid place-items-center text-white text-[11px] font-bold flex-shrink-0">{(tname || "?").slice(0, 2).toUpperCase()}</span><span className="truncate">{tname}</span></div>
                  {weekDays.map((d) => {
                    const items = dayItems(d).filter((o) => (o.assigned_to_id || "__un") === tid);
                    const isToday = d.getTime() === today.getTime();
                    return (
                      <div key={d.toISOString()}
                        onClick={() => { if (items.length === 0) handleEmptyClick(d, tid === "__un" ? undefined : tid, tid === "__un" ? undefined : tname); }}
                        className={`px-1 py-1 border-l border-slate-200/60 space-y-1 min-h-[54px] ${items.length === 0 ? "cursor-pointer hover:bg-primary/5" : ""} ${isToday ? "bg-primary/5" : ""}`}>
                        {items.length === 0 && <div className="w-full h-full min-h-[40px] rounded border border-dashed border-transparent hover:border-primary/30 flex items-center justify-center"><M n="add" c="text-xs text-transparent group-hover:text-primary/40" /></div>}
                        {items.map((o) => Card(o))}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        );
      })()}

      {slideOrder && <WODrawer order={slideOrder} onClose={() => setSlideOrder(null)} onChanged={onRefetch} />}
    </div>
  );
}
