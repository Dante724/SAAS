// Clock: the shop attendance clock (shift in/out) and the job timer, each shown only when the
// company has it turned on. Clock actions need a connection — the server stamps the time, so a
// queued clock-in replayed later would record the wrong time.
import { useCallback, useEffect, useState } from "react";
import { Clock3 } from "lucide-react";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { Card, Empty, GoButton, Page, PrimaryButton, SkeletonRows } from "../components/ui";
import JobClockRows from "../components/JobClockRows";
import { announceChange, useToast } from "../lib/useGo";
import { useTick } from "../lib/useJobTimer";
import { haptic } from "../lib/scanner";
import { hm, utc } from "../lib/time";

type Shift = { started_at: string; elapsed_sec: number } | null;

export default function Clock() {
  const { me } = useMe();
  const toast = useToast();
  const attendance = me?.clock_attendance_enabled !== false;
  const jobTimer = me?.clock_wo_enabled !== false;
  const [shift, setShift] = useState<Shift | undefined>(undefined);
  const [loadedAt, setLoadedAt] = useState(Date.now());
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setShift(attendance ? await api.get<{ shift: Shift }>("/timeclock/shift/active").then((r) => r.shift).catch(() => null) : null);
    setLoadedAt(Date.now());
  }, [attendance]);
  useEffect(() => { load(); }, [load]);
  useTick(!!shift);
  const since = (Date.now() - loadedAt) / 1000;

  async function act(key: string, path: string, body: unknown, done: string) {
    if (!navigator.onLine) { toast({ title: "You're offline", body: "Clocking needs a connection so the time is right.", tone: "warn" }); return; }
    setBusy(key);
    try { await api.post(path, body); haptic(); toast({ title: done }); announceChange("jobs"); await load(); }
    catch (e: any) { toast({ title: "Couldn't do that", body: e?.message, tone: "error" }); }
    finally { setBusy(null); }
  }

  const clock = (iso?: string) => utc(iso)?.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) ?? "";
  const loading = shift === undefined;

  return (
    <Page title="Clock" subtitle={me?.name}>
      {!attendance && !jobTimer && <Empty icon={<Clock3 size={22} />} title="Clocks are off" body="Your company doesn't use the time clock." />}
      {loading && (attendance || jobTimer) && <SkeletonRows n={2} />}

      {!loading && attendance && (
        <Card className="p-5 mb-4">
          <div>
            <p className="font-semibold text-ink-primary">Shift</p>
            <p className="text-go-sub text-ink-secondary">{shift ? `Clocked in at ${clock(shift.started_at)}` : "You're clocked out"}</p>
          </div>
          {shift && <p className="mt-4 text-go-display font-semibold leading-none tabular-nums tracking-tight text-ink-primary">{hm(shift.elapsed_sec + since)}</p>}
          {/* Clock in is the main (sapphire) button; once clocked in, Clock out is a plain secondary one */}
          {shift
            ? <GoButton main className="mt-5 w-full" disabled={!!busy} onClick={() => act("shift", "/timeclock/shift/clock-out", undefined, "Clocked out")}>{busy === "shift" ? "Clocking out…" : "Clock out"}</GoButton>
            : <PrimaryButton className="mt-5" disabled={!!busy} onClick={() => act("shift", "/timeclock/shift/clock-in", undefined, "Clocked in")}>{busy === "shift" ? "Clocking in…" : "Clock in"}</PrimaryButton>}
        </Card>
      )}

      {!loading && jobTimer && (
        <>
          <h2 className="mb-1.5 px-4 text-go-sub font-medium text-ink-tertiary">Job timer</h2>
          <JobClockRows empty={<Card className="p-5"><p className="text-go-sub text-ink-secondary">Start the timer from a job so the time lands on it.</p></Card>} />
        </>
      )}
    </Page>
  );
}
