// 144cs — inline checklist for a bay job card: tick check-result items one-tap without
// opening the drawer. Reuses GET /orders/{id}/checklists and PATCH .../items/{iid}.
import { useEffect, useState } from "react";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { loadFailed, saveFailed } from "../../lib/notice";

type Item = { id: string; label: string; field_kind: string; value: any; done: boolean; required?: boolean; section_title?: string };
type Checklist = { id: string; title?: string; items: Item[] };

const STATES: { k: string; label: string; on: string }[] = [
  { k: "pass", label: "Pass", on: "bg-emerald-100 text-emerald-800" },
  { k: "fail", label: "Fail", on: "bg-rose-100 text-rose-800" },
  { k: "caution", label: "Caution", on: "bg-amber-100 text-amber-900" },
];

export default function BayChecklist({ orderId, onChange }: { orderId: string; onChange: () => void }) {
  const mayFill = useMe().can("can_edit_checklist");
  const [lists, setLists] = useState<Checklist[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  async function load() {
    try {
      const r = await api.get<{ items?: any[] } | any[]>(`/orders/${orderId}/checklists`);
      const cls = (Array.isArray(r) ? r : r.items) || [];
      // each list summary lacks items — fetch each list's items
      const full = await Promise.all(cls.map((c: any) =>
        api.get<{ items: Item[]; title?: string }>(`/orders/${orderId}/checklists/${c.id}`)
          .then((d) => ({ id: c.id, title: d.title || c.title, items: d.items || [] }))));
      setLists(full); setFailed(false);
    } catch (e) { setFailed(true); loadFailed("the checklist")(e); }      // what was showing stays
  }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [orderId]);

  async function setValue(cid: string, it: Item, value: string | null) {
    setBusy(it.id);
    try {
      await api.patch(`/orders/${orderId}/checklists/${cid}/items/${it.id}`, { value, was: it.value ?? null });   // refused if someone answered it meanwhile
      await load(); onChange();  // refresh card progress bar
    } catch (e) { saveFailed("save the check")(e); await load(); } finally { setBusy(null); }
  }

  if (!lists && failed) return <div className="py-2 text-label text-rose-700">Couldn't load the checklist. <button onClick={load} className="font-medium underline">Try again</button></div>;
  if (!lists) return <div className="py-2 text-label text-ink-tertiary">Loading checklist…</div>;
  if (lists.length === 0) return <div className="py-2 text-label text-ink-tertiary">No checklist on this job.</div>;

  return (
    <div className="space-y-2.5 pb-1">
      {lists.map((cl) => (
        <div key={cl.id}>
          {cl.title && <div className="py-1 text-label font-medium text-ink-tertiary">{cl.title}</div>}
          {cl.items.map((it) => (
            <div key={it.id} className="flex min-h-[46px] items-center justify-between gap-3 border-t border-hairline py-1.5">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-sm text-ink-primary">
                  {it.done && <M n="check" c="shrink-0 text-base text-emerald-700" />}<span className="min-w-0">{it.label}{!it.required && <span className="text-ink-tertiary"> (optional)</span>}</span>
                </div>
                {it.section_title && <div className="text-xs text-ink-tertiary">{it.section_title}</div>}
              </div>
              {it.field_kind === "check_result" && !mayFill ? (
                <span className="flex-none text-label capitalize text-ink-secondary">{it.value || "Not done"}</span>
              ) : it.field_kind === "check_result" ? (
                <div className="inline-flex h-[34px] shrink-0 items-center gap-0.5 rounded-md bg-white p-[3px] shadow-control max-sm:h-11">
                  {STATES.map((s) => {
                    const active = String(it.value).toLowerCase() === s.k;
                    return (
                      <button key={s.k} disabled={busy === it.id} aria-pressed={active} onClick={() => setValue(cl.id, it, active ? null : s.k)}
                        className={`hit44 h-full rounded px-2.5 text-sm font-medium transition-colors ${active ? s.on : "text-ink-tertiary hover:text-ink-primary"} disabled:opacity-50`}>
                        {s.label}
                      </button>
                    );
                  })}
                </div>
              ) : (
                <span className="flex-none text-label text-ink-tertiary">{it.value != null && it.value !== "" ? "Filled in" : (mayFill ? "Fill in on the job" : "Not done")}</span>
              )}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
