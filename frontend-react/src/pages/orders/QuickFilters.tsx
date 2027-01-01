import { money } from "./types";
import { statusTone, type StatusLook } from "./look";

// The four numbers above the work orders. Each is a filter: a click shows its jobs, a second click
// shows them all again. The thin bar under a number shows what it is made of, in the colours the
// table already uses (the statuses' own, rose = late or same day, amber = high).
export type Quick = "open" | "urgent" | "late" | "owed";
export const QUICK_LABEL: Record<Quick, string> = { open: "Open jobs", urgent: "Urgent", late: "Late", owed: "To collect" };
const KEYS = Object.keys(QUICK_LABEL) as Quick[];
export const asQuick = (v: unknown): Quick | "" => (KEYS.includes(v as Quick) ? v as Quick : "");
export type QuickCounts = {
  open: number; unassigned: number; urgent: number; same_day: number; late: number; late_week: number; due_today: number;
  oldest_late_days: number | null; open_statuses: Record<string, number>;
  owed: number | null; owed_jobs: number | null; owed_on_jobs: number | null; owed_finished: number | null;
};
type Part = { label: string; n: number; cls?: string; style?: React.CSSProperties };
type St = StatusLook & { key?: string };

const days = (n: number) => `${n} day${n === 1 ? "" : "s"}`;
const jobs = (n: number) => `${n} job${n === 1 ? "" : "s"}`;

function parts(k: Quick, c: QuickCounts, statuses: St[]): Part[] {
  if (k === "open") {
    const order = statuses.map((s) => s.key || "");
    return Object.entries(c.open_statuses || {}).sort(([a], [b]) => order.indexOf(a) - order.indexOf(b)).map(([key, n]) => {
      const st = statuses.find((s) => s.key === key), tone = statusTone(key, st);
      return { label: st?.name || key.replace(/_/g, " "), n, cls: tone.dotCls, style: tone.dotStyle };
    });
  }
  if (k === "urgent") return [{ label: "same day", n: c.same_day, cls: "bg-rose-600" }, { label: "high", n: c.urgent - c.same_day, cls: "bg-amber-500" }, { label: "other open jobs", n: c.open - c.urgent }];
  if (k === "late") return [{ label: "over a week late", n: c.late_week, cls: "bg-rose-700" }, { label: "up to a week late", n: c.late - c.late_week, cls: "bg-rose-400" }, { label: "other open jobs", n: c.open - c.late }];
  const done = c.owed_finished || 0, onJobs = c.owed_on_jobs || 0;
  return [{ label: "on finished jobs", n: done, cls: "bg-emerald-600" }, { label: "on jobs still open", n: onJobs - done, cls: "bg-emerald-300" },
    { label: "on invoices without a job", n: Math.round(((c.owed || 0) - onJobs) * 100) / 100, cls: "bg-slate-400" }];
}

function note(k: Quick, c: QuickCounts): string {
  if (k === "open") return c.unassigned ? `${c.unassigned} unassigned` : c.open ? "All assigned" : "None open";
  if (k === "urgent") return c.same_day ? `${c.same_day} same day` : c.urgent ? "None same day" : "None";
  if (k === "late") return c.late ? (c.oldest_late_days ? `Oldest ${days(c.oldest_late_days)}` : "Since today") : c.due_today ? `${c.due_today} due today` : "All on time";
  if (!c.owed) return "All paid";
  return c.owed_finished ? `${money(c.owed_finished)} on finished jobs` : `On ${jobs(c.owed_jobs || 0)}`;
}

export default function QuickFilters({ counts, statuses, value, onChange, mayOwe }: { counts: QuickCounts | null; statuses: St[]; value: Quick | ""; onChange: (q: Quick | "") => void; mayOwe: boolean }) {
  // What customers owe isn't sent to a role that may not see it, so its part isn't there either.
  const keys = KEYS.filter((k) => k !== "owed" || (counts ? counts.owed != null : mayOwe));
  return (
    <div role="group" aria-label="Quick filters" className="grid grid-cols-2 gap-px overflow-hidden rounded-lg bg-[rgb(var(--c-hairline))] shadow-control lg:auto-cols-fr lg:grid-flow-col lg:grid-cols-none">
      {keys.map((k) => {
        const on = value === k, n = counts?.[k];
        const bar = counts ? parts(k, counts, statuses).filter((p) => p.n > 0) : [];
        const say = (p: Part) => (k === "owed" ? `${money(p.n)} ${p.label}` : `${p.n} ${p.label}`);
        return (
          <button key={k} type="button" disabled={k === "owed" && !counts && !on} aria-pressed={on} onClick={() => onChange(on ? "" : k)}
            title={[bar.map(say).join(", "), on ? "Click again to show all" : ""].filter(Boolean).join(". ") || undefined}
            className={`min-w-0 px-4 pb-3.5 pt-3 text-left transition-colors max-sm:px-3 ${on ? "bg-blue-50 shadow-[inset_0_2px_0_rgb(var(--c-primary-text))]" : "bg-white hover:bg-slate-50"}`}>
            <span className={`block truncate text-label ${on ? "font-medium text-primary" : "text-ink-tertiary"}`}>{QUICK_LABEL[k]}</span>
            <span className="mt-0.5 flex items-baseline justify-between gap-3">
              <span className="whitespace-nowrap text-lg font-semibold tabular-nums text-ink-primary">{n == null ? "\u00a0" : k === "owed" ? money(n) : n}</span>
              {counts && <span className="truncate text-xs text-ink-tertiary max-xl:hidden">{note(k, counts)}</span>}
            </span>
            <span aria-hidden="true" className="mt-2 flex h-1 gap-0.5 overflow-hidden rounded-full">
              {bar.length ? bar.map((p) => <span key={p.label} className={`min-w-1 ${p.cls ?? "bg-slate-200"}`} style={{ flexGrow: p.n, flexBasis: 0, ...p.style }} />) : <span className="flex-1 bg-slate-200" />}
            </span>
          </button>
        );
      })}
    </div>
  );
}
