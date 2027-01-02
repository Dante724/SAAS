import { wholeMoney as money } from "./words";
import Ring from "./charts/Ring";
import { usePhone, BlockFailed, Card, NumLink, Sk } from "./parts";
import { links, type Dates } from "./links";
import { periodWords } from "./words";
import { failed, type Block, type P, type Performance as Perf, type Period } from "./types";

export type RingSpec = { id: string; title: string; pct: number | null; note: string; good?: boolean; to?: string | null; /** Said on hover and to screen readers. */ hint?: string };
/** Fixed first time can still fall: a job counts as coming back for 30 days after it is finished. */
export function firstTimeHint(f: { came_back: number; finished: number; watching?: number }): string {
  const back = f.came_back === 0 ? "None came back" : `${f.came_back} came back`;
  const watch = f.watching ? ` ${f.watching === 1 ? "1 job is" : `${f.watching} jobs are`} still inside 30 days and can still come back, so this can fall.` : "";
  return `${back} of ${f.finished} finished.${watch}`;
}

const change = (p: P, period: Period): { note: string; good?: boolean } => {
  if (p.value == null || p.previous == null) return { note: periodWords(period).now };
  const a = Math.round(p.value), b = Math.round(p.previous);
  return a === b ? { note: `same as ${periodWords(period).before}` } : a > b ? { note: `up from ${b}%`, good: true } : { note: `down from ${b}%` };
};
const ok = <T,>(b: Block<T> | undefined): b is T => b !== undefined && !failed(b);

/** Which rings there are for this person. A ring with nothing to measure yet is left out, and the rest close up. */
export function ringSpecs(p: Perf, period: Period, d: Dates, hideMoney = false): RingSpec[] {
  const out: RingSpec[] = [];
  if (ok(p.target) && p.target) out.push({ id: "target", title: "Monthly target", pct: p.target.pct, note: p.target.to_go <= 0 ? "Reached" : hideMoney ? "" : `${money(Math.round(p.target.to_go))} to go`, good: p.target.to_go <= 0, to: links.report("total_profit", d) });
  if (ok(p.on_time) && p.on_time.value != null) out.push({ id: "on_time", title: "Done on time", pct: p.on_time.value, ...change(p.on_time, period), to: links.finished(d) });
  if (ok(p.hours_billed) && p.hours_billed.value != null) out.push({ id: "hours_billed", title: "Hours billed", pct: p.hours_billed.value, ...change(p.hours_billed, period), to: links.report("labor_utilization", d) });
  if (ok(p.first_time) && p.first_time.value != null) out.push({ id: "first_time", title: "Fixed first time", pct: p.first_time.value, ...change(p.first_time, period), to: links.finished(d), hint: firstTimeHint(p.first_time) });
  return out;
}

/** How many of the circles this person should have didn't load. They are never simply left out. */
export const ringsFailed = (p: Perf | null | undefined): number => (p ? [p.target, p.on_time, p.hours_billed, p.first_time].filter((b) => failed(b)).length : 0);
/** Said under the circles that did load. */
export function RingsNote({ n, onRetry }: { n: number; onRetry: () => void }) {
  if (!n) return null;
  return <p role="alert" className="col-span-full text-label text-ink-secondary">{n === 1 ? "One circle didn't load." : `${n} circles didn't load.`} <button type="button" onClick={onRetry} className="hit44 font-medium text-primary hover:underline">Try again</button></p>;
}

const COLS: Record<number, string> = { 1: "grid-cols-1", 2: "grid-cols-2", 3: "grid-cols-3", 4: "grid-cols-2 xl:grid-cols-4" };

export function RingItem({ r, size = 72, stack = false }: { r: RingSpec; size?: number; /** Words under the circle: three fit side by side in a narrow column. */ stack?: boolean }) {
  return (
    <NumLink to={r.to} title={r.hint} className={stack ? "flex min-w-0 flex-col items-center gap-1.5 text-center" : "flex min-w-0 items-center gap-3 max-sm:gap-2.5"} label={`${r.title}: ${r.pct == null ? "nothing yet" : `${Math.round(r.pct)}%`}${r.note ? `, ${r.note}` : ""}. ${r.hint ? `${r.hint} ` : ""}Open the list`}>
      <Ring pct={r.pct} size={size} label={`${r.title}: ${r.pct == null ? "nothing to measure yet" : `${Math.round(r.pct)}%`}${r.note ? `, ${r.note}` : ""}`} />
      <span className="min-w-0"><span className="block text-sm font-medium leading-5 text-ink-primary">{r.title}</span>{r.note && <span className={`block text-xs ${r.good ? "text-emerald-700" : "text-ink-tertiary"}`}>{r.note}</span>}</span>
    </NumLink>
  );
}

// How the shop is doing, as up to four rings: target, done on time, hours billed, fixed first time.
export default function Performance({ data, loading, error, onRetry, period, dates }: { data?: Block<Perf>; loading: boolean; error: boolean; onRetry: () => void; period: Period; dates: Dates }) {
  const phone = usePhone();
  if (error || failed(data)) return <Card label="Performance" className="h-full"><BlockFailed what="Performance" onRetry={onRetry} className="py-4" /></Card>;
  if (loading) return <Card label="Performance" className="flex h-[110px] items-center gap-8 px-5 max-sm:h-auto max-sm:flex-wrap max-sm:py-4"><span className="sr-only">Loading performance</span>{[0, 1, 2, 3].map((i) => <span key={i} className="flex items-center gap-3"><Sk className="h-[72px] w-[72px] !rounded-full" /><Sk className="h-3.5 w-20" /></span>)}</Card>;
  const rings = data ? ringSpecs(data, period, dates) : [], bad = ringsFailed(data);
  if (!rings.length) return bad ? <Card label="Performance" className="h-full"><BlockFailed what="Performance" onRetry={onRetry} className="py-4" /></Card> : null;
  return (
    <Card label="Performance" className="flex h-full min-h-[110px] items-center px-5 py-4">
      <div className={`grid w-full gap-x-5 gap-y-4 ${COLS[rings.length]}`}>{rings.map((r) => <RingItem key={r.id} r={r} size={phone ? 48 : 64} />)}<RingsNote n={bad} onRetry={onRetry} /></div>
    </Card>
  );
}
