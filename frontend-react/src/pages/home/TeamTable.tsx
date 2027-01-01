import { Fragment, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { money } from "../orders/types";
import { Avatar } from "../orders/look";
import Ring from "./charts/Ring";
import BandChart from "./charts/BandChart";
import { BlockFailed, Card, NumLink, OpenLink, Sk } from "./parts";
import { links } from "./links";
import { dayLabel } from "./SalesChart";
import { first, periodWords, plural, repairTime } from "./words";
import { failed, type Person, type RepairTime, type Team } from "./types";

export const FIRST_FEW = 5;
const hoursPct = (p: Person) => (p.billed_hours != null && p.clocked_hours ? p.billed_hours / p.clocked_hours * 100 : null);
const num = (n: number, bad = false) => (n === 0 ? <span className="text-ink-disabled">0</span> : <span className={bad ? "font-medium text-rose-700" : ""}>{n}</span>);

function Detail({ p }: { p: Person }) {
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-label text-ink-secondary">
      {p.sales != null && <span>Sales <b className="ml-1 font-medium text-ink-primary">{money(p.sales)}</b></span>}
      <span>Repair time <b className="ml-1 font-medium text-ink-primary">{repairTime(p.turnaround_hours)}</b></span>
      <span>Came back <b className="ml-1 font-medium text-ink-primary">{plural(p.came_back, "job")}</b></span>
      <span className="ml-auto"><OpenLink to={p.to}>Open {first(p.name)}'s report</OpenLink></span>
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
  if (!people.length && !un?.open) return <Card label="Technicians" className="px-[22px] py-6 text-sm text-ink-secondary">Nobody has jobs in this period yet.</Card>;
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
                <td className="h-14 px-[22px]">
                  <button type="button" aria-expanded={open === p.id} onClick={() => toggle(p.id)} className="hit44 flex max-w-full items-center gap-2.5 rounded-sm text-left font-medium text-ink-primary outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-primary/40">
                    <Avatar name={p.name} personId={p.id} size={26} /><span className="truncate" title={p.name}>{p.name}</span>{open === p.id ? <ChevronDown aria-hidden className="h-4 w-4 shrink-0 text-ink-tertiary" /> : <ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-ink-tertiary" />}
                  </button>
                </td>
                <td className="px-4 text-right tabular-nums"><NumLink to={links.assignee(p.id)} label={`${p.name}: ${p.open} open. Open the list`}>{num(p.open)}</NumLink></td>
                <td className="px-4 text-right tabular-nums">{num(p.late, true)}</td>
                <td className="px-4 text-right tabular-nums">{num(p.finished)}</td>
                {hours && <td className="px-[22px]">{hoursPct(p) != null && <span className="flex items-center gap-3"><Ring pct={hoursPct(p)} size={40} stroke={5} label={`${Math.round(hoursPct(p)!)}% of clocked hours billed`}>{Math.round(hoursPct(p)!)}</Ring><span className="text-label text-ink-secondary">{Math.round(p.billed_hours!)} of {Math.round(p.clocked_hours!)} hours</span></span>}</td>}
              </tr>
              {open === p.id && <tr className="border-b border-hairline"><td colSpan={hours ? 5 : 4} className="bg-slate-50 px-[22px] py-2.5"><Detail p={p} /></td></tr>}
            </Fragment>
          ))}
          {un && un.open > 0 && <tr><td className="h-14 px-[22px] text-ink-secondary"><span className="flex items-center gap-2.5"><span aria-hidden className="h-[26px] w-[26px] rounded-full border border-dashed border-slate-300" />Nobody yet</span></td>
            <td className="px-4 text-right tabular-nums"><NumLink to={links.assignee(null)} label={`${un.open} open jobs with nobody on them. Open the list`}>{num(un.open)}</NumLink></td><td className="px-4 text-right tabular-nums">{num(un.late, true)}</td><td /><td className={hours ? "" : "hidden"} /></tr>}
        </tbody>
      </table>
      <ul className="divide-y divide-hairline sm:hidden">
        {rows.map((p) => (
          <li key={p.id} className="px-3.5 py-3">
            <button type="button" aria-expanded={open === p.id} onClick={() => toggle(p.id)} className="flex w-full items-center gap-2.5 text-left">
              <Avatar name={p.name} personId={p.id} size={26} /><span className="min-w-0 flex-1 truncate text-sm font-medium text-ink-primary">{p.name}</span><span className="text-sm font-medium tabular-nums text-ink-primary">{p.finished} finished</span>
            </button>
            <p className="mt-1 text-label text-ink-secondary">{p.open} open{p.late > 0 && <>, <span className="font-medium text-rose-700">{p.late} late</span></>}{hoursPct(p) != null && `, ${Math.round(p.billed_hours!)} of ${Math.round(p.clocked_hours!)} hours billed`}</p>
            {open === p.id && <div className="mt-2 rounded-md bg-slate-50 px-3 py-2"><Detail p={p} /></div>}
          </li>
        ))}
        {un && un.open > 0 && <li className="px-3.5 py-3 text-sm text-ink-secondary">Nobody yet: <NumLink to={links.assignee(null)}>{plural(un.open, "open job")}</NumLink></li>}
      </ul>
      {people.length > FIRST_FEW && <div className="border-t border-hairline px-[22px] py-2.5"><button type="button" aria-expanded={all} onClick={() => setAll(!all)} className="hit44 text-label font-medium text-primary hover:underline">{all ? "Show fewer" : `See all ${people.length}`}</button></div>}
    </Card>
  );
}

