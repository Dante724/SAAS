import { useEffect, useState } from "react";
import TeklySelect from "./TeklySelect";
import { api } from "../api/client";
import { promptDialog } from "../lib/dialog";
import DateField from "./DateField";
import MultiPick from "./MultiPick";
import { loadFailed } from "../lib/notice";

// Renders org-configured custom fields (Settings → Forms) into any form, reading/
// writing the record's custom_data. Backend resolve_custom_data enforces required +
// lock_after_create; this stays dumb on purpose.
// ponytail: no client-side required validation (server rejects), add if inline errors wanted.
type Field = { id: string; field_key: string; field_label: string; field_type: string; required: boolean; lock_after_create: boolean; placeholder?: string; options?: string[]; directory_key?: string | null; parent_field_key?: string | null; show_when_field_key?: string | null; show_when_op?: string | null; show_when_value?: string | null; locked_code?: boolean };

// 144gp — conditional visibility: a field with a show-rule renders only when the
// controlling field's current value matches. Mirrors the server's _field_visible.
export function isVisible(f: Pick<Field, "show_when_field_key" | "show_when_op" | "show_when_value">, values: Record<string, any>): boolean {
  const key = f.show_when_field_key, op = f.show_when_op;
  if (!key || !op) return true;
  const cur = (values || {})[key];
  const empty = cur === undefined || cur === null || String(cur).trim() === "";
  if (op === "filled") return !empty;
  if (empty) return false;
  const want = f.show_when_value;
  if (op === "is") return String(cur) === String(want);
  if (op === "is_not") return String(cur) !== String(want);
  const n = parseFloat(cur), w = parseFloat(String(want));
  if (Number.isNaN(n) || Number.isNaN(w)) return false;
  return op === "gt" ? n > w : op === "lt" ? n < w : false;
}

/** Stands for an unlock code kept locked on the item: a rule can see that there is one, not what it is. */
export const HELD = "\u2022";

