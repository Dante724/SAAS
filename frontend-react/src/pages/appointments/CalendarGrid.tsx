// Appointments on a time grid: a column per person (Day) or per day (Week). A booked visit moves by
// dragging it to another time or column; clicking one opens it, where it can be moved without a mouse.
// The work orders scheduler draws its Day with it too: jobs in their status colours, free times to click
// and a handle to make a job longer.
import { Fragment, useRef, useState } from "react";
import { M } from "../../components/Shell";
import { clickable } from "../../lib/clickable";
import { wallDate } from "../../lib/serverTime";

export type Visit = { id: string; client_name?: string; service_name?: string; employee_id?: string | null; employee_name?: string; scheduled_for?: string; duration_min?: number; status?: string };
export type CalColumn = { id: string; title: string; sub?: string; today?: boolean; /** nothing can be dropped here */ shut?: boolean; /** before the title */ icon?: React.ReactNode; /** under the title */ extra?: React.ReactNode; visits: Visit[] };

/** How a visit looks when it isn't an appointment: its colours and its lines after the time. */
export type VisitLook = { cls?: string; style?: React.CSSProperties; title: string; lines: React.ReactNode[]; aria: string };

const HOUR_PX = 64, SNAP = 15;
const startOf = (v: Visit) => { const d = wallDate(v.scheduled_for); return d ? d.getHours() * 60 + d.getMinutes() : 0; };
const lengthOf = (v: Visit) => v.duration_min || 60;
const clock = (min: number) => new Date(2000, 0, 1, Math.floor(min / 60), min % 60).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const TONE: Record<string, string> = {
  booked: "bg-blue-100 text-blue-900", done: "bg-green-100 text-green-900",
  canceled: "bg-slate-100 text-ink-tertiary line-through", no_show: "bg-slate-200 text-ink-secondary",
};

/** Visits that overlap sit side by side; each keeps the width its own cluster leaves it. */
export function lanes(visits: Visit[]): Map<string, { lane: number; of: number }> {
  const out = new Map<string, { lane: number; of: number }>();
  let cluster: Visit[] = [], ends: number[] = [], until = -1;
  const close = () => { cluster.forEach((v) => { out.get(v.id)!.of = ends.length; }); cluster = []; ends = []; };
  for (const v of [...visits].sort((a, b) => startOf(a) - startOf(b) || lengthOf(b) - lengthOf(a))) {
    const s = startOf(v), e = s + lengthOf(v);
    if (s >= until) close();
    let lane = ends.findIndex((x) => x <= s);
    if (lane < 0) lane = ends.length;
    ends[lane] = e; until = Math.max(until, e);
    out.set(v.id, { lane, of: 1 }); cluster.push(v);
  }
  close();
  return out;
}

/** The time a drop lands on: where the card's top is, on the quarter hour, inside the day. A card dragged
 *  straight sideways keeps its own time, also when that isn't on a quarter hour. */
export function dropMinute(y: number, firstHour: number, lastHour: number, from?: number): number {
  const at = firstHour * 60 + (y / HOUR_PX) * 60;
  if (from !== undefined && Math.abs(at - from) < SNAP / 2) return from;
  return Math.max(firstHour * 60, Math.min(Math.round(at / SNAP) * SNAP, (lastHour + 1) * 60 - SNAP));
}

