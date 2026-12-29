import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Avatar } from "./look";

type Suggestion = { employee_id: string; name: string; skills_matched?: string[]; skills_missing?: string[]; today_orders?: number };

/** Up to three people for an unassigned job, best first: the skills its type needs, then who has room today. */
export default function SuggestedTechs({ orderId, emps, onPick }: { orderId: string; emps: { id: string; in_assignees?: boolean }[]; onPick: (id: string) => void }) {
  const [ranked, setRanked] = useState<Suggestion[]>([]);
  useEffect(() => {
    let live = true;
    api.get<{ suggestions?: Suggestion[] }>(`/orders/${orderId}/assignment-suggestions`).then((r) => { if (live) setRanked(r.suggestions || []); })
      .catch(() => { /* silent: a hint only, the Technician list above still works */ });
    return () => { live = false; };
  }, [orderId]);
  // Only people the shop lists as technicians can be picked.
  const shown = ranked.filter((s) => emps.some((e) => e.id === s.employee_id && e.in_assignees !== false)).slice(0, 3);
  if (!shown.length) return null;
  const why = (s: Suggestion) => [s.skills_matched?.length ? `Has: ${s.skills_matched.join(", ")}` : "", s.skills_missing?.length ? `Missing: ${s.skills_missing.join(", ")}` : ""].filter(Boolean).join(". ");
  return (
    <div className="col-span-full -mt-2">
      <div className="text-xs font-semibold text-ink-tertiary mb-1">Suggested technicians</div>
      <div className="flex flex-wrap gap-1.5">
        {shown.map((s) => (
          <button key={s.employee_id} type="button" onClick={() => onPick(s.employee_id)} title={why(s) || undefined}
            className="hit44 inline-flex items-center gap-1.5 px-2 min-h-8 py-1 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-ink-secondary hover:border-primary/40 hover:text-primary transition-colors">
            <Avatar personId={s.employee_id} name={s.name} size={20} />{s.name}
            <span className="font-medium text-ink-tertiary tabular-nums">{s.today_orders ? `${s.today_orders} job${s.today_orders === 1 ? "" : "s"} today` : "Free today"}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
