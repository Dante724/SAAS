// The shop's own intake questions for a job type (Settings → Forms): passcode, accessories left,
// condition notes… whatever the shop set up. Loaded from GET /forms/layout?form=order&type_id=.
// Values go into the job's custom_data, exactly as the web form saves them.
import { useState } from "react";
import { Check, Eye, EyeOff, Lock } from "lucide-react";
import type { IntakeField } from "../lib/newJob";
import Chip from "./Chip";
import { IconButton, goArea, goField } from "./ui";

type LayoutItem = { kind: string; key: string; label: string; visible: boolean; require?: string; of_item?: boolean;
  field?: { field_type: string; options?: string[]; locked_code?: boolean } };

/** The custom fields worth asking at the counter, in the shop's order. */
export function intakeFieldsFrom(items: LayoutItem[]): IntakeField[] {
  return items
    .filter((i) => i.kind === "custom" && i.visible && i.field && !i.of_item)
    .map((i) => ({ key: i.key, label: i.label, field_type: i.field!.field_type, options: i.field!.options || [], required: i.require === "intake", locked: !!i.field!.locked_code }));
}

const field = goField();

/** An unlock code: hidden while it is typed, and kept locked on the device, not with the job's answers. */
function CodeInput({ label, value, onChange, bad }: { label: string; value: string; onChange: (v: string) => void; bad?: boolean }) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative">
      <Lock size={18} aria-hidden className="absolute left-4 top-1/2 -translate-y-1/2 text-ink-tertiary" />
      <input type={show ? "text" : "password"} value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} aria-invalid={bad || undefined}
        autoComplete="off" autoCapitalize="none" className={goField("pl-11 pr-14")} />
      <div className="absolute right-1 top-1/2 -translate-y-1/2">
        <IconButton label={show ? "Hide passcode" : "Show passcode"} tone="tertiary" onClick={() => setShow((s) => !s)} icon={show ? <EyeOff size={20} /> : <Eye size={20} />} />
      </div>
    </div>
  );
}

export default function IntakeFields({ fields, values, onChange, missing, onDevice }: {
  fields: IntakeField[]; values: Record<string, unknown>; onChange: (key: string, v: unknown) => void; missing?: Set<string>;
  onDevice?: boolean;   // the job has a device to lock an unlock code on
}) {
  if (!fields.length) return null;
  return (
    <div className="space-y-4">
      {fields.map((f) => {
        const v = values[f.key];
        const bad = missing?.has(f.label);
        const label = (
          <span className={`mb-1.5 block px-1 text-go-sub font-semibold ${bad ? "text-rose-700" : "text-ink-tertiary"}`}>
            {f.label}{f.required && f.field_type !== "bool" && <span className="text-rose-600"> *</span>}
          </span>
        );
        if (f.locked) {
          return (
            <div key={f.key}>
              {label}
              <CodeInput label={f.label} value={(v as string) || ""} onChange={(x) => onChange(f.key, x)} bad={bad} />
              <p className="mt-1.5 px-1 text-go-sub text-ink-tertiary">{onDevice ? "Kept locked on the device. Only staff who are allowed can see it." : "Add the device to keep this locked on it."}</p>
            </div>
          );
        }
        if (f.field_type === "bool") {
          return (
            <button key={f.key} onClick={() => onChange(f.key, !v)} aria-pressed={!!v} aria-label={f.label}
              className="w-full min-h-[3rem] flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 text-left">
              <span className={`h-6 w-6 shrink-0 rounded-md border-2 inline-flex items-center justify-center ${v ? "border-primary bg-primary text-white" : "border-slate-300"}`}>{!!v && <Check size={16} />}</span>
              <span className="text-go-body text-ink-primary">{f.label}</span>
            </button>
          );
        }
        if (f.field_type === "multiselect" || (f.field_type === "select" && f.options.length && f.options.length <= 6)) {
          const multi = f.field_type === "multiselect";
          const list = multi ? (Array.isArray(v) ? (v as string[]) : []) : [];
          return (
            <div key={f.key} role="group" aria-label={f.label}>
              {label}
              <div className="flex flex-wrap gap-2">
                {f.options.map((o) => {
                  const on = multi ? list.includes(o) : v === o;
                  return (
                    <Chip key={o} on={on} tick onClick={() => onChange(f.key, multi ? (on ? list.filter((x) => x !== o) : [...list, o]) : on ? "" : o)}>
                      {o}
                    </Chip>
                  );
                })}
              </div>
            </div>
          );
        }
        return (
          <label key={f.key} className="block">
            {label}
            {f.field_type === "select" ? (
              <select value={(v as string) || ""} onChange={(e) => onChange(f.key, e.target.value)} aria-label={f.label} className={field}>
                <option value="">Choose…</option>{f.options.map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
            ) : f.field_type === "textarea" || f.field_type === "address" ? (
              <textarea value={(v as string) || ""} onChange={(e) => onChange(f.key, e.target.value)} aria-label={f.label} aria-invalid={bad || undefined} rows={2} className={goArea("min-h-[5rem]")} />
            ) : (
              <input value={(v as string) ?? ""} onChange={(e) => onChange(f.key, f.field_type === "number" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)}
                type={f.field_type === "number" ? "number" : f.field_type === "date" ? "date" : f.field_type === "datetime" ? "datetime-local" : f.field_type === "link" ? "url" : "text"}
                inputMode={f.field_type === "number" ? "decimal" : undefined}
                aria-label={f.label} aria-invalid={bad || undefined} autoComplete="off" className={field} />
            )}
          </label>
        );
      })}
    </div>
  );
}
