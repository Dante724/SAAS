import { Link } from "react-router-dom";
import { Lightbulb } from "lucide-react";
import Drawer from "../../components/Drawer";
import { useMe } from "../../context/Me";
import { wholeMoney as money } from "./words";
import { BlockFailed, Sk } from "./parts";
import { mayOpen } from "./links";
import { plural } from "./words";
import type { Load } from "./useLoad";

export type Brief = { enabled: boolean; yesterday?: { jobs_closed: number; paid?: number }; today?: { due: number }; attention?: { key: string; title: string; count: number; amount?: number; to: string }[] };

// The full Morning brief: yesterday, today and what is worth a look, opened from the sentence.
export default function BriefPanel({ load, onClose }: { load: Load<Brief>; onClose: () => void }) {
  const { me, can } = useMe();
  const b = load.data;
  const box = "rounded-lg bg-slate-50 px-3.5 py-2.5";
  return (
    <Drawer label="Morning brief" onClose={onClose} size="sm" title={<span className="flex items-center gap-2"><Lightbulb aria-hidden className="h-[18px] w-[18px] text-primary" />Morning brief</span>} sub="Learned from your own jobs">
      {load.error ? <BlockFailed what="The brief" onRetry={load.reload} />
        : !b ? <div aria-busy="true" className="grid grid-cols-2 gap-2"><Sk className="h-16" /><Sk className="h-16" /><Sk className="col-span-2 h-28" /></div>
        : !b.enabled || !b.yesterday || !b.today ? <p className="text-sm text-ink-secondary">The Morning brief is switched off for you.</p>
        : (
          <div className="grid grid-cols-2 gap-2">
            <div className={box}><div className="text-xs text-ink-tertiary">Yesterday</div><div className="text-sm font-semibold text-ink-primary">{plural(b.yesterday.jobs_closed, "job")} closed</div>{b.yesterday.paid != null && <div className="text-label tabular-nums text-ink-secondary">{money(b.yesterday.paid)} taken</div>}</div>
            <div className={box}><div className="text-xs text-ink-tertiary">Today</div><div className="text-sm font-semibold text-ink-primary">{plural(b.today.due, "job")} due</div></div>
            <div className={`${box} col-span-2`}>
              <div className="text-xs text-ink-tertiary">Worth a look</div>
              {b.attention?.length ? (
                <ul className="mt-1 grid gap-1.5">
                  {b.attention.map((i) => {
                    const text = <>{i.title}{i.amount != null && <span className="tabular-nums text-ink-tertiary">, {money(i.amount)}</span>}</>;
                    return <li key={i.key} className="text-sm font-medium text-ink-primary">{mayOpen(me, can, i.to) ? <Link to={i.to} onClick={onClose} className="hit44 hover:text-primary">{text}</Link> : text}</li>;
                  })}
                </ul>
              ) : <p className="text-sm text-ink-secondary">Nothing else needs you.</p>}
            </div>
          </div>
        )}
    </Drawer>
  );
}
