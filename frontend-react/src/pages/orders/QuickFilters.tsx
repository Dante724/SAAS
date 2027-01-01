import { M } from "../../components/Shell";
import { money } from "./types";

// The four numbers above the work orders. Each is a filter: a click shows its jobs, a second click
// shows them all again. Colour means something needs attention, so a zero stays grey.
export type Quick = "open" | "urgent" | "late" | "owed";
export const QUICK_LABEL: Record<Quick, string> = { open: "Open jobs", urgent: "Urgent", late: "Late", owed: "To collect" };
export const asQuick = (v: unknown): Quick | "" => (typeof v === "string" && v in QUICK_LABEL ? v as Quick : "");
export type QuickCounts = { open: number; unassigned: number; urgent: number; same_day: number; late: number; due_today: number; owed: number | null; owed_jobs: number | null; owed_on_jobs: number | null };

const ICON: Record<Quick, string> = { open: "build", urgent: "local_fire_department", late: "schedule", owed: "payments" };
const TINT: Record<Quick, string> = { open: "bg-blue-50 text-primary", urgent: "bg-rose-50 text-rose-600", late: "bg-amber-50 text-amber-700", owed: "bg-emerald-50 text-emerald-700" };

function hint(k: Quick, c: QuickCounts): string {
  if (k === "open") return c.unassigned ? `${c.unassigned} unassigned` : "";
  if (k === "urgent") return c.same_day ? `${c.same_day} same day` : "";
  if (k === "late") return c.due_today ? `${c.due_today} due today` : "";
  const jobs = `${c.owed_jobs} job${c.owed_jobs === 1 ? "" : "s"}`;
  if (!c.owed_jobs) return "";
  // Invoices made without a job are in the total but not in this list.
  return Math.abs((c.owed || 0) - (c.owed_on_jobs || 0)) < 0.01 ? `on ${jobs}` : `${money(c.owed_on_jobs || 0)} on ${jobs}`;
}

export default function QuickFilters({ counts, value, onChange }: { counts: QuickCounts | null; value: Quick | ""; onChange: (q: Quick | "") => void }) {
  // What customers owe isn't sent to a role that may not see it, so its box isn't there either.
  const keys = (Object.keys(ICON) as Quick[]).filter((k) => k !== "owed" || (counts ? counts.owed != null : true));
  return (
    <div role="group" aria-label="Quick filters" className="grid grid-cols-2 gap-2.5 lg:auto-cols-fr lg:grid-flow-col lg:grid-cols-none lg:gap-3">
      {keys.map((k) => {
        const on = value === k, n = counts?.[k], note = counts ? hint(k, counts) : "";
        return (
          <button key={k} type="button" aria-pressed={on} onClick={() => onChange(on ? "" : k)} title={on ? "Show all work orders" : undefined}
            className={`flex min-w-0 items-center gap-3 rounded-lg bg-white px-3.5 py-3 text-left transition-shadow max-sm:gap-2.5 max-sm:px-3 ${on ? "shadow-[0_0_0_2px_rgb(var(--c-primary-text))]" : "shadow-control hover:bg-slate-50"}`}>
            <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-full max-sm:h-8 max-sm:w-8 ${n ? TINT[k] : "bg-slate-100 text-ink-tertiary"}`}><M n={ICON[k]} c="text-lg" /></span>
            <span className="min-w-0 flex-1">
              <span className={`block truncate text-label ${on ? "font-medium text-primary" : "text-ink-tertiary"}`}>{QUICK_LABEL[k]}</span>
              <span className="flex items-baseline gap-2">
                <span className="whitespace-nowrap text-lg font-semibold tabular-nums text-ink-primary">{n == null ? "\u00a0" : k === "owed" ? money(n) : n}</span>
                {note && <span className="truncate text-xs text-ink-tertiary max-sm:hidden">{note}</span>}
              </span>
            </span>
            {on && <M n="close" c="text-base text-ink-tertiary" />}
          </button>
        );
      })}
    </div>
  );
}
