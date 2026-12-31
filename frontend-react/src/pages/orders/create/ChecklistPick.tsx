import { useEffect, useState } from "react";
import TeklySelect from "../../../components/TeklySelect";
import { M } from "../../../components/Shell";
import { api } from "../../../api/client";

export type Template = { id: string; name: string; items?: unknown[]; item_count?: number };

/** The templates this kind of job can use. Null while loading. */
export function useTemplates(typeId: string | null, on: boolean): Template[] | null {
  const [all, setAll] = useState<Template[] | null>(null);
  useEffect(() => {
    if (!on) { setAll([]); return; }
    let live = true;
    api.get<{ items: Template[] }>(`/checklist-templates${typeId ? `?type_id=${typeId}` : ""}`)
      .then((r) => { if (live) setAll(r.items || []); }).catch(() => { if (live) setAll([]); });
    return () => { live = false; };
  }, [typeId, on]);
  return all;
}

// Checklists to put on the job as it is created. Filling them in happens on the job.
export default function ChecklistPick({ templates, picked, onPicked, noun, canSetUp }: {
  templates: Template[] | null; picked: Template[]; onPicked: (t: Template[]) => void; noun: string; canSetUp: boolean;
}) {
  const left = (templates || []).filter((t) => !picked.some((p) => p.id === t.id));
  const count = (t: Template) => t.items?.length ?? t.item_count;
  return (
    <div className="py-5">
      {templates && templates.length > 0 && (
        <div>
          <label htmlFor="checklist-template" className="mb-1.5 block text-label font-medium text-ink-secondary">Add a checklist</label>
          <TeklySelect id="checklist-template" value="" disabled={!left.length} className="glass-input is-empty block w-full"
            onChange={(e) => { const t = left.find((x) => x.id === e.target.value); if (t) onPicked([...picked, t]); }}>
            <option value="">{left.length ? "Choose a template" : "Every template is added"}</option>
            {left.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </TeklySelect>
        </div>
      )}
      {picked.length > 0 ? (
        <ul aria-label="Checklists on this job" className="mt-5 divide-y divide-slate-200 border-y border-hairline">
          {picked.map((t) => (
            <li key={t.id} className="flex items-center justify-between gap-3 py-2.5">
              <span className="min-w-0"><span className="block truncate text-sm font-medium text-ink-primary">{t.name}</span>
                {count(t) != null && <span className="block text-label text-ink-tertiary">{count(t)} {count(t) === 1 ? "check" : "checks"}</span>}</span>
              <button type="button" aria-label={`Remove ${t.name}`} title="Remove" onClick={() => onPicked(picked.filter((x) => x.id !== t.id))}
                className="hit44 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-600"><M n="delete" c="text-base" /></button>
            </li>
          ))}
        </ul>
      ) : templates && (
        <div className="mt-8 text-center">
          <p className="text-md font-medium text-ink-primary">No checklists on this {noun} yet</p>
          <p className="mx-auto mt-1 max-w-sm text-sm text-ink-secondary">{templates.length ? "Choose a template above." : "There are no templates for this kind of job."}{" "}
            {canSetUp && <>In <a href="/settings?section=checklists" target="_blank" rel="noopener" className="whitespace-nowrap font-medium text-primary hover:underline">Settings › Checklists</a> you can also set one to add itself when a job reaches a status.</>}</p>
        </div>
      )}
    </div>
  );
}
