import { useState } from "react";
import { M } from "../../../components/Shell";
import FloatingMenu from "../../../components/FloatingMenu";
import { Avatar } from "../look";
import type { Line } from "./line";

type Emp = { id: string; name: string };

/** Who does this line: a name that opens the list, and there the split with a second technician. */
export default function TechPicker({ line, emps, readOnly, onPick }: {
  line: Line; emps: Emp[]; readOnly?: boolean;
  onPick: (body: { technician_id?: string | null; co_technicians: { employee_id: string; share: number }[] }) => void;
}) {
  const [open, setOpen] = useState(false);
  const [ratio, setRatio] = useState(0.5);          // the first technician's share
  const [splitOpen, setSplitOpen] = useState(false);
  const [query, setQuery] = useState("");
  const co = line.co_technicians || [];
  const split = co.length > 1;
  const nameOf = (id?: string | null) => emps.find((e) => e.id === id)?.name || "Unassigned";
  const first = (id?: string | null) => nameOf(id).split(" ")[0];
  const shares = co.map((c) => `${first(c.employee_id)} ${Math.round((c.share || 0) * 100)}%`).join(" + ");
  const name = split ? shares : nameOf(line.technician_id);
  if (readOnly) return <span className="min-w-0 truncate">{name}</span>;

  const pick = (id: string | null) => { onPick({ technician_id: id, co_technicians: [] }); setOpen(false); };
  const q = query.trim().toLowerCase();
  const list = emps.filter((e) => !q || e.name.toLowerCase().includes(q));
  const row = "w-full flex items-center gap-2.5 px-2.5 h-9 max-sm:h-11 rounded-md text-left text-sm hover:bg-slate-50 focus-visible:bg-slate-100 outline-none";
  const check = <M n="check" c="ml-auto text-primary" />;
  return (
    <>
      <button type="button" data-assign-for={line.id} aria-haspopup="menu" aria-expanded={open} aria-label={`Technician for ${line.description || "this line"}: ${name}`}
        onClick={() => { setOpen(!open); setSplitOpen(false); setQuery(""); }}
        className="hit44 inline-flex min-w-0 max-w-full items-center gap-1 rounded text-ink-secondary hover:text-ink-primary">
        <span className="truncate">{name}</span><M n="expand_more" c="shrink-0 text-base text-ink-tertiary" />
      </button>
      {open && (
        <FloatingMenu anchorSel={`[data-assign-for="${line.id}"]`} onClose={() => setOpen(false)} width={264}>
          <div className="text-sm">
            <div className="px-2.5 pb-1.5 pt-1 text-label text-ink-tertiary">Technician for this line</div>
            {emps.length > 6 && (
              <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search technicians" aria-label="Search technicians"
                onKeyDown={(e) => { if (e.key === "Enter" && list[0]) pick(list[0].id); }}
                className="mb-1 h-[34px] w-full rounded-md border border-slate-200 bg-white px-2.5 text-sm outline-none focus:border-primary/50 max-sm:h-11 max-sm:text-base" />
            )}
            {!q && (
              <button type="button" onClick={() => pick(null)} className={`${row} text-ink-secondary`}>
                <span className="grid h-6 w-6 flex-none place-items-center rounded-full border border-dashed border-slate-300"><M n="person_off" c="text-xs text-ink-tertiary" /></span>
                Unassigned{!line.technician_id && check}
              </button>
            )}
            {list.map((e) => {
              const on = line.technician_id === e.id && !split;
              return (
                <button type="button" key={e.id} onClick={() => pick(e.id)} className={`${row} text-ink-primary ${on ? "font-semibold" : ""}`}>
                  <Avatar name={e.name} personId={e.id} size={24} /><span className="truncate">{e.name}</span>{on && check}
                </button>
              );
            })}
            {q && list.length === 0 && <p className="px-2.5 py-2 text-ink-tertiary">No technician called “{query}”.</p>}
            {line.technician_id && !q && emps.length > 1 && (
              <div className="mt-1 border-t border-hairline pt-1">
                {split && (
                  <div className="flex h-9 items-center gap-2 px-2.5 text-ink-secondary">
                    <M n="group" c="text-ink-tertiary" /><span className="truncate">{shares}</span>
                    <button type="button" onClick={() => { onPick({ co_technicians: [] }); setOpen(false); }} className="hit44 ml-auto text-label font-medium text-rose-600 hover:underline">Clear</button>
                  </div>
                )}
                <button type="button" onClick={() => setSplitOpen((v) => !v)} aria-expanded={splitOpen} className={`${row} text-ink-secondary`}>
                  <M n="group_add" c="text-lg text-ink-tertiary" />{split ? "Change the split" : "Split the work"}
                  <M n={splitOpen ? "expand_less" : "expand_more"} c="ml-auto text-ink-tertiary" />
                </button>
                {splitOpen && (
                  <div className="pb-1">
                    <div className="flex items-center gap-1 px-2.5 py-1.5">
                      <span className="mr-1 text-label text-ink-tertiary">{first(line.technician_id)} gets</span>
                      {[0.5, 0.6, 0.7].map((r) => (
                        <button type="button" key={r} aria-pressed={ratio === r} onClick={() => setRatio(r)}
                          className={`hit44 h-7 rounded px-2 text-label font-medium ${ratio === r ? "bg-primary text-white" : "bg-slate-100 text-ink-secondary hover:bg-slate-200"}`}>{Math.round(r * 100)}%</button>
                      ))}
                    </div>
                    {emps.filter((e) => e.id !== line.technician_id).map((e) => (
                      <button type="button" key={e.id} className={`${row} text-ink-primary`}
                        onClick={() => { onPick({ co_technicians: [{ employee_id: line.technician_id!, share: ratio }, { employee_id: e.id, share: Math.round((1 - ratio) * 100) / 100 }] }); setOpen(false); }}>
                        <Avatar name={e.name} personId={e.id} size={24} />
                        <span className="truncate">+ {e.name}</span><span className="ml-auto text-label tabular-nums text-ink-tertiary">{Math.round((1 - ratio) * 100)}%</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </FloatingMenu>
      )}
    </>
  );
}