const days = (n: number) => `${Math.round(n * 10) / 10} ${Math.round(n * 10) / 10 === 1 ? "day" : "days"}`;
/** The title follows the data: steady, slower, quicker, or not enough finished jobs yet (then no verdict). */
export function repairVerdict(r: RepairTime | null, before: string): { title: string; sub: string; band: boolean } {
  if (!r || r.average_days == null || r.points.length < 3) return { title: "Not enough finished jobs yet to show repair time", sub: "It appears once a few more jobs are finished.", band: false };
  const avg = days(r.average_days);
  if (!r.usual) return { title: `Repair time is ${avg}`, sub: "The usual range appears once there is more history to compare with.", band: false };
  const slow = r.unusual.filter((u) => u.days > r.usual!.to).length, quick = r.unusual.length - slow;
  const sub = r.unusual.length === 0 ? "Every day was inside the usual range."
    : [slow ? `${slow === 1 ? "One day was" : `${slow} days were`} slower than usual` : "", quick ? `${quick === 1 ? "one day was" : `${quick} days were`} quicker` : ""].filter(Boolean).join(", ").replace(/^o/, "O") + ".";
  const d = r.previous_days ? (r.average_days - r.previous_days) / r.previous_days : 0;
  const title = Math.abs(d) < 0.1 ? `Repair time is steady at ${avg}` : d > 0 ? `Repairs are taking longer: ${avg}, up from ${days(r.previous_days!)} ${before}` : `Repairs are quicker: ${avg}, down from ${days(r.previous_days!)} ${before}`;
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
    <QCard label="What holds jobs up" title={`${rows[0].label} holds up the most jobs`} sub={`Why ${plural(h.late_jobs, "job")} took longer than promised ${w.now}.`} link={<OpenLink to={links.quick("late")}>Open late jobs</OpenLink>}>
      <ul className="grid gap-y-3 pt-1 text-sm">
        {rows.slice(0, 5).map((r) => (
          <li key={r.key} className="grid grid-cols-[minmax(0,11rem)_1fr_4.5rem] items-center gap-3 max-sm:grid-cols-[minmax(0,8rem)_1fr_4rem]">
            <NumLink to={r.to} className="truncate text-ink-primary">{r.label}</NumLink><span aria-hidden className="h-3"><span className="block h-full rounded-r bg-primary" style={{ width: `${Math.max(3, r.jobs / max * 100)}%` }} /></span><span className="text-right font-medium tabular-nums text-ink-primary">{plural(r.jobs, "job")}</span>
          </li>
        ))}
      </ul>
    </QCard>
  );
}
