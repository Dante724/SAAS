// The job clock, shared by the web app and Tekly Go: what is running, what is paused, and starting
// another job the way the shop (or the person's own setting) wants it: pause the previous one, run
// several at once with the time split evenly, or ask.
import { createRoot } from "react-dom/client";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { buttonClass } from "../components/Button";
import Dialog from "../components/Dialog";

export type ClockEntry = {
  id: string; category?: string; order_id?: string | null; order_number?: string | null;
  order_line_id?: string | null; task_id?: string | null; task_title?: string | null;
  started_at: string; duration_sec: number;
  /** How long a running one still counts before it is stopped at 12 h. */ left_sec?: number | null;
  day_sec?: number;   // this person's time on the job today, earlier stretches included
};
export type JobClock = {
  active: ClockEntry | null; running: ClockEntry[]; paused: ClockEntry[];
  when_another: "pause" | "several" | "ask"; max_jobs: number;
};
export type JobTarget = { order_id?: string | null; order_line_id?: string | null; task_id?: string | null; category?: "job" | "task" };

export const clockName = (e: ClockEntry) => e.order_number || e.task_title || (e.category === "task" ? "Task" : e.category === "break" ? "Break" : "General");
/** A job or a task: what can be paused, resumed and run beside another. */
export const isJob = (e: ClockEntry) => !!(e.order_id || e.task_id);

/** An entry's seconds on screen, `since` seconds after it was loaded. Jobs running together share each second. */
export const liveSec = (e: ClockEntry, clock: Pick<JobClock, "running">, since: number) =>
  (e.day_sec ?? e.duration_sec) + Math.min(since, e.left_sec ?? Infinity) / Math.max(1, clock.running.filter(isJob).length);

const CHANGED = "tekly:job-clock";
/** Tell every clock on the page that a timer started or stopped. */
export const clockChanged = () => window.dispatchEvent(new Event(CHANGED));
export function useClockChanged(fn: () => void) {
  useEffect(() => { window.addEventListener(CHANGED, fn); return () => window.removeEventListener(CHANGED, fn); }, [fn]);
}

/** The clock, kept fresh after every change made on this page. */
export function useJobClock(enabled = true) {
  const [clock, setClock] = useState<JobClock | null>(null);
  const [at, setAt] = useState(() => Date.now());
  const load = useCallback(async () => {
    if (!enabled) return;
    try {
      const r = await api.get<JobClock>("/timeclock/active");
      setClock({ ...r, running: r.running || (r.active ? [r.active] : []), paused: r.paused || [] }); setAt(Date.now());
    } catch { /* keep the last known clock; the next load retries */ }
  }, [enabled]);
  useClockChanged(load);
  return { clock, load, since: () => Math.max(0, (Date.now() - at) / 1000) };
}

const listed = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

/** "Ask each time": pause the running jobs, or keep them going. null = they backed out. */
function askOthers(running: ClockEntry[], max: number, label: string): Promise<"pause" | "keep" | null> {
  const names = running.map(clockName);              // newest first
  const one = running.length === 1;
  const oldest = names[names.length - 1];
  const full = running.length >= max;                // keeping them still pauses the oldest
  return new Promise((resolve) => {
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    let settled = false;
    const done = (v: "pause" | "keep" | null) => { if (settled) return; settled = true; root.unmount(); host.remove(); resolve(v); };
    root.render(
      <Dialog size="sm" z={200} title={`${listed([...names].reverse())} ${one ? "is" : "are"} still running`} onClose={() => done(null)}
        footer={<>
          <button autoFocus className={buttonClass("primary")} onClick={() => done("pause")}>{one ? `Pause ${names[0]}` : names.length === 2 ? "Pause both" : "Pause all"}</button>
          <button className={buttonClass("secondary")} onClick={() => done("keep")}>{full ? `Pause only ${oldest}` : one ? "Run both" : `Run all ${names.length + 1}`}</button>
          <button className={buttonClass("ghost")} onClick={() => done(null)}>Cancel</button>
        </>}>
        <p>{full
          ? `You can run ${max} jobs at once. Pause ${names.length === 2 ? "both" : "them all"} while you work on ${label}, or only the oldest?`
          : one ? `Pause it while you work on ${label}, or run both and split the time?`
          : `Pause them while you work on ${label}, or run them all and split the time?`}</p>
      </Dialog>);
  });
}

/** Start (or resume) a job's timer. Resolves to the message to show, or null when the person backed out. */
export async function startJob(target: JobTarget, label: string): Promise<string | null> {
  const clock = await api.get<JobClock>("/timeclock/active");
  const others = (clock.running || []).filter((e) => isJob(e)
    && !((e.order_id || null) === (target.order_id || null) && (e.order_line_id || null) === (target.order_line_id || null) && (e.task_id || null) === (target.task_id || null)));
  let answer: "pause" | "keep" | undefined;
  if (clock.when_another === "ask" && others.length) {
    const a = await askOthers(others, clock.max_jobs, label);
    if (!a) return null;
    answer = a;
  }
  const r = await api.post<{ paused_jobs?: string[]; labour_billing_warning?: string }>("/timeclock/start?switch=true",
    { category: target.task_id && !target.order_id ? "task" : "job", ...target, ...(answer ? { others: answer } : {}) });
  clockChanged();
  const paused = r?.paused_jobs?.length ? `Paused ${listed(r.paused_jobs)}. ` : "";
  return `${paused}Started ${label}.${r?.labour_billing_warning ? ` ${r.labour_billing_warning}.` : ""}`;
}

/** Pause one running entry; it stays in the clock's paused list until it is resumed. */
export async function pauseJob(entryId: string): Promise<void> {
  await api.post(`/timeclock/entries/${entryId}/stop?pause=true`, {});
  clockChanged();
}
