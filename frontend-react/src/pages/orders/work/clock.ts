import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../../api/client";
import { useClockChanged } from "../../../lib/jobClock";
import { hoursText } from "./line";

/** One person's time on one line of the job (a null line is the whole job), all days together. */
export type OnLine = {
  employee_id: string; name: string; order_line_id: string | null; total_seconds: number;
  running: boolean; paused: boolean; /** Every timer of theirs running here. */ entry_ids: string[];
  /** How long those still count before the 12 h limit. */ left_seconds?: number | null;
  /** How many jobs they are running at once: those share each second. */ jobs: number;
};
export type Labor = {
  total_seconds: number; running: boolean; people?: OnLine[];
  by_employee: { employee_id: string; employee_name: string; total_seconds: number; running: boolean }[];
  entries: { id: string; employee_id: string; order_line_id?: string | null; running: boolean }[];
};

/** Who is timing this job. Loaded again when the job is (`refreshKey`), when a clock on this page
 *  changes, and when the person comes back to the window; between those it only counts on. */
export function useLabor(orderId: string, refreshKey: number) {
  const [state, setState] = useState<{ labor: Labor | null; at: number }>({ labor: null, at: Date.now() });
  const last = useRef(0);
  const load = useCallback(async () => {
    const n = ++last.current;
    try { const labor = await api.get<Labor>(`/orders/${orderId}/labor`); if (n === last.current) setState({ labor, at: Date.now() }); }
    catch { /* keep what is shown; the next load retries */ }
  }, [orderId]);
  useEffect(() => { void load(); }, [load, refreshKey]);
  useClockChanged(load);
  useEffect(() => {
    const back = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => { document.removeEventListener("visibilitychange", back); window.removeEventListener("focus", back); };
  }, [load]);
  return { ...state, load };
}

// One beat for every clock on the page, so two that show the same work never differ by a second.
const beats = new Set<(now: number) => void>();
let beat: ReturnType<typeof setInterval> | undefined;
function onBeat(fn: (now: number) => void) {
  beats.add(fn);
  beat ??= setInterval(() => { const now = Date.now(); beats.forEach((f) => f(now)); }, 1000);
  return () => { beats.delete(fn); if (!beats.size) { clearInterval(beat); beat = undefined; } };
}

/** Seconds since `at`, counting while `on`. */
export function useSince(on: boolean, at: number) {
  const [now, setNow] = useState(at);
  useEffect(() => on ? onBeat(setNow) : undefined, [on]);
  return on ? Math.max(0, (now - at) / 1000) : 0;
}

/** Their seconds together, `since` seconds after they were loaded (the same share as lib/jobClock liveSec). */
export const secondsOf = (people: OnLine[], since: number) =>
  people.reduce((n, p) => n + p.total_seconds + (p.running ? Math.min(since, p.left_seconds ?? Infinity) * Math.max(1, p.entry_ids.length) / Math.max(1, p.jobs) : 0), 0);

const two = (n: number) => String(n).padStart(2, "0");
/** A running clock: "25:12", "1:12:40". */
export function clockText(sec: number) {
  const s = Math.floor(sec), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`;
}
/** Time that stands still, in whole minutes: "25 min", "1 h 5 min". */
export const minutesText = (sec: number) => hoursText(Math.floor(sec / 60) / 60);

/** What is left of the booked time, or how far over it is. */
export function againstBooked(sec: number, hours: number) {
  const left = hours * 3600 - sec;
  const min = Math.floor(Math.abs(left) / 60);
  return { over: left < 0, text: `${min ? hoursText(min / 60) : "Under 1 min"} ${left < 0 ? "over" : "left"}` };
}
export const firstName = (name: string) => name.trim().split(/\s+/)[0] || name;

/** A pressed button that makes way for another (Clock in → Pause) hands the keyboard to the one that
 *  takes its place. Call `acted` on a press; `state` says which buttons show. */
export function useHandOver(state: string) {
  const box = useRef<HTMLDivElement>(null);
  const pressed = useRef(false);
  useEffect(() => {
    if (!pressed.current) return;
    pressed.current = false;
    if (document.activeElement === document.body || !document.activeElement) box.current?.querySelector("button")?.focus({ preventScroll: true });
  }, [state]);
  return { box, acted: () => { pressed.current = true; } };
}
