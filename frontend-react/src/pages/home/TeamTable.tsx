import { Fragment, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { wholeMoney as money } from "./words";
import { Avatar } from "../orders/look";
import Ring from "./charts/Ring";
import BandChart from "./charts/BandChart";
import { BlockFailed, Card, NumLink, OpenLink, Sk } from "./parts";
import { links } from "./links";
import { dayLabel } from "./SalesChart";
import { first, periodWords, plural, repairTime } from "./words";
import { failed, type Person, type RepairTime, type Team } from "./types";

export const FIRST_FEW = 5;
/** While the usual range is unknown: how much history is still missing, in plain words. */
export function historyWords(h: RepairTime["history"]): string {
  if (!h) return "The usual range appears once there is more history to compare with.";
  const days = Math.max(0, h.needed_days - h.days), jobs = Math.max(0, h.needed_jobs - h.jobs);
  const missing = [days ? plural(days, "more day") : "", jobs ? plural(jobs, "more finished job") : ""].filter(Boolean).join(" and ");
  return missing ? `The usual range shows after ${missing} of history.` : "The usual range shows from tomorrow.";
}
const hoursPct = (p: Person) => (p.billed_hours != null && p.clocked_hours ? p.billed_hours / p.clocked_hours * 100 : null);
const num = (n: number, bad = false) => (n === 0 ? <span className="text-ink-disabled">0</span> : <span className={bad ? "font-medium text-rose-700" : ""}>{n}</span>);

function Detail({ p }: { p: Person }) {
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-label text-ink-secondary">
      {p.sales != null && <span>Sales <b className="ml-1 font-medium text-ink-primary">{money(p.sales)}</b></span>}
      <span>Repair time <b className="ml-1 font-medium text-ink-primary">{repairTime(p.turnaround_hours)}</b></span>
      <span>Came back <b className="ml-1 font-medium text-ink-primary">{plural(p.came_back, "job")}</b></span>
      {p.finished > 0 && <span className="ml-auto"><OpenLink to={p.finished_to}>Open {first(p.name)}'s finished jobs</OpenLink></span>}
    </div>
  );
}

// The team, five columns only. Sales, repair time and jobs that came back show when a row is opened.
// People are listed as the server sends them; no colours rank one person against another.
export default function TeamTable({ team, loading, error, onRetry }: { team: Team | null; loading: boolean; error: boolean; onRetry: () => void }) {
  const [open, setOpen] = useState<string | null>(null), [all, setAll] = useState(false);
  if (error || failed(team?.people)) return <Card label="Technicians"><BlockFailed what="The team" onRetry={onRetry} /></Card>;
  if (loading || !team) return <Card label="Technicians" className="divide-y divide-hairline"><span className="sr-only">Loading the team</span>{[0, 1, 2, 3].map((i) => <div key={i} className="flex h-14 items-center gap-3 px-[22px]" aria-busy="true"><Sk className="h-[26px] w-[26px] !rounded-full" /><Sk className="h-3.5 w-40" /></div>)}</Card>;
  const people = team.people as Person[] | undefined;
  if (!people) return null;
  const hours = people.some((p) => p.clocked_hours != null), rows = all ? people : people.slice(0, FIRST_FEW), un = team.unassigned;
  const unShown = !!un && (un.open > 0 || (un.finished ?? 0) > 0);
  if (!people.length && !unShown) return <Card label="Technicians" className="px-[22px] py-6 text-sm text-ink-secondary">Nobody has jobs in this period yet.</Card>;
  const toggle = (id: string) => setOpen(open === id ? null : id);
  return (
    <Card label="Technicians" className="overflow-hidden">
      <table className="w-full border-collapse text-sm max-sm:hidden">
        <thead><tr className="border-b border-hairline text-label text-ink-tertiary">
          <th scope="col" className="px-[22px] py-2.5 text-left font-normal">Person</th><th scope="col" className="px-4 py-2.5 text-right font-normal">Open</th><th scope="col" className="px-4 py-2.5 text-right font-normal">Late</th><th scope="col" className="px-4 py-2.5 text-right font-normal">Finished</th>
          {hours && <th scope="col" className="w-[36%] px-[22px] py-2.5 text-left font-normal">Hours billed, % of clocked</th>}
        </tr></thead>
        <tbody>
          {rows.map((p) => (
            <Fragment key={p.id}>
              <tr className={open === p.id ? "" : "border-b border-hairline"}>
                <td className="h-[52px] px-[22px]">
                  <button type="button" aria-expanded={open === p.id} onClick={() => toggle(p.id)} className="hit44 flex max-w-full items-center gap-2.5 rounded-sm text-left font-medium text-ink-primary outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-primary/40">
                    <Avatar name={p.name} personId={p.id} size={26} /><span className="truncate" title={p.name}>{p.name}</span>{open === p.id ? <ChevronDown aria-hidden className="h-4 w-4 shrink-0 text-ink-tertiary" /> : <ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-ink-tertiary" />}
                  </button>
                </td>
                <td className="px-4 text-right tabular-nums"><NumLink to={p.to || links.assignee(p.id)} label={`${p.name}: ${p.open} open. Open the list`}>{num(p.open)}</NumLink></td>
                <td className="px-4 text-right tabular-nums">{num(p.late, true)}</td>
                <td className="px-4 text-right tabular-nums"><NumLink to={p.finished ? p.finished_to : null} label={`${p.name}: ${p.finished} finished. Open the list`}>{num(p.finished)}</NumLink></td>
                {hours && <td className="px-[22px]">{hoursPct(p) != null && <span className="flex items-center gap-3"><Ring pct={hoursPct(p)} size={40} stroke={5} label={`${Math.round(hoursPct(p)!)}% of clocked hours billed`}>{Math.round(hoursPct(p)!)}</Ring><span className="text-label text-ink-secondary">{Math.round(p.billed_hours!)} of {Math.round(p.clocked_hours!)} hours</span></span>}</td>}
              </tr>
              {open === p.id && <tr className="border-b border-hairline"><td colSpan={hours ? 5 : 4} className="bg-slate-50 px-[22px] py-2.5"><Detail p={p} /></td></tr>}
            </Fragment>
          ))}
          {un && unShown && <tr><td className="h-[52px] px-[22px] text-ink-secondary"><span className="flex items-center gap-2.5"><span aria-hidden className="h-[26px] w-[26px] rounded-full border border-dashed border-slate-300" />Nobody yet</span></td>
            <td className="px-4 text-right tabular-nums"><NumLink to={links.assignee(null)} label={`${un.open} open jobs with nobody on them. Open the list`}>{num(un.open)}</NumLink></td><td className="px-4 text-right tabular-nums">{num(un.late, true)}</td><td className="px-4 text-right tabular-nums">{un.finished != null && <NumLink to={un.finished ? un.finished_to : null}>{num(un.finished)}</NumLink>}</td><td className={hours ? "" : "hidden"} /></tr>}
        </tbody>
      </table>
      <ul className="divide-y divide-hairline sm:hidden">
        {rows.map((p) => (
          <li key={p.id} className="px-3.5 py-3">
            <button type="button" aria-expanded={open === p.id} onClick={() => toggle(p.id)} className="flex w-full items-center gap-2.5 text-left">
              <Avatar name={p.name} personId={p.id} size={26} />
              <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-ink-primary">{p.name}</span>
                <span className="block text-label text-ink-secondary">{p.finished} finished, {p.open} open{p.late > 0 && <>, <span className="font-medium text-rose-700">{p.late} late</span></>}</span></span>
              {hoursPct(p) != null && <Ring pct={hoursPct(p)} size={40} stroke={5} label={`${Math.round(hoursPct(p)!)}% of clocked hours billed: ${Math.round(p.billed_hours!)} of ${Math.round(p.clocked_hours!)} hours`}>{Math.round(hoursPct(p)!)}</Ring>}
            </button>
            {open === p.id && <div className="mt-2 rounded-md bg-slate-50 px-3 py-2"><Detail p={p} /></div>}
          </li>
        ))}
        {un && unShown && <li className="px-3.5 py-3 text-sm text-ink-secondary">Nobody yet: {un.finished ? `${un.finished} finished, ` : ""}<NumLink to={links.assignee(null)}>{plural(un.open, "open job")}</NumLink></li>}
      </ul>
      {(people.length > FIRST_FEW || team.report_to) && <div className="flex flex-wrap items-center gap-x-5 border-t border-hairline px-[22px] py-2.5 max-sm:px-3.5">
        {people.length > FIRST_FEW && <button type="button" aria-expanded={all} onClick={() => setAll(!all)} className="hit44 text-label font-medium text-primary hover:underline">{all ? "Show fewer" : `See all ${people.length}`}</button>}
        {team.report_to && <OpenLink to={team.report_to}>Open Technician performance</OpenLink>}
      </div>}
    </Card>
  );
}

const days = (n: number) => `${Math.round(n * 10) / 10} ${Math.round(n * 10) / 10 === 1 ? "day" : "days"}`;
/** The title follows the data: steady, slower, quicker, or not enough finished jobs yet (then no verdict). */
export function repairVerdict(r: RepairTime | null, before: string): { title: string; sub: string; band: boolean } {
  if (!r || r.average_days == null || r.points.length < 3) return { title: "Not enough finished jobs yet to show repair time", sub: "It appears once a few more jobs are finished.", band: false };
  const avg = days(r.average_days);
  if (!r.usual) return { title: `Repair time is ${avg}`, sub: historyWords(r.history), band: false };
  const slow = r.unusual.filter((u) => u.days > r.usual!.to).length, quick = r.unusual.length - slow;
  const sub0 = r.unusual.length === 0 ? "Every day was inside the usual range."
    : [slow ? `${slow === 1 ? "One day was" : `${slow} days were`} slower than usual` : "", quick ? `${quick === 1 ? "one day was" : `${quick} days were`} quicker` : ""].filter(Boolean).join(", ").replace(/^o/, "O") + ".";
  const sub = `${Math.abs((r.previous_days ? (r.average_days - r.previous_days) / r.previous_days : 0)) < 0.1 ? "" : `Against ${before}. `}${sub0}`;
  const d = r.previous_days ? (r.average_days - r.previous_days) / r.previous_days : 0;
  const title = Math.abs(d) < 0.1 ? `Repair time is steady at ${avg}` : d > 0 ? `Repairs take ${avg}, up from ${days(r.previous_days!)}` : `Repairs take ${avg}, down from ${days(r.previous_days!)}`;
  return { title, sub, band: true };
}

const QCard = ({ label, title, sub, children, link }: { label: string; title: string; sub: string; children?: React.ReactNode; link?: React.ReactNode }) => (
  <Card label={label} className="flex flex-col px-[22px] pb-3.5 pt-[18px]"><h3 className="text-lg font-semibold leading-6 text-ink-primary">{title}</h3><p className="text-label text-ink-tertiary">{sub}</p><div className="flex-1 py-2">{children}</div><div className="min-h-5">{link}</div></Card>
);

export function RepairTimeCard({ team, onRetry }: { team: Team; onRetry: () => void }) {
  const r = team.repair_time;
  if (failed(r)) return <Card label="Repair time"><BlockFailed what="Repair time" onRetry={onRetry} /></Card>;
  const v = repairVerdict(r ?? null, periodWords(team.period).before), usual = r?.usual ?? null;
  const flag = (d: number) => (usual && v.band ? (d > usual.to ? "slower" as const : d < usual.from ? "quicker" as const : undefined) : undefined);
  return (
    <QCard label="Repair time" title={v.title} sub={v.sub} link={<OpenLink to={links.finished(team)}>Open finished jobs</OpenLink>}>
      {r && r.points.length >= 3 && <BandChart height={152} name="Repair time by day" band={v.band ? usual : null} unit={days}
        points={r.points.map((p) => ({ label: dayLabel(p.date, 0), value: p.days, jobs: p.jobs, unusual: flag(p.days) }))} summary={`${v.title}. ${v.sub}`} />}
    </QCard>
  );
}

export function HeldUpCard({ team, onRetry }: { team: Team; onRetry: () => void }) {
  const h = team.held_up;
  if (failed(h)) return <Card label="What holds jobs up"><BlockFailed what="What holds jobs up" onRetry={onRetry} /></Card>;
  const w = periodWords(team.period), rows = [...(h?.reasons || [])].filter((r) => r.jobs > 0).sort((a, b) => b.jobs - a.jobs), max = Math.max(1, ...rows.map((r) => r.jobs));
  if (!h || !rows.length) return <QCard label="What holds jobs up" title={`No jobs ran late ${w.now}`} sub="When a job takes longer than promised, the reason shows here." />;
  return (
    <QCard label="What holds jobs up" title={`Most late jobs were held up by: ${rows[0].label}`} sub={`Why ${plural(h.late_jobs, "job")} took longer than promised ${w.now}, each under what took most of its time.`}>
      <ul className="grid gap-y-3 pt-1 text-sm">
        {rows.slice(0, 5).map((r) => (
          <li key={r.key} className="grid grid-cols-[minmax(0,11rem)_1fr_4.5rem] items-center gap-3 max-sm:grid-cols-[minmax(0,8rem)_1fr_4rem]">
            <span className="min-w-0 leading-5 text-ink-primary sm:truncate" title={r.label}>{r.label}</span><span aria-hidden className="h-3"><span className="block h-full rounded-r bg-primary" style={{ width: `${Math.max(3, r.jobs / max * 100)}%` }} /></span><span className="text-right font-medium tabular-nums text-ink-primary">{plural(r.jobs, "job")}</span>
          </li>
        ))}
      </ul>
    </QCard>
  );
}

/** Hours billed against hours clocked for the last 8 weeks: off until switched on in Customize. */
export function HoursWeeksCard({ team, onRetry }: { team: Team; onRetry: () => void }) {
  const w = team.hours_weeks;
  if (failed(w)) return <Card label="Hours by week"><BlockFailed what="Hours by week" onRetry={onRetry} /></Card>;
  const weeks = w || [], max = Math.max(1, ...weeks.flatMap((x) => [x.billed, x.clocked]));
  const billed = weeks.reduce((s, x) => s + x.billed, 0), clocked = weeks.reduce((s, x) => s + x.clocked, 0);
  if (!weeks.length || clocked <= 0) return <QCard label="Hours by week" title="No clocked hours in the last 8 weeks" sub="Billed and clocked hours show here once people clock in." />;
  return (
    <QCard label="Hours by week" title={`${Math.round(billed / clocked * 100)}% of clocked hours were billed over the last ${weeks.length} weeks`} sub={`${Math.round(billed)} of ${Math.round(clocked)} hours. Each week shows clocked hours, with the billed part filled in.`} link={<OpenLink to={links.report("labor_utilization", { from: weeks[0].from, to: team.to })}>Open Technician utilization</OpenLink>}>
      <ul className="flex h-[150px] items-end gap-3 border-b border-slate-300 px-2 sm:gap-6 sm:px-8" aria-label="Billed and clocked hours by week">
        {weeks.map((x) => (
          <li key={x.from} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end" aria-label={`Week of ${dayLabel(x.from, 0)}: ${Math.round(x.billed)} of ${Math.round(x.clocked)} hours billed`}>
            <span className="whitespace-nowrap text-xs tabular-nums text-ink-secondary">{x.clocked > 0 ? `${Math.round(x.billed / x.clocked * 100)}%` : ""}</span>
            <span aria-hidden className="flex w-full max-w-[56px] flex-col justify-end rounded-t bg-blue-100" style={{ height: `${x.clocked / max * 82}%` }}><span className="block w-full rounded-t bg-primary" style={{ height: `${x.clocked > 0 ? Math.min(100, x.billed / x.clocked * 100) : 0}%` }} /></span>
          </li>
        ))}
      </ul>
      <ul aria-hidden className="flex gap-3 px-2 pt-1.5 text-xs text-ink-tertiary sm:gap-6 sm:px-8">{weeks.map((x) => <li key={x.from} className="min-w-0 flex-1 truncate text-center">{dayLabel(x.from, 0)}</li>)}</ul>
    </QCard>
  );
}
