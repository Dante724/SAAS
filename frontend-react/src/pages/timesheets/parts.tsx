// The pieces My work and Timesheets share: the strip of numbers, a thin bar, a titled sheet.
import type { ReactNode } from "react";
import { humanize } from "../../lib/humanize";

/** Hours and minutes from minutes: 75 is "1h 15m". Negative values keep their sign. */
export const hm = (min?: number | null) => {
  const m = Math.round(Number(min) || 0), a = Math.abs(m);
  return `${m < 0 ? "-" : ""}${Math.floor(a / 60)}h ${a % 60}m`;
};

type Clocked = { employee_id: string; employee_name?: string; location_name?: string; elapsed_sec?: number; order_number?: string | null; category?: string };
export type OnClock = { employee_id: string; employee_name?: string; elapsed_sec: number; doing: string };
/** Everyone on the clock, once each: on a shift, on a job, or both. Someone who only started a job
 *  has no shift, and used to be left out. A shift's time wins; else their longest running clock. */
export function onClock(r: { on_shift?: Clocked[]; timers?: Clocked[] }): OnClock[] {
  const timers = r.timers || [], shifts = r.on_shift || [];
  const ids = [...new Set([...shifts, ...timers].map((c) => c.employee_id))];
  return ids.map((id) => {
    const shift = shifts.find((c) => c.employee_id === id), mine = timers.filter((c) => c.employee_id === id);
    const jobs = [...new Set(mine.map((c) => c.order_number || humanize(c.category || "")).filter(Boolean))];
    const any = shift || mine[0], place = any.location_name && any.location_name !== "—" ? any.location_name : "";
    return { employee_id: id, employee_name: any.employee_name, doing: [...jobs, place].filter(Boolean).join(" · "),
      elapsed_sec: shift ? shift.elapsed_sec || 0 : Math.max(...mine.map((c) => c.elapsed_sec || 0)) };
  });
}

/** How much of a whole, as a thin line. `parts` are shares of 1 and sit beside each other. */
export function Bar({ parts, className = "" }: { parts: { share: number; cls: string }[]; className?: string }) {
  let left = 1;
  return (
    <span aria-hidden className={`flex h-1 gap-px overflow-hidden rounded-full bg-slate-200 ${className}`}>
      {parts.map((p, i) => { const w = Math.max(0, Math.min(left, p.share)); left -= w; return w > 0 ? <span key={i} className={`h-full ${p.cls}`} style={{ width: `${w * 100}%` }} /> : null; })}
    </span>
  );
}

/** One number in the strip: what it is, the figure, a short note, and a bar when there is a whole to compare with. */
export function Stat({ label, value, note, hint, bar, bad, good, onClick, className = "" }: { label: ReactNode; value: ReactNode; note?: ReactNode; /** A line of its own under the figure. */ hint?: ReactNode; bar?: { share: number; cls: string }[]; bad?: boolean; good?: boolean; onClick?: () => void; className?: string }) {
  const body = (
    <>
      <span className="block truncate text-label text-ink-tertiary">{label}</span>
      <span className="mt-0.5 flex flex-wrap items-baseline justify-between gap-x-3">
        <span className={`whitespace-nowrap text-lg font-semibold tabular-nums ${bad ? "text-rose-600" : good ? "text-emerald-700" : "text-ink-primary"}`}>{value}</span>
        {note && <span className="text-xs text-ink-tertiary">{note}</span>}
      </span>
      {hint && <span className="mt-0.5 block text-xs text-ink-tertiary">{hint}</span>}
      {bar && <Bar parts={bar} className="mt-2.5" />}
    </>
  );
  const cls = `min-w-0 bg-white px-4 pb-3.5 pt-3 max-sm:px-3 ${className}`;
  return onClick
    ? <button type="button" onClick={onClick} className={`${cls} flex flex-col items-stretch justify-start text-left transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40`}>{body}</button>
    : <div className={cls}>{body}</div>;
}
export const STRIP = "grid gap-px overflow-hidden rounded-lg bg-[rgb(var(--c-hairline))] shadow-control";

/** A white sheet with its title on the left and, on the right, a note or a button. */
export function Panel({ title, note, action, children, className = "" }: { title: string; note?: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section aria-label={title} className={`overflow-hidden rounded-lg bg-white shadow-control ${className}`}>
      <div className="flex min-h-[54px] flex-wrap items-center gap-x-3 gap-y-1 border-b border-hairline px-4 py-2.5">
        <h2 className="text-base font-semibold text-ink-primary">{title}</h2>
        {note && <span className="text-label text-ink-tertiary">{note}</span>}
        {action && <span className="ml-auto">{action}</span>}
      </div>
      {children}
    </section>
  );
}
export const TEXT_BTN = "hit44 text-label font-medium text-primary hover:underline";
