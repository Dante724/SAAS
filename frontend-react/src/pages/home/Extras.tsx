import { BlockFailed, Card, NumLink } from "./parts";
import type { Load } from "./useLoad";
import { links } from "./links";
import { plural } from "./words";
import { failed, type Overview, type Person, type Team } from "./types";

const STAGE: Record<string, string> = { new: "Waiting to start", in_progress: "Being worked on", pending: "Waiting (parts or customer)", waiting: "Waiting (parts or customer)", ready: "Ready for pickup" };
const DOT: Record<string, string> = { new: "bg-slate-400", in_progress: "bg-primary", pending: "bg-amber-500", waiting: "bg-amber-500", ready: "bg-emerald-600" };

/** Open jobs by stage: off until switched on in Customize. */
export function StagesCard({ overview }: { overview: Overview | null }) {
  const j = overview?.jobs && !failed(overview.jobs) ? overview.jobs : null;
  if (!j?.stages?.length) return null;
  const total = j.stages.reduce((s, x) => s + x.count, 0);
  return (
    <Card label="Open jobs by stage" className="pb-1.5 pt-3.5">
      <h3 className="px-[18px] pb-2 text-base font-semibold text-ink-primary">Open jobs by stage<span className="ml-2 text-label font-normal text-ink-tertiary">{total} open</span></h3>
      <ul className="divide-y divide-hairline">
        {j.stages.map((s) => <li key={s.group}><NumLink to={s.to} className="flex h-10 items-center gap-2.5 px-[18px] text-sm" label={`${STAGE[s.group] || s.group.replace(/_/g, " ")}: ${s.count}. Open the list`}><span aria-hidden className={`h-2 w-2 rounded-sm ${DOT[s.group] || "bg-slate-400"}`} /><span className="flex-1 text-ink-primary">{STAGE[s.group] || s.group.replace(/_/g, " ")}</span><span className="font-medium tabular-nums text-ink-primary">{s.count}</span></NumLink></li>)}
      </ul>
    </Card>
  );
}

/** The team in short on Overview: off until switched on; the full table is on the Team tab. */
export function TechniciansCard({ load, onOpenTeam }: { load: Load<Team>; onOpenTeam: () => void }) {
  const team = load.data;
  if (load.error || failed(team?.people)) return <Card label="Technicians"><BlockFailed what="Technicians" onRetry={load.reload} className="py-4" /></Card>;
  const people = team?.people ? (team.people as Person[]) : null;
  if (!people?.length) return null;
  return (
    <Card label="Technicians" className="pb-1.5 pt-3.5">
      <h3 className="px-[18px] pb-2 text-base font-semibold text-ink-primary">Technicians</h3>
      <ul className="divide-y divide-hairline">
        {people.slice(0, 4).map((p) => <li key={p.id} className="flex h-10 items-center gap-3 px-[18px] text-sm"><span className="min-w-0 flex-1 truncate text-ink-primary">{p.name}</span><NumLink to={links.assignee(p.id)} className="tabular-nums text-ink-secondary">{p.open} open</NumLink><span className="w-24 text-right tabular-nums text-ink-secondary">{p.finished} finished</span></li>)}
      </ul>
      <div className="px-[18px] py-2"><button type="button" onClick={onOpenTeam} className="hit44 text-label font-medium text-primary hover:underline">{people.length > 4 ? `See all ${plural(people.length, "person", "people")}` : "Open Team"}</button></div>
    </Card>
  );
}
