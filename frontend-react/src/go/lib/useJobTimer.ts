// The job timer from a job's point of view: is my timer on this job, on another job, or off; how
// long has this job been worked on in total. "Pause" stops the running entry and keeps the job ready
// to resume; starting again opens a new entry, and the job's total adds them all up. Starting while
// another job runs follows the shop's setting (lib/jobClock).
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { haptic } from "./scanner";
import { clockName, isJob, pauseJob, startJob, type ClockEntry, type JobClock } from "../../lib/jobClock";
import { announceChange, useToast } from "./useGo";

export function useTick(active: boolean) {
  const [, set] = useState(0);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => set((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [active]);
}

export function useJobTimer(orderId: string, enabled = true) {
  const toast = useToast();
  const [running, setRunning] = useState<ClockEntry[]>([]);
  const [tracked, setTracked] = useState(0);         // finished seconds on this job (all people)
  const [loadedAt, setLoadedAt] = useState(Date.now());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!enabled || !orderId) return;
    const [a, t] = await Promise.all([
      api.get<JobClock>("/timeclock/active").then((r) => r.running || []).catch(() => []),
      api.get<{ tracked_sec: number }>(`/timeclock/order/${encodeURIComponent(orderId)}`).then((r) => r.tracked_sec || 0).catch(() => 0),
    ]);
    setRunning(a); setTracked(t); setLoadedAt(Date.now());
  }, [orderId, enabled]);
  useEffect(() => { load(); }, [load]);

  const mine = running.filter((e) => e.order_id === orderId);
  const other = running.find((e) => e.order_id !== orderId) || null;
  const onThis = mine.length > 0;
  useTick(onThis);
  // jobs running together share each second
  const share = mine.length / Math.max(1, running.filter(isJob).length);
  const counts = Math.max(0, ...mine.map((e) => e.left_sec ?? Infinity));      // a timer stops counting at 12 h
  const since = onThis ? Math.min(counts, Math.max(0, (Date.now() - loadedAt) / 1000)) * share : 0;
  // tracked_sec already includes the running entry's time up to when it was loaded
  const totalSec = tracked + since;
  const runningSec = mine.reduce((n, e) => n + e.duration_sec, 0) + since;

  async function act(fn: () => Promise<string | null>) {
    if (!navigator.onLine) { toast({ title: "You're offline", body: "The timer needs a connection so the time is right.", tone: "warn" }); return; }
    setBusy(true);
    try {
      const title = await fn();
      if (title) { haptic(); toast({ title }); announceChange("jobs"); await load(); }
    }
    catch (e: any) { toast({ title: "Couldn't change the timer", body: e?.message, tone: "error" }); }
    finally { setBusy(false); }
  }

  return {
    onThis, otherJob: other ? clockName(other) : null, sharing: onThis && running.filter(isJob).length > 1, totalSec, runningSec, busy, reload: load,
    start: (label: string) => act(() => startJob({ order_id: orderId }, label)),
    pause: () => act(async () => { for (const e of mine) await pauseJob(e.id); return "Timer paused"; }),
  };
}