export default function CustomFields({ entity, typeId, value, onChange, creating, autofillCtx, inputSize = "xs", only, bare, closeIds, cells, onAutofill, held, codeHere }: {
  entity?: "product" | "client" | "device" | "lead"; typeId?: string; value: Record<string, any>; onChange: (v: Record<string, any>) => void; creating: boolean;
  autofillCtx?: { device_id?: string; client_id?: string };
  /** Match the host drawer's inputs: compact drawers use 12px ("xs"), the work-order drawer 14px ("sm"). */
  inputSize?: "xs" | "sm";
  /** Render just these field ids (the form places them between its built-in fields). */
  only?: string[];
  /** No "Custom fields" box or title — the fields sit directly in the form. */
  bare?: boolean;
  /** The item has an unlock code: rules that depend on the shop's own passcode field see it as filled in. */
  held?: boolean;
  /** No item to lock an unlock code on, so the shop's own field asks for it here, masked. */
  codeHere?: boolean;
  /** Fields the form marks "Before closing" — tagged so staff know they're needed to close. */
  closeIds?: string[];
  /** Lay the fields straight into the create form's six-column grid. "checks": only the yes/no ones,
      side by side; "fields": everything else. */
  cells?: "all" | "fields" | "checks";
  /** Values filled in by the shop's rules, so they aren't mistaken for something typed. */
  onAutofill?: (v: Record<string, any>) => void;
}) {
  const [fields, setFields] = useState<Field[]>([]);
  type DItem = { id: string; value: string; parent_id?: string | null };
  const [dirItems, setDirItems] = useState<Record<string, DItem[]>>({});
  useEffect(() => {
    const url = typeId ? `/forms/types/${typeId}/fields` : entity ? `/forms/entity-fields?entity=${entity}` : null;
    if (!url) { setFields([]); return; }
    api.get<{ items: Field[] }>(url).then((r) => setFields(r.items || [])).catch(() => setFields([]));
  }, [entity, typeId]);
  const fetchDir = (k: string) => api.get<{ items: DItem[] }>(`/directories/by-key/${k}/items`)
    .then((r) => setDirItems((s) => ({ ...s, [k]: r.items || [] }))).catch(loadFailed("lists"));
  // 144hi — pull items for any directory-bound select/multiselect
  useEffect(() => {
    Array.from(new Set(fields.map((f) => f.directory_key).filter(Boolean) as string[]))
      .forEach((k) => { if (!dirItems[k]) fetchDir(k); });
  }, [fields]);  // eslint-disable-line react-hooks/exhaustive-deps
  // 144hj — cascade: a field with parent_field_key shows only children of the parent's
  // selected value; a plain directory field shows root items (flat lists are all roots).
  const optsFor = (f: Field): string[] => {
    if (!f.directory_key) return f.options || [];
    const items = dirItems[f.directory_key] || [];
    if (f.parent_field_key) {
      const pv = (value || {})[f.parent_field_key];
      const parent = items.find((i) => i.value === pv);
      return parent ? items.filter((i) => i.parent_id === parent.id).map((i) => i.value) : [];
    }
    return items.filter((i) => !i.parent_id).map((i) => i.value);
  };
  // 144hi — let staff add a missing value to the bound directory without leaving the form
  const addToDir = async (f: Field) => {
    if (!f.directory_key) return;
    const v = await promptDialog(`Add to ${f.field_label}`); if (!v || !v.trim()) return;
    let parent_id: string | undefined;
    if (f.parent_field_key) parent_id = (dirItems[f.directory_key] || []).find((i) => i.value === (value || {})[f.parent_field_key!])?.id;
    await api.post(`/directories/by-key/${f.directory_key}/items`, { value: v.trim(), parent_id });
    await fetchDir(f.directory_key); set(f.field_key, v.trim());
  };
  // 144gq — on a fresh form, pre-fill empties from asset/last-order sources.
  useEffect(() => {
    if (!creating) return;
    const p = new URLSearchParams();
    if (typeId) p.set("type_id", typeId); else if (entity) p.set("entity", entity);
    if (autofillCtx?.device_id) p.set("device_id", autofillCtx.device_id);
    if (autofillCtx?.client_id) p.set("client_id", autofillCtx.client_id);
    api.get<{ values: Record<string, any> }>(`/forms/autofill?${p.toString()}`).then((r) => {
      const vals = r.values || {};
      if (!Object.keys(vals).length) return;
      const cur = value || {};
      const merged = { ...cur };
      let changed = false;
      for (const k of Object.keys(vals)) { if (cur[k] === undefined || cur[k] === "" || cur[k] === null) { merged[k] = vals[k]; changed = true; } }
      if (changed) (onAutofill || onChange)(merged);
    }).catch(() => { /* silent: autofill is only a suggestion */ });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entity, typeId, creating, autofillCtx?.device_id, autofillCtx?.client_id]);
  // An unlock code belongs in the item's locked field: one written here before still shows, to be moved.
  const blank = (v: any) => v === undefined || v === null || String(v).trim() === "";
  const shown = (only ? fields.filter((f) => only.includes(f.id)) : fields)
    .filter((f) => !f.locked_code || codeHere || (!creating && !blank((value || {})[f.field_key])))
    .filter((f) => !cells || cells === "all" || (f.field_type === "bool") === (cells === "checks"));
  if (!shown.length) return null;

  const set = (k: string, v: any) => onChange({ ...(value || {}), [k]: v });
  // Sizes are set here, not inherited: the block is dropped into drawers with different base
  // text sizes, and without them labels rendered at the page default (much larger than the form).
  const lbl = cells ? "mb-1.5 block text-label font-medium text-ink-secondary" : "block text-xs font-semibold text-ink-secondary mb-1";
  const field = cells ? "glass-input w-full text-ink-primary" : inputSize === "sm"
    ? "glass-input h-9 w-full px-3 rounded-xl text-ink-primary text-sm font-semibold"
    : "glass-input h-9 w-full px-3 rounded-xl text-ink-primary text-xs";

  const seen = held ? { ...(value || {}), ...Object.fromEntries(fields.filter((f) => f.locked_code).map((f) => [f.field_key, HELD])) } : value;
  const list = shown.filter((f) => isVisible(f, seen)).map((f) => {
        const v = (value || {})[f.field_key] ?? "";
        const locked = f.lock_after_create && !creating;
        const closeTag = closeIds?.includes(f.id) && <span className="ml-1.5 px-1.5 py-px rounded bg-amber-50 text-xs font-semibold text-amber-700">Needed to close</span>;
        const fid = `field-${f.id}`;
        const label = <label htmlFor={fid} className={lbl}>{f.field_label}{f.required && <span className="text-rose-500"> *</span>}{closeTag}{locked && <span className="ml-1 text-xs text-ink-tertiary">(locked)</span>}</label>;
        if (cells && f.field_type === "header") return <p key={f.id} className="col-span-full pt-1 text-sm font-semibold text-ink-primary">{f.field_label}</p>;
        if (cells && f.field_type === "bool") return (
          <label key={f.id} className="flex min-h-[34px] cursor-pointer items-center gap-2 text-sm text-ink-primary max-sm:min-h-[44px]">
            <input type="checkbox" disabled={locked} checked={!!v} onChange={(e) => set(f.field_key, e.target.checked)} />{f.field_label}{closeTag}
          </label>);
        if (f.field_type === "header") return <div key={f.id} className="text-xs font-semibold text-ink-primary pt-1">{f.field_label}</div>;
        if (f.field_type === "bool") return <label key={f.id} className="flex items-center justify-between cursor-pointer"><span className="text-xs text-ink-secondary font-semibold">{f.field_label}{closeTag}</span><input type="checkbox" disabled={locked} checked={!!v} onChange={(e) => set(f.field_key, e.target.checked)} className="w-4 h-4 rounded text-primary border-slate-300" /></label>;
        return (
          <div key={f.id} data-field={`cf:${f.id}`} className={cells ? `min-w-0 ${f.field_type === "textarea" ? "col-span-full" : "col-span-full sm:col-span-3"}` : undefined}>
            {label}
            {f.field_type === "textarea" ? <textarea id={fid} disabled={locked} value={v} onChange={(e) => set(f.field_key, e.target.value)} placeholder={f.placeholder || ""} className={`${field} h-16 resize-none disabled:opacity-60`} />
              : f.field_type === "select" ? <TeklySelect id={fid} disabled={locked} value={v} onChange={(e) => set(f.field_key, e.target.value)} className={`${field} appearance-none disabled:opacity-60 ${cells && !v ? "is-empty" : ""}`}><option value="">{cells ? "None chosen" : "—"}</option>{optsFor(f).map((o) => <option key={o} value={o}>{o}</option>)}</TeklySelect>
              : f.field_type === "multiselect" && cells ? <MultiPick id={fid} label={f.field_label} options={optsFor(f)} value={Array.isArray(v) ? v : []} disabled={locked} onChange={(next) => set(f.field_key, next)} />
              : f.field_type === "multiselect" ? <div className="flex flex-wrap gap-1.5">{!optsFor(f).length && <span className="text-xs text-ink-tertiary">No options yet</span>}{optsFor(f).map((o) => { const arr: string[] = Array.isArray(v) ? v : []; const on = arr.includes(o); return <button type="button" key={o} disabled={locked} onClick={() => set(f.field_key, on ? arr.filter((x) => x !== o) : [...arr, o])} className={`hit44 px-2.5 min-h-8 py-1 rounded-xl text-xs font-semibold border ${on ? "bg-primary text-white border-primary" : "bg-white text-ink-secondary border-slate-200"} disabled:opacity-60`}>{o}</button>; })}</div>
              : f.field_type === "link" ? <input id={fid} disabled={locked} type="url" value={v} onChange={(e) => set(f.field_key, e.target.value)} placeholder={f.placeholder || "https://"} className={`${field} disabled:opacity-60`} />
              : f.field_type === "date" || f.field_type === "datetime"
                ? <DateField mode={f.field_type === "date" ? "date" : "datetime"} disabled={locked} value={v || ""} onChange={(d) => set(f.field_key, d)} label={f.field_label} />
                            : <input id={fid} disabled={locked} type={f.field_type === "number" ? "number" : f.locked_code && creating ? "password" : "text"} autoComplete={f.locked_code ? "off" : undefined} value={v} onChange={(e) => set(f.field_key, e.target.value)} placeholder={f.placeholder || ""} className={`${field} disabled:opacity-60`} />}
            {f.directory_key && !locked && (f.field_type === "select" || f.field_type === "multiselect") &&
              <button type="button" onClick={() => addToDir(f)} className={`mt-1 ${cells ? "hit44 text-label font-medium" : "text-xs font-semibold"} text-primary hover:underline`}>+ Add {f.field_label.toLowerCase()}</button>}
          </div>
        );
      });
  if (cells) return <>{list}</>;
  return (
    <div className={bare ? "space-y-3.5 text-xs" : "p-4 rounded-xl bg-slate-50/90 border border-slate-200/80 space-y-3 text-xs"}>
      {!bare && <div className="text-xs font-semibold text-ink-primary ">Custom fields</div>}
      {list}
    </div>
  );
}
