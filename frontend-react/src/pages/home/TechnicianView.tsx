import { Link } from "react-router-dom";
import { shopLocale, shopToday, useShopTz } from "../../lib/shopTime";
import { TAG } from "../orders/jobSheet";
import LineChart from "./charts/LineChart";
import { BlockFailed, Card, OpenLink, Sk } from "./parts";
import { ringSpecs, ringsFailed, RingItem, RingsNote } from "./Performance";
import { chartModel } from "./SalesChart";
import { dueWords, periodWords, shortNumber } from "./words";
import type { Load } from "./useLoad";
import { failed, type Block, type Mine, type MyJob } from "./types";

const STAGE_TONE: Record<string, string> = { new: "bg-slate-100 text-ink-secondary", in_progress: "bg-blue-50 text-primary", pending: "bg-amber-50 text-amber-800", waiting: "bg-amber-50 text-amber-800", ready: "bg-emerald-50 text-emerald-700" };

/** The technician's own jobs for today: each opens the job. */
export function MyJobs({ jobs, loading, onRetry }: { jobs?: Block<MyJob[]>; loading: boolean; onRetry: () => void }) {
  const tz = useShopTz(), today = shopToday(tz || "UTC");
  return (
    <Card label="My jobs today" className="overflow-hidden">
      <div className="flex items-center px-[22px] pb-1.5 pt-3.5"><h3 className="text-base font-semibold text-ink-primary">My jobs today</h3><span className="ml-auto"><OpenLink to="/my-work">Open My work</OpenLink></span></div>
      {loading ? <div aria-busy="true" className="divide-y divide-hairline">{[0, 1, 2, 3].map((i) => <div key={i} className="flex h-14 items-center gap-4 px-[22px]"><Sk className="h-3.5 w-20" /><Sk className="h-3.5 w-48 max-w-[40%]" /></div>)}</div>
        : failed(jobs) ? <BlockFailed what="Your jobs" onRetry={onRetry} className="py-4" />
        : !jobs?.length ? <p className="px-[22px] pb-5 pt-1 text-sm text-ink-secondary">No jobs are due for you today.</p>
        : (
          <ul className="divide-y divide-hairline">
            {jobs.map((j) => (
              <li key={j.id}>
                <Link to={`/orders?open=${encodeURIComponent(j.id)}`} className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-1 px-[22px] py-2 text-sm outline-none hover:bg-slate-50 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40">
                  <span className="w-24 shrink-0 font-medium tabular-nums text-primary">{j.number}</span>
                  <span className="min-w-0 flex-1 truncate text-ink-primary">{j.item}{j.work && <span className="text-label text-ink-tertiary">, {j.work}</span>}</span>
                  <span className={`${TAG} ${STAGE_TONE[j.stage] || STAGE_TONE.new}`}>{j.stage_label}</span>
                  <span className="flex w-52 shrink-0 items-center justify-end gap-1.5 whitespace-nowrap text-ink-primary max-sm:w-auto">
                    {j.late && <span className={`${TAG} bg-rose-50 text-rose-700`}>Late</span>}{j.urgent && !j.late && <span className={`${TAG} bg-amber-50 text-amber-800`}>Urgent</span>}
                    {j.due_at ? dueWords(j.due_at, today, shopLocale()) : ""}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
    </Card>
  );
}

/** The technician's own rings (done on time, hours billed, fixed first time) and the jobs they finished. */
export function MyRings({ load }: { load: Load<Mine> }) {
  const m = load.data;
  if (load.error) return <Card label="My numbers"><BlockFailed what="Your numbers" onRetry={load.reload} className="py-4" /></Card>;
  if (!m) return <Card label="My numbers" className="flex h-[104px] items-center gap-6 px-[18px]"><span className="sr-only">Loading your numbers</span><Sk className="h-[60px] w-[60px] !rounded-full" /><Sk className="h-[60px] w-[60px] !rounded-full" /><Sk className="h-[60px] w-[60px] !rounded-full" /></Card>;
  const mine = { on_time: m.on_time, hours_billed: m.hours_billed, first_time: m.first_time }, bad = ringsFailed(mine);
  const rings = ringSpecs(mine, m.period, m).map((r) => ({ ...r, to: r.id === "hours_billed" ? null : r.to }));
  if (!rings.length) return bad ? <Card label="My numbers"><BlockFailed what="Your numbers" onRetry={load.reload} className="py-4" /></Card> : null;
  return <Card label="My numbers" className={`grid gap-3 px-4 py-4 ${rings.length >= 3 ? "grid-cols-3" : rings.length === 2 ? "grid-cols-2" : "grid-cols-1"}`}>{rings.map((r) => <RingItem key={r.id} r={r} size={60} stack />)}<RingsNote n={bad} onRetry={load.reload} /></Card>;
}

export function MyChart({ load }: { load: Load<Mine> }) {
  const m = load.data, tz = useShopTz();
  if (load.error || !m) return null;   // the rings card already says when the whole answer didn't load
  if (failed(m.finished) || failed(m.points)) return <Card label="Jobs you finished"><BlockFailed what="Jobs you finished" onRetry={load.reload} className="py-4" /></Card>;
  if (!m.points) return null;
  const done = m.finished, today = tz ? shopToday(tz) : null;
  const w = periodWords(m.period), c = chartModel({ ...m, points: m.points, previous_points: m.previous_points && !failed(m.previous_points) ? m.previous_points : [], forecast: null, target: null }, "running");
  return (
    <Card label="Jobs you finished" className="px-2 pb-2 pt-3.5">
      <h3 className="px-4 text-base font-semibold text-ink-primary">Jobs you finished</h3>
      {c.now.length > 1 ? <LineChart height={150} length={c.length} xTicks={[0, c.last, c.length - 1].filter((v, i, a) => a.indexOf(v) === i)} xLabel={c.label} todayLabel={c.endLabel(today) && (c.hourly ? "Now" : "Today")} format={(n) => String(Math.round(n))} short={shortNumber}
        name="Jobs you finished, running total" pastLabel={m.period === "month" ? "Last month" : "Before"} lines={[{ id: "now", label: w.now, values: c.now, tone: "now" }, ...(c.before.length ? [{ id: "b", label: w.before, values: c.before, tone: "past" as const }] : [])]}
        summary={`You finished ${done?.value ?? 0} jobs ${w.now}${done?.previous != null ? `, against ${done.previous} ${w.beforeSoFar}` : ""}.`} />
        : <p className="px-4 py-6 text-sm text-ink-tertiary">Your finished jobs show here after a couple of days.</p>}
    </Card>
  );
}
