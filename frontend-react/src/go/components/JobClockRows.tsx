// The jobs on my clock: each running one with Pause, each paused one with Resume.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Pause, Play } from "lucide-react";
import { api } from "../../api/client";
import { clockName, isJob, liveSec, pauseJob, startJob, useJobClock, type ClockEntry } from "../../lib/jobClock";
import { haptic } from "../lib/scanner";
import { hm } from "../lib/time";
import { announceChange, useOnChange, useToast } from "../lib/useGo";
import { useTick } from "../lib/useJobTimer";
import { GoButton, Group } from "./ui";

export default function JobClockRows({ empty = null, onChange }: { empty?: React.ReactNode; onChange?: () => void }) {
  const toast = useToast();
  const { clock, load, since } = useJobClock();
  const [busy, setBusy] = useState(false);
  useEffect(() => { void load(); }, [load]);
  useOnChange("jobs", load);
  useTick(!!clock?.running.length);
  if (!clock) return null;
  const rows = [...clock.running, ...clock.paused];
  if (!rows.length) return <>{empty}</>;
  const sharing = clock.running.filter(isJob).length > 1;

  async function act(e: ClockEntry, live: boolean) {
    if (!navigator.onLine) { toast({ title: "You're offline", body: "The timer needs a connection so the time is right.", tone: "warn" }); return; }
    setBusy(true);
    try {
      let title: string | null = `Paused ${clockName(e)}`;
      if (!live) title = await startJob({ order_id: e.order_id, order_line_id: e.order_line_id, task_id: e.task_id }, clockName(e));
      else if (isJob(e)) await pauseJob(e.id);
      else { await api.post(`/timeclock/entries/${e.id}/stop`, {}); title = "Timer stopped"; }
      if (title) { haptic(); toast({ title }); announceChange("jobs"); onChange?.(); }
      await load();
    } catch (err: any) { toast({ title: "Couldn't change the timer", body: err?.message, tone: "error" }); }
    finally { setBusy(false); }
  }

  return (
    <div className="mb-6">
      <Group>
        {rows.map((e, i) => {
          const live = i < clock.running.length;
          const text = (
            <>
              <span className={`block truncate text-go-body font-semibold ${live ? "text-blue-900" : "text-ink-primary"}`}>{clockName(e)}</span>
              <span className="block text-go-sub tabular-nums text-ink-secondary">{live ? "Running" : "Paused"} · {hm(live ? liveSec(e, clock, since()) : e.day_sec ?? e.duration_sec)}</span>
            </>
          );
          return (
            <div key={e.id} className="flex items-center gap-3 px-4 py-2.5">
              {e.order_id ? <Link to={`/job/${encodeURIComponent(e.order_id)}`} className="min-w-0 flex-1">{text}</Link> : <div className="min-w-0 flex-1">{text}</div>}
              <GoButton onClick={() => act(e, live)} disabled={busy} className="shrink-0" aria-label={`${live ? (isJob(e) ? "Pause" : "Stop") : "Resume"} ${clockName(e)}`}>
                {live ? <Pause size={16} /> : <Play size={16} />}{live ? (isJob(e) ? "Pause" : "Stop") : "Resume"}
              </GoButton>
            </div>
          );
        })}
      </Group>
      {sharing && <p className="mt-1.5 px-4 text-go-sub text-ink-secondary">Time is split evenly between the running jobs.</p>}
    </div>
  );
}
