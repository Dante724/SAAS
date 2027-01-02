import { useId } from "react";
import DateField from "./DateField";
import TeklySelect from "./TeklySelect";
import type { TradeField } from "../lib/itemForm";

/** The fields a trade adds to an item (lib/itemForm), kept with the shop's own in the item's details. */
export default function TradeFields({ fields, value, onChange, look = "form" }: {
  fields: TradeField[]; value: Record<string, any>; onChange: (v: Record<string, any>) => void;
  look?: "form" | "drawer";      // the new job's forms, or the item's own drawer
}) {
  const id = useId();
  if (!fields.length) return null;
  const label = look === "form" ? "mb-1.5 block text-label font-medium text-ink-secondary" : "mb-1 block text-xs font-semibold text-ink-tertiary";
  const input = look === "form" ? "glass-input block w-full text-ink-primary" : "glass-input h-9 w-full rounded-xl px-3 text-sm font-semibold text-ink-primary";
  const set = (k: string, v: string) => onChange({ ...value, [k]: v });
  const grid = look === "form" ? "gap-x-4 gap-y-3.5" : "gap-3";
  const cell = (f: TradeField, small: boolean) => {
    const at = `${id}-${f.key}`, v = value[f.key] === undefined || value[f.key] === null ? "" : String(value[f.key]);
    return (
      <div key={f.key} data-trade-field={f.key} className={`min-w-0 ${f.type === "textarea" ? "col-span-2" : small ? "col-span-1" : "col-span-2 sm:col-span-1"}`}>
        <label htmlFor={at} className={label}>{f.label}</label>
        {f.type === "select" ? (
          <TeklySelect id={at} value={v} onChange={(e) => set(f.key, e.target.value)} className={`${input} ${v ? "" : "is-empty"}`}>
            <option value="">Not set</option>
            {v && !f.options?.includes(v) && <option value={v}>{v}</option>}
            {(f.options || []).map((o) => <option key={o} value={o}>{o}</option>)}
          </TeklySelect>
        ) : f.type === "date" ? <DateField mode="date" value={v} onChange={(d) => set(f.key, d)} label={f.label} />
          : f.type === "textarea" ? <textarea id={at} value={v} rows={2} maxLength={2000} onChange={(e) => set(f.key, e.target.value)} className={`${input} ${look === "drawer" ? "!h-auto py-2" : ""}`} placeholder={f.example} />
            : <input id={at} value={v} maxLength={200} autoComplete="off" {...(f.type === "number" ? { type: "number", inputMode: "decimal" as const, min: 0, step: "any" } : {})}
              onChange={(e) => set(f.key, e.target.value)} className={input} placeholder={f.example} />}
      </div>
    );
  };
  const plain = fields.filter((f) => !f.section), sections = [...new Set(fields.flatMap((f) => (f.section ? [f.section] : [])))];
  return (
    <>
      {plain.length > 0 && <div className={`grid grid-cols-2 ${grid}`}>{plain.map((f) => cell(f, false))}</div>}
      {sections.map((s) => (
        <div key={s} role="group" aria-label={s}>
          <div className={look === "form" ? "mb-3 border-t border-hairline pt-4 text-sm font-semibold text-ink-primary" : "mb-2 text-xs font-medium text-ink-secondary"}>{s}</div>
          <div className={`grid grid-cols-2 sm:grid-cols-3 ${grid}`}>{fields.filter((f) => f.section === s).map((f) => cell(f, true))}</div>
        </div>
      ))}
    </>
  );
}