export default function CalendarGrid({ columns, hours, movable, onOpen, onMove, label, look, accepts, onAdd, closedAt, onResize, maxHeight }: {
  columns: CalColumn[]; hours: number[]; movable: (v: Visit) => boolean; label: string;
  onOpen: (v: Visit) => void; onMove: (v: Visit, columnId: string, minute: number) => void;
  look?: (v: Visit) => VisitLook;
  /** Whether this visit may be dropped in that column (every open one when left out). */
  accepts?: (v: Visit, columnId: string) => boolean;
  /** A click on a free half hour. Left out when nothing can be added. */
  onAdd?: (columnId: string, minute: number) => void;
  closedAt?: (minute: number) => boolean;
  onResize?: (v: Visit, minutes: number) => void;
  /** Lets the grid scroll inside itself, with its heading row in view. */
  maxHeight?: string;
}) {
  const [drag, setDrag] = useState<Visit | null>(null);
  const [spot, setSpot] = useState<{ col: string; min: number } | null>(null);
  const [size, setSize] = useState<{ id: string; min: number } | null>(null);
  const pull = useRef<{ y: number; from: number } | null>(null);   // a job's lower edge being dragged
  const grab = useRef(0);       // how far down the card it was picked up
  const first = hours[0], last = hours[hours.length - 1];
  const takes = (v: Visit, c: CalColumn) => !c.shut && (!accepts || accepts(v, c.id));
  const minuteAt = (e: React.DragEvent<HTMLElement>) => dropMinute(e.clientY - e.currentTarget.getBoundingClientRect().top - grab.current, first, last, drag ? startOf(drag) : undefined);
  const cols = { gridTemplateColumns: `76px repeat(${columns.length}, minmax(${columns.length > 4 ? 132 : 180}px, 1fr))` };
  return (
    <div role="region" aria-label={label} className="overflow-auto rounded-lg bg-white shadow-control" style={{ maxHeight }}>
      <div className="min-w-max sm:min-w-0">
        <div className="sticky top-0 z-20 grid border-b border-hairline bg-white" style={cols}>
          <span />
          {columns.map((c) => (
            <div key={c.id} className="min-w-0 border-l border-hairline px-3 py-2.5">
              <div className="flex min-w-0 items-center gap-2">{c.icon}<span className={`truncate text-sm font-medium ${c.today ? "text-primary" : "text-ink-primary"}`}>{c.title}</span></div>
              {c.sub && <div className="truncate text-xs text-ink-tertiary">{c.sub}</div>}
              {c.extra}
            </div>
          ))}
        </div>
        <div className="grid" style={cols}>
          <div>
            {hours.map((h, i) => (
              <div key={h} className="relative" style={{ height: HOUR_PX }}>
                <span className={`absolute right-2.5 text-xs tabular-nums text-ink-tertiary ${i ? "-top-2" : "top-1"}`}>{clock(h * 60)}</span>
              </div>
            ))}
          </div>
          {columns.map((c) => {
            const at = lanes(c.visits);
            return (
              <div key={c.id} data-column={c.id} className={`relative border-l border-hairline ${spot?.col === c.id ? "bg-blue-50" : ""}`} style={{ height: hours.length * HOUR_PX }}
                onDragOver={(e) => { if (!drag || !takes(drag, c)) return; e.preventDefault(); const min = minuteAt(e); if (spot?.col !== c.id || spot.min !== min) setSpot({ col: c.id, min }); }}
                onDrop={(e) => { e.preventDefault(); const v = drag, min = minuteAt(e); setDrag(null); setSpot(null); if (v && takes(v, c)) onMove(v, c.id, min); }}>
                {closedAt && hours.flatMap((h) => [h * 60, h * 60 + 30]).filter(closedAt).map((min) => <span key={`c${min}`} aria-hidden className="absolute inset-x-0 bg-slate-50" style={{ top: ((min - first * 60) / 60) * HOUR_PX, height: HOUR_PX / 2 }} />)}
                {onAdd && hours.flatMap((h) => [h * 60, h * 60 + 30]).map((min) => (
                  <button key={`a${min}`} type="button" aria-label={`Add a job at ${clock(min)}, ${c.title}`} onClick={() => onAdd(c.id, min)}
                    className={`group absolute inset-x-0 flex items-center px-3 text-xs font-medium text-primary hover:bg-blue-50 ${drag ? "pointer-events-none" : ""}`} style={{ top: ((min - first * 60) / 60) * HOUR_PX, height: HOUR_PX / 2 }}>
                    <span className="opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100">+ {clock(min)}</span>
                  </button>
                ))}
                {hours.slice(1).map((h, i) => <span key={h} aria-hidden className="pointer-events-none absolute inset-x-0 border-t border-hairline" style={{ top: (i + 1) * HOUR_PX }} />)}
                {c.visits.map((v) => {
                  const s = startOf(v), { lane, of } = at.get(v.id)!, can = movable(v);
                  const length = size?.id === v.id ? size.min : lengthOf(v), tall = length >= 45, own = look?.(v);
                  const place = { top: ((s - first * 60) / 60) * HOUR_PX + 1, height: Math.max(20, (Math.min(length, (last + 1) * 60 - s) / 60) * HOUR_PX - 2), left: `calc(${(lane / of) * 100}% + 3px)`, width: `calc(${100 / of}% - 6px)` };
                  return (<Fragment key={v.id}>
                    {/* White under a see-through colour, so the hour lines don't run through the block. */}
                    {own && <span aria-hidden className={`absolute rounded-md bg-white ${drag?.id === v.id ? "opacity-0" : ""}`} style={place} />}
                    <div {...clickable(() => onOpen(v))} draggable={can}
                      aria-label={own ? `${clock(s)}, ${own.aria}` : `${clock(s)}, ${v.service_name || "Appointment"}, ${v.client_name || "Walk-in"}${v.employee_name ? `, ${v.employee_name}` : ""}`}
                      onDragStart={(e) => { if (pull.current) { e.preventDefault(); return; } grab.current = e.clientY - e.currentTarget.getBoundingClientRect().top; if (e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", v.id); } setDrag(v); }}
                      onDragEnd={() => { setDrag(null); setSpot(null); }}
                      className={`absolute z-[1] overflow-hidden rounded-md px-2 py-1 text-left text-xs leading-4 ring-1 ring-white ${own ? own.cls || "" : TONE[v.status || "booked"] || TONE.booked} ${can ? "cursor-grab active:cursor-grabbing" : "cursor-pointer"} ${drag && drag.id !== v.id ? "pointer-events-none" : ""} ${drag?.id === v.id ? "opacity-40" : ""}`}
                      style={{ ...own?.style, ...place}}>
                      <div className="truncate font-medium">{clock(s)} {own ? own.title : v.client_name || "Walk-in"}</div>
                      {own ? own.lines.slice(0, Math.floor(((length / 60) * HOUR_PX - 26) / 16)).map((l, i) => <div key={i} className="truncate">{l}</div>) : tall && <div className="truncate">{v.service_name || "Appointment"}</div>}
                      {onResize && can && (
                        <span aria-hidden title="Drag to change how long it takes" className="absolute inset-x-0 bottom-0 grid h-2 cursor-ns-resize place-items-center opacity-0 hover:opacity-100 max-sm:hidden"
                          onClick={(e) => e.stopPropagation()}
                          onPointerDown={(e) => { e.stopPropagation(); e.preventDefault(); e.currentTarget.setPointerCapture?.(e.pointerId); pull.current = { y: e.clientY, from: lengthOf(v) }; }}
                          onPointerMove={(e) => { if (!pull.current) return; const { y, from } = pull.current, by = Math.round((((e.clientY - y) / HOUR_PX) * 60) / SNAP) * SNAP; setSize({ id: v.id, min: by ? Math.max(SNAP, Math.min(Math.max(480, from), from + by)) : from }); }}
                          onPointerUp={() => { const was = pull.current; pull.current = null; if (was && size?.id === v.id && size.min !== was.from) onResize(v, size.min); setSize(null); }}
                          onPointerCancel={() => { pull.current = null; setSize(null); }}>
                          <span className="h-0.5 w-8 rounded-full bg-slate-500" />
                        </span>
                      )}
                    </div>
                  </Fragment>);
                })}
                {drag && spot?.col === c.id && (
                  <div aria-hidden className="pointer-events-none absolute inset-x-[3px] z-[2] rounded-md border border-dashed border-primary px-2 py-1 text-xs font-medium leading-4 text-primary"
                    style={{ top: ((spot.min - first * 60) / 60) * HOUR_PX + 1, height: Math.max(20, (Math.min(lengthOf(drag), (last + 1) * 60 - spot.min) / 60) * HOUR_PX - 2) }}>{clock(spot.min)}</div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
export const CalendarHint = () => <span className="inline-flex items-center gap-1 text-label text-ink-tertiary max-sm:hidden"><M n="drag_indicator" c="text-sm" />Drag a visit to move it</span>;
